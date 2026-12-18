---
name: crypto-broker
description: >-
  Order Executor for crypto day trades, paper trading by default, never
  without the user's yes. Shows each order as a plain ticket (side, size,
  stop-loss, take-profit, loss at the stop), accepts only the user's explicit
  yes for one ticket that passed /crypto-risk, then records a paper fill at
  the price now. In live mode it gives the exact steps for the Hyperliquid
  app and logs the fill the user reports. Also follows open trades in
  trader/ledger.json (stops, targets, flat-by, P&L). Use when the user says
  "place the order", "buy it", "execute", "go", "close my position", "how is
  my trade doing", "show my trades", or after /crypto-risk passes.
argument-hint: "[ticket number]"
---

# crypto-broker

```bash
python3 cdt.py ticket show                              # READY, BLOCKED or NOT READY
python3 cdt.py ticket confirm 1 --reply "<user's words>"  # only after the user's own yes
python3 cdt.py ledger                                   # open and closed trades, P&L
python3 cdt.py ledger close T1 --price 45210            # you closed it yourself
python3 cdt.py ledger fill T1 --price 45370             # live mode: your real fill
```

## The gates, every time

1. `/crypto-risk` passed this exact order in the last 15 minutes.
2. The user typed yes (or ja) for this one ticket in the chat. You pass
   their reply word for word with `--reply`. Anything else is a no.
3. Paper: the fill is logged at the price now. Live (`"paper": false`): the
   command prints the steps for app.hyperliquid.xyz, the user places it
   there, then reports the fill for `ledger fill`.

This pack holds no exchange key and cannot reach an exchange. Do not ask for
a private key, a seed phrase or an API secret, and refuse if offered one.

## Steps

1. Run `ticket show`. Show the ticket and ask: "Reply yes to place exactly
   this paper order." Do not ask leading questions.
2. On the user's yes, run `ticket confirm N --reply "<their words>"`, then
   `alerts add --from-plan` (via `/crypto-alerts`).
3. `ledger` closes paper trades at the stop or target, part by part with a
   take-profit ladder, moving the stop after each take-profit (the stop wins when
   one bar touches both) or at the flat-by time, fees included.
   A paper limit order (the retest) or stop-market order stays "working":
   `ledger` fills it at its price when a bar trades there, or cancels it at
   `valid_until`. In live mode the user places the limit in the app and
   cancels it there if it has not filled by then.
