---
name: crypto-alerts
description: >-
  Price Alerts for BTC, ETH, SOL and HYPE. Rings once when a price goes above
  or below a level, or a time (UTC) passes: the stop, the target and the
  flat-by time from the plan in one go. Use when the user says "alert me",
  "tell me when BTC hits", "set alerts for my trade", "ring at the stop",
  "watch my levels", or after /crypto-broker fills a trade.
argument-hint: "[--from-plan | --coin BTC --above 46000]"
---

# crypto-alerts

```bash
python3 cdt.py alerts add --from-plan                          # stop, target, flat-by
python3 cdt.py alerts add --coin SOL --above 60 --note "range top"
python3 cdt.py alerts add --coin BTC --below 43000
python3 cdt.py alerts add --at "2026-12-18 23:55" --note "flat everything"
python3 cdt.py alerts list
python3 cdt.py alerts check                                    # one check: rings what hit, once
python3 cdt.py alerts watch --every 30                         # keeps checking until all have rung
python3 cdt.py alerts clear                                    # remove the ones that rang (--all for every one)
```

Prices are Hyperliquid mid prices. `check` is one pass; for repeated checks
in Claude Code use `/loop 1m python3 cdt.py alerts check`, or run `watch`
in a terminal. An alert rings once and is marked with its time.

## Steps

1. After a fill, add the plan's alerts and list them for the user.
2. When one rings, say it plainly. At the flat-by time, remind the user to
   close what is still open (paper: `python3 cdt.py ledger` does it).
