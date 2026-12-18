---
name: crypto-news
description: >-
  News Monitor for BTC, ETH, SOL and HYPE: the latest headlines per coin from
  free RSS (Cointelegraph, Decrypt, CoinDesk, Google News), tagged (etf,
  hack, regulation, listing, unlock, macro, liquidations, flows, outage,
  upgrade), plus the context that moves crypto intraday: 24h change, funding
  rate as a yearly %, open interest and volume from Hyperliquid. Use when the
  user says "crypto news", "what's moving BTC", "any news on Hyperliquid",
  "why is SOL down", "check the news before I trade", or before /crypto-entry.
argument-hint: "[--coins ETH] [--hours 12]"
---

# crypto-news

```bash
python3 cdt.py news                          # all coins, last 12 hours
python3 cdt.py news --coins HYPE --hours 24 --limit 15
python3 cdt.py --json news
```

Headlines are shown as written, with their source and the time in UTC. A tag
says what kind of story it is, never whether it is good or bad. A feed that
is down or rate-limited is skipped and named at the bottom.

If the CoinGecko or CoinMarketCap connector is available in this session, you
may add their news (CoinGecko `get-crypto-news`, CoinMarketCap
`get_crypto_latest_news`) and present those headlines verbatim too.

## Steps

1. Run it for the coin(s) the user trades. Lead with the context line: the
   24h move, funding (positive = longs pay shorts; over 30 % a year is
   crowded), open interest.
2. List the headlines that matter for the next hours: hacks and exploits,
   regulation, ETF flows, listings, token unlocks, macro prints (CPI, FOMC,
   jobs) and liquidation cascades. Mention scheduled macro events today if
   the user asks; the pack does not have a calendar.
3. Do not summarize headlines as bullish or bearish. Present them and let the
   user decide.
