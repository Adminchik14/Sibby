# ───────────────────────────── дни рождения ─────────────────────────────
# Хранится только день и месяц: год и возраст боту не нужны. Участник сам решает, указывать ли дату.
BDAY_TEXT = "Сегодня день рождения у {user}! 🎂\nСемья поздравляет и желает удачи во всех начинаниях."


def parse_bday(raw: str) -> Optional[tuple]:
    m = re.fullmatch(r"(\d{1,2})\.(\d{1,2})", raw.strip())
    if not m:
        return None
    day, month = int(m.group(1)), int(m.group(2))
    try:
        datetime(2000, month, day)            # 2000 — високосный, поэтому 29.02 тоже принимается
    except ValueError:
        return None
    return day, month


def next_bday(day: int, month: int, today):
    """Ближайшая дата праздника; 29 февраля в обычный год отмечается 28-го."""
    for year in (today.year, today.year + 1):
        try:
            date = today.replace(year=year, month=month, day=day)
        except ValueError:
            date = today.replace(year=year, month=2, day=28)
        if date >= today:
            return date


def bday_embed(gid: int, cfg: dict, uid: int) -> discord.Embed:
    items = cfg["birthdays"]["items"]
    today = datetime.now(ZoneInfo(cfg["tz"])).date()
    soon = sorted((next_bday(*v, today), int(u)) for u, v in items.items())[:10]
    mine = items.get(str(uid))
    e = discord.Embed(title="🎂 Дни рождения", colour=style_colour(gid, "family", discord.Colour.magenta()),
                      description=f"Ваш: **{mine[0]:02d}.{mine[1]:02d}**" if mine else "Ваша дата не указана.")
    e.add_field(name="Ближайшие", value="\n".join(
        f"`{d:%d.%m}` <@{u}>" + (" — сегодня! 🎉" if d == today else "") for d, u in soon) or "Пока никто не указал.")
    return e


class BdayModal(discord.ui.Modal, title="Мой день рождения"):
    date = discord.ui.TextInput(label="День и месяц, ДД.ММ (пусто — удалить)", required=False, max_length=5,
                                placeholder="07.03")

    async def on_submit(self, i: discord.Interaction):
        cfg = bot.store.cfg(i.guild_id)
        items, raw = cfg["birthdays"]["items"], self.date.value.strip()
        if not raw:
            items.pop(str(i.user.id), None)
            text = "✅ Дата удалена."
        elif (parsed := parse_bday(raw)) is None:
            return await say(i, "❌ Нужен формат ДД.ММ, например 07.03.", ephemeral=True)
        else:
            items[str(i.user.id)] = list(parsed)
            text = f"✅ Запомнил: {parsed[0]:02d}.{parsed[1]:02d}. Дату видят участники сервера."
        bot.store.save()
        await say(i, text, ephemeral=True)


class BdayButton(discord.ui.DynamicItem[discord.ui.Button], template=r"bday:set"):
    def __init__(self):
        super().__init__(discord.ui.Button(label="День рождения", emoji="🎂", style=discord.ButtonStyle.secondary,
                                           custom_id="bday:set"))

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match, /):
        return cls()

    async def callback(self, i: discord.Interaction):
        await i.response.send_modal(BdayModal())


@bot.tree.command(name="birthday", description="Дни рождения: указать свой и посмотреть ближайшие")
@app_commands.guild_only()
async def cmd_birthday(i: discord.Interaction):
    view = discord.ui.View(timeout=None)
    view.add_item(BdayButton())
    await say(i, embed=bday_embed(i.guild_id, bot.store.cfg(i.guild_id), i.user.id), view=view, ephemeral=True,
              allowed_mentions=discord.AllowedMentions.none())


async def bday_tick(guild: discord.Guild, cfg: dict):
    """Раз в день в назначенный час: снимает вчерашнюю роль именинника и поздравляет сегодняшних."""
    data = cfg["birthdays"]
    now = datetime.now(ZoneInfo(cfg["tz"]))
    today = now.date()
    if data["last"] == today.isoformat() or now.hour < data["hour"]:
        return
    ch = guild.get_channel(data["channel"] or 0)
    role = guild.get_role(data["role"] or 0)
    if not ch and not role:
        return
    data["last"] = today.isoformat()           # отмечаем до отправки, чтобы не поздравить дважды
    old, data["wearing"] = data["wearing"], []
    bot.store.save()
    for uid in old:
        member = role and await resolve_member(guild, uid)
        if member:
            try:
                await member.remove_roles(role, reason="День рождения прошёл")
            except discord.HTTPException:
                log.warning("Роль именинника не снята (guild %s)", guild.id)
    for key, (day, month) in list(data["items"].items()):
        if next_bday(day, month, today) != today:
            continue
        uid = int(key)
        member = await resolve_member(guild, uid)
        if member is None:
            continue
        if role:
            try:
                await member.add_roles(role, reason="День рождения")
                data["wearing"].append(uid)
            except discord.HTTPException:
                log.warning("Роль именинника не выдана (guild %s)", guild.id)
        if data["tax_free"] and cfg["tax"]["enabled"]:
            rec = tax_rec(cfg, uid)
            until = week_of(cfg, datetime.fromisoformat(tax_cycle(cfg)).date())[1].isoformat()
            if rec["exempt"] != "forever" and (rec["exempt"] or "") < until:
                rec["exempt"] = until
        bot.store.save()
        if ch:
            gift = "\n🎁 Подарок от семьи: неделя без налога." if data["tax_free"] and cfg["tax"]["enabled"] else ""
            e = discord.Embed(title="🎉 С днём рождения!", colour=discord.Colour.magenta(),
                              description=data["text"].replace("{user}", f"<@{uid}>")[:3900] + gift)
            e.set_thumbnail(url=member.display_avatar.url)
            try:
                await ch.send(f"<@{uid}>", embed=e, allowed_mentions=discord.AllowedMentions(users=True))
            except discord.HTTPException:
                log.warning("Поздравление не отправлено (guild %s)", guild.id)
    bot.store.save()


# ───────────────────────────── розыгрыши ─────────────────────────────
GW_RULES = {"no_debt": "Без долга по налогу", "no_fines": "Без неоплаченных штрафов",
            "in_roster": "Состоит в составе семьи", "no_repeat": "Не побеждал за последние 30 дней"}


def gw_ok(member: discord.Member, cfg: dict) -> bool:
    if privileged(member, cfg):
        return True
    explicit = in_access(member, cfg["giveaways"]["access"])
    if frozen(cfg):
        return explicit
    return member.guild_permissions.administrator or explicit


def gw_duration(raw: str) -> Optional[int]:
    m = re.fullmatch(r"(\d{1,4})\s*([мчд])", raw.strip().lower())
    if not m:
        return None
    seconds = int(m.group(1)) * {"м": 60, "ч": 3600, "д": 86400}[m.group(2)]
    return seconds if 60 <= seconds <= 60 * 86400 else None


def gw_refusal(cfg: dict, g: dict, uid: int, roles: set) -> Optional[str]:
    """Почему участник не подходит под условия (None — подходит)."""
    if g["role"] and g["role"] not in roles:
        return f"нужна роль <@&{g['role']}>"
    rules = g["rules"]
    if "no_debt" in rules and cfg["tax"]["members"].get(str(uid), {}).get("debt"):
        return "есть долг по налогу"
    if "no_fines" in rules and any(f["user"] == uid and f["status"] in ("active", "payment", "appeal")
                                   for f in cfg["fines"]["items"].values()):
        return "есть неоплаченные штрафы"
    if "in_roster" in rules and not any(x["user"] == uid for r in cfg["rosters"].values()
                                        for s in r["sections"] for x in s["entries"]):
        return "вас нет в составах семьи"
    if "no_repeat" in rules and any(uid in x.get("winners", []) and x["end"] >= time.time() - 30 * 86400
                                    for x in cfg["giveaways"]["items"].values() if x is not g):
        return "вы уже побеждали за последние 30 дней"
    return None


def gw_embed(n, g: dict) -> discord.Embed:
    done = g["status"] != "open"
    colour = discord.Colour.dark_grey() if done else discord.Colour.from_rgb(155, 89, 182)
    e = discord.Embed(title=f"🎁 {g['prize']}"[:256], colour=colour, description=g["text"] or None)
    e.add_field(name="⏰ " + ("Завершён" if done else "Итоги"), value=f"<t:{g['end']}:f> (<t:{g['end']}:R>)")
    e.add_field(name="🏆 Победителей", value=str(g["count"]))
    e.add_field(name="👥 Участников", value=str(len(g["players"])))
    rules = ([f"▸ Роль <@&{g['role']}>"] if g["role"] else []) + [f"▸ {GW_RULES[r]}" for r in g["rules"]]
    if g["bonus"]:
        rules.append(f"▸ ⭐ Двойной шанс с ролью <@&{g['bonus']}>")
    if rules:
        e.add_field(name="📋 Условия", value="\n".join(rules), inline=False)
    if g["status"] == "cancelled":
        e.add_field(name="✖️ Розыгрыш отменён", value="\u200b", inline=False)
    elif done:
        e.add_field(name="🎉 Победители", inline=False,
                    value=" ".join(f"<@{u}>" for u in g["winners"]) or "Подходящих участников не нашлось.")
    e.set_footer(text=f"Розыгрыш №{n}")
    return e


def gw_view(n, g: dict) -> discord.ui.View:
    view = discord.ui.View(timeout=None)
    if g["status"] == "open":
        view.add_item(GiveawayButton("join", int(n)))
    if g["status"] != "cancelled":
        view.add_item(GiveawayButton("manage", int(n)))
    return view


async def gw_refresh(guild: discord.Guild, n, g: dict):
    ch = guild.get_channel(g["channel"])
    if ch:
        try:
            await ch.get_partial_message(g["message"]).edit(embed=gw_embed(n, g), view=gw_view(n, g))
        except discord.HTTPException:
            log.warning("Карточка розыгрыша №%s не обновлена (guild %s)", n, guild.id)


async def gw_draw(guild: discord.Guild, cfg: dict, n, g: dict, exclude: tuple = ()) -> list:
    """Выбирает победителей случайно. Условия проверяются ещё раз на момент розыгрыша."""
    tickets = {}
    for uid in g["players"]:
        if uid in exclude:
            continue
        member = await resolve_member(guild, uid)
        if member is None:
            continue
        roles = {r.id for r in member.roles}
        if not gw_refusal(cfg, g, uid, roles):
            tickets[uid] = 2 if g["bonus"] in roles else 1
    rng, winners = secrets.SystemRandom(), []
    while tickets and len(winners) < g["count"]:
        pick = rng.choices(list(tickets), weights=list(tickets.values()))[0]
        winners.append(pick)
        del tickets[pick]
    return winners


async def gw_announce(guild: discord.Guild, g: dict, winners: list, title: str):
    ch = guild.get_channel(g["channel"])
    if not ch:
        return
    text = (f"{title}: **{g['prize']}**\n" + " ".join(f"<@{u}>" for u in winners)
            if winners else f"«{g['prize']}»: подходящих участников не нашлось.")
    try:
        await ch.send(" ".join(f"<@{u}>" for u in winners) or None, embed=card(f"🎉 {text}", guild.id),
                      allowed_mentions=discord.AllowedMentions(users=True))
    except discord.HTTPException:
        log.warning("Итоги розыгрыша не отправлены (guild %s)", guild.id)
    for uid in winners:
        member = await resolve_member(guild, uid)
        if member:
            try:
                await member.send(embed=card(f"🎉 Вы выиграли «{g['prize']}» на сервере «{guild.name}»!", guild.id))
            except discord.HTTPException:
                pass


gw_busy: set = set()          # (сервер, номер) — розыгрыш, по которому прямо сейчас выбирают победителей


async def gw_finish(guild: discord.Guild, cfg: dict, n, g: dict):
    key = (guild.id, str(n))
    if g["status"] not in ("open", "drawing") or key in gw_busy:
        return
    gw_busy.add(key)                      # чтобы таймер и кнопка не провели розыгрыш дважды
    g["status"] = "drawing"               # в этом состоянии не принимаются участники и отмена
    g["end"] = min(g["end"], int(time.time()))
    try:
        winners = await gw_draw(guild, cfg, n, g)
    finally:
        gw_busy.discard(key)              # после сбоя таймер попробует ещё раз
    g.update(status="done", winners=winners)
    bot.store.save()
    await gw_refresh(guild, n, g)
    await gw_announce(guild, g, winners, "Итоги розыгрыша")
    await audit(guild, cfg, 0, "events", f"Розыгрыш №{n} «{g['prize']}» завершён: победителей {len(winners)}")


class GiveawayButton(discord.ui.DynamicItem[discord.ui.Button], template=r"gw:(?P<act>join|manage):(?P<n>\d+)"):
    def __init__(self, act: str, n: int):
        label, emoji, style = (("Участвовать", "🎉", discord.ButtonStyle.success) if act == "join"
                               else ("Управление", "⚙️", discord.ButtonStyle.secondary))
        super().__init__(discord.ui.Button(label=label, emoji=emoji, style=style, custom_id=f"gw:{act}:{n}"))
        self.act, self.n = act, n

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match, /):
        return cls(match["act"], int(match["n"]))

    async def callback(self, i: discord.Interaction):
        cfg = bot.store.cfg(i.guild_id)
        g = cfg["giveaways"]["items"].get(str(self.n))
        if not g:
            return await say(i, "ℹ️ Этот розыгрыш уже удалён.", ephemeral=True)
        if self.act == "manage":
            if not gw_ok(i.user, cfg):
                return await say(i, "🚫 Управляют розыгрышем только организаторы.", ephemeral=True)
            return await say(i, f"⚙️ Розыгрыш №{self.n}: **{g['prize']}**",
                             view=GiveawayManage(i.user.id, self.n, g), ephemeral=True)
        if g["status"] != "open" or time.time() >= g["end"]:
            return await say(i, "ℹ️ Приём участников закрыт.", ephemeral=True)
        uid = i.user.id
        if uid in g["players"]:
            g["players"].remove(uid)          # повторное нажатие — выход
            text = "✅ Вы больше не участвуете."
        elif (why := gw_refusal(cfg, g, uid, {r.id for r in i.user.roles})):
            return await say(i, f"❌ Участвовать нельзя: {why}.", ephemeral=True,
                             allowed_mentions=discord.AllowedMentions.none())
        else:
            g["players"].append(uid)
            text = "🎉 Вы участвуете! Чтобы выйти, нажмите кнопку ещё раз."
        bot.store.save()
        await say(i, text, ephemeral=True)
        await gw_refresh(i.guild, self.n, g)


class GiveawayManage(discord.ui.View):
    def __init__(self, user_id: int, n: int, g: dict):
        super().__init__(timeout=300)
        self.user_id, self.n = user_id, n
        options = ((("Подвести итоги сейчас", discord.ButtonStyle.success, self.finish),
                    ("Отменить розыгрыш", discord.ButtonStyle.danger, self.cancel)) if g["status"] == "open"
                   else (("Перевыбрать победителей", discord.ButtonStyle.primary, self.reroll),)
                   if g["status"] == "done" else ())
        for label, style, action in options:
            b = discord.ui.Button(label=label, style=style)

            async def cb(i, action=action):
                cfg = bot.store.cfg(i.guild_id)
                item = cfg["giveaways"]["items"].get(str(self.n))
                if not item or not gw_ok(i.user, cfg):
                    return await say(i, "🚫 Нет доступа или розыгрыш удалён.", ephemeral=True)
                await action(i, cfg, item)
            b.callback = cb
            self.add_item(b)

    async def interaction_check(self, i: discord.Interaction) -> bool:
        return i.user.id == self.user_id

    async def finish(self, i, cfg, g):
        if g["status"] != "open":
            return await say(i, "ℹ️ Уже завершён.", ephemeral=True)
        await i.response.defer(ephemeral=True)
        await gw_finish(i.guild, cfg, self.n, g)
        await follow(i, "✅ Итоги подведены.", ephemeral=True)

    async def cancel(self, i, cfg, g):
        if g["status"] != "open":
            return await say(i, "ℹ️ Уже завершён.", ephemeral=True)
        g["status"] = "cancelled"
        bot.store.save()
        await say(i, "✅ Розыгрыш отменён.", ephemeral=True)
        await gw_refresh(i.guild, self.n, g)
        await audit(i.guild, cfg, i.user.id, "events", f"Отменён розыгрыш №{self.n} «{g['prize']}»")

    async def reroll(self, i, cfg, g):
        if g["status"] != "done":
            return await say(i, "ℹ️ Перевыбрать можно только после итогов.", ephemeral=True)
        key = (i.guild.id, str(self.n))
        if key in gw_busy:
            return await say(i, "⏳ Победители уже выбираются.", ephemeral=True)
        gw_busy.add(key)
        try:
            await i.response.defer(ephemeral=True)
            winners = await gw_draw(i.guild, cfg, self.n, g, exclude=tuple(g["winners"]))
        finally:
            gw_busy.discard(key)
        if not winners:
            return await follow(i, "ℹ️ Других подходящих участников нет.", ephemeral=True)
        g["winners"] = winners
        bot.store.save()
        await gw_refresh(i.guild, self.n, g)
        await gw_announce(i.guild, g, winners, "Новые победители")
        await audit(i.guild, cfg, i.user.id, "events", f"Перевыбраны победители розыгрыша №{self.n}")
        await follow(i, "✅ Выбраны новые победители.", ephemeral=True)


class GiveawaySetup(discord.ui.View):
    """Шаг после окна: условия, канал и публикация."""
    def __init__(self, user_id: int, draft: dict):
        super().__init__(timeout=600)
        self.user_id, self.draft, self.sent = user_id, draft, False
        for row, key, text in ((0, "role", "Участвовать может только роль (необязательно)"),
                               (1, "bonus", "Роль с двойным шансом (необязательно)")):
            sel = discord.ui.RoleSelect(row=row, placeholder=text, min_values=0, max_values=1)

            async def cb(i, sel=sel, key=key):
                self.draft[key] = sel.values[0].id if sel.values else None
                await i.response.defer()
            sel.callback = cb
            self.add_item(sel)
        rules = discord.ui.Select(row=2, placeholder="Дополнительные условия", min_values=0,
                                  max_values=len(GW_RULES) + 1, options=[
            *[discord.SelectOption(label=n, value=k) for k, n in GW_RULES.items()],
            discord.SelectOption(label="Пинговать роль участников при публикации", value="ping", emoji="🔔")])

        async def rules_cb(i):
            self.draft["rules"] = [v for v in rules.values if v != "ping"]
            self.draft["ping"] = "ping" in rules.values
            await i.response.defer()
        rules.callback = rules_cb
        self.add_item(rules)
        channel = discord.ui.ChannelSelect(row=3, placeholder="Канал (по умолчанию — этот)",
                                           channel_types=[discord.ChannelType.text], min_values=0, max_values=1)

        async def channel_cb(i):
            self.draft["channel"] = channel.values[0].id if channel.values else self.draft["home"]
            await i.response.defer()
        channel.callback = channel_cb
        self.add_item(channel)
        publish = discord.ui.Button(row=4, label="Опубликовать", emoji="🚀", style=discord.ButtonStyle.success)
        publish.callback = self.publish
        self.add_item(publish)

    async def interaction_check(self, i: discord.Interaction) -> bool:
        return i.user.id == self.user_id

    async def publish(self, i: discord.Interaction):
        cfg = bot.store.cfg(i.guild_id)
        if not gw_ok(i.user, cfg):
            return await say(i, "🚫 Создавать розыгрыши могут только организаторы.", ephemeral=True)
        if self.sent:
            return await i.response.defer()
        d = self.draft
        ch = i.guild.get_channel(d["channel"])
        if not ch:
            return await say(i, "❌ Канал не найден.", ephemeral=True)
        self.sent = True
        await i.response.defer(ephemeral=True)
        data = cfg["giveaways"]
        n = data["next_id"]
        data["next_id"] += 1
        g = {"prize": d["prize"], "text": d["text"], "count": d["count"], "end": int(time.time()) + d["duration"],
             "role": d["role"], "bonus": d["bonus"], "rules": d["rules"], "players": [], "winners": [],
             "status": "open", "channel": ch.id, "message": 0, "by": i.user.id}
        ping = f"<@&{d['role']}>" if d["ping"] and d["role"] else None
        try:
            msg = await ch.send(ping, embed=gw_embed(n, g), view=gw_view(n, g),
                                allowed_mentions=discord.AllowedMentions(roles=True, users=False))
        except discord.HTTPException as ex:
            self.sent = False
            return await follow(i, f"❌ Не удалось опубликовать: {ex}", ephemeral=True)
        g["message"] = msg.id
        data["items"][str(n)] = g
        for key, old in list(data["items"].items()):
            if old["status"] != "open" and old["end"] < time.time() - 60 * 86400:
                del data["items"][key]
        bot.store.save()
        await follow(i, f"✅ Розыгрыш №{n} опубликован в {ch.mention}.", ephemeral=True)
        await audit(i.guild, cfg, i.user.id, "events", f"Открыт розыгрыш №{n} «{g['prize']}»")


class GiveawayModal(discord.ui.Modal, title="Новый розыгрыш"):
    prize = discord.ui.TextInput(label="Приз", max_length=100)
    length = discord.ui.TextInput(label="Длительность: 30м, 2ч или 3д", default="1д", max_length=6)
    count = discord.ui.TextInput(label="Сколько победителей (1–20)", default="1", max_length=2)
    text = discord.ui.TextInput(label="Описание", style=discord.TextStyle.paragraph, required=False, max_length=600)

    def __init__(self, channel_id: int):
        super().__init__()
        self.channel_id = channel_id

    async def on_submit(self, i: discord.Interaction):
        duration, raw = gw_duration(self.length.value), self.count.value.strip()
        if not duration:
            return await say(i, "❌ Длительность пишется так: 30м, 2ч, 3д (от минуты до 60 дней).", ephemeral=True)
        if not (raw.isascii() and raw.isdigit() and 1 <= int(raw) <= 20):
            return await say(i, "❌ Победителей — от 1 до 20.", ephemeral=True)
        draft = {"prize": self.prize.value.strip(), "text": self.text.value.strip(), "count": int(raw),
                 "duration": duration, "role": None, "bonus": None, "rules": [], "ping": False,
                 "channel": self.channel_id, "home": self.channel_id}
        await say(i, f"🎁 **{draft['prize']}**: задайте условия (всё необязательно) и нажмите «Опубликовать».",
                  view=GiveawaySetup(i.user.id, draft), ephemeral=True)


@bot.tree.command(name="giveaway", description="Создать розыгрыш с условиями участия")
@app_commands.guild_only()
async def cmd_giveaway(i: discord.Interaction):
    if not gw_ok(i.user, bot.store.cfg(i.guild_id)):
        return await say(i, "🚫 Создавать розыгрыши могут только организаторы (доступы — в `/setup`).",
                         ephemeral=True)
    await i.response.send_modal(GiveawayModal(i.channel_id))


@tasks.loop(minutes=1)
async def fun_watch():
    for gid in list(bot.store.data):
        guild = bot.get_guild(int(gid))
        if not guild:
            continue
        cfg = bot.store.cfg(guild.id)
        try:
            await bday_tick(guild, cfg)
        except Exception:
            log.exception("Дни рождения не обработаны (guild %s)", gid)
        for n, g in list(cfg["giveaways"]["items"].items()):
            if g["status"] in ("open", "drawing") and time.time() >= g["end"]:
                try:
                    await gw_finish(guild, cfg, n, g)
                except Exception:
                    log.exception("Розыгрыш №%s не подведён (guild %s)", n, gid)


@fun_watch.before_loop
async def before_fun_watch():
    await bot.wait_until_ready()
