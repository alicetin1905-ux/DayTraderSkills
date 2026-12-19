#!/usr/bin/env python3
"""Crypto Day Trader: one command line for the whole pack. Standard library only.

    python3 cdt.py setup                                  # trader/config.json for BTC ETH SOL HYPE
    python3 cdt.py scan                                   # setups on every coin this session
    python3 cdt.py news --hours 12                        # headlines + funding, OI, 24h change
    python3 cdt.py entry check BTC --write                # orb by default -> trader/entry.json
    python3 cdt.py entry check SOL --setup breakout --level 58.2
    python3 cdt.py entry watch ETH --every 30             # bar by bar until it triggers
    python3 cdt.py exit plan --stop or-mid --target 1.5R --write     # -> trader/plan.json
    python3 cdt.py tm run --write                         # Time Machine: 10,000 replays + history
    python3 cdt.py size --write                           # -> trader/orders.json
    python3 cdt.py risk                                   # PASS / BLOCK -> trader/risk.json
    python3 cdt.py ticket show                            # READY or not, in plain words
    python3 cdt.py ticket confirm 1 --reply "yes"         # paper fill (live: steps for the Hyperliquid app)
    python3 cdt.py ledger                                 # positions, stops/targets hit, P&L
    python3 cdt.py alerts add --from-plan                 # stop, target, flat-by
    python3 cdt.py alerts check                           # rings what hit, once

Global flags (before the command): --now "YYYY-MM-DD HH:MM" (UTC) to replay a
moment, --offline DIR to read saved data, --source hyperliquid|coinbase, --json.
Everything lands in ./trader (or $CDT_DIR). Not financial advice.
"""
import argparse
import datetime
import json
import os
import shutil
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from cryptotrader import (accounts, alerts, autopaper, broker, dashboard, data, exitplan, ledger, news, risk,  # noqa: E402
                          scanner, setups, sizing, timemachine)
from cryptotrader.core import (INTERVALS, TraderError, from_ts, iso, load_config,  # noqa: E402
                               parse_time, path_in, read_json, session_label, session_of,
                               stamp, ts, usd, utc_now, write_json)

HERE = os.path.dirname(os.path.abspath(__file__))
HISTORY_DAYS = {"hyperliquid": 18, "coinbase": 60}


def out(a, obj, text):
    if a.json:
        print(json.dumps(obj, indent=2, default=str))
    else:
        print(text)


def jsonable(x):
    return json.loads(json.dumps(x, default=lambda o: iso(o) if isinstance(o, datetime.datetime) else str(o)))


def get_now(a):
    return parse_time(a.now) if a.now else utc_now()


def source_of(a, cfg):
    return a.source or cfg["source"]


def bars(a, cfg, coin, now, days=3, interval=None, source=None):
    interval = interval or cfg["interval"]
    src = source or source_of(a, cfg)
    return data.get_bars(coin, interval, now - datetime.timedelta(days=days),
                         now + datetime.timedelta(seconds=INTERVALS[interval]), src, a.offline)


def meta_for(a, coins):
    try:
        return data.hl_meta(coins, a.offline)
    except TraderError:
        return {}


def prices_at(a, cfg, coins, now):
    """Fresh prices; with --now (a replay) the last close at that moment instead."""
    if not coins:
        return {}
    if a.now and not a.offline:
        out = {}
        for c in coins:
            b = data.closed_bars(bars(a, cfg, c, now, days=1), cfg["interval"], now)
            if b:
                out[c] = b[-1]["c"]
        return out
    return data.prices(coins, source_of(a, cfg), a.offline, now)


def check_coin(cfg, coin):
    coin = coin.upper()
    if coin not in cfg["coins"]:
        raise TraderError("%s is not in your coins (%s): add it to trader/config.json first"
                          % (coin, ", ".join(cfg["coins"])))
    return coin


# ------------------------------------------------------------------ setup

def cmd_setup(a, cfg):
    target = path_in("config.json")
    if os.path.exists(target) and not a.force:
        print("%s already exists (use --force to start over)." % target)
    else:
        os.makedirs(os.path.dirname(target) or ".", exist_ok=True)
        shutil.copy(os.path.join(HERE, "config.example.json"), target)
        c = load_config(target)
        print("Wrote %s: coins %s, paper trading, %s USDT per coin, risk %s %% and margin %s %% of each balance." % (
            target, ", ".join(c["coins"]), "{:,.0f}".format(min(c["balances"].values())), c["risk_pct"], c["margin_pct"]))
    try:
        m = data.hl_meta(load_config(target)["coins"], a.offline)
        for c, r in m.items():
            print("  %-4s %s (Hyperliquid perp, size decimals %s, max leverage %sx)" % (
                c, r.get("midPx") or r.get("markPx"), r["szDecimals"], r["maxLeverage"]))
    except TraderError as e:
        print("  (could not reach Hyperliquid: %s)" % e)


# ------------------------------------------------------------------- scan

def cmd_scan(a, cfg):
    now = get_now(a)
    coins = [check_coin(cfg, c) for c in (a.coins or cfg["coins"])]
    open_, end = session_of(now, cfg["session_open"])
    meta = meta_for(a, coins)
    rows, hits = [], []
    for c in coins:
        try:
            b = bars(a, cfg, c, now, days=8, interval="5m")
            row, h = scanner.scan_coin(c, b, now, cfg, open_, end, meta.get(c))
        except TraderError as e:
            row, h = {"coin": c, "error": str(e)}, []
        rows.append(row)
        hits.extend(h)
    doc = {"as_of": iso(now), "session_open": iso(open_), "rows": rows, "hits": hits,
           "source": source_of(a, cfg)}
    if a.write:
        write_json("watchlist.json", jsonable(doc))
    out(a, jsonable(doc), scanner.describe(rows, hits, "%s (%s)" % (stamp(open_), session_label(cfg["session_open"])) if cfg["session_open"] not in ("00:00", "utc") else stamp(open_)))


# ------------------------------------------------------------------- news

def cmd_news(a, cfg):
    now = get_now(a)
    coins = [check_coin(cfg, c) for c in (a.coins or cfg["coins"])]
    items, errors = news.collect(coins, now, a.hours, a.offline)
    ctx = news.context(coins, meta_for(a, coins)) if not a.offline or a.now is None else {}
    doc = {"as_of": iso(now), "hours": a.hours, "context": ctx, "items": items, "errors": errors}
    out(a, jsonable(doc), news.describe(items, ctx, errors, a.limit))


# ------------------------------------------------------------------ entry

def entry_status(a, cfg, coin, now):
    open_, end = session_of(now, cfg["session_open"])
    b = bars(a, cfg, coin, now, days=2)
    closed = data.closed_bars(b, cfg["interval"], now)
    hist = [x for x in closed if x["t"] < ts(open_)][-60:]
    direction = a.direction or ("both" if cfg["allow_short"] else "long")
    if direction in ("short", "both") and not cfg["allow_short"]:
        raise TraderError("shorts are off: set \"allow_short\": true in trader/config.json first")
    return setups.evaluate(closed, now, open_, end, cfg, a.setup, direction, a.level, cfg["interval"], hist)


def entry_doc(coin, r, now, source):
    d = {"coin": coin, "setup": r["setup"], "status": r["status"], "side": r.get("side"),
         "direction": r["direction"], "interval": r["interval"],
         "entry": r.get("entry"), "entry_time": iso(r["entry_time"]) if r.get("entry_time") else None,
         "level": r.get("level"), "or_high": r.get("or_high"), "or_low": r.get("or_low"),
         "session_open": iso(r["session_open"]), "session_end": iso(r["session_end"]),
         "deadline": iso(r["deadline"]), "note": r.get("note"), "checked_at": iso(now), "source": source}
    if r.get("entry_mode") == "retest":
        d.update(entry_mode="retest", breakout_time=iso(r["breakout_time"]), breakout_close=r["breakout_close"],
                 valid_until=iso(r["retest_until"]),
                 fill_bar={"h": r["trigger_bar"]["h"], "l": r["trigger_bar"]["l"]} if r.get("trigger_bar") else None)
    return d


def entry_line(coin, r):
    s = r["status"]
    if s == "triggered" and r.get("entry_mode") == "retest":
        return "%s %s: TRIGGERED %s at %s on the retest, %s UTC. %s." % (
            coin, r["setup"], r["side"], setups.fmt(r["entry"]), r["entry_time"].strftime("%H:%M"),
            r["note"][:1].upper() + r["note"][1:])
    if s == "retest":
        return "%s %s: RETEST: %s. Plan it now: python3 cdt.py exit plan --write" % (coin, r["setup"], r["note"])
    if s == "triggered":
        return "%s %s: TRIGGERED %s at %s UTC, close %s (level %s)." % (
            coin, r["setup"], r["side"], r["entry_time"].strftime("%H:%M"), setups.fmt(r["entry"]),
            setups.fmt(r["level"]) if r.get("level") is not None else "n/a")
    rng = ""
    if r.get("or_high") is not None:
        rng = " Range %s to %s." % (setups.fmt(r["or_low"]), setups.fmt(r["or_high"]))
    last = r.get("last")
    lastp = " Last close %s (%s UTC)." % (setups.fmt(last["c"]), from_ts(last["t"] + 300).strftime("%H:%M")) if last else ""
    note = (r.get("note") or "").rstrip(".")
    return "%s %s: %s.%s%s %s" % (coin, r["setup"], s.upper(), rng, lastp, (note[:1].upper() + note[1:] + ".") if note else "")


def cmd_entry(a, cfg):
    coin = check_coin(cfg, a.coin)
    src = source_of(a, cfg)
    if a.action == "check":
        now = get_now(a)
        r = entry_status(a, cfg, coin, now)
        doc = entry_doc(coin, r, now, src)
        if a.write:
            write_json("entry.json", doc)
        out(a, doc, entry_line(coin, r))
        return
    # watch: one line per check until triggered, expired, or max checks
    now = get_now(a)
    simulated = bool(a.now)
    for n in range(a.max_checks):
        r = entry_status(a, cfg, coin, now)
        print("%s  %s" % (now.strftime("%H:%M:%S"), entry_line(coin, r)), flush=True)
        if r["status"] in ("triggered", "expired", "retest"):
            if r["status"] in ("triggered", "retest"):
                write_json("entry.json", entry_doc(coin, r, now, src))
                print("Saved trader/entry.json. Next: python3 cdt.py exit plan --write")
            return
        if simulated:
            now = now + datetime.timedelta(seconds=a.every)
        else:
            time.sleep(a.every)
            now = utc_now()
    print("Stopped after %d checks." % a.max_checks)


# ------------------------------------------------------------------- exit

def cmd_exit(a, cfg):
    if a.action == "show":
        p = read_json("plan.json", "plan (run exit plan --write)")
        out(a, p, exitplan.describe(p))
        return
    now = get_now(a)
    if a.coin:
        coin = check_coin(cfg, a.coin)
        if a.entry is None:
            raise TraderError("with --coin also give --entry PRICE")
        open_, end = session_of(now, cfg["session_open"])
        e = {"coin": coin, "side": a.side, "setup": a.setup or "manual", "entry": a.entry,
             "entry_time": iso(parse_time(a.entry_time)) if a.entry_time else iso(now),
             "or_high": a.or_high, "or_low": a.or_low, "session_open": iso(open_), "session_end": iso(end),
             "status": "triggered" if not a.pending else "pending", "interval": cfg["interval"],
             "source": source_of(a, cfg)}
    else:
        e = read_json("entry.json", "entry (run entry check COIN --write)")
        if e["status"] not in ("triggered", "retest"):
            raise TraderError("trader/entry.json says %s, not triggered: plan with --coin --entry --pending "
                              "for an entry that has not happened yet" % e["status"])
    if e.get("side") is None:
        e["side"] = "long"
    meta = meta_for(a, [e["coin"]])
    atr_v = None
    stop_rule = a.stop or ("or-mid" if e.get("or_high") is not None and e.get("setup") == "orb" else "atr")
    if stop_rule.startswith("atr"):
        et = parse_time(e["entry_time"])
        b = data.closed_bars(bars(a, cfg, e["coin"], et, days=1), cfg["interval"], et)
        atr_v = setups.atr(b[-60:])
    p = exitplan.build(e, cfg, stop_rule, a.target, meta, atr_v, now)
    if a.write:
        write_json("plan.json", p)
    out(a, p, exitplan.describe(p) + ("\nSaved trader/plan.json." if a.write else ""))


# ------------------------------------------------------------ time machine

def cmd_tm(a, cfg):
    p = read_json("plan.json", "plan (run exit plan --write)")
    src = source_of(a, cfg)
    entry_time = parse_time(p["entry_time"])
    days = HISTORY_DAYS.get(src, 18)
    b = data.get_bars(p["coin"], "5m", entry_time - datetime.timedelta(days=days),
                      entry_time + datetime.timedelta(seconds=1), src, a.offline)
    r = timemachine.run(p, b, cfg, a.replays, a.seed, a.window, src)
    if a.write:
        write_json("timemachine.json", r)
    out(a, r, timemachine.describe(r))


# ------------------------------------------------------------- size / risk

def cmd_size(a, cfg):
    p = read_json("plan.json", "plan (run exit plan --write)")
    now = get_now(a)
    acct = accounts.coin_account(cfg, p["coin"], ledger.load())
    px = prices_at(a, cfg, [p["coin"]], now).get(p["coin"]) if p.get("status") == "triggered" else None
    doc = sizing.size(p, cfg, meta_for(a, [p["coin"]]), now, acct, px)
    if a.write:
        write_json("orders.json", doc)
    out(a, doc, sizing.describe(doc) + ("\nSaved trader/orders.json. Next: python3 cdt.py risk" if a.write else ""))


def cmd_risk(a, cfg):
    now = get_now(a)
    orders = read_json("orders.json", "orders (run size --write)")
    coins = sorted({o["coin"] for o in orders["orders"]})
    meta = meta_for(a, coins)
    px = prices_at(a, cfg, coins, now)
    doc = risk.run(orders, cfg, now, px, meta, ledger.load())
    if not a.no_write:
        write_json("risk.json", doc)
    out(a, doc, risk.describe(doc))


# ---------------------------------------------------------------- broker

def cmd_ticket(a, cfg):
    now = get_now(a)
    orders = read_json("orders.json", "orders (run size --write)")
    risk_doc = read_json("risk.json", required=False)
    if a.action == "show":
        lines = []
        for o in orders["orders"]:
            st, why = broker.status(o, risk_doc, now)
            lines.append("#%d %s%s" % (o["index"], st, (": " + why) if why else ""))
            lines.append(broker.ticket_text(o, cfg["paper"]))
            if st == "READY":
                lines.append("  Reply yes to place exactly this %s order, anything else to skip it." %
                             ("paper" if cfg["paper"] else "LIVE"))
        out(a, {"orders": orders["orders"]}, "\n".join(lines))
        return
    led = ledger.load()
    o = next((x for x in orders["orders"] if x["index"] == a.index), None)
    px = prices_at(a, cfg, [o["coin"]], now).get(o["coin"]) if o else None
    trade, o = broker.confirm(orders, risk_doc, a.index, a.reply, now, px, cfg, led)
    ledger.save(led)
    if trade["status"] == "working":
        print("PAPER order %s: %s %s %s %s at %s, waiting until %s UTC. Stop %s." % (
            trade["id"], trade["side"].upper(), trade["entry_type"].upper(), trade["size"], trade["coin"],
            trade["entry"], (trade.get("valid_until") or trade["flat_by"])[11:16], trade["stop"]))
        print("python3 cdt.py ledger fills it when a bar trades back to %s, or cancels it after that." % trade["entry"])
    elif trade["mode"] == "paper":
        tgt = ("take-profits " + ", ".join("%s x %s" % (tp["price"], tp["size"]) for tp in trade["take_profits"])
               if trade.get("take_profits") else "target %s" % trade["target"])
        print("PAPER fill %s: %s %s %s at %s. Stop %s, %s, flat by %s." % (
            trade["id"], trade["side"].upper(), trade["size"], trade["coin"], trade["fill"],
            trade["stop"], tgt, stamp(parse_time(trade["flat_by"]))))
        print("Next: python3 cdt.py alerts add --from-plan, then python3 cdt.py ledger to follow it.")
    else:
        print(broker.live_steps(o).replace("<id>", trade["id"]))


def cmd_ledger(a, cfg):
    now = get_now(a)
    led = ledger.load()
    if a.action in ("fill", "close"):
        t = next((x for x in led["trades"] if x["id"] == a.id), None)
        if not t:
            raise TraderError("no trade %s in trader/ledger.json" % a.id)
        if a.action == "fill":
            if t["status"] != "pending-fill":
                raise TraderError("%s is %s, not waiting for a fill" % (a.id, t["status"]))
            t.update(fill=a.price, status="open", opened_at=iso(now) if a.now else t["opened_at"])
        else:
            if t["status"] != "open":
                raise TraderError("%s is not open" % a.id)
            left = ledger.size_left(t)
            part = round(ledger.pnl(t, a.price, cfg["fee_bps"], left), 2)
            t.setdefault("fills", []).append({"kind": "manual", "price": a.price, "size": left, "at": iso(now),
                                              "pnl": part})
            t.update(status="closed", exit=a.price, exit_reason="manual", closed_at=iso(now),
                     pnl=round(t.get("pnl", 0.0) + part, 2), loss_at_stop=0.0)
        ledger.save(led)

    def bars_for(coin, start):
        return data.get_bars(coin, cfg["interval"], start, now + datetime.timedelta(minutes=5),
                             source_of(a, cfg), a.offline)
    events = ledger.mark(led, bars_for, now, cfg["fee_bps"], cfg["interval"])
    if events:
        ledger.save(led)
    for t, f in events:
        if f["kind"] == "filled":
            print("FILLED %s %s: %s %s at %s (the retest), stop %s." % (
                t["id"], t["coin"], t["side"].upper(), t["size"], t["fill"], t["stop"]))
        elif f["kind"] == "cancelled":
            print("CANCELLED %s %s: the limit at %s never filled." % (t["id"], t["coin"], f["price"]))
        elif t["status"] == "closed" and f is t["fills"][-1]:
            print("CLOSED %s %s by %s at %s: %s" % (t["id"], t["coin"], t["exit_reason"], t["exit"],
                                                    usd(t["pnl"])))
        else:
            print("%s %s %s: closed %s at %s (%s), stop now %s, %s left" % (
                t["id"], t["coin"], f["kind"].upper(), f["size"], f["price"], usd(f["pnl"]), t["stop"],
                ledger.size_left(t)))
    coins = sorted({t["coin"] for t in led["trades"] if t["status"] in ledger.OPEN})
    px = prices_at(a, cfg, coins, now)
    open_, end = session_of(now, cfg["session_open"])
    st = ledger.session_stats(led, open_, end)
    text = ledger.describe(led, px, cfg["fee_bps"])
    text += "\nThis session: %d trades, realized %s, open risk %s." % (
        st["trades"], usd(st["realized"]), usd(st["open_risk"]))
    out(a, {"trades": led["trades"], "session": st}, text)


def cmd_balance(a, cfg):
    led = ledger.load()
    rows = [accounts.coin_account(cfg, c, led) for c in cfg["coins"]]
    out(a, rows, accounts.describe(rows, cfg))


# ---------------------------------------------------------------- alerts

def cmd_alerts(a, cfg):
    doc = alerts.load()
    if a.action == "add":
        if a.from_plan:
            added = alerts.from_plan(doc, read_json("plan.json", "plan"))
        else:
            kind = "above" if a.above is not None else "below" if a.below is not None else "at" if a.at else None
            price = a.above if a.above is not None else a.below
            coin = check_coin(cfg, a.coin) if a.coin else None
            added = [alerts.add(doc, coin, kind, price, a.at, a.note or "")]
        alerts.save(doc)
        print("Added:\n" + alerts.describe({"alerts": added}))
        return
    if a.action == "list":
        out(a, doc, alerts.describe(doc))
        return
    if a.action == "clear":
        doc["alerts"] = [x for x in doc["alerts"] if not x["fired_at"]] if not a.all else []
        alerts.save(doc)
        print("Cleared %s alerts." % ("all" if a.all else "the rung"))
        return
    now = get_now(a)
    checks = 1 if a.action == "check" else a.max_checks
    for n in range(checks):
        coins = sorted({x["coin"] for x in doc["alerts"] if x["coin"] and not x["fired_at"]})
        px = prices_at(a, cfg, coins, now)
        rings = alerts.check(doc, px, now)
        if rings:
            alerts.save(doc)
            for r in rings:
                print("\a*** ALERT %s: %s" % (r["id"], r["message"]), flush=True)
        elif a.action == "check":
            print("Nothing rang at %s. %d alerts waiting." % (stamp(now),
                                                              sum(1 for x in doc["alerts"] if not x["fired_at"])))
        if not any(not x["fired_at"] for x in doc["alerts"]):
            if a.action == "watch":
                print("Every alert has rung.")
            return
        if n + 1 < checks:
            if a.now:
                now = now + datetime.timedelta(seconds=a.every)
            else:
                time.sleep(a.every)
                now = utc_now()


# -------------------------------------------------------------- dashboard

def build_dashboard(a, cfg, cache):
    """One rebuild: bars and meta every time, news at most every --news-every minutes."""
    now = get_now(a)
    meta = meta_for(a, cfg["coins"])
    if not a.no_news and (cache.get("news_at") is None or a.now or
                          (now - cache["news_at"]).total_seconds() >= a.news_every * 60):
        cache["news"], cache["news_errors"] = news.collect(cfg["coins"], now, 12, a.offline)
        cache["news_at"] = now

    got = {}

    def bars_for(coin):
        got[coin] = bars(a, cfg, coin, now, days=HISTORY_DAYS.get(source_of(a, cfg), 18), interval="5m")
        return got[coin]
    doc = dashboard.build(cfg, now, bars_for, meta, cache.get("news"), cache.get("news_errors"), a.replays)
    if cfg.get("auto_paper") and not a.public:      # private: your paper journal on your own pages
        pdoc, events = paper_update(cfg, now, {c: got.get(c) or [] for c in cfg["coins"]}, meta)
        doc["paper"] = pdoc
        for line in paper_lines(events):
            print("  " + line, flush=True)
    files = dashboard.write(doc, a.out, a.refresh)
    return now, files, doc


def paper_update(cfg, now, bars_by_coin, meta):
    pdoc = autopaper.load() or autopaper.start(now)
    events = autopaper.run(pdoc, cfg, now, bars_by_coin, meta)
    autopaper.save(pdoc)
    return pdoc, events


def paper_lines(events):
    out = []
    for kind, x in events:
        if kind == "trade":
            out.append("PAPER %s %s %s %s at %s (%s), stop %s" % (x["id"], x["side"].upper(), x["size"], x["coin"],
                                                                x["fill"], x["setup"], x["stop"]))
        elif kind == "skipped":
            out.append("PAPER skipped %s %s at %s: %s" % (x["coin"], x["setup"], x["entry"], "; ".join(x["reasons"])))
        elif x["status"] == "closed" and kind not in ("filled",):
            out.append("PAPER %s %s %s at %s: %s, P&L %s" % (x["id"], x["coin"], kind.upper(), x.get("exit"),
                                                             x["exit_reason"], usd(x["pnl"])))
        else:
            out.append("PAPER %s %s %s hit, stop now %s" % (x["id"], x["coin"], kind.upper(), x["stop"]))
    return out


def cmd_paper(a, cfg):
    now = get_now(a)
    if a.action == "reset":
        if not a.yes:
            raise TraderError("this deletes trader/autopaper.json: run it again with --yes")
        autopaper.save(autopaper.start(now))
        print("Started a new paper journal at %s UTC: %s per coin." % (
            stamp(now), ", ".join("%s %.0f" % (c, cfg["balances"].get(c, 0)) for c in cfg["coins"])))
        return
    if not cfg.get("auto_paper") and not autopaper.load():
        raise TraderError('automatic paper trading is off: set "auto_paper": true in trader/config.json')
    got = {c: bars(a, cfg, c, now, days=HISTORY_DAYS.get(source_of(a, cfg), 18), interval="5m") for c in cfg["coins"]}
    pdoc, events = paper_update(cfg, now, got, meta_for(a, cfg["coins"]))
    for line in paper_lines(events):
        print(line)
    coins = sorted({t["coin"] for t in pdoc["trades"] if t["status"] == "open"})
    out(a, {"summary": autopaper.summary(pdoc, cfg), **pdoc},
        autopaper.describe(pdoc, cfg, prices_at(a, cfg, coins, now) if coins else None))


def cmd_dashboard(a, cfg):
    cache = {}
    now, files, doc = build_dashboard(a, cfg, cache)
    print("Dashboard %s: %s (%d pages)" % (stamp(now), os.path.abspath(os.path.join(a.out, "index.html")),
                                           len([f for f in files if f.endswith(".html")])))
    for r in doc["coins"]:
        tm = r.get("tm")
        print("  %-4s %s%s" % (r["coin"], r.get("error") or setups.fmt(r["price"]),
                               "  TM: %s" % tm["verdict"] if tm else ""))
    if not a.serve:
        return
    import functools
    import http.server
    import threading
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=os.path.abspath(a.out))
    handler.log_message = lambda *args: None
    httpd = http.server.ThreadingHTTPServer((a.host, a.port), handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    url = "http://%s:%d/" % ("127.0.0.1" if a.host in ("0.0.0.0", "") else a.host, a.port)
    print("Open %s  (rebuilt every %g minutes, Ctrl+C to stop)" % (url, a.every), flush=True)
    if a.open:
        import webbrowser
        webbrowser.open(url)
    try:
        while True:
            time.sleep(a.every * 60)
            try:
                now, _, _ = build_dashboard(a, cfg, cache)
                print("  rebuilt %s" % stamp(now), flush=True)
            except TraderError as e:
                print("  rebuild failed: %s (the last pages stay up)" % e, flush=True)
    finally:
        httpd.shutdown()


# --------------------------------------------------------------- snapshot

def cmd_snapshot(a, cfg):
    """Save today's data as an offline folder (for tests and for replaying a day)."""
    import gzip
    now = get_now(a)
    os.makedirs(os.path.join(a.dir, "news"), exist_ok=True)
    for c in cfg["coins"]:
        b = data.get_bars(c, "5m", now - datetime.timedelta(days=HISTORY_DAYS[source_of(a, cfg)]),
                          now + datetime.timedelta(minutes=5), source_of(a, cfg))
        with gzip.open(os.path.join(a.dir, "%s-5m.json.gz" % c), "wt") as fh:
            json.dump(data.bars_to_rows(b), fh, separators=(",", ":"))
        print("%s: %d bars, %s to %s" % (c, len(b), stamp(from_ts(b[0]["t"])), stamp(from_ts(b[-1]["t"]))))
    raw = data.meta_raw()
    keep = [i for i, u in enumerate(raw[0]["universe"]) if u["name"] in cfg["coins"]]
    raw = [{"universe": [raw[0]["universe"][i] for i in keep]}, [raw[1][i] for i in keep]]
    with open(os.path.join(a.dir, "meta.json"), "w") as fh:
        json.dump(raw, fh)
    for name, url in news.FEEDS.items():
        try:
            raw = news.fetch(url)
            with open(os.path.join(a.dir, "news", name + ".xml"), "wb") as fh:
                fh.write(raw)
        except Exception as e:
            print("news %s skipped: %s" % (name, e))
    print("Saved to %s at %s." % (a.dir, stamp(now)))


# ------------------------------------------------------------------ main

def main(argv=None):
    ap = argparse.ArgumentParser(prog="cdt.py", description="Crypto Day Trader (BTC, ETH, SOL, HYPE). "
                                 "Not financial advice.")
    ap.add_argument("--now", help="pin the clock, 'YYYY-MM-DD HH:MM' UTC")
    ap.add_argument("--offline", help="read saved data from this folder")
    ap.add_argument("--source", choices=("hyperliquid", "coinbase"))
    ap.add_argument("--config", help="config file (default trader/config.json)")
    ap.add_argument("--json", action="store_true")
    sub = ap.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("setup", help="write trader/config.json")
    s.add_argument("--force", action="store_true")

    s = sub.add_parser("scan", help="setups on every coin")
    s.add_argument("--coins", nargs="+")
    s.add_argument("--write", action="store_true")

    s = sub.add_parser("news", help="headlines and market context")
    s.add_argument("--coins", nargs="+")
    s.add_argument("--hours", type=float, default=12)
    s.add_argument("--limit", type=int, default=8)

    s = sub.add_parser("entry", help="entry timer")
    s.add_argument("action", choices=("check", "watch"))
    s.add_argument("coin")
    s.add_argument("--setup", choices=setups.SETUPS, default="orb")
    s.add_argument("--level", type=float)
    s.add_argument("--direction", choices=("long", "short", "both"))
    s.add_argument("--write", action="store_true")
    s.add_argument("--every", type=int, default=30)
    s.add_argument("--max-checks", type=int, default=2880)

    s = sub.add_parser("exit", help="exit planner")
    s.add_argument("action", choices=("plan", "show"))
    s.add_argument("--stop", help="or-mid | or | atr[:K] | pct:X | price:X")
    s.add_argument("--target", help="1R | 1.5R | 2R | pct:X | price:X")
    s.add_argument("--coin")
    s.add_argument("--entry", type=float)
    s.add_argument("--side", choices=("long", "short"), default="long")
    s.add_argument("--setup")
    s.add_argument("--entry-time")
    s.add_argument("--or-high", type=float)
    s.add_argument("--or-low", type=float)
    s.add_argument("--pending", action="store_true", help="the entry has not triggered yet")
    s.add_argument("--write", action="store_true")

    s = sub.add_parser("tm", help="time machine")
    s.add_argument("action", choices=("run",))
    s.add_argument("--replays", type=int)
    s.add_argument("--seed", type=int)
    s.add_argument("--window", type=int, default=2)
    s.add_argument("--write", action="store_true")

    s = sub.add_parser("size", help="position size -> orders.json")
    s.add_argument("--write", action="store_true")

    s = sub.add_parser("risk", help="PASS / BLOCK")
    s.add_argument("--no-write", action="store_true")

    s = sub.add_parser("ticket", help="tickets and your yes")
    s.add_argument("action", choices=("show", "confirm"))
    s.add_argument("index", type=int, nargs="?", default=1)
    s.add_argument("--reply")

    s = sub.add_parser("ledger", help="positions and P&L")
    s.add_argument("action", nargs="?", choices=("show", "fill", "close"), default="show")
    s.add_argument("id", nargs="?")
    s.add_argument("--price", type=float)

    sub.add_parser("balance", help="per-coin balance, risk and margin budgets")

    s = sub.add_parser("paper", help="automatic paper trading: the journal, per coin")
    s.add_argument("action", nargs="?", default="show", choices=["show", "reset"])
    s.add_argument("--yes", action="store_true", help="with reset: really start over")

    s = sub.add_parser("alerts", help="price and time alerts")
    s.add_argument("action", choices=("add", "list", "check", "watch", "clear"))
    s.add_argument("--from-plan", action="store_true")
    s.add_argument("--coin")
    s.add_argument("--above", type=float)
    s.add_argument("--below", type=float)
    s.add_argument("--at")
    s.add_argument("--note")
    s.add_argument("--every", type=int, default=30)
    s.add_argument("--max-checks", type=int, default=2880)
    s.add_argument("--all", action="store_true")

    s = sub.add_parser("dashboard", help="HTML dashboard: overview + a page per coin")
    s.add_argument("--out", default="dashboard", help="output folder (default ./dashboard)")
    s.add_argument("--serve", action="store_true", help="serve it locally and rebuild on a timer")
    s.add_argument("--every", type=float, default=5, help="minutes between rebuilds with --serve")
    s.add_argument("--news-every", type=float, default=15, help="minutes between news refreshes")
    s.add_argument("--no-news", action="store_true")
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=8765)
    s.add_argument("--open", action="store_true", help="open it in your browser")
    s.add_argument("--refresh", type=int, default=60, help="seconds before the browser reloads the page (0 = never)")
    s.add_argument("--replays", type=int, help="Time Machine replays per coin (default from config)")
    s.add_argument("--public", action="store_true",
                   help="for publishing (GitHub Pages): market data only, no paper journal")

    s = sub.add_parser("snapshot", help="save data for offline replay")
    s.add_argument("--dir", required=True)

    argv = list(sys.argv[1:] if argv is None else argv)
    as_json = "--json" in argv              # accepted anywhere on the line
    argv = [x for x in argv if x != "--json"]
    a = ap.parse_args(argv)
    a.json = a.json or as_json
    try:
        cfg = load_config(a.config)
        if a.cmd in ("ledger",) and a.action in ("fill", "close") and (not a.id or a.price is None):
            raise TraderError("ledger %s needs a trade id and --price" % a.action)
        {"setup": cmd_setup, "scan": cmd_scan, "news": cmd_news, "entry": cmd_entry, "exit": cmd_exit,
         "tm": cmd_tm, "size": cmd_size, "risk": cmd_risk, "ticket": cmd_ticket, "ledger": cmd_ledger,
         "alerts": cmd_alerts, "balance": cmd_balance, "paper": cmd_paper, "snapshot": cmd_snapshot, "dashboard": cmd_dashboard}[a.cmd](a, cfg)
    except TraderError as e:
        print("cdt.py: %s" % e, file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130
    return 0


if __name__ == "__main__":
    sys.exit(main())

