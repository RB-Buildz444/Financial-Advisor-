import tempfile
import unittest
from datetime import date,timedelta
from pathlib import Path
from advisor import v7,v8,v6,data

def history(n=260):
    h={}
    for j,s in enumerate(data.SYMBOLS):
        bars=[]
        for i in range(n):
            c=(100+j)*(1+i*.001 + .01*((i%17)/17))
            bars.append(dict(date=(date(2000,1,1)+timedelta(days=i)).isoformat(),o=c,h=c,l=c,c=c,v=100))
        h[s]=bars
    return h

class V8Tests(unittest.TestCase):
    def test_same_as_v7(self):
        h=history()
        p=v8.Prepared(h)
        for policy in v7.POLICIES:
            for cadence in v7.CADENCES:
                self.assertEqual(v7.simulate(h,201,260,policy,cadence,100,v6.COSTS['base']),
                                 v8.simulate(p,201,260,policy,cadence,100,v6.COSTS['base']))
        self.assertEqual(len(p.signals),59)
        self.assertLess(len(p.targets),59*len(v7.POLICIES)+1)

    def test_resume_and_corruption(self):
        h=history(320)
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'checkpoint.json'
            ident={'dataset':'synthetic','code':'test'}
            v8.replay(h,'fixed_20','continuous',path,ident,quick=True,seconds=0,progress=lambda _:None)
            x=v8.replay(h,'fixed_20','continuous',path,ident,quick=True,progress=lambda _:None)
            self.assertTrue(x['complete'])
            self.assertEqual(x['completed'],14)
            y=v8.replay(h,'fixed_20','continuous',path,ident,quick=True,progress=lambda _:None)
            self.assertEqual(y['resumed'],14)
            self.assertEqual(y['cached_signals'],0)
            with self.assertRaises(ValueError):
                v8.replay(h,'fixed_20','continuous',path,{'dataset':'different'},quick=True)
            doc=__import__('json').loads(path.read_text())
            doc['rows'][next(iter(doc['rows']))]['balance']=9999
            v8.atomic_json(path,doc)
            with self.assertRaises(ValueError):
                v8.replay(h,'fixed_20','continuous',path,ident,quick=True)

    def test_case_counts(self):
        self.assertEqual(len(v8.cases(5283,'continuous')),168)
        self.assertEqual(len(v8.cases(5283,'early',True)),14)

if __name__=='__main__':
    unittest.main()
