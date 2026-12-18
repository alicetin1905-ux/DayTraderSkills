"""Budget Manager: sizes the trade from the coin's own balance (see accounts.py).

    by risk   = risk_pct % of the balance / (|entry - stop| + fee x (entry + stop))
    by margin = margin_pct % of the balance x leverage / entry
    size      = the smaller of the two, rounded DOWN to the coin's size decimals

So the loss at the stop, fees included, never passes the risk budget, and the
collateral never passes the margin budget (a ceiling: with margin_pct 100 the
risk sets the size and the margin follows from it, size x entry / leverage).
Hyperliquid's minimum is $10, for every take-profit part as well.

With a take-profit ladder each part gets its size, rounded down; the last part
takes what is left, so the parts always add up to the whole position.
"""
from decimal import Decimal

from .accounts import coin_account
from .ladder import trail_text
from .core import D, TraderError, digest, floor_size, iso, usd

MIN_NOTIONAL = Decimal("10")


def order_core(o):
    keys = ("coin", "side", "size", "entry", "stop", "target", "flat_by", "leverage", "entry_type")
    core = {k: o[k] for k in keys}
    if o.get("valid_until"):
        core["valid_until"] = o["valid_until"]
    if o.get("take_profits"):
        core["take_profits"] = [[tp["price"], tp["size"]] for tp in o["take_profits"]]
        core["trail_stop"] = bool(o.get("trail_stop"))
    return core


def size(plan, cfg, meta=None, now=None, acct=None, price=None):
    """price: the price right now. A market order fills there, so the loss at the stop is
    measured from the worse of it and the plan's entry, the same way the risk check does."""
    coin = plan["coin"]
    acct = acct or coin_account(cfg, coin)
    if acct["balance"] <= 0:
        raise TraderError("%s has no balance left (%.2f USDT)" % (coin, acct["balance"]))
    entry, stop, target = D(plan["entry"]), D(plan["stop"]), D(plan["target"])
    fee = D(cfg["fee_bps"]) / 10000
    lev = D(cfg["leverage"])
    if lev <= 0:
        raise TraderError("leverage must be 1 or more")
    ref = entry
    if price is not None and plan.get("status") == "triggered":
        p = D(str(price))
        ref = max(entry, p) if plan["side"] == "long" else min(entry, p)
    loss_per = abs(ref - stop) + fee * (ref + stop)
    tps = plan.get("take_profits") or []
    if tps:
        gain_per = sum(D(str(tp["pct"])) / 100 * (abs(D(str(tp["price"])) - ref) - fee * (ref + D(str(tp["price"]))))
                       for tp in tps)
    else:
        gain_per = abs(target - ref) - fee * (ref + target)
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
    parts = []
    if tps:
        rest = qty
        for k, tp in enumerate(tps):
            part = rest if k == len(tps) - 1 else floor_size(qty * D(str(tp["pct"])) / 100, coin, meta)
            rest -= part
            if part <= 0 or part * D(str(tp["price"])) < MIN_NOTIONAL:
                raise TraderError("take-profit %d of %s %s comes out at %s %s: under Hyperliquid's $10 minimum. "
                                  "Use fewer take-profits or a bigger size." % (k + 1, qty, coin, part, coin))
            parts.append({"r": tp["r"], "pct": tp["pct"], "price": tp["price"], "size": float(part)})
    o = {
        "index": 1, "coin": coin, "side": "buy" if plan["side"] == "long" else "sell",
        "size": float(qty), "entry_type": ("market" if plan.get("status") == "triggered" else
                                                  "limit" if plan.get("status") == "retest" else "stop-market"),
        "entry": float(entry), "stop": float(stop), "target": float(target), "flat_by": plan["flat_by"],
        "leverage": float(lev), "notional": round(float(notional), 2),
        "margin": round(float(notional / lev), 2),
        "loss_at_stop": round(float(qty * loss_per), 2), "gain_at_target": round(float(qty * gain_per), 2),
        "reward_risk": plan["reward_risk"], "net_reward_risk": plan.get("net_reward_risk"),
        "limited_by": limited_by, "setup": plan.get("setup"), "balance": acct["balance"],
        "risk_budget": acct["risk_usd"], "margin_budget": acct["margin_usd"],
        "session_open": plan.get("session_open"), "session_end": plan.get("session_end"),
        "plan_created_at": plan.get("created_at"),
        "sized_from": float(ref),
    }
    if plan.get("status") == "retest" and plan.get("valid_until"):
        o["valid_until"] = plan["valid_until"]
    if parts:
        o["take_profits"] = parts
        o["trail_stop"] = bool(plan.get("trail_stop"))
    o["fingerprint"] = digest(order_core(o))
    return {"created_at": iso(now) if now else None, "paper": bool(cfg["paper"]),
            "balance": acct, "orders": [o]}


def describe(doc):
    lines = []
    for o in doc["orders"]:
        lines.append("#%d %s %s %s (%s, %s notional, %s margin at %gx)" % (
            o["index"], o["side"].upper(), o["size"], o["coin"],
            o["entry_type"] + (" until %s UTC" % o["valid_until"][11:16] if o.get("valid_until") else ""),
            usd(o["notional"]), usd(o["margin"]), o["leverage"]))
        if o.get("take_profits"):
            lines.append("   entry %s, stop-loss %s, flat by %s" % (o["entry"], o["stop"], o["flat_by"][11:16] + " UTC"))
            for k, tp in enumerate(o["take_profits"], 1):
                lines.append("   TP%d %s: close %s %s (%g %%, %gR)" % (k, tp["price"], tp["size"], o["coin"], tp["pct"], tp["r"]))
            if o.get("trail_stop") and len(o["take_profits"]) > 1:
                lines.append("   trailing stop: " + trail_text(o["entry"], o["take_profits"]))
            lines.append("   loss at the stop $%.2f, gain if every take-profit fills $%.2f (fees included); sized by %s"
                         % (o["loss_at_stop"], o["gain_at_target"], o["limited_by"]))
        else:
            lines.append("   entry %s, stop-loss %s, take-profit %s, flat by %s" % (
                o["entry"], o["stop"], o["target"], o["flat_by"][11:16] + " UTC"))
            lines.append("   loss at the stop $%.2f, gain at the target $%.2f (fees included); sized by %s"
                         % (o["loss_at_stop"], o["gain_at_target"], o["limited_by"]))
        lines.append("   %s balance %.2f USDT: risk budget $%.2f, margin budget $%.2f" % (
            o["coin"], o["balance"], o["risk_budget"], o["margin_budget"]))
    lines.append("Paper trading." if doc["paper"] else "LIVE mode: tickets are for real money.")
    return "\n".join(lines)
