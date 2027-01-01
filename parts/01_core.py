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
        for section in ("vacations", "digest"):
            for k, v in DEFAULTS[section].items():
                c.setdefault(section, {}).setdefault(k, copy.deepcopy(v))
        c.setdefault("proofs", {})
        for section in ("undo", "alerts"):
            for k, v in DEFAULTS[section].items():
                c.setdefault(section, {}).setdefault(k, copy.deepcopy(v))
        c.setdefault("notify_off", {})
        for section in ("birthdays", "giveaways"):
            for k, v in DEFAULTS[section].items():
                c.setdefault(section, {}).setdefault(k, copy.deepcopy(v))
        for k, v in DEFAULTS["events"].items():
            c.setdefault("events", {}).setdefault(k, copy.deepcopy(v))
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
              "settings": "⚙️", "roster": "📚", "publish": "📣", "tax": "💰", "ideas": "💡", "vacation": "🌴", "events": "🎮"}
KIND_NAMES = {"cleanup": "Очистка хранилища", "fines": "Штрафы", "freeze": "Заморозка", "immunity": "Иммунитет и привилегии", "access": "Выдача доступа",
              "creator": "Действия создателя", "action": "Сбор и объявления", "settings": "Настройки",
              "roster": "Списки составов", "publish": "Публикации", "tax": "Налог", "ideas": "Предложения", "vacation": "Отпуска", "events": "Сборы"}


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


def backup_zone() -> str:
    """Часовой пояс для дат копий (общий на весь бот)."""
    return bot.store.glob.get("backup_tz") or "UTC"


def backup_time(when: datetime) -> str:
    zone = backup_zone()
    offset = when.astimezone(ZoneInfo(zone)).strftime("%z")
    label = "UTC" if zone == "UTC" else f"UTC{offset[:3]}:{offset[3:]}"
    return f"{when.astimezone(ZoneInfo(zone)):%d.%m.%Y %H:%M} {label}"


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
        body = {"message": f"Копия данных {backup_time(datetime.now(ZoneInfo('UTC')))}",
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


