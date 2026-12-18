"""Market data from free public endpoints, no key, no signup.

hyperliquid (default)  https://api.hyperliquid.xyz/info
    Perpetuals for BTC, ETH, SOL and HYPE. Candles (only the latest 5,000
    bars per coin and interval: about 17 days of 5-minute bars), mark and mid
    prices, funding, open interest and each coin's size decimals.
coinbase               https://api.exchange.coinbase.com/products/<COIN>-USD/candles
    Spot candles, 300 per request, paged: use it for more history (60 days of
    5-minute bars for the Time Machine). Coinbase lists BTC, ETH, SOL and HYPE.

Offline: set CDT_OFFLINE (or pass --offline) to a folder that holds
<COIN>-<interval>.json[.gz] (a list of [t, o, h, l, c, v] rows, t in seconds),
meta.json and, optionally, news/*.xml. `cdt.py snapshot` writes such a folder.
"""
import gzip
import json
import os
import time
import urllib.error
import urllib.request

from .core import INTERVALS, TraderError, from_ts, iso, ts

UA = "Mozilla/5.0 (compatible; crypto-day-trader/1.0)"
HL_URL = "https://api.hyperliquid.xyz/info"
CB_URL = "https://api.exchange.coinbase.com/products/%s-USD/candles?granularity=%d&start=%s&end=%s"
HL_MAX_BARS = 5000
CB_PAGE = 300
PAUSE = 0.35
RETRIES = 3

_open_url = urllib.request.urlopen     # swapped out in tests
_sleep = time.sleep


def offline_dir():
    return os.environ.get("CDT_OFFLINE") or None


def _request(url, body=None):
    data = json.dumps(body).encode() if body is not None else None
    headers = {"User-Agent": UA, "Accept": "application/json"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    last = None
    for attempt in range(RETRIES):
        req = urllib.request.Request(url, data=data, headers=headers)
        try:
            with _open_url(req, timeout=20) as resp:
                return json.loads(resp.read().decode())
        except urllib.error.HTTPError as e:
            last = "%s answered HTTP %d" % (url.split("?")[0], e.code)
            if e.code == 429 or e.code >= 500:
                _sleep(2.0 * (attempt + 1))
                continue
            raise TraderError(last)
        except (urllib.error.URLError, OSError, ValueError) as e:
            last = "%s: %s" % (url.split("?")[0], getattr(e, "reason", e))
            _sleep(1.0 * (attempt + 1))
    raise TraderError("no data: " + str(last))


def _read_rows(path):
    opener = gzip.open if path.endswith(".gz") else open
    with opener(path, "rt") as fh:
        return json.load(fh)


def _offline_file(folder, name):
    for ext in ("", ".gz"):
        p = os.path.join(folder, name + ext)
        if os.path.exists(p):
            return p
    return None


def rows_to_bars(rows):
    return [{"t": int(r[0]), "o": float(r[1]), "h": float(r[2]), "l": float(r[3]),
             "c": float(r[4]), "v": float(r[5])} for r in rows]


def bars_to_rows(bars):
    return [[b["t"], b["o"], b["h"], b["l"], b["c"], b["v"]] for b in bars]


# ------------------------------------------------------------------ candles

def hl_candles(coin, interval, start, end):
    body = {"type": "candleSnapshot",
            "req": {"coin": coin, "interval": interval,
                    "startTime": ts(start) * 1000, "endTime": ts(end) * 1000}}
    rows = _request(HL_URL, body)
    if not isinstance(rows, list):
        raise TraderError("Hyperliquid sent no candles for %s" % coin)
    return [{"t": int(r["t"]) // 1000, "o": float(r["o"]), "h": float(r["h"]),
             "l": float(r["l"]), "c": float(r["c"]), "v": float(r["v"])} for r in rows]


def cb_candles(coin, interval, start, end):
    step = INTERVALS[interval]
    out = {}
    t0 = ts(start)
    t1 = ts(end)
    first = True
    while t0 < t1:
        t_end = min(t1, t0 + step * CB_PAGE)
        if not first:
            _sleep(PAUSE)
        first = False
        url = CB_URL % (coin, step, iso(from_ts(t0)), iso(from_ts(t_end)))
        rows = _request(url)
        if isinstance(rows, dict):
            raise TraderError("Coinbase: %s" % rows.get("message", rows))
        for r in rows:                      # [time, low, high, open, close, volume]
            out[int(r[0])] = {"t": int(r[0]), "o": float(r[3]), "h": float(r[2]),
                              "l": float(r[1]), "c": float(r[4]), "v": float(r[5])}
        t0 = t_end
    return [out[k] for k in sorted(out)]


def get_bars(coin, interval, start, end, source="hyperliquid", offline=None):
    """Bars with start <= t < end, oldest first. Includes a bar that is still forming;
    use closed_bars() to drop it."""
    if interval not in INTERVALS:
        raise TraderError("interval must be one of %s" % ", ".join(INTERVALS))
    folder = offline or offline_dir()
    if folder:
        p = _offline_file(folder, "%s-%s.json" % (coin, interval))
        if not p:
            raise TraderError("no offline bars for %s %s in %s" % (coin, interval, folder))
        bars = rows_to_bars(_read_rows(p))
    elif source == "coinbase":
        bars = cb_candles(coin, interval, start, end)
    elif source == "hyperliquid":
        bars = hl_candles(coin, interval, start, end)
    else:
        raise TraderError("source must be hyperliquid or coinbase, not %r" % source)
    lo, hi = ts(start), ts(end)
    bars = [b for b in bars if lo <= b["t"] < hi]
    bars.sort(key=lambda b: b["t"])
    return bars


def closed_bars(bars, interval, now):
    step = INTERVALS[interval]
    cut = ts(now)
    return [b for b in bars if b["t"] + step <= cut]


# --------------------------------------------------------------- snapshots

def hl_meta(coins=None, offline=None):
    """{coin: {szDecimals, maxLeverage, markPx, midPx, prevDayPx, funding, openInterest, dayNtlVlm}}"""
    folder = offline or offline_dir()
    if folder:
        p = _offline_file(folder, "meta.json")
        if not p:
            return {}
        raw = _read_rows(p)
    else:
        raw = _request(HL_URL, {"type": "metaAndAssetCtxs"})
    meta, ctxs = raw
    out = {}
    for u, c in zip(meta["universe"], ctxs):
        name = u["name"]
        if coins and name not in coins:
            continue
        row = {"szDecimals": u.get("szDecimals"), "maxLeverage": u.get("maxLeverage")}
        for k in ("markPx", "midPx", "oraclePx", "prevDayPx", "funding", "openInterest", "dayNtlVlm"):
            if c.get(k) is not None:
                row[k] = float(c[k])
        out[name] = row
    return out


def meta_raw(offline=None):
    return _request(HL_URL, {"type": "metaAndAssetCtxs"})


def prices(coins, source="hyperliquid", offline=None, now=None):
    """Latest price per coin: Hyperliquid mid (or mark) or Coinbase last trade.
    Offline (replays and tests): the close of the last 5-minute bar closed by `now`."""
    folder = offline or offline_dir()
    if folder:
        out = {}
        for c in coins:
            p = _offline_file(folder, "%s-5m.json" % c)
            if not p:
                continue
            bars = rows_to_bars(_read_rows(p))
            if now is not None:
                bars = closed_bars(bars, "5m", now)
            if bars:
                out[c] = bars[-1]["c"]
        return out
    if source == "hyperliquid":
        m = hl_meta(coins, offline)
        return {c: m[c].get("midPx") or m[c].get("markPx") for c in coins if c in m}
    out = {}
    for c in coins:
        d = _request("https://api.exchange.coinbase.com/products/%s-USD/ticker" % c)
        out[c] = float(d["price"])
    return out


def funding_apr(hourly):
    """Hyperliquid funding is paid every hour: APR % = rate x 24 x 365 x 100."""
    return float(hourly) * 24 * 365 * 100
