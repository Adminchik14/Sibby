# ───────────────────────────── приветствие на новом сервере ─────────────────────────────
WELCOME_SECTIONS = [
    ("📣 Объявления", "Сбор списков и отправка по расписанию", ("ann settings", "ann status")),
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
        if not level or not wants(cfg, uid, "tax_remind"):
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
            try:
                await refresh_away_marks(guild, bot.store.cfg(guild.id))
            except Exception:
                log.exception("Отметки отпусков не обновлены (guild %s)", gid)
            try:                  # отдельно: сбой напоминания не должен останавливать карточку
                await live_update(guild, bot.store.cfg(guild.id))
            except Exception:
                log.exception("Живая карточка не обновлена (guild %s)", gid)


@tax_watch.before_loop
async def before_tax_watch():
    await bot.wait_until_ready()


# ───────────────────────────── кабинет лидера (/dashboard) ─────────────────────────────
DASH_BUTTONS = {"tax": ("Налог", "💰"), "report": ("Сводка", "📊"), "rehearsal": ("Репетиция", "🎭"), "fines": ("Штрафы", "💳"),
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
        acts.insert(2, "rehearsal")
    view = discord.ui.View(timeout=None)
    for act in acts + ["refresh"]:
        view.add_item(DashButton(act))
    return e, view


class DashButton(discord.ui.DynamicItem[discord.ui.Button], template=r"dash:(?P<act>tax|report|rehearsal|fines|ideas|refresh)"):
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
        if self.act == "rehearsal":
            return await tax_rehearsal(i)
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
    "look": ("🎨 Объявление: вид", "Оформление, тексты условий и пустые поля"),
    "pings": ("🔔 Объявление: пинги", "Кого упоминать и когда напоминать о сборе"),
    "tax": ("💰 Налог: основное", "Кто платит и куда приходят заявки"),
    "taxmore": ("🧮 Налог: сумма и неделя", "Сумма, неделя, отпуска и итоги недели"),
    "roles": ("🎖 Налог: роли", "Штрафные и ранговые роли"),
    "fineset": ("💳 Штрафы", "Правила, уведомления, валюта и срок"),
    "ideas": ("💡 Предложения", "Канал, пауза и анонимность"),
    "events": ("🎮 Сборы", "Канал и роль для сборов на лигу и облаву"),
    "birthdays": ("🎂 Дни рождения", "Поздравления, роль именинника и подарок"),
    "style": ("🖌 Оформление", "Цвета и баннеры сообщений"),
    "cleanup": ("🧹 Очистка", "Журнал, завершённые штрафы и автоочистка"),
    "access": ("🔑 Доступы", "Кому что разрешено: выберите действие"),
}
ACCESS_TARGETS = {key: (f"Объявления: {name}", lambda c, key=key: c["access"][key]) for key, name in ACTIONS}
ACCESS_TARGETS.update({
    "tax_review": ("Налог: проверять оплату", lambda c: c["tax"]["access"]["review"]),
    "tax_manage": ("Налог: вносить вручную", lambda c: c["tax"]["access"]["manage"]),
    "fines_issue": ("Штрафы: выписывать", lambda c: c["fines"]["access"]["issue"]),
    "fines_review": ("Штрафы: рассматривать", lambda c: c["fines"]["access"]["review"]),
    "ideas": ("Предложения: рассматривать", lambda c: c["ideas"]["access"]),
    "events": ("Сборы: создавать и вести", lambda c: c["events"]["access"]),
    "giveaways": ("Розыгрыши: создавать и вести", lambda c: c["giveaways"]["access"]),
})


def setup_checklist(cfg: dict) -> list:
    """[(готово, пункт)] — что нужно для работы бота."""
    t = cfg["tax"]
    out = [(bool(cfg["announce_channel"] and cfg["collect_channel"]), "каналы объявления и сбора"),
           (bool(cfg["log_channel"]), "канал журнала"),
           (bool(cfg["fines"]["channel"]), "канал заявок по штрафам")]
    out.append((t["enabled"], "учёт налога включён" if t["enabled"] else
                "учёт налога: не задано " + ", ".join(tax_missing(cfg)) if tax_missing(cfg)
                else "учёт налога выключен (раздел «Налог: сумма и неделя»)"))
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
                ("Сумма за неделю", money(cfg, t["amount"]))],
        "roles": [("Штрафная №1", role(t["role1"])), ("Штрафная №2", role(t["role2"])),
                  ("Ранговые", " ".join(f"<@&{x}>" for x in t["rank_roles"]) or "не выбраны"),
                  ("Ранг при долге", "снимается и возвращается" if t["rank_mode"] == "remove" else "остаётся")],
        "taxmore": [("Учёт налога", "включён" if t["enabled"] else "выключен"),
                    ("Сумма за неделю", money(cfg, t["amount"])),
                    ("Неделя начинается", WEEKDAY_NAMES[t["week_start"]].lower()),
                    ("Заявки на отпуск", ch(cfg["vacations"]["channel"]) if cfg["vacations"]["channel"]
                     else "в канал заявок по налогу"),
                    ("Итоги недели", ch(cfg["digest"]["channel"]))],
        "fineset": [("Валюта", cfg["fines"]["currency"] or "—"),
                    ("Срок оплаты", f"{cfg['fines']['due_days']} дн." if cfg["fines"]["due_days"] else "без срока"),
                    ("Канал заявок", ch(cfg["fines"]["channel"]) + " (меняется в разделе «Каналы»)")],
        "ideas": [("Канал", ch(cfg["ideas"]["channel"])),
                  ("Пауза", f"{cfg['ideas']['cooldown']} мин."),
                  ("Анонимные", "разрешены" if cfg["ideas"]["anonymous"] else "запрещены")],
        "events": [("Канал", ch(cfg["events"]["channel"]) if cfg["events"]["channel"] else "где вызвана `/event`"),
                   ("Пинг роли", role(cfg["events"]["role"])), ("Организаторы", "раздел «Доступы»")],
        "birthdays": [("Канал поздравлений", ch(cfg["birthdays"]["channel"])),
                      ("Роль на день", role(cfg["birthdays"]["role"])),
                      ("Час поздравления", f"{cfg['birthdays']['hour']}:00 ({cfg['tz']})"),
                      ("Неделя без налога в подарок", "да" if cfg["birthdays"]["tax_free"] else "нет"),
                      ("Указали дату", str(len(cfg["birthdays"]["items"])))],
        "style": lambda: [(n, ("#" + cfg["style"]["colours"][k] if k in cfg["style"]["colours"] else "обычный цвет")
                           + (" · баннер" if k in cfg["style"]["banners"] else "")) for k, n in STYLE_NAMES.items()],
        "cleanup": lambda: [("Записей в журнале", str(len(cfg["journal"])))] + [
            (f"Автоочистка · {n}", f"каждые {cfg['cleanup'][k]['every_days']} дн."
             if cfg["cleanup"][k]["every_days"] else "выключена") for k, n in CLEAN_TARGETS.items()],
        "look": lambda: [("Заголовок", cfg["embed_title"] or "нет"), ("Цвет", cfg["embed_colour"]),
                         ("Картинка", "есть" if cfg["embed_image"] else "нет")]
        + [(f"Если пусто «{n}»", cfg["fallbacks"][k][:100]) for k, n in FIELDS],
        "pings": lambda: [("Роли над объявлением", " ".join(f"<@&{x}>" for x in cfg["ping_roles"]) or "нет"),
                          ("Пинг вносящих при сборе", "да" if cfg["collect_ping"] else "нет"),
                          ("Незафиксированные списки", "использовать" if cfg["use_unfixed"] else "не использовать"),
                          ("Напоминание о сборе", f"за {cfg['remind']} мин." if cfg["remind"] else "выключено")],
        "access": lambda: [(n, format_access(get(cfg))[:250]) for n, get in ACCESS_TARGETS.values()],
    }
    values = values[page]() if callable(values[page]) else values[page]
    title, about = SETUP_PAGES[page]
    todo = setup_checklist(cfg)
    e = discord.Embed(title=f"🧭 Настройка · {title}", colour=discord.Colour.from_rgb(88, 101, 242),
                      description=about + "\n\n" + "\n".join(f"▸ **{n}:** {v}" for n, v in values))
    e.add_field(name=f"Готовность: {sum(1 for ok, _ in todo if ok)} из {len(todo)}",
                value="\n".join(f"{'✅' if ok else '⬜'} {text}" for ok, text in todo), inline=False)
    return e


class SetupView(discord.ui.View):
    def __init__(self, guild: discord.Guild, cfg: dict, user_id: int, page: str = "channels",
                 action: str = "fill_warn1"):
        super().__init__(timeout=900)
        self.user_id, self.page, self.action = user_id, page, action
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
        view = SetupView(i.guild, cfg, self.user_id, page, self.action)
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
        zones = [(z, f"{label} ({tz_offset_label(z)})") for label, z in TZ_POPULAR[:25]]
        self.choice(2, "Пояс", zones, cfg["tz"], lambda c, v: c.__setitem__("tz", v), after_schedule=True)
        hours = sorted({0, 3, 6, 12, 24, 48, 72, cfg["tax"]["remind_hours"]})
        self.choice(3, "Напоминание о налоге", [(x, f"за {x} ч." if x else "выключено") for x in hours],
                    cfg["tax"]["remind_hours"], lambda c, v: c["tax"].__setitem__("remind_hours", int(v)))

        async def ask(i):
            ok, why = ann_decision(i.user, bot.store.cfg(i.guild_id), "setup")
            if not ok:
                return await say(i, why, ephemeral=True)
            await i.response.send_modal(SetupTimeModal(self, bot.store.cfg(i.guild_id)))
        self.button(4, "Время, сбор и другой пояс", discord.ButtonStyle.primary, ask)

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

    def page_look(self, guild, cfg):
        for row, label, modal in ((1, "Оформление", EmbedModal), (2, "Тексты условий", RulesModal),
                                  (3, "Если список пуст", FallbackModal)):
            async def open_modal(i, modal=modal):
                current = bot.store.cfg(i.guild_id)
                ok, why = ann_decision(i.user, current, "setup")
                if not ok:
                    return await say(i, why, ephemeral=True)
                await i.response.send_modal(modal(current))
            self.button(row, label, discord.ButtonStyle.primary, open_modal)

    def page_pings(self, guild, cfg):
        self.roles(guild, 1, "Роли, которые пинговать над объявлением", cfg["ping_roles"],
                   lambda c, v: c.__setitem__("ping_roles", [r.id for r in v]))
        yes_no = [("yes", "да"), ("no", "нет")]
        self.choice(2, "Пинг вносящих", yes_no, "yes" if cfg["collect_ping"] else "no",
                    lambda c, v: c.__setitem__("collect_ping", v == "yes"))
        self.choice(3, "Брать незафиксированное", yes_no, "yes" if cfg["use_unfixed"] else "no",
                    lambda c, v: c.__setitem__("use_unfixed", v == "yes"))

        def remind(c, v):
            if int(v) and int(v) >= c["lead"]:
                return f"Сбор создаётся за {c['lead']} мин., напоминание должно быть позже."
            c["remind"] = int(v)
        minutes = sorted({0, 5, 10, 15, 30, 60, 120, cfg["remind"]})
        self.choice(4, "Напоминание о сборе", [(x, f"за {x} мин." if x else "выключено") for x in minutes],
                    cfg["remind"], remind)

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

    def page_taxmore(self, guild, cfg):
        t = cfg["tax"]
        self.choice(1, "Начало недели", list(enumerate(WEEKDAY_NAMES)), t["week_start"],
                    lambda c, v: c["tax"].__setitem__("week_start", int(v)))

        def toggle(c):
            if not c["tax"]["enabled"] and tax_missing(c):
                return "Чтобы включить учёт, задайте: " + ", ".join(tax_missing(c))
            c["tax"]["enabled"] = not c["tax"]["enabled"]
        self.modal_button(2, "Сумма за неделю", AmountModal)
        self.toggle_button(2, "Выключить учёт налога" if t["enabled"] else "Включить учёт налога", toggle,
                           "учёт налога переключён",
                           discord.ButtonStyle.danger if t["enabled"] else discord.ButtonStyle.success)

        async def preview(i):
            current = bot.store.cfg(i.guild_id)
            ok, why = ann_decision(i.user, current, "setup")
            if not ok:
                return await say(i, why, ephemeral=True)
            await say(i, embed=digest_embed(i.guild, current), ephemeral=True,
                      allowed_mentions=discord.AllowedMentions.none())
        self.button(2, "Показать итоги недели", discord.ButtonStyle.secondary, preview)
        self.channel(guild, 3, "Канал заявок на отпуск", cfg["vacations"]["channel"],
                     lambda c, v: c["vacations"].__setitem__("channel", v))
        self.channel(guild, 4, "Канал итогов недели (пусто — не публиковать)", cfg["digest"]["channel"],
                     lambda c, v: c["digest"].__setitem__("channel", v))

    def page_fineset(self, guild, cfg):
        fi = cfg["fines"]
        for key, label in (("public_reason", "Причина видна всем"), ("announce_hint", "Подсказка в объявлении"),
                           ("notify_dm", "Уведомления в ЛС"), ("self_review", "Запрет своих штрафов")):
            def change(c, key=key):
                c["fines"][key] = not c["fines"][key]
            self.toggle_button(1 if key in ("public_reason", "announce_hint") else 2,
                               f"{label}: {'да' if fi[key] else 'нет'}", change, label,
                               discord.ButtonStyle.success if fi[key] else discord.ButtonStyle.secondary)
        self.modal_button(3, "Валюта и срок оплаты", FineValuesModal)

    def page_ideas(self, guild, cfg):
        self.channel(guild, 1, "Канал предложений", cfg["ideas"]["channel"],
                     lambda c, v: c["ideas"].__setitem__("channel", v))
        waits = sorted({0, 5, 10, 30, 60, 180, 1440, cfg["ideas"]["cooldown"]})
        self.choice(2, "Пауза между идеями", [(x, f"{x} мин." if x else "без паузы") for x in waits],
                    cfg["ideas"]["cooldown"], lambda c, v: c["ideas"].__setitem__("cooldown", int(v)))

        def toggle(c):
            c["ideas"]["anonymous"] = not c["ideas"]["anonymous"]
        self.toggle_button(3, f"Анонимные: {'да' if cfg['ideas']['anonymous'] else 'нет'}", toggle,
                           "анонимные предложения переключены", discord.ButtonStyle.secondary)

    def page_events(self, guild, cfg):
        self.channel(guild, 1, "Канал сборов (пусто — текущий)", cfg["events"]["channel"],
                     lambda c, v: c["events"].__setitem__("channel", v))
        self.roles(guild, 2, "Роль, которую пинговать", [cfg["events"]["role"]],
                   lambda c, v: c["events"].__setitem__("role", v[0].id if v else None), many=False)

    def page_birthdays(self, guild, cfg):
        data = cfg["birthdays"]
        self.channel(guild, 1, "Канал поздравлений", data["channel"],
                     lambda c, v: c["birthdays"].__setitem__("channel", v))

        def set_role(c, v):
            if v and not v[0].is_assignable():
                return "Эту роль бот не сможет выдавать: поставьте роль бота выше."
            c["birthdays"]["role"] = v[0].id if v else None
        self.roles(guild, 2, "Роль именинника на день", [data["role"]], set_role, many=False)
        hours = sorted({0, 8, 9, 10, 12, 15, 18, 20, data["hour"]})
        self.choice(3, "Час", [(h, f"{h}:00") for h in hours], data["hour"],
                    lambda c, v: c["birthdays"].__setitem__("hour", int(v)))
        self.modal_button(4, "Текст поздравления", lambda c: BdayTextModal(self, c))

        def toggle(c):
            c["birthdays"]["tax_free"] = not c["birthdays"]["tax_free"]
        self.toggle_button(4, f"Подарок-неделя без налога: {'да' if data['tax_free'] else 'нет'}", toggle,
                           "подарок именинникам", discord.ButtonStyle.secondary)

    def page_style(self, guild, cfg):
        kind = self.action if self.action in STYLE_NAMES else "success"
        self.pick(1, "Тип сообщений", list(STYLE_NAMES.items()), kind, "style")
        self.modal_button(2, "Цвет", lambda c: ColourModal(self, kind))
        if kind in STYLE_SECTIONS:
            self.modal_button(2, "Баннер", lambda c: BannerModal(self, kind))

        def reset(c):
            c["style"] = {"colours": {}, "banners": {}}
        self.toggle_button(3, "Сбросить всё оформление", reset, "оформление сброшено", discord.ButtonStyle.danger)

    def page_cleanup(self, guild, cfg):
        target = self.action if self.action in CLEAN_TARGETS else next(iter(CLEAN_TARGETS))
        auto = cfg["cleanup"][target]
        self.pick(1, "Что чистить", list(CLEAN_TARGETS.items()), target, "cleanup")

        def choice(row, text, options, current, run):
            sel = discord.ui.Select(row=row, placeholder=text, options=[
                discord.SelectOption(label=f"{text}: {n}"[:100], value=str(v), default=v == current)
                for v, n in options])

            async def cb(i):
                await run(i, int(sel.values[0]))
            sel.callback = cb
            self.add_item(sel)

        async def set_auto(i, every=None, keep=None):
            every = auto["every_days"] if every is None else every
            await cleanup_auto(i, app_commands.Choice(name=CLEAN_TARGETS[target], value=target),
                               app_commands.Choice(name=str(every), value=every), keep)
        choice(2, "Автоочистка", [(d, n) for d, n in FREQ_CHOICES], auto["every_days"],
               lambda i, v: set_auto(i, every=v))
        if auto["every_days"]:
            keeps = sorted({0, 7, 14, 30, 90, 180, 365, auto["keep_days"]})
            choice(3, "Хранить", [(x, f"{x} дн." if x else "ничего") for x in keeps], auto["keep_days"],
                   lambda i, v: set_auto(i, keep=v))

        async def now(i):
            if (err := cleanup_gate(i, bot.store.cfg(i.guild_id))):
                return await say(i, err, ephemeral=True)
            await i.response.send_modal(CleanNowModal(target))
        self.button(4, "Очистить сейчас", discord.ButtonStyle.danger, now)
        self.button(4, "Подробности", discord.ButtonStyle.secondary, cleanup_status)
        if is_creator(SimpleNamespace(id=self.user_id)):
            self.button(4, "Чужие серверы", discord.ButtonStyle.secondary, cleanup_servers)
            self.button(4, "Кэши хостинга", discord.ButtonStyle.secondary, cleanup_files)

    def page_access(self, guild, cfg):
        key = self.action if self.action in ACCESS_TARGETS else next(iter(ACCESS_TARGETS))
        name, get = ACCESS_TARGETS[key]
        acc = get(cfg)
        self.pick(1, "Действие", [(k, v[0]) for k, v in ACCESS_TARGETS.items()], key, "access")

        def change_roles(c, v):
            get(c)["roles"] = [r.id for r in v]
        self.roles(guild, 2, "Роли с доступом", acc["roles"], change_roles)
        users = discord.ui.UserSelect(
            row=3, placeholder="Участники с доступом", min_values=0, max_values=25,
            disabled=len(acc["users"]) > 25, default_values=[
                discord.SelectDefaultValue(id=u, type=discord.SelectDefaultValueType.user) for u in acc["users"][:25]])

        async def users_cb(i):
            def change(c):
                get(c)["users"] = [u.id for u in users.values]
            await self.apply(i, change, f"доступ участникам: {name}")
        users.callback = users_cb
        self.add_item(users)

        def clear(c):
            get(c).update(users=[], roles=[])
        self.toggle_button(4, "Очистить доступ", clear, f"список доступа очищен: {name}", discord.ButtonStyle.danger)

    # ── общие заготовки кнопок и выбора
    def pick(self, row: int, text: str, options: list, current: str, page: str):
        sel = discord.ui.Select(row=row, placeholder=text, options=[
            discord.SelectOption(label=n[:100], value=k, default=k == current) for k, n in options])

        async def cb(i):
            self.action = sel.values[0]
            await self.show(i, page)
        sel.callback = cb
        self.add_item(sel)

    def toggle_button(self, row: int, label: str, change, log_label: str, style):
        async def cb(i):
            await self.apply(i, change, log_label)
        self.button(row, label, style, cb)

    def modal_button(self, row: int, label: str, modal):
        async def cb(i):
            cfg = bot.store.cfg(i.guild_id)
            ok, why = ann_decision(i.user, cfg, "setup")
            if not ok:
                return await say(i, why, ephemeral=True)
            await i.response.send_modal(modal(cfg) if modal not in (AmountModal, FineValuesModal) else modal(self, cfg))
        self.button(row, label, discord.ButtonStyle.primary, cb)

    async def interaction_check(self, i: discord.Interaction) -> bool:
        return i.user.id == self.user_id


class PanelModal(discord.ui.Modal):
    """Окно панели: проверка прав, сохранение, журнал и перерисовка — в SetupView.apply."""
    def __init__(self, panel: "SetupView", title: str):
        super().__init__(title=title)
        self.panel = panel

    async def on_submit(self, i: discord.Interaction):
        await self.panel.apply(i, self.change, self.title.lower())


class AmountModal(PanelModal):
    def __init__(self, panel, cfg):
        super().__init__(panel, "Сумма налога")
        self.value = discord.ui.TextInput(label="Сумма за неделю", default=str(cfg["tax"]["amount"]), max_length=10)
        self.add_item(self.value)

    def change(self, cfg):
        raw = self.value.value.replace(" ", "")
        if not (raw.isascii() and raw.isdigit() and 1 <= int(raw) <= 1_000_000_000):
            return "Сумма — целое число от 1 до 1 000 000 000."
        cfg["tax"]["amount"] = int(raw)


class FineValuesModal(PanelModal):
    def __init__(self, panel, cfg):
        super().__init__(panel, "Валюта и срок штрафов")
        self.currency = discord.ui.TextInput(label="Подпись после суммы (пусто — без неё)", required=False,
                                             default=cfg["fines"]["currency"], max_length=10)
        self.days = discord.ui.TextInput(label="Срок оплаты в днях (0 — без срока)",
                                         default=str(cfg["fines"]["due_days"]), max_length=3)
        self.add_item(self.currency)
        self.add_item(self.days)

    def change(self, cfg):
        raw = self.days.value.strip()
        if not (raw.isascii() and raw.isdigit() and int(raw) <= 365):
            return "Срок — от 0 до 365 дней."
        cfg["fines"].update(currency=self.currency.value.strip(), due_days=int(raw))


class ColourModal(PanelModal):
    def __init__(self, panel, kind: str):
        super().__init__(panel, "Цвет сообщений")
        self.kind = kind
        self.value = discord.ui.TextInput(label="HEX, например #E74C3C (пусто — обычный)", required=False,
                                          max_length=7)
        self.add_item(self.value)

    def change(self, cfg):
        value = self.value.value.strip().lstrip("#").upper()
        if value and not _hex_ok(value):
            return "Цвет — шесть символов HEX, например #E74C3C."
        if value:
            cfg["style"]["colours"][self.kind] = value
        else:
            cfg["style"]["colours"].pop(self.kind, None)


class BannerModal(PanelModal):
    def __init__(self, panel, kind: str):
        super().__init__(panel, "Баннер раздела")
        self.kind = kind
        self.value = discord.ui.TextInput(label="Прямая ссылка https:// (пусто — убрать)", required=False,
                                          max_length=400)
        self.add_item(self.value)

    def change(self, cfg):
        url = self.value.value.strip()
        if url and (not re.fullmatch(r"https://\S{4,500}", url)
                    or re.match(r"https://(cdn|media)\.discordapp\.(com|net)/", url)):
            return "Нужна постоянная прямая ссылка https://. Вложения Discord не подходят."
        if url:
            cfg["style"]["banners"][self.kind] = url
        else:
            cfg["style"]["banners"].pop(self.kind, None)


class BdayTextModal(PanelModal):
    def __init__(self, panel, cfg):
        super().__init__(panel, "Текст поздравления")
        self.value = discord.ui.TextInput(label="{user} — упоминание именинника", style=discord.TextStyle.paragraph,
                                          default=cfg["birthdays"]["text"], max_length=1000)
        self.add_item(self.value)

    def change(self, cfg):
        text = self.value.value.strip()
        if "{user}" not in text:
            return "Оставьте в тексте {user}, чтобы было видно, кого поздравляют."
        cfg["birthdays"]["text"] = text


class CleanNowModal(discord.ui.Modal):
    def __init__(self, target: str):
        super().__init__(title="Очистить сейчас")
        self.target = target
        ui = discord.ui
        self.days = ui.Label(text="Старше скольких дней", component=ui.TextInput(required=False, max_length=4))
        self.start = ui.Label(text="Или период: с даты ДД.ММ.ГГГГ", component=ui.TextInput(required=False, max_length=10))
        self.end = ui.Label(text="по дату включительно", component=ui.TextInput(required=False, max_length=10))
        self.all = ui.Label(text="Или всё за всё время", component=ui.Select(required=False, options=[
            discord.SelectOption(label="Нет", value="no", default=True), discord.SelectOption(label="Да, всё", value="yes")]))
        for x in (self.days, self.start, self.end, self.all):
            self.add_item(x)
        self.kind = None
        if target == "journal":
            self.kind = ui.Label(text="Только записи типа", component=ui.Select(required=False, options=[
                discord.SelectOption(label=n, value=k) for k, n in list(KIND_NAMES.items())[:25]]))
            self.add_item(self.kind)

    async def on_submit(self, i: discord.Interaction):
        raw = self.days.component.value.strip()
        if raw and not (raw.isascii() and raw.isdigit() and 1 <= int(raw) <= 3650):
            return await say(i, "❌ Дни — от 1 до 3650.", ephemeral=True)
        kind = self.kind.component.values[0] if self.kind and self.kind.component.values else None
        await cleanup_now(i, app_commands.Choice(name=CLEAN_TARGETS[self.target], value=self.target),
                          int(raw) if raw else None, self.start.component.value.strip() or None,
                          self.end.component.value.strip() or None, "yes" in self.all.component.values,
                          app_commands.Choice(name=KIND_NAMES[kind], value=kind) if kind else None)


class FallbackModal(discord.ui.Modal, title="Если список пуст"):
    def __init__(self, cfg: dict):
        super().__init__()
        self.inputs = {}
        for key, name in FIELDS:
            box = discord.ui.TextInput(label=name, default=cfg["fallbacks"][key], max_length=200)
            self.inputs[key] = box
            self.add_item(box)

    async def on_submit(self, i: discord.Interaction):
        cfg = bot.store.cfg(i.guild_id)
        ok, why = ann_decision(i.user, cfg, "setup")
        if not ok:
            return await say(i, why, ephemeral=True)
        for key, box in self.inputs.items():
            cfg["fallbacks"][key] = box.value.strip() or cfg["fallbacks"][key]
        bot.store.save()
        await audit(i.guild, cfg, i.user.id, "settings", "Изменены тексты для пустых списков",
                    is_creator(i.user) and not ann_decision(i.user, cfg, "setup", False)[0])
        await say(i, "✅ Тексты сохранены. Проверьте: `/ann preview`", ephemeral=True)


class SetupTimeModal(discord.ui.Modal):
    def __init__(self, panel: SetupView, cfg: dict):
        super().__init__(title="Расписание")
        self.panel = panel
        self.time = discord.ui.TextInput(label="Время, ЧЧ:ММ", default=cfg["time"], max_length=5)
        self.zone = discord.ui.TextInput(label="Часовой пояс", default=cfg["tz"], max_length=40,
                                         placeholder="Например, Europe/Moscow")
        self.lead = discord.ui.TextInput(label="Сбор за сколько минут (5–1440)", default=str(cfg["lead"]), max_length=4)
        self.add_item(self.time)
        self.add_item(self.lead)
        self.add_item(self.zone)

    async def on_submit(self, i: discord.Interaction):
        def change(cfg):
            try:
                h, m = parse_hhmm(self.time.value)
            except ValueError:
                return "Неверное время. Нужен формат ЧЧ:ММ, например 18:00."
            if self.zone.value.strip() not in ALL_ZONES:
                return "Такого часового пояса нет. Пример: Europe/Moscow."
            lead = self.lead.value.strip()
            if not (lead.isascii() and lead.isdigit() and 5 <= int(lead) <= 1440):
                return "Сбор можно слать за 5–1440 минут."
            cfg["lead"] = int(lead)
            cfg["time"], cfg["tz"] = f"{h:02d}:{m:02d}", self.zone.value.strip()
        await self.panel.apply(i, change, "расписание", after_schedule=True)


async def open_setup(i: discord.Interaction, page: str = "channels"):
    cfg = bot.store.cfg(i.guild_id)
    ok, why = ann_decision(i.user, cfg, "setup")
    if not ok:
        return await say(i, why, ephemeral=True)
    await say(i, embed=setup_embed(i.guild, cfg, page), view=SetupView(i.guild, cfg, i.user.id, page),
              ephemeral=True, allowed_mentions=discord.AllowedMentions.none())


@bot.tree.command(name="style", description="Цвета и баннеры сообщений")
@app_commands.guild_only()
async def cmd_style(i: discord.Interaction):
    await open_setup(i, "style")


@bot.tree.command(name="cleanup", description="Очистка журнала и штрафов, автоочистка")
@app_commands.guild_only()
async def cmd_cleanup(i: discord.Interaction):
    await open_setup(i, "cleanup")


@bot.tree.command(name="setup", description="Пошаговая настройка бота: каналы, расписание, налог, доступы")
@app_commands.guild_only()
async def cmd_setup(i: discord.Interaction):
    await open_setup(i)


