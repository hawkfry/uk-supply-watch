import unittest
from unittest.mock import patch
from datetime import date
import energy_security as es


class PowerTests(unittest.TestCase):
    def test_distinct_peak_usage_and_smallest_buffer(self):
        d = date(2026, 12, 14)
        rows = [es.power_row("2026-12-16", 54000, 6000),
                es.power_row("2026-12-17", 35000, 3900),
                es.power_row("2026-12-18", 52000, 5000)]
        p = es.power_summary(rows, [], d)
        self.assertEqual(p['peak'], rows[0])
        self.assertEqual(p['tight'], rows[1])
        self.assertEqual(p['highest'], rows[2])
        self.assertEqual(rows[0]['level'], 'Watch')
        self.assertEqual(es.power_row('x', 38000, 2000)['level'], 'Tight')
        self.assertEqual(es.power_row('x', 43000, 0)['level'], 'No surplus')
        self.assertGreater(es.power_row('x', 43000, -500)['use_pct'], 100)
        self.assertIsNone(es.power_row('x', 0, 0))
        self.assertIsNone(es.power_row('x', 40000, None))
        self.assertIsNone(es.power_row('x', 40000, -40000))

    def test_indicated_margin_is_matched_by_national_half_hour(self):
        t = '2026-12-14T17:00:00Z'
        n = dict(startTime=t, boundary='N', publishTime='2026-12-14T07:45:00Z')
        rows = es.half_hours([dict(n,nationalDemand=42000),dict(n,boundary='B1',nationalDemand=123)],
                             [dict(n,indicatedMargin=2000),dict(n,boundary='B1',indicatedMargin=-10)], t)
        self.assertEqual(len(rows),1)
        self.assertEqual(rows[0]['demand_mw'],42000)
        self.assertEqual(rows[0]['spare_mw'],2000)
        self.assertFalse(es.half_hours([n],[],t))
        self.assertFalse(es.half_hours([dict(n,nationalDemand=42000)],[dict(n,indicatedMargin=1000)],'2026-12-15T00:00:00Z'))

    def test_refresh_only_power_leaves_weekly_timestamp_and_stocks(self):
        from refresh import apply_power
        old = dict(generated_at='weekly', spare={'score': 21}, spare_detail={},
                   parts=[{'name':'Power spare','score':15}])
        p = es.power_summary([es.power_row('2026-12-16',40000,0)],[],date(2026,12,14))
        apply_power(old, p)
        self.assertEqual(old['generated_at'], 'weekly')
        self.assertEqual(old['spare']['score'], 21)
        self.assertEqual(old['parts'][0]['score'], 100)
        self.assertEqual(old['electricity']['score'], 100)
        self.assertIn('No surplus', es.power_note(p))

    def test_missing_rolling_demand_keeps_daily_forecast(self):
        from http_fetch import FetchError
        import json
        from datetime import timedelta, datetime, timezone
        now = datetime.now(timezone.utc)
        record = dict(forecastDate=str(now.date()+timedelta(days=2)), publishTime=now.isoformat(),
                      nationalDemand=42000, surplus=2400)
        def fake(url):
            if '/daily?' in url:
                return json.dumps({'data':[record]}).encode()
            raise FetchError('offline')
        with patch.object(es,'fetch',side_effect=fake):
            p = es.power()
            self.assertEqual(p['highest']['level'],'Tight')
            self.assertFalse(p['slots'])
            self.assertIsNone(p['latest_demand_mw'])

    def test_asynchronous_updates_use_matching_national_forecast_release(self):
        t = '2026-12-14T17:30:00Z'
        n = dict(startTime=t, boundary='N', publishTime='2026-12-14T07:46:00Z')
        def read(path):
            if path.startswith('forecast/indicated/'):
                return [dict(n, indicatedMargin=23923)]
            if path.startswith('forecast/demand/'):
                return [dict(n, nationalDemand=42000, publishTime='2026-12-14T08:16:00Z')]
            self.assertTrue(path.startswith('datasets/NDF?'))
            return [dict(n, demand=40000), dict(n, demand=1, boundary='B1')]
        slots = es.fetch_slots(read,'2026-12-14T08:00:00Z')
        self.assertEqual([(r['demand_mw'],r['spare_mw']) for r in slots],[(40000,23923)])

    def test_power_not_in_stock_score(self):
        with patch.object(es,'oil_stocks',return_value={'product_score':20}), patch.object(es,'gas',return_value={}), patch.object(es,'power',return_value={'score':94}):
            self.assertEqual(es.read()['score'],20)

    def test_no_missing_as_zero_or_stale_forecast(self):
        p = es.power_summary([es.power_row('2026-12-12',40000,0)],[],date(2026,12,14))
        self.assertIsNone(p['score'])
        self.assertIsNone(p['tight'])
        self.assertIn('unavailable',p['detail'].lower())
