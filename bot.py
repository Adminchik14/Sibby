"""
Бот еженедельных объявлений с предварительным сбором данных.

Схема работы:
  за N минут до объявления -> бот шлёт в канал сбора сообщение с тремя меню выбора
  пользователей + кнопка «Зафиксировать» (после нажатия -> «Внести изменения»);
  в назначенное время -> бот отправляет объявление через вебхук, подставляя данные,
  а затем обычным сообщением (вне вебхука) пингует всех упомянутых.
"""
import copy
import json
import logging
import os
import re
from datetime import datetime, time as dtime, timedelta
from pathlib import Path
from typing import Optional, Union
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import aiohttp
import discord
from discord import app_commands
from discord.ext import tasks
from dotenv import load_dotenv

load_dotenv()
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("announce-bot")

DATA_FILE = Path(os.getenv("DATA_FILE", "data.json"))

FIELDS = [
    ("warn1", "Предупреждение #1"),
    ("warn2", "Предупреждение #2"),
    ("nopromo", "Без повышения"),
]
DAYS = ["Понедельник", "Вторник", "Среда", "Четверг", "Пятница", "Суббота", "Воскресенье"]

DEFAULT_TEMPLATE = (
    "**Доброго времени суток!**\n"
    "**День дани — каждое воскресенье, каждую неделю платим налоги в размере 40.000**\n"
    "\n"
    "> 🟥 **Предупреждение #1** — `Выдаётся тем, кто не пополнил организацию на 40.000.`\n"
    "> {warn1}\n"
    "> 🟥 **Предупреждение #2** — `Выдаваться будет в организации, эти люди не смогут пользоваться "
    "функционалом семьи, пока не пополнят организацию на 80.000.`\n"
    "> {warn2}\n"
    "> 💀💲 **оплата-штрафа** 💲💀\n"
    "> Без смены фамилии повышения нет: {nopromo}"
)

DEFAULTS = {
    "announce_channel": None,
    "collect_channel": None,
    "weekday": 6,            # 0 = понедельник ... 6 = воскресенье
    "time": "18:00",
    "lead": 30,              # за сколько минут до объявления слать сбор данных
    "tz": "Europe/Moscow",
    "template": DEFAULT_TEMPLATE,
    "webhook_url": None,
    "webhook_name": "Объявления",
    "webhook_avatar": None,
    "fallbacks": {k: "*список не предоставлен*" for k, _ in FIELDS},
    "editor_users": [],
    "editor_roles": [],
    "use_unfixed": False,    # использовать выбранное, даже если не нажали «Зафиксировать»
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
        return c

    def save(self):
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data, ensure_ascii=False, indent=2), "utf-8")
        tmp.replace(self.path)


# ───────────────────────────── вспомогательное ─────────────────────────────
def can_edit(member: discord.Member, cfg: dict) -> bool:
    return (
        member.guild_permissions.administrator
        or member.id in cfg["editor_users"]
        or any(r.id in cfg["editor_roles"] for r in member.roles)
    )


def mentions(ids) -> str:
    return " ".join(f"<@{i}>" for i in ids)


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


def usable_state(cfg: dict, key: Optional[str]) -> Optional[dict]:
    st = cfg["state"]
    if not st:
        return None
    if key is not None and st.get("key") != key:
        return None
    if st.get("locked") or cfg["use_unfixed"]:
        return st
    return None


def render_announcement(cfg: dict, st: Optional[dict]) -> str:
    text = cfg["template"]
    for field, _ in FIELDS:
        ids = st.get(field, []) if st else []
        value = mentions(ids) if ids else cfg["fallbacks"][field]
        text = text.replace("{" + field + "}", value)
    return text[:2000]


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


async def guard(interaction: discord.Interaction, cfg: dict, st: Optional[dict]) -> bool:
    if not st or st.get("message_id") != interaction.message.id:
        await interaction.response.send_message("Это сообщение устарело.", ephemeral=True)
        return False
    if st.get("closed"):
        await interaction.response.send_message("Объявление уже отправлено.", ephemeral=True)
        return False
    if not can_edit(interaction.user, cfg):
        await interaction.response.send_message("У вас нет прав вносить данные.", ephemeral=True)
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
        if not await guard(interaction, cfg, st):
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
        if not await guard(interaction, cfg, st):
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
        self.session: Optional[aiohttp.ClientSession] = None

    async def setup_hook(self):
        self.session = aiohttp.ClientSession()
        self.tree.add_command(ann)
        await self.tree.sync()
        # возвращаем к жизни кнопки/меню после перезапуска
        for gid in list(self.store.data):
            st = self.store.cfg(int(gid))["state"]
            if st and st.get("message_id") and not st.get("closed"):
                self.add_view(CollectView(st), message_id=st["message_id"])
        scheduler.start()

    async def close(self):
        if self.session:
            await self.session.close()
        await super().close()

    async def on_ready(self):
        log.info("Вошёл как %s", self.user)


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
    ping = " ".join(
        [f"<@&{r}>" for r in cfg["editor_roles"]] + [f"<@{u}>" for u in cfg["editor_users"]]
    )
    msg = await ch.send(
        content=f"{ping}\nНужно внести данные для объявления." if ping else None,
        embed=build_embed(st),
        view=CollectView(st),
        allowed_mentions=discord.AllowedMentions(roles=True, users=True),
    )
    st["message_id"] = msg.id
    cfg["state"] = st
    bot.store.save()
    return msg


async def get_webhook(guild: discord.Guild, cfg: dict, recreate: bool = False) -> discord.Webhook:
    ch = guild.get_channel(cfg["announce_channel"] or 0)
    if not isinstance(ch, discord.TextChannel):
        raise RuntimeError("Канал объявлений не настроен")
    if recreate or not cfg["webhook_url"]:
        wh = await ch.create_webhook(name=cfg["webhook_name"])
        cfg["webhook_url"] = wh.url
        bot.store.save()
    return discord.Webhook.from_url(cfg["webhook_url"], session=bot.session)


async def send_announcement(guild: discord.Guild, cfg: dict, key: Optional[str]):
    st = usable_state(cfg, key)
    text = render_announcement(cfg, st)
    kwargs = dict(
        content=text,
        username=cfg["webhook_name"],
        avatar_url=cfg["webhook_avatar"] or discord.utils.MISSING,
        allowed_mentions=discord.AllowedMentions.none(),  # пинги идут отдельным сообщением
        wait=True,
    )
    try:
        msg = await (await get_webhook(guild, cfg)).send(**kwargs)
    except discord.NotFound:  # вебхук удалили — пересоздаём
        msg = await (await get_webhook(guild, cfg, recreate=True)).send(**kwargs)

    # Отдельный пинг вне вебхука: все пользователи и роли, упомянутые в тексте
    users = dict.fromkeys(re.findall(r"<@!?(\d+)>", text))
    roles = dict.fromkeys(re.findall(r"<@&(\d+)>", text))
    pings = [f"<@{u}>" for u in users] + [f"<@&{r}>" for r in roles]
    if pings:
        ch = guild.get_channel(cfg["announce_channel"])
        link = f"https://discord.com/channels/{guild.id}/{ch.id}/{msg.id}"
        header = f"🔔 Вы упомянуты в [объявлении]({link}):\n"
        chunk = header
        for p in pings:
            if len(chunk) + len(p) + 1 > 1900:
                await ch.send(chunk, allowed_mentions=discord.AllowedMentions(users=True, roles=True))
                chunk = header
            chunk += p + " "
        await ch.send(chunk, allowed_mentions=discord.AllowedMentions(users=True, roles=True))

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
                ann = ann_at(cfg, d)
                col = ann - timedelta(minutes=cfg["lead"])
                key = ann.isoformat()
                if col <= now < ann and cfg["last_collect"] != key:
                    cfg["last_collect"] = key
                    bot.store.save()
                    await send_collect(guild, cfg, ann)
                if ann <= now < ann + timedelta(minutes=15) and cfg["last_announce"] != key:
                    cfg["last_announce"] = key
                    bot.store.save()
                    await send_announcement(guild, cfg, key)
        except Exception:
            log.exception("Ошибка планировщика (guild %s)", gid)


@scheduler.before_loop
async def _wait():
    await bot.wait_until_ready()


# ───────────────────────────── команды ─────────────────────────────
ann = app_commands.Group(
    name="ann",
    description="Настройка бота объявлений",
    default_permissions=discord.Permissions(manage_guild=True),
    guild_only=True,
)


@ann.command(name="channels", description="Каналы: куда слать объявление и где собирать данные")
async def cmd_channels(i: discord.Interaction, announce: discord.TextChannel, collect: discord.TextChannel):
    cfg = bot.store.cfg(i.guild_id)
    if cfg["announce_channel"] != announce.id:
        cfg["webhook_url"] = None  # вебхук привязан к каналу
    cfg["announce_channel"], cfg["collect_channel"] = announce.id, collect.id
    bot.store.save()
    await i.response.send_message(
        f"✅ Объявления: {announce.mention}\n✅ Сбор данных: {collect.mention}", ephemeral=True
    )


@ann.command(name="schedule", description="День, время, «за сколько минут» и часовой пояс")
@app_commands.describe(day="День недели", time="Время объявления, ЧЧ:ММ", lead="За сколько минут слать сбор данных",
                       tz="Часовой пояс, напр. Europe/Moscow")
@app_commands.choices(day=[app_commands.Choice(name=n, value=n_) for n_, n in enumerate(DAYS)])
async def cmd_schedule(i: discord.Interaction, day: Optional[app_commands.Choice[int]] = None,
                       time: Optional[str] = None, lead: Optional[app_commands.Range[int, 5, 1440]] = None,
                       tz: Optional[str] = None):
    cfg = bot.store.cfg(i.guild_id)
    try:
        if time:
            parse_hhmm(time)
            cfg["time"] = f"{int(time.split(':')[0]):02d}:{int(time.split(':')[1]):02d}"
        if tz:
            ZoneInfo(tz)
            cfg["tz"] = tz
    except (ValueError, ZoneInfoNotFoundError):
        return await i.response.send_message("❌ Неверное время (нужно ЧЧ:ММ) или часовой пояс.", ephemeral=True)
    if day is not None:
        cfg["weekday"] = day.value
    if lead is not None:
        cfg["lead"] = lead
    bot.store.save()
    nxt = next_announce(cfg)
    await i.response.send_message(
        f"✅ {DAYS[cfg['weekday']]}, {cfg['time']} ({cfg['tz']}), сбор данных за {cfg['lead']} мин.\n"
        f"Ближайшее объявление: <t:{int(nxt.timestamp())}:F>", ephemeral=True)


class TemplateModal(discord.ui.Modal, title="Текст объявления"):
    text = discord.ui.TextInput(label="Шаблон: {warn1} {warn2} {nopromo}",
                                style=discord.TextStyle.paragraph, max_length=4000)

    def __init__(self, current: str):
        super().__init__()
        self.text.default = current

    async def on_submit(self, i: discord.Interaction):
        bot.store.cfg(i.guild_id)["template"] = str(self.text)
        bot.store.save()
        await i.response.send_message("✅ Шаблон сохранён. Проверьте: `/ann preview`", ephemeral=True)


@ann.command(name="template", description="Изменить текст объявления (плейсхолдеры {warn1} {warn2} {nopromo})")
async def cmd_template(i: discord.Interaction):
    await i.response.send_modal(TemplateModal(bot.store.cfg(i.guild_id)["template"]))


@ann.command(name="fallback", description="Что подставлять в поле, если данные не внесены")
@app_commands.choices(field=[app_commands.Choice(name=l, value=k) for k, l in FIELDS])
async def cmd_fallback(i: discord.Interaction, field: app_commands.Choice[str], text: app_commands.Range[str, 1, 200]):
    bot.store.cfg(i.guild_id)["fallbacks"][field.value] = text
    bot.store.save()
    await i.response.send_message(f"✅ «{field.name}» по умолчанию: {text}", ephemeral=True)


@ann.command(name="editor_add", description="Дать право вносить данные (роль или пользователь)")
async def cmd_editor_add(i: discord.Interaction, target: Union[discord.Member, discord.Role]):
    cfg = bot.store.cfg(i.guild_id)
    lst = cfg["editor_roles"] if isinstance(target, discord.Role) else cfg["editor_users"]
    if target.id not in lst:
        lst.append(target.id)
    bot.store.save()
    await i.response.send_message(f"✅ Добавлено: {target.mention}", ephemeral=True,
                                  allowed_mentions=discord.AllowedMentions.none())


@ann.command(name="editor_remove", description="Забрать право вносить данные")
async def cmd_editor_remove(i: discord.Interaction, target: Union[discord.Member, discord.Role]):
    cfg = bot.store.cfg(i.guild_id)
    lst = cfg["editor_roles"] if isinstance(target, discord.Role) else cfg["editor_users"]
    if target.id in lst:
        lst.remove(target.id)
    bot.store.save()
    await i.response.send_message(f"✅ Удалено: {target.mention}", ephemeral=True,
                                  allowed_mentions=discord.AllowedMentions.none())


@ann.command(name="webhook", description="Имя и аватар вебхука (при смене пересоздаётся при отправке)")
async def cmd_webhook(i: discord.Interaction, name: Optional[app_commands.Range[str, 1, 80]] = None,
                      avatar_url: Optional[str] = None, recreate: bool = False):
    cfg = bot.store.cfg(i.guild_id)
    if name:
        cfg["webhook_name"] = name
    if avatar_url:
        cfg["webhook_avatar"] = avatar_url
    if recreate:
        cfg["webhook_url"] = None
    bot.store.save()
    await i.response.send_message("✅ Сохранено.", ephemeral=True)


@ann.command(name="use_unfixed", description="Использовать выбранное, даже если не нажали «Зафиксировать»")
async def cmd_use_unfixed(i: discord.Interaction, enabled: bool):
    bot.store.cfg(i.guild_id)["use_unfixed"] = enabled
    bot.store.save()
    await i.response.send_message(f"✅ {'Да' if enabled else 'Нет'}", ephemeral=True)


@ann.command(name="status", description="Текущие настройки")
async def cmd_status(i: discord.Interaction):
    c = bot.store.cfg(i.guild_id)
    try:
        nxt = f"<t:{int(next_announce(c).timestamp())}:F>"
    except Exception:
        nxt = "—"
    roles = " ".join(f"<@&{r}>" for r in c["editor_roles"]) or "—"
    users = mentions(c["editor_users"]) or "—"
    ach = f"<#{c['announce_channel']}>" if c["announce_channel"] else "—"
    cch = f"<#{c['collect_channel']}>" if c["collect_channel"] else "—"
    await i.response.send_message(
        f"**Расписание:** {DAYS[c['weekday']]} {c['time']} ({c['tz']}), сбор за {c['lead']} мин.\n"
        f"**Ближайшее:** {nxt}\n"
        f"**Объявления:** {ach}\n"
        f"**Сбор данных:** {cch}\n"
        f"**Редакторы (роли):** {roles}\n**Редакторы (люди):** {users}\n"
        f"**Использовать нефиксированное:** {'да' if c['use_unfixed'] else 'нет'}",
        ephemeral=True, allowed_mentions=discord.AllowedMentions.none())


@ann.command(name="preview", description="Показать объявление с текущими данными (только вам)")
async def cmd_preview(i: discord.Interaction):
    cfg = bot.store.cfg(i.guild_id)
    st = cfg["state"] if cfg["state"] else None
    await i.response.send_message(render_announcement(cfg, st), ephemeral=True,
                                  allowed_mentions=discord.AllowedMentions.none())


@ann.command(name="send_collect_now", description="Создать сообщение сбора данных прямо сейчас")
async def cmd_send_collect_now(i: discord.Interaction):
    cfg = bot.store.cfg(i.guild_id)
    await i.response.defer(ephemeral=True)
    try:
        msg = await send_collect(i.guild, cfg, next_announce(cfg))
        await i.followup.send(f"✅ {msg.jump_url}", ephemeral=True)
    except Exception as e:
        await i.followup.send(f"❌ {e}", ephemeral=True)


@ann.command(name="send_announce_now", description="Отправить объявление прямо сейчас")
async def cmd_send_announce_now(i: discord.Interaction):
    cfg = bot.store.cfg(i.guild_id)
    await i.response.defer(ephemeral=True)
    try:
        await send_announcement(i.guild, cfg, None)
        await i.followup.send("✅ Отправлено.", ephemeral=True)
    except Exception as e:
        await i.followup.send(f"❌ {e}", ephemeral=True)


if __name__ == "__main__":
    token = os.getenv("DISCORD_TOKEN")
    if not token:
        raise SystemExit("Укажите DISCORD_TOKEN в .env")
    bot.run(token)
