"""Per-coin balances: every coin trades its own pot of USDT.

    balance  = the coin's starting balance + the realized P&L of its closed trades
    risk     = risk_pct % of the balance: the most a trade may lose at its stop, fees included
    margin   = margin_pct % of the balance: the most collateral one trade may lock up
    position = margin x leverage: the most notional one trade may hold
    daily    = daily_loss_pct % of the balance: no new trade in this coin once today's
               realized loss plus the risk still open would pass it

All of them are percentages, so they grow with a winning coin and shrink with a losing one.
"""
from .ledger import OPEN


def coin_account(cfg, coin, ledger_doc=None):
    start = float((cfg.get("balances") or {}).get(coin, 0.0))
    trades = [t for t in (ledger_doc or {"trades": []})["trades"] if t["coin"] == coin]
    realized = sum(t.get("pnl", 0.0) for t in trades)      # closed trades, and take-profits of open ones
    open_margin = sum(t.get("margin", 0.0) for t in trades if t["status"] in OPEN)
    balance = start + realized
    lev = float(cfg["leverage"])
    margin = max(0.0, balance) * float(cfg["margin_pct"]) / 100
    return {
        "coin": coin, "start": round(start, 2), "realized": round(realized, 2), "balance": round(balance, 2),
        "open_margin": round(open_margin, 2), "free": round(balance - open_margin, 2),
        "risk_usd": round(max(0.0, balance) * float(cfg["risk_pct"]) / 100, 2),
        "margin_usd": round(margin, 2), "position_usd": round(margin * lev, 2),
        "daily_loss_usd": round(max(0.0, balance) * float(cfg["daily_loss_pct"]) / 100, 2),
        "leverage": lev,
    }


def describe(rows, cfg):
    lines = ["%-5s %10s %10s %10s %9s %9s %10s %9s" % (
        "coin", "start", "P&L", "saldo", "risico", "max marg", "max pos", "dagmax")]
    for a in rows:
        lines.append("%-5s %10s %10s %10s %9s %9s %10s %9s" % (
            a["coin"], "{:,.2f}".format(a["start"]), "{:+,.2f}".format(a["realized"]), "{:,.2f}".format(a["balance"]),
            "{:,.2f}".format(a["risk_usd"]), "{:,.2f}".format(a["margin_usd"]), "{:,.2f}".format(a["position_usd"]),
            "{:,.2f}".format(a["daily_loss_usd"])))
    tot = sum(a["balance"] for a in rows)
    lines.append("Totaal %s USDT. Risico %s %% van het saldo per coin bepaalt de grootte; margin = positie / %gx "
                 "leverage, hoogstens %s %% van het saldo." % ("{:,.2f}".format(tot), cfg["risk_pct"],
                                                              float(cfg["leverage"]), cfg["margin_pct"]))
    return "\n".join(lines)
