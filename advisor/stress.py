"""Isolated historical diagnostics. Never modify the paper ledger or model selection."""
import json
import math
import sys
from pathlib import Path
from . import context, data, engine as e, monitor, v3

RECOVERY = 126
WARMUP = 126
VERSION = 1


def evaluate(history, start, stop):
    """Carry positions, costs and drawdown halts through the following six months."""
    if start < WARMUP or stop <= start or stop+RECOVERY > len(history[e.BENCHMARK]):
        raise ValueError('Incomplete crash or follow-up window')
    index = e.build_index(history)
    accounts = {name:e.account() for name in ('trend_34_40','spy_control')}
    result = {}
    for i in range(start, stop+RECOVERY):
        target = e.target(monitor.TREND, history, i-1, index=index)
        for name, account in accounts.items():
            e.step(account, history, i, target if name=='trend_34_40' else e.BENCHMARK)
        if i == stop-1:
            result['crash'] = {k:v3.metrics(a) for k,a in accounts.items()}
    result['combined'] = {k:v3.metrics(a) for k,a in accounts.items()}
    result['follow_up'] = {k:(1+row['return'])/(1+result['crash'][k]['return'])-1
                           for k,row in result['combined'].items()}
    bars = history[e.BENCHMARK]
    result.update(first=bars[start]['date'], last=bars[stop-1]['date'],
                  through=bars[stop+RECOVERY-1]['date'], sessions=int(stop-start))
    return result


def replay(frame, sessions, first, last):
    import pandas as pd
    frame = frame.copy()
    frame.index = pd.to_datetime(frame.index).tz_localize(None).normalize()
    if not frame.index.is_unique:
        raise ValueError('Duplicate session')
    lo = sessions.searchsorted(first)
    hi = sessions.searchsorted(last, side='right')
    if lo < WARMUP or hi <= lo or hi+RECOVERY > len(sessions):
        raise ValueError('Short calendar')
    days = sessions[lo-WARMUP:hi+RECOVERY]
    frame = frame.reindex(days)
    history = {}
    for symbol in data.SYMBOLS:
        prices = frame['Open'][symbol].to_numpy(), frame['Close'][symbol].to_numpy()
        if any(not math.isfinite(v) or v <= 0 for series in prices for v in series):
            raise ValueError('Missing price for '+symbol)
        history[symbol] = [dict(date=d.date().isoformat(), o=float(o), c=float(c))
                           for d,o,c in zip(days,*prices)]
    return evaluate(history, WARMUP, WARMUP+hi-lo)


def refresh(path):
    import yfinance as yf
    old = json.loads(path.read_text()) if path.exists() else {}
    windows = old.get('windows', {}) if old.get('schema') == VERSION else {}
    if all(windows.get(k,{}).get('status')=='complete' for k,_,_ in v3.CRISES):
        return
    days = data.nyse_calendar().schedule('2007-01-01','2023-12-31').index.tz_localize(None)
    # One source and one request per ticker. Never splice this into the live price feed.
    raw = yf.download(list(data.SYMBOLS), start='2007-01-01',end='2024-01-01',
                      auto_adjust=True, progress=False, threads=False, timeout=8)
    for name, first, last in v3.CRISES:
        if windows.get(name,{}).get('status') == 'complete':
            continue
        try:
            windows[name] = dict(status='complete', **replay(raw,days,first,last))
        except (KeyError, TypeError, ValueError, IndexError):
            windows[name] = dict(status='incomplete_prices')
    complete = sum(w['status']=='complete' for w in windows.values())
    context.atomic_json(path, dict(schema=VERSION, windows=windows, source='Yahoo adjusted daily',
                                  status='complete' if complete==len(v3.CRISES) else 'partial',
                                  promotion_authorized=False))
    print(f'{complete}/{len(v3.CRISES)} complete crash and recovery windows')


def summary(report):
    lines = ['Fixed universe, adjusted daily prices. The 80% SPY control and trend test share costs and '
             'risk limits. The next 126 sessions continue from each ending balance. Selection bias is possible.']
    for name, _, _ in v3.CRISES:
        window = report.get('windows', {}).get(name, {})
        label = name.replace('_', ' ').title()
        if window.get('status') != 'complete':
            lines.append(label+' · insufficient verified coverage')
            continue
        for policy, row in window['combined'].items():
            lines.append(f"{label} · {policy} · crisis {window['crash'][policy]['return']:+.2%} "
                         f"· follow-up {window['follow_up'][policy]:+.2%} · total {row['return']:+.2%} "
                         f"· drawdown {row['drawdown']:.2%} · {'halted' if row['halted'] else 'active'}")
    return lines


if __name__ == '__main__':
    refresh(Path(sys.argv[1]))
