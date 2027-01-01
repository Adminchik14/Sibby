# ───────────────────────────── сборы: лига семей и облава (/event) ─────────────────────────────
# Правила режимов взяты из вики проекта (wiki.gta5rp.com, декабрь 2026). Бот не видит игру: запись здесь —
# это договорённость внутри семьи, заявку в самой игре подаёт участник с нужным правом.
MSK = ZoneInfo("Europe/Moscow")
EVENT_TYPES = {
    "league5": {"name": "Лига семей 5×5", "emoji": "⚔️", "size": 5, "need": 4, "hours": ("07:00", "05:30"),
                "remind": 15, "where": "M → организация → Война → Матчи лиги",
                "rules": "5 уровень и 48 часов в семье · 1 бронежилет · SPANK и шприцы: 15 · косяки: 10"},
    "league10": {"name": "Лига семей 10×10", "emoji": "⚔️", "size": 10, "need": 7, "hours": ("07:00", "04:30"),
                 "remind": 15, "where": "M → организация → Война → Матчи лиги",
                 "rules": "5 уровень и 48 часов в семье · 2 бронежилета · SPANK и шприцы: 25 · косяки: 15"},
    "league20": {"name": "Лига семей 20×20", "emoji": "⚔️", "size": 20, "need": 14, "hours": ("10:00", "02:00"),
                 "remind": 20, "where": "M → организация → Война → Матчи лиги",
                 "rules": "5 уровень и 48 часов в семье · 2 бронежилета · SPANK и шприцы без лимита · косяки: 20"},
    "raid": {"name": "Облава", "emoji": "🎯", "size": 3, "need": 3, "hours": None, "remind": 30,
             "where": "M → организация → Война → Особые режимы → Облава",
             "rules": "Ровно 3 человека · заявку в игре отменить нельзя · сбор команд открывается за 30 минут"},
    "custom": {"name": "Сбор", "emoji": "📣", "size": 10, "need": 1, "hours": None, "remind": 15,
               "where": "", "rules": ""},
}
LEAGUE_KIT = "Оружие 5,56 / 7,62 / 11,43 без модулей · без сумки, аптечек, бинтов и метательного"
RESERVE_MAX = 20


def event_ok(member: discord.Member, cfg: dict) -> bool:
    if privileged(member, cfg):
        return True
    explicit = in_access(member, cfg["events"]["access"])
    if frozen(cfg):
        return explicit
    return member.guild_permissions.administrator or explicit


def event_time(cfg: dict, raw: str) -> Optional[datetime]:
    """«ЧЧ:ММ» (сегодня или завтра) либо «ДД.ММ ЧЧ:ММ» в часовом поясе сервера."""
    now = datetime.now(ZoneInfo(cfg["tz"]))
    m = re.fullmatch(r"(?:(\d{1,2})\.(\d{1,2})\s+)?(\d{1,2}):(\d{2})", raw.strip())
    if not m:
        return None
    day, month, hour, minute = m.groups()
    try:
        when = now.replace(hour=int(hour), minute=int(minute), second=0, microsecond=0)
        if day:
            when = when.replace(month=int(month), day=int(day))
            if when < now:
                when = when.replace(year=when.year + 1)
        elif when <= now:
            when += timedelta(days=1)
    except ValueError:
        return None
    return when if when - now <= timedelta(days=30) else None


def league_closed(kind: str, when: datetime) -> Optional[str]:
    hours = EVENT_TYPES[kind]["hours"]
    if not hours:
        return None
    at, (start, end) = f"{when.astimezone(MSK):%H:%M}", hours
    if start <= at or at <= end:            # окно переходит через полночь
        return None
    return f"⚠️ В это время формат закрыт: он открыт с {start} до {end} МСК."


def event_view(gid: int, n, ev: dict) -> discord.ui.LayoutView:
    kind = EVENT_TYPES[ev["type"]]
    have, size = len(ev["main"]), ev["size"]
    started = ev["status"] != "open"
    if ev["status"] == "cancelled":
        state, colour = "✖️ Сбор отменён", discord.Colour.dark_grey()
    elif started:
        state, colour = "🏁 Запись закрыта", discord.Colour.dark_grey()
    elif have >= size:
        state, colour = "✅ Состав собран", discord.Colour.from_rgb(67, 181, 129)
    elif have >= ev["need"]:
        state, colour = f"🟡 Можно играть, свободно мест: {size - have}", discord.Colour.gold()
    else:
        state, colour = f"🔴 Не хватает минимум: {ev['need'] - have}", discord.Colour.from_rgb(237, 66, 69)
    filled = round(have / size * 10) if size else 0
    e = discord.Embed(title=f"{kind['emoji']} {ev['title']}"[:256], colour=colour,
                      description=f"**Старт:** <t:{ev['start']}:f> (<t:{ev['start']}:R>)\n"
                                  f"{'▰' * filled}{'▱' * (10 - filled)} **{have}/{size}** · {state}"
                                  + (f"\n💬 {ev['note']}" if ev["note"] else ""))
    rows = [f"`{k:>2}` <@{u}>" for k, u in enumerate(ev["main"], 1)]
    if size <= 10:
        rows += [f"`{k:>2}` — свободно" for k in range(have + 1, size + 1)]
    e.add_field(name="👥 Основной состав", value="\n".join(rows) or "Пока никого")
    if ev["reserve"]:
        e.add_field(name=f"🕒 Резерв: {len(ev['reserve'])}", value=" ".join(f"<@{u}>" for u in ev["reserve"]))
    if kind["rules"]:
        extra = f"\n{LEAGUE_KIT}" if ev["type"].startswith("league") else ""
        e.add_field(name="📋 Памятка", value=f"{kind['rules']}{extra}\n📍 {kind['where']}")
    e.set_footer(text=f"Сбор №{n} · организатор может управлять кнопкой «⚙️»")
    buttons = [] if started else [EventButton("join", int(n)), EventButton("leave", int(n))]
    if ev["status"] != "cancelled":
        buttons.append(EventButton("manage", int(n)))
    role = bot.store.cfg(gid)["events"]["role"]
    return boxed(e, buttons, f"<@&{role}>" if role else None)


async def event_refresh(guild: discord.Guild, n, ev: dict):
    ch = guild.get_channel(ev["channel"])
    if not ch:
        return
    try:
        await ch.get_partial_message(ev["message"]).edit(view=event_view(guild.id, n, ev),
                                                         allowed_mentions=discord.AllowedMentions.none())
    except discord.HTTPException:
        log.warning("Карточка сбора №%s не обновлена (guild %s)", n, guild.id)


async def event_promote(guild: discord.Guild, ev: dict):
    """Переводит людей из резерва на освободившиеся места и предупреждает их."""
    while ev["status"] == "open" and ev["reserve"] and len(ev["main"]) < ev["size"]:
        uid = ev["reserve"].pop(0)
        ev["main"].append(uid)
        bot.store.save()
        member = await resolve_member(guild, uid)
        if member and wants(bot.store.cfg(guild.id), uid, "events"):
            try:
                await member.send(embed=card(f"✅ Освободилось место: вы в основном составе на «{ev['title']}», "
                                             f"старт <t:{ev['start']}:R> (сервер «{guild.name}»).", guild.id))
            except discord.HTTPException:
                pass


class EventButton(discord.ui.DynamicItem[discord.ui.Button], template=r"ev:(?P<act>join|leave|manage):(?P<n>\d+)"):
    LOOK = {"join": ("Иду", "✅", discord.ButtonStyle.success),
            "leave": ("Не смогу", "✖️", discord.ButtonStyle.secondary),
            "manage": ("Управление", "⚙️", discord.ButtonStyle.secondary)}

    def __init__(self, act: str, n: int):
        label, emoji, style = self.LOOK[act]
        super().__init__(discord.ui.Button(label=label, emoji=emoji, style=style, custom_id=f"ev:{act}:{n}"))
        self.act, self.n = act, n

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match, /):
        return cls(match["act"], int(match["n"]))

    async def callback(self, i: discord.Interaction):
        cfg = bot.store.cfg(i.guild_id)
        ev = cfg["events"]["items"].get(str(self.n))
        if not ev:
            return await say(i, "ℹ️ Этот сбор уже удалён.", ephemeral=True)
        if self.act == "manage":
            if not event_ok(i.user, cfg):
                return await say(i, "🚫 Управляют сбором только организаторы.", ephemeral=True)
            return await say(i, f"⚙️ Сбор №{self.n}: **{ev['title']}**", view=EventManage(i.user.id, self.n, ev),
                             ephemeral=True)
        if ev["status"] != "open" or time.time() >= ev["start"]:
            return await say(i, "ℹ️ Запись уже закрыта.", ephemeral=True)
        uid = i.user.id
        if self.act == "join":
            if uid in ev["main"] or uid in ev["reserve"]:
                return await say(i, "ℹ️ Вы уже записаны.", ephemeral=True)
            if len(ev["main"]) < ev["size"]:
                ev["main"].append(uid)
                text = "✅ Вы в основном составе."
            elif len(ev["reserve"]) < RESERVE_MAX:
                ev["reserve"].append(uid)
                text = f"🕒 Мест нет, вы в резерве под номером {len(ev['reserve'])}. Если кто-то выйдет, бот напишет."
            else:
                return await say(i, "❌ Мест и резерва не осталось.", ephemeral=True)
        else:
            if uid not in ev["main"] and uid not in ev["reserve"]:
                return await say(i, "ℹ️ Вы и так не записаны.", ephemeral=True)
            for group in ("main", "reserve"):
                if uid in ev[group]:
                    ev[group].remove(uid)
            text = "✅ Вы убраны из списка."
        bot.store.save()
        await say(i, text, ephemeral=True)
        await event_promote(i.guild, ev)
        await event_refresh(i.guild, self.n, ev)


class EventManage(discord.ui.View):
    """Личная панель организатора: состав, отмена, явка."""
    def __init__(self, user_id: int, n: int, ev: dict):
        super().__init__(timeout=600)
        self.user_id, self.n, self.absent = user_id, n, []
        past = time.time() >= ev["start"]
        if ev["status"] == "open" and not past:
            self.users(0, "Записать или убрать участника", self.toggle, 1)
            self.button(1, "Позвать недостающих", discord.ButtonStyle.primary, self.call)
            self.button(1, "Отменить сбор", discord.ButtonStyle.danger, self.cancel)
        elif ev["status"] != "cancelled" and not ev.get("checked"):
            self.users(0, "Кто из основного состава не пришёл", self.pick_absent, 20)
            self.button(1, "Подтвердить явку", discord.ButtonStyle.success, self.confirm)

    def users(self, row, text, action, most):
        sel = discord.ui.UserSelect(row=row, placeholder=text, min_values=0, max_values=most)

        async def cb(i):
            await action(i, [u for u in sel.values if not u.bot])
        sel.callback = cb
        self.add_item(sel)

    def button(self, row, label, style, action):
        b = discord.ui.Button(row=row, label=label, style=style)

        async def cb(i):
            await action(i)
        b.callback = cb
        self.add_item(b)

    async def interaction_check(self, i: discord.Interaction) -> bool:
        cfg = bot.store.cfg(i.guild_id)
        if i.user.id == self.user_id and event_ok(i.user, cfg) and str(self.n) in cfg["events"]["items"]:
            return True
        await say(i, "🚫 Нет доступа или сбор удалён.", ephemeral=True)
        return False

    def event(self, i) -> dict:
        return bot.store.cfg(i.guild_id)["events"]["items"][str(self.n)]

    async def done(self, i, text: str, ev: dict):
        bot.store.save()
        await say(i, text, ephemeral=True, allowed_mentions=discord.AllowedMentions.none())
        await event_refresh(i.guild, self.n, ev)

    async def toggle(self, i, users: list):
        ev = self.event(i)
        if not users or ev["status"] != "open":
            return await i.response.defer()
        uid = users[0].id
        if uid in ev["main"] or uid in ev["reserve"]:
            ev["main"] = [u for u in ev["main"] if u != uid]
            ev["reserve"] = [u for u in ev["reserve"] if u != uid]
            text = f"✅ <@{uid}> убран из сбора."
        else:
            ev["main" if len(ev["main"]) < ev["size"] else "reserve"].append(uid)
            text = f"✅ <@{uid}> записан."
        await self.done(i, text, ev)
        await event_promote(i.guild, ev)
        await event_refresh(i.guild, self.n, ev)

    async def call(self, i):
        ev = self.event(i)
        role = bot.store.cfg(i.guild_id)["events"]["role"]
        left = ev["size"] - len(ev["main"])
        if ev["status"] != "open" or left <= 0:
            return await say(i, "ℹ️ Свободных мест нет или сбор закрыт.", ephemeral=True)
        if time.time() - ev.get("called", 0) < 600:
            return await say(i, "⏳ Звать повторно можно раз в 10 минут.", ephemeral=True)
        ch = i.guild.get_channel(ev["channel"])
        if not ch:
            return await say(i, "❌ Канал сбора не найден.", ephemeral=True)
        ev["called"] = int(time.time())
        bot.store.save()
        await ch.send(f"<@&{role}>" if role else None,
                      embed=card(f"⏰ На «{ev['title']}» не хватает {left} чел. Старт <t:{ev['start']}:R>.", i.guild_id),
                      allowed_mentions=discord.AllowedMentions(roles=True))
        await say(i, "✅ Позвал.", ephemeral=True)

    async def cancel(self, i):
        ev = self.event(i)
        if ev["status"] != "open":
            return await say(i, "ℹ️ Сбор уже закрыт.", ephemeral=True)
        ev["status"] = "cancelled"
        await self.done(i, "✅ Сбор отменён.", ev)
        await audit(i.guild, bot.store.cfg(i.guild_id), i.user.id, "events", f"Отменён сбор №{self.n} «{ev['title']}»")

    async def pick_absent(self, i, users: list):
        self.absent = [u.id for u in users]
        await i.response.defer()

    async def confirm(self, i):
        cfg = bot.store.cfg(i.guild_id)
        ev = self.event(i)
        if ev.get("checked") or ev["status"] == "cancelled" or time.time() < ev["start"]:
            return await say(i, "ℹ️ Явка уже отмечена или сбор ещё не начался.", ephemeral=True)
        ev["checked"], ev["status"] = True, "closed"
        missed = [u for u in ev["main"] if u in self.absent]
        for uid in ev["main"]:
            stat = cfg["events"]["stats"].setdefault(str(uid), {"went": [], "missed": 0})
            if uid in missed:
                stat["missed"] += 1
            else:
                stat["went"] = (stat["went"] + [ev["start"]])[-200:]
        await self.done(i, f"✅ Явка отмечена: пришли {len(ev['main']) - len(missed)}, не пришли {len(missed)}.", ev)
        await audit(i.guild, cfg, i.user.id, "events",
                    f"Явка на сбор №{self.n}: пришли {len(ev['main']) - len(missed)} из {len(ev['main'])}")


class EventModal(discord.ui.Modal):
    def __init__(self, kind: str, channel_id: int):
        super().__init__(title=EVENT_TYPES[kind]["name"])
        self.kind, self.channel_id = kind, channel_id
        ui = discord.ui
        self.when = ui.TextInput(label="Старт: ЧЧ:ММ или ДД.ММ ЧЧ:ММ", max_length=11, placeholder="21:00")
        self.note = ui.TextInput(label="Комментарий", required=False, max_length=300,
                                 placeholder="Где собираемся, что взять")
        self.add_item(self.when)
        self.name = self.size = None
        if kind == "custom":
            self.name = ui.TextInput(label="Название", max_length=80)
            self.size = ui.TextInput(label="Мест (1–25)", default="10", max_length=2)
            self.add_item(self.name)
            self.add_item(self.size)
        self.add_item(self.note)

    async def on_submit(self, i: discord.Interaction):
        cfg = bot.store.cfg(i.guild_id)
        if not event_ok(i.user, cfg):
            return await say(i, "🚫 Создавать сборы могут только организаторы.", ephemeral=True)
        when = event_time(cfg, self.when.value)
        if not when:
            return await say(i, "❌ Время пишется так: 21:00 или 05.01 21:00, не дальше 30 дней.", ephemeral=True)
        kind = EVENT_TYPES[self.kind]
        size, title = kind["size"], kind["name"]
        if self.kind == "custom":
            raw = self.size.value.strip()
            if not (raw.isascii() and raw.isdigit() and 1 <= int(raw) <= 25):
                return await say(i, "❌ Мест — от 1 до 25.", ephemeral=True)
            size, title = int(raw), self.name.value.strip() or "Сбор"
        ch = i.guild.get_channel(cfg["events"]["channel"] or self.channel_id)
        if not ch:
            return await say(i, "❌ Канал не найден.", ephemeral=True)
        await i.response.defer(ephemeral=True)
        data = cfg["events"]
        n = data["next_id"]
        data["next_id"] += 1
        ev = {"type": self.kind, "title": title, "size": size, "need": min(kind["need"], size),
              "start": int(when.timestamp()), "note": self.note.value.strip(), "main": [], "reserve": [],
              "status": "open", "channel": ch.id, "message": 0, "by": i.user.id, "reminded": False}
        try:
            msg = await ch.send(view=event_view(i.guild_id, n, ev),
                                allowed_mentions=discord.AllowedMentions(roles=True, users=False))
        except discord.HTTPException as ex:
            return await follow(i, f"❌ Не удалось отправить сбор: {ex}", ephemeral=True)
        ev["message"] = msg.id
        data["items"][str(n)] = ev
        for key, old in list(data["items"].items()):
            if old["start"] < time.time() - 30 * 86400:
                del data["items"][key]
        bot.store.save()
        warning = league_closed(self.kind, when)
        await follow(i, f"✅ Сбор №{n} опубликован в {ch.mention}." + (f"\n{warning}" if warning else ""),
                     ephemeral=True)
        await audit(i.guild, cfg, i.user.id, "events", f"Открыт сбор №{n} «{title}» на <t:{ev['start']}:f>")


class EventCreate(discord.ui.View):
    def __init__(self, user_id: int):
        super().__init__(timeout=300)
        self.user_id = user_id
        for row, key in ((0, "league5"), (0, "league10"), (0, "league20"), (1, "raid"), (1, "custom")):
            kind = EVENT_TYPES[key]
            b = discord.ui.Button(row=row, label=kind["name"], emoji=kind["emoji"],
                                  style=discord.ButtonStyle.primary)

            async def cb(i, key=key):
                await i.response.send_modal(EventModal(key, i.channel_id))
            b.callback = cb
            self.add_item(b)

    async def interaction_check(self, i: discord.Interaction) -> bool:
        return i.user.id == self.user_id


@bot.tree.command(name="event", description="Открыть сбор: лига семей, облава или свой")
@app_commands.guild_only()
async def cmd_event(i: discord.Interaction):
    cfg = bot.store.cfg(i.guild_id)
    if not event_ok(i.user, cfg):
        return await say(i, "🚫 Создавать сборы могут только организаторы (доступы — в `/setup`).", ephemeral=True)
    data = cfg["events"]
    where = f"<#{data['channel']}>" if data["channel"] else "этот канал"
    who = f"<@&{data['role']}>" if data["role"] else "никого (роль не выбрана в `/setup`)"
    await say(i, f"🎮 Что собираем?\nКарточка уйдёт в {where}, пинг: {who}.", view=EventCreate(i.user.id),
              ephemeral=True, allowed_mentions=discord.AllowedMentions.none())


async def event_tick(guild: discord.Guild, cfg: dict):
    """Напоминания перед стартом и закрытие записи."""
    now = time.time()
    for n, ev in list(cfg["events"]["items"].items()):
        if ev["status"] != "open":
            continue
        kind = EVENT_TYPES[ev["type"]]
        if now >= ev["start"]:
            ev["status"] = "closed"
            bot.store.save()
            await event_refresh(guild, n, ev)
        elif not ev["reminded"] and now >= ev["start"] - kind["remind"] * 60:
            ev["reminded"] = True
            bot.store.save()
            ch = guild.get_channel(ev["channel"])
            if ch and ev["main"]:
                text = f"⏰ «{ev['title']}» — старт <t:{ev['start']}:R>."
                if ev["type"] == "raid":
                    text += f"\nОткрылся сбор команд: подайте заявку в игре ({kind['where']})."
                elif kind["where"]:
                    text += f"\nСобираемся в игре: {kind['where']}."
                if len(ev["main"]) < ev["need"]:
                    text += f"\n⚠️ Не хватает минимум {ev['need'] - len(ev['main'])} чел."
                try:
                    await ch.send(" ".join(f"<@{u}>" for u in ev["main"]), embed=card(text, guild.id),
                                  allowed_mentions=discord.AllowedMentions(users=True))
                except discord.HTTPException:
                    log.warning("Напоминание о сборе №%s не отправлено", n)


@tasks.loop(minutes=1)
async def event_watch():
    for gid in list(bot.store.data):
        guild = bot.get_guild(int(gid))
        if guild:
            try:
                await event_tick(guild, bot.store.cfg(guild.id))
            except Exception:
                log.exception("Сборы не обработаны (guild %s)", gid)


@event_watch.before_loop
async def before_event_watch():
    await bot.wait_until_ready()


def event_count(stat: dict, days: int) -> int:
    return sum(1 for t in stat.get("went", []) if t >= time.time() - days * 86400)
