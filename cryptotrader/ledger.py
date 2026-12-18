"""The trade log (trader/ledger.json): paper fills, manual live fills, closes.

Risk reads it for today's trades, today's realized loss, open risk and
duplicates. Paper positions are marked against the bars with ladder.Walk: the
stop is checked before the take-profits in every closed bar, a take-profit
ladder closes its parts and trails the stop, and anything still open at its
flat-by time is closed at that bar's close. A trade's "pnl" is what it has
realized so far, its take-profits included while the rest is still open.
"""
from .core import D, INTERVALS, from_ts, iso, parse_time, read_json, ts, usd, write_json
from .ladder import Walk

NAME = "ledger.json"
OPEN = ("open", "pending-fill", "working")      # working = a paper limit / stop order not filled yet


def load():
    return read_json(NAME, required=False) or {"trades": []}


def save(doc):
    return write_json(NAME, doc)


def pnl(t, exit_price, fee_bps, size=None):
    sign = 1 if t["side"] == "buy" else -1
    size = D(t["size"] if size is None else size)
    e, x = D(t["fill"]), D(exit_price)
    fee = D(fee_bps) / 10000 * (e + x) * size
    return float(sign * (x - e) * size - fee)


def session_stats(doc, open_, end, coin=None):
    """Trades opened in this session, realized P&L of those closed, risk still open.
    With a coin: that coin's trades only (each coin has its own balance and limits)."""
    a, b = ts(open_), ts(end)
    doc = {"trades": [t for t in doc["trades"] if coin is None or t["coin"] == coin]}
    today = [t for t in doc["trades"] if a <= ts(parse_time(t["opened_at"])) < b and t["status"] != "cancelled"]
    realized = sum(t.get("pnl", 0.0) for t in today)
    live = [t for t in doc["trades"] if t["status"] in OPEN]
    open_risk = sum(max(0.0, t.get("loss_at_stop", 0.0)) for t in live)
    realized_all = sum(t.get("pnl", 0.0) for t in doc["trades"])
    open_margin = sum(t.get("margin", 0.0) for t in live)
    return {"trades": len(today), "realized": round(realized, 2), "open_risk": round(open_risk, 2),
            "realized_all": round(realized_all, 2), "open_margin": round(open_margin, 2),
            "open_coins": sorted({t["coin"] for t in live})}


def size_left(t):
    return float(D(str(t["size"])) - sum(D(str(f["size"])) for f in t.get("fills", [])))


def fill_working(t, bars_for, now, step):
    """A paper limit order fills when a bar trades back to its price (a stop-market order when a
    bar trades through it), at that price, before valid_until; otherwise it is cancelled."""
    placed = ts(parse_time(t["opened_at"]))
    flat = ts(parse_time(t["flat_by"]))
    until = min(ts(parse_time(t["valid_until"])), flat) if t.get("valid_until") else flat
    long_ = t["side"] == "buy"
    start = (placed + step - 1) // step * step
    e = t["entry"]
    for b in bars_for(t["coin"], from_ts(start)):
        if b["t"] < start or b["t"] + step > ts(now):
            continue
        if b["t"] + step > until:
            break
        if t.get("entry_type") == "limit":
            hit = b["l"] <= e if long_ else b["h"] >= e
        else:
            hit = b["h"] >= e if long_ else b["l"] <= e
        if hit:
            when = from_ts(b["t"] + step)
            t.update(status="open", fill=e, placed_at=t["opened_at"], opened_at=iso(when),
                     fill_bar={"h": b["h"], "l": b["l"]})
            return [(t, {"kind": "filled", "price": e, "size": t["size"], "at": iso(when), "pnl": 0.0})]
    if ts(now) >= until:
        when = from_ts(until)
        t.update(status="cancelled", exit_reason="not filled", closed_at=iso(when), loss_at_stop=0.0, margin=0.0,
                 pnl=0.0)
        return [(t, {"kind": "cancelled", "price": e, "size": 0.0, "at": iso(when), "pnl": 0.0})]
    return []


def mark(doc, bars_for, now, fee_bps, interval="5m"):
    """Walk every open paper trade from its fill to now. Returns the new fills:
    [(trade, fill)]; a trade whose last part closed has status "closed"."""
    step = INTERVALS[interval]
    events = []
    for t in doc["trades"]:
        if t["status"] == "working" and t.get("mode") == "paper":
            events += fill_working(t, bars_for, now, step)
    for t in doc["trades"]:
        if t["status"] != "open" or t.get("mode") != "paper":
            continue
        opened = ts(parse_time(t["opened_at"]))
        flat = ts(parse_time(t["flat_by"]))
        tps = t.get("take_profits") or []
        levels = [(tp["price"], tp["size"] / t["size"]) for tp in tps] or [(t["target"], 1.0)]
        w = Walk(t["side"], t["fill"], t.get("stop_initial", t["stop"]), levels, bool(t.get("trail_stop")))
        fills = []
        if t.get("fill_bar"):           # a limit / stop order: the stop counts in the bar it filled in
            fills += [(k, p, parse_time(t["opened_at"])) for k, p, _ in w.fill_bar(t["fill_bar"]["h"], t["fill_bar"]["l"])]
        # bars that START at or after the fill: the bar we filled in is not replayed
        start = (opened + step - 1) // step * step
        bars = [b for b in bars_for(t["coin"], from_ts(start)) if b["t"] >= start and b["t"] + step <= ts(now)]
        for b in bars:
            if w.done:
                break
            if b["t"] + step > flat:
                break
            for kind, px, _ in w.bar(b["h"], b["l"]):
                fills.append((kind, px, from_ts(b["t"] + step)))
            if w.done:
                break
        if not w.done and ts(now) >= flat:
            done = [b for b in bars if b["t"] + step <= flat]
            px = done[-1]["c"] if done else t["fill"]
            fills += [(k, p, parse_time(t["flat_by"])) for k, p, _ in w.close(px)]
        known = len(t.get("fills", []))
        for kind, px, when in fills[known:]:
            if kind.startswith("tp") and tps and kind != "tp%d" % len(tps):
                size = tps[int(kind[2:]) - 1]["size"]
            else:
                size = size_left(t)
            if kind.startswith("tp"):
                kind = "target" if not tps else kind
            f = {"kind": kind, "price": px, "size": size, "at": iso(when),
                 "pnl": round(pnl(t, px, fee_bps, size), 2)}
            t.setdefault("fills", []).append(f)
            t.setdefault("stop_initial", t["stop"])
            t["stop"] = w.stop if not w.done else t["stop"]
            t["pnl"] = round(sum(x["pnl"] for x in t["fills"]), 2)
            left = size_left(t)
            sign = 1 if t["side"] == "buy" else -1
            fee = float(fee_bps) / 10000
            t["loss_at_stop"] = round(left * (sign * (t["fill"] - t["stop"]) + fee * (t["fill"] + t["stop"])), 2)
            if left <= 1e-12:
                trailed = kind == "stop" and any(x["kind"].startswith("tp") for x in t["fills"])
                reason = "trailing stop" if trailed else kind
                t.update(status="closed", exit=px, exit_reason=reason, closed_at=iso(when), loss_at_stop=0.0)
            events.append((t, f))
    return events


def describe(doc, prices=None, fee_bps=4.5):
    lines = []
    for t in doc["trades"]:
        if t["status"] == "working":
            lines.append("WAIT   %s %s %s %s %s at %s [%s] until %s UTC, stop %s" % (
                t["id"], t["side"].upper(), t.get("entry_type", "limit").upper(), t["size"], t["coin"], t["entry"],
                t["mode"], (t.get("valid_until") or t["flat_by"])[11:16], t["stop"]))
            continue
        if t["status"] == "cancelled":
            lines.append("NOFILL %s %s %s %s at %s [%s]: the price never came back, cancelled at %s" % (
                t["id"], t["side"].upper(), t["size"], t["coin"], t["entry"], t["mode"], (t.get("closed_at") or "")[11:16]))
            continue
        head = "%s %s %s %s @ %s" % (t["id"], t["side"].upper(), t["size"], t["coin"], t["fill"])
        if t["status"] in OPEN:
            extra = ""
            if prices and t["coin"] in prices:
                extra = ", now %s (%s unrealized)" % (prices[t["coin"]], usd(
                    pnl(t, prices[t["coin"]], fee_bps, size_left(t))))
            if t.get("take_profits"):
                done = {f["kind"] for f in t.get("fills", [])}
                tgt = "TPs " + ", ".join("%s%s" % (tp["price"], " (hit)" if "tp%d" % k in done else "")
                                         for k, tp in enumerate(t["take_profits"], 1))
                if t.get("fills"):
                    tgt += ", %s left, realized %s" % (size_left(t), usd(t.get("pnl", 0.0)))
            else:
                tgt = "target %s" % t["target"]
            lines.append("%-6s %s [%s] stop %s, %s, flat by %s%s" % (
                "OPEN" if t["status"] == "open" else "FILL?", head, t["mode"], t["stop"], tgt,
                t["flat_by"][11:16] + " UTC", extra))
        else:
            lines.append("CLOSED %s [%s] -> %s at %s (%s): %s" % (
                head, t["mode"], t.get("exit_reason"), t.get("exit"), (t.get("closed_at") or "")[:16],
                usd(t.get("pnl", 0))))
    return "\n".join(lines) or "No trades yet."
