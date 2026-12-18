"""Take-profit ladder with a trailing stop.

In trader/config.json:

    "take_profits": [[1.5, 35], [2.5, 25], [3.5, 40]],   # [R, % of the position]
    "trail_stop": true

closes 35 % of the position at 1.5R (TP1), 25 % at 2.5R (TP2) and the last
40 % at 3.5R (TP3). With trail_stop, every take-profit pulls the stop up one
step: after TP1 to the entry (break-even, before fees), after TP2 to TP1's
price. An empty list means one target (default_target) for the whole position.

Every bar: the stop first (a bar that touches both the stop and a take-profit
counts as the stop), then the take-profits in order (one bar can hit more than
one). A stop that moves in a bar counts from the next bar. The ledger, the Time
Machine and the dashboard all walk a trade with this same class.
"""
from .core import TraderError

EPS = 1e-9


def config_levels(cfg):
    """[(R, pct)] from the config, checked. [] means a single target."""
    out = []
    for item in cfg.get("take_profits") or []:
        try:
            r, pct = float(item[0]), float(item[1])
        except (TypeError, ValueError, IndexError):
            raise TraderError("take_profits: use [[1.5, 35], [2.5, 25], [3.5, 40]], each [R, %% of the position]; "
                              "got %r" % (item,))
        if r <= 0 or pct <= 0:
            raise TraderError("take_profits: R and %% must be above zero, got %r" % (item,))
        out.append((r, pct))
    if any(b[0] <= a[0] for a, b in zip(out, out[1:])):
        raise TraderError("take_profits: the R levels must go up, got %s" % ", ".join("%gR" % r for r, _ in out))
    total = sum(p for _, p in out)
    if out and abs(total - 100) > 0.01:
        raise TraderError("take_profits: the percentages add up to %g %%, they must make 100 %%" % total)
    return out


def label(levels):
    return " / ".join("%gR %g%%" % (r, p) for r, p in levels)


def trail_text(entry, tps):
    """'TP1 -> 45365 (entry), TP2 -> 45806 (TP1)': where the stop goes after each take-profit."""
    steps = ["TP1 -> %s (entry)" % entry]
    for k in range(1, len(tps) - 1):
        steps.append("TP%d -> %s (TP%d)" % (k + 1, tps[k - 1]["price"], k))
    return ", ".join(steps)


def plan_levels(plan):
    """[(price, fraction)] for a plan or an order: its ladder, or its one target."""
    tps = plan.get("take_profits")
    if tps:
        return [(tp["price"], tp["pct"] / 100.0) for tp in tps]
    return [(plan["target"], 1.0)]


class Walk(object):
    """One trade, bar by bar. R counts every part closed: fraction x (exit - entry) / risk."""
    __slots__ = ("long", "entry", "risk", "stop", "levels", "trail", "hit", "left", "R", "done", "last", "how")

    def __init__(self, side, entry, stop, levels, trail=True):
        self.long = side in ("long", "buy")
        self.entry, self.stop = float(entry), float(stop)
        self.risk = abs(self.entry - self.stop) or 1e-12
        self.levels = levels
        self.trail = trail
        self.hit = 0            # take-profits filled
        self.left = 1.0         # fraction still open
        self.R = 0.0
        self.done = False
        self.last = None        # price of the last fill
        self.how = None         # how the last part closed: stop, target, flat-by

    def _book(self, px, frac):
        self.R += frac * ((px - self.entry) if self.long else (self.entry - px)) / self.risk
        self.left -= frac
        self.last = px

    def bar(self, hi, lo):
        """One bar's high and low. Returns the fills it made: [(kind, price, fraction)], kind
        'stop' or 'tp1', 'tp2', ..."""
        if self.done:
            return []
        if (lo <= self.stop) if self.long else (hi >= self.stop):
            frac = self.left
            self._book(self.stop, frac)
            self.left, self.done, self.how = 0.0, True, "stop"
            return [("stop", self.stop, frac)]
        out = []
        n = len(self.levels)
        while self.hit < n:
            px, frac = self.levels[self.hit]
            if not ((hi >= px) if self.long else (lo <= px)):
                break
            if self.hit == n - 1:
                frac = self.left
            self._book(px, frac)
            self.hit += 1
            out.append(("tp%d" % self.hit, px, frac))
            if self.trail and self.hit < n:
                self.stop = self.entry if self.hit == 1 else self.levels[self.hit - 2][0]
        if self.hit == n or self.left <= EPS:
            self.left, self.done, self.how = 0.0, True, "target"
        return out

    def fill_bar(self, hi, lo):
        """The bar a limit order filled in: only the stop counts there, because we can't
        tell whether the price went to a take-profit after the fill or before it."""
        if (lo <= self.stop) if self.long else (hi >= self.stop):
            frac = self.left
            self._book(self.stop, frac)
            self.left, self.done, self.how = 0.0, True, "stop"
            return [("stop", self.stop, frac)]
        return []

    def close(self, px):
        """Close what is left at px (the flat-by time)."""
        if self.done:
            return []
        frac = self.left
        self._book(px, frac)
        self.left, self.done, self.how = 0.0, True, "flat-by"
        return [("flat-by", px, frac)]

    def outcome(self):
        """target (every take-profit), stop (stopped before TP1), tpK (K take-profits, then the
        trailed stop or the flat-by time), or neither (nothing hit before the flat-by time)."""
        n = len(self.levels)
        if self.hit >= n:
            return "target"
        if self.hit == 0:
            return "stop" if self.how == "stop" else "neither"
        return "tp%d" % self.hit
