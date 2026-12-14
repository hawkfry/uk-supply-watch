import unittest
from datetime import datetime, timezone, timedelta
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
