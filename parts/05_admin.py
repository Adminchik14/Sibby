# ───────────────────────────── режим заморозки (/freeze) ─────────────────────────────
# При заморозке НИКТО (включая администраторов) не может вносить изменения, кроме тех, кому доступ выдан отдельно:
# /ann settings (доступы), /roster manage (доступ). Создатель бота (и его команда) и владелец сервера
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


def target_guild(i: discord.Interaction, server_id: Optional[str]) -> Optional[discord.Guild]:
    if not server_id:
        return i.guild
    return bot.get_guild(int(server_id)) if server_id.strip().isdigit() else None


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
    note = ("\n\nДействия с другим сервером: `/creator` → «Серверы», а журнал — `/audit recent`.")
    e.description = e.description[:4096 - len(note) - 200] + note
    await say(i, embed=e, ephemeral=True, allowed_mentions=discord.AllowedMentions.none())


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
              ("Предложения", cfg["ideas"]["channel"], base + ["attach_files"]),
              ("Сборы", cfg["events"]["channel"], base),
              ("Дни рождения", cfg["birthdays"]["channel"], base)]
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


async def cmd_c_presence_clear(i: discord.Interaction):
    p = get_presence()
    p["texts"] = []
    bot.store.save()
    await apply_presence(force=True)
    await say(i, "✅ Активность убрана.", ephemeral=True)


async def cmd_c_presence_state(i: discord.Interaction, status: app_commands.Choice[str]):
    p = get_presence()
    p["status"] = status.value
    bot.store.save()
    await apply_presence(force=True)
    await say(i, f"✅ Статус: **{status.name}**.", ephemeral=True)


async def cmd_c_presence_interval(i: discord.Interaction, seconds: app_commands.Range[int, 30, 3600]):
    get_presence()["interval"] = seconds
    bot.store.save()
    await say(i, f"✅ Тексты меняются каждые {seconds} с.", ephemeral=True)


async def cmd_c_presence_show(i: discord.Interaction):
    p = get_presence()
    texts = "\n".join(f"{n}. {t}" for n, t in enumerate(p["texts"], 1)) or "—"
    shown = render_presence_text(p["texts"][_presence_state["idx"] % len(p["texts"])]) if p["texts"] else "—"
    await say(i, 
        f"**Статус:** {PRESENCE_STATUSES[p['status']]}\n**Тип:** {PRESENCE_TYPES[p['type']]}\n"
        f"**Смена текстов:** каждые {p['interval']} с\n**Сейчас показывается:** {shown}\n**Тексты:**\n{texts}"
        + (f"\n**Ссылка:** {p['url']}" if p["url"] else ""), ephemeral=True)


async def cmd_c_presence_vars(i: discord.Interaction):
    v = presence_vars()
    rows = [f"`{{{k}}}` — {PRESENCE_VARS_DOC[k]}\n　сейчас: **{v[k]}**" for k in PRESENCE_VARS_DOC]
    await say(i, "\n".join(rows)[:2000], ephemeral=True)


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


