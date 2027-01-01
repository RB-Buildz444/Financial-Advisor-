"""Private operational diagnostics and offline research. Never authorizes trades."""
import json
import math
from datetime import date, datetime, timezone
from pathlib import Path
from statistics import mean
from . import context, v3, engine, data

REQUIRED = ("market_bars", "news", "sec", "government_awards", "federal_reserve")
SOURCE_AGES = {"news": 1800, "intraday": 600, "fundamentals": 43200,
               "macro": 43200, "literature": 604800}

def readiness(probes):
    missing = [k for k in REQUIRED if probes.get(k) != "ok"]
    if probes.get("fred") not in ("ok", "not_configured"):
        missing.append("fred")
    return {"ready": not missing, "blocking_sources": missing,
            "sources": probes, "note": "Live read-only preflight; not evidence of profitability."}

def source_health(snapshot, now):
    rows = {}
    for key, limit in SOURCE_AGES.items():
        row = snapshot.get(key, {})
        status = row.get("status", "not_collected")
        age = None
        if status in ("ok", "partial"):
            try:
                age = (now - datetime.fromisoformat(row["collected_at"])).total_seconds()
                if age < 0 or age >= limit:
                    status = "stale"
            except (ValueError, KeyError, TypeError):
                status = "invalid_timestamp"
        rows[key] = {"status": status, "age_seconds": age}
    news = snapshot.get('news', {}).get('data', {})
    if 'watch' in news:
        rows['news'].update({k: news['watch'][k] for k in (
            'new','revised','pending','invalid','expired','last_complete')})
        rows['news']['daily_list_limited'] = news['truncated']
        rows['news']['keyword_matches_shown'] = len(news['highlights'])
    for key in ('public_filings', 'institutional_holdings', 'economic_calendar'):
        src = snapshot.get(key, {})
        details = src.get('data', {})
        rows[key] = dict(status=src.get('status','not_collected'),
                         failures=len(details.get('failed_symbols', details.get('failures', details.get('failed',[])))))
    backups = snapshot.get('economic_calendar', {}).get('data', {}).get('backup', [])
    if backups:
        rows['economic_calendar']['saved_BLS_schedule'] = ', '.join(backups)
    filings = snapshot.get('public_filings', {}).get('data', {})
    rows['public_filings']['deferred'] = filings.get('deferred_xml',0)
    rows['public_filings']['unavailable'] = sum(
        f.get('detail_status')=='unavailable' for f in filings.get('filings',[]))
    rows['macro']['source'] = snapshot.get('macro',{}).get('data',{}).get('source')
    intel = snapshot.get("market_intelligence", {})
    if "court_review" in snapshot:
        review = snapshot["court_review"]
        rows["courtlistener"] = {"status": "stale" if review["stale"] else
                                 "partial" if review["pending_extras"] else "ok",
                                 "checked_at": review["last_cycle"], "stale_issuers":len(review["stale"]),
                                 "pending_extras":review["pending_extras"]}
    rows["market_intelligence"] = {"status": intel.get("status", "not_collected")}
    for key in ("directory_status", "followup_status"):
        rows[key] = {"status": snapshot.get("v4", {}).get(key, "not_collected")}
    return rows

def health(output, mode, stage, status, now=None, snapshot=None, error=None):
    """Persist only safe operational metadata, never credentials or exception text."""
    now = now or datetime.now(timezone.utc)
    path = output / "operations.json"
    previous = {}
    if path.exists():
        try:
            previous = json.loads(path.read_text())
        except (OSError, ValueError):
            previous = {}
    previous = previous if isinstance(previous, dict) else {}
    # Keep last successful daily / research heartbeat distinct.
    last_success = dict(previous.get("last_success", {}))
    if status == "completed":
        last_success[mode] = now.isoformat()
    row = {"schema": 1, "mode": mode, "stage": stage, "status": status,
           "updated_at": now.isoformat(), "last_success": last_success,
           "sources": source_health(snapshot, now) if snapshot is not None else {},
           "error_type": type(error).__name__ if error else None}
    context.atomic_json(path, row)
    return row

def read_state(output):
    """Never silently initialize after evidence of prior portfolio activity."""
    path = output / "state.json"
    if not path.exists():
        if any((output / name).exists() for name in ("latest.md", "dashboard.html")):
            raise RuntimeError("Missing state; restore the private checkpoint")
        return None
    state = json.loads(path.read_text())
    if not isinstance(state, dict) or state.get("schema") != 1 or "account" not in state:
        raise ValueError("Invalid checkpoint; restore the private checkpoint")
    if "v3" in state:
        v3.verify_journal(state["v3"])
    return state

def signal_review(ledger):
    """Conservative, descriptive review; no promotion or execution authority."""
    by = {}
    for h in ledger.get("hypotheses", {}).values():
        outcome = h.get("outcome")
        if not outcome:
            continue
        try:
            start = date.fromisoformat(outcome["baseline"])
            end = date.fromisoformat(outcome["end"])
            value = float(outcome["excess"])
            if start >= end or not math.isfinite(value):
                continue
        except (ValueError, TypeError, KeyError):
            continue
        for family in set(h.get("families", [])):
            by.setdefault(family, []).append((start, end, value))
    rows = []
    for family, observations in sorted(by.items()):
        # Average same-window observations, then retain only disjoint windows.
        groups = {}
        for start, end, value in observations:
            groups.setdefault((start, end), []).append(value)
        chosen = []
        last = date.min
        for (start, end), values in sorted(groups.items(), key=lambda x: (x[0][1], x[0][0])):
            if start > last:
                chosen.append(mean(values))
                last = end
        n = len(chosen)
        split = n // 2
        persistent = n >= 30 and mean(chosen[:split]) > 0 and mean(chosen[split:]) > 0
        rows.append({"family": family, "independent_windows": n,
                     "mean_excess": mean(chosen) if chosen else None,
                     "positive_fraction": sum(v > 0 for v in chosen) / n if n else None,
                     "status": "further_review_only" if persistent else "insufficient_or_inconsistent",
                     "trade_authorized": False})
    return rows

def historical(history, window=63):
    """Fixed nonoverlapping diagnostic windows, classified after the fact."""
    if not isinstance(window, int) or window < 21:
        raise ValueError("Window must be at least 21 sessions")
    if set(history) != set(data.SYMBOLS):
        raise ValueError("Provide the full fixed research universe")
    dates = [r["date"] for r in history[engine.BENCHMARK]]
    if dates != sorted(set(dates)) or any(date.fromisoformat(d).isoformat() != d for d in dates):
        raise ValueError("Invalid session order")
    for bars in history.values():
        if [r["date"] for r in bars] != dates:
            raise ValueError("Unaligned sessions")
        for r in bars:
            if not all(math.isfinite(r[k]) and r[k] > 0 for k in ("o","h","l","c","v")):
                raise ValueError("Invalid OHLCV")
            if r["l"] > min(r["o"],r["c"]) or r["h"] < max(r["o"],r["c"]):
                raise ValueError("Invalid OHLC range")
    names = ("momentum_lowvol", "risk_balanced", "control_spy")
    b = history[engine.BENCHMARK]
    windows = []
    for start in range(126, len(dates)-window+1, window):
        stop = start + window
        change = b[stop-1]["c"] / b[start-1]["c"] - 1
        regime = "bull" if change >= .10 else "bear" if change <= -.10 else "sideways"
        windows.append({"first": dates[start], "last": dates[stop-1], "regime": regime,
                        "benchmark_return": change,
                        "results": {n: v3.replay(n, history, start, stop, engine.COST*2) for n in names}})
    return {"status": "diagnostic_only" if windows else "insufficient_history",
            "regimes": {k: sum(r["regime"] == k for r in windows) for k in ("bull","bear","sideways")},
            "windows": windows, "crises": v3.crisis_replay(history),
            "limitations": "Ex-post labels, supplied universe and adjusted prices; not proof of profit or promotion."}

def main():
    import argparse
    p = argparse.ArgumentParser()
    p.add_argument("history", type=Path)
    args = p.parse_args()
    print(json.dumps(historical(json.loads(args.history.read_text())), indent=2, allow_nan=False))

if __name__ == "__main__":
    main()
