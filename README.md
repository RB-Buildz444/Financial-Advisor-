# Financial Advisor — autonomous paper research, v3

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

## V3 research laboratory

- Preserves V2 state and its original $100 portfolio; no historical balance reset. Twelve additional isolated $100 shadow policies, including eight bounded challenger hypotheses, three controls, and one prior-day-signal open/close proxy. The legacy six accounts remain unchanged.
- Diversified synthetic holdings, sell-before-buy accounting, individual 35% target caps, 80% combined target exposure, next-open execution and the existing permanent drawdown circuit breaker. V2 legacy single-symbol behavior remains until a challenger qualifies. No options, leverage, real money or broker orders.
- Challenger promotion requires 126 paired forward observations, positive excess in both halves versus cash, exposure-capped SPY and V2, a conservative block-score heuristic, positive training and validation under doubled costs, and acceptable drawdown. This is not formal significance or proof; holdout is diagnostic. A candidate can fall back to V2.
- Technical, fundamental, macro, news, quantitative, contrarian and intraday specialist evidence records are separate, deterministic modules; sentiment abstains until validated. They are not independent LLM agents. Crossref weekly metadata discovery records possible research topics but does not read papers, infer findings or create executable strategies from text.
- Bounded composite hypotheses (momentum plus volatility, risk balancing, breakout etc.) are versioned. After five observed forward sessions, weekly generation proposes up to three new factor combinations; qualifying candidates enter up to eight additional isolated $100 trials with immutable IDs and parent lineage. This is bounded rule invention, not unrestricted AI-generated executable code. The forward decision journal includes an internal hash chain, per-policy forecasts after 20 observations, Brier loss, rejected alternatives and ex-post counterfactual comparisons. The chain is checked before subsequent ledger updates; hash chaining is not external notarization.
- Historical replay reports coverage for 2008, 2020 and 2022 and the worst observed 21-session interval. Default short provider history cannot cover older crises. Run python -m advisor.v3 aligned-history.json with lawful, aligned daily OHLCV JSON to replay longer periods offline. The open-close experiment is not a true intraday strategy or order-book simulation.
- V3 results are saved only through the existing guarded private workflow. Live provider authentication and forward performance still require private-runner configuration. No market-data secrets or private output should be committed to this public source repository.

Read-only provider preflight: python -m advisor.run --check-data. This validates current daily data and alignment without writing portfolio state or placing any order. Configure credentials privately first.

## Independent capital tiers

The original $100 primary account is unchanged. Three new primary-comparison paper accounts start at $500, $1,000 and $5,000, for $6,600 combined initial simulated capital, entirely separate from the existing shadow accounts. Each holds its own cash, positions, peak, costs, fills, halt, pending decision and benchmark. New accounts start on the next fresh observed daily cycle after deployment, never backfill trades, and do not reset old balances. They use shared validated V2 research until V3 challengers pass the existing forward and stress gates; each then selects among approved policies using its own portfolio turnover score and position sizing. Diversified targets allow up to 3, 4 and 5 holdings respectively, with a modeled $25 minimum target allocation (not a broker fill minimum); skipped weight remains cash. Legacy single-asset exposure follows V2. These are experimental constraints, not proven optimal allocations. All accounts retain the existing independent drawdown halt, costs and next-open timing. The Markdown and private HTML reports compare percent return, SPY and cash references, drawdown, risk ratio and consistency. Different start dates and proportional costs limit capital-size conclusions; decisions may legitimately coincide. No credentials or paper histories are published, and no real trades are made.

## Public market intelligence — first release

The research-only module tracks recent SEC filing metadata (ownership, material announcements and significant ownership filings), parses bounded Form 4 non-derivative transactions, records public reporting-owner roles, and distinguishes disclosure from transaction dates, purchases from grants, and amendments from original filings. It does not infer undisclosed relationships or assign joint holdings to individual owners. SEC_USER_AGENT is required. Federal contracts and grants are collected through USAspending with bounded pagination; legal-name matches are candidates pending UEI verification, and cumulative award totals and outlays are distinct. The private market_intelligence.json ledger retains first-seen timestamps and prior award observations. After observation, aligned daily bars can measure 1/5/30/90-session excess returns vs SPY; these are associations, not causal findings. The private dashboard reports coverage, owners, relationships, transactions, awards and observed returns. No intelligence signal can change the four primary portfolios.

Limitations: the initial scope is the eight existing individual stocks. Institutional 13F position parsing, verified supplier/subsidiary graphs, public statement attribution, independent influence ranking, abnormal-flow detection, downstream opportunity discovery and experimental trading strategies are not implemented in this release. Source authentication and live coverage have not been validated. No private financial records are accessed.
