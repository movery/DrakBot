"""Crash: a shared round where a multiplier climbs until it crashes.

Players join during a short betting window. After launch the multiplier rises
in one message that updates every couple of seconds; anyone who presses
**Cash out** before the crash is paid bet x multiplier, everyone else loses
their bet. The crash point is fixed (and stored) when the round is created.

Bullets are taken when a bet is placed and every bet is recorded in the DB as
'active' until it settles, so a crash, cancel or restart refunds instead of
losing bullets (see db.recover_crash_rounds).
"""
import asyncio
import logging
import random
import time
from dataclasses import dataclass

import discord
from discord import app_commands
from discord.ext import commands

import crash_engine as ce
import db

log = logging.getLogger(__name__)

MIN_BET = 5
JOIN_WINDOW = 20   # seconds of betting before launch
TICK = 1.5         # seconds between message updates while flying
EDIT_TIMEOUT = 5   # give up on one slow message edit rather than stall the round

_rng = random.SystemRandom()


def roll_crash_point() -> int:
    return ce.crash_point_x100(_rng)


@dataclass
class Bet:
    bet_id: int
    user: object  # discord.Member (anything with .id, .name, .mention)
    amount: int
    auto_x100: int | None
    status: str = "active"  # active -> cashed | lost | refunded
    cashout_x100: int | None = None
    payout: int = 0


class CrashRound:
    def __init__(self, cog: "CrashCog", guild_id: int, round_id: int,
                 crash_x100: int, join_amount: int):
        self.cog = cog
        self.guild_id = guild_id
        self.round_id = round_id
        self.crash_x100 = crash_x100
        self.join_amount = join_amount  # the starter's bet; the Join button uses it
        self.phase = "betting"  # betting -> flying -> done
        self.bets: dict[int, Bet] = {}
        self.launch_at = time.time() + JOIN_WINDOW
        self.start: float | None = None
        self.message: discord.Message | None = None
        self.view: "CrashView | None" = None
        self.task: asyncio.Task | None = None

    # --- state ---------------------------------------------------------------
    @property
    def capped(self) -> bool:
        """The rocket reaches the cap instead of crashing."""
        return self.crash_x100 >= ce.MAX_X100

    def current_x100(self) -> int:
        if self.start is None:
            return 100
        return ce.multiplier_x100(self.cog.clock() - self.start)

    def _reaches(self, x100: int) -> bool:
        return x100 < self.crash_x100 or (self.capped and x100 <= ce.MAX_X100)

    def add_bet(self, user, amount: int, auto_x100: int | None) -> str | None:
        """Place a bet. Returns an error message, or None on success."""
        if self.phase != "betting":
            return "Betting has closed for this round."
        if user.id in self.bets:
            return "You're already in this round."
        bet_id = db.place_crash_bet(self.round_id, self.guild_id, user.id, user.name,
                                    amount, auto_x100)
        if bet_id is None:
            return "You don't have enough bullets."
        self.bets[user.id] = Bet(bet_id, user, amount, auto_x100)
        log.info("crash round %d: %s (%d) bet %d%s", self.round_id, user.name, user.id,
                 amount, f" (auto {ce.fmt(auto_x100)})" if auto_x100 else "")
        return None

    def _cash(self, bet: Bet, x100: int):
        paid = db.cash_out_crash_bet(bet.bet_id, x100)
        if paid is None:  # already settled in the DB
            return
        bet.status, bet.cashout_x100, bet.payout = "cashed", x100, paid
        log.info("crash round %d: %s (%d) cashed out at %s for %d",
                 self.round_id, bet.user.name, bet.user.id, ce.fmt(x100), paid)

    def cash_out(self, user_id: int) -> str | None:
        """Cash a player out now. Returns an error message, or None on success."""
        bet = self.bets.get(user_id)
        if bet is None:
            return "You're not in this round."
        if bet.status == "cashed":
            return "You've already cashed out."
        if bet.status != "active":
            return "Your bet is already settled."
        if self.phase == "betting":
            return "The rocket hasn't launched yet."
        if self.phase != "flying":
            return "This round is over."
        x100 = self.current_x100()
        if not self._reaches(x100):
            return "Too late, it crashed! 💥"
        self._cash(bet, min(x100, ce.MAX_X100))
        return None

    def settle_autos(self, upto_x100: int):
        """Pay every auto cash-out whose target the rocket has reached."""
        for bet in self.bets.values():
            if (bet.status == "active" and bet.auto_x100 is not None
                    and bet.auto_x100 <= upto_x100 and self._reaches(bet.auto_x100)):
                self._cash(bet, bet.auto_x100)

    def finish(self):
        """Settle the round at its crash point (or the cap)."""
        self.settle_autos(self.crash_x100)
        if self.capped:
            for bet in self.bets.values():
                if bet.status == "active":
                    self._cash(bet, ce.MAX_X100)
        db.finish_crash_round(self.round_id)
        for bet in self.bets.values():
            if bet.status == "active":
                bet.status = "lost"
        self.phase = "done"
        log.info("crash round %d %s at %s", self.round_id,
                 "reached the cap" if self.capped else "crashed", ce.fmt(self.crash_x100))

    def refund_all(self, reason: str):
        """Give back every bet that hasn't settled (cash-outs already paid stay)."""
        refunded = {row["user_id"] for row in db.refund_crash_round(self.round_id)}
        for bet in self.bets.values():
            if bet.user.id in refunded:
                bet.status = "refunded"
        self.phase = "done"
        log.warning("crash round %d abandoned (%s): refunded %d bet(s)",
                    self.round_id, reason, len(refunded))

    # --- rendering -----------------------------------------------------------
    def _bet_line(self, bet: Bet) -> str:
        who, amt = bet.user.mention, bet.amount
        auto = f" (auto {ce.fmt(bet.auto_x100)})" if bet.auto_x100 else ""
        if bet.status == "cashed":
            return f"💰 {who}: cashed out at **{ce.fmt(bet.cashout_x100)}** (+{bet.payout - amt})"
        if bet.status == "lost":
            return f"💥 {who}: lost {amt}"
        if bet.status == "refunded":
            return f"↩️ {who}: refunded {amt}"
        if self.phase == "flying":
            return f"🎢 {who}: {amt} riding{auto}"
        return f"• {who}: {amt}{auto}"

    def render(self) -> str:
        if self.phase == "betting":
            head = [
                f"🚀 **Crash**: launching <t:{int(self.launch_at)}:R>",
                f"Join for **{self.join_amount}** with the button, or pick your own bet "
                f"with `/crash <amount> [auto_cashout]`.",
            ]
        elif self.phase == "flying":
            head = [f"🚀 **Crash**: **{ce.fmt(self.current_x100())}** 📈",
                    "Press **Cash out** before it crashes!"]
        elif self.capped:
            head = [f"🏁 **Crash**: the rocket hit **{ce.fmt(ce.MAX_X100)}**! "
                    f"Everyone still aboard cashed out there."]
        elif all(b.status == "refunded" for b in self.bets.values()):
            head = ["🚀 **Crash**: round cancelled, all bets refunded."]
        else:
            head = [f"💥 **Crashed at {ce.fmt(self.crash_x100)}**"]
        lines = head + [""] + [self._bet_line(b) for b in self.bets.values()]
        if self.phase == "done":
            lines.append("\nNext round: `/crash <amount>`")
        return "\n".join(lines)

    async def update_message(self):
        if self.message is None:
            return
        view = None if self.phase == "done" else self.view
        try:
            await asyncio.wait_for(self.message.edit(content=self.render(), view=view),
                                   EDIT_TIMEOUT)
        except Exception:
            log.warning("crash round %d: message update failed", self.round_id, exc_info=True)

    # --- lifecycle -----------------------------------------------------------
    def _sync_view(self):
        if self.view is not None:
            self.view.sync()

    async def run(self):
        try:
            await self.cog.sleep(JOIN_WINDOW)
            self.phase = "flying"
            self.start = self.cog.clock()
            self._sync_view()
            while True:
                x100 = self.current_x100()
                if not self._reaches(x100) or x100 >= ce.MAX_X100:
                    break
                self.settle_autos(x100)
                await self.update_message()
                left = ce.seconds_to(min(self.crash_x100, ce.MAX_X100)) - (self.cog.clock() - self.start)
                await self.cog.sleep(max(0.05, min(TICK, left)))
            self.finish()
            self._sync_view()
            await self.update_message()
        except asyncio.CancelledError:
            if self.phase != "done":
                self.refund_all("cancelled")
            raise
        except Exception:
            log.exception("crash round %d failed", self.round_id)
            if self.phase != "done":
                self.refund_all("error")
                await self.update_message()
        finally:
            if self.view is not None:
                self.view.stop()
            if self.cog._rounds.get(self.guild_id) is self:
                del self.cog._rounds[self.guild_id]


class CrashView(discord.ui.View):
    def __init__(self, rnd: CrashRound):
        super().__init__(timeout=None)  # the round's own task drives its lifetime
        self.rnd = rnd
        self.join_button.label = f"Join ({rnd.join_amount})"
        self.sync()

    def sync(self):
        self.join_button.disabled = self.rnd.phase != "betting"
        self.cash_button.disabled = self.rnd.phase != "flying"

    @discord.ui.button(label="Join", style=discord.ButtonStyle.success, emoji="🚀")
    async def join_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        error = self.rnd.add_bet(interaction.user, self.rnd.join_amount, None)
        if error:
            await interaction.response.send_message(error, ephemeral=True)
            return
        await interaction.response.send_message(
            f"You're in for **{self.rnd.join_amount}** bullet(s). 🚀", ephemeral=True)
        await self.rnd.update_message()

    @discord.ui.button(label="Cash out", style=discord.ButtonStyle.danger, emoji="💰")
    async def cash_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        error = self.rnd.cash_out(interaction.user.id)
        if error:
            await interaction.response.send_message(error, ephemeral=True)
            return
        bet = self.rnd.bets[interaction.user.id]
        await interaction.response.send_message(
            f"💰 Cashed out at **{ce.fmt(bet.cashout_x100)}**: paid **{bet.payout}** "
            f"(+{bet.payout - bet.amount}).", ephemeral=True)


def _format_leaderboard(entries: list[tuple[str, int, int, int, int, int | None]]) -> str:
    """Render ranked (name, net, wagered, wins, losses, best_x100) rows."""
    lines = []
    for rank, (name, net, wagered, wins, losses, best) in enumerate(entries, start=1):
        best_txt = ce.fmt(best) if best else "-"
        lines.append(f"{rank:>2}. {name[:15]:<15} net {net:>+6}  wagered {wagered:>6}  "
                     f"({wins}W-{losses}L) best {best_txt}")
    return "\n".join(lines)


class CrashCog(commands.Cog):
    def __init__(self):
        self._rounds: dict[int, CrashRound] = {}  # one round per guild
        self.clock = time.monotonic   # replaced in tests
        self.sleep = asyncio.sleep    # replaced in tests

    async def cog_unload(self):
        for rnd in list(self._rounds.values()):
            if rnd.task is not None:
                rnd.task.cancel()  # the task refunds unsettled bets

    @app_commands.command(name="crash", description="Ride the rocket: cash out before it crashes")
    @app_commands.describe(
        amount=f"Bullets to bet (minimum {MIN_BET})",
        auto_cashout="Optional: cash out automatically at this multiplier, e.g. 2.0",
    )
    @app_commands.guild_only()
    async def crash(self, interaction: discord.Interaction, amount: int,
                    auto_cashout: app_commands.Range[float, 1.01, 100.0] | None = None):
        guild_id = interaction.guild_id
        player = interaction.user

        if amount < MIN_BET:
            await interaction.response.send_message(f"Minimum bet is {MIN_BET} bullets.", ephemeral=True)
            return
        auto_x100 = None
        if auto_cashout is not None:
            auto_x100 = round(auto_cashout * 100)
            if not 101 <= auto_x100 <= ce.MAX_X100:
                await interaction.response.send_message(
                    f"Auto cash-out must be between 1.01x and {ce.fmt(ce.MAX_X100)}.", ephemeral=True)
                return

        rnd = self._rounds.get(guild_id)
        if rnd is not None:  # join the open round
            if rnd.phase != "betting":
                await interaction.response.send_message(
                    "A rocket is already in the air. Wait for the next round.", ephemeral=True)
                return
            error = rnd.add_bet(player, amount, auto_x100)
            if error:
                await interaction.response.send_message(error, ephemeral=True)
                return
            await interaction.response.send_message(
                f"You're in the crash round for **{amount}** bullet(s). 🚀", ephemeral=True)
            await rnd.update_message()
            return

        crash_x100 = roll_crash_point()
        round_id = db.create_crash_round(guild_id, interaction.channel_id, crash_x100)
        rnd = CrashRound(self, guild_id, round_id, crash_x100, amount)
        error = rnd.add_bet(player, amount, auto_x100)
        if error:
            db.refund_crash_round(round_id)  # no bets; just closes the round row
            await interaction.response.send_message(error, ephemeral=True)
            return

        self._rounds[guild_id] = rnd
        rnd.view = CrashView(rnd)
        try:
            await interaction.response.send_message(content=rnd.render(), view=rnd.view)
        except BaseException:
            # The round never reached Discord: refund everyone and close it.
            rnd.refund_all("start failed")
            rnd.view.stop()
            self._rounds.pop(guild_id, None)
            raise
        try:
            rnd.message = await interaction.original_response()
        except Exception:
            log.exception("crash round %d: couldn't fetch the round's message", round_id)
        rnd.task = asyncio.create_task(rnd.run())

    @app_commands.command(name="crash-leaderboard",
                          description="Show crash net bullets and total wagered")
    @app_commands.describe(losers="Show the leaderboard in reverse, biggest losers first (default: false)")
    @app_commands.guild_only()
    async def crash_leaderboard(self, interaction: discord.Interaction, losers: bool = False):
        rows = db.crash_leaderboard(interaction.guild_id)
        if not rows:
            await interaction.response.send_message("No crash rounds have been played yet.")
            return
        if losers:
            rows = list(reversed(rows))
        entries = []
        for row in rows[:10]:
            member = interaction.guild.get_member(row["user_id"])
            name = member.display_name if member else (row["name"] or f"User {row['user_id']}")
            entries.append((name, row["net"], row["wagered"], row["wins"], row["losses"], row["best_x100"]))
        title = "🚀 **Crash Leaderboard (Losers)**" if losers else "🚀 **Crash Leaderboard**"
        await interaction.response.send_message(
            f"{title}: net bullets won/lost and total wagered\n```\n{_format_leaderboard(entries)}\n```")


async def setup(bot: commands.Bot):
    await bot.add_cog(CrashCog())
