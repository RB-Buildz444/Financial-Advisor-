import unittest
from datetime import datetime,timezone,timedelta
from advisor import v11
from collect_v11 import collect
NOW=datetime(2026,12,17,20,tzinfo=timezone.utc)
def row(**kw):
    args=dict(source='ftc',key='1',url='https://www.ftc.gov/example',title='FTC files complaint against Microsoft Corporation',now=NOW,published='2026-12-17T15:00:00Z')
    args.update(kw);return v11.event(**args)
class V11Tests(unittest.TestCase):
    def test_allegation(self):
        r=row();self.assertEqual(r['stage'],'allegation_reported');self.assertFalse(r['liability_established']);self.assertEqual(r['direct_candidates'],['MSFT'])
    def test_unrelated(self):
        self.assertIsNone(row(title='Apple pie lawsuit'));self.assertIsNone(row(title='Individual complaint'))
    def test_future_host(self):
        with self.assertRaises(ValueError):row(published='2026-12-18T00:00:00Z')
        with self.assertRaises(ValueError):row(url='https://example.com/')
    def test_first_seen(self):
        a=row();b=row(now=NOW+timedelta(hours=1));c=row(title='Microsoft Corporation settlement reported')
        self.assertEqual(a['revision'],b['revision']);self.assertEqual(a['id'],c['id']);self.assertNotEqual(a['revision'],c['revision'])
    def test_rss(self):
        xml=b'<rss><channel><item><guid>x</guid><title>FTC complaint against Walmart Inc</title><link>https://www.ftc.gov/x</link><pubDate>Thu, 17 Dec 2026 14:00:00 GMT</pubDate></item></channel></rss>'
        rr,n,bad=v11.rss('ftc',xml,NOW);self.assertEqual((n,bad),(1,0));self.assertEqual(rr[0]['direct_candidates'],['WMT'])
        with self.assertRaises(ValueError):v11.rss('ftc',b'<!DOCTYPE x><rss/>',NOW)
    def test_rule(self):
        data={'results':[{'document_number':'1','html_url':'https://www.federalregister.gov/x','title':'Proposed rule on import tariffs','publication_date':'2026-12-17','type':'Proposed Rule','comments_close_on':'2027-01-20'}]}
        rr,_,_=v11.federal(data,NOW);self.assertEqual(rr[0]['stage'],'proposed_rule');self.assertEqual(rr[0]['upcoming_date'],'2027-01-20')
    def test_court(self):
        data={'results':[{'caseName':'Microsoft Corporation v. Example','absolute_url':'/docket/123/','docket_id':123,'dateFiled':'2026-01-01'}]}
        rr,_,_=v11.court(data,NOW);self.assertEqual(rr[0]['stage'],'docket_discovery');self.assertFalse(rr[0]['liability_established'])
    def test_recap_v4_docket_link_and_children(self):
        data={'results':[{'caseName':'Walmart Inc v. Example','docket_absolute_url':'/docket/123/walmart/','docket_id':123,'dateFiled':'2026-01-01',
            'recap_documents':[{'id':7,'entry_date_filed':'2026-12-01','description':'Motion to dismiss','absolute_url':'/docket/123/7/walmart/'},
                               {'id':8,'entry_date_filed':'2027-01-01','description':'Future motion'}]},
            {'case_name':'Microsoft Corporation v. Example','docket_id':124,'date_filed':'2026-01-01'}]}
        rr,n,bad=v11.court(data,NOW)
        self.assertEqual((n,bad),(2,1))
        self.assertEqual([r['source_id'] for r in rr],['docket:123','document:7','docket:124'])
        self.assertTrue(all(not r['liability_established'] and not r['promotion_authorized'] for r in rr))
    def test_recap_rejects_untrusted_or_missing_docket(self):
        data={'results':[{'caseName':'Walmart Inc','docket_absolute_url':'https://example.com/docket/1/'},
                         {'caseName':'Walmart Inc','absolute_url':'/opinion/123/'},
                         {'caseName':'Walmart Inc'}]}
        self.assertEqual(v11.court(data,NOW),([],3,3))
    def test_sec_rss_date_and_atom_alternate(self):
        from collect_v11 import FEEDS
        self.assertEqual(FEEDS['sec'],'https://www.sec.gov/enforcement-litigation/litigation-releases/rss')
        xml=b'<feed xmlns="http://www.w3.org/2005/Atom"><entry><id>lr-1</id><title>SEC complaint against Walmart Inc</title><link rel="self" href="https://www.sec.gov/feed"/><link rel="alternate" href="/enforcement-litigation/litigation-releases/lr-1"/><published>2026-12-17</published></entry></feed>'
        rr,n,bad=v11.rss('sec',xml,NOW)
        self.assertEqual((n,bad),(1,0))
        self.assertEqual(rr[0]['published_date'],'2026-12-17')
        self.assertIsNone(rr[0]['published_at'])
        self.assertTrue(rr[0]['source_url'].endswith('/lr-1'))
    def test_relationship(self):
        e=dict(from_symbol='MSFT',to_symbol='XYZ',kind='supplier',source_url='https://www.sec.gov/x',published_at='2026-12-01T00:00:00Z',evidence='reviewed filing',reviewed=True)
        edges=v11.reviewed_edges({'relationships':[e,dict(e,reviewed=False),dict(e,published_at='2027-01-01T00:00:00Z')]},NOW)
        self.assertEqual(len(edges),1);x=v11.assess(row(),edges)
        self.assertIn('XYZ',[i['symbol'] for i in x['indirect_candidates']]);self.assertIsNone(x['risk']);self.assertFalse(x['promotion_authorized'])
    def test_no_future_relationship(self):
        e=dict(from_symbol='MSFT',to_symbol='XYZ',kind='supplier',source_url='https://www.sec.gov/x',published_at='2026-12-18T00:00:00Z')
        self.assertNotIn('XYZ',[i['symbol'] for i in v11.assess(row(),[e])['indirect_candidates']])
    def test_event_study(self):
        r=row(published='2025-01-01T00:00:00Z');days=['2026-12-16','2026-12-17','2026-12-18','2026-12-21']
        h={s:[dict(date=d,c=100+i*(2 if s=='MSFT' else 1)) for i,d in enumerate(days)] for s in ('SPY','MSFT')}
        x=v11.study(r,h)['MSFT'];self.assertEqual(x['1']['baseline'],'2026-12-18');self.assertEqual(x['1']['end'],'2026-12-21');self.assertEqual(x['5']['status'],'pending')
    def test_outage(self):
        class Broken:
            def get(self,*a,**k):raise OSError('offline')
            def json(self,*a,**k):raise OSError('offline')
        rr,health=collect(NOW,Broken());self.assertEqual(rr,[]);self.assertEqual(health['ftc']['status'],'unavailable')
    def test_dedup(self):
        r=row();x=v11.summarize([r,r],NOW)['combined'][0];self.assertEqual(len(x['event_ids']),1)
    def test_fda(self):
        rr,_,_=v11.recalls({'results':[{'recall_number':'D-1','report_date':'20261217','recalling_firm':'Walmart Inc'}]},NOW,'drug');self.assertEqual(rr[0]['stage'],'recall_report')
if __name__=='__main__':unittest.main()
