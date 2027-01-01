# ───────────────────────────── команды настройки (/ann) ─────────────────────────────
FREEZE_OPEN_ANN = {"status", "preview", "resync"}   # просмотр и диагностика — доступны управляющим и при заморозке
ACCESS_LIST_ANN = {"send_collect", "send_announce"}  # проверяются по спискам доступа внутри самих команд
NOT_LOGGED_ANN = FREEZE_OPEN_ANN | ACCESS_LIST_ANN | {"settings"}   # эти команды в журнал не пишутся (access_* пишут подробнее сами)


def ann_decision(user: discord.Member, cfg: dict, name: str, creator: bool = True):
    """Решение о доступе к настройкам: (разрешено, текст отказа). Используется при вызове команды /ann и повторно
    при отправке окон, выборе в меню и подтверждениях, так что заморозка действует и на уже открытые окна."""
    if name in ACCESS_LIST_ANN or privileged(user, cfg, creator):
        return True, ""
    if frozen(cfg):
        who = "создателю бота" + (" и его команде" if team_mode_on() and bot.team_ids else "")
        if cfg["owner_immunity"]:
            who += ", владельцу сервера"
        ok = is_freeze_controller(user, cfg, creator) or (is_manager(user) and name in FREEZE_OPEN_ANN)
        return ok, (f"🔒 Включён режим заморозки: настройки бота доступны только {who} "
                    "и тем, кого добавили командой `/freeze control`.")
    return is_manager(user), "🚫 Команды настройки доступны только участникам с правом «Управление сервером»."


class AnnGroup(app_commands.Group):
    """Команды /ann видны всем, выполняет их тот, кому разрешает ann_decision()."""

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        cfg = bot.store.cfg(interaction.guild_id)
        name = interaction.command.name if interaction.command else ""
        ok, text = ann_decision(interaction.user, cfg, name)
        if not ok:
            await say(interaction, text, ephemeral=True)
            return False
        if name not in NOT_LOGGED_ANN and not name.startswith("access_"):
            override = is_creator(interaction.user) and not ann_decision(interaction.user, cfg, name, False)[0]
            await audit(interaction.guild, cfg, interaction.user.id, "settings", f"Команда `/ann {name}`", override)
        return True


ann = AnnGroup(
    name="ann",
    description="Настройка бота: объявления, сбор данных, права, статус",
    guild_only=True,
)


def tz_offset_label(zone: str) -> str:
    off = datetime.now(ZoneInfo(zone)).utcoffset() or timedelta(0)
    mins = int(off.total_seconds() // 60)
    h, m = divmod(abs(mins), 60)
    return f"UTC{'+' if mins >= 0 else '-'}{h}" + (f":{m:02d}" if m else "")


def server_choices(interaction: discord.Interaction, current: str,
                   allowed=None) -> list[app_commands.Choice[str]]:
    """Список серверов «Название (ID)» для параметра server_id. Создатель бота видит все серверы бота,
    остальные — только текущий: названия чужих серверов не раскрываются."""
    if is_creator(interaction.user):
        guilds = sorted(bot.guilds, key=lambda g: (g.id != interaction.guild_id, g.name.lower()))
    else:
        guilds = [interaction.guild] if interaction.guild else []
    q = current.lower().strip()
    out = []
    for g in guilds:
        if q not in g.name.lower() and q not in str(g.id):
            continue
        if allowed is not None and not allowed(g):
            continue
        tail = f" ({g.id})"
        out.append(app_commands.Choice(name=g.name[:100 - len(tail)] + tail, value=str(g.id)))
        if len(out) >= 25:          # больше Discord не показывает, остальные находятся поиском
            break
    return out


async def server_ac(interaction: discord.Interaction, current: str) -> list[app_commands.Choice[str]]:
    return server_choices(interaction, current)


async def frozen_server_ac(interaction: discord.Interaction, current: str) -> list[app_commands.Choice[str]]:
    return server_choices(interaction, current, lambda g: frozen(bot.store.cfg(g.id)))


def _hex_ok(v: str) -> bool:
    v = v.lstrip("#")
    try:
        return len(v) == 6 and 0 <= int(v, 16) <= 0xFFFFFF
    except ValueError:
        return False


class EmbedModal(discord.ui.Modal, title="Оформление объявления"):
    e_title = discord.ui.TextInput(label="Заголовок", max_length=256, required=False)
    intro = discord.ui.TextInput(label="Вступление", style=discord.TextStyle.paragraph,
                                 max_length=2000, required=False)
    colour = discord.ui.TextInput(label="Цвет полосы (HEX, например #E74C3C)", max_length=7, required=False)
    footer = discord.ui.TextInput(label="Подпись внизу", max_length=200, required=False)
    image = discord.ui.TextInput(label="Ссылка на картинку (необязательно)", max_length=400, required=False)

    def __init__(self, cfg: dict):
        super().__init__()
        self.e_title.default = cfg["embed_title"]
        self.intro.default = cfg["embed_intro"]
        self.colour.default = cfg["embed_colour"]
        self.footer.default = cfg["embed_footer"]
        self.image.default = cfg["embed_image"]

    async def on_submit(self, i: discord.Interaction):
        ok, text = ann_decision(i.user, bot.store.cfg(i.guild_id), "embed")   # заморозка могла включиться за время ввода
        if not ok:
            return await say(i, text, ephemeral=True)
        colour, image = str(self.colour).strip(), str(self.image).strip()
        if colour and not _hex_ok(colour):
            return await say(i, "❌ Цвет должен быть в формате #RRGGBB.", ephemeral=True)
        if image and not image.startswith(("http://", "https://")):
            return await say(i, "❌ Ссылка на картинку должна начинаться с http(s)://", ephemeral=True)
        cfg = bot.store.cfg(i.guild_id)
        cfg["embed_title"] = str(self.e_title).strip()
        cfg["embed_intro"] = str(self.intro).strip()
        cfg["embed_colour"] = ("#" + colour.lstrip("#").upper()) if colour else "#E74C3C"
        cfg["embed_footer"] = str(self.footer).strip()
        cfg["embed_image"] = image or None
        bot.store.save()
        await audit(i.guild, cfg, i.user.id, "settings", "Изменено оформление объявления (`/ann settings`)",
                    is_creator(i.user) and not ann_decision(i.user, cfg, "embed", False)[0])
        await say(i, "✅ Оформление сохранено. Проверьте: `/ann preview`", ephemeral=True)


class RulesModal(discord.ui.Modal, title="Тексты условий"):
    warn1 = discord.ui.TextInput(label="Предупреждение #1", style=discord.TextStyle.paragraph,
                                 max_length=400, required=False)
    warn2 = discord.ui.TextInput(label="Предупреждение #2", style=discord.TextStyle.paragraph,
                                 max_length=400, required=False)
    nopromo = discord.ui.TextInput(label="Без повышения", style=discord.TextStyle.paragraph,
                                   max_length=400, required=False)

    def __init__(self, cfg: dict):
        super().__init__()
        self.warn1.default = cfg["rules"]["warn1"]
        self.warn2.default = cfg["rules"]["warn2"]
        self.nopromo.default = cfg["rules"]["nopromo"]

    async def on_submit(self, i: discord.Interaction):
        cfg = bot.store.cfg(i.guild_id)
        ok, text = ann_decision(i.user, cfg, "rules")
        if not ok:
            return await say(i, text, ephemeral=True)
        cfg["rules"] = {"warn1": str(self.warn1).strip(), "warn2": str(self.warn2).strip(),
                        "nopromo": str(self.nopromo).strip()}
        bot.store.save()
        await audit(i.guild, cfg, i.user.id, "settings", "Изменены тексты условий (`/ann settings`)",
                    is_creator(i.user) and not ann_decision(i.user, cfg, "rules", False)[0])
        await say(i, "✅ Тексты сохранены. Проверьте: `/ann preview`", ephemeral=True)


@ann.command(name="settings", description="Настройки объявлений: каналы, расписание, вид, пинги и доступы")
async def cmd_ann_settings(i: discord.Interaction):
    await open_setup(i, "channels")


@ann.command(name="status", description="Все настройки, права доступа и текущее состояние")
async def cmd_status(i: discord.Interaction):
    await say(i, embed=build_status(bot.store.cfg(i.guild_id), i.guild_id), ephemeral=True)


@ann.command(name="preview", description="Показать объявление с текущими данными (только вам)")
async def cmd_preview(i: discord.Interaction):
    cfg = bot.store.cfg(i.guild_id)
    await say(i, **announcement_message(cfg, cfg["state"], i.guild), ephemeral=True,
                                  allowed_mentions=discord.AllowedMentions.none())


async def move_collect(guild: discord.Guild, cfg: dict, old_dt: datetime, new_dt: datetime) -> bool:
    """Переносит открытый сбор на другую дату, чтобы внесённые данные не пропали."""
    st = cfg["state"]
    if not st or st.get("closed") or st.get("key") != old_dt.isoformat():
        return False
    st.update(key=new_dt.isoformat(), announce_ts=int(new_dt.timestamp()), reminded=False)
    if st.get("tax"):
        st.update(tax_lists(guild, cfg, new_dt.date().isoformat()), tax=new_dt.date().isoformat())
    bot.store.save()
    try:
        ch = guild.get_channel(st["channel_id"])
        if ch:
            await ch.get_partial_message(st["message_id"]).edit(embed=build_embed(st), view=CollectView(st))
    except discord.HTTPException:
        log.warning("Не удалось обновить сообщение сбора (guild %s)", guild.id)
    return True


@ann.command(name="skip", description="Пропустить ближайшее объявление, не меняя расписание")
@app_commands.describe(cancel="Да — отменить пропуск")
async def cmd_skip(i: discord.Interaction, cancel: bool = False):
    cfg = bot.store.cfg(i.guild_id)
    nxt = next_announce(cfg)
    active = bool(cfg["skip"]) and cfg["skip"] >= datetime.now(ZoneInfo(cfg["tz"])).date().isoformat()
    if cancel:
        if not active or cfg["skip"] != nxt.date().isoformat() and cfg["last_announce"] != nxt.isoformat():
            return await say(i, "ℹ️ Отменять нечего: пропуск не назначен.", ephemeral=True)
        day = datetime.fromisoformat(cfg["skip"]).date()
        skipped = ann_at(cfg, day)
        cfg["skip"] = None
        bot.store.save()
        await i.response.defer(ephemeral=True)
        await move_collect(i.guild, cfg, ann_at(cfg, day + timedelta(days=7)), skipped)
        return await follow(i, f"✅ Пропуск отменён, объявление <t:{int(skipped.timestamp())}:F> выйдет.",
                                     ephemeral=True)
    target = nxt
    if cfg["last_announce"] == nxt.isoformat():          # ближайшее уже отправлено досрочно
        target = ann_at(cfg, nxt.date() + timedelta(days=7))
    if active and cfg["skip"] == target.date().isoformat():
        return await say(i, "ℹ️ Это объявление уже пропускается. Отменить: `/ann skip cancel:True`.",
                                             ephemeral=True)
    after = ann_at(cfg, target.date() + timedelta(days=7))
    cfg["skip"] = target.date().isoformat()
    bot.store.save()
    await i.response.defer(ephemeral=True)
    moved = await move_collect(i.guild, cfg, target, after)
    await follow(i, 
        f"⏭ Объявление <t:{int(target.timestamp())}:F> пропущено. Следующее: <t:{int(after.timestamp())}:F>."
        + ("\nВнесённые данные перенесены на следующее объявление." if moved else ""), ephemeral=True)


# ───────────────────────────── досрочная отправка, панель, диагностика ─────────────────────────────
@ann.command(name="send_collect", description="Досрочно отправить сообщение сбора информации")
@app_commands.describe(force="Создать заново, даже если сбор уже начат")
async def cmd_send_collect(i: discord.Interaction, force: bool = False):
    cfg = bot.store.cfg(i.guild_id)
    if not has_access(i.user, cfg, "send_collect"):
        return await say(i, deny_text("send_collect", cfg), ephemeral=True)
    await i.response.defer(ephemeral=True)
    await follow(i, await do_send_collect(i.guild, cfg, force, i.user), ephemeral=True)


@ann.command(name="send_announce", description="Досрочно отправить объявление")
async def cmd_send_announce(i: discord.Interaction):
    cfg = bot.store.cfg(i.guild_id)
    if not has_access(i.user, cfg, "send_announce"):
        return await say(i, deny_text("send_announce", cfg), ephemeral=True)
    await i.response.defer(ephemeral=True)
    await follow(i, await do_send_announce(i.guild, cfg, i.user), ephemeral=True)


@ann.command(name="panel", description="Опубликовать панель с кнопками досрочной отправки")
@app_commands.describe(channel="Канал для панели (по умолчанию — текущий)")
async def cmd_panel(i: discord.Interaction, channel: Optional[discord.TextChannel] = None):
    ch = channel or i.channel
    e = discord.Embed(
        title="🎛 Панель досрочной отправки",
        description=("📋 **Отправить сбор информации** — создаёт сообщение для внесения списков.\n"
                     "📣 **Отправить объявление** — публикует объявление прямо сейчас (с подтверждением).\n"
                     "💸 **Мои штрафы** — ваш профиль штрафов (виден только вам, доступен всем).\n"
                     "📖 Справка по всем командам: `/help`.\n\n"
                     "Кнопки отправки работают только у тех, кому выдан доступ."),
        colour=discord.Colour.blurple())
    try:
        await ch.send(embed=polish(e, i.guild_id), view=PanelView())
    except discord.HTTPException as ex:
        return await say(i, f"❌ Не удалось отправить панель: {ex}", ephemeral=True)
    await say(i, f"✅ Панель опубликована в {ch.mention}", ephemeral=True)


@ann.command(name="resync", description="Диагностика: обновить команды бота на сервере и показать, что зарегистрировано")
@app_commands.describe(clear_global="Удалить глобальные копии команд (нужно, если команды показываются дважды)",
                       server_id="Сервер из списка (другой сервер — только создатель бота)",
                       all_servers="Обновить команды сразу на всех серверах (только создатель бота)")
@app_commands.autocomplete(server_id=server_ac)
async def cmd_resync(i: discord.Interaction, clear_global: bool = False, server_id: Optional[str] = None,
                     all_servers: bool = False):
    await i.response.defer(ephemeral=True)
    if all_servers:
        if not is_creator(i.user):
            return await follow(i, "🚫 Обновить команды на всех серверах может только создатель бота.", ephemeral=True)
        if server_id:
            return await follow(i, "❌ Выберите что-то одно: `server_id` или `all_servers`.", ephemeral=True)
        return await resync_all(i, clear_global)
    guild, remote = i.guild, False
    if server_id and server_id.strip() != str(i.guild_id):
        if not is_creator(i.user):
            return await follow(i, "🚫 Обновить команды на другом сервере по ID может только создатель бота"
                                         + (" и его команда." if team_mode_on() and bot.team_ids else "."), ephemeral=True)
        if not server_id.strip().isdigit():
            return await follow(i, "❌ Выберите сервер из списка (или впишите его ID цифрами).", ephemeral=True)
        guild, remote = bot.get_guild(int(server_id.strip())), True
        if guild is None:
            return await follow(i, "❌ Бот не состоит на сервере с таким ID.", ephemeral=True)

    def describe(cmds) -> str:
        parts = []
        for c in cmds:
            if getattr(c, "type", None) in (discord.AppCommandType.user, discord.AppCommandType.message):
                parts.append(f"Меню по правой кнопке: **{c.name}**")
                continue
            subs = [o.name for o in getattr(c, "options", []) if isinstance(o, app_commands.AppCommandGroup)]
            if subs:      # саму группу Discord ссылкой не делает, только полные команды
                links = " · ".join(cmd_mention(f"{c.name} {x}", i.guild_id) for x in subs)
                parts.append(f"**{c.name.capitalize()}** ({len(subs)})\n{links}")
            else:
                parts.append(cmd_mention(c.name, i.guild_id))
        return "\n\n".join(parts) or "—"

    lines = [f"Версия бота: **{BOT_VERSION}**" + (f" · сервер: **{guild.name}** (`{guild.id}`)" if remote else "")]
    try:
        bot.tree.copy_global_to(guild=guild)
        synced = await bot.tree.sync(guild=guild)
        bot.guild_cmd_ids[guild.id] = {c.name: c.id for c in synced}
        lines.append(f"✅ Команды на сервере «{guild.name}» обновлены:\n{describe(synced)}")
        if remote:
            await audit(guild, bot.store.cfg(guild.id), i.user.id, "settings",
                        "Принудительная синхронизация команд по ID сервера (`/ann resync`)", True)
    except discord.HTTPException as e:
        lines.append(f"❌ Не удалось обновить команды на сервере «{guild.name}»: {e}\n"
                     "Скорее всего, бот приглашён на него без scope `applications.commands`. "
                     "Пригласите бота заново (раздел 3 README).")
    try:
        glob = await bot.tree.fetch_commands()
        lines.append(f"Глобальные команды: {', '.join('/' + c.name for c in glob) or 'нет'}")
    except discord.HTTPException as e:
        lines.append(f"Не удалось получить глобальные команды: {e}")
    if clear_global:
        try:
            await bot.http.bulk_upsert_global_commands(bot.application_id, [])
            lines.append("🧹 Глобальные команды удалены. На других серверах команды пропадут до их `/ann resync`.")
        except discord.HTTPException as e:
            lines.append(f"❌ Не удалось удалить глобальные команды: {e}")
    else:
        lines.append("Если команды теперь показываются дважды, выполните `/ann resync clear_global:True`.")
    pages, page = [], ""
    for block in "\n\n".join(lines).split("\n\n"):
        if page and len(page) + len(block) > 3800:
            pages.append(page)
            page = ""
        page = f"{page}\n\n{block}" if page else block
    for text in pages + [page]:
        await follow(i, text, ephemeral=True)


async def resync_all(i: discord.Interaction, clear_global: bool):
    done, failed = [], []
    for guild in list(bot.guilds):
        if await bot.sync_guild(guild):
            done.append(guild.name)
            await audit(guild, bot.store.cfg(guild.id), i.user.id, "settings",
                        "Синхронизация команд на всех серверах (`/ann resync`)", guild.id != i.guild_id)
        else:
            failed.append(f"{guild.name} (`{guild.id}`)")
    text = f"✅ Команды обновлены на серверах: **{len(done)}** из {len(done) + len(failed)}."
    if failed:
        text += ("\n\n❌ Не получилось:\n" + "\n".join(f"▸ {x}" for x in failed)[:2500]
                 + "\nСкорее всего, бот приглашён туда без scope `applications.commands`.")
    if clear_global and failed:
        text += "\n\n⚠️ Глобальные команды не удалял, чтобы эти серверы не остались без команд."
    elif clear_global:
        try:
            await bot.http.bulk_upsert_global_commands(bot.application_id, [])
            bot.cmd_ids.clear()
            text += "\n\n🧹 Глобальные копии удалены: дублей больше нет."
        except discord.HTTPException as e:
            text += f"\n\n❌ Не удалось удалить глобальные команды: {e}"
    await follow(i, text, ephemeral=True)


