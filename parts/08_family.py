# ───────────────────────────── семейные отношения (/family) ─────────────────────────────
# Шуточные связи между участниками: брак, усыновление, лучшие друзья, семейное древо, шипперство и совместимость.
# Брак, усыновление и дружба требуют согласия второй стороны (кнопки под сообщением). Это игра: на права, заморозку
# и штрафы она не влияет, а управляющие могут выключить категорию или ограничить её одним каналом.
FAMILY_KINDS = {
    "marry": ("💍", "Предложение руки и сердца", discord.Colour.from_rgb(235, 140, 200)),
    "adopt": ("👨‍👧", "Усыновление", discord.Colour.from_rgb(120, 190, 235)),
    "bestie": ("🤝", "Лучшие друзья?", discord.Colour.from_rgb(250, 200, 80)),
}
PROPOSAL_TTL = 24 * 3600
MAX_PENDING_OUT = 3
MAX_PARENTS = 2
RINGS = {   # ключ: (значок, название, шуточная подпись, цвет)
    "gold": ("✨", "Золотое", "Классика, которая не выходит из моды.", discord.Colour.from_rgb(240, 190, 60)),
    "silver": ("🌙", "Серебряное", "Скромно, со вкусом и без лишней показухи.", discord.Colour.from_rgb(190, 195, 210)),
    "platinum": ("👑", "Платиновое", "Для тех, кто не привык экономить на любви.", discord.Colour.from_rgb(150, 190, 225)),
    "diamond": ("💎", "Бриллиантовое", "Сияет так, что видно из соседнего канала.", discord.Colour.from_rgb(120, 220, 255)),
    "wooden": ("🪵", "Деревянное", "Экологично, оригинально и даже без занозы.", discord.Colour.from_rgb(150, 105, 60)),
    "paperclip": ("📎", "Из скрепки", "Главное не материал, а то, что внутри. Скрепка тоже внутри.", discord.Colour.from_rgb(170, 170, 170)),
}
GIFTS = {   # ключ: (значок, название, подпись)
    "rose": ("🌹", "Роза", "Классика, которая никогда не подводит."),
    "bouquet": ("💐", "Букет", "Целое поле цветов в одном флаконе."),
    "chocolate": ("🍫", "Шоколадка", "Работает на любые настроения."),
    "teddy": ("🧸", "Плюшевый мишка", "Обнимает лучше, чем некоторые люди."),
    "cake": ("🎂", "Торт", "Свечи задувать лично, желание загадывать вслух."),
    "coffee": ("☕", "Кофе", "Утро без него добрым не бывает."),
    "pizza": ("🍕", "Пицца", "Универсальный язык любви."),
    "letter": ("💌", "Любовное письмо", "Читать в тишине и с выражением."),
    "trophy": ("🏆", "Кубок «Лучший в семье»", "Награда обязывает быть лучшим и дальше."),
    "gem": ("💎", "Бриллиант", "Редкий подарок. Берегите, он виртуальный, но искренний."),
    "receipt": ("🧾", "Оплаченный за вас штраф", "Шуточный подарок мечты. Реально ничего не оплачивает, увы."),
    "rocket": ("🚀", "Ракета до луны", "Хватит на двоих, обратный билет не включён."),
}
NAME_STOP = {"siberyak", "сибиряк", "lead", "own", "dep", "vzp", "grm", "recrut"}


def fam(cfg: dict) -> dict:
    return cfg["family"]


def spouse_of(cfg: dict, uid: int) -> Optional[int]:
    rec = fam(cfg)["spouse"].get(str(uid))
    return rec["with"] if rec else None


def bestie_of(cfg: dict, uid: int) -> Optional[int]:
    rec = fam(cfg)["bestie"].get(str(uid))
    return rec["with"] if rec else None


def parents_of(cfg: dict, uid: int) -> list:
    return list(fam(cfg)["parents"].get(str(uid), []))


def children_of(cfg: dict, uid: int) -> list:
    return sorted(int(c) for c, ps in fam(cfg)["parents"].items() if uid in ps)


def ancestors_of(cfg: dict, uid: int) -> set:
    seen, todo = set(), parents_of(cfg, uid)
    while todo:
        u = todo.pop()
        if u not in seen:
            seen.add(u)
            todo += parents_of(cfg, u)
    return seen


def siblings_of(cfg: dict, uid: int) -> set:
    return {c for p in parents_of(cfg, uid) for c in children_of(cfg, p)} - {uid}


def short_name(m) -> str:
    """Короткое имя без должностей и фамилии семьи: «HR | Иван Петров | 9» -> «Иван»."""
    tokens = re.findall(r"[A-Za-zА-Яа-яЁё]{3,}", getattr(m, "display_name", "") or "")
    for t in tokens:
        if t.lower() not in NAME_STOP:
            return t
    return tokens[0] if tokens else "Игрок"


# ── правила связей (проверяются при отправке предложения и ещё раз при согласии)
def check_marry(cfg: dict, a: int, b: int) -> Optional[str]:
    if a == b:
        return "Выйти замуж за самого себя нельзя, хотя мы ценим уверенность."
    for u in (a, b):
        if spouse_of(cfg, u):
            return f"<@{u}> уже в браке."
    if b in parents_of(cfg, a) or a in parents_of(cfg, b) or b in siblings_of(cfg, a):
        return "Это слишком по-семейному: близким родственникам нельзя пожениться."
    return None


def check_adopt(cfg: dict, parent: int, child: int) -> Optional[str]:
    if parent == child:
        return "Усыновить самого себя не получится."
    if spouse_of(cfg, parent) == child:
        return "Супруга нельзя усыновить."
    if parent in parents_of(cfg, child):
        return f"<@{child}> уже ваш приёмный ребёнок."
    if child in ancestors_of(cfg, parent):
        return "Нельзя усыновить собственного предка: семейное древо не должно замыкаться в кольцо."
    if len(parents_of(cfg, child)) >= MAX_PARENTS:
        return f"У <@{child}> уже двое родителей, больше не положено."
    return None


def check_bestie(cfg: dict, a: int, b: int) -> Optional[str]:
    if a == b:
        return "Дружить с самим собой можно, но лучшим другом назначить не получится."
    for u in (a, b):
        if bestie_of(cfg, u):
            return f"У <@{u}> уже есть лучший друг. Сначала нужно расстаться: `/family unbestie`."
    return None


def check_kind(cfg: dict, kind: str, a: int, b: int) -> Optional[str]:
    return {"marry": check_marry, "adopt": check_adopt, "bestie": check_bestie}[kind](cfg, a, b)


def link_apply(cfg: dict, kind: str, a: int, b: int, ring: Optional[str] = None):
    now = int(time.time())
    f = fam(cfg)
    if kind == "marry":
        rec = {"since": now, "ring": ring if ring in RINGS else "gold", "engraving": ""}
        f["spouse"][str(a)] = {"with": b, **rec}
        f["spouse"][str(b)] = {"with": a, **rec}
    elif kind == "bestie":
        f["bestie"][str(a)] = {"with": b, "since": now}
        f["bestie"][str(b)] = {"with": a, "since": now}
    else:
        f["parents"].setdefault(str(b), []).append(a)
    bot.store.save()


def ring_of(cfg: dict, uid: int):
    """(ключ, значок, название, гравировка) кольца супругов или None, если участник не в браке."""
    rec = fam(cfg)["spouse"].get(str(uid))
    if not rec:
        return None
    key = rec.get("ring") if rec.get("ring") in RINGS else "gold"
    return key, RINGS[key][0], RINGS[key][1], rec.get("engraving", "")


def ring_line(cfg: dict, uid: int) -> str:
    r = ring_of(cfg, uid)
    if not r:
        return ""
    return f"{r[1]} {r[2]} кольцо" + (f" с гравировкой «{r[3]}»" if r[3] else "")


def link_remove(cfg: dict, kind: str, uid: int) -> Optional[int]:
    """Разрывает брак или дружбу участника, возвращает второго."""
    f = fam(cfg)
    rec = f[kind].pop(str(uid), None)
    if not rec:
        return None
    f[kind].pop(str(rec["with"]), None)
    bot.store.save()
    return rec["with"]


def reset_user(cfg: dict, uid: int):
    """Стирает все связи участника (для управляющих)."""
    link_remove(cfg, "spouse", uid)
    link_remove(cfg, "bestie", uid)
    f = fam(cfg)
    f["gifts"].pop(str(uid), None)
    f["gift_day"].pop(str(uid), None)
    f["parents"].pop(str(uid), None)
    for c in list(f["parents"]):
        f["parents"][c] = [p for p in f["parents"][c] if p != uid]
        if not f["parents"][c]:
            f["parents"].pop(c)
    for pid in [k for k, p in f["proposals"].items() if uid in (p["from"], p["to"])]:
        f["proposals"].pop(pid)
    bot.store.save()


def family_gate(i: discord.Interaction, cfg: dict) -> Optional[str]:
    f = fam(cfg)
    if not f["enabled"]:
        return "ℹ️ Семейные команды выключены на этом сервере."
    if f["channel"] and i.channel_id != f["channel"] and not (is_manager(i.user) or privileged(i.user, cfg)):
        return f"ℹ️ Семейные команды работают в канале <#{f['channel']}>."
    return None


NOMENTION = discord.AllowedMentions.none()


# ── предложения с кнопками «Согласиться / Отказаться / Отозвать»
def proposal_text(p: dict) -> str:
    a, b = f"<@{p['from']}>", f"<@{p['to']}>"
    return {"marry": f"{a} предлагает {b} заключить виртуальный брак. 💞",
            "adopt": f"{a} хочет усыновить {b}. 🍼",
            "bestie": f"{a} предлагает {b} стать лучшими друзьями. 🤝"}[p["kind"]]


def proposal_embed(p: dict, result: Optional[str] = None, colour: Optional[discord.Colour] = None) -> discord.Embed:
    emoji, title, col = FAMILY_KINDS[p["kind"]]
    ring = RINGS[p["ring"]] if p.get("ring") in RINGS else None
    e = discord.Embed(title=f"{emoji} {title}", colour=colour or (ring[3] if ring and not result else col))
    ring_txt = f"\nКольцо: **{ring[0]} {ring[1]}**. {ring[2]}" if ring else ""
    if result:
        e.description = f"{proposal_text(p)}{ring_txt}\n\n**{result}**"
    else:
        e.description = (f"{proposal_text(p)}{ring_txt}\n\nОтветить может только <@{p['to']}>. "
                         f"Предложение действует до <t:{p['expires']}:t> (<t:{p['expires']}:R>).")
    return e


def proposal_view(pid: int) -> discord.ui.View:
    v = discord.ui.View(timeout=None)
    v.add_item(FamButton("yes", pid, "Согласиться", discord.ButtonStyle.success, "💚"))
    v.add_item(FamButton("no", pid, "Отказаться", discord.ButtonStyle.danger, "💔"))
    v.add_item(FamButton("cancel", pid, "Отозвать", discord.ButtonStyle.secondary, "↩️"))
    return v


class FamButton(discord.ui.DynamicItem[discord.ui.Button], template=r"fam:(?P<act>[a-z]+):(?P<id>\d+)"):
    def __init__(self, act: str, pid: int, label: str = "Ответить",
                 style: discord.ButtonStyle = discord.ButtonStyle.secondary, emoji=None):
        super().__init__(discord.ui.Button(label=label, style=style, emoji=emoji, custom_id=f"fam:{act}:{pid}"))
        self.act, self.pid = act, pid

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match, /):
        return cls(match["act"], int(match["id"]), item.label or "Ответить", item.style, item.emoji)

    async def callback(self, interaction: discord.Interaction):
        await handle_family_button(interaction, self.act, self.pid)


async def handle_family_button(i: discord.Interaction, act: str, pid: int):
    cfg = bot.store.cfg(i.guild_id)
    f = fam(cfg)
    p = f["proposals"].get(str(pid))
    if p is None:
        return await say(i, "ℹ️ Это предложение уже неактуально.", ephemeral=True)
    if time.time() > p["expires"]:
        f["proposals"].pop(str(pid), None)
        bot.store.save()
        return await redraw(i, embed=proposal_embed(p, "⌛ Время ответа вышло.", discord.Colour.dark_grey()),
                                             view=None)
    if act == "cancel":
        if i.user.id != p["from"]:
            return await say(i, "🚫 Отозвать предложение может только тот, кто его сделал.", ephemeral=True)
        f["proposals"].pop(str(pid), None)
        bot.store.save()
        return await redraw(i, embed=proposal_embed(p, "↩️ Предложение отозвано.", discord.Colour.dark_grey()),
                                             view=None, allowed_mentions=NOMENTION)
    if i.user.id != p["to"]:
        return await say(i, f"🚫 Ответить на это предложение может только <@{p['to']}>.", ephemeral=True,
                                             allowed_mentions=NOMENTION)
    f["proposals"].pop(str(pid), None)
    bot.store.save()
    if act == "no":
        return await redraw(i, 
            embed=proposal_embed(p, "💔 Предложение отклонено. Бывает, держитесь!", discord.Colour.dark_grey()),
            view=None, allowed_mentions=NOMENTION)
    err = check_kind(cfg, p["kind"], p["from"], p["to"])   # за время ожидания всё могло измениться
    if err:
        return await redraw(i, embed=proposal_embed(p, f"⚠️ Уже не получится: {err}", discord.Colour.dark_grey()),
                                             view=None, allowed_mentions=NOMENTION)
    link_apply(cfg, p["kind"], p["from"], p["to"], p.get("ring"))
    wed = RINGS.get(p.get("ring") or "gold", RINGS["gold"])
    done = {"marry": (f"💒 Свадьба состоялась! Обменялись кольцами: {wed[0]} {wed[1]}. Горько! 🎉", wed[3]),
            "adopt": ("🍼 В семье пополнение! Поздравляем! 🎉", discord.Colour.from_rgb(120, 190, 235)),
            "bestie": ("🤝 Теперь вы лучшие друзья! 🎉", discord.Colour.from_rgb(250, 200, 80))}[p["kind"]]
    await redraw(i, embed=proposal_embed(p, done[0], done[1]), view=None, allowed_mentions=NOMENTION)


async def send_proposal(i: discord.Interaction, kind: str, target: discord.Member, ring: Optional[str] = None):
    cfg = bot.store.cfg(i.guild_id)
    if (err := family_gate(i, cfg)):
        return await say(i, err, ephemeral=True)
    if target.bot:
        return await say(i, "🤖 У ботов нет чувств (проверено), поэтому им предлагать нельзя.", ephemeral=True)
    if (err := check_kind(cfg, kind, i.user.id, target.id)):
        return await say(i, f"⚠️ {err}", ephemeral=True, allowed_mentions=NOMENTION)
    f = fam(cfg)
    now = int(time.time())
    for k in [k for k, p in f["proposals"].items() if p["expires"] < now]:   # заодно убираем протухшие
        f["proposals"].pop(k)
    mine = [p for p in f["proposals"].values() if p["from"] == i.user.id]
    if len(mine) >= MAX_PENDING_OUT:
        return await say(i, f"ℹ️ У вас уже {len(mine)} предложения без ответа. Дождитесь ответа или отзовите их.",
                                             ephemeral=True)
    if any(p["from"] == i.user.id and p["to"] == target.id and p["kind"] == kind for p in f["proposals"].values()):
        return await say(i, "ℹ️ Вы уже сделали это предложение, ждём ответа.", ephemeral=True)
    pid = f["next_pid"]
    f["next_pid"] += 1
    p = {"id": pid, "kind": kind, "from": i.user.id, "to": target.id, "created": now, "expires": now + PROPOSAL_TTL,
         "channel": i.channel_id, "message": None}
    if kind == "marry":
        p["ring"] = ring if ring in RINGS else "gold"
    f["proposals"][str(pid)] = p
    bot.store.save()
    await say(i, content=f"<@{target.id}>", embed=proposal_embed(p), view=proposal_view(pid),
                                  allowed_mentions=discord.AllowedMentions(users=[target]))
    try:
        p["message"] = (await i.original_response()).id
        bot.store.save()
    except discord.HTTPException:
        pass


@tasks.loop(minutes=30)
async def family_watch():
    """Убирает предложения, на которые не ответили за сутки, и помечает их сообщения."""
    now = int(time.time())
    for gid in list(bot.store.data):
        guild = bot.get_guild(int(gid))
        if not guild:
            continue
        try:
            cfg = bot.store.cfg(int(gid))
            f = fam(cfg)
            for k in [k for k, p in f["proposals"].items() if p["expires"] < now]:
                p = f["proposals"].pop(k)
                ch = guild.get_channel(p.get("channel") or 0)
                if ch is not None and p.get("message"):
                    try:
                        await ch.get_partial_message(p["message"]).edit(
                            embed=proposal_embed(p, "⌛ Время ответа вышло.", discord.Colour.dark_grey()), view=None)
                    except discord.HTTPException:
                        pass
                bot.store.save()
        except Exception:
            log.exception("Ошибка проверки семейных предложений (guild %s)", gid)


@family_watch.before_loop
async def _family_wait():
    await bot.wait_until_ready()


# ── совместимость и шипперство
COMPAT_COMMENTS = [
    (19, ["Вы как налоги и хорошее настроение: вместе почти не встречаетесь.",
          "Даже навигатор отказывается строить маршрут к вашему взаимопониманию.",
          "Скажем так: общаться лучше через посредника и на безопасном расстоянии.",
          "Вселенная смотрит на вас и тихо вздыхает."]),
    (39, ["Шансы есть, но их придётся искать с фонариком.",
          "Иногда вы смотрите в одну сторону. Правда, не одновременно.",
          "Не враги и не друзья: идеальный нейтралитет Швейцарии.",
          "С работой над собой и терпением всё может получиться."]),
    (59, ["Золотая середина: не ссоритесь, но и не горите.",
          "Стабильное «нормально». Для начала совсем неплохо!",
          "Вместе вам комфортно, а это уже половина успеха.",
          "Пока без фейерверков, но искра ещё может появиться."]),
    (79, ["Вместе у вас получается заметно лучше, чем по отдельности.",
          "Тут уже пахнет общими планами и общими шутками.",
          "Вас всё чаще видят рядом. Окружающие уже строят догадки.",
          "Неплохая командная работа. Пора придумать общее прозвище."]),
    (94, ["Вас подозрительно часто замечают вместе. Совпадение? Не думаем.",
          "Между вами явно что-то есть, и это не только общий чат.",
          "Даже налоги вы, кажется, платите синхронно.",
          "Искрит так, что соседние каналы просят убавить."]),
    (100, ["Союз, который не придумаешь даже в сценарии. Свадьбу назначать?",
           "Идеальная пара: вы заканчиваете друг за друга даже предложения о штрафах.",
           "Звёзды сошлись, сервера не лагают. Это судьба!",
           "Бот проверил дважды. Вы созданы друг для друга."]),
]


def compat_scores(cfg: dict, a: int, b: int) -> dict:
    """Стабильный в течение суток «прогноз»: для пары в один день всегда один и тот же результат."""
    day = datetime.now(ZoneInfo(cfg["tz"])).strftime("%Y-%m-%d")
    lo, hi = sorted((a, b))
    h = hashlib.sha256(f"{lo}:{hi}:{day}".encode()).digest()
    clamp = lambda v: max(0, min(100, v))
    pct = 100 if a == b else int.from_bytes(h[:4], "big") % 101
    return {"pct": pct, "romance": clamp(pct + h[4] % 31 - 15), "friend": clamp(pct + h[5] % 31 - 15),
            "chaos": h[6] % 101, "pick": h[7]}


def compat_comment(pct: int, pick: int) -> str:
    for limit, pool in COMPAT_COMMENTS:
        if pct <= limit:
            return pool[pick % len(pool)]
    return COMPAT_COMMENTS[-1][1][0]


def bar(pct: int, size: int = 20) -> str:
    filled = round(pct / 100 * size)
    return "▰" * filled + "▱" * (size - filled)


def pct_colour(pct: int) -> discord.Colour:
    t = pct / 100   # от холодного синего к тёплому розовому
    return discord.Colour.from_rgb(int(80 + (235 - 80) * t), int(120 + (140 - 120) * t), int(255 + (200 - 255) * t))


def relation_note(cfg: dict, a: int, b: int) -> str:
    if spouse_of(cfg, a) == b:
        return "💍 Вы уже в браке, так что проверка чисто формальная."
    if bestie_of(cfg, a) == b:
        return "🤝 Лучшие друзья по документам."
    if b in parents_of(cfg, a) or a in parents_of(cfg, b):
        return "👨‍👧 Вы родственники, поэтому считаем это «семейной» совместимостью."
    if b in siblings_of(cfg, a):
        return "👫 Вы братья и сёстры: делить комнату привыкли."
    return ""


def ship_name(n1: str, n2: str) -> str:
    n1, n2 = n1.strip() or "Игрок", n2.strip() or "Игрок"
    return (n1[:max(2, (len(n1) + 1) // 2)] + n2[len(n2) // 2:]).capitalize()


def compat_embed(guild: discord.Guild, cfg: dict, m1, m2, ship: bool = False) -> discord.Embed:
    a, b = m1.id, m2.id
    sc = compat_scores(cfg, a, b)
    n1, n2 = short_name(m1), short_name(m2)
    e = discord.Embed(colour=pct_colour(sc["pct"]))
    e.set_author(name=f"{guild.name.upper()[:40]} {'SHIP' if ship else 'COMPATIBILITY'}")
    e.description = (f"**{n1} + {n2}**　　**{sc['pct']}%**\n{bar(sc['pct'])}\n"
                     + (f"💘 Название пары: **{ship_name(n1, n2)}**\n" if ship else "")
                     + f"«{compat_comment(sc['pct'], sc['pick'])}»")
    e.add_field(name="💞 Романтика", value=f"{sc['romance']}%\n{bar(sc['romance'], 10)}")
    e.add_field(name="🤝 Дружба", value=f"{sc['friend']}%\n{bar(sc['friend'], 10)}")
    e.add_field(name="🎲 Хаос", value=f"{sc['chaos']}%\n{bar(sc['chaos'], 10)}")
    note = relation_note(cfg, a, b)
    e.set_footer(text=(note + " · " if note else "") + "Прогноз обновляется каждый день")
    return e


# ── семейное древо и профиль
def tree_lines(cfg: dict, focus: int, max_lines: int = 30) -> list:
    top = focus
    for _ in range(3):   # поднимаемся к самому старшему предку (до трёх поколений вверх)
        ps = parents_of(cfg, top)
        if not ps:
            break
        top = ps[0]
    lines, seen = [], set()

    def label(u: int) -> str:
        sp = spouse_of(cfg, u)
        s_ = f"<@{u}>" + (f" 💍 <@{sp}>" if sp else "")
        return f"⭐ **{s_}**" if focus in (u, sp) else s_

    def kids(u: int) -> list:
        sp = spouse_of(cfg, u)
        out = []
        for c in children_of(cfg, u) + (children_of(cfg, sp) if sp else []):
            if c not in out and c not in seen:
                out.append(c)
        return out

    seen.add(top)
    if spouse_of(cfg, top):
        seen.add(spouse_of(cfg, top))
    lines.append(label(top))

    def walk(u: int, prefix: str, depth: int):
        ks = kids(u)
        for n, c in enumerate(ks):
            if len(lines) >= max_lines:
                return
            seen.add(c)
            if spouse_of(cfg, c):
                seen.add(spouse_of(cfg, c))
            last = n == len(ks) - 1
            lines.append(prefix + ("┗ " if last else "┣ ") + label(c))
            if depth < 4:
                walk(c, prefix + ("　" if last else "┃ "), depth + 1)

    walk(top, "", 1)
    if len(lines) >= max_lines:
        lines.append("…")
    return lines


def has_family(cfg: dict, uid: int) -> bool:
    return bool(spouse_of(cfg, uid) or parents_of(cfg, uid) or children_of(cfg, uid) or bestie_of(cfg, uid))


def days_since(ts: int) -> str:
    d = max(0, int((time.time() - ts) // 86400))
    return "сегодня" if d == 0 else f"{d} дн."


fm = app_commands.Group(name="family", description="Семейные отношения: брак, усыновление, друзья, совместимость",
                        guild_only=True)


@fm.command(name="marry", description="Предложить виртуальный брак (можно выбрать кольцо)")
@app_commands.describe(user="Кому предлагаете", ring="Какое кольцо подарить (по умолчанию золотое)")
@app_commands.choices(ring=[app_commands.Choice(name=f"{v[0]} {v[1]}", value=k) for k, v in RINGS.items()])
async def cmd_fm_marry(i: discord.Interaction, user: discord.Member, ring: Optional[app_commands.Choice[str]] = None):
    await send_proposal(i, "marry", user, ring.value if ring else None)


@fm.command(name="adopt", description="Усыновить участника")
@app_commands.describe(user="Кого усыновить")
async def cmd_fm_adopt(i: discord.Interaction, user: discord.Member):
    await send_proposal(i, "adopt", user)


@fm.command(name="bestie", description="Назначить лучшего друга (нужно согласие)")
@app_commands.describe(user="Кого назначить")
async def cmd_fm_bestie(i: discord.Interaction, user: discord.Member):
    await send_proposal(i, "bestie", user)


@fm.command(name="divorce", description="Развестись")
async def cmd_fm_divorce(i: discord.Interaction):
    cfg = bot.store.cfg(i.guild_id)
    if (err := family_gate(i, cfg)):
        return await say(i, err, ephemeral=True)
    sp = spouse_of(cfg, i.user.id)
    if not sp:
        return await say(i, "ℹ️ Вы не в браке, разводиться не с кем.", ephemeral=True)
    me = i.user.id

    async def do() -> str:
        c2 = bot.store.cfg(i.guild_id)
        other = link_remove(c2, "spouse", me)
        if other is None:
            return "ℹ️ Вы уже не в браке."
        try:
            await i.channel.send(embed=discord.Embed(
                title="💔 Развод", description=f"<@{me}> и <@{other}> больше не в браке. Желаем обоим всего хорошего.",
                colour=discord.Colour.dark_grey()), allowed_mentions=NOMENTION)
        except (discord.HTTPException, AttributeError):
            pass
        return "💔 Вы развелись."
    await say(i, f"Развестись с <@{sp}>? Супруга об этом известят публично.",
                                  view=ConfirmView(i.user.id, do), ephemeral=True, allowed_mentions=NOMENTION)


@fm.command(name="unbestie", description="Перестать быть лучшими друзьями")
async def cmd_fm_unbestie(i: discord.Interaction):
    cfg = bot.store.cfg(i.guild_id)
    if (err := family_gate(i, cfg)):
        return await say(i, err, ephemeral=True)
    other = link_remove(cfg, "bestie", i.user.id)
    if other is None:
        return await say(i, "ℹ️ У вас нет лучшего друга.", ephemeral=True)
    await say(i, f"💔 Вы больше не лучшие друзья с <@{other}>.", ephemeral=True, allowed_mentions=NOMENTION)


@fm.command(name="disown", description="Разорвать связь родитель и ребёнок (с вашим родителем или ребёнком)")
@app_commands.describe(user="Ваш родитель или ваш приёмный ребёнок")
async def cmd_fm_disown(i: discord.Interaction, user: discord.Member):
    cfg = bot.store.cfg(i.guild_id)
    if (err := family_gate(i, cfg)):
        return await say(i, err, ephemeral=True)
    f = fam(cfg)
    me, other = i.user.id, user.id
    if other in parents_of(cfg, me):
        f["parents"][str(me)].remove(other)
        if not f["parents"][str(me)]:
            f["parents"].pop(str(me))
        text = f"Вы ушли из семьи <@{other}>."
    elif me in parents_of(cfg, other):
        f["parents"][str(other)].remove(me)
        if not f["parents"][str(other)]:
            f["parents"].pop(str(other))
        text = f"<@{other}> больше не ваш приёмный ребёнок."
    else:
        return await say(i, "ℹ️ Между вами нет связи «родитель и ребёнок».", ephemeral=True)
    bot.store.save()
    await say(i, f"💔 {text}", ephemeral=True, allowed_mentions=NOMENTION)


@fm.command(name="familytree", description="Посмотреть семейное древо")
@app_commands.describe(user="Чьё древо показать (по умолчанию — ваше)")
async def cmd_fm_tree(i: discord.Interaction, user: Optional[discord.Member] = None):
    cfg = bot.store.cfg(i.guild_id)
    if (err := family_gate(i, cfg)):
        return await say(i, err, ephemeral=True)
    t = user or i.user
    if not has_family(cfg, t.id):
        return await say(i, 
            f"🌱 У {short_name(t)} пока нет семьи. Начать можно с {cmd_mention('family marry')}, "
            f"{cmd_mention('family adopt')} или {cmd_mention('family bestie')}.", ephemeral=True)
    e = discord.Embed(title=f"🌳 Семейное древо: {short_name(t)}", colour=discord.Colour.green())
    e.description = "\n".join(tree_lines(cfg, t.id))
    sp = spouse_of(cfg, t.id)
    extra = []
    if sp and parents_of(cfg, sp):
        extra.append("🔗 Родители супруга(и): " + " · ".join(f"<@{p}>" for p in parents_of(cfg, sp)))
    if bestie_of(cfg, t.id):
        extra.append(f"🤝 Лучший друг: <@{bestie_of(cfg, t.id)}>")
    if extra:
        e.add_field(name="Ещё", value="\n".join(extra), inline=False)
    e.set_footer(text="⭐ — тот, чьё древо смотрим")
    await say(i, embed=e, allowed_mentions=NOMENTION)


@fm.command(name="profile", description="Семейная карточка участника")
@app_commands.describe(user="Чью карточку показать (по умолчанию — вашу)")
async def cmd_fm_profile(i: discord.Interaction, user: Optional[discord.Member] = None):
    cfg = bot.store.cfg(i.guild_id)
    if (err := family_gate(i, cfg)):
        return await say(i, err, ephemeral=True)
    t = user or i.user
    f = fam(cfg)
    e = discord.Embed(title=f"👪 {short_name(t)}", colour=discord.Colour.from_rgb(235, 140, 200))
    e.set_thumbnail(url=t.display_avatar.url)
    sp = spouse_of(cfg, t.id)
    e.add_field(name="💍 Семейное положение",
                value=(f"В браке с <@{sp}>\n{ring_line(cfg, t.id)}\nВместе: {days_since(f['spouse'][str(t.id)]['since'])}"
                       if sp else "Свободен(на)"))
    b_ = bestie_of(cfg, t.id)
    e.add_field(name="🤝 Лучший друг",
                value=(f"<@{b_}>\nВместе: {days_since(f['bestie'][str(t.id)]['since'])}" if b_ else "Пока нет"))
    ps, ks, sb = parents_of(cfg, t.id), children_of(cfg, t.id), sorted(siblings_of(cfg, t.id))
    e.add_field(name="👨‍👧 Родители", value=" ".join(f"<@{p}>" for p in ps) or "Нет", inline=False)
    e.add_field(name="🧒 Дети", value=(" ".join(f"<@{k}>" for k in ks[:10]) + (f" и ещё {len(ks) - 10}" if len(ks) > 10 else "")) or "Нет")
    e.add_field(name="👫 Братья и сёстры", value=" ".join(f"<@{k}>" for k in sb[:10]) or "Нет")
    got = f["gifts"].get(str(t.id), {})
    e.add_field(name="🎁 Подарки", value=(f"Получено: {sum(got.get('got', {}).values())} · подарено: {got.get('sent', 0)}\n"
                                          f"Коллекция: {cmd_mention('family gifts')}") if got else "Пока без подарков", inline=False)
    e.add_field(name="🌳 Семейное древо", value="`/family familytree`", inline=False)
    await say(i, embed=style_section(e, i.guild_id, "family"), allowed_mentions=NOMENTION)


@fm.command(name="compatibility", description="Проверить совместимость с участником")
@app_commands.describe(user="С кем проверить", user2="Кого поставить рядом с ним (по умолчанию — вы)")
async def cmd_fm_compat(i: discord.Interaction, user: discord.Member, user2: Optional[discord.Member] = None):
    cfg = bot.store.cfg(i.guild_id)
    if (err := family_gate(i, cfg)):
        return await say(i, err, ephemeral=True)
    await say(i, embed=compat_embed(i.guild, cfg, user2 or i.user, user), allowed_mentions=NOMENTION)


@fm.command(name="ship", description="Создать шуточный шип из двух участников")
@app_commands.describe(user1="Первый участник", user2="Второй участник")
async def cmd_fm_ship(i: discord.Interaction, user1: discord.Member, user2: discord.Member):
    cfg = bot.store.cfg(i.guild_id)
    if (err := family_gate(i, cfg)):
        return await say(i, err, ephemeral=True)
    await say(i, embed=compat_embed(i.guild, cfg, user1, user2, ship=True), allowed_mentions=NOMENTION)


def today(cfg: dict) -> str:
    return datetime.now(ZoneInfo(cfg["tz"])).strftime("%Y-%m-%d")


def gift_record(f: dict, uid: int) -> dict:
    return f["gifts"].setdefault(str(uid), {"got": {}, "recent": [], "sent": 0})


@fm.command(name="ring", description="Кольцо супругов: посмотреть, сменить вид или заказать гравировку")
@app_commands.describe(style="Новый вид кольца (для обоих супругов)", engraving="Гравировка до 30 символов («-» — убрать)")
@app_commands.choices(style=[app_commands.Choice(name=f"{v[0]} {v[1]}", value=k) for k, v in RINGS.items()])
async def cmd_fm_ring(i: discord.Interaction, style: Optional[app_commands.Choice[str]] = None,
                      engraving: Optional[app_commands.Range[str, 1, 30]] = None):
    cfg = bot.store.cfg(i.guild_id)
    if (err := family_gate(i, cfg)):
        return await say(i, err, ephemeral=True)
    sp = spouse_of(cfg, i.user.id)
    if not sp:
        return await say(i, f"ℹ️ Кольцо бывает только у супругов. Начать можно с {cmd_mention('family marry')}.",
                                             ephemeral=True)
    f = fam(cfg)
    changed = []
    if style is not None or engraving is not None:
        for uid in (i.user.id, sp):
            rec = f["spouse"][str(uid)]
            if style is not None:
                rec["ring"] = style.value
            if engraving is not None:
                rec["engraving"] = "" if engraving.strip() == "-" else engraving.strip()
        bot.store.save()
        changed = [x for x in (style and "вид кольца", engraving and "гравировка") if x]
    key, emoji, name, eng = ring_of(cfg, i.user.id)
    e = discord.Embed(title=f"{emoji} Кольцо: {name}", colour=RINGS[key][3],
                      description=f"{RINGS[key][2]}\n\n<@{i.user.id}> 💍 <@{sp}>"
                                  + (f"\nГравировка: **«{eng}»**" if eng else "\nГравировки пока нет."))
    e.set_footer(text=f"Вместе: {days_since(f['spouse'][str(i.user.id)]['since'])}"
                      + ("" if changed else " · сменить: /family ring"))
    if changed:
        e.title = f"{emoji} Кольцо обновлено: {name}"
    await say(i, embed=e, allowed_mentions=NOMENTION)


@fm.command(name="gift", description="Подарить подарок участнику")
@app_commands.describe(user="Кому дарите", item="Что дарите", message="Тёплые слова к подарку (необязательно)")
@app_commands.choices(item=[app_commands.Choice(name=f"{v[0]} {v[1]}", value=k) for k, v in GIFTS.items()])
async def cmd_fm_gift(i: discord.Interaction, user: discord.Member, item: app_commands.Choice[str],
                      message: Optional[app_commands.Range[str, 1, 150]] = None):
    cfg = bot.store.cfg(i.guild_id)
    if (err := family_gate(i, cfg)):
        return await say(i, err, ephemeral=True)
    f = fam(cfg)
    limit = f["gift_limit"]
    if limit <= 0:
        return await say(i, "ℹ️ Подарки на этом сервере выключены.", ephemeral=True)
    if user.bot:
        return await say(i, "🤖 Боты подарки не принимают: у них нет ни рук, ни карманов.", ephemeral=True)
    if user.id == i.user.id:
        return await say(i, "🎁 Дарить подарки самому себе грустно. Выберите кого-нибудь ещё!", ephemeral=True)
    day = today(cfg)
    used = f["gift_day"].get(str(i.user.id), {})
    n = used.get("n", 0) if used.get("day") == day else 0
    if n >= limit:
        return await say(i, 
            f"ℹ️ На сегодня подарки закончились ({limit} в сутки). Завтра можно снова!", ephemeral=True)
    emoji, name, flavor = GIFTS[item.value]
    f["gift_day"][str(i.user.id)] = {"day": day, "n": n + 1}
    now = int(time.time())
    g = gift_record(f, user.id)
    g["got"][item.value] = g["got"].get(item.value, 0) + 1
    g["recent"].append({"from": i.user.id, "item": item.value, "ts": now, "msg": (message or "").strip()})
    del g["recent"][:-20]
    gift_record(f, i.user.id)["sent"] += 1
    f["gifts_total"] += 1
    bot.store.save()
    a, b = i.user.id, user.id
    bonus = ("💍 Подарок любимому человеку: сердце растаяло." if spouse_of(cfg, a) == b else
             "🤝 Лучшие друзья умеют удивлять." if bestie_of(cfg, a) == b else
             "👨‍👧 Семейная традиция: баловать своих." if (b in parents_of(cfg, a) or a in parents_of(cfg, b)) else "")
    e = discord.Embed(title="🎁 Подарок", colour=discord.Colour.from_rgb(250, 160, 190),
                      description=f"<@{a}> дарит <@{b}>:\n# {emoji} {name}\n*{flavor}*"
                                  + (f"\n\n> {message.strip()}" if message else "") + (f"\n\n{bonus}" if bonus else ""))
    e.set_footer(text=f"Подарков у дарителя сегодня: {n + 1} из {limit} · у получателя в коллекции: {sum(g['got'].values())}")
    await say(i, content=f"<@{b}>", embed=e, allowed_mentions=discord.AllowedMentions(users=[user]))


@fm.command(name="gifts", description="Коллекция подарков участника")
@app_commands.describe(user="Чью коллекцию показать (по умолчанию — вашу)")
async def cmd_fm_gifts(i: discord.Interaction, user: Optional[discord.Member] = None):
    cfg = bot.store.cfg(i.guild_id)
    if (err := family_gate(i, cfg)):
        return await say(i, err, ephemeral=True)
    t = user or i.user
    g = fam(cfg)["gifts"].get(str(t.id))
    if not g or not (g["got"] or g["sent"]):
        return await say(i, 
            f"📦 У {short_name(t)} пока пусто. Исправить можно командой {cmd_mention('family gift')}.", ephemeral=True)
    total = sum(g["got"].values())
    e = discord.Embed(title=f"🎁 Подарки: {short_name(t)}", colour=discord.Colour.from_rgb(250, 160, 190))
    e.set_thumbnail(url=t.display_avatar.url)
    top = sorted(g["got"].items(), key=lambda kv: -kv[1])
    e.description = (f"Получено: **{total}** · подарено: **{g['sent']}**"
                     + (f"\nЛюбимый подарок: {GIFTS[top[0][0]][0]} **{GIFTS[top[0][0]][1]}** (×{top[0][1]})" if top else ""))
    if g["got"]:
        e.add_field(name="Коллекция", value="\n".join(f"{GIFTS[k][0]} {GIFTS[k][1]} ×{n}" for k, n in
                                                        sorted(g["got"].items(), key=lambda kv: -kv[1]))[:1024], inline=False)
    if g["recent"]:
        e.add_field(name="Последние подарки", value="\n".join(
            f"{GIFTS[x['item']][0]} от <@{x['from']}> · <t:{x['ts']}:d>" + (f" — «{x['msg']}»" if x.get("msg") else "")
            for x in reversed(g["recent"][-5:]))[:1024], inline=False)
    await say(i, embed=e, allowed_mentions=NOMENTION)


@fm.command(name="settings", description="Настройки семейных команд: включить, канал, лимит подарков (для управляющих)")
@app_commands.describe(enabled="Включить или выключить семейные команды на сервере",
                       channel="Разрешить команды только в этом канале", anywhere="Снять ограничение по каналу",
                       gift_limit="Сколько подарков в сутки может подарить один участник (0 — выключить подарки)")
async def cmd_fm_settings(i: discord.Interaction, enabled: Optional[bool] = None,
                          channel: Optional[discord.TextChannel] = None, anywhere: bool = False,
                          gift_limit: Optional[app_commands.Range[int, 0, 50]] = None):
    cfg = bot.store.cfg(i.guild_id)
    f = fam(cfg)
    if enabled is None and channel is None and not anywhere and gift_limit is None:
        return await say(i, 
            f"**Семейные команды:** {'включены' if f['enabled'] else 'выключены'}\n"
            f"**Канал:** {'<#%d>' % f['channel'] if f['channel'] else 'любой'}\n"
            f"**Подарков в сутки на участника:** {f['gift_limit'] if f['gift_limit'] else 'выключены'}\n"
            f"**Пар в браке:** {len(f['spouse']) // 2} · **лучших друзей:** {len(f['bestie']) // 2} · "
            f"**подарено:** {f['gifts_total']} · **ожидающих предложений:** {len(f['proposals'])}", ephemeral=True)
    ok, text = ann_decision(i.user, cfg, "family_settings")
    if not ok:
        return await say(i, text, ephemeral=True)
    if enabled is not None:
        f["enabled"] = enabled
    if channel is not None:
        f["channel"] = channel.id
    if anywhere:
        f["channel"] = None
    if gift_limit is not None:
        f["gift_limit"] = gift_limit
    bot.store.save()
    await audit(i.guild, cfg, i.user.id, "settings", "Изменены настройки семейных команд (`/family settings`)",
                is_creator(i.user) and not ann_decision(i.user, cfg, "family_settings", False)[0])
    await say(i, "✅ Настройки сохранены. Посмотреть: `/family settings` без параметров.", ephemeral=True)


@fm.command(name="reset", description="Стереть все семейные связи участника (для управляющих)")
@app_commands.describe(user="Чьи связи стереть")
async def cmd_fm_reset(i: discord.Interaction, user: discord.Member):
    cfg = bot.store.cfg(i.guild_id)
    ok, text = ann_decision(i.user, cfg, "family_settings")
    if not ok:
        return await say(i, text, ephemeral=True)
    reset_user(cfg, user.id)
    await audit(i.guild, cfg, i.user.id, "settings", f"Сброшены семейные связи участника {user.mention}",
                is_creator(i.user) and not ann_decision(i.user, cfg, "family_settings", False)[0])
    await say(i, f"✅ Семейные связи {user.mention} стёрты: брак, дружба, родители и дети, предложения.",
                                  ephemeral=True, allowed_mentions=NOMENTION)


