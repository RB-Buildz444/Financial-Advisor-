# Financial Advisor — V12 paper research

## Offline replay

The [offline study](study/README.md) compares drawdown stops, candidate pools and trading frequency on a locally supplied snapshot. Run it separately from the scheduled paper advisor. Keep prices and outputs private.

## Private news checks

The private runner checks Alpaca news for the fixed 20 symbols every four hours, including weekends. Each check reads headline metadata and writes only the private news checkpoint. The Actions summary lists recent keyword matches for earnings, legal, company and economic events. These labels are for review only. The checks have no authority to place orders or alter the simulation. Company-specific news can miss broader events, and scheduled jobs or feeds can be delayed.

Each request picks up from the last saved window with a 30-minute overlap. Article IDs and headline or ticker changes separate new and revised stories from repeats. New data comes first, with up to four pages of 50 items plus up to four pages from one unfinished older window. Malformed records and unfinished pages leave coverage partial. A failed live request keeps its prior boundary. The rolling checkpoint retains seven days. Longer gaps are flagged when they expire. The initial scan requests about two days.

The daily report still uses up to 200 articles from the last 48 hours for its existing research. A separate dashboard table lists up to 15 recent keyword matches over four days. The dashboard is a snapshot. For the most recent check, use the private Actions summary. Daily and news-only jobs share a lock. The daily runner also retains the existing seven-day literature cache to avoid repeating successful searches.

## Daily paper review

The private runner checks for a new NYSE session once per weekday after 9 p.m. Eastern. The exchange calendar and the saved checkpoint suppress duplicate settlements. Automatic operation needs an initialized private ledger, a pinned commit and ADVISOR_ENABLED. Manual preflight and research remain separate. See [private setup](deploy/SETUP.md).

The report identifies cash as the fallback when no rule meets the gates. It distinguishes an empty entry signal and a drawdown halt. A separate $100 observation account follows the fixed 34/40 trend rule with the existing costs and exposure limits. It records the first target when installed, never fills a signal before it was seen and counts missed sessions. It cannot enter the selection pool or promote itself. SPY is the frictionless comparison for this account.

Optional historical diagnostics use a separate adjusted daily feed and a fixed contemporary universe. Each crisis test carries the account into the next 126 sessions, including transaction costs and any risk halt. Reports require all 20 series, complete exchange dates and warmup. Results are descriptive and subject to selection bias. No replay can alter the price feed, validation gates or balances. The older V3 history line describes the shorter live price window only.

Without a FRED API key, the daily report tries public FRED data and the BLS and BEA calendars. Missing observations can fall back to labeled source-agency readings from BLS, Treasury and the New York Fed. These values may reflect revisions and cannot serve as historical vintages. When a BLS calendar feed is missing, the report labels the dated 2027 CPI and employment schedules and stops at their published horizon. The authenticated FRED preflight still reports whether a key is configured. The private dashboard counts deferred filings, failed institutional checks and supplemental court searches separately.

V12 adds paired signal tests to the private daily run. Research-only mode reads the last comparison without settling accounts. The four existing portfolios keep their balances, strategy selection and risk rules. Their pending decisions now include a counterargument, concentration, recent volatility, drawdown and a hypothetical 10% market drop. Each new settlement records the account return and its difference from SPY. These are account outcomes, including any previous holding's overnight move.

## What the test measures

The private dashboard section **Do these signals help?** compares a fixed full strategy with versions that each omit one family. Positive differences favor including the signal. The technical-only version omits all six. Cash and 80%-target SPY use the same observation dates. Each policy has independent $100 synthetic accounts at both 0.15% and 0.30% per dollar traded. None may place orders, change the four portfolios or promote itself.

| Family | Evidence | Fixed adjustment to 20-session momentum |
|---|---|---|
| Legal | Recent adverse legal or recall topic and issuer title match | −1 percentage point |
| Insider | Eligible single-owner purchase or sale disclosure | +2 or −2 points |
| Institutional | Reported share increase or decrease with unique issuer-name match | +1 or −1 point |
| Relationship | Legal event propagated along an already published, reviewed business link | −0.5 points |
| Filing | Material filing metadata | −0.5 points |
| Statement | Reviewed public statement | −0.5 points |

These experimental weights test specific hypotheses. A negative adjustment tests a precautionary response. It does not establish liability, sentiment or predicted loss. The direct legal and indirect relationship tests share the same underlying event. Omitting one leaves the other intact. Repeated reports have one vote per symbol and family. Opposing votes within a family cancel. Missing, future and older-than-seven-day inputs abstain. Legal backfills only enter descriptive studies. The V4 shortlists, SEC coverage, delayed holdings, changing company identities and available reviewed evidence limit coverage. An absent signal or unchanged target cannot demonstrate value.

The strategy ranks the eight covered stocks above their 60-session average with positive adjusted momentum. It selects up to four with a 20% individual and 35% sector limit, scales down volatile holdings, halves maximum exposure in bear or high-volatility conditions and holds cash during the V6 crash regime. Each account retains the permanent 20% drawdown halt. The SPY control is a reference with different concentration. The first available session opening after observation is used, then the position closes that day. Missed decisions are never reconstructed. These daily synthetic round trips can be expensive and differ from the multi-day primary rules.

## Reading the results

The first 126 settled observations select a policy by its lower score across both cost settings. The score subtracts maximum close-to-close drawdown and a quarter of annualized volatility from total net return. The next 21 observations form a gap. The following 126 are a fixed holdout, reported only as a completed block. The full strategy and comparisons continue recording daily outcomes afterward. The journal is visible, so keep specifications frozen and use a new experiment for revisions. Volatility assumes 252 observations per year. Sparse runs reduce comparability.

A signal earns further review only with at least 30 changed targets in the holdout, no paired halt, positive average differences in both halves and a positive lower block-bootstrap estimate under both cost assumptions. Estimates are exploratory and sensitive to repeated events, selection and market conditions. No approval or trading action follows.

Historical tables use separate, disjoint windows per issuer, topic and horizon. They compare 1, 5, 21 and 63 session moves against SPY and an available sector fund. Legal archive studies use publication dates and can contain retrospective matches. Family studies use the first frozen observation of each distinct signal. Both are descriptive. They cannot establish causality or enter strategy selection.

## Private operation

The separate runner reads only data from the public v10-research branch's research-v11 monthly checkpoints. Source code remains pinned independently. For local use, run `python -m advisor.run --legal-archive /path/to/research-v11` with privately configured credentials. Missing archive coverage is labeled. Reviewed links and statements come from the existing private reviewed_public_evidence.json. No event is invented to fill a gap.

Keep output/v12_research.json and output/v12_started.json together. A missing ledger after initialization, incompatible feed, damaged checksum or checkpoint outside available history requires restoring valid private state. The existing private preflight still tests data providers. Unit tests use synthetic prices and mocked requests. A passing suite does not verify live authentication.

Earlier research releases are documented in [V7](V7.md), [V8](V8.md), [V9](V9.md), [V10](V10.md), [V10.1](V10.1.md), [V10.2](V10.2.md), [V10.3](V10.3.md), [V11](V11.md) and [V11.1–7](V11.1-7.md). V11.9.1 adds source budgets, cooldowns, case timelines and durable descriptive studies. The original V10 validation restrictions remain in place.

## Earlier releases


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


### Expanded public market intelligence

The research dashboard and private market_intelligence.json ledger now include descriptive reporting-owner influence rankings (minimum ten distinct five-session observations), unusual same-owner/issuer transaction sizes (minimum five prior comparable disclosures), shared company roles, and unverified headline mentions. SEC Form 13F collection initially covers Berkshire Hathaway and Bridgewater Associates, compares consecutive quarters by reported CUSIP and share count, excludes options and refuses comparisons with known amendments. Share changes are not actual money transfers, may reflect corporate actions, and are not current positions. The official Federal Reserve publication feeds, FRED economic release dates, and SEC 8-K material-event codes provide policy and scheduled-event context. Bounded SEC 8-K text analysis discovers potential company connections outside the watchlist; company names and relationship terms appearing together are candidates, not proof of supply agreements.

For confirmed economic relationship and statement research, optionally supply a private output/reviewed_public_evidence.json object with relationships, statements and upcoming arrays. Each entry requires reviewed=true, evidence text, an HTTPS source_url and an ISO-8601 published_at timestamp with timezone. Relationships additionally need from_symbol, to_symbol and kind (supplier, customer, subsidiary, joint_venture or business_partner). Statements need person (SEC reporting-owner ID) and symbol; upcoming events need event_at. These inputs are human-reviewed, not independently verified by the program. The engine traverses up to two reviewed economic links and pairs reviewed statements with later same-owner/issuer disclosures without inferring intent. Upcoming earnings and other non-FRED dates require reviewed inputs.

A separate $100 insider-purchase paper account and $100 exposure-matched SPY control test a bounded five-session hypothesis on completed daily cycles, with existing synthetic costs and risk controls. They do not change or promote strategies into the four primary portfolios. Reports retain observations and disclose source availability; no claim of profitability or causal influence is made. The private workflow template now persists the intelligence ledger across runs; an existing separate private runner must adopt the updated workflow and audited source pin. SEC and FRED configuration, market-data credentials, actual provider coverage, and live research runs still need verification. No private financial records, personal surveillance, or real trading.

Sources: https://www.sec.gov/data-research/sec-markets-data/form-13f-data-sets ; https://www.federalreserve.gov/feeds/feeds.htm ; https://fred.stlouisfed.org/docs/api/fred/release_dates.html .

## V4 autonomous market intelligence — research layer

V4 adds bounded SEC issuer-directory discovery, five additional tracked institutional managers, evidence-family research prioritization (conflicts penalized), official and reviewed event aggregation, forward five-session excess-return hypothesis journaling and descriptive signal statistics, sector/concentration/correlation diagnostics, and a dashboard command center. All four primary portfolios and existing trials retain their original execution and risk rules. No automatic universe migration or new trades from these signals. Exact unique issuer name matches are research candidates, not verified security identities. Corporate relationship candidates and award identity matches remain unverified. Capital flow hypotheses are not cash-flow forecasts, statistical proof, or causal estimates; new symbols require independently licensed price coverage before forward evaluation. Earnings and policy schedules beyond existing official feeds still require reviewed inputs; sector diagnostics are not ETF look-through or hard risk limits. No LLM agents or live provider verification. Run `python -m advisor.run --check-sources` privately to probe providers without writing state. The updated private template defaults to preflight and has an explicit activation variable; public CI must pass on the pinned SHA before activation. No private workflow is launched by this change.

V4 follow-up scans retrieve recent SEC filing metadata for up to five newly discovered issuers per scan (no automatic trades), report financial context where existing facts are available, and surface overlapping holdings across accounts. Selected public-disclosure caches are retained only in the private state repository to reduce repeat API calls; market-data caches are excluded from this persistence. Manager identifiers are pinned to the actual reporting entities (including BlackRock CIK 2012383, D. E. Shaw CIK 1009207 and Vanguard Capital Management CIK 2100119), not claims to cover every affiliated fund. Source coverage remains unverified live.

## V5 operational readiness
Private operations.json tracks mode, stage, failure type and last successful daily/research heartbeat without logging secrets. Source health labels stale/future timestamps and unavailable sources. The dashboard shows these diagnostics plus a descriptive learning review that collapses overlapping forward windows and requires at least 30 disjoint windows with positive mean in both halves before further review; it never authorizes trades. Existing V3 promotion and portfolio rules remain intact.
The read-only --check-sources command now exits nonzero when required providers are not healthy (FRED may be unconfigured). The separate private runner persists the atomic portfolio checkpoint and operational status even if later research fails, when the runner and GitHub storage remain available. A subsequent run resumes from the existing checkpoint without duplicate fills; never reset state. Network retries remain bounded in the existing collectors. No guarantee of recovery after runner termination or inaccessible remote storage.
Offline historical diagnostics: python -m advisor.v5 aligned-history.json. Supply lawfully obtained aligned OHLCV for the fixed universe, including historical warm-up. Nonoverlapping 63-session windows are labeled ex post by benchmark return (bull >=10%, bear <=-10%, otherwise sideways), with doubled modeled costs and the existing crisis replay. Missing coverage is not a passing test; the offline tool cannot verify vendor completeness or point-in-time universe membership. No historical real-data runs were performed for this release.
Private activation is still opt-in. See deploy/SETUP.md. Public tests use synthetic fixtures only.

## V6 — continuous strategy optimization (isolated research)
Run `python -m advisor.v6 aligned-history.json --output report.json` on lawfully obtained complete, calendar-aligned adjusted daily OHLCV for the fixed universe. Optional `--second-source independently-sourced-history.json` compares adjacent adjusted returns for shared symbols/dates and flags discrepancies over 0.5 percentage points. The tool does not obtain a license, correct survivorship bias, or certify source independence. Historical runs compare six fixed policies across $100, $500, $1,000, and $5,000 with base, double, and wide-spread/slippage proxy costs (0.15%, 0.30%, 0.45% each traded dollar). No resets, deposits, or retrospective rule selection. Unrestricted SPY and cash are explicit references; 80%-target SPY has the existing permanent circuit breaker. Regimes use trailing data only; labels and thresholds are hypotheses, not forecasts. Banded policies skip small whole-portfolio adjustments at the open but never suppress exits or target-limit corrections; new/removed holdings trigger full rebalancing. Minimum target sizing is modeled, not a broker fill minimum. Cost scenarios are sensitivity assumptions, not observed spreads. Adaptive exposure scales with benchmark volatility and switches among predetermined strategy families. Per-exit average-cost accounting compares realized net P/L with a hindsight SPY alternative; these are descriptive, not causal. The report includes compounding, costs, turnover, risk, and cash sessions. Fixed-universe historical data still has selection bias.
Daily private runs (when explicitly activated) also maintain a separate v6_research.json with four adaptive capital tiers and five $100 comparison policies. Signals are frozen at the last observed close; missed sessions do not create retroactive signals. A research policy may be retired after at least 126 paired observed sessions and negative relative performance in both halves, reviewed every 63 observations; no primary promotion or authorization. Existing primary and V3 accounts remain untouched. Private runner template persists the V6 ledger, including failure recovery when possible; existing separate private deployments must adopt the new template and reviewed pin. Research-only mode does not advance V6. No private workflow is activated.

Use `--etf-only` to rerun the same rules on the twelve existing ETFs, omitting the eight selected individual stocks. This is a universe-sensitivity check, not a survivorship-free point-in-time backtest. V6 also proposes bounded research hypotheses after unfavorable exit comparisons, high cumulative modeled costs or drawdown halts; they remain unvalidated and have no execution authority.
