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
import platform
import time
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
BOT_VERSION = "6.1"
# SYNC_GUILDS=1 — регистрировать команды сразу на каждом сервере (появляются мгновенно),
# а не глобально (глобальные могут появляться до часа). Нужен scope applications.commands.
SYNC_GUILDS = os.getenv("SYNC_GUILDS", "").strip() == "1"

# Статус бота (Rich Presence). Плейсхолдеры в тексте: {next} {servers} {version}
PRESENCE_DEFAULT = {
    "status": "online",          # online / idle / dnd / invisible
    "type": "watching",          # playing / watching / listening / competing / streaming / custom
    "texts": ["{next}"],         # несколько текстов — показываются по очереди
    "url": None,                 # только для типа streaming (Twitch или YouTube)
    "interval": 60,              # секунд между сменой текстов (30–3600)
}
PRESENCE_TYPES = {
    "playing": "Играет в…", "watching": "Смотрит…", "listening": "Слушает…",
    "competing": "Соревнуется в…", "streaming": "Стримит…",
}
PRESENCE_STATUSES = {"online": "В сети", "idle": "Неактивен", "dnd": "Не беспокоить", "invisible": "Невидимка"}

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
    "rosters": {},           # списки составов (/roster ...)
    "owner_immunity": True,  # владелец сервера не ограничен ничем (включает/выключает только создатель бота)
    "freeze": {              # режим заморозки (/freeze ...)
        "enabled": False, "by": None, "since": None, "reason": "",
        "control": {"users": [], "roles": []},        # кто может включать/выключать и менять настройки при заморозке
        "roster_manage": {"users": [], "roles": []},  # кто может создавать/оформлять/удалять списки при заморозке
    },
    "state": None,           # текущий черновик сбора данных
    "last_collect": "",
    "last_announce": "",
}


# ───────────────────────────── хранилище ─────────────────────────────
class Store:
    def __init__(self, path: Path):
        self.path = path
        self.data = json.loads(path.read_text("utf-8")) if path.exists() else {}
        self.glob = self.data.pop("__global__", {})  # настройки бота целиком (например, статус)

    def cfg(self, guild_id: int) -> dict:
        c = self.data.setdefault(str(guild_id), {})
        for k, v in DEFAULTS.items():
            c.setdefault(k, copy.deepcopy(v))
        for a, _ in ACTIONS:
            acc = c["access"].setdefault(a, {"users": [], "roles": []})
            acc.setdefault("users", [])
            acc.setdefault("roles", [])
        for k, v in DEFAULTS["freeze"].items():
            c["freeze"].setdefault(k, copy.deepcopy(v))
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
        tmp.write_text(json.dumps({**self.data, "__global__": self.glob}, ensure_ascii=False, indent=2), "utf-8")
        tmp.replace(self.path)


# ───────────────────────────── вспомогательное ─────────────────────────────
def in_access(member: discord.Member, acc: dict) -> bool:
    """Указан ли участник в списке доступа лично или через роль."""
    return member.id in acc["users"] or any(r.id in acc["roles"] for r in member.roles)


def is_creator(user) -> bool:
    """Создатель бота (владелец приложения в Discord Developer Portal) — не ограничен ничем и нигде."""
    return user.id in bot.creator_ids


def privileged(member: discord.Member, cfg: dict) -> bool:
    """Без ограничений: создатель бота везде; владелец сервера — пока включён его иммунитет."""
    if is_creator(member):
        return True
    return bool(cfg["owner_immunity"]) and member.id == member.guild.owner_id


def frozen(cfg: dict) -> bool:
    return bool(cfg["freeze"]["enabled"])


def freeze_hint(cfg: dict) -> str:
    return ("\n🔒 Сейчас включён режим заморозки: обычные администраторы также ограничены. "
            "Исключения — создатель бота, владелец сервера с включённым иммунитетом и участники "
            "с необходимым отдельно выданным доступом.") if frozen(cfg) else ""


def can_edit_ann_settings(member: discord.Member, cfg: dict) -> bool:
    """Повторная проверка отложенных UI-действий /ann: при заморозке обычные администраторы ограничены."""
    return privileged(member, cfg) or (not frozen(cfg) and is_manager(member))


def has_access(member: discord.Member, cfg: dict, action: str) -> bool:
    """Создатель и владелец (с иммунитетом) могут всё. Иначе: администраторы — всё, остальные — по спискам;
    при заморозке — только по спискам."""
    if privileged(member, cfg):
        return True
    explicit = in_access(member, cfg["access"][action])
    if frozen(cfg):
        return explicit
    return member.guild_permissions.administrator or explicit


def is_freeze_controller(member: discord.Member, cfg: dict) -> bool:
    """Создатель, владелец сервера (с иммунитетом) и те, кого добавили командой /freeze control."""
    return privileged(member, cfg) or in_access(member, cfg["freeze"]["control"])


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
            f"🚫 У вас нет доступа к действию: **{ACTION_LABELS[action]}**.{freeze_hint(cfg)}", ephemeral=True)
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
        self.creator_ids: set[int] = set()
        self.started_at = time.time()

    async def load_creator(self):
        """Создатель — владелец приложения (для команды разработчиков — владелец команды). + CREATOR_IDS из окружения."""
        ids: set[int] = set()
        try:
            info = await self.application_info()
            ids.add(info.team.owner_id if info.team else info.owner.id)
        except Exception:
            log.exception("Не удалось определить создателя бота через Discord API")
        for part in os.getenv("CREATOR_IDS", "").replace(";", ",").split(","):
            if part.strip().isdigit():
                ids.add(int(part.strip()))
        self.creator_ids = ids
        log.info("Создатель бота: %s", ", ".join(map(str, ids)) or "не определён")

    async def setup_hook(self):
        await self.load_creator()
        self.tree.add_command(ann)
        self.tree.add_command(rg)
        self.tree.add_command(fz)
        self.tree.add_command(cg)
        self.add_view(PanelView())  # кнопки панели работают на любом сообщении панели
        log.info("Версия бота: %s. /ann: %s. /roster: %s. /freeze: %s. /creator: %s", BOT_VERSION,
                 ", ".join(c.name for c in ann.commands), ", ".join(c.name for c in rg.commands),
                 ", ".join(c.name for c in fz.commands), ", ".join(c.name for c in cg.commands))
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
        presence_loop.start()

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


def deny_text(action: str, cfg: Optional[dict] = None) -> str:
    return f"🚫 У вас нет доступа к действию: **{ACTION_LABELS[action]}**.{freeze_hint(cfg) if cfg else ''}"


class ConfirmAnnounceView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=60)

    @discord.ui.button(label="Да, отправить сейчас", emoji="✅", style=discord.ButtonStyle.success)
    async def yes(self, interaction: discord.Interaction, button: discord.ui.Button):
        cfg = bot.store.cfg(interaction.guild_id)
        if not has_access(interaction.user, cfg, "send_announce"):
            return await interaction.response.edit_message(content=deny_text("send_announce", cfg), view=None)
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
            return await interaction.response.send_message(deny_text("send_collect", cfg), ephemeral=True)
        await interaction.response.defer(ephemeral=True)
        await interaction.followup.send(await do_send_collect(interaction.guild, cfg), ephemeral=True)

    @discord.ui.button(label="Отправить объявление", emoji="📣",
                       style=discord.ButtonStyle.danger, custom_id="panel:announce")
    async def announce_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        cfg = bot.store.cfg(interaction.guild_id)
        if not has_access(interaction.user, cfg, "send_announce"):
            return await interaction.response.send_message(deny_text("send_announce", cfg), ephemeral=True)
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
    fr = cfg["freeze"]
    creators = " ".join(f"<@{c}>" for c in sorted(bot.creator_ids)) or "не определён"
    e.add_field(
        name="👑 Привилегии",
        value=(f"Создатель бота: {creators} — без ограничений\n"
               f"Иммунитет владельца сервера: **{'включён' if cfg['owner_immunity'] else 'выключен'}**"),
        inline=False)
    e.add_field(
        name="🔒 Режим заморозки",
        value=(f"**ВКЛЮЧЁН** с <t:{fr['since']}:F> (<@{fr['by']}>)" + (f"\nПричина: {fr['reason']}" if fr["reason"] else "")
               if fr["enabled"] else "выключен"),
        inline=False)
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

    rs = cfg["rosters"]
    rtxt = "\n".join(
        f"• {r['name']} — {sum(len(x['entries']) for x in r['sections'])} чел."
        f"{' · 📌 опубликован' if r['message_id'] else ''}" for r in rs.values()) or "нет (создайте: /roster create)"
    e.add_field(name="📚 Списки составов", value=rtxt[:1024], inline=False)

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
FREEZE_OPEN_ANN = {"status", "preview", "resync"}   # просмотр и диагностика — доступны управляющим и при заморозке
ACCESS_LIST_ANN = {"send_collect", "send_announce"}  # проверяются по спискам доступа внутри самих команд


class AnnGroup(app_commands.Group):
    """Команды /ann видны всем, но выполнить их могут:
    • создатель бота и владелец сервера (с иммунитетом) — всегда;
    • участники с правом «Управление сервером» — в обычном режиме;
    • при заморозке — только «контролёры» (/freeze control), а управляющим остаются просмотр и диагностика.
    Исключение: send_collect / send_announce проверяются по спискам доступа."""

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        cfg = bot.store.cfg(interaction.guild_id)
        user = interaction.user
        name = interaction.command.name if interaction.command else ""
        if name in ACCESS_LIST_ANN or privileged(user, cfg):
            return True
        if frozen(cfg):
            ok = is_freeze_controller(user, cfg) or (is_manager(user) and name in FREEZE_OPEN_ANN)
            owners = "владельцу сервера (если иммунитет включён)" if cfg["owner_immunity"] else ""
            text = ("🔒 Включён режим заморозки: настройки бота доступны создателю бота, "
                    f"{owners + ' и ' if owners else ''}контролёрам из `/freeze control`. "
                    "Для отдельных действий также учитываются выданные списки доступа.")
        else:
            ok = is_manager(user)
            text = "🚫 Команды настройки доступны только участникам с правом «Управление сервером»."
        if not ok:
            await interaction.response.send_message(text, ephemeral=True)
        return ok


ann = AnnGroup(
    name="ann",
    description="Настройка бота объявлений",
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
        if not can_edit_ann_settings(interaction.user, cfg):
            return await interaction.response.send_message(
                "🚫 Изменять настройки расписания сейчас нельзя." + freeze_hint(cfg), ephemeral=True)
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
        cfg = bot.store.cfg(i.guild_id)
        if not can_edit_ann_settings(i.user, cfg):
            return await i.response.send_message(
                "🚫 Изменять оформление объявления сейчас нельзя." + freeze_hint(cfg), ephemeral=True)
        colour, image = str(self.colour).strip(), str(self.image).strip()
        if colour and not _hex_ok(colour):
            return await i.response.send_message("❌ Цвет должен быть в формате #RRGGBB.", ephemeral=True)
        if image and not image.startswith(("http://", "https://")):
            return await i.response.send_message("❌ Ссылка на картинку должна начинаться с http(s)://", ephemeral=True)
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
        if not can_edit_ann_settings(i.user, cfg):
            return await i.response.send_message(
                "🚫 Изменять тексты условий сейчас нельзя." + freeze_hint(cfg), ephemeral=True)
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
        return await i.response.send_message(deny_text("send_collect", cfg), ephemeral=True)
    await i.response.defer(ephemeral=True)
    await i.followup.send(await do_send_collect(i.guild, cfg, force), ephemeral=True)


@ann.command(name="send_announce", description="Досрочно отправить объявление")
async def cmd_send_announce(i: discord.Interaction):
    cfg = bot.store.cfg(i.guild_id)
    if not has_access(i.user, cfg, "send_announce"):
        return await i.response.send_message(deny_text("send_announce", cfg), ephemeral=True)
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


# ───────────────────────────── списки составов (/roster) ─────────────────────────────
# Несколько именованных списков. Каждый состоит из секций («Руководство», «Ответственные 8-7»…),
# в секциях — участники с должностью перед именем, рангом после имени и пометкой.
# Список публикуется embed-сообщением в канал и автоматически обновляется при любых изменениях.
ROSTER_ACTIONS = {
    "edit": "Вносить и менять список",
    "publish": "Публиковать список в канал",
}
MAX_ROSTERS = 25
MAX_SECTIONS = 15
MAX_ENTRIES = 150
EMBED_SAFE_LEN = 5900   # лимит Discord на одно сообщение — 6000 символов во всех embed


class RosterError(Exception):
    pass


def new_roster(name: str) -> dict:
    return {
        "name": name, "title": name, "intro": "", "outro": "", "colour": "#F1C40F", "footer": "",
        "channel_id": None, "message_id": None, "next_section": 1, "sections": [],
        "access": {a: {"users": [], "roles": []} for a in ROSTER_ACTIONS},
    }


def slugify(name: str, taken) -> str:
    base = "".join(ch if ch.isalnum() else "-" for ch in name.lower()).strip("-")
    base = "-".join(x for x in base.split("-") if x)[:40] or "list"
    key, n = base, 2
    while key in taken:
        key, n = f"{base}-{n}", n + 1
    return key


def get_roster(cfg: dict, text: Optional[str]):
    if not text:
        return None, None
    if text in cfg["rosters"]:
        return text, cfg["rosters"][text]
    low = text.strip().lower()
    for k, r in cfg["rosters"].items():
        if r["name"].lower() == low:
            return k, r
    return None, None


def find_section(r: dict, text: Optional[str]) -> Optional[dict]:
    if not text:
        return None
    for sec in r["sections"]:
        if sec["id"] == text:
            return sec
    low = text.strip().lower()
    for sec in r["sections"]:
        if sec["title"].lower() == low:
            return sec
    return None


def find_entry(r: dict, user_id: int):
    for sec in r["sections"]:
        for ent in sec["entries"]:
            if ent["user"] == user_id:
                return sec, ent
    return None, None


def is_manager(member: discord.Member) -> bool:
    p = member.guild_permissions
    return p.administrator or p.manage_guild


def can_manage_rosters(member: discord.Member, cfg: dict) -> bool:
    """Создание/удаление/оформление списков и выдача доступа. При заморозке — только по списку /roster manage_access."""
    if privileged(member, cfg):
        return True
    if frozen(cfg):
        return in_access(member, cfg["freeze"]["roster_manage"])
    return is_manager(member)


def roster_access_ok(member: discord.Member, cfg: dict, r: dict, action: str) -> bool:
    """Обычно: управляющие могут всё, остальные — по спискам списка. При заморозке — только по спискам.
    Создатель бота и владелец сервера (с иммунитетом) не ограничены никогда."""
    if privileged(member, cfg):
        return True
    explicit = in_access(member, r["access"][action])
    if frozen(cfg):
        return explicit
    return is_manager(member) or explicit


def roster_can_view(member: discord.Member, cfg: dict, r: dict) -> bool:
    return roster_access_ok(member, cfg, r, "edit") or roster_access_ok(member, cfg, r, "publish")


def entry_line(ent: dict) -> str:
    out = f"**{ent['role']}:** " if ent.get("role") else ""
    out += f"<@{ent['user']}>"
    if ent.get("rank"):
        out += f" — {ent['rank']}"
    if ent.get("note"):
        out += f" `{ent['note']}`"
    return out


def render_roster(r: dict) -> discord.Embed:
    try:
        colour = discord.Colour(int(r["colour"].lstrip("#"), 16))
    except (ValueError, AttributeError):
        colour = discord.Colour(0xF1C40F)
    e = discord.Embed(title=r["title"] or r["name"], description=r["intro"] or None,
                      colour=colour, timestamp=discord.utils.utcnow())
    for sec in r["sections"]:
        lines = [entry_line(x) for x in sec["entries"]] or ["—"]
        chunks, cur = [], ""
        for ln in lines:
            if cur and len(cur) + len(ln) + 1 > 1024:
                chunks.append(cur)
                cur = ""
            cur += ("\n" if cur else "") + ln
        chunks.append(cur)
        for n, chunk in enumerate(chunks):
            e.add_field(name=sec["title"] if n == 0 else f"{sec['title']} (прод.)", value=chunk, inline=False)
    if r["outro"]:
        e.add_field(name="\u200b", value=r["outro"][:1024], inline=False)
    if r["footer"]:
        e.set_footer(text=r["footer"])
    return e


def commit_roster(cfg: dict, key: str, new: dict):
    """Проверяет, что список помещается в одно сообщение, и только потом сохраняет."""
    emb = render_roster(new)
    if len(emb.fields) > 25 or len(emb) > EMBED_SAFE_LEN:
        raise RosterError("Список не помещается в одно сообщение Discord (лимит — 6000 символов и 25 блоков). "
                          "Сократите тексты, уберите записи или разделите на два списка.")
    cfg["rosters"][key] = new
    bot.store.save()


async def roster_message(guild: discord.Guild, r: dict):
    if not (r["channel_id"] and r["message_id"]):
        return None
    ch = guild.get_channel_or_thread(r["channel_id"])
    return ch.get_partial_message(r["message_id"]) if ch else None


def roster_link(guild_id: int, r: dict) -> str:
    return f"https://discord.com/channels/{guild_id}/{r['channel_id']}/{r['message_id']}"


async def refresh_roster(guild: discord.Guild, cfg: dict, key: str) -> str:
    """Обновляет опубликованное сообщение списка. Возвращает строку-статус для ответа."""
    r = cfg["rosters"][key]
    if not r["message_id"]:
        return ""
    pm = await roster_message(guild, r)
    try:
        if pm is None:
            raise discord.NotFound(None, "канал недоступен")  # type: ignore[arg-type]
        await pm.edit(embed=render_roster(r), content=None)
        return f"📌 Сообщение в <#{r['channel_id']}> обновлено."
    except discord.NotFound:
        r["message_id"] = None
        bot.store.save()
        return "⚠️ Опубликованное сообщение не найдено (удалено). Опубликуйте список заново: `/roster publish`."
    except discord.HTTPException as e:
        return f"⚠️ Не удалось обновить сообщение: {e}"


async def publish_roster(guild: discord.Guild, cfg: dict, key: str,
                         channel: Optional[discord.TextChannel], resend: bool) -> str:
    r = cfg["rosters"][key]
    ch = channel or guild.get_channel_or_thread(r["channel_id"] or 0)
    if ch is None:
        raise RosterError("Укажите канал: параметр `channel`.")
    embed = render_roster(r)
    nomention = discord.AllowedMentions.none()
    if r["message_id"] and r["channel_id"] == ch.id and not resend:
        pm = await roster_message(guild, r)
        try:
            await pm.edit(embed=embed, content=None)
            return f"📌 Список уже опубликован, сообщение обновлено: {roster_link(guild.id, r)}"
        except discord.NotFound:
            r["message_id"] = None
    if r["message_id"]:  # переносим в другой канал / отправляем заново — старое сообщение убираем
        pm = await roster_message(guild, r)
        try:
            if pm:
                await pm.delete()
        except discord.HTTPException:
            pass
    msg = await ch.send(embed=embed, allowed_mentions=nomention)
    r["channel_id"], r["message_id"] = ch.id, msg.id
    bot.store.save()
    return f"✅ Список опубликован: {msg.jump_url}\nДальше он обновляется автоматически."


def manager_only(i: discord.Interaction) -> Optional[str]:
    cfg = bot.store.cfg(i.guild_id)
    if can_manage_rosters(i.user, cfg):
        return None
    if frozen(cfg):
        return ("🔒 Включён режим заморозки: создавать, оформлять и удалять списки и выдавать к ним доступ могут "
                "только те, кому это разрешено командой `/roster manage_access`.")
    return "🚫 Это действие доступно только администраторам и участникам с правом «Управление сервером»."


async def roster_ac(i: discord.Interaction, current: str) -> list[app_commands.Choice[str]]:
    cfg = bot.store.cfg(i.guild_id)
    q = current.lower().strip()
    return [app_commands.Choice(name=r["name"][:100], value=k)
            for k, r in cfg["rosters"].items() if q in r["name"].lower()][:25]


async def section_ac(i: discord.Interaction, current: str) -> list[app_commands.Choice[str]]:
    cfg = bot.store.cfg(i.guild_id)
    _, r = get_roster(cfg, getattr(i.namespace, "roster", None))
    if not r:
        return []
    q = current.lower().strip()
    return [app_commands.Choice(name=sec["title"][:100], value=sec["id"])
            for sec in r["sections"] if q in sec["title"].lower()][:25]


async def roster_flow(i: discord.Interaction, roster_text: str, action: str, mutator, view_only: bool = False):
    """Общий путь изменения списка: права -> копия -> изменение -> проверка размера -> сохранение -> обновление сообщения."""
    cfg = bot.store.cfg(i.guild_id)
    key, r = get_roster(cfg, roster_text)
    if not r:
        return await i.response.send_message("❌ Список не найден. Выберите его из подсказок.", ephemeral=True)
    if not roster_access_ok(i.user, cfg, r, action):
        return await i.response.send_message(f"🚫 У вас нет доступа к действию: **{ROSTER_ACTIONS[action]}**.{freeze_hint(cfg)}",
                                             ephemeral=True)
    await i.response.defer(ephemeral=True)
    try:
        new = copy.deepcopy(r)
        text = mutator(new)
        commit_roster(cfg, key, new)
    except RosterError as e:
        return await i.followup.send(f"❌ {e}", ephemeral=True)
    status = await refresh_roster(i.guild, cfg, key)
    await i.followup.send(f"{text}\n{status}".strip(), ephemeral=True,
                          allowed_mentions=discord.AllowedMentions.none())


class ConfirmView(discord.ui.View):
    def __init__(self, user_id: int, action):
        super().__init__(timeout=60)
        self.user_id, self.action = user_id, action

    @discord.ui.button(label="Да, подтверждаю", emoji="✅", style=discord.ButtonStyle.danger)
    async def yes(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id != self.user_id:
            return await interaction.response.send_message("Это подтверждение не для вас.", ephemeral=True)
        cfg = bot.store.cfg(interaction.guild_id)
        if not can_manage_rosters(interaction.user, cfg):
            return await interaction.response.edit_message(
                content=("🚫 Право на управление списками больше недоступно." + freeze_hint(cfg)), view=None)
        await interaction.response.edit_message(content="⏳ Выполняю…", view=None)
        await interaction.edit_original_response(content=await self.action())

    @discord.ui.button(label="Отмена", style=discord.ButtonStyle.secondary)
    async def no(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.edit_message(content="Отменено.", view=None)


rg = app_commands.Group(name="roster", description="Списки составов", guild_only=True)

TXT = app_commands.Range[str, 1, 40]


def _clean(v: Optional[str]) -> Optional[str]:
    return v.strip() if v else v


@rg.command(name="create", description="Создать новый список (для администраторов)")
@app_commands.describe(name="Название списка, например «Состав Крайма»")
async def cmd_r_create(i: discord.Interaction, name: app_commands.Range[str, 1, 50]):
    if (err := manager_only(i)):
        return await i.response.send_message(err, ephemeral=True)
    cfg = bot.store.cfg(i.guild_id)
    if len(cfg["rosters"]) >= MAX_ROSTERS:
        return await i.response.send_message(f"❌ Максимум списков: {MAX_ROSTERS}.", ephemeral=True)
    if get_roster(cfg, name)[1]:
        return await i.response.send_message("❌ Список с таким названием уже есть.", ephemeral=True)
    key = slugify(name, cfg["rosters"])
    cfg["rosters"][key] = new_roster(name.strip())
    bot.store.save()
    await i.response.send_message(
        f"✅ Список **{name.strip()}** создан.\nДальше: `/roster section_add` (секции), `/roster add` (участники), "
        "`/roster access` (кто может вносить и публиковать), `/roster publish` (отправить в канал).", ephemeral=True)


@rg.command(name="delete", description="Удалить список вместе с опубликованным сообщением (для администраторов)")
@app_commands.autocomplete(roster=roster_ac)
async def cmd_r_delete(i: discord.Interaction, roster: str):
    if (err := manager_only(i)):
        return await i.response.send_message(err, ephemeral=True)
    cfg = bot.store.cfg(i.guild_id)
    key, r = get_roster(cfg, roster)
    if not r:
        return await i.response.send_message("❌ Список не найден.", ephemeral=True)

    async def do():
        cur = cfg["rosters"].pop(key, None)
        bot.store.save()
        if cur and cur["message_id"]:
            try:
                pm = await roster_message(i.guild, cur)
                if pm:
                    await pm.delete()
            except discord.HTTPException:
                pass
        return f"✅ Список **{r['name']}** удалён."
    total = sum(len(x["entries"]) for x in r["sections"])
    await i.response.send_message(
        f"Удалить список **{r['name']}** ({total} записей){' и его сообщение в канале' if r['message_id'] else ''}? "
        "Это нельзя отменить.", view=ConfirmView(i.user.id, do), ephemeral=True)


@rg.command(name="list", description="Показать все списки")
async def cmd_r_list(i: discord.Interaction):
    cfg = bot.store.cfg(i.guild_id)
    rows = []
    for k, r in cfg["rosters"].items():
        if not roster_can_view(i.user, cfg, r):
            continue
        total = sum(len(x["entries"]) for x in r["sections"])
        pub = f"[📌 опубликован]({roster_link(i.guild_id, r)})" if r["message_id"] else "не опубликован"
        rows.append(f"**{r['name']}** — секций: {len(r['sections'])}, записей: {total}, {pub}")
    await i.response.send_message("\n".join(rows) or "Нет доступных вам списков.", ephemeral=True,
                                  allowed_mentions=discord.AllowedMentions.none())


@rg.command(name="info", description="Подробности списка: секции, канал, кто имеет доступ")
@app_commands.autocomplete(roster=roster_ac)
async def cmd_r_info(i: discord.Interaction, roster: str):
    cfg = bot.store.cfg(i.guild_id)
    key, r = get_roster(cfg, roster)
    if not r:
        return await i.response.send_message("❌ Список не найден.", ephemeral=True)
    if not roster_can_view(i.user, cfg, r):
        return await i.response.send_message("🚫 У вас нет доступа к этому списку.", ephemeral=True)
    e = discord.Embed(title=f"📚 {r['name']}", colour=discord.Colour.blurple())
    secs = "\n".join(f"• {x['title']} — {len(x['entries'])} чел." for x in r["sections"]) or "нет секций"
    e.add_field(name="Секции", value=secs[:1024], inline=False)
    e.add_field(name="Публикация",
                value=(f"[Сообщение]({roster_link(i.guild_id, r)}) в <#{r['channel_id']}>" if r["message_id"]
                       else "не опубликован"), inline=False)
    for a, label in ROSTER_ACTIONS.items():
        e.add_field(name=f"🔐 {label}", value=format_access(r["access"][a])[:1024], inline=False)
    e.set_footer(text="Управляющие (Администратор / Управление сервером) имеют доступ ко всему.")
    await i.response.send_message(embed=e, ephemeral=True)


@rg.command(name="preview", description="Показать, как выглядит список (только вам)")
@app_commands.autocomplete(roster=roster_ac)
async def cmd_r_preview(i: discord.Interaction, roster: str):
    cfg = bot.store.cfg(i.guild_id)
    _, r = get_roster(cfg, roster)
    if not r:
        return await i.response.send_message("❌ Список не найден.", ephemeral=True)
    if not roster_can_view(i.user, cfg, r):
        return await i.response.send_message("🚫 У вас нет доступа к этому списку.", ephemeral=True)
    await i.response.send_message(embed=render_roster(r), ephemeral=True)


class RosterStyleModal(discord.ui.Modal, title="Оформление списка"):
    r_title = discord.ui.TextInput(label="Заголовок", max_length=256, required=False)
    intro = discord.ui.TextInput(label="Текст над списком", style=discord.TextStyle.paragraph,
                                 max_length=2000, required=False)
    outro = discord.ui.TextInput(label="Текст под списком", style=discord.TextStyle.paragraph,
                                 max_length=1000, required=False)
    colour = discord.ui.TextInput(label="Цвет полосы (HEX, например #F1C40F)", max_length=7, required=False)
    footer = discord.ui.TextInput(label="Подпись внизу", max_length=200, required=False)

    def __init__(self, key: str, r: dict):
        super().__init__()
        self.key = key
        self.r_title.default, self.intro.default, self.outro.default = r["title"], r["intro"], r["outro"]
        self.colour.default, self.footer.default = r["colour"], r["footer"]

    async def on_submit(self, i: discord.Interaction):
        cfg = bot.store.cfg(i.guild_id)
        if not can_manage_rosters(i.user, cfg):
            return await i.response.send_message(
                "🚫 Сейчас у вас нет доступа к оформлению списков." + freeze_hint(cfg), ephemeral=True)
        r = cfg["rosters"].get(self.key)
        if not r:
            return await i.response.send_message("❌ Список уже удалён.", ephemeral=True)
        colour = str(self.colour).strip()
        if colour and not _hex_ok(colour):
            return await i.response.send_message("❌ Цвет должен быть в формате #RRGGBB.", ephemeral=True)
        await i.response.defer(ephemeral=True)
        new = copy.deepcopy(r)
        new["title"], new["intro"], new["outro"] = str(self.r_title).strip(), str(self.intro).strip(), str(self.outro).strip()
        new["colour"] = ("#" + colour.lstrip("#").upper()) if colour else "#F1C40F"
        new["footer"] = str(self.footer).strip()
        try:
            commit_roster(cfg, self.key, new)
        except RosterError as e:
            return await i.followup.send(f"❌ {e}", ephemeral=True)
        status = await refresh_roster(i.guild, cfg, self.key)
        await i.followup.send(f"✅ Оформление сохранено.\n{status}".strip(), ephemeral=True)


@rg.command(name="style", description="Оформление: заголовок, текст над/под списком, цвет, подпись")
@app_commands.autocomplete(roster=roster_ac)
async def cmd_r_style(i: discord.Interaction, roster: str):
    if (err := manager_only(i)):
        return await i.response.send_message(err, ephemeral=True)
    key, r = get_roster(bot.store.cfg(i.guild_id), roster)
    if not r:
        return await i.response.send_message("❌ Список не найден.", ephemeral=True)
    await i.response.send_modal(RosterStyleModal(key, r))


@rg.command(name="access", description="Доступ к списку: кто может вносить данные и публиковать (для администраторов)")
@app_commands.describe(roster="Список", action="Действие", target="Пользователь или роль",
                       enabled="Да — выдать доступ, нет — забрать")
@app_commands.choices(action=[app_commands.Choice(name=l, value=a) for a, l in ROSTER_ACTIONS.items()])
@app_commands.autocomplete(roster=roster_ac)
async def cmd_r_access(i: discord.Interaction, roster: str, action: app_commands.Choice[str],
                       target: Union[discord.Member, discord.Role], enabled: bool = True):
    if (err := manager_only(i)):
        return await i.response.send_message(err, ephemeral=True)
    cfg = bot.store.cfg(i.guild_id)
    key, r = get_roster(cfg, roster)
    if not r:
        return await i.response.send_message("❌ Список не найден.", ephemeral=True)
    acc = r["access"][action.value]
    lst = acc["roles"] if isinstance(target, discord.Role) else acc["users"]
    if enabled and target.id not in lst:
        lst.append(target.id)
    if not enabled and target.id in lst:
        lst.remove(target.id)
    bot.store.save()
    await i.response.send_message(
        f"✅ **{r['name']}** · {action.name}\n{target.mention}: {'доступ выдан' if enabled else 'доступ убран'}\n"
        f"Сейчас имеют доступ: {format_access(acc)}", ephemeral=True,
        allowed_mentions=discord.AllowedMentions.none())


@rg.command(name="manage_access", description="Кто может создавать, оформлять и удалять списки при заморозке")
@app_commands.describe(target="Пользователь или роль", enabled="Да — выдать доступ, нет — забрать")
async def cmd_r_manage_access(i: discord.Interaction, target: Union[discord.Member, discord.Role],
                              enabled: bool = True):
    if (err := manager_only(i)):
        return await i.response.send_message(err, ephemeral=True)
    cfg = bot.store.cfg(i.guild_id)
    acc = cfg["freeze"]["roster_manage"]
    lst = acc["roles"] if isinstance(target, discord.Role) else acc["users"]
    if enabled and target.id not in lst:
        lst.append(target.id)
    if not enabled and target.id in lst:
        lst.remove(target.id)
    bot.store.save()
    await i.response.send_message(
        f"✅ {target.mention}: {'доступ выдан' if enabled else 'доступ убран'}.\n"
        f"Управление списками при заморозке: {format_explicit(acc)}\n"
        "ℹ️ В обычном режиме это право есть у администраторов и «Управление сервером», список нужен только на время "
        "заморозки.", ephemeral=True, allowed_mentions=discord.AllowedMentions.none())


@rg.command(name="section_add", description="Добавить секцию (например «Руководство», «Ответственные 8-7»)")
@app_commands.describe(title="Название секции", place="Место среди секций (номер), по умолчанию — в конец")
@app_commands.autocomplete(roster=roster_ac)
async def cmd_r_section_add(i: discord.Interaction, roster: str, title: app_commands.Range[str, 1, 100],
                            place: Optional[app_commands.Range[int, 1, 15]] = None):
    def m(r):
        if len(r["sections"]) >= MAX_SECTIONS:
            raise RosterError(f"Максимум секций в списке: {MAX_SECTIONS}.")
        if find_section(r, title):
            raise RosterError("Секция с таким названием уже есть.")
        sec = {"id": f"s{r['next_section']}", "title": title.strip(), "entries": []}
        r["next_section"] += 1
        if place:
            r["sections"].insert(place - 1, sec)
        else:
            r["sections"].append(sec)
        return f"✅ Секция «{sec['title']}» добавлена."
    await roster_flow(i, roster, "edit", m)


@rg.command(name="section_rename", description="Переименовать секцию")
@app_commands.autocomplete(roster=roster_ac, section=section_ac)
async def cmd_r_section_rename(i: discord.Interaction, roster: str, section: str,
                               new_title: app_commands.Range[str, 1, 100]):
    def m(r):
        sec = find_section(r, section)
        if not sec:
            raise RosterError("Секция не найдена. Выберите её из подсказок.")
        other = find_section(r, new_title)
        if other and other is not sec:
            raise RosterError("Секция с таким названием уже есть.")
        old, sec["title"] = sec["title"], new_title.strip()
        return f"✅ «{old}» → «{sec['title']}»."
    await roster_flow(i, roster, "edit", m)


@rg.command(name="section_remove", description="Удалить секцию")
@app_commands.describe(force="Удалить, даже если в секции есть участники")
@app_commands.autocomplete(roster=roster_ac, section=section_ac)
async def cmd_r_section_remove(i: discord.Interaction, roster: str, section: str, force: bool = False):
    def m(r):
        sec = find_section(r, section)
        if not sec:
            raise RosterError("Секция не найдена. Выберите её из подсказок.")
        if sec["entries"] and not force:
            raise RosterError(f"В секции «{sec['title']}» {len(sec['entries'])} записей. "
                              "Чтобы удалить вместе с ними, укажите `force: True`.")
        r["sections"].remove(sec)
        return f"✅ Секция «{sec['title']}» удалена."
    await roster_flow(i, roster, "edit", m)


@rg.command(name="add", description="Добавить участника в секцию списка")
@app_commands.describe(section="Секция", user="Участник",
                       prefix="Должность перед именем, например «Куратор»",
                       rank="Ранг/число после имени, например «8»",
                       note="Пометка в рамке, например «Recrut»",
                       place="Место в секции (номер), по умолчанию — в конец")
@app_commands.autocomplete(roster=roster_ac, section=section_ac)
async def cmd_r_add(i: discord.Interaction, roster: str, section: str, user: discord.Member,
                    prefix: Optional[TXT] = None, rank: Optional[TXT] = None, note: Optional[TXT] = None,
                    place: Optional[app_commands.Range[int, 1, 150]] = None):
    def m(r):
        sec = find_section(r, section)
        if not sec:
            raise RosterError("Секция не найдена. Сначала создайте её: `/roster section_add`, "
                              "затем выберите секцию из подсказок.")
        exist_sec, _ = find_entry(r, user.id)
        if exist_sec:
            raise RosterError(f"{user.mention} уже в списке (секция «{exist_sec['title']}»). "
                              "Изменить запись: `/roster edit`.")
        if sum(len(x["entries"]) for x in r["sections"]) >= MAX_ENTRIES:
            raise RosterError(f"Максимум записей в списке: {MAX_ENTRIES}.")
        ent = {"user": user.id, "role": _clean(prefix) or "", "rank": _clean(rank) or "", "note": _clean(note) or ""}
        if place:
            sec["entries"].insert(place - 1, ent)
        else:
            sec["entries"].append(ent)
        return f"✅ {user.mention} добавлен в «{sec['title']}»."
    await roster_flow(i, roster, "edit", m)


@rg.command(name="edit", description="Изменить запись участника (пустые поля не меняются, «-» очищает)")
@app_commands.describe(user="Участник", section="Перенести в другую секцию",
                       prefix="Должность перед именем («-» — убрать)", rank="Ранг после имени («-» — убрать)",
                       note="Пометка в рамке («-» — убрать)", place="Новое место в секции (номер)")
@app_commands.autocomplete(roster=roster_ac, section=section_ac)
async def cmd_r_edit(i: discord.Interaction, roster: str, user: discord.Member, section: Optional[str] = None,
                     prefix: Optional[TXT] = None, rank: Optional[TXT] = None, note: Optional[TXT] = None,
                     place: Optional[app_commands.Range[int, 1, 150]] = None):
    def m(r):
        cur_sec, ent = find_entry(r, user.id)
        if not ent:
            raise RosterError(f"{user.mention} нет в этом списке. Добавить: `/roster add`.")
        target = cur_sec
        if section:
            target = find_section(r, section)
            if not target:
                raise RosterError("Секция не найдена. Выберите её из подсказок.")
        for field, val in (("role", prefix), ("rank", rank), ("note", note)):
            if val is not None:
                ent[field] = "" if val.strip() == "-" else val.strip()
        if target is not cur_sec or place:  # перенос в другую секцию или смена места
            cur_sec["entries"].remove(ent)
            if place:
                target["entries"].insert(place - 1, ent)
            else:
                target["entries"].append(ent)
        return f"✅ Запись {user.mention} обновлена (секция «{target['title']}»)."
    await roster_flow(i, roster, "edit", m)


@rg.command(name="remove", description="Убрать участника из списка")
@app_commands.autocomplete(roster=roster_ac)
async def cmd_r_remove(i: discord.Interaction, roster: str, user: discord.Member):
    def m(r):
        sec, ent = find_entry(r, user.id)
        if not ent:
            raise RosterError(f"{user.mention} нет в этом списке.")
        sec["entries"].remove(ent)
        return f"✅ {user.mention} убран из «{sec['title']}»."
    await roster_flow(i, roster, "edit", m)


@rg.command(name="publish", description="Отправить список в канал (дальше он обновляется автоматически)")
@app_commands.describe(channel="Канал (если не указан — тот, куда список публиковался ранее)",
                       resend="Отправить новое сообщение вместо обновления существующего")
@app_commands.autocomplete(roster=roster_ac)
async def cmd_r_publish(i: discord.Interaction, roster: str, channel: Optional[discord.TextChannel] = None,
                        resend: bool = False):
    cfg = bot.store.cfg(i.guild_id)
    key, r = get_roster(cfg, roster)
    if not r:
        return await i.response.send_message("❌ Список не найден. Выберите его из подсказок.", ephemeral=True)
    if not roster_access_ok(i.user, cfg, r, "publish"):
        return await i.response.send_message(f"🚫 У вас нет доступа к действию: **{ROSTER_ACTIONS['publish']}**.{freeze_hint(cfg)}",
                                             ephemeral=True)
    await i.response.defer(ephemeral=True)
    try:
        await i.followup.send(await publish_roster(i.guild, cfg, key, channel, resend), ephemeral=True)
    except RosterError as e:
        await i.followup.send(f"❌ {e}", ephemeral=True)
    except discord.Forbidden:
        await i.followup.send("❌ У бота нет прав в этом канале (нужны «Просмотр канала», «Отправка сообщений», "
                              "«Встраивание ссылок»).", ephemeral=True)
    except discord.HTTPException as e:
        await i.followup.send(f"❌ Не удалось отправить: {e}", ephemeral=True)


@rg.command(name="unpublish", description="Убрать опубликованное сообщение списка (сам список сохраняется)")
@app_commands.autocomplete(roster=roster_ac)
async def cmd_r_unpublish(i: discord.Interaction, roster: str):
    cfg = bot.store.cfg(i.guild_id)
    key, r = get_roster(cfg, roster)
    if not r:
        return await i.response.send_message("❌ Список не найден.", ephemeral=True)
    if not roster_access_ok(i.user, cfg, r, "publish"):
        return await i.response.send_message(f"🚫 У вас нет доступа к действию: **{ROSTER_ACTIONS['publish']}**.{freeze_hint(cfg)}",
                                             ephemeral=True)
    if not r["message_id"]:
        return await i.response.send_message("ℹ️ Список не опубликован.", ephemeral=True)
    await i.response.defer(ephemeral=True)
    try:
        pm = await roster_message(i.guild, r)
        if pm:
            await pm.delete()
    except discord.HTTPException:
        pass
    r["message_id"] = None
    bot.store.save()
    await i.followup.send("✅ Сообщение убрано. Список сохранён, опубликовать снова: `/roster publish`.", ephemeral=True)


# ───────────────────────────── режим заморозки (/freeze) ─────────────────────────────
# При заморозке обычные участники и администраторы ограничены. Исключения:
# создатель бота, владелец сервера при включённом иммунитете и явно выданные списки доступа.
# Включить заморозку может администратор; выключить — создатель, иммунный владелец или контролёр.
fz = app_commands.Group(name="freeze", description="Режим заморозки: запрет изменений для всех, кроме исключений",
                        guild_only=True)


def format_explicit(acc: dict) -> str:
    parts = [f"<@&{r}>" for r in acc["roles"]] + [f"<@{u}>" for u in acc["users"]]
    return " ".join(parts) if parts else "никто"


@fz.command(name="on", description="Включить заморозку: изменения только у тех, кому доступ выдан отдельно")
@app_commands.describe(reason="Причина (видна в статусе)")
async def cmd_fz_on(i: discord.Interaction, reason: Optional[app_commands.Range[str, 1, 200]] = None):
    cfg = bot.store.cfg(i.guild_id)
    controller = is_freeze_controller(i.user, cfg)
    if not (controller or i.user.guild_permissions.administrator):
        return await i.response.send_message("🚫 Включить заморозку могут администраторы и владелец сервера.",
                                             ephemeral=True)
    if frozen(cfg):
        return await i.response.send_message("ℹ️ Заморозка уже включена.", ephemeral=True)
    cfg["freeze"].update(enabled=True, by=i.user.id, since=int(datetime.now().timestamp()),
                         reason=(reason or "").strip())
    bot.store.save()
    note = "" if controller else ("\n⚠️ Вы не являетесь контролёром `/freeze control`, поэтому выключить "
                                  "заморозку самостоятельно не сможете.")
    await i.response.send_message(
        "🔒 **Заморозка включена.** Теперь изменения доступны только тем, кому доступ выдан отдельно. "
        "Плановые сбор и объявление по расписанию продолжают работать." + note, ephemeral=True)


@fz.command(name="off", description="Выключить заморозку (создатель, иммунный владелец и контролёры)")
async def cmd_fz_off(i: discord.Interaction):
    cfg = bot.store.cfg(i.guild_id)
    if not is_freeze_controller(i.user, cfg):
        return await i.response.send_message(
            "🚫 Выключить заморозку могут создатель бота, владелец сервера с включённым иммунитетом "
            "и те, кого добавили командой `/freeze control`.",
            ephemeral=True)
    if not frozen(cfg):
        return await i.response.send_message("ℹ️ Заморозка не включена.", ephemeral=True)
    cfg["freeze"].update(enabled=False, by=None, since=None, reason="")
    bot.store.save()
    await i.response.send_message("🔓 Заморозка выключена. Права вернулись в обычный режим.", ephemeral=True)


@fz.command(name="control", description="Кто может выключать заморозку и менять настройки при ней")
@app_commands.describe(target="Пользователь или роль", enabled="Да — добавить, нет — убрать")
async def cmd_fz_control(i: discord.Interaction, target: Union[discord.Member, discord.Role], enabled: bool = True):
    cfg = bot.store.cfg(i.guild_id)
    allowed = is_freeze_controller(i.user, cfg) or (not frozen(cfg) and i.user.guild_permissions.administrator)
    if not allowed:
        return await i.response.send_message(
            "🚫 Менять этот список могут создатель бота, владелец сервера с включённым иммунитетом, "
            "контролёры, а вне заморозки — ещё и администраторы.",
            ephemeral=True)
    acc = cfg["freeze"]["control"]
    lst = acc["roles"] if isinstance(target, discord.Role) else acc["users"]
    if enabled and target.id not in lst:
        lst.append(target.id)
    if not enabled and target.id in lst:
        lst.remove(target.id)
    bot.store.save()
    await i.response.send_message(
        f"✅ {target.mention}: {'добавлен' if enabled else 'убран'}.\nСейчас, кроме создателя бота и владельца сервера: "
        f"{format_explicit(acc)}", ephemeral=True, allowed_mentions=discord.AllowedMentions.none())


@fz.command(name="status", description="Состояние заморозки и все выданные исключения")
async def cmd_fz_status(i: discord.Interaction):
    cfg = bot.store.cfg(i.guild_id)
    if not (privileged(i.user, cfg) or is_manager(i.user) or is_freeze_controller(i.user, cfg)):
        return await i.response.send_message("🚫 Нужны права «Управление сервером» или доступ «контролёра».",
                                             ephemeral=True)
    fr = cfg["freeze"]
    if fr["enabled"]:
        head = f"🔒 **ВКЛЮЧЕНА** с <t:{fr['since']}:F> (<@{fr['by']}>)" + (f"\nПричина: {fr['reason']}" if fr["reason"] else "")
    else:
        head = "🔓 **Выключена.** Ниже — исключения, которые будут действовать при заморозке."
    e = discord.Embed(title="🔒 Режим заморозки", description=head,
                      colour=discord.Colour.red() if fr["enabled"] else discord.Colour.green())
    who = ("создатель бота, владелец сервера (<@%d>) и: " % i.guild.owner_id) if cfg["owner_immunity"] \
        else "создатель бота и: "
    e.add_field(name="Включать/выключать заморозку и менять настройки при ней",
                value=who + format_explicit(fr["control"]), inline=False)
    for action, label in ACTIONS:
        e.add_field(name=label, value=format_explicit(cfg["access"][action])[:1024], inline=False)
    e.add_field(name="Создание, оформление и удаление списков составов, выдача к ним доступа",
                value=format_explicit(fr["roster_manage"])[:1024], inline=False)
    rows = [f"**{r['name']}** · вносить: {format_explicit(r['access']['edit'])} · публиковать: "
            f"{format_explicit(r['access']['publish'])}" for r in cfg["rosters"].values()]
    e.add_field(name="Списки составов (доступ к каждому)", value="\n".join(rows)[:1024] or "списков нет", inline=False)
    e.set_footer(text="При заморозке доступ есть только у тех, кто назван выше. Администраторы — не исключение.")
    await i.response.send_message(embed=e, ephemeral=True, allowed_mentions=discord.AllowedMentions.none())


# ───────────────────────────── статус бота (Discord Activity / Presence) ─────────────────────────────
# Для bot-аккаунтов Discord поддерживает тип активности, имя/текст и URL для стрима.
# Полноценные RPC Rich Presence с картинками, кнопками, party и join-секретами требуют клиентского SDK/RPC,
# и не могут быть включены через обычный Discord bot token.
_presence_state = {"idx": 0, "t": 0.0, "applied": None}


def get_presence() -> dict:
    p = bot.store.glob.setdefault("presence", copy.deepcopy(PRESENCE_DEFAULT))
    for k, v in PRESENCE_DEFAULT.items():
        p.setdefault(k, copy.deepcopy(v))
    # Старый вариант «custom» не поддерживается бот-аккаунтами — безопасно переводим на watching.
    if p.get("type") not in PRESENCE_TYPES:
        p["type"] = "watching"
    if p.get("status") not in PRESENCE_STATUSES:
        p["status"] = PRESENCE_DEFAULT["status"]
    if not isinstance(p.get("texts"), list):
        p["texts"] = copy.deepcopy(PRESENCE_DEFAULT["texts"])
    p["texts"] = [str(x)[:128] for x in p["texts"][:10] if str(x).strip()]
    try:
        p["interval"] = max(30, min(3600, int(p.get("interval", 60))))
    except (TypeError, ValueError):
        p["interval"] = PRESENCE_DEFAULT["interval"]
    return p


def countdown_text() -> str:
    best = None
    for gid in list(bot.store.data):
        if not bot.get_guild(int(gid)):
            continue
        cfg = bot.store.cfg(int(gid))
        if not (cfg["announce_channel"] and cfg["collect_channel"]):
            continue
        try:
            nxt = next_announce(cfg)
        except Exception:
            continue
        if best is None or nxt < best:
            best = nxt
    if best is None:
        return "расписание не настроено"
    secs = max(0, int((best - datetime.now(best.tzinfo)).total_seconds()))
    d, rem = divmod(secs, 86400)
    h, rem = divmod(rem, 3600)
    m = rem // 60
    left = f"{d}д {h}ч" if d else (f"{h}ч {m}м" if h else f"{m}м")
    return f"объявление через {left}"


def render_presence_text(text: str) -> str:
    return (text.replace("{next}", countdown_text()).replace("{servers}", str(len(bot.guilds)))
            .replace("{version}", BOT_VERSION))[:128]


async def apply_presence(force: bool = False):
    p = get_presence()
    texts = p["texts"]
    now = time.monotonic()
    if force or _presence_state["t"] == 0.0:
        _presence_state["idx"], _presence_state["t"] = 0, now
    elif now - _presence_state["t"] >= p["interval"]:
        _presence_state["idx"] += 1
        _presence_state["t"] = now
    status = discord.Status[p["status"]]
    if not texts:
        activity, key = None, (p["status"], None, None)
    else:
        text = render_presence_text(texts[_presence_state["idx"] % len(texts)])
        t = p["type"]
        if t == "streaming":
            activity = discord.Streaming(name=text, url=p["url"])
        else:
            activity = discord.Activity(type=getattr(discord.ActivityType, t), name=text)
        key = (p["status"], t, text)
    if key == _presence_state["applied"] and not force:
        return
    await bot.change_presence(status=status, activity=activity)
    _presence_state["applied"] = key


@tasks.loop(seconds=30)
async def presence_loop():
    try:
        await apply_presence()
    except Exception:
        log.exception("Не удалось обновить статус бота")


@presence_loop.before_loop
async def _presence_wait():
    await bot.wait_until_ready()


# ───────────────────────────── команды создателя (/creator) ─────────────────────────────
class CreatorGroup(app_commands.Group):
    """Только для создателя бота. Видны всем, но выполняются только им."""

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if is_creator(interaction.user):
            return True
        await interaction.response.send_message("🚫 Эти команды доступны только создателю бота.", ephemeral=True)
        return False


cg = CreatorGroup(name="creator", description="Команды создателя бота", guild_only=True)


@cg.command(name="owner_immunity", description="Включить или выключить иммунитет владельца сервера к ограничениям")
@app_commands.describe(enabled="Да — владелец сервера не ограничен ничем (по умолчанию); нет — он как обычный участник",
                       server_id="ID сервера (по умолчанию — текущий)")
async def cmd_c_immunity(i: discord.Interaction, enabled: bool, server_id: Optional[str] = None):
    guild = i.guild
    if server_id:
        guild = bot.get_guild(int(server_id)) if server_id.strip().isdigit() else None
        if guild is None:
            return await i.response.send_message("❌ Бот не состоит на сервере с таким ID.", ephemeral=True)
    cfg = bot.store.cfg(guild.id)
    cfg["owner_immunity"] = enabled
    bot.store.save()
    text = (f"✅ Сервер **{guild.name}**: иммунитет владельца (<@{guild.owner_id}>) "
            f"**{'включён' if enabled else 'выключен'}**.\n")
    if enabled:
        text += "Владелец не ограничен ничем, заморозка на него не действует."
    else:
        text += ("Владелец теперь как обычный администратор: на него действуют заморозка и списки доступа, "
                 "а выключать заморозку он сможет, только если добавлен в `/freeze control`.")
        if frozen(cfg) and not (cfg["freeze"]["control"]["users"] or cfg["freeze"]["control"]["roles"]):
            text += "\n⚠️ Сейчас на сервере включена заморозка и «контролёров» нет, выключить её сможете только вы."
    await i.response.send_message(text, ephemeral=True, allowed_mentions=discord.AllowedMentions.none())


PRES_STATUS_CHOICES = [app_commands.Choice(name=n, value=k) for k, n in PRESENCE_STATUSES.items()]


@cg.command(name="presence_set", description="Задать активность бота: тип, текст и статус")
@app_commands.describe(type="Тип активности", text="Текст. Можно {next}, {servers}, {version}",
                       status="Статус (в сети, неактивен…)", url="Ссылка Twitch/YouTube — только для типа «Стримит»")
@app_commands.choices(type=[app_commands.Choice(name=n, value=k) for k, n in PRESENCE_TYPES.items()],
                      status=PRES_STATUS_CHOICES)
async def cmd_c_presence_set(i: discord.Interaction, type: app_commands.Choice[str],
                             text: app_commands.Range[str, 1, 128], status: Optional[app_commands.Choice[str]] = None,
                             url: Optional[str] = None):
    p = get_presence()
    if type.value == "streaming":
        link = (url or p["url"] or "").strip()
        if not link.startswith(("https://twitch.tv/", "https://www.twitch.tv/", "https://www.youtube.com/",
                                "https://youtube.com/", "https://youtu.be/")):
            return await i.response.send_message("❌ Для «Стримит» нужна ссылка на Twitch или YouTube (https://…).",
                                                 ephemeral=True)
        p["url"] = link
    p["type"], p["texts"] = type.value, [text.strip()]
    if status:
        p["status"] = status.value
    bot.store.save()
    await apply_presence(force=True)
    await i.response.send_message(f"✅ Статус обновлён: **{PRESENCE_TYPES[type.value]}** {text}", ephemeral=True)


@cg.command(name="presence_add", description="Добавить ещё один текст в чередование статуса")
async def cmd_c_presence_add(i: discord.Interaction, text: app_commands.Range[str, 1, 128]):
    p = get_presence()
    if len(p["texts"]) >= 10:
        return await i.response.send_message("❌ Максимум 10 текстов.", ephemeral=True)
    p["texts"].append(text.strip())
    bot.store.save()
    await i.response.send_message(f"✅ Добавлено. Текстов в чередовании: {len(p['texts'])}.", ephemeral=True)


@cg.command(name="presence_clear", description="Убрать активность из статуса бота (статус «в сети» останется)")
async def cmd_c_presence_clear(i: discord.Interaction):
    p = get_presence()
    p["texts"] = []
    bot.store.save()
    await apply_presence(force=True)
    await i.response.send_message("✅ Активность убрана.", ephemeral=True)


@cg.command(name="presence_status", description="Сменить только статус (в сети / неактивен / не беспокоить / невидимка)")
@app_commands.choices(status=PRES_STATUS_CHOICES)
async def cmd_c_presence_state(i: discord.Interaction, status: app_commands.Choice[str]):
    p = get_presence()
    p["status"] = status.value
    bot.store.save()
    await apply_presence(force=True)
    await i.response.send_message(f"✅ Статус: **{status.name}**.", ephemeral=True)


@cg.command(name="presence_interval", description="Как часто менять тексты статуса (секунды)")
async def cmd_c_presence_interval(i: discord.Interaction, seconds: app_commands.Range[int, 30, 3600]):
    get_presence()["interval"] = seconds
    bot.store.save()
    await i.response.send_message(f"✅ Тексты меняются каждые {seconds} с.", ephemeral=True)


@cg.command(name="presence_show", description="Показать текущие настройки статуса бота")
async def cmd_c_presence_show(i: discord.Interaction):
    p = get_presence()
    texts = "\n".join(f"{n}. {t}" for n, t in enumerate(p["texts"], 1)) or "—"
    shown = render_presence_text(p["texts"][_presence_state["idx"] % len(p["texts"])]) if p["texts"] else "—"
    await i.response.send_message(
        f"**Статус:** {PRESENCE_STATUSES[p['status']]}\n**Тип:** {PRESENCE_TYPES[p['type']]}\n"
        f"**Смена текстов:** каждые {p['interval']} с\n**Сейчас показывается:** {shown}\n**Тексты:**\n{texts}"
        + (f"\n**Ссылка:** {p['url']}" if p["url"] else ""), ephemeral=True)


@cg.command(name="info", description="Сведения о боте: версия, серверы, задержка, создатель")
async def cmd_c_info(i: discord.Interaction):
    up = int(time.time() - bot.started_at)
    d, rem = divmod(up, 86400)
    h, rem = divmod(rem, 3600)
    e = discord.Embed(title="🤖 О боте", colour=discord.Colour.blurple())
    e.add_field(name="Версия", value=BOT_VERSION)
    e.add_field(name="Серверов", value=str(len(bot.guilds)))
    e.add_field(name="Задержка", value=f"{bot.latency * 1000:.0f} мс")
    e.add_field(name="Работает", value=f"{d}д {h}ч {rem // 60}м")
    e.add_field(name="Python / discord.py", value=f"{platform.python_version()} / {discord.__version__}")
    e.add_field(name="Создатель(и)", value=" ".join(f"<@{c}>" for c in sorted(bot.creator_ids)) or "—")
    e.add_field(name="Серверы", value="\n".join(
        f"{g.name} — иммунитет владельца: {'вкл' if bot.store.cfg(g.id)['owner_immunity'] else 'выкл'}"
        for g in bot.guilds)[:1024] or "—", inline=False)
    await i.response.send_message(embed=e, ephemeral=True, allowed_mentions=discord.AllowedMentions.none())


if __name__ == "__main__":
    token = os.getenv("DISCORD_TOKEN")
    if not token:
        raise SystemExit("Укажите DISCORD_TOKEN в .env")
    bot.run(token)
