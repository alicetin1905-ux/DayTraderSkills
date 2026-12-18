"""Dashboard: an overview page and one page per coin, as static HTML.

For every coin it runs the scanner, finds this session's setup (the opening-
range breakout first, then the oversold bounce), plans it with the default
stop and target, runs the Time Machine on it, and follows what happened since
the trigger. While the opening range is up but has not broken, it plans the
breakout as if it fired now at the range edge ("if it breaks now").

Only public market data goes on the pages: no account size, positions or
ledger, so they can be published (GitHub Pages) as they are.

    python3 cdt.py dashboard                      # -> ./dashboard/index.html, BTC.html, ...
    python3 cdt.py dashboard --serve              # http://127.0.0.1:8765, rebuilt every 5 minutes
"""
import datetime
import html
import json
import os

from . import data, exitplan, news, scanner, setups, timemachine
from .core import (DAY, TraderError, from_ts, iso, parse_time, session_of, ts)

STEP = 300
CHART_BEFORE = datetime.timedelta(hours=6)


# ------------------------------------------------------------------ data

def follow(bars, trigger_t, stop, target, side, flat_t):
    """What happened after the trigger bar: the first touch of stop or target, or still open."""
    long_ = side == "long"
    for b in bars:
        if b["t"] <= trigger_t:
            continue
        if b["t"] + STEP > flat_t:
            return {"state": "flat", "at": from_ts(flat_t)}
        if (b["l"] <= stop) if long_ else (b["h"] >= stop):
            return {"state": "stop", "at": from_ts(b["t"] + STEP)}
        if (b["h"] >= target) if long_ else (b["l"] <= target):
            return {"state": "target", "at": from_ts(b["t"] + STEP)}
    return {"state": "open", "at": None}


def coin_report(coin, bars, now, cfg, meta_row=None, replays=None):
    open_, end = session_of(now, cfg["session_open"])
    closed = data.closed_bars(bars, "5m", now)
    if not closed:
        return {"coin": coin, "error": "geen data"}
    row, hits = scanner.scan_coin(coin, closed, now, cfg, open_, end, meta_row)
    hist = [b for b in closed if b["t"] < ts(open_)][-60:]
    direction = "both" if cfg["allow_short"] else "long"
    orb = setups.evaluate(closed, now, open_, end, cfg, "orb", direction, history=hist)
    bounce = setups.evaluate(closed, now, open_, end, cfg, "bounce", direction, history=hist)
    deadline = orb["deadline"]
    price = closed[-1]["c"]
    meta = {coin: meta_row} if meta_row else None
    rep = {"coin": coin, "price": price, "row": row, "_bars": closed, "hits": hits, "now": now,
           "session_open": open_, "session_end": end, "deadline": deadline,
           "orb": orb, "bounce": bounce, "plan": None, "tm": None, "trade": None, "tm_error": None}

    pick = orb if orb["status"] == "triggered" else bounce if bounce["status"] == "triggered" else None
    entry_doc = None
    if pick:
        entry_doc = {"coin": coin, "setup": pick["setup"], "side": pick["side"], "entry": pick["entry"],
                     "entry_time": iso(pick["entry_time"]), "or_high": pick.get("or_high"),
                     "or_low": pick.get("or_low"), "level": pick.get("level"),
                     "session_open": iso(open_), "session_end": iso(end), "status": "triggered",
                     "interval": "5m"}
        rep["mode"] = "triggered"
    elif orb["status"] == "waiting" and orb.get("or_high") is not None:
        side = "long" if direction != "short" else "short"
        lvl = orb["or_high"] if side == "long" else orb["or_low"]
        entry_doc = {"coin": coin, "setup": "orb", "side": side, "entry": lvl, "entry_time": iso(now),
                     "or_high": orb["or_high"], "or_low": orb["or_low"], "level": lvl,
                     "session_open": iso(open_), "session_end": iso(end), "status": "pending",
                     "interval": "5m"}
        rep["mode"] = "pending"
    else:
        rep["mode"] = "none"

    if entry_doc:
        try:
            atr_v = None
            if not (entry_doc["setup"] == "orb" and entry_doc.get("or_high") is not None):
                et = parse_time(entry_doc["entry_time"])
                atr_v = setups.atr([b for b in closed if b["t"] + STEP <= ts(et)][-60:])
            plan = exitplan.build(entry_doc, cfg, None, None, meta, atr_v, now)
            rep["plan"] = plan
            rep["tm"] = timemachine.run(plan, closed, cfg, replays)
        except TraderError as e:
            rep["tm_error"] = str(e)
        if rep["plan"] and rep["mode"] == "triggered":
            p = rep["plan"]
            trig_t = pick["trigger_bar"]["t"]
            f = follow(closed, trig_t, p["stop"], p["target"], p["side"], ts(parse_time(p["flat_by"])))
            sign = 1 if p["side"] == "long" else -1
            run = sign * (price - p["entry"]) / p["entry"] * 100
            if f["state"] == "open":
                if now >= deadline:
                    f["note"] = "entry-venster dicht"
                elif run > float(cfg["stale_pct"]):
                    f["note"] = "te laat: %.2f %% voorbij de entry" % run
                else:
                    f["note"] = "nog in te stappen"
            rep["trade"] = f
            rep["run_pct"] = run
    return rep


def build(cfg, now, bars_for, meta, news_items=None, news_errors=None, replays=None):
    reps = []
    for c in cfg["coins"]:
        try:
            reps.append(coin_report(c, bars_for(c), now, cfg, meta.get(c), replays))
        except TraderError as e:
            reps.append({"coin": c, "error": str(e)})
    return {"now": now, "cfg": cfg, "coins": reps, "news": news_items or [], "news_errors": news_errors or [],
            "context": news.context(cfg["coins"], meta) if meta else {}}


# ------------------------------------------------------------------ html

def esc(x):
    return html.escape(str(x), quote=True)


def fp(x):
    return "–" if x is None else setups.fmt(x)


def sgn(x, d=2):
    return "–" if x is None else ("%+." + str(d) + "f %%") % x


def nl_offset(dt):
    """Hours Amsterdam is ahead of UTC: +1 in winter, +2 from the last Sunday of March
    to the last Sunday of October, 01:00 UTC (EU rules)."""
    y = dt.year

    def last_sunday(m):
        d = datetime.date(y, m, 31)
        return d - datetime.timedelta(days=(d.weekday() + 1) % 7)
    start = datetime.datetime.combine(last_sunday(3), datetime.time(1), dt.tzinfo)
    stop = datetime.datetime.combine(last_sunday(10), datetime.time(1), dt.tzinfo)
    return 2 if start <= dt < stop else 1


def local(dt):
    return dt + datetime.timedelta(hours=nl_offset(dt))


def lt(dt):
    """A time as the dashboard shows it: Dutch local time, '15:50'."""
    return "–" if dt is None else local(dt).strftime("%H:%M")


def lt_day(dt):
    return "–" if dt is None else local(dt).strftime("%d-%m %H:%M")


def tz_label(dt):
    return "UTC+%d" % nl_offset(dt)


CSS = """
:root{--bg:#0f1115;--card:#171a21;--line:#262b36;--ink:#e6e8ee;--mute:#8b93a7;--up:#22c55e;--down:#ef4444;
--blue:#60a5fa;--amber:#f59e0b;--grey:#6b7280}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);
font:14px/1.45 system-ui,-apple-system,Segoe UI,Roboto,sans-serif}
a{color:var(--blue);text-decoration:none}a:hover{text-decoration:underline}
header{display:flex;flex-wrap:wrap;gap:12px;align-items:center;padding:14px 20px;border-bottom:1px solid var(--line);
position:sticky;top:0;background:var(--bg);z-index:2}
header .brand{font-weight:700;margin-right:8px}header nav a{padding:5px 10px;border-radius:6px;color:var(--ink)}
header nav a.on{background:var(--card);border:1px solid var(--line)}header .meta{margin-left:auto;color:var(--mute);font-size:12px}
main{max-width:1200px;margin:0 auto;padding:18px 20px 40px}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(260px,1fr));gap:14px}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:14px 16px}
.card h2,.card h3{margin:0 0 8px;font-size:15px}.big{font-size:24px;font-weight:700}
.mute{color:var(--mute)}.up{color:var(--up)}.down{color:var(--down)}.small{font-size:12px}
.pill{display:inline-block;padding:2px 8px;border-radius:999px;font-size:12px;border:1px solid var(--line);margin:2px 4px 2px 0}
.pill.ok{border-color:#14532d;background:#052e16;color:#86efac}.pill.bad{border-color:#7f1d1d;background:#450a0a;color:#fca5a5}
.pill.wait{border-color:#713f12;background:#422006;color:#fcd34d}
table{width:100%;border-collapse:collapse}th,td{padding:7px 8px;border-bottom:1px solid var(--line);text-align:right}
.scroll td,.scroll th{white-space:nowrap}td:first-child{color:var(--mute)}.scroll td:first-child{color:var(--ink)}
th:first-child,td:first-child{text-align:left}th{color:var(--mute);font-weight:500;font-size:12px}
.scroll{overflow-x:auto}.bar{display:flex;height:22px;border-radius:6px;overflow:hidden;margin:8px 0}
.bar div{display:flex;align-items:center;justify-content:center;font-size:11px;color:#04130a;font-weight:600}
svg{width:100%;height:auto;display:block}.section{margin-top:16px}
ul.news{list-style:none;padding:0;margin:0}ul.news li{padding:7px 0;border-bottom:1px solid var(--line)}
.verdict{font-size:16px;font-weight:700;margin:6px 0}
footer{color:var(--mute);font-size:12px;max-width:1200px;margin:0 auto;padding:0 20px 30px}
"""


def page(title, nav_on, coins, body, now, refresh, session_txt):
    links = ['<a href="index.html" class="%s">Overzicht</a>' % ("on" if nav_on == "index" else "")]
    links += ['<a href="%s.html" class="%s">%s</a>' % (c, "on" if nav_on == c else "", c) for c in coins]
    meta_refresh = '<meta http-equiv="refresh" content="%d">' % refresh if refresh else ""
    return """<!DOCTYPE html><html lang="nl"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">%s<title>%s</title><style>%s</style></head><body>
<header><span class="brand">Crypto Day Trader</span><nav>%s</nav>
<span class="meta">Bijgewerkt %s · sessie vanaf %s · tijden in NL-tijd (%s)</span></header>
<main>%s</main>
<footer>Data: Hyperliquid (gratis publieke API), nieuws: RSS. Alleen gesloten 5-minuten-candles tellen.
De Time Machine is een simulatie op basis van de eigen recente candles van de coin, geen voorspelling.
Geen financieel advies: de meeste daytraders verliezen geld.</footer></body></html>""" % (
        meta_refresh, esc(title), CSS, "".join(links), esc(lt_day(now)), esc(lt(session_of(now, session_txt)[0])), esc(tz_label(now)), body)


def status_pill(rep):
    if rep.get("error"):
        return '<span class="pill bad">%s</span>' % esc(rep["error"])
    tr = rep.get("trade")
    if rep["mode"] == "triggered" and tr:
        p = rep["plan"]
        what = "%s %s" % (p["setup"].upper(), "long" if p["side"] == "long" else "short")
        if tr["state"] == "target":
            return '<span class="pill ok">%s: target geraakt %s</span>' % (what, esc(lt(tr["at"])))
        if tr["state"] == "stop":
            return '<span class="pill bad">%s: stop geraakt %s</span>' % (what, esc(lt(tr["at"])))
        if tr["state"] == "flat":
            return '<span class="pill">%s: gesloten op flat-by</span>' % what
        cls = "ok" if tr.get("note") == "nog in te stappen" else "wait"
        return '<span class="pill %s">%s: open, %s</span>' % (cls, what, esc(tr.get("note", "")))
    if rep["mode"] == "triggered":
        return '<span class="pill">%s getriggerd</span>' % esc(rep["orb"]["setup"])
    if rep["mode"] == "pending":
        return '<span class="pill wait">ORB wacht: close boven %s nodig</span>' % esc(fp(rep["orb"]["or_high"]))
    st = rep["orb"]["status"]
    label = {"forming": "opening range vormt zich", "expired": "geen setup, venster dicht",
             "no-data": "geen data"}.get(st, st)
    return '<span class="pill">%s</span>' % esc(label)


def tm_bar(tm):
    if not tm:
        return ""
    return ('<div class="bar"><div style="width:%.1f%%;background:var(--up)">%s</div>'
            '<div style="width:%.1f%%;background:var(--down)">%s</div>'
            '<div style="width:%.1f%%;background:var(--grey)">%s</div></div>') % (
        tm["target_pct"], "%.0f%%" % tm["target_pct"] if tm["target_pct"] >= 8 else "",
        tm["stop_pct"], "%.0f%%" % tm["stop_pct"] if tm["stop_pct"] >= 8 else "",
        tm["neither_pct"], "%.0f%%" % tm["neither_pct"] if tm["neither_pct"] >= 8 else "")


VERDICT_NL = {
    "Close to a coin flip": "Muntworp", "Close to break-even": "Rond break-even",
    "Leans toward the target": "Neigt naar het target", "Leans toward the stop": "Neigt naar de stop",
    "Strongly toward the target": "Sterk richting target", "Strongly toward the stop": "Sterk richting stop",
}


def verdict_nl(tm):
    v = VERDICT_NL.get(tm["verdict"], tm["verdict"])
    cls = "up" if "target" in v else "down" if "stop" in v else ""
    return '<span class="%s">%s</span>' % (cls, esc(v))


def sparkline(bars, w=240, h=48):
    if len(bars) < 2:
        return ""
    cs = [b["c"] for b in bars]
    lo, hi = min(cs), max(cs)
    span = (hi - lo) or 1
    pts = " ".join("%.1f,%.1f" % (i * w / (len(cs) - 1), h - 3 - (c - lo) / span * (h - 6)) for i, c in enumerate(cs))
    col = "var(--up)" if cs[-1] >= cs[0] else "var(--down)"
    return '<svg viewBox="0 0 %d %d" preserveAspectRatio="none" style="height:%dpx"><polyline fill="none" stroke="%s" stroke-width="1.6" points="%s"/></svg>' % (w, h, h, col, pts)


def candles(bars, lines, marks, open_t, w=1000, h=360):
    """Inline SVG candlestick chart with horizontal levels and vertical markers."""
    if not bars:
        return '<p class="mute">Geen candles.</p>'
    padl, padr, padt, padb = 8, 118, 10, 24
    vals = [b["h"] for b in bars] + [b["l"] for b in bars] + [v for _, v, _ in lines if v is not None]
    lo, hi = min(vals), max(vals)
    span = (hi - lo) or 1
    lo -= span * 0.03
    hi += span * 0.03
    n = len(bars)
    cw = (w - padl - padr) / n

    def y(v):
        return padt + (hi - v) / (hi - lo) * (h - padt - padb)

    def x(i):
        return padl + i * cw + cw / 2
    out = ['<svg viewBox="0 0 %d %d" role="img">' % (w, h)]
    every = 7200 if n <= 200 else 14400
    for i, b in enumerate(bars):
        if (b["t"] + nl_offset(from_ts(b["t"])) * 3600) % every == 0:
            out.append('<line x1="%.1f" x2="%.1f" y1="%d" y2="%d" stroke="#1f2430"/>' % (x(i), x(i), padt, h - padb))
            out.append('<text x="%.1f" y="%d" fill="#8b93a7" font-size="11" text-anchor="middle">%s</text>' % (
                x(i), h - 7, lt(from_ts(b["t"]))))
    for i, b in enumerate(bars):
        if b["t"] == open_t:
            out.append('<line x1="%.1f" x2="%.1f" y1="%d" y2="%d" stroke="#60a5fa" stroke-dasharray="3 3"/>' % (
                x(i) - cw / 2, x(i) - cw / 2, padt, h - padb))
        up = b["c"] >= b["o"]
        col = "#22c55e" if up else "#ef4444"
        top, bot = y(max(b["o"], b["c"])), y(min(b["o"], b["c"]))
        tip = "%s  O %s  H %s  L %s  C %s" % (lt_day(from_ts(b["t"])),
                                                fp(b["o"]), fp(b["h"]), fp(b["l"]), fp(b["c"]))
        out.append('<g><title>%s</title><line x1="%.1f" x2="%.1f" y1="%.1f" y2="%.1f" stroke="%s"/>'
                   '<rect x="%.1f" y="%.1f" width="%.1f" height="%.1f" fill="%s"/></g>' % (
                       esc(tip), x(i), x(i), y(b["h"]), y(b["l"]), col,
                       x(i) - max(cw * 0.35, 0.4), top, max(cw * 0.7, 0.8), max(bot - top, 0.8), col))
    placed = []
    for label, v, color in sorted([l for l in lines if l[1] is not None], key=lambda l: -l[1]):
        out.append('<line x1="%d" x2="%d" y1="%.1f" y2="%.1f" stroke="%s" stroke-dasharray="5 4"/>' % (
            padl, w - padr, y(v), y(v), color))
        ty = y(v) + 4
        while any(abs(ty - p_) < 13 for p_ in placed):      # keep labels of close levels apart
            ty += 13
        placed.append(ty)
        out.append('<text x="%d" y="%.1f" fill="%s" font-size="11">%s %s</text>' % (
            w - padr + 4, ty, color, esc(label), esc(fp(v))))
    for t, color, label in marks:
        idx = [i for i, b in enumerate(bars) if b["t"] == t]
        if idx:
            i = idx[0]
            out.append('<circle cx="%.1f" cy="%.1f" r="4" fill="none" stroke="%s" stroke-width="2"><title>%s</title></circle>' % (
                x(i), y(bars[i]["c"]), color, esc(label)))
    out.append("</svg>")
    return "".join(out)


def overview(doc, session_txt):
    reps = doc["coins"]
    cards = []
    for r in reps:
        if r.get("error"):
            cards.append('<div class="card"><h2>%s</h2>%s</div>' % (esc(r["coin"]), status_pill(r)))
            continue
        row = r["row"]
        day = [b for b in r["_bars"] if b["t"] >= ts(r["now"] - DAY)]
        tm = r["tm"]
        tm_txt = ""
        if tm:
            tm_txt = '%s<div class="small">Time Machine: %s · target eerst %.0f %%, stop eerst %.0f %% · %+.2fR na fees</div>' % (
                tm_bar(tm), verdict_nl(tm), tm["target_pct"], tm["stop_pct"], tm["avg_r_after_fees"])
        cards.append("""<div class="card"><h2><a href="%s.html">%s</a></h2>
<div class="big">%s</div><div class="small"><span class="%s">%s</span> sessie · <span class="%s">%s</span> 24u</div>
%s<div>%s</div>%s</div>""" % (
            esc(r["coin"]), esc(r["coin"]), esc(fp(r["price"])),
            "up" if (row.get("session_change_pct") or 0) >= 0 else "down", esc(sgn(row.get("session_change_pct"))),
            "up" if (row.get("change_24h_pct") or 0) >= 0 else "down", esc(sgn(row.get("change_24h_pct"))),
            sparkline(day), status_pill(r), tm_txt))
    rows = []
    for r in reps:
        if r.get("error"):
            continue
        row, s = r["row"], r["row"]["setups"]
        rows.append("<tr><td><a href='%s.html'>%s</a></td><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td>"
                    "<td>%s</td><td>%s</td><td>%s</td><td>%s</td></tr>" % (
                        esc(r["coin"]), esc(r["coin"]), esc(fp(row["price"])), esc(sgn(row.get("session_change_pct"))),
                        esc(sgn(row.get("change_24h_pct"))), esc(sgn(row.get("daily_atr_pct")).lstrip("+")),
                        esc(row.get("rsi_1h") if row.get("rsi_1h") is not None else "–"),
                        esc(row.get("rsi_5m") if row.get("rsi_5m") is not None else "–"),
                        esc("%s %%" % row["range_7d_pos_pct"] if row.get("range_7d_pos_pct") is not None else "–"),
                        esc(sgn(row.get("funding_apr_pct"), 1)),
                        esc(" / ".join(s.get(k, "–") for k in ("orb", "bounce", "breakout")))))
    table = """<div class="card section"><h3>Scanner</h3><div class="scroll"><table>
<tr><th>Coin</th><th>Prijs</th><th>Sessie</th><th>24u</th><th>ATR dag</th><th>RSI 1u</th><th>RSI 5m</th>
<th>7d-range</th><th>Funding/jr</th><th>orb / bounce / breakout</th></tr>%s</table></div>
<p class="small mute">7d-range: waar de prijs in zijn 7-daagse range zit (0 %% = laagste, 100 %% = hoogste).
Funding positief = longs betalen shorts.</p></div>""" % "".join(rows)
    return '<div class="grid">%s</div>%s%s' % ("".join(cards), table, news_block(doc["news"], None, doc["news_errors"]))


def news_block(items, coin, errors=(), limit=12):
    sel = [i for i in items if coin is None or coin in i["coins"]][:limit]
    if not sel:
        return '<div class="card section"><h3>Nieuws</h3><p class="mute">Geen headlines in de laatste 12 uur.</p></div>'
    lis = []
    for it in sel:
        link = it["link"] if it["link"].startswith(("https://", "http://")) else None
        title = '<a href="%s" target="_blank" rel="noopener">%s</a>' % (esc(link), esc(it["title"])) if link else esc(it["title"])
        tags = "".join('<span class="pill">#%s</span>' % esc(t) for t in it["tags"])
        lis.append('<li>%s<div class="small mute">%s · %s · %s %s</div></li>' % (
            title, esc(lt(it["time"])), esc(it["source"]), esc(" ".join(it["coins"])), tags))
    err = "".join('<div class="small mute">(feed overgeslagen: %s)</div>' % esc(e) for e in errors)
    return '<div class="card section"><h3>Nieuws%s</h3><ul class="news">%s</ul>%s</div>' % (
        "" if coin is None else " " + esc(coin), "".join(lis), err)


def coin_page(r, doc):
    if r.get("error"):
        return '<div class="card"><h2>%s</h2>%s</div>' % (esc(r["coin"]), status_pill(r))
    row, p, tm, orb = r["row"], r["plan"], r["tm"], r["orb"]
    start = ts(r["session_open"] - CHART_BEFORE)
    cb = [b for b in r["_bars"] if b["t"] >= start]
    lines = [("OR hoog", orb.get("or_high"), "#9ca3af"), ("OR laag", orb.get("or_low"), "#9ca3af")]
    marks = []
    if p:
        lines += [("entry", p["entry"], "#60a5fa"), ("stop", p["stop"], "#ef4444"), ("target", p["target"], "#22c55e")]
        if r["mode"] == "triggered":
            pick = orb if orb["status"] == "triggered" else r["bounce"]
            marks.append((pick["trigger_bar"]["t"], "#60a5fa", "trigger"))
    ctx = doc["context"].get(r["coin"], {})
    head = """<div class="grid"><div class="card"><h2>%s</h2><div class="big">%s</div>
<div class="small"><span class="%s">%s</span> sessie · <span class="%s">%s</span> 24u</div><div>%s</div></div>
<div class="card"><h3>Markt</h3><table>
<tr><td>Funding</td><td>%s per jaar</td></tr><tr><td>Open interest</td><td>%s</td></tr>
<tr><td>Volume 24u</td><td>%s</td></tr><tr><td>RSI 1u / 5m</td><td>%s / %s</td></tr>
<tr><td>Dag-ATR</td><td>%s</td></tr><tr><td>7d laag – hoog</td><td>%s – %s</td></tr></table></div>
<div class="card"><h3>Sessie</h3><table>
<tr><td>Open</td><td>%s</td></tr><tr><td>Opening range</td><td>%s – %s</td></tr>
<tr><td>Sessie laag – hoog</td><td>%s – %s</td></tr><tr><td>Entries tot</td><td>%s</td></tr>
<tr><td>Vorige sessie hoog</td><td>%s</td></tr><tr><td>orb / bounce / breakout</td><td>%s</td></tr></table></div></div>""" % (
        esc(r["coin"]), esc(fp(r["price"])),
        "up" if (row.get("session_change_pct") or 0) >= 0 else "down", esc(sgn(row.get("session_change_pct"))),
        "up" if (row.get("change_24h_pct") or 0) >= 0 else "down", esc(sgn(row.get("change_24h_pct"))),
        status_pill(r),
        esc(sgn(row.get("funding_apr_pct"), 1)),
        esc("$%s M" % "{:,.0f}".format(ctx["open_interest_usd"] / 1e6) if ctx.get("open_interest_usd") else "–"),
        esc("$%s M" % "{:,.0f}".format(ctx["volume_24h_usd"] / 1e6) if ctx.get("volume_24h_usd") else "–"),
        esc(row.get("rsi_1h", "–")), esc(row.get("rsi_5m", "–")),
        esc(sgn(row.get("daily_atr_pct")).lstrip("+")), esc(fp(row.get("low_7d"))), esc(fp(row.get("high_7d"))),
        esc(lt(r["session_open"])), esc(fp(orb.get("or_low"))), esc(fp(orb.get("or_high"))),
        esc(fp(row.get("session_low"))), esc(fp(row.get("session_high"))), esc(lt(r["deadline"])),
        esc(fp(row.get("prev_high"))), esc(" / ".join(row["setups"].get(k, "–") for k in ("orb", "bounce", "breakout"))))
    chart = '<div class="card section"><h3>5-minuten-candles (blauwe stippellijn = sessie-open)</h3>%s</div>' % candles(
        cb, lines, marks, ts(r["session_open"]))
    plan_html = ""
    if p:
        title = "Plan" if r["mode"] == "triggered" else "Als het nu uitbreekt (nog niet getriggerd)"
        plan_html = """<div class="card"><h3>%s</h3><table>
<tr><td>Setup</td><td>%s %s</td></tr><tr><td>Entry</td><td>%s%s</td></tr>
<tr><td>Stop</td><td>%s (%s, %.2f %%)</td></tr><tr><td>Target</td><td>%s (%s)</td></tr>
<tr><td>Reward:risk</td><td>%.2f · %.2f na fees</td></tr><tr><td>Fees</td><td>%.2fR</td></tr>
<tr><td>Flat by</td><td>%s</td></tr></table></div>""" % (
            esc(title), esc(p["setup"]), esc(p["side"]), esc(fp(p["entry"])),
            esc(" om " + lt(parse_time(p["entry_time"]))) if r["mode"] == "triggered" else "",
            esc(fp(p["stop"])), esc(p["stop_rule"]), p["risk_pct"], esc(fp(p["target"])), esc(p["target_rule"]),
            p["reward_risk"], p["net_reward_risk"], p["fee_r"], esc(lt(parse_time(p["flat_by"]))))
    tm_html = ""
    if tm:
        h = tm["history"]
        days = [d for d in h["days"] if d["outcome"] != "no trigger"][-12:]
        dl = "".join("<tr><td>%s</td><td>%s</td><td>%s</td><td class='%s'>%s</td><td>%+.2fR</td></tr>" % (
            esc(local(parse_time(d["entry_at"])).strftime("%d-%m")), esc(lt(parse_time(d["entry_at"]))),
            esc(fp(d.get("entry"))),
            "up" if d["outcome"] == "target" else "down" if d["outcome"] == "stop" else "",
            esc({"target": "target", "stop": "stop", "neither": "open tot flat-by"}[d["outcome"]]), d["R"])
            for d in reversed(days))
        tm_html = """<div class="card"><h3>Time Machine</h3>
<div class="verdict">%s</div>%s
<table><tr><td>Target eerst</td><td class="up">%.1f %%</td></tr><tr><td>Stop eerst</td><td class="down">%.1f %%</td></tr>
<tr><td>Geen van beide</td><td>%.1f %%</td></tr><tr><td>Nodig voor break-even</td><td>%.1f %% van de beslisten</td></tr>
<tr><td>Gemiddeld</td><td>%+.2fR · %+.2fR na fees</td></tr>
<tr><td>Prijs op flat-by (5 / 50 / 95 %%)</td><td>%s / %s / %s</td></tr></table>
<p class="small mute">%d replays (seed %d) uit %d volledige sessies (%s t/m %s).</p></div>
<div class="card"><h3>Dezelfde regel op echte dagen</h3>
<p>%d sessies, %d keer afgegaan: <span class="up">%d target</span>, <span class="down">%d stop</span>, %d open%s.</p>
<div class="scroll"><table><tr><th>Dag</th><th>Entry</th><th>Prijs</th><th>Uitkomst</th><th>R</th></tr>%s</table></div></div>""" % (
            verdict_nl(tm), tm_bar(tm), tm["target_pct"], tm["stop_pct"], tm["neither_pct"], tm["breakeven_share"],
            tm["avg_r"], tm["avg_r_after_fees"], esc(fp(tm["price_at_flat"]["p5"])), esc(fp(tm["price_at_flat"]["p50"])),
            esc(fp(tm["price_at_flat"]["p95"])), tm["replays"], tm["seed"], tm["pool_sessions"],
            esc(tm["pool_from"]), esc(tm["pool_to"]),
            h["sessions"], h["fired"], h["target"], h["stop"], h["neither"],
            "" if h["avg_r"] is None else ", gemiddeld %+.2fR" % h["avg_r"], dl)
    elif r.get("tm_error"):
        tm_html = '<div class="card"><h3>Time Machine</h3><p class="mute">%s</p></div>' % esc(r["tm_error"])
    else:
        tm_html = '<div class="card"><h3>Time Machine</h3><p class="mute">Geen setup om na te spelen in deze sessie.</p></div>'
    return head + chart + '<div class="grid section">%s%s</div>' % (plan_html, tm_html) + news_block(
        doc["news"], r["coin"], doc["news_errors"])


def write(doc, outdir, refresh=60):
    os.makedirs(outdir, exist_ok=True)
    cfg, now = doc["cfg"], doc["now"]
    coins = [r["coin"] for r in doc["coins"]]
    stxt = cfg["session_open"]
    pages = {"index.html": page("Crypto Day Trader", "index", coins, overview(doc, stxt), now, refresh, stxt)}
    for r in doc["coins"]:
        pages["%s.html" % r["coin"]] = page("%s · Crypto Day Trader" % r["coin"], r["coin"], coins,
                                            coin_page(r, doc), now, refresh, stxt)
    summary = {"updated": iso(now), "session_open": cfg["session_open"], "coins": []}
    for r in doc["coins"]:
        if r.get("error"):
            summary["coins"].append({"coin": r["coin"], "error": r["error"]})
            continue
        tm = r["tm"] or {}
        summary["coins"].append({
            "coin": r["coin"], "price": r["price"], "setups": r["row"]["setups"], "mode": r["mode"],
            "plan": {k: r["plan"][k] for k in ("setup", "side", "entry", "stop", "target", "flat_by")} if r["plan"] else None,
            "timemachine": {k: tm.get(k) for k in ("verdict", "target_pct", "stop_pct", "neither_pct", "avg_r_after_fees")} if tm else None,
            "trade": {"state": r["trade"]["state"], "note": r["trade"].get("note")} if r.get("trade") else None})
    pages["data.json"] = json.dumps(summary, indent=2)
    for name, text in pages.items():
        path = os.path.join(outdir, name)
        with open(path + ".tmp", "w", encoding="utf-8") as fh:
            fh.write(text)
        os.replace(path + ".tmp", path)
    return sorted(pages)
