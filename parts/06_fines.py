# ───────────────────────────── штрафы (/fines) ─────────────────────────────
# Жизненный цикл штрафа:
#   выписан уполномоченным (⏳ На рассмотрении) -> одобрен (📄 Выписан) или отклонён (❌)
#   📄 Выписан -> участник оплачивает (фото) -> 🧾 Оплата на проверке -> ✅ Оплачен (или обратно в 📄 Выписан)
#   📄 Выписан -> участник обжалует -> ⚖️ Обжалуется -> 🚫 Отменён (или обратно в 📄 Выписан, повторно обжаловать нельзя)
#   📄 Выписан и срок оплаты истёк -> отметка «просрочен» и напоминания
# Профиль, очередь и списки — эфемерные сообщения. Заявки на оплату и обжалование уходят в единый канал с пингом
# уполномоченных. Права: создатель бота и его команда, владелец сервера (с иммунитетом) — без ограничений;
# остальные — по спискам доступа из /fines settings; при заморозке администраторы без явного доступа ничего изменить не могут.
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
    администраторы — в обычном режиме; при заморозке — только указанные в списках (/fines settings)."""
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
def attachment_ref(url: str) -> str:
    """Картинка из вложения того же сообщения. По прямой ссылке Discord показал бы файл ещё и отдельно."""
    return "attachment://" + url.split("?")[0].rsplit("/", 1)[-1]


def keep_proof(embed: discord.Embed, message) -> discord.Embed:
    """Перед правкой карточки возвращает привязку картинки к вложению."""
    if message.attachments:
        embed.set_image(url=attachment_ref(message.attachments[0].filename))
    return embed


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
        e.set_image(url=attachment_ref(req["proof_url"]))
    if dec:
        e.add_field(name="Решение", value=f"{dec['text']} — <@{dec['by']}> · <t:{dec['ts']}:f>", inline=False)
    else:
        e.set_footer(text="Ожидает решения уполномоченных")
    if req.get("repeat"):
        e.add_field(name="⚠️ Повторный скриншот", value=req["repeat"], inline=False)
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


def request_card(cfg: dict, f: dict, req: dict, view: Optional[discord.ui.View]) -> dict:
    """Аргументы отправки или правки карточки заявки. С картинкой это карточка нового формата (Components V2):
    в ней файл виден только там, куда вставлен, и не дублируется после правки."""
    embed = request_embed(cfg, f, req)
    if not req.get("v2"):
        return {"embed": embed, "view": view}
    return {"view": boxed(embed, list(view.children) if view else [], req.get("top"))}


async def sync_request(guild: discord.Guild, cfg: dict, f: dict):
    """Обновляет карточку заявки в канале после решения, принятого не из самой карточки."""
    req = f.get("req")
    ch = guild.get_channel(req["channel"]) if req else None
    if ch is None or not req.get("message"):
        return
    try:
        await ch.get_partial_message(req["message"]).edit(**request_card(cfg, f, req, None),
                                                         allowed_mentions=discord.AllowedMentions.none())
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
    if items:
        view.add_item(BulkButton())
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
        return "⚠️ Канал для заявок не настроен. Сообщите уполномоченным: его задают в `/fines settings`."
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
    before = copy.deepcopy(f)
    await decide(i.guild, cfg, f, i.user, act, note)
    undo = undo_save(cfg, {"kind": "fine", "key": str(f["id"]), "by": i.user.id, "before": before,
                           "after": copy.deepcopy(fine_state(f))})
    if in_channel and f.get("req") and f["req"].get("decision"):
        return await rewrite(i, **request_card(cfg, f, f["req"], undo_view(undo)),
                             allowed_mentions=discord.AllowedMentions.none())
    elif ctx and ctx.startswith("q"):
        embed, view = build_queue(i.guild, cfg, i.user, int(ctx[1:] or 0))
        await rewrite(i, embed=embed, view=view)
        await sync_request(i.guild, cfg, f)
    else:
        embed, view = build_profile(i.guild, cfg, f["user"], i.user, page_of(cfg, f))
        await rewrite(i, embed=embed, view=view)
        await sync_request(i.guild, cfg, f)
    await follow(i, f"Решение по штрафу #{f['id']} принято. Если ошиблись, его можно отменить в течение часа.",
                 view=undo_view(undo), ephemeral=True)


async def submit_request(guild: discord.Guild, cfg: dict, f: dict, actor: discord.Member, kind: str, text: str,
                         att: Optional[discord.Attachment]):
    """Отправляет заявку (оплата / обжалование) в общий канал. При ошибке данные штрафа не меняются."""
    ch = guild.get_channel(cfg["fines"]["channel"] or 0)
    if ch is None:
        raise FineError("Канал для заявок не настроен или недоступен. Сообщите уполномоченным: `/fines settings`.")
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
    digest, seen = await proof_check(cfg, att) if att is not None else (None, None)
    req = {"kind": kind, "channel": ch.id, "message": None, "text": text.strip(),
           "proof_url": f"attachment://{name}" if name else None, "decision": None,
           "repeat": proof_warning(seen) if seen else None}
    pings = review_pings(cfg)
    head = ("💳 Новая оплата штрафа" if kind == "payment" else "⚖️ Новое обжалование штрафа")
    content = f"{pings}\n{head} #{f['id']}" if pings else f"{head} #{f['id']} (уполномоченные не заданы: `/fines settings`)"
    try:
        if file:
            req.update(v2=True, top=content)
            card_args = request_card(cfg, f, req, request_view(f["id"], kind))
        else:
            card_args = {"content": content, **request_card(cfg, f, req, request_view(f["id"], kind))}
        # в новой карточке пингуются только проверяющие: сам участник упомянут внутри без пинга
        acc = cfg["fines"]["access"]["review"]
        msg = await ch.send(**card_args, file=file or discord.utils.MISSING, allowed_mentions=discord.AllowedMentions(
            users=[discord.Object(u) for u in acc["users"]], roles=True))
    except discord.Forbidden:
        raise FineError("У бота нет прав писать в канал заявок.")
    except discord.HTTPException as e:
        raise FineError(f"Не удалось отправить заявку: {e}")
    req["message"] = msg.id
    if digest:
        proof_save(cfg, digest, actor.id, msg.jump_url)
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


@fn.command(name="settings", description="Настройки штрафов: панель")
async def cmd_f_settings(i: discord.Interaction):
    await open_setup(i, "fineset")


