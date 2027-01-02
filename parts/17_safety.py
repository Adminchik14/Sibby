# ───────────────────────────── репетиция налогового дня ─────────────────────────────
# Показывает, что произойдёт при объявлении. Ничего не меняет, ролей не трогает и никого не пингует.
REHEARSAL_MAX = 60          # сколько должников проверять по ролям (каждый — запрос к Discord)


async def tax_rehearsal(i: discord.Interaction):
    cfg = bot.store.cfg(i.guild_id)
    if not (tax_ok(i.user, cfg, "review") or tax_ok(i.user, cfg, "manage")):
        return await say(i, tax_deny(cfg, "review"), ephemeral=True)
    t, guild = cfg["tax"], i.guild
    if not t["enabled"]:
        return await say(i, "ℹ️ Учёт налога не включён.", ephemeral=True)
    await i.response.defer(ephemeral=True)
    cycle = tax_cycle(cfg)
    lists = tax_announce_state(guild, cfg, None, cycle)
    problems = [x for x in channel_problems(guild, cfg)[1] if x.startswith("❌")]
    if not tax_payers(guild, cfg):
        problems.append("❌ Плательщиков нет: проверьте список или роль")
    ranks, debtors = [], [(u, lv) for lv in (1, 2) for u in lists[f"warn{lv}"]]
    for uid, level in debtors[:REHEARSAL_MAX]:
        member = await resolve_member(guild, uid)
        if member is None:
            problems.append(f"❌ <@{uid}>: участника нет на сервере")
            continue
        if t["rank_mode"] == "remove":
            own = [r for r in member.roles if r.id in t["rank_roles"]]
            if own:
                ranks.append(f"<@{uid}>: {' '.join(f'<@&{r.id}>' for r in own)}")
            problems += [f"❌ <@{uid}>: бот не сможет снять роль <@&{r.id}>" for r in own if not r.is_assignable()]
    e = discord.Embed(title="🎭 Репетиция налогового дня", colour=discord.Colour.blurple(),
                      description=f"Неделя **{fmt_week(cfg, datetime.fromisoformat(cycle).date())}** · "
                                  "ничего не изменено и никто не получил пинг.")
    for level in (1, 2):
        ids = lists[f"warn{level}"]
        e.add_field(name=f"⚠️ Предупреждение №{level}: {len(ids)}", value=clip_mentions(ids, 900) or "никто",
                    inline=False)
    if ranks:
        e.add_field(name="🎖 Будет снят ранг", value="\n".join(ranks[:12])[:1024], inline=False)
    text = "\n".join(dict.fromkeys(problems))
    e.add_field(name="🔧 Что помешает" if problems else "✅ Проверка пройдена",
                value=text[:1000] or "Права и роли в порядке.", inline=False)
    if len(debtors) > REHEARSAL_MAX:
        e.set_footer(text=f"Роли проверены у первых {REHEARSAL_MAX} должников из {len(debtors)}")
    await follow(i, embed=e, ephemeral=True, allowed_mentions=discord.AllowedMentions.none())


# ───────────────────────────── отмена решения ─────────────────────────────
UNDO_SECONDS = 3600
TAX_UNDO_KEYS = ("prepaid", "debt", "level", "streak")


def undo_save(cfg: dict, record: dict) -> int:
    data = cfg["undo"]
    for key, old in list(data["items"].items()):
        if old["ts"] < time.time() - UNDO_SECONDS:
            del data["items"][key]
    n = data["next_id"]
    data["next_id"] += 1
    data["items"][str(n)] = {**record, "ts": int(time.time())}
    bot.store.save()
    return n


def undo_view(n: int) -> discord.ui.View:
    view = discord.ui.View(timeout=None)
    view.add_item(UndoButton(n))
    return view


def tax_state(r: dict) -> dict:
    return {k: r.get(k, 0) for k in TAX_UNDO_KEYS}


def fine_state(f: dict) -> list:
    return [f["status"], f.get("note"), f.get("due"), (f.get("req") or {}).get("decision")]


async def undo_tax(i: discord.Interaction, cfg: dict, u: dict) -> Optional[str]:
    q = cfg["tax"]["requests"].get(u["key"])
    if not q or q["status"] != u["status"]:
        return "Заявка уже изменена."
    uid = q["user"]
    r = tax_rec(cfg, uid)
    if tax_state(r) != u["after"]:
        return "После этого решения у участника были другие изменения по налогу. Исправьте вручную: `/tax add`."
    r.update(u["before"])
    if q["status"] == "ok":
        cfg["tax"]["income"] -= u["income"]
    tax_log(cfg, uid, -q["weeks"] if q["status"] == "ok" else 0, i.user.id, "undo")
    q["status"] = "pending"
    q.pop("by", None)
    bot.store.save()
    problem = await tax_apply_roles(i.guild, cfg, uid)
    bot.store.save()
    await tax_refresh_collect(i.guild, cfg, uid)
    await tax_report(i.guild, cfg, [problem] if problem else [])
    ch = i.guild.get_channel(u["channel"])
    if ch:
        try:
            view = tax_request_buttons(int(u["key"]))
            if q.get("v2"):
                await ch.get_partial_message(u["message"]).edit(
                    view=tax_request_card(cfg, u["key"], q, view), allowed_mentions=discord.AllowedMentions.none())
            else:
                message = await ch.fetch_message(u["message"])
                embed = message.embeds[0]
                embed.colour = discord.Colour.gold()
                if embed.fields and embed.fields[-1].name == "Решение":
                    embed.remove_field(len(embed.fields) - 1)
                await message.edit(embed=keep_proof(embed, message), view=view)
        except discord.HTTPException:
            log.warning("Карточка оплаты не восстановлена (guild %s)", i.guild.id)
    await audit(i.guild, cfg, i.user.id, "tax", f"Отменено решение по оплате налога №{u['key']} (<@{uid}>)")
    return None


async def undo_fine(i: discord.Interaction, cfg: dict, u: dict) -> Optional[str]:
    f = get_fine(cfg, int(u["key"]))
    if not f or fine_state(f) != u["after"]:
        return "Штраф после этого решения уже изменился."
    f.clear()
    f.update(copy.deepcopy(u["before"]))
    fine_event(f, i.user.id, "Решение отменено", "")
    bot.store.save()
    req = f.get("req")
    ch = i.guild.get_channel(req["channel"]) if req else None
    if ch and req.get("message") and not req.get("decision"):
        try:
            await ch.get_partial_message(req["message"]).edit(
                **request_card(cfg, f, req, request_view(f["id"], req["kind"])),
                allowed_mentions=discord.AllowedMentions.none())
        except discord.HTTPException:
            log.warning("Карточка штрафа не восстановлена (guild %s)", i.guild.id)
    member = await resolve_member(i.guild, f["user"])
    if member and cfg["fines"]["notify_dm"] and wants(cfg, f["user"], "fines"):
        try:
            await member.send(embed=card(f"↩️ Решение по штрафу #{f['id']} на сервере «{i.guild.name}» отменено.",
                                         i.guild_id))
        except discord.HTTPException:
            pass
    await audit(i.guild, cfg, i.user.id, "fines", f"Отменено решение по штрафу #{f['id']} (<@{f['user']}>)")
    return None


class UndoButton(discord.ui.DynamicItem[discord.ui.Button], template=r"undo:(?P<n>\d+)"):
    def __init__(self, n: int):
        super().__init__(discord.ui.Button(label="Отменить решение", emoji="↩️", style=discord.ButtonStyle.secondary,
                                           custom_id=f"undo:{n}"))
        self.n = n

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match, /):
        return cls(int(match["n"]))

    async def callback(self, i: discord.Interaction):
        cfg = bot.store.cfg(i.guild_id)
        u = cfg["undo"]["items"].get(str(self.n))
        if not u or time.time() - u["ts"] > UNDO_SECONDS:
            return await say(i, "⏳ Отменить можно только в течение часа после решения.", ephemeral=True)
        allowed = tax_ok(i.user, cfg, "review") if u["kind"] == "tax" else fines_ok(i.user, cfg, "review")
        if not allowed or (i.user.id != u["by"] and not privileged(i.user, cfg)):
            return await say(i, "🚫 Отменить может тот, кто принял решение, или владелец сервера.", ephemeral=True)
        del cfg["undo"]["items"][str(self.n)]          # сразу, чтобы двойное нажатие не отменило дважды
        await i.response.defer(ephemeral=True)
        if u["kind"] == "fines_bulk":
            failed = [x["key"] for x in u["items"] if await undo_fine(i, cfg, x)]
            error = None
            text = f"✅ Отменено решений: {len(u['items']) - len(failed)}."
            if failed:
                text += " Уже изменились и оставлены как есть: " + ", ".join(f"#{n}" for n in failed)
        else:
            error = await (undo_tax if u["kind"] == "tax" else undo_fine)(i, cfg, u)
            text = "✅ Решение отменено, заявка снова ждёт рассмотрения."
        bot.store.save()
        await follow(i, f"❌ {error}" if error else text, ephemeral=True)


# ───────────────────────────── сигналы о поломках ─────────────────────────────
ALERT_REPEAT = 86400          # о той же проблеме напоминать не чаще раза в сутки


def missed_announce(cfg: dict) -> Optional[str]:
    if not (cfg["announce_channel"] and cfg["last_announce"]):
        return None
    previous = ann_at(cfg, next_announce(cfg).date() - timedelta(days=7))
    late = (datetime.now(ZoneInfo(cfg["tz"])) - previous).total_seconds()
    day = previous.date().isoformat()
    if 20 * 60 < late < 86400 and cfg["skip"] != day and cfg["last_announce"][:10] < day:
        return (f"❌ Объявление {previous:%d.%m %H:%M} не вышло. Отправьте вручную (`/ann send_announce`). "
                "Если вы только что меняли расписание, это сообщение можно пропустить.")
    return None


async def guild_alerts(guild: discord.Guild, cfg: dict):
    ch = guild.get_channel(cfg["log_channel"] or 0)
    if not ch:
        return
    problems = [x for x in channel_problems(guild, cfg)[1] if x.startswith("❌")]
    if (missed := missed_announce(cfg)):
        problems.append(missed)
    seen, now = cfg["alerts"]["seen"], time.time()
    fresh = [x for x in problems if now - seen.get(x[:150], 0) > ALERT_REPEAT]
    cfg["alerts"]["seen"] = {x[:150]: seen.get(x[:150], 0) for x in problems}     # исправленное забываем
    if fresh:
        e = discord.Embed(title="🚨 Боту нужна помощь", colour=discord.Colour.red(),
                          description="\n".join(fresh)[:4000], timestamp=discord.utils.utcnow())
        try:
            await ch.send(embed=polish(e, guild.id), allowed_mentions=discord.AllowedMentions.none())
        except discord.HTTPException:
            return log.warning("Сигнал о проблемах не отправлен (guild %s)", guild.id)
        cfg["alerts"]["seen"].update({x[:150]: now for x in fresh})
    bot.store.save()


async def backup_alert():
    """О сбое копий пишет создателю в личные сообщения: копия общая на весь бот."""
    if not (backup_enabled() and backup_state["error"]):
        return
    if time.time() - bot.store.glob.get("backup_alert", 0) < ALERT_REPEAT:
        return
    text = (f"🚨 Копии данных на GitHub не сохраняются: {backup_state['error']}\n"
            "Чаще всего причина — истёкший токен `GITHUB_TOKEN`.")
    for uid in list(bot.creator_ids)[:5]:
        try:
            user = bot.get_user(uid) or await bot.fetch_user(uid)
            await user.send(embed=card(text))
            bot.store.glob["backup_alert"] = int(time.time())
            bot.store.save()
        except discord.HTTPException:
            log.warning("Создателю не удалось написать о сбое копий")


@tasks.loop(minutes=15)
async def alert_watch():
    try:
        await backup_alert()
    except Exception:
        log.exception("Проверка копий не выполнена")
    for gid in list(bot.store.data):
        guild = bot.get_guild(int(gid))
        if guild:
            try:
                await guild_alerts(guild, bot.store.cfg(guild.id))
            except Exception:
                log.exception("Проверка сервера не выполнена (guild %s)", gid)


@alert_watch.before_loop
async def before_alert_watch():
    await bot.wait_until_ready()
    await asyncio.sleep(120)          # дать боту загрузиться после запуска


# ───────────────────────────── личные уведомления ─────────────────────────────
DM_KINDS = {"tax_remind": "Напоминания о налоге", "decisions": "Решения по налогу и отпускам",
            "fines": "Штрафы", "events": "Освободилось место в сборе"}


def wants(cfg: dict, uid: int, kind: str) -> bool:
    """Хочет ли участник получать такие личные сообщения."""
    off = cfg["notify_off"].get(str(uid))
    if off is None:                      # не настраивал здесь: действует прежнее /fines notify
        return uid not in cfg["fines"]["dm_off"]
    return kind not in off


class NotifyView(discord.ui.View):
    def __init__(self, cfg: dict, user_id: int):
        super().__init__(timeout=300)
        self.user_id = user_id
        sel = discord.ui.Select(placeholder="Что присылать в личные сообщения", min_values=0,
                                max_values=len(DM_KINDS), options=[
            discord.SelectOption(label=name, value=key, default=wants(cfg, user_id, key))
            for key, name in DM_KINDS.items()])

        async def cb(i):
            current = bot.store.cfg(i.guild_id)
            current["notify_off"][str(user_id)] = [k for k in DM_KINDS if k not in sel.values]
            off = current["fines"]["dm_off"]
            if "fines" in sel.values and user_id in off:
                off.remove(user_id)
            elif "fines" not in sel.values and user_id not in off:
                off.append(user_id)
            bot.store.save()
            await say(i, "✅ Сохранено. Ответы на ваши предложения и выигрыши в розыгрышах приходят всегда.",
                      ephemeral=True)
        sel.callback = cb
        self.add_item(sel)

    async def interaction_check(self, i: discord.Interaction) -> bool:
        return i.user.id == self.user_id


class NotifyButton(discord.ui.DynamicItem[discord.ui.Button], template=r"notify:set"):
    def __init__(self):
        super().__init__(discord.ui.Button(label="Уведомления", emoji="🔔", style=discord.ButtonStyle.secondary,
                                           custom_id="notify:set"))

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match, /):
        return cls()

    async def callback(self, i: discord.Interaction):
        await say(i, "🔔 Отметьте, что присылать вам в личные сообщения.",
                  view=NotifyView(bot.store.cfg(i.guild_id), i.user.id), ephemeral=True)
