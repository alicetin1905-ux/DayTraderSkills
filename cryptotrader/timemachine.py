"""Time Machine: replays a planned trade before you risk a dollar.

1. The pool. 5-minute bars of every FULL past session in the data (at least
   95 % of its bars present; today is left out). Each bar becomes ratios to
   the previous bar's close: (high, low, close) / previous close, filed under
   its slot (minutes since the session open / 5).
2. One replay starts at the entry price and walks the slots after the entry
   bar up to the flat-by time. For slot i it draws a past bar from slot
   i + randint(-window, window) (same time of day, give or take 10 minutes)
   and scales it to the current price. The stop is checked before the target
   in every bar, so a bar that touches both counts as the stop.
3. Outcomes: target, stop, or neither (still open at the flat-by time; its R
   is (price then - entry) / risk). 10,000 replays, seed 19 by default: same
   plan, same data, same seed = the same numbers on any machine.
4. History: the plan's own rule (same setup, same stop and target rules) re-run
   on every one of those past sessions, as if you had traded it each day.

The verdict compares the target's share of decided replays, target / (target
+ stop), with the share you need to break even at the plan's reward:risk after
fees: (1 + fee R) / (1 + target R). Under 5 points apart: a coin flip. 5 to 15:
leans. 15 or more: strongly.

Hyperliquid keeps the latest 5,000 bars (about 17 days of 5-minute bars);
--source coinbase pages back 60 days. It refuses with fewer than 10 sessions.
A simulation built from the coin's own recent bars is not a prediction: a
hack, a listing, a liquidation cascade or a macro print can do what the last
few weeks never did.
"""
import datetime
import random

from . import setups
from .core import DAY, INTERVALS, TraderError, iso, parse_time, session_open_on, ts
from .exitplan import parse_rule, stop_price, target_price

MIN_SESSIONS = 10
FULL = 0.95
COIN_FLIP = 5.0
STRONG = 15.0
MANY_NEITHER = 0.40


def past_sessions(bars, plan_open, spec, step, max_sessions=60):
    """[(open, end, [bars])] for full sessions that end at or before plan_open, oldest first."""
    out = []
    end = plan_open
    by_t = {b["t"]: b for b in bars}
    first_t = bars[0]["t"] if bars else ts(plan_open)
    while len(out) < max_sessions:
        open_ = session_open_on(end.date() - DAY, spec)
        if open_ >= end:
            open_ = session_open_on(end.date() - 2 * DAY, spec)
        if ts(open_) < first_t:
            break
        nslots = int((end - open_).total_seconds()) // step
        sb = [by_t[t] for t in range(ts(open_), ts(end), step) if t in by_t]
        if len(sb) >= FULL * nslots:
            out.append((open_, end, sb))
        end = open_
    out.reverse()
    return out


def build_pool(bars, sessions, step):
    by_t = {b["t"]: b for b in bars}
    pool = {}
    for open_, end, sb in sessions:
        o = ts(open_)
        for b in sb:
            prev = by_t.get(b["t"] - step)
            if not prev or prev["c"] <= 0:
                continue
            pc = prev["c"]
            pool.setdefault((b["t"] - o) // step, []).append((b["h"] / pc, b["l"] / pc, b["c"] / pc))
    return pool


def simulate(pool, entry, stop, target, first, last, side, replays=10000, seed=19, window=2):
    """Replays slots first..last (inclusive). Returns outcome counts, R list and closes."""
    long_ = side == "long"
    risk = abs(entry - stop)
    r_target = abs(target - entry) / risk
    slots = sorted(pool)
    lo_s, hi_s = slots[0], slots[-1]
    rng = random.Random(seed)
    randint, choice = rng.randint, rng.choice
    counts = {"target": 0, "stop": 0, "neither": 0}
    Rs, finals = [], []
    for _ in range(replays):
        p = entry
        out = None
        for i in range(first, last + 1):
            j = i if window == 0 else min(hi_s, max(lo_s, i + randint(-window, window)))
            bucket = pool.get(j) or pool.get(i)
            if not bucket:
                continue
            h, l, c = choice(bucket)
            hi, lo = p * h, p * l
            if long_:
                if lo <= stop:
                    out = "stop"
                elif hi >= target:
                    out = "target"
            else:
                if hi >= stop:
                    out = "stop"
                elif lo <= target:
                    out = "target"
            if out:
                break
            p = p * c
        if out == "target":
            Rs.append(r_target)
            finals.append(target)
        elif out == "stop":
            Rs.append(-1.0)
            finals.append(stop)
        else:
            out = "neither"
            Rs.append(((p - entry) if long_ else (entry - p)) / risk)
            finals.append(p)
        counts[out] += 1
    return counts, Rs, finals, r_target


def replay_history(bars, sessions, plan, cfg, step):
    """The plan's own rule on each past session. Returns per-session results."""
    side = plan["side"]
    sign = 1 if side == "long" else -1
    srule = parse_rule(plan["stop_rule"], "stop")
    trule = parse_rule(plan["target_rule"], "target")
    # absolute price rules become the same distance from the entry
    if srule[0] == "price":
        srule = ("pct", abs(plan["entry"] - plan["stop"]) / plan["entry"] * 100)
    if trule[0] == "price":
        trule = ("pct", abs(plan["target"] - plan["entry"]) / plan["entry"] * 100)
    plan_open = parse_time(plan["session_open"])
    flat_off = parse_time(plan["flat_by"]) - plan_open
    level_ratio = None
    if plan["setup"] == "breakout" and plan.get("level"):
        open_bar = [b for b in bars if b["t"] >= ts(plan_open)][:1]
        if open_bar:
            level_ratio = plan["level"] / open_bar[0]["o"]
    by_idx = {b["t"]: i for i, b in enumerate(bars)}
    out = []
    for open_, end, sb in sessions:
        hist = [b for b in bars if ts(open_) - 60 * step <= b["t"] < ts(open_)]
        level = sb[0]["o"] * level_ratio if level_ratio else None
        if plan["setup"] == "breakout" and level is None:
            continue
        r = setups.evaluate(bars, end, open_, end, cfg, plan["setup"], side, level,
                            plan.get("interval", "5m"), hist)
        if r["status"] != "triggered":
            out.append({"date": open_.date().isoformat(), "outcome": "no trigger"})
            continue
        entry = r["entry"]
        i0 = by_idx[r["trigger_bar"]["t"]]
        a = setups.atr(bars[max(0, i0 - 60):i0 + 1]) if srule[0] == "atr" else None
        try:
            stop = float(stop_price(srule, entry, side, r.get("or_high"), r.get("or_low"), a))
        except TraderError:
            continue
        if sign * (entry - stop) <= 0:
            continue
        target = float(target_price(trule, entry, stop, side))
        flat = open_ + flat_off
        hold = float(cfg.get("max_hold_hours") or 0)
        if hold:
            flat = min(flat, r["entry_time"] + datetime.timedelta(hours=hold))
        risk = abs(entry - stop)
        res = None
        last_c = entry
        for b in bars[i0 + 1:]:
            if b["t"] + step > ts(flat):
                break
            if side == "long":
                res = "stop" if b["l"] <= stop else "target" if b["h"] >= target else None
            else:
                res = "stop" if b["h"] >= stop else "target" if b["l"] <= target else None
            last_c = b["c"]
            if res:
                break
        R = (abs(target - entry) / risk if res == "target" else -1.0 if res == "stop"
             else sign * (last_c - entry) / risk)
        out.append({"date": open_.date().isoformat(), "outcome": res or "neither",
                    "entry_time": r["entry_time"].strftime("%H:%M"), "entry_at": iso(r["entry_time"]), "entry": entry,
                    "R": round(R, 3)})
    return out


def pctl(xs, q):
    s = sorted(xs)
    return s[min(len(s) - 1, int(q * len(s)))]


def run(plan, bars, cfg, replays=None, seed=None, window=2, source=None):
    step = INTERVALS[plan.get("interval", "5m")]
    if step != 300:
        raise TraderError("the Time Machine uses 5-minute bars")
    replays = int(replays or cfg["replays"])
    seed = int(cfg["seed"] if seed is None else seed)
    spec = cfg["session_open"]
    plan_open = parse_time(plan["session_open"])
    entry_time = parse_time(plan["entry_time"])
    flat = parse_time(plan["flat_by"])
    sessions = past_sessions(bars, plan_open, spec, step)
    if len(sessions) < MIN_SESSIONS:
        raise TraderError("only %d full past sessions in the data, the Time Machine needs %d: "
                          "try --source coinbase for 60 days" % (len(sessions), MIN_SESSIONS))
    pool = build_pool(bars, sessions, step)
    first = (ts(entry_time) - ts(plan_open)) // step       # the first bar after the entry bar
    last = (ts(flat) - ts(plan_open)) // step - 1          # the last bar that closes by the flat time
    if last < first:
        raise TraderError("no time left: the flat-by time %s is at or before the entry" % iso(flat))
    counts, Rs, finals, r_target = simulate(pool, plan["entry"], plan["stop"], plan["target"],
                                            first, last, plan["side"], replays, seed, window)
    hist = replay_history(bars, sessions, plan, cfg, step)
    fired = [h for h in hist if h["outcome"] != "no trigger"]
    hc = {k: sum(1 for h in fired if h["outcome"] == k) for k in ("target", "stop", "neither")}
    n = float(replays)
    avg_r = sum(Rs) / n
    fee_r = plan.get("fee_r", 0.0)
    decided = counts["target"] + counts["stop"]
    share = counts["target"] / decided * 100 if decided else 0.0
    breakeven = (1 + fee_r) / (1 + r_target) * 100
    gap = share - breakeven
    if not decided:
        verdict = "No replay reached the stop or the target before the flat-by time."
    elif abs(gap) < COIN_FLIP:
        verdict = "Close to a coin flip" if abs(r_target - 1) < 0.05 else "Close to break-even"
    elif gap > 0:
        verdict = "Strongly toward the target" if gap >= STRONG else "Leans toward the target"
    else:
        verdict = "Strongly toward the stop" if -gap >= STRONG else "Leans toward the stop"
    notes = []
    if counts["neither"] / n > MANY_NEITHER:
        notes.append("%.0f %% of the replays hit neither: the price at the flat-by time decides those, "
                     "the target may be far for the time left" % (counts["neither"] / n * 100))
    if (avg_r - fee_r > 0) != (gap > 0) and decided and abs(gap) >= COIN_FLIP:
        notes.append("the average R after fees (%+.2f) points the other way" % (avg_r - fee_r))
    return {
        "coin": plan["coin"], "side": plan["side"], "setup": plan["setup"],
        "entry": plan["entry"], "stop": plan["stop"], "target": plan["target"],
        "entry_time": plan["entry_time"], "flat_by": plan["flat_by"],
        "replays": replays, "seed": seed, "window": window, "bars_left": last - first + 1,
        "pool_sessions": len(sessions),
        "pool_from": sessions[0][0].date().isoformat(), "pool_to": sessions[-1][0].date().isoformat(),
        "target_pct": round(counts["target"] / n * 100, 1),
        "stop_pct": round(counts["stop"] / n * 100, 1),
        "neither_pct": round(counts["neither"] / n * 100, 1),
        "target_r": round(r_target, 3), "avg_r": round(avg_r, 3), "fee_r": fee_r,
        "avg_r_after_fees": round(avg_r - fee_r, 3),
        "share_target": round(share, 1), "breakeven_share": round(breakeven, 1),
        "price_at_flat": {"p5": pctl(finals, 0.05), "p50": pctl(finals, 0.5), "p95": pctl(finals, 0.95)},
        "verdict": verdict, "notes": notes,
        "history": {"sessions": len(hist), "fired": len(fired), **hc,
                    "avg_r": round(sum(h["R"] for h in fired) / len(fired), 3) if fired else None,
                    "days": hist},
        "source": source,
    }


def describe(r):
    h = r["history"]
    lines = [
        "%s %s %s: entry %s, stop %s, target %s (%.2fR), flat by %s" % (
            r["coin"], r["side"], r["setup"], r["entry"], r["stop"], r["target"], r["target_r"],
            r["flat_by"][11:16] + " UTC"),
        "%d replays (seed %d) of the next %d five-minute bars, drawn from %d full sessions (%s to %s):" % (
            r["replays"], r["seed"], r["bars_left"], r["pool_sessions"], r["pool_from"], r["pool_to"]),
        "  target first %5.1f %%" % r["target_pct"],
        "  stop first   %5.1f %%" % r["stop_pct"],
        "  neither      %5.1f %%  (still open at the flat-by time)" % r["neither_pct"],
        "  average %+.2fR, %+.2fR after fees; price at flat-by: 5 %% %s, median %s, 95 %% %s" % (
            r["avg_r"], r["avg_r_after_fees"], setups.fmt(r["price_at_flat"]["p5"]),
            setups.fmt(r["price_at_flat"]["p50"]), setups.fmt(r["price_at_flat"]["p95"])),
        "History: the same rule on those %d sessions fired %d times: %d target, %d stop, %d neither%s." % (
            h["sessions"], h["fired"], h["target"], h["stop"], h["neither"],
            "" if h["avg_r"] is None else " (average %+.2fR)" % h["avg_r"]),
        "Verdict: %s (target %.1f %% of decided replays, break-even after fees %.1f %%)." % (
            r["verdict"], r["share_target"], r["breakeven_share"]),
    ]
    for n_ in r["notes"]:
        lines.append("  note: " + n_)
    lines.append("A simulation from the coin's own recent bars, not a prediction.")
    return "\n".join(lines)

