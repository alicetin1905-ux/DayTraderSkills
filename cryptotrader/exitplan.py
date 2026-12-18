"""Exit Planner: the stop, the target and the flat-by time, set before the entry.

Stop rules (long; a short mirrors them):
  or-mid     the opening range's midpoint (orb only)          (default for orb)
  or         the far edge of the range: its low for a long
  atr[:K]    K x ATR(14) of the 5-minute bars below the entry (K = 1.5)   (default otherwise)
  pct:X      X % below the entry
  price:X    a price you give
Target rules: NR (1R, 1.5R, 2R: N times the risk), pct:X, price:X.  Default 1R.
Take-profit ladder: config "take_profits" ([[1.5, 35], [2.5, 25], [3.5, 40]])
replaces the one target with partial closes; a --target given by hand wins.
See ladder.py for the trailing stop.

Prices are rounded the way Hyperliquid accepts them (5 significant figures).
Fees: the taker fee (config fee_bps, per side) on the way in and the way out
is shown in dollars per coin and in R, because on a tight stop it is not small.
"""
from decimal import Decimal

from . import ladder
from .core import (D, TraderError, flat_by_of, iso, parse_time, round_px, stamp)

MIN_RISK_PCT = Decimal("0.05")     # a stop closer than 0.05 % of the price is inside the noise


def parse_rule(text, kind):
    t = str(text).strip().lower()
    if kind == "target" and t.endswith("r"):
        try:
            return ("r", D(t[:-1]))
        except Exception:
            raise TraderError("target %r: use 1R, 1.5R, pct:2 or price:X" % text)
    if kind == "stop" and t in ("or-mid", "or", "atr"):
        return (t, D("1.5") if t == "atr" else None)
    for name in (("atr", "pct", "price") if kind == "stop" else ("pct", "price")):
        if t.startswith(name + ":"):
            try:
                v = D(t.split(":", 1)[1])
            except Exception:
                raise TraderError("%s rule %r: the number after ':' is not a number" % (kind, text))
            if v <= 0:
                raise TraderError("%s rule %r must be above zero" % (kind, text))
            return (name, v)
    if kind == "stop":
        raise TraderError("stop %r: use or-mid, or, atr, atr:1.5, pct:1 or price:X" % text)
    raise TraderError("target %r: use 1R, 1.5R, 2R, pct:2 or price:X" % text)


def stop_price(rule, entry, side, or_high=None, or_low=None, atr=None):
    name, v = rule
    entry = D(entry)
    sign = 1 if side == "long" else -1
    if name == "or-mid":
        if or_high is None or or_low is None:
            raise TraderError("or-mid needs an opening range: use --stop atr or pct:X for this setup")
        return (D(or_high) + D(or_low)) / 2
    if name == "or":
        if or_high is None or or_low is None:
            raise TraderError("'or' needs an opening range: use --stop atr or pct:X for this setup")
        return D(or_low) if side == "long" else D(or_high)
    if name == "atr":
        if not atr:
            raise TraderError("no ATR: not enough bars before the entry")
        return entry - sign * v * D(atr)
    if name == "pct":
        return entry * (1 - sign * v / 100)
    return v


def target_price(rule, entry, stop, side):
    name, v = rule
    entry, stop = D(entry), D(stop)
    sign = 1 if side == "long" else -1
    if name == "r":
        return entry + sign * v * abs(entry - stop)
    if name == "pct":
        return entry * (1 + sign * v / 100)
    return v


def compute(coin, side, entry, stop_rule, target_rule, fee_bps, meta=None,
            or_high=None, or_low=None, atr=None, min_rr=1.0):
    entry = round_px(entry, coin, meta)
    stop = round_px(stop_price(stop_rule, entry, side, or_high, or_low, atr), coin, meta)
    sign = 1 if side == "long" else -1
    if sign * (entry - stop) <= 0:
        raise TraderError("the stop %s is on the wrong side of the entry %s for a %s"
                          % (stop, entry, side))
    risk = abs(entry - stop)
    if risk / entry * 100 < MIN_RISK_PCT:
        raise TraderError("the stop is %.3f %% from the entry: inside the spread's noise, widen it"
                          % (risk / entry * 100))
    target = round_px(target_price(target_rule, entry, stop, side), coin, meta)
    if sign * (target - entry) <= 0:
        raise TraderError("the target %s is on the wrong side of the entry %s" % (target, entry))
    reward = abs(target - entry)
    fee = D(fee_bps) / 10000
    fee_target = fee * (entry + target)          # per coin, in and out
    fee_stop = fee * (entry + stop)
    rr = reward / risk
    net_rr = (reward - fee_target) / (risk + fee_stop)
    warnings = []
    if float(rr) < float(min_rr):
        warnings.append("reward:risk %.2f is under your minimum %.2f: trader-risk will block it"
                        % (rr, min_rr))
    if float(fee_stop / risk) > 0.15:
        warnings.append("fees are %.0f %% of the risk: a wider stop (and a smaller size) costs less"
                        % (fee_stop / risk * 100))
    return {
        "coin": coin, "side": side, "entry": float(entry), "stop": float(stop), "target": float(target),
        "risk_per_coin": float(risk), "reward_per_coin": float(reward),
        "risk_pct": round(float(risk / entry * 100), 3), "reward_risk": round(float(rr), 3),
        "fee_bps": float(fee_bps), "fee_per_coin_at_stop": float(fee_stop),
        "fee_per_coin_at_target": float(fee_target), "fee_r": round(float(fee_stop / risk), 3),
        "net_reward_risk": round(float(net_rr), 3), "warnings": warnings,
    }


def add_ladder(plan, levels, trail, min_rr, meta=None):
    """Partial take-profits: prices per level, and reward:risk as the weighted average
    when every level fills (fees included in the net figure)."""
    coin, side = plan["coin"], plan["side"]
    entry, stop = D(plan["entry"]), D(plan["stop"])
    risk = abs(entry - stop)
    fee = D(plan["fee_bps"]) / 10000
    tps, rr, net = [], D(0), D(0)
    for r, pct in levels:
        px = round_px(target_price(("r", D(str(r))), entry, stop, side), coin, meta)
        w = D(str(pct)) / 100
        rr += w * abs(px - entry) / risk
        net += w * (abs(px - entry) - fee * (entry + px))
        tps.append({"r": r, "pct": pct, "price": float(px)})
    net_rr = net / (risk + D(str(plan["fee_per_coin_at_stop"])))
    plan.update(take_profits=tps, trail_stop=trail, target=tps[-1]["price"],
                reward_risk=round(float(rr), 3), net_reward_risk=round(float(net_rr), 3))
    plan["warnings"] = [w for w in plan["warnings"] if not w.startswith("reward:risk")]
    if float(rr) < float(min_rr):
        plan["warnings"].append("reward:risk %.2f (all take-profits) is under your minimum %.2f" % (rr, min_rr))
    return plan


def build(entry_doc, cfg, stop=None, target=None, meta=None, atr_value=None, now=None):
    """entry_doc: what /crypto-entry wrote (or the same fields from flags)."""
    side = entry_doc.get("side") or "long"
    setup = entry_doc.get("setup", "orb")
    stop = stop or ("or-mid" if setup == "orb" and entry_doc.get("or_high") is not None else "atr")
    levels = [] if target else ladder.config_levels(cfg)
    if levels:
        target = "%gR" % levels[-1][0]
    target = target or cfg.get("default_target") or "1R"
    srule, trule = parse_rule(stop, "stop"), parse_rule(target, "target")
    plan = compute(entry_doc["coin"], side, entry_doc["entry"], srule, trule, cfg["fee_bps"], meta,
                   entry_doc.get("or_high"), entry_doc.get("or_low"), atr_value, cfg["min_reward_risk"])
    if levels:
        add_ladder(plan, levels, bool(cfg.get("trail_stop", True)), cfg["min_reward_risk"], meta)
        target = "ladder " + ladder.label(levels)
    open_ = parse_time(entry_doc["session_open"])
    end = parse_time(entry_doc["session_end"])
    et = parse_time(entry_doc["entry_time"]) if entry_doc.get("entry_time") else now
    flat = flat_by_of(open_, end, cfg, et)
    plan.update({
        "setup": setup, "stop_rule": stop, "target_rule": target,
        "entry_time": iso(et) if et else None, "flat_by": iso(flat),
        "session_open": iso(open_), "session_end": iso(end),
        "or_high": entry_doc.get("or_high"), "or_low": entry_doc.get("or_low"),
        "level": entry_doc.get("level"), "interval": entry_doc.get("interval", "5m"),
        "atr": atr_value, "status": entry_doc.get("status", "triggered"),
        "created_at": iso(now) if now else None, "source": entry_doc.get("source"),
    })
    if entry_doc.get("entry_mode") == "retest":
        plan.update({k: entry_doc.get(k) for k in ("entry_mode", "breakout_time", "breakout_close", "valid_until",
                                                    "fill_bar")})
    return plan


def describe(p):
    side = "Buy (long)" if p["side"] == "long" else "Sell (short)"
    how = ""
    if p.get("entry_mode") == "retest":
        how = (" (limit on the retest, valid until %s)" % stamp(parse_time(p["valid_until"]))
               if p.get("status") == "retest" else " (filled on the retest)")
    lines = [
        "%s %s at %s%s" % (side, p["coin"], p["entry"], how),
        "  stop    %s  (%s: %.3f %% away, %s per coin at risk)" % (
            p["stop"], p["stop_rule"], p["risk_pct"], round(p["risk_per_coin"], 6)),
    ]
    if p.get("take_profits"):
        for k, tp in enumerate(p["take_profits"], 1):
            lines.append("  TP%d     %s  (%gR, close %g %% of the position)" % (k, tp["price"], tp["r"], tp["pct"]))
        lines.append("  ladder  reward:risk %.2f when all fill, %.2f after fees" % (
            p["reward_risk"], p["net_reward_risk"]))
        if p.get("trail_stop") and len(p["take_profits"]) > 1:
            lines.append("  trail   the stop moves up: " + ladder.trail_text(p["entry"], p["take_profits"]))
    else:
        lines.append("  target  %s  (%s: reward:risk %.2f, %.2f after fees)" % (
            p["target"], p["target_rule"], p["reward_risk"], p["net_reward_risk"]))
    lines += [
        "  fees    %.1f bps per side = %.2fR at the stop" % (p["fee_bps"], p["fee_r"]),
        "  flat by %s, whatever happens" % stamp(parse_time(p["flat_by"])),
    ]
    for w in p.get("warnings", []):
        lines.append("  warning: " + w)
    lines.append("A stop is a plan, not a guarantee: a fast market or a liquidation cascade can fill past it.")
    return "\n".join(lines)
