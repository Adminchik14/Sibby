# ───────────────────────────── цвета и баннеры (/style) ─────────────────────────────
STYLE_NAMES = {"success": "Успех", "error": "Отказ и ошибка", "warning": "Предупреждение", "info": "Обычное сообщение",
               "tax": "Налог", "fines": "Штрафы", "family": "Семья",
               "ideas": "Предложения"}
STYLE_SECTIONS = ("tax", "fines", "family", "ideas")     # разделы, у которых может быть баннер


def style_colour(guild_id: Optional[int], kind: str, default: discord.Colour) -> discord.Colour:
    value = bot.store.cfg(guild_id)["style"]["colours"].get(kind) if guild_id else None
    return discord.Colour(int(value, 16)) if value else default


def style_section(embed: discord.Embed, guild_id: Optional[int], kind: str, recolour: bool = True) -> discord.Embed:
    """Оформление раздела. recolour=False — цвет несёт смысл (статус), меняется только баннер."""
    if not guild_id:
        return embed
    if recolour:
        embed.colour = style_colour(guild_id, kind, embed.colour)
    url = bot.store.cfg(guild_id)["style"]["banners"].get(kind)
    if url:
        embed.set_image(url=url)
    return embed


# ───────────────────────────── предложения (/suggest) ─────────────────────────────
IDEA_STATUS = {"new": ("🆕", "Новое", discord.Colour.blurple()),
               "work": ("🛠", "В работе", discord.Colour.from_rgb(250, 166, 26)),
               "ok": ("✅", "Принято", discord.Colour.from_rgb(67, 181, 129)),
               "no": ("✖️", "Отклонено", discord.Colour.from_rgb(237, 66, 69))}
IDEA_BUTTONS = {"work": ("В работу", "🛠", discord.ButtonStyle.primary),
                "ok": ("Принять", "✅", discord.ButtonStyle.success),
                "no": ("Отклонить", "✖️", discord.ButtonStyle.danger),
                "reply": ("Ответить", "💬", discord.ButtonStyle.secondary)}
IDEA_MAX_FILES = 5
IDEA_MAX_CLOSED = 300


def idea_ok(member: discord.Member, cfg: dict) -> bool:
    if privileged(member, cfg):
        return True
    explicit = in_access(member, cfg["ideas"]["access"])
    if frozen(cfg):
        return explicit
    return member.guild_permissions.administrator or explicit


def idea_deny(cfg: dict) -> str:
    return f"🚫 У вас нет доступа к рассмотрению предложений.{freeze_hint(cfg)}"


def idea_wait(cfg: dict, uid: int) -> int:
    """Сколько секунд осталось до следующего предложения."""
    last = max((x["ts"] for x in cfg["ideas"]["items"].values() if x["user"] == uid), default=0)
    return max(0, int(last + cfg["ideas"]["cooldown"] * 60 - time.time()))


def idea_embed(cfg: dict, gid: int, n, x: dict) -> discord.Embed:
    emoji, name, colour = IDEA_STATUS[x["status"]]
    e = discord.Embed(title=f"💡 Предложение №{n} · {x['title']}"[:256], description=x["text"][:4000],
                      colour=style_colour(gid, "ideas", colour) if x["status"] == "new" else colour)
    e.add_field(name="👤 Автор", value="🕶 Анонимно" if x["anonymous"] else f"<@{x['user']}>")
    e.add_field(name="📌 Статус", value=f"{emoji} {name}")
    e.add_field(name="🗓 Отправлено", value=f"<t:{x['ts']}:R>")
    if x["link"]:
        e.add_field(name="🔗 Ссылка", value=x["link"], inline=False)
    for a in x["answers"][-3:]:
        e.add_field(name="💬 Ответ", value=f"<@{a['by']}>: {a['text'] or name}"[:1024], inline=False)
    return style_section(e, gid, "ideas", recolour=False)


def idea_view(n, status: str) -> discord.ui.View:
    view = discord.ui.View(timeout=None)
    for act in (("work", "ok", "no", "reply") if status in ("new", "work") else ("reply",)):
        if not (act == "work" and status == "work"):
            view.add_item(IdeaButton(act, int(n)))
    return view


async def idea_files(attachments: list, limit: int) -> list:
    """Скачивает вложения. Бросает ValueError, если бот не сможет переслать их одним сообщением."""
    if sum(a.size for a in attachments) > limit:
        raise ValueError(f"Файлы больше {limit // (1024 * 1024)} МБ в сумме: бот не сможет их переслать. "
                         "Для большого видео укажите ссылку.")
    return [await a.to_file(spoiler=a.is_spoiler()) for a in attachments]


class IdeaModal(discord.ui.Modal):
    def __init__(self, anonymous: bool):
        super().__init__(title="Анонимное предложение" if anonymous else "Новое предложение")
        self.anonymous = anonymous
        ui = discord.ui
        self.subject = ui.Label(text="Тема", component=ui.TextInput(max_length=100))
        self.body = ui.Label(text="Что предлагаете", component=ui.TextInput(
            style=discord.TextStyle.paragraph, max_length=3000))
        self.files = ui.Label(text="Файлы", description="Фото, видео или другие файлы, до 5 штук",
                              component=ui.FileUpload(required=False, min_values=0, max_values=IDEA_MAX_FILES))
        self.link = ui.Label(text="Ссылка", description="Например, на большое видео",
                             component=ui.TextInput(required=False, max_length=400))
        for x in (self.subject, self.body, self.files, self.link):
            self.add_item(x)

    async def on_submit(self, i: discord.Interaction):
        cfg = bot.store.cfg(i.guild_id)
        data = cfg["ideas"]
        ch = i.guild.get_channel(data["channel"] or 0)
        link = self.link.component.value.strip()
        error = None
        if ch is None:
            error = "ℹ️ Приём предложений пока не настроен."
        elif self.anonymous and not data["anonymous"]:
            error = "🚫 Анонимные предложения отключены."
        elif idea_wait(cfg, i.user.id):
            error = f"⏳ Следующее предложение можно отправить через {idea_wait(cfg, i.user.id) // 60 + 1} мин."
        elif link and not re.fullmatch(r"https?://\S+", link):
            error = "❌ Ссылка должна начинаться с `http://` или `https://`."
        if error:
            return await say(i, error, ephemeral=True)
        await i.response.defer(ephemeral=True)
        try:
            files = await idea_files(list(self.files.component.values), i.guild.filesize_limit)
        except ValueError as ex:
            return await follow(i, f"❌ {ex}", ephemeral=True)
        except discord.HTTPException:
            return await follow(i, "❌ Не удалось прочитать файлы, попробуйте ещё раз.", ephemeral=True)
        n = data["next_id"]
        data["next_id"] += 1
        x = {"user": i.user.id, "anonymous": self.anonymous, "title": self.subject.component.value,
             "text": self.body.component.value, "link": link, "status": "new", "ts": int(time.time()), "answers": []}
        data["items"][str(n)] = x          # сразу, чтобы пауза действовала на параллельные отправки
        try:
            msg = await ch.send(embed=idea_embed(cfg, i.guild_id, n, x), files=files, view=idea_view(n, "new"),
                                allowed_mentions=discord.AllowedMentions.none())
        except discord.HTTPException as ex:
            del data["items"][str(n)]
            return await follow(i, f"❌ Не удалось отправить: {ex}", ephemeral=True)
        x.update(channel_id=ch.id, message_id=msg.id)
        closed = [k for k, v in data["items"].items() if v["status"] in ("ok", "no")]
        for k in closed[:-IDEA_MAX_CLOSED]:
            del data["items"][k]
        bot.store.save()
        await follow(i, f"✅ Предложение №{n} отправлено. Ответ придёт вам в личные сообщения.", ephemeral=True)


class IdeaAnswerModal(discord.ui.Modal):
    def __init__(self, act: str, n: int):
        super().__init__(title=f"{IDEA_BUTTONS[act][0]}: №{n}")
        self.act, self.n = act, n
        ui = discord.ui
        self.body = ui.Label(text="Ответ автору", component=ui.TextInput(
            style=discord.TextStyle.paragraph, required=act in ("no", "reply"), max_length=900))
        self.files = ui.Label(text="Файлы к ответу", component=ui.FileUpload(
            required=False, min_values=0, max_values=IDEA_MAX_FILES))
        self.add_item(self.body)
        self.add_item(self.files)

    async def on_submit(self, i: discord.Interaction):
        cfg = bot.store.cfg(i.guild_id)
        x = cfg["ideas"]["items"].get(str(self.n))
        if (error := idea_check(i, cfg, x, self.act)):
            return await say(i, error, ephemeral=True)
        await i.response.defer(ephemeral=True)
        text = self.body.component.value.strip()
        attachments = list(self.files.component.values)
        try:
            files = await idea_files(attachments, i.guild.filesize_limit)
        except (ValueError, discord.HTTPException) as ex:
            return await follow(i, f"❌ {ex}", ephemeral=True)
        if (error := idea_check(i, cfg, x, self.act)):     # пока качали файлы, решение мог принять другой
            return await follow(i, error, ephemeral=True)
        if self.act != "reply":
            x["status"] = self.act
        x["answers"].append({"by": i.user.id, "text": text, "ts": int(time.time())})
        bot.store.save()
        emoji, name, colour = IDEA_STATUS[x["status"]]
        note = discord.Embed(title=f"{emoji} Ответ на предложение №{self.n}", colour=colour,
                             description=f"**{x['title']}**\n\n{text or 'Статус изменён.'}")
        note.add_field(name="📌 Статус", value=name)
        note.set_footer(text=f"Сервер «{i.guild.name}»")
        sent = False
        member = await resolve_member(i.guild, x["user"])
        if member:
            try:
                await member.send(embed=note, files=files)
                sent = True
            except discord.HTTPException:
                pass
        try:
            ch = i.guild.get_channel(x["channel_id"])
            if ch:
                await ch.get_partial_message(x["message_id"]).edit(
                    embed=idea_embed(cfg, i.guild_id, self.n, x), view=idea_view(self.n, x["status"]))
        except discord.HTTPException:
            log.warning("Не удалось обновить предложение №%s (guild %s)", self.n, i.guild.id)
        await audit(i.guild, cfg, i.user.id, "ideas", f"Предложение №{self.n}: {IDEA_BUTTONS[self.act][0].lower()}")
        await follow(i, "✅ Ответ доставлен в личные сообщения." if sent else
                     "⚠️ Ответ сохранён, но личные сообщения автора закрыты. Он увидит его в `/suggest my`."
                     + (" Файлы не доставлены." if attachments else ""), ephemeral=True)


def idea_check(i: discord.Interaction, cfg: dict, x: Optional[dict], act: str) -> Optional[str]:
    if not idea_ok(i.user, cfg):
        return idea_deny(cfg)
    if not x:
        return "ℹ️ Предложение не найдено."
    if act != "reply" and x["status"] in ("ok", "no"):
        return "ℹ️ Решение по этому предложению уже принято."
    if x["user"] == i.user.id and not privileged(i.user, cfg):
        return "🚫 Своё предложение рассматривать нельзя."
    return None


class IdeaButton(discord.ui.DynamicItem[discord.ui.Button], template=r"idea:(?P<act>work|ok|no|reply):(?P<n>\d+)"):
    def __init__(self, act: str, n: int):
        label, emoji, style = IDEA_BUTTONS[act]
        super().__init__(discord.ui.Button(label=label, emoji=emoji, style=style, custom_id=f"idea:{act}:{n}"))
        self.act, self.n = act, n

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match, /):
        return cls(match["act"], int(match["n"]))

    async def callback(self, i: discord.Interaction):
        cfg = bot.store.cfg(i.guild_id)
        if (error := idea_check(i, cfg, cfg["ideas"]["items"].get(str(self.n)), self.act)):
            return await say(i, error, ephemeral=True)
        await i.response.send_modal(IdeaAnswerModal(self.act, self.n))


async def idea_open(i: discord.Interaction, anonymous: bool = False):
    cfg = bot.store.cfg(i.guild_id)
    if not cfg["ideas"]["channel"]:
        return await say(i, "ℹ️ Приём предложений пока не настроен.", ephemeral=True)
    if anonymous and not cfg["ideas"]["anonymous"]:
        return await say(i, "🚫 Анонимные предложения отключены.", ephemeral=True)
    if (left := idea_wait(cfg, i.user.id)):
        return await say(i, f"⏳ Следующее предложение можно отправить через {left // 60 + 1} мин.", ephemeral=True)
    if not HAS_FILE_UPLOAD:
        return await say(i, "❌ На хостинге старая версия discord.py, нужна 2.6 или новее.", ephemeral=True)
    await i.response.send_modal(IdeaModal(anonymous))


class IdeaOpenButton(discord.ui.DynamicItem[discord.ui.Button], template=r"ideaopen"):
    def __init__(self):
        super().__init__(discord.ui.Button(label="Предложить идею", emoji="💡",
                                           style=discord.ButtonStyle.success, custom_id="ideaopen"))

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match, /):
        return cls()

    async def callback(self, i: discord.Interaction):
        await idea_open(i)


ig = app_commands.Group(name="suggest", description="Предложения: отправка, рассмотрение, ответы", guild_only=True)


@ig.command(name="new", description="Отправить предложение (можно с файлами)")
@app_commands.describe(anonymous="Скрыть ваше имя от рассматривающих")
async def cmd_idea_new(i: discord.Interaction, anonymous: bool = False):
    await idea_open(i, anonymous)


@ig.command(name="my", description="Мои предложения и ответы на них")
async def cmd_idea_my(i: discord.Interaction):
    cfg = bot.store.cfg(i.guild_id)
    mine = [(n, x) for n, x in cfg["ideas"]["items"].items() if x["user"] == i.user.id]
    e = discord.Embed(title="💡 Мои предложения", colour=discord.Colour.blurple(),
                      description=None if mine else f"Пока нет. Отправить: {cmd_mention('suggest new', i.guild_id)}")
    for n, x in mine[-8:][::-1]:
        emoji, name, _ = IDEA_STATUS[x["status"]]
        answer = x["answers"][-1]["text"] if x["answers"] else ""
        e.add_field(name=f"{emoji} №{n} · {x['title']}"[:256],
                    value=f"{name}" + (f"\n💬 {answer[:500]}" if answer else ""), inline=False)
    await say(i, embed=e, ephemeral=True)


@ig.command(name="list", description="Открытые предложения (для рассматривающих)")
async def cmd_idea_list(i: discord.Interaction):
    cfg = bot.store.cfg(i.guild_id)
    if not idea_ok(i.user, cfg):
        return await say(i, idea_deny(cfg), ephemeral=True)
    rows = [f"{IDEA_STATUS[x['status']][0]} [№{n} · {x['title'][:60]}](https://discord.com/channels/{i.guild_id}/"
            f"{x['channel_id']}/{x['message_id']})" for n, x in cfg["ideas"]["items"].items()
            if x["status"] in ("new", "work") and x.get("message_id")]
    text = ""
    for k, row in enumerate(rows):
        if len(text) + len(row) > 3900:
            text += f"…и ещё {len(rows) - k}"
            break
        text += row + "\n"
    await say(i, embed=discord.Embed(title=f"📋 Открытые предложения: {len(rows)}", description=text or "Всё разобрано 🎉",
                                     colour=discord.Colour.blurple()), ephemeral=True)


@ig.command(name="panel", description="Опубликовать карточку с кнопкой «Предложить идею»")
async def cmd_idea_panel(i: discord.Interaction):
    cfg = bot.store.cfg(i.guild_id)
    ok, why = ann_decision(i.user, cfg, "suggest_panel")
    if not ok:
        return await say(i, why, ephemeral=True)
    e = discord.Embed(title="💡 Есть идея?", colour=style_colour(i.guild_id, "ideas", discord.Colour.blurple()),
                      description="Нажмите кнопку, опишите предложение и приложите файлы. "
                                  "Ответ придёт вам в личные сообщения.\n"
                                  f"Анонимно: {cmd_mention('suggest new', i.guild_id)} с параметром `anonymous`."
                      if cfg["ideas"]["anonymous"] else
                      "Нажмите кнопку, опишите предложение и приложите файлы. Ответ придёт вам в личные сообщения.")
    try:
        await i.channel.send(view=boxed(style_section(e, i.guild_id, "ideas", recolour=False), [IdeaOpenButton()]))
    except discord.HTTPException:
        return await say(i, "❌ Не удалось отправить сообщение в этот канал: проверьте права бота.", ephemeral=True)
    await say(i, "✅ Панель опубликована.", ephemeral=True)


@ig.command(name="settings", description="Настройки предложений: панель")
async def cmd_idea_settings(i: discord.Interaction):
    await open_setup(i, "ideas")


