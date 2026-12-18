"""Budget Manager: sizes the trade so the loss at the stop, fees included, fits
your max loss per trade, then caps it by your position limit and leverage.

    size = max_loss / (|entry - stop| + fee x (entry + stop)), rounded DOWN to the
           coin's size decimals on Hyperliquid
    cap  = account x leverage x max_position_pct / 100, in notional

Hyperliquid's minimum order is $10 notional. Leverage is 1 (none) unless you
raise both leverage and max_leverage in trader/config.json.
"""
from decimal import Decimal

from .core import D, TraderError, digest, floor_size, iso, usd

MIN_NOTIONAL = Decimal("10")


def order_core(o):
    keys = ("coin", "side", "size", "entry", "stop", "target", "flat_by", "leverage", "entry_type")
    return {k: o[k] for k in keys}


def size(plan, cfg, meta=None, now=None):
    coin = plan["coin"]
    entry, stop, target = D(plan["entry"]), D(plan["stop"]), D(plan["target"])
    fee = D(cfg["fee_bps"]) / 10000
    lev = D(cfg["leverage"])
    if lev <= 0:
        raise TraderError("leverage must be 1 or more")
    loss_per = abs(entry - stop) + fee * (entry + stop)
    gain_per = abs(target - entry) - fee * (entry + target)
    by_loss = D(cfg["max_loss_per_trade"]) / loss_per
    cap = D(cfg["account"]) * lev * D(cfg["max_position_pct"]) / 100
    by_cap = cap / entry
    qty = floor_size(min(by_loss, by_cap), coin, meta)
    limited_by = "max loss per trade" if by_loss <= by_cap else "position cap (%s%% of %s x %sx)" % (
        cfg["max_position_pct"], cfg["account"], cfg["leverage"])
    notional = qty * entry
    if qty <= 0 or notional < MIN_NOTIONAL:
        raise TraderError("the size comes out at %s %s ($%.2f): under Hyperliquid's $10 minimum. "
                          "The stop is too wide for your max loss, or the account too small."
                          % (qty, coin, notional))
    o = {
        "index": 1, "coin": coin, "side": "buy" if plan["side"] == "long" else "sell",
        "size": float(qty), "entry_type": "market" if plan.get("status") == "triggered" else "stop-market",
        "entry": float(entry), "stop": float(stop), "target": float(target), "flat_by": plan["flat_by"],
        "leverage": float(lev), "notional": round(float(notional), 2),
        "margin": round(float(notional / lev), 2),
        "loss_at_stop": round(float(qty * loss_per), 2), "gain_at_target": round(float(qty * gain_per), 2),
        "reward_risk": plan["reward_risk"], "net_reward_risk": plan.get("net_reward_risk"),
        "limited_by": limited_by, "setup": plan.get("setup"),
        "session_open": plan.get("session_open"), "session_end": plan.get("session_end"),
        "plan_created_at": plan.get("created_at"),
    }
    o["fingerprint"] = digest(order_core(o))
    return {"created_at": iso(now) if now else None, "paper": bool(cfg["paper"]),
            "account": cfg["account"], "orders": [o]}


def describe(doc):
    lines = []
    for o in doc["orders"]:
        lines.append("#%d %s %s %s (%s, %s notional, %s margin at %gx)" % (
            o["index"], o["side"].upper(), o["size"], o["coin"], o["entry_type"],
            usd(o["notional"]), usd(o["margin"]), o["leverage"]))
        lines.append("   entry %s, stop-loss %s, take-profit %s, flat by %s" % (
            o["entry"], o["stop"], o["target"], o["flat_by"][11:16] + " UTC"))
        lines.append("   loss at the stop $%.2f, gain at the target $%.2f (fees included); sized by %s"
                     % (o["loss_at_stop"], o["gain_at_target"], o["limited_by"]))
    lines.append("Paper trading." if doc["paper"] else "LIVE mode: tickets are for real money.")
    return "\n".join(lines)
