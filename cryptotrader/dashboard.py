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
import shutil

from . import data, exitplan, news, scanner, setups, timemachine
from .ladder import Walk, plan_levels
from .core import (DAY, TraderError, from_ts, iso, parse_time, session_of, ts)

STEP = 300
ENTRY_C, STOP_C, TP_C = "#ffa000", "#ff1744", "#00e676"     # chart: entry, stop-loss, take-profits
STATIC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")


# ------------------------------------------------------------------ data

def follow(bars, trigger_t, plan, flat_t, fill_bar=None):
    """What happened after the trigger bar, walked with the plan's stop and take-profits:
    state stop / trail (stopped after a take-profit) / target (every take-profit) / flat / open,
    with every fill and its time."""
    w = Walk(plan["side"], plan["entry"], plan["stop"], plan_levels(plan), bool(plan.get("trail_stop")))
    fills = []
    if fill_bar:                       # filled by a limit on the retest: the stop counts in that bar
        for kind, px, _ in w.fill_bar(fill_bar["h"], fill_bar["l"]):
            fills.append({"kind": kind, "price": px, "at": from_ts(trigger_t + STEP)})
        if w.done:
            return {"state": "stop", "at": fills[-1]["at"], "fills": fills, "hit": 0, "stop": w.stop}
    for b in bars:
        if b["t"] <= trigger_t:
            continue
        if b["t"] + STEP > flat_t:
            return {"state": "flat", "at": from_ts(flat_t), "fills": fills, "hit": w.hit, "stop": w.stop}
        for kind, px, _ in w.bar(b["h"], b["l"]):
            fills.append({"kind": kind, "price": px, "at": from_ts(b["t"] + STEP)})
        if w.done:
            state = "target" if w.how == "target" else "trail" if w.hit else "stop"
            return {"state": state, "at": fills[-1]["at"], "fills": fills, "hit": w.hit, "stop": w.stop}
    return {"state": "open", "at": None, "fills": fills, "hit": w.hit, "stop": w.stop}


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
        if pick.get("entry_mode") == "retest":
            entry_doc.update(entry_mode="retest", breakout_time=iso(pick["breakout_time"]),
                             breakout_close=pick["breakout_close"], valid_until=iso(pick["retest_until"]))
        rep["mode"] = "triggered"
    elif orb["status"] == "retest":
        entry_doc = {"coin": coin, "setup": "orb", "side": orb["side"], "entry": orb["entry"], "entry_time": None,
                     "or_high": orb["or_high"], "or_low": orb["or_low"], "level": orb["level"],
                     "session_open": iso(open_), "session_end": iso(end), "status": "retest",
                     "interval": "5m", "entry_mode": "retest", "breakout_time": iso(orb["breakout_time"]),
                     "breakout_close": orb["breakout_close"], "valid_until": iso(orb["retest_until"])}
        rep["mode"] = "retest"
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
            fb = pick["trigger_bar"] if pick.get("entry_mode") == "retest" else None
            f = follow(closed, trig_t, p, ts(parse_time(p["flat_by"])), fb)
            sign = 1 if p["side"] == "long" else -1
            run = sign * (price - p["entry"]) / p["entry"] * 100
            if f["state"] == "open" and f["hit"]:
                f["note"] = "TP%d geraakt, stop nu %s" % (f["hit"], fp(f["stop"]))
            elif f["state"] == "open":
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
:root{--bg:#0d0b09;--bg2:#14110d;--card:#1a1612;--card2:#211b15;--line:#2f2720;--ink:#f3ede6;--mute:#a1937f;
--accent:#ff8a1f;--accent2:#ffb347;--up:#26c281;--down:#f0524f;--grey:#6b6155}
*{box-sizing:border-box}body{margin:0;background:radial-gradient(1200px 500px at 10% -10%,#2a1a0a 0,transparent 60%),var(--bg);
color:var(--ink);font:14px/1.45 Inter,system-ui,-apple-system,Segoe UI,Roboto,sans-serif;min-height:100vh}
a{color:var(--accent2);text-decoration:none}a:hover{color:var(--accent)}
header{display:flex;flex-wrap:wrap;gap:12px;align-items:center;padding:12px 20px;border-bottom:1px solid var(--line);
position:sticky;top:0;background:rgba(13,11,9,.92);backdrop-filter:blur(8px);z-index:5}
header .brand{font-weight:800;margin-right:8px;letter-spacing:.2px;display:flex;align-items:center;gap:8px}
header .brand i{width:12px;height:12px;border-radius:3px;background:linear-gradient(135deg,var(--accent2),var(--accent));
box-shadow:0 0 12px rgba(255,138,31,.6)}
header nav{display:flex;gap:4px;flex-wrap:wrap}header nav a{padding:6px 12px;border-radius:8px;color:var(--ink);font-weight:500}
header nav a:hover{background:var(--card)}header nav a.on{background:var(--accent);color:#1a0f02}
header .meta{margin-left:auto;color:var(--mute);font-size:12px}
main{max-width:1240px;margin:0 auto;padding:18px 20px 40px}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(260px,1fr));gap:14px}
.card{background:linear-gradient(180deg,var(--card2),var(--card));border:1px solid var(--line);border-radius:12px;padding:14px 16px}
.card h2,.card h3{margin:0 0 8px;font-size:13px;text-transform:uppercase;letter-spacing:.8px;color:var(--accent2)}
.card h2 a{color:var(--accent2)}.big{font-size:26px;font-weight:800;font-variant-numeric:tabular-nums}
.mute{color:var(--mute)}.up{color:var(--up)}.down{color:var(--down)}.small{font-size:12px}
.pill{display:inline-block;padding:3px 9px;border-radius:999px;font-size:12px;border:1px solid var(--line);margin:4px 4px 2px 0}
.pill.ok{border-color:#1d5c41;background:#0c2a1e;color:#7ee2b3}.pill.bad{border-color:#6e2422;background:#2c0f0e;color:#ffa29f}
.pill.wait{border-color:#7a4410;background:#2e1a07;color:var(--accent2)}
table{width:100%;border-collapse:collapse;font-variant-numeric:tabular-nums}
th,td{padding:7px 8px;border-bottom:1px solid var(--line);text-align:right}
.scroll td,.scroll th{white-space:nowrap}td:first-child{color:var(--mute)}.scroll td:first-child{color:var(--ink)}
th:first-child,td:first-child{text-align:left}th{color:var(--mute);font-weight:500;font-size:12px}
tr:hover td{background:rgba(255,138,31,.04)}
.scroll{overflow-x:auto}.bar{display:flex;height:22px;border-radius:6px;overflow:hidden;margin:8px 0;background:var(--grey)}
.bar div{display:flex;align-items:center;justify-content:center;font-size:11px;color:#06140d;font-weight:700}
svg{width:100%;height:auto;display:block}.section{margin-top:16px}
ul.news{list-style:none;padding:0;margin:0}ul.news li{padding:8px 0;border-bottom:1px solid var(--line)}
.verdict{font-size:17px;font-weight:800;margin:6px 0}
.chartbar{display:flex;flex-wrap:wrap;gap:6px;align-items:center;margin-bottom:8px}
.chartbar h3{margin:0 auto 0 0}.chartbar button{background:var(--bg2);color:var(--ink);border:1px solid var(--line);
border-radius:7px;padding:4px 10px;font:inherit;font-size:12px;cursor:pointer}
.chartbar button:hover{border-color:var(--accent);color:var(--accent2)}.chartbar button.on{background:var(--accent);color:#1a0f02;border-color:var(--accent)}
.tvwrap{position:relative;background:#000;border-radius:8px;overflow:hidden}.tvchart{height:460px;width:100%}
#chart{background:#000;border-color:#262626}
.legend{position:absolute;left:8px;top:6px;z-index:3;font-size:12px;color:var(--mute);pointer-events:none;font-variant-numeric:tabular-nums}
.legend b{color:var(--ink);font-weight:600}.keys{display:flex;flex-wrap:wrap;gap:12px;margin-top:8px;font-size:12px;color:var(--mute)}
.keys span:before{content:"";display:inline-block;width:14px;height:0;border-top:2px dashed var(--c);margin-right:6px;vertical-align:middle}
@media (max-width:600px){.tvchart{height:340px}header .meta{margin-left:0;width:100%}}
footer{color:var(--mute);font-size:12px;max-width:1240px;margin:0 auto;padding:0 20px 30px}
"""


# Reload when a newer build is out (data.json changes), at most every `refresh` ms.
# Works over http(s) only (the local server, GitHub Pages), not on a file:// page.
POLL = """<script>(function(){var built=%s,every=%d;
if(!/^https?:$/.test(location.protocol))return;
setInterval(function(){fetch("data.json?_="+Date.now(),{cache:"no-store"}).then(function(r){return r.json()})
.then(function(d){if(d.updated&&d.updated!==built){if(window.saveChartView)window.saveChartView();location.reload()}})
.catch(function(){})},every)})();</script>"""


def page(title, nav_on, coins, body, now, refresh, session_txt):
    links = ['<a href="index.html" class="%s">Overzicht</a>' % ("on" if nav_on == "index" else "")]
    links += ['<a href="%s.html" class="%s">%s</a>' % (c, "on" if nav_on == c else "", c) for c in coins]
    poll = POLL % (json.dumps(iso(now)), int(refresh) * 1000) if refresh else ""
    lib = '<script src="lightweight-charts.js"></script>' if nav_on != "index" else ""
    return """<!DOCTYPE html><html lang="nl"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><meta name="theme-color" content="#0d0b09">
<title>%s</title><style>%s</style>%s</head><body>
<header><span class="brand"><i></i>Crypto Day Trader</span><nav>%s</nav>
<span class="meta">Bijgewerkt %s · sessie vanaf %s · tijden in NL-tijd (%s)</span></header>
<main>%s</main>
<footer>Data: Hyperliquid (gratis publieke API), nieuws: RSS. Alleen gesloten 5-minuten-candles tellen.
De Time Machine is een simulatie op basis van de eigen recente candles van de coin, geen voorspelling.
Geen financieel advies: de meeste daytraders verliezen geld. Grafieken:
<a href="https://www.tradingview.com/" target="_blank" rel="noopener">TradingView Lightweight Charts</a>.</footer>%s</body></html>""" % (
        esc(title), CSS, lib, "".join(links), esc(lt_day(now)), esc(lt(session_of(now, session_txt)[0])), esc(tz_label(now)), body, poll)


def status_pill(rep):
    if rep.get("error"):
        return '<span class="pill bad">%s</span>' % esc(rep["error"])
    tr = rep.get("trade")
    if rep["mode"] == "triggered" and tr:
        p = rep["plan"]
        what = "%s %s" % (p["setup"].upper(), "long" if p["side"] == "long" else "short")
        if tr["state"] == "target":
            return '<span class="pill ok">%s: %s geraakt %s</span>' % (
                what, "alle TP's" if p.get("take_profits") else "target", esc(lt(tr["at"])))
        if tr["state"] == "trail":
            return '<span class="pill ok">%s: TP%d, daarna trailing stop %s</span>' % (what, tr["hit"], esc(lt(tr["at"])))
        if tr["state"] == "stop":
            return '<span class="pill bad">%s: stop geraakt %s</span>' % (what, esc(lt(tr["at"])))
        if tr["state"] == "flat":
            return '<span class="pill">%s: gesloten op flat-by</span>' % what
        cls = "ok" if tr.get("note") == "nog in te stappen" or tr.get("hit") else "wait"
        return '<span class="pill %s">%s: open, %s</span>' % (cls, what, esc(tr.get("note", "")))
    if rep["mode"] == "triggered":
        return '<span class="pill">%s getriggerd</span>' % esc(rep["orb"]["setup"])
    if rep["mode"] == "pending":
        return '<span class="pill wait">ORB wacht: close boven %s nodig</span>' % esc(fp(rep["orb"]["or_high"]))
    o = rep["orb"]
    if rep["mode"] == "retest":
        return '<span class="pill wait">ORB uitgebroken %s: limit op %s wacht op de retest tot %s</span>' % (
            esc(lt(o["breakout_time"])), esc(fp(o["entry"])), esc(lt(o["retest_until"])))
    if o["status"] == "expired" and o.get("breakout_bar"):
        return '<span class="pill">ORB uitgebroken %s, maar geen retest van %s: geen trade</span>' % (
            esc(lt(o["breakout_time"])), esc(fp(o["entry"])))
    st = rep["orb"]["status"]
    label = {"forming": "opening range vormt zich", "expired": "geen setup, venster dicht",
             "no-data": "geen data"}.get(st, st)
    return '<span class="pill">%s</span>' % esc(label)


def tm_bar(tm):
    if not tm:
        return ""
    segs = [(tm["target_pct"], "var(--up)"), (tm.get("partial_pct") or 0, "var(--accent)"),
            (tm["stop_pct"], "var(--down)"), (tm["neither_pct"], "var(--grey)")]
    return '<div class="bar">%s</div>' % "".join(
        '<div style="width:%.1f%%;background:%s">%s</div>' % (w, c, "%.0f%%" % w if w >= 8 else "")
        for w, c in segs if w > 0)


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


def chart_data(r, days=4):
    """Bars, levels and markers for the interactive chart. Times are shifted to Dutch
    local time, because the chart library shows the time it is given."""
    def lt_ts(t):
        return t + nl_offset(from_ts(t)) * 3600
    bars = [b for b in r["_bars"] if b["t"] >= ts(r["now"]) - days * 86400]
    orb, p = r["orb"], r["plan"]
    lines = []
    if orb.get("or_high") is not None:
        lines += [{"title": "OR hoog", "price": orb["or_high"], "color": "#8a8a8a", "style": 2, "text": "#ffffff"},
                  {"title": "OR laag", "price": orb["or_low"], "color": "#8a8a8a", "style": 2, "text": "#ffffff"}]
    if p:
        lines += [{"title": "entry", "price": p["entry"], "color": ENTRY_C, "style": 0, "width": 2},
                  {"title": "SL", "price": p["stop"], "color": STOP_C, "style": 0, "width": 2, "text": "#ffffff"}]
        if p.get("take_profits"):
            lines += [{"title": "TP%d" % k, "price": tp["price"], "color": TP_C, "style": 0, "width": 2}
                      for k, tp in enumerate(p["take_profits"], 1)]
            tr = r.get("trade") or {}
            if tr.get("hit") and tr.get("state") == "open" and tr.get("stop") != p["stop"]:
                lines.append({"title": "SL nu", "price": tr["stop"], "color": STOP_C, "style": 2, "width": 2,
                              "text": "#ffffff"})
        else:
            lines.append({"title": "TP", "price": p["target"], "color": TP_C, "style": 0, "width": 2})
    marks = []
    if bars and ts(r["session_open"]) >= bars[0]["t"]:
        marks.append({"time": lt_ts(ts(r["session_open"])), "position": "aboveBar", "color": "#a1937f",
                      "shape": "square", "text": "sessie"})
    if orb.get("breakout_bar") and orb["breakout_bar"]["t"] >= (bars[0]["t"] if bars else 0):
        marks.append({"time": lt_ts(orb["breakout_bar"]["t"]), "position": "aboveBar" if orb["side"] == "long"
                      else "belowBar", "color": "#bdbdbd", "shape": "arrowDown" if orb["side"] == "long" else "arrowUp",
                      "text": "uitbraak"})
    if p and r["mode"] == "triggered":
        pick = orb if orb["status"] == "triggered" else r["bounce"]
        long_ = p["side"] == "long"
        marks.append({"time": lt_ts(pick["trigger_bar"]["t"]), "position": "belowBar" if long_ else "aboveBar",
                      "color": ENTRY_C, "shape": "arrowUp" if long_ else "arrowDown",
                      "text": "retest %s" % p["side"] if pick.get("entry_mode") == "retest"
                      else "%s %s" % (p["setup"], p["side"])})
        tr = r.get("trade") or {}
        for f in tr.get("fills", []):
            if f["kind"] == "flat-by":
                continue
            good = f["kind"] != "stop" or tr.get("hit")
            text = f["kind"] if f["kind"] == "stop" else f["kind"].upper() if p.get("take_profits") else "target"
            marks.append({"time": lt_ts(ts(f["at"]) - STEP), "position": "aboveBar" if long_ == bool(good) else "belowBar",
                          "color": TP_C if good else STOP_C, "shape": "circle", "text": text})
    marks.sort(key=lambda m: m["time"])
    return {
        "coin": r["coin"],
        "bars": [[lt_ts(b["t"]), b["o"], b["h"], b["l"], b["c"], round(b["v"], 4)] for b in bars],
        "lines": lines, "markers": marks,
        "session": [lt_ts(ts(r["session_open"])), lt_ts(ts(r["session_end"]))],
    }


CHART_JS = r"""<script>(function(){
var D=%s, LC=window.LightweightCharts, el=document.getElementById("tvchart");
if(!LC||!el||!D.bars.length){if(el)el.innerHTML='<p class="mute">Grafiek niet beschikbaar.</p>';return}
var chart=LC.createChart(el,{autoSize:true,
 layout:{background:{type:"solid",color:"#000000"},textColor:"#b3b3b3",fontSize:12},
 grid:{vertLines:{color:"rgba(255,255,255,0.05)"},horzLines:{color:"rgba(255,255,255,0.05)"}},
 rightPriceScale:{borderColor:"#262626"},timeScale:{borderColor:"#262626",timeVisible:true,secondsVisible:false,rightOffset:6},
 crosshair:{mode:0,vertLine:{color:"#6e6e6e",labelBackgroundColor:"#333333"},horzLine:{color:"#6e6e6e",labelBackgroundColor:"#333333"}},
 localization:{locale:"nl-NL"}});
var candles=chart.addSeries(LC.CandlestickSeries,{upColor:"#26c281",downColor:"#f0524f",borderVisible:false,
 wickUpColor:"#26c281",wickDownColor:"#f0524f"});
var vol=chart.addSeries(LC.HistogramSeries,{priceFormat:{type:"volume"},priceScaleId:"vol",lastValueVisible:false,priceLineVisible:false});
chart.priceScale("vol").applyOptions({scaleMargins:{top:0.82,bottom:0}});
candles.setData(D.bars.map(function(b){return{time:b[0],open:b[1],high:b[2],low:b[3],close:b[4]}}));
vol.setData(D.bars.map(function(b){return{time:b[0],value:b[5],color:b[4]>=b[1]?"rgba(38,194,129,0.35)":"rgba(240,82,79,0.35)"}}));
D.lines.forEach(function(l){candles.createPriceLine({price:l.price,color:l.color,lineWidth:l.width||1,
 lineStyle:l.style,axisLabelVisible:true,axisLabelColor:l.color,axisLabelTextColor:l.text||"#000000",title:l.title})});
if(LC.createSeriesMarkers)LC.createSeriesMarkers(candles,D.markers);
var last=D.bars[D.bars.length-1], first=D.bars[0][0], lg=document.getElementById("tvlegend");
function f(x){return x>=1000?x.toLocaleString("en-US",{minimumFractionDigits:1,maximumFractionDigits:1}):
 x.toLocaleString("en-US",{minimumFractionDigits:3,maximumFractionDigits:4})}
function t2s(t){var d=new Date(t*1000);return ("0"+d.getUTCDate()).slice(-2)+"-"+("0"+(d.getUTCMonth()+1)).slice(-2)+" "+
 ("0"+d.getUTCHours()).slice(-2)+":"+("0"+d.getUTCMinutes()).slice(-2)}
function legend(b){if(!b){lg.innerHTML="";return}var ch=(b[4]/b[1]-1)*100;
 lg.innerHTML="<b>"+D.coin+"</b> · 5m · "+t2s(b[0])+" &nbsp;O <b>"+f(b[1])+"</b> H <b>"+f(b[2])+"</b> L <b>"+f(b[3])+
 "</b> C <b>"+f(b[4])+"</b> <span class='"+(ch>=0?"up":"down")+"'>"+(ch>=0?"+":"")+ch.toFixed(2)+"%%</span>"}
var byT={};D.bars.forEach(function(b){byT[b[0]]=b});legend(last);
chart.subscribeCrosshairMove(function(p){legend(p&&p.time&&byT[p.time]?byT[p.time]:last)});
var ts=chart.timeScale(), H=3600;
function show(from,to){ts.setVisibleRange({from:Math.max(first,from),to:Math.min(last[0],to)})}
var views={sessie:function(){show(D.session[0]-2*H,last[0])},"6u":function(){show(last[0]-6*H,last[0])},
 "24u":function(){show(last[0]-24*H,last[0])},"3d":function(){show(last[0]-72*H,last[0])},alles:function(){ts.fitContent()}};
var btns=document.querySelectorAll("[data-view]");
function pick(name){btns.forEach(function(b){b.classList.toggle("on",b.getAttribute("data-view")===name)});views[name]()}
btns.forEach(function(b){b.addEventListener("click",function(){pick(b.getAttribute("data-view"))})});
var key="chartview-"+D.coin, saved=null;
try{saved=JSON.parse(sessionStorage.getItem(key)||"null");sessionStorage.removeItem(key)}catch(e){}
if(saved&&saved.from){var w=saved.to-saved.from;if(saved.live)show(last[0]-w,last[0]);else show(saved.from,saved.to)}else pick("sessie");
window.saveChartView=function(){var r=ts.getVisibleRange();if(!r)return;
 try{sessionStorage.setItem(key,JSON.stringify({from:r.from,to:r.to,live:r.to>=last[0]-300}))}catch(e){}};
})();</script>"""


def chart_card(r):
    data_json = json.dumps(chart_data(r), separators=(",", ":")).replace("</", "<\\/")
    keys = []
    if r["orb"].get("or_high") is not None:
        keys.append('<span style="--c:#8f8373">opening range</span>')
    if r["plan"]:
        keys += ['<span style="--c:%s">entry</span>' % ENTRY_C, '<span style="--c:%s">SL</span>' % STOP_C,
                 ('<span style="--c:' + TP_C + '">%s</span>') % ("TP1 / TP2 / TP3" if len(r["plan"].get("take_profits") or []) == 3
                                                          else "take-profits" if r["plan"].get("take_profits") else "target")]
    buttons = "".join('<button type="button" data-view="%s">%s</button>' % (v, l) for v, l in (
        ("sessie", "Sessie"), ("6u", "6u"), ("24u", "24u"), ("3d", "3d"), ("alles", "Alles")))
    return """<div class="card section" id="chart"><div class="chartbar"><h3>%s · 5 minuten</h3>%s</div>
<div class="tvwrap"><div class="legend" id="tvlegend"></div><div class="tvchart" id="tvchart"></div></div>
<div class="keys">%s<span class="mute" style="--c:transparent">scroll = zoomen · slepen = schuiven · dubbelklik op de as = reset</span></div></div>
%s""" % (esc(r["coin"]), buttons, "".join(keys), CHART_JS % data_json)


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
            if tm.get("ladder"):
                rp = tm["ladder"]["reached_pct"]
                tm_txt = '%s<div class="small">Time Machine: %s · %s · stop eerst %.0f %% · %+.2fR na fees</div>' % (
                    tm_bar(tm), verdict_nl(tm), " ".join("TP%d %.0f %%" % (k, x) for k, x in enumerate(rp, 1)),
                    tm["stop_pct"], tm["avg_r_after_fees"])
            else:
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
    return '<div class="grid">%s</div>%s%s%s' % ("".join(cards), paper_block(doc), table,
                                                 news_block(doc["news"], None, doc["news_errors"]))


PAPER_WHY = {"stop": "SL", "trailing stop": "trailing SL", "target": "TP", "flat-by": "flat-by", "tp3": "alle TP's",
             "manual": "handmatig"}


def paper_block(doc, coin=None, limit=12):
    """Your automatic paper trades (fake money). Only on local pages: a --public build has no doc["paper"]."""
    pdoc = doc.get("paper")
    if not pdoc:
        return ""
    from .autopaper import summary
    rows = []
    for s in summary(pdoc, doc["cfg"]):
        if coin and s["coin"] != coin:
            continue
        rows.append("<tr><td>%s</td><td>%s</td><td class='%s'>%s</td><td>%d</td><td>%d / %d</td><td>%d</td><td>%s</td></tr>" % (
            esc(s["coin"]), esc("{:,.2f}".format(s["balance"])), "up" if s["pnl"] >= 0 else "down",
            esc("{:+,.2f}".format(s["pnl"])), s["trades"], s["wins"], s["losses"], s["open"],
            "–" if s["avg_r"] is None else "%+.2fR" % s["avg_r"]))
    trades = [t for t in pdoc["trades"] if not coin or t["coin"] == coin][-limit:]
    tl = []
    for t in reversed(trades):
        hits = [f["kind"].upper() for f in t.get("fills", []) if f["kind"].startswith("tp")]
        if t["status"] == "open":
            res, cls = "open%s, SL %s" % (" na " + "+".join(hits) if hits else "", fp(t["stop"])), ""
        else:
            res = PAPER_WHY.get(t.get("exit_reason"), t.get("exit_reason") or "")
            if hits and t.get("exit_reason") != "tp3":
                res = "+".join(hits) + ", dan " + res
            cls = "up" if t.get("pnl", 0) > 0 else "down"
        tl.append("<tr><td>%s</td><td>%s</td><td>%s %s</td><td>%s</td><td>%s</td><td class='%s'>%s</td></tr>" % (
            esc(local(parse_time(t["opened_at"])).strftime("%d-%m %H:%M")), esc(t["coin"]), esc(t["setup"]),
            esc("long" if t["side"] == "buy" else "short"), esc(fp(t["fill"])), esc(res), cls,
            esc("{:+,.2f}".format(t.get("pnl", 0.0)))))
    skipped = [s for s in pdoc["skipped"] if not coin or s["coin"] == coin][-3:]
    sk = "".join('<div class="small mute">overgeslagen %s %s %s: %s</div>' % (
        esc(local(parse_time(s["at"])).strftime("%d-%m %H:%M")), esc(s["coin"]), esc(s["setup"]),
        esc("; ".join(s["reasons"]))) for s in skipped)
    return """<div class="card section"><h3>Paper trading%s · automatisch, nep-geld</h3>
<p class="small mute">Sinds %s. Elke uitbraak wordt zelf genomen met je instellingen (risico, leverage, TP-ladder, trailing SL).
Alleen op je eigen computer te zien.</p>
<div class="scroll"><table><tr><th>Coin</th><th>Saldo</th><th>P&amp;L</th><th>Trades</th><th>Win / verlies</th><th>Open</th><th>Gem. R</th></tr>%s</table></div>
%s%s</div>""" % (
        "" if not coin else " " + esc(coin), esc(lt_day(parse_time(pdoc["started_at"]))),
        "".join(rows),
        ('<div class="scroll section"><table><tr><th>Datum</th><th>Coin</th><th>Setup</th><th>Entry</th>'
         '<th>Afloop</th><th>P&amp;L</th></tr>%s</table></div>' % "".join(tl)) if tl else
        '<p class="mute">Nog geen trades: de eerste komt bij de volgende uitbraak.</p>', sk)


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


def target_rows(p):
    tps = p.get("take_profits")
    if not tps:
        return "<tr><td>Target</td><td>%s (%s)</td></tr>" % (esc(fp(p["target"])), esc(p["target_rule"]))
    rows = "".join("<tr><td>TP%d</td><td class='up'>%s (%gR, %g %% dicht)</td></tr>" % (
        k, esc(fp(tp["price"])), tp["r"], tp["pct"]) for k, tp in enumerate(tps, 1))
    if p.get("trail_stop") and len(tps) > 1:
        steps = ["na TP1 naar %s (entry)" % fp(p["entry"])] + [
            "na TP%d naar %s (TP%d)" % (k + 1, fp(tps[k - 1]["price"]), k) for k in range(1, len(tps) - 1)]
        rows += "<tr><td>Trailing stop</td><td>%s</td></tr>" % esc(", ".join(steps))
    return rows


OUTCOME_NL = {"target": "target", "stop": "stop", "neither": "open tot flat-by"}


def outcome_nl(d, ladder):
    o = d["outcome"]
    if ladder and o == "target":
        return "alle TP's"
    if o.startswith("tp"):
        return "%s + trail" % o.upper()
    return OUTCOME_NL.get(o, o)


def coin_page(r, doc):
    if r.get("error"):
        return '<div class="card"><h2>%s</h2>%s</div>' % (esc(r["coin"]), status_pill(r))
    row, p, tm, orb = r["row"], r["plan"], r["tm"], r["orb"]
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
    chart = chart_card(r)
    plan_html = ""
    if p:
        title = ("Plan" if r["mode"] == "triggered" else
                 "Limit-order op de retest (nog niet gevuld, geldig tot %s)" % lt(parse_time(p["valid_until"]))
                 if r["mode"] == "retest" else "Als het nu uitbreekt (nog niet getriggerd)")
        plan_html = """<div class="card"><h3>%s</h3><table>
<tr><td>Setup</td><td>%s %s</td></tr><tr><td>Entry</td><td>%s%s</td></tr>
<tr><td>Stop</td><td>%s (%s, %.2f %%)</td></tr>%s
<tr><td>Reward:risk</td><td>%.2f · %.2f na fees%s</td></tr><tr><td>Fees</td><td>%.2fR</td></tr>
<tr><td>Flat by</td><td>%s</td></tr></table></div>""" % (
            esc(title), esc(p["setup"]), esc(p["side"]), esc(fp(p["entry"])),
            esc(" om " + lt(parse_time(p["entry_time"]))) if r["mode"] == "triggered" else "",
            esc(fp(p["stop"])), esc(p["stop_rule"]), p["risk_pct"], target_rows(p),
            p["reward_risk"], p["net_reward_risk"], " (alle TP's)" if p.get("take_profits") else "",
            p["fee_r"], esc(lt(parse_time(p["flat_by"]))))
    tm_html = ""
    if tm:
        h = tm["history"]
        days = [d for d in h["days"] if d.get("entry_at")][-12:]
        dl = "".join("<tr><td>%s</td><td>%s</td><td>%s</td><td class='%s'>%s</td><td>%+.2fR</td></tr>" % (
            esc(local(parse_time(d["entry_at"])).strftime("%d-%m")), esc(lt(parse_time(d["entry_at"]))),
            esc(fp(d.get("entry"))),
            "up" if d["outcome"] == "target" or d["outcome"].startswith("tp") else "down" if d["outcome"] == "stop" else "",
            esc(outcome_nl(d, tm.get("ladder"))), d["R"])
            for d in reversed(days))
        lad = tm.get("ladder")
        if lad:
            odds = "<tr><td>Stop vóór TP1</td><td class=\"down\">%.1f %%</td></tr>%s<tr><td>Niets geraakt</td><td>%.1f %%</td></tr>" % (
                tm["stop_pct"], "".join("<tr><td>TP%d gehaald (%gR)</td><td class=\"up\">%.1f %%</td></tr>" % (
                    k, tp["r"], x) for k, (tp, x) in enumerate(zip(lad["take_profits"], lad["reached_pct"]), 1)),
                tm["neither_pct"])
            hist_txt = '<span class="up">%d alle TP\'s</span>, %d deels, <span class="down">%d stop</span>, %d open' % (
                h["target"], h["partial"], h["stop"], h["neither"])
        else:
            odds = ("<tr><td>Target eerst</td><td class=\"up\">%.1f %%</td></tr><tr><td>Stop eerst</td><td class=\"down\">%.1f %%</td></tr>"
                    "<tr><td>Geen van beide</td><td>%.1f %%</td></tr><tr><td>Nodig voor break-even</td><td>%.1f %% van de beslisten</td></tr>") % (
                tm["target_pct"], tm["stop_pct"], tm["neither_pct"], tm["breakeven_share"])
            hist_txt = '<span class="up">%d target</span>, <span class="down">%d stop</span>, %d open' % (
                h["target"], h["stop"], h["neither"])
        tm_html = """<div class="card"><h3>Time Machine</h3>
<div class="verdict">%s</div>%s
<table>%s
<tr><td>Gemiddeld</td><td>%+.2fR · %+.2fR na fees</td></tr>
<tr><td>Prijs op flat-by (5 / 50 / 95 %%)</td><td>%s / %s / %s</td></tr></table>
<p class="small mute">%d replays (seed %d) uit %d volledige sessies (%s t/m %s).</p></div>
<div class="card"><h3>Dezelfde regel op echte dagen</h3>
<p>%d sessies, %d keer afgegaan: %s%s.</p>
<div class="scroll"><table><tr><th>Dag</th><th>Entry</th><th>Prijs</th><th>Uitkomst</th><th>R</th></tr>%s</table></div></div>""" % (
            verdict_nl(tm), tm_bar(tm), odds,
            tm["avg_r"], tm["avg_r_after_fees"], esc(fp(tm["price_at_flat"]["p5"])), esc(fp(tm["price_at_flat"]["p50"])),
            esc(fp(tm["price_at_flat"]["p95"])), tm["replays"], tm["seed"], tm["pool_sessions"],
            esc(tm["pool_from"]), esc(tm["pool_to"]),
            h["sessions"], h["fired"], hist_txt + (
                ", %d keer uitgebroken zonder retest (geen trade)" % h["no_retest"] if h.get("no_retest") else ""),
            "" if h["avg_r"] is None else ", gemiddeld %+.2fR" % h["avg_r"], dl)
    elif r.get("tm_error"):
        tm_html = '<div class="card"><h3>Time Machine</h3><p class="mute">%s</p></div>' % esc(r["tm_error"])
    else:
        tm_html = '<div class="card"><h3>Time Machine</h3><p class="mute">Geen setup om na te spelen in deze sessie.</p></div>'
    return head + chart + '<div class="grid section">%s%s</div>' % (plan_html, tm_html) + paper_block(doc, r["coin"]) + news_block(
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
            "plan": {k: r["plan"].get(k) for k in ("setup", "side", "entry", "stop", "target", "take_profits", "flat_by")} if r["plan"] else None,
            "timemachine": {k: tm.get(k) for k in ("verdict", "target_pct", "stop_pct", "neither_pct", "avg_r_after_fees")} if tm else None,
            "trade": {"state": r["trade"]["state"], "note": r["trade"].get("note")} if r.get("trade") else None})
    pages["data.json"] = json.dumps(summary, indent=2)
    for name in ("lightweight-charts.js", "LIGHTWEIGHT-CHARTS-LICENSE.txt"):
        shutil.copyfile(os.path.join(STATIC, name), os.path.join(outdir, name))
    for name, text in pages.items():
        path = os.path.join(outdir, name)
        with open(path + ".tmp", "w", encoding="utf-8") as fh:
            fh.write(text)
        os.replace(path + ".tmp", path)
    return sorted(pages)
