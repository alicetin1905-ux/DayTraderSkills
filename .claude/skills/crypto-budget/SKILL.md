---
name: crypto-budget
description: >-
  Budget Manager for crypto day trades. Sizes the position so the loss at
  the stop, taker fees included, fits the max loss per trade, then caps it by
  the position limit and leverage, rounded down to the coin's size decimals
  on Hyperliquid ($10 minimum). Writes trader/orders.json with one bracket
  order. Use when the user says "how much should I buy", "size my position",
  "how many BTC", "what's my position size", "set my budget", "change my max
  loss", or after /crypto-timemachine.
argument-hint: "[--write]"
---

# crypto-budget

```bash
python3 cdt.py size                 # show it
python3 cdt.py size --write         # -> trader/orders.json, then /crypto-risk
```

    size = max_loss_per_trade / (|entry - stop| + fee x (entry + stop))
    cap  = account x leverage x max_position_pct / 100   (notional)

The limits live in `trader/config.json`; the user can change them, you only
edit that file when they ask:

| key | default | meaning |
| --- | --- | --- |
| `account` | 5000 | USD you trade with |
| `max_loss_per_trade` | 50 | USD lost at the stop, fees included |
| `daily_loss_limit` | 150 | no new trades once the day's losses + open risk reach it |
| `max_trades_per_day` | 3 | per session |
| `max_position_pct` | 50 | max notional per trade, % of account x leverage |
| `leverage` / `max_leverage` | 1 / 1 | 1 = no leverage; raise both to use it |
| `fee_bps` | 4.5 | taker fee per side |

## Steps

1. Run `size --write`. Tell the user: the size in coins and in dollars, the
   loss at the stop, the gain at the target, and what limited the size.
2. If it is under $10 or tiny, say why (the stop is wide for the max loss).
3. Leverage multiplies losses as well as gains, and on perps it brings a
   liquidation price. Do not suggest raising it.
