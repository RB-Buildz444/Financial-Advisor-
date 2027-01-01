"""Standalone private HTML report without external resources."""
from html import escape
from . import engine as e, capital, monitor, stress as crisis_tests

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
    signals = (context or {}).get('v12', {})
    paired = signals.get('tournament', {})
    section = ''
    if paired:
        stage = 'holdout' if 'holdout' in paired else 'training'
        summary = paired[stage]['base']
        rows = []
        for family, item in summary.get('ablations', {}).items():
            stress = paired[stage]['double']['ablations'][family]
            rows.append([family, item['changed_sessions'], f"{item['net_difference']:+.2%}",
                         f"{stress['net_difference']:+.2%}",
                         'Review only' if family in paired.get('review_only', []) else 'Inconclusive'])
        section = ('<h2>Do these signals help?</h2><p>Isolated paper trials · '+
                   esc(paired['settled'])+' settled · '+esc(paired['status'])+' · '+stage+
                   ' results. Differences compare the full strategy with each signal removed.</p>')
        section += table(['Signal', 'Targets changed', 'Net difference', 'Double costs', 'Assessment'], rows)
        section += table(['Strategy', 'Return', 'Drawdown', 'Annualized volatility', 'Positive sessions'],
                         [(name, f"{x['net']:+.2%}", f"{x['drawdown']:.2%}", f"{x['annual_volatility']:.2%}",
                           f"{x['positive_fraction']:.1%}") for name,x in summary.get('policies', {}).items()])
        section += '<p>Legal archive coverage · '+esc(signals['legal_shards'])+'</p>'
        section += table(['Symbol','Topic','Sessions','Disjoint windows','Mean excess vs SPY','Sector comparison'],
                         [(x['symbol'],x['topic'],x['sessions'],x['windows'],f"{x['mean_excess_spy']:+.2%}",
                           'Unavailable' if x['mean_excess_sector'] is None else
                           f"{x['sector_proxy']} {x['mean_excess_sector']:+.2%}") for x in signals['historical'] + signals['observed_studies']])
        section += '<p>Historical associations only. Event matches can be uncertain. No automatic promotion.</p>'
    news = (context or {}).get('news', {}).get('data', {})
    watch = news.get('watch', {})
    news_html = ''
    if watch:
        news_html = ('<h2>Market news</h2><p>Checked '+esc(watch['checked_at'])+
                     ' · '+esc(watch['status'])+' · Last complete check '+
                     esc(watch['last_complete'] or 'unknown')+' · '+esc(watch['new'])+
                     ' new · '+esc(watch['revised'])+' revised · '+esc(watch['pending'])+
                     ' pending windows</p>')
        if watch['status'] != 'ok':
            news_html += '<p><strong>Incomplete coverage. Saved headlines may be out of date.</strong></p>'
        news_html += '<p>Up to 15 keyword matches from the last four days. For review only.</p>'
        news_html += table(['Topic','Symbols','Headline','Updated (UTC)','First seen (UTC)'],
                           [(r['topic'],r['symbols'],r['headline'],r['updated'],r['seen'])
                            for r in news['highlights']])
    courts = (context or {}).get('court_review')
    if courts:
        section += '<h2>CourtListener coverage</h2><p>Checked as of '+esc(courts['as_of'])+'</p>'
        if courts['stale']:
            section += '<p><strong>Stale or missing searches · '+esc(', '.join(courts['stale']))+'</strong>. Cached cases may omit new filings.</p>'
        section += table(['Issuer','Priority','Coverage','Last successful check (UTC)','Latest attempt'],
                         [(x['symbol'], x['priority'], x['status'], x['last_success'] or 'None', x['check'])
                          for x in courts['companies']])
        section += '<p>Pending supplemental searches · '+esc(courts['pending_extras'])+'. Matches are unverified. ETF holdings are outside issuer coverage.</p>'
        section += table(['Priority','Issuer','Observed','Case or document','Source'],
                         [(x['priority'], x['symbol'], x['seen'], x['title'], x['url']) for x in courts['matches']])
    tiers_for_review = [('100', state)] + list(state.get('capital_tiers', {}).get('accounts', {}).items())
    challenges = table(['Account', 'Forecast', 'Counterargument', '10% market shock', '20-day volatility (annualized)'],
                       [(key, r['prediction'], r['counterargument'], f"{r['uniform_10pct_shock']:.1%}",
                         f"{r['annual_volatility_20']:.1%}") for key,item in tiers_for_review
                        if (r := (item.get('pending') or {}).get('review'))])
    replay = (context or {}).get('stress', {})
    stress_html = ('<h2>Crash and recovery diagnostics</h2>' +
                   ''.join('<p>'+esc(line)+'</p>' for line in crisis_tests.summary(replay))) if replay else ''
    ops=(context or {}).get('operations',{})
    healthrows=table(['Source','Status','Age (seconds)','Details'],[(k,v.get('status'),v.get('age_seconds'),
        ', '.join(f'{label.replace("_"," ")} {value}' for label,value in v.items()
                  if label not in ('age_seconds','status') and value is not None)) for k,v in ops.get('sources',{}).items()])
    v6data=(context or {}).get('v6',{})
    v6rows=table(['Experimental policy','Start','Balance','Return','Costs','Skipped rebalances','Drawdown','Retired'],[(r['policy'],r['start'],f"{r['balance']:.2f}",f"{r['return']:.2%}",f"{r['costs']:.2f}",r['skipped_rebalances'],f"{r['drawdown']:.2%}",r['retired']) for r in v6data.get('accounts',[])])
    v6ideas=table(['Experimental policy','Starting capital','Follow-up hypothesis','Evidence'],[(r['policy'],r['start'],h['hypothesis'],h['evidence']) for r in v6data.get('accounts',[]) for h in r.get('followup_hypotheses',[])])
    learningrows=table(['Evidence family','Nonoverlapping windows','Status'],[(r['family'],r['independent_windows'],r['status']) for r in (context or {}).get('v5_signal_review',[])])
    v4data=(context or {}).get('v4',{})
    v4op=table(['Symbol','Research priority','Evidence families','Conflicting disclosures','Outside universe'],[(r['symbol'],r['priority'],', '.join(r['families']),r['conflicting_flows'],r['outside_existing_universe']) for r in v4data.get('opportunities',[])])
    v4risk=table(['Account','Exposure','Largest holding','Flags','Correlated pairs'],[(r['account'],f"{r['exposure']:.1%}",f"{r['largest_weight']:.1%}",', '.join(r['flags']),r['correlated_pairs']) for r in v4data.get('risk',[])])
    v4calendar=table(['Date','Event','Source'],[(r['date'],r['title'],r['source_url']) for r in v4data.get('calendar',[])])
    v4shared=table(['Symbol','Accounts sharing exposure','Weights'],[(r['symbol'],r['account_count'],r['account_weights']) for r in v4data.get('shared_exposure',[])])
    v4follow=table(['Symbol','Follow-up status','Recent filings'],[(r['symbol'],r.get('followup',{}).get('status'),len(r.get('followup',{}).get('filings',[]))) for r in v4data.get('opportunities',[]) if r['outside_existing_universe']])
    v4learn=table(['Evidence family','Observations','Mean excess','Positive fraction'],[(r['family'],r['observations'],f"{r['mean_excess']:.2%}",f"{r['positive_fraction']:.1%}") for r in v4data.get('signal_history',[])])
    exp=table(['Policy','Balance (USD)','Sessions','Drawdown'],[(k,f'{e.equity(x["account"]):.2f}',x['sessions'],f'{x["account"]["max_drawdown"]:.2%}') for k,x in state.get('experiments',{}).items()])
    ranks=table(['Strategy','Train','Validation','Drawdown','Score (points)','Assessment','Holdout'],[(x['name'],f'{x["training"]["return"]:+.2%}',f'{x["validation"]["return"]:+.2%}',f'{x["validation"]["drawdown"]:.2%}', f'{100*x["validation"]["score"]:+.2f}', monitor.verdict(x), f'{x["holdout"]["return"]:+.2%}' if 'holdout' in x else 'n/a') for x in state['research'][-1]['candidates']])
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
    analytics=intel.get('analytics',{})
    ranking=table(['Reporting owner','Distinct observations','Mean absolute excess (5d)','Status'],[(r['name'],r['observations'], 'n/a' if r['mean_absolute_excess_5d'] is None else f"{r['mean_absolute_excess_5d']:.2%}",r['status']) for r in analytics.get('influence_ranking',[])[:50]])
    anomalies=table(['Company','Reported amount','Prior median','Multiple','Disclosure'],[(r['symbol'],r['notional_usd'],r['prior_median_usd'],f"{r['multiple']:.1f}",r['published_at']) for r in analytics.get('unusual_transactions',[])[:50]])
    connections=table(['Disclosed owner ID','Linked issuers','Status'],[(r['person'],', '.join(r['symbols']),r['status']) for r in analytics.get('cross_company_connections',[])[:50]])
    mentions=table(['Owner ID','Headline','Published','Source'],[(r['person'],r['headline'],r['published_at'],r.get('url')) for r in analytics.get('news_mentions',[])[:50]])
    holdings=table(['Manager','Issuer','Period','Reported shares change','Source'],[(r['manager'],r['issuer'],r['period'],r['share_change'],r['source_url']) for r in intel.get('institutional_changes',[])[:100]])
    official=table(['Official publication','Published','Source'],[(r['title'],r['published_at'],r['source_url']) for r in intel.get('official_publications',[])[-50:]])
    candidates=table(['Issuer / ticker','Origin','Status'],[(r.get('symbol') or r.get('issuer'),r.get('origin') or r.get('manager'),r['status']) for r in intel.get('opportunity_candidates',[])[:100]])
    comparisons=table(['Statement','Transaction','Status'],[(r['statement'].get('evidence'),r['transaction']['kind'],r['status']) for r in intel.get('words_vs_actions',[])[:50]])
    upcoming=table(['Event','Date','Source'],[(r.get('evidence'),r.get('event_at'),r.get('source_url')) for r in intel.get('reviewed_evidence',{}).get('upcoming',[])[:50]])
    material=table(['Ticker','Reported items','Published','Source'],[(r['symbol'],', '.join(r['items']),r['published_at'],r['source_url']) for r in intel.get('material_company_events',[])[-50:]])
    economic=table(['Scheduled economic release','Date','Source','Coverage'],[(r['title'],r['date'],r['source_url'],r.get('status','')) for r in intel.get('scheduled_economic_events',[])[:50]])
    linked=table(['Origin','Candidate ticker','Public source','Status'],[(r['from_symbol'],r['to_symbol'],r['source_url'],r['status']) for r in intel.get('corporate_link_candidates',[])[-50:]])
    event_trial=table(['Isolated paper account','Balance USD','Max drawdown','Fills'],[(k,f"{e.equity(a):.2f}",f"{a['max_drawdown']:.2%}",a['trades']) for k,a in intel.get('event_experiment',{}).get('accounts',{}).items()])
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Financial Advisor</title>
<style>body{{font:15px system-ui,sans-serif;max-width:1100px;margin:32px auto;padding:0 18px;color:#182432;background:#f7f8fa}}h1,h2{{margin:20px 0 10px}}.cards{{display:flex;flex-wrap:wrap;gap:12px}}.card{{background:white;border:1px solid #dbe1e8;padding:16px;flex:1;min-width:120px}}.card b{{display:block;font-size:24px}}table{{width:100%;border-collapse:collapse;background:white;margin-bottom:24px}}th,td{{padding:9px;text-align:left;border-bottom:1px solid #dbe1e8;overflow-wrap:anywhere}}th{{background:#e9eef4}}svg{{width:100%;background:white;border:1px solid #dbe1e8}}</style></head>
<body><h1>Financial Advisor</h1><p>Private simulated portfolio · {esc(state['last_date'])} · No real orders</p>
<div class="cards"><div class="card">Balance (USD)<b>{value:.2f}</b></div><div class="card">Total P/L (USD)<b>{value-e.START:+.2f}</b></div><div class="card">SPY (USD)<b>{state['benchmark']:.2f}</b></div><div class="card">Drawdown<b>{a['max_drawdown']:.2%}</b></div></div>
<p>Risk halt: {esc(a['halted'])} · Policy: {esc(state.get('primary_policy','adaptive'))} · Market: {esc(market.get('trend','unknown'))} / {esc(market.get('volatility','unknown'))}</p>
<h2>Next decision review</h2><p>{esc(monitor.reason(state.get('pending') or {}))}</p>{challenges}{news_html}
<h2>Isolated 34/40 trend test</h2><p>{esc(monitor.summary(state))}</p>{stress_html}{section}
<h2>Portfolio growth (USD)</h2><svg viewBox="0 0 800 250" role="img" aria-label="Portfolio and benchmark equity history"><path d="M42 20V210H770" fill="none" stroke="#8d99a8"/>
<text x="45" y="17" font-size="12">{hi:.2f}</text><text x="45" y="228" font-size="12">{lo:.2f}</text>
<polyline points="{points(1)}" fill="none" stroke="#176a84" stroke-width="2.5"/><polyline points="{points(2)}" fill="none" stroke="#8b5d25" stroke-width="2.5"/>
<text x="200" y="242" font-size="12" fill="#176a84">Portfolio</text><text x="320" y="242" font-size="12" fill="#8b5d25">SPY</text></svg>
<p>{esc(hist[0][0])} to {esc(hist[-1][0])}</p><h2>Recent sessions</h2>{days}<h2>Independent capital tiers</h2>{tiers}<p>{esc(capital.NOTE)}</p><h2>Competing forward accounts</h2>{exp}<h2>Strategy results</h2>{ranks}<h2>Recent simulated fills</h2>{trades}<h2>V3 experimental accounts</h2><p>Promoted policy: {esc(v3.get('active') or 'V2')}</p>{v3rows}<h2>Diversified holdings</h2>{positions}<h2>Specialist research</h2>{specialist}<h2>Public filing intelligence</h2><p>Status: {esc(intel.get('status','not collected'))} · {esc(intel.get('filing_count',0))} retained filings · Research only</p><h3>Reporting owners</h3>{people}<h3>Disclosed relationships</h3>{influence}<h3>Reported capital transactions</h3>{flows}<p>Transactions are not necessarily purchases or sales, amendments are not additive, and disclosure dates differ from transaction dates.</p><h3>Federal award observations</h3>{awards}<p>Recipient name matches require identity verification. Totals and outlays are not new cash transfers.</p><h3>Forward filing impact</h3>{impact}<p>Association only, not causation or a validated trading signal.</p><h3>Descriptive influence ranking</h3>{ranking}<h3>Unusual disclosed transactions</h3>{anomalies}<h3>Shared disclosed company roles</h3>{connections}<h3>Unverified headline mentions</h3>{mentions}<h3>Institutional share changes</h3>{holdings}<p>Quarterly disclosed holdings are delayed and are not actual cash transfers.</p><h3>Official Federal Reserve publications</h3>{official}<h3>Official material company filings</h3>{material}<h3>Economic release calendar</h3>{economic}<h3>Official-document connection candidates</h3>{linked}<h3>Research candidates</h3>{candidates}<h3>Reviewed statements and subsequent disclosed actions</h3>{comparisons}<h3>Reviewed upcoming events</h3>{upcoming}<h3>Independent $100 event experiment and matched control</h3>{event_trial}<p>Experimental only, no influence on primary portfolios.</p><h2>V4 market intelligence command center</h2><p>Directory: {esc(v4data.get('directory_status','not collected'))} · Recorded hypotheses: {esc(v4data.get('hypotheses',0))} · Research only</p><h3>Prioritized opportunities</h3>{v4op}<h3>Portfolio risk diagnostics</h3>{v4risk}<h3>Shared account exposure</h3>{v4shared}<h3>New issuer follow-up</h3>{v4follow}<h3>Upcoming events</h3>{v4calendar}<h3>Forward signal observations</h3>{v4learn}<p>{esc(v4data.get('limitations',''))}</p><h2>V5 operational health</h2><p>{esc(ops.get('status','not collected'))} · {esc(ops.get('updated_at',''))}</p>{healthrows}<h3>Conservative signal review (no trading authority)</h3>{learningrows}<h2>V6 independent strategy research</h2><p>Regime: {esc(v6data.get('regime','not collected'))} · {esc(v6data.get('last_date',''))} · Never trades primary portfolios</p>{v6rows}<h3>Unvalidated follow-up research</h3>{v6ideas}<h2>Research coverage</h2>{sources}
<p>Research only. Historical and overlapping holdout results do not establish future performance. No executable quotes or real orders.</p></body></html>"""
