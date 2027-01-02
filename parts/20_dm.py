# ───────────────────────────── личные сообщения ─────────────────────────────
# В ЛС доступны только /summary и /help. Обе команды всегда регистрируются глобально, даже когда серверные
# команды живут копиями на серверах (SYNC_GUILDS, /ann resync clear_global).
DM_NAMES = {"summary", "help"}
SUMMARY_MAX = 10              # серверов в одной сводке
dm_hint_at: dict = {}         # участник -> когда в последний раз отвечали на текстовую команду


def global_payload(full: bool) -> list:
    """Что отправить в глобальные команды. full=False — только то, что нужно в личных сообщениях."""
    out = []
    for command in bot.tree.get_commands():
        data = command.to_dict(bot.tree)
        if command.name == "summary":
            data.update(contexts=[1], integration_types=[0])
        elif command.name == "help":
            data.update(contexts=[0, 1] if full else [1], integration_types=[0])
            if not full:
                data["options"] = []      # в ЛС разделов нет
        elif not full:
            continue
        else:                                     # всё остальное — только на сервере
            data.update(contexts=[0], integration_types=[0])
            data.pop("dm_permission", None)
        out.append(data)
    return out


async def sync_global(full: bool):
    done = await bot.http.bulk_upsert_global_commands(bot.application_id, global_payload(full))
    bot.cmd_ids.clear()
    bot.cmd_ids.update({c["name"]: int(c["id"]) for c in done or []})


def dm_help_embed() -> discord.Embed:
    return discord.Embed(
        title="👋 Что я умею в личных сообщениях", colour=discord.Colour.blurple(),
        description=(f"▸ {cmd_mention('summary')} — ваш налог, штрафы, отпуск и сборы по всем общим серверам\n"
                     f"▸ {cmd_mention('help')} — эта подсказка\n\n"
                     "Остальные команды работают на сервере."))


async def dm_tree_check(i: discord.Interaction) -> bool:
    """Серверная команда, каким-то образом вызванная в ЛС, получает понятный ответ вместо ошибки."""
    if i.guild_id or not i.command or i.command.qualified_name in DM_NAMES:
        return True
    if i.type == discord.InteractionType.application_command:
        await say(i, f"ℹ️ Эта команда работает только на сервере. Здесь есть {cmd_mention('summary')}.",
                  ephemeral=True)
    return False


bot.tree.interaction_check = dm_tree_check


@bot.event
async def on_message(message: discord.Message):
    """Отвечает, если в ЛС пишут команду обычным текстом."""
    if message.guild or message.author.bot:
        return
    text = message.content.strip()
    if not text.startswith("/"):
        return
    uid = message.author.id
    if time.time() - dm_hint_at.get(uid, 0) < 10:
        return
    dm_hint_at[uid] = time.time()
    words = text[1:].lower().split()
    name = words[0] if words else ""
    if name in DM_NAMES:
        note = f"Чтобы команда сработала, выберите её из списка: {cmd_mention(name)}."
    elif name and any(p.split()[0] == name for p in live_paths()):
        note = (f"Команда `/{name}` работает только на сервере. Свои налог, штрафы и сборы можно посмотреть здесь: "
                f"{cmd_mention('summary')}.")
    else:
        note = f"Такой команды я не знаю. Здесь доступны {cmd_mention('summary')} и {cmd_mention('help')}."
    try:
        await message.channel.send(embed=card(f"ℹ️ {note}"))
    except discord.HTTPException:
        pass


def guild_summary(guild: discord.Guild, cfg: dict, uid: int) -> tuple:
    """(embed, вид или None). Только данные самого участника."""
    e = discord.Embed(title=f"🏠 {guild.name}"[:256], colour=discord.Colour.blurple())
    if guild.icon:
        e.set_thumbnail(url=guild.icon.url)
    view = None
    t = cfg["tax"]
    if t["enabled"] and (str(uid) in t["members"] or uid in tax_payers(guild, cfg)):
        e.add_field(name="💰 Налог", value=tax_status(cfg, uid)[:1024], inline=False)
        view = discord.ui.View(timeout=None)
        view.add_item(TaxDMButton(guild.id))
    due = [f for f in user_fines(cfg, uid) if f["status"] == "active"]
    waiting = sum(1 for f in user_fines(cfg, uid) if f["status"] in ("pending", "payment", "appeal"))
    if due or waiting:
        lines = []
        if due:
            lines.append(f"К оплате: **{money(cfg, sum(f['amount'] for f in due))}** ({len(due)} шт.)")
            dates = [f["due"] for f in due if f.get("due")]
            if dates:
                lines.append(f"Ближайший срок: <t:{int(min(dates))}:f>")
        if waiting:
            lines.append(f"Ждут решения: {waiting}")
        e.add_field(name="💳 Штрафы", value="\n".join(lines), inline=False)
    if (mine := my_vacation(cfg, uid)):
        e.add_field(name="🌴 Отпуск", inline=False,
                    value=vacation_text(mine[1]) + (" · ждёт решения" if mine[1]["status"] == "pending" else ""))
    events = sorted((ev["start"], ev["title"], uid in ev["reserve"]) for ev in cfg["events"]["items"].values()
                    if ev["status"] == "open" and uid in ev["main"] + ev["reserve"])
    if events:
        e.add_field(name="🎮 Ваши сборы", inline=False, value="\n".join(
            f"▸ {title} — <t:{start}:R>" + (" (резерв)" if reserve else "") for start, title, reserve in events[:5]))
    if not e.fields:
        e.description = "✅ Здесь всё спокойно."
    return e, view


@bot.tree.command(name="summary", description="Моя сводка по всем серверам: налог, штрафы, отпуск и сборы")
@app_commands.dm_only()
async def cmd_summary(i: discord.Interaction):
    await i.response.defer(ephemeral=True)
    found = []
    for guild in sorted(bot.guilds, key=lambda g: g.name.lower()):
        if str(guild.id) not in bot.store.data:
            continue
        if await resolve_member(guild, i.user.id) is None:
            continue
        found.append(guild)
    if not found:
        return await follow(i, "ℹ️ Не нашёл общих серверов, где для вас есть данные.", ephemeral=True)
    for guild in found[:SUMMARY_MAX]:
        embed, view = guild_summary(guild, bot.store.cfg(guild.id), i.user.id)
        extra = {"view": view} if view else {}
        await follow(i, embed=embed, ephemeral=True, **extra)
    if len(found) > SUMMARY_MAX:
        await follow(i, f"ℹ️ Показаны первые {SUMMARY_MAX} серверов из {len(found)}.", ephemeral=True)
