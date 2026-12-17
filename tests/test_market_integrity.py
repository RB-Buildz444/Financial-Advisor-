import unittest
from advisor import market_integrity as mi
class IntegrityTests(unittest.TestCase):
    def test_cash_ratio_adjustment(self):
        event=mi.EVENTS[0]
        self.assertAlmostEqual(mi.cash_ratio(event,'2024-12-17',63.5,31.75),1.)
        with self.assertRaises(ValueError): mi.cash_ratio(event,'2024-12-18',63.5,63.5)
        with self.assertRaises(ValueError): mi.cash_ratio(event,'2024-11-01',63.5,63.5)
        with self.assertRaises(ValueError): mi.cash_ratio(event,'2024-12-17',1.,1.)
    def test_complex_not_cash(self):
        for event in mi.EVENTS[2:]:
            with self.assertRaises(ValueError): mi.cash_ratio(event,'2025-07-16',100.,100.)
    def test_no_gap_bridging(self):
        a=[dict(date=str(i),c=100.+i) for i in range(5)]
        r=mi.adjacent_comparison({'A':a},{'A':a[::2]})
        self.assertEqual(r['symbols']['A']['overlapping_returns'],0)
        self.assertEqual(r['status'],'unverified_or_discrepant')
    def test_scale_invariant_and_discrepancy(self):
        a=[dict(date=str(i),c=100.+i) for i in range(5)]
        b=[dict(date=r['date'],c=2*r['c']) for r in a]
        self.assertEqual(mi.adjacent_comparison({'A':a},{'A':b})['status'],'matched')
        b[2]['c']*=1.2
        self.assertEqual(mi.adjacent_comparison({'A':a},{'A':b})['status'],'unverified_or_discrepant')
    def test_missing_and_duplicate(self):
        a=[dict(date=str(i),c=100.+i) for i in range(5)]
        self.assertEqual(mi.adjacent_comparison({'A':a},{})['status'],'unverified_or_discrepant')
        self.assertEqual(mi.adjacent_comparison({'A':a},{'A':a+[a[0]]})['symbols']['A']['status'],'invalid_second_source')
