# ───────────────────────────── налог (/tax) ─────────────────────────────
# На каждую дату объявления («налоговую неделю») участник должен быть покрыт: предоплатой, заявкой, поданной вовремя,
# или освобождением. prepaid — оплаченные вперёд недели, debt — неоплаченные, level — 0/1/2 (предупреждение).
TAX_ACTIONS = {"review": "Подтверждать оплату налога", "manage": "Вносить оплату вручную и освобождать от налога"}
WEEKDAY_NAMES = ["Понедельник", "Вторник", "Среда", "Четверг", "Пятница", "Суббота", "Воскресенье"]
TAX_MAX_REQUESTS = 200          # сколько рассмотренных заявок хранить


def tax_ok(member: discord.Member, cfg: dict, action: str, creator: bool = True) -> bool:
    if privileged(member, cfg, creator):
        return True
    explicit = in_access(member, cfg["tax"]["access"][action])
    if frozen(cfg):
        return explicit
    return member.guild_permissions.administrator or explicit


def tax_deny(cfg: dict, action: str) -> str:
    return f"🚫 У вас нет доступа к действию: **{TAX_ACTIONS[action]}**.{freeze_hint(cfg)}"


def tax_rec(cfg: dict, uid: int) -> dict:
    r = cfg["tax"]["members"].setdefault(str(uid), {})
    for k, v in (("prepaid", 0), ("debt", 0), ("level", 0), ("exempt", None), ("ranks", [])):
        r.setdefault(k, copy.copy(v))
    return r


def tax_exempt(cfg: dict, uid: int, cycle: str) -> bool:
    if away(cfg, uid, cycle):
        return True
    until = cfg["tax"]["members"].get(str(uid), {}).get("exempt")
    return bool(until) and (until == "forever" or cycle <= until)


def tax_source_ids(guild: discord.Guild, cfg: dict) -> list:
    """Участники списка или роли, выбранных плательщиками в настройках."""
    t, ids = cfg["tax"], []
    if t["source"] == "roster":
        r = cfg["rosters"].get(t["roster"] or "")
        ids = [e["user"] for s in r["sections"] for e in s["entries"]] if r else []
    else:
        role = guild.get_role(t["role"] or 0)
        ids = [m.id for m in role.members if not m.bot] if role else []
    return ids


def tax_payers(guild: discord.Guild, cfg: dict) -> list:
    """Все, кто участвует в расчёте: плательщики из настроек, должники, а также те, у кого есть предоплата
    или заявка на проверке, даже если их нет в списке."""
    t = cfg["tax"]
    ids = tax_source_ids(guild, cfg)
    ids += [int(u) for u, r in t["members"].items() if r.get("debt") or r.get("level") or r.get("prepaid")]
    ids += [q["user"] for q in t["requests"].values() if q["status"] == "pending"]
    return list(dict.fromkeys(ids))


def tax_pending(cfg: dict, uid: int) -> int:
    return sum(q["weeks"] for q in cfg["tax"]["requests"].values() if q["user"] == uid and q["status"] == "pending")


def tax_shortfall(cfg: dict, uid: int, cycle: str) -> int:
    """Уровень предупреждения, который получит участник, если ничего не изменится (0 — всё в порядке)."""
    if tax_exempt(cfg, uid, cycle):
        return 0
    r = cfg["tax"]["members"].get(str(uid), {})
    need = r.get("debt", 0) + 1
    return max(0, min(2, need - r.get("prepaid", 0) - tax_pending(cfg, uid)))


def tax_lists(guild: discord.Guild, cfg: dict, cycle: str) -> dict:
    out = {"warn1": [], "warn2": []}
    for uid in tax_payers(guild, cfg):
        level = tax_shortfall(cfg, uid, cycle)
        if level:
            out[f"warn{level}"].append(uid)
    return out


def tax_cycle(cfg: dict) -> str:
    """Ближайшая ещё не подведённая налоговая неделя."""
    d = upcoming(cfg).date()
    if cfg["tax"]["last_cycle"] == d.isoformat():
        d += timedelta(days=7)
    return d.isoformat()


def tax_announce_state(guild: discord.Guild, cfg: dict, st: Optional[dict], cycle: str) -> dict:
    """Списки для объявления. Если сбор на эту неделю был заполнен ботом, уважаем правки уполномоченного,
    но убираем тех, кто успел оплатить."""
    raw = cfg["state"]
    nopromo = st["nopromo"] if st else []
    if raw and raw.get("tax") == cycle:
        warn = {"warn1": [], "warn2": []}
        for lv in (1, 2):
            for u in raw[f"warn{lv}"]:
                now = min(lv, tax_shortfall(cfg, u, cycle))      # оплатил — убрать или понизить
                if now:
                    warn[f"warn{now}"].append(u)
    else:
        warn = tax_lists(guild, cfg, cycle)
    return {**warn, "nopromo": nopromo}


async def tax_apply_roles(guild: discord.Guild, cfg: dict, uid: int) -> Optional[str]:
    """Приводит роли участника в соответствие с уровнем. Возвращает текст проблемы или None."""
    t, r = cfg["tax"], tax_rec(cfg, uid)
    member = await resolve_member(guild, uid)
    if member is None:
        return f"<@{uid}>: участника нет на сервере"
    penalty = {1: guild.get_role(t["role1"] or 0), 2: guild.get_role(t["role2"] or 0)}
    have = {x.id for x in member.roles}
    try:
        if r["level"]:
            if t["rank_mode"] == "remove":
                ranks = [x for x in member.roles if x.id in t["rank_roles"]]
                if ranks:
                    # сначала запоминаем: даже при сбое ранг не потеряется
                    r["ranks"] = list(dict.fromkeys(r["ranks"] + [x.id for x in ranks]))
                    bot.store.save()
                    await member.remove_roles(*ranks, reason="Налог не внесён")
            other = penalty[3 - r["level"]]
            if other and other.id in have:
                await member.remove_roles(other, reason="Налог: смена предупреждения")
            role = penalty[r["level"]]
            if role is None:
                return f"<@{uid}>: штрафная роль №{r['level']} не найдена"
            if role.id not in have:
                await member.add_roles(role, reason="Налог не внесён")
        else:
            old = [x for x in penalty.values() if x and x.id in have]
            if old:
                await member.remove_roles(*old, reason="Долг по налогу погашен")
            back = [x for x in (guild.get_role(i) for i in r["ranks"]) if x]
            if back:
                await member.add_roles(*back, reason="Возврат ранга: долг по налогу погашен")
            r["ranks"] = []
            bot.store.save()
    except discord.HTTPException:
        return f"<@{uid}>: не хватает прав на роли (нужно «Управлять ролями», роль бота выше этих ролей)"
    return None


async def tax_report(guild: discord.Guild, cfg: dict, problems: list):
    ch = guild.get_channel(cfg["tax"]["channel"] or 0)
    if problems and ch:
        try:
            await ch.send(embed=card("⚠️ Налог: не удалось изменить роли. Выдайте их вручную.\n"
                                     + "\n".join(problems), guild.id))
        except discord.HTTPException:
            log.warning("Не удалось сообщить о проблеме с ролями (guild %s)", guild.id)


async def tax_commit(guild: discord.Guild, cfg: dict, cycle: str, lists: dict):
    """Подводит неделю по опубликованным спискам. Каждая дата подводится только один раз."""
    t = cfg["tax"]
    if t["last_cycle"] == cycle:
        return
    listed = {u: lv for lv, f in ((1, "warn1"), (2, "warn2")) for u in lists[f]}
    penalized = []
    snap = {"cycle": cycle, "paid": [], "unpaid": [], "pending": [], "exempt": [], "forgiven": []}
    for uid in dict.fromkeys(tax_payers(guild, cfg) + list(listed)):
        if tax_exempt(cfg, uid, cycle):
            snap["exempt"].append(uid)
            continue
        r, pending = tax_rec(cfg, uid), tax_pending(cfg, uid)
        level = listed.get(uid, 0)
        if level:                      # в объявлении: долг соответствует объявленному предупреждению
            r["prepaid"], r["debt"], r["level"] = 0, level + pending, level
            penalized.append(uid)
            snap["unpaid"].append(uid)
        elif r["prepaid"]:
            r["prepaid"] -= 1
            snap["paid"].append(uid)
        else:                          # заявка на проверке покроет неделю; снятый вручную — прощён
            r["debt"] = min(r["debt"] + 1, pending) if pending else r["debt"]
            snap["pending" if pending else "forgiven"].append(uid)
    t["last_cycle"] = cycle
    for uid in snap["paid"] + snap["pending"]:
        r = tax_rec(cfg, uid)
        r["streak"] = r.get("streak", 0) + 1
    for uid in snap["unpaid"]:
        tax_rec(cfg, uid)["streak"] = 0
    counted = len(snap["paid"]) + len(snap["unpaid"]) + len(snap["pending"]) + len(snap["forgiven"])
    records = [(int(u), r) for u, r in t["members"].items()]
    snap.update(total=counted + len(snap["exempt"]), expected=counted * t["amount"],
                covered=len(snap["paid"]) * t["amount"], income=t["income"],
                debtors=[(u, r.get("level", 0), r["debt"] * t["amount"]) for u, r in records if r.get("debt")],
                ahead=[(u, week_of(cfg, datetime.fromisoformat(cycle).date()
                                   + timedelta(days=7 * r["prepaid"]))[1].isoformat())
                       for u, r in records if r.get("prepaid")])
    t["report"], t["income"] = snap, 0
    bot.store.save()
    problems = [p for uid in penalized if (p := await tax_apply_roles(guild, cfg, uid))]
    bot.store.save()
    await audit(guild, cfg, 0, "tax", f"Налог за {cycle} подведён: предупреждений {len(penalized)}")
    await tax_report(guild, cfg, problems)
    await tax_send_report(guild, cfg)
    await live_update(guild, cfg)


async def tax_refresh_collect(guild: discord.Guild, cfg: dict, uid: int):
    """Пересчитывает одного участника в открытом сборе, не трогая остальные правки. Заодно обновляет живую карточку."""
    await live_update(guild, cfg)          # сразу, не дожидаясь проверки по таймеру
    st = cfg["state"]
    if not st or st.get("closed") or not st.get("tax") or uid not in tax_payers(guild, cfg):
        return
    level = tax_shortfall(cfg, uid, st["tax"])
    new = {f: [u for u in st[f] if u != uid] for f in ("warn1", "warn2")}
    if level:
        new[f"warn{level}"].append(uid)
    if all(set(new[f]) == set(st[f]) for f in new):
        return
    st.update(new)
    bot.store.save()
    try:
        ch = guild.get_channel(st["channel_id"])
        if ch:
            await ch.get_partial_message(st["message_id"]).edit(embed=build_embed(st), view=CollectView(st))
    except discord.HTTPException:
        log.warning("Не удалось обновить сообщение сбора (guild %s)", guild.id)


def tax_apply_payment(cfg: dict, uid: int, weeks: int):
    """Зачисляет недели: сначала долг, остаток — вперёд. Отрицательное число — корректировка."""
    r = tax_rec(cfg, uid)
    if weeks >= 0:
        paid = min(weeks, r["debt"])
        r["debt"] -= paid
        r["prepaid"] += weeks - paid
    else:
        taken = min(-weeks, r["prepaid"])
        r["prepaid"] -= taken
        r["debt"] = min(2, r["debt"] - weeks - taken)
    if r["debt"] == 0:
        r["level"] = 0
    elif r["level"]:
        r["level"] = min(r["debt"], 2)


def tax_status(cfg: dict, uid: int) -> str:
    t, r = cfg["tax"], cfg["tax"]["members"].get(str(uid), {})
    cycle = tax_cycle(cfg)
    day = datetime.fromisoformat(cycle).date()
    lines = []
    if r.get("debt"):
        lines.append(f"🔴 Долг: **{money(cfg, r['debt'] * t['amount'])}**"
                     + (f" · предупреждение №{r['level']}" if r.get("level") else ""))
    elif r.get("prepaid"):
        lines.append(f"🟢 Оплачено до **{tax_paid_until(cfg, uid):%d.%m.%Y}** включительно "
                     f"(недель: {r['prepaid']})")
    else:
        lines.append(f"🟡 К оплате за неделю {fmt_week(cfg, day)}: **{money(cfg, t['amount'])}**")
    if (trip := away(cfg, uid, cycle)):
        lines.append(f"🌴 Отпуск: {vacation_text(trip)}")
    elif tax_exempt(cfg, uid, cycle):
        lines.append("🏖 Освобождение: " + ("постоянно" if r["exempt"] == "forever"
                                          else f"до {datetime.fromisoformat(r['exempt']):%d.%m.%Y}"))
    if tax_pending(cfg, uid):
        lines.append(f"🧾 На проверке недель: {tax_pending(cfg, uid)}")
    return "\n".join(lines)


def tax_embed(cfg: dict, member, guild_id: Optional[int] = None) -> discord.Embed:
    t, r = cfg["tax"], cfg["tax"]["members"].get(str(member.id), {})
    cycle = tax_cycle(cfg)
    day = datetime.fromisoformat(cycle).date()
    debt, ahead, pending = r.get("debt", 0), r.get("prepaid", 0), tax_pending(cfg, member.id)
    if tax_exempt(cfg, member.id, cycle):
        state, colour = "🏖 Освобождён от налога", discord.Colour.blurple()
    elif debt:
        state, colour = "🔴 Есть долг", discord.Colour.from_rgb(237, 66, 69)
    elif ahead:
        state, colour = "🟢 Оплачено", discord.Colour.from_rgb(67, 181, 129)
    else:
        state, colour = "🟡 Ждёт оплаты", discord.Colour.from_rgb(250, 166, 26)
    e = discord.Embed(title=f"💰 Налог · {member.display_name}", colour=colour,
                      description=f"<@{member.id}>\n**{state}**")
    e.set_thumbnail(url=member.display_avatar.url)
    e.add_field(name="📅 Ближайшая неделя", value=fmt_week(cfg, day))
    if debt:
        e.add_field(name="💸 Долг", value=f"**{money(cfg, debt * t['amount'])}**")
        if r.get("level"):
            e.add_field(name="⚠️ Предупреждение", value=f"№{r['level']}")
    elif ahead:
        e.add_field(name="✅ Оплачено до", value=f"**{tax_paid_until(cfg, member.id):%d.%m.%Y}**")
        e.add_field(name="📦 Оплачено недель", value=str(ahead))
    else:
        e.add_field(name="💵 К оплате", value=f"**{money(cfg, t['amount'])}**")
    if pending:
        e.add_field(name="🧾 На проверке", value=f"{pending} нед.")
    if (trip := away(cfg, member.id, cycle)):
        e.add_field(name="🌴 Отпуск", value=vacation_text(trip))
    elif tax_exempt(cfg, member.id, cycle):
        e.add_field(name="🏖 Освобождение", value="постоянно" if r["exempt"] == "forever"
                    else f"до {datetime.fromisoformat(r['exempt']):%d.%m.%Y}")
    if r.get("streak", 0) > 1:
        e.add_field(name="🔥 Без пропусков", value=f"{r['streak']} нед. подряд")
    if not ahead:
        e.add_field(name="💳 Оплатить", value=cmd_mention("tax pay", guild_id), inline=False)
    kind = {"🔴": "error", "🟢": "success", "🟡": "warning"}.get(state[0], "info")
    e.colour = style_colour(guild_id, kind, e.colour)
    return polish(style_section(e, guild_id, "tax", recolour=False), guild_id)


def tax_missing(cfg: dict) -> list:
    t = cfg["tax"]
    need = [("channel", t["channel"]), ("roster" if t["source"] == "roster" else "role",
            t["roster"] if t["source"] == "roster" else t["role"]), ("role1", t["role1"]), ("role2", t["role2"])]
    return [n for n, v in need if not v]


tx = app_commands.Group(name="tax", description="Еженедельный налог: оплата, предоплата, долги", guild_only=True)


class TaxButton(discord.ui.DynamicItem[discord.ui.Button], template=r"tax:(?P<act>ok|no):(?P<rid>\d+)"):
    def __init__(self, act: str, rid: int):
        super().__init__(discord.ui.Button(
            label="Подтвердить" if act == "ok" else "Отклонить", emoji="✅" if act == "ok" else "✖️",
            style=discord.ButtonStyle.success if act == "ok" else discord.ButtonStyle.danger,
            custom_id=f"tax:{act}:{rid}"))
        self.act, self.rid = act, rid

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match, /):
        return cls(match["act"], int(match["rid"]))

    async def callback(self, i: discord.Interaction):
        cfg = bot.store.cfg(i.guild_id)
        q = cfg["tax"]["requests"].get(str(self.rid))
        deny = None
        if not tax_ok(i.user, cfg, "review"):
            deny = tax_deny(cfg, "review")
        elif not q or q["status"] != "pending":
            deny = "ℹ️ Эта заявка уже рассмотрена."
        elif q["user"] == i.user.id and cfg["fines"]["self_review"] and not privileged(i.user, cfg):
            deny = "🚫 Свою оплату подтверждать нельзя."
        if deny:
            return await say(i, deny, ephemeral=True)
        ok, uid = self.act == "ok", q["user"]
        q.update(status="ok" if ok else "no", by=i.user.id)
        r = tax_rec(cfg, uid)
        before = tax_state(r)
        tax_log(cfg, uid, q["weeks"], i.user.id, "ok" if ok else "no",
                tax_coverage(cfg, uid, q["weeks"]) if ok else "")
        if not ok and r["debt"] > tax_pending(cfg, uid):
            r["streak"] = 0
        if ok:
            cfg["tax"]["income"] += q.get("sum", q["weeks"] * cfg["tax"]["amount"])
            tax_apply_payment(cfg, uid, q["weeks"])
        elif r["debt"] > tax_pending(cfg, uid):      # неделя уже прошла, а оплата не подтвердилась
            r["level"] = min(2, r["debt"] - tax_pending(cfg, uid))
        undo = undo_save(cfg, {"kind": "tax", "key": str(self.rid), "by": i.user.id, "status": q["status"],
                               "before": before, "after": tax_state(r), "channel": i.message.channel.id,
                               "message": i.message.id,
                               "income": q.get("sum", q["weeks"] * cfg["tax"]["amount"]) if ok else 0})
        await i.response.defer()
        if q.get("v2"):
            await i.message.edit(view=tax_request_card(cfg, self.rid, q, undo_view(undo)),
                                 allowed_mentions=discord.AllowedMentions.none())
        else:                               # заявки, отправленные до обновления
            embed = i.message.embeds[0]
            embed.colour = discord.Colour.green() if ok else discord.Colour.red()
            embed.add_field(name="Решение", value=f"{'✅ Подтверждено' if ok else '✖️ Отклонено'}: <@{i.user.id}>")
            await i.message.edit(embed=keep_proof(embed, i.message), view=undo_view(undo))
        problem = await tax_apply_roles(i.guild, cfg, uid)
        bot.store.save()
        await tax_refresh_collect(i.guild, cfg, uid)
        await audit(i.guild, cfg, i.user.id, "tax",
                    f"Оплата налога <@{uid}> ({q['weeks']} нед.) {'подтверждена' if ok else 'отклонена'}")
        await tax_report(i.guild, cfg, [problem] if problem else [])
        member = await resolve_member(i.guild, uid)
        if member and cfg["fines"]["notify_dm"] and wants(cfg, uid, "decisions"):
            try:
                note = tax_embed(cfg, member, i.guild_id)
                note.title = "✅ Оплата налога подтверждена" if ok else "✖️ Оплата налога отклонена"
                note.set_footer(text=f"Сервер «{i.guild.name}»")
                await member.send(embed=note)
            except discord.HTTPException:
                pass


@tx.command(name="pay", description="Отчёт-вложение: оплата налога за одну или несколько недель")
@app_commands.describe(weeks="За сколько недель внесены деньги", proof="Скриншот перевода", comment="Комментарий")
async def cmd_tax_pay(i: discord.Interaction, weeks: app_commands.Range[int, 1, 520], proof: discord.Attachment,
                      comment: Optional[app_commands.Range[str, 1, 300]] = None):
    await submit_tax(i, weeks, proof, comment)


def tax_request_embed(cfg: dict, rid, q: dict) -> discord.Embed:
    state = q["status"]
    colour = {"ok": discord.Colour.green(), "no": discord.Colour.red()}.get(state, discord.Colour.gold())
    e = discord.Embed(title=f"💰 Оплата налога №{rid}", colour=colour, description=(
        f"<@{q['user']}>\n**{q['weeks']} нед. · {money(cfg, q['sum'])}**\n📅 Закроет: {q['covers']}"
        + (f"\n💬 {q['comment']}" if q["comment"] else "")))
    if q["warning"]:
        e.add_field(name="⚠️ Повторный скриншот", value=q["warning"], inline=False)
    if state != "pending":
        e.add_field(name="Решение", value=f"{'✅ Подтверждено' if state == 'ok' else '✖️ Отклонено'}: <@{q['by']}>")
    e.set_image(url=f"attachment://{q['file']}")
    return e


def tax_request_card(cfg: dict, rid, q: dict, view: discord.ui.View) -> discord.ui.LayoutView:
    """Карточка заявки с картинкой внутри (Components V2)."""
    return boxed(tax_request_embed(cfg, rid, q), list(view.children), q["ping"])


def tax_request_buttons(rid: int) -> discord.ui.View:
    view = discord.ui.View(timeout=None)
    view.add_item(TaxButton("ok", rid))
    view.add_item(TaxButton("no", rid))
    return view


async def submit_tax(i: discord.Interaction, weeks: int, proof: discord.Attachment, comment: Optional[str]):
    cfg = bot.store.cfg(i.guild_id)
    t = cfg["tax"]
    ch = i.guild.get_channel(t["channel"] or 0)
    if not t["enabled"] or ch is None:
        return await say(i, "ℹ️ Учёт налога не включён или не задан канал заявок.", ephemeral=True)
    if not (proof.content_type or "").startswith("image/"):
        return await say(i, "❌ Приложите скриншот (картинку).", ephemeral=True)
    owed = tax_rec(cfg, i.user.id)["debt"] - tax_pending(cfg, i.user.id)
    if weeks < owed:
        return await say(i, 
            f"❌ Долг нужно погасить целиком: минимум {owed} нед. ({money(cfg, owed * t['amount'])}).", ephemeral=True)
    await i.response.defer(ephemeral=True)
    covers = tax_coverage(cfg, i.user.id, weeks, tax_pending(cfg, i.user.id))
    rid = t["next_id"]
    t["next_id"] += 1
    try:
        digest, seen = await proof_check(cfg, proof)
        ext = proof.filename.rsplit(".", 1)[-1].lower()
        name = f"tax-{rid}.{ext if ext in ('png', 'jpg', 'jpeg', 'gif', 'webp') else 'png'}"
        file = discord.File(io.BytesIO(await proof.read()), filename=name)
        acc = t["access"]["review"]
        ping = " ".join([f"<@&{r}>" for r in acc["roles"]] + [f"<@{u}>" for u in acc["users"]])
        q = {"user": i.user.id, "weeks": weeks, "status": "pending", "ts": int(time.time()),
             "sum": weeks * t["amount"], "v2": True, "covers": covers, "comment": comment, "file": name,
             "warning": proof_warning(seen) if seen else None, "ping": ping or None}
        msg = await ch.send(view=tax_request_card(cfg, rid, q, tax_request_buttons(rid)), file=file,
                            allowed_mentions=discord.AllowedMentions(
                                roles=True, users=[discord.Object(u) for u in acc["users"]]))
    except discord.HTTPException as ex:
        return await follow(i, f"❌ Не удалось отправить заявку: {ex}", ephemeral=True)
    proof_save(cfg, digest, i.user.id, msg.jump_url)
    t["requests"][str(rid)] = q
    done = [k for k, q in t["requests"].items() if q["status"] != "pending"]
    for k in done[:-TAX_MAX_REQUESTS]:
        del t["requests"][k]
    bot.store.save()
    await tax_refresh_collect(i.guild, cfg, i.user.id)
    await follow(i, f"✅ Заявка №{rid} отправлена на проверку: {weeks} нед.\n📅 {covers}", ephemeral=True)


@tx.command(name="me", description="Мой налог: до какой даты оплачено и есть ли долг")
async def cmd_tax_me(i: discord.Interaction):
    cfg = bot.store.cfg(i.guild_id)
    if not cfg["tax"]["enabled"]:
        return await say(i, "ℹ️ Учёт налога не включён.", ephemeral=True)
    await say(i, view=tax_card(cfg, i.user, i.guild_id), ephemeral=True,
              allowed_mentions=discord.AllowedMentions.none())


@tx.command(name="list", description="Кто оплатил, кто должен и кто оплатил наперёд")
async def cmd_tax_list(i: discord.Interaction):
    cfg = bot.store.cfg(i.guild_id)
    if not (tax_ok(i.user, cfg, "review") or tax_ok(i.user, cfg, "manage")):
        return await say(i, tax_deny(cfg, "review"), ephemeral=True)
    cycle = tax_cycle(cfg)
    groups = {"🔴 Не оплатили": [], "🧾 На проверке": [], "🟢 Оплачено": [], "🏖 Освобождены": []}
    listed, outside = set(tax_source_ids(i.guild, cfg)), 0
    for uid in tax_payers(i.guild, cfg):
        r = cfg["tax"]["members"].get(str(uid), {})
        mark = "" if uid in listed else " ⚠️"
        outside += uid not in listed
        if tax_exempt(cfg, uid, cycle):
            groups["🏖 Освобождены"].append(f"<@{uid}>{mark}")
        elif tax_shortfall(cfg, uid, cycle):
            groups["🔴 Не оплатили"].append(f"<@{uid}> (№{tax_shortfall(cfg, uid, cycle)}){mark}")
        elif tax_pending(cfg, uid):
            groups["🧾 На проверке"].append(f"<@{uid}>{mark}")
        else:
            groups["🟢 Оплачено"].append(f"<@{uid}> (+{r.get('prepaid', 0)}){mark}")
    e = discord.Embed(title=f"💰 Налог за неделю {fmt_week(cfg, datetime.fromisoformat(cycle).date())}", colour=discord.Colour.gold())
    for name, rows in groups.items():
        text, n = "", 0
        for row in rows:
            if len(text) + len(row) > 950:
                break
            text, n = text + row + "\n", n + 1
        if n < len(rows):
            text += f"…и ещё {len(rows) - n}"
        e.add_field(name=f"{name}: {len(rows)}", value=text or "—", inline=False)
    if outside:
        e.add_field(name="⚠️ Не в списке плательщиков", inline=False, value=(
            "Учтены из-за предоплаты, долга или заявки. Когда предоплата кончится, бот перестанет требовать с них "
            "налог: добавьте их в список или роль плательщиков."))
    await say(i, embed=e, ephemeral=True, allowed_mentions=discord.AllowedMentions.none())


@tx.command(name="add", description="Зачесть недели вручную (или снять ошибочные)")
@app_commands.describe(user="Кому", weeks="Сколько недель; отрицательное число — снять")
async def cmd_tax_add(i: discord.Interaction, user: discord.Member, weeks: app_commands.Range[int, -520, 520]):
    cfg = bot.store.cfg(i.guild_id)
    if not tax_ok(i.user, cfg, "manage"):
        return await say(i, tax_deny(cfg, "manage"), ephemeral=True)
    if user.id == i.user.id and cfg["fines"]["self_review"] and not privileged(i.user, cfg):
        return await say(i, "🚫 Менять свой налог вручную нельзя.", ephemeral=True)
    if weeks == 0 or user.bot:
        return await say(i, "❌ Укажите участника (не бота) и число недель, кроме нуля.", ephemeral=True)
    await i.response.defer(ephemeral=True)
    tax_log(cfg, user.id, weeks, i.user.id, "manual", tax_coverage(cfg, user.id, weeks) if weeks > 0 else "")
    tax_apply_payment(cfg, user.id, weeks)
    cfg["tax"]["income"] += weeks * cfg["tax"]["amount"]
    bot.store.save()
    problem = await tax_apply_roles(i.guild, cfg, user.id)
    bot.store.save()
    await tax_refresh_collect(i.guild, cfg, user.id)
    await audit(i.guild, cfg, i.user.id, "tax", f"Налог <@{user.id}>: вручную {weeks:+d} нед.")
    e = tax_embed(cfg, user, i.guild_id)
    if user.id not in tax_source_ids(i.guild, cfg):
        e.add_field(name="⚠️ Не в списке плательщиков", inline=False, value=(
            "Добавьте участника в список или роль плательщиков (`/tax settings`), иначе после этих недель налог "
            "с него не будут требовать."))
    e.add_field(name="✏️ Изменение", value=f"{'Зачтено' if weeks > 0 else 'Снято'} недель: **{abs(weeks)}**"
                                          + (f"\n⚠️ {problem}" if problem else ""), inline=False)
    await follow(i, embed=e, ephemeral=True)


@tx.command(name="exempt", description="Освободить участника от налога на срок или постоянно")
@app_commands.describe(user="Кого", weeks="На сколько недель (0 — отменить освобождение)", forever="Навсегда")
async def cmd_tax_exempt(i: discord.Interaction, user: discord.Member,
                         weeks: app_commands.Range[int, 0, 520] = 0, forever: bool = False):
    cfg = bot.store.cfg(i.guild_id)
    if not tax_ok(i.user, cfg, "manage"):
        return await say(i, tax_deny(cfg, "manage"), ephemeral=True)
    if user.id == i.user.id and cfg["fines"]["self_review"] and not privileged(i.user, cfg):
        return await say(i, "🚫 Освободить самого себя нельзя.", ephemeral=True)
    r = tax_rec(cfg, user.id)
    last = week_of(cfg, datetime.fromisoformat(tax_cycle(cfg)).date() + timedelta(days=7 * (weeks - 1)))[1]
    r["exempt"] = "forever" if forever else (last.isoformat() if weeks else None)
    bot.store.save()
    text = "постоянно" if forever else (f"до {last:%d.%m.%Y}" if weeks else "отменено")
    await i.response.defer(ephemeral=True)
    await tax_refresh_collect(i.guild, cfg, user.id)
    await audit(i.guild, cfg, i.user.id, "tax", f"Освобождение от налога <@{user.id}>: {text}")
    await follow(i, f"✅ {user.mention}: освобождение {text}.", ephemeral=True)


@tx.command(name="settings", description="Настройки налога: панель")
async def cmd_tax_settings(i: discord.Interaction):
    await open_setup(i, "tax")


# ── недели


def week_of(cfg: dict, day) -> tuple:
    """(первый, последний день) налоговой недели, в которую попадает дата."""
    start = day - timedelta(days=(day.weekday() - cfg["tax"]["week_start"]) % 7)
    return start, start + timedelta(days=6)


def fmt_week(cfg: dict, day) -> str:
    a, b = week_of(cfg, day)
    return f"{a:%d.%m}–{b:%d.%m.%Y}"


def tax_coverage(cfg: dict, uid: int, weeks: int, pending: int = 0) -> str:
    """Какие недели закроет оплата: сначала долг, затем ближайшая неоплаченная и следующие."""
    r = cfg["tax"]["members"].get(str(uid), {})
    cycle = datetime.fromisoformat(tax_cycle(cfg)).date()
    first = cycle + timedelta(days=7 * (r.get("prepaid", 0) + pending - r.get("debt", 0)))
    return f"{week_of(cfg, first)[0]:%d.%m.%Y} – {week_of(cfg, first + timedelta(days=7 * (weeks - 1)))[1]:%d.%m.%Y}"


def tax_paid_until(cfg: dict, uid: int):
    ahead = cfg["tax"]["members"].get(str(uid), {}).get("prepaid", 0)
    if not ahead:
        return None
    cycle = datetime.fromisoformat(tax_cycle(cfg)).date()
    return week_of(cfg, cycle + timedelta(days=7 * (ahead - 1)))[1]


# ── кнопки внутри карточки (Components V2)
def boxed(embed: discord.Embed, buttons: list, top: Optional[str] = None) -> discord.ui.LayoutView:
    """Превращает embed в карточку с кнопками внутри."""
    ui = discord.ui
    head = "\n".join(x for x in (f"## {embed.title}" if embed.title else "", embed.description or "") if x) or "\u200b"
    box = ui.Container(accent_colour=embed.colour)
    if embed.thumbnail.url:
        box.add_item(ui.Section(ui.TextDisplay(head), accessory=ui.Thumbnail(embed.thumbnail.url)))
    else:
        box.add_item(ui.TextDisplay(head))
    if embed.fields:
        box.add_item(ui.Separator())
        for f in embed.fields:
            box.add_item(ui.TextDisplay(f"**{f.name}**\n{f.value}".replace("\n\u200b", "")))
    if embed.image.url:
        box.add_item(ui.MediaGallery(discord.MediaGalleryItem(embed.image.url)))
    if buttons:
        box.add_item(ui.Separator())
        box.add_item(ui.ActionRow(*buttons))
    if embed.footer.text:
        box.add_item(ui.TextDisplay(f"-# {embed.footer.text}"))
    view = ui.LayoutView(timeout=None)
    if top:
        view.add_item(ui.TextDisplay(top))
    view.add_item(box)
    return view


TAX_MENU = {"pay": ("Оплатить налог", "💰", discord.ButtonStyle.success),
            "me": ("Мой налог", "📅", discord.ButtonStyle.primary),
            "fines": ("Мои штрафы", "💳", discord.ButtonStyle.secondary)}


class TaxMenuButton(discord.ui.DynamicItem[discord.ui.Button], template=r"taxmenu:(?P<act>pay|me|fines)"):
    def __init__(self, act: str):
        label, emoji, style = TAX_MENU[act]
        super().__init__(discord.ui.Button(label=label, emoji=emoji, style=style, custom_id=f"taxmenu:{act}"))
        self.act = act

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match, /):
        return cls(match["act"])

    async def callback(self, i: discord.Interaction):
        cfg = bot.store.cfg(i.guild_id)
        if self.act == "fines":
            embed, view = build_profile(i.guild, cfg, i.user.id, i.user, 0)
            return await say(i, embed=embed, view=view, ephemeral=True)
        if not cfg["tax"]["enabled"]:
            return await say(i, "ℹ️ Учёт налога не включён.", ephemeral=True)
        if self.act == "me":
            return await say(i, view=tax_card(cfg, i.user, i.guild_id), ephemeral=True,
                             allowed_mentions=discord.AllowedMentions.none())
        if not HAS_FILE_UPLOAD:
            return await say(i, f"ℹ️ Воспользуйтесь командой {cmd_mention('tax pay', i.guild_id)}.", ephemeral=True)
        await i.response.send_modal(TaxPayModal())


def tax_card(cfg: dict, member, guild_id: Optional[int] = None) -> discord.ui.LayoutView:
    return boxed(tax_embed(cfg, member, guild_id), [TaxMenuButton("pay")])


class TaxPayModal(discord.ui.Modal):
    def __init__(self, guild_id: Optional[int] = None):
        super().__init__(title="Оплата налога")
        self.guild_id = guild_id           # задан, когда окно открыто из личных сообщений
        self.weeks = discord.ui.Label(text="За сколько недель", component=discord.ui.TextInput(
            placeholder="Например: 1", max_length=3))
        self.proof = _file_label("Скриншот перевода", True)
        self.comment = _text_label("Комментарий", False, 300, "Необязательно")
        for x in (self.weeks, self.proof, self.comment):
            self.add_item(x)

    async def on_submit(self, i: discord.Interaction):
        raw = self.weeks.component.value.strip()
        if not (raw.isascii() and raw.isdigit() and 1 <= int(raw) <= 520):
            return await say(i, "❌ Число недель — целое от 1 до 520.", ephemeral=True)
        files = self.proof.component.values
        if not files:
            return await say(i, "❌ Приложите скриншот.", ephemeral=True)
        if self.guild_id:
            guild = bot.get_guild(self.guild_id)
            member = guild and await resolve_member(guild, i.user.id)
            if not member:
                return await say(i, "❌ Вас нет на этом сервере.", ephemeral=True)
            i = SimpleNamespace(guild=guild, guild_id=guild.id, user=member, response=i.response, followup=i.followup)
        await submit_tax(i, int(raw), files[0], self.comment.component.value or None)


def announcement_message(cfg: dict, st: Optional[dict], guild: discord.Guild) -> dict:
    """Аргументы отправки объявления: карточка с кнопками, а для очень длинных списков — обычный embed."""
    content, embed = build_announcement(cfg, st, guild)
    buttons = [TaxMenuButton("pay"), TaxMenuButton("me")] if cfg["tax"]["enabled"] else []
    if cfg["fines"]["announce_hint"]:
        buttons.append(TaxMenuButton("fines"))
    if len(embed) + len(content or "") <= 3800:
        return {"view": boxed(embed, buttons, content)}
    view = discord.ui.View(timeout=None)
    for b in buttons:
        view.add_item(b)
    return {"content": content, "embed": embed, "view": view}


# ── сводка налогового дня
def tax_report_embeds(cfg: dict, rep: dict) -> list:
    day = datetime.fromisoformat(rep["cycle"]).date()
    cash = lambda n: money(cfg, n)
    head = discord.Embed(title="📊 Сводка налогового дня", colour=discord.Colour.gold(),
                         description=f"**Неделя {fmt_week(cfg, day)}**")
    for name, value in (("👥 Плательщиков", rep["total"]), ("✅ Оплатили", len(rep["paid"])),
                        ("❌ Не оплатили", len(rep["unpaid"])), ("🧾 На проверке", len(rep["pending"])),
                        ("🏖 Освобождены", len(rep["exempt"])), ("🤝 Прощены", len(rep["forgiven"])),
                        ("💵 Должно было поступить", cash(rep["expected"])),
                        ("✅ Закрыто за неделю", cash(rep["covered"])),
                        ("📥 Принято оплат с прошлой сводки", cash(rep["income"])),
                        ("🔴 Общий долг", cash(sum(x[2] for x in rep["debtors"])))):
        head.add_field(name=name, value=str(value))
    sections = [
        ("🔴 Должники", [f"<@{u}> — {cash(owed)}" + (f" (№{lv})" if lv else " (на проверке)")
                        for u, lv, owed in rep["debtors"]]),
        ("✅ Оплатили эту неделю", [f"<@{u}>" for u in rep["paid"]]),
        ("📦 Оплатили наперёд", [f"<@{u}> — до {datetime.fromisoformat(d):%d.%m.%Y}" for u, d in rep["ahead"]]),
        ("🧾 Ждут проверки", [f"<@{u}>" for u in rep["pending"]]),
        ("🏖 Освобождены", [f"<@{u}>" for u in rep["exempt"]]),
        ("🤝 Прощены", [f"<@{u}>" for u in rep["forgiven"]]),
    ]
    embeds = [head]
    for title, rows in sections:
        chunks, text = [], ""
        for row in rows:
            if len(text) + len(row) > 1000:
                chunks.append(text)
                text = ""
            text += row + "\n"
        if text:
            chunks.append(text)
        for n, chunk in enumerate(chunks):
            name = f"{title}: {len(rows)}" if n == 0 else f"{title} (продолжение)"
            if len(embeds[-1].fields) >= 25 or len(embeds[-1]) + len(chunk) > 5500:
                embeds.append(discord.Embed(colour=discord.Colour.gold()))
            embeds[-1].add_field(name=name, value=chunk, inline=False)
    return embeds


async def tax_send_report(guild: discord.Guild, cfg: dict):
    t = cfg["tax"]
    ch = guild.get_channel(t["report_channel"] or t["channel"] or 0)
    if not ch or not t["report"]:
        return
    try:
        for e in tax_report_embeds(cfg, t["report"]):
            await ch.send(embed=style_section(e, guild.id, "tax"), allowed_mentions=discord.AllowedMentions.none())
    except discord.HTTPException:
        log.warning("Не удалось отправить сводку по налогу (guild %s)", guild.id)


@tx.command(name="report", description="Сводка последнего налогового дня")
async def cmd_tax_report(i: discord.Interaction):
    cfg = bot.store.cfg(i.guild_id)
    if not (tax_ok(i.user, cfg, "review") or tax_ok(i.user, cfg, "manage")):
        return await say(i, tax_deny(cfg, "review"), ephemeral=True)
    if not cfg["tax"]["report"]:
        return await say(i, "ℹ️ Сводки ещё нет: она появится после первого объявления.", ephemeral=True)
    await i.response.defer(ephemeral=True)
    for e in tax_report_embeds(cfg, cfg["tax"]["report"]):
        await follow(i, embed=style_section(e, i.guild_id, "tax"), ephemeral=True,
                     allowed_mentions=discord.AllowedMentions.none())


