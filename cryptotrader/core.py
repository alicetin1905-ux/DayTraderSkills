"""Shared helpers: clock, sessions, config, files, rounding. Standard library only.

Crypto trades 24/7, so a "session" here is a 24-hour window that starts at a
clock time you choose (config "session_open"):

    "00:00"  midnight UTC, the daily candle open on every exchange (default)
    "ny"     9:30 New York (13:30 UTC in summer, 14:30 UTC in winter): the
             US stock open, when crypto volume picks up
    "HH:MM"  any other UTC clock time, like "08:00" for the London open

The opening range, the entry window and the flat-by time all count from that
open. Everything is in UTC unless a line says otherwise.
"""
import datetime
import hashlib
import json
import os
from decimal import Decimal, ROUND_DOWN, ROUND_HALF_UP

UTC = datetime.timezone.utc
EPOCH = datetime.datetime(1970, 1, 1, tzinfo=UTC)
DAY = datetime.timedelta(days=1)

COINS = ("BTC", "ETH", "SOL", "HYPE")
# Hyperliquid's size decimals (sz) per coin, read 2026-12-18 from metaAndAssetCtxs.
# The live value from the API wins; these are the offline fallback.
SZ_DECIMALS = {"BTC": 5, "ETH": 4, "SOL": 2, "HYPE": 2}
INTERVALS = {"1m": 60, "5m": 300, "15m": 900, "1h": 3600}

DEFAULT_CONFIG = {
    "coins": list(COINS),
    "source": "hyperliquid",          # hyperliquid (perps, all four coins) or coinbase (spot)
    "interval": "5m",
    "session_open": "00:00",          # UTC "HH:MM", or "ny" for 9:30 New York
    "or_minutes": 15,                 # opening range length
    "entry_window_hours": 12,         # no new entries later than this after the open
    "flat_before_end_minutes": 5,     # flat this long before the next session opens
    "max_hold_hours": 0,              # 0 = hold until the flat-by time at most
    "allow_short": False,             # perps can short; off until you turn it on
    "balances": {c: 2000.0 for c in COINS},   # starting USDT per coin; each coin trades its own pot
    "risk_pct": 2.5,                  # max loss at the stop per trade, % of the coin's balance, fees included
    "margin_pct": 100.0,              # ceiling on the margin, % of the coin's balance; the risk sets the size
    "daily_loss_pct": 7.5,            # per coin: no new trades once today's loss + open risk would pass this
    "max_trades_per_day": 3,          # per coin, per session
    "leverage": 1,                    # 1 = no leverage
    "max_leverage": 1,                # risk blocks anything above this
    "min_reward_risk": 1.0,
    "fee_bps": 4.5,                   # taker fee per side in basis points (Hyperliquid base tier 0.045 %)
    "max_funding_apr_against": 50.0,  # warn when funding costs more than this APR % against you
    "stale_pct": 0.5,                 # block when the price moved this % past the entry since the plan
    "paper": True,
    "seed": 19,
    "replays": 10000,
    "auto_paper": False,              # true: the bot paper-trades every signal itself (trader/autopaper.json)
    "entry_mode": "breakout",         # breakout: enter on the close that breaks out; retest: wait for a pullback
    "retest_bars": 12,                # retest: the pullback to the level must come within this many bars
    "take_profits": [],               # e.g. [[1.5, 35], [2.5, 25], [3.5, 40]]: [R, % of the position]; [] = one target
    "trail_stop": True,               # with take_profits: TP1 moves the stop to the entry, TP2 to TP1, ...
    "default_target": "1R",           # target rule when none is given (plans and the dashboard)
}


class TraderError(Exception):
    """A plain-language error for the user. The CLI prints it and exits 2."""


# ---------------------------------------------------------------- clock

def utc_now():
    fixed = os.environ.get("CDT_NOW")
    return parse_time(fixed) if fixed else datetime.datetime.now(UTC).replace(microsecond=0)


def parse_time(text):
    """'2026-12-18 13:05', '2026-12-18T13:05:00Z', '2026-12-18' -> aware UTC datetime."""
    if isinstance(text, datetime.datetime):
        return text if text.tzinfo else text.replace(tzinfo=UTC)
    s = str(text).strip().replace("T", " ").rstrip("Z").strip()
    if s.endswith("UTC"):
        s = s[:-3].strip()
    if "+" in s[10:]:
        s = s[:10] + s[10:].split("+")[0]
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.datetime.strptime(s, fmt).replace(tzinfo=UTC)
        except ValueError:
            pass
    raise TraderError("can't read the time %r: use 'YYYY-MM-DD HH:MM' in UTC" % text)


def ts(dt):
    return int((dt - EPOCH).total_seconds())


def from_ts(seconds):
    return EPOCH + datetime.timedelta(seconds=int(seconds))


def iso(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def hm(dt):
    return dt.strftime("%H:%M")


def stamp(dt):
    return dt.strftime("%Y-%m-%d %H:%M UTC")


def parse_hhmm(text, what="time"):
    try:
        h, m = str(text).strip().split(":")
        t = datetime.time(int(h), int(m))
    except (ValueError, TypeError):
        raise TraderError("%s must be HH:MM, got %r" % (what, text))
    return t


# --------------------------------------------------------------- sessions

def _nth_sunday(year, month, n):
    d = datetime.date(year, month, 1)
    d += datetime.timedelta(days=(6 - d.weekday()) % 7)
    return d + datetime.timedelta(weeks=n - 1)


def ny_offset_hours(day):
    """New York's UTC offset on a date: -4 in daylight time, -5 otherwise (US rules since 2007)."""
    start = _nth_sunday(day.year, 3, 2)
    end = _nth_sunday(day.year, 11, 1)
    return -4 if start <= day < end else -5


def session_open_on(day, spec):
    """The UTC datetime a session opens on a calendar date."""
    spec = str(spec or "00:00").strip().lower()
    if spec in ("ny", "new york", "nyse", "us"):
        local = datetime.datetime.combine(day, datetime.time(9, 30), UTC)
        return local - datetime.timedelta(hours=ny_offset_hours(day))
    if spec in ("utc", "midnight"):
        spec = "00:00"
    t = parse_hhmm(spec, "session_open")
    return datetime.datetime.combine(day, t, UTC)


def session_of(now, spec):
    """(open, end) of the session that contains `now`. End = the next session's open."""
    open_ = session_open_on(now.date(), spec)
    if now < open_:
        open_ = session_open_on(now.date() - DAY, spec)
    end = session_open_on(open_.date() + DAY, spec)
    return open_, end


def session_label(spec):
    spec = str(spec or "00:00").lower()
    return "9:30 New York" if spec in ("ny", "new york", "nyse", "us") else "%s UTC" % spec


def flat_by_of(open_, end, cfg, entry_time=None):
    """The flat-by time: a few minutes before the next open, earlier with max_hold_hours."""
    flat = end - datetime.timedelta(minutes=float(cfg.get("flat_before_end_minutes", 5)))
    hold = float(cfg.get("max_hold_hours") or 0)
    if hold > 0 and entry_time is not None:
        flat = min(flat, entry_time + datetime.timedelta(hours=hold))
    return flat


# ----------------------------------------------------------------- config

def trader_dir():
    return os.environ.get("CDT_DIR", "trader")


def path_in(name):
    return os.path.join(trader_dir(), name)


def load_config(path=None):
    cfg = dict(DEFAULT_CONFIG)
    path = path or path_in("config.json")
    user = {}
    if os.path.exists(path):
        try:
            with open(path) as fh:
                user = json.load(fh)
        except ValueError as e:
            raise TraderError("%s is not valid JSON: %s" % (path, e))
        cfg.update({k: v for k, v in user.items() if not k.startswith("_")})
    cfg["coins"] = [c.upper() for c in cfg["coins"]]
    if os.path.exists(path):
        _from_legacy(cfg, user)
    cfg["balances"] = {k.upper(): float(v) for k, v in cfg["balances"].items()}
    return cfg


def _from_legacy(cfg, user):
    """Older configs had one account and dollar limits: turn them into per-coin percentages."""
    if "account" not in user or "balances" in user:
        return
    acct = float(user["account"]) or 1.0
    cfg["balances"] = {c: acct for c in cfg["coins"]}
    if "max_loss_per_trade" in user and "risk_pct" not in user:
        cfg["risk_pct"] = float(user["max_loss_per_trade"]) / acct * 100
    if "max_position_pct" in user and "margin_pct" not in user:
        cfg["margin_pct"] = float(user["max_position_pct"])
    if "daily_loss_limit" in user and "daily_loss_pct" not in user:
        cfg["daily_loss_pct"] = float(user["daily_loss_limit"]) / acct * 100


def read_json(name, what=None, required=True):
    path = name if os.path.sep in name or name.endswith(".json") and os.path.exists(name) else path_in(name)
    if not os.path.exists(path):
        if required:
            raise TraderError("no %s yet (%s)%s" % (what or name, path, ""))
        return None
    with open(path) as fh:
        try:
            return json.load(fh)
        except ValueError as e:
            raise TraderError("%s is not valid JSON: %s" % (path, e))


def write_json(name, doc):
    path = path_in(name)
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w") as fh:
        json.dump(doc, fh, indent=2, sort_keys=False)
        fh.write("\n")
    os.replace(tmp, path)
    return path


def digest(obj):
    """A short fingerprint of an order, so risk and broker agree on the exact same order."""
    text = json.dumps(obj, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(text.encode()).hexdigest()[:12]


# --------------------------------------------------------------- numbers

def D(x):
    return x if isinstance(x, Decimal) else Decimal(str(x))


def sz_decimals(coin, meta=None):
    if meta and coin in meta and "szDecimals" in meta[coin]:
        return int(meta[coin]["szDecimals"])
    return SZ_DECIMALS.get(coin, 2)


def round_px(px, coin, meta=None):
    """Round a price the way Hyperliquid accepts it on a perp: at most 5 significant
    figures and at most 6 - szDecimals decimals; whole numbers are always fine."""
    px = D(px)
    if px <= 0:
        return px
    max_dec = 6 - sz_decimals(coin, meta)
    digits = px.adjusted() + 1                      # digits before the point
    dec = max(0, min(max_dec, 5 - digits))
    q = Decimal(1).scaleb(-dec)
    return px.quantize(q, rounding=ROUND_HALF_UP)


def floor_size(size, coin, meta=None):
    q = Decimal(1).scaleb(-sz_decimals(coin, meta))
    return D(size).quantize(q, rounding=ROUND_DOWN)


def usd(x):
    x = float(x)
    return ("-$%s" if x < 0 else "$%s") % "{:,.2f}".format(abs(x))


def px_str(x):
    x = D(x)
    s = "{:,}".format(x.normalize()) if x == x.to_integral() else "{:,}".format(x)
    return s


def pct(x, digits=2):
    return ("%+." + str(digits) + "f %%") % x
