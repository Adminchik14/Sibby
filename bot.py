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
import secrets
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
BOT_VERSION = "24.0009-alpha"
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
    "vacations": {"channel": None, "items": {}, "next_id": 1, "shown": []},   # отпуска (кнопка в /me)
    "digest": {"channel": None, "last": ""},      # итоги недели семьи
    "proofs": {},            # отпечатки присланных скриншотов
    "birthdays": {"channel": None, "role": None, "hour": 10, "items": {}, "last": "", "wearing": [],
                  "tax_free": False, "text": "Сегодня день рождения у {user}! 🎂\nСемья поздравляет и желает удачи."},
    "giveaways": {"items": {}, "next_id": 1, "access": {"users": [], "roles": []}},
    "undo": {"items": {}, "next_id": 1},      # решения, которые ещё можно отменить
    "alerts": {"seen": {}},                   # о каких проблемах уже сообщали
    "notify_off": {},                         # какие личные сообщения участник отключил
    "events": {"channel": None, "role": None, "items": {}, "next_id": 1, "stats": {},   # сборы (/event)
               "access": {"users": [], "roles": []}},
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


# ───────────────────────────── части бота ─────────────────────────────
# Код разделён на файлы в папке parts/. Это части одной программы, а не отдельные модули: они выполняются
# по порядку в общем пространстве имён, поэтому импорты между ними не нужны. Порядок менять нельзя.
PARTS = [
    "01_core",       # Хранилище, права, журнал, оформление, объявление, сбор, копии
    "02_client",     # Клиент Discord, планировщик, статус
    "03_announce",   # Команды /ann
    "04_rosters",    # Составы
    "05_admin",      # Заморозка, статус бота, действия создателя, журнал
    "06_fines",      # Штрафы
    "07_cleanup",    # Очистка
    "08_family",     # Семья
    "09_tax",        # Налог
    "10_ideas",      # Цвета и предложения
    "11_panels",     # Приветствие, напоминания, кабинет лидера, панель настроек
    "12_extras",     # Отпуска, скриншоты, итоги недели, ошибки, восстановление, история
    "13_manage",     # Панели составов и создателя
    "14_help",       # Справка
    "15_events",     # Сборы: лига семей и облава
    "16_fun",        # Дни рождения и розыгрыши
    "17_safety",     # Репетиция, отмена решений, сигналы о поломках, уведомления
    "18_bulk",       # Решения по нескольким штрафам
    "19_menus",      # Контекстные меню (ПКМ → Приложения)
    "20_dm",         # Личные сообщения: /summary и подсказки
]


def load_parts():
    folder = Path(__file__).resolve().parent / "parts"
    for name in PARTS:
        path = folder / f"{name}.py"
        if not path.is_file():
            raise SystemExit(f"Не найден файл parts/{name}.py: загрузите на хостинг всю папку parts")
        exec(compile(path.read_text(encoding="utf-8"), str(path), "exec"), globals())


load_parts()

install_error_handlers()


if __name__ == "__main__":
    token = os.getenv("DISCORD_TOKEN")
    if not token:
        raise SystemExit("Укажите DISCORD_TOKEN в .env")
    bot.run(token)
