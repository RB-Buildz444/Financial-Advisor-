import importlib.util
import datetime as dt
import json
import random
import shutil
import tempfile
import unittest
from dataclasses import asdict
from pathlib import Path
from unittest.mock import patch
from advisor import engine as e, lab, run, v3
from study.source import session_list, read, save
from study.risk import breached, Ledger
from study.tape import project
from study.compare import matched


def data(n, tickers=('SPY','TLT','XLV')):
    rng=random.Random(31)
    days=session_list()[:n]
    h={}
    for name in tickers:
        c=100.
        bars=[]
        for day in days:
            o=c*rng.uniform(.995,1.006)
            c=o*rng.uniform(.987,1.015)
            bars.append(dict(date=day,o=o,c=c,h=max(c,o),l=min(c,o),v=1000))
        h[name]=bars
    return h


def shock(n=265):
    h=data(n)
    for bars in h.values():
        for i,r in enumerate(bars):
            r.update(o=100 if i==0 else 70.,c=100 if i==0 else 70.)
    return h


def invested(policy,**kwargs):
    l=Ledger(policy,**kwargs)
    l.a.update(asset='SPY',holding=80.,cash=20.)
    l.order('SPY')
    return l


class TestRisk(unittest.TestCase):
    def test_exact_boundary(self):
        for v,ref in ((80.01,False),(80.,True),(79.99,True)):
            self.assertEqual(breached(v,100.),ref)
            h=shock()
            h['SPY'][1].update(o=v-20,c=v-20)
            h['SPY'][0]['c']=80.
            l=invested('fixed')
            l.settle(h,1)
            self.assertEqual(l.a['halted'],ref)
        old=e.account()
        old['cash']=80.
        e.mark(old)
        self.assertFalse(old['halted'])

    def test_gate_and_first_possible_reentry(self):
        h=shock()
        l=invested('B')
        l.settle(h,1)
        self.assertEqual(l.events[0]['phase'],'open')
        self.assertEqual(l.a['asset'],'CASH')
        prior=l.a['cash']
        for i in range(2,128):
            l.order('SPY')
            self.assertEqual(l.settle(h,i)[1],[])
            self.assertEqual(l.a['halted'],i!=127)
        self.assertEqual(l.events[0]['eligible'],h['SPY'][127]['date'])
        self.assertEqual(l.a['peak'],prior)
        self.assertEqual(l.lifetime_peak,100)
        l.order('SPY')
        self.assertEqual(l.settle(h,128)[1][0]['side'],'BUY')
        self.assertEqual(l.events[0]['reentry'],h['SPY'][128]['date'])
        self.assertGreater(l.worst,.24)

    def test_cash_still_valid_after_wait(self):
        h=shock()
        l=invested('B')
        for i in range(1,131):
            l.settle(h,i)
            l.order(e.CASH,'cash:')
        self.assertFalse(l.a['halted'])
        self.assertEqual(l.a['trades'],1)
        self.assertIsNone(l.events[0]['reentry'])

    def test_second_stop_and_no_deposit(self):
        h=shock()
        l=invested('B')
        for i in range(1,129):
            l.settle(h,i)
            l.order('SPY')
        h['SPY'][129].update(o=40.,c=40.)
        l.settle(h,129)
        self.assertEqual(len(l.events),2)
        self.assertLess(l.a['cash'],60)
        self.assertGreater(l.worst,.4)
        self.assertEqual(l.wait,0)

    def test_close_then_exit(self):
        h=shock()
        h['SPY'][1]['o']=100.
        a=invested('B')
        a.settle(h,1)
        self.assertTrue(a.a['halted'])
        self.assertIsNone(a.wait)
        self.assertEqual(a.events[0]['phase'],'close')
        a.order('SPY')
        self.assertEqual(a.settle(h,2)[1][0]['side'],'SELL')
        self.assertEqual(a.wait,0)

    def test_portfolio_and_no_stop_are_isolated(self):
        h=shock()
        for mode in ['A','fixed','B','C']:
            l=invested(mode)
            l.a['positions']={'SPY':30.,'TLT':30.,'XLV':20.}
            l.order({'SPY':.3,'TLT':.3,'XLV':.2})
            l.settle(h,1)
            self.assertEqual(l.a['halted'],mode!='C')
            self.assertEqual(bool(l.a['positions']),mode=='C')
            self.assertGreater(l.worst,.23)
        a=e.account()
        a['cash']=70.
        e.mark(a)
        self.assertTrue(a['halted'])

    def test_delayed_gap(self):
        h=shock()
        l=invested('B',delayed=True)
        self.assertFalse(l.settle(h,1)[1])
        self.assertTrue(l.a['halted'])
        l.order('SPY')
        self.assertEqual(l.settle(h,2)[1][0]['side'],'SELL')

    def test_duplicate_or_gap_rejected(self):
        h=shock()
        l=invested('A')
        l.settle(h,1)
        for i in (1,3):
            with self.assertRaises(ValueError):
                l.settle(h,i)

    def test_weekly_exits_and_rotation(self):
        from study.frequency import order
        h=shock()
        l=Ledger('C')
        order(l,dict(week=True,target='SPY',strategy='momentum'))
        l.settle(h,1)
        order(l,dict(week=False,target='XLV',strategy='momentum'))
        l.settle(h,2,trim_only=True)
        self.assertEqual(l.a['asset'],'SPY')
        order(l,dict(week=False,target=e.CASH,strategy='cash:'))
        l.settle(h,3,trim_only=True)
        self.assertEqual(l.a['asset'],e.CASH)
        order(l,dict(week=False,target='XLV',strategy='momentum'))
        self.assertEqual(l.settle(h,4,trim_only=True)[1],[])

    def test_multi_never_buys_midweek(self):
        from study.frequency import order
        h=shock()
        l=Ledger('C')
        order(l,dict(week=True,target={'SPY':.3,'TLT':.3},strategy='v3'))
        l.settle(h,1)
        order(l,dict(week=False,target={'XLV':.3},strategy='v3'))
        h['SPY'][2].update(o=50.,c=50.)
        _,fills=l.settle(h,2,trim_only=True)
        self.assertFalse(any(f['side']=='BUY' for f in fills))
        self.assertEqual(set(l.a['positions']),{'TLT','SPY'})
        order(l,dict(week=False,target={},strategy='v3'))
        l.settle(h,3,trim_only=True)
        self.assertEqual(l.a['asset'],e.CASH)

    def test_checkpoint(self):
        h=shock()
        l=invested('B')
        for i in range(1,85):
            l.settle(h,i)
            l.order('SPY')
        other=Ledger(**json.loads(json.dumps(asdict(l))))
        for i in range(85,150):
            for a in (l,other):
                a.settle(h,i)
                a.order('SPY')
        self.assertEqual(l,other)


class Fixture:
    def __init__(self,n):
        self.h=data(n)
        self.d=[b['date'] for b in self.h['SPY']]
        self.week=[dt.date.fromisoformat(d).isocalendar()[:2] for d in self.d]
    def window(self,i):
        return {k:v[:i+1] for k,v in self.h.items()}


class TestOffline(unittest.TestCase):
    def test_calendar(self):
        ds=session_list()
        self.assertEqual((len(ds),ds[498],ds[499],ds[-1]),(5534,'2006-12-22','2006-12-26','2026-12-31'))
        self.assertNotIn('2012-10-29',ds)
        self.assertNotIn('2025-01-09',ds)

    def test_full_cycle_parity_and_blind_future(self):
        src=Fixture(510)
        with tempfile.TemporaryDirectory() as folder:
            f=Path(folder)
            state=None
            expected=[]
            for i in range(498,510):
                h=src.window(i)
                state=run.run_cycle(h,state)
                if state['research'][-1]['date']==src.d[i]:
                    w,r,info=lab.discover(h,i+1)
                    save(f/(src.d[i]+'.json.gz'),dict(winner=asdict(w),rows=r,info=info))
                expected.append((state['pending']['target'],e.equity(state['account']),state['account']['costs']))
            t=project(src,f,498,509)['tape']
            self.assertEqual([(r['target'],r['eq'],r['costs']) for r in t],expected)
            matched(src,t,498,False)
            for bars in src.h.values():
                bars[-1]['c']*=.1
            self.assertEqual(project(src,f,498,508)['tape'],t[:-1])

    def test_forward_filter_requires_all_gates(self):
        from study.tape import forward_first
        state={'last_date':None}
        x=v3.init(state)
        with patch.object(v3,'historical',side_effect=AssertionError('not eligible')):
            self.assertFalse(forward_first(x,{},499))
        def hist(h,end,names):
            return {names[0]:{'eligible':names[0]=='swing_momentum'}}
        with patch.object(v3,'compare',return_value={'pass':True}),patch.object(v3,'historical',side_effect=hist):
            rows=forward_first(x,{},499)
            self.assertEqual([r['name'] for r in rows if r['eligible']],['swing_momentum'])

    @unittest.skipUnless(shutil.which('g++') and importlib.util.find_spec('numpy'),'Optional native compiler and NumPy')
    def test_fast_training(self):
        from study import wide
        wide.build()
        h=data(504)
        pool,params,out,sig=wide.trials(h)
        wide.validate(h,pool,out,sig,list(range(67))+list(range(67,len(pool),179)))
        self.assertEqual(len(set(pool)),20000)
        for _,ix in wide.controls(pool):
            self.assertEqual(len(set(ix)),67)
            self.assertEqual(sorted(pool[i].kind for i in ix),sorted(s.kind for s in pool[:67]))
        base=wide.finalize(h,pool,out,range(67))
        w,rows,info=lab.discover(h,504)
        self.assertEqual((base['winner'],base['rows']),(asdict(w),rows))
        for bars in h.values():
            bars[-1]['c']*=5
        rerun=wide.batch(h,params)[0]
        self.assertTrue((out==rerun).all())


if __name__=='__main__':
    unittest.main()
