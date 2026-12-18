"""Indicators and the entry rules, shared by the scanner, the entry timer and the
Time Machine's history replay.

Only CLOSED bars count. A wick through a level in the middle of a bar is not
an entry; a bar that closes beyond it is.

Setups (long by default; "short" mirrors each rule, "both" takes the first):
  orb       opening-range breakout: the high and low of the first or_minutes
            after the session open; trigger = the first closed bar after the
            range whose close is above the high (short: below the low).
  breakout  a level you give: trigger = the first closed bar that crosses it
            (previous close at or below, this close above; short: mirrored).
  bounce    oversold bounce: RSI(14) on the bars dipped under 30 within the
            last 12 bars, then a bar closes above the previous bar's high
            (short: RSI over 70, then a close below the previous low).

Entry mode (config "entry_mode", orb and breakout only):
  breakout  enter at the close of the bar that breaks out (default).
  retest    after the breakout, wait for a pullback: a limit order at the level
            (the range high for a long orb) that fills when a later bar trades
            back to it, within retest_bars bars (12 = 1 hour) and the entry
            window. Status "retest" while it waits; "expired" if the price never
            came back. The entry is then the level itself, and the bar that
            filled it is the trigger bar.
"""
import datetime

from .core import INTERVALS, TraderError, from_ts, hm, ts

SETUPS = ("orb", "breakout", "bounce")
RSI_N = 14
ATR_N = 14
BOUNCE_LOOKBACK = 12


# ------------------------------------------------------------ indicators

def rsi(closes, n=RSI_N):
    """Wilder's RSI for every close (None until there are n changes)."""
    out = [None] * len(closes)
    if len(closes) <= n:
        return out
    gains = losses = 0.0
    for i in range(1, n + 1):
        d = closes[i] - closes[i - 1]
        gains += max(d, 0)
        losses += max(-d, 0)
    ag, al = gains / n, losses / n
    out[n] = 100.0 if al == 0 else 100 - 100 / (1 + ag / al)
    for i in range(n + 1, len(closes)):
        d = closes[i] - closes[i - 1]
        ag = (ag * (n - 1) + max(d, 0)) / n
        al = (al * (n - 1) + max(-d, 0)) / n
        out[i] = 100.0 if al == 0 else 100 - 100 / (1 + ag / al)
    return out


def atr(bars, n=ATR_N):
    """Wilder's average true range of the last bar (None with too few bars)."""
    if len(bars) < n + 1:
        return None
    trs = []
    for i in range(1, len(bars)):
        h, l, pc = bars[i]["h"], bars[i]["l"], bars[i - 1]["c"]
        trs.append(max(h - l, abs(h - pc), abs(l - pc)))
    a = sum(trs[:n]) / n
    for tr in trs[n:]:
        a = (a * (n - 1) + tr) / n
    return a


def resample(bars, step, offset=0):
    """Group bars into bigger ones of `step` seconds (aligned to offset)."""
    out = []
    for b in bars:
        k = (b["t"] - offset) // step * step + offset
        if out and out[-1]["t"] == k:
            o = out[-1]
            o["h"] = max(o["h"], b["h"])
            o["l"] = min(o["l"], b["l"])
            o["c"] = b["c"]
            o["v"] += b["v"]
        else:
            out.append({"t": k, "o": b["o"], "h": b["h"], "l": b["l"], "c": b["c"], "v": b["v"]})
    return out


# ------------------------------------------------------------- sessions

def in_window(bars, start, end):
    a, b = ts(start), ts(end)
    return [x for x in bars if a <= x["t"] < b]


def opening_range(sbars, open_, or_minutes):
    cut = ts(open_) + int(or_minutes) * 60
    rng = [b for b in sbars if b["t"] < cut]
    if not rng:
        return None
    return {"high": max(b["h"] for b in rng), "low": min(b["l"] for b in rng),
            "bars": len(rng), "end": from_ts(cut)}


def _sides(direction):
    if direction == "both":
        return ("long", "short")
    if direction in ("long", "short"):
        return (direction,)
    raise TraderError("direction must be long, short or both")


def evaluate(bars, now, open_, end, cfg, setup="orb", direction="long", level=None,
             interval="5m", history=None):
    """Where a setup stands at `now`, from closed bars of the session [open_, end).

    `history` = closed bars before the session (warm-up for RSI). Returns a dict
    with status: forming | waiting | triggered | expired | no-data.
    """
    if setup not in SETUPS:
        raise TraderError("setup must be one of %s" % ", ".join(SETUPS))
    step = INTERVALS[interval]
    sides = _sides(direction)
    deadline = open_ + datetime.timedelta(hours=float(cfg["entry_window_hours"]))
    deadline = min(deadline, end)
    sbars = [b for b in in_window(bars, open_, end) if b["t"] + step <= ts(now)]
    res = {"setup": setup, "direction": direction, "interval": interval,
           "session_open": open_, "session_end": end, "deadline": deadline,
           "bars": len(sbars), "last": sbars[-1] if sbars else None}
    if setup == "orb":
        or_end = open_ + datetime.timedelta(minutes=int(cfg["or_minutes"]))
        res["or_minutes"] = int(cfg["or_minutes"])
        if now < or_end:
            res["status"] = "forming"
            rng = opening_range(sbars, open_, cfg["or_minutes"])
            if rng:
                res["or_high"], res["or_low"] = rng["high"], rng["low"]
            res["note"] = "the opening range is forming until %s UTC" % hm(or_end)
            return res
        rng = opening_range(sbars, open_, cfg["or_minutes"])
        if not rng:
            res["status"] = "no-data"
            res["note"] = "no bars in the opening range"
            return res
        res["or_high"], res["or_low"] = rng["high"], rng["low"]
        res["or_mid"] = (rng["high"] + rng["low"]) / 2
        candidates = [b for b in sbars if b["t"] >= ts(or_end)]
        levels = {"long": rng["high"], "short": rng["low"]}
        trig = _first_cross(candidates, levels, sides, step, deadline, need_prev=False)
    elif setup == "breakout":
        if level is None:
            raise TraderError("breakout needs --level PRICE")
        levels = {"long": float(level), "short": float(level)}
        res["level"] = float(level)
        prev = (history or [])[-1:]
        trig = _first_cross(prev + sbars, levels, sides, step, deadline, need_prev=True, after=ts(open_))
    else:
        trig = _bounce(history or [], sbars, sides, step, deadline)
        levels = None
    if trig and setup in ("orb", "breakout") and cfg.get("entry_mode") == "retest":
        return _retest(res, trig, sbars, now, deadline, step, int(cfg.get("retest_bars") or 12))
    if trig:
        b, side, lvl = trig
        res.update(status="triggered", side=side, trigger_bar=b, entry=b["c"],
                   entry_time=from_ts(b["t"] + step), level=lvl if lvl is not None else res.get("level"))
        return res
    if now >= deadline:
        res["status"] = "expired"
        res["note"] = "no trigger before the entry window closed at %s UTC" % hm(deadline)
        return res
    if not sbars:
        res["status"] = "no-data"
        res["note"] = "no closed bars in this session yet"
        return res
    res["status"] = "waiting"
    last = sbars[-1]["c"]
    if levels:
        dist = []
        for s in sides:
            lv = levels[s]
            dist.append("%s needs a close %s %s (%.2f %% away)" % (
                s, "above" if s == "long" else "below", fmt(lv), abs(lv - last) / last * 100))
        res["note"] = "; ".join(dist)
    else:
        r = rsi([b["c"] for b in (history or []) + sbars])
        res["rsi"] = r[-1]
        res["note"] = "RSI(14) %.1f: waiting for %s" % (r[-1] or 0, " / ".join(
            "a dip under 30 and a close above the prior high" if s == "long"
            else "a push over 70 and a close below the prior low" for s in sides))
    return res


def _retest(res, trig, sbars, now, deadline, step, nbars):
    """After the breakout bar b: the first later bar that trades back to the level fills a
    limit order there. Until then status "retest"; past retest_until, "expired"."""
    b, side, lvl = trig
    until = min(deadline, from_ts(b["t"] + step + nbars * step))
    res.update(side=side, level=lvl, entry=lvl, entry_mode="retest", breakout_bar=b,
               breakout_time=from_ts(b["t"] + step), breakout_close=b["c"], retest_until=until)
    for x in sbars:
        if x["t"] <= b["t"] or x["t"] + step > ts(until):
            continue
        if (x["l"] <= lvl) if side == "long" else (x["h"] >= lvl):
            res.update(status="triggered", trigger_bar=x, entry_time=from_ts(x["t"] + step),
                       note="broke out at %s UTC (close %s), filled on the retest of %s at %s UTC" % (
                           hm(res["breakout_time"]), fmt(b["c"]), fmt(lvl), hm(from_ts(x["t"] + step))))
            return res
    if now >= until:
        res["status"] = "expired"
        res["note"] = "broke out at %s UTC (close %s) but never came back to %s by %s UTC: no trade" % (
            hm(res["breakout_time"]), fmt(b["c"]), fmt(lvl), hm(until))
    else:
        res["status"] = "retest"
        res["note"] = "broke out at %s UTC (close %s); a limit %s at %s waits for the pullback until %s UTC" % (
            hm(res["breakout_time"]), fmt(b["c"]), "buy" if side == "long" else "sell", fmt(lvl), hm(until))
    return res


def _first_cross(bars, levels, sides, step, deadline, need_prev, after=None):
    dl = ts(deadline)
    for i, b in enumerate(bars):
        if after is not None and b["t"] < after:
            continue
        if b["t"] + step > dl:
            break
        for s in sides:
            lv = levels[s]
            if need_prev:
                if i == 0:
                    continue
                pc = bars[i - 1]["c"]
                hit = (pc <= lv < b["c"]) if s == "long" else (pc >= lv > b["c"])
            else:
                hit = b["c"] > lv if s == "long" else b["c"] < lv
            if hit:
                return b, s, lv
    return None


def _bounce(history, sbars, sides, step, deadline):
    allb = history + sbars
    r = rsi([b["c"] for b in allb])
    start = len(history)
    dl = ts(deadline)
    for i in range(max(start, 1), len(allb)):
        b = allb[i]
        if b["t"] + step > dl:
            break
        window = [x for x in r[max(0, i - BOUNCE_LOOKBACK):i] if x is not None]
        if not window:
            continue
        for s in sides:
            if s == "long" and min(window) < 30 and b["c"] > allb[i - 1]["h"]:
                return b, s, allb[i - 1]["h"]
            if s == "short" and max(window) > 70 and b["c"] < allb[i - 1]["l"]:
                return b, s, allb[i - 1]["l"]
    return None


def fmt(x):
    x = float(x)
    if x >= 1000:
        return "{:,.1f}".format(x)
    if x >= 10:
        return "{:,.3f}".format(x)
    return "{:,.4f}".format(x)
