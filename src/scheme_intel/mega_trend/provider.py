"""Best-effort Yahoo adapter; outputs are provider observations, not filing dates."""
from __future__ import annotations

import logging
from urllib.parse import quote

from .fundamentals import fiscal_date, number

logger = logging.getLogger(__name__)
INCOME = {"revenue": ("TotalRevenue",), "ebitda": ("EBITDA",), "pat": ("NetIncome",),
          "diluted_eps": ("DilutedEPS",), "ebit": ("EBIT",), "operating_income": ("OperatingIncome",), "gross_profit": ("GrossProfit",),
          "interest_expense": ("InterestExpense",), "tax": ("TaxProvision",),
          "depreciation": ("ReconciledDepreciation",)}
CASH = {"cfo": ("OperatingCashFlow",), "free_cash_flow": ("FreeCashFlow",), "capex": ("CapitalExpenditure",)}
BALANCE = {"assets": ("TotalAssets",), "current_liabilities": ("CurrentLiabilities",), "equity": ("StockholdersEquity",),
           "debt": ("TotalDebt",), "cash": ("CashCashEquivalentsAndShortTermInvestments", "CashAndCashEquivalents"),
           "current_assets": ("CurrentAssets",), "inventory": ("Inventory",), "working_capital": ("WorkingCapital",), "receivables": ("Receivables", "AccountsReceivable")}


def statement_rows(frame, names):
    if frame is None or frame.empty:
        return []
    normalized = {str(k).replace(" ", "").casefold(): k for k in frame.index}
    rows = []
    for col in frame.columns:
        date = fiscal_date(col)
        if not date:
            continue
        row = {"period": date.isoformat()}
        for field, aliases in names.items():
            for alias in aliases:
                key = normalized.get(alias.casefold())
                if key is not None:
                    value = number(frame.at[key, col])
                    if value is not None:
                        row[field] = value
                        break
        if len(row) > 1:
            rows.append(row)
    return sorted(rows, key=lambda r: r["period"], reverse=True)


class YahooResearchProvider:
    def company(self, symbol: str) -> dict:
        import yfinance as yf
        ticker = yf.Ticker(symbol)
        failures = []
        def read(label, operation, default):
            try:
                return operation()
            except Exception as exc:
                failures.append(label)
                logger.warning("Research source unavailable: %s %s (%s)", symbol, label, type(exc).__name__)
                return default
        info = read("profile", lambda: ticker.info, {}) or {}
        if info.get("financialCurrency") != "INR":
            failures.append("INR financial statements not verified")
            return {"sector": info.get("sector"), "industry": info.get("industry"), "failures": failures}
        quarterly = read("quarterly statements", lambda: statement_rows(ticker.quarterly_income_stmt, INCOME), [])
        annual = read("annual statements", lambda: statement_rows(ticker.income_stmt, INCOME), [])
        cash = read("cash flow", lambda: statement_rows(ticker.cash_flow, CASH), [])
        balances = read("balance sheet", lambda: statement_rows(ticker.balance_sheet, BALANCE), [])
        return {
            "sector": info.get("sector"), "industry": info.get("industry"),
            "business": str(info.get("longBusinessSummary") or "")[:700],
            "quarterly": quarterly, "annual": annual, "cash": cash, "balance": balances[0] if balances else {}, "balances": balances,
            "source": {"name": "Yahoo Finance (verify with issuer filings)",
                       "url": f"https://finance.yahoo.com/quote/{quote(symbol, safe='')}/financials/"},
            "failures": failures,
        }

    def delivery(self, sessions):
        from .flows import delivery_for_sessions
        return delivery_for_sessions(sessions)

    def holdings(self, screener_id):
        from .flows import fetch_quarterly_holdings
        return fetch_quarterly_holdings(screener_id) if screener_id else []

    def market_flows(self):
        from .flows import fetch_market_flows
        return fetch_market_flows()

    def benchmark(self) -> dict[str, float]:
        import yfinance as yf
        history = yf.Ticker("^NSEI").history(period="3mo", auto_adjust=False, timeout=12)
        return {str(k)[:10]: value for k, close in history["Close"].items() if (value := number(close)) and value > 0}
