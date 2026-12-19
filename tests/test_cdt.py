"""Offline tests: synthetic bars for the rules, and a real Hyperliquid snapshot
(BTC, ETH, SOL, HYPE, 5-minute bars 2026-12-01 to 2026-12-18 13:00 UTC) for
the whole flow. Run: python3 -m unittest discover -s tests -v
"""
import contextlib
import datetime
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from decimal import Decimal

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import cdt  # noqa: E402
from cryptotrader import (accounts, alerts, broker, exitplan, ladder, ledger, news, risk, setups,  # noqa: E402
                          sizing, timemachine)
from cryptotrader.core import (DEFAULT_CONFIG, TraderError, floor_size, load_config, parse_time,  # noqa: E402
                               round_px, session_of, ts)

FIX = os.path.join(ROOT, "tests", "fixtures", "hl-2026-12-18")


def T(text):
    return parse_time(text)


def cfg(**kw):
    c = dict(DEFAULT_CONFIG)
    c.update(kw)
    return c


def bars_from(start, closes, highs=None, lows=None, step=300):
    t0 = ts(T(start))
    out = []
    prev = closes[0]
    for i, c in enumerate(closes):
        h = highs[i] if highs else max(prev, c) + 0.1
        lo = lows[i] if lows else min(prev, c) - 0.1
        out.append({"t": t0 + i * step, "o": prev, "h": h, "l": lo, "c": c, "v": 1.0})
        prev = c
    return out


class Core(unittest.TestCase):
    def test_utc_session(self):
        o, e = session_of(T("2026-12-18 13:05"), "00:00")
        self.assertEqual((o, e), (T("2026-12-18 00:00"), T("2026-12-19 00:00")))

    def test_ny_session_follows_daylight_time(self):
        self.assertEqual(session_of(T("2026-12-18 15:00"), "ny")[0], T("2026-12-18 14:30"))
        self.assertEqual(session_of(T("2026-07-15 15:00"), "ny")[0], T("2026-07-15 13:30"))
        self.assertEqual(session_of(T("2026-12-18 10:00"), "ny")[0], T("2026-12-17 14:30"))

    def test_custom_open_before_the_open_is_yesterday(self):
        o, e = session_of(T("2026-12-18 07:59"), "08:00")
        self.assertEqual(o, T("2026-12-17 08:00"))

    def test_hyperliquid_price_rounding(self):
        self.assertEqual(round_px("45071.23", "BTC"), Decimal("45071"))
        self.assertEqual(round_px("1433.257", "ETH"), Decimal("1433.3"))
        self.assertEqual(round_px("55.1455", "SOL"), Decimal("55.146"))
        self.assertEqual(round_px("64.31449", "HYPE"), Decimal("64.314"))
        self.assertEqual(round_px("0.123456789", "HYPE"), Decimal("0.1235"))   # 6 - 2 decimals at most

    def test_size_rounds_down(self):
        self.assertEqual(floor_size("0.0551999", "BTC"), Decimal("0.05519"))
        self.assertEqual(floor_size("12.349", "SOL"), Decimal("12.34"))


class Rules(unittest.TestCase):
    def setUp(self):
        self.c = cfg(or_minutes=15, entry_window_hours=2)
        self.open, self.end = T("2026-12-18 00:00"), T("2026-12-19 00:00")
        # range bars 100 / 101 / 100.5 (highs 101.1), then 101.0, 101.1 (equal, no), 101.3 (yes)
        self.b = bars_from("2026-12-18 00:00", [100, 101, 100.5, 101.0, 101.05, 101.3, 101.4],
                           highs=[100.2, 101.1, 100.9, 101.5, 101.2, 101.4, 101.5],
                           lows=[99.8, 99.9, 100.3, 100.4, 100.9, 101.0, 101.2])

    def ev(self, now, **kw):
        return setups.evaluate(self.b, T(now), self.open, self.end, self.c, **kw)

    def test_orb_forming_then_triggered_on_close_not_wick(self):
        self.assertEqual(self.ev("2026-12-18 00:12")["status"], "forming")
        r = self.ev("2026-12-18 00:21")
        self.assertEqual(r["status"], "waiting")              # 00:15 bar wicked to 101.5 but closed 101.0
        self.assertEqual(r["or_high"], 101.1)
        r = self.ev("2026-12-18 00:31")
        self.assertEqual(r["status"], "triggered")
        self.assertEqual(r["entry"], 101.3)
        self.assertEqual(r["entry_time"], T("2026-12-18 00:30"))

    def test_open_bar_is_not_used(self):
        r = self.ev("2026-12-18 00:29")        # the 00:25 bar closes at 00:30
        self.assertEqual(r["status"], "waiting")

    def test_expired_after_window(self):
        flat = bars_from("2026-12-18 00:00", [100] * 40)
        r = setups.evaluate(flat, T("2026-12-18 03:00"), self.open, self.end, self.c)
        self.assertEqual(r["status"], "expired")

    def test_short_mirror(self):
        b = bars_from("2026-12-18 00:00", [100, 100.2, 99.9, 99.5],
                      lows=[99.8, 99.9, 99.7, 99.4])
        r = setups.evaluate(b, T("2026-12-18 00:21"), self.open, self.end, self.c, direction="short")
        self.assertEqual((r["status"], r["side"]), ("triggered", "short"))

    def test_breakout_needs_a_cross(self):
        b = bars_from("2026-12-18 00:00", [99, 99.5, 100.0, 100.4])
        r = setups.evaluate(b, T("2026-12-18 00:21"), self.open, self.end, self.c, "breakout", level=100.0)
        self.assertEqual(r["entry"], 100.4)          # 100.0 equals the level: not above it
        with self.assertRaises(TraderError):
            setups.evaluate(b, T("2026-12-18 00:21"), self.open, self.end, self.c, "breakout")

    def test_rsi(self):
        up = setups.rsi([float(i) for i in range(30)])
        self.assertEqual(up[-1], 100.0)
        self.assertIsNone(up[13])
        mixed = setups.rsi([10, 11, 10, 11, 10, 11, 10, 11, 10, 11, 10, 11, 10, 11, 10, 11])
        self.assertTrue(40 < mixed[-1] < 60)


class Retest(unittest.TestCase):
    """entry_mode retest: after the breakout a limit at the range high waits for the pullback."""
    # range 00:00-00:15: high 101; 00:15 closes 101.5 (breakout); later bars come back or not
    def bars(self, back):
        closes = [100.5, 100.8, 100.6, 101.5, 101.8, 101.4 if back else 102.0, 101.6, 101.9]
        lows = [100.0, 100.4, 100.3, 100.9, 101.3, 100.95 if back else 101.6, 101.3, 101.5]
        highs = [100.9, 101.0, 100.9, 101.6, 102.0, 101.9, 101.9, 102.1]
        return bars_from("2026-12-18 00:00", closes, highs, lows)

    def ev(self, bars, now, **kw):
        c = cfg(entry_mode="retest", **kw)
        return setups.evaluate(bars, T(now), T("2026-12-18 00:00"), T("2026-12-19 00:00"), c, "orb", "long")

    def test_fills_on_the_pullback(self):
        r = self.ev(self.bars(True), "2026-12-18 00:40")
        self.assertEqual((r["status"], r["entry"], r["trigger_bar"]["t"]), ("triggered", 101.0, ts(T("2026-12-18 00:25"))))
        self.assertEqual(r["breakout_close"], 101.5)

    def test_waits_then_expires(self):
        r = self.ev(self.bars(False), "2026-12-18 00:40")
        self.assertEqual((r["status"], r["entry"]), ("retest", 101.0))
        self.assertEqual(r["retest_until"], T("2026-12-18 01:20"))       # 12 bars after the breakout close
        r = self.ev(self.bars(False), "2026-12-18 00:40", retest_bars=3)
        self.assertEqual(r["status"], "expired")
        self.assertIn("never came back", r["note"])

    def test_breakout_mode_is_unchanged(self):
        r = setups.evaluate(self.bars(True), T("2026-12-18 00:40"), T("2026-12-18 00:00"), T("2026-12-19 00:00"),
                            cfg(), "orb", "long")
        self.assertEqual((r["status"], r["entry"]), ("triggered", 101.5))

    def trade(self, **kw):
        t = {"id": "T1", "mode": "paper", "status": "working", "entry_type": "limit", "coin": "BTC", "side": "buy",
             "size": 1.0, "entry": 101.0, "fill": None, "stop": 100.5, "target": 102.0,
             "flat_by": "2026-12-18T23:55:00Z", "valid_until": "2026-12-18T01:00:00Z",
             "loss_at_stop": 0.5, "margin": 20.0, "opened_at": "2026-12-18T00:16:00Z"}
        t.update(kw)
        return t

    def test_paper_limit_fills_then_walks(self):
        led = {"trades": [self.trade()]}
        b = self.bars(True)
        ev = ledger.mark(led, lambda c, s: b, T("2026-12-18 00:32"), 0)
        t = led["trades"][0]
        self.assertEqual([f["kind"] for _, f in ev], ["filled"])
        self.assertEqual((t["status"], t["fill"], t["opened_at"]), ("open", 101.0, "2026-12-18T00:30:00Z"))
        self.assertEqual(ledger.session_stats(led, T("2026-12-18"), T("2026-12-19"))["open_coins"], ["BTC"])
        ev = ledger.mark(led, lambda c, s: b, T("2026-12-18 00:40"), 0)   # 00:35 bar reaches 102.1
        self.assertEqual([f["kind"] for _, f in ev], ["target"])
        self.assertEqual((t["status"], t["exit_reason"], t["pnl"]), ("closed", "target", 1.0))

    def test_stop_in_the_fill_bar(self):
        b = self.bars(True)
        b[5]["l"] = 100.4                                    # the retest bar also falls through the stop
        led = {"trades": [self.trade()]}
        ledger.mark(led, lambda c, s: b, T("2026-12-18 00:40"), 0)
        t = led["trades"][0]
        self.assertEqual((t["status"], t["exit_reason"], t["pnl"]), ("closed", "stop", -0.5))

    def test_paper_limit_cancelled(self):
        led = {"trades": [self.trade(valid_until="2026-12-18T00:30:00Z")]}
        ev = ledger.mark(led, lambda c, s: self.bars(False), T("2026-12-18 00:40"), 0)
        self.assertEqual([f["kind"] for _, f in ev], ["cancelled"])
        self.assertEqual(led["trades"][0]["status"], "cancelled")
        self.assertEqual(ledger.session_stats(led, T("2026-12-18"), T("2026-12-19"))["trades"], 0)


class Plan(unittest.TestCase):
    def test_or_mid_and_r(self):
        p = exitplan.compute("BTC", "long", 45365, ("or-mid", None), ("r", Decimal(2)), 4.5,
                             or_high=45340, or_low=44802)
        self.assertEqual((p["stop"], p["target"]), (45071.0, 45953.0))
        self.assertEqual(p["reward_risk"], 2.0)
        self.assertLess(p["net_reward_risk"], 2.0)

    def test_short_pct(self):
        p = exitplan.compute("SOL", "short", 55.0, ("pct", Decimal(1)), ("r", Decimal(1)), 4.5)
        self.assertEqual((p["stop"], p["target"]), (55.55, 54.45))

    def test_refuses_wrong_side_and_noise(self):
        with self.assertRaises(TraderError):
            exitplan.compute("ETH", "long", 1400, ("price", Decimal(1401)), ("r", Decimal(1)), 4.5)
        with self.assertRaises(TraderError):
            exitplan.compute("ETH", "long", 1400, ("pct", Decimal("0.01")), ("r", Decimal(1)), 4.5)

    def test_rule_parsing(self):
        self.assertEqual(exitplan.parse_rule("atr", "stop"), ("atr", Decimal("1.5")))
        self.assertEqual(exitplan.parse_rule("1.5R", "target"), ("r", Decimal("1.5")))
        with self.assertRaises(TraderError):
            exitplan.parse_rule("banana", "stop")


PLAN = {"coin": "BTC", "side": "long", "entry": 45365.0, "stop": 45071.0, "target": 45659.0,
        "flat_by": "2026-12-18T23:55:00Z", "reward_risk": 1.0, "net_reward_risk": 0.756,
        "status": "triggered", "setup": "orb", "session_open": "2026-12-18T00:00:00Z",
        "session_end": "2026-12-19T00:00:00Z", "created_at": "2026-12-18T00:27:00Z"}


def led_trade(coin="BTC", status="closed", pnl=0.0, opened="2026-12-18T00:05:00Z", **kw):
    t = {"id": "T", "mode": "paper", "status": status, "coin": coin, "side": "buy", "size": 0.01, "fill": 100.0,
         "stop": 99.0, "target": 101.0, "flat_by": "2026-12-18T23:55:00Z", "loss_at_stop": 1.0, "margin": 1.0,
         "opened_at": opened, "pnl": pnl}
    t.update(kw)
    return t


class SizeRisk(unittest.TestCase):
    def test_loss_limited(self):
        doc = sizing.size(PLAN, cfg(risk_pct=0.5, leverage=5, max_leverage=5))     # 0.5 % of 2000 = $10
        o = doc["orders"][0]
        self.assertEqual(o["size"], 0.02987)     # 10 / (294 + fees 40.70)
        self.assertLessEqual(o["loss_at_stop"], 10.0)
        self.assertTrue(o["limited_by"].startswith("risk"), o["limited_by"])

    def test_risk_sets_the_size(self):
        o = sizing.size(PLAN, cfg(leverage=5, max_leverage=5))["orders"][0]
        self.assertEqual(o["size"], 0.14938)     # $50 / (294 + fees 40.70)
        self.assertEqual((o["notional"], o["margin"]), (6776.62, 1355.32))
        self.assertTrue(49.9 < o["loss_at_stop"] <= 50.0)
        self.assertTrue(o["limited_by"].startswith("risk"), o["limited_by"])

    def test_margin_limited(self):
        o = sizing.size(PLAN, cfg(leverage=5, max_leverage=5, margin_pct=25.0))["orders"][0]
        self.assertEqual(o["size"], 0.0551)      # 25 % of 2000 = $500 margin x 5 = $2,500
        self.assertLessEqual(o["notional"], 2500)
        self.assertLessEqual(o["margin"], 500)
        self.assertTrue(o["limited_by"].startswith("margin"), o["limited_by"])

    def test_under_minimum(self):
        with self.assertRaises(TraderError):
            sizing.size(PLAN, cfg(risk_pct=0.0025))

    def test_budgets_follow_the_coin_balance(self):
        c = cfg(leverage=5, max_leverage=5, margin_pct=25.0)
        a = accounts.coin_account(c, "BTC", {"trades": []})
        self.assertEqual((a["balance"], a["risk_usd"], a["margin_usd"], a["position_usd"]), (2000, 50, 500, 2500))
        won = {"trades": [led_trade(pnl=400.0), led_trade("ETH", pnl=-1000.0)]}
        a = accounts.coin_account(c, "BTC", won)
        self.assertEqual((a["balance"], a["risk_usd"], a["margin_usd"]), (2400, 60, 600))
        e = accounts.coin_account(c, "ETH", won)
        self.assertEqual((e["balance"], e["risk_usd"], e["margin_usd"], e["position_usd"]), (1000, 25, 250, 1250))
        o = sizing.size(PLAN, c, acct=accounts.coin_account(c, "BTC", won))["orders"][0]
        self.assertEqual(o["size"], 0.06613)     # $600 x 5 / 45365
        with self.assertRaises(TraderError):
            sizing.size(PLAN, c, acct=accounts.coin_account(c, "BTC", {"trades": [led_trade(pnl=-2000.0)]}))

    def test_ladder_plan_size_and_risk(self):
        c = cfg(leverage=5, max_leverage=5, take_profits=[[1.5, 35], [2.5, 25], [3.5, 40]])
        plan = exitplan.add_ladder(dict(PLAN, fee_bps=4.5, fee_per_coin_at_stop=40.70, warnings=[]),
                                   ladder.config_levels(c), True, 1.0)
        self.assertEqual([tp["price"] for tp in plan["take_profits"]], [45806.0, 46100.0, 46394.0])
        self.assertEqual((plan["target"], plan["reward_risk"]), (46394.0, 2.55))
        o = sizing.size(plan, c, price=45380.0)["orders"][0]     # 15 above the entry: sized from there
        parts = [tp["size"] for tp in o["take_profits"]]
        self.assertEqual(o["size"], 0.14297)                 # $50 / (309 + fees 40.70)
        self.assertEqual(parts, [0.05003, 0.03574, 0.0572])
        self.assertAlmostEqual(sum(parts), o["size"], places=9)
        r = risk.run({"orders": [o]}, c, T("2026-12-18 00:27"), {"BTC": 45380.0},
                     {"BTC": {"maxLeverage": 40, "funding": 0.0000125}}, {"trades": []})["results"][0]
        self.assertEqual(r["verdict"], "PASS", r["reasons"])
        rr = next(x for x in r["checks"] if x["check"] == "reward:risk")
        self.assertIn("2.55", rr["message"])
        bad = dict(o, take_profits=[dict(o["take_profits"][0], size=0.1)] + o["take_profits"][1:])
        bad["fingerprint"] = sizing.digest(sizing.order_core(bad))
        r = risk.run({"orders": [bad]}, c, T("2026-12-18 00:27"), {"BTC": 45380.0}, {}, {"trades": []})
        self.assertIn("bracket", self.failed(r["results"][0]))

    def test_legacy_config_becomes_percentages(self):
        d = tempfile.mkdtemp()
        try:
            path = os.path.join(d, "config.json")
            with open(path, "w") as fh:
                json.dump({"account": 4000, "max_loss_per_trade": 40, "daily_loss_limit": 120,
                           "max_position_pct": 50}, fh)
            c = load_config(path)
            self.assertEqual(c["balances"], {"BTC": 4000.0, "ETH": 4000.0, "SOL": 4000.0, "HYPE": 4000.0})
            self.assertEqual((c["risk_pct"], c["margin_pct"], c["daily_loss_pct"]), (1.0, 50.0, 3.0))
        finally:
            shutil.rmtree(d)

    def verdict(self, c=None, now="2026-12-18 00:27", price=45380.0, led=None, plan=PLAN):
        c = c or cfg()
        doc = sizing.size(plan, c)
        return risk.run(doc, c, T(now), {"BTC": price}, {"BTC": {"maxLeverage": 40, "funding": 0.0000125}},
                        led or {"trades": []})["results"][0]

    def test_pass(self):
        r = self.verdict()
        self.assertEqual(r["verdict"], "PASS", r["reasons"])

    def test_blocks(self):
        self.assertIn("chasing", self.failed(self.verdict(price=45700.0)))
        self.assertIn("chasing", self.failed(self.verdict(price=45000.0)))
        self.assertIn("window", self.failed(self.verdict(now="2026-12-18 12:01")))
        self.assertIn("trades", self.failed(self.verdict(led={"trades": [led_trade()] * 3})))
        self.assertIn("daily loss", self.failed(self.verdict(led={"trades": [led_trade(pnl=-140.0)]})))
        self.assertIn("duplicate", self.failed(self.verdict(led={"trades": [led_trade(status="open")]})))
        # 10 % of the balance at the open: one full loss of $100 still leaves room for a second trade
        c = cfg(risk_pct=5.0, daily_loss_pct=10.0, leverage=10, max_leverage=10, margin_pct=100.0)

        def check(led):
            doc = sizing.size(PLAN, c, acct=accounts.coin_account(c, "BTC", led))   # 5 % of what is left
            return self.failed(risk.run(doc, c, T("2026-12-18 00:27"), {"BTC": 45365.0}, {}, led)["results"][0])
        self.assertEqual(check({"trades": [led_trade(pnl=-100.0)]}), [])            # $100 + $95 <= $200
        self.assertIn("daily loss", check({"trades": [led_trade(pnl=-100.0), led_trade(pnl=-95.0)]}))
        # another coin's trades and losses do not count against BTC
        other = {"trades": [led_trade("ETH")] * 3 + [led_trade("ETH", pnl=-140.0), led_trade("ETH", status="open")]}
        self.assertEqual(self.verdict(led=other)["verdict"], "PASS")
        self.assertIn("reward:risk", self.failed(self.verdict(c=cfg(min_reward_risk=1.5))))
        short = dict(PLAN, side="short", stop=45659.0, target=45071.0)
        self.assertIn("short", self.failed(self.verdict(plan=short, price=45360.0)))
        self.assertIn("coin", self.failed(self.verdict(c=cfg(coins=["ETH"]))))

    def test_funding_only_warns(self):
        r = self.verdict(c=cfg(max_funding_apr_against=5.0))
        self.assertEqual(r["verdict"], "PASS")
        self.assertFalse(next(c for c in r["checks"] if c["check"] == "funding")["ok"])

    @staticmethod
    def failed(r):
        return [c["check"] for c in r["checks"] if not c["ok"] and c["level"] == "BLOCK"]


class Broker(unittest.TestCase):
    def setUp(self):
        self.c = cfg()
        self.orders = sizing.size(PLAN, self.c)
        self.now = T("2026-12-18 00:27")
        self.risk = risk.run(self.orders, self.c, self.now, {"BTC": 45380.0}, {}, {"trades": []})

    def test_yes_only(self):
        for no in ("no", "nee", "yes please do it later", "", None, "maybe"):
            with self.assertRaises(TraderError):
                broker.confirm(self.orders, self.risk, 1, no, self.now, 45380.0, self.c, {"trades": []})
        led = {"trades": []}
        t, _ = broker.confirm(self.orders, self.risk, 1, "Ja!", self.now, 45380.0, self.c, led)
        self.assertEqual((t["mode"], t["status"], t["fill"]), ("paper", "open", 45380.0))
        with self.assertRaises(TraderError):        # never twice
            broker.confirm(self.orders, self.risk, 1, "yes", self.now, 45380.0, self.c, led)

    def test_changed_or_stale_order_is_not_ready(self):
        o = dict(self.orders["orders"][0], size=1.0)
        self.assertEqual(broker.status(o, self.risk, self.now)[0], "NOT READY")
        late = self.now + datetime.timedelta(minutes=16)
        self.assertEqual(broker.status(self.orders["orders"][0], self.risk, late)[0], "NOT READY")
        self.assertEqual(broker.status(self.orders["orders"][0], None, self.now)[0], "NOT READY")

    def test_live_mode_waits_for_your_fill(self):
        led = {"trades": []}
        t, o = broker.confirm(self.orders, self.risk, 1, "yes", self.now, 45380.0, cfg(paper=False), led)
        self.assertEqual(t["status"], "pending-fill")
        self.assertIn("app.hyperliquid.xyz", broker.live_steps(o))


class LedgerAlerts(unittest.TestCase):
    def trade(self):
        return {"id": "T1", "mode": "paper", "status": "open", "coin": "BTC", "side": "buy", "size": 0.01,
                "fill": 100.0, "stop": 99.0, "target": 101.0, "flat_by": "2026-12-18T01:00:00Z",
                "loss_at_stop": 1.0, "margin": 1.0, "opened_at": "2026-12-18T00:02:00Z"}

    def test_stop_first_in_one_bar(self):
        led = {"trades": [self.trade()]}
        b = bars_from("2026-12-18 00:00", [100, 100, 100.2], highs=[100.1, 100.3, 101.5],
                      lows=[99.9, 99.5, 98.5])
        ev = ledger.mark(led, lambda c, s: b, T("2026-12-18 00:20"), 4.5)
        t = ev[0][0]
        self.assertEqual(t["exit_reason"], "stop")
        self.assertEqual(t["exit"], 99.0)
        self.assertEqual(t["pnl"], -0.01)

    def test_flat_by(self):
        led = {"trades": [self.trade()]}
        b = bars_from("2026-12-18 00:00", [100.0 + 0.01 * i for i in range(20)])
        ev = ledger.mark(led, lambda c, s: b, T("2026-12-18 01:30"), 0)
        self.assertEqual(ev[0][0]["exit_reason"], "flat-by")
        self.assertEqual(ev[0][0]["exit"], b[11]["c"])        # the 00:55 bar closes at 01:00

    def test_ladder_trails_the_stop(self):
        t = dict(self.trade(), size=1.0, target=103.5, trail_stop=True,
                 take_profits=[{"r": 1.5, "pct": 35, "price": 101.5, "size": 0.35},
                               {"r": 2.5, "pct": 25, "price": 102.5, "size": 0.25},
                               {"r": 3.5, "pct": 40, "price": 103.5, "size": 0.4}])
        led = {"trades": [t]}
        # TP1 in bar 2, TP2 in bar 3, then back down through TP1's price: the trailed stop
        b = bars_from("2026-12-18 00:00", [100, 100.5, 101.6, 102.4, 101.0],
                      highs=[100.1, 100.8, 101.7, 102.6, 102.0], lows=[99.9, 100.2, 100.9, 101.8, 100.5])
        ev = ledger.mark(led, lambda c, s: b, T("2026-12-18 00:30"), 0)
        self.assertEqual([f["kind"] for _, f in ev], ["tp1", "tp2", "stop"])
        self.assertEqual(t["status"], "closed")
        self.assertEqual(t["exit_reason"], "trailing stop")
        self.assertEqual(t["exit"], 101.5)                  # stop moved to TP1 after TP2
        self.assertEqual(t["pnl"], 1.75)                    # 0.35x1.5 + 0.25x2.5 + 0.40x1.5
        self.assertEqual(ledger.mark(led, lambda c, s: b, T("2026-12-18 00:30"), 0), [])

    def test_ladder_partial_then_open(self):
        t = dict(self.trade(), size=1.0, target=103.5, trail_stop=True,
                 take_profits=[{"r": 1.5, "pct": 35, "price": 101.5, "size": 0.35},
                               {"r": 2.5, "pct": 25, "price": 102.5, "size": 0.25},
                               {"r": 3.5, "pct": 40, "price": 103.5, "size": 0.4}])
        led = {"trades": [t]}
        b = bars_from("2026-12-18 00:00", [100, 100.5, 101.6, 101.2],
                      highs=[100.1, 100.8, 101.7, 101.4], lows=[99.9, 100.2, 100.9, 100.6])
        ev = ledger.mark(led, lambda c, s: b, T("2026-12-18 00:25"), 0)
        self.assertEqual([f["kind"] for _, f in ev], ["tp1"])
        self.assertEqual((t["status"], t["stop"], t["pnl"], ledger.size_left(t)), ("open", 100.0, 0.53, 0.65))
        self.assertEqual(t["loss_at_stop"], 0.0)            # break-even: nothing left at risk
        self.assertEqual(accounts.coin_account(cfg(), "BTC", led)["realized"], 0.53)

    def test_walk(self):
        lv = [(101.5, 0.35), (102.5, 0.25), (103.5, 0.40)]
        w = ladder.Walk("long", 100, 99, lv, True)
        w.bar(101.6, 100.5)
        self.assertEqual((w.hit, w.stop), (1, 100))
        w.bar(100.5, 99.9)                                   # back to the entry: break-even
        self.assertEqual((w.outcome(), round(w.R, 3)), ("tp1", 0.525))
        w = ladder.Walk("short", 100, 101, lv and [(98.5, 0.35), (97.5, 0.25), (96.5, 0.40)], True)
        w.bar(100.2, 96.0)                                   # all three in one bar
        self.assertEqual((w.outcome(), round(w.R, 3)), ("target", 2.55))
        w = ladder.Walk("long", 100, 99, lv, True)
        w.bar(101.6, 98.0)                                   # stop and TP1 in one bar: the stop
        self.assertEqual((w.outcome(), w.R), ("stop", -1.0))
        with self.assertRaises(TraderError):
            ladder.config_levels({"take_profits": [[1.5, 35], [2.5, 25], [3.5, 60]]})
        with self.assertRaises(TraderError):
            ladder.config_levels({"take_profits": [[2.5, 50], [1.5, 50]]})

    def test_alerts_ring_once(self):
        doc = {"alerts": []}
        alerts.from_plan(doc, dict(PLAN))
        self.assertEqual([a["kind"] for a in doc["alerts"]], ["below", "above", "at"])
        r = alerts.check(doc, {"BTC": 45000.0}, T("2026-12-18 01:00"))
        self.assertEqual([x["id"] for x in r], ["A1"])
        self.assertEqual(alerts.check(doc, {"BTC": 45000.0}, T("2026-12-18 01:01")), [])
        r = alerts.check(doc, {"BTC": 45000.0}, T("2026-12-18 23:56"))
        self.assertEqual([x["id"] for x in r], ["A3"])


class News(unittest.TestCase):
    def test_coin_matching(self):
        self.assertEqual(news.coins_in("Solana ETF filing", ["BTC", "SOL"]), ["SOL"])
        self.assertEqual(news.coins_in("a solid sol day", ["SOL"]), [])          # tickers are upper case
        self.assertEqual(news.coins_in("HYPE buyback on Hyperliquid", ["HYPE"]), ["HYPE"])
        self.assertEqual(news.coins_in("the hype is real", ["HYPE"]), [])
        self.assertEqual(news.tags_of("Exploit drains $5M; SEC opens probe"), ["hack", "regulation"])

    def test_feed_fixture(self):
        items, errors = news.collect(["BTC", "ETH", "SOL", "HYPE"], T("2026-12-18 13:00"), 6, FIX)
        self.assertEqual(errors, [])
        self.assertTrue(items)
        self.assertTrue(all(i["time"] <= T("2026-12-18 13:00") for i in items))
        self.assertEqual(items[0]["title"],
                         "Why Bitcoin's $40K Zone Is 'A Level to Watch Rather Than a Line to Defend'")


class TimeMachine(unittest.TestCase):
    def test_needs_sessions(self):
        b = bars_from("2026-12-17 00:00", [100.0] * 400)
        with self.assertRaises(TraderError):
            timemachine.run(dict(PLAN, entry_time="2026-12-18T00:20:00Z", stop_rule="or-mid",
                                 target_rule="1R", interval="5m", fee_r=0.1), b, cfg())


class Flow(unittest.TestCase):
    """The whole pack on the real snapshot: BTC's opening-range breakout on 2026-12-18."""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        os.environ["CDT_DIR"] = self.dir
        with open(os.path.join(self.dir, "config.json"), "w") as fh:
            json.dump({"leverage": 5, "max_leverage": 5}, fh)      # 2000 per coin, $500 margin x 5

    def tearDown(self):
        os.environ.pop("CDT_DIR", None)
        shutil.rmtree(self.dir)

    def run_cli(self, *args, now="2026-12-18 00:27"):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
            rc = cdt.main(["--offline", FIX, "--now", now] + list(args))
        return rc, buf.getvalue()

    def read(self, name):
        with open(os.path.join(self.dir, name)) as fh:
            return json.load(fh)

    def test_one_trade(self):
        rc, txt = self.run_cli("entry", "check", "BTC", "--write")
        self.assertEqual(rc, 0, txt)
        self.assertIn("TRIGGERED long at 00:20 UTC, close 45,365.0", txt)
        e = self.read("entry.json")
        self.assertEqual((e["or_high"], e["or_low"]), (45340.0, 44802.0))

        rc, txt = self.run_cli("exit", "plan", "--write")
        p = self.read("plan.json")
        self.assertEqual((p["stop"], p["target"], p["flat_by"]), (45071.0, 45659.0, "2026-12-18T23:55:00Z"))

        rc, txt = self.run_cli("tm", "run", "--json")
        r = json.loads(txt)
        self.assertEqual((r["target_pct"], r["stop_pct"], r["neither_pct"]), (48.0, 52.0, 0.0))
        self.assertEqual(r["pool_sessions"], 16)
        self.assertEqual((r["history"]["fired"], r["history"]["target"], r["history"]["stop"]), (13, 10, 3))
        self.assertEqual(r["verdict"], "Leans toward the stop")
        rc, txt2 = self.run_cli("tm", "run", "--json")
        self.assertEqual(json.loads(txt2)["avg_r"], r["avg_r"])        # same seed, same numbers

        self.run_cli("size", "--write")
        self.assertEqual(self.read("orders.json")["orders"][0]["size"], 0.14938)   # risk: $50 at the stop
        rc, txt = self.run_cli("risk")
        self.assertIn("#1 BTC: PASS", txt)

        rc, txt = self.run_cli("ticket", "confirm", "1", "--reply", "ok")
        self.assertEqual(rc, 2)
        rc, txt = self.run_cli("ticket", "confirm", "1", "--reply", "yes")
        self.assertIn("PAPER fill T1: BUY 0.14938 BTC at 45209.0", txt)
        self.run_cli("alerts", "add", "--from-plan")

        rc, txt = self.run_cli("alerts", "check", now="2026-12-18 03:00")
        self.assertIn("ALERT A1", txt)
        rc, txt = self.run_cli("ledger", now="2026-12-18 03:00")
        self.assertIn("CLOSED T1 BTC by stop at 45071.0: -$26.68", txt)
        rc, txt = self.run_cli("risk", now="2026-12-18 03:00")
        self.assertIn("1 of 3 BTC trades taken", txt)
        rc, txt = self.run_cli("balance", now="2026-12-18 03:00")
        self.assertIn("1,973.32", txt)          # BTC: 2000 - 26.68; the others untouched
        eth = next(line for line in txt.splitlines() if line.startswith("ETH"))
        self.assertEqual(eth.split()[1:5], ["2,000.00", "+0.00", "2,000.00", "50.00"])

    def test_ladder_flow(self):
        with open(os.path.join(self.dir, "config.json"), "w") as fh:
            json.dump({"leverage": 5, "max_leverage": 5, "take_profits": [[1.5, 35], [2.5, 25], [3.5, 40]],
                       "trail_stop": True}, fh)
        self.run_cli("entry", "check", "BTC", "--write")
        rc, txt = self.run_cli("exit", "plan", "--write")
        self.assertIn("TP3     46394.0", txt)
        self.assertIn("TP1 -> 45365.0 (entry), TP2 -> 45806.0 (TP1)", txt)
        rc, txt = self.run_cli("tm", "run", "--json")
        r = json.loads(txt)
        lad = r["ladder"]
        self.assertEqual(lad["reached_pct"], sorted(lad["reached_pct"], reverse=True))
        self.assertEqual(r["stop_pct"] + lad["reached_pct"][0] + r["neither_pct"], 100.0)
        self.assertEqual(r["history"]["fired"], 13)
        self.run_cli("size", "--write")
        o = self.read("orders.json")["orders"][0]
        self.assertEqual([tp["size"] for tp in o["take_profits"]], [0.05228, 0.03734, 0.05976])
        rc, txt = self.run_cli("risk")
        self.assertIn("#1 BTC: PASS", txt)
        rc, txt = self.run_cli("ticket", "confirm", "1", "--reply", "ja")
        self.assertIn("take-profits 45806.0 x 0.05228", txt)
        rc, txt = self.run_cli("ledger", now="2026-12-18 03:00")
        self.assertIn("CLOSED T1 BTC by stop at 45071.0: -$26.68", txt)

    def test_retest_flow(self):
        with open(os.path.join(self.dir, "config.json"), "w") as fh:
            json.dump({"leverage": 5, "max_leverage": 5, "entry_mode": "retest"}, fh)
        rc, txt = self.run_cli("entry", "check", "BTC", "--write")
        self.assertIn("TRIGGERED long at 45,340.0 on the retest, 00:25 UTC", txt)
        rc, txt = self.run_cli("exit", "plan", "--write")
        self.assertIn("at 45340.0 (filled on the retest)", txt)
        rc, txt = self.run_cli("tm", "run", "--json")
        h = json.loads(txt)["history"]
        self.assertEqual((h["fired"], h["no_retest"]), (10, 3))
        # a breakout still waiting for its retest: a paper limit order that is cancelled unfilled
        rc, txt = self.run_cli("entry", "check", "BTC", "--write", now="2026-12-11 00:47")
        self.assertIn("RETEST", txt)
        self.run_cli("exit", "plan", "--write", now="2026-12-11 00:47")
        self.run_cli("size", "--write", now="2026-12-11 00:47")
        self.assertEqual(self.read("orders.json")["orders"][0]["entry_type"], "limit")
        rc, txt = self.run_cli("risk", now="2026-12-11 00:47")
        self.assertIn("#1 BTC: PASS", txt)
        rc, txt = self.run_cli("ticket", "confirm", "1", "--reply", "yes", now="2026-12-11 00:47")
        self.assertIn("PAPER order T1: BUY LIMIT", txt)
        rc, txt = self.run_cli("ledger", now="2026-12-11 02:00")
        self.assertIn("CANCELLED T1 BTC: the limit at 46995.0 never filled.", txt)

    def test_scan_and_errors(self):
        rc, txt = self.run_cli("scan", "--write", now="2026-12-18 13:00")
        self.assertEqual(rc, 0, txt)
        w = self.read("watchlist.json")
        self.assertEqual([r["coin"] for r in w["rows"]], ["BTC", "ETH", "SOL", "HYPE"])
        self.assertIn({"coin": "HYPE", "setup": "orb", "side": "long", "entry": 63.217, "at": "00:20",
                       "level": 63.104}, w["hits"])
        rc, txt = self.run_cli("entry", "check", "DOGE")
        self.assertEqual(rc, 2)
        self.assertIn("not in your coins", txt)
        rc, txt = self.run_cli("exit", "plan")
        self.assertIn("no entry", txt)


class AutoPaper(unittest.TestCase):
    """auto_paper: the bot takes every signal itself, in trader/autopaper.json."""

    def setUp(self):
        from cryptotrader import autopaper, data as cdata
        self.ap = autopaper
        self.c = cfg(leverage=10, max_leverage=10, risk_pct=5.0, margin_pct=25.0, daily_loss_pct=10.0,
                     take_profits=[[1.5, 35], [2.5, 25], [3.5, 40]], auto_paper=True)
        self.bars = {c: cdata.get_bars(c, "5m", T("2026-12-01"), T("2026-12-18 13:00"), "hyperliquid", FIX)
                     for c in self.c["coins"]}

    def test_every_session_from_the_switch_on(self):
        doc = self.ap.start(T("2026-12-15 06:00"))           # after that day's signals: none of the 15th
        self.ap.run(doc, self.c, T("2026-12-18 13:00"), self.bars)
        days = sorted({t["opened_at"][:10] for t in doc["trades"]})
        self.assertEqual(days, ["2026-12-16", "2026-12-17", "2026-12-18"])
        self.assertEqual(len([t for t in doc["trades"] if t["coin"] == "BTC"]), 3)
        btc = next(t for t in doc["trades"] if t["key"] == "BTC 2026-12-18T00:00:00Z")
        self.assertEqual((btc["fill"], btc["stop"], btc["size"], btc["leverage"]), (45365.0, 45071.0, 0.11493, 10.0))   # 25 % of a grown balance
        self.assertEqual((btc["status"], btc["exit_reason"]), ("closed", "stop"))
        self.assertEqual(self.ap.run(doc, self.c, T("2026-12-18 13:00"), self.bars), [])     # nothing twice
        s = {x["coin"]: x for x in self.ap.summary(doc, self.c)}
        self.assertEqual(s["BTC"]["trades"], 3)
        self.assertAlmostEqual(s["BTC"]["balance"], 2000 + sum(t["pnl"] for t in doc["trades"] if t["coin"] == "BTC"))

    def test_catches_up_bar_by_bar(self):
        doc = self.ap.start(T("2026-12-18 00:00"))
        ev = self.ap.run(doc, self.c, T("2026-12-18 00:27"), self.bars)
        self.assertIn("trade", [k for k, _ in ev])
        btc = next(t for t in doc["trades"] if t["coin"] == "BTC")
        self.assertEqual(btc["status"], "open")
        ev = self.ap.run(doc, self.c, T("2026-12-18 03:00"), self.bars)
        self.assertEqual(btc["status"], "closed")
        self.assertIn(("stop", btc), ev)

    def test_a_block_is_skipped(self):
        doc = self.ap.start(T("2026-12-18 00:00"))
        self.ap.run(doc, dict(self.c, min_reward_risk=3.0), T("2026-12-18 13:00"), self.bars)
        self.assertEqual(doc["trades"], [])
        self.assertIn("reward:risk", doc["skipped"][0]["reasons"][0])

    def test_private_pages_only(self):
        out = tempfile.mkdtemp()
        d = tempfile.mkdtemp()
        try:
            os.environ["CDT_DIR"] = d
            with open(os.path.join(d, "config.json"), "w") as fh:
                json.dump({"auto_paper": True, "leverage": 10, "max_leverage": 10}, fh)
            for flags, present in (([], True), (["--public"], False)):
                buf = io.StringIO()
                with contextlib.redirect_stdout(buf):
                    rc = cdt.main(["--offline", FIX, "--now", "2026-12-18 13:00", "dashboard", "--out", out,
                                   "--replays", "300", "--no-news"] + flags)
                self.assertEqual(rc, 0, buf.getvalue())
                with open(os.path.join(out, "index.html"), encoding="utf-8") as fh:
                    self.assertEqual("Paper trading" in fh.read(), present)
            rc = cdt.main(["--offline", FIX, "--now", "2026-12-18 13:00", "paper"])
            self.assertEqual(rc, 0)
        finally:
            os.environ.pop("CDT_DIR", None)
            shutil.rmtree(out)
            shutil.rmtree(d)


class Dashboard(unittest.TestCase):
    def test_pages_from_the_snapshot(self):
        out = tempfile.mkdtemp()
        try:
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = cdt.main(["--offline", FIX, "--now", "2026-12-18 13:00",      # defaults, not your config
                               "--config", os.path.join(out, "none.json"), "dashboard", "--out", out,
                               "--replays", "2000"])
            self.assertEqual(rc, 0, buf.getvalue())
            self.assertEqual(sorted(os.listdir(out)),
                             ["BTC.html", "ETH.html", "HYPE.html", "LIGHTWEIGHT-CHARTS-LICENSE.txt", "SOL.html",
                              "data.json", "index.html", "lightweight-charts.js"])
            with open(os.path.join(out, "BTC.html"), encoding="utf-8") as fh:
                page = fh.read()
            self.assertIn("ORB long: stop geraakt 03:10", page)
            self.assertIn("44,802.0 – 45,340.0", page)
            self.assertIn('id="tvchart"', page)
            self.assertIn('<script src="lightweight-charts.js"></script>', page)
            data = page.split("var D=", 1)[1].split(", LC=", 1)[0]
            chart = json.loads(data.replace("<\\/", "</"))
            self.assertEqual([l["title"] for l in chart["lines"]], ["OR hoog", "OR laag", "entry", "SL", "TP"])
            self.assertIn("stop", [m["text"] for m in chart["markers"]])
            first = chart["bars"][0][0]
            self.assertEqual(first % 3600, 0)              # shifted to UTC+1, still on the 5-minute grid
            self.assertNotIn("</script><script>", data)
            with open(os.path.join(out, "data.json")) as fh:
                d = json.load(fh)
            btc = d["coins"][0]
            self.assertEqual((btc["coin"], btc["mode"], btc["trade"]["state"]), ("BTC", "triggered", "stop"))
            self.assertEqual(btc["plan"]["stop"], 45071.0)
            with open(os.path.join(out, "index.html"), encoding="utf-8") as fh:
                index = fh.read()
            for word in ("$5,000", "ledger", "account"):
                self.assertNotIn(word, index)          # public pages: market data only
        finally:
            shutil.rmtree(out)

    def test_ladder_on_the_coin_page(self):
        from cryptotrader import dashboard, data as cdata
        bars = cdata.get_bars("BTC", "5m", T("2026-12-01"), T("2026-12-18 13:00"), "hyperliquid", FIX)
        c = cfg(take_profits=[[1.5, 35], [2.5, 25], [3.5, 40]])
        r = dashboard.coin_report("BTC", bars, T("2026-12-18 13:00"), c, replays=2000)
        self.assertEqual(r["trade"]["state"], "stop")            # stopped before TP1
        lines = [l["title"] for l in dashboard.chart_data(r)["lines"]]
        self.assertEqual(lines, ["OR hoog", "OR laag", "entry", "SL", "TP1", "TP2", "TP3"])
        page = dashboard.coin_page(r, {"context": {}, "news": [], "news_errors": []})
        self.assertIn("TP3", page)
        self.assertIn("na TP1 naar 45,365.0 (entry), na TP2 naar 45,806.0 (TP1)", page)
        self.assertIn("Stop vóór TP1", page)

    def test_retest_on_the_coin_page(self):
        from cryptotrader import dashboard, data as cdata
        bars = cdata.get_bars("BTC", "5m", T("2026-12-01"), T("2026-12-18 13:00"), "hyperliquid", FIX)
        c = cfg(entry_mode="retest", take_profits=[[1.5, 35], [2.5, 25], [3.5, 40]])
        r = dashboard.coin_report("BTC", bars, T("2026-12-18 13:00"), c, replays=500)
        self.assertEqual((r["mode"], r["plan"]["entry"]), ("triggered", 45340.0))
        texts = [m["text"] for m in dashboard.chart_data(r)["markers"]]
        self.assertIn("uitbraak", texts)
        self.assertIn("retest long", texts)
        page = dashboard.coin_page(r, {"context": {}, "news": [], "news_errors": []})
        self.assertIn("3 keer uitgebroken zonder retest", page)
        r = dashboard.coin_report("BTC", bars, T("2026-12-11 00:47"), c, replays=500)
        self.assertEqual(r["mode"], "retest")
        self.assertIn("wacht op de retest", dashboard.status_pill(r))

    def test_pending_breakout_is_planned_at_the_range_edge(self):
        from cryptotrader import dashboard
        b = bars_from("2026-12-18 00:00", [100, 101, 100.5, 100.8, 100.9],
                      highs=[100.2, 101.1, 100.9, 101.0, 101.0])
        r = dashboard.coin_report("BTC", b, T("2026-12-18 00:26"), cfg())
        self.assertEqual(r["mode"], "pending")
        self.assertEqual(r["plan"]["entry"], 101.1)
        self.assertIn("Time Machine needs", r["tm_error"])

    def test_dutch_local_time(self):
        from cryptotrader import dashboard
        self.assertEqual(dashboard.lt(T("2026-12-18 14:50")), "15:50")            # winter: UTC+1
        self.assertEqual(dashboard.lt(T("2026-07-01 14:50")), "16:50")            # summer: UTC+2
        self.assertEqual(dashboard.tz_label(T("2026-03-29 00:59")), "UTC+1")      # clocks go forward at 01:00 UTC
        self.assertEqual(dashboard.tz_label(T("2026-03-29 01:00")), "UTC+2")
        self.assertEqual(dashboard.tz_label(T("2026-10-25 01:00")), "UTC+1")

    def test_news_links_are_escaped(self):
        from cryptotrader import dashboard
        items = [{"title": "<script>x</script>", "link": "javascript:alert(1)", "time": T("2026-12-18 10:00"),
                  "source": "s", "coins": ["BTC"], "tags": []}]
        h = dashboard.news_block(items, "BTC")
        self.assertNotIn("<script>", h)
        self.assertNotIn("javascript:", h)


if __name__ == "__main__":
    unittest.main()
