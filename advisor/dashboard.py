"""Standalone private HTML report without external resources."""
from html import escape
from . import engine as e, capital

def render(state,context=None):
    a=state['account']; value=e.equity(a)
    esc=lambda x:escape(str(x),quote=True)
    hist=[(x['date'],x['equity'],x['benchmark']) for x in state['events'] if x['kind'] in ('settlement','decision')]
    by_date={x[0]:x for x in hist}; hist=list(by_date.values())
    if not hist: hist=[(state['last_date'],value,state['benchmark'])]
    lo=min([e.START]+[min(x[1],x[2]) for x in hist]); hi=max([e.START]+[max(x[1],x[2]) for x in hist])
    span=max(hi-lo,1.)
    def points(index):
        return ' '.join(f'{42+720*i/max(len(hist)-1,1):.2f},{210-175*(x[index]-lo)/span:.2f}' for i,x in enumerate(hist))
    def table(headers,rows):
        return '<table><thead><tr>'+''.join('<th>'+esc(h)+'</th>' for h in headers)+'</tr></thead><tbody>'+''.join(
            '<tr>'+''.join('<td>'+esc(v)+'</td>' for v in row)+'</tr>' for row in rows)+'</tbody></table>'
    exp=table(['Policy','Balance (USD)','Sessions','Drawdown'],[(k,f'{e.equity(x["account"]):.2f}',x['sessions'],f'{x["account"]["max_drawdown"]:.2%}') for k,x in state.get('experiments',{}).items()])
    ranks=table(['Strategy','Train','Validation','Holdout'],[(x['name'],f'{x["training"]["return"]:+.2%}',f'{x["validation"]["return"]:+.2%}',f'{x["holdout"]["return"]:+.2%}' if 'holdout' in x else 'n/a') for x in state['research'][-1]['candidates']])
    trades=table(['Date','Side','Symbol','Notional (USD)','Cost (USD)'],[(x['date'],f['side'],f['symbol'],f'{f["notional"]:.4f}',f'{f["cost"]:.4f}') for x in state['events'][-60:] for f in x.get('fills',[])])
    days=table(['Session','Balance (USD)','Daily P/L (USD)','SPY (USD)'],[(x[0],f'{x[1]:.4f}',f'{x[1]-(hist[i-1][1] if i else e.START):+.4f}',f'{x[2]:.4f}') for i,x in enumerate(hist) if i>=len(hist)-30])
    sources=table(['Source','Status','Collected'],[(k,v.get('status'),v.get('collected_at')) for k,v in (context or {}).items() if isinstance(v,dict)])
    market=state.get('market_regime',{})
    v3=state.get('v3',{})
    v3rows=table(['Hypothesis','Balance (USD)','Forward observations','Drawdown'],[(k,f'{e.equity(x["account"]):.2f}',sum(r['observed'] for r in x['returns']),f'{x["account"]["max_drawdown"]:.2%}') for k,x in v3.get('accounts',{}).items()])
    positions=table(['Asset','Synthetic notional (USD)'],[(k,f'{v:.4f}') for k,v in a.get('positions',{}).items()])
    tiers=table(capital.HEADERS, capital.table_rows(state))
    specialist=table(['Research specialist','Status'],[(k,v.get('status','metadata only')) for k,v in (context or {}).get('analysts',{}).items()])
    intel=(context or {}).get('market_intelligence',{})
    influence=table(['Person ID','Company','Disclosed role','Published'],[(x['person'],x['symbol'],x['role'],x['published_at']) for x in intel.get('relationships',[])[-100:]])
    people=table(['Reporting owner','SEC ID'],[(x['name'],x['id']) for x in intel.get('people',[])[-100:]])
    flows=table(['Company','Transaction date','Disclosure date','Type','Reported USD','Amendment'],[(x['symbol'],x['date'],x['published_at'],x['kind'],x['notional_usd'],x['amendment']) for x in intel.get('capital_events',[])[-100:]])
    awards=table(['Candidate ticker','Recipient','Agency','Award total USD','Cumulative outlays USD'],[(x['symbol_candidate'],x['recipient'],x['agency'],x['award_amount_usd'],x['total_outlays_usd']) for x in intel.get('government_award_observations',[])[-100:]])
    impact=table(['Ticker','Sessions','Baseline','End','Excess vs SPY'],[(x['symbol'],x['sessions'],x['baseline'],x['end'],f"{x['excess_return']:+.2%}") for x in intel.get('impact_observations',[])[-100:]])
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Financial Advisor</title>
<style>body{{font:15px system-ui,sans-serif;max-width:1100px;margin:32px auto;padding:0 18px;color:#182432;background:#f7f8fa}}h1,h2{{margin:20px 0 10px}}.cards{{display:flex;flex-wrap:wrap;gap:12px}}.card{{background:white;border:1px solid #dbe1e8;padding:16px;flex:1;min-width:120px}}.card b{{display:block;font-size:24px}}table{{width:100%;border-collapse:collapse;background:white;margin-bottom:24px}}th,td{{padding:9px;text-align:left;border-bottom:1px solid #dbe1e8;overflow-wrap:anywhere}}th{{background:#e9eef4}}svg{{width:100%;background:white;border:1px solid #dbe1e8}}</style></head>
<body><h1>Financial Advisor</h1><p>Private simulated portfolio · {esc(state['last_date'])} · No real orders</p>
<div class="cards"><div class="card">Balance (USD)<b>{value:.2f}</b></div><div class="card">Total P/L (USD)<b>{value-e.START:+.2f}</b></div><div class="card">SPY (USD)<b>{state['benchmark']:.2f}</b></div><div class="card">Drawdown<b>{a['max_drawdown']:.2%}</b></div></div>
<p>Risk halt: {esc(a['halted'])} · Policy: {esc(state.get('primary_policy','adaptive'))} · Market: {esc(market.get('trend','unknown'))} / {esc(market.get('volatility','unknown'))}</p>
<h2>Portfolio growth (USD)</h2><svg viewBox="0 0 800 250" role="img" aria-label="Portfolio and benchmark equity history"><path d="M42 20V210H770" fill="none" stroke="#8d99a8"/>
<text x="45" y="17" font-size="12">{hi:.2f}</text><text x="45" y="228" font-size="12">{lo:.2f}</text>
<polyline points="{points(1)}" fill="none" stroke="#176a84" stroke-width="2.5"/><polyline points="{points(2)}" fill="none" stroke="#8b5d25" stroke-width="2.5"/>
<text x="200" y="242" font-size="12" fill="#176a84">Portfolio</text><text x="320" y="242" font-size="12" fill="#8b5d25">SPY</text></svg>
<p>{esc(hist[0][0])} to {esc(hist[-1][0])}</p><h2>Recent sessions</h2>{days}<h2>Independent capital tiers</h2>{tiers}<p>{esc(capital.NOTE)}</p><h2>Competing forward accounts</h2>{exp}<h2>Strategy results</h2>{ranks}<h2>Recent simulated fills</h2>{trades}<h2>V3 experimental accounts</h2><p>Promoted policy: {esc(v3.get('active') or 'V2')}</p>{v3rows}<h2>Diversified holdings</h2>{positions}<h2>Specialist research</h2>{specialist}<h2>Public filing intelligence</h2><p>Status: {esc(intel.get('status','not collected'))} · {esc(intel.get('filing_count',0))} retained filings · Research only</p><h3>Reporting owners</h3>{people}<h3>Disclosed relationships</h3>{influence}<h3>Reported capital transactions</h3>{flows}<p>Transactions are not necessarily purchases or sales, amendments are not additive, and disclosure dates differ from transaction dates.</p><h3>Federal award observations</h3>{awards}<p>Recipient name matches require identity verification. Totals and outlays are not new cash transfers.</p><h3>Forward filing impact</h3>{impact}<p>Association only, not causation or a validated trading signal.</p><h2>Research coverage</h2>{sources}
<p>Research only. Historical and overlapping holdout results do not establish future performance. No executable quotes or real orders.</p></body></html>"""
