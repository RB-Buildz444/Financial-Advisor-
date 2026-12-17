# Financial Advisor — autonomous paper research

Independent experimental portfolio starting with exactly **$100 in simulated capital**. No brokerage orders, funds, or real-money trading.

## Setup
1. Make this repository private in Settings → General → Danger Zone → Change repository visibility. The market-data workflow deliberately refuses to run in a public repository.
2. Obtain eligible Alpaca market-data credentials (a paper account is sufficient for eligible IEX access). See https://docs.alpaca.markets/us/reference/stockbars and https://docs.alpaca.markets/us/docs/historical-stock-data-1.
3. In Settings → Secrets and variables → Actions, add repository secrets ALPACA_API_KEY and ALPACA_API_SECRET. Never commit credentials. Default feed is iex; optional repository variable ALPACA_FEED=sip requires appropriate access. Do not change feeds mid-experiment.
4. Ensure Actions can write repository contents and main permits the workflow commit. Open Actions → Financial Advisor paper portfolio → Run workflow. Scheduled runs at 02:15 UTC Tuesday–Saturday (9:15/10:15 PM Eastern on the preceding weekday), subject to GitHub delays and minutes.
5. Read output/latest.md or the Actions summary. output/state.json preserves the account, research and audit history. Never delete the state or reset losses. Respect market-data terms.

Local (Python 3.12):
```sh
python -m pip install -r requirements.txt
python -m unittest discover -s tests -v
python -m advisor.run
```
Set credentials securely in environment variables before the last command. --output another-directory creates an independent experiment.

## Engine
- Collector batches 12 liquid US ETFs and about three years of adjusted daily bars, retries transient failures, paginates, checks calendar and rejects stale or missing data.
- Strategy search explores 43 fixed parameter combinations across momentum, trend, mean reversion, benchmark and cash. Selection is weekly; holding periods are unrestricted across daily sessions.
- Historical lab uses 252 training sessions followed by 126 validation sessions. Rank by return minus drawdown; validation is used for selection, not an independent final test. Forward performance is the meaningful experiment.
- Portfolio starts at $100 once. Synthetic fractional notional, 80% maximum target exposure, no leverage, shorting, options, deposits or withdrawals. Holdings can drift between fills. Modeled transaction costs 0.1% per dollar traded. Signals execute at the next session open; missed sessions do not generate invented decisions.
- Risk circuit breaker permanently halts new exposure after a 20% peak-to-trough drawdown, liquidating at a modeled open. This is not a guaranteed loss cap.
- Learning retains weekly rankings and forward decisions. Statistical adaptive search, not an LLM that writes its own code.
- Reports retain equity, returns, cash, exposure, costs, risk, SPY and cash comparisons and audit events. The SPY benchmark has no modeled fees and is not risk-matched.

## Limitations
Daily-bar ETF research only, not a finished all-market platform or personalized advice. Synthetic tests do not establish profitable performance. Live data authentication and scheduling require validation. Adjusted-price exposure approximates dividends and splits; IEX bars differ from market-wide executable quotes. No taxes, depth, actual fees, cash interest, or broker order restrictions modeled. Data revisions and fixed-universe selection bias remain. Future work: point-in-time news, earnings, macro data, wider universe, walk-forward testing, competing forward accounts, intraday data, and forward-performance-aware promotion. No brokerage order endpoints.
