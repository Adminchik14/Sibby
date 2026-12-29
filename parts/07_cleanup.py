# ───────────────────────────── очистка хранилища (/cleanup) ─────────────────────────────
# Всё, что бот хранит, лежит в одном файле data.json. Чистится только то, что можно безопасно удалить:
#   • журнал действий и привилегий (записи вмешательства создателя 👑 удаляет только создатель бота или его команда);
#   • завершённые штрафы (оплачены, отклонены, отменены) — открытые штрафы никогда не затрагиваются;
#   • (создатель) данные серверов, на которых бота уже нет;
#   • (создатель) кэши на хостинге: __pycache__, кэш pip, временный файл данных.
# Автоочистка приостанавливается, пока на сервере включена заморозка.
CLEAN_TARGETS = {"journal": "Журнал действий", "fines": "Завершённые штрафы"}
CLOSED_FINES = ("paid", "rejected", "cancelled")
FREQ_CHOICES = [(0, "Отключить"), (7, "Раз в неделю"), (14, "Раз в 2 недели"), (30, "Раз в месяц"),
                (60, "Раз в 2 месяца"), (90, "Раз в 3 месяца"), (180, "Раз в полгода")]


def json_size(obj) -> int:
    return len(json.dumps(obj, ensure_ascii=False).encode("utf-8"))


def fmt_size(n: int) -> str:
    if n < 1024:
        return f"{n} Б"
    if n < 1024 * 1024:
        return f"{n / 1024:.1f} КБ".replace(".", ",")
    return f"{n / 1024 / 1024:.1f} МБ".replace(".", ",")


def parse_date(text: str, tz: str, end: bool = False) -> int:
    """ДД.ММ.ГГГГ в часовом поясе сервера -> время. end=True — конец этого дня."""
    d = datetime.strptime(text.strip(), "%d.%m.%Y")
    d = d.replace(hour=23, minute=59, second=59) if end else d
    return int(d.replace(tzinfo=ZoneInfo(tz)).timestamp())


def make_predicate(cfg: dict, older_than: Optional[int], date_from: Optional[str], date_to: Optional[str],
                   everything: bool):
    """Условие отбора по времени и его описание. Нужно выбрать ровно один способ."""
    modes = (1 if older_than else 0) + (1 if (date_from or date_to) else 0) + (1 if everything else 0)
    if modes != 1:
        raise ValueError("Выберите ровно один способ: `older_than_days`, период (`date_from` и/или `date_to`) "
                         "или `everything`.")
    if everything:
        return (lambda ts: True), "всё за всё время"
    if older_than:
        cutoff = int(time.time()) - older_than * 86400
        return (lambda ts: ts < cutoff), f"старше {older_than} дн."
    try:
        lo = parse_date(date_from, cfg["tz"]) if date_from else 0
        hi = parse_date(date_to, cfg["tz"], end=True) if date_to else 10 ** 12
    except ValueError:
        raise ValueError("Дата должна быть в формате ДД.ММ.ГГГГ, например 31.12.2026.")
    if lo > hi:
        raise ValueError("Начало периода позже его конца.")
    text = "за период " + (f"с {date_from.strip()} " if date_from else "") + (f"по {date_to.strip()}" if date_to else "")
    return (lambda ts: lo <= ts <= hi), text.strip()


def plan_cleanup(cfg: dict, target: str, pred, kind: Optional[str] = None, include_protected: bool = False):
    """Что будет удалено: (список записей, сколько защищённых записей пропущено)."""
    if target == "journal":
        sel, protected = [], 0
        for x in cfg["journal"]:
            if (kind and x["kind"] != kind) or not pred(x["ts"]):
                continue
            if x.get("override") and not include_protected:
                protected += 1
                continue
            sel.append(x)
        return sel, protected
    return [f for f in cfg["fines"]["items"].values() if f["status"] in CLOSED_FINES and pred(f["updated"])], 0


def apply_cleanup(cfg: dict, target: str, items: list) -> int:
    if target == "journal":
        ids = {id(x) for x in items}
        cfg["journal"] = [x for x in cfg["journal"] if id(x) not in ids]
    else:
        for f in items:
            cfg["fines"]["items"].pop(str(f["id"]), None)
    bot.store.save()
    return len(items)


def host_targets(base: Optional[Path] = None) -> list:
    """Что можно безопасно удалить на хостинге: (название, путь). Только эти конкретные пути, ничего больше."""
    base = base or Path(__file__).resolve().parent
    out = [("Кэш Python (__pycache__)", p) for p in [base / "__pycache__", *sorted(base.glob("*/__pycache__"))]
           if p.is_dir()]
    tmp = DATA_FILE.with_suffix(".tmp")
    if tmp.is_file():
        out.append(("Временный файл данных", tmp))
    pip = Path(os.environ.get("PIP_CACHE_DIR") or (Path.home() / ".cache" / "pip"))
    if pip.is_dir() and pip.name == "pip":
        out.append(("Кэш pip", pip))
    return out


def path_size(p: Path) -> int:
    if p.is_file():
        return p.stat().st_size
    return sum(f.stat().st_size for f in p.rglob("*") if f.is_file())


def remove_path(p: Path):
    if p.is_dir():
        shutil.rmtree(p, ignore_errors=True)
    else:
        p.unlink(missing_ok=True)


def orphan_servers() -> list:
    """Серверы, данные которых лежат в файле, но бота на них уже нет (только когда бот полностью запущен)."""
    return [gid for gid in bot.store.data if not bot.get_guild(int(gid))] if bot.is_ready() else []


def cleanup_gate(i: discord.Interaction, cfg: dict) -> Optional[str]:
    ok, text = ann_decision(i.user, cfg, "cleanup")   # как остальные настройки: управляющие, при заморозке — «контролёры»
    return None if ok else text


def only_creator(i: discord.Interaction) -> Optional[str]:
    if is_creator(i.user):
        return None
    return "🚫 Эта очистка доступна только создателю бота" + (" и его команде." if team_mode_on() and bot.team_ids else ".")


CLEAN_TARGET_CHOICES = [app_commands.Choice(name=n, value=k) for k, n in CLEAN_TARGETS.items()]


async def cleanup_status(i: discord.Interaction):
    cfg = bot.store.cfg(i.guild_id)
    if not (is_manager(i.user) or is_freeze_controller(i.user, cfg) or is_creator(i.user)):
        return await say(i, "🚫 Нужны права «Управление сервером» или доступ «контролёра».", ephemeral=True)
    jr = cfg["journal"]
    closed = [f for f in cfg["fines"]["items"].values() if f["status"] in CLOSED_FINES]
    protected = sum(1 for x in jr if x.get("override"))
    parts = {"Журнал": json_size(jr), "Штрафы": json_size(cfg["fines"]), "Списки составов": json_size(cfg["rosters"])}
    parts["Остальное"] = max(0, json_size({k: v for k, v in cfg.items() if k not in ("journal", "fines", "rosters")}))
    e = discord.Embed(title="🧹 Хранилище сервера", colour=discord.Colour.blurple())
    e.add_field(name="Размер данных сервера", value=f"**{fmt_size(sum(parts.values()))}**\n"
                + "\n".join(f"{k}: {fmt_size(v)}" for k, v in parts.items()), inline=False)
    oldest = f"<t:{min(x['ts'] for x in jr)}:d>" if jr else "—"
    e.add_field(name="Журнал", value=f"Записей: {len(jr)} (🔒 защищённых: {protected})\nСамая старая: {oldest}")
    e.add_field(name="Штрафы", value=f"Всего: {len(cfg['fines']['items'])}\nЗавершённых (можно удалить): {len(closed)}")
    for t, name in CLEAN_TARGETS.items():
        a = cfg["cleanup"][t]
        on = a["every_days"] and a.get("next")
        e.add_field(name=f"Автоочистка · {name}",
                    value=(f"каждые **{a['every_days']}** дн., хранить **{a['keep_days']}** дн.\nСледующая: <t:{a['next']}:R>"
                           if on else "выключена")
                    + (f"\nПоследняя: <t:{a['last']}:R>, удалено {a['last_removed']}" if a.get("last") else ""),
                    inline=False)
    if frozen(cfg):
        e.add_field(name="🔒 Заморозка", value="Автоочистка приостановлена, пока заморозка включена.", inline=False)
    if is_creator(i.user):
        fsize = DATA_FILE.stat().st_size if DATA_FILE.exists() else 0
        host = host_targets()
        orphans = orphan_servers()
        e.add_field(name="👑 Хостинг (видно создателю бота)",
                    value=(f"Файл данных: **{fmt_size(fsize)}** · серверов в файле: {len(bot.store.data)}\n"
                           f"Данные серверов, где бота нет: {len(orphans)} ({fmt_size(sum(json_size(bot.store.data[g]) for g in orphans))})\n"
                           + ("\n".join(f"{n}: {fmt_size(path_size(p))}" for n, p in host) or "Кэшей для очистки нет")),
                    inline=False)
    await say(i, embed=e, ephemeral=True)


async def cleanup_now(i: discord.Interaction, target: app_commands.Choice[str],
                     older_than_days: Optional[app_commands.Range[int, 1, 3650]] = None,
                     date_from: Optional[str] = None, date_to: Optional[str] = None, everything: bool = False,
                     kind: Optional[app_commands.Choice[str]] = None):
    cfg = bot.store.cfg(i.guild_id)
    if (err := cleanup_gate(i, cfg)):
        return await say(i, err, ephemeral=True)
    try:
        pred, desc = make_predicate(cfg, older_than_days, date_from, date_to, everything)
    except ValueError as e:
        return await say(i, f"❌ {e}", ephemeral=True)
    tgt, kv = target.value, (kind.value if kind and target.value == "journal" else None)
    include_protected = is_creator(i.user)
    items, protected = plan_cleanup(cfg, tgt, pred, kv, include_protected)
    if not items:
        return await say(i, 
            f"ℹ️ {CLEAN_TARGETS[tgt]} ({desc}): нечего удалять."
            + (f" Защищённых записей вмешательства создателя 👑 пропущено: {protected}." if protected else ""),
            ephemeral=True)
    lines = [f"Удалить записей: **{len(items)}** · **{CLEAN_TARGETS[tgt]}**, {desc}"
             + (f", тип «{KIND_NAMES[kv]}»" if kv else "") + "?"]
    if tgt == "journal":
        prot_in = sum(1 for x in items if x.get("override"))
        lines.append("🔒 Записи вмешательства создателя 👑: " + (f"будут удалены ({prot_in})." if prot_in else
                     f"сохранятся ({protected})." if protected else "не затрагиваются."))
        lines.append("Сама очистка будет записана в журнал.")
    else:
        lines.append("Открытые штрафы (на рассмотрении, выписанные, на проверке, обжалуемые) не затрагиваются. "
                     "Номера удалённых штрафов повторно не используются.")
    lines.append("Это нельзя отменить.")

    async def do() -> str:
        cfg2 = bot.store.cfg(i.guild_id)
        items2, prot2 = plan_cleanup(cfg2, tgt, pred, kv, include_protected)   # состав мог измениться, пока ждали
        n = apply_cleanup(cfg2, tgt, items2)
        await audit(i.guild, cfg2, i.user.id, "cleanup",
                    f"Очистка «{CLEAN_TARGETS[tgt]}» ({desc}): удалено {n}"
                    + (f", сохранено защищённых 👑: {prot2}" if prot2 else ""),
                    is_creator(i.user) and not ann_decision(i.user, cfg2, "cleanup", False)[0])
        return f"✅ Удалено записей: **{n}**. {CLEAN_TARGETS[tgt]}: {desc}."

    def recheck(inter: discord.Interaction) -> Optional[str]:
        ok, text = ann_decision(inter.user, bot.store.cfg(inter.guild_id), "cleanup")   # права могли пропасть за время ожидания
        return None if ok else text
    await say(i, "\n".join(lines), view=ConfirmView(i.user.id, do, recheck=recheck), ephemeral=True)


async def cleanup_auto(i: discord.Interaction, target: app_commands.Choice[str], frequency: app_commands.Choice[int],
                      keep_days: Optional[app_commands.Range[int, 0, 3650]] = None):
    cfg = bot.store.cfg(i.guild_id)
    if (err := cleanup_gate(i, cfg)):
        return await say(i, err, ephemeral=True)
    a = cfg["cleanup"][target.value]
    a["every_days"] = frequency.value
    if frequency.value:
        a["keep_days"] = keep_days if keep_days is not None else frequency.value
        a["next"] = int(time.time()) + frequency.value * 86400
    else:
        a["next"] = None
    bot.store.save()
    text = (f"Автоочистка «{CLEAN_TARGETS[target.value]}»: каждые {frequency.value} дн., хранить {a['keep_days']} дн."
            if frequency.value else f"Автоочистка «{CLEAN_TARGETS[target.value]}» отключена")
    await audit(i.guild, cfg, i.user.id, "cleanup", text,
                is_creator(i.user) and not ann_decision(i.user, cfg, "cleanup", False)[0])
    await say(i, 
        f"✅ {text}." + (f"\nПервая очистка: <t:{a['next']}:f>." if a["next"] else "")
        + ("\nℹ️ Записи вмешательства создателя 👑 автоочисткой не удаляются." if target.value == "journal" else "")
        + "\nПока включена заморозка, автоочистка приостанавливается.", ephemeral=True)


async def cleanup_servers(i: discord.Interaction):
    if (err := only_creator(i)):
        return await say(i, err, ephemeral=True)
    if not bot.is_ready():
        return await say(i, "ℹ️ Бот ещё запускается, повторите чуть позже.", ephemeral=True)
    orphans = orphan_servers()
    if not orphans:
        return await say(i, "ℹ️ Данных отсутствующих серверов нет.", ephemeral=True)
    size = sum(json_size(bot.store.data[g]) for g in orphans)

    async def do() -> str:
        gone = [g for g in orphan_servers() if g in orphans]
        for g in gone:
            bot.store.data.pop(g, None)
        bot.store.save()
        return f"✅ Удалены данные серверов: {len(gone)}. Освобождено около {fmt_size(size)}."
    await say(i, 
        f"Удалить данные **{len(orphans)}** серверов, на которых бота нет (около {fmt_size(size)})? "
        "Настройки, штрафы и журналы этих серверов исчезнут. Если бота потом вернут на сервер, всё придётся "
        "настраивать заново.\n`" + "`, `".join(orphans[:10]) + ("`…" if len(orphans) > 10 else "`"),
        view=ConfirmView(i.user.id, do, recheck=lambda inter: only_creator(inter)), ephemeral=True)


async def cleanup_files(i: discord.Interaction):
    if (err := only_creator(i)):
        return await say(i, err, ephemeral=True)
    targets = host_targets()
    if not targets:
        return await say(i, "ℹ️ Кэшей для очистки не найдено.", ephemeral=True)
    sizes = [(n, p, path_size(p)) for n, p in targets]

    async def do() -> str:
        freed = 0
        for n, p, sz in sizes:
            if p.exists():
                remove_path(p)
                freed += sz
        await audit(i.guild, bot.store.cfg(i.guild_id), i.user.id, "cleanup",
                    f"Очищены кэши на хостинге, освобождено около {fmt_size(freed)}", True)
        return f"✅ Освобождено около **{fmt_size(freed)}**. Файл данных и код не затронуты."
    await say(i, 
        "Будут удалены только эти кэши (бот, настройки и `data.json` не затрагиваются):\n"
        + "\n".join(f"• {n}: {fmt_size(sz)}" for n, p, sz in sizes)
        + f"\nИтого: {fmt_size(sum(sz for _, _, sz in sizes))}. Кэши создаются заново при необходимости.",
        view=ConfirmView(i.user.id, do, recheck=lambda inter: only_creator(inter)), ephemeral=True)


@tasks.loop(minutes=30)
async def cleanup_loop():
    """Автоочистка по расписанию. Не трогает серверы с включённой заморозкой и записи вмешательства создателя."""
    now = int(time.time())
    for gid in list(bot.store.data):
        guild = bot.get_guild(int(gid))
        if not guild:
            continue
        try:
            cfg = bot.store.cfg(int(gid))
            if frozen(cfg):
                continue
            for tgt, name in CLEAN_TARGETS.items():
                a = cfg["cleanup"][tgt]
                if not (a["every_days"] and a.get("next") and now >= a["next"]):
                    continue
                cutoff = now - a["keep_days"] * 86400
                items, prot = plan_cleanup(cfg, tgt, (lambda ts, c=cutoff: ts <= c), None, False)
                n = apply_cleanup(cfg, tgt, items)
                a["last"], a["last_removed"], a["next"] = now, n, now + a["every_days"] * 86400
                bot.store.save()
                await audit(guild, cfg, 0, "cleanup",
                            f"Автоочистка «{name}»: удалено {n}, хранится {a['keep_days']} дн."
                            + (f", сохранено защищённых 👑: {prot}" if prot else ""))
        except Exception:
            log.exception("Ошибка автоочистки (guild %s)", gid)


@cleanup_loop.before_loop
async def _cleanup_wait():
    await bot.wait_until_ready()


