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
from cryptotrader import alerts, broker, exitplan, ledger, news, risk, setups, sizing, timemachine  # noqa: E402
from cryptotrader.core import (DEFAULT_CONFIG, TraderError, floor_size, parse_time, round_px,  # noqa: E402
                               session_of, ts)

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


class SizeRisk(unittest.TestCase):
    def test_loss_limited(self):
        doc = sizing.size(PLAN, cfg(max_loss_per_trade=10.0))
        o = doc["orders"][0]
        self.assertEqual(o["size"], 0.02987)     # 10 / (294 + fees 40.70)
        self.assertLessEqual(o["loss_at_stop"], 10.0)
        self.assertEqual(o["limited_by"], "max loss per trade")

    def test_cap_limited(self):
        o = sizing.size(PLAN, cfg())["orders"][0]
        self.assertEqual(o["size"], 0.0551)
        self.assertLessEqual(o["notional"], 2500)

    def test_under_minimum(self):
        with self.assertRaises(TraderError):
            sizing.size(PLAN, cfg(max_loss_per_trade=0.05))

    def stats(self, **kw):
        s = {"trades": 0, "realized": 0.0, "open_risk": 0.0, "realized_all": 0.0, "open_margin": 0.0,
             "open_coins": []}
        s.update(kw)
        return s

    def verdict(self, c=None, now="2026-12-18 00:27", price=45380.0, stats=None, plan=PLAN):
        c = c or cfg()
        doc = sizing.size(plan, c)
        return risk.run(doc, c, T(now), {"BTC": price}, {"BTC": {"maxLeverage": 40, "funding": 0.0000125}},
                        stats or self.stats())["results"][0]

    def test_pass(self):
        r = self.verdict()
        self.assertEqual(r["verdict"], "PASS", r["reasons"])

    def test_blocks(self):
        self.assertIn("chasing", self.failed(self.verdict(price=45700.0)))
        self.assertIn("chasing", self.failed(self.verdict(price=45000.0)))
        self.assertIn("window", self.failed(self.verdict(now="2026-12-18 12:01")))
        self.assertIn("trades", self.failed(self.verdict(stats=self.stats(trades=3))))
        self.assertIn("daily loss", self.failed(self.verdict(stats=self.stats(realized=-140.0))))
        self.assertIn("duplicate", self.failed(self.verdict(stats=self.stats(open_coins=["BTC"]))))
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
        self.risk = risk.run(self.orders, self.c, self.now, {"BTC": 45380.0}, {}, SizeRisk().stats())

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
        self.assertEqual(ev[0]["exit_reason"], "stop")
        self.assertEqual(ev[0]["exit"], 99.0)
        self.assertEqual(ev[0]["pnl"], -0.01)

    def test_flat_by(self):
        led = {"trades": [self.trade()]}
        b = bars_from("2026-12-18 00:00", [100.0 + 0.01 * i for i in range(20)])
        ev = ledger.mark(led, lambda c, s: b, T("2026-12-18 01:30"), 0)
        self.assertEqual(ev[0]["exit_reason"], "flat-by")
        self.assertEqual(ev[0]["exit"], b[11]["c"])        # the 00:55 bar closes at 01:00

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
        self.assertEqual(self.read("orders.json")["orders"][0]["size"], 0.0551)
        rc, txt = self.run_cli("risk")
        self.assertIn("#1 BTC: PASS", txt)

        rc, txt = self.run_cli("ticket", "confirm", "1", "--reply", "ok")
        self.assertEqual(rc, 2)
        rc, txt = self.run_cli("ticket", "confirm", "1", "--reply", "yes")
        self.assertIn("PAPER fill T1: BUY 0.0551 BTC at 45209.0", txt)
        self.run_cli("alerts", "add", "--from-plan")

        rc, txt = self.run_cli("alerts", "check", now="2026-12-18 03:00")
        self.assertIn("ALERT A1", txt)
        rc, txt = self.run_cli("ledger", now="2026-12-18 03:00")
        self.assertIn("CLOSED T1 BTC by stop at 45071.0: -$9.84", txt)
        rc, txt = self.run_cli("risk", now="2026-12-18 03:00")
        self.assertIn("1 of 3 trades taken", txt)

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


class Dashboard(unittest.TestCase):
    def test_pages_from_the_snapshot(self):
        out = tempfile.mkdtemp()
        try:
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = cdt.main(["--offline", FIX, "--now", "2026-12-18 13:00", "dashboard", "--out", out,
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
            self.assertEqual([l["title"] for l in chart["lines"]], ["OR hoog", "OR laag", "entry", "stop", "target"])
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
