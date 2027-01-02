# Offline paper replay

This optional study reads a frozen local ZIP. It writes to a private work directory and has no brokerage calls or deployment step. The scheduled advisor does not import the study. Its existing stop, ranking, execution, and state formats stay in place.

## Run

Use Python 3.12 on Linux. The expanded search uses g++ with C++17 and NumPy. The base study needs Python dateutil and timezone data. From the repository root run

```sh
python3 -m pip install -r study/requirements.txt
python3 reproduce.py /private/input.zip --hashes /private/input.sha256.json --work /private/replay --workers 3 --turnover
```

Use `--base-only` to run just the original pool. Omit `--turnover` to skip the follow-up cost and timing comparisons. Run the same command again to reuse completed weeks, accounts and continuous checkpoints. Choose a new work directory if the code or ZIP changes. The full search needs about 2 GB of free disk space. Keep all price data, optional hash manifests, caches, logs and results outside the repository.

The input contains one chart response called `raw/yahoo_SYMBOL.json` per symbol from `advisor/data.py`. The required fields are the ticker, timestamps, daily OHLC, volume and adjusted close. The reader checks alignment against the US trading calendar from 2005 through 2026, normalizes OHLC to adjusted close and rejects invalid values. A private JSON object mapping symbols to SHA-256 hex digests can be supplied with `--hashes`. Without it, the first run accepts the local snapshot after structural checks. Later runs require the same ZIP digest. The runner never imports code from an input archive. An optional `results/metrics.json` from the baseline study enables additional reference checks.

## Comparison design

- The first decision uses 499 completed sessions. A rolling 1,100-calendar-day history ends at each decision close. Settlement uses the following open.
- A preserves the original permanent halt. The fixed control uses a direct equity comparison at 20%. B also waits 126 complete trading sessions after liquidation, resets only the trigger peak and computes a fresh target at the final waiting close. The first possible fill occurs at the next open. C disables only the primary halt. Lifetime peak and drawdown continue through restarts.
- Weekly selection retains the original 43 fixed and 24 generated rules. The wider pool adds 19,933 distinct settings with seed 20270101. The 252-session training period precedes 63 sessions for selection and 63 diagnostic sessions. The C++ training implementation is checked against Python on three full weeks and against the original candidates and expanded finalists at each ranking date. Python keeps the shortlist, scoring gates and validation logic.
- The offline projection runs the decision-relevant parts of the primary cycle, including shadow accounts. It skips observer-only work and applies the v3 forward gates before the historical gates. Paired primary accounts share the same pre-stop targets. Separate B and C replays check whether feeding the stop back into selection changes those targets.
- Cash, capped SPY under each stop, frictionless SPY, changed execution costs and delayed gap exits provide comparisons. Fresh annual and three-year accounts are never spliced. Overlapping periods are dependent.
- The turnover study compares the original shortlist with one that also requires positive training and validation returns and scores at twice the modeled cost. Qualifying finalists rank by the lower of the two validation scores. Both selectors use the regular 0.15% per-side execution cost for the main comparison. The stress check changes selection only.
- Daily accepts each signal. Weekly accepts risky targets on the first decision of each ISO week. Confirm also accepts midweek targets that repeat on two consecutive closes. Cash and stop exits apply daily. Trims remain possible on waiting days. The timing study holds the selector's pre-stop target sequence fixed. These retrospective variants are exploratory.

## Outputs

The `report` directory contains account, paired-start, window and halt summaries, equity series and a trial index. The turnover outputs include matched daily and weekly checks. Return and drawdown fields are fractions. Each weekly trial block in `trials` is gzip-compressed with 20,000 rows of nine little-endian float64 values in this order.

1. Strategy kind from 0 to 4 in the order cash, benchmark, momentum, reversion, trend
2. Lookback
3. Trend window
4. Threshold
5. Return
6. Drawdown
7. Fill count
8. Score
9. Costs

Run `python3 -m unittest discover -s tests -v` for regression tests. Tests use synthetic prices. The replay cannot change the deployment pin or promote a strategy.
