# ───────────────────────────── контекстные меню ─────────────────────────────
# ПКМ по участнику или сообщению → «Приложения». Это быстрый путь к тем же командам: права и заморозка
# проверяются внутри них. Discord и discord.py ограничивают число пунктов (сейчас до 5 каждого вида).


def _can_tax(member, cfg) -> bool:
    return tax_ok(member, cfg, "review") or tax_ok(member, cfg, "manage")


def _can_fines(member, cfg) -> bool:
    return fines_ok(member, cfg, "issue") or fines_ok(member, cfg, "review")


def member_card(cfg: dict, viewer: discord.Member, target: discord.Member) -> discord.Embed:
    """Карточка участника. Чужие налог, штрафы и сборы видят только те, у кого есть на это права."""
    e = build_me(cfg, target, viewer)
    if viewer.id != target.id:
        allowed = {"💰 Налог": _can_tax(viewer, cfg), "🌴 Отпуск": _can_tax(viewer, cfg),
                   "💸 Штрафы": _can_fines(viewer, cfg), "🎮 Сборы": event_ok(viewer, cfg)}
        for n in range(len(e.fields) - 1, -1, -1):
            if not allowed.get(e.fields[n].name, True):
                e.remove_field(n)
    joined = getattr(target, "joined_at", None)
    if joined:
        e.description = f"<@{target.id}> · на сервере с <t:{int(joined.timestamp())}:d>"
    return e


class CardView(discord.ui.View):
    def __init__(self, cfg: dict, viewer: discord.Member, target: discord.Member):
        super().__init__(timeout=600)
        self.user_id, self.target = viewer.id, target
        own = viewer.id == target.id
        if own or _can_tax(viewer, cfg):
            self.button("История налога", "📜", self.history)
        if own or _can_fines(viewer, cfg):
            self.button("Штрафы", "💳", self.fines)
        if cfg["tax"]["enabled"] and tax_ok(viewer, cfg, "manage"):
            self.button("Освободить от налога", "🏖", self.exempt)
        if self.editable(viewer, cfg):
            self.button("В состав", "📚", self.to_roster)

    def button(self, label, emoji, action):
        b = discord.ui.Button(label=label, emoji=emoji, style=discord.ButtonStyle.secondary)

        async def cb(i):
            await action(i)
        b.callback = cb
        self.add_item(b)

    async def interaction_check(self, i: discord.Interaction) -> bool:
        return i.user.id == self.user_id

    @staticmethod
    def editable(member, cfg) -> list:
        return [(k, r) for k, r in cfg["rosters"].items() if r["sections"]
                and roster_access_ok(member, cfg, r, "edit")]

    async def history(self, i):
        await cmd_tax_history.callback(i, self.target)

    async def fines(self, i):
        await cmd_f_profile.callback(i, self.target)

    async def exempt(self, i):
        if not tax_ok(i.user, bot.store.cfg(i.guild_id), "manage"):
            return await say(i, tax_deny(bot.store.cfg(i.guild_id), "manage"), ephemeral=True)
        await i.response.send_modal(ExemptModal(self.target))

    async def to_roster(self, i):
        lists = self.editable(i.user, bot.store.cfg(i.guild_id))
        if not lists:
            return await say(i, "🚫 Нет списков, в которые вы можете вносить людей.", ephemeral=True)
        await say(i, f"📚 Куда добавить {self.target.mention}?", view=RosterAdd(i.user.id, self.target, lists),
                  ephemeral=True, allowed_mentions=discord.AllowedMentions.none())


class RosterAdd(discord.ui.View):
    def __init__(self, user_id: int, target, lists: list):
        super().__init__(timeout=300)
        self.user_id, self.target = user_id, target
        options = [discord.SelectOption(label=f"{r['name']} → {s['title']}"[:100], value=f"{k}|{s['id']}")
                   for k, r in lists for s in r["sections"]][:25]
        sel = discord.ui.Select(placeholder="Список и секция", options=options)

        async def cb(i):
            key, section = sel.values[0].split("|", 1)
            await cmd_r_add.callback(i, key, section, self.target)      # права проверяются внутри
        sel.callback = cb
        self.add_item(sel)

    async def interaction_check(self, i: discord.Interaction) -> bool:
        return i.user.id == self.user_id


def _whole(raw: str, low: int, high: int) -> Optional[int]:
    if not re.fullmatch(r"-?[0-9]{1,10}", raw.strip()):
        return None
    value = int(raw)
    return value if low <= value <= high else None


class ExemptModal(discord.ui.Modal, title="Освобождение от налога"):
    weeks = discord.ui.TextInput(label="На сколько недель (0 — отменить)", default="1", max_length=3)

    def __init__(self, target):
        super().__init__()
        self.target = target

    async def on_submit(self, i: discord.Interaction):
        weeks = _whole(self.weeks.value, 0, 520)
        if weeks is None:
            return await say(i, "❌ Число недель — от 0 до 520.", ephemeral=True)
        await cmd_tax_exempt.callback(i, self.target, weeks, False)


class TaxAddModal(discord.ui.Modal, title="Зачесть налог"):
    weeks = discord.ui.TextInput(label="Недель (со знаком «-», чтобы снять)", default="1", max_length=4)

    def __init__(self, target):
        super().__init__()
        self.target = target

    async def on_submit(self, i: discord.Interaction):
        weeks = _whole(self.weeks.value, -520, 520)
        if not weeks:
            return await say(i, "❌ Число недель — от -520 до 520, кроме нуля.", ephemeral=True)
        await cmd_tax_add.callback(i, self.target, weeks)


class FineModal(discord.ui.Modal, title="Выписать штраф"):
    amount = discord.ui.TextInput(label="Сумма", max_length=10)
    reason = discord.ui.TextInput(label="Причина", style=discord.TextStyle.paragraph, min_length=3, max_length=200)
    days = discord.ui.TextInput(label="Срок оплаты в днях (пусто — обычный)", required=False, max_length=3)

    def __init__(self, target, link: str = ""):
        super().__init__()
        self.target, self.link = target, link

    async def on_submit(self, i: discord.Interaction):
        amount = _whole(self.amount.value.replace(" ", ""), 1, 1_000_000_000)
        days = _whole(self.days.value, 0, 365) if self.days.value.strip() else None
        reason = self.reason.value.strip()
        if amount is None or (self.days.value.strip() and days is None) or len(reason) < 3:
            return await say(i, "❌ Проверьте сумму (целое число), причину (от 3 знаков) и срок (0–365 дней).",
                             ephemeral=True)
        if self.link:
            reason = f"{reason} · сообщение: {self.link}"
        await cmd_f_issue.callback(i, self.target, amount, reason, days)


class FamilyMenu(discord.ui.View):
    def __init__(self, user_id: int, target):
        super().__init__(timeout=300)
        self.user_id, self.target = user_id, target
        for label, emoji, command in (("Предложить брак", "💍", cmd_fm_marry), ("Дружба", "🤝", cmd_fm_bestie),
                                      ("Усыновить", "👨‍👧", cmd_fm_adopt), ("Совместимость", "💞", cmd_fm_compat),
                                      ("Семейный профиль", "🏠", cmd_fm_profile)):
            b = discord.ui.Button(label=label, emoji=emoji, style=discord.ButtonStyle.secondary)

            async def cb(i, command=command):
                await command.callback(i, self.target)              # ограничения канала проверяются внутри
            b.callback = cb
            self.add_item(b)
        choices = next(p for p in cmd_fm_gift.parameters if p.name == "item").choices
        sel = discord.ui.Select(placeholder="Сделать подарок…", options=[
            discord.SelectOption(label=c.name[:100], value=str(c.value)) for c in choices[:25]])

        async def gift(i):
            choice = next(c for c in choices if str(c.value) == sel.values[0])
            await cmd_fm_gift.callback(i, self.target, choice)
        sel.callback = gift
        self.add_item(sel)

    async def interaction_check(self, i: discord.Interaction) -> bool:
        return i.user.id == self.user_id


async def _not_bot(i: discord.Interaction, target) -> bool:
    if getattr(target, "bot", False):
        await say(i, "ℹ️ Для ботов это не работает.", ephemeral=True)
        return False
    return True


@bot.tree.context_menu(name="Карточка участника")
@app_commands.guild_only()
async def menu_card(i: discord.Interaction, user: discord.Member):
    if not await _not_bot(i, user):
        return
    cfg = bot.store.cfg(i.guild_id)
    await say(i, embed=member_card(cfg, i.user, user), view=CardView(cfg, i.user, user), ephemeral=True,
              allowed_mentions=discord.AllowedMentions.none())


@bot.tree.context_menu(name="Выписать штраф")
@app_commands.guild_only()
async def menu_fine(i: discord.Interaction, user: discord.Member):
    cfg = bot.store.cfg(i.guild_id)
    if not fines_ok(i.user, cfg, "issue"):
        return await say(i, deny_fines(cfg, "issue"), ephemeral=True)
    if await _not_bot(i, user):
        await i.response.send_modal(FineModal(user))


@bot.tree.context_menu(name="Зачесть налог")
@app_commands.guild_only()
async def menu_tax(i: discord.Interaction, user: discord.Member):
    cfg = bot.store.cfg(i.guild_id)
    if not cfg["tax"]["enabled"]:
        return await say(i, "ℹ️ Учёт налога не включён.", ephemeral=True)
    if not tax_ok(i.user, cfg, "manage"):
        return await say(i, tax_deny(cfg, "manage"), ephemeral=True)
    if await _not_bot(i, user):
        await i.response.send_modal(TaxAddModal(user))


@bot.tree.context_menu(name="Семья")
@app_commands.guild_only()
async def menu_family(i: discord.Interaction, user: discord.Member):
    cfg = bot.store.cfg(i.guild_id)
    if (err := family_gate(i, cfg)):
        return await say(i, err, ephemeral=True)
    if await _not_bot(i, user):
        await say(i, f"💞 Что сделать с участником {user.mention}?", view=FamilyMenu(i.user.id, user),
                  ephemeral=True, allowed_mentions=discord.AllowedMentions.none())


@bot.tree.context_menu(name="Штраф за сообщение")
@app_commands.guild_only()
async def menu_fine_message(i: discord.Interaction, message: discord.Message):
    cfg = bot.store.cfg(i.guild_id)
    if not fines_ok(i.user, cfg, "issue"):
        return await say(i, deny_fines(cfg, "issue"), ephemeral=True)
    author = message.author
    if not isinstance(author, discord.Member):
        author = await resolve_member(i.guild, author.id)
    if author is None:
        return await say(i, "ℹ️ Автора сообщения нет на сервере.", ephemeral=True)
    if await _not_bot(i, author):
        await i.response.send_modal(FineModal(author, message.jump_url))
