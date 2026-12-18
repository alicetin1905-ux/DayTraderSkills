---
name: crypto-scanner
description: >-
  Chart Scanner for BTC, ETH, SOL and HYPE. One table: price, change this
  session and 24h, daily ATR %, RSI on the hourly and 5-minute bars, where
  the price sits in its 7-day range, funding, and every setup's status this
  session (opening-range breakout, oversold bounce, breakout of the previous
  session's high). Writes trader/watchlist.json. Use when the user says "scan
  crypto", "what's setting up", "any breakouts", "which coin is moving",
  "crypto scanner", or at the start of a trading session.
argument-hint: "[--coins BTC SOL]"
---

# crypto-scanner

```bash
python3 cdt.py scan                         # all coins in trader/config.json
python3 cdt.py scan --coins SOL HYPE --write
python3 cdt.py --now "2026-12-18 00:30" scan    # replay a moment (UTC)
python3 cdt.py --json scan
```

Reads the last 5,000 five-minute bars per coin from Hyperliquid (about 17
days). Setups, all on CLOSED bars only:

| setup | fires when |
| --- | --- |
| orb | the first bar after the opening range (first 15 min after the session open) closes above the range high |
| bounce | RSI(14) on 5-minute bars was under 30 in the last 12 bars, then a bar closes above the previous bar's high |
| breakout | a bar crosses the previous session's high (previous close at or below, this close above) |

With `"allow_short": true` each one also fires the mirror image for a short.
Statuses: forming, waiting, triggered, expired (the entry window, 12 hours
after the open by default, has passed), no-data.

## Steps

1. Run the scan. Summarize in a few lines: which coin moved most, which
   setups fired and when, anything extreme (RSI under 25 or over 75, funding
   over 30 % a year either way, price at the edge of its 7-day range).
2. A setup that fired hours ago is history, not an entry. For a fresh one,
   hand over to `/crypto-news` and `/crypto-entry`.
3. Never call a coin a buy. Say what the numbers show.
