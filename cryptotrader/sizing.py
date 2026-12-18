"""Budget Manager: sizes the trade from the coin's own balance (see accounts.py).

    by risk   = risk_pct % of the balance / (|entry - stop| + fee x (entry + stop))
    by margin = margin_pct % of the balance x leverage / entry
    size      = the smaller of the two, rounded DOWN to the coin's size decimals

So the loss at the stop, fees included, never passes the risk budget, and the
collateral never passes the margin budget. Hyperliquid's minimum is $10.
"""
from decimal import Decimal

from .accounts import coin_account
from .core import D, TraderError, digest, floor_size, iso, usd

MIN_NOTIONAL = Decimal("10")


def order_core(o):
    keys = ("coin", "side", "size", "entry", "stop", "target", "flat_by", "leverage", "entry_type")
    return {k: o[k] for k in keys}


def size(plan, cfg, meta=None, now=None, acct=None):
    coin = plan["coin"]
    acct = acct or coin_account(cfg, coin)
    if acct["balance"] <= 0:
        raise TraderError("%s has no balance left (%.2f USDT)" % (coin, acct["balance"]))
    entry, stop, target = D(plan["entry"]), D(plan["stop"]), D(plan["target"])
    fee = D(cfg["fee_bps"]) / 10000
    lev = D(cfg["leverage"])
    if lev <= 0:
        raise TraderError("leverage must be 1 or more")
    loss_per = abs(entry - stop) + fee * (entry + stop)
    gain_per = abs(target - entry) - fee * (entry + target)
    by_loss = D(str(acct["risk_usd"])) / loss_per
    by_cap = D(str(acct["margin_usd"])) * lev / entry
    qty = floor_size(min(by_loss, by_cap), coin, meta)
    limited_by = ("risk (%s%% of %.2f = $%.2f)" % (cfg["risk_pct"], acct["balance"], acct["risk_usd"])
                  if by_loss <= by_cap else
                  "margin (%s%% of %.2f = $%.2f, x %gx)" % (cfg["margin_pct"], acct["balance"], acct["margin_usd"],
                                                         float(lev)))
    notional = qty * entry
    if qty <= 0 or notional < MIN_NOTIONAL:
        raise TraderError("the size comes out at %s %s ($%.2f): under Hyperliquid's $10 minimum. "
                          "The stop is too wide for the risk budget, or the balance too small."
                          % (qty, coin, notional))
    o = {
        "index": 1, "coin": coin, "side": "buy" if plan["side"] == "long" else "sell",
        "size": float(qty), "entry_type": "market" if plan.get("status") == "triggered" else "stop-market",
        "entry": float(entry), "stop": float(stop), "target": float(target), "flat_by": plan["flat_by"],
        "leverage": float(lev), "notional": round(float(notional), 2),
        "margin": round(float(notional / lev), 2),
        "loss_at_stop": round(float(qty * loss_per), 2), "gain_at_target": round(float(qty * gain_per), 2),
        "reward_risk": plan["reward_risk"], "net_reward_risk": plan.get("net_reward_risk"),
        "limited_by": limited_by, "setup": plan.get("setup"), "balance": acct["balance"],
        "risk_budget": acct["risk_usd"], "margin_budget": acct["margin_usd"],
        "session_open": plan.get("session_open"), "session_end": plan.get("session_end"),
        "plan_created_at": plan.get("created_at"),
    }
    o["fingerprint"] = digest(order_core(o))
    return {"created_at": iso(now) if now else None, "paper": bool(cfg["paper"]),
            "balance": acct, "orders": [o]}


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
        lines.append("   %s balance %.2f USDT: risk budget $%.2f, margin budget $%.2f" % (
            o["coin"], o["balance"], o["risk_budget"], o["margin_budget"]))
    lines.append("Paper trading." if doc["paper"] else "LIVE mode: tickets are for real money.")
    return "\n".join(lines)
