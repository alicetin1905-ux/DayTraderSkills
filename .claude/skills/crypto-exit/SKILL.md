---
name: crypto-exit
description: >-
  Exit Planner for BTC, ETH, SOL and HYPE. Sets the stop, the target and the
  flat-by time before the entry, rounded the way Hyperliquid accepts prices,
  and shows the taker fees in dollars and in R. Stop rules: or-mid, or, atr,
  pct, price. Targets: 1R, 1.5R, 2R, pct, price. Writes trader/plan.json for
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

## Steps

1. Run `exit plan --write` and give the user four numbers: stop, target,
   reward:risk (and after fees), flat-by time.
2. Pass on any warning: reward:risk under the minimum (risk will block it),
   fees over 15 % of the risk, a stop inside the noise (refused).
3. Then `/crypto-timemachine`. A stop is a plan, not a guarantee: a fast
   market or a liquidation cascade can fill past it.
