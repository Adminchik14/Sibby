# ───────────────────────────── списки составов (/roster) ─────────────────────────────
# Несколько именованных списков. Каждый состоит из секций («Руководство», «Ответственные 8-7»…),
# в секциях — участники с должностью перед именем, рангом после имени и пометкой.
# Список публикуется embed-сообщением в канал и автоматически обновляется при любых изменениях.
ROSTER_ACTIONS = {
    "edit": "Вносить и менять список",
    "publish": "Публиковать список в канал",
}
MAX_ROSTERS = 25
MAX_SECTIONS = 15
MAX_ENTRIES = 150
EMBED_SAFE_LEN = 5900   # лимит Discord на одно сообщение — 6000 символов во всех embed


class RosterError(Exception):
    pass


def new_roster(name: str) -> dict:
    return {
        "name": name, "title": name, "intro": "", "outro": "", "colour": "#F1C40F", "footer": "",
        "channel_id": None, "message_id": None, "next_section": 1, "sections": [],
        "access": {a: {"users": [], "roles": []} for a in ROSTER_ACTIONS},
    }


def slugify(name: str, taken) -> str:
    base = "".join(ch if ch.isalnum() else "-" for ch in name.lower()).strip("-")
    base = "-".join(x for x in base.split("-") if x)[:40] or "list"
    key, n = base, 2
    while key in taken:
        key, n = f"{base}-{n}", n + 1
    return key


def get_roster(cfg: dict, text: Optional[str]):
    if not text:
        return None, None
    if text in cfg["rosters"]:
        return text, cfg["rosters"][text]
    low = text.strip().lower()
    for k, r in cfg["rosters"].items():
        if r["name"].lower() == low:
            return k, r
    return None, None


def find_section(r: dict, text: Optional[str]) -> Optional[dict]:
    if not text:
        return None
    for sec in r["sections"]:
        if sec["id"] == text:
            return sec
    low = text.strip().lower()
    for sec in r["sections"]:
        if sec["title"].lower() == low:
            return sec
    return None


def find_entry(r: dict, user_id: int):
    for sec in r["sections"]:
        for ent in sec["entries"]:
            if ent["user"] == user_id:
                return sec, ent
    return None, None


def is_manager(member: discord.Member) -> bool:
    p = member.guild_permissions
    return p.administrator or p.manage_guild


def can_manage_rosters(member: discord.Member, cfg: dict, creator: bool = True) -> bool:
    """Создание/удаление/оформление списков и выдача доступа. При заморозке — только по списку из /roster manage → «Доступ»."""
    if privileged(member, cfg, creator):
        return True
    if frozen(cfg):
        return in_access(member, cfg["freeze"]["roster_manage"])
    return is_manager(member)


def roster_access_ok(member: discord.Member, cfg: dict, r: dict, action: str, creator: bool = True) -> bool:
    """Обычно: управляющие могут всё, остальные — по спискам списка. При заморозке — только по спискам.
    Создатель бота и владелец сервера (с иммунитетом) не ограничены никогда."""
    if privileged(member, cfg, creator):
        return True
    explicit = in_access(member, r["access"][action])
    if frozen(cfg):
        return explicit
    return is_manager(member) or explicit


def roster_can_view(member: discord.Member, cfg: dict, r: dict) -> bool:
    return roster_access_ok(member, cfg, r, "edit") or roster_access_ok(member, cfg, r, "publish")


def entry_line(ent: dict) -> str:
    out = f"**{ent['role']}:** " if ent.get("role") else ""
    out += f"<@{ent['user']}>"
    if ent.get("rank"):
        out += f" — {ent['rank']}"
    if ent.get("note"):
        out += f" `{ent['note']}`"
    return out


def render_roster(r: dict, resting: frozenset = frozenset()) -> discord.Embed:
    try:
        colour = discord.Colour(int(r["colour"].lstrip("#"), 16))
    except (ValueError, AttributeError):
        colour = discord.Colour(0xF1C40F)
    e = discord.Embed(title=r["title"] or r["name"], description=r["intro"] or None,
                      colour=colour, timestamp=discord.utils.utcnow())
    for sec in r["sections"]:
        lines = [entry_line(x) + (" 🌴" if x["user"] in resting else "") for x in sec["entries"]] or ["—"]
        chunks, cur = [], ""
        for ln in lines:
            if cur and len(cur) + len(ln) + 1 > 1024:
                chunks.append(cur)
                cur = ""
            cur += ("\n" if cur else "") + ln
        chunks.append(cur)
        for n, chunk in enumerate(chunks):
            e.add_field(name=sec["title"] if n == 0 else f"{sec['title']} (прод.)", value=chunk, inline=False)
    if r["outro"]:
        e.add_field(name="\u200b", value=r["outro"][:1024], inline=False)
    if r["footer"]:
        e.set_footer(text=r["footer"])
    return e


def commit_roster(cfg: dict, key: str, new: dict):
    """Проверяет, что список помещается в одно сообщение, и только потом сохраняет."""
    emb = render_roster(new)
    if len(emb.fields) > 25 or len(emb) > EMBED_SAFE_LEN:
        raise RosterError("Список не помещается в одно сообщение Discord (лимит — 6000 символов и 25 блоков). "
                          "Сократите тексты, уберите записи или разделите на два списка.")
    cfg["rosters"][key] = new
    bot.store.save()


async def roster_message(guild: discord.Guild, r: dict):
    if not (r["channel_id"] and r["message_id"]):
        return None
    ch = guild.get_channel_or_thread(r["channel_id"])
    return ch.get_partial_message(r["message_id"]) if ch else None


def roster_link(guild_id: int, r: dict) -> str:
    return f"https://discord.com/channels/{guild_id}/{r['channel_id']}/{r['message_id']}"


async def refresh_roster(guild: discord.Guild, cfg: dict, key: str) -> str:
    """Обновляет опубликованное сообщение списка. Возвращает строку-статус для ответа."""
    r = cfg["rosters"][key]
    if not r["message_id"]:
        return ""
    pm = await roster_message(guild, r)
    try:
        if pm is None:
            raise discord.NotFound(None, "канал недоступен")  # type: ignore[arg-type]
        await pm.edit(embed=render_roster(r, away_now(cfg)), content=None)
        return f"📌 Сообщение в <#{r['channel_id']}> обновлено."
    except discord.NotFound:
        r["message_id"] = None
        bot.store.save()
        return "⚠️ Опубликованное сообщение не найдено (удалено). Опубликуйте список заново в `/roster manage`."
    except discord.HTTPException as e:
        return f"⚠️ Не удалось обновить сообщение: {e}"


async def publish_roster(guild: discord.Guild, cfg: dict, key: str,
                         channel: Optional[discord.TextChannel], resend: bool) -> str:
    r = cfg["rosters"][key]
    ch = channel or guild.get_channel_or_thread(r["channel_id"] or 0)
    if ch is None:
        raise RosterError("Укажите канал: параметр `channel`.")
    embed = render_roster(r, away_now(cfg))
    nomention = discord.AllowedMentions.none()
    if r["message_id"] and r["channel_id"] == ch.id and not resend:
        pm = await roster_message(guild, r)
        try:
            await pm.edit(embed=embed, content=None)
            return f"📌 Список уже опубликован, сообщение обновлено: {roster_link(guild.id, r)}"
        except discord.NotFound:
            r["message_id"] = None
    if r["message_id"]:  # переносим в другой канал / отправляем заново — старое сообщение убираем
        pm = await roster_message(guild, r)
        try:
            if pm:
                await pm.delete()
        except discord.HTTPException:
            pass
    msg = await ch.send(embed=embed, allowed_mentions=nomention)
    r["channel_id"], r["message_id"] = ch.id, msg.id
    bot.store.save()
    return f"✅ Список опубликован: {msg.jump_url}\nДальше он обновляется автоматически."


def manager_only(i: discord.Interaction) -> Optional[str]:
    cfg = bot.store.cfg(i.guild_id)
    if can_manage_rosters(i.user, cfg):
        return None
    if frozen(cfg):
        return ("🔒 Включён режим заморозки: создавать, оформлять и удалять списки и выдавать к ним доступ могут "
                f"только те, кому это разрешено в `/roster manage` → «Доступ» (и {exempt_who(cfg)}).")
    return "🚫 Это действие доступно только администраторам и участникам с правом «Управление сервером»."


async def roster_ac(i: discord.Interaction, current: str) -> list[app_commands.Choice[str]]:
    cfg = bot.store.cfg(i.guild_id)
    q = current.lower().strip()
    return [app_commands.Choice(name=r["name"][:100], value=k)
            for k, r in cfg["rosters"].items() if q in r["name"].lower()][:25]


async def section_ac(i: discord.Interaction, current: str) -> list[app_commands.Choice[str]]:
    cfg = bot.store.cfg(i.guild_id)
    _, r = get_roster(cfg, getattr(i.namespace, "roster", None))
    if not r:
        return []
    q = current.lower().strip()
    return [app_commands.Choice(name=sec["title"][:100], value=sec["id"])
            for sec in r["sections"] if q in sec["title"].lower()][:25]


async def roster_flow(i: discord.Interaction, roster_text: str, action: str, mutator, view_only: bool = False):
    """Общий путь изменения списка: права -> копия -> изменение -> проверка размера -> сохранение -> обновление сообщения."""
    cfg = bot.store.cfg(i.guild_id)
    key, r = get_roster(cfg, roster_text)
    if not r:
        return await say(i, "❌ Список не найден. Выберите его из подсказок.", ephemeral=True)
    if not roster_access_ok(i.user, cfg, r, action):
        return await say(i, f"🚫 У вас нет доступа к действию: **{ROSTER_ACTIONS[action]}**.{freeze_hint(cfg)}",
                                             ephemeral=True)
    await i.response.defer(ephemeral=True)
    try:
        new = copy.deepcopy(r)
        text = mutator(new)
        commit_roster(cfg, key, new)
    except RosterError as e:
        return await follow(i, f"❌ {e}", ephemeral=True)
    await audit(i.guild, cfg, i.user.id, "roster", f"[{r['name']}] {text}",
                is_creator(i.user) and not roster_access_ok(i.user, cfg, r, action, creator=False))
    status = await refresh_roster(i.guild, cfg, key)
    await follow(i, f"{text}\n{status}".strip(), ephemeral=True,
                          allowed_mentions=discord.AllowedMentions.none())


class ConfirmView(discord.ui.View):
    """Подтверждение опасного действия. recheck(interaction) возвращает текст отказа, если права пропали
    (например, за время ожидания включилась заморозка)."""

    def __init__(self, user_id: int, action, recheck=None):
        super().__init__(timeout=60)
        self.user_id, self.action, self.recheck = user_id, action, recheck

    @discord.ui.button(label="Да, подтверждаю", emoji="✅", style=discord.ButtonStyle.danger)
    async def yes(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id != self.user_id:
            return await say(interaction, "Это подтверждение не для вас.", ephemeral=True)
        if self.recheck and (denied := self.recheck(interaction)):
            return await redraw(interaction, content=denied, view=None)
        await redraw(interaction, content="⏳ Выполняю…", view=None)
        await rewrite(interaction, content=await self.action())

    @discord.ui.button(label="Отмена", style=discord.ButtonStyle.secondary)
    async def no(self, interaction: discord.Interaction, button: discord.ui.Button):
        await redraw(interaction, content="Отменено.", view=None)


rg = app_commands.Group(name="roster", description="Списки составов", guild_only=True)

TXT = app_commands.Range[str, 1, 40]


def _clean(v: Optional[str]) -> Optional[str]:
    return v.strip() if v else v


@rg.command(name="create", description="Создать новый список (для администраторов)")
@app_commands.describe(name="Название списка, например «Основной состав»")
async def cmd_r_create(i: discord.Interaction, name: app_commands.Range[str, 1, 50]):
    if (err := manager_only(i)):
        return await say(i, err, ephemeral=True)
    cfg = bot.store.cfg(i.guild_id)
    if len(cfg["rosters"]) >= MAX_ROSTERS:
        return await say(i, f"❌ Максимум списков: {MAX_ROSTERS}.", ephemeral=True)
    if get_roster(cfg, name)[1]:
        return await say(i, "❌ Список с таким названием уже есть.", ephemeral=True)
    key = slugify(name, cfg["rosters"])
    cfg["rosters"][key] = new_roster(name.strip())
    bot.store.save()
    await audit(i.guild, cfg, i.user.id, "roster", f"Создан список «{name.strip()}»",
                is_creator(i.user) and not can_manage_rosters(i.user, cfg, creator=False))
    await say(i, 
        f"✅ Список **{name.strip()}** создан.\nДальше: `/roster manage` (секции, доступ, публикация), `/roster add` (участники), "
        "`/roster list` покажет все списки.", ephemeral=True)


async def cmd_r_delete(i: discord.Interaction, roster: str):
    if (err := manager_only(i)):
        return await say(i, err, ephemeral=True)
    cfg = bot.store.cfg(i.guild_id)
    key, r = get_roster(cfg, roster)
    if not r:
        return await say(i, "❌ Список не найден.", ephemeral=True)

    async def do():
        cur = cfg["rosters"].pop(key, None)
        bot.store.save()
        if cur and cur["message_id"]:
            try:
                pm = await roster_message(i.guild, cur)
                if pm:
                    await pm.delete()
            except discord.HTTPException:
                pass
        await audit(i.guild, cfg, i.user.id, "roster", f"Удалён список «{r['name']}»",
                    is_creator(i.user) and not can_manage_rosters(i.user, cfg, creator=False))
        return f"✅ Список **{r['name']}** удалён."
    total = sum(len(x["entries"]) for x in r["sections"])
    await say(i, 
        f"Удалить список **{r['name']}** ({total} записей){' и его сообщение в канале' if r['message_id'] else ''}? "
        "Это нельзя отменить.", view=ConfirmView(i.user.id, do, recheck=manager_only), ephemeral=True)


@rg.command(name="list", description="Показать все списки")
async def cmd_r_list(i: discord.Interaction):
    cfg = bot.store.cfg(i.guild_id)
    rows = []
    for k, r in cfg["rosters"].items():
        if not roster_can_view(i.user, cfg, r):
            continue
        total = sum(len(x["entries"]) for x in r["sections"])
        pub = f"[📌 опубликован]({roster_link(i.guild_id, r)})" if r["message_id"] else "не опубликован"
        rows.append(f"**{r['name']}** — секций: {len(r['sections'])}, записей: {total}, {pub}")
    await say(i, "\n".join(rows) or "Нет доступных вам списков.", ephemeral=True,
                                  allowed_mentions=discord.AllowedMentions.none())


async def cmd_r_preview(i: discord.Interaction, roster: str):
    cfg = bot.store.cfg(i.guild_id)
    _, r = get_roster(cfg, roster)
    if not r:
        return await say(i, "❌ Список не найден.", ephemeral=True)
    if not roster_can_view(i.user, cfg, r):
        return await say(i, "🚫 У вас нет доступа к этому списку.", ephemeral=True)
    await say(i, embed=render_roster(r, away_now(cfg)), ephemeral=True)


class RosterStyleModal(discord.ui.Modal, title="Оформление списка"):
    r_title = discord.ui.TextInput(label="Заголовок", max_length=256, required=False)
    intro = discord.ui.TextInput(label="Текст над списком", style=discord.TextStyle.paragraph,
                                 max_length=2000, required=False)
    outro = discord.ui.TextInput(label="Текст под списком", style=discord.TextStyle.paragraph,
                                 max_length=1000, required=False)
    colour = discord.ui.TextInput(label="Цвет полосы (HEX, например #F1C40F)", max_length=7, required=False)
    footer = discord.ui.TextInput(label="Подпись внизу", max_length=200, required=False)

    def __init__(self, key: str, r: dict):
        super().__init__()
        self.key = key
        self.r_title.default, self.intro.default, self.outro.default = r["title"], r["intro"], r["outro"]
        self.colour.default, self.footer.default = r["colour"], r["footer"]

    async def on_submit(self, i: discord.Interaction):
        cfg = bot.store.cfg(i.guild_id)
        if (err := manager_only(i)):   # заморозка могла включиться, пока окно было открыто
            return await say(i, err, ephemeral=True)
        r = cfg["rosters"].get(self.key)
        if not r:
            return await say(i, "❌ Список уже удалён.", ephemeral=True)
        colour = str(self.colour).strip()
        if colour and not _hex_ok(colour):
            return await say(i, "❌ Цвет должен быть в формате #RRGGBB.", ephemeral=True)
        await i.response.defer(ephemeral=True)
        new = copy.deepcopy(r)
        new["title"], new["intro"], new["outro"] = str(self.r_title).strip(), str(self.intro).strip(), str(self.outro).strip()
        new["colour"] = ("#" + colour.lstrip("#").upper()) if colour else "#F1C40F"
        new["footer"] = str(self.footer).strip()
        try:
            commit_roster(cfg, self.key, new)
        except RosterError as e:
            return await follow(i, f"❌ {e}", ephemeral=True)
        await audit(i.guild, cfg, i.user.id, "roster", f"[{new['name']}] Изменено оформление списка",
                    is_creator(i.user) and not can_manage_rosters(i.user, cfg, creator=False))
        status = await refresh_roster(i.guild, cfg, self.key)
        await follow(i, f"✅ Оформление сохранено.\n{status}".strip(), ephemeral=True)


async def cmd_r_style(i: discord.Interaction, roster: str):
    if (err := manager_only(i)):
        return await say(i, err, ephemeral=True)
    key, r = get_roster(bot.store.cfg(i.guild_id), roster)
    if not r:
        return await say(i, "❌ Список не найден.", ephemeral=True)
    await i.response.send_modal(RosterStyleModal(key, r))


async def cmd_r_section_add(i: discord.Interaction, roster: str, title: app_commands.Range[str, 1, 100],
                            place: Optional[app_commands.Range[int, 1, 15]] = None):
    def m(r):
        if len(r["sections"]) >= MAX_SECTIONS:
            raise RosterError(f"Максимум секций в списке: {MAX_SECTIONS}.")
        if find_section(r, title):
            raise RosterError("Секция с таким названием уже есть.")
        sec = {"id": f"s{r['next_section']}", "title": title.strip(), "entries": []}
        r["next_section"] += 1
        if place:
            r["sections"].insert(place - 1, sec)
        else:
            r["sections"].append(sec)
        return f"✅ Секция «{sec['title']}» добавлена."
    await roster_flow(i, roster, "edit", m)


async def cmd_r_section_rename(i: discord.Interaction, roster: str, section: str,
                               new_title: app_commands.Range[str, 1, 100]):
    def m(r):
        sec = find_section(r, section)
        if not sec:
            raise RosterError("Секция не найдена. Выберите её из подсказок.")
        other = find_section(r, new_title)
        if other and other is not sec:
            raise RosterError("Секция с таким названием уже есть.")
        old, sec["title"] = sec["title"], new_title.strip()
        return f"✅ «{old}» → «{sec['title']}»."
    await roster_flow(i, roster, "edit", m)


async def cmd_r_section_remove(i: discord.Interaction, roster: str, section: str, force: bool = False):
    def m(r):
        sec = find_section(r, section)
        if not sec:
            raise RosterError("Секция не найдена. Выберите её из подсказок.")
        if sec["entries"] and not force:
            raise RosterError(f"В секции «{sec['title']}» {len(sec['entries'])} записей. "
                              "Чтобы удалить вместе с ними, укажите `force: True`.")
        r["sections"].remove(sec)
        return f"✅ Секция «{sec['title']}» удалена."
    await roster_flow(i, roster, "edit", m)


@rg.command(name="add", description="Добавить участника в секцию списка")
@app_commands.describe(section="Секция", user="Участник",
                       prefix="Должность перед именем, например «Куратор»",
                       rank="Ранг/число после имени, например «8»",
                       note="Пометка в рамке, например «Стажёр»",
                       place="Место в секции (номер), по умолчанию — в конец")
@app_commands.autocomplete(roster=roster_ac, section=section_ac)
async def cmd_r_add(i: discord.Interaction, roster: str, section: str, user: discord.Member,
                    prefix: Optional[TXT] = None, rank: Optional[TXT] = None, note: Optional[TXT] = None,
                    place: Optional[app_commands.Range[int, 1, 150]] = None):
    def m(r):
        sec = find_section(r, section)
        if not sec:
            raise RosterError("Секция не найдена. Сначала создайте её в `/roster manage`, "
                              "затем выберите секцию из подсказок.")
        exist_sec, _ = find_entry(r, user.id)
        if exist_sec:
            raise RosterError(f"{user.mention} уже в списке (секция «{exist_sec['title']}»). "
                              "Изменить запись: `/roster edit`.")
        if sum(len(x["entries"]) for x in r["sections"]) >= MAX_ENTRIES:
            raise RosterError(f"Максимум записей в списке: {MAX_ENTRIES}.")
        ent = {"user": user.id, "role": _clean(prefix) or "", "rank": _clean(rank) or "", "note": _clean(note) or "",
               "added": int(time.time())}
        if place:
            sec["entries"].insert(place - 1, ent)
        else:
            sec["entries"].append(ent)
        return f"✅ {user.mention} добавлен в «{sec['title']}»."
    await roster_flow(i, roster, "edit", m)


@rg.command(name="edit", description="Изменить запись участника (пустые поля не меняются, «-» очищает)")
@app_commands.describe(user="Участник", section="Перенести в другую секцию",
                       prefix="Должность перед именем («-» — убрать)", rank="Ранг после имени («-» — убрать)",
                       note="Пометка в рамке («-» — убрать)", place="Новое место в секции (номер)")
@app_commands.autocomplete(roster=roster_ac, section=section_ac)
async def cmd_r_edit(i: discord.Interaction, roster: str, user: discord.Member, section: Optional[str] = None,
                     prefix: Optional[TXT] = None, rank: Optional[TXT] = None, note: Optional[TXT] = None,
                     place: Optional[app_commands.Range[int, 1, 150]] = None):
    def m(r):
        cur_sec, ent = find_entry(r, user.id)
        if not ent:
            raise RosterError(f"{user.mention} нет в этом списке. Добавить: `/roster add`.")
        target = cur_sec
        if section:
            target = find_section(r, section)
            if not target:
                raise RosterError("Секция не найдена. Выберите её из подсказок.")
        for field, val in (("role", prefix), ("rank", rank), ("note", note)):
            if val is not None:
                ent[field] = "" if val.strip() == "-" else val.strip()
        if target is not cur_sec or place:  # перенос в другую секцию или смена места
            cur_sec["entries"].remove(ent)
            if place:
                target["entries"].insert(place - 1, ent)
            else:
                target["entries"].append(ent)
        return f"✅ Запись {user.mention} обновлена (секция «{target['title']}»)."
    await roster_flow(i, roster, "edit", m)


@rg.command(name="remove", description="Убрать участника из списка")
@app_commands.autocomplete(roster=roster_ac)
async def cmd_r_remove(i: discord.Interaction, roster: str, user: discord.Member):
    def m(r):
        sec, ent = find_entry(r, user.id)
        if not ent:
            raise RosterError(f"{user.mention} нет в этом списке.")
        sec["entries"].remove(ent)
        return f"✅ {user.mention} убран из «{sec['title']}»."
    await roster_flow(i, roster, "edit", m)


async def cmd_r_publish(i: discord.Interaction, roster: str, channel: Optional[discord.TextChannel] = None,
                        resend: bool = False):
    cfg = bot.store.cfg(i.guild_id)
    key, r = get_roster(cfg, roster)
    if not r:
        return await say(i, "❌ Список не найден. Выберите его из подсказок.", ephemeral=True)
    if not roster_access_ok(i.user, cfg, r, "publish"):
        return await say(i, f"🚫 У вас нет доступа к действию: **{ROSTER_ACTIONS['publish']}**.{freeze_hint(cfg)}",
                                             ephemeral=True)
    await i.response.defer(ephemeral=True)
    try:
        result = await publish_roster(i.guild, cfg, key, channel, resend)
        await audit(i.guild, cfg, i.user.id, "publish", f"[{r['name']}] Список опубликован/обновлён в канале",
                    is_creator(i.user) and not roster_access_ok(i.user, cfg, r, "publish", creator=False))
        await follow(i, result, ephemeral=True)
    except RosterError as e:
        await follow(i, f"❌ {e}", ephemeral=True)
    except discord.Forbidden:
        await follow(i, "❌ У бота нет прав в этом канале (нужны «Просмотр канала», «Отправка сообщений», "
                              "«Встраивание ссылок»).", ephemeral=True)
    except discord.HTTPException as e:
        await follow(i, f"❌ Не удалось отправить: {e}", ephemeral=True)


async def cmd_r_unpublish(i: discord.Interaction, roster: str):
    cfg = bot.store.cfg(i.guild_id)
    key, r = get_roster(cfg, roster)
    if not r:
        return await say(i, "❌ Список не найден.", ephemeral=True)
    if not roster_access_ok(i.user, cfg, r, "publish"):
        return await say(i, f"🚫 У вас нет доступа к действию: **{ROSTER_ACTIONS['publish']}**.{freeze_hint(cfg)}",
                                             ephemeral=True)
    if not r["message_id"]:
        return await say(i, "ℹ️ Список не опубликован.", ephemeral=True)
    await i.response.defer(ephemeral=True)
    try:
        pm = await roster_message(i.guild, r)
        if pm:
            await pm.delete()
    except discord.HTTPException:
        pass
    r["message_id"] = None
    bot.store.save()
    await audit(i.guild, cfg, i.user.id, "publish", f"[{r['name']}] Сообщение списка убрано из канала",
                is_creator(i.user) and not roster_access_ok(i.user, cfg, r, "publish", creator=False))
    await follow(i, "✅ Сообщение убрано. Список сохранён, опубликовать снова: `/roster manage`.", ephemeral=True)


