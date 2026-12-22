"""V9 public-only research infrastructure; never authorizes trading or promotion."""
import base64
import json
import math
import os
import re
import time
from contextlib import contextmanager
from pathlib import Path
from urllib.request import Request, urlopen
from urllib.error import HTTPError
from urllib.parse import quote, urlencode
from . import v3, v6, v7, v8, engine

def checked(doc):
    if doc.get('version') != v8.VERSION or not isinstance(doc.get('rows'), dict):
        raise ValueError('Invalid checkpoint schema')
    if doc.get('checksum') != v8.digest(doc['rows']):
        raise ValueError('Invalid checkpoint checksum')
    return doc

def merge(local, remote):
    """Monotonic merge; refuse conflicting histories, even if one is longer."""
    if local is None:
        return checked(remote) if remote is not None else None
    if remote is None:
        return checked(local)
    checked(local); checked(remote)
    if local['identity'] != remote['identity']:
        raise ValueError('Checkpoint identity conflict')
    a,b=local['rows'],remote['rows']
    if any(a[k] != b[k] for k in a.keys() & b.keys()):
        raise ValueError('Conflicting simulation results')
    rows={**a,**b}
    return dict(local,rows=rows,checksum=v8.digest(rows))

class GitArchive:
    """Git-backed checkpoints independent of the runner, no force pushes."""
    def __init__(self, repository, token, branch, revision, mode, shard):
        if not re.fullmatch(r'[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+',repository):
            raise ValueError('Invalid repository')
        if not re.fullmatch(r'[0-9a-f]{40}',revision) or mode not in ('quick','full'):
            raise ValueError('Invalid research revision or mode')
        if not re.fullmatch(r'(fixed_20|etf_only)-(continuous|early|late)|report',shard):
            raise ValueError('Invalid shard')
        if branch != 'v9-research-'+shard:
            raise ValueError('Only dedicated archive branches allowed')
        self.root='https://api.github.com/repos/'+repository
        self.token=token
        self.branch=branch
        self.revision=revision
        self.path=f'research-v9/{revision}/{mode}/{shard}/checkpoint.json'
        if shard=='report':
            run=os.environ['GITHUB_RUN_ID']; attempt=os.environ['GITHUB_RUN_ATTEMPT']
            if not run.isdigit() or not attempt.isdigit():
                raise ValueError('Invalid run identity')
            self.path=f'research-v9/{revision}/{mode}/reports/{run}/{attempt}/checkpoint.json'
        if self.api('GET','',None)['private']:
            raise ValueError('V9 public archive refuses private repositories')
        if self.api('GET','/git/ref/heads/'+branch,missing=True) is None:
            try:
                self.api('POST','/git/refs',{'ref':'refs/heads/'+branch,'sha':revision})
            except HTTPError as exc:
                if exc.code != 422 or self.api('GET','/git/ref/heads/'+branch,missing=True) is None:
                    raise

    def api(self, method, path, body=None, missing=False):
        request=Request(self.root+path,method=method,
            data=json.dumps(body).encode() if body is not None else None,
            headers={'Authorization':'Bearer '+self.token,'Accept':'application/vnd.github+json',
                     'Content-Type':'application/json','User-Agent':'financial-advisor-v9',
                     'X-GitHub-Api-Version':'2022-11-28'})
        with urlopen_or_none(request,missing) as response:
            return json.load(response) if response is not None else None

    def read(self):
        info=self.api('GET','/contents/'+self.path+'?'+urlencode({'ref':self.branch}),missing=True)
        if info is None:
            return None,None
        encoded=info.get('content')
        if not encoded and info.get('encoding')=='none' and info.get('sha'):
            blob=self.api('GET','/git/blobs/'+info['sha'])
            encoded=blob['content']
        return checked(json.loads(base64.b64decode(encoded))),info['sha']

    def put(self, doc):
        checked(doc)
        for attempt in range(4):
            try:
                old,sha=self.read()
                result=merge(doc,old)
                if old==result:
                    return result
                body={'branch':self.branch,'message':'Persist V9 research checkpoint',
                      'content':base64.b64encode(v8.canonical(result).encode()).decode()}
                if sha:
                    body['sha']=sha
                self.api('PUT','/contents/'+self.path,body)
                return result
            except (HTTPError,TimeoutError,OSError) as exc:
                if isinstance(exc,HTTPError) and exc.code not in (409,422,429,500,502,503,504):
                    raise
                if attempt==3:
                    raise
                retry=(exc.headers or {}).get('Retry-After','') if isinstance(exc,HTTPError) else ''
                time.sleep(min(60,int(retry)) if retry.isdigit() else 2**attempt)

@contextmanager
def urlopen_or_none(request,missing):
    try:
        response=urlopen(request,timeout=25)
    except HTTPError as exc:
        if missing and exc.code==404:
            yield None
            return
        raise
    with response:
        yield response

def recover(path, archive):
    path=Path(path)
    local=json.loads(path.read_text()) if path.exists() else None
    remote,_=archive.read()
    doc=merge(local,remote)
    if doc is not None:
        v8.atomic_json(path,doc)
    return len(doc['rows']) if doc else 0

class DurableProgress:
    def __init__(self,path,archive,every=5,interval=60,clock=time.monotonic):
        self.path=Path(path); self.archive=archive; self.every=every; self.interval=interval
        self.clock=clock; self.last=clock(); self.count=0
    def flush(self):
        if self.path.exists():
            self.archive.put(checked(json.loads(self.path.read_text())))
        self.count=0; self.last=self.clock()
    def __call__(self,line):
        print(line,flush=True)
        self.count+=1
        if self.count>=self.every or self.clock()-self.last>=self.interval:
            self.flush()

def compare_data(first,second,tolerance=.005,min_coverage=.99):
    """Require per-symbol calendar coverage; never silently pass missing data."""
    if not 0<tolerance<1 or not 0<min_coverage<=1:
        raise ValueError('Invalid thresholds')
    report={}
    for symbol, bars in first.items():
        dates=[b['date'] for b in bars]
        alt=second.get(symbol,[])
        if len({b['date'] for b in alt})!=len(alt) or any(not math.isfinite(b['c']) or b['c']<=0 for b in alt):
            report[symbol]={'status':'invalid_second_source'}
            continue
        alt=[b for b in alt if dates[0]<=b['date']<=dates[-1]]
        row=v6.compare_sources({symbol:bars},{symbol:alt},tolerance)[symbol]
        coverage=row['overlapping_returns']/max(1,len(bars)-1)
        row.update(coverage=coverage,status='insufficient_overlap' if coverage<min_coverage else
                   'discrepancies' if row['discrepancies'] else 'matched_within_tolerance')
        report[symbol]=row
    return {'symbols':report,'tolerance':tolerance,'minimum_coverage':min_coverage,
            'status':'matched' if report and all(x['status']=='matched_within_tolerance' for x in report.values()) else 'unverified_or_discrepant',
            'note':'Adjusted return comparison; does not prove independent upstream lineage or individual corporate actions.'}

def membership_audit(intervals, symbols, start, end):
    """Audit actual historical membership, including absent/delisted labels."""
    from datetime import date
    start=date.fromisoformat(start); end=date.fromisoformat(end)
    if end<start:
        raise ValueError('Invalid period')
    active=set(); absent=set()
    for symbol, spans in intervals.items():
        for span in spans:
            a=date.fromisoformat(span['from'])
            b=date.fromisoformat(span['until']) if span.get('until') else date.max
            if b<=a:
                raise ValueError('Invalid membership interval')
            if a<=end and b>start:
                active.add(symbol)
    absent=active-set(symbols)
    return {'historical_members':len(active),'covered_members':len(active&set(symbols)),
            'missing_members':sorted(absent),'status':'incomplete_universe' if absent or not active else 'membership_labels_covered',
            'survivorship_bias_resolved':False}

def aligned_versions(h,start,stop,cost):
    """Same dates, universe, cash, costs; compare strategies, not feature-equivalent names."""
    if not v7.WARMUP<=start<stop<=len(h['SPY']):
        raise ValueError('Invalid common evaluation window')
    capital=engine.START
    out=[]
    def add(version,policy,result):
        out.append(dict(version=version,policy=policy,**{k:result[k] for k in
            ('return','drawdown','costs','fills','halted')}))
    for policy in ('momentum_lowvol','risk_balanced','control_spy','control_cash'):
        add('V5',policy,v3.replay(policy,h,start,stop,cost))
    items={p:v6.account(capital) for p in v6.POLICIES}
    prior={}
    for i in range(start,stop):
        prior=v6.plans(h,i-1,prior)
        for p,item in items.items():
            v6.step(item,p,h,i,prior[p],cost)
    for p,item in items.items():
        add('V6',p,v6.summary(item))
    prepared=v8.Prepared(h)
    for p in v7.POLICIES:
        a=v7.simulate(h,start,stop,p,21,capital,cost)
        b=v8.simulate(prepared,start,stop,p,21,capital,cost)
        if a!=b:
            raise ValueError('V7/V8 execution parity failed')
        add('V7',p,a); add('V8',p,b); add('V9',p,b)
    return {'first':h['SPY'][start]['date'],'last':h['SPY'][stop-1]['date'],'capital':capital,
            'cost':cost,'universe':sorted(h),'rows':out,'execution_parity':True,
            'promotion_authorized':False,'note':'V5 replay and V6 policies differ from V7; V9 reuses V8 execution. Previously seen diagnostic.'}

def evaluate(candidate, baseline):
    """Conservative descriptive gate: no live or primary promotion under any outcome."""
    metrics=('return','drawdown','costs')
    if any(not math.isfinite(x[k]) for x in (candidate,baseline) for k in metrics):
        raise ValueError('Nonfinite evaluation')
    return {'return_delta':candidate['return']-baseline['return'],
            'drawdown_delta':candidate['drawdown']-baseline['drawdown'],
            'cost_delta':candidate['costs']-baseline['costs'],
            'dominates_on_three_metrics':candidate['return']>=baseline['return'] and candidate['drawdown']<=baseline['drawdown'] and candidate['costs']<=baseline['costs'] and not candidate['halted'],
            'promotion_authorized':False}

def holdout_status(h,freeze_date='2026-12-17',required_sessions=252):
    """Future-only preregistered evaluation period; old split is not unseen."""
    from datetime import date
    cutoff=date.fromisoformat(freeze_date)
    future=[b['date'] for b in h['SPY'] if date.fromisoformat(b['date'])>cutoff]
    return {'freeze_date':freeze_date,'observed_future_sessions':len(future),
            'required_sessions':required_sessions,'status':'future_data_available_review_required' if len(future)>=required_sessions else 'pending_future_observations',
            'unseen_validation_passed':False,'promotion_authorized':False}
