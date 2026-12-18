"""Order Executor: tickets in plain words, never an order without your yes.

Nothing here can place a real order. There is no exchange key anywhere in this
pack. A ticket is READY only when:
  1. trader/risk.json has a PASS for this exact order (same fingerprint),
     checked in the last 15 minutes, and
  2. you reply yes to that one ticket (the reply is recorded word for word).
Paper mode (the default) then fills it at the price right now and logs it.
Live mode ("paper": false) prints the exact steps for Hyperliquid's own app:
you place it there yourself, then log the fill with `ledger fill`.
"""
import datetime
import re

from .core import TraderError, iso, parse_time
from .ladder import trail_text
from .sizing import order_core
from .core import digest

YES = re.compile(r"^\s*(yes|ja|y|j)\s*[.!]*\s*$", re.I)
FRESH = datetime.timedelta(minutes=15)


def status(o, risk_doc, now):
    if not risk_doc:
        return "NOT READY", "run /crypto-risk first"
    r = next((x for x in risk_doc["results"] if x["index"] == o["index"]), None)
    if not r:
        return "NOT READY", "no risk check for this order"
    if r["fingerprint"] != digest(order_core(o)):
        return "NOT READY", "the order changed after the risk check: run /crypto-risk again"
    if r["verdict"] != "PASS":
        return "BLOCKED", "; ".join(r["reasons"])
    if now - parse_time(risk_doc["checked_at"]) > FRESH:
        return "NOT READY", "the risk check is older than 15 minutes: run /crypto-risk again"
    return "READY", ""


def entry_words(o):
    if o["entry_type"] == "market":
        return "market"
    if o["entry_type"] == "limit":
        return "a limit at %s (the retest%s)" % (
            o["entry"], ", cancel at %s UTC if not filled" % o["valid_until"][11:16] if o.get("valid_until") else "")
    return "a stop-market at %s" % o["entry"]


def live_entry_words(o):
    if o["entry_type"] == "market":
        return "at market"
    if o["entry_type"] == "limit":
        return "as a Limit at %s%s" % (o["entry"], " (cancel it at %s UTC if it has not filled)" % o["valid_until"][11:16]
                                         if o.get("valid_until") else "")
    return "as a Stop Market at %s" % o["entry"]


def ladder_lines(o):
    out = []
    for k, tp in enumerate(o["take_profits"], 1):
        out.append("  take-profit %d: %s, close %s %s (%g %%)" % (k, tp["price"], tp["size"], o["coin"], tp["pct"]))
    if o.get("trail_stop") and len(o["take_profits"]) > 1:
        out.append("  trailing stop: " + trail_text(o["entry"], o["take_profits"]))
    return out


def ticket_text(o, paper):
    side = "Buy (long)" if o["side"] == "buy" else "Sell (short)"
    if o.get("take_profits"):
        return "\n".join([
            "%s %s %s at %s on Hyperliquid, %gx leverage%s" % (
                side, o["size"], o["coin"], entry_words(o),
                o["leverage"], "  [PAPER]" if paper else "  [LIVE, real money]"),
            "  notional ~$%.2f, margin ~$%.2f" % (o["notional"], o["margin"]),
            "  stop-loss %s (reduce-only), flat by %s" % (o["stop"], o["flat_by"].replace("T", " ").replace("Z", " UTC")),
        ] + ladder_lines(o) + [
            "  loss at the stop $%.2f, gain if every take-profit fills $%.2f, fees included" % (
                o["loss_at_stop"], o["gain_at_target"]),
        ])
    return "\n".join([
        "%s %s %s at %s on Hyperliquid, %gx leverage%s" % (
            side, o["size"], o["coin"], entry_words(o),
            o["leverage"], "  [PAPER]" if paper else "  [LIVE, real money]"),
        "  notional ~$%.2f, margin ~$%.2f" % (o["notional"], o["margin"]),
        "  stop-loss %s, take-profit %s (both reduce-only), flat by %s" % (
            o["stop"], o["target"], o["flat_by"].replace("T", " ").replace("Z", " UTC")),
        "  loss at the stop $%.2f, gain at the target $%.2f, fees included" % (o["loss_at_stop"], o["gain_at_target"]),
    ])


def live_steps(o):
    if o.get("take_profits"):
        tps = o["take_profits"]
        steps = [
            "Place it yourself in the Hyperliquid app (app.hyperliquid.xyz), this pack never does:",
            "  1. Market %s, leverage %gx (Cross or Isolated as you prefer)." % (o["coin"], o["leverage"]),
            "  2. %s %s %s %s, with 'TP/SL' ticked: stop-loss %s, no take-profit there." % (
                "Buy / Long" if o["side"] == "buy" else "Sell / Short", o["size"], o["coin"],
                live_entry_words(o), o["stop"]),
            "  3. Then one reduce-only Limit %s per take-profit:" % ("Sell" if o["side"] == "buy" else "Buy"),
        ] + ["       %s %s at %s" % (tp["size"], o["coin"], tp["price"]) for tp in tps]
        if o.get("trail_stop") and len(tps) > 1:
            steps.append("  4. Move the stop-loss yourself when a take-profit fills: " + trail_text(o["entry"], tps) + ".")
        steps.append("  %d. Then log your actual fill: python3 cdt.py ledger fill <id> --price <your fill>" % (
            5 if o.get("trail_stop") and len(tps) > 1 else 4))
        return "\n".join(steps)
    return "\n".join([
        "Place it yourself in the Hyperliquid app (app.hyperliquid.xyz), this pack never does:",
        "  1. Market %s, leverage %gx (Cross or Isolated as you prefer)." % (o["coin"], o["leverage"]),
        "  2. %s %s %s %s." % ("Buy / Long" if o["side"] == "buy" else "Sell / Short", o["size"], o["coin"],
                                live_entry_words(o)),
        "  3. Tick 'TP/SL': take-profit %s, stop-loss %s." % (o["target"], o["stop"]),
        "  4. Then log your actual fill: python3 cdt.py ledger fill %s --price <your fill>" % "<id>",
    ])


def confirm(orders_doc, risk_doc, index, reply, now, price, cfg, ledger_doc):
    o = next((x for x in orders_doc["orders"] if x["index"] == index), None)
    if not o:
        raise TraderError("no order #%d in trader/orders.json" % index)
    st, why = status(o, risk_doc, now)
    if st != "READY":
        raise TraderError("order #%d is %s: %s" % (index, st, why))
    if not reply or not YES.match(reply):
        raise TraderError("that is not a yes for order #%d (reply %r). Nothing was done." % (index, reply))
    if any(t.get("fingerprint") == o["fingerprint"] for t in ledger_doc["trades"]):
        raise TraderError("order #%d was already confirmed once" % index)
    paper = bool(cfg["paper"])
    working = paper and o.get("entry_type") in ("limit", "stop-market")
    n = len(ledger_doc["trades"]) + 1
    trade = {
        "id": "T%d" % n, "mode": "paper" if paper else "live",
        "status": "working" if working else "open" if paper else "pending-fill",
        "entry_type": o.get("entry_type"), "entry": o["entry"], "valid_until": o.get("valid_until"),
        "coin": o["coin"], "side": o["side"], "size": o["size"],
        "fill": None if working else (price if paper and price is not None else o["entry"]),
        "stop": o["stop"], "stop_initial": o["stop"], "target": o["target"], "flat_by": o["flat_by"],
        "take_profits": o.get("take_profits"), "trail_stop": bool(o.get("trail_stop")),
        "loss_at_stop": o["loss_at_stop"], "margin": o["margin"], "fingerprint": o["fingerprint"],
        "opened_at": iso(now), "reply": reply,
    }
    if paper and price is None and not working:
        raise TraderError("no fresh price for %s: can't paper-fill" % o["coin"])
    ledger_doc["trades"].append(trade)
    return trade, o
