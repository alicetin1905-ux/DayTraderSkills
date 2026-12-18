---
name: crypto-risk
description: >-
  Risk Manager for crypto day trades. Checks every order in
  trader/orders.json against the user's limits and blocks anything over
  them, each coin against its own balance: coin list, balance, bracket sides,
  max loss (risk_pct of the coin's balance, from the worse of the plan's
  entry and the price now), reward:risk, the coin's daily loss limit and
  trades per day,
  entry window, chasing (price already ran past the entry), leverage, size
  and margin, shorts, duplicates; funding only warns. Writes
  trader/risk.json with a fingerprint per order. Use when the user says
  "check my order", "risk check", "can I take this trade", "is this safe",
  or before /crypto-broker, always.
argument-hint: ""
---

# crypto-risk

```bash
python3 cdt.py risk              # PASS / BLOCK per order -> trader/risk.json
python3 cdt.py risk --no-write   # look without recording
```

A BLOCK is final for that order: it gets no ticket and no yes. The fix is a
new plan (`/crypto-exit`, `/crypto-budget`), never editing risk.json. A PASS
is valid for 15 minutes and only for that exact order (fingerprint).

Today's numbers come from `trader/ledger.json`: trades opened this session,
realized P&L, risk still open, open coins.

## Steps

1. Run it. Say PASS or BLOCK, and for a BLOCK every reason in plain words.
2. Mention a funding warning: a long pays funding when the rate is positive.
3. PASS: hand over to `/crypto-broker`.
