# ───────────────────────────── решения по нескольким штрафам ─────────────────────────────
# Выбор из очереди → экран подтверждения → выполнение. Права и статус каждого штрафа проверяются ещё раз
# в момент выполнения, поэтому уже рассмотренные кем-то другим пропускаются.
BULK_MAX = 100
BULK_ACTS = {"pending": ("approve", "reject"), "payment": ("payok", "payno"), "appeal": ("appealok", "appealno")}
BULK_EFFECT = {True: {"pending": "штраф вступит в силу", "payment": "оплата будет подтверждена",
                      "appeal": "⚠️ жалоба принята, штраф будет ОТМЕНЁН"},
               False: {"pending": "штраф будет отклонён", "payment": "оплата отклонена, штраф снова к оплате",
                       "appeal": "жалоба отклонена, штраф остаётся"}}


def bulk_line(cfg: dict, f: dict) -> str:
    emoji, name = FINE_STATUSES[f["status"]]
    return f"**#{f['id']}** <@{f['user']}> · {money(cfg, f['amount'])} · {emoji} {name}"


class BulkView(discord.ui.View):
    """Шаг 1: что решаем."""
    def __init__(self, cfg: dict, viewer: discord.Member, chosen: Optional[list] = None):
        super().__init__(timeout=300)
        self.user_id = viewer.id
        items = queue_items(cfg, viewer)
        self.everything = [f["id"] for f in items][:BULK_MAX]
        self.chosen = chosen or []
        if items:
            sel = discord.ui.Select(row=0, placeholder="Отметьте нужные штрафы", min_values=1,
                                    max_values=len(items[:25]), options=[
                discord.SelectOption(label=f"#{f['id']} · {money(cfg, f['amount'])} · {FINE_STATUSES[f['status']][1]}",
                                     value=str(f["id"]), description=f["reason"][:100] or None,
                                     default=f["id"] in self.chosen) for f in items[:25]])

            async def picked(i):
                self.chosen = [int(v) for v in sel.values]
                await i.response.defer()
            sel.callback = picked
            self.add_item(sel)
        for label, style, ok, everything in (
                ("Одобрить выбранные", discord.ButtonStyle.success, True, False),
                ("Отклонить выбранные", discord.ButtonStyle.danger, False, False),
                (f"Одобрить все ({len(self.everything)})", discord.ButtonStyle.secondary, True, True),
                (f"Отклонить все ({len(self.everything)})", discord.ButtonStyle.secondary, False, True)):
            button = discord.ui.Button(row=2 if everything else 1, label=label, style=style, disabled=not items)

            async def cb(i, ok=ok, everything=everything):
                await self.confirm(i, self.everything if everything else self.chosen, ok)
            button.callback = cb
            self.add_item(button)

    async def interaction_check(self, i: discord.Interaction) -> bool:
        return i.user.id == self.user_id

    async def confirm(self, i: discord.Interaction, ids: list, ok: bool):
        """Шаг 2: показывает, что именно произойдёт."""
        cfg = bot.store.cfg(i.guild_id)
        picked = [f for f in (get_fine(cfg, n) for n in ids)
                  if f and f["status"] in BULK_ACTS and review_ok(i.user, cfg, f)]
        if not picked:
            return await say(i, "ℹ️ Сначала отметьте штрафы в списке.", ephemeral=True)
        lines = [bulk_line(cfg, f) for f in picked[:15]]
        if len(picked) > 15:
            lines.append(f"…и ещё {len(picked) - 15}")
        effects = [f"▸ {FINE_STATUSES[s][1]}: {sum(1 for f in picked if f['status'] == s)} — {BULK_EFFECT[ok][s]}"
                   for s in BULK_ACTS if any(f["status"] == s for f in picked)]
        e = discord.Embed(title=f"❓ {'Одобрить' if ok else 'Отклонить'}: {len(picked)}",
                          colour=discord.Colour.green() if ok else discord.Colour.red(),
                          description="\n".join(lines) + "\n\n**Что произойдёт**\n" + "\n".join(effects))
        e.add_field(name="💵 Общая сумма", value=money(cfg, sum(f["amount"] for f in picked)))
        await redraw(i, embed=e, view=BulkConfirm(self.user_id, {f["id"]: f["status"] for f in picked}, ok))


class BulkConfirm(discord.ui.View):
    """Шаг 3: окончательное подтверждение."""
    def __init__(self, user_id: int, picked: dict, ok: bool):
        super().__init__(timeout=300)
        self.user_id, self.picked, self.ok, self.used = user_id, picked, ok, False
        yes = discord.ui.Button(label=f"Да, {'одобрить' if ok else 'отклонить'} {len(picked)}",
                                style=discord.ButtonStyle.success if ok else discord.ButtonStyle.danger)
        back = discord.ui.Button(label="← Назад", style=discord.ButtonStyle.secondary)
        yes.callback, back.callback = self.yes, self.back
        self.add_item(yes)
        self.add_item(back)

    async def interaction_check(self, i: discord.Interaction) -> bool:
        return i.user.id == self.user_id

    async def back(self, i: discord.Interaction):
        cfg = bot.store.cfg(i.guild_id)
        await redraw(i, content="Отметьте штрафы и выберите действие.",
                     view=BulkView(cfg, i.user, list(self.picked)))

    async def yes(self, i: discord.Interaction):
        if self.used:
            return await i.response.defer()
        if not self.ok:                     # отклонение требует причину, она же общая для всех выбранных
            return await i.response.send_modal(BulkReason(self))
        await self.run(i, "")

    async def run(self, i: discord.Interaction, note: str):
        if self.used:
            return await say(i, "ℹ️ Уже выполняется.", ephemeral=True)
        cfg = bot.store.cfg(i.guild_id)
        if not fines_ok(i.user, cfg, "review"):
            return await say(i, deny_fines(cfg, "review"), ephemeral=True)
        self.used = True
        await i.response.defer(ephemeral=True)
        done, skipped = [], 0
        for number, status in self.picked.items():
            f = get_fine(cfg, number)
            act = BULK_ACTS[status][0 if self.ok else 1]
            if not f or f["status"] != status or check_review(i, cfg, f, act):
                skipped += 1
                continue
            before = copy.deepcopy(f)
            await decide(i.guild, cfg, f, i.user, act, note)
            done.append({"key": str(number), "before": before, "after": copy.deepcopy(fine_state(f))})
            await sync_request(i.guild, cfg, f)
        text = f"{'✅ Одобрено' if self.ok else '✖️ Отклонено'}: **{len(done)}**"
        if skipped:
            text += f"\nПропущено (уже рассмотрены или нет доступа): {skipped}"
        if not done:
            return await follow(i, text, ephemeral=True)
        number = undo_save(cfg, {"kind": "fines_bulk", "by": i.user.id, "items": done})
        await follow(i, text + "\nЕсли ошиблись, всё это можно отменить в течение часа.", view=undo_view(number),
                     ephemeral=True)


class BulkReason(discord.ui.Modal, title="Причина отклонения"):
    reason = discord.ui.TextInput(label="Причина (общая для всех выбранных)", style=discord.TextStyle.paragraph,
                                  max_length=300)

    def __init__(self, confirm: BulkConfirm):
        super().__init__()
        self.confirm_view = confirm

    async def on_submit(self, i: discord.Interaction):
        await self.confirm_view.run(i, self.reason.value.strip())


class BulkButton(discord.ui.DynamicItem[discord.ui.Button], template=r"finebulk"):
    def __init__(self):
        super().__init__(discord.ui.Button(label="Решить несколько", emoji="🗂", style=discord.ButtonStyle.primary,
                                           custom_id="finebulk", row=4))

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match, /):
        return cls()

    async def callback(self, i: discord.Interaction):
        cfg = bot.store.cfg(i.guild_id)
        if not fines_ok(i.user, cfg, "review"):
            return await say(i, deny_fines(cfg, "review"), ephemeral=True)
        if not queue_items(cfg, i.user):
            return await say(i, "ℹ️ В очереди ничего не ждёт вашего решения.", ephemeral=True)
        await say(i, "Отметьте штрафы и выберите действие. Перед выполнением будет подтверждение.",
                  view=BulkView(cfg, i.user), ephemeral=True)
