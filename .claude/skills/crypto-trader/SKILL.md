---
name: crypto-trader
description: >-
  Crypto Day Trader, the whole flow for one trade on BTC, ETH, SOL or HYPE:
  scan, news, entry, exit plan, Time Machine, size, risk check, ticket, and
  only then the user's yes. Paper trading by default; nothing here can place a
  real order. Use when the user says "day trade BTC", "find me a trade",
  "run the crypto trader", "what's setting up on SOL", "full check on HYPE",
  "trade ETH today", or gives a coin and wants the whole process.
argument-hint: "[BTC|ETH|SOL|HYPE]"
---

# crypto-trader

The pack for BTC, ETH, SOL and HYPE, adapted from the Day Trader skill
(github.com/Jakeschincariol/day-trader-skill) for markets that never close.
All commands run from the repository root. Data: Hyperliquid's free public
API (perps, all four coins), no key. Answer in the user's language.

Crypto is 24/7, so a **session** is 24 hours from `session_open` in
`trader/config.json`: `"00:00"` (midnight UTC, the daily candle, default),
`"ny"` (9:30 New York) or any `"HH:MM"` UTC. The opening range, the entry
window and the flat-by time count from there.

If `trader/config.json` does not exist, run `python3 cdt.py setup` first and
tell the user the defaults: 2,000 USDT per coin, each coin its own balance;
per trade at most 2.5 % of that balance lost at the stop, which sets the size
(the margin follows from it at the leverage, at most the whole balance); 7.5 % daily loss limit and 3 trades a day per coin; no leverage,
longs only, paper trading. The percentages follow the coin's balance, so they
grow with wins and shrink with losses (`python3 cdt.py balance`).

## One trade, step by step

```bash
python3 cdt.py scan --write                      # 1. what fired this session, per coin
python3 cdt.py news --coins BTC --hours 12       # 2. headlines, funding, OI, 24h move
python3 cdt.py entry check BTC --write           # 3. triggered / waiting / expired
python3 cdt.py exit plan --write                 # 4. stop, target, flat-by, fees in R
python3 cdt.py tm run --write                    # 5. 10,000 replays + the same rule on past days
python3 cdt.py size --write                      # 6. size: risk % or margin % of the coin's balance
python3 cdt.py risk                              # 7. PASS or BLOCK, with reasons
python3 cdt.py ticket show                       # 8. the ticket in plain words
```

Stop at the first step that says no: no trigger, a BLOCK, or a Time Machine
verdict the user does not like. Report each step in one or two lines, with
the numbers. Then show the ticket and ask: "Reply yes to place exactly this
paper order." Only on the user's own yes, run

```bash
python3 cdt.py ticket confirm 1 --reply "<the user's reply, word for word>"
python3 cdt.py alerts add --from-plan
```

Never write the yes yourself, never confirm a ticket the user did not answer,
never confirm a BLOCKED or NOT READY ticket. Follow an open trade with
`python3 cdt.py ledger` and `python3 cdt.py alerts check`.

## Rules for you

- Not financial advice. Present numbers, not recommendations. Most day
  traders lose money; say so once if the user is new to it.
- Live mode (`"paper": false`) prints steps for the Hyperliquid app; the user
  places the order there. There is no exchange key in this pack, and you do
  not ask for one.
- To replay a past moment: `--now "YYYY-MM-DD HH:MM"` (UTC) before the command.
