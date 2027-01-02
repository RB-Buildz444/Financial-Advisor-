import json
import tempfile
import unittest
import zipfile
from dataclasses import asdict
from pathlib import Path
from unittest.mock import patch

from advisor import engine as e, lab
from study import rescore
from study.source import Source, SYMBOLS
from study.turnover import Execution
from test_replay import data


def signal(target, monday=False):
    return dict(target=target, strategy='momentum:20:50:0.0', week=monday)


class TestTurnover(unittest.TestCase):
    def test_transient_and_persistent_switch(self):
        h=data(10)
        strategy=Execution('confirm','B',e.COST)
        for day, target in enumerate(['SPY','TLT','XLV','XLV','CASH','SPY','SPY'],1):
            strategy.decide(signal(target, day==1))
            strategy.settle(h,day)
            expected=['SPY','SPY','SPY','XLV','CASH','CASH','SPY'][day-1]
            self.assertEqual(strategy.book.a['asset'],expected)
        self.assertEqual(strategy.switches,1)
        self.assertEqual(strategy.buy_sessions,3)

    def test_first_weekly_decision_is_immediate(self):
        strategy=Execution('confirm','B',e.COST)
        strategy.decide(signal('SPY',True))
        self.assertEqual(strategy.book.pending,'SPY')
        strategy.settle(data(3),1)
        strategy.decide(signal('TLT',True))
        self.assertEqual(strategy.book.pending,'TLT')

    def test_risk_exit_overrides_confirmation(self):
        h=data(5)
        strategy=Execution('confirm','B',e.COST)
        strategy.decide(signal('SPY',True))
        strategy.settle(h,1)
        strategy.decide(signal('XLV'))
        h['SPY'][2].update(o=40.,c=40.)
        strategy.settle(h,2)
        self.assertTrue(strategy.book.a['halted'])
        self.assertEqual(strategy.book.a['asset'],e.CASH)
        self.assertIsNone(strategy.previous)
        strategy.decide(signal('XLV',True))
        self.assertEqual(strategy.book.pending,e.CASH)

    def test_off_schedule_basket_exit(self):
        strategy=Execution('confirm','B',e.COST)
        h=data(8)
        strategy.decide(signal({'SPY':.3,'XLV':.3},True))
        strategy.settle(h,1)
        strategy.decide(signal({'TLT':.3}))
        strategy.settle(h,2)
        self.assertEqual(set(strategy.book.a['positions']),{'SPY','XLV'})
        strategy.decide(signal({}))
        strategy.settle(h,3)
        self.assertEqual(strategy.book.a['asset'],e.CASH)

    def test_double_cost_screen_is_disjoint_from_holdout(self):
        h=data(505)
        _,rows,_=lab.discover(h,505)
        original=rescore.rescore(h,rows)
        for bars in h.values():
            for bar in bars[-63:]:
                bar.update(o=7.,c=70.)
        self.assertEqual(original,rescore.rescore(h,rows))

    def test_double_cost_filter_and_ranking(self):
        h=data(499)
        def row(rule,score):
            return dict(strategy=asdict(rule),training=dict(score=.2,**{'return':.4}),
                        validation=dict(score=score,**{'return':.5}))
        rows=[row(e.Strategy('momentum'),.30),row(e.Strategy('trend'),.20),
              row(e.Strategy('reversion'),.15),row(e.Strategy('benchmark'),-.1)]
        def simulate(rule,h,start,end,cost_rate,index):
            self.assertEqual(cost_rate,.003)
            self.assertIn((start,end),[(121,373),(373,436)])
            score={'momentum':-.01,'trend':.08,'reversion':.24}[rule.kind]
            return {'score':score,'return':.3}
        with patch.object(e,'simulate',side_effect=simulate):
            result=rescore.rescore(h,rows)
        self.assertEqual(result['winner']['kind'],'reversion')
        self.assertEqual(result['info']['families']['momentum']['kind'],'cash')
        self.assertEqual(len(result['accepted']),2)

    def test_reject_private_manifest_mismatch(self):
        with tempfile.TemporaryDirectory() as d:
            f=Path(d)/'input.zip'
            with zipfile.ZipFile(f,'w') as z:
                z.writestr('raw/yahoo_SPY.json','{}')
            with self.assertRaisesRegex(ValueError,'Unrecognized price file'):
                Source(f,{s:'0'*64 for s in SYMBOLS})

    def test_reject_wrong_symbol_even_without_manifest(self):
        with tempfile.TemporaryDirectory() as d:
            f=Path(d)/'input.zip'
            with zipfile.ZipFile(f,'w') as z:
                z.writestr('raw/yahoo_SPY.json',json.dumps({'chart':{'result':[{'meta':{'symbol':'XLV'}}]}}))
            with self.assertRaisesRegex(ValueError,'Symbol mismatch'):
                Source(f)
