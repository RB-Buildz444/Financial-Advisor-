import tempfile, unittest
from datetime import datetime,timezone
from pathlib import Path
from xml.etree import ElementTree as ET
from advisor import institutional as ins, intelligence_experiments as ex

NOW=datetime(2026,12,17,20,tzinfo=timezone.utc)

class InstitutionalTests(unittest.TestCase):
    def test_parse_shares_not_options_and_compare_quarters(self):
        xml=ET.fromstring('<informationTable><infoTable><nameOfIssuer>Example</nameOfIssuer><titleOfClass>COM</titleOfClass><cusip>123456789</cusip><value>3000</value><shrsOrPrnAmt><sshPrnamt>100</sshPrnamt><sshPrnamtType>SH</sshPrnamtType></shrsOrPrnAmt></infoTable><infoTable><cusip>123456789</cusip><putCall>Call</putCall><value>3000</value><shrsOrPrnAmt><sshPrnamt>500</sshPrnamt><sshPrnamtType>SH</sshPrnamtType></shrsOrPrnAmt></infoTable></informationTable>')
        p=ins.parse_holdings(xml)
        self.assertEqual(p[0]['shares'],100)
        base={'manager_cik':'1','manager':'Example','published_at':NOW.isoformat(),'source_url':'https://www.sec.gov/example','amendment_present':False}
        rows=[{**base,'period':'2026-09-30','positions':p},{**base,'period':'2026-06-30','positions':[{**p[0],'shares':80}]}]
        self.assertEqual(ins.changes(rows)[0]['share_change'],20)
        rows[0]['amendment_present']=True
        self.assertEqual(ins.changes(rows),[])

    def test_discovery_and_statement_pairs_require_reviewed_evidence(self):
        r={'relationships':[{'from_symbol':'ABC','to_symbol':'DEF'},{'from_symbol':'DEF','to_symbol':'GHI'}],
           'statements':[{'person':'cik:1','symbol':'ABC','published_at':'2026-12-15T20:00:00+00:00'}]}
        out=ex.discover({},[],r,{'ABC'})
        self.assertEqual({x['symbol'] for x in out},{'DEF','GHI'})
        self.assertEqual(len(ex.compare_words(r,[{'people':['cik:1'],'symbol':'ABC','published_at':NOW.isoformat()}])),1)
        self.assertEqual(ex.compare_words(r,[{'people':['cik:2'],'symbol':'ABC','published_at':NOW.isoformat()}]),[])
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(ex.evidence(Path(d),NOW)['status'],'not_configured')

    def test_event_account_waits_for_later_session_and_is_idempotent(self):
        def bars(ds):
            return [{'date':d,'o':100.,'c':100.} for d in ds]
        h={s:bars(['2026-12-16','2026-12-17']) for s in ('SPY','ABC')}
        row={'id':'1','symbol':'ABC','published_at':'2026-12-17T18:00:00+00:00',
             'detail_seen_at':NOW.isoformat(),'people':[{'id':'cik:1'}],
             'transactions':[{'kind':'open_market_or_private_purchase','notional_usd':100.}]}
        ledger={'filings':{'1:ABC':row}}
        x=ex.advance(ledger,h,NOW)
        self.assertEqual(x['accounts']['insider_purchase']['cash'],100)
        self.assertEqual(x['pending']['symbol'],'ABC')
        ex.advance(ledger,h,NOW)
        self.assertEqual(len(x['events']),1)
        h={s:bars(['2026-12-16','2026-12-17','2026-12-18']) for s in ('SPY','ABC')}
        ex.advance(ledger,h,datetime(2026,12,18,23,tzinfo=timezone.utc))
        self.assertIn('ABC',x['accounts']['insider_purchase']['positions'])
        self.assertIn('SPY',x['accounts']['matched_spy']['positions'])
        self.assertEqual(x['remaining'],4)
        self.assertIsNone(x['pending'])
