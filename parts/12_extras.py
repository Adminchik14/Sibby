# ───────────────────────────── отпуска ─────────────────────────────
# Участник подаёт заявку из /me, проверяющий одобряет. На эти дни налог не начисляется, а в составах стоит 🌴.
VACATION_MAX_DAYS = 180


def away(cfg: dict, uid: int, day: str) -> Optional[dict]:
    """Одобренный отпуск участника, покрывающий дату (ГГГГ-ММ-ДД)."""
    return next((v for v in cfg["vacations"]["items"].values()
                 if v["user"] == uid and v["status"] == "ok" and v["from"] <= day <= v["to"]), None)


def today_of(cfg: dict) -> str:
    return datetime.now(ZoneInfo(cfg["tz"])).date().isoformat()


def away_now(cfg: dict) -> set:
    day = today_of(cfg)
    return {v["user"] for v in cfg["vacations"]["items"].values()
            if v["status"] == "ok" and v["from"] <= day <= v["to"]}


def my_vacation(cfg: dict, uid: int) -> Optional[tuple]:
    """(номер, заявка): действующая или ожидающая решения."""
    day = today_of(cfg)
    return next(((n, v) for n, v in cfg["vacations"]["items"].items()
                 if v["user"] == uid and v["status"] in ("pending", "ok") and v["to"] >= day), None)


def vacation_text(v: dict) -> str:
    d = lambda x: f"{datetime.fromisoformat(x):%d.%m.%Y}"
    return f"{d(v['from'])} – {d(v['to'])}"


def vacation_channel(guild: discord.Guild, cfg: dict):
    cid = (cfg["vacations"]["channel"] or cfg["tax"]["channel"] or cfg["fines"]["channel"] or cfg["log_channel"])
    return guild.get_channel(cid or 0)


async def refresh_away_marks(guild: discord.Guild, cfg: dict):
    """Обновляет опубликованные составы, когда кто-то ушёл в отпуск или вернулся."""
    now = sorted(away_now(cfg))
    if now == cfg["vacations"].get("shown", []):
        return
    cfg["vacations"]["shown"] = now
    bot.store.save()
    for key, r in list(cfg["rosters"].items()):
        if r["message_id"]:
            await refresh_roster(guild, cfg, key)


class VacationModal(discord.ui.Modal, title="Отпуск"):
    start = discord.ui.TextInput(label="С какой даты, ДД.ММ.ГГГГ", max_length=10)
    end = discord.ui.TextInput(label="По какую дату включительно", max_length=10)
    reason = discord.ui.TextInput(label="Причина", style=discord.TextStyle.paragraph, max_length=300)

    def __init__(self, cfg: dict):
        super().__init__()
        self.start.default = f"{datetime.now(ZoneInfo(cfg['tz'])):%d.%m.%Y}"

    async def on_submit(self, i: discord.Interaction):
        cfg = bot.store.cfg(i.guild_id)
        try:
            first = datetime.strptime(self.start.value.strip(), "%d.%m.%Y").date()
            last = datetime.strptime(self.end.value.strip(), "%d.%m.%Y").date()
        except ValueError:
            return await say(i, "❌ Даты пишутся так: 05.01.2027.", ephemeral=True)
        today = datetime.now(ZoneInfo(cfg["tz"])).date()
        if last < first or last < today or first < today - timedelta(days=7):
            return await say(i, "❌ Проверьте даты: конец не раньше начала и сегодняшнего дня, начало — не раньше "
                                "чем неделю назад.", ephemeral=True)
        if (last - first).days > VACATION_MAX_DAYS:
            return await say(i, f"❌ Не больше {VACATION_MAX_DAYS} дней.", ephemeral=True)
        if my_vacation(cfg, i.user.id):
            return await say(i, "ℹ️ У вас уже есть заявка или отпуск. Сначала завершите его в `/me`.", ephemeral=True)
        ch = vacation_channel(i.guild, cfg)
        if ch is None:
            return await say(i, "ℹ️ Не задан канал для заявок. Сообщите администратору.", ephemeral=True)
        data = cfg["vacations"]             # заявку записываем до первого ожидания: двойная отправка не пройдёт
        n = data["next_id"]
        data["next_id"] += 1
        v = {"user": i.user.id, "from": first.isoformat(), "to": last.isoformat(),
             "reason": self.reason.value.strip(), "status": "pending"}
        data["items"][str(n)] = v
        await i.response.defer(ephemeral=True)
        e = discord.Embed(title=f"🌴 Заявка на отпуск №{n}", colour=discord.Colour.gold(),
                          description=f"<@{i.user.id}>\n📅 **{vacation_text(v)}**\n💬 {v['reason']}")
        view = discord.ui.View(timeout=None)
        view.add_item(VacationDecision("ok", n))
        view.add_item(VacationDecision("no", n))
        try:
            await ch.send(embed=e, view=view, allowed_mentions=discord.AllowedMentions.none())
        except discord.HTTPException:
            del data["items"][str(n)]
            return await follow(i, "❌ Не удалось отправить заявку: у бота нет прав в канале.", ephemeral=True)
        for key in list(data["items"])[:-300]:
            del data["items"][key]
        bot.store.save()
        await follow(i, "✅ Заявка отправлена. Ответ придёт в личные сообщения.", ephemeral=True)


class VacationDecision(discord.ui.DynamicItem[discord.ui.Button], template=r"vac:(?P<act>ok|no):(?P<n>\d+)"):
    def __init__(self, act: str, n: int):
        super().__init__(discord.ui.Button(
            label="Одобрить" if act == "ok" else "Отклонить", emoji="✅" if act == "ok" else "✖️",
            style=discord.ButtonStyle.success if act == "ok" else discord.ButtonStyle.danger,
            custom_id=f"vac:{act}:{n}"))
        self.act, self.n = act, n

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match, /):
        return cls(match["act"], int(match["n"]))

    async def callback(self, i: discord.Interaction):
        cfg = bot.store.cfg(i.guild_id)
        v = cfg["vacations"]["items"].get(str(self.n))
        if not tax_ok(i.user, cfg, "manage"):
            return await say(i, tax_deny(cfg, "manage"), ephemeral=True)
        if not v or v["status"] != "pending":
            return await say(i, "ℹ️ Эта заявка уже закрыта.", ephemeral=True)
        if v["user"] == i.user.id and not privileged(i.user, cfg):
            return await say(i, "🚫 Свой отпуск одобрять нельзя.", ephemeral=True)
        ok = self.act == "ok"
        v.update(status="ok" if ok else "no", by=i.user.id)
        bot.store.save()
        await i.response.defer()
        embed = i.message.embeds[0]
        embed.colour = discord.Colour.green() if ok else discord.Colour.red()
        embed.add_field(name="Решение", value=f"{'✅ Одобрено' if ok else '✖️ Отклонено'}: <@{i.user.id}>")
        await i.message.edit(embed=embed, view=None)
        await audit(i.guild, cfg, i.user.id, "vacation",
                    f"Отпуск <@{v['user']}> ({vacation_text(v)}) {'одобрен' if ok else 'отклонён'}")
        if ok:
            await tax_refresh_collect(i.guild, cfg, v["user"])
            await refresh_away_marks(i.guild, cfg)
        member = await resolve_member(i.guild, v["user"])
        if member and wants(cfg, v["user"], "decisions"):
            try:
                await member.send(embed=card(f"{'✅ Отпуск одобрен' if ok else '✖️ Отпуск отклонён'}: "
                                             f"{vacation_text(v)} (сервер «{i.guild.name}»)", i.guild_id))
            except discord.HTTPException:
                pass


class VacationButton(discord.ui.DynamicItem[discord.ui.Button], template=r"vacme:(?P<act>new|end)"):
    def __init__(self, act: str = "new"):
        super().__init__(discord.ui.Button(
            label="Отпуск" if act == "new" else "Завершить отпуск", emoji="🌴",
            style=discord.ButtonStyle.secondary, custom_id=f"vacme:{act}"))
        self.act = act

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match, /):
        return cls(match["act"])

    async def callback(self, i: discord.Interaction):
        cfg = bot.store.cfg(i.guild_id)
        if self.act == "new":
            return await i.response.send_modal(VacationModal(cfg))
        found = my_vacation(cfg, i.user.id)
        if not found:
            return await say(i, "ℹ️ Действующего отпуска нет.", ephemeral=True)
        n, v = found
        yesterday = (datetime.now(ZoneInfo(cfg["tz"])).date() - timedelta(days=1)).isoformat()
        if v["status"] == "ok" and v["from"] <= yesterday:
            v["to"] = yesterday              # прошедшие дни остаются отпуском
        else:
            v["status"] = "cancelled"
        bot.store.save()
        await say(i, "✅ Отпуск завершён. С возвращением!", ephemeral=True)
        await audit(i.guild, cfg, i.user.id, "vacation", f"<@{i.user.id}> завершил отпуск №{n}")
        await refresh_away_marks(i.guild, cfg)


# ───────────────────────────── повторные скриншоты ─────────────────────────────
PROOFS_MAX = 3000


async def proof_check(cfg: dict, attachment) -> tuple:
    """(отпечаток файла, прошлая заявка с тем же файлом или None). Ловит только точную копию файла."""
    digest = hashlib.sha256(await attachment.read()).hexdigest()
    return digest, cfg["proofs"].get(digest)


def proof_save(cfg: dict, digest: str, uid: int, link: str):
    cfg["proofs"].setdefault(digest, {"user": uid, "link": link, "ts": int(time.time())})
    for key in list(cfg["proofs"])[:-PROOFS_MAX]:
        del cfg["proofs"][key]


def proof_warning(prev: dict) -> str:
    return f"<@{prev['user']}> уже присылал этот файл <t:{prev['ts']}:d>: [прошлая заявка]({prev['link']})"


# ───────────────────────────── итоги недели семьи ─────────────────────────────
def anniversaries(cfg: dict, start, days: int = 7) -> list:
    """Годовщины свадеб в ближайшие дни: [(дата, первый, второй, лет)]."""
    out = []
    for a, rec in fam(cfg)["spouse"].items():
        if int(a) > rec["with"]:
            continue                          # пара записана с обеих сторон
        since = datetime.fromtimestamp(rec["since"], ZoneInfo(cfg["tz"])).date()
        for k in range(days):
            day = start + timedelta(days=k)
            if (day.month, day.day) == (since.month, since.day) and day.year > since.year:
                out.append((day, int(a), rec["with"], day.year - since.year))
    return sorted(out)


def digest_embed(guild: discord.Guild, cfg: dict) -> discord.Embed:
    today = datetime.now(ZoneInfo(cfg["tz"])).date()
    week_ago = time.time() - 7 * 86400
    e = discord.Embed(title="🌟 Итоги недели семьи", colour=style_colour(guild.id, "family", discord.Colour.gold()),
                      description=f"Неделя по {today:%d.%m.%Y}")
    if guild.icon:
        e.set_thumbnail(url=guild.icon.url)

    def add(name: str, rows: list):
        if rows:
            e.add_field(name=name, value="\n".join(rows[:8])[:1024], inline=False)
    rep = cfg["tax"]["report"] if cfg["tax"]["enabled"] else None
    if rep:
        add("💰 Налог", [f"Оплатили **{len(rep['paid'])}** из {rep['total']}",
                        f"Принято оплат: **{money(cfg, rep['income'])}**"])
        streaks = sorted(((r.get("streak", 0), int(u)) for u, r in cfg["tax"]["members"].items()
                          if r.get("streak", 0) > 1), reverse=True)[:5]
        add("🔥 Платят без пропусков", [f"**{n}.** <@{u}> — {s} нед." for n, (s, u) in enumerate(streaks, 1)])
    fresh = [f"<@{x['user']}> → {r['name']}" for r in cfg["rosters"].values() if r["message_id"]
             for s in r["sections"] for x in s["entries"] if x.get("added", 0) >= week_ago]
    add("👋 Новые в составах", fresh)
    add("💍 Свадьбы недели", [f"<@{a}> и <@{rec['with']}>" for a, rec in fam(cfg)["spouse"].items()
                              if int(a) < rec["with"] and rec["since"] >= week_ago])
    add("🎉 Годовщины на этой неделе", [f"{d:%d.%m} · <@{a}> и <@{b}> — {y} г." for d, a, b, y in
                                         anniversaries(cfg, today)])
    active = sorted(((event_count(st, 7), int(u)) for u, st in cfg["events"]["stats"].items()), reverse=True)
    add("🏆 Самые активные на сборах", [f"<@{u}> — {k}" for k, u in active[:5] if k])
    add("🌴 В отпуске", [" ".join(f"<@{u}>" for u in sorted(away_now(cfg))[:30])] if away_now(cfg) else [])
    if not e.fields:
        e.description += "\nНеделя прошла спокойно."
    return e


async def send_digest(guild: discord.Guild, cfg: dict, mark: str):
    data = cfg["digest"]
    ch = guild.get_channel(data["channel"] or 0)
    if ch is None or data["last"] == mark:
        return
    data["last"] = mark
    bot.store.save()
    try:
        await ch.send(embed=digest_embed(guild, cfg), allowed_mentions=discord.AllowedMentions.none())
    except discord.HTTPException:
        log.warning("Итоги недели не отправлены (guild %s)", guild.id)


# ───────────────────────────── понятные ошибки ─────────────────────────────
error_seen: dict = {}       # (сервер, тип ошибки) -> когда в последний раз писали в журнал-канал


async def report_error(i: discord.Interaction, error: BaseException, where: str):
    """Отвечает участнику по-человечески, а подробности пишет в лог и в канал журнала."""
    if isinstance(error, app_commands.CheckFailure) and i.response.is_done():
        return                          # отказ в доступе уже объяснён
    original = getattr(error, "original", error)
    code = f"{int(time.time()) % 0xFFFFF:05X}"
    log.error("Ошибка %s (%s)", code, where, exc_info=original)
    if isinstance(original, discord.Forbidden):
        text = "❌ Боту не хватает прав для этого действия. Администратору стоит проверить права бота в канале и роли."
    else:
        text = f"❌ Что-то пошло не так. Попробуйте ещё раз. Если повторится, сообщите администратору код **{code}**."
    try:
        await (follow if i.response.is_done() else say)(i, text, ephemeral=True)
    except discord.HTTPException:
        pass
    if not i.guild:
        return
    key = (i.guild.id, type(original).__name__, where)
    if time.time() - error_seen.get(key, 0) < 600:
        return
    error_seen[key] = time.time()
    cfg = bot.store.cfg(i.guild.id)
    ch = i.guild.get_channel(cfg["log_channel"] or 0)
    if ch:
        e = discord.Embed(title=f"🐞 Ошибка {code}", colour=discord.Colour.red(),
                          description=f"**Где:** {where}\n**Кто:** <@{i.user.id}>\n"
                                      f"**Что:** `{type(original).__name__}: {str(original)[:300]}`",
                          timestamp=discord.utils.utcnow())
        try:
            await ch.send(embed=e, allowed_mentions=discord.AllowedMentions.none())
        except discord.HTTPException:
            pass


@bot.tree.error
async def on_command_error(i: discord.Interaction, error: app_commands.AppCommandError):
    await report_error(i, error, f"/{i.command.qualified_name}" if i.command else "команда")


async def view_error(view, i: discord.Interaction, error: Exception, item):
    await report_error(i, error, "кнопка или меню")


async def modal_error(modal, i: discord.Interaction, error: Exception):
    await report_error(i, error, f"окно «{modal.title}»")


def guard_callback(callback):
    async def wrapper(self, i: discord.Interaction):
        try:
            await callback(self, i)
        except Exception as e:
            await report_error(i, e, "кнопка под сообщением")
    return wrapper


def install_error_handlers():
    discord.ui.View.on_error = view_error
    if hasattr(discord.ui, "LayoutView"):
        discord.ui.LayoutView.on_error = view_error
    discord.ui.Modal.on_error = modal_error
    # постоянные кнопки discord.py обрабатывает отдельно, поэтому оборачиваем их сами
    for obj in list(globals().values()):
        if isinstance(obj, type) and issubclass(obj, discord.ui.DynamicItem) and obj is not discord.ui.DynamicItem:
            obj.callback = guard_callback(obj.callback)


# ───────────────────────────── восстановление из копии ─────────────────────────────
versions_cache = {"at": 0, "items": []}


def backup_versions() -> list:
    """[(sha, дата UTC)] последних версий копии."""
    check_private_repo()
    code, data = github_request("GET", f"/commits?path={BACKUP_FILE}&per_page=25")
    if code != 200:
        raise RuntimeError(f"не удалось получить список копий (код {code})")
    return [(c["sha"], c["commit"]["committer"]["date"]) for c in data]


def download_version(sha: str) -> bytes:
    code, data = github_request("GET", f"/contents/{BACKUP_FILE}?ref={sha}", raw=True)
    if code != 200:
        raise RuntimeError(f"не удалось скачать копию (код {code})")
    parsed = json.loads(data.decode("utf-8"))
    if not isinstance(parsed, dict) or not any(k != "__global__" for k in parsed):
        raise RuntimeError("в этой копии нет данных серверов")
    return data


async def version_ac(i: discord.Interaction, current: str) -> list[app_commands.Choice[str]]:
    if not is_creator(i.user) or not backup_enabled():
        return []
    if time.time() - versions_cache["at"] > 60:
        try:
            versions_cache.update(items=await asyncio.to_thread(backup_versions), at=time.time())
        except Exception as e:
            log.warning("Список копий не получен: %s", e)
            return []
    out = []
    for sha, date in versions_cache["items"]:
        when = datetime.fromisoformat(date.replace("Z", "+00:00"))
        name = f"{backup_time(when)} · {sha[:7]}"
        if current.lower() in name.lower():
            out.append(app_commands.Choice(name=name, value=sha))
    return out[:25]


async def do_restore(sha: str) -> None:
    saved = await run_backup(force=True)          # текущее состояние тоже должно остаться в истории
    if saved.startswith("ошибка"):
        raise RuntimeError(f"сначала не удалось сохранить текущие данные ({saved})")
    data = await asyncio.to_thread(download_version, sha)
    if DATA_FILE.exists():
        shutil.copyfile(DATA_FILE, f"{DATA_FILE}.before-restore")
    DATA_FILE.write_bytes(data)
    bot.store = Store(DATA_FILE)
    backup_state["hash"] = None


class RestoreView(discord.ui.View):
    def __init__(self, user_id: int, sha: str):
        super().__init__(timeout=60)
        self.user_id, self.sha, self.used = user_id, sha, False

    async def interaction_check(self, i: discord.Interaction) -> bool:
        return i.user.id == self.user_id and is_creator(i.user)

    @discord.ui.button(label="Да, восстановить", style=discord.ButtonStyle.danger)
    async def yes(self, i: discord.Interaction, button: discord.ui.Button):
        if self.used:
            return await i.response.defer()
        self.used = True
        await redraw(i, content="⏳ Восстанавливаю…", view=None)
        try:
            await do_restore(self.sha)
        except Exception as e:
            return await rewrite(i, content=f"❌ Не восстановлено: {e}")
        await rewrite(i, content="✅ Данные восстановлены из выбранной копии. Прежнее состояние тоже сохранено в истории.")

    @discord.ui.button(label="Отмена", style=discord.ButtonStyle.secondary)
    async def no(self, i: discord.Interaction, button: discord.ui.Button):
        await redraw(i, content="ℹ️ Отменено, данные не менялись.", view=None)


async def cmd_c_restore(i: discord.Interaction, version: str):
    if not backup_enabled():
        return await say(i, "ℹ️ Копии не настроены.", ephemeral=True)
    if not re.fullmatch(r"[0-9a-f]{40}", version):
        return await say(i, "❌ Выберите копию из списка.", ephemeral=True)
    await say(i, "⚠️ Данные **всех серверов** вернутся к выбранной копии: всё, что сделано после неё (оплаты, "
                 "штрафы, настройки), пропадёт из бота. Роли участников на серверах сами не изменятся.",
              view=RestoreView(i.user.id, version), ephemeral=True)


# ───────────────────────────── история налога и живая карточка ─────────────────────────────
TAX_HISTORY_MAX = 2000
HISTORY_KINDS = {"ok": "✅ Оплата", "no": "✖️ Отклонено", "manual": "✏️ Вручную", "undo": "↩️ Отмена решения"}


def tax_log(cfg: dict, uid: int, weeks: int, by: int, kind: str, covers: str = ""):
    h = cfg["tax"]["history"]
    h.append({"ts": int(time.time()), "user": uid, "weeks": weeks, "sum": weeks * cfg["tax"]["amount"],
              "by": by, "kind": kind, "covers": covers})
    del h[:-TAX_HISTORY_MAX]


def tax_history_embed(cfg: dict, uid: int) -> discord.Embed:
    h = cfg["tax"]["history"]
    mine = [x for x in h if x["user"] == uid][-10:][::-1]
    streak = cfg["tax"]["members"].get(str(uid), {}).get("streak", 0)
    lines = [f"<t:{x['ts']}:d> · {HISTORY_KINDS[x['kind']]}: **{x['weeks']:+d} нед.** ({money(cfg, x['sum'])}) · "
             f"<@{x['by']}>" + (f"\n└ {x['covers']}" if x["covers"] else "") for x in mine]
    e = discord.Embed(title="📜 История налога", colour=discord.Colour.gold(),
                      description=f"<@{uid}>\n🔥 Недель подряд без пропусков: **{streak}**\n\n"
                                  + ("\n".join(lines) or "Платежей пока не было."))
    return e


@tx.command(name="history", description="Кто и когда платил налог")
@app_commands.describe(user="Чья история (по умолчанию — ваша; чужая — для проверяющих)")
async def cmd_tax_history(i: discord.Interaction, user: Optional[discord.Member] = None):
    cfg = bot.store.cfg(i.guild_id)
    staff = tax_ok(i.user, cfg, "review") or tax_ok(i.user, cfg, "manage")
    if user and user.id != i.user.id and not staff:
        return await say(i, tax_deny(cfg, "review"), ephemeral=True)
    e = tax_history_embed(cfg, (user or i.user).id)
    if staff:
        month = time.time() - 30 * 86400
        got = sum(x["sum"] for x in cfg["tax"]["history"] if x["kind"] != "no" and x["ts"] >= month)
        e.add_field(name="🏦 Собрано за 30 дней на сервере", value=f"**{money(cfg, got)}**")
    await say(i, embed=e, ephemeral=True, allowed_mentions=discord.AllowedMentions.none())


def live_data(guild: discord.Guild, cfg: dict) -> tuple:
    cycle = tax_cycle(cfg)
    total = paid = waiting = exempt = resting = debts = 0
    for uid in tax_payers(guild, cfg):
        debts += cfg["tax"]["members"].get(str(uid), {}).get("debt", 0)    # долг остаётся и у освобождённых
        if tax_exempt(cfg, uid, cycle):
            exempt += 1
            resting += bool(away(cfg, uid, cycle))
            continue
        total += 1
        if not tax_shortfall(cfg, uid, cycle):
            if tax_pending(cfg, uid):
                waiting += 1
            else:
                paid += 1
    return cycle, total, paid, waiting, int(upcoming(cfg).timestamp()), exempt, resting, debts


def live_sig(cfg: dict, data: tuple) -> str:
    """Всё, от чего зависит вид карточки: если строка не изменилась, сообщение не редактируется."""
    return "|".join(map(str, (*data, cfg["tax"]["amount"], cfg["tax"]["week_start"])))


def live_view(guild: discord.Guild, cfg: dict, data: tuple) -> discord.ui.LayoutView:
    cycle, total, paid, waiting, deadline, exempt, resting, debts = data
    amount = cfg["tax"]["amount"]
    share = paid / total if total else 0
    bar = "▰" * round(share * 14) + "▱" * (14 - round(share * 14))
    e = discord.Embed(title="💰 Налоговая неделя",
                      description=f"**{fmt_week(cfg, datetime.fromisoformat(cycle).date())}**\n\n"
                                  f"{bar} **{round(share * 100)}%**\n"
                                  f"💰 Собрано **{money(cfg, paid * amount)}** из **{money(cfg, total * amount)}**",
                      colour=style_colour(guild.id, "tax", discord.Colour.gold()))
    e.add_field(name="✅ Оплатили", value=f"{paid} из {total}" + (f" · на проверке {waiting}" if waiting else ""))
    e.add_field(name="💵 С человека", value=money(cfg, amount))
    e.add_field(name="⏳ Осталось собрать", value=money(cfg, (total - paid) * amount)
                + (f" (из них на проверке {money(cfg, waiting * amount)})" if waiting else ""))
    if exempt:
        e.add_field(name="🏖 Не платят на этой неделе", value=f"{exempt} чел."
                    + (f" (в отпуске: {resting})" if resting else ""))
    if debts:
        e.add_field(name="🔴 Долги за прошлые недели", value=money(cfg, debts * amount))
    e.add_field(name="⏰ Объявление", value=f"<t:{deadline}:f> (<t:{deadline}:R>)")
    e.set_footer(text="Карточка обновляется сама")
    return boxed(style_section(e, guild.id, "tax", recolour=False), [TaxMenuButton("pay"), TaxMenuButton("me")])


async def live_update(guild: discord.Guild, cfg: dict):
    live = cfg["tax"]["live"]
    if not (live and cfg["tax"]["enabled"]):
        return
    data = live_data(guild, cfg)
    sig = live_sig(cfg, data)
    ch = guild.get_channel(live["channel"])
    if sig == live.get("sig") or ch is None:
        return
    try:
        await ch.get_partial_message(live["message"]).edit(view=live_view(guild, cfg, data),
                                                           allowed_mentions=discord.AllowedMentions.none())
    except discord.NotFound:
        cfg["tax"]["live"] = None            # карточку удалили
    except discord.HTTPException:
        return log.warning("Живая карточка не обновлена (guild %s)", guild.id)
    else:
        live["sig"] = sig
    bot.store.save()


@tx.command(name="live", description="Опубликовать живую карточку налоговой недели в этом канале")
async def cmd_tax_live(i: discord.Interaction):
    cfg = bot.store.cfg(i.guild_id)
    ok, why = ann_decision(i.user, cfg, "tax_settings")
    if not ok:
        return await say(i, why, ephemeral=True)
    if not cfg["tax"]["enabled"]:
        return await say(i, "ℹ️ Сначала включите учёт налога (`/setup`).", ephemeral=True)
    await i.response.defer(ephemeral=True)
    data = live_data(i.guild, cfg)
    try:
        msg = await i.channel.send(view=live_view(i.guild, cfg, data), allowed_mentions=discord.AllowedMentions.none())
    except discord.HTTPException:
        return await follow(i, "❌ Не удалось отправить сюда: проверьте права бота.", ephemeral=True)
    cfg["tax"]["live"] = {"channel": i.channel.id, "message": msg.id, "sig": live_sig(cfg, data)}
    bot.store.save()
    await audit(i.guild, cfg, i.user.id, "tax", "Опубликована живая карточка налоговой недели")
    await follow(i, "✅ Карточка опубликована. Прежняя, если была, больше не обновляется.", ephemeral=True)


