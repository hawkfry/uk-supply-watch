import unittest
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from datetime import date, datetime, timezone, timedelta
from unittest.mock import patch
import electricity_history as h

NOW = datetime(2026,12,14,9,tzinfo=timezone.utc)


class HistoryTests(unittest.TestCase):
    def test_windows_exclude_future_and_distinguish_highest_use(self):
        rows = {'2026-12-14T08:30:00Z': 45_000, '2026-12-13T09:00:00Z': 44_000,
                '2026-12-13T08:30:00Z': 46_000, '2026-12-14T09:00:00Z': 50_000,
                '2025-12-14T08:30:00Z': 51000}
        f = {'2026-12-14T08:30:00Z': [42000, 8000], '2026-12-13T09:00:00Z': [43500, 1000]}
        w = h.windows(rows,f,{},NOW)
        self.assertEqual([i['peak']['mw'] for i in w],[45000,46000,46000,46000])
        self.assertEqual(w[0]['peak']['pct'],90)
        self.assertEqual(w[0]['high']['mw'],44000)
        self.assertEqual(w[0]['matched'],2)
        self.assertEqual(w[0]['mae'],1750)
        self.assertEqual(w[0]['expected'],48)
        self.assertNotIn('pct',w[1]['peak'])

    def test_notices_group_cancelled_and_expired(self):
        def msg(stamp,body):
            return dict(publishTime=stamp,warningType='ELECTRICITY MARGIN NOTICE',warningText=body)
        period = 'from 17:00 hrs to 20:00 hrs on Monday 14/12/2026'
        notice = msg('2026-12-14T08:00:00Z',period)
        updates = [notice,msg('2026-12-14T08:01:00Z',period+' shortfall 230 MW')]
        w = h.notices(updates,NOW)
        self.assertEqual(len(w),1)
        self.assertEqual(w[0]['status'],'Scheduled')
        self.assertEqual(h.notices(updates,NOW+timedelta(hours=9))[0]['status'],'Active')
        self.assertEqual(h.notices(updates,NOW+timedelta(hours=13))[0]['status'],'Expired')
        updates.insert(0,msg('2026-12-14T08:02:00Z',period+' has been cancelled'))
        self.assertEqual(h.notices(updates,NOW)[0]['status'],'Cancelled')
        self.assertFalse(h.notices([dict(notice,warningType='SO-SO TRADES')],NOW))
        self.assertEqual(h.notices([msg('2026-12-14T08:00:00Z','unknown wording')],NOW)[0]['status'],'Check notice')

    def test_rollup_avoids_missing_as_zero_and_uses_whole_periods(self):
        rows = {'2026-12-14T08:30:00Z':43000,'2026-12-14T08:00:00Z':41000}
        hist = h.rollup(rows,{}, {},NOW+timedelta(minutes=10))
        self.assertEqual(hist['end'],'2026-12-14T09:00:00Z')
        self.assertEqual(hist['windows'][0]['count'],2)
        self.assertIsNone(hist['windows'][0]['high'])
        self.assertEqual(hist['series']['24h'][-1]['mw'],43000)
        self.assertIsNone(hist['series']['24h'][0])
        self.assertEqual(len(hist['series']['12m']),12)

    def test_alerts_dedupe_escalate_and_do_not_replay_old_warnings(self):
        period = dict(status='Scheduled',start='2026-12-14T17:00:00Z',end='2026-12-14T19:00:00Z',issued='2026-12-14T08:30:00Z')
        row = dict(date='2026-12-16',use_pct=95,spare_mw=3500)
        p = dict(slots=[],days=[row])
        state = {}
        self.assertEqual(len(h.alerts(state,NOW,[period],p,{})),2)
        self.assertEqual(h.alerts(state,NOW,[dict(period,status='Active')],p,{}),[])
        row['spare_mw'] = 0
        self.assertEqual(len(h.alerts(state,NOW,[dict(period,status='Cancelled')],p,{})),2)
        self.assertEqual(h.alerts({},NOW,[dict(period,status='Cancelled')],{},{}),[])
        self.assertEqual(h.alerts({},NOW,[],{'days':[dict(row,spare_mw=3100,use_pct=91)]},{}),[])
        self.assertEqual(len(h.alerts({},NOW,[],{}, {'2026-12-14T09:30:00Z':2800})),1)
        self.assertEqual(h.alerts({},NOW,[],{}, {'2026-12-14T08:00:00Z':2800}),[])

    def test_preserve_original_maximum_and_measure_error(self):
        prior = {'2026-11-12':{'issued':'2026-11-01','forecast':39290,'pct':97.9,'spare':849}}
        h.record(prior,'2026-11-10',[dict(date='2026-11-12',demand_mw=40000,use_pct=80,spare_mw=10000)])
        best = h.old_peak(prior,{'2026-11-12T17:00:00Z':41080},'2026-12-14')
        self.assertEqual(best['pct'],97.9)
        self.assertEqual(best['outturn'],41080)
        self.assertEqual(best['forecast'],39290)

    def test_replacing_power_keeps_archive_and_separates_official_warnings(self):
        from refresh import add_history
        from unittest.mock import patch
        p = {'days':[], 'score':15}
        board = {'spare_detail':{'power':p},'power_history':{'archive':{'saved':{}}}}
        with patch.object(h,'history',return_value={'notices':None}) as call:
            add_history(board)
            self.assertEqual(call.call_args.kwargs['prior'],{'saved':{}})
            self.assertIsNone(board['power_history']['notices'])
            self.assertEqual(p['score'],15)

    def test_daily_alerts_only_use_today_snapshot(self):
        history = dict(checked=h.iso(NOW),notices=[],forward_margin={'2026-12-14T09:30:00Z':2100})
        board = dict(power_history=history,spare_detail={'power':{'slots':[], 'days':[]}})
        self.assertEqual(len(h.snapshot_alerts({},NOW,board)),1)
        self.assertEqual(h.snapshot_alerts({},NOW+h.DAY,board),[])
        self.assertEqual(h.snapshot_alerts({},NOW,{}),[])

    def test_matching_vintage(self):
        row = dict(startTime='2026-12-13T09:00:00Z',publishTime='2026-12-12T11:48:00Z',boundary='N')
        d = [dict(row,nationalDemand=42000)]
        m = [dict(row,indicatedMargin=2000)]
        self.assertEqual(h.pair(d,m,'2026-12-13')[row['startTime']],[42000,2000])
        self.assertFalse(h.pair(d,[dict(m[0],publishTime='2026-12-12T12:15:00Z')],'2026-12-13'))


def emn(issued, window, cancelled=False, shortfall=None):
    text = f'ELECTRICITY MARGIN NOTICE \\N from {window}'
    if shortfall:
        text += f' \\N System margin shortfall {shortfall} MW'
    if cancelled:
        text += ' has been cancelled'
    return dict(publishTime=issued, warningType='ELECTRICITY MARGIN NOTICE', warningText=text)


class PastYearTests(unittest.TestCase):
    TODAY = date(2026, 12, 14)

    def test_two_windows_same_day_keep_distinct_outcomes(self):
        am = '07:00 to 10:00 on 27/11/2026'
        pm = '14:00 to 20:00 on 27/11/2026'
        rows = [emn('2026-11-27T01:23:00Z', am, shortfall=2500),
                emn('2026-11-27T01:32:00Z', pm, shortfall=2400),
                emn('2026-11-27T09:43:00Z', am, cancelled=True),
                emn('2026-11-27T10:12:00Z', pm, shortfall=1780),
                emn('2026-11-27T13:49:00Z', pm, cancelled=True)]
        y = h.past_year({}, rows, self.TODAY, h.iso(NOW))
        day, = [n for w in y['weeks'] for n in w['notices']]
        self.assertTrue(day['in_force'])
        self.assertEqual([(w['start'][11:16],w['end'][11:16],w['in_force'],w['shortfall'],w['at_start'])
                          for w in day.get('windows', [])],
                         [('07:00','10:00',True,2500,2500), ('14:00','20:00',False,2400,None)])

    def test_notice_that_came_into_force_is_not_shown_as_stood_down(self):
        day = 'hrs on Tuesday 08/12/2026'
        rows = [emn('2026-12-07T21:15:00Z', f'07:00 hrs to 12:00 {day}', shortfall=2632),
                emn('2026-12-08T06:12:00Z', f'07:00 hrs to 12:00 {day}', shortfall=700),
                emn('2026-12-08T09:46:00Z', f'07:00 hrs to 12:00 {day}', cancelled=True)]
        days, unread = h.notice_days(rows)
        self.assertEqual(unread, 0)
        day = days['2026-12-08']
        self.assertTrue(day['in_force'])
        self.assertEqual(day['windows'], [dict(start='2026-12-08T07:00:00Z', end='2026-12-08T12:00:00Z',
                         in_force=True, shortfall=2632, at_start=700, cancelled_at='2026-12-08T09:46:00Z')])

    def test_notice_cancelled_before_its_window_never_came_into_force(self):
        day = 'hrs on Wednesday 24/06/2026'
        rows = [emn('2026-06-24T07:10:00Z', f'19:00 hrs to 22:00 {day}', shortfall=1450),
                emn('2026-06-24T13:20:00Z', f'19:00 hrs to 22:00 {day}', cancelled=True)]
        days, _ = h.notice_days(rows)
        self.assertFalse(days['2026-06-24']['in_force'])
        self.assertEqual(days['2026-06-24']['windows'][0]['start'], '2026-06-24T18:00:00Z')

    def test_revised_notice_window_replaces_the_earlier_one(self):
        day = 'hrs on Monday 07/12/2026'
        rows = [emn('2026-12-07T06:00:00Z', f'13:00 hrs to 20:00 {day}'),
                emn('2026-12-07T10:00:00Z', f'16:00 hrs to 20:00 {day}'),
                emn('2026-12-07T15:00:00Z', f'16:00 hrs to 20:00 {day}', cancelled=True)]
        self.assertFalse(h.notice_days(rows)[0]['2026-12-07']['in_force'])
        self.assertEqual(h.notice_days([emn('2026-12-07T06:00:00Z', 'unknown')]), ({}, 1))

    def test_year_groups_weeks_by_tightest_day_and_leaves_gaps_empty(self):
        pressure = {'2026-12-08': [45000, 9000], '2026-12-09': [40000, 1000],
                    '2026-12-13': [47000, 12000], '2026-09-09': [31270, -124],
                    '2026-12-14': [40000, -9000], '2025-12-13': [40000, -9000]}
        y = h.past_year(pressure, [], self.TODAY, h.iso(NOW))
        self.assertEqual((y['start'], y['end']), ('2025-12-14', '2026-12-13'))
        self.assertEqual((y['days'], y['expected']), (4, 365))
        self.assertEqual(sum(w['expected'] for w in y['weeks']), 365)
        last = y['weeks'][-1]
        self.assertEqual((last['start'], last['days'], last['expected']), ('2026-12-07', 3, 7))
        self.assertEqual(last['worst']['date'], '2026-12-09')
        self.assertIsNone(y['weeks'][0]['worst'])
        self.assertEqual(y['counts'], {'No surplus': 1, 'Tight': 1, 'Watch': 0, 'Below watch': 2})
        self.assertEqual([r['date'] for r in y['tight']], ['2026-09-09', '2026-12-09'])

    def test_year_puts_notices_in_their_week_and_flags_missing_feed(self):
        rows = [emn('2026-12-07T21:15:00Z', '07:00 hrs to 12:00 hrs on Tuesday 08/12/2026')]
        y = h.past_year({}, rows, self.TODAY, h.iso(NOW))
        self.assertEqual([n['date'] for n in y['weeks'][-1]['notices']], ['2026-12-08'])
        self.assertTrue(y['notices_complete'])
        self.assertFalse(h.past_year({}, rows, self.TODAY, h.iso(NOW - 3 * h.DAY))['notices_complete'])

    def test_daily_pressure_uses_releases_out_two_days_before(self):
        asked = []
        def fake(path):
            asked.append(path)
            key, value = ('surplus', 2400) if 'surplus' in path else ('nationalDemand', 42000)
            return [{'forecastDate': '2026-07-09', 'publishTime': '2026-07-07T10:00:00Z', key: value},
                    {'forecastDate': '2026-07-10', 'publishTime': '2026-07-07T10:00:00Z', key: 1}]
        with patch.object(h, 'get', side_effect=fake):
            self.assertEqual(h.day_pressure(date(2026, 7, 9)), {'2026-07-09': [42000, 2400]})
            self.assertEqual(h.day_pressure(date(2026, 7, 11)), {})
        self.assertTrue(all('publishTime=2026-07-07T11:00:00Z' in p for p in asked[:2]))

    def test_notices_after_download_cutoff_are_unconfirmed_not_active(self):
        window = '18:00 to 20:00 on 12/08/2026'
        issued = emn('2026-08-12T06:21:00Z', window, shortfall=1200)
        cancelled = emn('2026-08-12T11:57:00Z', window, cancelled=True)
        def day(rows, cutoff):
            year = h.past_year({}, rows, self.TODAY, cutoff)
            return next(n for w in year['weeks'] for n in w['notices'])
        partial = day([issued], '2026-08-12T08:00:00Z')
        self.assertIsNone(partial['in_force'])
        self.assertIsNone(partial['windows'][0]['at_start'])
        self.assertIs(day([issued, cancelled], h.iso(NOW))['in_force'], False)
        self.assertIs(day([issued], '2026-08-12T17:01:00Z')['in_force'], True)

    def test_cold_pressure_outage_yields_to_live_data_and_resumes(self):
        seen = []
        newest = self.TODAY - h.DAY
        def slow(day):
            seen.append(day)
            if day == newest:
                return {day.isoformat(): [40000, 3000]}
            raise h.FetchError('offline')
        with TemporaryDirectory() as tmp, patch.object(h, 'CACHE', Path(tmp)/'cache.json'), \
                patch.object(h, 'get', return_value=[]), patch.object(h, 'day_pressure', side_effect=slow):
            with patch.object(h, 'get_notices', side_effect=lambda now: seen.append('current') or []):
                first = h.history(now=NOW)
            self.assertEqual(seen[0], 'current')
            self.assertLessEqual(len(seen), 7)
            self.assertEqual(first['past_year']['days'], 1)
            self.assertEqual(json.loads(h.CACHE.read_text())['pressure'][newest.isoformat()], [40000, 3000])
            seen.clear()
            h.history(now=NOW)
            self.assertNotIn(newest, seen)
            self.assertIn(newest - h.DAY, seen)
            self.assertLessEqual(len(seen), 3)

    def test_slow_successful_backfill_stops_scheduling_and_resumes(self):
        saved = {}
        with patch.object(h, 'monotonic', side_effect=[0, 1, 45]), \
                patch.object(h, 'day_pressure', side_effect=lambda d: {str(d): [42000, 2300]}):
            h.backfill_pressure(saved, self.TODAY)
        self.assertEqual(set(saved), {'2026-12-11', '2026-12-12', '2026-12-13'})
        with patch.object(h, 'monotonic', side_effect=[0, 1, 45]), \
                patch.object(h, 'dataset', return_value=[]) as fetch:
            notices = h.collect_notices({}, NOW)
        self.assertEqual(fetch.call_count, 1)
        self.assertEqual(notices['to'], h.iso(fetch.call_args.args[2]))

    def test_notice_download_stops_at_the_first_gap(self):
        seen = []
        def fake(name, lo, hi):
            seen.append(lo)
            if len(seen) == 3:
                raise h.FetchError('offline')
            return [emn(h.iso(lo), 'unknown'), dict(publishTime='x', warningType='OTHER', warningText='')]
        with patch.object(h, 'dataset', side_effect=fake):
            saved = h.collect_notices({}, NOW)
        self.assertEqual(len(saved['rows']), 2)
        self.assertEqual(saved['to'], h.iso(seen[2]))
        with patch.object(h, 'dataset', return_value=[]) as call:
            again = h.collect_notices(saved, NOW)
        self.assertEqual(again['to'], h.iso(NOW))
        self.assertEqual(len(again['rows']), 2)
        self.assertEqual(call.call_args_list[0].args[1], seen[2] - h.DAY)
