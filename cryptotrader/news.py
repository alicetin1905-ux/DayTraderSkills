"""News Monitor: the latest headlines per coin from free RSS feeds, tagged, plus
the market context that moves crypto intraday (24h change, funding, open interest).

Feeds: Cointelegraph, Decrypt and CoinDesk (all crypto news, filtered per
coin), and a Google News search per coin (Bitcoin, Ethereum, Solana,
Hyperliquid) for the last day. Headlines are shown as written, with source and
time in UTC. A tag says what kind of news it is, not whether it is good or bad.
"""
import email.utils
import os
import re
import time
import urllib.request
import xml.etree.ElementTree as ET

from .core import UTC, TraderError
from . import data

FEEDS = {
    "cointelegraph": "https://cointelegraph.com/rss",
    "decrypt": "https://decrypt.co/feed",
    "coindesk": "https://www.coindesk.com/arc/outboundfeeds/rss/",
}
SEARCH = {"BTC": "Bitcoin", "ETH": "Ethereum", "SOL": "Solana", "HYPE": "Hyperliquid"}
GNEWS = "https://news.google.com/rss/search?q=%s+crypto+when:1d&hl=en-US&gl=US&ceid=US:en"

NAMES = {   # case-insensitive names, case-sensitive tickers
    "BTC": (r"\bbitcoin\b", r"\bBTC\b"),
    "ETH": (r"\bethereum\b|\bether\b", r"\bETH\b"),
    "SOL": (r"\bsolana\b", r"\bSOL\b"),
    "HYPE": (r"\bhyperliquid\b|\bhyperevm\b", r"\bHYPE\b"),
}
TAGS = [
    ("etf", r"\betfs?\b"),
    ("hack", r"\bhack|exploit|drain|stolen|breach|attack"),
    ("regulation", r"\bsec\b|\bcftc\b|regulat|lawsuit|\bban\b|\bcourt\b|congress|senate|bill\b"),
    ("listing", r"\b(de)?list(s|ed|ing)?\b"),
    ("unlock", r"\bunlock|vesting|airdrop"),
    ("macro", r"\bfed\b|fomc|\bcpi\b|inflation|rate cut|interest rate|jobs report|tariff|powell|treasury yields"),
    ("liquidations", r"liquidat|short squeeze|long squeeze"),
    ("flows", r"\binflows?\b|\boutflows?\b|whale|treasury|reserve|buys? \$|bought"),
    ("outage", r"outage|halt|downtime|paused|congestion"),
    ("upgrade", r"upgrade|hard fork|mainnet|testnet|\beip\b|\bsimd\b"),
]

NOISE = re.compile(r"live exchange rate|exchange rate today|\bconverter\b|how to buy", re.I)
PAUSE = 0.6

_open_url = urllib.request.urlopen
_sleep = time.sleep


def fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": data.UA, "Accept": "application/rss+xml, */*"})
    with _open_url(req, timeout=20) as resp:
        return resp.read()


def parse_rss(raw, source):
    try:
        root = ET.fromstring(raw)
    except ET.ParseError as e:
        raise TraderError("%s: not an RSS feed (%s)" % (source, e))
    out = []
    for it in root.iter("item"):
        title = (it.findtext("title") or "").strip()
        link = (it.findtext("link") or "").strip()
        when = it.findtext("pubDate")
        try:
            dt = email.utils.parsedate_to_datetime(when).astimezone(UTC) if when else None
        except (TypeError, ValueError):
            dt = None
        src = source
        s_el = it.find("source")
        if s_el is not None and s_el.text:
            src = s_el.text.strip()
            suffix = " - " + src
            if title.endswith(suffix):
                title = title[: -len(suffix)]
        desc = re.sub(r"<[^>]+>", " ", it.findtext("description") or "")
        out.append({"title": title, "link": link, "time": dt, "source": src, "text": desc[:400]})
    return out


def coins_in(text, coins):
    hits = []
    for c in coins:
        names, ticker = NAMES.get(c, (r"\b%s\b" % c.lower(), r"\b%s\b" % c))
        if re.search(names, text, re.I) or re.search(ticker, text):
            hits.append(c)
    return hits


def tags_of(text):
    return [name for name, rx in TAGS if re.search(rx, text, re.I)]


def collect(coins, now, hours=12, offline=None):
    """Headlines for the coins in the last `hours`, newest first, deduplicated."""
    folder = offline or data.offline_dir()
    raws, errors = [], []
    if folder:
        nd = os.path.join(folder, "news")
        for name in sorted(os.listdir(nd)) if os.path.isdir(nd) else []:
            with open(os.path.join(nd, name), "rb") as fh:
                raws.append((name.rsplit(".", 1)[0], fh.read(), None))
    else:
        for name, url in FEEDS.items():
            try:
                raws.append((name, fetch(url), None))
            except Exception as e:
                errors.append("%s: %s" % (name, getattr(e, "reason", e)))
        for c in coins:
            if c in SEARCH:
                _sleep(PAUSE)
                try:
                    raws.append(("google-" + c, fetch(GNEWS % SEARCH[c]), c))
                except Exception as e:
                    errors.append("google news %s: %s" % (c, getattr(e, "reason", e)))
    items, seen = [], set()
    cutoff = now.timestamp() - hours * 3600
    for name, raw, forced in raws:
        try:
            parsed = parse_rss(raw, name)
        except TraderError as e:
            errors.append(str(e))
            continue
        for it in parsed:
            if not it["time"] or it["time"].timestamp() < cutoff or it["time"] > now:
                continue
            text = it["title"] + " " + it["text"]
            if NOISE.search(it["title"]):
                continue
            hit = coins_in(text, coins)
            if forced is None and name.startswith("google-"):
                forced = name.split("-", 1)[1]
            if forced and forced not in hit and forced in coins:
                hit = [forced] + hit
            if not hit:
                continue
            key = re.sub(r"\W+", " ", it["title"].lower()).strip()
            if key in seen:
                continue
            seen.add(key)
            it["coins"] = hit
            it["tags"] = tags_of(text)
            items.append(it)
    items.sort(key=lambda x: x["time"], reverse=True)
    return items, errors


def context(coins, meta):
    out = {}
    for c in coins:
        m = meta.get(c)
        if not m:
            continue
        px = m.get("midPx") or m.get("markPx")
        prev = m.get("prevDayPx")
        out[c] = {"price": px, "change_24h_pct": round((px / prev - 1) * 100, 2) if px and prev else None,
                  "funding_apr_pct": round(data.funding_apr(m["funding"]), 1) if m.get("funding") is not None else None,
                  "open_interest_usd": round(m["openInterest"] * px) if m.get("openInterest") and px else None,
                  "volume_24h_usd": round(m["dayNtlVlm"]) if m.get("dayNtlVlm") else None}
    return out


def describe(items, ctx, errors, limit=8):
    lines = []
    for c, x in ctx.items():
        lines.append("%-4s %s  24h %s  funding %s/yr  OI $%sM  vol $%sM" % (
            c, x["price"], "%+.2f %%" % x["change_24h_pct"] if x["change_24h_pct"] is not None else "n/a",
            "%+.1f %%" % x["funding_apr_pct"] if x["funding_apr_pct"] is not None else "n/a",
            "{:,.0f}".format(x["open_interest_usd"] / 1e6) if x["open_interest_usd"] else "n/a",
            "{:,.0f}".format(x["volume_24h_usd"] / 1e6) if x["volume_24h_usd"] else "n/a"))
    if ctx:
        lines.append("")
    by = {}
    for it in items:
        for c in it["coins"]:
            by.setdefault(c, []).append(it)
    for c in sorted(by, key=lambda k: list(SEARCH).index(k) if k in SEARCH else 99):
        lines.append("%s (%d)" % (c, len(by[c])))
        for it in by[c][:limit]:
            lines.append("  %s  %s  [%s]%s" % (it["time"].strftime("%m-%d %H:%M"), it["title"], it["source"],
                                              ("  #" + " #".join(it["tags"])) if it["tags"] else ""))
    if not items:
        lines.append("No headlines for these coins in this window.")
    for e in errors:
        lines.append("(feed skipped: %s)" % e)
    return "\n".join(lines)
