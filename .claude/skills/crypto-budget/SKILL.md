---
name: crypto-budget
description: >-
  Budget Manager for crypto day trades. Each coin has its own balance; sizes
  the position so the loss at the stop, taker fees included, fits risk_pct of
  that balance and the margin fits margin_pct of it (x leverage), rounded down
  to the coin's size decimals on Hyperliquid ($10 minimum). Writes trader/orders.json with one bracket
  order. Use when the user says "how much should I buy", "size my position",
  "how many BTC", "what's my position size", "set my budget", "change my max
  loss", "what's my balance", or after /crypto-timemachine.
argument-hint: "[--write]"
---

# crypto-budget

```bash
python3 cdt.py balance              # per coin: start, P&L, balance, risk, margin, position, daily max
python3 cdt.py size                 # show it
python3 cdt.py size --write         # -> trader/orders.json, then /crypto-risk
```

    balance   = the coin's start balance + realized P&L of its closed trades
    by risk   = balance x risk_pct / 100 / (|entry - stop| + fee x (entry + stop))
    by margin = balance x margin_pct / 100 x leverage / entry
    size      = the smaller of the two

Because both are percentages of the coin's own balance, they grow after wins
and shrink after losses. With margin_pct 100 the risk sets the size: the loss
at the stop is the full risk budget, and the margin is what that position
needs at the leverage. Only a very tight stop runs into the margin ceiling.
A market order is sized from the worse of the plan's entry and the price now,
as the risk check measures it. With a take-profit ladder every part gets its
own size (rounded down; the last part takes the rest).

The limits live in `trader/config.json`; the user can change them, you only
edit that file when they ask:

| key | default | meaning |
| --- | --- | --- |
| `balances` | 2000 per coin | starting USDT per coin; each coin trades its own pot |
| `risk_pct` | 2.5 | max loss at the stop, fees included, % of the coin's balance |
| `margin_pct` | 100 | ceiling on the margin, % of the coin's balance; the risk sets the size and the margin follows (position / leverage) |
| `daily_loss_pct` | 7.5 | per coin: no new trades once the day's losses + open risk reach this % of the balance at the session open |
| `max_trades_per_day` | 3 | per coin, per session |
| `leverage` / `max_leverage` | 1 / 1 | 1 = no leverage; raise both to use it (user config: 5 / 5) |
| `fee_bps` | 4.5 | taker fee per side |

Older configs with `account`, `max_loss_per_trade`, `daily_loss_limit` and
`max_position_pct` still load: they become the same balance for every coin and
the matching percentages.

## Steps

1. Run `size --write`. Tell the user: the size in coins and in dollars, the
   margin, the loss at the stop, the gain at the target, the coin's balance,
   and what limited the size (risk or margin).
2. If it is under $10 or tiny, say why (the stop is wide for the risk budget,
   or the coin's balance is small).
3. Leverage multiplies losses as well as gains, and on perps it brings a
   liquidation price. Do not suggest raising it.
