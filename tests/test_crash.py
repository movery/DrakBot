"""Tests for Crash: the pure engine, the db layer, and whole rounds driven by a
fake clock (no Discord connection; Discord objects are light stand-ins)."""
import asyncio
import os
import random
import sqlite3
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

import crash_engine as ce
import db
import cogs.crash as crash_cog

GUILD = 1
ALICE, BOB, CAROL = 100, 200, 300


class DbCase:
    def _db_setup(self):
        fd, self._path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        self._orig_path = db.DB_PATH
        db.DB_PATH = self._path
        db.init_db()

    def _db_teardown(self):
        db.DB_PATH = self._orig_path
        os.remove(self._path)

    def bets(self):
        conn = db.get_connection()
        try:
            return {r["user_id"]: (r["status"], r["payout"]) for r in
                    conn.execute("SELECT user_id, status, payout FROM crash_bets")}
        finally:
            conn.close()

    def round_status(self, round_id):
        conn = db.get_connection()
        try:
            return conn.execute("SELECT status FROM crash_rounds WHERE id=?",
                                (round_id,)).fetchone()[0]
        finally:
            conn.close()


# --- engine --------------------------------------------------------------------
class EngineTests(unittest.TestCase):
    def test_instant_crash_share(self):
        # Anything below 1.01x rounds down to 1.00x: u < 1 - 0.97/1.01 (~3.96%).
        self.assertEqual(ce.crash_point_from_uniform(0.0), 100)
        self.assertEqual(ce.crash_point_from_uniform(0.039), 100)
        self.assertEqual(ce.crash_point_from_uniform(0.041), 101)

    def test_crash_point_monotonic_and_capped(self):
        points = [ce.crash_point_from_uniform(i / 1000) for i in range(1000)]
        self.assertEqual(points, sorted(points))
        self.assertEqual(ce.crash_point_from_uniform(0.999999), ce.MAX_X100)

    def test_distribution_matches_house_edge(self):
        n = 200_000
        points = [ce.crash_point_from_uniform((i + 0.5) / n) for i in range(n)]
        for target, expected in ((200, 0.485), (500, 0.194), (1000, 0.097)):
            share = sum(p >= target for p in points) / n
            self.assertAlmostEqual(share, expected, delta=0.002)
        # expected return of "always cash out at 2x" is ~97%
        ev = sum(2 if p > 200 else 0 for p in points) / n
        self.assertAlmostEqual(ev, 0.97, delta=0.01)

    def test_rng_draw_in_range(self):
        rng = random.Random(7)
        for _ in range(1000):
            self.assertTrue(100 <= ce.crash_point_x100(rng) <= ce.MAX_X100)

    def test_multiplier_curve(self):
        self.assertEqual(ce.multiplier_x100(0), 100)
        values = [ce.multiplier_x100(t / 10) for t in range(0, 600)]
        self.assertEqual(values, sorted(values))
        self.assertEqual(ce.multiplier_x100(1000), ce.MAX_X100)
        for x100 in (101, 150, 237, 1000, 5000, ce.MAX_X100):
            self.assertGreaterEqual(ce.multiplier_x100(ce.seconds_to(x100)), x100)

    def test_payout_and_format(self):
        self.assertEqual(ce.payout(10, 237), 23)
        self.assertEqual(ce.payout(5, 101), 5)
        self.assertEqual(ce.fmt(237), "2.37x")
        self.assertEqual(ce.fmt(10000), "100.00x")
        self.assertEqual(ce.fmt(105), "1.05x")


# --- db --------------------------------------------------------------------------
class CrashDbTests(DbCase, unittest.TestCase):
    def setUp(self):
        self._db_setup()
        db.add_bullets(GUILD, ALICE, 100, "alice")
        self.rid = db.create_crash_round(GUILD, 9, 250)

    def tearDown(self):
        self._db_teardown()

    def test_place_bet_takes_bullets(self):
        self.assertIsNotNone(db.place_crash_bet(self.rid, GUILD, ALICE, "alice", 30))
        self.assertEqual(db.get_bullets(GUILD, ALICE), 70)

    def test_cannot_overspend(self):
        self.assertIsNone(db.place_crash_bet(self.rid, GUILD, ALICE, "alice", 101))
        self.assertIsNone(db.place_crash_bet(self.rid, GUILD, BOB, "bob", 5))  # no row
        self.assertEqual(db.get_bullets(GUILD, ALICE), 100)
        self.assertEqual(self.bets(), {})

    def test_duplicate_bet_rolls_back(self):
        db.place_crash_bet(self.rid, GUILD, ALICE, "alice", 10)
        with self.assertRaises(sqlite3.IntegrityError):
            db.place_crash_bet(self.rid, GUILD, ALICE, "alice", 10)
        self.assertEqual(db.get_bullets(GUILD, ALICE), 90)

    def test_cash_out_pays_once(self):
        bid = db.place_crash_bet(self.rid, GUILD, ALICE, "alice", 10)
        self.assertEqual(db.cash_out_crash_bet(bid, 237), 23)
        self.assertIsNone(db.cash_out_crash_bet(bid, 500))
        self.assertEqual(db.get_bullets(GUILD, ALICE), 113)

    def test_finish_marks_riders_lost(self):
        db.add_bullets(GUILD, BOB, 100, "bob")
        a = db.place_crash_bet(self.rid, GUILD, ALICE, "alice", 10)
        db.place_crash_bet(self.rid, GUILD, BOB, "bob", 20)
        db.cash_out_crash_bet(a, 200)
        db.finish_crash_round(self.rid)
        self.assertEqual(self.bets(), {ALICE: ("cashed", 20), BOB: ("lost", 0)})
        self.assertEqual(self.round_status(self.rid), "finished")
        self.assertEqual(db.recover_crash_rounds(), [])  # nothing left to refund

    def test_refund_and_recover(self):
        db.add_bullets(GUILD, BOB, 100, "bob")
        a = db.place_crash_bet(self.rid, GUILD, ALICE, "alice", 10)
        db.place_crash_bet(self.rid, GUILD, BOB, "bob", 20)
        db.cash_out_crash_bet(a, 150)  # alice already paid 15
        refunded = db.recover_crash_rounds()
        self.assertEqual([r["user_id"] for r in refunded], [BOB])
        self.assertEqual(db.get_bullets(GUILD, ALICE), 105)
        self.assertEqual(db.get_bullets(GUILD, BOB), 100)
        self.assertEqual(self.round_status(self.rid), "refunded")
        self.assertEqual(db.recover_crash_rounds(), [])
        self.assertEqual(db.get_bullets(GUILD, BOB), 100)

    def test_leaderboard(self):
        db.add_bullets(GUILD, BOB, 100, "bob")
        a = db.place_crash_bet(self.rid, GUILD, ALICE, "alice", 10)
        db.place_crash_bet(self.rid, GUILD, BOB, "bob", 20)
        db.cash_out_crash_bet(a, 300)
        db.finish_crash_round(self.rid)
        r2 = db.create_crash_round(GUILD, 9, 100)
        db.place_crash_bet(r2, GUILD, ALICE, "alice", 5)
        db.finish_crash_round(r2)
        r3 = db.create_crash_round(GUILD, 9, 400)  # still active: excluded
        db.place_crash_bet(r3, GUILD, BOB, "bob", 50)
        board = db.crash_leaderboard(GUILD)
        self.assertEqual([r["user_id"] for r in board], [ALICE, BOB])
        alice, bob = board
        self.assertEqual((alice["net"], alice["wagered"], alice["wins"], alice["losses"],
                          alice["best_x100"]), (15, 15, 1, 1, 300))
        self.assertEqual((bob["net"], bob["wagered"], bob["wins"], bob["losses"],
                          bob["best_x100"]), (-20, 20, 0, 1, None))

    def test_leaderboard_format(self):
        out = crash_cog._format_leaderboard([("alice", 15, 15, 1, 1, 300), ("bob", -20, 20, 0, 1, None)])
        lines = out.split("\n")
        self.assertIn("+15", lines[0])
        self.assertIn("best 3.00x", lines[0])
        self.assertIn("best -", lines[1])


# --- whole rounds ------------------------------------------------------------------
def player(uid, name):
    return SimpleNamespace(id=uid, name=name, mention=f"@{name}", display_name=name)


class RoundTests(DbCase, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self._db_setup()
        for uid, name in ((ALICE, "alice"), (BOB, "bob"), (CAROL, "carol")):
            db.add_bullets(GUILD, uid, 100, name)
        self.cog = crash_cog.CrashCog()
        self.now = 1000.0
        self.cog.clock = lambda: self.now

        self.launch = asyncio.Event()  # holds the betting window open until a test is ready

        async def fake_sleep(seconds):
            if seconds == crash_cog.JOIN_WINDOW:
                await self.launch.wait()
            self.now += seconds
            await asyncio.sleep(0)
        self.cog.sleep = fake_sleep
        self.message = SimpleNamespace(edit=mock.AsyncMock())

    def tearDown(self):
        self._db_teardown()

    def interaction(self, user, send_error=None):
        return SimpleNamespace(
            guild_id=GUILD, channel_id=9, user=user,
            response=SimpleNamespace(send_message=mock.AsyncMock(side_effect=send_error)),
            original_response=mock.AsyncMock(return_value=self.message),
        )

    async def start(self, crash_x100, user, amount=10, auto=None, send_error=None):
        with mock.patch.object(crash_cog, "roll_crash_point", return_value=crash_x100):
            await self.cog.crash.callback(self.cog, self.interaction(user, send_error), amount, auto)
        return self.cog._rounds.get(GUILD)

    async def fly(self, rnd):
        self.launch.set()
        await rnd.task

    async def join(self, user, amount=10, auto=None):
        inter = self.interaction(user)
        await self.cog.crash.callback(self.cog, inter, amount, auto)
        return inter.response.send_message.call_args

    async def test_full_round_autos_and_losers(self):
        rnd = await self.start(250, player(ALICE, "alice"))
        await self.join(player(BOB, "bob"), 20, auto=2.0)     # reaches 2.00x: paid 40
        await self.join(player(CAROL, "carol"), 10, auto=3.0)  # crash at 2.50x: lost
        await self.fly(rnd)
        self.assertEqual(self.bets(), {ALICE: ("lost", 0), BOB: ("cashed", 40), CAROL: ("lost", 0)})
        self.assertEqual(db.get_bullets(GUILD, ALICE), 90)
        self.assertEqual(db.get_bullets(GUILD, BOB), 120)
        self.assertEqual(db.get_bullets(GUILD, CAROL), 90)
        self.assertEqual(self.round_status(rnd.round_id), "finished")
        self.assertNotIn(GUILD, self.cog._rounds)
        final = self.message.edit.call_args.kwargs
        self.assertIn("Crashed at 2.50x", final["content"])
        self.assertIsNone(final["view"])

    async def test_manual_cash_out_timing(self):
        rnd = await self.start(300, player(ALICE, "alice"))
        rnd.task.cancel()  # drive the round by hand instead
        with self.assertRaises(asyncio.CancelledError):
            await rnd.task
        # cancelling refunded everything; start a fresh round without its task
        rid = db.create_crash_round(GUILD, 9, 300)
        rnd = crash_cog.CrashRound(self.cog, GUILD, rid, 300, 10)
        self.assertIsNone(rnd.add_bet(player(ALICE, "alice"), 10, None))
        self.assertIsNone(rnd.add_bet(player(BOB, "bob"), 10, None))
        self.assertEqual(rnd.add_bet(player(BOB, "bob"), 10, None), "You're already in this round.")
        self.assertEqual(rnd.cash_out(ALICE), "The rocket hasn't launched yet.")
        rnd.phase, rnd.start = "flying", self.now - ce.seconds_to(150)
        self.assertIsNone(rnd.cash_out(ALICE))
        self.assertEqual(rnd.cash_out(ALICE), "You've already cashed out.")
        self.assertEqual(rnd.cash_out(CAROL), "You're not in this round.")
        self.now += 30  # well past 3.00x
        self.assertEqual(rnd.cash_out(BOB), "Too late, it crashed! 💥")
        rnd.finish()
        self.assertEqual(self.bets()[ALICE], ("cashed", 15))
        self.assertEqual(self.bets()[BOB], ("lost", 0))
        self.assertEqual(rnd.add_bet(player(CAROL, "carol"), 10, None), "Betting has closed for this round.")

    async def test_instant_crash(self):
        rnd = await self.start(100, player(ALICE, "alice"), auto=1.01)
        await self.fly(rnd)
        self.assertEqual(self.bets(), {ALICE: ("lost", 0)})

    async def test_cap_pays_everyone_aboard(self):
        rnd = await self.start(ce.MAX_X100, player(ALICE, "alice"), 10)
        await self.join(player(BOB, "bob"), 10, auto=50.0)
        await self.join(player(CAROL, "carol"), 10, auto=100.0)
        await self.fly(rnd)
        self.assertEqual(self.bets(), {ALICE: ("cashed", 1000), BOB: ("cashed", 500),
                                       CAROL: ("cashed", 1000)})
        self.assertIn("hit **100.00x**", self.message.edit.call_args.kwargs["content"])

    async def test_join_after_launch_rejected(self):
        rnd = await self.start(500, player(ALICE, "alice"))
        rnd.phase = "flying"
        call = await self.join(player(BOB, "bob"))
        self.assertIn("already in the air", call.args[0])
        self.assertEqual(db.get_bullets(GUILD, BOB), 100)
        rnd.phase = "betting"
        await self.fly(rnd)

    async def test_starter_cannot_afford(self):
        rnd = await self.start(500, player(ALICE, "alice"), amount=500)
        self.assertIsNone(rnd)
        self.assertEqual(db.get_bullets(GUILD, ALICE), 100)
        self.assertEqual(self.round_status(1), "refunded")

    async def test_minimum_bet(self):
        self.assertIsNone(await self.start(500, player(ALICE, "alice"), amount=4))
        self.assertEqual(db.get_bullets(GUILD, ALICE), 100)

    async def test_start_send_failure_refunds(self):
        with self.assertRaises(asyncio.TimeoutError):
            await self.start(500, player(ALICE, "alice"), send_error=asyncio.TimeoutError())
        self.assertNotIn(GUILD, self.cog._rounds)
        self.assertEqual(db.get_bullets(GUILD, ALICE), 100)
        self.assertEqual(self.bets(), {ALICE: ("refunded", 10)})

    async def test_cancel_mid_flight_refunds_riders_only(self):
        blocker = asyncio.Event()

        async def blocked_sleep(seconds):
            await blocker.wait()
        self.cog.sleep = blocked_sleep
        rnd = await self.start(900, player(ALICE, "alice"))
        await self.join(player(BOB, "bob"), 20)
        await asyncio.sleep(0)  # let the task reach its (blocked) sleep
        rnd.phase, rnd.start = "flying", self.now - ce.seconds_to(200)
        self.assertIsNone(rnd.cash_out(ALICE))  # alice banks 20
        await self.cog.cog_unload()
        with self.assertRaises(asyncio.CancelledError):
            await rnd.task
        self.assertEqual(self.bets(), {ALICE: ("cashed", 20), BOB: ("refunded", 20)})
        self.assertEqual(db.get_bullets(GUILD, ALICE), 110)
        self.assertEqual(db.get_bullets(GUILD, BOB), 100)
        self.assertNotIn(GUILD, self.cog._rounds)

    async def test_failed_message_edits_do_not_stop_round(self):
        self.message.edit.side_effect = RuntimeError("discord down")
        rnd = await self.start(180, player(ALICE, "alice"), auto=1.5)
        await self.fly(rnd)
        self.assertEqual(self.bets(), {ALICE: ("cashed", 15)})


if __name__ == "__main__":
    unittest.main()
