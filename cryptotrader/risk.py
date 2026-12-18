"""Risk Manager: PASS or BLOCK for every proposed order, before the broker sees it.

BLOCK (the order does not get a ticket):
  coin        not in your coins list
  bracket     no stop or target, or one on the wrong side
  balance     the coin's balance is used up
  max loss    loss at the stop, fees included, measured from the worse of the
              plan's entry and the price right now, over risk_pct % of the coin's balance
  reward:risk under min_reward_risk
  daily loss  the coin's realized loss today + its open risk + this order over daily_loss_pct %
              of the coin's balance at the start of the session
  trades      max_trades_per_day already taken in this coin this session
  window      past the entry window or the flat-by time
  chasing     the price already ran more than stale_pct % past the entry, or is past the stop
              (a limit order on a retest only checks the stop: it waits for the price to come back)
  leverage    above max_leverage, or above what Hyperliquid allows for the coin
  size        position over margin_pct % x leverage, margin over the coin's free balance, under $10
  short       a sell that opens a short while allow_short is false
  duplicate   a position in this coin is already open
WARN (shown, not blocking):
  funding     the funding rate costs you more than max_funding_apr_against % a year
"""
import datetime

from . import ledger
from .accounts import coin_account
from .core import D, digest, iso, parse_time, session_of
from .data import funding_apr
from .sizing import MIN_NOTIONAL, order_core

FRESH_MINUTES = 15


def check_order(o, cfg, now, price, meta_row, stats, acct):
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
    if price is not None and o.get("entry_type") != "limit":     # a limit fills at its price or better
        p = D(price)
        ref = max(entry, p) if long_ else min(entry, p)
    loss = (abs(ref - stop) + fee * (ref + stop)) * size
    add("balance", acct["balance"] > 0, "%s balance %.2f USDT" % (coin, acct["balance"]))
    add("max loss", loss <= D(str(acct["risk_usd"])) * D("1.005"),
        "loss at the stop $%.2f (from %s) vs the risk budget $%.2f (%s %% of %.2f)" % (
            loss, ref, acct["risk_usd"], cfg["risk_pct"], acct["balance"]))

    if entry == stop:
        rr = D(0)
    elif o.get("take_profits"):      # the ladder: the weighted R when every part fills
        rr = sum(D(str(tp["size"])) * abs(D(str(tp["price"])) - entry) for tp in o["take_profits"]) / (
            size * abs(entry - stop))
        good = good and all(sign * (D(str(tp["price"])) - entry) > 0 for tp in o["take_profits"]) and abs(
            sum(D(str(tp["size"])) for tp in o["take_profits"]) - size) < D("1e-9")
        checks[1].update(ok=good, message="stop %s and %d take-profits %s" % (
            o["stop"], len(o["take_profits"]), "on the right sides, adding up to the size" if good
            else "wrong: a take-profit on the wrong side, or the parts do not add up to the size"))
    else:
        rr = abs(target - entry) / abs(entry - stop)
    add("reward:risk", rr >= D(str(cfg["min_reward_risk"])) - D("0.001"),
        "reward:risk %.2f vs your minimum %.2f" % (rr, cfg["min_reward_risk"]))

    lost = max(0.0, -stats["realized"])
    total = lost + stats["open_risk"] + float(loss)
    # the daily limit is a % of the balance at the start of the session, so today's losses don't shrink it
    day_start = max(0.0, acct["balance"] - stats["realized"])
    limit = round(day_start * float(cfg["daily_loss_pct"]) / 100, 2)
    add("daily loss", total <= limit + 0.005,
        "%s today: realized loss $%.2f + open risk $%.2f + this $%.2f = $%.2f vs limit $%.2f (%s %% of %.2f at the open)" % (
            coin, lost, stats["open_risk"], loss, total, limit, cfg["daily_loss_pct"], day_start))
    add("trades", stats["trades"] < int(cfg["max_trades_per_day"]),
        "%d of %d %s trades taken this session" % (stats["trades"], cfg["max_trades_per_day"], coin))

    open_, end = session_of(now, cfg["session_open"])
    deadline = min(end, open_ + datetime.timedelta(hours=float(cfg["entry_window_hours"])))
    flat = parse_time(o["flat_by"])
    valid = parse_time(o["valid_until"]) if o.get("valid_until") else None
    in_window = now < deadline and now < flat and (valid is None or now < valid)
    add("window", in_window, "now %s UTC; entries until %s UTC%s, flat by %s UTC" % (
        now.strftime("%H:%M"), deadline.strftime("%H:%M"),
        ", this limit order until %s UTC" % valid.strftime("%H:%M") if valid else "", flat.strftime("%H:%M")))

    if price is None:
        add("chasing", False, "no fresh price for %s: can't check how far it has run" % coin)
    else:
        p = D(price)
        past_stop = sign * (p - stop) <= 0
        run = sign * (p - entry) / entry * 100
        if o.get("entry_type") == "limit":      # a pullback order: waiting above the level is the point
            add("chasing", not past_stop, "price now %s is past the stop" % price if past_stop else
                "limit order at %s; the price now %s is %+.2f %% from it and has to come back" % (
                    o["entry"], price, run))
        else:
            add("chasing", not past_stop and run <= D(str(cfg["stale_pct"])),
                "price now %s is past the stop" % price if past_stop else
                "price now %s is %+.2f %% from the entry (limit %s %%)" % (price, run, cfg["stale_pct"]))

    lev = D(o["leverage"])
    max_coin = (meta_row or {}).get("maxLeverage") or 1000
    add("leverage", lev <= D(str(cfg["max_leverage"])) and lev <= max_coin,
        "%gx vs your max %gx (Hyperliquid allows %sx on %s)" % (lev, cfg["max_leverage"], max_coin, coin))

    notional = size * entry
    cap = D(str(acct["margin_usd"])) * lev
    free = D(str(acct["free"]))
    margin = notional / lev
    add("size", MIN_NOTIONAL <= notional <= cap * D("1.0001") and margin <= free,
        "position $%.2f (cap $%.2f), margin $%.2f of $%.2f free in %s" % (notional, cap, margin, free, coin))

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


def run(orders_doc, cfg, now, prices, meta, ledger_doc):
    """ledger_doc: trader/ledger.json. Each coin is checked against its own balance and stats."""
    open_, end = session_of(now, cfg["session_open"])
    results = []
    for o in orders_doc["orders"]:
        c = o["coin"]
        results.append(check_order(o, cfg, now, prices.get(c), (meta or {}).get(c),
                                   ledger.session_stats(ledger_doc, open_, end, c),
                                   coin_account(cfg, c, ledger_doc)))
    return {"checked_at": iso(now), "results": results}


def describe(doc):
    lines = []
    for r in doc["results"]:
        lines.append("#%d %s: %s" % (r["index"], r["coin"], r["verdict"]))
        for c in r["checks"]:
            mark = "ok " if c["ok"] else ("BLOCK" if c["level"] == "BLOCK" else "warn")
            lines.append("   %-5s %-11s %s" % (mark, c["check"], c["message"]))
    return "\n".join(lines)
