"""
Многофункциональный бот для Discord-сообщества.

Модули:
  • еженедельное объявление с предварительным сбором данных (меню выбора, фиксация, embed с пингами);
  • права на каждое действие, режим заморозки, иммунитет владельца и привилегии создателя;
  • списки составов, штрафы (профиль, оплата, обжалование), журнал действий, очистка хранилища;
  • семейные отношения, справка /help, статус бота (Rich Presence).

Все данные хранятся в data.json, настройки меняются слэш-командами (см. /help и README).
"""
import asyncio
import base64
import copy
import hashlib
import csv
import io
import json
import logging
import math
import os
import platform
import re
import shutil
import time
import urllib.error
import urllib.request
from datetime import datetime, time as dtime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Optional, Union
from zoneinfo import ZoneInfo, available_timezones

import discord
from discord import app_commands
from discord.ext import tasks
from dotenv import load_dotenv

load_dotenv()
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("discord-bot")

DATA_FILE = Path(os.getenv("DATA_FILE", "data.json"))
BOT_VERSION = "21.1"
# SYNC_GUILDS=1 — регистрировать команды сразу на каждом сервере (появляются мгновенно),
# а не глобально (глобальные могут появляться до часа). Нужен scope applications.commands.
SYNC_GUILDS = os.getenv("SYNC_GUILDS", "").strip() == "1"

# Статус бота (Rich Presence). Плейсхолдеры в тексте: {next} {servers} {version}
PRESENCE_VARS_DOC = {
    "next": "объявление через 2д 3ч",
    "next_in": "время до ближайшего объявления: 2д 3ч",
    "next_date": "дата ближайшего объявления: вс 20.12 18:00",
    "collect": "состояние сбора данных: не начат / идёт сбор / зафиксирован / закрыт",
    "collect_people": "сколько человек уже внесено в сбор ближайшего объявления",
    "servers": "число серверов",
    "members": "число участников на всех серверах",
    "lists": "число списков составов",
    "records": "число записей во всех списках составов",
    "frozen": "на скольких серверах включена заморозка",
    "couples": "число пар в браке на всех серверах (/family marry)",
    "gifts": "сколько подарков подарено участниками (/family gift)",
    "fines_open": "число открытых штрафов (в работе) на всех серверах",
    "fines_review": "сколько штрафов, оплат и обжалований ждут решения",
    "fines_overdue": "число просроченных штрафов",
    "uptime": "время работы бота",
    "ping": "задержка до Discord",
    "version": "версия бота",
}
PRESENCE_DEFAULT = {
    "status": "online",          # online / idle / dnd / invisible
    "type": "watching",          # playing / watching / listening / competing / streaming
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
FIELD_LABELS = dict(FIELDS)
ANN_NAMES = {
    "warn1": "🟥 Предупреждение #1",
    "warn2": "🟥 Предупреждение #2",
    "nopromo": "⛔ Без повышения",
}
DAYS_SHORT = ["пн", "вт", "ср", "чт", "пт", "сб", "вс"]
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
    "embed_title": "💰 День налога",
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
    "ping_roles": [],        # роли, которые пингуются над объявлением
    "access": {a: {"users": [], "roles": []} for a, _ in ACTIONS},
    "use_unfixed": False,    # использовать выбранное, даже если не нажали «Зафиксировать»
    "collect_ping": True,    # пинговать тех, кто может вносить данные, при создании сбора
    "rosters": {},           # списки составов (/roster ...)
    "family": {              # семейные отношения (/family ...)
        "enabled": True,
        "channel": None,          # если задан — команды работают только в этом канале (управляющих это не касается)
        "spouse": {},             # id -> {"with": id, "since": время}  (связь записана с обеих сторон)
        "bestie": {},             # id -> {"with": id, "since": время}  (с обеих сторон)
        "parents": {},            # id ребёнка -> [id родителей] (до двух)
        "proposals": {},          # номер -> ожидающее предложение (брак, усыновление, дружба)
        "next_pid": 1,
        "gifts": {},              # id -> {"got": {подарок: число}, "recent": [последние подарки], "sent": число}
        "gift_day": {},           # id -> {"day": дата, "n": сколько подарков отправлено за день}
        "gift_limit": 3,          # подарков в сутки на одного дарителя (0 — подарки выключены)
        "gifts_total": 0,
    },
    "cleanup": {             # автоочистка хранилища (/cleanup ...)
        "journal": {"every_days": 0, "keep_days": 30, "next": None, "last": None, "last_removed": 0},
        "fines": {"every_days": 0, "keep_days": 90, "next": None, "last": None, "last_removed": 0},
    },
    "fines": {               # система штрафов (/fines ...)
        "next_id": 1,
        "channel": None,          # единый канал заявок: оплаты и обжалования
        "currency": "",           # подпись валюты после суммы, например «$»
        "public_reason": False,   # показывать причину штрафа всем, кто смотрит профиль
        "announce_hint": True,    # показывать в объявлении команду для оплаты
        "notify_dm": True,        # личные уведомления участникам о статусе штрафов
        "dm_off": [],             # участники, отключившие уведомления (/fines notify)
        "self_review": True,      # запрет рассматривать штрафы, выписанные на самого себя
        "due_days": 0,            # срок оплаты по умолчанию, в днях после одобрения (0 — без срока)
        "access": {"issue": {"users": [], "roles": []}, "review": {"users": [], "roles": []}},
        "items": {},              # номер штрафа -> данные
    },
    "style": {"colours": {}, "banners": {}},   # цвета и баннеры (/style)
    "ideas": {               # предложения (/suggest ...)
        "channel": None, "anonymous": False, "cooldown": 10, "items": {}, "next_id": 1,
        "access": {"users": [], "roles": []},
    },
    "tax": {                 # еженедельный налог (/tax ...)
        "enabled": False, "amount": 40000, "source": "roster", "roster": None, "role": None,
        "role1": None, "role2": None, "rank_mode": "remove", "rank_roles": [], "channel": None,
        "members": {}, "requests": {}, "next_id": 1, "last_cycle": "",
        "week_start": 0, "remind_hours": 24, "dm_cycle": "", "history": [], "live": None, "report_channel": None, "report": None, "income": 0,
        "access": {"review": {"users": [], "roles": []}, "manage": {"users": [], "roles": []}},
    },
    "log_channel": None,     # канал журнала действий (/audit channel)
    "journal": [],           # журнал действий и привилегий (последние записи)
    "owner_immunity": True,  # владелец сервера не ограничен ничем (включает/выключает только создатель бота)
    "freeze": {              # режим заморозки (/freeze ...)
        "enabled": False, "by": None, "since": None, "reason": "", "until": None,
        "control": {"users": [], "roles": []},        # кто может включать/выключать и менять настройки при заморозке
        "roster_manage": {"users": [], "roles": []},  # кто может создавать/оформлять/удалять списки при заморозке
    },
    "state": None,           # текущий черновик сбора данных
    "skip": None,            # дата пропускаемого объявления (/ann skip)
    "remind": 0,             # за сколько минут до объявления напомнить о сборе (0 — выключено)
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
        for k, v in DEFAULTS["fines"].items():
            c["fines"].setdefault(k, copy.deepcopy(v))
        for k, v in DEFAULTS["family"].items():
            c["family"].setdefault(k, copy.deepcopy(v))
        for tgt, base in DEFAULTS["cleanup"].items():
            c["cleanup"].setdefault(tgt, {})
            for k, v in base.items():
                c["cleanup"][tgt].setdefault(k, v)
        c.setdefault("style", {"colours": {}, "banners": {}})
        for k, v in DEFAULTS["ideas"].items():
            c["ideas"].setdefault(k, copy.deepcopy(v))
        for k, v in DEFAULTS["tax"].items():
            c["tax"].setdefault(k, copy.deepcopy(v))
        if c["embed_title"] == "💰 День дани":
            c["embed_title"] = "💰 День налога"
        for a in ("issue", "review"):
            c["fines"]["access"].setdefault(a, {"users": [], "roles": []})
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


def is_primary(user) -> bool:
    """Основной создатель: владелец приложения (владелец команды разработчиков) и CREATOR_IDS."""
    return user.id in bot.creator_ids


def team_mode_on() -> bool:
    return bool(bot.store.glob.get("team_mode", True))


def is_creator(user) -> bool:
    """Создатель бота — не ограничен ничем и нигде. Если бот создан командой и включён режим команды,
    то же касается всех участников команды."""
    return user.id in bot.creator_ids or (team_mode_on() and user.id in bot.team_ids)


def privileged(member: discord.Member, cfg: dict, creator: bool = True) -> bool:
    """Без ограничений: создатель бота везде; владелец сервера — пока включён его иммунитет.
    creator=False — проверка «как будто это не создатель» (нужна, чтобы заметить вмешательство создателя)."""
    if creator and is_creator(member):
        return True
    return bool(cfg["owner_immunity"]) and member.id == member.guild.owner_id


def frozen(cfg: dict) -> bool:
    return bool(cfg["freeze"]["enabled"])


def exempt_who(cfg: dict) -> str:
    """Кто сейчас не ограничен заморозкой — с учётом фактического состояния иммунитета и режима команды."""
    parts = ["создатель бота"]
    if team_mode_on() and bot.team_ids:
        parts.append("его команда")
    if cfg["owner_immunity"]:
        parts.append("владелец сервера")
    return parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + " и " + parts[-1]


def freeze_hint(cfg: dict) -> str:
    if not frozen(cfg):
        return ""
    return ("\n🔒 Сейчас включён режим заморозки: изменения доступны только тем, кому доступ выдан отдельно "
            f"(администраторы не исключение; без ограничений: {exempt_who(cfg)}).")


def has_access(member: discord.Member, cfg: dict, action: str, creator: bool = True) -> bool:
    """Создатель и владелец (с иммунитетом) могут всё. Иначе: администраторы — всё, остальные — по спискам;
    при заморозке — только по спискам."""
    if privileged(member, cfg, creator):
        return True
    explicit = in_access(member, cfg["access"][action])
    if frozen(cfg):
        return explicit
    return member.guild_permissions.administrator or explicit


def is_freeze_controller(member: discord.Member, cfg: dict, creator: bool = True) -> bool:
    """Создатель, владелец сервера (с иммунитетом) и те, кого добавили командой /freeze control."""
    return privileged(member, cfg, creator) or in_access(member, cfg["freeze"]["control"])


def override_for(member: discord.Member, cfg: dict, action: str) -> bool:
    """Действие разрешено только благодаря привилегии создателя (обычные правила его бы не пустили)."""
    return is_creator(member) and not has_access(member, cfg, action, creator=False)


# ───────────────────────────── журнал действий и привилегий ─────────────────────────────
JOURNAL_MAX = 300
KIND_EMOJI = {"cleanup": "🧹", "fines": "💸", "freeze": "❄️", "immunity": "🛡", "access": "🔐", "creator": "👑", "action": "📋",
              "settings": "⚙️", "roster": "📚", "publish": "📣", "tax": "💰", "ideas": "💡"}
KIND_NAMES = {"cleanup": "Очистка хранилища", "fines": "Штрафы", "freeze": "Заморозка", "immunity": "Иммунитет и привилегии", "access": "Выдача доступа",
              "creator": "Действия создателя", "action": "Сбор и объявления", "settings": "Настройки",
              "roster": "Списки составов", "publish": "Публикации", "tax": "Налог", "ideas": "Предложения"}


def cmd_mention(path: str, guild_id: Optional[int] = None) -> str:
    """Кликабельное упоминание команды (если ID известен), иначе обычный текст.
    У копий команд на сервере свои ID, поэтому сначала ищем их."""
    head = path.split()[0]
    cid = bot.guild_cmd_ids.get(guild_id, {}).get(head) or bot.cmd_ids.get(head)
    return f"</{path}:{cid}>" if cid else f"`/{path}`"


def fmt_actor(actor_id: int) -> str:
    return "🤖 бот (по расписанию)" if not actor_id else f"<@{actor_id}>"


def journal_add(cfg: dict, actor_id: int, kind: str, text: str, override: bool = False):
    j = cfg.setdefault("journal", [])
    j.append({"ts": int(time.time()), "actor": actor_id, "kind": kind, "text": text[:400], "override": bool(override)})
    del j[:-JOURNAL_MAX]
    bot.store.save()


async def audit(guild: Optional[discord.Guild], cfg: dict, actor_id: int, kind: str, text: str,
                override: bool = False):
    """Записывает событие в журнал сервера и, если задан канал (/audit channel), публикует его там."""
    try:
        journal_add(cfg, actor_id, kind, text, override)
        ch = guild.get_channel(cfg["log_channel"]) if guild and cfg.get("log_channel") else None
        if ch is None:
            return
        e = discord.Embed(description=f"{KIND_EMOJI.get(kind, '•')} {fmt_actor(actor_id)} — {text}"[:4000],
                          colour=discord.Colour.red() if override else discord.Colour.dark_grey(),
                          timestamp=discord.utils.utcnow())
        if override:
            e.set_footer(text="👑 вмешательство создателя бота (или его команды)")
        await ch.send(embed=e, allowed_mentions=discord.AllowedMentions.none())
    except Exception:
        log.exception("Не удалось записать событие в журнал")


def mentions(ids) -> str:
    return " ".join(f"<@{i}>" for i in ids)


def clip_mentions(ids: list, limit: int = 1000) -> str:
    out = []
    for n, uid in enumerate(ids):
        if len(" ".join(out)) + len(f"<@{uid}>") + 20 > limit:
            return " ".join(out) + f" …и ещё {len(ids) - n}"
        out.append(f"<@{uid}>")
    return " ".join(out)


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


def upcoming(cfg: dict) -> datetime:
    """Ближайшее объявление, которое действительно выйдет (с учётом /ann skip)."""
    nxt = next_announce(cfg)
    if cfg["skip"] == nxt.date().isoformat():
        return ann_at(cfg, nxt.date() + timedelta(days=7))
    return nxt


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


# ───────────────────────────── единое оформление сообщений ─────────────────────────────
# Все ответы бота выходят в виде embed, а команды в них — кликабельные: нажатие вставляет команду в строку ввода.
# Ссылки на команды Discord рисует только в тексте, описании и значениях полей (не в заголовках и подписях).
STYLE_COLOURS = (
    (("✅", "🔓", "🟢", "🎉"), discord.Colour.from_rgb(67, 181, 129)),
    (("❌", "🚫", "✖", "🔴"), discord.Colour.from_rgb(237, 66, 69)),
    (("⚠", "⏰", "🟡", "⏳"), discord.Colour.from_rgb(250, 166, 26)),
    (("🔒", "❄"), discord.Colour.from_rgb(120, 200, 245)),
)
PING_RE = re.compile(r"<@[!&]?\d+>")
CMD_RE = re.compile(r"`/([a-z_]+(?: [a-z_0-9]+)?)((?: [^`\n]*)?)`|(?<![\w/<`:])/([a-z_]+(?: [a-z_0-9]+)?)(?![\w:/])")


def linkify(text: str, guild_id: Optional[int]) -> str:
    """Заменяет «/команда» на кликабельную ссылку. Неизвестные команды и адреса не трогает."""
    live = set(live_paths())

    def sub(m):
        path = m.group(1) or m.group(3)
        rest = (m.group(2) or "").strip()
        if path not in live:                         # «/help category:…» или «/tax слово»
            head, _, tail = path.partition(" ")
            if head not in live:
                return m.group(0)
            path, rest = head, f"{tail} {rest}".strip()
        link = cmd_mention(path, guild_id)
        if not link.startswith("</"):
            return m.group(0)
        return f"{link} `{rest}`" if rest else link

    # уже готовые ссылки переписываем на ID именно этого сервера
    text = re.sub(r"</([a-z_0-9 ]+):\d+>", lambda m: cmd_mention(m.group(1), guild_id), text)
    return CMD_RE.sub(sub, text)


def polish(embed: discord.Embed, guild_id: Optional[int]) -> discord.Embed:
    if embed.description:
        new = linkify(embed.description, guild_id)
        if len(new) <= 4096:
            embed.description = new
    for n, f in enumerate(embed.fields):
        new = linkify(f.value, guild_id)
        if new != f.value and len(new) <= 1024:
            embed.set_field_at(n, name=f.name, value=new, inline=f.inline)
    return embed


def card(text: str, guild_id: Optional[int] = None) -> discord.Embed:
    """Короткий ответ в виде карточки; цвет — по значку в начале."""
    found = next((n for n, (marks, _) in enumerate(STYLE_COLOURS[:3]) if text.startswith(marks)), None)
    if found is not None:
        kind, colour = ("success", "error", "warning")[found], STYLE_COLOURS[found][1]
    else:
        frost = text.startswith(STYLE_COLOURS[3][0])
        kind, colour = "info", STYLE_COLOURS[3][1] if frost else discord.Colour.blurple()
    return polish(discord.Embed(description=text[:4096], colour=style_colour(guild_id, kind, colour)), guild_id)


def dress(content, kwargs: dict, guild_id: Optional[int], public: bool = False):
    """Оформляет исходящее сообщение. Возвращает (content, kwargs)."""
    if kwargs.get("embed") is not None:
        polish(kwargs["embed"], guild_id)
    elif content and not kwargs.get("embeds") and PING_RE.sub("", content).strip():
        kwargs["embed"] = card(content, guild_id)
        allowed = kwargs.get("allowed_mentions")
        silent = allowed is not None and allowed.users is False and allowed.roles is False
        # упоминания внутри embed не пингуют, поэтому в открытых сообщениях оставляем их ещё и над карточкой
        content = (" ".join(PING_RE.findall(content))[:2000] or None) if public and not silent else None
    return content, kwargs


async def say(i: discord.Interaction, content=None, **kwargs):
    content, kwargs = dress(content, kwargs, i.guild_id, not kwargs.get("ephemeral"))
    await i.response.send_message(content, **kwargs)


async def follow(i: discord.Interaction, content=None, **kwargs):
    content, kwargs = dress(content, kwargs, i.guild_id, not kwargs.get("ephemeral"))
    if content is not None:
        kwargs["content"] = content
    return await i.followup.send(**kwargs)


async def redraw(i: discord.Interaction, **kwargs):
    had = "content" in kwargs
    content, rest = dress(kwargs.pop("content", None), dict(kwargs), i.guild_id)
    if had:
        rest["content"] = content
    await i.response.edit_message(**rest)


async def rewrite(i: discord.Interaction, **kwargs):
    had = "content" in kwargs
    content, rest = dress(kwargs.pop("content", None), dict(kwargs), i.guild_id)
    if had:
        rest["content"] = content
    await i.edit_original_response(**rest)


# ───────────────────────────── объявление ─────────────────────────────
def _colour(cfg: dict) -> discord.Colour:
    try:
        return discord.Colour(int(cfg["embed_colour"].lstrip("#"), 16))
    except (ValueError, AttributeError):
        return discord.Colour(0xE74C3C)


def build_announcement(cfg: dict, st: Optional[dict], guild: Optional[discord.Guild] = None):
    """Возвращает (текст с пингами или None, embed)."""
    gid = guild.id if guild else None
    e = discord.Embed(
        title=cfg["embed_title"] or None,
        description=cfg["embed_intro"] or None,
        colour=_colour(cfg),
        timestamp=discord.utils.utcnow(),
    )
    if guild and guild.icon:
        e.set_thumbnail(url=guild.icon.url)
    ids: list[int] = []
    for field, _ in FIELDS:
        members = st.get(field, []) if st else []
        rule = cfg["rules"].get(field, "")
        quoted = "\n".join(f"> {x}" for x in rule.splitlines()) if rule else ""
        room = 980 - len(quoted)
        if not members:
            people = cfg["fallbacks"][field]
        elif len(members) <= 15:
            people = "\n".join(f"▸ <@{u}>" for u in members)
        else:
            people = clip_mentions(members, room)
        name = ANN_NAMES[field] + (f" · {len(members)} чел." if members else "")
        e.add_field(name=name, value="\n".join(x for x in (quoted, people) if x)[:1024] + "\n\u200b", inline=False)
        ids += [u for u in members if u not in ids]
    pay = []
    if cfg["tax"]["enabled"]:
        pay.append(f"▸ Налог, в том числе наперёд: {cmd_mention('tax pay', gid)}")
    if cfg["fines"]["announce_hint"]:
        pay.append(f"▸ Штрафы: {cmd_mention('fines profile', gid)}")
    if pay:
        e.add_field(name="💳 Как оплатить", value="\n".join(pay), inline=False)
    if cfg["embed_footer"]:
        e.set_footer(text=cfg["embed_footer"], icon_url=guild.icon.url if guild and guild.icon else None)
    if cfg["embed_image"]:
        e.set_image(url=cfg["embed_image"])
    pings = [f"<@&{r}>" for r in cfg["ping_roles"]] + [f"<@{u}>" for u in ids]
    return (" ".join(pings)[:2000] or None), polish(e, gid)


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
        e.add_field(name=label, value=clip_mentions(st.get(field, [])) or "—", inline=False)
    return e


async def check(interaction: discord.Interaction, cfg: dict, st: Optional[dict], action: str) -> bool:
    """Проверка состояния сообщения и прав на конкретное действие. Выполняется при КАЖДОМ нажатии,
    поэтому заморозка и отозванный доступ действуют и на уже открытые меню."""
    if not st or st.get("message_id") != interaction.message.id:
        await say(interaction, "Это сообщение устарело.", ephemeral=True)
        return False
    if st.get("closed"):
        await say(interaction, "Объявление уже отправлено.", ephemeral=True)
        return False
    if not has_access(interaction.user, cfg, action):
        # Перерисовываем сообщение, чтобы выбор отказанного пользователя не «залип» на его экране
        await redraw(interaction, embed=build_embed(st), view=CollectView(st))
        await follow(interaction, 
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
            disabled=bool(st.get("locked") or st.get("closed") or len(st.get(field, [])) > 25),
            default_values=[
                discord.SelectDefaultValue(id=i, type=discord.SelectDefaultValueType.user)
                for i in st.get(field, [])[:25]
            ],
        )
        self.field = field

    async def callback(self, interaction: discord.Interaction):
        cfg = bot.store.cfg(interaction.guild_id)
        st = cfg["state"]
        action = f"fill_{self.field}"
        if not await check(interaction, cfg, st, action):
            return
        if st.get("locked"):
            await redraw(interaction, embed=build_embed(st), view=CollectView(st))
            await follow(interaction, "🔒 Списки зафиксированы. Сначала нажмите «Внести изменения».",
                                            ephemeral=True)
            return
        old, new = set(st[self.field]), [u.id for u in self.values]
        st[self.field] = new
        bot.store.save()
        await redraw(interaction, embed=build_embed(st), view=CollectView(st))
        if old != set(new):
            await audit(interaction.guild, cfg, interaction.user.id, "action",
                        f"Список «{FIELD_LABELS[self.field]}»: добавлено {len(set(new) - old)}, убрано {len(old - set(new))}",
                        override_for(interaction.user, cfg, action))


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
        await redraw(interaction, embed=build_embed(st), view=CollectView(st))
        await audit(interaction.guild, cfg, interaction.user.id, "action",
                    "Списки зафиксированы" if st["locked"] else "Фиксация снята, списки открыты для изменений",
                    override_for(interaction.user, cfg, action))


class CollectView(discord.ui.View):
    def __init__(self, st: Optional[dict] = None):
        super().__init__(timeout=None)
        for field, label in FIELDS:
            self.add_item(FieldSelect(field, label, st))
        self.add_item(ToggleButton(st))


# ───────────────────────────── резервная копия на GitHub ─────────────────────────────
# GITHUB_TOKEN и GITHUB_BACKUP_REPO («логин/репозиторий», только приватный). Копия — файл data.json в репозитории,
# прежние версии остаются в истории коммитов. Токен нигде не выводится.
BACKUP_FILE = "data.json"
BACKUP_MINUTES = 10
backup_state = {"sha": None, "hash": None, "at": 0, "error": None}


def backup_enabled() -> bool:
    return bool(os.getenv("GITHUB_TOKEN", "").strip() and os.getenv("GITHUB_BACKUP_REPO", "").strip())


def github_request(method: str, path: str = "", body: Optional[dict] = None, raw: bool = False):
    """Запрос к репозиторию копий. Возвращает (код, ответ)."""
    repo = os.getenv("GITHUB_BACKUP_REPO", "").strip().strip("/")
    req = urllib.request.Request(
        f"https://api.github.com/repos/{repo}{path}", method=method,
        data=json.dumps(body).encode() if body else None,
        headers={"Authorization": f"Bearer {os.getenv('GITHUB_TOKEN', '').strip()}",
                 "Accept": "application/vnd.github.raw+json" if raw else "application/vnd.github+json",
                 "User-Agent": "discord-bot-backup"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            data = r.read()
            return r.status, data if raw else json.loads(data or b"{}")
    except urllib.error.HTTPError as e:
        return e.code, None


def check_private_repo():
    code, info = github_request("GET")
    if code != 200:
        raise RuntimeError(f"репозиторий недоступен (код {code}): проверьте GITHUB_BACKUP_REPO и права токена")
    if not info.get("private"):
        raise RuntimeError("репозиторий открытый: данные бота можно хранить только в приватном")


def restore_backup(path: Path):
    """Если локальных данных нет, восстанавливает их из копии. При сбое останавливает запуск,
    чтобы пустые данные не заменили копию."""
    if not backup_enabled() or path.exists():
        return
    try:
        check_private_repo()
        code, data = github_request("GET", f"/contents/{BACKUP_FILE}", raw=True)
        if code == 404:
            return log.info("Копии на GitHub ещё нет: начинаю с пустых данных")
        if code != 200:
            raise RuntimeError(f"не удалось скачать копию (код {code})")
        json.loads(data.decode("utf-8"))              # повреждённый файл не принимаем
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        log.info("Данные восстановлены из копии на GitHub")
    except Exception as e:
        raise SystemExit(f"Восстановление данных не удалось, запуск остановлен: {e}")


def upload_backup(path: Path, force: bool = False) -> str:
    """Отправляет копию, если данные изменились. Возвращает результат словами."""
    if not path.exists():
        return "файла данных ещё нет"
    data = path.read_bytes()
    if not any(k != "__global__" for k in json.loads(data.decode("utf-8"))):
        return "данных пока нет, копию не меняю"
    digest = hashlib.sha256(data).hexdigest()
    if digest == backup_state["hash"] and not force:
        return "изменений нет"
    check_private_repo()
    code, info = github_request("GET", f"/contents/{BACKUP_FILE}")
    if code not in (200, 404):
        raise RuntimeError(f"не удалось проверить копию (код {code})")
    sha = info.get("sha") if code == 200 else None
    blob = hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()
    if sha != blob:
        body = {"message": f"Копия данных {datetime.now(ZoneInfo('UTC')):%Y-%m-%d %H:%M} UTC",
                "content": base64.b64encode(data).decode()}
        if sha:
            body["sha"] = sha
        code, _ = github_request("PUT", f"/contents/{BACKUP_FILE}", body)
        if code not in (200, 201):
            raise RuntimeError(f"GitHub не принял копию (код {code}): нужно право Contents: Read and write")
    backup_state.update(hash=digest, at=int(time.time()), error=None)
    return "копия сохранена"


async def run_backup(force: bool = False) -> str:
    try:
        return await asyncio.to_thread(upload_backup, DATA_FILE, force)
    except Exception as e:                  # сеть, права, неверный репозиторий
        backup_state["error"] = str(e)[:300]
        log.warning("Резервная копия не сохранена: %s", e)
        return f"ошибка: {backup_state['error']}"


@tasks.loop(minutes=BACKUP_MINUTES)
async def backup_loop():
    await run_backup()


# ───────────────────────────── бот ─────────────────────────────
class CommunityBot(discord.Client):
    def __init__(self):
        intents = discord.Intents.default()
        intents.members = os.getenv("MEMBERS_INTENT", "").strip() == "1"   # нужен только для налога по роли
        super().__init__(intents=intents)
        self.tree = app_commands.CommandTree(self)
        restore_backup(DATA_FILE)
        self.store = Store(DATA_FILE)
        self._guilds_synced = False
        self.cmd_ids: dict[str, int] = {}    # название команды верхнего уровня -> ID (для упоминаний команд)
        self.guild_cmd_ids: dict[int, dict] = {}   # то же для копий команд на конкретных серверах
        self.creator_ids: set[int] = set()   # основной создатель (+ CREATOR_IDS)
        self.team_ids: set[int] = set()      # остальные участники команды разработчиков (если бот создан командой)
        self.team_name: Optional[str] = None
        self.started_at = time.time()

    async def load_creator(self):
        """Создатель — владелец приложения (для команды разработчиков — владелец команды, а остальные участники
        команды попадают в team_ids). Дополнительно: CREATOR_IDS из окружения."""
        ids, team, name, ok = set(), set(), None, False
        try:
            info = await self.application_info()
            if info.team:
                ids.add(info.team.owner_id)
                name = info.team.name
                for m in info.team.members:
                    if getattr(getattr(m, "membership_state", None), "name", "accepted") != "invited":
                        team.add(m.id)
            else:
                ids.add(info.owner.id)
            ok = True
        except Exception:
            log.exception("Не удалось определить создателя бота через Discord API")
        for part in os.getenv("CREATOR_IDS", "").replace(";", ",").split(","):
            if part.strip().isdigit():
                ids.add(int(part.strip()))
        if ok or not self.creator_ids:
            self.creator_ids, self.team_ids, self.team_name = ids, team - ids, name
            log.info("Создатель бота: %s. Команда разработчиков%s: %s", ", ".join(map(str, ids)) or "не определён",
                     f" «{name}»" if name else "", ", ".join(map(str, self.team_ids)) or "нет")

    async def setup_hook(self):
        await self.load_creator()
        self.tree.add_command(ann)
        self.tree.add_command(rg)
        self.tree.add_command(fz)
        self.tree.add_command(cg)
        self.tree.add_command(au)
        self.tree.add_command(fn)
        self.tree.add_command(cl)
        self.tree.add_command(fm)
        self.tree.add_command(tx)
        self.tree.add_command(sg)
        self.tree.add_command(ig)
        self.add_dynamic_items(FineButton, FinePageButton, FineListButton, FamButton, HelpSelect, HelpPageButton, TaxButton, TaxMenuButton, IdeaButton, IdeaOpenButton, WelcomeHelpButton, TaxDMButton, DashButton)   # кнопки штрафов работают и после перезапуска бота
        self.add_view(PanelView())  # кнопки панели работают на любом сообщении панели
        log.info("Версия бота: %s. /ann: %s. /roster: %s. /freeze: %s. /creator: %s. /audit: %s. /fines: %s. /cleanup: %s. /family: %s", BOT_VERSION,
                 ", ".join(c.name for c in ann.commands), ", ".join(c.name for c in rg.commands),
                 ", ".join(c.name for c in fz.commands), ", ".join(c.name for c in cg.commands),
                 ", ".join(c.name for c in au.commands), ", ".join(c.name for c in fn.commands), ", ".join(c.name for c in cl.commands), ", ".join(c.name for c in fm.commands))
        for line in help_integrity():   # справка должна знать обо всех командах
            log.warning("Справка /help: %s", line)
        if not SYNC_GUILDS:
            try:
                synced = await self.tree.sync()
                self.cmd_ids.update({c.name: c.id for c in synced})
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
        freeze_watch.start()
        fines_watch.start()
        tax_watch.start()
        if backup_enabled():
            backup_loop.start()
        cleanup_loop.start()
        family_watch.start()
        creator_refresh.start()

    async def sync_guild(self, guild: discord.Guild) -> bool:
        try:
            self.tree.copy_global_to(guild=guild)
            synced = await self.tree.sync(guild=guild)
            self.guild_cmd_ids[guild.id] = {c.name: c.id for c in synced}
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

        await self.load_command_ids()

    async def load_command_ids(self):
        """Узнаёт ID команд, чтобы упоминания оставались кликабельными и после перезапуска."""
        for guild in [None] + list(self.guilds):
            try:
                found = {c.name: c.id for c in await self.tree.fetch_commands(guild=guild)}
            except discord.HTTPException:
                log.warning("Не удалось получить ID команд (%s)", guild.name if guild else "глобальные")
                continue
            if guild is None:
                self.cmd_ids.update(found)
            elif found:
                self.guild_cmd_ids[guild.id] = found

    async def close(self):
        if backup_enabled() and not self.is_closed():
            await run_backup()              # последняя копия перед остановкой
        await super().close()

    async def on_guild_join(self, guild: discord.Guild):
        try:
            # если глобальные команды удалены (/ann resync clear_global), новому серверу нужна своя копия
            if SYNC_GUILDS or not await self.tree.fetch_commands():
                await self.sync_guild(guild)
        except discord.HTTPException:
            log.exception("Не удалось проверить команды для «%s»", guild.name)
        await send_welcome(guild)


bot = CommunityBot()


def fill_pings(cfg: dict) -> str:
    """Упоминания всех, кому выдан доступ вносить данные."""
    roles, users = [], []
    for f, _ in FIELDS:
        acc = cfg["access"][f"fill_{f}"]
        roles += [r for r in acc["roles"] if r not in roles]
        users += [u for u in acc["users"] if u not in users]
    return " ".join([f"<@&{r}>" for r in roles] + [f"<@{u}>" for u in users])


async def send_reminder(guild: discord.Guild, cfg: dict, st: dict):
    ch = guild.get_channel(st["channel_id"])
    if not isinstance(ch, discord.abc.Messageable):
        return
    empty = [label for field, label in FIELDS if not st.get(field)]
    link = f"https://discord.com/channels/{guild.id}/{st['channel_id']}/{st['message_id']}"
    text = (f"⏰ Объявление <t:{st['announce_ts']}:R>, а списки ещё не зафиксированы.\n"
            + (f"Пока пусто: {', '.join(empty)}.\n" if empty else "") + f"[Открыть сбор данных]({link})")
    ping = fill_pings(cfg) if cfg["collect_ping"] else ""
    await ch.send(ping or None, embed=card(text, guild.id),
                  allowed_mentions=discord.AllowedMentions(roles=True, users=True))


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
    if cfg["tax"]["enabled"]:
        cycle = ann_dt.date().isoformat()
        st.update(tax_lists(guild, cfg, cycle), tax=cycle)
    content = None
    if cfg["collect_ping"]:
        ping = fill_pings(cfg)
        if ping:
            content = ping      # само приглашение — в карточке сбора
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
            nxt = upcoming(cfg)
            in_window = datetime.now(ZoneInfo(cfg["tz"])) >= nxt - timedelta(minutes=cfg["lead"])
            mark = nxt.isoformat() if in_window else None
    if mark:
        cfg["last_announce"] = mark
        bot.store.save()

    # Пинги сверху (обычным текстом), под ними — embed с объявлением
    cycle = None
    if cfg["tax"]["enabled"]:
        # mark пуст, если отправляют задолго до срока: тогда неделя не подводится
        cycle = datetime.fromisoformat(mark).date().isoformat() if mark else upcoming(cfg).date().isoformat()
        st = tax_announce_state(guild, cfg, st, cycle)
    await ch.send(**announcement_message(cfg, st, guild),
                  allowed_mentions=discord.AllowedMentions(users=True, roles=True))
    if cycle and mark:
        await tax_commit(guild, cfg, cycle, st)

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


async def do_send_collect(guild: discord.Guild, cfg: dict, force: bool = False, actor=None) -> str:
    """Досрочный сбор. Возвращает текст ответа для пользователя."""
    try:
        key = upcoming(cfg).isoformat()
        st = cfg["state"]
        if not force and cfg["last_announce"] == key:
            return "ℹ️ Объявление на эту дату уже отправлено."
        if not force and st and st.get("key") == key and not st.get("closed"):
            link = f"https://discord.com/channels/{guild.id}/{st['channel_id']}/{st['message_id']}"
            return (f"ℹ️ Сбор уже начат: {link}\n"
                    "Чтобы создать заново, используйте `/ann send_collect` с параметром `force: True`.")
        msg = await send_collect(guild, cfg, upcoming(cfg))
        if actor is not None:
            await audit(guild, cfg, actor.id, "action", "Досрочно отправлен сбор информации",
                        override_for(actor, cfg, "send_collect"))
        return f"✅ Сбор создан: {msg.jump_url}"
    except Exception as e:
        return f"❌ {e}"


async def do_send_announce(guild: discord.Guild, cfg: dict, actor=None) -> str:
    try:
        await send_announcement(guild, cfg, None, manual=True)
        if actor is not None:
            await audit(guild, cfg, actor.id, "action", "Досрочно отправлено объявление",
                        override_for(actor, cfg, "send_announce"))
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
        # права проверяются заново в момент подтверждения: заморозка могла включиться, пока окно было открыто
        if not has_access(interaction.user, cfg, "send_announce"):
            return await redraw(interaction, content=deny_text("send_announce", cfg), view=None)
        await redraw(interaction, content="⏳ Отправляю…", view=None)
        await rewrite(interaction, 
            content=await do_send_announce(interaction.guild, cfg, interaction.user))

    @discord.ui.button(label="Отмена", style=discord.ButtonStyle.secondary)
    async def no(self, interaction: discord.Interaction, button: discord.ui.Button):
        await redraw(interaction, content="Отменено.", view=None)


class PanelView(discord.ui.View):
    """Постоянная панель с кнопками досрочной отправки. Доступ — по спискам /ann access_send_*."""

    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="Отправить сбор информации", emoji="📋",
                       style=discord.ButtonStyle.primary, custom_id="panel:collect")
    async def collect_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        cfg = bot.store.cfg(interaction.guild_id)
        if not has_access(interaction.user, cfg, "send_collect"):
            return await say(interaction, deny_text("send_collect", cfg), ephemeral=True)
        await interaction.response.defer(ephemeral=True)
        await follow(interaction, 
            await do_send_collect(interaction.guild, cfg, False, interaction.user), ephemeral=True)

    @discord.ui.button(label="Мои штрафы", emoji="💸",
                       style=discord.ButtonStyle.secondary, custom_id="panel:fines")
    async def fines_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        cfg = bot.store.cfg(interaction.guild_id)
        embed, view = build_profile(interaction.guild, cfg, interaction.user.id, interaction.user, 0)
        await say(interaction, embed=embed, view=view, ephemeral=True)

    @discord.ui.button(label="Отправить объявление", emoji="📣",
                       style=discord.ButtonStyle.danger, custom_id="panel:announce")
    async def announce_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        cfg = bot.store.cfg(interaction.guild_id)
        if not has_access(interaction.user, cfg, "send_announce"):
            return await say(interaction, deny_text("send_announce", cfg), ephemeral=True)
        await say(interaction, 
            "Отправить объявление **прямо сейчас** с текущими данными?",
            view=ConfirmAnnounceView(), ephemeral=True)


async def apply_schedule_change(guild: discord.Guild, cfg: dict) -> str:
    """После смены расписания/пояса переносит открытый сбор на новое время, чтобы данные не потерялись."""
    note = ""
    if cfg["skip"]:          # при смене дня пропуск переезжает на новый день той же недели
        day = datetime.fromisoformat(cfg["skip"]).date()
        cfg["skip"] = (day + timedelta(days=cfg["weekday"] - day.weekday())).isoformat()
    nxt = upcoming(cfg)
    st = cfg["state"]
    if st and not st.get("closed"):
        st["key"], st["announce_ts"] = nxt.isoformat(), int(nxt.timestamp())
        if st.get("tax"):
            st["tax"] = nxt.date().isoformat()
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
                if cfg["skip"] == d.isoformat():
                    continue
                key = ann_dt.isoformat()
                st = cfg["state"]
                collect_exists = bool(st and st.get("key") == key)
                if (col <= now < ann_dt and cfg["last_collect"] != key
                        and cfg["last_announce"] != key and not collect_exists):
                    cfg["last_collect"] = key
                    bot.store.save()
                    await send_collect(guild, cfg, ann_dt)
                    await audit(guild, cfg, 0, "action", "Плановый сбор информации создан")
                if (0 < cfg["remind"] < cfg["lead"] and st and st.get("key") == key
                        and not (st.get("closed") or st.get("locked") or st.get("reminded"))
                        and ann_dt - timedelta(minutes=cfg["remind"]) <= now < ann_dt):
                    st["reminded"] = True
                    bot.store.save()
                    await send_reminder(guild, cfg, st)
                if ann_dt <= now < ann_dt + timedelta(minutes=15) and cfg["last_announce"] != key:
                    cfg["last_announce"] = key
                    bot.store.save()
                    await send_announcement(guild, cfg, key)
                    await audit(guild, cfg, 0, "action", "Плановое объявление отправлено")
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
    team = ""
    if bot.team_ids:
        team = (f"\nКоманда «{bot.team_name}»: {len(bot.team_ids)} чел. — "
                f"{'тоже без ограничений' if team_mode_on() else 'без особых прав (режим команды выключен)'}")
    e.add_field(
        name="👑 Привилегии",
        value=(f"Создатель бота: {creators} — без ограничений{team}\n"
               f"Иммунитет владельца сервера: **{'включён' if cfg['owner_immunity'] else 'выключен'}**"),
        inline=False)
    e.add_field(
        name="🔒 Режим заморозки",
        value=(f"**ВКЛЮЧЁН** с <t:{fr['since']}:F> (<@{fr['by']}>)"
               + (f"\nПричина: {fr['reason']}" if fr["reason"] else "")
               + (f"\nВыключится автоматически <t:{fr['until']}:R>" if fr.get("until") else "")
               if fr["enabled"] else "выключен"),
        inline=False)
    e.add_field(name="📒 Журнал",
                value=(f"Канал: {'<#%d>' % cfg['log_channel'] if cfg['log_channel'] else 'не задан'} · "
                       f"записей в журнале: {len(cfg['journal'])} (`/audit recent`)"),
                inline=False)
    try:
        nxt = upcoming(cfg)
        col = nxt - timedelta(minutes=cfg["lead"])
        sched = (f"{DAYS[cfg['weekday']]}, {cfg['time']} ({cfg['tz']})\n"
                 f"Сбор данных — за **{cfg['lead']}** мин.\n"
                 f"Ближайший сбор: <t:{int(col.timestamp())}:F>\n"
                 f"Ближайшее объявление: <t:{int(nxt.timestamp())}:F>\n"
                 f"Напоминание о сборе: {'за %d мин.' % cfg['remind'] if cfg['remind'] else 'выключено'}")
        if nxt != next_announce(cfg):
            sched += f"\n⏭ Объявление {next_announce(cfg):%d.%m} пропускается"
    except Exception:
        sched = "—"
    e.add_field(name="🗓 Расписание", value=sched, inline=False)

    ach = f"<#{cfg['announce_channel']}>" if cfg["announce_channel"] else "не задан"
    cch = f"<#{cfg['collect_channel']}>" if cfg["collect_channel"] else "не задан"
    fch = f"<#{cfg['fines']['channel']}>" if cfg["fines"]["channel"] else "не задан"
    e.add_field(name="📍 Каналы",
                value=f"Объявления: {ach}\nСбор данных: {cch}\nЗаявки по штрафам: {fch}", inline=False)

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

    fi = cfg["fines"]
    sm = fines_summary(cfg)
    fcount = lambda status: sum(1 for x in fi["items"].values() if x["status"] == status)
    e.add_field(
        name="💸 Штрафы",
        value=(f"Канал заявок: {'<#%d>' % fi['channel'] if fi['channel'] else 'не задан'}\n"
               f"Выписывают: {format_access(fi['access']['issue'])}\nРассматривают: {format_access(fi['access']['review'])}\n"
               f"На рассмотрении: {fcount('pending')} · Выписано: {fcount('active')} · "
               f"Оплата на проверке: {fcount('payment')} · Обжалуется: {fcount('appeal')} · ⏰ Просрочено: {sm['overdue']}\n"
               f"Срок по умолчанию: {str(fi['due_days']) + ' дн.' if fi['due_days'] else 'нет'} · "
               f"ЛС-уведомления: {'вкл' if fi['notify_dm'] else 'выкл'} · "
               f"запрет рассматривать свои штрафы: {'вкл' if fi['self_review'] else 'выкл'}")[:1024],
        inline=False)

    fa = cfg["family"]
    e.add_field(name="💞 Семейные команды",
                value=(f"{'включены' if fa['enabled'] else 'выключены'}"
                       + (f", только в <#{fa['channel']}>" if fa["channel"] else ", в любом канале")
                       + f" · пар: {len(fa['spouse']) // 2} · лучших друзей: {len(fa['bestie']) // 2} · "
                       f"усыновлений: {sum(len(v) for v in fa['parents'].values())} · подарков: {fa['gifts_total']}"), inline=False)

    cu = cfg["cleanup"]
    def _auto(t):
        a = cu[t]
        return (f"каждые {a['every_days']} дн., хранить {a['keep_days']} дн., следующая <t:{a['next']}:R>"
                if a["every_days"] and a.get("next") else "выключена")
    e.add_field(name="🧹 Автоочистка", value=f"Журнал: {_auto('journal')}\nЗавершённые штрафы: {_auto('fines')}", inline=False)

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
NOT_LOGGED_ANN = FREEZE_OPEN_ANN | ACCESS_LIST_ANN   # эти команды в журнал не пишутся (access_* пишут подробнее сами)


def ann_decision(user: discord.Member, cfg: dict, name: str, creator: bool = True):
    """Решение о доступе к настройкам: (разрешено, текст отказа). Используется при вызове команды /ann и повторно
    при отправке окон, выборе в меню и подтверждениях, так что заморозка действует и на уже открытые окна."""
    if name in ACCESS_LIST_ANN or privileged(user, cfg, creator):
        return True, ""
    if frozen(cfg):
        who = "создателю бота" + (" и его команде" if team_mode_on() and bot.team_ids else "")
        if cfg["owner_immunity"]:
            who += ", владельцу сервера"
        ok = is_freeze_controller(user, cfg, creator) or (is_manager(user) and name in FREEZE_OPEN_ANN)
        return ok, (f"🔒 Включён режим заморозки: настройки бота доступны только {who} "
                    "и тем, кого добавили командой `/freeze control`.")
    return is_manager(user), "🚫 Команды настройки доступны только участникам с правом «Управление сервером»."


class AnnGroup(app_commands.Group):
    """Команды /ann видны всем, выполняет их тот, кому разрешает ann_decision()."""

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        cfg = bot.store.cfg(interaction.guild_id)
        name = interaction.command.name if interaction.command else ""
        ok, text = ann_decision(interaction.user, cfg, name)
        if not ok:
            await say(interaction, text, ephemeral=True)
            return False
        if name not in NOT_LOGGED_ANN and not name.startswith("access_"):
            override = is_creator(interaction.user) and not ann_decision(interaction.user, cfg, name, False)[0]
            await audit(interaction.guild, cfg, interaction.user.id, "settings", f"Команда `/ann {name}`", override)
        return True


ann = AnnGroup(
    name="ann",
    description="Настройка бота: объявления, сбор данных, права, статус",
    guild_only=True,
)


@ann.command(name="channels", description="Каналы: куда слать объявление и где собирать данные")
async def cmd_channels(i: discord.Interaction, announce: discord.TextChannel, collect: discord.TextChannel):
    cfg = bot.store.cfg(i.guild_id)
    cfg["announce_channel"], cfg["collect_channel"] = announce.id, collect.id
    bot.store.save()
    await say(i, 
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


def server_choices(interaction: discord.Interaction, current: str,
                   allowed=None) -> list[app_commands.Choice[str]]:
    """Список серверов «Название (ID)» для параметра server_id. Создатель бота видит все серверы бота,
    остальные — только текущий: названия чужих серверов не раскрываются."""
    if is_creator(interaction.user):
        guilds = sorted(bot.guilds, key=lambda g: (g.id != interaction.guild_id, g.name.lower()))
    else:
        guilds = [interaction.guild] if interaction.guild else []
    q = current.lower().strip()
    out = []
    for g in guilds:
        if q not in g.name.lower() and q not in str(g.id):
            continue
        if allowed is not None and not allowed(g):
            continue
        tail = f" ({g.id})"
        out.append(app_commands.Choice(name=g.name[:100 - len(tail)] + tail, value=str(g.id)))
        if len(out) >= 25:          # больше Discord не показывает, остальные находятся поиском
            break
    return out


async def server_ac(interaction: discord.Interaction, current: str) -> list[app_commands.Choice[str]]:
    return server_choices(interaction, current)


async def frozen_server_ac(interaction: discord.Interaction, current: str) -> list[app_commands.Choice[str]]:
    return server_choices(interaction, current, lambda g: frozen(bot.store.cfg(g.id)))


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
        ok, text = ann_decision(interaction.user, cfg, "timezone")   # меню могло быть открыто до заморозки
        if not ok:
            return await redraw(interaction, content=text, view=None)
        cfg["tz"] = self.values[0]
        await audit(interaction.guild, cfg, interaction.user.id, "settings", f"Часовой пояс: {self.values[0]}",
                    is_creator(interaction.user) and not ann_decision(interaction.user, cfg, "timezone", False)[0])
        await interaction.response.defer()
        info = await apply_schedule_change(interaction.guild, cfg)
        await rewrite(interaction, 
            content=f"✅ Часовой пояс: **{cfg['tz']}** ({tz_offset_label(cfg['tz'])})\n{info}", view=None)


class TimezoneView(discord.ui.View):
    def __init__(self, current: str):
        super().__init__(timeout=180)
        self.add_item(TimezoneSelect(current))


@ann.command(name="timezone", description="Выбрать часовой пояс из списка")
async def cmd_timezone(i: discord.Interaction):
    cfg = bot.store.cfg(i.guild_id)
    await say(i, 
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
            return await follow(i, "❌ Неверное время. Нужен формат ЧЧ:ММ, например 18:00.", ephemeral=True)
        cfg["time"] = f"{h:02d}:{m:02d}"
    if tz:
        if tz not in ALL_ZONES:
            return await follow(i, 
                "❌ Такого часового пояса нет. Выберите из подсказок или используйте `/ann timezone`.",
                ephemeral=True)
        cfg["tz"] = tz
    if day is not None:
        cfg["weekday"] = day.value
    if lead is not None:
        cfg["lead"] = lead
    info = await apply_schedule_change(i.guild, cfg)
    await follow(i, 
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
        ok, text = ann_decision(i.user, bot.store.cfg(i.guild_id), "embed")   # заморозка могла включиться за время ввода
        if not ok:
            return await say(i, text, ephemeral=True)
        colour, image = str(self.colour).strip(), str(self.image).strip()
        if colour and not _hex_ok(colour):
            return await say(i, "❌ Цвет должен быть в формате #RRGGBB.", ephemeral=True)
        if image and not image.startswith(("http://", "https://")):
            return await say(i, "❌ Ссылка на картинку должна начинаться с http(s)://", ephemeral=True)
        cfg = bot.store.cfg(i.guild_id)
        cfg["embed_title"] = str(self.e_title).strip()
        cfg["embed_intro"] = str(self.intro).strip()
        cfg["embed_colour"] = ("#" + colour.lstrip("#").upper()) if colour else "#E74C3C"
        cfg["embed_footer"] = str(self.footer).strip()
        cfg["embed_image"] = image or None
        bot.store.save()
        await audit(i.guild, cfg, i.user.id, "settings", "Изменено оформление объявления (`/ann embed`)",
                    is_creator(i.user) and not ann_decision(i.user, cfg, "embed", False)[0])
        await say(i, "✅ Оформление сохранено. Проверьте: `/ann preview`", ephemeral=True)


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
        ok, text = ann_decision(i.user, cfg, "rules")
        if not ok:
            return await say(i, text, ephemeral=True)
        cfg["rules"] = {"warn1": str(self.warn1).strip(), "warn2": str(self.warn2).strip(),
                        "nopromo": str(self.nopromo).strip()}
        bot.store.save()
        await audit(i.guild, cfg, i.user.id, "settings", "Изменены тексты условий (`/ann rules`)",
                    is_creator(i.user) and not ann_decision(i.user, cfg, "rules", False)[0])
        await say(i, "✅ Тексты сохранены. Проверьте: `/ann preview`", ephemeral=True)


@ann.command(name="embed", description="Оформление: заголовок, вступление, цвет, подпись, картинка")
async def cmd_embed(i: discord.Interaction):
    await i.response.send_modal(EmbedModal(bot.store.cfg(i.guild_id)))


@ann.command(name="rules", description="Тексты условий под каждым предупреждением")
async def cmd_rules(i: discord.Interaction):
    await i.response.send_modal(RulesModal(bot.store.cfg(i.guild_id)))


@ann.command(name="ping_role", description="Пинговать роль над объявлением (или перестать)")
async def cmd_ping_role(i: discord.Interaction, role: discord.Role, enabled: bool = True):
    lst = bot.store.cfg(i.guild_id)["ping_roles"]
    if enabled and role.id not in lst:
        lst.append(role.id)
    if not enabled and role.id in lst:
        lst.remove(role.id)
    bot.store.save()
    await say(i, f"✅ {role.mention}: {'пингуется' if enabled else 'не пингуется'}",
                                  ephemeral=True, allowed_mentions=discord.AllowedMentions.none())


@ann.command(name="fallback", description="Что подставлять в поле, если данные не внесены")
@app_commands.choices(field=[app_commands.Choice(name=l, value=k) for k, l in FIELDS])
async def cmd_fallback(i: discord.Interaction, field: app_commands.Choice[str], text: app_commands.Range[str, 1, 200]):
    bot.store.cfg(i.guild_id)["fallbacks"][field.value] = text
    bot.store.save()
    await say(i, f"✅ «{field.name}» по умолчанию: {text}", ephemeral=True)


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
        await audit(i.guild, cfg, i.user.id, "access",
                    f"{label}: {target.mention} — {'доступ выдан' if enabled else 'доступ убран'}",
                    is_creator(i.user) and not ann_decision(i.user, cfg, f"access_{action}", False)[0])
        await say(i, 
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
    await audit(i.guild, cfg, i.user.id, "access", f"{action.name}: список доступа очищен",
                is_creator(i.user) and not ann_decision(i.user, cfg, "access_clear", False)[0])
    await say(i, f"✅ **{action.name}**: список очищен, доступ только у администраторов.",
                                  ephemeral=True)


@ann.command(name="use_unfixed", description="Использовать выбранное, даже если не нажали «Зафиксировать»")
async def cmd_use_unfixed(i: discord.Interaction, enabled: bool):
    bot.store.cfg(i.guild_id)["use_unfixed"] = enabled
    bot.store.save()
    await say(i, f"✅ {'Да' if enabled else 'Нет'}", ephemeral=True)


@ann.command(name="collect_ping", description="Пинговать тех, кто вносит данные, при создании сбора")
async def cmd_collect_ping(i: discord.Interaction, enabled: bool):
    bot.store.cfg(i.guild_id)["collect_ping"] = enabled
    bot.store.save()
    await say(i, f"✅ {'Да' if enabled else 'Нет'}", ephemeral=True)


@ann.command(name="status", description="Все настройки, права доступа и текущее состояние")
async def cmd_status(i: discord.Interaction):
    await say(i, embed=build_status(bot.store.cfg(i.guild_id), i.guild_id), ephemeral=True)


@ann.command(name="preview", description="Показать объявление с текущими данными (только вам)")
async def cmd_preview(i: discord.Interaction):
    cfg = bot.store.cfg(i.guild_id)
    await say(i, **announcement_message(cfg, cfg["state"], i.guild), ephemeral=True,
                                  allowed_mentions=discord.AllowedMentions.none())


async def move_collect(guild: discord.Guild, cfg: dict, old_dt: datetime, new_dt: datetime) -> bool:
    """Переносит открытый сбор на другую дату, чтобы внесённые данные не пропали."""
    st = cfg["state"]
    if not st or st.get("closed") or st.get("key") != old_dt.isoformat():
        return False
    st.update(key=new_dt.isoformat(), announce_ts=int(new_dt.timestamp()), reminded=False)
    if st.get("tax"):
        st.update(tax_lists(guild, cfg, new_dt.date().isoformat()), tax=new_dt.date().isoformat())
    bot.store.save()
    try:
        ch = guild.get_channel(st["channel_id"])
        if ch:
            await ch.get_partial_message(st["message_id"]).edit(embed=build_embed(st), view=CollectView(st))
    except discord.HTTPException:
        log.warning("Не удалось обновить сообщение сбора (guild %s)", guild.id)
    return True


@ann.command(name="skip", description="Пропустить ближайшее объявление, не меняя расписание")
@app_commands.describe(cancel="Да — отменить пропуск")
async def cmd_skip(i: discord.Interaction, cancel: bool = False):
    cfg = bot.store.cfg(i.guild_id)
    nxt = next_announce(cfg)
    active = bool(cfg["skip"]) and cfg["skip"] >= datetime.now(ZoneInfo(cfg["tz"])).date().isoformat()
    if cancel:
        if not active or cfg["skip"] != nxt.date().isoformat() and cfg["last_announce"] != nxt.isoformat():
            return await say(i, "ℹ️ Отменять нечего: пропуск не назначен.", ephemeral=True)
        day = datetime.fromisoformat(cfg["skip"]).date()
        skipped = ann_at(cfg, day)
        cfg["skip"] = None
        bot.store.save()
        await i.response.defer(ephemeral=True)
        await move_collect(i.guild, cfg, ann_at(cfg, day + timedelta(days=7)), skipped)
        return await follow(i, f"✅ Пропуск отменён, объявление <t:{int(skipped.timestamp())}:F> выйдет.",
                                     ephemeral=True)
    target = nxt
    if cfg["last_announce"] == nxt.isoformat():          # ближайшее уже отправлено досрочно
        target = ann_at(cfg, nxt.date() + timedelta(days=7))
    if active and cfg["skip"] == target.date().isoformat():
        return await say(i, "ℹ️ Это объявление уже пропускается. Отменить: `/ann skip cancel:True`.",
                                             ephemeral=True)
    after = ann_at(cfg, target.date() + timedelta(days=7))
    cfg["skip"] = target.date().isoformat()
    bot.store.save()
    await i.response.defer(ephemeral=True)
    moved = await move_collect(i.guild, cfg, target, after)
    await follow(i, 
        f"⏭ Объявление <t:{int(target.timestamp())}:F> пропущено. Следующее: <t:{int(after.timestamp())}:F>."
        + ("\nВнесённые данные перенесены на следующее объявление." if moved else ""), ephemeral=True)


@ann.command(name="remind", description="Напоминание о сборе данных перед объявлением")
@app_commands.describe(minutes="За сколько минут до объявления напомнить (0 — выключить)")
async def cmd_remind(i: discord.Interaction, minutes: app_commands.Range[int, 0, 10080]):
    cfg = bot.store.cfg(i.guild_id)
    if minutes and minutes >= cfg["lead"]:
        return await say(i, 
            f"❌ Сбор создаётся за {cfg['lead']} мин. до объявления, напоминание должно быть позже: "
            "укажите меньшее число или увеличьте `lead` в `/ann schedule`.", ephemeral=True)
    cfg["remind"] = minutes
    bot.store.save()
    await say(i, 
        f"✅ Напомню за {minutes} мин. до объявления, если списки не зафиксированы." if minutes
        else "✅ Напоминание выключено.", ephemeral=True)


# ───────────────────────────── досрочная отправка, панель, диагностика ─────────────────────────────
@ann.command(name="send_collect", description="Досрочно отправить сообщение сбора информации")
@app_commands.describe(force="Создать заново, даже если сбор уже начат")
async def cmd_send_collect(i: discord.Interaction, force: bool = False):
    cfg = bot.store.cfg(i.guild_id)
    if not has_access(i.user, cfg, "send_collect"):
        return await say(i, deny_text("send_collect", cfg), ephemeral=True)
    await i.response.defer(ephemeral=True)
    await follow(i, await do_send_collect(i.guild, cfg, force, i.user), ephemeral=True)


@ann.command(name="send_announce", description="Досрочно отправить объявление")
async def cmd_send_announce(i: discord.Interaction):
    cfg = bot.store.cfg(i.guild_id)
    if not has_access(i.user, cfg, "send_announce"):
        return await say(i, deny_text("send_announce", cfg), ephemeral=True)
    await i.response.defer(ephemeral=True)
    await follow(i, await do_send_announce(i.guild, cfg, i.user), ephemeral=True)


@ann.command(name="panel", description="Опубликовать панель с кнопками досрочной отправки")
@app_commands.describe(channel="Канал для панели (по умолчанию — текущий)")
async def cmd_panel(i: discord.Interaction, channel: Optional[discord.TextChannel] = None):
    ch = channel or i.channel
    e = discord.Embed(
        title="🎛 Панель досрочной отправки",
        description=("📋 **Отправить сбор информации** — создаёт сообщение для внесения списков.\n"
                     "📣 **Отправить объявление** — публикует объявление прямо сейчас (с подтверждением).\n"
                     "💸 **Мои штрафы** — ваш профиль штрафов (виден только вам, доступен всем).\n"
                     "📖 Справка по всем командам: `/help`.\n\n"
                     "Кнопки отправки работают только у тех, кому выдан доступ."),
        colour=discord.Colour.blurple())
    try:
        await ch.send(embed=polish(e, i.guild_id), view=PanelView())
    except discord.HTTPException as ex:
        return await say(i, f"❌ Не удалось отправить панель: {ex}", ephemeral=True)
    await say(i, f"✅ Панель опубликована в {ch.mention}", ephemeral=True)


@ann.command(name="resync", description="Диагностика: обновить команды бота на сервере и показать, что зарегистрировано")
@app_commands.describe(clear_global="Удалить глобальные копии команд (нужно, если команды показываются дважды)",
                       server_id="Сервер из списка (другой сервер — только создатель бота)",
                       all_servers="Обновить команды сразу на всех серверах (только создатель бота)")
@app_commands.autocomplete(server_id=server_ac)
async def cmd_resync(i: discord.Interaction, clear_global: bool = False, server_id: Optional[str] = None,
                     all_servers: bool = False):
    await i.response.defer(ephemeral=True)
    if all_servers:
        if not is_creator(i.user):
            return await follow(i, "🚫 Обновить команды на всех серверах может только создатель бота.", ephemeral=True)
        if server_id:
            return await follow(i, "❌ Выберите что-то одно: `server_id` или `all_servers`.", ephemeral=True)
        return await resync_all(i, clear_global)
    guild, remote = i.guild, False
    if server_id and server_id.strip() != str(i.guild_id):
        if not is_creator(i.user):
            return await follow(i, "🚫 Обновить команды на другом сервере по ID может только создатель бота"
                                         + (" и его команда." if team_mode_on() and bot.team_ids else "."), ephemeral=True)
        if not server_id.strip().isdigit():
            return await follow(i, "❌ Выберите сервер из списка (или впишите его ID цифрами).", ephemeral=True)
        guild, remote = bot.get_guild(int(server_id.strip())), True
        if guild is None:
            return await follow(i, "❌ Бот не состоит на сервере с таким ID.", ephemeral=True)

    def describe(cmds) -> str:
        parts = []
        for c in cmds:
            subs = [o.name for o in getattr(c, "options", []) if isinstance(o, app_commands.AppCommandGroup)]
            if subs:      # саму группу Discord ссылкой не делает, только полные команды
                links = " · ".join(cmd_mention(f"{c.name} {x}", i.guild_id) for x in subs)
                parts.append(f"**{c.name.capitalize()}** ({len(subs)})\n{links}")
            else:
                parts.append(cmd_mention(c.name, i.guild_id))
        return "\n\n".join(parts) or "—"

    lines = [f"Версия бота: **{BOT_VERSION}**" + (f" · сервер: **{guild.name}** (`{guild.id}`)" if remote else "")]
    try:
        bot.tree.copy_global_to(guild=guild)
        synced = await bot.tree.sync(guild=guild)
        bot.guild_cmd_ids[guild.id] = {c.name: c.id for c in synced}
        lines.append(f"✅ Команды на сервере «{guild.name}» обновлены:\n{describe(synced)}")
        if remote:
            await audit(guild, bot.store.cfg(guild.id), i.user.id, "settings",
                        "Принудительная синхронизация команд по ID сервера (`/ann resync`)", True)
    except discord.HTTPException as e:
        lines.append(f"❌ Не удалось обновить команды на сервере «{guild.name}»: {e}\n"
                     "Скорее всего, бот приглашён на него без scope `applications.commands`. "
                     "Пригласите бота заново (раздел 3 README).")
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
    pages, page = [], ""
    for block in "\n\n".join(lines).split("\n\n"):
        if page and len(page) + len(block) > 3800:
            pages.append(page)
            page = ""
        page = f"{page}\n\n{block}" if page else block
    for text in pages + [page]:
        await follow(i, text, ephemeral=True)


async def resync_all(i: discord.Interaction, clear_global: bool):
    done, failed = [], []
    for guild in list(bot.guilds):
        if await bot.sync_guild(guild):
            done.append(guild.name)
            await audit(guild, bot.store.cfg(guild.id), i.user.id, "settings",
                        "Синхронизация команд на всех серверах (`/ann resync`)", guild.id != i.guild_id)
        else:
            failed.append(f"{guild.name} (`{guild.id}`)")
    text = f"✅ Команды обновлены на серверах: **{len(done)}** из {len(done) + len(failed)}."
    if failed:
        text += ("\n\n❌ Не получилось:\n" + "\n".join(f"▸ {x}" for x in failed)[:2500]
                 + "\nСкорее всего, бот приглашён туда без scope `applications.commands`.")
    if clear_global and failed:
        text += "\n\n⚠️ Глобальные команды не удалял, чтобы эти серверы не остались без команд."
    elif clear_global:
        try:
            await bot.http.bulk_upsert_global_commands(bot.application_id, [])
            bot.cmd_ids.clear()
            text += "\n\n🧹 Глобальные копии удалены: дублей больше нет."
        except discord.HTTPException as e:
            text += f"\n\n❌ Не удалось удалить глобальные команды: {e}"
    await follow(i, text, ephemeral=True)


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


def can_manage_rosters(member: discord.Member, cfg: dict, creator: bool = True) -> bool:
    """Создание/удаление/оформление списков и выдача доступа. При заморозке — только по списку /roster manage_access."""
    if privileged(member, cfg, creator):
        return True
    if frozen(cfg):
        return in_access(member, cfg["freeze"]["roster_manage"])
    return is_manager(member)


def roster_access_ok(member: discord.Member, cfg: dict, r: dict, action: str, creator: bool = True) -> bool:
    """Обычно: управляющие могут всё, остальные — по спискам списка. При заморозке — только по спискам.
    Создатель бота и владелец сервера (с иммунитетом) не ограничены никогда."""
    if privileged(member, cfg, creator):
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
                f"только те, кому это разрешено командой `/roster manage_access` (и {exempt_who(cfg)}).")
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
        return await say(i, "❌ Список не найден. Выберите его из подсказок.", ephemeral=True)
    if not roster_access_ok(i.user, cfg, r, action):
        return await say(i, f"🚫 У вас нет доступа к действию: **{ROSTER_ACTIONS[action]}**.{freeze_hint(cfg)}",
                                             ephemeral=True)
    await i.response.defer(ephemeral=True)
    try:
        new = copy.deepcopy(r)
        text = mutator(new)
        commit_roster(cfg, key, new)
    except RosterError as e:
        return await follow(i, f"❌ {e}", ephemeral=True)
    await audit(i.guild, cfg, i.user.id, "roster", f"[{r['name']}] {text}",
                is_creator(i.user) and not roster_access_ok(i.user, cfg, r, action, creator=False))
    status = await refresh_roster(i.guild, cfg, key)
    await follow(i, f"{text}\n{status}".strip(), ephemeral=True,
                          allowed_mentions=discord.AllowedMentions.none())


class ConfirmView(discord.ui.View):
    """Подтверждение опасного действия. recheck(interaction) возвращает текст отказа, если права пропали
    (например, за время ожидания включилась заморозка)."""

    def __init__(self, user_id: int, action, recheck=None):
        super().__init__(timeout=60)
        self.user_id, self.action, self.recheck = user_id, action, recheck

    @discord.ui.button(label="Да, подтверждаю", emoji="✅", style=discord.ButtonStyle.danger)
    async def yes(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id != self.user_id:
            return await say(interaction, "Это подтверждение не для вас.", ephemeral=True)
        if self.recheck and (denied := self.recheck(interaction)):
            return await redraw(interaction, content=denied, view=None)
        await redraw(interaction, content="⏳ Выполняю…", view=None)
        await rewrite(interaction, content=await self.action())

    @discord.ui.button(label="Отмена", style=discord.ButtonStyle.secondary)
    async def no(self, interaction: discord.Interaction, button: discord.ui.Button):
        await redraw(interaction, content="Отменено.", view=None)


rg = app_commands.Group(name="roster", description="Списки составов", guild_only=True)

TXT = app_commands.Range[str, 1, 40]


def _clean(v: Optional[str]) -> Optional[str]:
    return v.strip() if v else v


@rg.command(name="create", description="Создать новый список (для администраторов)")
@app_commands.describe(name="Название списка, например «Основной состав»")
async def cmd_r_create(i: discord.Interaction, name: app_commands.Range[str, 1, 50]):
    if (err := manager_only(i)):
        return await say(i, err, ephemeral=True)
    cfg = bot.store.cfg(i.guild_id)
    if len(cfg["rosters"]) >= MAX_ROSTERS:
        return await say(i, f"❌ Максимум списков: {MAX_ROSTERS}.", ephemeral=True)
    if get_roster(cfg, name)[1]:
        return await say(i, "❌ Список с таким названием уже есть.", ephemeral=True)
    key = slugify(name, cfg["rosters"])
    cfg["rosters"][key] = new_roster(name.strip())
    bot.store.save()
    await audit(i.guild, cfg, i.user.id, "roster", f"Создан список «{name.strip()}»",
                is_creator(i.user) and not can_manage_rosters(i.user, cfg, creator=False))
    await say(i, 
        f"✅ Список **{name.strip()}** создан.\nДальше: `/roster section_add` (секции), `/roster add` (участники), "
        "`/roster access` (кто может вносить и публиковать), `/roster publish` (отправить в канал).", ephemeral=True)


@rg.command(name="delete", description="Удалить список вместе с опубликованным сообщением (для администраторов)")
@app_commands.autocomplete(roster=roster_ac)
async def cmd_r_delete(i: discord.Interaction, roster: str):
    if (err := manager_only(i)):
        return await say(i, err, ephemeral=True)
    cfg = bot.store.cfg(i.guild_id)
    key, r = get_roster(cfg, roster)
    if not r:
        return await say(i, "❌ Список не найден.", ephemeral=True)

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
        await audit(i.guild, cfg, i.user.id, "roster", f"Удалён список «{r['name']}»",
                    is_creator(i.user) and not can_manage_rosters(i.user, cfg, creator=False))
        return f"✅ Список **{r['name']}** удалён."
    total = sum(len(x["entries"]) for x in r["sections"])
    await say(i, 
        f"Удалить список **{r['name']}** ({total} записей){' и его сообщение в канале' if r['message_id'] else ''}? "
        "Это нельзя отменить.", view=ConfirmView(i.user.id, do, recheck=manager_only), ephemeral=True)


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
    await say(i, "\n".join(rows) or "Нет доступных вам списков.", ephemeral=True,
                                  allowed_mentions=discord.AllowedMentions.none())


@rg.command(name="info", description="Подробности списка: секции, канал, кто имеет доступ")
@app_commands.autocomplete(roster=roster_ac)
async def cmd_r_info(i: discord.Interaction, roster: str):
    cfg = bot.store.cfg(i.guild_id)
    key, r = get_roster(cfg, roster)
    if not r:
        return await say(i, "❌ Список не найден.", ephemeral=True)
    if not roster_can_view(i.user, cfg, r):
        return await say(i, "🚫 У вас нет доступа к этому списку.", ephemeral=True)
    e = discord.Embed(title=f"📚 {r['name']}", colour=discord.Colour.blurple())
    secs = "\n".join(f"• {x['title']} — {len(x['entries'])} чел." for x in r["sections"]) or "нет секций"
    e.add_field(name="Секции", value=secs[:1024], inline=False)
    e.add_field(name="Публикация",
                value=(f"[Сообщение]({roster_link(i.guild_id, r)}) в <#{r['channel_id']}>" if r["message_id"]
                       else "не опубликован"), inline=False)
    for a, label in ROSTER_ACTIONS.items():
        e.add_field(name=f"🔐 {label}", value=format_access(r["access"][a])[:1024], inline=False)
    e.set_footer(text="Управляющие (Администратор / Управление сервером) имеют доступ ко всему.")
    await say(i, embed=e, ephemeral=True)


@rg.command(name="preview", description="Показать, как выглядит список (только вам)")
@app_commands.autocomplete(roster=roster_ac)
async def cmd_r_preview(i: discord.Interaction, roster: str):
    cfg = bot.store.cfg(i.guild_id)
    _, r = get_roster(cfg, roster)
    if not r:
        return await say(i, "❌ Список не найден.", ephemeral=True)
    if not roster_can_view(i.user, cfg, r):
        return await say(i, "🚫 У вас нет доступа к этому списку.", ephemeral=True)
    await say(i, embed=render_roster(r), ephemeral=True)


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
        if (err := manager_only(i)):   # заморозка могла включиться, пока окно было открыто
            return await say(i, err, ephemeral=True)
        r = cfg["rosters"].get(self.key)
        if not r:
            return await say(i, "❌ Список уже удалён.", ephemeral=True)
        colour = str(self.colour).strip()
        if colour and not _hex_ok(colour):
            return await say(i, "❌ Цвет должен быть в формате #RRGGBB.", ephemeral=True)
        await i.response.defer(ephemeral=True)
        new = copy.deepcopy(r)
        new["title"], new["intro"], new["outro"] = str(self.r_title).strip(), str(self.intro).strip(), str(self.outro).strip()
        new["colour"] = ("#" + colour.lstrip("#").upper()) if colour else "#F1C40F"
        new["footer"] = str(self.footer).strip()
        try:
            commit_roster(cfg, self.key, new)
        except RosterError as e:
            return await follow(i, f"❌ {e}", ephemeral=True)
        await audit(i.guild, cfg, i.user.id, "roster", f"[{new['name']}] Изменено оформление списка",
                    is_creator(i.user) and not can_manage_rosters(i.user, cfg, creator=False))
        status = await refresh_roster(i.guild, cfg, self.key)
        await follow(i, f"✅ Оформление сохранено.\n{status}".strip(), ephemeral=True)


@rg.command(name="style", description="Оформление: заголовок, текст над/под списком, цвет, подпись")
@app_commands.autocomplete(roster=roster_ac)
async def cmd_r_style(i: discord.Interaction, roster: str):
    if (err := manager_only(i)):
        return await say(i, err, ephemeral=True)
    key, r = get_roster(bot.store.cfg(i.guild_id), roster)
    if not r:
        return await say(i, "❌ Список не найден.", ephemeral=True)
    await i.response.send_modal(RosterStyleModal(key, r))


@rg.command(name="access", description="Доступ к списку: кто может вносить данные и публиковать (для администраторов)")
@app_commands.describe(roster="Список", action="Действие", target="Пользователь или роль",
                       enabled="Да — выдать доступ, нет — забрать")
@app_commands.choices(action=[app_commands.Choice(name=l, value=a) for a, l in ROSTER_ACTIONS.items()])
@app_commands.autocomplete(roster=roster_ac)
async def cmd_r_access(i: discord.Interaction, roster: str, action: app_commands.Choice[str],
                       target: Union[discord.Member, discord.Role], enabled: bool = True):
    if (err := manager_only(i)):
        return await say(i, err, ephemeral=True)
    cfg = bot.store.cfg(i.guild_id)
    key, r = get_roster(cfg, roster)
    if not r:
        return await say(i, "❌ Список не найден.", ephemeral=True)
    acc = r["access"][action.value]
    lst = acc["roles"] if isinstance(target, discord.Role) else acc["users"]
    if enabled and target.id not in lst:
        lst.append(target.id)
    if not enabled and target.id in lst:
        lst.remove(target.id)
    bot.store.save()
    await audit(i.guild, cfg, i.user.id, "access",
                f"[{r['name']}] {action.name}: {target.mention} — {'доступ выдан' if enabled else 'доступ убран'}",
                is_creator(i.user) and not can_manage_rosters(i.user, cfg, creator=False))
    await say(i, 
        f"✅ **{r['name']}** · {action.name}\n{target.mention}: {'доступ выдан' if enabled else 'доступ убран'}\n"
        f"Сейчас имеют доступ: {format_access(acc)}", ephemeral=True,
        allowed_mentions=discord.AllowedMentions.none())


@rg.command(name="manage_access", description="Кто может создавать, оформлять и удалять списки при заморозке")
@app_commands.describe(target="Пользователь или роль", enabled="Да — выдать доступ, нет — забрать")
async def cmd_r_manage_access(i: discord.Interaction, target: Union[discord.Member, discord.Role],
                              enabled: bool = True):
    if (err := manager_only(i)):
        return await say(i, err, ephemeral=True)
    cfg = bot.store.cfg(i.guild_id)
    acc = cfg["freeze"]["roster_manage"]
    lst = acc["roles"] if isinstance(target, discord.Role) else acc["users"]
    if enabled and target.id not in lst:
        lst.append(target.id)
    if not enabled and target.id in lst:
        lst.remove(target.id)
    bot.store.save()
    await audit(i.guild, cfg, i.user.id, "access",
                f"Управление списками составов при заморозке: {target.mention} — "
                f"{'доступ выдан' if enabled else 'доступ убран'}",
                is_creator(i.user) and not can_manage_rosters(i.user, cfg, creator=False))
    await say(i, 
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
                       note="Пометка в рамке, например «Стажёр»",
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
        return await say(i, "❌ Список не найден. Выберите его из подсказок.", ephemeral=True)
    if not roster_access_ok(i.user, cfg, r, "publish"):
        return await say(i, f"🚫 У вас нет доступа к действию: **{ROSTER_ACTIONS['publish']}**.{freeze_hint(cfg)}",
                                             ephemeral=True)
    await i.response.defer(ephemeral=True)
    try:
        result = await publish_roster(i.guild, cfg, key, channel, resend)
        await audit(i.guild, cfg, i.user.id, "publish", f"[{r['name']}] Список опубликован/обновлён в канале",
                    is_creator(i.user) and not roster_access_ok(i.user, cfg, r, "publish", creator=False))
        await follow(i, result, ephemeral=True)
    except RosterError as e:
        await follow(i, f"❌ {e}", ephemeral=True)
    except discord.Forbidden:
        await follow(i, "❌ У бота нет прав в этом канале (нужны «Просмотр канала», «Отправка сообщений», "
                              "«Встраивание ссылок»).", ephemeral=True)
    except discord.HTTPException as e:
        await follow(i, f"❌ Не удалось отправить: {e}", ephemeral=True)


@rg.command(name="unpublish", description="Убрать опубликованное сообщение списка (сам список сохраняется)")
@app_commands.autocomplete(roster=roster_ac)
async def cmd_r_unpublish(i: discord.Interaction, roster: str):
    cfg = bot.store.cfg(i.guild_id)
    key, r = get_roster(cfg, roster)
    if not r:
        return await say(i, "❌ Список не найден.", ephemeral=True)
    if not roster_access_ok(i.user, cfg, r, "publish"):
        return await say(i, f"🚫 У вас нет доступа к действию: **{ROSTER_ACTIONS['publish']}**.{freeze_hint(cfg)}",
                                             ephemeral=True)
    if not r["message_id"]:
        return await say(i, "ℹ️ Список не опубликован.", ephemeral=True)
    await i.response.defer(ephemeral=True)
    try:
        pm = await roster_message(i.guild, r)
        if pm:
            await pm.delete()
    except discord.HTTPException:
        pass
    r["message_id"] = None
    bot.store.save()
    await audit(i.guild, cfg, i.user.id, "publish", f"[{r['name']}] Сообщение списка убрано из канала",
                is_creator(i.user) and not roster_access_ok(i.user, cfg, r, "publish", creator=False))
    await follow(i, "✅ Сообщение убрано. Список сохранён, опубликовать снова: `/roster publish`.", ephemeral=True)


# ───────────────────────────── режим заморозки (/freeze) ─────────────────────────────
# При заморозке НИКТО (включая администраторов) не может вносить изменения, кроме тех, кому доступ выдан отдельно:
# /ann access_*, /roster access, /roster manage_access. Создатель бота (и его команда) и владелец сервера
# (пока включён иммунитет) заморозкой не ограничиваются. Включить заморозку может любой администратор,
# выключить — создатель, владелец (с иммунитетом) и «контролёры». Заморозку можно включить на срок.
fz = app_commands.Group(name="freeze", description="Режим заморозки: запрет изменений для всех, кроме исключений",
                        guild_only=True)

_UNITS = {"d": 86400, "д": 86400, "h": 3600, "ч": 3600, "m": 60, "м": 60}


def parse_duration(text: str) -> int:
    """'30m', '12h', '2d', '1d12h', '90м', '2д' -> секунды (от 5 минут до 30 дней)."""
    t = text.strip().lower().replace(" ", "")
    if not re.fullmatch(r"(?:\d+[dдhчmм])+", t):
        raise ValueError
    total = sum(int(n) * _UNITS[u] for n, u in re.findall(r"(\d+)([dдhчmм])", t))
    if not 300 <= total <= 30 * 86400:
        raise ValueError
    return total


def format_explicit(acc: dict) -> str:
    parts = [f"<@&{r}>" for r in acc["roles"]] + [f"<@{u}>" for u in acc["users"]]
    return " ".join(parts) if parts else "никто"


@fz.command(name="on", description="Включить заморозку: изменения только у тех, кому доступ выдан отдельно")
@app_commands.describe(reason="Причина (видна в статусе)",
                       duration="Срок: 30m, 12h, 2d, 1d12h (от 5 минут до 30 дней). Без срока — до ручного отключения")
async def cmd_fz_on(i: discord.Interaction, reason: Optional[app_commands.Range[str, 1, 200]] = None,
                    duration: Optional[str] = None):
    cfg = bot.store.cfg(i.guild_id)
    controller = is_freeze_controller(i.user, cfg)
    if not (controller or i.user.guild_permissions.administrator):
        return await say(i, "🚫 Включить заморозку могут администраторы и те, кто может её снимать.",
                                             ephemeral=True)
    secs = None
    if duration:
        try:
            secs = parse_duration(duration)
        except ValueError:
            return await say(i, 
                "❌ Неверный срок. Примеры: `30m`, `12h`, `2d`, `1d12h` (от 5 минут до 30 дней).", ephemeral=True)
    fr = cfg["freeze"]
    now = int(datetime.now().timestamp())
    override = is_creator(i.user) and not (is_freeze_controller(i.user, cfg, False)
                                           or i.user.guild_permissions.administrator)
    if frozen(cfg):
        if not controller or not (secs or reason):
            return await say(i, "ℹ️ Заморозка уже включена.", ephemeral=True)
        if secs:
            fr["until"] = now + secs
        if reason:
            fr["reason"] = reason.strip()
        bot.store.save()
        await audit(i.guild, cfg, i.user.id, "freeze",
                    "Изменены параметры заморозки" + (f": срок до <t:{fr['until']}:f>" if secs else "")
                    + (f", причина: {fr['reason']}" if reason else ""), override)
        return await say(i, "🔒 Параметры заморозки обновлены.", ephemeral=True)
    fr.update(enabled=True, by=i.user.id, since=now, reason=(reason or "").strip(), until=(now + secs) if secs else None)
    bot.store.save()
    await audit(i.guild, cfg, i.user.id, "freeze",
                "Заморозка включена" + (f" до <t:{fr['until']}:f>" if secs else " (без срока)")
                + (f". Причина: {fr['reason']}" if fr["reason"] else ""), override)
    note = "" if controller else ("\n⚠️ Вы не можете снимать заморозку (это могут "
                                  f"{exempt_who(cfg)} и «контролёры» из `/freeze control`).")
    await say(i, 
        "🔒 **Заморозка включена"
        + (f" до <t:{fr['until']}:f>" if secs else "") + ".** Теперь изменения доступны только тем, кому доступ выдан "
        "отдельно. Плановые сбор и объявление по расписанию продолжают работать." + note, ephemeral=True)


@fz.command(name="off", description="Выключить заморозку (создатель и его команда, владелец, «контролёры»)")
async def cmd_fz_off(i: discord.Interaction):
    cfg = bot.store.cfg(i.guild_id)
    if not is_freeze_controller(i.user, cfg):
        return await say(i, 
            f"🚫 Выключить заморозку могут только {exempt_who(cfg)} и те, кого добавили командой `/freeze control`.",
            ephemeral=True)
    if not frozen(cfg):
        return await say(i, "ℹ️ Заморозка не включена.", ephemeral=True)
    cfg["freeze"].update(enabled=False, by=None, since=None, reason="", until=None)
    bot.store.save()
    await audit(i.guild, cfg, i.user.id, "freeze", "Заморозка выключена",
                is_creator(i.user) and not is_freeze_controller(i.user, cfg, False))
    await say(i, "🔓 Заморозка выключена. Права вернулись в обычный режим.", ephemeral=True)


@fz.command(name="control", description="Кто может выключать заморозку и менять настройки при ней")
@app_commands.describe(target="Пользователь или роль", enabled="Да — добавить, нет — убрать")
async def cmd_fz_control(i: discord.Interaction, target: Union[discord.Member, discord.Role], enabled: bool = True):
    cfg = bot.store.cfg(i.guild_id)
    allowed = is_freeze_controller(i.user, cfg) or (not frozen(cfg) and i.user.guild_permissions.administrator)
    if not allowed:
        return await say(i, 
            f"🚫 Менять этот список могут {exempt_who(cfg)}, «контролёры», а вне заморозки — ещё и администраторы.",
            ephemeral=True)
    acc = cfg["freeze"]["control"]
    lst = acc["roles"] if isinstance(target, discord.Role) else acc["users"]
    if enabled and target.id not in lst:
        lst.append(target.id)
    if not enabled and target.id in lst:
        lst.remove(target.id)
    bot.store.save()
    await audit(i.guild, cfg, i.user.id, "access", f"«Контролёры» заморозки: {target.mention} — "
                f"{'добавлен' if enabled else 'убран'}",
                is_creator(i.user) and not (is_freeze_controller(i.user, cfg, False)
                                            or (not frozen(cfg) and i.user.guild_permissions.administrator)))
    await say(i, 
        f"✅ {target.mention}: {'добавлен' if enabled else 'убран'}.\nСейчас, кроме {exempt_who(cfg)}: "
        f"{format_explicit(acc)}", ephemeral=True, allowed_mentions=discord.AllowedMentions.none())


@fz.command(name="status", description="Состояние заморозки и все выданные исключения")
async def cmd_fz_status(i: discord.Interaction):
    cfg = bot.store.cfg(i.guild_id)
    if not (is_manager(i.user) or is_freeze_controller(i.user, cfg)):
        return await say(i, "🚫 Нужны права «Управление сервером» или доступ «контролёра».",
                                             ephemeral=True)
    fr = cfg["freeze"]
    if fr["enabled"]:
        head = (f"🔒 **ВКЛЮЧЕНА** с <t:{fr['since']}:F> (<@{fr['by']}>)" + (f"\nПричина: {fr['reason']}" if fr["reason"] else "")
                + (f"\nВыключится автоматически <t:{fr['until']}:f> (<t:{fr['until']}:R>)" if fr.get("until") else ""))
    else:
        head = "🔓 **Выключена.** Ниже — исключения, которые будут действовать при заморозке."
    e = discord.Embed(title="🔒 Режим заморозки", description=head,
                      colour=discord.Colour.red() if fr["enabled"] else discord.Colour.green())
    who = (f"{exempt_who(cfg)} (без ограничений) и: ")
    e.add_field(name="Включать/выключать заморозку и менять настройки при ней",
                value=who + format_explicit(fr["control"]), inline=False)
    for action, label in ACTIONS:
        e.add_field(name=label, value=format_explicit(cfg["access"][action])[:1024], inline=False)
    e.add_field(name="Штрафы: выписывать / одобрять и рассматривать",
                value=(f"{format_explicit(cfg['fines']['access']['issue'])}\n{format_explicit(cfg['fines']['access']['review'])}")[:1024],
                inline=False)
    e.add_field(name="Создание, оформление и удаление списков составов, выдача к ним доступа",
                value=format_explicit(fr["roster_manage"])[:1024], inline=False)
    rows = [f"**{r['name']}** · вносить: {format_explicit(r['access']['edit'])} · публиковать: "
            f"{format_explicit(r['access']['publish'])}" for r in cfg["rosters"].values()]
    e.add_field(name="Списки составов (доступ к каждому)", value="\n".join(rows)[:1024] or "списков нет", inline=False)
    e.set_footer(text="При заморозке доступ есть только у тех, кто назван выше. Администраторы — не исключение.")
    await say(i, embed=e, ephemeral=True, allowed_mentions=discord.AllowedMentions.none())


@tasks.loop(seconds=30)
async def freeze_watch():
    """Выключает заморозки, у которых истёк срок."""
    now = int(time.time())
    for gid in list(bot.store.data):
        try:
            cfg = bot.store.cfg(int(gid))
            fr = cfg["freeze"]
            if fr["enabled"] and fr.get("until") and now >= fr["until"]:
                fr.update(enabled=False, by=None, since=None, reason="", until=None)
                bot.store.save()
                await audit(bot.get_guild(int(gid)), cfg, 0, "freeze", "Заморозка выключена автоматически: срок истёк")
        except Exception:
            log.exception("Ошибка проверки срока заморозки (guild %s)", gid)


@freeze_watch.before_loop
async def _freeze_wait():
    await bot.wait_until_ready()


@tasks.loop(minutes=15)
async def creator_refresh():
    """Обновляет состав команды разработчиков (участников могли добавить или убрать)."""
    await bot.load_creator()


@creator_refresh.before_loop
async def _creator_wait():
    await bot.wait_until_ready()
    await asyncio.sleep(900)  # первое определение уже было при запуске


# ───────────────────────────── статус бота (Rich Presence) ─────────────────────────────
# Боты могут показывать только тип активности, текст и (для стрима) ссылку. Кнопки, картинки, таймеры и т. п.
# доступны только пользовательскому Rich Presence, для ботов Discord их не поддерживает.
# Тип «Свой статус» (Custom Status) для бот-аккаунтов не поддерживается, поэтому его нет.
_presence_state = {"idx": 0, "t": None, "applied": None}


def get_presence() -> dict:
    p = bot.store.glob.setdefault("presence", copy.deepcopy(PRESENCE_DEFAULT))
    for k, v in PRESENCE_DEFAULT.items():
        p.setdefault(k, copy.deepcopy(v))
    if p["type"] not in PRESENCE_TYPES:   # старое значение custom -> playing
        p["type"] = "playing"
    return p


def fmt_delta(secs: int) -> str:
    secs = max(0, int(secs))
    d, rem = divmod(secs, 86400)
    h, rem = divmod(rem, 3600)
    m = rem // 60
    return f"{d}д {h}ч" if d else (f"{h}ч {m}м" if h else f"{m}м")


def presence_vars() -> dict:
    guilds = list(bot.guilds)
    lists = records = frozen_n = 0
    fo = fr_ = fod = couples = gifts = 0
    best = None  # (время объявления, cfg)
    for g in guilds:
        if str(g.id) not in bot.store.data:
            continue
        cfg = bot.store.cfg(g.id)
        lists += len(cfg["rosters"])
        records += sum(len(sec["entries"]) for r in cfg["rosters"].values() for sec in r["sections"])
        frozen_n += 1 if frozen(cfg) else 0
        sm = fines_summary(cfg)
        fo, fr_, fod = fo + sm["open"], fr_ + sm["review"], fod + sm["overdue"]
        couples += len(cfg["family"]["spouse"]) // 2
        gifts += cfg["family"]["gifts_total"]
        if cfg["announce_channel"] and cfg["collect_channel"]:
            try:
                nxt = upcoming(cfg)
            except Exception:
                continue
            if best is None or nxt < best[0]:
                best = (nxt, cfg)
    v = {"servers": len(guilds), "members": sum(g.member_count or 0 for g in guilds), "lists": lists,
         "records": records, "frozen": frozen_n, "fines_open": fo, "fines_review": fr_, "fines_overdue": fod, "couples": couples, "gifts": gifts, "uptime": fmt_delta(time.time() - bot.started_at),
         "ping": f"{bot.latency * 1000:.0f} мс" if bot.latency == bot.latency else "—", "version": BOT_VERSION}
    if best is None:
        v.update(next="расписание не настроено", next_in="—", next_date="—", collect="—", collect_people=0)
    else:
        nxt, cfg = best
        left = fmt_delta((nxt - datetime.now(nxt.tzinfo)).total_seconds())
        st = cfg["state"]
        if st and st.get("key") == nxt.isoformat():
            state = "закрыт" if st.get("closed") else ("зафиксирован" if st.get("locked") else "идёт сбор")
            people = sum(len(st[f]) for f, _ in FIELDS)
        else:
            state, people = "не начат", 0
        v.update(next=f"объявление через {left}", next_in=left,
                 next_date=f"{DAYS_SHORT[nxt.weekday()]} {nxt:%d.%m %H:%M}", collect=state, collect_people=people)
    return v


def render_presence_text(text: str) -> str:
    for k, val in presence_vars().items():
        text = text.replace("{" + k + "}", str(val))
    return text[:128]


async def apply_presence(force: bool = False):
    p = get_presence()
    texts = p["texts"]
    now = time.monotonic()
    st = _presence_state
    if force or st["t"] is None:         # первый показ после запуска всегда начинается с первого текста
        st["idx"], st["t"] = 0, now
    elif now - st["t"] >= p["interval"]:
        st["idx"] += 1
        st["t"] = now
    status = discord.Status[p["status"]]
    if not texts:
        activity, key = None, (p["status"], None, None)
    else:
        text = render_presence_text(texts[st["idx"] % len(texts)])
        t = p["type"]
        if t == "streaming" and p["url"]:
            activity = discord.Streaming(name=text, url=p["url"])
        else:
            activity = discord.Activity(type=getattr(discord.ActivityType, "playing" if t == "streaming" else t),
                                        name=text)
        key = (p["status"], t, text)
    if key == st["applied"] and not force:
        return
    st["applied"] = key
    await bot.change_presence(status=status, activity=activity)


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
    """Только для создателя бота (и его команды, если режим команды включён). Видны всем, выполняются только им."""

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if is_creator(interaction.user):
            return True
        await say(interaction, 
            "🚫 Эти команды доступны только создателю бота" + (" и его команде" if team_mode_on() and bot.team_ids else "")
            + ".", ephemeral=True)
        return False


cg = CreatorGroup(name="creator", description="Команды создателя бота", guild_only=True)


def target_guild(i: discord.Interaction, server_id: Optional[str]) -> Optional[discord.Guild]:
    if not server_id:
        return i.guild
    return bot.get_guild(int(server_id)) if server_id.strip().isdigit() else None


@cg.command(name="owner_immunity", description="Включить или выключить иммунитет владельца сервера к ограничениям")
@app_commands.describe(enabled="Да — владелец сервера не ограничен ничем (по умолчанию); нет — он как обычный участник",
                       server_id="Сервер из списка (по умолчанию — текущий)")
@app_commands.autocomplete(server_id=server_ac)
async def cmd_c_immunity(i: discord.Interaction, enabled: bool, server_id: Optional[str] = None):
    guild = target_guild(i, server_id)
    if guild is None:
        return await say(i, "❌ Бот не состоит на сервере с таким ID.", ephemeral=True)
    cfg = bot.store.cfg(guild.id)
    cfg["owner_immunity"] = enabled
    bot.store.save()
    await audit(guild, cfg, i.user.id, "immunity",
                f"Иммунитет владельца сервера (<@{guild.owner_id}>) {'включён' if enabled else 'выключен'}", True)
    text = (f"✅ Сервер **{guild.name}**: иммунитет владельца (<@{guild.owner_id}>) "
            f"**{'включён' if enabled else 'выключен'}**.\n")
    if enabled:
        text += "Владелец не ограничен ничем, заморозка на него не действует."
    else:
        text += ("Владелец теперь как обычный администратор: на него действуют заморозка и списки доступа, "
                 "а выключать заморозку он сможет, только если добавлен в `/freeze control`.")
        if frozen(cfg) and not (cfg["freeze"]["control"]["users"] or cfg["freeze"]["control"]["roles"]):
            text += "\n⚠️ Сейчас на сервере включена заморозка и «контролёров» нет, выключить её сможете только вы."
    await say(i, text, ephemeral=True, allowed_mentions=discord.AllowedMentions.none())


@cg.command(name="team_mode", description="Распространять ли безграничные права создателя на всю команду разработчиков")
@app_commands.describe(enabled="Да — вся команда как создатель (по умолчанию); нет — только основной создатель")
async def cmd_c_team(i: discord.Interaction, enabled: bool):
    if not is_primary(i.user):
        return await say(i, "🚫 Переключать режим команды может только основной создатель бота "
                                             "(владелец приложения или команды).", ephemeral=True)
    bot.store.glob["team_mode"] = enabled
    bot.store.save()
    cfg = bot.store.cfg(i.guild_id)
    await audit(i.guild, cfg, i.user.id, "immunity",
                f"Режим команды разработчиков {'включён: вся команда без ограничений' if enabled else 'выключен: без ограничений только основной создатель'}",
                True)
    members = " ".join(f"<@{m}>" for m in sorted(bot.team_ids)) or "нет"
    note = "" if bot.team_ids else "\nℹ️ Бот создан не командой (или в ней нет других участников): пока это ни на что не влияет."
    await say(i, 
        f"✅ Режим команды **{'включён' if enabled else 'выключен'}**.\nУчастники команды"
        f"{' «' + bot.team_name + '»' if bot.team_name else ''}: {members}{note}",
        ephemeral=True, allowed_mentions=discord.AllowedMentions.none())


@cg.command(name="servers", description="Все серверы бота: заморозка, иммунитет владельца, участники")
async def cmd_c_servers(i: discord.Interaction):
    lines = []
    for g in sorted(bot.guilds, key=lambda x: x.name.lower()):
        cfg = bot.store.cfg(g.id)
        fr = cfg["freeze"]
        frz = ("🔒 **заморозка**" + (f" до <t:{fr['until']}:f>" if fr.get("until") else "")
               + (f" (<@{fr['by']}>)" if fr.get("by") else "")) if fr["enabled"] else "🔓 без заморозки"
        sm = fines_summary(cfg)
        lines.append(f"**{g.name}** (`{g.id}`) · 👥 {g.member_count} · владелец <@{g.owner_id}>\n"
                     f"　{frz} · 🛡 иммунитет владельца: **{'вкл' if cfg['owner_immunity'] else 'выкл'}**\n"
                     f"　💸 штрафов: открытых {sm['open']}, ждут решения {sm['review']}, просрочено {sm['overdue']}")
    out, total = [], 0
    for n, ln in enumerate(lines):
        if total + len(ln) > 3800:
            out.append(f"…и ещё {len(lines) - n}")
            break
        out.append(ln)
        total += len(ln) + 2
    e = discord.Embed(title=f"🌐 Серверы бота: {len(lines)}", description="\n\n".join(out) or "нет серверов",
                      colour=discord.Colour.blurple())
    note = ("\n\nУдалённые действия (параметр `server_id`): `/creator unfreeze`, `/creator owner_immunity`, "
            "`/audit recent`.")
    e.description = e.description[:4096 - len(note) - 200] + note
    await say(i, embed=e, ephemeral=True, allowed_mentions=discord.AllowedMentions.none())


@cg.command(name="unfreeze", description="Принудительно выключить заморозку на любом сервере")
@app_commands.describe(server_id="Сервер из списка (по умолчанию — текущий)")
@app_commands.autocomplete(server_id=frozen_server_ac)
async def cmd_c_unfreeze(i: discord.Interaction, server_id: Optional[str] = None):
    guild = target_guild(i, server_id)
    if guild is None:
        return await say(i, "❌ Бот не состоит на сервере с таким ID.", ephemeral=True)
    cfg = bot.store.cfg(guild.id)
    if not frozen(cfg):
        return await say(i, f"ℹ️ На сервере **{guild.name}** заморозка не включена.", ephemeral=True)
    cfg["freeze"].update(enabled=False, by=None, since=None, reason="", until=None)
    bot.store.save()
    await audit(guild, cfg, i.user.id, "freeze", "Заморозка принудительно выключена создателем бота", True)
    await say(i, f"🔓 Заморозка на сервере **{guild.name}** выключена.", ephemeral=True)


def channel_problems(guild: discord.Guild, cfg: dict) -> tuple:
    """(сколько каналов проверено, список проблем с ними)."""
    base = ["view_channel", "send_messages", "embed_links"]
    wanted = [("Объявления", cfg["announce_channel"], base),
              ("Сбор данных", cfg["collect_channel"], base + ["read_message_history"]),
              ("Журнал", cfg["log_channel"], base),
              ("Заявки по штрафам", cfg["fines"]["channel"], base + ["attach_files"]),
              ("Семейные команды", cfg["family"]["channel"], base),
              ("Заявки по налогу", cfg["tax"]["channel"], base + ["attach_files"]),
              ("Сводка по налогу", cfg["tax"]["report_channel"], base),
              ("Предложения", cfg["ideas"]["channel"], base + ["attach_files"])]
    wanted += [(f"Список «{r['name']}»", r["channel_id"], base + ["read_message_history"])
               for r in cfg["rosters"].values() if r["message_id"]]
    names = {"view_channel": "Просмотр канала", "send_messages": "Отправка сообщений",
             "embed_links": "Встраивание ссылок", "read_message_history": "История сообщений",
             "attach_files": "Прикрепление файлов"}
    checked, out = 0, []
    t = cfg["tax"]
    if t["enabled"]:
        if not guild.me.guild_permissions.manage_roles:
            out.append("❌ Налог: нет права «Управлять ролями»")
        for rid in [t["role1"], t["role2"]] + (t["rank_roles"] if t["rank_mode"] == "remove" else []):
            role = guild.get_role(rid or 0)
            if role is None or not role.is_assignable():
                out.append(f"❌ Налог: бот не может выдавать роль {f'<@&{rid}>' if rid else '(не задана)'}")
        if t["source"] == "roster" and t["roster"] not in cfg["rosters"]:
            out.append("❌ Налог: список плательщиков удалён")
    for title, cid, perms in wanted:
        if not cid:
            if title in ("Объявления", "Сбор данных"):
                out.append(f"⚠️ {title}: канал не задан")
            continue
        checked += 1
        ch = guild.get_channel_or_thread(cid)
        if ch is None:
            out.append(f"❌ {title}: канал не найден (удалён или скрыт от бота)")
            continue
        have = ch.permissions_for(guild.me)
        if isinstance(ch, discord.Thread):
            perms = ["send_messages_in_threads" if p == "send_messages" else p for p in perms]
        missing = [names.get(p, "Отправка в ветках") for p in perms if not getattr(have, p)]
        if missing:
            out.append(f"❌ {title} <#{cid}>: нет прав: {', '.join(missing)}")
        if title == "Объявления" and not have.mention_everyone:
            muted = [rid for rid in cfg["ping_roles"]
                     if (role := guild.get_role(rid)) is not None and not role.mentionable]
            if muted:
                out.append(f"⚠️ Роли не получат пинг: {' '.join(f'<@&{r}>' for r in muted)}")
    return checked, out


@cg.command(name="health", description="Проверить, хватает ли боту прав в настроенных каналах")
@app_commands.describe(server_id="Сервер из списка (по умолчанию — все)")
@app_commands.autocomplete(server_id=server_ac)
async def cmd_c_health(i: discord.Interaction, server_id: Optional[str] = None):
    if server_id:
        guild = target_guild(i, server_id)
        if guild is None:
            return await say(i, "❌ Бот не состоит на сервере с таким ID.", ephemeral=True)
        guilds = [guild]
    else:
        guilds = sorted(bot.guilds, key=lambda g: g.name.lower())
    blocks, bad = [], 0
    for g in guilds:
        checked, problems = channel_problems(g, bot.store.cfg(g.id))
        bad += bool(problems)
        body = "\n".join(problems) if problems else f"✅ всё в порядке (каналов проверено: {checked})"
        blocks.append((bool(problems), f"**{g.name}** (`{g.id}`)\n{body}"[:1500]))
    blocks.sort(key=lambda b: not b[0])          # проблемные серверы — первыми
    out, total = [], 0
    for n, (_, text) in enumerate(blocks):
        if total + len(text) > 3800:
            out.append(f"…и ещё серверов: {len(blocks) - n}")
            break
        out.append(text)
        total += len(text) + 2
    e = discord.Embed(title=f"🩺 Проверка прав · с замечаниями: {bad} из {len(guilds)}",
                      description="\n\n".join(out) or "нет серверов",
                      colour=discord.Colour.orange() if bad else discord.Colour.green())
    await say(i, embed=e, ephemeral=True, allowed_mentions=discord.AllowedMentions.none())


PRES_STATUS_CHOICES = [app_commands.Choice(name=n, value=k) for k, n in PRESENCE_STATUSES.items()]


@cg.command(name="presence_set", description="Задать статус бота (Rich Presence): тип активности и текст")
@app_commands.describe(type="Тип активности", text="Текст. Переменные: см. /creator presence_vars",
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
            return await say(i, "❌ Для «Стримит» нужна ссылка на Twitch или YouTube (https://…).",
                                                 ephemeral=True)
        p["url"] = link
    p["type"], p["texts"] = type.value, [text.strip()]
    if status:
        p["status"] = status.value
    bot.store.save()
    await apply_presence(force=True)
    await say(i, f"✅ Статус обновлён: **{PRESENCE_TYPES[type.value]}** {text}", ephemeral=True)


@cg.command(name="presence_add", description="Добавить ещё один текст в чередование статуса")
async def cmd_c_presence_add(i: discord.Interaction, text: app_commands.Range[str, 1, 128]):
    p = get_presence()
    if len(p["texts"]) >= 10:
        return await say(i, "❌ Максимум 10 текстов.", ephemeral=True)
    p["texts"].append(text.strip())
    bot.store.save()
    await say(i, f"✅ Добавлено. Текстов в чередовании: {len(p['texts'])}.", ephemeral=True)


async def presence_text_ac(i: discord.Interaction, current: str) -> list[app_commands.Choice[int]]:
    q = current.lower().strip()
    return [app_commands.Choice(name=f"{n}. {t}"[:100], value=n)
            for n, t in enumerate(get_presence()["texts"], 1) if q in t.lower() or q == str(n)][:25]


@cg.command(name="presence_remove", description="Удалить один текст из чередования, не очищая остальные")
@app_commands.describe(index="Номер текста (подсказки покажут тексты)")
@app_commands.autocomplete(index=presence_text_ac)
async def cmd_c_presence_remove(i: discord.Interaction, index: app_commands.Range[int, 1, 10]):
    p = get_presence()
    if index > len(p["texts"]):
        return await say(i, f"❌ Текста №{index} нет. Всего текстов: {len(p['texts'])}.",
                                             ephemeral=True)
    removed = p["texts"].pop(index - 1)
    bot.store.save()
    await apply_presence(force=True)
    await say(i, f"✅ Удалён текст №{index}: {removed}\nОсталось текстов: {len(p['texts'])}.",
                                  ephemeral=True)


@cg.command(name="presence_clear", description="Убрать все тексты активности (статус «в сети» останется)")
async def cmd_c_presence_clear(i: discord.Interaction):
    p = get_presence()
    p["texts"] = []
    bot.store.save()
    await apply_presence(force=True)
    await say(i, "✅ Активность убрана.", ephemeral=True)


@cg.command(name="presence_status", description="Сменить только статус (в сети / неактивен / не беспокоить / невидимка)")
@app_commands.choices(status=PRES_STATUS_CHOICES)
async def cmd_c_presence_state(i: discord.Interaction, status: app_commands.Choice[str]):
    p = get_presence()
    p["status"] = status.value
    bot.store.save()
    await apply_presence(force=True)
    await say(i, f"✅ Статус: **{status.name}**.", ephemeral=True)


@cg.command(name="presence_interval", description="Как часто менять тексты статуса (секунды)")
async def cmd_c_presence_interval(i: discord.Interaction, seconds: app_commands.Range[int, 30, 3600]):
    get_presence()["interval"] = seconds
    bot.store.save()
    await say(i, f"✅ Тексты меняются каждые {seconds} с.", ephemeral=True)


@cg.command(name="presence_show", description="Показать текущие настройки статуса бота")
async def cmd_c_presence_show(i: discord.Interaction):
    p = get_presence()
    texts = "\n".join(f"{n}. {t}" for n, t in enumerate(p["texts"], 1)) or "—"
    shown = render_presence_text(p["texts"][_presence_state["idx"] % len(p["texts"])]) if p["texts"] else "—"
    await say(i, 
        f"**Статус:** {PRESENCE_STATUSES[p['status']]}\n**Тип:** {PRESENCE_TYPES[p['type']]}\n"
        f"**Смена текстов:** каждые {p['interval']} с\n**Сейчас показывается:** {shown}\n**Тексты:**\n{texts}"
        + (f"\n**Ссылка:** {p['url']}" if p["url"] else ""), ephemeral=True)


@cg.command(name="presence_vars", description="Список переменных для текста статуса и их текущие значения")
async def cmd_c_presence_vars(i: discord.Interaction):
    v = presence_vars()
    rows = [f"`{{{k}}}` — {PRESENCE_VARS_DOC[k]}\n　сейчас: **{v[k]}**" for k in PRESENCE_VARS_DOC]
    await say(i, "\n".join(rows)[:2000], ephemeral=True)


@cg.command(name="info", description="Сведения о боте: версия, серверы, задержка, создатель и команда")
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
    e.add_field(name="Основной создатель", value=" ".join(f"<@{c}>" for c in sorted(bot.creator_ids)) or "—")
    team = " ".join(f"<@{m}>" for m in sorted(bot.team_ids)) or "нет"
    e.add_field(name=f"Команда{' «' + bot.team_name + '»' if bot.team_name else ''}",
                value=f"{team}\nРежим команды: **{'вкл — без ограничений' if team_mode_on() else 'выкл'}**", inline=False)
    await say(i, embed=e, ephemeral=True, allowed_mentions=discord.AllowedMentions.none())


# ───────────────────────────── журнал (/audit) ─────────────────────────────
au = app_commands.Group(name="audit", description="Журнал действий и привилегий", guild_only=True)


@au.command(name="channel", description="Канал, куда бот пишет журнал действий (пусто — отключить)")
async def cmd_au_channel(i: discord.Interaction, channel: Optional[discord.TextChannel] = None):
    cfg = bot.store.cfg(i.guild_id)
    ok, text = ann_decision(i.user, cfg, "log_channel")   # как и остальные настройки: управляющие, при заморозке — «контролёры»
    if not ok:
        return await say(i, text, ephemeral=True)
    cfg["log_channel"] = channel.id if channel else None
    bot.store.save()
    await audit(i.guild, cfg, i.user.id, "settings",
                f"Канал журнала: {channel.mention if channel else 'отключён'}",
                is_creator(i.user) and not ann_decision(i.user, cfg, "log_channel", False)[0])
    await say(i, 
        f"✅ Журнал будет писаться в {channel.mention}." if channel else "✅ Публикация журнала в канал отключена. "
        "Записи по-прежнему сохраняются, смотреть: `/audit recent`.", ephemeral=True)


@au.command(name="recent", description="Последние записи журнала: кто, когда и что менял")
@app_commands.describe(count="Сколько записей показать", kind="Тип записей",
                       server_id="Сервер из списка (другой — только для создателя бота)")
@app_commands.choices(kind=[app_commands.Choice(name=n, value=k) for k, n in KIND_NAMES.items()])
@app_commands.autocomplete(server_id=server_ac)
async def cmd_au_recent(i: discord.Interaction, count: app_commands.Range[int, 1, 50] = 15,
                        kind: Optional[app_commands.Choice[str]] = None, server_id: Optional[str] = None):
    if server_id and server_id.strip() != str(i.guild_id) and not is_creator(i.user):
        return await say(i, "🚫 Смотреть журнал другого сервера может только создатель бота"
                                             + (" и его команда." if team_mode_on() and bot.team_ids else "."),
                                             ephemeral=True)
    guild = target_guild(i, server_id)
    if guild is None:
        return await say(i, "❌ Бот не состоит на сервере с таким ID.", ephemeral=True)
    cfg = bot.store.cfg(guild.id)
    if not (is_manager(i.user) or is_freeze_controller(i.user, cfg) or is_creator(i.user)):
        return await say(i, "🚫 Журнал доступен участникам с правом «Управление сервером», "
                                             "«контролёрам» заморозки, владельцу сервера, создателю бота и его команде.",
                                             ephemeral=True)
    rows = [x for x in cfg["journal"] if not kind or x["kind"] == kind.value][-count:][::-1]
    lines, total = [], 0
    for x in rows:
        ln = (f"<t:{x['ts']}:f> {KIND_EMOJI.get(x['kind'], '•')}{'👑' if x.get('override') else ''} "
              f"{fmt_actor(x['actor'])} — {x['text']}")
        if total + len(ln) > 3800:
            break
        lines.append(ln)
        total += len(ln) + 1
    e = discord.Embed(title=f"📒 Журнал: {guild.name}", description="\n".join(lines) or "Записей нет.",
                      colour=discord.Colour.dark_grey())
    e.set_footer(text=f"Показано {len(lines)} из {len(cfg['journal'])} сохранённых · 👑 — вмешательство создателя бота или его команды")
    await say(i, embed=e, ephemeral=True, allowed_mentions=discord.AllowedMentions.none())


# ───────────────────────────── штрафы (/fines) ─────────────────────────────
# Жизненный цикл штрафа:
#   выписан уполномоченным (⏳ На рассмотрении) -> одобрен (📄 Выписан) или отклонён (❌)
#   📄 Выписан -> участник оплачивает (фото) -> 🧾 Оплата на проверке -> ✅ Оплачен (или обратно в 📄 Выписан)
#   📄 Выписан -> участник обжалует -> ⚖️ Обжалуется -> 🚫 Отменён (или обратно в 📄 Выписан, повторно обжаловать нельзя)
#   📄 Выписан и срок оплаты истёк -> отметка «просрочен» и напоминания
# Профиль, очередь и списки — эфемерные сообщения. Заявки на оплату и обжалование уходят в единый канал с пингом
# уполномоченных. Права: создатель бота и его команда, владелец сервера (с иммунитетом) — без ограничений;
# остальные — по спискам /fines access; при заморозке администраторы без явного доступа ничего изменить не могут.
FINE_STATUSES = {
    "pending": ("⏳", "На рассмотрении"),
    "active": ("📄", "Выписан"),
    "payment": ("🧾", "Оплата на проверке"),
    "paid": ("✅", "Оплачен"),
    "rejected": ("❌", "Отклонён"),
    "appeal": ("⚖️", "Обжалуется"),
    "cancelled": ("🚫", "Отменён"),
}
OPEN_STATUSES = ("pending", "active", "payment", "appeal")       # штраф ещё «в работе»
QUEUE_STATUSES = ("pending", "payment", "appeal")                 # ждёт решения уполномоченных
FINE_ACTIONS = {
    "issue": "Выписывать штрафы",
    "review": "Одобрять штрафы, подтверждать оплаты, рассматривать обжалования",
}
FINES_PER_PAGE = 4
LIST_PER_PAGE = 10
MAX_PROOF_BYTES = 10 * 1024 * 1024
HAS_FILE_UPLOAD = hasattr(discord.ui, "FileUpload") and hasattr(discord.ui, "Label")
REVIEW_STATUS = {"approve": "pending", "reject": "pending", "payok": "payment", "payno": "payment",
                 "appealok": "appeal", "appealno": "appeal"}


class FineError(Exception):
    pass


def fines_ok(member: discord.Member, cfg: dict, action: str, creator: bool = True) -> bool:
    """Выписывать / рассматривать штрафы. Создатель бота (и его команда) и владелец (с иммунитетом) — всегда;
    администраторы — в обычном режиме; при заморозке — только указанные в списках (/fines access)."""
    if privileged(member, cfg, creator):
        return True
    explicit = in_access(member, cfg["fines"]["access"][action])
    if frozen(cfg):
        return explicit
    return member.guild_permissions.administrator or explicit


def review_ok(member: discord.Member, cfg: dict, f: dict, creator: bool = True) -> bool:
    """Можно ли рассматривать этот штраф: нужен доступ «рассматривают», а штрафы на самого себя рассматривать нельзя
    (если не отключено /fines settings). Создателя, его команду и владельца (с иммунитетом) запрет не касается."""
    if not fines_ok(member, cfg, "review", creator):
        return False
    return not (cfg["fines"]["self_review"] and f["user"] == member.id and not privileged(member, cfg, creator))


def edit_ok(member: discord.Member, cfg: dict, f: dict, creator: bool = True) -> bool:
    """Править или отменять штраф: рассматривающие — любой, выписавший — свой, пока он на рассмотрении."""
    if review_ok(member, cfg, f, creator):
        return True
    return (fines_ok(member, cfg, "issue", creator) and f["issuer"] == member.id and f["status"] == "pending"
            and (f["user"] != member.id or privileged(member, cfg, creator)))


def can_see_details(member: discord.Member, cfg: dict, f: dict) -> bool:
    return (f["user"] == member.id or fines_ok(member, cfg, "issue") or fines_ok(member, cfg, "review")
            or cfg["fines"]["public_reason"])


def money(cfg: dict, n: int) -> str:
    cur = cfg["fines"]["currency"]
    return f"{n:,}".replace(",", " ") + (f" {cur}" if cur else "")


def get_fine(cfg: dict, fid: int) -> Optional[dict]:
    return cfg["fines"]["items"].get(str(fid))


def fine_event(f: dict, actor_id: int, event: str, note: str = ""):
    f.setdefault("history", []).append({"ts": int(time.time()), "actor": actor_id, "event": event, "note": note[:300]})
    del f["history"][:-30]
    f["updated"] = int(time.time())


def user_fines(cfg: dict, uid: int) -> list:
    return sorted((x for x in cfg["fines"]["items"].values() if x["user"] == uid), key=lambda x: -x["id"])


def page_of(cfg: dict, f: dict) -> int:
    ids = [x["id"] for x in user_fines(cfg, f["user"])]
    return ids.index(f["id"]) // FINES_PER_PAGE if f["id"] in ids else 0


def is_overdue(f: dict) -> bool:
    return f["status"] == "active" and bool(f.get("due")) and f["due"] < time.time()


def review_pings(cfg: dict) -> str:
    acc = cfg["fines"]["access"]["review"]
    return " ".join([f"<@&{r}>" for r in acc["roles"]] + [f"<@{u}>" for u in acc["users"]])


def deny_fines(cfg: dict, action: str) -> str:
    return f"🚫 У вас нет доступа к действию: **{FINE_ACTIONS[action]}**.{freeze_hint(cfg)}"


def fines_summary(cfg: dict) -> dict:
    """Сводка для статуса бота и статуса сервера."""
    items = list(cfg["fines"]["items"].values())
    return {"open": sum(1 for x in items if x["status"] in OPEN_STATUSES),
            "review": sum(1 for x in items if x["status"] in QUEUE_STATUSES),
            "overdue": sum(1 for x in items if is_overdue(x))}


# ── личные уведомления
NOTIFY = {
    "issued": ("⏳ На вас выписан штраф", "Он ожидает рассмотрения уполномоченными.", discord.Colour.gold()),
    "approve": ("📄 Штраф одобрен", "Его нужно оплатить.", discord.Colour.red()),
    "reject": ("❌ Штраф отклонён", "", discord.Colour.green()),
    "payok": ("✅ Оплата подтверждена", "Спасибо!", discord.Colour.green()),
    "payno": ("🧾 Оплата отклонена", "Проверьте причину и отправьте оплату снова.", discord.Colour.red()),
    "appealok": ("🚫 Обжалование принято", "Штраф отменён.", discord.Colour.green()),
    "appealno": ("⚖️ Обжалование отклонено", "Штраф остаётся в силе.", discord.Colour.red()),
    "cancel": ("🚫 Штраф отменён", "", discord.Colour.green()),
    "edit": ("✏️ Штраф изменён", "", discord.Colour.gold()),
    "soon": ("⏰ Срок оплаты скоро истекает", "Оплатите штраф в ближайшие сутки.", discord.Colour.orange()),
    "overdue": ("⚠️ Срок оплаты истёк", "Оплатите штраф как можно скорее.", discord.Colour.red()),
}


async def resolve_member(guild: discord.Guild, uid: int) -> Optional[discord.Member]:
    """Участник из кэша, а если его там нет — запросом к Discord. У бота нет интента «Участники сервера»,
    поэтому кэш обычно пуст, и без запроса личные сообщения не отправлялись бы никому."""
    m = guild.get_member(uid)
    if m is not None:
        return m
    try:
        return await guild.fetch_member(uid)
    except discord.HTTPException:
        return None


NOTIFY_RESULT = {
    "sent": "📨 Личное уведомление участнику отправлено.",
    "off_server": "ℹ️ Личные уведомления отключены на сервере (`/fines settings notify_dm`).",
    "off_user": "ℹ️ Участник отключил личные уведомления (`/fines notify`).",
    "closed": "⚠️ Личное уведомление не доставлено: у участника закрыты личные сообщения от участников сервера.",
    "left": "⚠️ Личное уведомление не отправлено: участника нет на сервере.",
    "error": "⚠️ Личное уведомление не отправлено: ошибка Discord (подробности в логе бота).",
}


async def notify(guild: discord.Guild, cfg: dict, f: dict, event: str) -> str:
    """Личное сообщение владельцу штрафа. Возвращает код результата (ключ NOTIFY_RESULT), ничего не ломает."""
    fi = cfg["fines"]
    if not fi["notify_dm"]:
        return "off_server"
    if f["user"] in fi["dm_off"]:
        return "off_user"
    member = await resolve_member(guild, f["user"])
    if member is None or member.bot:
        log.warning("Уведомление по штрафу #%s не отправлено: участник %s не найден на сервере", f["id"], f["user"])
        return "left"
    title, text, colour = NOTIFY[event]
    lines = [f"**Штраф #{f['id']}** · {money(cfg, f['amount'])}", f"📝 **Причина:** {f['reason']}"]
    if f.get("note") and event not in ("approve", "issued"):
        lines.append(f"💬 **Примечание:** {f['note']}")
    if f.get("due") and f["status"] == "active":
        lines.append(f"Срок оплаты: <t:{f['due']}:f> (<t:{f['due']}:R>)")
    if text:
        lines.append(text)
    lines.append("Профиль и оплата: `/fines profile`\nОтключить уведомления: `/fines notify`")
    e = discord.Embed(title=title, description="\n".join(lines), colour=colour, timestamp=discord.utils.utcnow())
    e.set_footer(text=f"Сервер: {guild.name}")
    try:
        await member.send(embed=polish(e, guild.id))
        return "sent"
    except discord.Forbidden:
        log.info("Уведомление по штрафу #%s не доставлено: у участника %s закрыты личные сообщения", f["id"], f["user"])
        return "closed"
    except discord.HTTPException:
        log.exception("Не удалось отправить уведомление по штрафу #%s участнику %s", f["id"], f["user"])
        return "error"


# ── карточки заявок в общем канале
def request_embed(cfg: dict, f: dict, req: Optional[dict] = None) -> discord.Embed:
    req = req or f["req"]
    pay = req["kind"] == "payment"
    dec = req.get("decision")
    colour = (discord.Colour.green() if dec["ok"] else discord.Colour.red()) if dec else discord.Colour.gold()
    e = discord.Embed(title=f"{'💳 Оплата' if pay else '⚖️ Обжалование'} штрафа #{f['id']}", colour=colour,
                      timestamp=discord.utils.utcnow())
    e.add_field(name="Участник", value=f"<@{f['user']}>")
    e.add_field(name="Сумма", value=money(cfg, f["amount"]))
    e.add_field(name="Выписал", value=f"<@{f['issuer']}>")
    e.add_field(name="Причина штрафа", value=f["reason"][:1024], inline=False)
    if req.get("text"):
        e.add_field(name="Комментарий" if pay else "Доводы участника", value=req["text"][:1024], inline=False)
    if req.get("proof_url"):
        e.set_image(url=req["proof_url"])
    if dec:
        e.add_field(name="Решение", value=f"{dec['text']} — <@{dec['by']}> · <t:{dec['ts']}:f>", inline=False)
    else:
        e.set_footer(text="Ожидает решения уполномоченных")
    return e


def request_view(fid: int, kind: str) -> discord.ui.View:
    v = discord.ui.View(timeout=None)
    if kind == "payment":
        acts = [("payok", "Подтвердить оплату", discord.ButtonStyle.success, "✅"),
                ("payno", "Отклонить оплату", discord.ButtonStyle.danger, "❌")]
    else:
        acts = [("appealok", "Принять обжалование", discord.ButtonStyle.success, "✅"),
                ("appealno", "Отклонить обжалование", discord.ButtonStyle.danger, "❌")]
    for act, label, style, emoji in acts:
        v.add_item(FineButton(act, fid, f"{label} #{fid}", style, emoji))
    return v


async def sync_request(guild: discord.Guild, cfg: dict, f: dict):
    """Обновляет карточку заявки в канале после решения, принятого не из самой карточки."""
    req = f.get("req")
    ch = guild.get_channel(req["channel"]) if req else None
    if ch is None or not req.get("message"):
        return
    try:
        await ch.get_partial_message(req["message"]).edit(embed=request_embed(cfg, f), view=None)
    except discord.HTTPException:
        pass


# ── кнопки (постоянные: работают после перезапуска бота)
class FineButton(discord.ui.DynamicItem[discord.ui.Button],
                 template=r"fine:(?P<act>[a-z]+):(?P<id>\d+)(?::(?P<ctx>[a-z]\d+))?"):
    """ctx — откуда нажата кнопка: пусто — профиль или карточка, q<страница> — очередь."""

    def __init__(self, act: str, fine_id: int, label: str = "Штраф",
                 style: discord.ButtonStyle = discord.ButtonStyle.secondary, emoji=None, row: Optional[int] = None,
                 ctx: Optional[str] = None):
        cid = f"fine:{act}:{fine_id}" + (f":{ctx}" if ctx else "")
        super().__init__(discord.ui.Button(label=label, style=style, emoji=emoji, custom_id=cid, row=row))
        self.act, self.fine_id, self.ctx = act, fine_id, ctx

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match, /):
        return cls(match["act"], int(match["id"]), item.label or "Штраф", item.style, item.emoji,
                   ctx=match["ctx"])

    async def callback(self, interaction: discord.Interaction):
        await handle_fine_button(interaction, self.act, self.fine_id, self.ctx)


class FinePageButton(discord.ui.DynamicItem[discord.ui.Button], template=r"finepage:(?P<uid>\d+):(?P<page>\d+)"):
    """Страницы профиля участника (uid) или очереди на рассмотрение (uid = 0)."""

    def __init__(self, uid: int, page: int, label: str = "Стр."):
        super().__init__(discord.ui.Button(label=label, style=discord.ButtonStyle.secondary,
                                           custom_id=f"finepage:{uid}:{page}", row=4))
        self.uid, self.page = uid, page

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match, /):
        return cls(int(match["uid"]), int(match["page"]), item.label or "Стр.")

    async def callback(self, interaction: discord.Interaction):
        cfg = bot.store.cfg(interaction.guild_id)
        if self.uid == 0:
            if not fines_ok(interaction.user, cfg, "review"):
                return await redraw(interaction, content=deny_fines(cfg, "review"), embed=None, view=None)
            embed, view = build_queue(interaction.guild, cfg, interaction.user, self.page)
        else:
            embed, view = build_profile(interaction.guild, cfg, self.uid, interaction.user, self.page)
        await redraw(interaction, embed=embed, view=view)


class FineListButton(discord.ui.DynamicItem[discord.ui.Button],
                     template=r"finelist:(?P<st>[a-z]+):(?P<uid>\d+):(?P<page>\d+)"):
    def __init__(self, st: str, uid: int, page: int, label: str = "Стр."):
        super().__init__(discord.ui.Button(label=label, style=discord.ButtonStyle.secondary,
                                           custom_id=f"finelist:{st}:{uid}:{page}"))
        self.st, self.uid, self.page = st, uid, page

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match, /):
        return cls(match["st"], int(match["uid"]), int(match["page"]), item.label or "Стр.")

    async def callback(self, interaction: discord.Interaction):
        cfg = bot.store.cfg(interaction.guild_id)
        if not (fines_ok(interaction.user, cfg, "issue") or fines_ok(interaction.user, cfg, "review")):
            return await redraw(interaction, content=deny_fines(cfg, "issue"), embed=None, view=None)
        embed, view = build_list(interaction.guild, cfg, self.st, self.uid, self.page)
        await redraw(interaction, embed=embed, view=view)


# ── профиль и очередь
def fine_buttons(cfg: dict, f: dict, viewer: discord.Member, is_self: bool, can_see: bool) -> list:
    st, fid = f["status"], f["id"]
    ok, bad = discord.ButtonStyle.success, discord.ButtonStyle.danger
    out = []
    if is_self and st == "active":
        out.append(("pay", f"Оплатить штраф #{fid}", ok, "💳"))
        if not f["appealed"]:
            # в Discord нет жёлтых кнопок: серая кнопка с жёлтым значком
            out.append(("appeal", f"Обжаловать штраф #{fid}", discord.ButtonStyle.secondary, "🟡"))
    if review_ok(viewer, cfg, f):
        if st == "pending":
            out += [("approve", f"Одобрить штраф #{fid}", ok, "✅"), ("reject", f"Отклонить штраф #{fid}", bad, "❌")]
        if st == "payment":
            out += [("payok", f"Подтвердить оплату #{fid}", ok, "✅"), ("payno", f"Отклонить оплату #{fid}", bad, "❌")]
        if st == "appeal":
            out += [("appealok", f"Принять обжалование #{fid}", ok, "✅"),
                    ("appealno", f"Отклонить обжалование #{fid}", bad, "❌")]
    if can_see and f.get("history"):
        out.append(("history", f"История #{fid}", discord.ButtonStyle.secondary, "📜"))
    return out


def fine_field(cfg: dict, f: dict, can_see: bool, with_user: bool = False):
    emoji, name = FINE_STATUSES[f["status"]]
    late = " · ⏰ просрочен" if is_overdue(f) else ""
    lines = []
    if with_user:
        lines.append(f"Участник: <@{f['user']}>")
    lines += [f"📝 **Причина:** {f['reason'] if can_see else '🔒 скрыта'}",
              f"Выписал <@{f['issuer']}> · <t:{f['created']}:d>"]
    if f["status"] == "active" and f.get("due"):
        lines.append(f"Срок оплаты: <t:{f['due']}:d> (<t:{f['due']}:R>)")
    if f.get("note"):
        lines.append(f"💬 **Примечание:** {f['note']}")
    return f"#{f['id']} · {money(cfg, f['amount'])} · {emoji} {name}{late}", "\n".join(lines)[:1024]


def build_profile(guild: discord.Guild, cfg: dict, target_id: int, viewer: discord.Member, page: int = 0):
    fines = user_fines(cfg, target_id)
    pages = max(1, math.ceil(len(fines) / FINES_PER_PAGE))
    page = max(0, min(page, pages - 1))
    chunk = fines[page * FINES_PER_PAGE:(page + 1) * FINES_PER_PAGE]
    is_self = viewer.id == target_id
    member = guild.get_member(target_id)
    e = discord.Embed(title=f"💸 Штрафы: {member.display_name}" if member else "💸 Штрафы участника",
                      colour=discord.Colour.red() if any(x["status"] == "active" for x in fines) else discord.Colour.blurple())
    if member:
        e.set_thumbnail(url=member.display_avatar.url)
    due = [x for x in fines if x["status"] == "active"]
    count = lambda st: sum(1 for x in fines if x["status"] == st)
    late = [x for x in due if is_overdue(x)]
    if fines:
        e.description = (f"<@{target_id}>\n**К оплате:** {money(cfg, sum(x['amount'] for x in due))} ({len(due)} шт.)"
                         + (f" · ⏰ просрочено: {len(late)}" if late else "") + "\n"
                         f"На рассмотрении: {count('pending')} · Оплата на проверке: {count('payment')} · "
                         f"Обжалуется: {count('appeal')} · Оплачено: {count('paid')}")
    else:
        e.description = f"<@{target_id}>\nШтрафов нет 🎉"
    view = discord.ui.View(timeout=600)
    for row, f in enumerate(chunk):
        can_see = can_see_details(viewer, cfg, f)
        name, value = fine_field(cfg, f, can_see)
        e.add_field(name=name, value=value, inline=False)
        for act, label, style, em in fine_buttons(cfg, f, viewer, is_self, can_see):
            view.add_item(FineButton(act, f["id"], label, style, em, row=row))
    if pages > 1:
        e.set_footer(text=f"Страница {page + 1}/{pages} · всего штрафов: {len(fines)}")
        if page > 0:
            view.add_item(FinePageButton(target_id, page - 1, "◀ Назад"))
        if page < pages - 1:
            view.add_item(FinePageButton(target_id, page + 1, "Вперёд ▶"))
    return style_section(e, guild.id, "fines"), view


def queue_items(cfg: dict, viewer: discord.Member) -> list:
    """Штрафы, ожидающие решения, которые этот уполномоченный вправе рассматривать; старые — первыми."""
    items = [x for x in cfg["fines"]["items"].values() if x["status"] in QUEUE_STATUSES and review_ok(viewer, cfg, x)]
    return sorted(items, key=lambda x: (x["updated"], x["id"]))


def build_queue(guild: discord.Guild, cfg: dict, viewer: discord.Member, page: int = 0):
    items = queue_items(cfg, viewer)
    pages = max(1, math.ceil(len(items) / FINES_PER_PAGE))
    page = max(0, min(page, pages - 1))
    chunk = items[page * FINES_PER_PAGE:(page + 1) * FINES_PER_PAGE]
    allq = [x for x in cfg["fines"]["items"].values() if x["status"] in QUEUE_STATUSES]
    count = lambda st: sum(1 for x in allq if x["status"] == st)
    e = discord.Embed(title="📥 Очередь на рассмотрение", colour=discord.Colour.gold() if items else discord.Colour.green())
    e.description = (f"⏳ Штрафы на одобрение: **{count('pending')}** · 🧾 Оплаты: **{count('payment')}** · "
                     f"⚖️ Обжалования: **{count('appeal')}**\nСначала самые старые."
                     + ("" if items else "\n\nНичего не ждёт вашего решения 🎉"))
    view = discord.ui.View(timeout=600)
    for row, f in enumerate(chunk):
        name, value = fine_field(cfg, f, True, with_user=True)
        e.add_field(name=name, value=value, inline=False)
        for act, label, style, em in fine_buttons(cfg, f, viewer, False, True):
            view.add_item(FineButton(act, f["id"], label, style, em, row=row, ctx=f"q{page}"))
    if pages > 1:
        e.set_footer(text=f"Страница {page + 1}/{pages} · в очереди: {len(items)}")
        if page > 0:
            view.add_item(FinePageButton(0, page - 1, "◀ Назад"))
        if page < pages - 1:
            view.add_item(FinePageButton(0, page + 1, "Вперёд ▶"))
    return e, view


def build_list(guild: discord.Guild, cfg: dict, status: str, uid: int, page: int = 0):
    items = [x for x in cfg["fines"]["items"].values()
             if (status == "all" or x["status"] == status or (status == "overdue" and is_overdue(x)))
             and (not uid or x["user"] == uid)]
    items.sort(key=lambda x: -x["id"])
    pages = max(1, math.ceil(len(items) / LIST_PER_PAGE))
    page = max(0, min(page, pages - 1))
    chunk = items[page * LIST_PER_PAGE:(page + 1) * LIST_PER_PAGE]
    names = {"all": "все", "overdue": "⏰ просроченные", **{k: f"{v[0]} {v[1]}" for k, v in FINE_STATUSES.items()}}
    e = discord.Embed(title=f"📚 Штрафы · {names[status]}", colour=discord.Colour.blurple())
    lines = []
    for f in chunk:
        emoji, name = FINE_STATUSES[f["status"]]
        lines.append(f"**#{f['id']}** · <@{f['user']}> · {money(cfg, f['amount'])} · {emoji} {name}"
                     f"{' ⏰' if is_overdue(f) else ''} · <t:{f['created']}:d>")
    e.description = "\n".join(lines) or "Ничего не найдено."
    e.set_footer(text=f"Страница {page + 1}/{pages} · найдено: {len(items)}")
    view = discord.ui.View(timeout=600)
    if page > 0:
        view.add_item(FineListButton(status, uid, page - 1, "◀ Назад"))
    if page < pages - 1:
        view.add_item(FineListButton(status, uid, page + 1, "Вперёд ▶"))
    return e, view


# ── проверки состояния и прав: выполняются при каждом нажатии и при отправке окна
def check_review(i: discord.Interaction, cfg: dict, f: dict, act: str) -> Optional[str]:
    if not fines_ok(i.user, cfg, "review"):
        return deny_fines(cfg, "review")
    if not review_ok(i.user, cfg, f):
        return "🚫 Нельзя рассматривать штрафы, выписанные на вас: это сделает другой уполномоченный."
    if f["status"] != REVIEW_STATUS[act]:
        return f"ℹ️ Статус штрафа #{f['id']} уже изменился: {' '.join(FINE_STATUSES[f['status']])}."
    return None


def check_owner(i: discord.Interaction, cfg: dict, f: dict, act: str) -> Optional[str]:
    if i.user.id != f["user"]:
        return "🚫 Это не ваш штраф."
    if f["status"] != "active":
        return f"ℹ️ Штраф #{f['id']} сейчас «{FINE_STATUSES[f['status']][1]}», это действие недоступно."
    if act == "appeal" and f["appealed"]:
        return "ℹ️ По этому штрафу обжалование уже подавалось."
    if not i.guild.get_channel(cfg["fines"]["channel"] or 0):
        return "⚠️ Канал для заявок не настроен. Сообщите уполномоченным: его задаёт `/fines channel`."
    return None


def override_fines(actor: discord.Member, cfg: dict, f: Optional[dict] = None, action: str = "review") -> bool:
    """Решение принято только благодаря привилегии создателя (или его команды)."""
    if not is_creator(actor):
        return False
    if f is not None and action == "review":
        return not review_ok(actor, cfg, f, creator=False)
    return not fines_ok(actor, cfg, action, creator=False)


async def decide(guild: discord.Guild, cfg: dict, f: dict, actor: discord.Member, act: str, note: str):
    res = {
        "approve": ("active", "Штраф одобрен"),
        "reject": ("rejected", "Штраф отклонён"),
        "payok": ("paid", "Оплата подтверждена"),
        "payno": ("active", "Оплата отклонена"),
        "appealok": ("cancelled", "Обжалование принято, штраф отменён"),
        "appealno": ("active", "Обжалование отклонено"),
    }[act]
    f["status"] = res[0]
    f["note"] = f"{res[1]}. {'Комментарий' if act in ('approve', 'payok') else 'Причина'}: {note}" if note and act not in ("approve", "payok") else (
        res[1] if act in ("reject", "payno", "appealok", "appealno") else "")
    if act == "appealno":
        f["appealed"] = True
    if act == "approve" and not f.get("due"):   # срок оплаты отсчитывается от одобрения
        days = f["due_days"] if f.get("due_days") is not None else cfg["fines"]["due_days"]
        if days and days > 0:
            f["due"] = int(time.time()) + days * 86400
            f["remind"] = {"soon": False, "overdue": False}
    fine_event(f, actor.id, res[1], note)
    if f.get("req") and act in ("payok", "payno", "appealok", "appealno"):
        f["req"]["decision"] = {"by": actor.id, "ts": int(time.time()), "text": res[1] + (f": {note}" if note else ""),
                                "ok": act in ("payok", "appealok")}
    bot.store.save()
    await audit(guild, cfg, actor.id, "fines",
                f"Штраф #{f['id']} (<@{f['user']}>): {res[1]}" + (f" — {note}" if note else ""),
                override_fines(actor, cfg, f))
    await notify(guild, cfg, f, act)


async def finish_decision(i: discord.Interaction, cfg: dict, f: dict, act: str, note: str, in_channel: bool,
                          ctx: Optional[str] = None):
    """Применяет решение и обновляет то сообщение, из которого оно принято (карточка, очередь или профиль)."""
    await decide(i.guild, cfg, f, i.user, act, note)
    if in_channel and f.get("req") and f["req"].get("decision"):
        await rewrite(i, embed=request_embed(cfg, f), view=None)
    elif ctx and ctx.startswith("q"):
        embed, view = build_queue(i.guild, cfg, i.user, int(ctx[1:] or 0))
        await rewrite(i, embed=embed, view=view)
        await sync_request(i.guild, cfg, f)
    else:
        embed, view = build_profile(i.guild, cfg, f["user"], i.user, page_of(cfg, f))
        await rewrite(i, embed=embed, view=view)
        await sync_request(i.guild, cfg, f)


async def submit_request(guild: discord.Guild, cfg: dict, f: dict, actor: discord.Member, kind: str, text: str,
                         att: Optional[discord.Attachment]):
    """Отправляет заявку (оплата / обжалование) в общий канал. При ошибке данные штрафа не меняются."""
    ch = guild.get_channel(cfg["fines"]["channel"] or 0)
    if ch is None:
        raise FineError("Канал для заявок не настроен или недоступен. Сообщите уполномоченным: `/fines channel`.")
    file, name = None, None
    if att is not None:
        ctype = (att.content_type or "").lower()
        if not (ctype.startswith("image/") or att.filename.lower().endswith((".png", ".jpg", ".jpeg", ".webp", ".gif"))):
            raise FineError("Нужно изображение: фото или скриншот (png, jpg, webp, gif).")
        if att.size > MAX_PROOF_BYTES:
            raise FineError("Файл слишком большой (максимум 10 МБ).")
        ext = att.filename.rsplit(".", 1)[-1].lower() if "." in att.filename else "png"
        name = f"fine-{f['id']}-{kind}.{ext if len(ext) <= 5 else 'png'}"
        file = discord.File(io.BytesIO(await att.read()), filename=name)   # переносим файл, чтобы он не пропал
    req = {"kind": kind, "channel": ch.id, "message": None, "text": text.strip(),
           "proof_url": f"attachment://{name}" if name else None, "decision": None}
    pings = review_pings(cfg)
    head = ("💳 Новая оплата штрафа" if kind == "payment" else "⚖️ Новое обжалование штрафа")
    content = f"{pings}\n{head} #{f['id']}" if pings else f"{head} #{f['id']} (уполномоченные не заданы: `/fines access`)"
    try:
        msg = await ch.send(content=content, embed=request_embed(cfg, f, req), file=file or discord.utils.MISSING,
                            view=request_view(f["id"], kind),
                            allowed_mentions=discord.AllowedMentions(users=True, roles=True))
    except discord.Forbidden:
        raise FineError("У бота нет прав писать в канал заявок.")
    except discord.HTTPException as e:
        raise FineError(f"Не удалось отправить заявку: {e}")
    req["message"] = msg.id
    if msg.attachments:
        req["proof_url"] = msg.attachments[0].url
    f["req"] = req
    f["status"] = "payment" if kind == "payment" else "appeal"
    f["note"] = ""
    fine_event(f, actor.id, "Оплата отправлена на проверку" if kind == "payment" else "Подано обжалование", text)
    bot.store.save()
    await audit(guild, cfg, actor.id, "fines",
                f"Штраф #{f['id']} (<@{f['user']}>): " + ("оплата отправлена на проверку" if kind == "payment"
                                                        else "подано обжалование"))


# ── окна ввода
def _file_label(text: str, required: bool, desc: Optional[str] = None):
    return discord.ui.Label(text=text, description=desc,
                            component=discord.ui.FileUpload(required=required, min_values=1 if required else 0,
                                                            max_values=1))


def _text_label(text: str, required: bool, length: int, desc: Optional[str] = None):
    return discord.ui.Label(text=text, description=desc,
                            component=discord.ui.TextInput(style=discord.TextStyle.paragraph, required=required,
                                                           max_length=length))


class PayModal(discord.ui.Modal):
    def __init__(self, fid: int):
        super().__init__(title=f"Оплата штрафа #{fid}"[:45])
        self.fid = fid
        self.proof = _file_label("Подтверждение оплаты", True, "Прикрепите фото или скриншот")
        self.comment = _text_label("Комментарий", False, 500, "Необязательно")
        self.add_item(self.proof)
        self.add_item(self.comment)

    async def on_submit(self, i: discord.Interaction):
        cfg = bot.store.cfg(i.guild_id)
        f = get_fine(cfg, self.fid)
        err = check_owner(i, cfg, f, "pay") if f else "Штраф не найден."
        if err:
            return await say(i, err, ephemeral=True)
        files = self.proof.component.values
        if not files:
            return await say(i, "❌ Нужно прикрепить фото или скриншот оплаты.", ephemeral=True)
        await i.response.defer()
        try:
            await submit_request(i.guild, cfg, f, i.user, "payment", self.comment.component.value or "", files[0])
        except FineError as e:
            return await follow(i, f"❌ {e}", ephemeral=True)
        embed, view = build_profile(i.guild, cfg, f["user"], i.user, page_of(cfg, f))
        await rewrite(i, embed=embed, view=view)
        await follow(i, f"✅ Оплата штрафа #{f['id']} отправлена на проверку. Статус: "
                              f"{' '.join(FINE_STATUSES['payment'])}.", ephemeral=True)


class AppealModal(discord.ui.Modal):
    def __init__(self, fid: int):
        super().__init__(title=f"Обжалование штрафа #{fid}"[:45])
        self.fid = fid
        self.reason = _text_label("Почему штраф несправедлив", True, 1000)
        self.add_item(self.reason)
        self.proof = None
        if HAS_FILE_UPLOAD:
            self.proof = _file_label("Доказательства", False, "Необязательно: фото или скриншот")
            self.add_item(self.proof)

    async def on_submit(self, i: discord.Interaction):
        cfg = bot.store.cfg(i.guild_id)
        f = get_fine(cfg, self.fid)
        err = check_owner(i, cfg, f, "appeal") if f else "Штраф не найден."
        if err:
            return await say(i, err, ephemeral=True)
        files = self.proof.component.values if self.proof is not None else []
        await i.response.defer()
        try:
            await submit_request(i.guild, cfg, f, i.user, "appeal", self.reason.component.value or "",
                                 files[0] if files else None)
        except FineError as e:
            return await follow(i, f"❌ {e}", ephemeral=True)
        embed, view = build_profile(i.guild, cfg, f["user"], i.user, page_of(cfg, f))
        await rewrite(i, embed=embed, view=view)
        await follow(i, f"✅ Обжалование штрафа #{f['id']} отправлено. Статус: "
                              f"{' '.join(FINE_STATUSES['appeal'])}.", ephemeral=True)


class ReasonModal(discord.ui.Modal):
    TITLES = {"reject": "Отклонение штрафа", "payno": "Отклонение оплаты", "appealno": "Отклонение обжалования"}

    def __init__(self, fid: int, act: str, in_channel: bool, ctx: Optional[str] = None):
        super().__init__(title=f"{self.TITLES[act]} #{fid}"[:45])
        self.fid, self.act, self.in_channel, self.ctx = fid, act, in_channel, ctx
        self.reason = _text_label("Причина", False, 300, "Необязательно, увидит участник")
        self.add_item(self.reason)

    async def on_submit(self, i: discord.Interaction):
        cfg = bot.store.cfg(i.guild_id)
        f = get_fine(cfg, self.fid)
        err = check_review(i, cfg, f, self.act) if f else "Штраф не найден."   # права могли пропасть, пока окно было открыто
        if err:
            return await say(i, err, ephemeral=True)
        await i.response.defer()
        await finish_decision(i, cfg, f, self.act, (self.reason.component.value or "").strip(), self.in_channel,
                              self.ctx)


async def show_history(i: discord.Interaction, cfg: dict, f: dict):
    if not can_see_details(i.user, cfg, f):
        return await say(i, "🔒 История этого штрафа вам недоступна.", ephemeral=True)
    lines = []
    for ev in reversed(f.get("history", [])):
        who = fmt_actor(ev["actor"])
        lines.append(f"<t:{ev['ts']}:f> — {who}: **{ev['event']}**" + (f" — {ev['note']}" if ev.get("note") else ""))
    out, total = [], 0
    for ln in lines:
        if total + len(ln) > 3800:
            out.append("…")
            break
        out.append(ln)
        total += len(ln) + 1
    e = discord.Embed(title=f"📜 История штрафа #{f['id']}", description="\n".join(out) or "Событий нет.",
                      colour=discord.Colour.blurple())
    e.set_footer(text=f"{money(cfg, f['amount'])} · {' '.join(FINE_STATUSES[f['status']])}")
    await say(i, embed=e, ephemeral=True, allowed_mentions=discord.AllowedMentions.none())


async def handle_fine_button(i: discord.Interaction, act: str, fid: int, ctx: Optional[str] = None):
    cfg = bot.store.cfg(i.guild_id)
    f = get_fine(cfg, fid)
    if not f:
        return await say(i, f"❌ Штраф #{fid} не найден.", ephemeral=True)
    if act == "history":
        return await show_history(i, cfg, f)
    in_channel = bool(f.get("req") and i.message and f["req"].get("message") == i.message.id)
    if act in REVIEW_STATUS:
        err = check_review(i, cfg, f, act)
        if err:
            return await say(i, err, ephemeral=True)
        if act in ("reject", "payno", "appealno"):
            return await i.response.send_modal(ReasonModal(fid, act, in_channel, ctx))
        await i.response.defer()
        return await finish_decision(i, cfg, f, act, "", in_channel, ctx)
    if act in ("pay", "appeal"):
        err = check_owner(i, cfg, f, act)
        if err:
            return await say(i, err, ephemeral=True)
        if act == "appeal":
            return await i.response.send_modal(AppealModal(fid))
        if HAS_FILE_UPLOAD:
            return await i.response.send_modal(PayModal(fid))
        return await say(i, 
            f"Эта версия библиотеки не поддерживает загрузку файлов в окне. Оплатите командой "
            f"{cmd_mention('fines pay')}: `number: {fid}`, `proof` — ваше фото или скриншот.", ephemeral=True)
    await say(i, "Неизвестное действие.", ephemeral=True)


# ── напоминания о сроке оплаты
@tasks.loop(minutes=10)
async def fines_watch():
    """За сутки до срока и после его истечения отправляет участнику напоминание (по одному разу) и пишет в журнал."""
    now = int(time.time())
    for gid in list(bot.store.data):
        guild = bot.get_guild(int(gid))
        if not guild:
            continue
        try:
            cfg = bot.store.cfg(int(gid))
            changed = False
            for f in list(cfg["fines"]["items"].values()):
                if f["status"] != "active" or not f.get("due"):
                    continue
                rem = f.setdefault("remind", {"soon": False, "overdue": False})
                if f["due"] <= now and not rem["overdue"]:
                    rem["overdue"], changed = True, True
                    await audit(guild, cfg, 0, "fines", f"Штраф #{f['id']} (<@{f['user']}>) просрочен")
                    await notify(guild, cfg, f, "overdue")
                elif 0 < f["due"] - now <= 86400 and not rem["soon"]:
                    rem["soon"], changed = True, True
                    await notify(guild, cfg, f, "soon")
            if changed:
                bot.store.save()
        except Exception:
            log.exception("Ошибка проверки сроков штрафов (guild %s)", gid)


@fines_watch.before_loop
async def _fines_wait():
    await bot.wait_until_ready()


# ── команды
fn = app_commands.Group(name="fines", description="Штрафы: профиль, выписывание, оплата", guild_only=True)


def fines_settings_gate(i: discord.Interaction, cfg: dict) -> Optional[str]:
    ok, text = ann_decision(i.user, cfg, "fines_settings")   # как остальные настройки: управляющие, при заморозке — «контролёры»
    return None if ok else text


def staff_gate(i: discord.Interaction, cfg: dict) -> Optional[str]:
    if fines_ok(i.user, cfg, "issue") or fines_ok(i.user, cfg, "review"):
        return None
    return deny_fines(cfg, "issue")


@fn.command(name="profile", description="Профиль штрафов: свой или другого участника")
@app_commands.describe(user="Чей профиль показать (по умолчанию — ваш)")
async def cmd_f_profile(i: discord.Interaction, user: Optional[discord.Member] = None):
    cfg = bot.store.cfg(i.guild_id)
    target = user or i.user
    if target.bot:
        return await say(i, "ℹ️ У ботов нет профиля штрафов.", ephemeral=True)
    embed, view = build_profile(i.guild, cfg, target.id, i.user, 0)
    await say(i, embed=embed, view=view, ephemeral=True)


@fn.command(name="queue", description="Очередь на рассмотрение: штрафы, оплаты и обжалования, ждущие решения")
async def cmd_f_queue(i: discord.Interaction):
    cfg = bot.store.cfg(i.guild_id)
    if not fines_ok(i.user, cfg, "review"):
        return await say(i, deny_fines(cfg, "review"), ephemeral=True)
    embed, view = build_queue(i.guild, cfg, i.user, 0)
    await say(i, embed=embed, view=view, ephemeral=True)


@fn.command(name="issue", description="Выписать штраф участнику (сначала он попадёт на рассмотрение)")
@app_commands.describe(user="Кому", amount="Сумма штрафа", reason="Причина штрафа",
                       days="Срок оплаты в днях после одобрения (0 — без срока; пусто — по умолчанию)")
async def cmd_f_issue(i: discord.Interaction, user: discord.Member, amount: app_commands.Range[int, 1, 1_000_000_000],
                      reason: app_commands.Range[str, 3, 300], days: Optional[app_commands.Range[int, 0, 365]] = None):
    cfg = bot.store.cfg(i.guild_id)
    if not fines_ok(i.user, cfg, "issue"):
        return await say(i, deny_fines(cfg, "issue"), ephemeral=True)
    if user.bot:
        return await say(i, "❌ Нельзя выписать штраф боту.", ephemeral=True)
    fi = cfg["fines"]
    fid = fi["next_id"]
    fi["next_id"] += 1
    now = int(time.time())
    f = {"id": fid, "user": user.id, "amount": amount, "reason": reason.strip(), "status": "pending",
         "issuer": i.user.id, "created": now, "updated": now, "note": "", "appealed": False, "history": [],
         "req": None, "due_days": days, "due": None, "remind": {"soon": False, "overdue": False}}
    fi["items"][str(fid)] = f
    fine_event(f, i.user.id, "Штраф выписан", f"причина: {reason.strip()}")
    bot.store.save()
    await audit(i.guild, cfg, i.user.id, "fines",
                f"Выписан штраф #{fid} на {user.mention}: {money(cfg, amount)}. Причина: {reason.strip()}",
                override_fines(i.user, cfg, None, "issue"))
    dm = await notify(i.guild, cfg, f, "issued")
    eff = days if days is not None else fi["due_days"]
    await say(i, 
        f"✅ Штраф **#{fid}** на {user.mention}: **{money(cfg, amount)}**\n📝 **Причина:** {reason.strip()}\n"
        f"Статус: {' '.join(FINE_STATUSES['pending'])}. Он появился в профиле участника и ждёт одобрения "
        f"уполномоченных ({cmd_mention('fines queue')}).\n"
        + (f"Срок оплаты: {eff} дн. после одобрения." if eff else "Срок оплаты не задан.") + f"\n{NOTIFY_RESULT[dm]}",
        ephemeral=True, allowed_mentions=discord.AllowedMentions.none())


async def fine_number_ac(i: discord.Interaction, current: str) -> list[app_commands.Choice[int]]:
    cfg = bot.store.cfg(i.guild_id)
    out = []
    for f in user_fines(cfg, i.user.id):
        if f["status"] == "active" and (not current or current.lstrip("#") in str(f["id"])):
            out.append(app_commands.Choice(name=f"#{f['id']} · {money(cfg, f['amount'])} · {f['reason']}"[:100],
                                           value=f["id"]))
    return out[:25]


async def open_fine_ac(i: discord.Interaction, current: str) -> list[app_commands.Choice[int]]:
    """Подсказка номеров штрафов, с которыми можно работать (для /fines edit и /fines cancel)."""
    cfg = bot.store.cfg(i.guild_id)
    out = []
    for f in sorted(cfg["fines"]["items"].values(), key=lambda x: -x["id"]):
        if f["status"] in OPEN_STATUSES and edit_ok(i.user, cfg, f) and (not current or current.lstrip("#") in str(f["id"])):
            m = i.guild.get_member(f["user"])
            out.append(app_commands.Choice(
                name=f"#{f['id']} · {m.display_name if m else f['user']} · {money(cfg, f['amount'])} · "
                     f"{FINE_STATUSES[f['status']][1]}"[:100], value=f["id"]))
    return out[:25]


@fn.command(name="pay", description="Оплатить выписанный штраф: прикрепите фото или скриншот оплаты")
@app_commands.describe(number="Номер штрафа", proof="Фото или скриншот подтверждения оплаты",
                       comment="Комментарий (необязательно)")
@app_commands.autocomplete(number=fine_number_ac)
async def cmd_f_pay(i: discord.Interaction, number: int, proof: discord.Attachment,
                    comment: Optional[app_commands.Range[str, 1, 500]] = None):
    cfg = bot.store.cfg(i.guild_id)
    f = get_fine(cfg, number)
    err = check_owner(i, cfg, f, "pay") if f else f"❌ Штраф #{number} не найден."
    if err:
        return await say(i, err, ephemeral=True)
    await i.response.defer(ephemeral=True)
    try:
        await submit_request(i.guild, cfg, f, i.user, "payment", comment or "", proof)
    except FineError as e:
        return await follow(i, f"❌ {e}", ephemeral=True)
    await follow(i, f"✅ Оплата штрафа #{f['id']} отправлена на проверку. Статус: "
                          f"{' '.join(FINE_STATUSES['payment'])}.", ephemeral=True)


@fn.command(name="edit", description="Исправить сумму или причину штрафа (с записью в историю)")
@app_commands.describe(number="Номер штрафа", amount="Новая сумма", reason="Новая причина")
@app_commands.autocomplete(number=open_fine_ac)
async def cmd_f_edit(i: discord.Interaction, number: int, amount: Optional[app_commands.Range[int, 1, 1_000_000_000]] = None,
                     reason: Optional[app_commands.Range[str, 3, 300]] = None):
    cfg = bot.store.cfg(i.guild_id)
    f = get_fine(cfg, number)
    if not f:
        return await say(i, f"❌ Штраф #{number} не найден.", ephemeral=True)
    if not edit_ok(i.user, cfg, f):
        return await say(i, 
            "🚫 Править штраф могут рассматривающие, а выписавший — только свой штраф, пока он на рассмотрении "
            f"(и не на самого себя).{freeze_hint(cfg)}", ephemeral=True)
    if f["status"] not in ("pending", "active"):
        return await say(i, 
            f"ℹ️ Штраф #{number} сейчас «{FINE_STATUSES[f['status']][1]}»: править можно только штрафы на рассмотрении "
            "и выписанные. Если нужно, отмените штраф: `/fines cancel`.", ephemeral=True)
    if amount is None and reason is None:
        return await say(i, "ℹ️ Укажите новую сумму и/или причину.", ephemeral=True)
    changes = []
    if amount is not None and amount != f["amount"]:
        changes.append(f"сумма {money(cfg, f['amount'])} → {money(cfg, amount)}")
        f["amount"] = amount
    if reason is not None and reason.strip() != f["reason"]:
        changes.append(f"причина: «{f['reason']}» → «{reason.strip()}»")
        f["reason"] = reason.strip()
    if not changes:
        return await say(i, "ℹ️ Данные не изменились.", ephemeral=True)
    f["note"] = "Штраф изменён: " + "; ".join(changes)
    fine_event(f, i.user.id, "Штраф изменён", "; ".join(changes))
    bot.store.save()
    await audit(i.guild, cfg, i.user.id, "fines", f"Штраф #{number} изменён: {'; '.join(changes)}",
                is_creator(i.user) and not edit_ok(i.user, cfg, f, creator=False))
    await notify(i.guild, cfg, f, "edit")
    await say(i, f"✅ Штраф #{number} изменён: {'; '.join(changes)}", ephemeral=True,
                                  allowed_mentions=discord.AllowedMentions.none())


@fn.command(name="cancel", description="Отменить ошибочно выписанный штраф")
@app_commands.describe(number="Номер штрафа", reason="Причина отмены (увидит участник)")
@app_commands.autocomplete(number=open_fine_ac)
async def cmd_f_cancel(i: discord.Interaction, number: int, reason: Optional[app_commands.Range[str, 1, 300]] = None):
    cfg = bot.store.cfg(i.guild_id)
    f = get_fine(cfg, number)
    if not f:
        return await say(i, f"❌ Штраф #{number} не найден.", ephemeral=True)
    if not edit_ok(i.user, cfg, f):
        return await say(i, 
            "🚫 Отменять штраф могут рассматривающие, а выписавший — только свой штраф, пока он на рассмотрении "
            f"(и не на самого себя).{freeze_hint(cfg)}", ephemeral=True)
    if f["status"] not in OPEN_STATUSES:
        return await say(i, 
            f"ℹ️ Штраф #{number} уже «{FINE_STATUSES[f['status']][1]}»: отменять нечего.", ephemeral=True)
    f["status"] = "cancelled"
    f["note"] = "Штраф отменён уполномоченным" + (f". Причина: {reason.strip()}" if reason else "")
    fine_event(f, i.user.id, "Штраф отменён", f"причина: {reason.strip()}" if reason else "")
    if f.get("req") and not f["req"].get("decision"):    # закрываем висящую заявку в канале
        f["req"]["decision"] = {"by": i.user.id, "ts": int(time.time()), "text": "Штраф отменён уполномоченным",
                                "ok": False}
    bot.store.save()
    await audit(i.guild, cfg, i.user.id, "fines",
                f"Штраф #{number} (<@{f['user']}>) отменён" + (f". Причина: {reason.strip()}" if reason else ""),
                is_creator(i.user) and not edit_ok(i.user, cfg, f, creator=False))
    await sync_request(i.guild, cfg, f)
    await notify(i.guild, cfg, f, "cancel")
    await say(i, f"✅ Штраф #{number} отменён." + (f"\n📝 **Причина отмены:** {reason.strip()}" if reason else ""),
              ephemeral=True, allowed_mentions=discord.AllowedMentions.none())


LIST_STATUS_CHOICES = ([app_commands.Choice(name="Все", value="all"),
                        app_commands.Choice(name="⏰ Просроченные", value="overdue")]
                       + [app_commands.Choice(name=f"{e} {n}", value=k) for k, (e, n) in FINE_STATUSES.items()])


@fn.command(name="list", description="Список штрафов с фильтром по статусу и участнику (для уполномоченных)")
@app_commands.describe(status="Статус штрафа", user="Только штрафы этого участника")
@app_commands.choices(status=LIST_STATUS_CHOICES)
async def cmd_f_list(i: discord.Interaction, status: Optional[app_commands.Choice[str]] = None,
                     user: Optional[discord.Member] = None):
    cfg = bot.store.cfg(i.guild_id)
    if (err := staff_gate(i, cfg)):
        return await say(i, err, ephemeral=True)
    embed, view = build_list(i.guild, cfg, status.value if status else "all", user.id if user else 0, 0)
    await say(i, embed=embed, view=view, ephemeral=True,
                                  allowed_mentions=discord.AllowedMentions.none())


@fn.command(name="stats", description="Статистика штрафов: суммы, должники, оплаченное (для уполномоченных)")
@app_commands.describe(period="За какой период (по дате выписывания)")
@app_commands.choices(period=[app_commands.Choice(name="Всё время", value=0),
                              app_commands.Choice(name="7 дней", value=7), app_commands.Choice(name="30 дней", value=30)])
async def cmd_f_stats(i: discord.Interaction, period: Optional[app_commands.Choice[int]] = None):
    cfg = bot.store.cfg(i.guild_id)
    if (err := staff_gate(i, cfg)):
        return await say(i, err, ephemeral=True)
    days = period.value if period else 0
    since = int(time.time()) - days * 86400 if days else 0
    items = [x for x in cfg["fines"]["items"].values() if x["created"] >= since]
    agg = {k: [0, 0] for k in FINE_STATUSES}
    for x in items:
        agg[x["status"]][0] += 1
        agg[x["status"]][1] += x["amount"]
    late = [x for x in items if is_overdue(x)]
    unpaid = {}
    for x in items:
        if x["status"] in ("active", "payment", "appeal"):
            d = unpaid.setdefault(x["user"], [0, 0])
            d[0] += x["amount"]
            d[1] += 1
    top = sorted(unpaid.items(), key=lambda kv: -kv[1][0])[:5]
    total_sum = sum(x["amount"] for x in items)
    unpaid_sum = sum(v[0] for v in unpaid.values())
    paid_sum = agg["paid"][1]
    base = paid_sum + unpaid_sum
    e = discord.Embed(title=f"📊 Статистика штрафов · {period.name if period else 'всё время'}", colour=discord.Colour.blurple())
    e.add_field(name="Всего выписано", value=f"{len(items)} шт. · {money(cfg, total_sum)}", inline=False)
    for k in ("pending", "active", "payment", "appeal", "paid", "rejected", "cancelled"):
        em, nm = FINE_STATUSES[k]
        e.add_field(name=f"{em} {nm}", value=f"{agg[k][0]} шт. · {money(cfg, agg[k][1])}")
    e.add_field(name="⏰ Просрочено", value=f"{len(late)} шт. · {money(cfg, sum(x['amount'] for x in late))}")
    e.add_field(name="Собираемость", value=(f"{paid_sum * 100 // base}% по сумме (оплачено / оплачено + не оплачено)"
                                            if base else "нет данных"), inline=False)
    e.add_field(name="Топ должников (не оплачено)",
                value="\n".join(f"{n}. <@{u}> — {money(cfg, v[0])} ({v[1]} шт.)" for n, (u, v) in enumerate(top, 1))
                or "Должников нет 🎉", inline=False)
    await say(i, embed=e, ephemeral=True, allowed_mentions=discord.AllowedMentions.none())


def csv_safe(text: str) -> str:
    """Чтобы Excel не принял пользовательский текст за формулу."""
    return "'" + text if text.startswith(("=", "+", "-", "@", "\t", "\r")) else text


def fines_csv(cfg: dict, items: list, names: dict) -> bytes:
    tz = ZoneInfo(cfg["tz"])
    date = lambda ts: datetime.fromtimestamp(ts, tz).strftime("%d.%m.%Y %H:%M") if ts else ""
    who = lambda uid: csv_safe(names[uid]) if uid in names else f"id:{uid}"
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";")
    w.writerow(["Номер", "Участник", "ID участника", "Сумма", "Статус", "Причина", "Выписал", "Выписан", "Срок оплаты"])
    for f in sorted(items, key=lambda x: x["id"]):
        w.writerow([f["id"], who(f["user"]), f"id:{f['user']}", f["amount"], FINE_STATUSES[f["status"]][1],
                    csv_safe(f.get("reason", "")), who(f["issuer"]), date(f["created"]), date(f.get("due"))])
    return buf.getvalue().encode("utf-8-sig")      # с BOM, чтобы Excel показал кириллицу


# ── таблица Excel
XLSX_STATUS_FILL = {"pending": "FFF2CC", "active": "FCE4D6", "payment": "DDEBF7", "paid": "E2EFDA",
                    "rejected": "EDEDED", "appeal": "EADCF8", "cancelled": "EDEDED"}


def fines_xlsx(cfg: dict, items: list, names: dict, server: str, period: str) -> bytes:
    """Оформленная таблица: лист со штрафами и лист с итогами. Нужен openpyxl."""
    from openpyxl import Workbook
    from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side

    tz = ZoneInfo(cfg["tz"])
    when = lambda ts: datetime.fromtimestamp(ts, tz).replace(tzinfo=None) if ts else None
    who = lambda uid: names.get(uid, f"id:{uid}")
    fill = lambda c: PatternFill("solid", fgColor=c)
    thin = Side(style="thin", color="BFBFBF")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    money_fmt = '#,##0 "' + cfg["fines"]["currency"].replace('"', "") + '"'

    def put(ws, row, col, value, bold=False, colour=None, fmt=None, align="left", white=False):
        if isinstance(value, str):
            value = ILLEGAL_CHARACTERS_RE.sub("", value)
        c = ws.cell(row, col, value)
        if isinstance(value, str) and not value.startswith("=SUBTOTAL("):
            c.data_type = "s"            # текст пользователя никогда не считается формулой
        c.font = Font(name="Calibri", size=11, bold=bold, color="FFFFFF" if white else "000000")
        c.alignment = Alignment(horizontal=align, vertical="center", wrap_text=True)
        c.border = border
        if colour:
            c.fill = fill(colour)
        if fmt:
            c.number_format = fmt
        return c

    def title(ws, text, width):
        ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=width)
        c = ws.cell(1, 1, ILLEGAL_CHARACTERS_RE.sub("", text))
        c.data_type = "s"
        c.font = Font(name="Calibri", size=15, bold=True, color="FFFFFF")
        c.fill = fill("1F2A44")
        c.alignment = Alignment(horizontal="center", vertical="center")
        ws.row_dimensions[1].height = 30

    wb = Workbook()
    ws = wb.active
    ws.title = "Штрафы"
    heads = [("№", 7), ("Участник", 24), ("Сумма", 16), ("Статус", 20), ("Причина", 46), ("Выписал", 22),
             ("Выписан", 17), ("Срок оплаты", 17), ("ID участника", 22)]
    title(ws, f"Штрафы · {server} · {period}", len(heads))
    for col, (name, width) in enumerate(heads, 1):
        put(ws, 2, col, name, bold=True, colour="C0392B", align="center", white=True)
        ws.column_dimensions[ws.cell(2, col).column_letter].width = width
    ws.row_dimensions[2].height = 22
    rows = sorted(items, key=lambda x: x["id"])
    for row, f in enumerate(rows, 3):
        zebra = "F7F7F7" if row % 2 else None
        values = [f["id"], who(f["user"]), f["amount"], FINE_STATUSES[f["status"]][1], f.get("reason", ""),
                  who(f["issuer"]), when(f["created"]), when(f.get("due")), str(f["user"])]
        for col, value in enumerate(values, 1):
            put(ws, row, col, value, colour=XLSX_STATUS_FILL.get(f["status"]) if col == 4 else zebra,
                fmt={3: money_fmt, 7: "dd.mm.yyyy hh:mm", 8: "dd.mm.yyyy hh:mm"}.get(col),
                align="center" if col in (1, 4, 7, 8) else "right" if col == 3 else "left")
    last = len(rows) + 2
    put(ws, last + 1, 2, "Итого (с учётом фильтра)", bold=True, colour="D9D9D9")
    put(ws, last + 1, 3, f"=SUBTOTAL(9,C3:C{last})", bold=True, colour="D9D9D9", fmt=money_fmt)
    ws.freeze_panes = "C3"
    ws.auto_filter.ref = f"A2:I{last}"
    ws.page_setup.orientation = "landscape"
    ws.page_setup.fitToWidth, ws.page_setup.fitToHeight = 1, 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.print_title_rows = "1:2"

    total = wb.create_sheet("Итоги")
    title(total, f"Итоги · {period}", 3)
    for col, (name, width) in enumerate((("Статус", 28), ("Штрафов", 12), ("Сумма", 20)), 1):
        put(total, 2, col, name, bold=True, colour="C0392B", align="center", white=True)
        total.column_dimensions[total.cell(2, col).column_letter].width = width
    row = 3
    for key, (_, label) in FINE_STATUSES.items():
        found = [f for f in rows if f["status"] == key]
        put(total, row, 1, label, colour=XLSX_STATUS_FILL.get(key))
        put(total, row, 2, len(found), align="center")
        put(total, row, 3, sum(f["amount"] for f in found), fmt=money_fmt)
        row += 1
    put(total, row, 1, "Всего", bold=True, colour="D9D9D9")
    put(total, row, 2, len(rows), bold=True, colour="D9D9D9", align="center")
    put(total, row, 3, sum(f["amount"] for f in rows), bold=True, colour="D9D9D9", fmt=money_fmt)

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


@fn.command(name="export", description="Выгрузить штрафы в таблицу Excel (для уполномоченных)")
@app_commands.describe(period="За какой период (по дате выписывания)", user="Только штрафы этого участника")
@app_commands.choices(period=[app_commands.Choice(name="Всё время", value=0),
                              app_commands.Choice(name="7 дней", value=7), app_commands.Choice(name="30 дней", value=30),
                              app_commands.Choice(name="90 дней", value=90)])
async def cmd_f_export(i: discord.Interaction, period: Optional[app_commands.Choice[int]] = None,
                       user: Optional[discord.Member] = None):
    cfg = bot.store.cfg(i.guild_id)
    if (err := staff_gate(i, cfg)):
        return await say(i, err, ephemeral=True)
    days = period.value if period else 0
    since = int(time.time()) - days * 86400 if days else 0
    items = [x for x in cfg["fines"]["items"].values()
             if x["created"] >= since and (user is None or x["user"] == user.id)]
    if not items:
        return await say(i, "ℹ️ Под эти условия не попал ни один штраф.", ephemeral=True)
    await i.response.defer(ephemeral=True)
    names = {}
    ids = list(dict.fromkeys(u for x in items for u in (x["user"], x["issuer"])))
    for uid in ids[:100]:                     # не больше 100 запросов имён, дальше остаётся ID
        m = await resolve_member(i.guild, uid)
        if m is not None:
            names[uid] = m.display_name
    label = f"за {days} дней" if days else "за всё время"
    note = ""
    try:
        data, ext = fines_xlsx(cfg, items, names, i.guild.name, label), "xlsx"
    except ImportError:                  # хостинг не установил openpyxl
        data, ext = fines_csv(cfg, items, names), "csv"
        note = "\n⚠️ Без оформления: на хостинге не установлен `openpyxl` (добавьте его в `requirements.txt`)."
    file = discord.File(io.BytesIO(data), filename=f"fines_{datetime.now():%Y-%m-%d}.{ext}")
    await audit(i.guild, cfg, i.user.id, "fines", f"Выгрузка штрафов в таблицу ({len(items)} шт.)")
    await follow(i, f"📄 Штрафов в таблице: {len(items)}.{note}", file=file, ephemeral=True)


@fn.command(name="notify", description="Включить или выключить личные уведомления о ваших штрафах")
@app_commands.describe(enabled="Да — присылать уведомления в личные сообщения (отправим проверочное), нет — не присылать")
async def cmd_f_notify(i: discord.Interaction, enabled: bool):
    cfg = bot.store.cfg(i.guild_id)
    off = cfg["fines"]["dm_off"]
    if enabled and i.user.id in off:
        off.remove(i.user.id)
    if not enabled and i.user.id not in off:
        off.append(i.user.id)
    bot.store.save()
    note = "" if cfg["fines"]["notify_dm"] else "\n⚠️ Уведомления сейчас выключены на всём сервере (`/fines settings`)."
    if not enabled:
        return await say(i, "✅ Личные уведомления о штрафах выключены." + note, ephemeral=True)
    await i.response.defer(ephemeral=True)
    try:   # проверочное сообщение: сразу видно, доходят ли личные сообщения
        await i.user.send(embed=discord.Embed(
            title="✅ Уведомления о штрафах включены",
            description=f"Сюда будут приходить сообщения о ваших штрафах на сервере **{i.guild.name}**.",
            colour=discord.Colour.green()))
        result = "Проверочное сообщение отправлено вам в личные сообщения."
    except discord.Forbidden:
        result = ("⚠️ Но личные сообщения вам не доставляются. Откройте настройки конфиденциальности сервера и "
                  "включите «Личные сообщения» от участников сервера, иначе уведомления приходить не будут.")
    except discord.HTTPException:
        result = "⚠️ Не удалось отправить проверочное сообщение (ошибка Discord)."
    await follow(i, f"✅ Личные уведомления о штрафах включены. {result}{note}", ephemeral=True)


@fn.command(name="channel", description="Единый канал для заявок: оплаты и обжалования штрафов")
async def cmd_f_channel(i: discord.Interaction, channel: Optional[discord.TextChannel] = None):
    cfg = bot.store.cfg(i.guild_id)
    if (err := fines_settings_gate(i, cfg)):
        return await say(i, err, ephemeral=True)
    cfg["fines"]["channel"] = channel.id if channel else None
    bot.store.save()
    await audit(i.guild, cfg, i.user.id, "fines", f"Канал заявок по штрафам: {channel.mention if channel else 'не задан'}",
                is_creator(i.user) and not ann_decision(i.user, cfg, "fines_settings", False)[0])
    await say(i, 
        f"✅ Заявки по штрафам: {channel.mention}" if channel else "✅ Канал заявок снят: оплата и обжалование "
        "станут недоступны, пока его не задать.", ephemeral=True)


@fn.command(name="access", description="Доступ к штрафам: кто выписывает и кто рассматривает")
@app_commands.describe(action="Действие", target="Пользователь или роль", enabled="Да — выдать доступ, нет — забрать")
@app_commands.choices(action=[app_commands.Choice(name=l[:100], value=a) for a, l in FINE_ACTIONS.items()])
async def cmd_f_access(i: discord.Interaction, action: app_commands.Choice[str],
                       target: Union[discord.Member, discord.Role], enabled: bool = True):
    cfg = bot.store.cfg(i.guild_id)
    if (err := fines_settings_gate(i, cfg)):
        return await say(i, err, ephemeral=True)
    acc = cfg["fines"]["access"][action.value]
    lst = acc["roles"] if isinstance(target, discord.Role) else acc["users"]
    if enabled and target.id not in lst:
        lst.append(target.id)
    if not enabled and target.id in lst:
        lst.remove(target.id)
    bot.store.save()
    await audit(i.guild, cfg, i.user.id, "access",
                f"Штрафы · {action.name}: {target.mention} — {'доступ выдан' if enabled else 'доступ убран'}",
                is_creator(i.user) and not ann_decision(i.user, cfg, "fines_settings", False)[0])
    await say(i, 
        f"✅ **{action.name}**\n{target.mention}: {'доступ выдан' if enabled else 'доступ убран'}\n"
        f"Сейчас имеют доступ: {format_access(acc)}\n"
        + ("ℹ️ Уполномоченные из этого списка получают пинг в канале заявок." if action.value == "review" else ""),
        ephemeral=True, allowed_mentions=discord.AllowedMentions.none())


@fn.command(name="settings", description="Настройки штрафов: валюта, срок, уведомления, видимость причин")
@app_commands.describe(currency="Подпись после суммы, например $ («-» — убрать)",
                       public_reason="Показывать причину штрафа всем, кто смотрит профиль",
                       announce_hint="Показывать в объявлении команду для оплаты",
                       notify_dm="Присылать участникам личные уведомления о штрафах",
                       self_review="Запретить рассматривать штрафы, выписанные на самого себя",
                       due_days="Срок оплаты по умолчанию в днях после одобрения (0 — без срока)")
async def cmd_f_settings(i: discord.Interaction, currency: Optional[app_commands.Range[str, 1, 10]] = None,
                         public_reason: Optional[bool] = None, announce_hint: Optional[bool] = None,
                         notify_dm: Optional[bool] = None, self_review: Optional[bool] = None,
                         due_days: Optional[app_commands.Range[int, 0, 365]] = None):
    cfg = bot.store.cfg(i.guild_id)
    fi = cfg["fines"]
    if all(v is None for v in (currency, public_reason, announce_hint, notify_dm, self_review, due_days)):
        fch = f"<#{fi['channel']}>" if fi["channel"] else "не задан"
        yn = lambda v: "да" if v else "нет"
        sm = fines_summary(cfg)
        return await say(i, 
            f"**Канал заявок:** {fch}\n**Выписывают:** {format_access(fi['access']['issue'])}\n"
            f"**Рассматривают:** {format_access(fi['access']['review'])}\n**Валюта:** {fi['currency'] or '—'}\n"
            f"**Срок оплаты по умолчанию:** {str(fi['due_days']) + ' дн.' if fi['due_days'] else 'без срока'}\n"
            f"**Причина видна всем:** {yn(fi['public_reason'])}\n**Подсказка в объявлении:** {yn(fi['announce_hint'])}\n"
            f"**Личные уведомления:** {yn(fi['notify_dm'])} (отключили сами: {len(fi['dm_off'])})\n"
            f"**Запрет рассматривать свои штрафы:** {yn(fi['self_review'])}\n"
            f"**Сейчас:** открытых {sm['open']}, ждут решения {sm['review']}, просрочено {sm['overdue']}",
            ephemeral=True, allowed_mentions=discord.AllowedMentions.none())
    if (err := fines_settings_gate(i, cfg)):
        return await say(i, err, ephemeral=True)
    if currency is not None:
        fi["currency"] = "" if currency.strip() == "-" else currency.strip()
    for key, val in (("public_reason", public_reason), ("announce_hint", announce_hint), ("notify_dm", notify_dm),
                     ("self_review", self_review), ("due_days", due_days)):
        if val is not None:
            fi[key] = val
    bot.store.save()
    await audit(i.guild, cfg, i.user.id, "fines", "Изменены настройки штрафов (`/fines settings`)",
                is_creator(i.user) and not ann_decision(i.user, cfg, "fines_settings", False)[0])
    await say(i, "✅ Настройки штрафов сохранены. Проверить: `/fines settings` без параметров.",
                                  ephemeral=True)


# ───────────────────────────── очистка хранилища (/cleanup) ─────────────────────────────
# Всё, что бот хранит, лежит в одном файле data.json. Чистится только то, что можно безопасно удалить:
#   • журнал действий и привилегий (записи вмешательства создателя 👑 удаляет только создатель бота или его команда);
#   • завершённые штрафы (оплачены, отклонены, отменены) — открытые штрафы никогда не затрагиваются;
#   • (создатель) данные серверов, на которых бота уже нет;
#   • (создатель) кэши на хостинге: __pycache__, кэш pip, временный файл данных.
# Автоочистка приостанавливается, пока на сервере включена заморозка.
CLEAN_TARGETS = {"journal": "Журнал действий", "fines": "Завершённые штрафы"}
CLOSED_FINES = ("paid", "rejected", "cancelled")
FREQ_CHOICES = [(0, "Отключить"), (7, "Раз в неделю"), (14, "Раз в 2 недели"), (30, "Раз в месяц"),
                (60, "Раз в 2 месяца"), (90, "Раз в 3 месяца"), (180, "Раз в полгода")]


def json_size(obj) -> int:
    return len(json.dumps(obj, ensure_ascii=False).encode("utf-8"))


def fmt_size(n: int) -> str:
    if n < 1024:
        return f"{n} Б"
    if n < 1024 * 1024:
        return f"{n / 1024:.1f} КБ".replace(".", ",")
    return f"{n / 1024 / 1024:.1f} МБ".replace(".", ",")


def parse_date(text: str, tz: str, end: bool = False) -> int:
    """ДД.ММ.ГГГГ в часовом поясе сервера -> время. end=True — конец этого дня."""
    d = datetime.strptime(text.strip(), "%d.%m.%Y")
    d = d.replace(hour=23, minute=59, second=59) if end else d
    return int(d.replace(tzinfo=ZoneInfo(tz)).timestamp())


def make_predicate(cfg: dict, older_than: Optional[int], date_from: Optional[str], date_to: Optional[str],
                   everything: bool):
    """Условие отбора по времени и его описание. Нужно выбрать ровно один способ."""
    modes = (1 if older_than else 0) + (1 if (date_from or date_to) else 0) + (1 if everything else 0)
    if modes != 1:
        raise ValueError("Выберите ровно один способ: `older_than_days`, период (`date_from` и/или `date_to`) "
                         "или `everything`.")
    if everything:
        return (lambda ts: True), "всё за всё время"
    if older_than:
        cutoff = int(time.time()) - older_than * 86400
        return (lambda ts: ts < cutoff), f"старше {older_than} дн."
    try:
        lo = parse_date(date_from, cfg["tz"]) if date_from else 0
        hi = parse_date(date_to, cfg["tz"], end=True) if date_to else 10 ** 12
    except ValueError:
        raise ValueError("Дата должна быть в формате ДД.ММ.ГГГГ, например 31.12.2026.")
    if lo > hi:
        raise ValueError("Начало периода позже его конца.")
    text = "за период " + (f"с {date_from.strip()} " if date_from else "") + (f"по {date_to.strip()}" if date_to else "")
    return (lambda ts: lo <= ts <= hi), text.strip()


def plan_cleanup(cfg: dict, target: str, pred, kind: Optional[str] = None, include_protected: bool = False):
    """Что будет удалено: (список записей, сколько защищённых записей пропущено)."""
    if target == "journal":
        sel, protected = [], 0
        for x in cfg["journal"]:
            if (kind and x["kind"] != kind) or not pred(x["ts"]):
                continue
            if x.get("override") and not include_protected:
                protected += 1
                continue
            sel.append(x)
        return sel, protected
    return [f for f in cfg["fines"]["items"].values() if f["status"] in CLOSED_FINES and pred(f["updated"])], 0


def apply_cleanup(cfg: dict, target: str, items: list) -> int:
    if target == "journal":
        ids = {id(x) for x in items}
        cfg["journal"] = [x for x in cfg["journal"] if id(x) not in ids]
    else:
        for f in items:
            cfg["fines"]["items"].pop(str(f["id"]), None)
    bot.store.save()
    return len(items)


def host_targets(base: Optional[Path] = None) -> list:
    """Что можно безопасно удалить на хостинге: (название, путь). Только эти конкретные пути, ничего больше."""
    base = base or Path(__file__).resolve().parent
    out = [("Кэш Python (__pycache__)", p) for p in [base / "__pycache__", *sorted(base.glob("*/__pycache__"))]
           if p.is_dir()]
    tmp = DATA_FILE.with_suffix(".tmp")
    if tmp.is_file():
        out.append(("Временный файл данных", tmp))
    pip = Path(os.environ.get("PIP_CACHE_DIR") or (Path.home() / ".cache" / "pip"))
    if pip.is_dir() and pip.name == "pip":
        out.append(("Кэш pip", pip))
    return out


def path_size(p: Path) -> int:
    if p.is_file():
        return p.stat().st_size
    return sum(f.stat().st_size for f in p.rglob("*") if f.is_file())


def remove_path(p: Path):
    if p.is_dir():
        shutil.rmtree(p, ignore_errors=True)
    else:
        p.unlink(missing_ok=True)


def orphan_servers() -> list:
    """Серверы, данные которых лежат в файле, но бота на них уже нет (только когда бот полностью запущен)."""
    return [gid for gid in bot.store.data if not bot.get_guild(int(gid))] if bot.is_ready() else []


cl = app_commands.Group(name="cleanup", description="Очистка хранилища: журнал, штрафы, кэши хостинга", guild_only=True)


def cleanup_gate(i: discord.Interaction, cfg: dict) -> Optional[str]:
    ok, text = ann_decision(i.user, cfg, "cleanup")   # как остальные настройки: управляющие, при заморозке — «контролёры»
    return None if ok else text


def only_creator(i: discord.Interaction) -> Optional[str]:
    if is_creator(i.user):
        return None
    return "🚫 Эта очистка доступна только создателю бота" + (" и его команде." if team_mode_on() and bot.team_ids else ".")


CLEAN_TARGET_CHOICES = [app_commands.Choice(name=n, value=k) for k, n in CLEAN_TARGETS.items()]


@cl.command(name="status", description="Сколько места занимают данные и как настроена автоочистка")
async def cmd_cl_status(i: discord.Interaction):
    cfg = bot.store.cfg(i.guild_id)
    if not (is_manager(i.user) or is_freeze_controller(i.user, cfg) or is_creator(i.user)):
        return await say(i, "🚫 Нужны права «Управление сервером» или доступ «контролёра».", ephemeral=True)
    jr = cfg["journal"]
    closed = [f for f in cfg["fines"]["items"].values() if f["status"] in CLOSED_FINES]
    protected = sum(1 for x in jr if x.get("override"))
    parts = {"Журнал": json_size(jr), "Штрафы": json_size(cfg["fines"]), "Списки составов": json_size(cfg["rosters"])}
    parts["Остальное"] = max(0, json_size({k: v for k, v in cfg.items() if k not in ("journal", "fines", "rosters")}))
    e = discord.Embed(title="🧹 Хранилище сервера", colour=discord.Colour.blurple())
    e.add_field(name="Размер данных сервера", value=f"**{fmt_size(sum(parts.values()))}**\n"
                + "\n".join(f"{k}: {fmt_size(v)}" for k, v in parts.items()), inline=False)
    oldest = f"<t:{min(x['ts'] for x in jr)}:d>" if jr else "—"
    e.add_field(name="Журнал", value=f"Записей: {len(jr)} (🔒 защищённых: {protected})\nСамая старая: {oldest}")
    e.add_field(name="Штрафы", value=f"Всего: {len(cfg['fines']['items'])}\nЗавершённых (можно удалить): {len(closed)}")
    for t, name in CLEAN_TARGETS.items():
        a = cfg["cleanup"][t]
        on = a["every_days"] and a.get("next")
        e.add_field(name=f"Автоочистка · {name}",
                    value=(f"каждые **{a['every_days']}** дн., хранить **{a['keep_days']}** дн.\nСледующая: <t:{a['next']}:R>"
                           if on else "выключена")
                    + (f"\nПоследняя: <t:{a['last']}:R>, удалено {a['last_removed']}" if a.get("last") else ""),
                    inline=False)
    if frozen(cfg):
        e.add_field(name="🔒 Заморозка", value="Автоочистка приостановлена, пока заморозка включена.", inline=False)
    if is_creator(i.user):
        fsize = DATA_FILE.stat().st_size if DATA_FILE.exists() else 0
        host = host_targets()
        orphans = orphan_servers()
        e.add_field(name="👑 Хостинг (видно создателю бота)",
                    value=(f"Файл данных: **{fmt_size(fsize)}** · серверов в файле: {len(bot.store.data)}\n"
                           f"Данные серверов, где бота нет: {len(orphans)} ({fmt_size(sum(json_size(bot.store.data[g]) for g in orphans))})\n"
                           + ("\n".join(f"{n}: {fmt_size(path_size(p))}" for n, p in host) or "Кэшей для очистки нет")),
                    inline=False)
    e.add_field(name="🧹 Действия", value="Очистить: `/cleanup now` · автоочистка: `/cleanup auto`", inline=False)
    await say(i, embed=e, ephemeral=True)


@cl.command(name="now", description="Очистить сразу: журнал или завершённые штрафы за период или за всё время")
@app_commands.describe(target="Что очистить", older_than_days="Удалить записи старше N дней",
                       date_from="Период: с даты ДД.ММ.ГГГГ", date_to="Период: по дату ДД.ММ.ГГГГ включительно",
                       everything="Удалить всё за всё время", kind="Только для журнала: тип записей")
@app_commands.choices(target=CLEAN_TARGET_CHOICES,
                      kind=[app_commands.Choice(name=n, value=k) for k, n in KIND_NAMES.items()])
async def cmd_cl_now(i: discord.Interaction, target: app_commands.Choice[str],
                     older_than_days: Optional[app_commands.Range[int, 1, 3650]] = None,
                     date_from: Optional[str] = None, date_to: Optional[str] = None, everything: bool = False,
                     kind: Optional[app_commands.Choice[str]] = None):
    cfg = bot.store.cfg(i.guild_id)
    if (err := cleanup_gate(i, cfg)):
        return await say(i, err, ephemeral=True)
    try:
        pred, desc = make_predicate(cfg, older_than_days, date_from, date_to, everything)
    except ValueError as e:
        return await say(i, f"❌ {e}", ephemeral=True)
    tgt, kv = target.value, (kind.value if kind and target.value == "journal" else None)
    include_protected = is_creator(i.user)
    items, protected = plan_cleanup(cfg, tgt, pred, kv, include_protected)
    if not items:
        return await say(i, 
            f"ℹ️ {CLEAN_TARGETS[tgt]} ({desc}): нечего удалять."
            + (f" Защищённых записей вмешательства создателя 👑 пропущено: {protected}." if protected else ""),
            ephemeral=True)
    lines = [f"Удалить записей: **{len(items)}** · **{CLEAN_TARGETS[tgt]}**, {desc}"
             + (f", тип «{KIND_NAMES[kv]}»" if kv else "") + "?"]
    if tgt == "journal":
        prot_in = sum(1 for x in items if x.get("override"))
        lines.append("🔒 Записи вмешательства создателя 👑: " + (f"будут удалены ({prot_in})." if prot_in else
                     f"сохранятся ({protected})." if protected else "не затрагиваются."))
        lines.append("Сама очистка будет записана в журнал.")
    else:
        lines.append("Открытые штрафы (на рассмотрении, выписанные, на проверке, обжалуемые) не затрагиваются. "
                     "Номера удалённых штрафов повторно не используются.")
    lines.append("Это нельзя отменить.")

    async def do() -> str:
        cfg2 = bot.store.cfg(i.guild_id)
        items2, prot2 = plan_cleanup(cfg2, tgt, pred, kv, include_protected)   # состав мог измениться, пока ждали
        n = apply_cleanup(cfg2, tgt, items2)
        await audit(i.guild, cfg2, i.user.id, "cleanup",
                    f"Очистка «{CLEAN_TARGETS[tgt]}» ({desc}): удалено {n}"
                    + (f", сохранено защищённых 👑: {prot2}" if prot2 else ""),
                    is_creator(i.user) and not ann_decision(i.user, cfg2, "cleanup", False)[0])
        return f"✅ Удалено записей: **{n}**. {CLEAN_TARGETS[tgt]}: {desc}."

    def recheck(inter: discord.Interaction) -> Optional[str]:
        ok, text = ann_decision(inter.user, bot.store.cfg(inter.guild_id), "cleanup")   # права могли пропасть за время ожидания
        return None if ok else text
    await say(i, "\n".join(lines), view=ConfirmView(i.user.id, do, recheck=recheck), ephemeral=True)


@cl.command(name="auto", description="Автоочистка по расписанию: как часто и сколько дней хранить")
@app_commands.describe(target="Что чистить автоматически", frequency="Как часто чистить",
                       keep_days="Сколько дней хранить записи (старше удаляются; 0 — удалять всё). По умолчанию — как период")
@app_commands.choices(target=CLEAN_TARGET_CHOICES, frequency=[app_commands.Choice(name=n, value=d) for d, n in FREQ_CHOICES])
async def cmd_cl_auto(i: discord.Interaction, target: app_commands.Choice[str], frequency: app_commands.Choice[int],
                      keep_days: Optional[app_commands.Range[int, 0, 3650]] = None):
    cfg = bot.store.cfg(i.guild_id)
    if (err := cleanup_gate(i, cfg)):
        return await say(i, err, ephemeral=True)
    a = cfg["cleanup"][target.value]
    a["every_days"] = frequency.value
    if frequency.value:
        a["keep_days"] = keep_days if keep_days is not None else frequency.value
        a["next"] = int(time.time()) + frequency.value * 86400
    else:
        a["next"] = None
    bot.store.save()
    text = (f"Автоочистка «{CLEAN_TARGETS[target.value]}»: каждые {frequency.value} дн., хранить {a['keep_days']} дн."
            if frequency.value else f"Автоочистка «{CLEAN_TARGETS[target.value]}» отключена")
    await audit(i.guild, cfg, i.user.id, "cleanup", text,
                is_creator(i.user) and not ann_decision(i.user, cfg, "cleanup", False)[0])
    await say(i, 
        f"✅ {text}." + (f"\nПервая очистка: <t:{a['next']}:f>." if a["next"] else "")
        + ("\nℹ️ Записи вмешательства создателя 👑 автоочисткой не удаляются." if target.value == "journal" else "")
        + "\nПока включена заморозка, автоочистка приостанавливается.", ephemeral=True)


@cl.command(name="servers", description="Удалить данные серверов, на которых бота уже нет (создатель бота)")
async def cmd_cl_servers(i: discord.Interaction):
    if (err := only_creator(i)):
        return await say(i, err, ephemeral=True)
    if not bot.is_ready():
        return await say(i, "ℹ️ Бот ещё запускается, повторите чуть позже.", ephemeral=True)
    orphans = orphan_servers()
    if not orphans:
        return await say(i, "ℹ️ Данных отсутствующих серверов нет.", ephemeral=True)
    size = sum(json_size(bot.store.data[g]) for g in orphans)

    async def do() -> str:
        gone = [g for g in orphan_servers() if g in orphans]
        for g in gone:
            bot.store.data.pop(g, None)
        bot.store.save()
        return f"✅ Удалены данные серверов: {len(gone)}. Освобождено около {fmt_size(size)}."
    await say(i, 
        f"Удалить данные **{len(orphans)}** серверов, на которых бота нет (около {fmt_size(size)})? "
        "Настройки, штрафы и журналы этих серверов исчезнут. Если бота потом вернут на сервер, всё придётся "
        "настраивать заново.\n`" + "`, `".join(orphans[:10]) + ("`…" if len(orphans) > 10 else "`"),
        view=ConfirmView(i.user.id, do, recheck=lambda inter: only_creator(inter)), ephemeral=True)


@cl.command(name="files", description="Удалить кэши на хостинге: __pycache__, кэш pip, временный файл (создатель бота)")
async def cmd_cl_files(i: discord.Interaction):
    if (err := only_creator(i)):
        return await say(i, err, ephemeral=True)
    targets = host_targets()
    if not targets:
        return await say(i, "ℹ️ Кэшей для очистки не найдено.", ephemeral=True)
    sizes = [(n, p, path_size(p)) for n, p in targets]

    async def do() -> str:
        freed = 0
        for n, p, sz in sizes:
            if p.exists():
                remove_path(p)
                freed += sz
        await audit(i.guild, bot.store.cfg(i.guild_id), i.user.id, "cleanup",
                    f"Очищены кэши на хостинге, освобождено около {fmt_size(freed)}", True)
        return f"✅ Освобождено около **{fmt_size(freed)}**. Файл данных и код не затронуты."
    await say(i, 
        "Будут удалены только эти кэши (бот, настройки и `data.json` не затрагиваются):\n"
        + "\n".join(f"• {n}: {fmt_size(sz)}" for n, p, sz in sizes)
        + f"\nИтого: {fmt_size(sum(sz for _, _, sz in sizes))}. Кэши создаются заново при необходимости.",
        view=ConfirmView(i.user.id, do, recheck=lambda inter: only_creator(inter)), ephemeral=True)


@tasks.loop(minutes=30)
async def cleanup_loop():
    """Автоочистка по расписанию. Не трогает серверы с включённой заморозкой и записи вмешательства создателя."""
    now = int(time.time())
    for gid in list(bot.store.data):
        guild = bot.get_guild(int(gid))
        if not guild:
            continue
        try:
            cfg = bot.store.cfg(int(gid))
            if frozen(cfg):
                continue
            for tgt, name in CLEAN_TARGETS.items():
                a = cfg["cleanup"][tgt]
                if not (a["every_days"] and a.get("next") and now >= a["next"]):
                    continue
                cutoff = now - a["keep_days"] * 86400
                items, prot = plan_cleanup(cfg, tgt, (lambda ts, c=cutoff: ts <= c), None, False)
                n = apply_cleanup(cfg, tgt, items)
                a["last"], a["last_removed"], a["next"] = now, n, now + a["every_days"] * 86400
                bot.store.save()
                await audit(guild, cfg, 0, "cleanup",
                            f"Автоочистка «{name}»: удалено {n}, хранится {a['keep_days']} дн."
                            + (f", сохранено защищённых 👑: {prot}" if prot else ""))
        except Exception:
            log.exception("Ошибка автоочистки (guild %s)", gid)


@cleanup_loop.before_loop
async def _cleanup_wait():
    await bot.wait_until_ready()


# ───────────────────────────── семейные отношения (/family) ─────────────────────────────
# Шуточные связи между участниками: брак, усыновление, лучшие друзья, семейное древо, шипперство и совместимость.
# Брак, усыновление и дружба требуют согласия второй стороны (кнопки под сообщением). Это игра: на права, заморозку
# и штрафы она не влияет, а управляющие могут выключить категорию или ограничить её одним каналом.
FAMILY_KINDS = {
    "marry": ("💍", "Предложение руки и сердца", discord.Colour.from_rgb(235, 140, 200)),
    "adopt": ("👨‍👧", "Усыновление", discord.Colour.from_rgb(120, 190, 235)),
    "bestie": ("🤝", "Лучшие друзья?", discord.Colour.from_rgb(250, 200, 80)),
}
PROPOSAL_TTL = 24 * 3600
MAX_PENDING_OUT = 3
MAX_PARENTS = 2
RINGS = {   # ключ: (значок, название, шуточная подпись, цвет)
    "gold": ("✨", "Золотое", "Классика, которая не выходит из моды.", discord.Colour.from_rgb(240, 190, 60)),
    "silver": ("🌙", "Серебряное", "Скромно, со вкусом и без лишней показухи.", discord.Colour.from_rgb(190, 195, 210)),
    "platinum": ("👑", "Платиновое", "Для тех, кто не привык экономить на любви.", discord.Colour.from_rgb(150, 190, 225)),
    "diamond": ("💎", "Бриллиантовое", "Сияет так, что видно из соседнего канала.", discord.Colour.from_rgb(120, 220, 255)),
    "wooden": ("🪵", "Деревянное", "Экологично, оригинально и даже без занозы.", discord.Colour.from_rgb(150, 105, 60)),
    "paperclip": ("📎", "Из скрепки", "Главное не материал, а то, что внутри. Скрепка тоже внутри.", discord.Colour.from_rgb(170, 170, 170)),
}
GIFTS = {   # ключ: (значок, название, подпись)
    "rose": ("🌹", "Роза", "Классика, которая никогда не подводит."),
    "bouquet": ("💐", "Букет", "Целое поле цветов в одном флаконе."),
    "chocolate": ("🍫", "Шоколадка", "Работает на любые настроения."),
    "teddy": ("🧸", "Плюшевый мишка", "Обнимает лучше, чем некоторые люди."),
    "cake": ("🎂", "Торт", "Свечи задувать лично, желание загадывать вслух."),
    "coffee": ("☕", "Кофе", "Утро без него добрым не бывает."),
    "pizza": ("🍕", "Пицца", "Универсальный язык любви."),
    "letter": ("💌", "Любовное письмо", "Читать в тишине и с выражением."),
    "trophy": ("🏆", "Кубок «Лучший в семье»", "Награда обязывает быть лучшим и дальше."),
    "gem": ("💎", "Бриллиант", "Редкий подарок. Берегите, он виртуальный, но искренний."),
    "receipt": ("🧾", "Оплаченный за вас штраф", "Шуточный подарок мечты. Реально ничего не оплачивает, увы."),
    "rocket": ("🚀", "Ракета до луны", "Хватит на двоих, обратный билет не включён."),
}
NAME_STOP = {"siberyak", "сибиряк", "lead", "own", "dep", "vzp", "grm", "recrut"}


def fam(cfg: dict) -> dict:
    return cfg["family"]


def spouse_of(cfg: dict, uid: int) -> Optional[int]:
    rec = fam(cfg)["spouse"].get(str(uid))
    return rec["with"] if rec else None


def bestie_of(cfg: dict, uid: int) -> Optional[int]:
    rec = fam(cfg)["bestie"].get(str(uid))
    return rec["with"] if rec else None


def parents_of(cfg: dict, uid: int) -> list:
    return list(fam(cfg)["parents"].get(str(uid), []))


def children_of(cfg: dict, uid: int) -> list:
    return sorted(int(c) for c, ps in fam(cfg)["parents"].items() if uid in ps)


def ancestors_of(cfg: dict, uid: int) -> set:
    seen, todo = set(), parents_of(cfg, uid)
    while todo:
        u = todo.pop()
        if u not in seen:
            seen.add(u)
            todo += parents_of(cfg, u)
    return seen


def siblings_of(cfg: dict, uid: int) -> set:
    return {c for p in parents_of(cfg, uid) for c in children_of(cfg, p)} - {uid}


def short_name(m) -> str:
    """Короткое имя без должностей и фамилии семьи: «HR | Иван Петров | 9» -> «Иван»."""
    tokens = re.findall(r"[A-Za-zА-Яа-яЁё]{3,}", getattr(m, "display_name", "") or "")
    for t in tokens:
        if t.lower() not in NAME_STOP:
            return t
    return tokens[0] if tokens else "Игрок"


# ── правила связей (проверяются при отправке предложения и ещё раз при согласии)
def check_marry(cfg: dict, a: int, b: int) -> Optional[str]:
    if a == b:
        return "Выйти замуж за самого себя нельзя, хотя мы ценим уверенность."
    for u in (a, b):
        if spouse_of(cfg, u):
            return f"<@{u}> уже в браке."
    if b in parents_of(cfg, a) or a in parents_of(cfg, b) or b in siblings_of(cfg, a):
        return "Это слишком по-семейному: близким родственникам нельзя пожениться."
    return None


def check_adopt(cfg: dict, parent: int, child: int) -> Optional[str]:
    if parent == child:
        return "Усыновить самого себя не получится."
    if spouse_of(cfg, parent) == child:
        return "Супруга нельзя усыновить."
    if parent in parents_of(cfg, child):
        return f"<@{child}> уже ваш приёмный ребёнок."
    if child in ancestors_of(cfg, parent):
        return "Нельзя усыновить собственного предка: семейное древо не должно замыкаться в кольцо."
    if len(parents_of(cfg, child)) >= MAX_PARENTS:
        return f"У <@{child}> уже двое родителей, больше не положено."
    return None


def check_bestie(cfg: dict, a: int, b: int) -> Optional[str]:
    if a == b:
        return "Дружить с самим собой можно, но лучшим другом назначить не получится."
    for u in (a, b):
        if bestie_of(cfg, u):
            return f"У <@{u}> уже есть лучший друг. Сначала нужно расстаться: `/family unbestie`."
    return None


def check_kind(cfg: dict, kind: str, a: int, b: int) -> Optional[str]:
    return {"marry": check_marry, "adopt": check_adopt, "bestie": check_bestie}[kind](cfg, a, b)


def link_apply(cfg: dict, kind: str, a: int, b: int, ring: Optional[str] = None):
    now = int(time.time())
    f = fam(cfg)
    if kind == "marry":
        rec = {"since": now, "ring": ring if ring in RINGS else "gold", "engraving": ""}
        f["spouse"][str(a)] = {"with": b, **rec}
        f["spouse"][str(b)] = {"with": a, **rec}
    elif kind == "bestie":
        f["bestie"][str(a)] = {"with": b, "since": now}
        f["bestie"][str(b)] = {"with": a, "since": now}
    else:
        f["parents"].setdefault(str(b), []).append(a)
    bot.store.save()


def ring_of(cfg: dict, uid: int):
    """(ключ, значок, название, гравировка) кольца супругов или None, если участник не в браке."""
    rec = fam(cfg)["spouse"].get(str(uid))
    if not rec:
        return None
    key = rec.get("ring") if rec.get("ring") in RINGS else "gold"
    return key, RINGS[key][0], RINGS[key][1], rec.get("engraving", "")


def ring_line(cfg: dict, uid: int) -> str:
    r = ring_of(cfg, uid)
    if not r:
        return ""
    return f"{r[1]} {r[2]} кольцо" + (f" с гравировкой «{r[3]}»" if r[3] else "")


def link_remove(cfg: dict, kind: str, uid: int) -> Optional[int]:
    """Разрывает брак или дружбу участника, возвращает второго."""
    f = fam(cfg)
    rec = f[kind].pop(str(uid), None)
    if not rec:
        return None
    f[kind].pop(str(rec["with"]), None)
    bot.store.save()
    return rec["with"]


def reset_user(cfg: dict, uid: int):
    """Стирает все связи участника (для управляющих)."""
    link_remove(cfg, "spouse", uid)
    link_remove(cfg, "bestie", uid)
    f = fam(cfg)
    f["gifts"].pop(str(uid), None)
    f["gift_day"].pop(str(uid), None)
    f["parents"].pop(str(uid), None)
    for c in list(f["parents"]):
        f["parents"][c] = [p for p in f["parents"][c] if p != uid]
        if not f["parents"][c]:
            f["parents"].pop(c)
    for pid in [k for k, p in f["proposals"].items() if uid in (p["from"], p["to"])]:
        f["proposals"].pop(pid)
    bot.store.save()


def family_gate(i: discord.Interaction, cfg: dict) -> Optional[str]:
    f = fam(cfg)
    if not f["enabled"]:
        return "ℹ️ Семейные команды выключены на этом сервере."
    if f["channel"] and i.channel_id != f["channel"] and not (is_manager(i.user) or privileged(i.user, cfg)):
        return f"ℹ️ Семейные команды работают в канале <#{f['channel']}>."
    return None


NOMENTION = discord.AllowedMentions.none()


# ── предложения с кнопками «Согласиться / Отказаться / Отозвать»
def proposal_text(p: dict) -> str:
    a, b = f"<@{p['from']}>", f"<@{p['to']}>"
    return {"marry": f"{a} предлагает {b} заключить виртуальный брак. 💞",
            "adopt": f"{a} хочет усыновить {b}. 🍼",
            "bestie": f"{a} предлагает {b} стать лучшими друзьями. 🤝"}[p["kind"]]


def proposal_embed(p: dict, result: Optional[str] = None, colour: Optional[discord.Colour] = None) -> discord.Embed:
    emoji, title, col = FAMILY_KINDS[p["kind"]]
    ring = RINGS[p["ring"]] if p.get("ring") in RINGS else None
    e = discord.Embed(title=f"{emoji} {title}", colour=colour or (ring[3] if ring and not result else col))
    ring_txt = f"\nКольцо: **{ring[0]} {ring[1]}**. {ring[2]}" if ring else ""
    if result:
        e.description = f"{proposal_text(p)}{ring_txt}\n\n**{result}**"
    else:
        e.description = (f"{proposal_text(p)}{ring_txt}\n\nОтветить может только <@{p['to']}>. "
                         f"Предложение действует до <t:{p['expires']}:t> (<t:{p['expires']}:R>).")
    return e


def proposal_view(pid: int) -> discord.ui.View:
    v = discord.ui.View(timeout=None)
    v.add_item(FamButton("yes", pid, "Согласиться", discord.ButtonStyle.success, "💚"))
    v.add_item(FamButton("no", pid, "Отказаться", discord.ButtonStyle.danger, "💔"))
    v.add_item(FamButton("cancel", pid, "Отозвать", discord.ButtonStyle.secondary, "↩️"))
    return v


class FamButton(discord.ui.DynamicItem[discord.ui.Button], template=r"fam:(?P<act>[a-z]+):(?P<id>\d+)"):
    def __init__(self, act: str, pid: int, label: str = "Ответить",
                 style: discord.ButtonStyle = discord.ButtonStyle.secondary, emoji=None):
        super().__init__(discord.ui.Button(label=label, style=style, emoji=emoji, custom_id=f"fam:{act}:{pid}"))
        self.act, self.pid = act, pid

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match, /):
        return cls(match["act"], int(match["id"]), item.label or "Ответить", item.style, item.emoji)

    async def callback(self, interaction: discord.Interaction):
        await handle_family_button(interaction, self.act, self.pid)


async def handle_family_button(i: discord.Interaction, act: str, pid: int):
    cfg = bot.store.cfg(i.guild_id)
    f = fam(cfg)
    p = f["proposals"].get(str(pid))
    if p is None:
        return await say(i, "ℹ️ Это предложение уже неактуально.", ephemeral=True)
    if time.time() > p["expires"]:
        f["proposals"].pop(str(pid), None)
        bot.store.save()
        return await redraw(i, embed=proposal_embed(p, "⌛ Время ответа вышло.", discord.Colour.dark_grey()),
                                             view=None)
    if act == "cancel":
        if i.user.id != p["from"]:
            return await say(i, "🚫 Отозвать предложение может только тот, кто его сделал.", ephemeral=True)
        f["proposals"].pop(str(pid), None)
        bot.store.save()
        return await redraw(i, embed=proposal_embed(p, "↩️ Предложение отозвано.", discord.Colour.dark_grey()),
                                             view=None, allowed_mentions=NOMENTION)
    if i.user.id != p["to"]:
        return await say(i, f"🚫 Ответить на это предложение может только <@{p['to']}>.", ephemeral=True,
                                             allowed_mentions=NOMENTION)
    f["proposals"].pop(str(pid), None)
    bot.store.save()
    if act == "no":
        return await redraw(i, 
            embed=proposal_embed(p, "💔 Предложение отклонено. Бывает, держитесь!", discord.Colour.dark_grey()),
            view=None, allowed_mentions=NOMENTION)
    err = check_kind(cfg, p["kind"], p["from"], p["to"])   # за время ожидания всё могло измениться
    if err:
        return await redraw(i, embed=proposal_embed(p, f"⚠️ Уже не получится: {err}", discord.Colour.dark_grey()),
                                             view=None, allowed_mentions=NOMENTION)
    link_apply(cfg, p["kind"], p["from"], p["to"], p.get("ring"))
    wed = RINGS.get(p.get("ring") or "gold", RINGS["gold"])
    done = {"marry": (f"💒 Свадьба состоялась! Обменялись кольцами: {wed[0]} {wed[1]}. Горько! 🎉", wed[3]),
            "adopt": ("🍼 В семье пополнение! Поздравляем! 🎉", discord.Colour.from_rgb(120, 190, 235)),
            "bestie": ("🤝 Теперь вы лучшие друзья! 🎉", discord.Colour.from_rgb(250, 200, 80))}[p["kind"]]
    await redraw(i, embed=proposal_embed(p, done[0], done[1]), view=None, allowed_mentions=NOMENTION)


async def send_proposal(i: discord.Interaction, kind: str, target: discord.Member, ring: Optional[str] = None):
    cfg = bot.store.cfg(i.guild_id)
    if (err := family_gate(i, cfg)):
        return await say(i, err, ephemeral=True)
    if target.bot:
        return await say(i, "🤖 У ботов нет чувств (проверено), поэтому им предлагать нельзя.", ephemeral=True)
    if (err := check_kind(cfg, kind, i.user.id, target.id)):
        return await say(i, f"⚠️ {err}", ephemeral=True, allowed_mentions=NOMENTION)
    f = fam(cfg)
    now = int(time.time())
    for k in [k for k, p in f["proposals"].items() if p["expires"] < now]:   # заодно убираем протухшие
        f["proposals"].pop(k)
    mine = [p for p in f["proposals"].values() if p["from"] == i.user.id]
    if len(mine) >= MAX_PENDING_OUT:
        return await say(i, f"ℹ️ У вас уже {len(mine)} предложения без ответа. Дождитесь ответа или отзовите их.",
                                             ephemeral=True)
    if any(p["from"] == i.user.id and p["to"] == target.id and p["kind"] == kind for p in f["proposals"].values()):
        return await say(i, "ℹ️ Вы уже сделали это предложение, ждём ответа.", ephemeral=True)
    pid = f["next_pid"]
    f["next_pid"] += 1
    p = {"id": pid, "kind": kind, "from": i.user.id, "to": target.id, "created": now, "expires": now + PROPOSAL_TTL,
         "channel": i.channel_id, "message": None}
    if kind == "marry":
        p["ring"] = ring if ring in RINGS else "gold"
    f["proposals"][str(pid)] = p
    bot.store.save()
    await say(i, content=f"<@{target.id}>", embed=proposal_embed(p), view=proposal_view(pid),
                                  allowed_mentions=discord.AllowedMentions(users=[target]))
    try:
        p["message"] = (await i.original_response()).id
        bot.store.save()
    except discord.HTTPException:
        pass


@tasks.loop(minutes=30)
async def family_watch():
    """Убирает предложения, на которые не ответили за сутки, и помечает их сообщения."""
    now = int(time.time())
    for gid in list(bot.store.data):
        guild = bot.get_guild(int(gid))
        if not guild:
            continue
        try:
            cfg = bot.store.cfg(int(gid))
            f = fam(cfg)
            for k in [k for k, p in f["proposals"].items() if p["expires"] < now]:
                p = f["proposals"].pop(k)
                ch = guild.get_channel(p.get("channel") or 0)
                if ch is not None and p.get("message"):
                    try:
                        await ch.get_partial_message(p["message"]).edit(
                            embed=proposal_embed(p, "⌛ Время ответа вышло.", discord.Colour.dark_grey()), view=None)
                    except discord.HTTPException:
                        pass
                bot.store.save()
        except Exception:
            log.exception("Ошибка проверки семейных предложений (guild %s)", gid)


@family_watch.before_loop
async def _family_wait():
    await bot.wait_until_ready()


# ── совместимость и шипперство
COMPAT_COMMENTS = [
    (19, ["Вы как налоги и хорошее настроение: вместе почти не встречаетесь.",
          "Даже навигатор отказывается строить маршрут к вашему взаимопониманию.",
          "Скажем так: общаться лучше через посредника и на безопасном расстоянии.",
          "Вселенная смотрит на вас и тихо вздыхает."]),
    (39, ["Шансы есть, но их придётся искать с фонариком.",
          "Иногда вы смотрите в одну сторону. Правда, не одновременно.",
          "Не враги и не друзья: идеальный нейтралитет Швейцарии.",
          "С работой над собой и терпением всё может получиться."]),
    (59, ["Золотая середина: не ссоритесь, но и не горите.",
          "Стабильное «нормально». Для начала совсем неплохо!",
          "Вместе вам комфортно, а это уже половина успеха.",
          "Пока без фейерверков, но искра ещё может появиться."]),
    (79, ["Вместе у вас получается заметно лучше, чем по отдельности.",
          "Тут уже пахнет общими планами и общими шутками.",
          "Вас всё чаще видят рядом. Окружающие уже строят догадки.",
          "Неплохая командная работа. Пора придумать общее прозвище."]),
    (94, ["Вас подозрительно часто замечают вместе. Совпадение? Не думаем.",
          "Между вами явно что-то есть, и это не только общий чат.",
          "Даже налоги вы, кажется, платите синхронно.",
          "Искрит так, что соседние каналы просят убавить."]),
    (100, ["Союз, который не придумаешь даже в сценарии. Свадьбу назначать?",
           "Идеальная пара: вы заканчиваете друг за друга даже предложения о штрафах.",
           "Звёзды сошлись, сервера не лагают. Это судьба!",
           "Бот проверил дважды. Вы созданы друг для друга."]),
]


def compat_scores(cfg: dict, a: int, b: int) -> dict:
    """Стабильный в течение суток «прогноз»: для пары в один день всегда один и тот же результат."""
    day = datetime.now(ZoneInfo(cfg["tz"])).strftime("%Y-%m-%d")
    lo, hi = sorted((a, b))
    h = hashlib.sha256(f"{lo}:{hi}:{day}".encode()).digest()
    clamp = lambda v: max(0, min(100, v))
    pct = 100 if a == b else int.from_bytes(h[:4], "big") % 101
    return {"pct": pct, "romance": clamp(pct + h[4] % 31 - 15), "friend": clamp(pct + h[5] % 31 - 15),
            "chaos": h[6] % 101, "pick": h[7]}


def compat_comment(pct: int, pick: int) -> str:
    for limit, pool in COMPAT_COMMENTS:
        if pct <= limit:
            return pool[pick % len(pool)]
    return COMPAT_COMMENTS[-1][1][0]


def bar(pct: int, size: int = 20) -> str:
    filled = round(pct / 100 * size)
    return "▰" * filled + "▱" * (size - filled)


def pct_colour(pct: int) -> discord.Colour:
    t = pct / 100   # от холодного синего к тёплому розовому
    return discord.Colour.from_rgb(int(80 + (235 - 80) * t), int(120 + (140 - 120) * t), int(255 + (200 - 255) * t))


def relation_note(cfg: dict, a: int, b: int) -> str:
    if spouse_of(cfg, a) == b:
        return "💍 Вы уже в браке, так что проверка чисто формальная."
    if bestie_of(cfg, a) == b:
        return "🤝 Лучшие друзья по документам."
    if b in parents_of(cfg, a) or a in parents_of(cfg, b):
        return "👨‍👧 Вы родственники, поэтому считаем это «семейной» совместимостью."
    if b in siblings_of(cfg, a):
        return "👫 Вы братья и сёстры: делить комнату привыкли."
    return ""


def ship_name(n1: str, n2: str) -> str:
    n1, n2 = n1.strip() or "Игрок", n2.strip() or "Игрок"
    return (n1[:max(2, (len(n1) + 1) // 2)] + n2[len(n2) // 2:]).capitalize()


def compat_embed(guild: discord.Guild, cfg: dict, m1, m2, ship: bool = False) -> discord.Embed:
    a, b = m1.id, m2.id
    sc = compat_scores(cfg, a, b)
    n1, n2 = short_name(m1), short_name(m2)
    e = discord.Embed(colour=pct_colour(sc["pct"]))
    e.set_author(name=f"{guild.name.upper()[:40]} {'SHIP' if ship else 'COMPATIBILITY'}")
    e.description = (f"**{n1} + {n2}**　　**{sc['pct']}%**\n{bar(sc['pct'])}\n"
                     + (f"💘 Название пары: **{ship_name(n1, n2)}**\n" if ship else "")
                     + f"«{compat_comment(sc['pct'], sc['pick'])}»")
    e.add_field(name="💞 Романтика", value=f"{sc['romance']}%\n{bar(sc['romance'], 10)}")
    e.add_field(name="🤝 Дружба", value=f"{sc['friend']}%\n{bar(sc['friend'], 10)}")
    e.add_field(name="🎲 Хаос", value=f"{sc['chaos']}%\n{bar(sc['chaos'], 10)}")
    note = relation_note(cfg, a, b)
    e.set_footer(text=(note + " · " if note else "") + "Прогноз обновляется каждый день")
    return e


# ── семейное древо и профиль
def tree_lines(cfg: dict, focus: int, max_lines: int = 30) -> list:
    top = focus
    for _ in range(3):   # поднимаемся к самому старшему предку (до трёх поколений вверх)
        ps = parents_of(cfg, top)
        if not ps:
            break
        top = ps[0]
    lines, seen = [], set()

    def label(u: int) -> str:
        sp = spouse_of(cfg, u)
        s_ = f"<@{u}>" + (f" 💍 <@{sp}>" if sp else "")
        return f"⭐ **{s_}**" if focus in (u, sp) else s_

    def kids(u: int) -> list:
        sp = spouse_of(cfg, u)
        out = []
        for c in children_of(cfg, u) + (children_of(cfg, sp) if sp else []):
            if c not in out and c not in seen:
                out.append(c)
        return out

    seen.add(top)
    if spouse_of(cfg, top):
        seen.add(spouse_of(cfg, top))
    lines.append(label(top))

    def walk(u: int, prefix: str, depth: int):
        ks = kids(u)
        for n, c in enumerate(ks):
            if len(lines) >= max_lines:
                return
            seen.add(c)
            if spouse_of(cfg, c):
                seen.add(spouse_of(cfg, c))
            last = n == len(ks) - 1
            lines.append(prefix + ("┗ " if last else "┣ ") + label(c))
            if depth < 4:
                walk(c, prefix + ("　" if last else "┃ "), depth + 1)

    walk(top, "", 1)
    if len(lines) >= max_lines:
        lines.append("…")
    return lines


def has_family(cfg: dict, uid: int) -> bool:
    return bool(spouse_of(cfg, uid) or parents_of(cfg, uid) or children_of(cfg, uid) or bestie_of(cfg, uid))


def days_since(ts: int) -> str:
    d = max(0, int((time.time() - ts) // 86400))
    return "сегодня" if d == 0 else f"{d} дн."


fm = app_commands.Group(name="family", description="Семейные отношения: брак, усыновление, друзья, совместимость",
                        guild_only=True)


@fm.command(name="marry", description="Предложить виртуальный брак (можно выбрать кольцо)")
@app_commands.describe(user="Кому предлагаете", ring="Какое кольцо подарить (по умолчанию золотое)")
@app_commands.choices(ring=[app_commands.Choice(name=f"{v[0]} {v[1]}", value=k) for k, v in RINGS.items()])
async def cmd_fm_marry(i: discord.Interaction, user: discord.Member, ring: Optional[app_commands.Choice[str]] = None):
    await send_proposal(i, "marry", user, ring.value if ring else None)


@fm.command(name="adopt", description="Усыновить участника")
@app_commands.describe(user="Кого усыновить")
async def cmd_fm_adopt(i: discord.Interaction, user: discord.Member):
    await send_proposal(i, "adopt", user)


@fm.command(name="bestie", description="Назначить лучшего друга (нужно согласие)")
@app_commands.describe(user="Кого назначить")
async def cmd_fm_bestie(i: discord.Interaction, user: discord.Member):
    await send_proposal(i, "bestie", user)


@fm.command(name="divorce", description="Развестись")
async def cmd_fm_divorce(i: discord.Interaction):
    cfg = bot.store.cfg(i.guild_id)
    if (err := family_gate(i, cfg)):
        return await say(i, err, ephemeral=True)
    sp = spouse_of(cfg, i.user.id)
    if not sp:
        return await say(i, "ℹ️ Вы не в браке, разводиться не с кем.", ephemeral=True)
    me = i.user.id

    async def do() -> str:
        c2 = bot.store.cfg(i.guild_id)
        other = link_remove(c2, "spouse", me)
        if other is None:
            return "ℹ️ Вы уже не в браке."
        try:
            await i.channel.send(embed=discord.Embed(
                title="💔 Развод", description=f"<@{me}> и <@{other}> больше не в браке. Желаем обоим всего хорошего.",
                colour=discord.Colour.dark_grey()), allowed_mentions=NOMENTION)
        except (discord.HTTPException, AttributeError):
            pass
        return "💔 Вы развелись."
    await say(i, f"Развестись с <@{sp}>? Супруга об этом известят публично.",
                                  view=ConfirmView(i.user.id, do), ephemeral=True, allowed_mentions=NOMENTION)


@fm.command(name="unbestie", description="Перестать быть лучшими друзьями")
async def cmd_fm_unbestie(i: discord.Interaction):
    cfg = bot.store.cfg(i.guild_id)
    if (err := family_gate(i, cfg)):
        return await say(i, err, ephemeral=True)
    other = link_remove(cfg, "bestie", i.user.id)
    if other is None:
        return await say(i, "ℹ️ У вас нет лучшего друга.", ephemeral=True)
    await say(i, f"💔 Вы больше не лучшие друзья с <@{other}>.", ephemeral=True, allowed_mentions=NOMENTION)


@fm.command(name="disown", description="Разорвать связь родитель и ребёнок (с вашим родителем или ребёнком)")
@app_commands.describe(user="Ваш родитель или ваш приёмный ребёнок")
async def cmd_fm_disown(i: discord.Interaction, user: discord.Member):
    cfg = bot.store.cfg(i.guild_id)
    if (err := family_gate(i, cfg)):
        return await say(i, err, ephemeral=True)
    f = fam(cfg)
    me, other = i.user.id, user.id
    if other in parents_of(cfg, me):
        f["parents"][str(me)].remove(other)
        if not f["parents"][str(me)]:
            f["parents"].pop(str(me))
        text = f"Вы ушли из семьи <@{other}>."
    elif me in parents_of(cfg, other):
        f["parents"][str(other)].remove(me)
        if not f["parents"][str(other)]:
            f["parents"].pop(str(other))
        text = f"<@{other}> больше не ваш приёмный ребёнок."
    else:
        return await say(i, "ℹ️ Между вами нет связи «родитель и ребёнок».", ephemeral=True)
    bot.store.save()
    await say(i, f"💔 {text}", ephemeral=True, allowed_mentions=NOMENTION)


@fm.command(name="familytree", description="Посмотреть семейное древо")
@app_commands.describe(user="Чьё древо показать (по умолчанию — ваше)")
async def cmd_fm_tree(i: discord.Interaction, user: Optional[discord.Member] = None):
    cfg = bot.store.cfg(i.guild_id)
    if (err := family_gate(i, cfg)):
        return await say(i, err, ephemeral=True)
    t = user or i.user
    if not has_family(cfg, t.id):
        return await say(i, 
            f"🌱 У {short_name(t)} пока нет семьи. Начать можно с {cmd_mention('family marry')}, "
            f"{cmd_mention('family adopt')} или {cmd_mention('family bestie')}.", ephemeral=True)
    e = discord.Embed(title=f"🌳 Семейное древо: {short_name(t)}", colour=discord.Colour.green())
    e.description = "\n".join(tree_lines(cfg, t.id))
    sp = spouse_of(cfg, t.id)
    extra = []
    if sp and parents_of(cfg, sp):
        extra.append("🔗 Родители супруга(и): " + " · ".join(f"<@{p}>" for p in parents_of(cfg, sp)))
    if bestie_of(cfg, t.id):
        extra.append(f"🤝 Лучший друг: <@{bestie_of(cfg, t.id)}>")
    if extra:
        e.add_field(name="Ещё", value="\n".join(extra), inline=False)
    e.set_footer(text="⭐ — тот, чьё древо смотрим")
    await say(i, embed=e, allowed_mentions=NOMENTION)


@fm.command(name="profile", description="Семейная карточка участника")
@app_commands.describe(user="Чью карточку показать (по умолчанию — вашу)")
async def cmd_fm_profile(i: discord.Interaction, user: Optional[discord.Member] = None):
    cfg = bot.store.cfg(i.guild_id)
    if (err := family_gate(i, cfg)):
        return await say(i, err, ephemeral=True)
    t = user or i.user
    f = fam(cfg)
    e = discord.Embed(title=f"👪 {short_name(t)}", colour=discord.Colour.from_rgb(235, 140, 200))
    e.set_thumbnail(url=t.display_avatar.url)
    sp = spouse_of(cfg, t.id)
    e.add_field(name="💍 Семейное положение",
                value=(f"В браке с <@{sp}>\n{ring_line(cfg, t.id)}\nВместе: {days_since(f['spouse'][str(t.id)]['since'])}"
                       if sp else "Свободен(на)"))
    b_ = bestie_of(cfg, t.id)
    e.add_field(name="🤝 Лучший друг",
                value=(f"<@{b_}>\nВместе: {days_since(f['bestie'][str(t.id)]['since'])}" if b_ else "Пока нет"))
    ps, ks, sb = parents_of(cfg, t.id), children_of(cfg, t.id), sorted(siblings_of(cfg, t.id))
    e.add_field(name="👨‍👧 Родители", value=" ".join(f"<@{p}>" for p in ps) or "Нет", inline=False)
    e.add_field(name="🧒 Дети", value=(" ".join(f"<@{k}>" for k in ks[:10]) + (f" и ещё {len(ks) - 10}" if len(ks) > 10 else "")) or "Нет")
    e.add_field(name="👫 Братья и сёстры", value=" ".join(f"<@{k}>" for k in sb[:10]) or "Нет")
    got = f["gifts"].get(str(t.id), {})
    e.add_field(name="🎁 Подарки", value=(f"Получено: {sum(got.get('got', {}).values())} · подарено: {got.get('sent', 0)}\n"
                                          f"Коллекция: {cmd_mention('family gifts')}") if got else "Пока без подарков", inline=False)
    e.add_field(name="🌳 Семейное древо", value="`/family familytree`", inline=False)
    await say(i, embed=style_section(e, i.guild_id, "family"), allowed_mentions=NOMENTION)


@fm.command(name="compatibility", description="Проверить совместимость с участником")
@app_commands.describe(user="С кем проверить", user2="Кого поставить рядом с ним (по умолчанию — вы)")
async def cmd_fm_compat(i: discord.Interaction, user: discord.Member, user2: Optional[discord.Member] = None):
    cfg = bot.store.cfg(i.guild_id)
    if (err := family_gate(i, cfg)):
        return await say(i, err, ephemeral=True)
    await say(i, embed=compat_embed(i.guild, cfg, user2 or i.user, user), allowed_mentions=NOMENTION)


@fm.command(name="ship", description="Создать шуточный шип из двух участников")
@app_commands.describe(user1="Первый участник", user2="Второй участник")
async def cmd_fm_ship(i: discord.Interaction, user1: discord.Member, user2: discord.Member):
    cfg = bot.store.cfg(i.guild_id)
    if (err := family_gate(i, cfg)):
        return await say(i, err, ephemeral=True)
    await say(i, embed=compat_embed(i.guild, cfg, user1, user2, ship=True), allowed_mentions=NOMENTION)


def today(cfg: dict) -> str:
    return datetime.now(ZoneInfo(cfg["tz"])).strftime("%Y-%m-%d")


def gift_record(f: dict, uid: int) -> dict:
    return f["gifts"].setdefault(str(uid), {"got": {}, "recent": [], "sent": 0})


@fm.command(name="ring", description="Кольцо супругов: посмотреть, сменить вид или заказать гравировку")
@app_commands.describe(style="Новый вид кольца (для обоих супругов)", engraving="Гравировка до 30 символов («-» — убрать)")
@app_commands.choices(style=[app_commands.Choice(name=f"{v[0]} {v[1]}", value=k) for k, v in RINGS.items()])
async def cmd_fm_ring(i: discord.Interaction, style: Optional[app_commands.Choice[str]] = None,
                      engraving: Optional[app_commands.Range[str, 1, 30]] = None):
    cfg = bot.store.cfg(i.guild_id)
    if (err := family_gate(i, cfg)):
        return await say(i, err, ephemeral=True)
    sp = spouse_of(cfg, i.user.id)
    if not sp:
        return await say(i, f"ℹ️ Кольцо бывает только у супругов. Начать можно с {cmd_mention('family marry')}.",
                                             ephemeral=True)
    f = fam(cfg)
    changed = []
    if style is not None or engraving is not None:
        for uid in (i.user.id, sp):
            rec = f["spouse"][str(uid)]
            if style is not None:
                rec["ring"] = style.value
            if engraving is not None:
                rec["engraving"] = "" if engraving.strip() == "-" else engraving.strip()
        bot.store.save()
        changed = [x for x in (style and "вид кольца", engraving and "гравировка") if x]
    key, emoji, name, eng = ring_of(cfg, i.user.id)
    e = discord.Embed(title=f"{emoji} Кольцо: {name}", colour=RINGS[key][3],
                      description=f"{RINGS[key][2]}\n\n<@{i.user.id}> 💍 <@{sp}>"
                                  + (f"\nГравировка: **«{eng}»**" if eng else "\nГравировки пока нет."))
    e.set_footer(text=f"Вместе: {days_since(f['spouse'][str(i.user.id)]['since'])}"
                      + ("" if changed else " · сменить: /family ring"))
    if changed:
        e.title = f"{emoji} Кольцо обновлено: {name}"
    await say(i, embed=e, allowed_mentions=NOMENTION)


@fm.command(name="gift", description="Подарить подарок участнику")
@app_commands.describe(user="Кому дарите", item="Что дарите", message="Тёплые слова к подарку (необязательно)")
@app_commands.choices(item=[app_commands.Choice(name=f"{v[0]} {v[1]}", value=k) for k, v in GIFTS.items()])
async def cmd_fm_gift(i: discord.Interaction, user: discord.Member, item: app_commands.Choice[str],
                      message: Optional[app_commands.Range[str, 1, 150]] = None):
    cfg = bot.store.cfg(i.guild_id)
    if (err := family_gate(i, cfg)):
        return await say(i, err, ephemeral=True)
    f = fam(cfg)
    limit = f["gift_limit"]
    if limit <= 0:
        return await say(i, "ℹ️ Подарки на этом сервере выключены.", ephemeral=True)
    if user.bot:
        return await say(i, "🤖 Боты подарки не принимают: у них нет ни рук, ни карманов.", ephemeral=True)
    if user.id == i.user.id:
        return await say(i, "🎁 Дарить подарки самому себе грустно. Выберите кого-нибудь ещё!", ephemeral=True)
    day = today(cfg)
    used = f["gift_day"].get(str(i.user.id), {})
    n = used.get("n", 0) if used.get("day") == day else 0
    if n >= limit:
        return await say(i, 
            f"ℹ️ На сегодня подарки закончились ({limit} в сутки). Завтра можно снова!", ephemeral=True)
    emoji, name, flavor = GIFTS[item.value]
    f["gift_day"][str(i.user.id)] = {"day": day, "n": n + 1}
    now = int(time.time())
    g = gift_record(f, user.id)
    g["got"][item.value] = g["got"].get(item.value, 0) + 1
    g["recent"].append({"from": i.user.id, "item": item.value, "ts": now, "msg": (message or "").strip()})
    del g["recent"][:-20]
    gift_record(f, i.user.id)["sent"] += 1
    f["gifts_total"] += 1
    bot.store.save()
    a, b = i.user.id, user.id
    bonus = ("💍 Подарок любимому человеку: сердце растаяло." if spouse_of(cfg, a) == b else
             "🤝 Лучшие друзья умеют удивлять." if bestie_of(cfg, a) == b else
             "👨‍👧 Семейная традиция: баловать своих." if (b in parents_of(cfg, a) or a in parents_of(cfg, b)) else "")
    e = discord.Embed(title="🎁 Подарок", colour=discord.Colour.from_rgb(250, 160, 190),
                      description=f"<@{a}> дарит <@{b}>:\n# {emoji} {name}\n*{flavor}*"
                                  + (f"\n\n> {message.strip()}" if message else "") + (f"\n\n{bonus}" if bonus else ""))
    e.set_footer(text=f"Подарков у дарителя сегодня: {n + 1} из {limit} · у получателя в коллекции: {sum(g['got'].values())}")
    await say(i, content=f"<@{b}>", embed=e, allowed_mentions=discord.AllowedMentions(users=[user]))


@fm.command(name="gifts", description="Коллекция подарков участника")
@app_commands.describe(user="Чью коллекцию показать (по умолчанию — вашу)")
async def cmd_fm_gifts(i: discord.Interaction, user: Optional[discord.Member] = None):
    cfg = bot.store.cfg(i.guild_id)
    if (err := family_gate(i, cfg)):
        return await say(i, err, ephemeral=True)
    t = user or i.user
    g = fam(cfg)["gifts"].get(str(t.id))
    if not g or not (g["got"] or g["sent"]):
        return await say(i, 
            f"📦 У {short_name(t)} пока пусто. Исправить можно командой {cmd_mention('family gift')}.", ephemeral=True)
    total = sum(g["got"].values())
    e = discord.Embed(title=f"🎁 Подарки: {short_name(t)}", colour=discord.Colour.from_rgb(250, 160, 190))
    e.set_thumbnail(url=t.display_avatar.url)
    top = sorted(g["got"].items(), key=lambda kv: -kv[1])
    e.description = (f"Получено: **{total}** · подарено: **{g['sent']}**"
                     + (f"\nЛюбимый подарок: {GIFTS[top[0][0]][0]} **{GIFTS[top[0][0]][1]}** (×{top[0][1]})" if top else ""))
    if g["got"]:
        e.add_field(name="Коллекция", value="\n".join(f"{GIFTS[k][0]} {GIFTS[k][1]} ×{n}" for k, n in
                                                        sorted(g["got"].items(), key=lambda kv: -kv[1]))[:1024], inline=False)
    if g["recent"]:
        e.add_field(name="Последние подарки", value="\n".join(
            f"{GIFTS[x['item']][0]} от <@{x['from']}> · <t:{x['ts']}:d>" + (f" — «{x['msg']}»" if x.get("msg") else "")
            for x in reversed(g["recent"][-5:]))[:1024], inline=False)
    await say(i, embed=e, allowed_mentions=NOMENTION)


@fm.command(name="settings", description="Настройки семейных команд: включить, канал, лимит подарков (для управляющих)")
@app_commands.describe(enabled="Включить или выключить семейные команды на сервере",
                       channel="Разрешить команды только в этом канале", anywhere="Снять ограничение по каналу",
                       gift_limit="Сколько подарков в сутки может подарить один участник (0 — выключить подарки)")
async def cmd_fm_settings(i: discord.Interaction, enabled: Optional[bool] = None,
                          channel: Optional[discord.TextChannel] = None, anywhere: bool = False,
                          gift_limit: Optional[app_commands.Range[int, 0, 50]] = None):
    cfg = bot.store.cfg(i.guild_id)
    f = fam(cfg)
    if enabled is None and channel is None and not anywhere and gift_limit is None:
        return await say(i, 
            f"**Семейные команды:** {'включены' if f['enabled'] else 'выключены'}\n"
            f"**Канал:** {'<#%d>' % f['channel'] if f['channel'] else 'любой'}\n"
            f"**Подарков в сутки на участника:** {f['gift_limit'] if f['gift_limit'] else 'выключены'}\n"
            f"**Пар в браке:** {len(f['spouse']) // 2} · **лучших друзей:** {len(f['bestie']) // 2} · "
            f"**подарено:** {f['gifts_total']} · **ожидающих предложений:** {len(f['proposals'])}", ephemeral=True)
    ok, text = ann_decision(i.user, cfg, "family_settings")
    if not ok:
        return await say(i, text, ephemeral=True)
    if enabled is not None:
        f["enabled"] = enabled
    if channel is not None:
        f["channel"] = channel.id
    if anywhere:
        f["channel"] = None
    if gift_limit is not None:
        f["gift_limit"] = gift_limit
    bot.store.save()
    await audit(i.guild, cfg, i.user.id, "settings", "Изменены настройки семейных команд (`/family settings`)",
                is_creator(i.user) and not ann_decision(i.user, cfg, "family_settings", False)[0])
    await say(i, "✅ Настройки сохранены. Посмотреть: `/family settings` без параметров.", ephemeral=True)


@fm.command(name="reset", description="Стереть все семейные связи участника (для управляющих)")
@app_commands.describe(user="Чьи связи стереть")
async def cmd_fm_reset(i: discord.Interaction, user: discord.Member):
    cfg = bot.store.cfg(i.guild_id)
    ok, text = ann_decision(i.user, cfg, "family_settings")
    if not ok:
        return await say(i, text, ephemeral=True)
    reset_user(cfg, user.id)
    await audit(i.guild, cfg, i.user.id, "settings", f"Сброшены семейные связи участника {user.mention}",
                is_creator(i.user) and not ann_decision(i.user, cfg, "family_settings", False)[0])
    await say(i, f"✅ Семейные связи {user.mention} стёрты: брак, дружба, родители и дети, предложения.",
                                  ephemeral=True, allowed_mentions=NOMENTION)


# ───────────────────────────── налог (/tax) ─────────────────────────────
# На каждую дату объявления («налоговую неделю») участник должен быть покрыт: предоплатой, заявкой, поданной вовремя,
# или освобождением. prepaid — оплаченные вперёд недели, debt — неоплаченные, level — 0/1/2 (предупреждение).
TAX_ACTIONS = {"review": "Подтверждать оплату налога", "manage": "Вносить оплату вручную и освобождать от налога"}
WEEKDAY_NAMES = ["Понедельник", "Вторник", "Среда", "Четверг", "Пятница", "Суббота", "Воскресенье"]
TAX_MAX_REQUESTS = 200          # сколько рассмотренных заявок хранить


def tax_ok(member: discord.Member, cfg: dict, action: str, creator: bool = True) -> bool:
    if privileged(member, cfg, creator):
        return True
    explicit = in_access(member, cfg["tax"]["access"][action])
    if frozen(cfg):
        return explicit
    return member.guild_permissions.administrator or explicit


def tax_deny(cfg: dict, action: str) -> str:
    return f"🚫 У вас нет доступа к действию: **{TAX_ACTIONS[action]}**.{freeze_hint(cfg)}"


def tax_rec(cfg: dict, uid: int) -> dict:
    r = cfg["tax"]["members"].setdefault(str(uid), {})
    for k, v in (("prepaid", 0), ("debt", 0), ("level", 0), ("exempt", None), ("ranks", [])):
        r.setdefault(k, copy.copy(v))
    return r


def tax_exempt(cfg: dict, uid: int, cycle: str) -> bool:
    until = cfg["tax"]["members"].get(str(uid), {}).get("exempt")
    return bool(until) and (until == "forever" or cycle <= until)


def tax_payers(guild: discord.Guild, cfg: dict) -> list:
    """Кто обязан платить: список или роль из настроек, плюс все, у кого остался долг или снят ранг."""
    t, ids = cfg["tax"], []
    if t["source"] == "roster":
        r = cfg["rosters"].get(t["roster"] or "")
        ids = [e["user"] for s in r["sections"] for e in s["entries"]] if r else []
    else:
        role = guild.get_role(t["role"] or 0)
        ids = [m.id for m in role.members if not m.bot] if role else []
    ids += [int(u) for u, r in t["members"].items() if r.get("debt") or r.get("level")]
    return list(dict.fromkeys(ids))


def tax_pending(cfg: dict, uid: int) -> int:
    return sum(q["weeks"] for q in cfg["tax"]["requests"].values() if q["user"] == uid and q["status"] == "pending")


def tax_shortfall(cfg: dict, uid: int, cycle: str) -> int:
    """Уровень предупреждения, который получит участник, если ничего не изменится (0 — всё в порядке)."""
    if tax_exempt(cfg, uid, cycle):
        return 0
    r = cfg["tax"]["members"].get(str(uid), {})
    need = r.get("debt", 0) + 1
    return max(0, min(2, need - r.get("prepaid", 0) - tax_pending(cfg, uid)))


def tax_lists(guild: discord.Guild, cfg: dict, cycle: str) -> dict:
    out = {"warn1": [], "warn2": []}
    for uid in tax_payers(guild, cfg):
        level = tax_shortfall(cfg, uid, cycle)
        if level:
            out[f"warn{level}"].append(uid)
    return out


def tax_cycle(cfg: dict) -> str:
    """Ближайшая ещё не подведённая налоговая неделя."""
    d = upcoming(cfg).date()
    if cfg["tax"]["last_cycle"] == d.isoformat():
        d += timedelta(days=7)
    return d.isoformat()


def tax_announce_state(guild: discord.Guild, cfg: dict, st: Optional[dict], cycle: str) -> dict:
    """Списки для объявления. Если сбор на эту неделю был заполнен ботом, уважаем правки уполномоченного,
    но убираем тех, кто успел оплатить."""
    raw = cfg["state"]
    nopromo = st["nopromo"] if st else []
    if raw and raw.get("tax") == cycle:
        warn = {"warn1": [], "warn2": []}
        for lv in (1, 2):
            for u in raw[f"warn{lv}"]:
                now = min(lv, tax_shortfall(cfg, u, cycle))      # оплатил — убрать или понизить
                if now:
                    warn[f"warn{now}"].append(u)
    else:
        warn = tax_lists(guild, cfg, cycle)
    return {**warn, "nopromo": nopromo}


async def tax_apply_roles(guild: discord.Guild, cfg: dict, uid: int) -> Optional[str]:
    """Приводит роли участника в соответствие с уровнем. Возвращает текст проблемы или None."""
    t, r = cfg["tax"], tax_rec(cfg, uid)
    member = await resolve_member(guild, uid)
    if member is None:
        return f"<@{uid}>: участника нет на сервере"
    penalty = {1: guild.get_role(t["role1"] or 0), 2: guild.get_role(t["role2"] or 0)}
    have = {x.id for x in member.roles}
    try:
        if r["level"]:
            if t["rank_mode"] == "remove":
                ranks = [x for x in member.roles if x.id in t["rank_roles"]]
                if ranks:
                    # сначала запоминаем: даже при сбое ранг не потеряется
                    r["ranks"] = list(dict.fromkeys(r["ranks"] + [x.id for x in ranks]))
                    bot.store.save()
                    await member.remove_roles(*ranks, reason="Налог не внесён")
            other = penalty[3 - r["level"]]
            if other and other.id in have:
                await member.remove_roles(other, reason="Налог: смена предупреждения")
            role = penalty[r["level"]]
            if role is None:
                return f"<@{uid}>: штрафная роль №{r['level']} не найдена"
            if role.id not in have:
                await member.add_roles(role, reason="Налог не внесён")
        else:
            old = [x for x in penalty.values() if x and x.id in have]
            if old:
                await member.remove_roles(*old, reason="Долг по налогу погашен")
            back = [x for x in (guild.get_role(i) for i in r["ranks"]) if x]
            if back:
                await member.add_roles(*back, reason="Возврат ранга: долг по налогу погашен")
            r["ranks"] = []
            bot.store.save()
    except discord.HTTPException:
        return f"<@{uid}>: не хватает прав на роли (нужно «Управлять ролями», роль бота выше этих ролей)"
    return None


async def tax_report(guild: discord.Guild, cfg: dict, problems: list):
    ch = guild.get_channel(cfg["tax"]["channel"] or 0)
    if problems and ch:
        try:
            await ch.send(embed=card("⚠️ Налог: не удалось изменить роли. Выдайте их вручную.\n"
                                     + "\n".join(problems), guild.id))
        except discord.HTTPException:
            log.warning("Не удалось сообщить о проблеме с ролями (guild %s)", guild.id)


async def tax_commit(guild: discord.Guild, cfg: dict, cycle: str, lists: dict):
    """Подводит неделю по опубликованным спискам. Каждая дата подводится только один раз."""
    t = cfg["tax"]
    if t["last_cycle"] == cycle:
        return
    listed = {u: lv for lv, f in ((1, "warn1"), (2, "warn2")) for u in lists[f]}
    penalized = []
    snap = {"cycle": cycle, "paid": [], "unpaid": [], "pending": [], "exempt": [], "forgiven": []}
    for uid in dict.fromkeys(tax_payers(guild, cfg) + list(listed)):
        if tax_exempt(cfg, uid, cycle):
            snap["exempt"].append(uid)
            continue
        r, pending = tax_rec(cfg, uid), tax_pending(cfg, uid)
        level = listed.get(uid, 0)
        if level:                      # в объявлении: долг соответствует объявленному предупреждению
            r["prepaid"], r["debt"], r["level"] = 0, level + pending, level
            penalized.append(uid)
            snap["unpaid"].append(uid)
        elif r["prepaid"]:
            r["prepaid"] -= 1
            snap["paid"].append(uid)
        else:                          # заявка на проверке покроет неделю; снятый вручную — прощён
            r["debt"] = min(r["debt"] + 1, pending) if pending else r["debt"]
            snap["pending" if pending else "forgiven"].append(uid)
    t["last_cycle"] = cycle
    for uid in snap["paid"] + snap["pending"]:
        r = tax_rec(cfg, uid)
        r["streak"] = r.get("streak", 0) + 1
    for uid in snap["unpaid"]:
        tax_rec(cfg, uid)["streak"] = 0
    counted = len(snap["paid"]) + len(snap["unpaid"]) + len(snap["pending"]) + len(snap["forgiven"])
    records = [(int(u), r) for u, r in t["members"].items()]
    snap.update(total=counted + len(snap["exempt"]), expected=counted * t["amount"],
                covered=len(snap["paid"]) * t["amount"], income=t["income"],
                debtors=[(u, r.get("level", 0), r["debt"] * t["amount"]) for u, r in records if r.get("debt")],
                ahead=[(u, week_of(cfg, datetime.fromisoformat(cycle).date()
                                   + timedelta(days=7 * r["prepaid"]))[1].isoformat())
                       for u, r in records if r.get("prepaid")])
    t["report"], t["income"] = snap, 0
    bot.store.save()
    problems = [p for uid in penalized if (p := await tax_apply_roles(guild, cfg, uid))]
    bot.store.save()
    await audit(guild, cfg, 0, "tax", f"Налог за {cycle} подведён: предупреждений {len(penalized)}")
    await tax_report(guild, cfg, problems)
    await tax_send_report(guild, cfg)
    await live_update(guild, cfg)


async def tax_refresh_collect(guild: discord.Guild, cfg: dict, uid: int):
    """Пересчитывает одного участника в открытом сборе, не трогая остальные правки. Заодно обновляет живую карточку."""
    await live_update(guild, cfg)          # сразу, не дожидаясь проверки по таймеру
    st = cfg["state"]
    if not st or st.get("closed") or not st.get("tax") or uid not in tax_payers(guild, cfg):
        return
    level = tax_shortfall(cfg, uid, st["tax"])
    new = {f: [u for u in st[f] if u != uid] for f in ("warn1", "warn2")}
    if level:
        new[f"warn{level}"].append(uid)
    if all(set(new[f]) == set(st[f]) for f in new):
        return
    st.update(new)
    bot.store.save()
    try:
        ch = guild.get_channel(st["channel_id"])
        if ch:
            await ch.get_partial_message(st["message_id"]).edit(embed=build_embed(st), view=CollectView(st))
    except discord.HTTPException:
        log.warning("Не удалось обновить сообщение сбора (guild %s)", guild.id)


def tax_apply_payment(cfg: dict, uid: int, weeks: int):
    """Зачисляет недели: сначала долг, остаток — вперёд. Отрицательное число — корректировка."""
    r = tax_rec(cfg, uid)
    if weeks >= 0:
        paid = min(weeks, r["debt"])
        r["debt"] -= paid
        r["prepaid"] += weeks - paid
    else:
        taken = min(-weeks, r["prepaid"])
        r["prepaid"] -= taken
        r["debt"] = min(2, r["debt"] - weeks - taken)
    if r["debt"] == 0:
        r["level"] = 0
    elif r["level"]:
        r["level"] = min(r["debt"], 2)


def tax_status(cfg: dict, uid: int) -> str:
    t, r = cfg["tax"], cfg["tax"]["members"].get(str(uid), {})
    cycle = tax_cycle(cfg)
    day = datetime.fromisoformat(cycle).date()
    lines = []
    if r.get("debt"):
        lines.append(f"🔴 Долг: **{money(cfg, r['debt'] * t['amount'])}**"
                     + (f" · предупреждение №{r['level']}" if r.get("level") else ""))
    elif r.get("prepaid"):
        lines.append(f"🟢 Оплачено до **{tax_paid_until(cfg, uid):%d.%m.%Y}** включительно "
                     f"(недель: {r['prepaid']})")
    else:
        lines.append(f"🟡 К оплате за неделю {fmt_week(cfg, day)}: **{money(cfg, t['amount'])}**")
    if tax_exempt(cfg, uid, cycle):
        lines.append("🏖 Освобождение: " + ("постоянно" if r["exempt"] == "forever"
                                          else f"до {datetime.fromisoformat(r['exempt']):%d.%m.%Y}"))
    if tax_pending(cfg, uid):
        lines.append(f"🧾 На проверке недель: {tax_pending(cfg, uid)}")
    return "\n".join(lines)


def tax_embed(cfg: dict, member, guild_id: Optional[int] = None) -> discord.Embed:
    t, r = cfg["tax"], cfg["tax"]["members"].get(str(member.id), {})
    cycle = tax_cycle(cfg)
    day = datetime.fromisoformat(cycle).date()
    debt, ahead, pending = r.get("debt", 0), r.get("prepaid", 0), tax_pending(cfg, member.id)
    if tax_exempt(cfg, member.id, cycle):
        state, colour = "🏖 Освобождён от налога", discord.Colour.blurple()
    elif debt:
        state, colour = "🔴 Есть долг", discord.Colour.from_rgb(237, 66, 69)
    elif ahead:
        state, colour = "🟢 Оплачено", discord.Colour.from_rgb(67, 181, 129)
    else:
        state, colour = "🟡 Ждёт оплаты", discord.Colour.from_rgb(250, 166, 26)
    e = discord.Embed(title=f"💰 Налог · {member.display_name}", colour=colour,
                      description=f"<@{member.id}>\n**{state}**")
    e.set_thumbnail(url=member.display_avatar.url)
    e.add_field(name="📅 Ближайшая неделя", value=fmt_week(cfg, day))
    if debt:
        e.add_field(name="💸 Долг", value=f"**{money(cfg, debt * t['amount'])}**")
        if r.get("level"):
            e.add_field(name="⚠️ Предупреждение", value=f"№{r['level']}")
    elif ahead:
        e.add_field(name="✅ Оплачено до", value=f"**{tax_paid_until(cfg, member.id):%d.%m.%Y}**")
        e.add_field(name="📦 Оплачено недель", value=str(ahead))
    else:
        e.add_field(name="💵 К оплате", value=f"**{money(cfg, t['amount'])}**")
    if pending:
        e.add_field(name="🧾 На проверке", value=f"{pending} нед.")
    if tax_exempt(cfg, member.id, cycle):
        e.add_field(name="🏖 Освобождение", value="постоянно" if r["exempt"] == "forever"
                    else f"до {datetime.fromisoformat(r['exempt']):%d.%m.%Y}")
    if r.get("streak", 0) > 1:
        e.add_field(name="🔥 Без пропусков", value=f"{r['streak']} нед. подряд")
    if not ahead:
        e.add_field(name="💳 Оплатить", value=cmd_mention("tax pay", guild_id), inline=False)
    kind = {"🔴": "error", "🟢": "success", "🟡": "warning"}.get(state[0], "info")
    e.colour = style_colour(guild_id, kind, e.colour)
    return polish(style_section(e, guild_id, "tax", recolour=False), guild_id)


def tax_missing(cfg: dict) -> list:
    t = cfg["tax"]
    need = [("channel", t["channel"]), ("roster" if t["source"] == "roster" else "role",
            t["roster"] if t["source"] == "roster" else t["role"]), ("role1", t["role1"]), ("role2", t["role2"])]
    return [n for n, v in need if not v]


tx = app_commands.Group(name="tax", description="Еженедельный налог: оплата, предоплата, долги", guild_only=True)


class TaxButton(discord.ui.DynamicItem[discord.ui.Button], template=r"tax:(?P<act>ok|no):(?P<rid>\d+)"):
    def __init__(self, act: str, rid: int):
        super().__init__(discord.ui.Button(
            label="Подтвердить" if act == "ok" else "Отклонить", emoji="✅" if act == "ok" else "✖️",
            style=discord.ButtonStyle.success if act == "ok" else discord.ButtonStyle.danger,
            custom_id=f"tax:{act}:{rid}"))
        self.act, self.rid = act, rid

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match, /):
        return cls(match["act"], int(match["rid"]))

    async def callback(self, i: discord.Interaction):
        cfg = bot.store.cfg(i.guild_id)
        q = cfg["tax"]["requests"].get(str(self.rid))
        deny = None
        if not tax_ok(i.user, cfg, "review"):
            deny = tax_deny(cfg, "review")
        elif not q or q["status"] != "pending":
            deny = "ℹ️ Эта заявка уже рассмотрена."
        elif q["user"] == i.user.id and cfg["fines"]["self_review"] and not privileged(i.user, cfg):
            deny = "🚫 Свою оплату подтверждать нельзя."
        if deny:
            return await say(i, deny, ephemeral=True)
        ok, uid = self.act == "ok", q["user"]
        q.update(status="ok" if ok else "no", by=i.user.id)
        r = tax_rec(cfg, uid)
        tax_log(cfg, uid, q["weeks"], i.user.id, "ok" if ok else "no",
                tax_coverage(cfg, uid, q["weeks"]) if ok else "")
        if not ok and r["debt"] > tax_pending(cfg, uid):
            r["streak"] = 0
        if ok:
            cfg["tax"]["income"] += q.get("sum", q["weeks"] * cfg["tax"]["amount"])
            tax_apply_payment(cfg, uid, q["weeks"])
        elif r["debt"] > tax_pending(cfg, uid):      # неделя уже прошла, а оплата не подтвердилась
            r["level"] = min(2, r["debt"] - tax_pending(cfg, uid))
        bot.store.save()
        await i.response.defer()
        embed = i.message.embeds[0]
        embed.colour = discord.Colour.green() if ok else discord.Colour.red()
        embed.add_field(name="Решение", value=f"{'✅ Подтверждено' if ok else '✖️ Отклонено'}: <@{i.user.id}>")
        await i.message.edit(embed=embed, view=None)
        problem = await tax_apply_roles(i.guild, cfg, uid)
        bot.store.save()
        await tax_refresh_collect(i.guild, cfg, uid)
        await audit(i.guild, cfg, i.user.id, "tax",
                    f"Оплата налога <@{uid}> ({q['weeks']} нед.) {'подтверждена' if ok else 'отклонена'}")
        await tax_report(i.guild, cfg, [problem] if problem else [])
        member = await resolve_member(i.guild, uid)
        if member and cfg["fines"]["notify_dm"] and uid not in cfg["fines"]["dm_off"]:
            try:
                note = tax_embed(cfg, member, i.guild_id)
                note.title = "✅ Оплата налога подтверждена" if ok else "✖️ Оплата налога отклонена"
                note.set_footer(text=f"Сервер «{i.guild.name}»")
                await member.send(embed=note)
            except discord.HTTPException:
                pass


@tx.command(name="pay", description="Отчёт-вложение: оплата налога за одну или несколько недель")
@app_commands.describe(weeks="За сколько недель внесены деньги", proof="Скриншот перевода", comment="Комментарий")
async def cmd_tax_pay(i: discord.Interaction, weeks: app_commands.Range[int, 1, 520], proof: discord.Attachment,
                      comment: Optional[app_commands.Range[str, 1, 300]] = None):
    await submit_tax(i, weeks, proof, comment)


async def submit_tax(i: discord.Interaction, weeks: int, proof: discord.Attachment, comment: Optional[str]):
    cfg = bot.store.cfg(i.guild_id)
    t = cfg["tax"]
    ch = i.guild.get_channel(t["channel"] or 0)
    if not t["enabled"] or ch is None:
        return await say(i, "ℹ️ Учёт налога не включён или не задан канал заявок.", ephemeral=True)
    if not (proof.content_type or "").startswith("image/"):
        return await say(i, "❌ Приложите скриншот (картинку).", ephemeral=True)
    owed = tax_rec(cfg, i.user.id)["debt"] - tax_pending(cfg, i.user.id)
    if weeks < owed:
        return await say(i, 
            f"❌ Долг нужно погасить целиком: минимум {owed} нед. ({money(cfg, owed * t['amount'])}).", ephemeral=True)
    await i.response.defer(ephemeral=True)
    covers = tax_coverage(cfg, i.user.id, weeks, tax_pending(cfg, i.user.id))
    rid = t["next_id"]
    t["next_id"] += 1
    e = discord.Embed(title=f"💰 Оплата налога №{rid}", colour=discord.Colour.gold(),
                      description=f"<@{i.user.id}>\n**{weeks} нед. · {money(cfg, weeks * t['amount'])}**"
                                  + f"\n📅 Закроет: {covers}" + (f"\n💬 {comment}" if comment else ""))
    view = discord.ui.View(timeout=None)
    view.add_item(TaxButton("ok", rid))
    view.add_item(TaxButton("no", rid))
    try:
        file = await proof.to_file()
        e.set_image(url=f"attachment://{file.filename}")
        acc = t["access"]["review"]
        ping = " ".join([f"<@&{r}>" for r in acc["roles"]] + [f"<@{u}>" for u in acc["users"]])
        await ch.send(ping or None, embed=e, file=file, view=view,
                      allowed_mentions=discord.AllowedMentions(roles=True, users=True))
    except discord.HTTPException as ex:
        return await follow(i, f"❌ Не удалось отправить заявку: {ex}", ephemeral=True)
    t["requests"][str(rid)] = {"user": i.user.id, "weeks": weeks, "status": "pending", "ts": int(time.time()),
                               "sum": weeks * t["amount"]}
    done = [k for k, q in t["requests"].items() if q["status"] != "pending"]
    for k in done[:-TAX_MAX_REQUESTS]:
        del t["requests"][k]
    bot.store.save()
    await tax_refresh_collect(i.guild, cfg, i.user.id)
    await follow(i, f"✅ Заявка №{rid} отправлена на проверку: {weeks} нед.\n📅 {covers}", ephemeral=True)


@tx.command(name="me", description="Мой налог: до какой даты оплачено и есть ли долг")
async def cmd_tax_me(i: discord.Interaction):
    cfg = bot.store.cfg(i.guild_id)
    if not cfg["tax"]["enabled"]:
        return await say(i, "ℹ️ Учёт налога не включён.", ephemeral=True)
    await say(i, view=tax_card(cfg, i.user, i.guild_id), ephemeral=True,
              allowed_mentions=discord.AllowedMentions.none())


@tx.command(name="list", description="Кто оплатил, кто должен и кто оплатил наперёд")
async def cmd_tax_list(i: discord.Interaction):
    cfg = bot.store.cfg(i.guild_id)
    if not (tax_ok(i.user, cfg, "review") or tax_ok(i.user, cfg, "manage")):
        return await say(i, tax_deny(cfg, "review"), ephemeral=True)
    cycle = tax_cycle(cfg)
    groups = {"🔴 Не оплатили": [], "🧾 На проверке": [], "🟢 Оплачено": [], "🏖 Освобождены": []}
    for uid in tax_payers(i.guild, cfg):
        r = cfg["tax"]["members"].get(str(uid), {})
        if tax_exempt(cfg, uid, cycle):
            groups["🏖 Освобождены"].append(f"<@{uid}>")
        elif tax_shortfall(cfg, uid, cycle):
            groups["🔴 Не оплатили"].append(f"<@{uid}> (№{tax_shortfall(cfg, uid, cycle)})")
        elif tax_pending(cfg, uid):
            groups["🧾 На проверке"].append(f"<@{uid}>")
        else:
            groups["🟢 Оплачено"].append(f"<@{uid}> (+{r.get('prepaid', 0)})")
    e = discord.Embed(title=f"💰 Налог за неделю {fmt_week(cfg, datetime.fromisoformat(cycle).date())}", colour=discord.Colour.gold())
    for name, rows in groups.items():
        text, n = "", 0
        for row in rows:
            if len(text) + len(row) > 950:
                break
            text, n = text + row + "\n", n + 1
        if n < len(rows):
            text += f"…и ещё {len(rows) - n}"
        e.add_field(name=f"{name}: {len(rows)}", value=text or "—", inline=False)
    await say(i, embed=e, ephemeral=True, allowed_mentions=discord.AllowedMentions.none())


@tx.command(name="add", description="Зачесть недели вручную (или снять ошибочные)")
@app_commands.describe(user="Кому", weeks="Сколько недель; отрицательное число — снять")
async def cmd_tax_add(i: discord.Interaction, user: discord.Member, weeks: app_commands.Range[int, -520, 520]):
    cfg = bot.store.cfg(i.guild_id)
    if not tax_ok(i.user, cfg, "manage"):
        return await say(i, tax_deny(cfg, "manage"), ephemeral=True)
    if user.id == i.user.id and cfg["fines"]["self_review"] and not privileged(i.user, cfg):
        return await say(i, "🚫 Менять свой налог вручную нельзя.", ephemeral=True)
    if weeks == 0 or user.bot:
        return await say(i, "❌ Укажите участника (не бота) и число недель, кроме нуля.", ephemeral=True)
    await i.response.defer(ephemeral=True)
    tax_log(cfg, user.id, weeks, i.user.id, "manual", tax_coverage(cfg, user.id, weeks) if weeks > 0 else "")
    tax_apply_payment(cfg, user.id, weeks)
    cfg["tax"]["income"] += weeks * cfg["tax"]["amount"]
    bot.store.save()
    problem = await tax_apply_roles(i.guild, cfg, user.id)
    bot.store.save()
    await tax_refresh_collect(i.guild, cfg, user.id)
    await audit(i.guild, cfg, i.user.id, "tax", f"Налог <@{user.id}>: вручную {weeks:+d} нед.")
    e = tax_embed(cfg, user, i.guild_id)
    e.add_field(name="✏️ Изменение", value=f"{'Зачтено' if weeks > 0 else 'Снято'} недель: **{abs(weeks)}**"
                                          + (f"\n⚠️ {problem}" if problem else ""), inline=False)
    await follow(i, embed=e, ephemeral=True)


@tx.command(name="exempt", description="Освободить участника от налога на срок или постоянно")
@app_commands.describe(user="Кого", weeks="На сколько недель (0 — отменить освобождение)", forever="Навсегда")
async def cmd_tax_exempt(i: discord.Interaction, user: discord.Member,
                         weeks: app_commands.Range[int, 0, 520] = 0, forever: bool = False):
    cfg = bot.store.cfg(i.guild_id)
    if not tax_ok(i.user, cfg, "manage"):
        return await say(i, tax_deny(cfg, "manage"), ephemeral=True)
    if user.id == i.user.id and cfg["fines"]["self_review"] and not privileged(i.user, cfg):
        return await say(i, "🚫 Освободить самого себя нельзя.", ephemeral=True)
    r = tax_rec(cfg, user.id)
    last = week_of(cfg, datetime.fromisoformat(tax_cycle(cfg)).date() + timedelta(days=7 * (weeks - 1)))[1]
    r["exempt"] = "forever" if forever else (last.isoformat() if weeks else None)
    bot.store.save()
    text = "постоянно" if forever else (f"до {last:%d.%m.%Y}" if weeks else "отменено")
    await i.response.defer(ephemeral=True)
    await tax_refresh_collect(i.guild, cfg, user.id)
    await audit(i.guild, cfg, i.user.id, "tax", f"Освобождение от налога <@{user.id}>: {text}")
    await follow(i, f"✅ {user.mention}: освобождение {text}.", ephemeral=True)


@tx.command(name="settings", description="Настройки налога (без параметров — показать)")
@app_commands.describe(enabled="Включить учёт налога", amount="Сумма за неделю", source="Откуда брать плательщиков",
                       roster="Список составов (если источник — список)", role="Роль плательщиков (если источник — роль)",
                       role1="Штрафная роль №1", role2="Штрафная роль №2", rank_mode="Что делать с рангом",
                       channel="Канал заявок на оплату", week_start="С какого дня начинается неделя",
                       report_channel="Канал сводки (по умолчанию — канал заявок)",
                       remind_hours="За сколько часов напоминать неоплатившим в ЛС (0 — выключить)")
@app_commands.choices(source=[app_commands.Choice(name="Список /roster", value="roster"),
                              app_commands.Choice(name="Роль Discord", value="role")],
                      rank_mode=[app_commands.Choice(name="Снимать ранг и возвращать после оплаты", value="remove"),
                                 app_commands.Choice(name="Оставлять ранг", value="keep")],
                      week_start=[app_commands.Choice(name=n, value=k) for k, n in enumerate(WEEKDAY_NAMES)])
@app_commands.autocomplete(roster=roster_ac)
async def cmd_tax_settings(i: discord.Interaction, enabled: Optional[bool] = None,
                           amount: Optional[app_commands.Range[int, 1, 1_000_000_000]] = None,
                           source: Optional[app_commands.Choice[str]] = None, roster: Optional[str] = None,
                           role: Optional[discord.Role] = None, role1: Optional[discord.Role] = None,
                           role2: Optional[discord.Role] = None, rank_mode: Optional[app_commands.Choice[str]] = None,
                           channel: Optional[discord.TextChannel] = None,
                           week_start: Optional[app_commands.Choice[int]] = None,
                           report_channel: Optional[discord.TextChannel] = None,
                           remind_hours: Optional[app_commands.Range[int, 0, 144]] = None):
    cfg = bot.store.cfg(i.guild_id)
    ok, why = ann_decision(i.user, cfg, "tax_settings")
    if not ok:
        return await say(i, why, ephemeral=True)
    if all(v is None for v in (enabled, amount, source, roster, role, role1, role2, rank_mode, channel,
                               week_start, report_channel, remind_hours)):
        return await open_setup(i, "tax")
    t = cfg["tax"]
    new = {"amount": amount, "source": source and source.value, "roster": roster, "role": role and role.id,
           "role1": role1 and role1.id, "role2": role2 and role2.id, "rank_mode": rank_mode and rank_mode.value,
           "channel": channel and channel.id, "week_start": week_start.value if week_start else None,
           "report_channel": report_channel and report_channel.id, "remind_hours": remind_hours}
    errors = []
    if roster is not None and roster not in cfg["rosters"]:
        errors.append("такого списка нет, выберите из подсказок")
    if (source and source.value == "role" or role) and not bot.intents.members:
        errors.append("для роли нужен Server Members Intent: включите его в Developer Portal и задайте "
                      "`MEMBERS_INTENT=1` на хостинге, либо используйте список")
    r1, r2 = new["role1"] or t["role1"], new["role2"] or t["role2"]
    if r1 and r1 == r2:
        errors.append("штрафные роли №1 и №2 должны быть разными")
    for x in (role1, role2):
        if x and (not x.is_assignable() or x.id in t["rank_roles"]):
            errors.append(f"роль {x.name} бот не сможет выдавать или она отмечена как ранговая")
    if not errors:
        t.update({k: v for k, v in new.items() if v is not None})
        if enabled and tax_missing(cfg):
            errors.append("чтобы включить, задайте: " + ", ".join(tax_missing(cfg)))
        elif enabled is not None:
            t["enabled"] = enabled
        bot.store.save()
    if errors:
        return await say(i, "❌ " + "; ".join(errors) + ".", ephemeral=True)
    changed = enabled is not None or any(v is not None for v in new.values())
    name = cfg["rosters"].get(t["roster"] or "", {}).get("name", "не задан")
    who = f"список «{name}»" if t["source"] == "roster" else (f"роль <@&{t['role']}>" if t["role"] else "роль не задана")
    ref = lambda v, kind: f"<{kind}{v}>" if v else "не задано"
    e = discord.Embed(title="💰 Настройки налога", colour=discord.Colour.gold(), description=(
        f"**Учёт:** {'включён' if t['enabled'] else 'выключен'}\n**Сумма за неделю:** {money(cfg, t['amount'])}\n"
        f"**Плательщики:** {who}\n**Штрафные роли:** {ref(t['role1'], '@&')} · {ref(t['role2'], '@&')}\n"
        f"**Ранг:** {'снимается и возвращается' if t['rank_mode'] == 'remove' else 'остаётся'}\n"
        f"**Ранговые роли:** {' '.join(f'<@&{x}>' for x in t['rank_roles']) or 'не заданы'}\n"
        f"**Канал заявок:** {ref(t['channel'], '#')}\n"
        f"**Канал сводки:** {ref(t['report_channel'] or t['channel'], '#')}\n"
        f"**Неделя начинается:** {WEEKDAY_NAMES[t['week_start']].lower()}\n"
        f"**Напоминание в ЛС:** {'за %d ч.' % t['remind_hours'] if t['remind_hours'] else 'выключено'}"))
    if changed:
        await audit(i.guild, cfg, i.user.id, "tax", "Изменены настройки налога")
    await say(i, embed=e, ephemeral=True, allowed_mentions=discord.AllowedMentions.none())


@tx.command(name="ranks", description="Отметить роль как ранговую (снимается при долге)")
@app_commands.describe(role="Роль ранга", enabled="Да — ранговая, нет — убрать из списка")
async def cmd_tax_ranks(i: discord.Interaction, role: discord.Role, enabled: bool = True):
    cfg = bot.store.cfg(i.guild_id)
    ok, why = ann_decision(i.user, cfg, "tax_ranks")
    if not ok:
        return await say(i, why, ephemeral=True)
    t = cfg["tax"]
    if enabled and (not role.is_assignable() or role.id in (t["role1"], t["role2"])):
        return await say(i, "❌ Эту роль бот не сможет снимать, или она штрафная.", ephemeral=True)
    t["rank_roles"] = [x for x in t["rank_roles"] if x != role.id] + ([role.id] if enabled else [])
    bot.store.save()
    await audit(i.guild, cfg, i.user.id, "tax", f"Ранговая роль <@&{role.id}> {'добавлена' if enabled else 'убрана'}")
    await say(i, f"✅ Роль {role.mention} {'добавлена в ранговые' if enabled else 'убрана из ранговых'}.",
                                  ephemeral=True, allowed_mentions=discord.AllowedMentions.none())


@tx.command(name="access", description="Кто проверяет оплату и кто вносит вручную")
@app_commands.describe(action="Действие", target="Участник или роль", enabled="Да — выдать, нет — забрать")
@app_commands.choices(action=[app_commands.Choice(name=n, value=k) for k, n in TAX_ACTIONS.items()])
async def cmd_tax_access(i: discord.Interaction, action: app_commands.Choice[str],
                         target: Union[discord.Member, discord.Role], enabled: bool = True):
    cfg = bot.store.cfg(i.guild_id)
    ok, why = ann_decision(i.user, cfg, "tax_access")
    if not ok:
        return await say(i, why, ephemeral=True)
    acc = cfg["tax"]["access"][action.value]
    key = "roles" if isinstance(target, discord.Role) else "users"
    acc[key] = [x for x in acc[key] if x != target.id] + ([target.id] if enabled else [])
    bot.store.save()
    await audit(i.guild, cfg, i.user.id, "access",
                f"Налог, «{action.name}»: {'выдан' if enabled else 'забран'} доступ {target.mention}")
    await say(i, f"✅ «{action.name}»: {format_access(acc)}", ephemeral=True,
                                  allowed_mentions=discord.AllowedMentions.none())


# ── недели


def week_of(cfg: dict, day) -> tuple:
    """(первый, последний день) налоговой недели, в которую попадает дата."""
    start = day - timedelta(days=(day.weekday() - cfg["tax"]["week_start"]) % 7)
    return start, start + timedelta(days=6)


def fmt_week(cfg: dict, day) -> str:
    a, b = week_of(cfg, day)
    return f"{a:%d.%m}–{b:%d.%m.%Y}"


def tax_coverage(cfg: dict, uid: int, weeks: int, pending: int = 0) -> str:
    """Какие недели закроет оплата: сначала долг, затем ближайшая неоплаченная и следующие."""
    r = cfg["tax"]["members"].get(str(uid), {})
    cycle = datetime.fromisoformat(tax_cycle(cfg)).date()
    first = cycle + timedelta(days=7 * (r.get("prepaid", 0) + pending - r.get("debt", 0)))
    return f"{week_of(cfg, first)[0]:%d.%m.%Y} – {week_of(cfg, first + timedelta(days=7 * (weeks - 1)))[1]:%d.%m.%Y}"


def tax_paid_until(cfg: dict, uid: int):
    ahead = cfg["tax"]["members"].get(str(uid), {}).get("prepaid", 0)
    if not ahead:
        return None
    cycle = datetime.fromisoformat(tax_cycle(cfg)).date()
    return week_of(cfg, cycle + timedelta(days=7 * (ahead - 1)))[1]


# ── кнопки внутри карточки (Components V2)
def boxed(embed: discord.Embed, buttons: list, top: Optional[str] = None) -> discord.ui.LayoutView:
    """Превращает embed в карточку с кнопками внутри."""
    ui = discord.ui
    head = "\n".join(x for x in (f"## {embed.title}" if embed.title else "", embed.description or "") if x) or "\u200b"
    box = ui.Container(accent_colour=embed.colour)
    if embed.thumbnail.url:
        box.add_item(ui.Section(ui.TextDisplay(head), accessory=ui.Thumbnail(embed.thumbnail.url)))
    else:
        box.add_item(ui.TextDisplay(head))
    if embed.fields:
        box.add_item(ui.Separator())
        for f in embed.fields:
            box.add_item(ui.TextDisplay(f"**{f.name}**\n{f.value}".replace("\n\u200b", "")))
    if embed.image.url:
        box.add_item(ui.MediaGallery(discord.MediaGalleryItem(embed.image.url)))
    if buttons:
        box.add_item(ui.Separator())
        box.add_item(ui.ActionRow(*buttons))
    if embed.footer.text:
        box.add_item(ui.TextDisplay(f"-# {embed.footer.text}"))
    view = ui.LayoutView(timeout=None)
    if top:
        view.add_item(ui.TextDisplay(top))
    view.add_item(box)
    return view


TAX_MENU = {"pay": ("Оплатить налог", "💰", discord.ButtonStyle.success),
            "me": ("Мой налог", "📅", discord.ButtonStyle.primary),
            "fines": ("Мои штрафы", "💳", discord.ButtonStyle.secondary)}


class TaxMenuButton(discord.ui.DynamicItem[discord.ui.Button], template=r"taxmenu:(?P<act>pay|me|fines)"):
    def __init__(self, act: str):
        label, emoji, style = TAX_MENU[act]
        super().__init__(discord.ui.Button(label=label, emoji=emoji, style=style, custom_id=f"taxmenu:{act}"))
        self.act = act

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match, /):
        return cls(match["act"])

    async def callback(self, i: discord.Interaction):
        cfg = bot.store.cfg(i.guild_id)
        if self.act == "fines":
            embed, view = build_profile(i.guild, cfg, i.user.id, i.user, 0)
            return await say(i, embed=embed, view=view, ephemeral=True)
        if not cfg["tax"]["enabled"]:
            return await say(i, "ℹ️ Учёт налога не включён.", ephemeral=True)
        if self.act == "me":
            return await say(i, view=tax_card(cfg, i.user, i.guild_id), ephemeral=True,
                             allowed_mentions=discord.AllowedMentions.none())
        if not HAS_FILE_UPLOAD:
            return await say(i, f"ℹ️ Воспользуйтесь командой {cmd_mention('tax pay', i.guild_id)}.", ephemeral=True)
        await i.response.send_modal(TaxPayModal())


def tax_card(cfg: dict, member, guild_id: Optional[int] = None) -> discord.ui.LayoutView:
    return boxed(tax_embed(cfg, member, guild_id), [TaxMenuButton("pay")])


class TaxPayModal(discord.ui.Modal):
    def __init__(self, guild_id: Optional[int] = None):
        super().__init__(title="Оплата налога")
        self.guild_id = guild_id           # задан, когда окно открыто из личных сообщений
        self.weeks = discord.ui.Label(text="За сколько недель", component=discord.ui.TextInput(
            placeholder="Например: 1", max_length=3))
        self.proof = _file_label("Скриншот перевода", True)
        self.comment = _text_label("Комментарий", False, 300, "Необязательно")
        for x in (self.weeks, self.proof, self.comment):
            self.add_item(x)

    async def on_submit(self, i: discord.Interaction):
        raw = self.weeks.component.value.strip()
        if not (raw.isascii() and raw.isdigit() and 1 <= int(raw) <= 520):
            return await say(i, "❌ Число недель — целое от 1 до 520.", ephemeral=True)
        files = self.proof.component.values
        if not files:
            return await say(i, "❌ Приложите скриншот.", ephemeral=True)
        if self.guild_id:
            guild = bot.get_guild(self.guild_id)
            member = guild and await resolve_member(guild, i.user.id)
            if not member:
                return await say(i, "❌ Вас нет на этом сервере.", ephemeral=True)
            i = SimpleNamespace(guild=guild, guild_id=guild.id, user=member, response=i.response, followup=i.followup)
        await submit_tax(i, int(raw), files[0], self.comment.component.value or None)


def announcement_message(cfg: dict, st: Optional[dict], guild: discord.Guild) -> dict:
    """Аргументы отправки объявления: карточка с кнопками, а для очень длинных списков — обычный embed."""
    content, embed = build_announcement(cfg, st, guild)
    buttons = [TaxMenuButton("pay"), TaxMenuButton("me")] if cfg["tax"]["enabled"] else []
    if cfg["fines"]["announce_hint"]:
        buttons.append(TaxMenuButton("fines"))
    if len(embed) + len(content or "") <= 3800:
        return {"view": boxed(embed, buttons, content)}
    view = discord.ui.View(timeout=None)
    for b in buttons:
        view.add_item(b)
    return {"content": content, "embed": embed, "view": view}


# ── сводка налогового дня
def tax_report_embeds(cfg: dict, rep: dict) -> list:
    day = datetime.fromisoformat(rep["cycle"]).date()
    cash = lambda n: money(cfg, n)
    head = discord.Embed(title="📊 Сводка налогового дня", colour=discord.Colour.gold(),
                         description=f"**Неделя {fmt_week(cfg, day)}**")
    for name, value in (("👥 Плательщиков", rep["total"]), ("✅ Оплатили", len(rep["paid"])),
                        ("❌ Не оплатили", len(rep["unpaid"])), ("🧾 На проверке", len(rep["pending"])),
                        ("🏖 Освобождены", len(rep["exempt"])), ("🤝 Прощены", len(rep["forgiven"])),
                        ("💵 Должно было поступить", cash(rep["expected"])),
                        ("✅ Закрыто за неделю", cash(rep["covered"])),
                        ("📥 Принято оплат с прошлой сводки", cash(rep["income"])),
                        ("🔴 Общий долг", cash(sum(x[2] for x in rep["debtors"])))):
        head.add_field(name=name, value=str(value))
    sections = [
        ("🔴 Должники", [f"<@{u}> — {cash(owed)}" + (f" (№{lv})" if lv else " (на проверке)")
                        for u, lv, owed in rep["debtors"]]),
        ("✅ Оплатили эту неделю", [f"<@{u}>" for u in rep["paid"]]),
        ("📦 Оплатили наперёд", [f"<@{u}> — до {datetime.fromisoformat(d):%d.%m.%Y}" for u, d in rep["ahead"]]),
        ("🧾 Ждут проверки", [f"<@{u}>" for u in rep["pending"]]),
        ("🏖 Освобождены", [f"<@{u}>" for u in rep["exempt"]]),
        ("🤝 Прощены", [f"<@{u}>" for u in rep["forgiven"]]),
    ]
    embeds = [head]
    for title, rows in sections:
        chunks, text = [], ""
        for row in rows:
            if len(text) + len(row) > 1000:
                chunks.append(text)
                text = ""
            text += row + "\n"
        if text:
            chunks.append(text)
        for n, chunk in enumerate(chunks):
            name = f"{title}: {len(rows)}" if n == 0 else f"{title} (продолжение)"
            if len(embeds[-1].fields) >= 25 or len(embeds[-1]) + len(chunk) > 5500:
                embeds.append(discord.Embed(colour=discord.Colour.gold()))
            embeds[-1].add_field(name=name, value=chunk, inline=False)
    return embeds


async def tax_send_report(guild: discord.Guild, cfg: dict):
    t = cfg["tax"]
    ch = guild.get_channel(t["report_channel"] or t["channel"] or 0)
    if not ch or not t["report"]:
        return
    try:
        for e in tax_report_embeds(cfg, t["report"]):
            await ch.send(embed=style_section(e, guild.id, "tax"), allowed_mentions=discord.AllowedMentions.none())
    except discord.HTTPException:
        log.warning("Не удалось отправить сводку по налогу (guild %s)", guild.id)


@tx.command(name="report", description="Сводка последнего налогового дня")
async def cmd_tax_report(i: discord.Interaction):
    cfg = bot.store.cfg(i.guild_id)
    if not (tax_ok(i.user, cfg, "review") or tax_ok(i.user, cfg, "manage")):
        return await say(i, tax_deny(cfg, "review"), ephemeral=True)
    if not cfg["tax"]["report"]:
        return await say(i, "ℹ️ Сводки ещё нет: она появится после первого объявления.", ephemeral=True)
    await i.response.defer(ephemeral=True)
    for e in tax_report_embeds(cfg, cfg["tax"]["report"]):
        await follow(i, embed=style_section(e, i.guild_id, "tax"), ephemeral=True,
                     allowed_mentions=discord.AllowedMentions.none())


# ───────────────────────────── цвета и баннеры (/style) ─────────────────────────────
STYLE_NAMES = {"success": "Успех", "error": "Отказ и ошибка", "warning": "Предупреждение", "info": "Обычное сообщение",
               "tax": "Налог", "fines": "Штрафы", "family": "Семья",
               "ideas": "Предложения"}
STYLE_SECTIONS = ("tax", "fines", "family", "ideas")     # разделы, у которых может быть баннер


def style_colour(guild_id: Optional[int], kind: str, default: discord.Colour) -> discord.Colour:
    value = bot.store.cfg(guild_id)["style"]["colours"].get(kind) if guild_id else None
    return discord.Colour(int(value, 16)) if value else default


def style_section(embed: discord.Embed, guild_id: Optional[int], kind: str, recolour: bool = True) -> discord.Embed:
    """Оформление раздела. recolour=False — цвет несёт смысл (статус), меняется только баннер."""
    if not guild_id:
        return embed
    if recolour:
        embed.colour = style_colour(guild_id, kind, embed.colour)
    url = bot.store.cfg(guild_id)["style"]["banners"].get(kind)
    if url:
        embed.set_image(url=url)
    return embed


sg = app_commands.Group(name="style", description="Цвета и баннеры сообщений бота", guild_only=True)


async def style_gate(i: discord.Interaction) -> Optional[dict]:
    cfg = bot.store.cfg(i.guild_id)
    ok, why = ann_decision(i.user, cfg, "style")
    if not ok:
        await say(i, why, ephemeral=True)
        return None
    return cfg


@sg.command(name="color", description="Цвет полосы для типа сообщений")
@app_commands.describe(kind="Тип сообщений", colour="HEX, например #E74C3C (пусто — стандартный)")
@app_commands.choices(kind=[app_commands.Choice(name=n, value=k) for k, n in STYLE_NAMES.items()])
async def cmd_style_color(i: discord.Interaction, kind: app_commands.Choice[str], colour: Optional[str] = None):
    if (cfg := await style_gate(i)) is None:
        return
    value = (colour or "").strip().lstrip("#").upper()
    if value and not re.fullmatch(r"[0-9A-F]{6}", value):
        return await say(i, "❌ Цвет — шесть символов HEX, например `#E74C3C`.", ephemeral=True)
    if value:
        cfg["style"]["colours"][kind.value] = value
    else:
        cfg["style"]["colours"].pop(kind.value, None)
    bot.store.save()
    await audit(i.guild, cfg, i.user.id, "settings", f"Цвет «{kind.name}»: {'#' + value if value else 'стандартный'}")
    e = discord.Embed(description=f"✅ Цвет «{kind.name}»: {'#' + value if value else 'стандартный'}.",
                      colour=style_colour(i.guild_id, kind.value, discord.Colour.blurple()))
    await say(i, embed=e, ephemeral=True)


@sg.command(name="banner", description="Картинка внизу карточек раздела")
@app_commands.describe(section="Раздел", url="Постоянная прямая ссылка https:// на картинку (пусто — убрать)")
@app_commands.choices(section=[app_commands.Choice(name=STYLE_NAMES[k], value=k) for k in STYLE_SECTIONS])
async def cmd_style_banner(i: discord.Interaction, section: app_commands.Choice[str], url: Optional[str] = None):
    if (cfg := await style_gate(i)) is None:
        return
    url = (url or "").strip()
    if url and (not re.fullmatch(r"https://\S{4,500}", url)
                or re.match(r"https://(cdn|media)\.discordapp\.(com|net)/", url)):
        return await say(i, "❌ Нужна прямая ссылка `https://` на картинку. Ссылки на вложения Discord не подходят: "
                            "они перестают работать примерно через сутки.", ephemeral=True)
    if url:
        cfg["style"]["banners"][section.value] = url
    else:
        cfg["style"]["banners"].pop(section.value, None)
    bot.store.save()
    await audit(i.guild, cfg, i.user.id, "settings", f"Баннер «{section.name}» {'задан' if url else 'убран'}")
    e = discord.Embed(description=f"✅ Баннер «{section.name}» {'задан. Так он выглядит:' if url else 'убран.'}",
                      colour=discord.Colour.blurple())
    if url:
        e.set_image(url=url)
    await say(i, embed=e, ephemeral=True)


@sg.command(name="show", description="Текущие цвета и баннеры")
async def cmd_style_show(i: discord.Interaction):
    if (cfg := await style_gate(i)) is None:
        return
    s = cfg["style"]
    lines = [f"**{n}:** {'#' + s['colours'][k] if k in s['colours'] else 'стандартный цвет'}"
             + (f" · [баннер]({s['banners'][k]})" if k in s["banners"] else "") for k, n in STYLE_NAMES.items()]
    await say(i, embed=discord.Embed(title="🎨 Оформление", description="\n".join(lines),
                                     colour=discord.Colour.blurple()), ephemeral=True)


@sg.command(name="reset", description="Вернуть стандартные цвета и убрать баннеры")
async def cmd_style_reset(i: discord.Interaction):
    if (cfg := await style_gate(i)) is None:
        return
    cfg["style"] = {"colours": {}, "banners": {}}
    bot.store.save()
    await audit(i.guild, cfg, i.user.id, "settings", "Оформление сброшено")
    await say(i, "✅ Вернул стандартное оформление.", ephemeral=True)


# ───────────────────────────── предложения (/suggest) ─────────────────────────────
IDEA_STATUS = {"new": ("🆕", "Новое", discord.Colour.blurple()),
               "work": ("🛠", "В работе", discord.Colour.from_rgb(250, 166, 26)),
               "ok": ("✅", "Принято", discord.Colour.from_rgb(67, 181, 129)),
               "no": ("✖️", "Отклонено", discord.Colour.from_rgb(237, 66, 69))}
IDEA_BUTTONS = {"work": ("В работу", "🛠", discord.ButtonStyle.primary),
                "ok": ("Принять", "✅", discord.ButtonStyle.success),
                "no": ("Отклонить", "✖️", discord.ButtonStyle.danger),
                "reply": ("Ответить", "💬", discord.ButtonStyle.secondary)}
IDEA_MAX_FILES = 5
IDEA_MAX_CLOSED = 300


def idea_ok(member: discord.Member, cfg: dict) -> bool:
    if privileged(member, cfg):
        return True
    explicit = in_access(member, cfg["ideas"]["access"])
    if frozen(cfg):
        return explicit
    return member.guild_permissions.administrator or explicit


def idea_deny(cfg: dict) -> str:
    return f"🚫 У вас нет доступа к рассмотрению предложений.{freeze_hint(cfg)}"


def idea_wait(cfg: dict, uid: int) -> int:
    """Сколько секунд осталось до следующего предложения."""
    last = max((x["ts"] for x in cfg["ideas"]["items"].values() if x["user"] == uid), default=0)
    return max(0, int(last + cfg["ideas"]["cooldown"] * 60 - time.time()))


def idea_embed(cfg: dict, gid: int, n, x: dict) -> discord.Embed:
    emoji, name, colour = IDEA_STATUS[x["status"]]
    e = discord.Embed(title=f"💡 Предложение №{n} · {x['title']}"[:256], description=x["text"][:4000],
                      colour=style_colour(gid, "ideas", colour) if x["status"] == "new" else colour)
    e.add_field(name="👤 Автор", value="🕶 Анонимно" if x["anonymous"] else f"<@{x['user']}>")
    e.add_field(name="📌 Статус", value=f"{emoji} {name}")
    e.add_field(name="🗓 Отправлено", value=f"<t:{x['ts']}:R>")
    if x["link"]:
        e.add_field(name="🔗 Ссылка", value=x["link"], inline=False)
    for a in x["answers"][-3:]:
        e.add_field(name="💬 Ответ", value=f"<@{a['by']}>: {a['text'] or name}"[:1024], inline=False)
    return style_section(e, gid, "ideas", recolour=False)


def idea_view(n, status: str) -> discord.ui.View:
    view = discord.ui.View(timeout=None)
    for act in (("work", "ok", "no", "reply") if status in ("new", "work") else ("reply",)):
        if not (act == "work" and status == "work"):
            view.add_item(IdeaButton(act, int(n)))
    return view


async def idea_files(attachments: list, limit: int) -> list:
    """Скачивает вложения. Бросает ValueError, если бот не сможет переслать их одним сообщением."""
    if sum(a.size for a in attachments) > limit:
        raise ValueError(f"Файлы больше {limit // (1024 * 1024)} МБ в сумме: бот не сможет их переслать. "
                         "Для большого видео укажите ссылку.")
    return [await a.to_file(spoiler=a.is_spoiler()) for a in attachments]


class IdeaModal(discord.ui.Modal):
    def __init__(self, anonymous: bool):
        super().__init__(title="Анонимное предложение" if anonymous else "Новое предложение")
        self.anonymous = anonymous
        ui = discord.ui
        self.subject = ui.Label(text="Тема", component=ui.TextInput(max_length=100))
        self.body = ui.Label(text="Что предлагаете", component=ui.TextInput(
            style=discord.TextStyle.paragraph, max_length=3000))
        self.files = ui.Label(text="Файлы", description="Фото, видео или другие файлы, до 5 штук",
                              component=ui.FileUpload(required=False, min_values=0, max_values=IDEA_MAX_FILES))
        self.link = ui.Label(text="Ссылка", description="Например, на большое видео",
                             component=ui.TextInput(required=False, max_length=400))
        for x in (self.subject, self.body, self.files, self.link):
            self.add_item(x)

    async def on_submit(self, i: discord.Interaction):
        cfg = bot.store.cfg(i.guild_id)
        data = cfg["ideas"]
        ch = i.guild.get_channel(data["channel"] or 0)
        link = self.link.component.value.strip()
        error = None
        if ch is None:
            error = "ℹ️ Приём предложений пока не настроен."
        elif self.anonymous and not data["anonymous"]:
            error = "🚫 Анонимные предложения отключены."
        elif idea_wait(cfg, i.user.id):
            error = f"⏳ Следующее предложение можно отправить через {idea_wait(cfg, i.user.id) // 60 + 1} мин."
        elif link and not re.fullmatch(r"https?://\S+", link):
            error = "❌ Ссылка должна начинаться с `http://` или `https://`."
        if error:
            return await say(i, error, ephemeral=True)
        await i.response.defer(ephemeral=True)
        try:
            files = await idea_files(list(self.files.component.values), i.guild.filesize_limit)
        except ValueError as ex:
            return await follow(i, f"❌ {ex}", ephemeral=True)
        except discord.HTTPException:
            return await follow(i, "❌ Не удалось прочитать файлы, попробуйте ещё раз.", ephemeral=True)
        n = data["next_id"]
        data["next_id"] += 1
        x = {"user": i.user.id, "anonymous": self.anonymous, "title": self.subject.component.value,
             "text": self.body.component.value, "link": link, "status": "new", "ts": int(time.time()), "answers": []}
        data["items"][str(n)] = x          # сразу, чтобы пауза действовала на параллельные отправки
        try:
            msg = await ch.send(embed=idea_embed(cfg, i.guild_id, n, x), files=files, view=idea_view(n, "new"),
                                allowed_mentions=discord.AllowedMentions.none())
        except discord.HTTPException as ex:
            del data["items"][str(n)]
            return await follow(i, f"❌ Не удалось отправить: {ex}", ephemeral=True)
        x.update(channel_id=ch.id, message_id=msg.id)
        closed = [k for k, v in data["items"].items() if v["status"] in ("ok", "no")]
        for k in closed[:-IDEA_MAX_CLOSED]:
            del data["items"][k]
        bot.store.save()
        await follow(i, f"✅ Предложение №{n} отправлено. Ответ придёт вам в личные сообщения.", ephemeral=True)


class IdeaAnswerModal(discord.ui.Modal):
    def __init__(self, act: str, n: int):
        super().__init__(title=f"{IDEA_BUTTONS[act][0]}: №{n}")
        self.act, self.n = act, n
        ui = discord.ui
        self.body = ui.Label(text="Ответ автору", component=ui.TextInput(
            style=discord.TextStyle.paragraph, required=act in ("no", "reply"), max_length=900))
        self.files = ui.Label(text="Файлы к ответу", component=ui.FileUpload(
            required=False, min_values=0, max_values=IDEA_MAX_FILES))
        self.add_item(self.body)
        self.add_item(self.files)

    async def on_submit(self, i: discord.Interaction):
        cfg = bot.store.cfg(i.guild_id)
        x = cfg["ideas"]["items"].get(str(self.n))
        if (error := idea_check(i, cfg, x, self.act)):
            return await say(i, error, ephemeral=True)
        await i.response.defer(ephemeral=True)
        text = self.body.component.value.strip()
        attachments = list(self.files.component.values)
        try:
            files = await idea_files(attachments, i.guild.filesize_limit)
        except (ValueError, discord.HTTPException) as ex:
            return await follow(i, f"❌ {ex}", ephemeral=True)
        if (error := idea_check(i, cfg, x, self.act)):     # пока качали файлы, решение мог принять другой
            return await follow(i, error, ephemeral=True)
        if self.act != "reply":
            x["status"] = self.act
        x["answers"].append({"by": i.user.id, "text": text, "ts": int(time.time())})
        bot.store.save()
        emoji, name, colour = IDEA_STATUS[x["status"]]
        note = discord.Embed(title=f"{emoji} Ответ на предложение №{self.n}", colour=colour,
                             description=f"**{x['title']}**\n\n{text or 'Статус изменён.'}")
        note.add_field(name="📌 Статус", value=name)
        note.set_footer(text=f"Сервер «{i.guild.name}»")
        sent = False
        member = await resolve_member(i.guild, x["user"])
        if member:
            try:
                await member.send(embed=note, files=files)
                sent = True
            except discord.HTTPException:
                pass
        try:
            ch = i.guild.get_channel(x["channel_id"])
            if ch:
                await ch.get_partial_message(x["message_id"]).edit(
                    embed=idea_embed(cfg, i.guild_id, self.n, x), view=idea_view(self.n, x["status"]))
        except discord.HTTPException:
            log.warning("Не удалось обновить предложение №%s (guild %s)", self.n, i.guild.id)
        await audit(i.guild, cfg, i.user.id, "ideas", f"Предложение №{self.n}: {IDEA_BUTTONS[self.act][0].lower()}")
        await follow(i, "✅ Ответ доставлен в личные сообщения." if sent else
                     "⚠️ Ответ сохранён, но личные сообщения автора закрыты. Он увидит его в `/suggest my`."
                     + (" Файлы не доставлены." if attachments else ""), ephemeral=True)


def idea_check(i: discord.Interaction, cfg: dict, x: Optional[dict], act: str) -> Optional[str]:
    if not idea_ok(i.user, cfg):
        return idea_deny(cfg)
    if not x:
        return "ℹ️ Предложение не найдено."
    if act != "reply" and x["status"] in ("ok", "no"):
        return "ℹ️ Решение по этому предложению уже принято."
    if x["user"] == i.user.id and not privileged(i.user, cfg):
        return "🚫 Своё предложение рассматривать нельзя."
    return None


class IdeaButton(discord.ui.DynamicItem[discord.ui.Button], template=r"idea:(?P<act>work|ok|no|reply):(?P<n>\d+)"):
    def __init__(self, act: str, n: int):
        label, emoji, style = IDEA_BUTTONS[act]
        super().__init__(discord.ui.Button(label=label, emoji=emoji, style=style, custom_id=f"idea:{act}:{n}"))
        self.act, self.n = act, n

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match, /):
        return cls(match["act"], int(match["n"]))

    async def callback(self, i: discord.Interaction):
        cfg = bot.store.cfg(i.guild_id)
        if (error := idea_check(i, cfg, cfg["ideas"]["items"].get(str(self.n)), self.act)):
            return await say(i, error, ephemeral=True)
        await i.response.send_modal(IdeaAnswerModal(self.act, self.n))


async def idea_open(i: discord.Interaction, anonymous: bool = False):
    cfg = bot.store.cfg(i.guild_id)
    if not cfg["ideas"]["channel"]:
        return await say(i, "ℹ️ Приём предложений пока не настроен.", ephemeral=True)
    if anonymous and not cfg["ideas"]["anonymous"]:
        return await say(i, "🚫 Анонимные предложения отключены.", ephemeral=True)
    if (left := idea_wait(cfg, i.user.id)):
        return await say(i, f"⏳ Следующее предложение можно отправить через {left // 60 + 1} мин.", ephemeral=True)
    if not HAS_FILE_UPLOAD:
        return await say(i, "❌ На хостинге старая версия discord.py, нужна 2.6 или новее.", ephemeral=True)
    await i.response.send_modal(IdeaModal(anonymous))


class IdeaOpenButton(discord.ui.DynamicItem[discord.ui.Button], template=r"ideaopen"):
    def __init__(self):
        super().__init__(discord.ui.Button(label="Предложить идею", emoji="💡",
                                           style=discord.ButtonStyle.success, custom_id="ideaopen"))

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match, /):
        return cls()

    async def callback(self, i: discord.Interaction):
        await idea_open(i)


ig = app_commands.Group(name="suggest", description="Предложения: отправка, рассмотрение, ответы", guild_only=True)


@ig.command(name="new", description="Отправить предложение (можно с файлами)")
@app_commands.describe(anonymous="Скрыть ваше имя от рассматривающих")
async def cmd_idea_new(i: discord.Interaction, anonymous: bool = False):
    await idea_open(i, anonymous)


@ig.command(name="my", description="Мои предложения и ответы на них")
async def cmd_idea_my(i: discord.Interaction):
    cfg = bot.store.cfg(i.guild_id)
    mine = [(n, x) for n, x in cfg["ideas"]["items"].items() if x["user"] == i.user.id]
    e = discord.Embed(title="💡 Мои предложения", colour=discord.Colour.blurple(),
                      description=None if mine else f"Пока нет. Отправить: {cmd_mention('suggest new', i.guild_id)}")
    for n, x in mine[-8:][::-1]:
        emoji, name, _ = IDEA_STATUS[x["status"]]
        answer = x["answers"][-1]["text"] if x["answers"] else ""
        e.add_field(name=f"{emoji} №{n} · {x['title']}"[:256],
                    value=f"{name}" + (f"\n💬 {answer[:500]}" if answer else ""), inline=False)
    await say(i, embed=e, ephemeral=True)


@ig.command(name="list", description="Открытые предложения (для рассматривающих)")
async def cmd_idea_list(i: discord.Interaction):
    cfg = bot.store.cfg(i.guild_id)
    if not idea_ok(i.user, cfg):
        return await say(i, idea_deny(cfg), ephemeral=True)
    rows = [f"{IDEA_STATUS[x['status']][0]} [№{n} · {x['title'][:60]}](https://discord.com/channels/{i.guild_id}/"
            f"{x['channel_id']}/{x['message_id']})" for n, x in cfg["ideas"]["items"].items()
            if x["status"] in ("new", "work") and x.get("message_id")]
    text = ""
    for k, row in enumerate(rows):
        if len(text) + len(row) > 3900:
            text += f"…и ещё {len(rows) - k}"
            break
        text += row + "\n"
    await say(i, embed=discord.Embed(title=f"📋 Открытые предложения: {len(rows)}", description=text or "Всё разобрано 🎉",
                                     colour=discord.Colour.blurple()), ephemeral=True)


@ig.command(name="panel", description="Опубликовать карточку с кнопкой «Предложить идею»")
async def cmd_idea_panel(i: discord.Interaction):
    cfg = bot.store.cfg(i.guild_id)
    ok, why = ann_decision(i.user, cfg, "suggest_panel")
    if not ok:
        return await say(i, why, ephemeral=True)
    e = discord.Embed(title="💡 Есть идея?", colour=style_colour(i.guild_id, "ideas", discord.Colour.blurple()),
                      description="Нажмите кнопку, опишите предложение и приложите файлы. "
                                  "Ответ придёт вам в личные сообщения.\n"
                                  f"Анонимно: {cmd_mention('suggest new', i.guild_id)} с параметром `anonymous`."
                      if cfg["ideas"]["anonymous"] else
                      "Нажмите кнопку, опишите предложение и приложите файлы. Ответ придёт вам в личные сообщения.")
    try:
        await i.channel.send(view=boxed(style_section(e, i.guild_id, "ideas", recolour=False), [IdeaOpenButton()]))
    except discord.HTTPException:
        return await say(i, "❌ Не удалось отправить сообщение в этот канал: проверьте права бота.", ephemeral=True)
    await say(i, "✅ Панель опубликована.", ephemeral=True)


@ig.command(name="settings", description="Настройки предложений (без параметров — показать)")
@app_commands.describe(channel="Куда приходят предложения", anonymous="Разрешить анонимные",
                       cooldown="Пауза между предложениями одного участника, минут")
async def cmd_idea_settings(i: discord.Interaction, channel: Optional[discord.TextChannel] = None,
                            anonymous: Optional[bool] = None,
                            cooldown: Optional[app_commands.Range[int, 0, 10080]] = None):
    cfg = bot.store.cfg(i.guild_id)
    ok, why = ann_decision(i.user, cfg, "suggest_settings")
    if not ok:
        return await say(i, why, ephemeral=True)
    data = cfg["ideas"]
    new = {"channel": channel and channel.id, "anonymous": anonymous, "cooldown": cooldown}
    changed = {k: v for k, v in new.items() if v is not None}
    if changed:
        data.update(changed)
        bot.store.save()
        await audit(i.guild, cfg, i.user.id, "ideas", "Изменены настройки предложений")
    await say(i, embed=discord.Embed(title="💡 Настройки предложений", colour=discord.Colour.blurple(), description=(
        f"**Канал:** {'<#%d>' % data['channel'] if data['channel'] else 'не задан'}\n"
        f"**Анонимные:** {'разрешены' if data['anonymous'] else 'запрещены'}\n"
        f"**Пауза:** {data['cooldown']} мин.\n**Рассматривают:** {format_access(data['access'])}")),
        ephemeral=True, allowed_mentions=discord.AllowedMentions.none())


@ig.command(name="access", description="Кто рассматривает предложения")
@app_commands.describe(target="Участник или роль", enabled="Да — выдать, нет — забрать")
async def cmd_idea_access(i: discord.Interaction, target: Union[discord.Member, discord.Role], enabled: bool = True):
    cfg = bot.store.cfg(i.guild_id)
    ok, why = ann_decision(i.user, cfg, "suggest_access")
    if not ok:
        return await say(i, why, ephemeral=True)
    acc = cfg["ideas"]["access"]
    key = "roles" if isinstance(target, discord.Role) else "users"
    acc[key] = [x for x in acc[key] if x != target.id] + ([target.id] if enabled else [])
    bot.store.save()
    await audit(i.guild, cfg, i.user.id, "access",
                f"Предложения: {'выдан' if enabled else 'забран'} доступ {target.mention}")
    await say(i, f"✅ Рассматривают: {format_access(acc)}", ephemeral=True,
              allowed_mentions=discord.AllowedMentions.none())


# ───────────────────────────── приветствие на новом сервере ─────────────────────────────
WELCOME_SECTIONS = [
    ("📣 Объявления", "Сбор списков и отправка по расписанию", ("ann schedule", "ann status")),
    ("💰 Налог", "Оплата по неделям, предоплата, долги", ("tax pay", "tax me")),
    ("💳 Штрафы", "Выписка, оплата с фото, обжалование", ("fines profile", "fines issue")),
    ("📚 Составы", "Списки участников с автообновлением", ("roster create", "roster list")),
    ("💞 Семья", "Браки, друзья, подарки и древо", ("family profile", "family marry")),
    ("💡 Предложения", "Идеи с файлами и ответ в личные сообщения", ("suggest new", "suggest my")),
    ("🛡 Порядок", "Заморозка настроек и журнал действий", ("freeze status", "audit recent")),
]
WELCOME_STEPS = (("setup", "каналы, расписание, налог и доступы"), ("tax live", "карточка налоговой недели"),
                 ("help", "всё остальное, по категориям"))


def welcome_embed(guild: discord.Guild) -> discord.Embed:
    gid = guild.id
    e = discord.Embed(
        title="👋 Всем привет! Я на сервере",
        description="Помогаю вести семью: объявления, налог, штрафы, составы и не только. "
                    "Нажмите на команду, и она появится в строке ввода.",
        colour=discord.Colour.from_rgb(88, 101, 242))
    if bot.user:
        e.set_thumbnail(url=bot.user.display_avatar.url)
    for name, about, paths in WELCOME_SECTIONS:
        e.add_field(name=name, value=f"{about}\n" + " · ".join(cmd_mention(p, gid) for p in paths), inline=False)
    e.add_field(name="🚀 С чего начать (для администраторов)",
                value="\n".join(f"**{n}.** {cmd_mention(p, gid)} — {t}" for n, (p, t) in enumerate(WELCOME_STEPS, 1)),
                inline=False)
    return e


class WelcomeHelpButton(discord.ui.DynamicItem[discord.ui.Button], template=r"welcome:help"):
    def __init__(self):
        super().__init__(discord.ui.Button(label="Все команды", emoji="📖", style=discord.ButtonStyle.primary,
                                           custom_id="welcome:help"))

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match, /):
        return cls()

    async def callback(self, i: discord.Interaction):
        embed, view = build_help(i.user, bot.store.cfg(i.guild_id), "overview", 0)
        await say(i, embed=embed, view=view, ephemeral=True)


def welcome_channel(guild: discord.Guild):
    """Системный канал сервера, а если писать туда нельзя — первый доступный текстовый."""
    for ch in [guild.system_channel] + list(guild.text_channels):
        if ch is None:
            continue
        p = ch.permissions_for(guild.me)
        if p.view_channel and p.send_messages and p.embed_links:
            return ch
    return None


async def send_welcome(guild: discord.Guild):
    ch = welcome_channel(guild)
    if ch is None:
        return log.info("Некуда отправить приветствие на «%s»: нет прав ни в одном канале", guild.name)
    try:
        await ch.send(view=boxed(welcome_embed(guild), [WelcomeHelpButton()]),
                      allowed_mentions=discord.AllowedMentions.none())
    except discord.HTTPException as ex:
        log.warning("Не удалось отправить приветствие на «%s»: %s", guild.name, ex)


@cg.command(name="welcome", description="Посмотреть приветствие, которое бот пишет на новом сервере")
async def cmd_c_welcome(i: discord.Interaction):
    await say(i, view=boxed(welcome_embed(i.guild), [WelcomeHelpButton()]), ephemeral=True,
              allowed_mentions=discord.AllowedMentions.none())


# ───────────────────────────── личное напоминание о налоге ─────────────────────────────
class TaxDMButton(discord.ui.DynamicItem[discord.ui.Button], template=r"taxdm:(?P<gid>\d+)"):
    """Кнопка «Оплатить» в личных сообщениях: сервер берётся из самой кнопки."""
    def __init__(self, gid: int):
        super().__init__(discord.ui.Button(label="Оплатить налог", emoji="💰", style=discord.ButtonStyle.success,
                                           custom_id=f"taxdm:{gid}"))
        self.gid = gid

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match, /):
        return cls(int(match["gid"]))

    async def callback(self, i: discord.Interaction):
        guild = bot.get_guild(self.gid)
        if not guild or not bot.store.cfg(self.gid)["tax"]["enabled"]:
            return await say(i, "ℹ️ Учёт налога на этом сервере сейчас недоступен.", ephemeral=True)
        if not HAS_FILE_UPLOAD:
            return await say(i, "ℹ️ Оплатите на сервере командой `/tax pay`.", ephemeral=True)
        await i.response.send_modal(TaxPayModal(self.gid))


async def tax_dm_remind(guild: discord.Guild, cfg: dict) -> int:
    """За заданное число часов до объявления пишет тем, кто не оплатил. Один раз на неделю."""
    t = cfg["tax"]
    if not (t["enabled"] and t["remind_hours"]):
        return 0
    nxt = upcoming(cfg)
    cycle = nxt.date().isoformat()
    if t["dm_cycle"] == cycle or t["last_cycle"] == cycle:
        return 0
    if datetime.now(ZoneInfo(cfg["tz"])) < nxt - timedelta(hours=t["remind_hours"]):
        return 0
    t["dm_cycle"] = cycle             # отмечаем до отправки, чтобы не писать дважды
    bot.store.save()
    sent = 0
    for uid in tax_payers(guild, cfg):
        level = tax_shortfall(cfg, uid, cycle)
        if not level or uid in cfg["fines"]["dm_off"]:
            continue
        member = await resolve_member(guild, uid)
        if member is None or member.bot:
            continue
        debt = t["members"].get(str(uid), {}).get("debt", 0)
        weeks = max(1, debt + 1 - tax_pending(cfg, uid))
        e = discord.Embed(
            title="⏰ Напоминание о налоге", colour=style_colour(guild.id, "tax", discord.Colour.gold()),
            description=(f"Налог за неделю **{fmt_week(cfg, nxt.date())}** ещё не оплачен.\n"
                         f"**К оплате:** {money(cfg, weeks * t['amount'])}\n"
                         f"**Успеть до:** <t:{int(nxt.timestamp())}:f> (<t:{int(nxt.timestamp())}:R>)"))
        e.set_footer(text=f"Сервер «{guild.name}» · отключить личные уведомления: /fines notify")
        view = discord.ui.View(timeout=None)
        view.add_item(TaxDMButton(guild.id))
        try:
            await member.send(embed=e, view=view)
            sent += 1
        except discord.HTTPException:
            pass
    if sent:
        await audit(guild, cfg, 0, "tax", f"Напоминание о налоге отправлено в личные сообщения: {sent}")
    return sent


@tasks.loop(minutes=1)
async def tax_watch():
    for gid in list(bot.store.data):
        guild = bot.get_guild(int(gid))
        if guild:
            try:
                await tax_dm_remind(guild, bot.store.cfg(guild.id))
            except Exception:
                log.exception("Напоминание о налоге не отправлено (guild %s)", gid)
            try:                  # отдельно: сбой напоминания не должен останавливать карточку
                await live_update(guild, bot.store.cfg(guild.id))
            except Exception:
                log.exception("Живая карточка не обновлена (guild %s)", gid)


@tax_watch.before_loop
async def before_tax_watch():
    await bot.wait_until_ready()


# ───────────────────────────── кабинет лидера (/dashboard) ─────────────────────────────
DASH_BUTTONS = {"tax": ("Налог", "💰"), "report": ("Сводка", "📊"), "fines": ("Штрафы", "💳"),
                "ideas": ("Предложения", "💡"), "refresh": ("Обновить", "🔄")}


def dash_sections(member: discord.Member, cfg: dict) -> list:
    out = []
    if cfg["tax"]["enabled"] and (tax_ok(member, cfg, "review") or tax_ok(member, cfg, "manage")):
        out.append("tax")
    if fines_ok(member, cfg, "review"):
        out.append("fines")
    if idea_ok(member, cfg):
        out.append("ideas")
    return out


def dashboard(guild: discord.Guild, cfg: dict, member: discord.Member) -> tuple:
    sections = dash_sections(member, cfg)
    e = discord.Embed(title="🎛 Кабинет лидера", colour=discord.Colour.from_rgb(88, 101, 242),
                      timestamp=discord.utils.utcnow())
    if guild.icon:
        e.set_thumbnail(url=guild.icon.url)
    nxt = upcoming(cfg)
    e.description = f"📣 Ближайшее объявление: <t:{int(nxt.timestamp())}:f> (<t:{int(nxt.timestamp())}:R>)"
    if "tax" in sections:
        cycle = tax_cycle(cfg)
        levels = [tax_shortfall(cfg, u, cycle) for u in tax_payers(guild, cfg)]
        debt = sum(r.get("debt", 0) for r in cfg["tax"]["members"].values()) * cfg["tax"]["amount"]
        waiting = sum(1 for q in cfg["tax"]["requests"].values() if q["status"] == "pending")
        e.add_field(name="💰 Налог", value=(f"Не оплатили: **{sum(1 for x in levels if x)}** из {len(levels)}\n"
                                           f"Заявок на проверке: **{waiting}**\nОбщий долг: **{money(cfg, debt)}**"))
    if "fines" in sections:
        items = list(cfg["fines"]["items"].values())
        count = lambda s: sum(1 for f in items if f["status"] == s)
        e.add_field(name="💳 Штрафы", value=(f"Ждут решения: **{count('pending') + count('payment') + count('appeal')}**\n"
                                            f"К оплате: **{count('active')}**\n"
                                            f"Просрочено: **{sum(1 for f in items if is_overdue(f))}**"))
    if "ideas" in sections:
        ideas = [x["status"] for x in cfg["ideas"]["items"].values()]
        e.add_field(name="💡 Предложения", value=f"Новых: **{ideas.count('new')}**\nВ работе: **{ideas.count('work')}**")
    acts = [s for s in sections]
    if "tax" in acts:
        acts.insert(1, "report")
    view = discord.ui.View(timeout=None)
    for act in acts + ["refresh"]:
        view.add_item(DashButton(act))
    return e, view


class DashButton(discord.ui.DynamicItem[discord.ui.Button], template=r"dash:(?P<act>tax|report|fines|ideas|refresh)"):
    def __init__(self, act: str):
        label, emoji = DASH_BUTTONS[act]
        super().__init__(discord.ui.Button(label=label, emoji=emoji, custom_id=f"dash:{act}",
                                           style=discord.ButtonStyle.secondary))
        self.act = act

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match, /):
        return cls(match["act"])

    async def callback(self, i: discord.Interaction):
        cfg = bot.store.cfg(i.guild_id)
        if not dash_sections(i.user, cfg):
            return await say(i, "🚫 У вас нет доступа к кабинету лидера.", ephemeral=True)
        if self.act == "refresh":
            embed, view = dashboard(i.guild, cfg, i.user)
            return await redraw(i, embed=embed, view=view)
        # каждая команда сама проверяет права
        command = {"tax": cmd_tax_list, "report": cmd_tax_report, "fines": cmd_f_queue, "ideas": cmd_idea_list}
        await command[self.act].callback(i)


@bot.tree.command(name="dashboard", description="Кабинет лидера: налог, штрафы и предложения в одной карточке")
@app_commands.guild_only()
async def cmd_dashboard(i: discord.Interaction):
    cfg = bot.store.cfg(i.guild_id)
    if not dash_sections(i.user, cfg):
        return await say(i, "🚫 У вас нет доступа к кабинету лидера: он для тех, кто проверяет налог, штрафы "
                            "или предложения.", ephemeral=True)
    embed, view = dashboard(i.guild, cfg, i.user)
    await say(i, embed=embed, view=view, ephemeral=True)


@cg.command(name="backup", description="Сохранить копию данных на GitHub сейчас")
async def cmd_c_backup(i: discord.Interaction):
    if not backup_enabled():
        return await say(i, "ℹ️ Копии не настроены: задайте на хостинге `GITHUB_TOKEN` и `GITHUB_BACKUP_REPO`.",
                         ephemeral=True)
    await i.response.defer(ephemeral=True)
    bot.store.save()
    result = await run_backup(force=True)
    when = f"\nПоследнее успешное сохранение: <t:{backup_state['at']}:R>" if backup_state["at"] else ""
    await follow(i, f"{'❌' if result.startswith('ошибка') else '✅'} Резервная копия: {result}.{when}", ephemeral=True)


# ───────────────────────────── мастер настройки (/setup) ─────────────────────────────
SETUP_PAGES = {
    "channels": ("📣 Каналы", "Куда отправлять объявление, сбор, журнал и заявки по штрафам"),
    "schedule": ("🗓 Расписание", "День и время объявления, напоминания"),
    "tax": ("💰 Налог: основное", "Кто платит и куда приходят заявки"),
    "roles": ("🎖 Налог: роли", "Штрафные и ранговые роли"),
    "other": ("⚙️ Прочее", "Неделя, предложения и переключатели"),
    "access": ("🔑 Доступы: налог и идеи", "Кто проверяет оплату и предложения"),
    "fines": ("🔑 Доступы: штрафы", "Кто выписывает и рассматривает"),
}


def setup_checklist(cfg: dict) -> list:
    """[(готово, пункт)] — что нужно для работы бота."""
    t = cfg["tax"]
    out = [(bool(cfg["announce_channel"] and cfg["collect_channel"]), "каналы объявления и сбора"),
           (bool(cfg["log_channel"]), "канал журнала"),
           (bool(cfg["fines"]["channel"]), "канал заявок по штрафам")]
    out.append((t["enabled"], "учёт налога включён" if t["enabled"] else
                "учёт налога: не задано " + ", ".join(tax_missing(cfg)) if tax_missing(cfg)
                else "учёт налога выключен (страница «Прочее»)"))
    out.append((bool(cfg["ideas"]["channel"]), "канал предложений"))
    return out


def setup_embed(guild: discord.Guild, cfg: dict, page: str) -> discord.Embed:
    t = cfg["tax"]
    ch = lambda v: f"<#{v}>" if v else "не задан"
    role = lambda v: f"<@&{v}>" if v else "не задана"
    values = {
        "channels": [("Объявление", ch(cfg["announce_channel"])), ("Сбор данных", ch(cfg["collect_channel"])),
                     ("Журнал", ch(cfg["log_channel"])), ("Заявки по штрафам", ch(cfg["fines"]["channel"]))],
        "schedule": [("Объявление", f"{DAYS[cfg['weekday']]}, {cfg['time']} ({cfg['tz']})"),
                     ("Сбор данных", f"за {cfg['lead']} мин."),
                     ("Напоминание о налоге в ЛС", f"за {t['remind_hours']} ч." if t["remind_hours"] else "выключено")],
        "tax": [("Плательщики", "список: " + cfg["rosters"].get(t["roster"] or "", {}).get("name", "не выбран")
                 if t["source"] == "roster" else f"роль: {role(t['role'])}"),
                ("Канал заявок", ch(t["channel"])), ("Канал сводки", ch(t["report_channel"] or t["channel"])),
                ("Сумма за неделю", money(cfg, t["amount"]) + " (меняется в `/tax settings amount`)")],
        "roles": [("Штрафная №1", role(t["role1"])), ("Штрафная №2", role(t["role2"])),
                  ("Ранговые", " ".join(f"<@&{x}>" for x in t["rank_roles"]) or "не выбраны"),
                  ("Ранг при долге", "снимается и возвращается" if t["rank_mode"] == "remove" else "остаётся")],
        "other": [("Неделя начинается", WEEKDAY_NAMES[t["week_start"]].lower()),
                  ("Канал предложений", ch(cfg["ideas"]["channel"])),
                  ("Учёт налога", "включён" if t["enabled"] else "выключен"),
                  ("Анонимные предложения", "разрешены" if cfg["ideas"]["anonymous"] else "запрещены")],
        "access": [("Проверяют оплату", format_access(t["access"]["review"])),
                   ("Вносят вручную", format_access(t["access"]["manage"])),
                   ("Рассматривают идеи", format_access(cfg["ideas"]["access"]))],
        "fines": [("Выписывают", format_access(cfg["fines"]["access"]["issue"])),
                  ("Рассматривают", format_access(cfg["fines"]["access"]["review"]))],
    }[page]
    title, about = SETUP_PAGES[page]
    todo = setup_checklist(cfg)
    e = discord.Embed(title=f"🧭 Настройка · {title}", colour=discord.Colour.from_rgb(88, 101, 242),
                      description=about + "\n\n" + "\n".join(f"▸ **{n}:** {v}" for n, v in values))
    e.add_field(name=f"Готовность: {sum(1 for ok, _ in todo if ok)} из {len(todo)}",
                value="\n".join(f"{'✅' if ok else '⬜'} {text}" for ok, text in todo), inline=False)
    return e


class SetupView(discord.ui.View):
    def __init__(self, guild: discord.Guild, cfg: dict, user_id: int, page: str = "channels"):
        super().__init__(timeout=900)
        self.user_id, self.page = user_id, page
        nav = discord.ui.Select(row=0, placeholder="Раздел настройки", options=[
            discord.SelectOption(label=n, value=k, description=d[:100], default=k == page)
            for k, (n, d) in SETUP_PAGES.items()])

        async def go(i: discord.Interaction):
            await self.show(i, nav.values[0])
        nav.callback = go
        self.add_item(nav)
        getattr(self, f"page_{page}")(guild, cfg)

    # ── общие элементы
    async def show(self, i: discord.Interaction, page: str, note: Optional[str] = None):
        cfg = bot.store.cfg(i.guild_id)
        ok, why = ann_decision(i.user, cfg, "setup")
        if not ok:
            return await say(i, why, ephemeral=True)
        embed = setup_embed(i.guild, cfg, page)
        if note:
            embed.add_field(name="Обратите внимание", value=note[:1024], inline=False)
        view = SetupView(i.guild, cfg, self.user_id, page)
        if i.response.is_done():
            await rewrite(i, embed=embed, view=view)
        else:
            await redraw(i, embed=embed, view=view)

    async def apply(self, i: discord.Interaction, change, label: str, after_schedule: bool = False):
        """Проверяет права, применяет изменение, пишет в журнал и перерисовывает панель."""
        cfg = bot.store.cfg(i.guild_id)
        ok, why = ann_decision(i.user, cfg, "setup")
        if not ok:
            return await say(i, why, ephemeral=True)
        error = change(cfg)
        if error:
            return await self.show(i, self.page, f"❌ {error}")
        note = None
        if after_schedule:
            await i.response.defer()
            note = await apply_schedule_change(i.guild, cfg)
        bot.store.save()
        await self.show(i, self.page, note)
        await audit(i.guild, cfg, i.user.id, "settings", f"Мастер настройки: {label}",
                    is_creator(i.user) and not ann_decision(i.user, cfg, "setup", False)[0])

    def channel(self, guild, row: int, text: str, current, setter):
        ch = guild.get_channel(current or 0)
        sel = discord.ui.ChannelSelect(row=row, placeholder=text, channel_types=[discord.ChannelType.text],
                                       min_values=0, max_values=1, default_values=[ch] if ch else [])

        async def cb(i):
            def change(cfg):
                setter(cfg, sel.values[0].id if sel.values else None)
            await self.apply(i, change, text)
        sel.callback = cb
        self.add_item(sel)

    def roles(self, guild, row: int, text: str, current: list, setter, many: bool = True):
        found = [r for r in (guild.get_role(x or 0) for x in current) if r]
        sel = discord.ui.RoleSelect(row=row, placeholder=text, min_values=0, max_values=25 if many else 1,
                                    default_values=found[:25 if many else 1], disabled=many and len(found) > 25)

        async def cb(i):
            await self.apply(i, lambda cfg: setter(cfg, list(sel.values)), text)
        sel.callback = cb
        self.add_item(sel)

    def choice(self, row: int, text: str, options: list, current, setter, **kw):
        sel = discord.ui.Select(row=row, placeholder=text, options=[
            discord.SelectOption(label=f"{text}: {n}"[:100], value=str(v), default=v == current) for v, n in options])

        async def cb(i):
            await self.apply(i, lambda cfg: setter(cfg, sel.values[0]), text, **kw)
        sel.callback = cb
        self.add_item(sel)

    def button(self, row: int, label: str, style, action):
        b = discord.ui.Button(row=row, label=label, style=style)
        b.callback = action
        self.add_item(b)

    # ── страницы
    def page_channels(self, guild, cfg):
        def put(*path):
            def setter(c, v):
                target = c
                for k in path[:-1]:
                    target = target[k]
                target[path[-1]] = v
            return setter
        self.channel(guild, 1, "Канал объявления", cfg["announce_channel"], put("announce_channel"))
        self.channel(guild, 2, "Канал сбора данных", cfg["collect_channel"], put("collect_channel"))
        self.channel(guild, 3, "Канал журнала", cfg["log_channel"], put("log_channel"))
        self.channel(guild, 4, "Канал заявок по штрафам", cfg["fines"]["channel"], put("fines", "channel"))

    def page_schedule(self, guild, cfg):
        self.choice(1, "День", list(enumerate(DAYS)), cfg["weekday"],
                    lambda c, v: c.__setitem__("weekday", int(v)), after_schedule=True)
        leads = sorted({10, 15, 30, 60, 120, 180, 360, 720, 1440, cfg["lead"]})
        self.choice(2, "Сбор за (мин.)", [(x, str(x)) for x in leads], cfg["lead"],
                    lambda c, v: c.__setitem__("lead", int(v)), after_schedule=True)
        hours = sorted({0, 3, 6, 12, 24, 48, 72, cfg["tax"]["remind_hours"]})
        self.choice(3, "Напоминание о налоге", [(x, f"за {x} ч." if x else "выключено") for x in hours],
                    cfg["tax"]["remind_hours"], lambda c, v: c["tax"].__setitem__("remind_hours", int(v)))

        async def ask(i):
            ok, why = ann_decision(i.user, bot.store.cfg(i.guild_id), "setup")
            if not ok:
                return await say(i, why, ephemeral=True)
            await i.response.send_modal(SetupTimeModal(self, bot.store.cfg(i.guild_id)))
        self.button(4, "Время и часовой пояс", discord.ButtonStyle.primary, ask)

    def page_tax(self, guild, cfg):
        t = cfg["tax"]

        def source(c, v):
            if v == "role" and not bot.intents.members:
                return ("Для роли нужен Server Members Intent: включите его в Developer Portal "
                        "и задайте `MEMBERS_INTENT=1` на хостинге.")
            c["tax"]["source"] = v
        self.choice(1, "Плательщики", [("roster", "из списка /roster"), ("role", "по роли")], t["source"], source)
        if t["source"] == "roster" and cfg["rosters"]:
            rosters = [(k, r["name"][:60]) for k, r in list(cfg["rosters"].items())[:25]]
            self.choice(2, "Список", rosters, t["roster"], lambda c, v: c["tax"].__setitem__("roster", v))
        elif t["source"] == "role":
            self.roles(guild, 2, "Роль плательщиков", [t["role"]],
                       lambda c, v: c["tax"].__setitem__("role", v[0].id if v else None), many=False)
        self.channel(guild, 3, "Канал заявок на оплату", t["channel"],
                     lambda c, v: c["tax"].__setitem__("channel", v))
        self.channel(guild, 4, "Канал сводки (пусто — канал заявок)", t["report_channel"],
                     lambda c, v: c["tax"].__setitem__("report_channel", v))

    def page_roles(self, guild, cfg):
        t = cfg["tax"]

        def penalty(key, other):
            def setter(c, v):
                role = v[0] if v else None
                if role and (not role.is_assignable() or role.id == c["tax"][other]
                             or role.id in c["tax"]["rank_roles"]):
                    return "Эту роль нельзя взять: бот не сможет её выдавать или она уже используется."
                c["tax"][key] = role.id if role else None
            return setter

        def ranks(c, v):
            bad = [r.name for r in v if not r.is_assignable() or r.id in (c["tax"]["role1"], c["tax"]["role2"])]
            if bad:
                return ("Не подходят: " + ", ".join(bad) + ". Роль бота должна быть выше, "
                        "а штрафные роли ранговыми быть не могут.")
            c["tax"]["rank_roles"] = [r.id for r in v]
        self.roles(guild, 1, "Штрафная роль №1", [t["role1"]], penalty("role1", "role2"), many=False)
        self.roles(guild, 2, "Штрафная роль №2", [t["role2"]], penalty("role2", "role1"), many=False)
        self.roles(guild, 3, "Ранговые роли (можно несколько)", t["rank_roles"], ranks)
        self.choice(4, "Ранг при долге", [("remove", "снимать и возвращать"), ("keep", "оставлять")],
                    t["rank_mode"], lambda c, v: c["tax"].__setitem__("rank_mode", v))

    def page_other(self, guild, cfg):
        self.choice(1, "Начало недели", list(enumerate(WEEKDAY_NAMES)), cfg["tax"]["week_start"],
                    lambda c, v: c["tax"].__setitem__("week_start", int(v)))
        self.channel(guild, 2, "Канал предложений", cfg["ideas"]["channel"],
                     lambda c, v: c["ideas"].__setitem__("channel", v))

        def toggle_tax(c):
            if not c["tax"]["enabled"] and tax_missing(c):
                return "Чтобы включить учёт, задайте: " + ", ".join(tax_missing(c))
            c["tax"]["enabled"] = not c["tax"]["enabled"]

        def toggle_anon(c):
            c["ideas"]["anonymous"] = not c["ideas"]["anonymous"]

        async def tax_cb(i):
            await self.apply(i, toggle_tax, "учёт налога переключён")

        async def anon_cb(i):
            await self.apply(i, toggle_anon, "анонимные предложения переключены")
        on = cfg["tax"]["enabled"]
        self.button(3, "Выключить учёт налога" if on else "Включить учёт налога",
                    discord.ButtonStyle.danger if on else discord.ButtonStyle.success, tax_cb)
        self.button(3, "Анонимные идеи: выкл." if cfg["ideas"]["anonymous"] else "Анонимные идеи: вкл.",
                    discord.ButtonStyle.secondary, anon_cb)

    def access_select(self, guild, row, text, get):
        def setter(c, v):
            get(c)["roles"] = [r.id for r in v]
        self.roles(guild, row, text, get(bot.store.cfg(guild.id))["roles"], setter)

    def page_access(self, guild, cfg):
        self.access_select(guild, 1, "Роли: проверяют оплату налога", lambda c: c["tax"]["access"]["review"])
        self.access_select(guild, 2, "Роли: вносят оплату вручную", lambda c: c["tax"]["access"]["manage"])
        self.access_select(guild, 3, "Роли: рассматривают предложения", lambda c: c["ideas"]["access"])

    def page_fines(self, guild, cfg):
        self.access_select(guild, 1, "Роли: выписывают штрафы", lambda c: c["fines"]["access"]["issue"])
        self.access_select(guild, 2, "Роли: рассматривают штрафы", lambda c: c["fines"]["access"]["review"])

    async def interaction_check(self, i: discord.Interaction) -> bool:
        return i.user.id == self.user_id


class SetupTimeModal(discord.ui.Modal):
    def __init__(self, panel: SetupView, cfg: dict):
        super().__init__(title="Время объявления")
        self.panel = panel
        self.time = discord.ui.TextInput(label="Время, ЧЧ:ММ", default=cfg["time"], max_length=5)
        self.zone = discord.ui.TextInput(label="Часовой пояс", default=cfg["tz"], max_length=40,
                                         placeholder="Например, Europe/Moscow")
        self.add_item(self.time)
        self.add_item(self.zone)

    async def on_submit(self, i: discord.Interaction):
        def change(cfg):
            try:
                h, m = parse_hhmm(self.time.value)
            except ValueError:
                return "Неверное время. Нужен формат ЧЧ:ММ, например 18:00."
            if self.zone.value.strip() not in ALL_ZONES:
                return "Такого часового пояса нет. Пример: Europe/Moscow."
            cfg["time"], cfg["tz"] = f"{h:02d}:{m:02d}", self.zone.value.strip()
        await self.panel.apply(i, change, "время и часовой пояс", after_schedule=True)


async def open_setup(i: discord.Interaction, page: str = "channels"):
    cfg = bot.store.cfg(i.guild_id)
    ok, why = ann_decision(i.user, cfg, "setup")
    if not ok:
        return await say(i, why, ephemeral=True)
    await say(i, embed=setup_embed(i.guild, cfg, page), view=SetupView(i.guild, cfg, i.user.id, page),
              ephemeral=True, allowed_mentions=discord.AllowedMentions.none())


@bot.tree.command(name="setup", description="Пошаговая настройка бота: каналы, расписание, налог, доступы")
@app_commands.guild_only()
async def cmd_setup(i: discord.Interaction):
    await open_setup(i)


# ───────────────────────────── понятные ошибки ─────────────────────────────
error_seen: dict = {}       # (сервер, тип ошибки) -> когда в последний раз писали в журнал-канал


async def report_error(i: discord.Interaction, error: BaseException, where: str):
    """Отвечает участнику по-человечески, а подробности пишет в лог и в канал журнала."""
    if isinstance(error, app_commands.CheckFailure) and i.response.is_done():
        return                          # отказ в доступе уже объяснён
    original = getattr(error, "original", error)
    code = f"{int(time.time()) % 0xFFFFF:05X}"
    log.error("Ошибка %s (%s)", code, where, exc_info=original)
    if isinstance(original, discord.Forbidden):
        text = "❌ Боту не хватает прав для этого действия. Администратору стоит проверить права бота в канале и роли."
    else:
        text = f"❌ Что-то пошло не так. Попробуйте ещё раз. Если повторится, сообщите администратору код **{code}**."
    try:
        await (follow if i.response.is_done() else say)(i, text, ephemeral=True)
    except discord.HTTPException:
        pass
    if not i.guild:
        return
    key = (i.guild.id, type(original).__name__, where)
    if time.time() - error_seen.get(key, 0) < 600:
        return
    error_seen[key] = time.time()
    cfg = bot.store.cfg(i.guild.id)
    ch = i.guild.get_channel(cfg["log_channel"] or 0)
    if ch:
        e = discord.Embed(title=f"🐞 Ошибка {code}", colour=discord.Colour.red(),
                          description=f"**Где:** {where}\n**Кто:** <@{i.user.id}>\n"
                                      f"**Что:** `{type(original).__name__}: {str(original)[:300]}`",
                          timestamp=discord.utils.utcnow())
        try:
            await ch.send(embed=e, allowed_mentions=discord.AllowedMentions.none())
        except discord.HTTPException:
            pass


@bot.tree.error
async def on_command_error(i: discord.Interaction, error: app_commands.AppCommandError):
    await report_error(i, error, f"/{i.command.qualified_name}" if i.command else "команда")


async def view_error(view, i: discord.Interaction, error: Exception, item):
    await report_error(i, error, "кнопка или меню")


async def modal_error(modal, i: discord.Interaction, error: Exception):
    await report_error(i, error, f"окно «{modal.title}»")


def guard_callback(callback):
    async def wrapper(self, i: discord.Interaction):
        try:
            await callback(self, i)
        except Exception as e:
            await report_error(i, e, "кнопка под сообщением")
    return wrapper


def install_error_handlers():
    discord.ui.View.on_error = view_error
    if hasattr(discord.ui, "LayoutView"):
        discord.ui.LayoutView.on_error = view_error
    discord.ui.Modal.on_error = modal_error
    # постоянные кнопки discord.py обрабатывает отдельно, поэтому оборачиваем их сами
    for obj in list(globals().values()):
        if isinstance(obj, type) and issubclass(obj, discord.ui.DynamicItem) and obj is not discord.ui.DynamicItem:
            obj.callback = guard_callback(obj.callback)


# ───────────────────────────── восстановление из копии ─────────────────────────────
versions_cache = {"at": 0, "items": []}


def backup_versions() -> list:
    """[(sha, дата UTC)] последних версий копии."""
    check_private_repo()
    code, data = github_request("GET", f"/commits?path={BACKUP_FILE}&per_page=25")
    if code != 200:
        raise RuntimeError(f"не удалось получить список копий (код {code})")
    return [(c["sha"], c["commit"]["committer"]["date"]) for c in data]


def download_version(sha: str) -> bytes:
    code, data = github_request("GET", f"/contents/{BACKUP_FILE}?ref={sha}", raw=True)
    if code != 200:
        raise RuntimeError(f"не удалось скачать копию (код {code})")
    parsed = json.loads(data.decode("utf-8"))
    if not isinstance(parsed, dict) or not any(k != "__global__" for k in parsed):
        raise RuntimeError("в этой копии нет данных серверов")
    return data


async def version_ac(i: discord.Interaction, current: str) -> list[app_commands.Choice[str]]:
    if not is_creator(i.user) or not backup_enabled():
        return []
    if time.time() - versions_cache["at"] > 60:
        try:
            versions_cache.update(items=await asyncio.to_thread(backup_versions), at=time.time())
        except Exception as e:
            log.warning("Список копий не получен: %s", e)
            return []
    out = []
    for sha, date in versions_cache["items"]:
        when = datetime.fromisoformat(date.replace("Z", "+00:00"))
        name = f"{when:%d.%m.%Y %H:%M} UTC · {sha[:7]}"
        if current.lower() in name.lower():
            out.append(app_commands.Choice(name=name, value=sha))
    return out[:25]


async def do_restore(sha: str) -> None:
    saved = await run_backup(force=True)          # текущее состояние тоже должно остаться в истории
    if saved.startswith("ошибка"):
        raise RuntimeError(f"сначала не удалось сохранить текущие данные ({saved})")
    data = await asyncio.to_thread(download_version, sha)
    if DATA_FILE.exists():
        shutil.copyfile(DATA_FILE, f"{DATA_FILE}.before-restore")
    DATA_FILE.write_bytes(data)
    bot.store = Store(DATA_FILE)
    backup_state["hash"] = None


class RestoreView(discord.ui.View):
    def __init__(self, user_id: int, sha: str):
        super().__init__(timeout=60)
        self.user_id, self.sha, self.used = user_id, sha, False

    async def interaction_check(self, i: discord.Interaction) -> bool:
        return i.user.id == self.user_id and is_creator(i.user)

    @discord.ui.button(label="Да, восстановить", style=discord.ButtonStyle.danger)
    async def yes(self, i: discord.Interaction, button: discord.ui.Button):
        if self.used:
            return await i.response.defer()
        self.used = True
        await redraw(i, content="⏳ Восстанавливаю…", view=None)
        try:
            await do_restore(self.sha)
        except Exception as e:
            return await rewrite(i, content=f"❌ Не восстановлено: {e}")
        await rewrite(i, content="✅ Данные восстановлены из выбранной копии. Прежнее состояние тоже сохранено в истории.")

    @discord.ui.button(label="Отмена", style=discord.ButtonStyle.secondary)
    async def no(self, i: discord.Interaction, button: discord.ui.Button):
        await redraw(i, content="ℹ️ Отменено, данные не менялись.", view=None)


@cg.command(name="restore", description="Вернуть данные бота из копии на GitHub (все серверы)")
@app_commands.describe(version="Дата копии из списка")
@app_commands.autocomplete(version=version_ac)
async def cmd_c_restore(i: discord.Interaction, version: str):
    if not backup_enabled():
        return await say(i, "ℹ️ Копии не настроены.", ephemeral=True)
    if not re.fullmatch(r"[0-9a-f]{40}", version):
        return await say(i, "❌ Выберите копию из списка.", ephemeral=True)
    await say(i, "⚠️ Данные **всех серверов** вернутся к выбранной копии: всё, что сделано после неё (оплаты, "
                 "штрафы, настройки), пропадёт из бота. Роли участников на серверах сами не изменятся.",
              view=RestoreView(i.user.id, version), ephemeral=True)


# ───────────────────────────── история налога и живая карточка ─────────────────────────────
TAX_HISTORY_MAX = 2000
HISTORY_KINDS = {"ok": "✅ Оплата", "no": "✖️ Отклонено", "manual": "✏️ Вручную"}


def tax_log(cfg: dict, uid: int, weeks: int, by: int, kind: str, covers: str = ""):
    h = cfg["tax"]["history"]
    h.append({"ts": int(time.time()), "user": uid, "weeks": weeks, "sum": weeks * cfg["tax"]["amount"],
              "by": by, "kind": kind, "covers": covers})
    del h[:-TAX_HISTORY_MAX]


def tax_history_embed(cfg: dict, uid: int) -> discord.Embed:
    h = cfg["tax"]["history"]
    mine = [x for x in h if x["user"] == uid][-10:][::-1]
    streak = cfg["tax"]["members"].get(str(uid), {}).get("streak", 0)
    lines = [f"<t:{x['ts']}:d> · {HISTORY_KINDS[x['kind']]}: **{x['weeks']:+d} нед.** ({money(cfg, x['sum'])}) · "
             f"<@{x['by']}>" + (f"\n└ {x['covers']}" if x["covers"] else "") for x in mine]
    e = discord.Embed(title="📜 История налога", colour=discord.Colour.gold(),
                      description=f"<@{uid}>\n🔥 Недель подряд без пропусков: **{streak}**\n\n"
                                  + ("\n".join(lines) or "Платежей пока не было."))
    return e


@tx.command(name="history", description="Кто и когда платил налог")
@app_commands.describe(user="Чья история (по умолчанию — ваша; чужая — для проверяющих)")
async def cmd_tax_history(i: discord.Interaction, user: Optional[discord.Member] = None):
    cfg = bot.store.cfg(i.guild_id)
    staff = tax_ok(i.user, cfg, "review") or tax_ok(i.user, cfg, "manage")
    if user and user.id != i.user.id and not staff:
        return await say(i, tax_deny(cfg, "review"), ephemeral=True)
    e = tax_history_embed(cfg, (user or i.user).id)
    if staff:
        month = time.time() - 30 * 86400
        got = sum(x["sum"] for x in cfg["tax"]["history"] if x["kind"] != "no" and x["ts"] >= month)
        e.add_field(name="🏦 Собрано за 30 дней на сервере", value=f"**{money(cfg, got)}**")
    await say(i, embed=e, ephemeral=True, allowed_mentions=discord.AllowedMentions.none())


def live_data(guild: discord.Guild, cfg: dict) -> tuple:
    cycle = tax_cycle(cfg)
    total = paid = waiting = 0
    for uid in tax_payers(guild, cfg):
        if tax_exempt(cfg, uid, cycle):
            continue
        total += 1
        if not tax_shortfall(cfg, uid, cycle):
            if tax_pending(cfg, uid):
                waiting += 1
            else:
                paid += 1
    return cycle, total, paid, waiting, int(upcoming(cfg).timestamp())


def live_sig(cfg: dict, data: tuple) -> str:
    """Всё, от чего зависит вид карточки: если строка не изменилась, сообщение не редактируется."""
    return "|".join(map(str, (*data, cfg["tax"]["amount"], cfg["tax"]["week_start"])))


def live_view(guild: discord.Guild, cfg: dict, data: tuple) -> discord.ui.LayoutView:
    cycle, total, paid, waiting, deadline = data
    share = paid / total if total else 0
    bar = "▰" * round(share * 14) + "▱" * (14 - round(share * 14))
    e = discord.Embed(title="💰 Налоговая неделя",
                      description=f"**{fmt_week(cfg, datetime.fromisoformat(cycle).date())}**\n\n"
                                  f"{bar} **{round(share * 100)}%**",
                      colour=style_colour(guild.id, "tax", discord.Colour.gold()))
    e.add_field(name="✅ Оплатили", value=f"{paid} из {total}" + (f" · на проверке {waiting}" if waiting else ""))
    e.add_field(name="💵 Сумма за неделю", value=money(cfg, cfg["tax"]["amount"]))
    e.add_field(name="⏰ Объявление", value=f"<t:{deadline}:f> (<t:{deadline}:R>)")
    e.set_footer(text="Карточка обновляется сама")
    return boxed(style_section(e, guild.id, "tax", recolour=False), [TaxMenuButton("pay"), TaxMenuButton("me")])


async def live_update(guild: discord.Guild, cfg: dict):
    live = cfg["tax"]["live"]
    if not (live and cfg["tax"]["enabled"]):
        return
    data = live_data(guild, cfg)
    sig = live_sig(cfg, data)
    ch = guild.get_channel(live["channel"])
    if sig == live.get("sig") or ch is None:
        return
    try:
        await ch.get_partial_message(live["message"]).edit(view=live_view(guild, cfg, data),
                                                           allowed_mentions=discord.AllowedMentions.none())
    except discord.NotFound:
        cfg["tax"]["live"] = None            # карточку удалили
    except discord.HTTPException:
        return log.warning("Живая карточка не обновлена (guild %s)", guild.id)
    else:
        live["sig"] = sig
    bot.store.save()


@tx.command(name="live", description="Опубликовать живую карточку налоговой недели в этом канале")
async def cmd_tax_live(i: discord.Interaction):
    cfg = bot.store.cfg(i.guild_id)
    ok, why = ann_decision(i.user, cfg, "tax_settings")
    if not ok:
        return await say(i, why, ephemeral=True)
    if not cfg["tax"]["enabled"]:
        return await say(i, "ℹ️ Сначала включите учёт налога (`/setup`).", ephemeral=True)
    await i.response.defer(ephemeral=True)
    data = live_data(i.guild, cfg)
    try:
        msg = await i.channel.send(view=live_view(i.guild, cfg, data), allowed_mentions=discord.AllowedMentions.none())
    except discord.HTTPException:
        return await follow(i, "❌ Не удалось отправить сюда: проверьте права бота.", ephemeral=True)
    cfg["tax"]["live"] = {"channel": i.channel.id, "message": msg.id, "sig": live_sig(cfg, data)}
    bot.store.save()
    await audit(i.guild, cfg, i.user.id, "tax", "Опубликована живая карточка налоговой недели")
    await follow(i, "✅ Карточка опубликована. Прежняя, если была, больше не обновляется.", ephemeral=True)


# ───────────────────────────── справка (/help) ─────────────────────────────
# Названия, описания и параметры команд берутся прямо из зарегистрированных команд, поэтому справка не устаревает.
# Здесь хранятся только категории, назначение, примеры и «кто может». При запуске бот предупреждает в логе,
# если появилась команда, которой нет в справке (help_integrity).
HELP_CATEGORIES = {   # ключ: (значок, название, коротко, цвет)
    "overview": ("📖", "Обзор", "Все категории и быстрый старт", discord.Colour.blurple()),
    "announce": ("📣", "Объявления и сбор данных", "Расписание, оформление, сбор списков, досрочная отправка, панель",
                 discord.Colour.from_rgb(235, 110, 90)),
    "access": ("🔐", "Доступ к действиям", "Кто может вносить, фиксировать и отправлять", discord.Colour.from_rgb(240, 190, 60)),
    "roster": ("📚", "Списки составов", "Именованные списки с секциями, публикация в канал", discord.Colour.from_rgb(240, 200, 70)),
    "freeze": ("❄️", "Заморозка", "Запрет изменений для всех, кроме исключений", discord.Colour.from_rgb(120, 200, 245)),
    "fines": ("💸", "Штрафы", "Выписывание, оплата, обжалование, очередь, статистика", discord.Colour.from_rgb(230, 80, 80)),
    "tax": ("💰", "Налог", "Оплата и предоплата, долги, штрафные роли", discord.Colour.from_rgb(220, 170, 40)),
    "suggest": ("💡", "Предложения", "Идеи с файлами и ответы на них", discord.Colour.from_rgb(241, 196, 15)),
    "style": ("🎨", "Оформление", "Цвета и баннеры сообщений", discord.Colour.from_rgb(155, 89, 182)),
    "audit": ("📒", "Журнал", "Кто, когда и что менял", discord.Colour.from_rgb(150, 150, 165)),
    "cleanup": ("🧹", "Очистка хранилища", "Журнал, штрафы, кэши, автоочистка", discord.Colour.from_rgb(120, 200, 150)),
    "family": ("👪", "Семейные отношения", "Брак, кольца, подарки, усыновление, совместимость", discord.Colour.from_rgb(235, 140, 200)),
    "creator": ("👑", "Команды создателя", "Серверы, иммунитет, команда разработчиков, статус бота", discord.Colour.from_rgb(180, 120, 240)),
}

_ANN = lambda u, c, name="settings": ann_decision(u, c, name)[0]
HELP_WHO = {   # ключ: (кому доступно словами, проверка «доступно ли вам сейчас» или None, если зависит от условий)
    "all": ("всем участникам", lambda u, c: True),
    "tax_staff": ("проверяющим оплату и вносящим вручную (`/tax access`)", lambda u, c: tax_ok(u, c, "review") or tax_ok(u, c, "manage")),
    "ideas_staff": ("тем, кто рассматривает предложения (`/suggest access`)", lambda u, c: idea_ok(u, c)),
    "staff_any": ("тем, кто проверяет налог, штрафы или предложения", lambda u, c: bool(dash_sections(u, c))),
    "tax_manage": ("тем, кто вносит вручную (`/tax access`)", lambda u, c: tax_ok(u, c, "manage")),
    "manager": ("управляющим (право «Управление сервером»), владельцу и создателю; при заморозке — «контролёрам»", lambda u, c: _ANN(u, c)),
    "manager_read": ("управляющим, владельцу и создателю (работает и при заморозке)", lambda u, c: _ANN(u, c, "status")),
    "send_collect": ("тем, кому выдан доступ «Досрочная отправка сбора» (и администраторам)", lambda u, c: has_access(u, c, "send_collect")),
    "send_announce": ("тем, кому выдан доступ «Досрочная отправка объявления» (и администраторам)", lambda u, c: has_access(u, c, "send_announce")),
    "roster_manage": ("управляющим; при заморозке — указанным в `/roster manage_access`", lambda u, c: can_manage_rosters(u, c)),
    "roster_view": ("тем, у кого есть доступ к списку (`/roster access`)", None),
    "roster_edit": ("тем, кому выдан доступ «вносить и менять» к списку", None),
    "roster_publish": ("тем, кому выдан доступ «публиковать» к списку", None),
    "freeze_on": ("администраторам и тем, кто может снимать заморозку", lambda u, c: u.guild_permissions.administrator or is_freeze_controller(u, c)),
    "controller": ("создателю, владельцу (с иммунитетом) и «контролёрам»", lambda u, c: is_freeze_controller(u, c)),
    "controller_admin": ("им же; вне заморозки ещё и администраторам",
                         lambda u, c: is_freeze_controller(u, c) or (not frozen(c) and u.guild_permissions.administrator)),
    "viewer": ("управляющим, «контролёрам», владельцу и создателю",
               lambda u, c: is_manager(u) or is_freeze_controller(u, c) or is_creator(u)),
    "fines_issue": ("выписывающим штрафы (`/fines access`)", lambda u, c: fines_ok(u, c, "issue")),
    "fines_review": ("рассматривающим штрафы (`/fines access`)", lambda u, c: fines_ok(u, c, "review")),
    "fines_staff": ("выписывающим и рассматривающим", lambda u, c: fines_ok(u, c, "issue") or fines_ok(u, c, "review")),
    "fines_edit": ("рассматривающим; выписавшему — только свой штраф на рассмотрении", None),
    "fines_owner": ("владельцу штрафа", None),
    "fines_settings": ("управляющим (без параметров показывает настройки всем)", lambda u, c: _ANN(u, c, "fines_settings")),
    "cleanup_settings": ("управляющим; при заморозке — «контролёрам»", lambda u, c: _ANN(u, c, "cleanup")),
    "family_settings": ("управляющим (без параметров показывает настройки всем)", lambda u, c: _ANN(u, c, "family_settings")),
    "resync": ("управляющим для своего сервера; для другого сервера по ID — только создателю и его команде",
               lambda u, c: _ANN(u, c, "status")),
    "creator": ("создателю бота и его команде", lambda u, c: is_creator(u)),
    "primary": ("только основному создателю бота", lambda u, c: is_primary(u)),
}

HELP_COMMANDS = {   # категория -> [(команда, когда пригодится, пример, кто)]
    "suggest": [
        ('suggest new', 'Есть идея или замечание, можно приложить фото, видео или файл.', '/suggest new', 'all'),
        ('suggest my', 'Посмотреть статус своих идей и ответы.', '/suggest my', 'all'),
        ('suggest list', 'Что ещё ждёт решения.', '/suggest list', 'ideas_staff'),
        ('suggest panel', 'Оставить в канале кнопку для подачи идей.', '/suggest panel', 'manager'),
        ('suggest settings', 'Первая настройка: канал, анонимность, пауза.',
         '/suggest settings channel:#идеи', 'manager'),
        ('suggest access', 'Назначить, кто отвечает на предложения.', '/suggest access target:@роль', 'manager'),
    ],
    "style": [
        ('style color', 'Подобрать цвета под вашу семью.', '/style color kind:Налог colour:#F1C40F', 'manager'),
        ('style banner', 'Добавить картинку в карточки раздела.',
         '/style banner section:Налог url:https://example.com/banner.png', 'manager'),
        ('style show', 'Посмотреть, что сейчас настроено.', '/style show', 'manager'),
        ('style reset', 'Вернуть всё как было.', '/style reset', 'manager'),
    ],
    "tax": [
        ('tax pay', 'Когда внесли деньги на счёт организации, за одну или несколько недель.',
         '/tax pay weeks:3 proof:(скриншот)', 'all'),
        ('tax me', 'Проверить, до какой даты оплачено и есть ли долг.', '/tax me', 'all'),
        ('tax list', 'Перед налоговым днём: кто ещё не заплатил.', '/tax list', 'tax_staff'),
        ('tax report', 'Итоги последнего налогового дня: суммы, должники, оплатившие.', '/tax report', 'tax_staff'),
        ('tax history', 'Проверить, кто и когда платил, если возник спор.', '/tax history', 'all'),
        ('tax live', 'Закрепить в канале карточку, которая показывает ход сбора.', '/tax live', 'manager'),
        ('tax add', 'Деньги передали без заявки, или нужно исправить ошибку.',
         '/tax add user:@участник weeks:2', 'tax_manage'),
        ('tax exempt', 'Участник в отпуске или не должен платить.',
         '/tax exempt user:@участник weeks:2', 'tax_manage'),
        ('tax settings', 'Первая настройка: плательщики, роли, ранг, канал.',
         '/tax settings source:Список channel:#налог', 'manager'),
        ('tax ranks', 'Указать, какие роли считаются рангами.', '/tax ranks role:@ранг', 'manager'),
        ('tax access', 'Назначить, кто проверяет оплату.', '/tax access action:Подтверждать target:@роль', 'manager'),
    ],
    "overview": [
        ('help', 'Когда не помните, какие команды есть и что они делают.',
         '/help category:Заморозка', 'all'),
        ('setup', 'Первая настройка или проверка, что ещё не настроено.', '/setup', 'manager'),
        ('dashboard', 'Лидеру и проверяющим: долги, заявки и предложения в одной карточке.',
         '/dashboard', 'staff_any'),
        ('me', 'Когда хотите разом увидеть свои штрафы, составы и семью.',
         '/me', 'all'),
    ],
    "announce": [
        ('ann skip', 'Праздник или перерыв: пропустить ближайшее объявление, не меняя расписание.',
         '/ann skip', 'manager'),
        ('ann remind', 'Если списки часто забывают заполнить вовремя.',
         '/ann remind minutes:10', 'manager'),
        ('ann channels', 'Первый шаг настройки: без каналов бот не знает, куда писать.',
         '/ann channels announce:#объявления collect:#сбор-данных', 'manager'),
        ('ann schedule', 'Когда меняется время объявления или сбор нужно присылать раньше или позже.',
         '/ann schedule day:Воскресенье time:18:00 lead:30', 'manager'),
        ('ann timezone', 'Если объявления приходят не вовремя из-за неверного часового пояса.',
         '/ann timezone', 'manager'),
        ('ann embed', 'Когда хотите поменять внешний вид объявления: заголовок, цвет, картинку.',
         '/ann embed', 'manager'),
        ('ann rules', 'Когда меняются условия предупреждений или правил штрафов.',
         '/ann rules', 'manager'),
        ('ann ping_role', 'Чтобы объявление заметила вся нужная роль, а не только упомянутые в списках.',
         '/ann ping_role role:@Участники enabled:True', 'manager'),
        ('ann fallback', 'Чтобы в объявлении не оставалось пустых полей, если списки не успели внести.',
         '/ann fallback field:Предупреждение #1 text:Список не предоставлен', 'manager'),
        ('ann use_unfixed', 'Если часто забывают нажать «Зафиксировать», а данные всё равно нужны в объявлении.',
         '/ann use_unfixed enabled:True', 'manager'),
        ('ann collect_ping', 'Чтобы ответственные сразу узнавали, что пора вносить данные.',
         '/ann collect_ping enabled:True', 'manager'),
        ('ann preview', 'Перед отправкой: проверить текст и оформление без публикации.',
         '/ann preview', 'manager_read'),
        ('ann send_collect', 'Когда сбор нужно запустить раньше расписания, например для проверки.',
         '/ann send_collect force:False', 'send_collect'),
        ('ann send_announce', 'Когда объявление срочно нужно отправить до назначенного времени.',
         '/ann send_announce', 'send_announce'),
        ('ann panel', 'Если у людей нет права «Управление сервером», а отправлять досрочно им нужно.',
         '/ann panel channel:#управление', 'manager'),
        ('ann status', 'Быстро проверить, всё ли настроено: расписание, права, заморозка, штрафы.',
         '/ann status', 'manager_read'),
        ('ann resync', 'Если новые команды не появились в списке Discord: на этом, на другом или сразу на всех (создатель).',
         '/ann resync all_servers:True', 'resync'),
    ],
    "access": [
        ('ann access_fill_warn1', 'Назначьте тех, кто ведёт список «Предупреждение #1»: роль или конкретных людей.',
         '/ann access_fill_warn1 target:@Заместители enabled:True', 'manager'),
        ('ann access_fill_warn2', 'Назначьте тех, кто ведёт список «Предупреждение #2».',
         '/ann access_fill_warn2 target:@Заместители', 'manager'),
        ('ann access_fill_nopromo', 'Назначьте тех, кто ведёт список «Без повышения».',
         '/ann access_fill_nopromo target:@Иван', 'manager'),
        ('ann access_lock', 'Чтобы фиксировать итог могли только доверенные люди.',
         '/ann access_lock target:@Заместители', 'manager'),
        ('ann access_unlock', 'Чтобы поправить уже зафиксированные списки могли только избранные.',
         '/ann access_unlock target:@Куратор', 'manager'),
        ('ann access_send_collect', 'Чтобы запускать сбор досрочно могли не только администраторы.',
         '/ann access_send_collect target:@Куратор', 'manager'),
        ('ann access_send_announce', 'Чтобы отправлять объявление досрочно могли не только администраторы.',
         '/ann access_send_announce target:@Куратор', 'manager'),
        ('ann access_clear', 'Когда нужно одним действием убрать всех из списка доступа действия.',
         '/ann access_clear action:Фиксация списков', 'manager'),
    ],
    "roster": [
        ('roster create', 'Когда нужен новый состав: отдел, команда, резерв.',
         '/roster create name:Основной состав', 'roster_manage'),
        ('roster delete', 'Когда список больше не нужен: бот уберёт и его сообщение в канале.',
         '/roster delete roster:Основной состав', 'roster_manage'),
        ('roster list', 'Посмотреть все списки, к которым у вас есть доступ.',
         '/roster list', 'roster_view'),
        ('roster info', 'Узнать, кто управляет списком и опубликован ли он.',
         '/roster info roster:Основной состав', 'roster_view'),
        ('roster preview', 'Проверить, как список выглядит, до публикации.',
         '/roster preview roster:Основной состав', 'roster_view'),
        ('roster style', 'Когда нужно задать заголовок, цвет и тексты вокруг списка.',
         '/roster style roster:Основной состав', 'roster_manage'),
        ('roster access', 'Чтобы доверить конкретный список конкретным людям: вносить и публиковать.',
         '/roster access roster:Основной состав action:Публиковать target:@Куратор', 'roster_manage'),
        ('roster manage_access', 'Чтобы во время заморозки списками могли управлять не только создатель и владелец.',
         '/roster manage_access target:@Куратор', 'roster_manage'),
        ('roster section_add', 'Разбить список на блоки: руководство, основной состав, резерв.',
         '/roster section_add roster:Основной состав title:Руководство', 'roster_edit'),
        ('roster section_rename', 'Когда блок нужно назвать иначе.',
         '/roster section_rename roster:Основной состав section:Руководство new_title:Ответственные', 'roster_edit'),
        ('roster section_remove', 'Когда блок больше не нужен.',
         '/roster section_remove roster:Основной состав section:Резерв force:True', 'roster_edit'),
        ('roster add', 'Добавить человека в состав с должностью, рангом и пометкой.',
         '/roster add roster:Основной состав section:Руководство user:@Иван prefix:Куратор rank:8 note:Стажёр', 'roster_edit'),
        ('roster edit', 'При повышении, переводе в другую секцию или смене пометки.',
         '/roster edit roster:Основной состав user:@Иван rank:9 section:Руководство', 'roster_edit'),
        ('roster remove', 'Когда участник покинул состав.',
         '/roster remove roster:Основной состав user:@Иван', 'roster_edit'),
        ('roster publish', 'Один раз отправьте список в канал: дальше он обновляется сам при любых изменениях.',
         '/roster publish roster:Основной состав channel:#состав', 'roster_publish'),
        ('roster unpublish', 'Если список нужно временно скрыть, не удаляя данные.',
         '/roster unpublish roster:Основной состав', 'roster_publish'),
    ],
    "freeze": [
        ('freeze on', 'Когда нужно временно запретить любые правки, например на время проверки.',
         '/freeze on reason:Проверка состава duration:2d', 'freeze_on'),
        ('freeze off', 'Когда проверка закончена и работу нужно вернуть в обычный режим.',
         '/freeze off', 'controller'),
        ('freeze control', 'Чтобы доверенные люди могли снимать заморозку и менять настройки во время неё.',
         '/freeze control target:@Старшие enabled:True', 'controller_admin'),
        ('freeze status', 'Проверить, активна ли заморозка и у кого остались права.',
         '/freeze status', 'viewer'),
    ],
    "fines": [
        ('fines profile', 'Узнать свои штрафы, оплатить или обжаловать; уполномоченным — проверить чужие.',
         '/fines profile user:@Иван', 'all'),
        ('fines queue', 'Единое место, где уполномоченные находят всё, что ждёт их решения.',
         '/fines queue', 'fines_review'),
        ('fines issue', 'Когда участник нарушил правила и нужно оформить штраф.',
         '/fines issue user:@Иван amount:5000 reason:Не оплатил налог days:3', 'fines_issue'),
        ('fines pay', 'Если удобнее приложить файл командой, чем окном в профиле.',
         '/fines pay number:12 proof:(скриншот) comment:Оплатил в 12:00', 'fines_owner'),
        ('fines edit', 'Когда в штрафе ошибка в сумме или в причине.',
         '/fines edit number:12 amount:4000', 'fines_edit'),
        ('fines cancel', 'Когда штраф выписан по ошибке.',
         '/fines cancel number:12 reason:Ошибка', 'fines_edit'),
        ('fines list', 'Найти штрафы по статусу или участнику, например все просроченные.',
         '/fines list status:Просроченные', 'fines_staff'),
        ('fines export', 'Когда нужен отчёт по штрафам в виде таблицы Excel.',
         '/fines export period:30 дней', 'fines_staff'),
        ('fines stats', 'Оценить общую картину: сколько выписано, оплачено и кто должен.',
         '/fines stats period:30 дней', 'fines_staff'),
        ('fines notify', 'Если хотите получать (или не получать) сообщения о своих штрафах в личку.',
         '/fines notify enabled:True', 'all'),
        ('fines channel', 'Чтобы заявки на оплату и обжалование попадали в нужный канал.',
         '/fines channel channel:#штрафы-заявки', 'fines_settings'),
        ('fines access', 'Чтобы назначить тех, кто выписывает штрафы и рассматривает заявки.',
         '/fines access action:Выписывать штрафы target:@Куратор', 'fines_settings'),
        ('fines settings', 'Тонкая настройка: валюта, срок оплаты, уведомления, видимость причин.',
         '/fines settings currency:$ due_days:3 self_review:True', 'fines_settings'),
    ],
    "audit": [
        ('audit channel', 'Чтобы важные события дублировались в отдельный канал.',
         '/audit channel channel:#журнал', 'manager'),
        ('audit recent', 'Разобраться, кто и когда менял права, настройки и данные.',
         '/audit recent count:20 kind:Заморозка', 'viewer'),
    ],
    "cleanup": [
        ('cleanup status', 'Узнать, много ли места занимают данные и пора ли чистить.',
         '/cleanup status', 'viewer'),
        ('cleanup now', 'Когда нужно освободить место сразу или стереть записи за период.',
         '/cleanup now target:Журнал действий older_than_days:30', 'cleanup_settings'),
        ('cleanup auto', 'Чтобы журнал и старые штрафы чистились сами, без напоминаний.',
         '/cleanup auto target:Журнал действий frequency:Раз в неделю keep_days:30', 'cleanup_settings'),
        ('cleanup servers', 'Когда бота убрали с серверов, а их данные остались в файле.',
         '/cleanup servers', 'creator'),
        ('cleanup files', 'Когда на хостинге мало места из-за кэшей.',
         '/cleanup files', 'creator'),
    ],
    "family": [
        ('family marry', 'Для шутки, праздника или настоящей игровой свадьбы.',
         '/family marry user:@Мария ring:Бриллиантовое', 'all'),
        ('family adopt', 'Чтобы собрать семью: «родитель» и «ребёнок».',
         '/family adopt user:@Пётр', 'all'),
        ('family bestie', 'Чтобы закрепить дружбу: лучший друг один на человека.',
         '/family bestie user:@Иван', 'all'),
        ('family divorce', 'Если брак пора закончить.',
         '/family divorce', 'all'),
        ('family unbestie', 'Если дружба закончилась.',
         '/family unbestie', 'all'),
        ('family disown', 'Чтобы убрать связь «родитель и ребёнок».',
         '/family disown user:@Пётр', 'all'),
        ('family familytree', 'Показать всю семью одним взглядом.',
         '/family familytree user:@Пётр', 'all'),
        ('family profile', 'Посмотреть семейную карточку человека.',
         '/family profile user:@Мария', 'all'),
        ('family compatibility', 'Для развлечения: насколько вы подходите друг другу сегодня.',
         '/family compatibility user:@Мария', 'all'),
        ('family ship', 'Придумать и оценить пару из двух участников.',
         '/family ship user1:@Иван user2:@Мария', 'all'),
        ('family ring', 'Обновить кольцо к годовщине или заказать гравировку.',
         '/family ring style:Платиновое engraving:Навсегда', 'all'),
        ('family gift', 'Порадовать участника, особенно в праздник.',
         '/family gift user:@Иван item:Роза message:С праздником!', 'all'),
        ('family gifts', 'Посмотреть, что человеку дарили.',
         '/family gifts user:@Иван', 'all'),
        ('family settings', 'Если семейные команды должны работать только в одном канале.',
         '/family settings channel:#флуд gift_limit:5', 'family_settings'),
        ('family reset', 'Если человек ушёл или связи нужно очистить.',
         '/family reset user:@Иван', 'family_settings'),
    ],
    "creator": [
        ('creator owner_immunity', 'Если владельцу сервера нужно подчиняться тем же правилам, что и остальным.',
         '/creator owner_immunity enabled:False server_id:(из списка)', 'creator'),
        ('creator team_mode', 'Когда нужно оставить безграничные права только основному создателю.',
         '/creator team_mode enabled:True', 'primary'),
        ('creator servers', 'Обзор всех серверов, где работает бот.',
         '/creator servers', 'creator'),
        ('creator unfreeze', 'Аварийно снять заморозку на сервере.',
         '/creator unfreeze server_id:(из списка)', 'creator'),
        ('creator health', 'Если бот молчит или не пингует: проверить права в каналах.',
         '/creator health', 'creator'),
        ('creator welcome', 'Посмотреть приветствие для новых серверов.', '/creator welcome', 'creator'),
        ('creator backup', 'Сохранить копию данных прямо сейчас, например перед обновлением.',
         '/creator backup', 'creator'),
        ('creator restore', 'Вернуть данные из копии, если что-то пошло не так.',
         '/creator restore version:(из списка)', 'creator'),
        ('creator info', 'Проверить, какая версия запущена и жив ли бот.',
         '/creator info', 'creator'),
        ('creator presence_set', 'Показать в профиле бота, чем он «занимается».',
         '/creator presence_set type:Смотрит text:{next} · сбор: {collect}', 'creator'),
        ('creator presence_add', 'Чтобы статус менялся и показывал разное.',
         '/creator presence_add text:Штрафов в работе: {fines_open}', 'creator'),
        ('creator presence_remove', 'Убрать лишний текст из чередования, не трогая остальные.',
         '/creator presence_remove index:2', 'creator'),
        ('creator presence_clear', 'Убрать активность полностью.',
         '/creator presence_clear', 'creator'),
        ('creator presence_status', 'Показать бота в сети, неактивным или скрытым.',
         '/creator presence_status status:Не беспокоить', 'creator'),
        ('creator presence_interval', 'Ускорить или замедлить смену текстов.',
         '/creator presence_interval seconds:60', 'creator'),
        ('creator presence_show', 'Проверить, что сейчас показывается и какие тексты в очереди.',
         '/creator presence_show', 'creator'),
        ('creator presence_vars', 'Узнать, какие значения можно подставлять в текст статуса.',
         '/creator presence_vars', 'creator'),
    ],
}
HELP_PAGE = 4
HELP_QUICKSTART = [
    "`/ann channels` — задайте каналы объявлений и сбора",
    "`/ann schedule` и `/ann timezone` — день, время и часовой пояс",
    "`/ann access_fill_warn1`, `/ann access_lock`, `/ann access_send_announce` — кто вносит и отправляет",
    "`/ann preview` — проверьте объявление, затем `/ann status` — общая картина",
]


def live_command(path: str):
    """Зарегистрированная команда по пути вида «fines issue» или None."""
    parts = path.split()
    cmd = bot.tree.get_command(parts[0])
    for part in parts[1:]:
        cmd = cmd.get_command(part) if isinstance(cmd, app_commands.Group) else None
    return cmd


def live_paths() -> list:
    out = []
    for c in bot.tree.get_commands():
        if isinstance(c, app_commands.Group):
            out += [f"{c.name} {sub.name}" for sub in c.commands]
        else:
            out.append(c.name)
    return out


def help_integrity() -> list:
    """Расхождения между справкой и командами: чего нет в справке и что в справке устарело."""
    docs = {path for cmds in HELP_COMMANDS.values() for path, *_ in cmds}
    live = set(live_paths())
    msgs = [f"нет в справке: /{p}" for p in sorted(live - docs)]
    msgs += [f"в справке есть, а команды нет: /{p}" for p in sorted(docs - live)]
    bad = [k for cmds in HELP_COMMANDS.values() for _, _, _, k in cmds if k not in HELP_WHO]
    msgs += [f"неизвестный ключ доступа: {k}" for k in sorted(set(bad))]
    return msgs


def build_help(user: discord.Member, cfg: dict, cat: str, page: int = 0):
    emoji, title, summary, colour = HELP_CATEGORIES[cat]
    view = discord.ui.View(timeout=600)
    view.add_item(HelpSelect(cat))
    if cat == "overview":
        e = discord.Embed(title="📖 Справка по командам бота", colour=colour,
                          description="Выберите категорию в списке ниже или вызовите `/help category:…`.")
        lines = []
        for key, (em, name, short, _) in HELP_CATEGORIES.items():
            if key != "overview":
                lines.append(f"{em} **{name}** — {short} · команд: {len(HELP_COMMANDS[key])}")
        e.add_field(name="Категории", value="\n".join(lines)[:1024], inline=False)
        e.add_field(name="🚀 Быстрый старт", value="\n".join(HELP_QUICKSTART), inline=False)
        e.add_field(name="💡 Как читать справку",
                    value="`параметр*` — обязательный параметр, остальные необязательны.\n"
                          "✅ — команда доступна вам сейчас, 🔒 — нет (например, из-за заморозки или нехватки прав).\n"
                          "Команды без отметки зависят от доступа к конкретному списку или штрафу.", inline=False)
        e.set_footer(text="Полная инструкция — README в репозитории бота")
        return e, view
    cmds = HELP_COMMANDS[cat]
    pages = max(1, math.ceil(len(cmds) / HELP_PAGE))
    page = max(0, min(page, pages - 1))
    e = discord.Embed(title=f"{emoji} {title}", colour=colour,
                      description=f"{summary}\nКоманд в категории: **{len(cmds)}**")
    for path, purpose, example, who in cmds[page * HELP_PAGE:(page + 1) * HELP_PAGE]:
        live = live_command(path)
        desc = live.description if live else "—"
        params = ", ".join(f"`{p.display_name}`{'*' if p.required else ''}" for p in live.parameters) if live else ""
        label, check = HELP_WHO[who]
        badge = ""
        if check is not None and who != "all":
            badge = " · ✅ доступно вам" if check(user, cfg) else " · 🔒 сейчас недоступно вам"
        e.add_field(
            name=f"/{path}",
            value=(f"{cmd_mention(path, user.guild.id)}\n**{desc}**\n🎯 Когда пригодится: {purpose}\n🧩 Параметры: {params or 'нет'}\n"
                   f"💡 `{example}`\n👤 Кому: {label}{badge}")[:1024],
            inline=False)
    e.set_footer(text=f"Страница {page + 1}/{pages} · * — обязательный параметр" if pages > 1
                 else "* — обязательный параметр")
    if pages > 1:
        if page > 0:
            view.add_item(HelpPageButton(cat, page - 1, "◀ Назад"))
        if page < pages - 1:
            view.add_item(HelpPageButton(cat, page + 1, "Вперёд ▶"))
    return e, view


class HelpSelect(discord.ui.DynamicItem[discord.ui.Select], template=r"help:sel"):
    """Переключатель категорий прямо в сообщении справки."""

    def __init__(self, current: Optional[str] = None):
        options = [discord.SelectOption(label=name[:100], value=key, emoji=em, description=short[:100],
                                        default=(key == current))
                   for key, (em, name, short, _) in HELP_CATEGORIES.items()]
        super().__init__(discord.ui.Select(custom_id="help:sel", placeholder="Другая категория…", options=options,
                                           min_values=1, max_values=1, row=0))

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Select, match, /):
        return cls()

    async def callback(self, interaction: discord.Interaction):
        cfg = bot.store.cfg(interaction.guild_id)
        embed, view = build_help(interaction.user, cfg, self.item.values[0], 0)
        await redraw(interaction, embed=embed, view=view)


class HelpPageButton(discord.ui.DynamicItem[discord.ui.Button], template=r"help:p:(?P<cat>[a-z]+):(?P<page>\d+)"):
    def __init__(self, cat: str, page: int, label: str = "Стр."):
        super().__init__(discord.ui.Button(label=label, style=discord.ButtonStyle.secondary,
                                           custom_id=f"help:p:{cat}:{page}", row=1))
        self.cat, self.page = cat, page

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match, /):
        return cls(match["cat"], int(match["page"]), item.label or "Стр.")

    async def callback(self, interaction: discord.Interaction):
        cfg = bot.store.cfg(interaction.guild_id)
        if self.cat not in HELP_CATEGORIES:
            return await say(interaction, "ℹ️ Такой категории больше нет. Откройте `/help` заново.", ephemeral=True)
        embed, view = build_help(interaction.user, cfg, self.cat, self.page)
        await redraw(interaction, embed=embed, view=view)


@bot.tree.command(name="help", description="Справка по командам бота: выберите категорию")
@app_commands.describe(category="Категория команд")
@app_commands.choices(category=[app_commands.Choice(name=f"{em} {name}", value=key)
                                for key, (em, name, _, _) in HELP_CATEGORIES.items()])
@app_commands.guild_only()
async def cmd_help(i: discord.Interaction, category: app_commands.Choice[str]):
    cfg = bot.store.cfg(i.guild_id)
    embed, view = build_help(i.user, cfg, category.value, 0)
    await say(i, embed=embed, view=view, ephemeral=True)


def build_me(cfg: dict, member: discord.Member) -> discord.Embed:
    uid = member.id
    e = discord.Embed(title=f"🪪 {member.display_name}", colour=discord.Colour.blurple())
    e.set_thumbnail(url=member.display_avatar.url)

    if cfg["tax"]["enabled"]:
        e.add_field(name="💰 Налог", value=tax_status(cfg, uid), inline=False)

    fines = user_fines(cfg, uid)
    due = [x for x in fines if x["status"] == "active"]
    lines = []
    if due:
        lines.append(f"К оплате: **{money(cfg, sum(x['amount'] for x in due))}** ({len(due)} шт.)")
        late = sum(1 for x in due if is_overdue(x))
        if late:
            lines.append(f"⚠️ Просрочено: {late}")
        dates = [x["due"] for x in due if x.get("due") and not is_overdue(x)]
        if dates:
            lines.append(f"⏰ Ближайший срок: <t:{int(min(dates))}:f>")
    for status in ("pending", "payment", "appeal"):
        n = sum(1 for x in fines if x["status"] == status)
        if n:
            em, name = FINE_STATUSES[status]
            lines.append(f"{em} {name}: {n}")
    if lines:
        lines.append(f"Подробнее: {cmd_mention('fines profile')}")
    e.add_field(name="💸 Штрафы", value="\n".join(lines) or "Ничего не ждёт вас 🎉", inline=False)

    places = []
    for r in cfg["rosters"].values():
        # неопубликованный список виден только тем, у кого есть к нему доступ
        if not (r["message_id"] or roster_can_view(member, cfg, r)):
            continue
        for sec in r["sections"]:
            for ent in sec["entries"]:
                if ent["user"] == uid:
                    extra = " · ".join(x for x in (ent.get("role"), ent.get("rank")) if x)
                    places.append(f"• **{r['name']}** → {sec['title']}" + (f" ({extra})" if extra else ""))
    if len(places) > 10:
        places = places[:10] + [f"…и ещё {len(places) - 10}"]
    e.add_field(name="📚 Составы", value="\n".join(places)[:1024] or "Вас нет ни в одном списке", inline=False)

    if fam(cfg)["enabled"]:
        sp, friend = spouse_of(cfg, uid), bestie_of(cfg, uid)
        parents, kids = parents_of(cfg, uid), children_of(cfg, uid)
        rows = []
        if sp:
            rows.append(f"💍 В браке с <@{sp}>")
        if friend:
            rows.append(f"🤝 Лучший друг: <@{friend}>")
        if parents:
            rows.append(f"👨‍👧 Родители: {mentions(parents)}")
        if kids:
            rows.append(f"🧒 Дети: {mentions(kids[:10])}" + (f" и ещё {len(kids) - 10}" if len(kids) > 10 else ""))
        e.add_field(name="💞 Семья", value="\n".join(rows) or "Пока никого", inline=False)
    return e


@bot.tree.command(name="me", description="Моя карточка: штрафы, составы и семья")
@app_commands.guild_only()
async def cmd_me(i: discord.Interaction):
    cfg = bot.store.cfg(i.guild_id)
    view = discord.ui.View(timeout=None)
    if cfg["tax"]["enabled"]:
        view.add_item(TaxMenuButton("pay"))
    view.add_item(TaxMenuButton("fines"))
    if cfg["ideas"]["channel"]:
        view.add_item(IdeaOpenButton())
    await say(i, embed=build_me(cfg, i.user), view=view, ephemeral=True,
                                  allowed_mentions=discord.AllowedMentions.none())


install_error_handlers()


if __name__ == "__main__":
    token = os.getenv("DISCORD_TOKEN")
    if not token:
        raise SystemExit("Укажите DISCORD_TOKEN в .env")
    bot.run(token)
