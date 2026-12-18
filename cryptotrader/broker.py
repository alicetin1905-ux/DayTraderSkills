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


def ticket_text(o, paper):
    side = "Buy (long)" if o["side"] == "buy" else "Sell (short)"
    return "\n".join([
        "%s %s %s at %s on Hyperliquid, %gx leverage%s" % (
            side, o["size"], o["coin"], "market" if o["entry_type"] == "market" else "a stop-market at %s" % o["entry"],
            o["leverage"], "  [PAPER]" if paper else "  [LIVE, real money]"),
        "  notional ~$%.2f, margin ~$%.2f" % (o["notional"], o["margin"]),
        "  stop-loss %s, take-profit %s (both reduce-only), flat by %s" % (
            o["stop"], o["target"], o["flat_by"].replace("T", " ").replace("Z", " UTC")),
        "  loss at the stop $%.2f, gain at the target $%.2f, fees included" % (o["loss_at_stop"], o["gain_at_target"]),
    ])


def live_steps(o):
    return "\n".join([
        "Place it yourself in the Hyperliquid app (app.hyperliquid.xyz), this pack never does:",
        "  1. Market %s, leverage %gx (Cross or Isolated as you prefer)." % (o["coin"], o["leverage"]),
        "  2. %s %s %s %s." % ("Buy / Long" if o["side"] == "buy" else "Sell / Short", o["size"], o["coin"],
                                "at market" if o["entry_type"] == "market" else "as a Stop Market at %s" % o["entry"]),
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
    n = len(ledger_doc["trades"]) + 1
    trade = {
        "id": "T%d" % n, "mode": "paper" if paper else "live",
        "status": "open" if paper else "pending-fill",
        "coin": o["coin"], "side": o["side"], "size": o["size"],
        "fill": (price if paper and price is not None else o["entry"]),
        "stop": o["stop"], "target": o["target"], "flat_by": o["flat_by"],
        "loss_at_stop": o["loss_at_stop"], "margin": o["margin"], "fingerprint": o["fingerprint"],
        "opened_at": iso(now), "reply": reply,
    }
    if paper and price is None:
        raise TraderError("no fresh price for %s: can't paper-fill" % o["coin"])
    ledger_doc["trades"].append(trade)
    return trade, o
