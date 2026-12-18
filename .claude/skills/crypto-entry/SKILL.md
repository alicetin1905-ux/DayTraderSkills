---
name: crypto-entry
description: >-
  Entry Timer for BTC, ETH, SOL and HYPE. Watches a setup bar by bar and says
  the moment to get in: opening-range breakout (default), a breakout of a
  level you give, or an oversold bounce; with entry_mode retest it waits for
  the pullback to the level after the breakout (a limit order). Only a CLOSED bar beyond the level
  counts, never a wick. Says forming, waiting (and how far), triggered (time
  and price) or expired, and writes trader/entry.json for /crypto-exit. Never
  places an order. Use when the user says "tell me when to get in", "watch
  BTC", "has SOL broken out", "entry signal", "did it break the range".
argument-hint: "[COIN] [--setup orb|breakout|bounce] [--level PRICE]"
---

# crypto-entry

```bash
python3 cdt.py entry check BTC                        # orb, 5-minute bars
python3 cdt.py entry check BTC --write                # also save trader/entry.json
python3 cdt.py entry check SOL --setup breakout --level 58.20
python3 cdt.py entry check HYPE --setup bounce
python3 cdt.py entry check ETH --direction short      # needs "allow_short": true
python3 cdt.py entry watch BTC --every 30             # one line per check, stops on the trigger
python3 cdt.py --now "2026-12-18 00:27" entry check BTC   # replay (UTC)
```

## The rules

- **Session**: 24 hours from `session_open` in trader/config.json ("00:00"
  UTC by default, "ny" for 9:30 New York, or any "HH:MM" UTC).
- **Opening range**: high and low of the first `or_minutes` (15) after the
  open. Trigger: the first closed bar after it whose close is above the high
  (short: below the low). A close equal to the level is not above it.
- **Breakout**: the first closed bar that crosses your level: the bar before
  closed at or below it, this one closes above.
- **Bounce**: RSI(14) under 30 in the last 12 bars, then a close above the
  previous bar's high (short: over 70, then a close below the previous low).
- **Time**: the trigger time is the bar's close time; no entries after
  `entry_window_hours` (12) from the open.
- **Retest** (`"entry_mode": "retest"`, orb and breakout): the breakout bar
  is the signal, not the entry. A limit order at the level (the range high for
  a long orb) waits up to `retest_bars` (12 = 1 hour) for a later bar to trade
  back to it. Status `RETEST` while it waits, `TRIGGERED` at the level when a
  bar comes back (that bar is the fill bar, and a stop inside it counts), and
  `EXPIRED` ("never came back") if it doesn't: then there is no trade.

## Steps

1. Check `/crypto-news` for the coin first.
2. Run `entry check COIN`. One line to the user: the status, the range or
   level, the last close and how far it is from the trigger.
3. Retest: run with `--write`, then `/crypto-exit` plans the limit order;
   size, risk and the ticket follow as usual, and a paper limit order stays
   "working" in the ledger until it fills or `valid_until` passes.
   Waiting: offer `entry watch` (it runs until the trigger; in Claude Code it
   can also run with /loop). Triggered: run with `--write` and go to
   `/crypto-exit`. A trigger long ago is stale: the risk check blocks entries
   that ran more than `stale_pct` past the entry.
