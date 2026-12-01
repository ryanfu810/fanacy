import unittest
from datetime import datetime, timezone, timedelta
import collect

class DataIntegrityTests(unittest.TestCase):
    def test_future_timestamp_rejected(self):
        with self.assertRaises(ValueError):
            collect.quote('a','a',1,datetime.now(timezone.utc)+timedelta(hours=1),'x','url','index')

    def test_old_quote_never_relabelled_current(self):
        stamp=datetime(2020,1,1,tzinfo=timezone.utc)
        row=collect.quote('a','a',1,stamp,'x','url','index')
        self.assertEqual(row['quote_at'],'2020-01-01T08:00:00+08:00')
        self.assertEqual(row['freshness'],'older_than_30_minutes')

    def test_invalid_prices_rejected(self):
        for price in [0,-1,'NaN','Infinity']:
            with self.assertRaises(ValueError):
                collect.positive(price)

    def test_nav_date_is_not_publication_timestamp(self):
        text='var fS_code="016702";var fS_name="test";var Data_netWorthTrend=[{"x":1672588800000,"y":1.2}];'
        _, rows=collect.parse_nav_js(text)
        self.assertEqual(rows,[{'date':'2023-01-02','nav':1.2}])

    def test_wrong_fund_rejected(self):
        with self.assertRaises(ValueError):
            collect.parse_nav_js('var fS_code="000001";var Data_netWorthTrend=[];')

    def test_cfd_cannot_masquerade_as_futures(self):
        with self.assertRaises(ValueError):
            collect.parse_yahoo({'chart':{'result':[{'meta':{'symbol':'NQ=F','instrumentType':'CFD'}}]}},'NQ','url','hash')

    def test_missing_china_quotes_rejected(self):
        with self.assertRaises(ValueError):
            collect.parse_tencent('', 'url', 'hash')

    def test_multiday_chart_baseline_is_not_daily_previous_close(self):
        meta={'symbol':'NQ=F','instrumentType':'FUTURE', 'regularMarketTime':int(datetime.now(timezone.utc).timestamp()),
              'regularMarketPrice':200, 'chartPreviousClose':100}
        row=collect.parse_yahoo({'chart':{'result':[{'meta':meta}]}},'NQ','url','hash')[0]
        self.assertIsNone(row['change_pct'])
        self.assertIsNone(row['previous_close'])
        meta['previousClose']=190
        row=collect.parse_yahoo({'chart':{'result':[{'meta':meta}]}},'NQ','url','hash')[0]
        self.assertEqual(row['change_pct'],5.2632)

if __name__=='__main__':
    unittest.main()
