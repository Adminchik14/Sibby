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
    "events": ("🎮", "Сборы", "Лига семей, облава и свои сборы", discord.Colour.from_rgb(230, 80, 60)),
    "fun": ("🎁", "Праздники и розыгрыши", "Дни рождения и розыгрыши с условиями", discord.Colour.from_rgb(233, 30, 99)),
    "style": ("🎨", "Оформление", "Цвета и баннеры сообщений", discord.Colour.from_rgb(155, 89, 182)),
    "audit": ("📒", "Журнал", "Кто, когда и что менял", discord.Colour.from_rgb(150, 150, 165)),
    "cleanup": ("🧹", "Очистка хранилища", "Журнал, штрафы, кэши, автоочистка", discord.Colour.from_rgb(120, 200, 150)),
    "family": ("👪", "Семейные отношения", "Брак, кольца, подарки, усыновление, совместимость", discord.Colour.from_rgb(235, 140, 200)),
    "creator": ("👑", "Команды создателя", "Серверы, иммунитет, команда разработчиков, статус бота", discord.Colour.from_rgb(180, 120, 240)),
}

_ANN = lambda u, c, name="settings": ann_decision(u, c, name)[0]
HELP_WHO = {   # ключ: (кому доступно словами, проверка «доступно ли вам сейчас» или None, если зависит от условий)
    "all": ("всем участникам", lambda u, c: True),
    "tax_staff": ("проверяющим оплату и вносящим вручную (доступы в `/tax settings`)", lambda u, c: tax_ok(u, c, "review") or tax_ok(u, c, "manage")),
    "ideas_staff": ("тем, кто рассматривает предложения (доступы в `/suggest settings`)", lambda u, c: idea_ok(u, c)),
    "gw_staff": ("организаторам розыгрышей (доступы в `/setup`)", lambda u, c: gw_ok(u, c)),
    "events_staff": ("организаторам сборов (доступы в `/setup`)", lambda u, c: event_ok(u, c)),
    "staff_any": ("тем, кто проверяет налог, штрафы или предложения", lambda u, c: bool(dash_sections(u, c))),
    "tax_manage": ("тем, кто вносит вручную (доступы в `/tax settings`)", lambda u, c: tax_ok(u, c, "manage")),
    "manager": ("управляющим (право «Управление сервером»), владельцу и создателю; при заморозке — «контролёрам»", lambda u, c: _ANN(u, c)),
    "manager_read": ("управляющим, владельцу и создателю (работает и при заморозке)", lambda u, c: _ANN(u, c, "status")),
    "send_collect": ("тем, кому выдан доступ «Досрочная отправка сбора» (и администраторам)", lambda u, c: has_access(u, c, "send_collect")),
    "send_announce": ("тем, кому выдан доступ «Досрочная отправка объявления» (и администраторам)", lambda u, c: has_access(u, c, "send_announce")),
    "roster_manage": ("управляющим; при заморозке — указанным в `/roster manage` → «Доступ»", lambda u, c: can_manage_rosters(u, c)),
    "roster_view": ("тем, у кого есть доступ к списку (доступы в `/roster manage`)", None),
    "roster_edit": ("тем, кому выдан доступ «вносить и менять» к списку", None),
    "roster_publish": ("тем, кому выдан доступ «публиковать» к списку", None),
    "freeze_on": ("администраторам и тем, кто может снимать заморозку", lambda u, c: u.guild_permissions.administrator or is_freeze_controller(u, c)),
    "controller": ("создателю, владельцу (с иммунитетом) и «контролёрам»", lambda u, c: is_freeze_controller(u, c)),
    "controller_admin": ("им же; вне заморозки ещё и администраторам",
                         lambda u, c: is_freeze_controller(u, c) or (not frozen(c) and u.guild_permissions.administrator)),
    "viewer": ("управляющим, «контролёрам», владельцу и создателю",
               lambda u, c: is_manager(u) or is_freeze_controller(u, c) or is_creator(u)),
    "fines_issue": ("выписывающим штрафы (доступы в `/fines settings`)", lambda u, c: fines_ok(u, c, "issue")),
    "fines_review": ("рассматривающим штрафы (доступы в `/fines settings`)", lambda u, c: fines_ok(u, c, "review")),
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
    "fun": [
        ('birthday', 'Указать свой день рождения и посмотреть ближайшие.', '/birthday', 'all'),
        ('giveaway', 'Разыграть приз: срок, число победителей и условия участия.', '/giveaway', 'gw_staff'),
    ],
    "events": [
        ('event', 'Собрать людей на лигу, облаву или своё мероприятие: с местами, резервом и напоминанием.',
         '/event', 'events_staff'),
    ],
    "suggest": [
        ('suggest new', 'Есть идея или замечание, можно приложить фото, видео или файл.', '/suggest new', 'all'),
        ('suggest my', 'Посмотреть статус своих идей и ответы.', '/suggest my', 'all'),
        ('suggest list', 'Что ещё ждёт решения.', '/suggest list', 'ideas_staff'),
        ('suggest panel', 'Оставить в канале кнопку для подачи идей.', '/suggest panel', 'manager'),
        ('suggest settings', 'Канал, пауза и анонимность предложений.',
         '/suggest settings', 'manager'),
    ],
    "style": [
        ('style', 'Подобрать цвета и баннеры под вашу семью.', '/style', 'manager'),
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
        ('tax settings', 'Плательщики, каналы, сумма и неделя.',
         '/tax settings', 'manager'),
    ],
    "overview": [
        ('help', 'Когда не помните, какие команды есть и что они делают.',
         '/help category:Заморозка', 'all'),
        ('setup', 'Первая настройка или проверка, что ещё не настроено.', '/setup', 'manager'),
        ('dashboard', 'Лидеру и проверяющим: долги, заявки и предложения в одной карточке.',
         '/dashboard', 'staff_any'),
        ('summary', 'В личных сообщениях с ботом: ваши дела сразу по всем серверам.', '/summary', 'all'),
        ('me', 'Когда хотите разом увидеть свои штрафы, составы и семью.',
         '/me', 'all'),
    ],
    "announce": [
        ('ann settings', 'Каналы, расписание, вид объявления, пинги, напоминание и доступы — всё в одной панели.',
         '/ann settings', 'manager'),
        ('ann skip', 'Праздник или перерыв: пропустить ближайшее объявление, не меняя расписание.',
         '/ann skip', 'manager'),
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
    ],
    "roster": [
        ('roster manage', 'Секции, публикация, оформление, доступ и удаление выбранного списка.',
         '/roster manage roster:(из списка)', 'all'),
        ('roster create', 'Когда нужен новый состав: отдел, команда, резерв.',
         '/roster create name:Основной состав', 'roster_manage'),
        ('roster list', 'Посмотреть все списки, к которым у вас есть доступ.',
         '/roster list', 'roster_view'),
        ('roster add', 'Добавить человека в состав с должностью, рангом и пометкой.',
         '/roster add roster:Основной состав section:Руководство user:@Иван prefix:Куратор rank:8 note:Стажёр', 'roster_edit'),
        ('roster edit', 'При повышении, переводе в другую секцию или смене пометки.',
         '/roster edit roster:Основной состав user:@Иван rank:9 section:Руководство', 'roster_edit'),
        ('roster remove', 'Когда участник покинул состав.',
         '/roster remove roster:Основной состав user:@Иван', 'roster_edit'),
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
        ('fines settings', 'Правила, уведомления, валюта и срок штрафов.',
         '/fines settings', 'manager'),
    ],
    "audit": [
        ('audit channel', 'Чтобы важные события дублировались в отдельный канал.',
         '/audit channel channel:#журнал', 'manager'),
        ('audit recent', 'Разобраться, кто и когда менял права, настройки и данные.',
         '/audit recent count:20 kind:Заморозка', 'viewer'),
    ],
    "cleanup": [
        ('cleanup', 'Освободить место, настроить автоочистку.', '/cleanup', 'viewer'),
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
        ('creator', 'Статус бота, серверы, права, режим команды и копии данных в одной панели.', '/creator', 'creator'),
    ],
}
HELP_PAGE = 4
HELP_QUICKSTART = [
    "`/ann settings` — каналы объявлений и сбора, день, время и часовой пояс",
    "`/ann settings`, раздел «Доступы: объявления» — кто вносит и отправляет",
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
    for c in bot.tree.get_commands(type=discord.AppCommandType.chat_input):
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
async def cmd_help(i: discord.Interaction, category: Optional[app_commands.Choice[str]] = None):
    if not i.guild_id:
        return await say(i, embed=dm_help_embed(), ephemeral=True)
    cfg = bot.store.cfg(i.guild_id)
    embed, view = build_help(i.user, cfg, category.value if category else "overview", 0)
    await say(i, embed=embed, view=view, ephemeral=True)


def build_me(cfg: dict, member: discord.Member, viewer: Optional[discord.Member] = None) -> discord.Embed:
    uid = member.id
    e = discord.Embed(title=f"🪪 {member.display_name}", colour=discord.Colour.blurple())
    e.set_thumbnail(url=member.display_avatar.url)

    stat = cfg["events"]["stats"].get(str(uid))
    if stat:
        e.add_field(name="🎮 Сборы", inline=False, value=f"За 30 дней: **{event_count(stat, 30)}**"
                    + (f" · пропущено всего: {stat['missed']}" if stat["missed"] else ""))
    if (mine := my_vacation(cfg, uid)):
        e.add_field(name="🌴 Отпуск", inline=False, value=vacation_text(mine[1])
                    + (" · ждёт решения" if mine[1]["status"] == "pending" else ""))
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
        if not (r["message_id"] or roster_can_view(viewer or member, cfg, r)):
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
    view.add_item(VacationButton("end" if my_vacation(cfg, i.user.id) else "new"))
    view.add_item(BdayButton())
    view.add_item(NotifyButton())
    await say(i, embed=build_me(cfg, i.user), view=view, ephemeral=True,
                                  allowed_mentions=discord.AllowedMentions.none())


