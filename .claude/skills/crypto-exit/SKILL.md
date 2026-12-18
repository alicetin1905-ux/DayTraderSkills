---
name: crypto-exit
description: >-
  Exit Planner for BTC, ETH, SOL and HYPE. Sets the stop, the target and the
  flat-by time before the entry, rounded the way Hyperliquid accepts prices,
  and shows the taker fees in dollars and in R. Stop rules: or-mid, or, atr,
  pct, price. Targets: 1R, 1.5R, 2R, pct, price, or a take-profit ladder
  (e.g. 35/25/40 % at 1.5R/2.5R/3.5R) with a trailing stop. Writes trader/plan.json for
  the Time Machine and the Budget Manager. Use when the user says "where's my
  stop", "set a target", "plan my exit", "how much am I risking", "when do I
  get out", or after /crypto-entry triggers.
argument-hint: "[--stop or-mid|or|atr|pct:X|price:X] [--target 1R|2R|pct:X|price:X]"
---

# crypto-exit

```bash
python3 cdt.py exit plan                         # from trader/entry.json, or-mid stop, 1R target
python3 cdt.py exit plan --stop atr:2 --target 1.5R --write
python3 cdt.py exit plan --coin ETH --entry 1450 --stop pct:1 --target 2R --write   # manual entry
python3 cdt.py exit plan --coin SOL --entry 58.2 --pending --stop pct:1.2 --write   # entry not hit yet
python3 cdt.py exit show
```

| stop rule | long (a short mirrors it) |
| --- | --- |
| `or-mid` | the opening range's midpoint (default for orb) |
| `or` | the range's low |
| `atr[:K]` | K x ATR(14) of the 5-minute bars below the entry, K = 1.5 (default otherwise) |
| `pct:X` | X % below the entry |
| `price:X` | a price |

Flat by: `flat_before_end_minutes` (5) before the next session opens, or
earlier with `max_hold_hours`. Fees: `fee_bps` per side (4.5 = Hyperliquid's
base taker fee); `fee_r` is what the round trip costs in R at the stop, and
`net_reward_risk` is reward:risk after fees.

## Take-profit ladder and trailing stop

With `take_profits` in `trader/config.json` the plan gets partial targets in
place of one target (a `--target` given by hand still wins):

    "take_profits": [[1.5, 35], [2.5, 25], [3.5, 40]],   # [R, % of the position]
    "trail_stop": true

closes 35 % at 1.5R (TP1), 25 % at 2.5R (TP2) and the last 40 % at 3.5R
(TP3). With `trail_stop` the stop moves up after each take-profit: after TP1
to the entry (break-even, before fees), after TP2 to TP1's price. TP3 closes
the rest, so nothing is left to trail after it. The percentages must add up to
100. Reward:risk becomes the weighted R when every part fills (2.55R here).
In every bar the stop is checked first, then the take-profits in order; a
moved stop counts from the next bar. The ledger, Time Machine and dashboard
all use this same walk (`cryptotrader/ladder.py`).

## Steps

1. Run `exit plan --write` and give the user the stop, the target (or each
   take-profit with its share), reward:risk (and after fees), where the stop
   trails to, and the flat-by time.
2. Pass on any warning: reward:risk under the minimum (risk will block it),
   fees over 15 % of the risk, a stop inside the noise (refused).
3. Then `/crypto-timemachine`. A stop is a plan, not a guarantee: a fast
   market or a liquidation cascade can fill past it.
