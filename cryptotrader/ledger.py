"""The trade log (trader/ledger.json): paper fills, manual live fills, closes.

Risk reads it for today's trades, today's realized loss, open risk and
duplicates. Paper positions are marked against the bars: the stop is checked
before the target in every closed bar, and anything still open at its flat-by
time is closed at that bar's close.
"""
from .core import D, INTERVALS, from_ts, iso, parse_time, read_json, ts, usd, write_json

NAME = "ledger.json"
OPEN = ("open", "pending-fill")


def load():
    return read_json(NAME, required=False) or {"trades": []}


def save(doc):
    return write_json(NAME, doc)


def pnl(t, exit_price, fee_bps):
    sign = 1 if t["side"] == "buy" else -1
    size = D(t["size"])
    e, x = D(t["fill"]), D(exit_price)
    fee = D(fee_bps) / 10000 * (e + x) * size
    return float(sign * (x - e) * size - fee)


def session_stats(doc, open_, end, coin=None):
    """Trades opened in this session, realized P&L of those closed, risk still open.
    With a coin: that coin's trades only (each coin has its own balance and limits)."""
    a, b = ts(open_), ts(end)
    doc = {"trades": [t for t in doc["trades"] if coin is None or t["coin"] == coin]}
    today = [t for t in doc["trades"] if a <= ts(parse_time(t["opened_at"])) < b]
    realized = sum(t.get("pnl", 0.0) for t in today if t["status"] == "closed")
    live = [t for t in doc["trades"] if t["status"] in OPEN]
    open_risk = sum(t.get("loss_at_stop", 0.0) for t in live)
    realized_all = sum(t.get("pnl", 0.0) for t in doc["trades"] if t["status"] == "closed")
    open_margin = sum(t.get("margin", 0.0) for t in live)
    return {"trades": len(today), "realized": round(realized, 2), "open_risk": round(open_risk, 2),
            "realized_all": round(realized_all, 2), "open_margin": round(open_margin, 2),
            "open_coins": sorted({t["coin"] for t in live})}


def mark(doc, bars_for, now, fee_bps, interval="5m"):
    """Close paper positions whose stop, target or flat-by time was reached. bars_for(coin, start)."""
    step = INTERVALS[interval]
    events = []
    for t in doc["trades"]:
        if t["status"] != "open" or t.get("mode") != "paper":
            continue
        opened = ts(parse_time(t["opened_at"]))
        flat = ts(parse_time(t["flat_by"]))
        long_ = t["side"] == "buy"
        # bars that START at or after the fill: the bar we filled in is not replayed
        start = (opened + step - 1) // step * step
        bars = [b for b in bars_for(t["coin"], from_ts(start)) if b["t"] >= start and b["t"] + step <= ts(now)]
        hit = None
        for b in bars:
            if b["t"] + step > flat:
                break
            if long_:
                hit = ("stop", t["stop"]) if b["l"] <= t["stop"] else ("target", t["target"]) if b["h"] >= t["target"] else None
            else:
                hit = ("stop", t["stop"]) if b["h"] >= t["stop"] else ("target", t["target"]) if b["l"] <= t["target"] else None
            if hit:
                hit = hit + (from_ts(b["t"] + step),)
                break
        if not hit and ts(now) >= flat:
            done = [b for b in bars if b["t"] + step <= flat]
            px = done[-1]["c"] if done else t["fill"]
            hit = ("flat-by", px, parse_time(t["flat_by"]))
        if hit:
            reason, px, when = hit
            t.update(status="closed", exit=px, exit_reason=reason, closed_at=iso(when),
                     pnl=round(pnl(t, px, fee_bps), 2))
            events.append(t)
    return events


def describe(doc, prices=None, fee_bps=4.5):
    lines = []
    for t in doc["trades"]:
        head = "%s %s %s %s @ %s" % (t["id"], t["side"].upper(), t["size"], t["coin"], t["fill"])
        if t["status"] in OPEN:
            extra = ""
            if prices and t["coin"] in prices:
                extra = ", now %s (%s unrealized)" % (prices[t["coin"]], usd(
                    pnl(t, prices[t["coin"]], fee_bps)))
            lines.append("%-6s %s [%s] stop %s, target %s, flat by %s%s" % (
                "OPEN" if t["status"] == "open" else "FILL?", head, t["mode"], t["stop"], t["target"],
                t["flat_by"][11:16] + " UTC", extra))
        else:
            lines.append("CLOSED %s [%s] -> %s at %s (%s): %s" % (
                head, t["mode"], t.get("exit_reason"), t.get("exit"), (t.get("closed_at") or "")[:16],
                usd(t.get("pnl", 0))))
    return "\n".join(lines) or "No trades yet."
