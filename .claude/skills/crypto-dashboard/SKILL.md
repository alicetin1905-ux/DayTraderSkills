---
name: crypto-dashboard
description: >-
  Dashboard for BTC, ETH, SOL and HYPE: an overview page and one page per
  coin with an interactive TradingView Lightweight Charts candle chart (zoom, pan), the scanner, this session's setup and
  plan, the Time Machine, the same rule on past days, and the news. Runs
  locally (rebuilt every 5 minutes) and on GitHub Pages (every 15 minutes).
  Use when the user says "dashboard", "open the dashboard", "show all coins",
  "start the dashboard", "is the website up", "refresh the dashboard".
argument-hint: "[--serve]"
---

# crypto-dashboard

```bash
python3 cdt.py dashboard                          # build once -> dashboard/index.html, BTC.html, ...
python3 cdt.py dashboard --serve --open           # http://127.0.0.1:8765, rebuilt every 5 minutes
python3 cdt.py dashboard --serve --every 2        # rebuild every 2 minutes
python3 cdt.py dashboard --no-news                # skip the news feeds (faster)
python3 cdt.py --now "2026-12-18 00:30" dashboard # replay a moment (UTC)
```

Per coin: price and moves, funding, open interest, RSI, ATR, the 7-day
range, the opening range, a candle chart with entry, stop and target, the
plan, the Time Machine (10,000 replays) and what the same rule did on each
past session. When a setup fired, it follows what happened since: target
hit, stop hit, still open (and whether it is still possible to enter), or
the entry window closed. While the opening range is up but unbroken, it
plans the breakout as if it fired now ("if it breaks now").

The pages hold only public market data: no account, no orders, no ledger.
That is why they can go on GitHub Pages: `.github/workflows/dashboard.yml`
rebuilds them every 15 minutes from the default branch (main).

## Steps

1. Locally: run `dashboard --serve --open` in a terminal the user keeps open
   (inside Claude Code, start it in the background). Give them the address.
2. GitHub Pages: if the site is not up, tell them the two one-time settings:
   Settings > Pages > Source "GitHub Actions", and main as the default
   branch. The address is https://<user>.github.io/<repo>/.
3. Summarize what the dashboard shows only if asked; present numbers, never
   buy or sell advice.
