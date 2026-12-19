"""Automatic paper trading: the bot takes every signal itself, with fake money.

With "auto_paper": true in trader/config.json, every rebuild of the local
dashboard (and `python3 cdt.py paper`) does this per coin, session by session,
from the moment it was switched on:

  1. The same signal the dashboard shows: the opening-range breakout, or else
     the oversold bounce, of each session (one trade per coin per session).
  2. The same plan: default stop, the take-profit ladder, the flat-by time.
  3. The same size and the same risk check as a ticket, against the coin's own
     paper balance (start + this journal's P&L). A BLOCK is recorded as skipped.
  4. A fill at the close of the signal bar (a market order, taker fees), then
     the ledger's walk: stop first, take-profits, trailing stop, flat-by.

Everything comes from closed 5-minute bars, so a computer that was off catches
up on its next run (Hyperliquid keeps about 17 days of bars). Signals from
before the switch-on time are never taken. The journal is trader/autopaper.json,
apart from trader/ledger.json (the trades you confirmed yourself). Nothing here
can place a real order: it only writes that file.
"""
from . import exitplan, ledger, risk, setups, sizing
from .accounts import coin_account
from .core import TraderError, iso, parse_time, read_json, session_of, ts, write_json

NAME = "autopaper.json"
STEP = 300


def load():
    return read_json(NAME, required=False)


def save(doc):
    return write_json(NAME, doc)


def start(now):
    return {"started_at": iso(now), "trades": [], "skipped": [], "done": {}}


def signal(coin, closed, now, open_, end, cfg):
    """The session's signal as an entry document, the way the dashboard picks it, or None."""
    hist = [b for b in closed if b["t"] < ts(open_)][-60:]
    direction = "both" if cfg["allow_short"] else "long"
    for setup in ("orb", "bounce"):
        r = setups.evaluate(closed, now, open_, end, cfg, setup, direction, history=hist)
        if r["status"] == "triggered":
            break
    else:
        return None, None
    e = {"coin": coin, "setup": r["setup"], "side": r["side"], "entry": r["entry"],
         "entry_time": iso(r["entry_time"]), "or_high": r.get("or_high"), "or_low": r.get("or_low"),
         "level": r.get("level"), "session_open": iso(open_), "session_end": iso(end), "status": "triggered",
         "interval": "5m"}
    atr_v = None
    if not (r["setup"] == "orb" and r.get("or_high") is not None):
        atr_v = setups.atr([b for b in closed if b["t"] + STEP <= ts(r["entry_time"])][-60:])
    return e, atr_v


def run(doc, cfg, now, bars_by_coin, meta=None):
    """Bring the journal up to `now`. bars_by_coin: {coin: [bars]} (5-minute, enough days).
    Returns the events: [("trade" | "skipped" | fill kind, trade or record)]."""
    started = parse_time(doc["started_at"])
    events = []
    for coin in cfg["coins"]:
        bars = bars_by_coin.get(coin) or []

        def bars_for(c, s, _bars=bars):
            return [b for b in _bars if b["t"] >= ts(s)]

        open_, end = session_of(started, cfg["session_open"])
        last = doc["done"].get(coin)
        if last:
            open_ = max(open_, parse_time(last))
        while open_ <= now:
            end = session_of(open_, cfg["session_open"])[1]
            at = min(now, end)
            closed = [b for b in bars if b["t"] + STEP <= ts(at)]
            key = "%s %s" % (coin, iso(open_))
            seen = any(t.get("key") == key for t in doc["trades"]) or any(s["key"] == key for s in doc["skipped"])
            if closed and not seen:
                e, atr_v = signal(coin, closed, at, open_, end, cfg)
                if e and parse_time(e["entry_time"]) >= started:
                    events += take(doc, cfg, coin, e, atr_v, bars_for, (meta or {}).get(coin), key)
            if at < end:
                break                        # this session is still running: look again next time
            doc["done"][coin] = iso(end)
            open_ = end
    for t, f in ledger.mark(doc, lambda c, s: [b for b in bars_by_coin.get(c, []) if b["t"] >= ts(s)],
                            now, cfg["fee_bps"]):
        events.append((f["kind"], t))
    return events


def take(doc, cfg, coin, e, atr_v, bars_for, meta_row, key):
    et = parse_time(e["entry_time"])
    # close earlier trades up to this moment, so the balance and the day's losses are right
    ledger.mark(doc, bars_for, et, cfg["fee_bps"])
    meta = {coin: meta_row} if meta_row else None
    try:
        plan = exitplan.build(e, cfg, None, None, meta, atr_v, et)
        acct = coin_account(cfg, coin, doc)
        orders = sizing.size(plan, cfg, meta, et, acct, e["entry"])
    except TraderError as err:
        rec = {"key": key, "coin": coin, "setup": e["setup"], "at": e["entry_time"], "entry": e["entry"],
               "reasons": [str(err)]}
        doc["skipped"].append(rec)
        return [("skipped", rec)]
    o = orders["orders"][0]
    verdict = risk.run(orders, cfg, et, {coin: e["entry"]}, {coin: meta_row} if meta_row else {}, doc)["results"][0]
    if verdict["verdict"] != "PASS":
        rec = {"key": key, "coin": coin, "setup": e["setup"], "at": e["entry_time"], "entry": e["entry"],
               "reasons": verdict["reasons"]}
        doc["skipped"].append(rec)
        return [("skipped", rec)]
    t = {
        "id": "P%d" % (len(doc["trades"]) + 1), "key": key, "mode": "paper", "auto": True, "status": "open",
        "coin": coin, "side": o["side"], "size": o["size"], "fill": o["entry"], "entry": o["entry"],
        "entry_type": "market", "setup": e["setup"],
        "stop": o["stop"], "stop_initial": o["stop"], "target": o["target"], "flat_by": o["flat_by"],
        "take_profits": o.get("take_profits"), "trail_stop": bool(o.get("trail_stop")),
        "loss_at_stop": o["loss_at_stop"], "loss_at_stop_initial": o["loss_at_stop"], "margin": o["margin"], "notional": o["notional"],
        "leverage": o["leverage"], "fingerprint": o["fingerprint"], "opened_at": e["entry_time"],
    }
    doc["trades"].append(t)
    return [("trade", t)]


def summary(doc, cfg):
    """Per coin: start, balance, trades, wins, losses, open, average R."""
    out = []
    for c in cfg["coins"]:
        a = coin_account(cfg, c, doc)
        ts_ = [t for t in doc["trades"] if t["coin"] == c]
        closed = [t for t in ts_ if t["status"] == "closed"]
        rs = [t["pnl"] / t["loss_at_stop_initial"] for t in closed if t.get("loss_at_stop_initial")]
        out.append({"coin": c, "start": a["start"], "balance": a["balance"], "pnl": a["realized"],
                    "trades": len(ts_), "open": sum(1 for t in ts_ if t["status"] == "open"),
                    "wins": sum(1 for t in closed if t.get("pnl", 0) > 0),
                    "losses": sum(1 for t in closed if t.get("pnl", 0) <= 0),
                    "skipped": sum(1 for s in doc["skipped"] if s["coin"] == c),
                    "avg_r": round(sum(rs) / len(rs), 2) if rs else None})
    return out


def describe(doc, cfg, prices=None):
    lines = ["Automatic paper trading since %s UTC (fake money, trader/autopaper.json)." % doc["started_at"][:16].replace("T", " "),
             "%-5s %10s %10s %10s %7s %5s %5s %5s %6s" % ("coin", "start", "P&L", "saldo", "trades", "win", "loss",
                                                           "open", "avg R")]
    for s in summary(doc, cfg):
        lines.append("%-5s %10s %10s %10s %7d %5d %5d %5d %6s" % (
            s["coin"], "{:,.2f}".format(s["start"]), "{:+,.2f}".format(s["pnl"]), "{:,.2f}".format(s["balance"]),
            s["trades"], s["wins"], s["losses"], s["open"], "–" if s["avg_r"] is None else "%+.2f" % s["avg_r"]))
    if doc["trades"]:
        lines.append("")
        lines.append(ledger.describe({"trades": doc["trades"][-12:]}, prices, cfg["fee_bps"]))
    for s in doc["skipped"][-5:]:
        lines.append("SKIP   %s %s %s at %s: %s" % (s["coin"], s["setup"], s["at"][:16].replace("T", " "), s["entry"],
                                                     "; ".join(s["reasons"])))
    if not doc["trades"] and not doc["skipped"]:
        lines.append("No signal since then yet. The next session opens at %s UTC." % cfg["session_open"])
    return "\n".join(lines)

