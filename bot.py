"""
Бот еженедельных объявлений с предварительным сбором данных.

Схема работы:
  за N минут до объявления -> бот шлёт в канал сбора сообщение с тремя меню выбора
  пользователей + кнопка «Зафиксировать» (после нажатия -> «Внести изменения»);
  в назначенное время -> бот отправляет объявление одним сообщением от своего имени:
  сверху пинги участников из списков, ниже embed с объявлением.

Права на каждое действие настраиваются отдельно (см. /ann access_*).
"""
import copy
import json
import logging
import os
from datetime import datetime, time as dtime, timedelta
from pathlib import Path
from typing import Optional, Union
from zoneinfo import ZoneInfo, available_timezones

import discord
from discord import app_commands
from discord.ext import tasks
from dotenv import load_dotenv

load_dotenv()
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("announce-bot")

DATA_FILE = Path(os.getenv("DATA_FILE", "data.json"))
BOT_VERSION = "4.0"
# SYNC_GUILDS=1 — регистрировать команды сразу на каждом сервере (появляются мгновенно),
# а не глобально (глобальные могут появляться до часа). Нужен scope applications.commands.
SYNC_GUILDS = os.getenv("SYNC_GUILDS", "").strip() == "1"

# Часовые пояса для выбора из списка: (название, зона IANA). Ровно до 25 штук — лимит одного меню Discord.
_TZ_RAW = [
    ("Калининград", "Europe/Kaliningrad"), ("Москва", "Europe/Moscow"), ("Самара", "Europe/Samara"),
    ("Екатеринбург", "Asia/Yekaterinburg"), ("Омск", "Asia/Omsk"), ("Новосибирск", "Asia/Novosibirsk"),
    ("Красноярск", "Asia/Krasnoyarsk"), ("Иркутск", "Asia/Irkutsk"), ("Якутск", "Asia/Yakutsk"),
    ("Владивосток", "Asia/Vladivostok"), ("Магадан", "Asia/Magadan"), ("Камчатка", "Asia/Kamchatka"),
    ("Киев", "Europe/Kyiv"), ("Минск", "Europe/Minsk"), ("Кишинёв", "Europe/Chisinau"),
    ("Тбилиси", "Asia/Tbilisi"), ("Ереван", "Asia/Yerevan"), ("Баку", "Asia/Baku"),
    ("Алматы", "Asia/Almaty"), ("Ташкент", "Asia/Tashkent"), ("Берлин", "Europe/Berlin"),
    ("Лондон", "Europe/London"), ("Стамбул", "Europe/Istanbul"), ("Дубай", "Asia/Dubai"),
    ("UTC", "UTC"),
]
ALL_ZONES = sorted(available_timezones())
TZ_POPULAR = [(label, z) for label, z in _TZ_RAW if z in ALL_ZONES][:25]

# Поля сбора данных: (ключ, название)
FIELDS = [
    ("warn1", "Предупреждение #1"),
    ("warn2", "Предупреждение #2"),
    ("nopromo", "Без повышения"),
]
ANN_NAMES = {
    "warn1": "🟥 Предупреждение #1",
    "warn2": "🟥 Предупреждение #2",
    "nopromo": "⛔ Без повышения",
}
DAYS = ["Понедельник", "Вторник", "Среда", "Четверг", "Пятница", "Суббота", "Воскресенье"]

# Действия, на которые настраивается доступ: (ключ, описание)
ACTIONS = [
    ("fill_warn1", "Внесение в список «Предупреждение #1»"),
    ("fill_warn2", "Внесение в список «Предупреждение #2»"),
    ("fill_nopromo", "Внесение в список «Без повышения»"),
    ("lock", "Фиксация списков"),
    ("unlock", "Изменение зафиксированных списков"),
    ("send_collect", "Досрочная отправка сбора информации"),
    ("send_announce", "Досрочная отправка объявления"),
]
ACTION_LABELS = dict(ACTIONS)

DEFAULTS = {
    "announce_channel": None,
    "collect_channel": None,
    "weekday": 6,            # 0 = понедельник ... 6 = воскресенье
    "time": "18:00",
    "lead": 30,              # за сколько минут до объявления слать сбор данных
    "tz": "Europe/Moscow",
    "embed_title": "💰 День дани",
    "embed_intro": (
        "Доброго времени суток!\n"
        "**Каждое воскресенье, каждую неделю платим налоги в размере 40.000**"
    ),
    "embed_colour": "#E74C3C",
    "embed_footer": "Еженедельное объявление",
    "embed_image": None,
    "rules": {
        "warn1": "Выдаётся тем, кто не пополнил организацию на 40.000.",
        "warn2": (
            "Выдаваться будет в организации. Эти люди не смогут пользоваться "
            "функционалом семьи, пока не пополнят организацию на 80.000."
        ),
        "nopromo": "Без смены фамилии повышения нет:",
    },
    "fallbacks": {k: "*список не предоставлен*" for k, _ in FIELDS},
    "pay_channel": None,     # канал оплаты штрафов (показывается в объявлении)
    "ping_roles": [],        # роли, которые пингуются над объявлением
    "access": {a: {"users": [], "roles": []} for a, _ in ACTIONS},
    "use_unfixed": False,    # использовать выбранное, даже если не нажали «Зафиксировать»
    "collect_ping": True,    # пинговать тех, кто может вносить данные, при создании сбора
    "state": None,           # текущий черновик сбора данных
    "last_collect": "",
    "last_announce": "",
}


# ───────────────────────────── хранилище ─────────────────────────────
class Store:
    def __init__(self, path: Path):
        self.path = path
        self.data = json.loads(path.read_text("utf-8")) if path.exists() else {}

    def cfg(self, guild_id: int) -> dict:
        c = self.data.setdefault(str(guild_id), {})
        for k, v in DEFAULTS.items():
            c.setdefault(k, copy.deepcopy(v))
        for a, _ in ACTIONS:
            acc = c["access"].setdefault(a, {"users": [], "roles": []})
            acc.setdefault("users", [])
            acc.setdefault("roles", [])
        # Миграция со старой версии: общий список «редакторов» -> права на внесение/фиксацию/изменение
        if not c.get("_access_migrated"):
            c["_access_migrated"] = True
            eu, er = c.get("editor_users", []), c.get("editor_roles", [])
            if eu or er:
                for a in ("fill_warn1", "fill_warn2", "fill_nopromo", "lock", "unlock"):
                    c["access"][a]["users"] = list(eu)
                    c["access"][a]["roles"] = list(er)
        return c

    def save(self):
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data, ensure_ascii=False, indent=2), "utf-8")
        tmp.replace(self.path)


# ───────────────────────────── вспомогательное ─────────────────────────────
def has_access(member: discord.Member, cfg: dict, action: str) -> bool:
    """Администраторы могут всё; остальные — только если указаны в списке действия."""
    if member.guild_permissions.administrator:
        return True
    acc = cfg["access"][action]
    return member.id in acc["users"] or any(r.id in acc["roles"] for r in member.roles)


def mentions(ids) -> str:
    return " ".join(f"<@{i}>" for i in ids)


def format_access(acc: dict) -> str:
    parts = [f"<@&{r}>" for r in acc["roles"]] + [f"<@{u}>" for u in acc["users"]]
    return " ".join(parts) if parts else "только администраторы"


def parse_hhmm(s: str) -> tuple[int, int]:
    h, m = s.strip().split(":")
    h, m = int(h), int(m)
    if not (0 <= h < 24 and 0 <= m < 60):
        raise ValueError
    return h, m


def ann_at(cfg: dict, d) -> datetime:
    h, m = parse_hhmm(cfg["time"])
    return datetime.combine(d, dtime(h, m), tzinfo=ZoneInfo(cfg["tz"]))


def next_announce(cfg: dict) -> datetime:
    now = datetime.now(ZoneInfo(cfg["tz"]))
    for off in range(8):
        d = (now + timedelta(days=off)).date()
        if d.weekday() == cfg["weekday"]:
            a = ann_at(cfg, d)
            if a > now:
                return a
    raise RuntimeError("не удалось вычислить дату")


def key_to_ts(key: str) -> Optional[int]:
    try:
        return int(datetime.fromisoformat(key).timestamp())
    except (ValueError, TypeError):
        return None


def usable_state(cfg: dict, key: Optional[str]) -> Optional[dict]:
    st = cfg["state"]
    if not st:
        return None
    if key is not None and st.get("key") != key:
        return None
    if st.get("locked") or cfg["use_unfixed"]:
        return st
    return None


# ───────────────────────────── объявление ─────────────────────────────
def _colour(cfg: dict) -> discord.Colour:
    try:
        return discord.Colour(int(cfg["embed_colour"].lstrip("#"), 16))
    except (ValueError, AttributeError):
        return discord.Colour(0xE74C3C)


def build_announcement(cfg: dict, st: Optional[dict]):
    """Возвращает (текст с пингами или None, embed)."""
    e = discord.Embed(
        title=cfg["embed_title"] or None,
        description=cfg["embed_intro"] or None,
        colour=_colour(cfg),
        timestamp=discord.utils.utcnow(),
    )
    ids: list[int] = []
    for field, _ in FIELDS:
        members = st.get(field, []) if st else []
        people = mentions(members) if members else cfg["fallbacks"][field]
        rule = cfg["rules"].get(field, "")
        value = f"{rule}\n\n{people}" if rule else people
        e.add_field(name=ANN_NAMES[field], value=value[:1024], inline=False)
        for uid in members:
            if uid not in ids:
                ids.append(uid)
    if cfg["pay_channel"]:
        e.add_field(name="💳 Оплата штрафов", value=f"<#{cfg['pay_channel']}>", inline=False)
    if cfg["embed_footer"]:
        e.set_footer(text=cfg["embed_footer"])
    if cfg["embed_image"]:
        e.set_image(url=cfg["embed_image"])
    pings = [f"<@&{r}>" for r in cfg["ping_roles"]] + [f"<@{u}>" for u in ids]
    return (" ".join(pings)[:2000] or None), e


# ───────────────────────────── интерфейс сбора данных ─────────────────────────────
def build_embed(st: dict) -> discord.Embed:
    locked = st.get("locked")
    e = discord.Embed(
        title="📋 Сбор данных для объявления",
        colour=discord.Colour.green() if locked else discord.Colour.orange(),
    )
    status = (
        f"✅ Зафиксировано (<@{st['locked_by']}>)" if locked and st.get("locked_by")
        else "⏳ Ожидает фиксации"
    )
    if st.get("closed"):
        status = "🔒 Объявление отправлено, изменения закрыты"
    e.description = (
        f"Объявление будет отправлено <t:{st['announce_ts']}:F> (<t:{st['announce_ts']}:R>).\n"
        f"Выберите участников в списках ниже, затем нажмите кнопку.\n\n**Статус:** {status}"
    )
    for field, label in FIELDS:
        e.add_field(name=label, value=mentions(st.get(field, [])) or "—", inline=False)
    return e


async def check(interaction: discord.Interaction, cfg: dict, st: Optional[dict], action: str) -> bool:
    """Проверка состояния сообщения и прав на конкретное действие."""
    if not st or st.get("message_id") != interaction.message.id:
        await interaction.response.send_message("Это сообщение устарело.", ephemeral=True)
        return False
    if st.get("closed"):
        await interaction.response.send_message("Объявление уже отправлено.", ephemeral=True)
        return False
    if not has_access(interaction.user, cfg, action):
        # Перерисовываем сообщение, чтобы выбор отказанного пользователя не «залип» на его экране
        await interaction.response.edit_message(embed=build_embed(st), view=CollectView(st))
        await interaction.followup.send(
            f"🚫 У вас нет доступа к действию: **{ACTION_LABELS[action]}**.", ephemeral=True)
        return False
    return True


class FieldSelect(discord.ui.UserSelect):
    def __init__(self, field: str, label: str, st: Optional[dict]):
        st = st or {}
        super().__init__(
            custom_id=f"collect:{field}",
            placeholder=f"{label}: выберите участников",
            min_values=0,
            max_values=25,
            disabled=bool(st.get("locked") or st.get("closed")),
            default_values=[
                discord.SelectDefaultValue(id=i, type=discord.SelectDefaultValueType.user)
                for i in st.get(field, [])
            ],
        )
        self.field = field

    async def callback(self, interaction: discord.Interaction):
        cfg = bot.store.cfg(interaction.guild_id)
        st = cfg["state"]
        if not await check(interaction, cfg, st, f"fill_{self.field}"):
            return
        if st.get("locked"):
            await interaction.response.edit_message(embed=build_embed(st), view=CollectView(st))
            await interaction.followup.send("🔒 Списки зафиксированы. Сначала нажмите «Внести изменения».",
                                            ephemeral=True)
            return
        st[self.field] = [u.id for u in self.values]
        bot.store.save()
        await interaction.response.edit_message(embed=build_embed(st), view=CollectView(st))


class ToggleButton(discord.ui.Button):
    def __init__(self, st: Optional[dict]):
        st = st or {}
        locked = bool(st.get("locked"))
        super().__init__(
            custom_id="collect:toggle",
            style=discord.ButtonStyle.secondary if locked else discord.ButtonStyle.success,
            label="Внести изменения" if locked else "Зафиксировать",
            emoji="✏️" if locked else "✅",
            disabled=bool(st.get("closed")),
        )

    async def callback(self, interaction: discord.Interaction):
        cfg = bot.store.cfg(interaction.guild_id)
        st = cfg["state"]
        action = "unlock" if st and st.get("locked") else "lock"
        if not await check(interaction, cfg, st, action):
            return
        st["locked"] = not st.get("locked")
        st["locked_by"] = interaction.user.id if st["locked"] else None
        bot.store.save()
        await interaction.response.edit_message(embed=build_embed(st), view=CollectView(st))


class CollectView(discord.ui.View):
    def __init__(self, st: Optional[dict] = None):
        super().__init__(timeout=None)
        for field, label in FIELDS:
            self.add_item(FieldSelect(field, label, st))
        self.add_item(ToggleButton(st))


# ───────────────────────────── бот ─────────────────────────────
class AnnounceBot(discord.Client):
    def __init__(self):
        super().__init__(intents=discord.Intents.default())
        self.tree = app_commands.CommandTree(self)
        self.store = Store(DATA_FILE)
        self._guilds_synced = False

    async def setup_hook(self):
        self.tree.add_command(ann)
        self.add_view(PanelView())  # кнопки панели работают на любом сообщении панели
        log.info("Версия бота: %s. Команды /ann: %s", BOT_VERSION, ", ".join(c.name for c in ann.commands))
        if not SYNC_GUILDS:
            try:
                synced = await self.tree.sync()
                log.info("Глобальные команды синхронизированы: %s", ", ".join(c.name for c in synced))
            except Exception:
                log.exception("Не удалось синхронизировать команды")
        # возвращаем к жизни кнопки/меню после перезапуска
        for gid in list(self.store.data):
            st = self.store.cfg(int(gid))["state"]
            if st and st.get("message_id") and not st.get("closed"):
                self.add_view(CollectView(st), message_id=st["message_id"])
        scheduler.start()

    async def sync_guild(self, guild: discord.Guild) -> bool:
        try:
            self.tree.copy_global_to(guild=guild)
            synced = await self.tree.sync(guild=guild)
            log.info("Команды синхронизированы на «%s»: %s", guild.name, ", ".join(c.name for c in synced))
            return True
        except discord.HTTPException as e:
            log.error("Не удалось синхронизировать команды на «%s»: %s. Проверьте, что бот приглашён "
                      "со scope applications.commands.", guild.name, e)
            return False

    async def on_ready(self):
        log.info("Вошёл как %s (версия %s)", self.user, BOT_VERSION)
        if SYNC_GUILDS and not self._guilds_synced:
            self._guilds_synced = True
            results = [await self.sync_guild(g) for g in self.guilds]
            if results and all(results):
                try:  # убираем глобальные копии, чтобы команды не дублировались
                    await self.http.bulk_upsert_global_commands(self.application_id, [])
                except discord.HTTPException:
                    log.exception("Не удалось очистить глобальные команды")

    async def on_guild_join(self, guild: discord.Guild):
        if SYNC_GUILDS:
            await self.sync_guild(guild)


bot = AnnounceBot()


async def send_collect(guild: discord.Guild, cfg: dict, ann_dt: datetime):
    ch = guild.get_channel(cfg["collect_channel"] or 0)
    if not isinstance(ch, discord.abc.Messageable):
        raise RuntimeError("Канал сбора данных не настроен")
    st = {
        "key": ann_dt.isoformat(),
        "announce_ts": int(ann_dt.timestamp()),
        "warn1": [], "warn2": [], "nopromo": [],
        "locked": False, "locked_by": None, "closed": False,
        "message_id": None, "channel_id": ch.id,
    }
    content = None
    if cfg["collect_ping"]:
        roles, users = [], []
        for f, _ in FIELDS:
            acc = cfg["access"][f"fill_{f}"]
            roles += [r for r in acc["roles"] if r not in roles]
            users += [u for u in acc["users"] if u not in users]
        ping = " ".join([f"<@&{r}>" for r in roles] + [f"<@{u}>" for u in users])
        if ping:
            content = f"{ping}\nНужно внести данные для объявления."
    msg = await ch.send(
        content=content,
        embed=build_embed(st),
        view=CollectView(st),
        allowed_mentions=discord.AllowedMentions(roles=True, users=True),
    )
    st["message_id"] = msg.id
    cfg["state"] = st
    cfg["last_collect"] = st["key"]
    bot.store.save()
    return msg


async def send_announcement(guild: discord.Guild, cfg: dict, key: Optional[str], manual: bool = False):
    ch = guild.get_channel(cfg["announce_channel"] or 0)
    if not isinstance(ch, discord.abc.Messageable):
        raise RuntimeError("Канал объявлений не настроен")
    st = usable_state(cfg, key)

    # Защита от дублей: помечаем это объявление отправленным, чтобы планировщик его не повторил
    mark = key
    if manual:
        old = cfg["state"]
        if old and not old.get("closed"):
            mark = old["key"]
        else:
            nxt = next_announce(cfg)
            in_window = datetime.now(ZoneInfo(cfg["tz"])) >= nxt - timedelta(minutes=cfg["lead"])
            mark = nxt.isoformat() if in_window else None
    if mark:
        cfg["last_announce"] = mark
        bot.store.save()

    # Пинги сверху (обычным текстом), под ними — embed с объявлением
    content, embed = build_announcement(cfg, st)
    await ch.send(content, embed=embed,
                  allowed_mentions=discord.AllowedMentions(users=True, roles=True))

    # закрываем сообщение сбора данных
    old = cfg["state"]
    if old and old.get("message_id") and not old.get("closed"):
        old["closed"] = True
        bot.store.save()
        try:
            cch = guild.get_channel(old["channel_id"])
            m = await cch.fetch_message(old["message_id"])
            await m.edit(embed=build_embed(old), view=CollectView(old))
        except discord.HTTPException:
            pass


async def do_send_collect(guild: discord.Guild, cfg: dict, force: bool = False) -> str:
    """Досрочный сбор. Возвращает текст ответа для пользователя."""
    try:
        key = next_announce(cfg).isoformat()
        st = cfg["state"]
        if not force and cfg["last_announce"] == key:
            return "ℹ️ Объявление на эту дату уже отправлено."
        if not force and st and st.get("key") == key and not st.get("closed"):
            link = f"https://discord.com/channels/{guild.id}/{st['channel_id']}/{st['message_id']}"
            return (f"ℹ️ Сбор уже начат: {link}\n"
                    "Чтобы создать заново, используйте `/ann send_collect` с параметром `force: True`.")
        msg = await send_collect(guild, cfg, next_announce(cfg))
        return f"✅ Сбор создан: {msg.jump_url}"
    except Exception as e:
        return f"❌ {e}"


async def do_send_announce(guild: discord.Guild, cfg: dict) -> str:
    try:
        await send_announcement(guild, cfg, None, manual=True)
        return "✅ Объявление отправлено."
    except Exception as e:
        return f"❌ {e}"


def deny_text(action: str) -> str:
    return f"🚫 У вас нет доступа к действию: **{ACTION_LABELS[action]}**."


class ConfirmAnnounceView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=60)

    @discord.ui.button(label="Да, отправить сейчас", emoji="✅", style=discord.ButtonStyle.success)
    async def yes(self, interaction: discord.Interaction, button: discord.ui.Button):
        cfg = bot.store.cfg(interaction.guild_id)
        if not has_access(interaction.user, cfg, "send_announce"):
            return await interaction.response.edit_message(content=deny_text("send_announce"), view=None)
        await interaction.response.edit_message(content="⏳ Отправляю…", view=None)
        await interaction.edit_original_response(content=await do_send_announce(interaction.guild, cfg))

    @discord.ui.button(label="Отмена", style=discord.ButtonStyle.secondary)
    async def no(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.edit_message(content="Отменено.", view=None)


class PanelView(discord.ui.View):
    """Постоянная панель с кнопками досрочной отправки. Доступ — по спискам /ann access_send_*."""

    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="Отправить сбор информации", emoji="📋",
                       style=discord.ButtonStyle.primary, custom_id="panel:collect")
    async def collect_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        cfg = bot.store.cfg(interaction.guild_id)
        if not has_access(interaction.user, cfg, "send_collect"):
            return await interaction.response.send_message(deny_text("send_collect"), ephemeral=True)
        await interaction.response.defer(ephemeral=True)
        await interaction.followup.send(await do_send_collect(interaction.guild, cfg), ephemeral=True)

    @discord.ui.button(label="Отправить объявление", emoji="📣",
                       style=discord.ButtonStyle.danger, custom_id="panel:announce")
    async def announce_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        cfg = bot.store.cfg(interaction.guild_id)
        if not has_access(interaction.user, cfg, "send_announce"):
            return await interaction.response.send_message(deny_text("send_announce"), ephemeral=True)
        await interaction.response.send_message(
            "Отправить объявление **прямо сейчас** с текущими данными?",
            view=ConfirmAnnounceView(), ephemeral=True)


async def apply_schedule_change(guild: discord.Guild, cfg: dict) -> str:
    """После смены расписания/пояса переносит открытый сбор на новое время, чтобы данные не потерялись."""
    nxt = next_announce(cfg)
    note = ""
    st = cfg["state"]
    if st and not st.get("closed"):
        st["key"], st["announce_ts"] = nxt.isoformat(), int(nxt.timestamp())
        cfg["last_collect"] = st["key"]
        try:
            m = await guild.get_channel(st["channel_id"]).fetch_message(st["message_id"])
            await m.edit(embed=build_embed(st), view=CollectView(st))
        except (discord.HTTPException, AttributeError):
            pass
        note = "\nОткрытый сбор данных перенесён на новое время."
    bot.store.save()
    return f"Ближайшее объявление: <t:{int(nxt.timestamp())}:F>{note}"


@tasks.loop(seconds=20)
async def scheduler():
    for gid in list(bot.store.data):
        guild = bot.get_guild(int(gid))
        if not guild:
            continue
        cfg = bot.store.cfg(guild.id)
        if not (cfg["announce_channel"] and cfg["collect_channel"]):
            continue
        try:
            tz = ZoneInfo(cfg["tz"])
            now = datetime.now(tz)
            for off in (0, 1):
                d = (now + timedelta(days=off)).date()
                if d.weekday() != cfg["weekday"]:
                    continue
                ann_dt = ann_at(cfg, d)
                col = ann_dt - timedelta(minutes=cfg["lead"])
                key = ann_dt.isoformat()
                st = cfg["state"]
                collect_exists = bool(st and st.get("key") == key)
                if (col <= now < ann_dt and cfg["last_collect"] != key
                        and cfg["last_announce"] != key and not collect_exists):
                    cfg["last_collect"] = key
                    bot.store.save()
                    await send_collect(guild, cfg, ann_dt)
                if ann_dt <= now < ann_dt + timedelta(minutes=15) and cfg["last_announce"] != key:
                    cfg["last_announce"] = key
                    bot.store.save()
                    await send_announcement(guild, cfg, key)
        except Exception:
            log.exception("Ошибка планировщика (guild %s)", gid)


@scheduler.before_loop
async def _wait():
    await bot.wait_until_ready()


# ───────────────────────────── статус ─────────────────────────────
def build_status(cfg: dict, guild_id: int) -> discord.Embed:
    e = discord.Embed(title="⚙️ Настройки и статус", colour=discord.Colour.blurple())
    try:
        nxt = next_announce(cfg)
        col = nxt - timedelta(minutes=cfg["lead"])
        sched = (f"{DAYS[cfg['weekday']]}, {cfg['time']} ({cfg['tz']})\n"
                 f"Сбор данных — за **{cfg['lead']}** мин.\n"
                 f"Ближайший сбор: <t:{int(col.timestamp())}:F>\n"
                 f"Ближайшее объявление: <t:{int(nxt.timestamp())}:F>")
    except Exception:
        sched = "—"
    e.add_field(name="🗓 Расписание", value=sched, inline=False)

    ach = f"<#{cfg['announce_channel']}>" if cfg["announce_channel"] else "не задан"
    cch = f"<#{cfg['collect_channel']}>" if cfg["collect_channel"] else "не задан"
    pch = f"<#{cfg['pay_channel']}>" if cfg["pay_channel"] else "не задан"
    e.add_field(name="📍 Каналы",
                value=f"Объявления: {ach}\nСбор данных: {cch}\nОплата штрафов: {pch}", inline=False)

    for action, label in ACTIONS:
        e.add_field(name=f"🔐 {label}", value=format_access(cfg["access"][action])[:1024], inline=False)

    roles = " ".join(f"<@&{r}>" for r in cfg["ping_roles"]) or "нет"
    e.add_field(
        name="🎨 Оформление",
        value=(f"Заголовок: {cfg['embed_title'] or '—'}\nЦвет: `{cfg['embed_colour']}`\n"
               f"Подпись: {cfg['embed_footer'] or '—'}\n"
               f"Картинка: {'есть' if cfg['embed_image'] else 'нет'}\n"
               f"Роли, пингуемые над объявлением: {roles}")[:1024],
        inline=False)
    fb = "\n".join(f"{ANN_NAMES[k]}: {cfg['fallbacks'][k]}" for k, _ in FIELDS)
    e.add_field(name="🧩 Если данные не внесены", value=fb[:1024], inline=False)
    e.add_field(
        name="🛠 Параметры",
        value=(f"Использовать список без фиксации: **{'да' if cfg['use_unfixed'] else 'нет'}**\n"
               f"Пинговать при создании сбора тех, кто вносит данные: **{'да' if cfg['collect_ping'] else 'нет'}**"),
        inline=False)

    st = cfg["state"]
    if st:
        link = f"https://discord.com/channels/{guild_id}/{st['channel_id']}/{st['message_id']}"
        state_txt = (f"[Сообщение сбора]({link}) на <t:{st['announce_ts']}:F>\n"
                     f"Статус: {'🔒 закрыт' if st.get('closed') else ('✅ зафиксирован' if st.get('locked') else '⏳ не зафиксирован')}\n"
                     f"#1: {len(st['warn1'])} · #2: {len(st['warn2'])} · без повышения: {len(st['nopromo'])}")
    else:
        state_txt = "сбор ещё не создавался"
    e.add_field(name="📋 Текущий сбор", value=state_txt, inline=False)

    def when(key: str) -> str:
        ts = key_to_ts(key)
        return f"<t:{ts}:F>" if ts else "—"
    e.add_field(name="📤 Уже отправлено",
                value=f"Сбор для: {when(cfg['last_collect'])}\nОбъявление: {when(cfg['last_announce'])}",
                inline=False)
    e.set_footer(text=f"Версия бота: {BOT_VERSION} · Администраторы сервера имеют доступ ко всем действиям.")
    return e


# ───────────────────────────── команды настройки (/ann) ─────────────────────────────
ann = app_commands.Group(
    name="ann",
    description="Настройка бота объявлений",
    default_permissions=discord.Permissions(manage_guild=True),
    guild_only=True,
)


@ann.command(name="channels", description="Каналы: куда слать объявление и где собирать данные")
async def cmd_channels(i: discord.Interaction, announce: discord.TextChannel, collect: discord.TextChannel):
    cfg = bot.store.cfg(i.guild_id)
    cfg["announce_channel"], cfg["collect_channel"] = announce.id, collect.id
    bot.store.save()
    await i.response.send_message(
        f"✅ Объявления: {announce.mention}\n✅ Сбор данных: {collect.mention}", ephemeral=True
    )


def tz_offset_label(zone: str) -> str:
    off = datetime.now(ZoneInfo(zone)).utcoffset() or timedelta(0)
    mins = int(off.total_seconds() // 60)
    h, m = divmod(abs(mins), 60)
    return f"UTC{'+' if mins >= 0 else '-'}{h}" + (f":{m:02d}" if m else "")


async def tz_autocomplete(interaction: discord.Interaction, current: str) -> list[app_commands.Choice[str]]:
    q = current.lower().strip()
    out, seen = [], set()
    for label, z in TZ_POPULAR:
        if q in label.lower() or q in z.lower():
            out.append(app_commands.Choice(name=f"{label} — {z} ({tz_offset_label(z)})", value=z))
            seen.add(z)
    for z in ALL_ZONES:
        if z not in seen and q in z.lower():
            out.append(app_commands.Choice(name=z, value=z))
        if len(out) >= 25:
            break
    return out[:25]


class TimezoneSelect(discord.ui.Select):
    def __init__(self, current: str):
        options = [
            discord.SelectOption(label=f"{label} ({tz_offset_label(z)})", value=z, description=z,
                                 default=(z == current))
            for label, z in TZ_POPULAR
        ]
        super().__init__(placeholder="Выберите часовой пояс", options=options, min_values=1, max_values=1)

    async def callback(self, interaction: discord.Interaction):
        cfg = bot.store.cfg(interaction.guild_id)
        cfg["tz"] = self.values[0]
        await interaction.response.defer()
        info = await apply_schedule_change(interaction.guild, cfg)
        await interaction.edit_original_response(
            content=f"✅ Часовой пояс: **{cfg['tz']}** ({tz_offset_label(cfg['tz'])})\n{info}", view=None)


class TimezoneView(discord.ui.View):
    def __init__(self, current: str):
        super().__init__(timeout=180)
        self.add_item(TimezoneSelect(current))


@ann.command(name="timezone", description="Выбрать часовой пояс из списка")
async def cmd_timezone(i: discord.Interaction):
    cfg = bot.store.cfg(i.guild_id)
    await i.response.send_message(
        f"Сейчас: **{cfg['tz']}** ({tz_offset_label(cfg['tz'])}).\nВыберите новый часовой пояс. "
        "Если нужного нет в списке, используйте `/ann schedule` — там параметр `tz` ищет среди всех поясов.",
        view=TimezoneView(cfg["tz"]), ephemeral=True)


@ann.command(name="schedule", description="День недели, время и «за сколько минут» слать сбор данных")
@app_commands.describe(day="День недели", time="Время объявления, ЧЧ:ММ", lead="За сколько минут слать сбор данных",
                       tz="Часовой пояс: начните вводить город или регион и выберите из списка")
@app_commands.choices(day=[app_commands.Choice(name=n, value=n_) for n_, n in enumerate(DAYS)])
@app_commands.autocomplete(tz=tz_autocomplete)
async def cmd_schedule(i: discord.Interaction, day: Optional[app_commands.Choice[int]] = None,
                       time: Optional[str] = None, lead: Optional[app_commands.Range[int, 5, 1440]] = None,
                       tz: Optional[str] = None):
    cfg = bot.store.cfg(i.guild_id)
    await i.response.defer(ephemeral=True)
    if time:
        try:
            h, m = parse_hhmm(time)
        except ValueError:
            return await i.followup.send("❌ Неверное время. Нужен формат ЧЧ:ММ, например 18:00.", ephemeral=True)
        cfg["time"] = f"{h:02d}:{m:02d}"
    if tz:
        if tz not in ALL_ZONES:
            return await i.followup.send(
                "❌ Такого часового пояса нет. Выберите из подсказок или используйте `/ann timezone`.",
                ephemeral=True)
        cfg["tz"] = tz
    if day is not None:
        cfg["weekday"] = day.value
    if lead is not None:
        cfg["lead"] = lead
    info = await apply_schedule_change(i.guild, cfg)
    await i.followup.send(
        f"✅ {DAYS[cfg['weekday']]}, {cfg['time']} ({cfg['tz']}), сбор данных за {cfg['lead']} мин.\n{info}",
        ephemeral=True)


def _hex_ok(v: str) -> bool:
    v = v.lstrip("#")
    try:
        return len(v) == 6 and 0 <= int(v, 16) <= 0xFFFFFF
    except ValueError:
        return False


class EmbedModal(discord.ui.Modal, title="Оформление объявления"):
    e_title = discord.ui.TextInput(label="Заголовок", max_length=256, required=False)
    intro = discord.ui.TextInput(label="Вступление", style=discord.TextStyle.paragraph,
                                 max_length=2000, required=False)
    colour = discord.ui.TextInput(label="Цвет полосы (HEX, например #E74C3C)", max_length=7, required=False)
    footer = discord.ui.TextInput(label="Подпись внизу", max_length=200, required=False)
    image = discord.ui.TextInput(label="Ссылка на картинку (необязательно)", max_length=400, required=False)

    def __init__(self, cfg: dict):
        super().__init__()
        self.e_title.default = cfg["embed_title"]
        self.intro.default = cfg["embed_intro"]
        self.colour.default = cfg["embed_colour"]
        self.footer.default = cfg["embed_footer"]
        self.image.default = cfg["embed_image"]

    async def on_submit(self, i: discord.Interaction):
        colour, image = str(self.colour).strip(), str(self.image).strip()
        if colour and not _hex_ok(colour):
            return await i.response.send_message("❌ Цвет должен быть в формате #RRGGBB.", ephemeral=True)
        if image and not image.startswith(("http://", "https://")):
            return await i.response.send_message("❌ Ссылка на картинку должна начинаться с http(s)://", ephemeral=True)
        cfg = bot.store.cfg(i.guild_id)
        cfg["embed_title"] = str(self.e_title).strip()
        cfg["embed_intro"] = str(self.intro).strip()
        cfg["embed_colour"] = ("#" + colour.lstrip("#").upper()) if colour else "#E74C3C"
        cfg["embed_footer"] = str(self.footer).strip()
        cfg["embed_image"] = image or None
        bot.store.save()
        await i.response.send_message("✅ Оформление сохранено. Проверьте: `/ann preview`", ephemeral=True)


class RulesModal(discord.ui.Modal, title="Тексты условий"):
    warn1 = discord.ui.TextInput(label="Предупреждение #1", style=discord.TextStyle.paragraph,
                                 max_length=400, required=False)
    warn2 = discord.ui.TextInput(label="Предупреждение #2", style=discord.TextStyle.paragraph,
                                 max_length=400, required=False)
    nopromo = discord.ui.TextInput(label="Без повышения", style=discord.TextStyle.paragraph,
                                   max_length=400, required=False)

    def __init__(self, cfg: dict):
        super().__init__()
        self.warn1.default = cfg["rules"]["warn1"]
        self.warn2.default = cfg["rules"]["warn2"]
        self.nopromo.default = cfg["rules"]["nopromo"]

    async def on_submit(self, i: discord.Interaction):
        cfg = bot.store.cfg(i.guild_id)
        cfg["rules"] = {"warn1": str(self.warn1).strip(), "warn2": str(self.warn2).strip(),
                        "nopromo": str(self.nopromo).strip()}
        bot.store.save()
        await i.response.send_message("✅ Тексты сохранены. Проверьте: `/ann preview`", ephemeral=True)


@ann.command(name="embed", description="Оформление: заголовок, вступление, цвет, подпись, картинка")
async def cmd_embed(i: discord.Interaction):
    await i.response.send_modal(EmbedModal(bot.store.cfg(i.guild_id)))


@ann.command(name="rules", description="Тексты условий под каждым предупреждением")
async def cmd_rules(i: discord.Interaction):
    await i.response.send_modal(RulesModal(bot.store.cfg(i.guild_id)))


@ann.command(name="pay_channel", description="Канал оплаты штрафов (пусто — убрать из объявления)")
async def cmd_pay_channel(i: discord.Interaction, channel: Optional[discord.TextChannel] = None):
    bot.store.cfg(i.guild_id)["pay_channel"] = channel.id if channel else None
    bot.store.save()
    await i.response.send_message(f"✅ {channel.mention if channel else 'Убрано из объявления'}", ephemeral=True)


@ann.command(name="ping_role", description="Пинговать роль над объявлением (или перестать)")
async def cmd_ping_role(i: discord.Interaction, role: discord.Role, enabled: bool = True):
    lst = bot.store.cfg(i.guild_id)["ping_roles"]
    if enabled and role.id not in lst:
        lst.append(role.id)
    if not enabled and role.id in lst:
        lst.remove(role.id)
    bot.store.save()
    await i.response.send_message(f"✅ {role.mention}: {'пингуется' if enabled else 'не пингуется'}",
                                  ephemeral=True, allowed_mentions=discord.AllowedMentions.none())


@ann.command(name="fallback", description="Что подставлять в поле, если данные не внесены")
@app_commands.choices(field=[app_commands.Choice(name=l, value=k) for k, l in FIELDS])
async def cmd_fallback(i: discord.Interaction, field: app_commands.Choice[str], text: app_commands.Range[str, 1, 200]):
    bot.store.cfg(i.guild_id)["fallbacks"][field.value] = text
    bot.store.save()
    await i.response.send_message(f"✅ «{field.name}» по умолчанию: {text}", ephemeral=True)


# ── Доступ: по одной команде на каждое действие ──
def _make_access_command(action: str, label: str):
    @ann.command(name=f"access_{action}", description=f"Доступ: {label}"[:100])
    @app_commands.describe(target="Пользователь или роль",
                           enabled="Да — выдать доступ, нет — забрать")
    async def _cmd(i: discord.Interaction, target: Union[discord.Member, discord.Role], enabled: bool = True):
        cfg = bot.store.cfg(i.guild_id)
        acc = cfg["access"][action]
        lst = acc["roles"] if isinstance(target, discord.Role) else acc["users"]
        if enabled and target.id not in lst:
            lst.append(target.id)
        if not enabled and target.id in lst:
            lst.remove(target.id)
        bot.store.save()
        await i.response.send_message(
            f"✅ **{label}**\n{target.mention}: {'доступ выдан' if enabled else 'доступ убран'}\n"
            f"Сейчас имеют доступ: {format_access(acc)}",
            ephemeral=True, allowed_mentions=discord.AllowedMentions.none())
    return _cmd


for _a, _l in ACTIONS:
    _make_access_command(_a, _l)


@ann.command(name="access_clear", description="Очистить список доступа действия (останутся только администраторы)")
@app_commands.choices(action=[app_commands.Choice(name=l[:100], value=a) for a, l in ACTIONS])
async def cmd_access_clear(i: discord.Interaction, action: app_commands.Choice[str]):
    cfg = bot.store.cfg(i.guild_id)
    cfg["access"][action.value] = {"users": [], "roles": []}
    bot.store.save()
    await i.response.send_message(f"✅ **{action.name}**: список очищен, доступ только у администраторов.",
                                  ephemeral=True)


@ann.command(name="use_unfixed", description="Использовать выбранное, даже если не нажали «Зафиксировать»")
async def cmd_use_unfixed(i: discord.Interaction, enabled: bool):
    bot.store.cfg(i.guild_id)["use_unfixed"] = enabled
    bot.store.save()
    await i.response.send_message(f"✅ {'Да' if enabled else 'Нет'}", ephemeral=True)


@ann.command(name="collect_ping", description="Пинговать тех, кто вносит данные, при создании сбора")
async def cmd_collect_ping(i: discord.Interaction, enabled: bool):
    bot.store.cfg(i.guild_id)["collect_ping"] = enabled
    bot.store.save()
    await i.response.send_message(f"✅ {'Да' if enabled else 'Нет'}", ephemeral=True)


@ann.command(name="status", description="Все настройки, права доступа и текущее состояние")
async def cmd_status(i: discord.Interaction):
    await i.response.send_message(embed=build_status(bot.store.cfg(i.guild_id), i.guild_id), ephemeral=True)


@ann.command(name="preview", description="Показать объявление с текущими данными (только вам)")
async def cmd_preview(i: discord.Interaction):
    cfg = bot.store.cfg(i.guild_id)
    content, embed = build_announcement(cfg, cfg["state"] if cfg["state"] else None)
    await i.response.send_message(content, embed=embed, ephemeral=True,
                                  allowed_mentions=discord.AllowedMentions.none())


# ───────────────────────────── досрочная отправка, панель, диагностика ─────────────────────────────
@ann.command(name="send_collect", description="Досрочно отправить сообщение сбора информации")
@app_commands.describe(force="Создать заново, даже если сбор уже начат")
async def cmd_send_collect(i: discord.Interaction, force: bool = False):
    cfg = bot.store.cfg(i.guild_id)
    if not has_access(i.user, cfg, "send_collect"):
        return await i.response.send_message(deny_text("send_collect"), ephemeral=True)
    await i.response.defer(ephemeral=True)
    await i.followup.send(await do_send_collect(i.guild, cfg, force), ephemeral=True)


@ann.command(name="send_announce", description="Досрочно отправить объявление")
async def cmd_send_announce(i: discord.Interaction):
    cfg = bot.store.cfg(i.guild_id)
    if not has_access(i.user, cfg, "send_announce"):
        return await i.response.send_message(deny_text("send_announce"), ephemeral=True)
    await i.response.defer(ephemeral=True)
    await i.followup.send(await do_send_announce(i.guild, cfg), ephemeral=True)


@ann.command(name="panel", description="Опубликовать панель с кнопками досрочной отправки")
@app_commands.describe(channel="Канал для панели (по умолчанию — текущий)")
async def cmd_panel(i: discord.Interaction, channel: Optional[discord.TextChannel] = None):
    ch = channel or i.channel
    e = discord.Embed(
        title="🎛 Панель досрочной отправки",
        description=("📋 **Отправить сбор информации** — создаёт сообщение для внесения списков.\n"
                     "📣 **Отправить объявление** — публикует объявление прямо сейчас (с подтверждением).\n\n"
                     "Кнопки работают только у тех, кому выдан доступ."),
        colour=discord.Colour.blurple())
    try:
        await ch.send(embed=e, view=PanelView())
    except discord.HTTPException as ex:
        return await i.response.send_message(f"❌ Не удалось отправить панель: {ex}", ephemeral=True)
    await i.response.send_message(f"✅ Панель опубликована в {ch.mention}", ephemeral=True)


@ann.command(name="resync", description="Диагностика: обновить команды бота на этом сервере и показать, что зарегистрировано")
@app_commands.describe(clear_global="Удалить глобальные копии команд (нужно, если команды показываются дважды)")
async def cmd_resync(i: discord.Interaction, clear_global: bool = False):
    await i.response.defer(ephemeral=True)

    def describe(cmds) -> str:
        parts = []
        for c in cmds:
            subs = [o.name for o in getattr(c, "options", []) if isinstance(o, app_commands.AppCommandGroup)]
            parts.append(f"/{c.name}" + (f" ({len(subs)}: {', '.join(subs)})" if subs else ""))
        return "\n".join(parts) or "—"

    lines = [f"Версия бота: **{BOT_VERSION}**"]
    try:
        bot.tree.copy_global_to(guild=i.guild)
        synced = await bot.tree.sync(guild=i.guild)
        lines.append(f"✅ Команды на этом сервере обновлены:\n{describe(synced)}")
    except discord.HTTPException as e:
        lines.append(f"❌ Не удалось обновить команды на сервере: {e}\n"
                     "Скорее всего, бот приглашён без scope `applications.commands`. Пригласите его заново (раздел 3 README).")
    try:
        glob = await bot.tree.fetch_commands()
        lines.append(f"Глобальные команды: {', '.join('/' + c.name for c in glob) or 'нет'}")
    except discord.HTTPException as e:
        lines.append(f"Не удалось получить глобальные команды: {e}")
    if clear_global:
        try:
            await bot.http.bulk_upsert_global_commands(bot.application_id, [])
            lines.append("🧹 Глобальные команды удалены. На других серверах команды пропадут до их `/ann resync`.")
        except discord.HTTPException as e:
            lines.append(f"❌ Не удалось удалить глобальные команды: {e}")
    else:
        lines.append("Если команды теперь показываются дважды, выполните `/ann resync clear_global:True`.")
    await i.followup.send("\n\n".join(lines)[:2000], ephemeral=True)


if __name__ == "__main__":
    token = os.getenv("DISCORD_TOKEN")
    if not token:
        raise SystemExit("Укажите DISCORD_TOKEN в .env")
    bot.run(token)
