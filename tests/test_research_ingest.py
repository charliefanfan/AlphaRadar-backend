import unittest
from research_ingest import audit,parse_ishares,parse_dimensional
class ResearchSafetyTests(unittest.TestCase):
    def holdings(self):
        return [dict(ticker='TEST'+chr(65+i),company='Example',weight=5,shares=10,sector='Technology') for i in range(20)]
    def test_full_source(self):
        p=audit('IVV','2026-12-03','https://www.ishares.com/example',self.holdings(),100)
        self.assertEqual(len(p['p_holdings']),20)
    def test_partial_and_future_rejected(self):
        for total in (5,50,120):
            with self.assertRaises(ValueError):audit('IVV','2026-12-03','https://www.ishares.com/example',self.holdings(),total)
        with self.assertRaises(ValueError):audit('IVV','2099-01-01','https://www.ishares.com/example',self.holdings(),100)
    def test_missing_equity_coverage(self):
        with self.assertRaises(ValueError):audit('IVV','2026-12-03','https://www.ishares.com/example',self.holdings()[:3],100)
    def test_new_ishares_market_weight(self):
        body='Fund Holdings as of,"Dec 03, 2026"\nTicker,Name,Asset Class,Market Weight,Notional Weight,Quantity,Sector\n'
        body+='\n'.join(f'{h["ticker"]},Example,Equity,5,99,10,Technology' for h in self.holdings())
        p=parse_ishares('IVV',body,'https://www.ishares.com/example')
        self.assertEqual(p['p_date'],'2026-12-03');self.assertEqual(p['p_source_weight_total'],100)
    def test_dimensional_units_and_identity(self):
        body='date,etf_ticker,ticker,description,weight,shares,coupon_rate,maturity_date\n'
        body+='\n'.join(f'2026-12-03,DFAU,{h["ticker"]} US,Example,0.05,10,0,' for h in self.holdings())
        p=parse_dimensional('DFAU',body,'https://tools-blob.dimensional.com/test.csv')
        self.assertEqual(p['p_holdings'][0]['weight'],5)
        with self.assertRaises(ValueError):parse_dimensional('DFAC',body,'https://tools-blob.dimensional.com/test.csv')
if __name__=='__main__':unittest.main()
