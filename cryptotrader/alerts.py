"""Price Alerts: rings once when a price or a time is hit.

trader/alerts.json holds the alerts. Kinds:
  above   the price is at or above a level
  below   the price is at or below a level
  at      the clock has passed a time (UTC), e.g. the flat-by time
`check` reads one fresh price per coin, rings what hit and marks it fired, so
it never rings twice. `watch` repeats check every N seconds.
"""
from .core import TraderError, iso, parse_time, read_json, write_json

NAME = "alerts.json"


def load():
    return read_json(NAME, required=False) or {"alerts": []}


def save(doc):
    return write_json(NAME, doc)


def add(doc, coin=None, kind=None, price=None, at=None, note=""):
    if kind in ("above", "below"):
        if not coin or price is None:
            raise TraderError("a price alert needs a coin and a price")
    elif kind == "at":
        if not at:
            raise TraderError("a time alert needs --at 'YYYY-MM-DD HH:MM' (UTC)")
        at = iso(parse_time(at))
    else:
        raise TraderError("alert kind must be above, below or at")
    n = max([int(a["id"][1:]) for a in doc["alerts"]] + [0]) + 1
    a = {"id": "A%d" % n, "coin": coin.upper() if coin else None, "kind": kind,
         "price": float(price) if price is not None else None, "at": at, "note": note, "fired_at": None}
    doc["alerts"].append(a)
    return a


def from_plan(doc, plan):
    long_ = plan["side"] == "long"
    c = plan["coin"]
    out = [
        add(doc, c, "below" if long_ else "above", plan["stop"], note="STOP %s %s" % (c, plan["stop"])),
    ]
    tps = plan.get("take_profits") or []
    for k, tp in enumerate(tps, 1):
        nxt = ("move the stop to %s" % (plan["entry"] if k == 1 else tps[k - 2]["price"])
               if plan.get("trail_stop") and k < len(tps) else "")
        out.append(add(doc, c, "above" if long_ else "below", tp["price"],
                       note="TP%d %s %s: %g %% off%s" % (k, c, tp["price"], tp["pct"], ", " + nxt if nxt else "")))
    if not tps:
        out.append(add(doc, c, "above" if long_ else "below", plan["target"], note="TARGET %s %s" % (c, plan["target"])))
    out += [
        add(doc, c, "at", at=plan["flat_by"], note="FLAT BY: close whatever is still open in %s" % c),
    ]
    return out


def check(doc, prices, now):
    rings = []
    for a in doc["alerts"]:
        if a["fired_at"]:
            continue
        hit = False
        px = prices.get(a["coin"]) if a["coin"] else None
        if a["kind"] == "above" and px is not None:
            hit = px >= a["price"]
        elif a["kind"] == "below" and px is not None:
            hit = px <= a["price"]
        elif a["kind"] == "at":
            hit = now >= parse_time(a["at"])
        if hit:
            a["fired_at"] = iso(now)
            if a["kind"] == "at":
                msg = "%s UTC: %s" % (now.strftime("%H:%M"), a["note"] or "time alert")
            else:
                msg = "%s %s %s %s (now %s)%s" % (a["coin"], "at or above" if a["kind"] == "above" else "at or below",
                                                 a["price"], "", px, (": " + a["note"]) if a["note"] else "")
                msg = msg.replace("  ", " ")
            rings.append({"id": a["id"], "message": msg})
    return rings


def describe(doc):
    lines = []
    for a in doc["alerts"]:
        what = ("%s %s %s" % (a["coin"], a["kind"], a["price"])) if a["kind"] != "at" else "at %s" % a["at"]
        lines.append("%s %-32s %s%s" % (a["id"], what, a["note"],
                                        "  (rang %s)" % a["fired_at"] if a["fired_at"] else ""))
    return "\n".join(lines) or "No alerts."
