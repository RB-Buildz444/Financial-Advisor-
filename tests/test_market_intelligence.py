import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch
from advisor import market_intelligence as mi

NOW=datetime(2026,12,17,15,tzinfo=timezone.utc)
FILING={'id':'0000000001-26-000001','symbol':'ABC','issuer_cik':'1','published_at':'2026-12-16T15:00:00+00:00',
        'source_url':'https://www.sec.gov/example','amendment':False}
XML=b'''<ownershipDocument><issuer><issuerCik>0001</issuerCik></issuer>
<reportingOwner><reportingOwnerId><rptOwnerCik>0002</rptOwnerCik><rptOwnerName>Example Officer</rptOwnerName></reportingOwnerId>
<reportingOwnerRelationship><isOfficer>1</isOfficer><officerTitle>CEO</officerTitle></reportingOwnerRelationship></reportingOwner>
<nonDerivativeTable><nonDerivativeTransaction><securityTitle><value>Common Stock</value></securityTitle>
<transactionDate><value>2026-12-15</value></transactionDate><transactionCoding><transactionCode>P</transactionCode></transactionCoding>
<transactionAmounts><transactionShares><value>10</value></transactionShares><transactionPricePerShare><value>25</value></transactionPricePerShare>
<transactionAcquiredDisposedCode><value>A</value></transactionAcquiredDisposedCode></transactionAmounts>
<ownershipNature><directOrIndirectOwnership><value>D</value></directOrIndirectOwnership></ownershipNature>
</nonDerivativeTransaction></nonDerivativeTable></ownershipDocument>'''

class MarketIntelligenceTests(unittest.TestCase):
    def test_form4(self):
        people,flows=mi.form4(XML,FILING)
        self.assertEqual(people[0]['id'],'cik:2')
        self.assertEqual(people[0]['roles'],['officer'])
        self.assertEqual(flows[0]['notional_usd'],250)
        self.assertEqual(flows[0]['kind'],'open_market_or_private_purchase')
        self.assertNotEqual(flows[0]['date'],FILING['published_at'])
        with self.assertRaises(ValueError): mi.form4(XML,{**FILING,'issuer_cik':'3'})

    def test_future_filings_excluded(self):
        recent={'form':['4','4'],'acceptanceDateTime':['2026-12-16T15:00:00Z','2026-12-18T15:00:00Z'],
            'accessionNumber':['0000000001-26-000001','0000000001-26-000002'],
            'primaryDocument':['xslF345X05/ownership.xml','ownership.xml'],'filingDate':['2026-12-16','2026-12-18']}
        rows=mi.filing_rows({'filings':{'recent':recent}},1,'ABC',NOW)
        self.assertEqual(len(rows),1)
        self.assertTrue(rows[0]['document_url'].endswith('/ownership.xml'))

    def test_persistence_and_no_trade_signal(self):
        people,flows=mi.form4(XML,FILING)
        row={**FILING,'people':people,'transactions':flows,'detail_status':'parsed'}
        with tempfile.TemporaryDirectory() as tmp, patch.object(mi.context,'cached',return_value={
                'status':'ok','collected_at':NOW.isoformat(),'data':{'filings':[row]}}):
            result=mi.enrich(Path(tmp),{},NOW)['market_intelligence']
            again=mi.enrich(Path(tmp),{},NOW)['market_intelligence']
            self.assertEqual(result['filing_count'],1)
            self.assertEqual(again['filing_count'],1)
            self.assertEqual(len(result['relationships']),1)
            self.assertEqual(len(result['capital_events']),1)
            self.assertFalse(result['trade_eligible'])
            self.assertTrue((Path(tmp)/'market_intelligence.json').exists())

    def test_non_purchase_codes_are_not_purchases(self):
        _,flows=mi.form4(XML.replace(b'<transactionCode>P',b'<transactionCode>A'),FILING)
        self.assertEqual(flows[0]['kind'],'other_reported_transaction')
        self.assertIsNone(mi.number('nan'))

    def test_impact_waits_until_after_first_seen(self):
        filing={**FILING,'first_seen_at':'2026-12-17T15:00:00+00:00'}
        dates=['2026-12-16','2026-12-17','2026-12-18','2026-12-21']
        history={'ABC':[{'date':d,'c':p} for d,p in zip(dates,[80,90,100,110])],
                 'SPY':[{'date':d,'c':p} for d,p in zip(dates,[90,95,100,102])]}
        rows=mi.impact_observations([filing],history)
        self.assertEqual(len(rows),1)
        self.assertEqual(rows[0]['baseline'],'2026-12-18')
        self.assertAlmostEqual(rows[0]['excess_return'],.08)

    def test_event_experiment_uses_et_decision_date(self):
        from advisor import intelligence_experiments as ie
        # 2026-12-18 02:15 UTC is 2026-12-17 21:15 ET.
        late_utc=datetime(2026,12,18,2,15,tzinfo=timezone.utc)
        people,flows=mi.form4(XML,FILING)
        ledger={'filings':{FILING['id']+':ABC':{**FILING,'people':people,'transactions':flows,
                'detail_status':'parsed','detail_seen_at':late_utc.isoformat()}}}
        history={'SPY':[{'date':'2026-12-16','o':100,'c':100},{'date':'2026-12-17','o':100,'c':100}],
                 'ABC':[{'date':'2026-12-16','o':100,'c':100},{'date':'2026-12-17','o':100,'c':100}]}
        res=ie.advance(ledger,history,late_utc)
        self.assertEqual(res['pending']['decision_date'],'2026-12-17')
