---
name: crypto-timemachine
description: >-
  Time Machine for a planned crypto day trade. Replays the rest of the
  session 10,000 times from the coin's own 5-minute bars at the same time of
  day, and re-runs the same rule (setup, stop, target) on every past session
  in the data. Says how often the target or the stop came first, the average
  R after fees, and a verdict (coin flip, leans, strongly). Use when the user
  says "what are the odds", "backtest this", "replay it", "time machine",
  "should I worry about this trade", or after /crypto-exit, before sizing.
argument-hint: "[--replays 10000] [--seed 19]"
---

# crypto-timemachine

```bash
python3 cdt.py tm run                        # trader/plan.json, 10,000 replays, seed 19
python3 cdt.py tm run --write                # also save trader/timemachine.json
python3 cdt.py --source coinbase tm run      # 60 days of history instead of ~17
python3 cdt.py tm run --seed 7 --replays 20000 --window 0
```

How it works: every full past session (at least 95 % of its 5-minute bars)
is cut into slots by time since the session open. Each bar becomes ratios to
the previous close. A replay starts at the entry and, for every slot up to
the flat-by time, draws a past bar from the same slot (plus or minus
`--window` bars, 2 by default) and scales it to the current price. The stop
is checked before the target in every bar, so a bar that touches both counts
as the stop. History: the plan's own rule re-run on those same sessions.

With a take-profit ladder the replay closes the parts and trails the stop the
same way the ledger does. It then reports how often each take-profit was
reached, how often the stop came before TP1, the average R, and a verdict from
the average R after fees (within 0.05R: break-even; 0.25R or more: strongly).

The verdict compares the target's share of decided replays with the share
needed to break even at this reward:risk after fees, (1 + fee R) / (1 +
target R). Under 5 points: a coin flip. 5 to 15: leans. 15 or more: strongly.

Hyperliquid serves the latest 5,000 bars (about 16 full sessions); the run
needs at least 10. `--source coinbase` pages through 60 days (about 30
seconds).

## Steps

1. Run it. Tell the user: target first %, stop first %, neither %, average R
   after fees, what history did, and the verdict, in that order.
2. Say plainly when it is a coin flip or leans toward the stop. It is a
   reality check, not a prediction: hacks, listings, liquidations and macro
   prints can do what the last weeks never did.
