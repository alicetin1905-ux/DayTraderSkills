"""Chart Scanner: one table for your coins, from the last 5,000 five-minute bars.

Per coin: price, change since the session open and over 24h, the day's range
and daily ATR %, RSI(14) on the hourly and the 5-minute bars, where the price
sits in its 7-day range, funding, and every setup's status this session:
orb (the opening-range breakout), bounce (oversold bounce), and a breakout of
the previous session's high or low. Hits are written to trader/watchlist.json.
"""
import datetime

from . import setups
from .core import DAY, from_ts, hm, iso, ts
from .data import funding_apr


def scan_coin(coin, bars, now, cfg, open_, end, meta_row=None):
    step = 300
    closed = [b for b in bars if b["t"] + step <= ts(now)]
    if not closed:
        return {"coin": coin, "error": "no bars"}, []
    px = closed[-1]["c"]
    day_ago = [b for b in closed if b["t"] <= ts(now - DAY)]
    sess = setups.in_window(closed, open_, end)
    hist = [b for b in closed if b["t"] < ts(open_)]
    hourly = setups.resample(closed, 3600)
    daily = setups.resample(closed, 86400, ts(open_) % 86400)
    week = [b for b in closed if b["t"] >= ts(now - 7 * DAY)]
    hi7, lo7 = max(b["h"] for b in week), min(b["l"] for b in week)
    r1h = setups.rsi([b["c"] for b in hourly])[-1]
    r5 = setups.rsi([b["c"] for b in closed[-200:]])[-1]
    datr = setups.atr(daily[:-1] if len(daily) > 1 else daily, n=min(14, max(1, len(daily) - 2)))
    row = {
        "coin": coin, "price": px, "as_of": iso(from_ts(closed[-1]["t"] + step)),
        "session_change_pct": round((px / sess[0]["o"] - 1) * 100, 2) if sess else None,
        "change_24h_pct": round((px / day_ago[-1]["c"] - 1) * 100, 2) if day_ago else None,
        "session_high": max(b["h"] for b in sess) if sess else None,
        "session_low": min(b["l"] for b in sess) if sess else None,
        "daily_atr_pct": round(datr / px * 100, 2) if datr else None,
        "rsi_1h": round(r1h, 1) if r1h is not None else None,
        "rsi_5m": round(r5, 1) if r5 is not None else None,
        "range_7d_pos_pct": round((px - lo7) / (hi7 - lo7) * 100) if hi7 > lo7 else None,
        "high_7d": hi7, "low_7d": lo7,
    }
    if meta_row and meta_row.get("funding") is not None:
        row["funding_apr_pct"] = round(funding_apr(meta_row["funding"]), 1)
    direction = "both" if cfg["allow_short"] else "long"
    hits, status = [], {}
    for setup in ("orb", "bounce"):
        r = setups.evaluate(closed, now, open_, end, cfg, setup, direction, history=hist[-60:])
        status[setup] = r["status"]
        if setup == "orb" and r.get("or_high") is not None:
            row["or_high"], row["or_low"] = r["or_high"], r.get("or_low")
        if r["status"] == "triggered":
            hits.append({"coin": coin, "setup": setup, "side": r["side"], "entry": r["entry"],
                         "at": hm(r["entry_time"]), "level": r.get("level")})
    prev = [b for b in closed if ts(open_ - DAY) <= b["t"] < ts(open_)]
    if prev:
        ph, pl = max(b["h"] for b in prev), min(b["l"] for b in prev)
        row["prev_high"], row["prev_low"] = ph, pl
        for side, lvl in (("long", ph),) + ((("short", pl),) if cfg["allow_short"] else ()):
            r = setups.evaluate(closed, now, open_, end, cfg, "breakout", side, lvl, history=hist[-1:])
            if r["status"] == "triggered":
                hits.append({"coin": coin, "setup": "breakout", "side": side, "entry": r["entry"],
                             "at": hm(r["entry_time"]), "level": lvl,
                             "note": "previous session's %s" % ("high" if side == "long" else "low")})
                status["breakout"] = "triggered"
        status.setdefault("breakout", "waiting" if now < open_ + datetime.timedelta(
            hours=float(cfg["entry_window_hours"])) else "expired")
    row["setups"] = status
    return row, hits


def describe(rows, hits, open_label):
    head = "%-5s %12s %8s %8s %7s %6s %6s %6s %8s  %s" % (
        "coin", "price", "sess %", "24h %", "ATR %", "RSI1h", "RSI5m", "7d %", "fund/yr", "orb / bounce / breakout")
    lines = ["Session opened %s" % open_label, head]
    for r in rows:
        if "error" in r:
            lines.append("%-5s %s" % (r["coin"], r["error"]))
            continue

        def f(x, spec):
            return spec % x if x is not None else "n/a"
        s = r["setups"]
        lines.append("%-5s %12s %8s %8s %7s %6s %6s %6s %8s  %s / %s / %s" % (
            r["coin"], setups.fmt(r["price"]), f(r["session_change_pct"], "%+.2f"), f(r["change_24h_pct"], "%+.2f"),
            f(r["daily_atr_pct"], "%.2f"), f(r["rsi_1h"], "%.0f"), f(r["rsi_5m"], "%.0f"),
            f(r["range_7d_pos_pct"], "%d"), f(r.get("funding_apr_pct"), "%+.1f"),
            s.get("orb"), s.get("bounce"), s.get("breakout", "n/a")))
    lines.append("")
    if hits:
        lines.append("Setups that fired this session:")
        for h in hits:
            lines.append("  %s %s %s: close %s at %s UTC%s" % (
                h["coin"], h["setup"], h["side"], setups.fmt(h["entry"]), h["at"],
                " (%s %s)" % (h.get("note", "level"), setups.fmt(h["level"])) if h.get("level") else ""))
    else:
        lines.append("No setup has fired this session.")
    lines.append("7d % = where the price sits in its 7-day range (0 = the low, 100 = the high).")
    return "\n".join(lines)
