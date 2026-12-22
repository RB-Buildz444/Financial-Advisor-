import json
import tempfile
import unittest
from pathlib import Path
from advisor import v8,v9
from test_v8 import history

class MemoryArchive:
    def __init__(self): self.doc=None
    def read(self): return self.doc,None
    def put(self,doc): self.doc=v9.merge(doc,self.doc); return self.doc

def checkpoint(rows,identity='one'):
    return {'version':v8.VERSION,'identity':identity,'rows':rows,'checksum':v8.digest(rows)}

class V9Tests(unittest.TestCase):
    def test_hard_runner_loss_and_restore(self):
        archive=MemoryArchive()
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'checkpoint.json'
            progress=v9.DurableProgress(path,archive,every=2)
            v8.atomic_json(path,checkpoint({'a':1})); progress('one')
            v8.atomic_json(path,checkpoint({'a':1,'b':2})); progress('two')
            v8.atomic_json(path,checkpoint({'a':1,'b':2,'c':3}))
            path.unlink()
            self.assertEqual(v9.recover(path,archive),2)
            self.assertEqual(json.loads(path.read_text())['rows'],{'a':1,'b':2})
    def test_conflict_corruption_and_stale_write(self):
        a=checkpoint({'a':1}); b=checkpoint({'a':1,'b':2})
        self.assertEqual(v9.merge(a,b),b)
        with self.assertRaises(ValueError): v9.merge(a,checkpoint({'a':2}))
        with self.assertRaises(ValueError): v9.merge(a,checkpoint({},'two'))
        a['rows']['a']=5
        with self.assertRaises(ValueError): v9.checked(a)
    def test_time_triggered_upload(self):
        archive=MemoryArchive(); t=[0]
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'checkpoint.json'
            p=v9.DurableProgress(path,archive,every=5,interval=60,clock=lambda:t[0])
            v8.atomic_json(path,checkpoint({'a':1}))
            t[0]=61; p('elapsed')
            self.assertEqual(archive.doc['rows'],{'a':1})
    def test_missing_secondary_not_pass(self):
        h=history()
        self.assertEqual(v9.compare_data(h,{})['status'],'unverified_or_discrepant')
        self.assertEqual(v9.compare_data(h,h)['status'],'matched')
        bad={**h,'SPY':h['SPY'][:2]}
        self.assertEqual(v9.compare_data(h,bad)['symbols']['SPY']['status'],'insufficient_overlap')
    def test_membership_missing_delisted(self):
        r=v9.membership_audit({'SPY':[{'from':'2000-01-01'}],'DEAD':[{'from':'2000-01-01','until':'2001-01-01'}]},['SPY'],'2000-01-01','2002-01-01')
        self.assertEqual(r['missing_members'],['DEAD'])
        self.assertFalse(r['survivorship_bias_resolved'])
    def test_version_parity_and_no_promotion(self):
        r=v9.aligned_versions(history(),201,205,.001)
        self.assertEqual({x['version'] for x in r['rows']},{'V5','V6','V7','V8','V9'})
        self.assertFalse(r['promotion_authorized'])
        self.assertTrue(r['execution_parity'])
    def test_seen_data_not_holdout(self):
        self.assertEqual(v9.holdout_status(history())['observed_future_sessions'],0)
        self.assertFalse(v9.holdout_status(history())['unseen_validation_passed'])

    def test_large_contents_blob_fallback(self):
        import base64
        payload=checkpoint({'k':'v'})
        encoded=base64.b64encode(v8.canonical(payload).encode()).decode()
        archive=object.__new__(v9.GitArchive)
        archive.path='p.json'; archive.branch='b'
        calls=[]
        def fake_api(method,path,body=None,missing=False):
            calls.append(path)
            if path.startswith('/contents/'):
                return {'content':'','encoding':'none','sha':'abc123'}
            return {'content':encoded,'encoding':'base64'}
        archive.api=fake_api
        doc,sha=archive.read()
        self.assertEqual(doc,payload)
        self.assertEqual(sha,'abc123')
        self.assertEqual(calls[1],'/git/blobs/abc123')

if __name__=='__main__':
    unittest.main()
