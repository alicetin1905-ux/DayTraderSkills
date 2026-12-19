# Crypto Day Trader

Skills for day trading BTC, ETH, SOL and HYPE live in `.claude/skills/crypto-*`.
Run every command from this folder: `python3 cdt.py <command>` (Python 3.8+,
standard library only, no installs, no API keys).

- Start with `/crypto-trader` for the whole flow, or one step skill at a time.
- Paper trading is the default. Nothing here can place a real order; never ask
  for or accept an exchange key, private key or seed phrase.
- Only confirm a ticket (`ticket confirm`) with the user's own yes, passed word
  for word with `--reply`.
- `"auto_paper": true` lets the bot paper-trade every signal itself, with fake
  money, in `trader/autopaper.json` (`python3 cdt.py paper`). It never touches
  tickets, the ledger or real orders, and its results stay off public pages
  (the GitHub Pages build runs with `--public`).
- Not financial advice: present numbers, never buy/sell recommendations.
- Tests: `python3 -m unittest discover -s tests -v` (offline, on a real snapshot).
