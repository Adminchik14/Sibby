# ───────────────────────────── панель списка составов (/roster manage) ─────────────────────────────
class PanelBase(discord.ui.View):
    """Общее для панелей: только для открывшего, кнопки и перерисовка самой панели."""
    def __init__(self, user_id: int):
        super().__init__(timeout=900)
        self.user_id = user_id

    async def interaction_check(self, i: discord.Interaction) -> bool:
        return i.user.id == self.user_id

    def button(self, row: int, label: str, action, style=discord.ButtonStyle.secondary):
        b = discord.ui.Button(row=row, label=label, style=style)

        async def cb(i):
            await action(i)
        b.callback = cb
        self.add_item(b)

    def select(self, row: int, text: str, options: list, current, action):
        sel = discord.ui.Select(row=row, placeholder=text, options=[
            discord.SelectOption(label=n[:100], value=str(v), default=str(v) == str(current)) for v, n in options[:25]])

        async def cb(i):
            await action(i, sel.values[0])
        sel.callback = cb
        self.add_item(sel)


class RosterPanel(PanelBase):
    def __init__(self, cfg: dict, user_id: int, key: str, mode: str = "main", section: Optional[str] = None,
                 access: str = "edit"):
        super().__init__(user_id)
        self.key, self.mode, self.section, self.access = key, mode, section, access
        r = cfg["rosters"][key]
        getattr(self, f"mode_{mode}")(cfg, r)

    async def show(self, i: discord.Interaction, **change):
        cfg = bot.store.cfg(i.guild_id)
        r = cfg["rosters"].get(self.key)
        state = {"mode": self.mode, "section": self.section, "access": self.access, **change}
        if not r:
            kwargs = {"embed": card("ℹ️ Список удалён.", i.guild_id), "view": None}
        else:
            kwargs = {"embed": roster_panel_embed(i.guild_id, cfg, r),
                      "view": RosterPanel(cfg, self.user_id, self.key, **state)}
        try:
            if i.response.is_done():          # действие уже ответило отдельным сообщением
                await i.followup.edit_message(i.message.id, **kwargs)
            else:
                await i.response.edit_message(**kwargs)
        except discord.HTTPException:
            pass

    def mode_main(self, cfg, r):
        if r["sections"]:
            async def chosen(i, v):
                await self.show(i, section=v)
            self.select(0, "Секция для переименования или удаления",
                        [(x["id"], f"{x['title']} · {len(x['entries'])} чел.") for x in r["sections"]],
                        self.section, chosen)

        async def add_section(i):
            await i.response.send_modal(SectionModal(self, None))

        async def rename(i):
            if not self.section:
                return await say(i, "ℹ️ Сначала выберите секцию в списке.", ephemeral=True)
            await i.response.send_modal(SectionModal(self, self.section))

        async def remove(i):
            sec = find_section(bot.store.cfg(i.guild_id)["rosters"].get(self.key, {"sections": []}), self.section)
            if not sec:
                return await say(i, "ℹ️ Сначала выберите секцию в списке.", ephemeral=True)

            async def do() -> str:
                c = bot.store.cfg(i.guild_id)
                roster = c["rosters"].get(self.key)
                if not roster or not roster_access_ok(i.user, c, roster, "edit"):
                    return "🚫 Нет доступа или список уже удалён."
                await cmd_r_section_remove(i, self.key, sec["id"], True)
                return "Готово."
            if sec["entries"]:
                return await say(i, f"Удалить секцию «{sec['title']}» вместе с записями ({len(sec['entries'])})?",
                                 view=SectionConfirm(self, sec["id"]), ephemeral=True)
            await cmd_r_section_remove(i, self.key, sec["id"], False)
            await self.show(i, section=None)
        self.button(1, "Добавить секцию", add_section, discord.ButtonStyle.success)
        self.button(1, "Переименовать", rename)
        self.button(1, "Удалить секцию", remove, discord.ButtonStyle.danger)

        async def preview(i):
            await cmd_r_preview(i, self.key)

        async def publish(i):
            await self.show(i, mode="publish")

        async def style(i):
            await cmd_r_style(i, self.key)

        async def access(i):
            if (err := manager_only(i)):
                return await say(i, err, ephemeral=True)
            await self.show(i, mode="access")

        async def delete(i):
            await cmd_r_delete(i, self.key)
        self.button(2, "Предпросмотр", preview, discord.ButtonStyle.primary)
        self.button(2, "Публикация", publish, discord.ButtonStyle.primary)
        self.button(2, "Оформление", style)
        self.button(2, "Доступ", access)
        self.button(3, "Удалить список", delete, discord.ButtonStyle.danger)

    def mode_publish(self, cfg, r):
        sel = discord.ui.ChannelSelect(row=0, placeholder="Опубликовать в канале…",
                                       channel_types=[discord.ChannelType.text])

        async def cb(i):
            channel = i.guild.get_channel(sel.values[0].id)
            await cmd_r_publish(i, self.key, channel, False)
            await self.show(i)
        sel.callback = cb
        self.add_item(sel)
        if r["message_id"]:
            async def resend(i):
                await cmd_r_publish(i, self.key, None, True)
                await self.show(i)

            async def unpublish(i):
                await cmd_r_unpublish(i, self.key)
                await self.show(i)
            self.button(1, "Отправить заново", resend)
            self.button(1, "Убрать из канала", unpublish, discord.ButtonStyle.danger)
        self.back(2)

    def back(self, row: int):
        async def go(i):
            await self.show(i, mode="main")
        self.button(row, "← Назад", go)

    def mode_access(self, cfg, r):
        options = [(a, label) for a, label in ROSTER_ACTIONS.items()] + [
            ("manage", "Управление списками при заморозке (все списки)")]
        action = self.access
        acc = cfg["freeze"]["roster_manage"] if action == "manage" else r["access"][action]

        async def chosen(i, v):
            await self.show(i, access=v)
        self.select(0, "Действие", options, action, chosen)

        def guild_role(x):
            return discord.SelectDefaultValue(id=x, type=discord.SelectDefaultValueType.role)

        def guild_user(x):
            return discord.SelectDefaultValue(id=x, type=discord.SelectDefaultValueType.user)
        for row, key, cls, make, text in ((1, "roles", discord.ui.RoleSelect, guild_role, "Роли с доступом"),
                                          (2, "users", discord.ui.UserSelect, guild_user, "Участники с доступом")):
            sel = cls(row=row, placeholder=text, min_values=0, max_values=25, disabled=len(acc[key]) > 25,
                      default_values=[make(x) for x in acc[key][:25]])

            async def cb(i, sel=sel, key=key):
                if (err := manager_only(i)):
                    return await say(i, err, ephemeral=True)
                c = bot.store.cfg(i.guild_id)
                roster = c["rosters"].get(self.key)
                if not roster:
                    return await self.show(i)
                target = c["freeze"]["roster_manage"] if action == "manage" else roster["access"][action]
                target[key] = [x.id for x in sel.values]
                bot.store.save()
                await self.show(i)
                await audit(i.guild, c, i.user.id, "access",
                            f"[{roster['name']}] доступ «{dict(options)[action]}» изменён: {format_access(target)}",
                            is_creator(i.user) and not can_manage_rosters(i.user, c, creator=False))
            sel.callback = cb
            self.add_item(sel)
        self.back(3)


class SectionConfirm(PanelBase):
    def __init__(self, panel: RosterPanel, section: str):
        super().__init__(panel.user_id)
        self.used = False

        async def yes(i):
            if self.used:
                return await i.response.defer()
            self.used = True
            await cmd_r_section_remove(i, panel.key, section, True)      # права проверяются внутри
        self.button(0, "Да, удалить", yes, discord.ButtonStyle.danger)


class SectionModal(discord.ui.Modal):
    def __init__(self, panel: RosterPanel, section: Optional[str]):
        super().__init__(title="Переименовать секцию" if section else "Новая секция")
        self.panel, self.section = panel, section
        self.name = discord.ui.TextInput(label="Название", max_length=100)
        self.add_item(self.name)

    async def on_submit(self, i: discord.Interaction):
        if not self.name.value.strip():
            return await say(i, "❌ Название не может быть пустым.", ephemeral=True)
        if self.section:
            await cmd_r_section_rename(i, self.panel.key, self.section, self.name.value)
        else:
            await cmd_r_section_add(i, self.panel.key, self.name.value, None)


def roster_panel_embed(gid: int, cfg: dict, r: dict) -> discord.Embed:
    secs = "\n".join(f"▸ {x['title']} — {len(x['entries'])} чел." for x in r["sections"]) or "Секций пока нет."
    e = discord.Embed(title=f"📚 Список · {r['name']}"[:256], description=secs[:4096],
                      colour=discord.Colour.from_rgb(88, 101, 242))
    e.add_field(name="Публикация", inline=False, value=(f"[Сообщение]({roster_link(gid, r)}) в <#{r['channel_id']}>"
                                                       if r["message_id"] else "не опубликован"))
    for a, label in ROSTER_ACTIONS.items():
        e.add_field(name=f"🔐 {label}", value=format_access(r["access"][a])[:1024], inline=False)
    return e


@rg.command(name="manage", description="Панель списка: секции, публикация, оформление, доступ, удаление")
@app_commands.describe(roster="Список")
@app_commands.autocomplete(roster=roster_ac)
async def cmd_r_manage(i: discord.Interaction, roster: str):
    cfg = bot.store.cfg(i.guild_id)
    key, r = get_roster(cfg, roster)
    if not r:
        return await say(i, "❌ Список не найден. Выберите его из подсказок.", ephemeral=True)
    if not (roster_can_view(i.user, cfg, r) or can_manage_rosters(i.user, cfg)):
        return await say(i, "🚫 У вас нет доступа к этому списку.", ephemeral=True)
    await say(i, embed=roster_panel_embed(i.guild_id, cfg, r), view=RosterPanel(cfg, i.user.id, key),
              ephemeral=True, allowed_mentions=discord.AllowedMentions.none())


# ───────────────────────────── панель создателя (/creator) ─────────────────────────────
CREATOR_PAGES = {"main": "🤖 О боте и права", "presence": "🎮 Статус бота", "servers": "🌐 Серверы",
                 "backup": "💾 Копии данных"}
CREATOR_DENY = "🚫 Эта панель доступна только создателю бота и его команде (если режим команды включён)."


def creator_embed(page: str, server: int) -> discord.Embed:
    if page == "main":
        cfg = bot.store.cfg(server)
        rows = [("Версия", BOT_VERSION), ("Серверов", str(len(bot.guilds))),
                ("Режим команды", "включён" if team_mode_on() else "выключен"),
                ("Иммунитет владельца здесь", "включён" if cfg["owner_immunity"] else "выключен")]
    elif page == "presence":
        p = get_presence()
        rows = [("Статус", PRESENCE_STATUSES[p["status"]]), ("Тип", PRESENCE_TYPES[p["type"]]),
                ("Смена", f"каждые {p['interval']} с")] + [(f"Текст {n}", t) for n, t in enumerate(p["texts"], 1)]
    elif page == "servers":
        g = bot.get_guild(server)
        cfg = bot.store.cfg(server)
        rows = [("Выбран", g.name if g else str(server)), ("Заморозка", "включена" if frozen(cfg) else "выключена"),
                ("Иммунитет владельца", "включён" if cfg["owner_immunity"] else "выключен")]
    else:
        rows = [("Копии", "настроены" if backup_enabled() else "не настроены"),
                ("Часовой пояс дат", backup_zone()),
                ("Последнее сохранение", f"<t:{backup_state['at']}:R>" if backup_state["at"] else "ещё не было")]
        if backup_state["error"]:
            rows.append(("Ошибка", backup_state["error"]))
    return discord.Embed(title=f"🧭 Управление · {CREATOR_PAGES[page]}", colour=discord.Colour.from_rgb(88, 101, 242),
                         description="\n".join(f"▸ **{n}:** {v}" for n, v in rows))


class CreatorPanel(PanelBase):
    def __init__(self, user_id: int, server: int, page: str = "main", versions: Optional[list] = None):
        super().__init__(user_id)
        self.server, self.page, self.versions = server, page, versions or []

        async def go(i, v):
            await self.show(i, page=v)
        self.select(0, "Раздел", list(CREATOR_PAGES.items()), page, go)
        getattr(self, f"page_{page}")()

    async def interaction_check(self, i: discord.Interaction) -> bool:
        if i.user.id == self.user_id and is_creator(i.user):
            return True
        await say(i, CREATOR_DENY, ephemeral=True)
        return False

    async def show(self, i: discord.Interaction, page: Optional[str] = None, server: Optional[int] = None):
        page, server = page or self.page, server or self.server
        versions = self.versions
        if page == "backup" and backup_enabled() and not versions:
            if not i.response.is_done():
                await i.response.defer()
            versions = await version_ac(i, "")
        kwargs = {"embed": creator_embed(page, server),
                  "view": CreatorPanel(self.user_id, server, page, versions)}
        try:
            if i.response.is_done():
                await i.followup.edit_message(i.message.id, **kwargs)
            else:
                await i.response.edit_message(**kwargs)
        except discord.HTTPException:
            pass

    def act(self, row: int, label: str, command, *args, style=discord.ButtonStyle.secondary, refresh: bool = True):
        async def run(i):
            await command(i, *args)
            if refresh:
                await self.show(i)
        self.button(row, label, run, style)

    def modal(self, row: int, label: str, make):
        async def run(i):
            await i.response.send_modal(make())
        self.button(row, label, run, discord.ButtonStyle.primary)

    def page_main(self):
        cfg = bot.store.cfg(self.server)
        self.act(1, "Подробнее о боте", cmd_c_info, refresh=False)
        self.act(1, "Приветствие", cmd_c_welcome, refresh=False)
        self.act(2, f"Режим команды: {'выключить' if team_mode_on() else 'включить'}", cmd_c_team, not team_mode_on())
        self.act(2, f"Иммунитет владельца: {'выключить' if cfg['owner_immunity'] else 'включить'}",
                 cmd_c_immunity, not cfg["owner_immunity"], str(self.server))

    def page_presence(self):
        p = get_presence()

        async def status(i, v):
            await cmd_c_presence_state(i, app_commands.Choice(name=PRESENCE_STATUSES[v], value=v))
            await self.show(i)
        self.select(1, "Статус", list(PRESENCE_STATUSES.items()), p["status"], status)
        if p["texts"]:
            async def remove(i, v):
                await cmd_c_presence_remove(i, int(v))
                await self.show(i)
            self.select(2, "Удалить один текст…", [(n, f"{n}. {t}") for n, t in enumerate(p["texts"], 1)], None, remove)
        waits = sorted({30, 60, 120, 300, 900, 3600, p["interval"]})

        async def interval(i, v):
            await cmd_c_presence_interval(i, int(v))
            await self.show(i)
        self.select(3, "Интервал", [(x, f"менять каждые {x} с") for x in waits], p["interval"], interval)
        self.modal(4, "Задать заново", lambda: PresenceModal(self, replace=True))
        self.modal(4, "Добавить текст", lambda: PresenceModal(self, replace=False))
        self.act(4, "Переменные", cmd_c_presence_vars, refresh=False)
        self.act(4, "Убрать всё", cmd_c_presence_clear, style=discord.ButtonStyle.danger)

    def page_servers(self):
        guilds = sorted(bot.guilds, key=lambda g: (g.id != self.server, g.name.lower()))[:25]

        async def chosen(i, v):
            await self.show(i, server=int(v))
        if guilds:
            self.select(1, "Сервер", [(g.id, f"{g.name} ({g.id})") for g in guilds], self.server, chosen)
        sid = str(self.server)
        self.act(2, "Все серверы", cmd_c_servers, refresh=False)
        self.act(2, "Проверить права здесь", cmd_c_health, sid, refresh=False)
        self.act(2, "Проверить везде", cmd_c_health, None, refresh=False)
        immunity = bot.store.cfg(self.server)["owner_immunity"]
        self.act(3, f"Иммунитет: {'выключить' if immunity else 'включить'}", cmd_c_immunity, not immunity, sid)
        self.act(3, "Снять заморозку", cmd_c_unfreeze, sid, style=discord.ButtonStyle.danger)

    def page_backup(self):
        zones = [("UTC", "UTC")] + [(z, f"{label} ({tz_offset_label(z)})") for label, z in TZ_POPULAR if z != "UTC"]

        async def zone(i, v):
            if not is_creator(i.user):
                return await say(i, CREATOR_DENY, ephemeral=True)
            bot.store.glob["backup_tz"] = v
            bot.store.save()
            self.versions = []              # названия копий нужно составить заново
            await self.show(i)
        self.select(3, "Часовой пояс дат копий", zones, backup_zone(), zone)
        self.act(1, "Сохранить сейчас", cmd_c_backup, style=discord.ButtonStyle.success)
        if self.versions:
            async def restore(i, v):
                await cmd_c_restore(i, v)          # спросит подтверждение
            self.select(2, "Восстановить из копии…", [(c.value, c.name) for c in self.versions], None, restore)


class PresenceModal(discord.ui.Modal):
    def __init__(self, panel: CreatorPanel, replace: bool):
        super().__init__(title="Статус бота" if replace else "Ещё один текст")
        self.panel, self.replace = panel, replace
        ui = discord.ui
        self.text = ui.Label(text="Текст (можно переменные)", component=ui.TextInput(max_length=128))
        self.add_item(self.text)
        if replace:
            p = get_presence()
            self.kind = ui.Label(text="Тип активности", component=ui.Select(options=[
                discord.SelectOption(label=n, value=k, default=k == p["type"]) for k, n in PRESENCE_TYPES.items()]))
            self.url = ui.Label(text="Ссылка для «Стримит»", component=ui.TextInput(required=False, max_length=200))
            self.add_item(self.kind)
            self.add_item(self.url)

    async def on_submit(self, i: discord.Interaction):
        if not is_creator(i.user):
            return await say(i, CREATOR_DENY, ephemeral=True)
        text = self.text.component.value.strip()
        if not text:
            return await say(i, "❌ Текст не может быть пустым.", ephemeral=True)
        if self.replace:
            kind = self.kind.component.values[0]
            await cmd_c_presence_set(i, app_commands.Choice(name=PRESENCE_TYPES[kind], value=kind), text, None,
                                     self.url.component.value.strip() or None)
        else:
            await cmd_c_presence_add(i, text)


@bot.tree.command(name="creator", description="Панель создателя бота: статус, серверы, права, копии")
@app_commands.guild_only()
async def cmd_creator(i: discord.Interaction):
    if not is_creator(i.user):
        return await say(i, CREATOR_DENY, ephemeral=True)
    await say(i, embed=creator_embed("main", i.guild_id), view=CreatorPanel(i.user.id, i.guild_id), ephemeral=True,
              allowed_mentions=discord.AllowedMentions.none())


