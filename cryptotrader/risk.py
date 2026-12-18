"""Risk Manager: PASS or BLOCK for every proposed order, before the broker sees it.

BLOCK (the order does not get a ticket):
  coin        not in your coins list
  bracket     no stop or target, or one on the wrong side
  max loss    loss at the stop, fees included, measured from the worse of the
              plan's entry and the price right now, over max_loss_per_trade
  reward:risk under min_reward_risk
  daily loss  today's realized loss + risk still open + this order over daily_loss_limit
  trades      max_trades_per_day already taken this session
  window      past the entry window or the flat-by time
  chasing     the price already ran more than stale_pct % past the entry, or is past the stop
  leverage    above max_leverage, or above what Hyperliquid allows for the coin
  size        notional over the position cap, margin over the cash you have, under $10
  short       a sell that opens a short while allow_short is false
  duplicate   a position in this coin is already open
WARN (shown, not blocking):
  funding     the funding rate costs you more than max_funding_apr_against % a year
"""
import datetime

from .core import D, digest, iso, parse_time, session_of
from .data import funding_apr
from .sizing import MIN_NOTIONAL, order_core

FRESH_MINUTES = 15


def check_order(o, cfg, now, price, meta_row, stats):
    checks = []

    def add(name, ok, msg, level="BLOCK"):
        checks.append({"check": name, "ok": bool(ok), "level": level, "message": msg})

    coin, side = o["coin"], o["side"]
    long_ = side == "buy"
    sign = 1 if long_ else -1
    entry, stop, target, size = D(o["entry"]), D(o["stop"]), D(o["target"]), D(o["size"])
    fee = D(cfg["fee_bps"]) / 10000

    add("coin", coin in cfg["coins"], "%s is %sin your coins list" % (coin, "" if coin in cfg["coins"] else "not "))
    good = sign * (entry - stop) > 0 and sign * (target - entry) > 0
    add("bracket", good, "stop %s and target %s are %s" % (
        o["stop"], o["target"], "on the right sides" if good else "on the wrong side of the entry"))

    ref = entry
    if price is not None:
        p = D(price)
        ref = max(entry, p) if long_ else min(entry, p)
    loss = (abs(ref - stop) + fee * (ref + stop)) * size
    add("max loss", loss <= D(cfg["max_loss_per_trade"]) * D("1.005"),
        "loss at the stop $%.2f (from %s) vs your max $%.2f" % (loss, ref, cfg["max_loss_per_trade"]))

    rr = (abs(target - entry) / abs(entry - stop)) if entry != stop else D(0)
    add("reward:risk", rr >= D(str(cfg["min_reward_risk"])) - D("0.001"),
        "reward:risk %.2f vs your minimum %.2f" % (rr, cfg["min_reward_risk"]))

    lost = max(0.0, -stats["realized"])
    total = lost + stats["open_risk"] + float(loss)
    add("daily loss", total <= float(cfg["daily_loss_limit"]) + 0.005,
        "today: realized loss $%.2f + open risk $%.2f + this $%.2f = $%.2f vs limit $%.2f" % (
            lost, stats["open_risk"], loss, total, cfg["daily_loss_limit"]))
    add("trades", stats["trades"] < int(cfg["max_trades_per_day"]),
        "%d of %d trades taken this session" % (stats["trades"], cfg["max_trades_per_day"]))

    open_, end = session_of(now, cfg["session_open"])
    deadline = min(end, open_ + datetime.timedelta(hours=float(cfg["entry_window_hours"])))
    flat = parse_time(o["flat_by"])
    in_window = now < deadline and now < flat
    add("window", in_window, "now %s UTC; entries until %s UTC, flat by %s UTC" % (
        now.strftime("%H:%M"), deadline.strftime("%H:%M"), flat.strftime("%H:%M")))

    if price is None:
        add("chasing", False, "no fresh price for %s: can't check how far it has run" % coin)
    else:
        p = D(price)
        past_stop = sign * (p - stop) <= 0
        run = sign * (p - entry) / entry * 100
        add("chasing", not past_stop and run <= D(str(cfg["stale_pct"])),
            "price now %s is past the stop" % price if past_stop else
            "price now %s is %+.2f %% from the entry (limit %s %%)" % (price, run, cfg["stale_pct"]))

    lev = D(o["leverage"])
    max_coin = (meta_row or {}).get("maxLeverage") or 1000
    add("leverage", lev <= D(str(cfg["max_leverage"])) and lev <= max_coin,
        "%gx vs your max %gx (Hyperliquid allows %sx on %s)" % (lev, cfg["max_leverage"], max_coin, coin))

    notional = size * entry
    cap = D(cfg["account"]) * lev * D(cfg["max_position_pct"]) / 100
    cash = D(cfg["account"]) + D(str(stats.get("realized_all", 0.0))) - D(str(stats.get("open_margin", 0.0)))
    margin = notional / lev
    add("size", MIN_NOTIONAL <= notional <= cap * D("1.0001") and margin <= cash,
        "notional $%.2f (cap $%.2f), margin $%.2f of $%.2f free" % (notional, cap, margin, cash))

    opening_short = not long_
    add("short", (not opening_short) or cfg["allow_short"],
        "a sell that opens a short%s" % ("" if cfg["allow_short"] else ": allow_short is false")
        if opening_short else "long only")
    dup = coin in stats["open_coins"]
    add("duplicate", not dup, "already an open %s position" % coin if dup else "no open %s position" % coin)

    if meta_row and meta_row.get("funding") is not None:
        apr = funding_apr(meta_row["funding"])
        against = apr if long_ else -apr            # longs pay positive funding
        add("funding", against <= float(cfg["max_funding_apr_against"]),
            "funding %.1f %% a year %s you" % (abs(apr), "against" if against > 0 else "for"), level="WARN")

    blocked = [c for c in checks if not c["ok"] and c["level"] == "BLOCK"]
    return {"index": o["index"], "coin": coin, "fingerprint": digest(order_core(o)),
            "verdict": "BLOCK" if blocked else "PASS", "checks": checks,
            "reasons": [c["message"] for c in blocked]}


def run(orders_doc, cfg, now, prices, meta, stats):
    results = [check_order(o, cfg, now, prices.get(o["coin"]), (meta or {}).get(o["coin"]), stats)
               for o in orders_doc["orders"]]
    return {"checked_at": iso(now), "results": results}


def describe(doc):
    lines = []
    for r in doc["results"]:
        lines.append("#%d %s: %s" % (r["index"], r["coin"], r["verdict"]))
        for c in r["checks"]:
            mark = "ok " if c["ok"] else ("BLOCK" if c["level"] == "BLOCK" else "warn")
            lines.append("   %-5s %-11s %s" % (mark, c["check"], c["message"]))
    return "\n".join(lines)
