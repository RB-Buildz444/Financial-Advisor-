# Financial Advisor — autonomous paper research, v2

A persistent $100 simulated portfolio. No real orders, deposits, brokerage endpoints, or real-money trading.

## Public source, private research
The public repository contains source code and synthetic CI tests only. All portfolio data and market research are private by design. The bundled paper workflow is guarded to run only if the source repository itself is private. To keep the source public, use the separate private runner in **deploy/private-paper.yml** and follow **deploy/SETUP.md**. Never put API credentials in the public repository or publish market data, state, reports, or caches. No public Pages or workflow artifacts are generated. Market data provider terms still apply.

## Research
- Daily collector: 12 ETFs and eight individual US stocks (20 symbols). Batched adjusted bars, calendar alignment, pagination, bounded retries and same-session cache. Fixed universe must remain constant within an experiment; incomplete data fails closed.
- Strategy discovery: 43 baseline rules plus up to 24 deterministic, volatility-derived parameter combinations, selected weekly. Rule families: momentum, trend, mean reversion, benchmark and cash. It does not write arbitrary executable strategy code.
- Historical lab: disjoint 252-session training, 63-session validation and 63-session holdout per selection. The holdout is diagnostic only. Rolling windows overlap across weeks. No future bar is used for a past signal. Double-cost holdout stress is reported separately.
- Six isolated $100 shadow accounts: adaptive, momentum, trend, mean reversion, risk-limited benchmark and cash. A family can be promoted weekly after at least 60 settled forward sessions if its return-minus-drawdown score beats adaptive/cash by more than two percentage points and it has not halted. This is an experimental heuristic, not statistical proof. Primary account never borrows their capital.
- Market regime: trailing 60-session benchmark direction and 20-session annualized volatility. Labels are saved, not claims of predictability.
- Learning: permanent weekly research, complete training results, a persistent strategy library with eligible/rejected/inactive labels, strategy/family changes, decisions, forward outcomes by market regime and promotion history; no retroactive trades for missed runs. New parameter combinations are evaluated from training data, not given automatic trust.
- Context: Alpaca news metadata and delayed 15-minute observed bars; SEC EDGAR filing-date-filtered company facts including reported revenue, earnings/EPS and assets; FRED vintage-filtered rates, inflation index and unemployment. Optional SEC/FRED credentials/configuration are described in the private runner setup. Missing context is labeled; current research is **not** a historical or execution signal. No NLP sentiment model or intraday order simulation yet.
- Primary accounting: synthetic fractional exposure; next-session open, 80% maximum target weight, no leverage/shorting/options, 0.10% modeled transaction friction plus 0.05% modeled slippage per dollar traded, permanent drawdown halt at 20% (not guaranteed loss cap). The unrestricted SPY comparison ignores costs and is not risk matched.
- Reports: Markdown, JSON ledger, independent research snapshots and standalone HTML dashboard with growth chart, daily P/L, rankings, fills, regime and source coverage.
- Checkpoint is written atomically; missing checkpoint with existing report and universe/feed changes are refused. Never reset losses. An existing experiment using the old 12-symbol universe needs an explicitly separate output directory, not an automatic migration.

## Run locally (optional)
Python 3.12, eligible Alpaca market-data keys in ALPACA_API_KEY and ALPACA_API_SECRET environment variables. Optional FRED_API_KEY and SEC_USER_AGENT (name/contact email, as required by SEC). Feed ALPACA_FEED defaults to iex. Use your own private output directory.
    python -m pip install -r requirements.txt
    python -m unittest discover -s tests -v
    python -m advisor.run
    python -m advisor.run --research-only
    python -m advisor.run --no-context

Research-only does not update the primary ledger or generate trades. Daily runs use a completed market session; first run records a decision, not an invented historical fill. Run after 9 PM Eastern. See output/latest.md, output/dashboard.html and output/state.json.

## Limitations
Synthetic tests and backtests are not evidence of profit. Fixed-universe selection bias, overlapping rolling holdouts, adjusted-price approximations, IEX coverage gaps, data revisions, lack of market depth, taxes and executable quotes remain. No live provider authentication has been validated by synthetic tests. Source coverage and intraday research are not autonomous news-driven trading. The simulator is an educational research project, not personalized financial advice.

Provider references:
- https://docs.alpaca.markets/us/reference/stockbars
- https://docs.alpaca.markets/us/reference/news-3
- https://www.sec.gov/search-filings/edgar-application-programming-interfaces
- https://fred.stlouisfed.org/docs/api/fred/series_observations.html
