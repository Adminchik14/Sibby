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
        self.tree.add_command(au)
        self.tree.add_command(fn)
        self.tree.add_command(fm)
        self.tree.add_command(tx)
        self.tree.add_command(ig)
        self.add_dynamic_items(FineButton, FinePageButton, FineListButton, FamButton, HelpSelect, HelpPageButton, TaxButton, TaxMenuButton, IdeaButton, IdeaOpenButton, WelcomeHelpButton, TaxDMButton, DashButton, VacationButton, VacationDecision, EventButton,
                               BdayButton, GiveawayButton,
                               UndoButton, NotifyButton, BulkButton)   # кнопки штрафов работают и после перезапуска бота
        self.add_view(PanelView())  # кнопки панели работают на любом сообщении панели
        log.info("Версия бота: %s. /ann: %s. /roster: %s. /freeze: %s. /creator: %s. /audit: %s. /fines: %s. /cleanup: %s. /family: %s", BOT_VERSION,
                 ", ".join(c.name for c in ann.commands), ", ".join(c.name for c in rg.commands),
                 ", ".join(c.name for c in fz.commands), "панель",
                 ", ".join(c.name for c in au.commands), ", ".join(c.name for c in fn.commands), "панель", ", ".join(c.name for c in fm.commands))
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
        event_watch.start()
        fun_watch.start()
        alert_watch.start()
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
    if mark:
        await send_digest(guild, cfg, mark)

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
    """Постоянная панель с кнопками досрочной отправки. Доступ — по спискам доступа из /ann settings."""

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


