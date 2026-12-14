"""Public GB demand, fixed-vintage forecast checks and NESO notices. No local grid data."""
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
import json
import math
import re
from zoneinfo import ZoneInfo

from http_fetch import fetch_bytes, FetchError

BASE = 'https://data.elexon.co.uk/bmrs/api/v1/'
UTC = timezone.utc
UK = ZoneInfo('Europe/London')
HALF = timedelta(minutes=30)
DAY = timedelta(days=1)
CACHE = Path(__file__).resolve().parent / 'data' / 'power-cache.json'
FAIL = (FetchError, ValueError, TypeError, OSError, KeyError, IndexError)


def get(path):
    raw = fetch_bytes(BASE + path, allow_hosts={'data.elexon.co.uk'}, timeout=12, max_bytes=8000000)
    rows = json.loads(raw)['data']
    if not isinstance(rows, list):
        raise ValueError('invalid series')
    return rows


def iso(t):
    return t.astimezone(UTC).strftime('%Y-%m-%dT%H:%M:%SZ')


def stamp(s):
    return datetime.fromisoformat(s.replace('Z', '+00:00'))


def number(n):
    return type(n) in (int, float) and math.isfinite(n)


def dataset(name, lo, hi):
    return get(f'datasets/{name}?publishDateTimeFrom={iso(lo)}&publishDateTimeTo={iso(hi)}&format=json')


def pair(demand, margin, target):
    # Last release available by 12:00 UK on the preceding calendar day.
    deadline = datetime.combine(date.fromisoformat(target)-DAY, datetime.min.time(), UK).replace(hour=12)
    def index(rows, key):
        return {(r['startTime'],r['publishTime']):r[key] for r in rows
                if r.get('boundary') == 'N' and number(r.get(key))
                and stamp(r['startTime']).astimezone(UK).date().isoformat() == target
                and deadline - timedelta(hours=2) <= stamp(r['publishTime']) <= deadline}
    d, m = index(demand,'nationalDemand'), index(margin,'indicatedMargin')
    return {t:[d[t,v],m[t,v]] for t,v in sorted(d.keys() & m.keys()) if d[t,v]>0 and d[t,v]+m[t,v]>0}


def forecasts(target):
    prior = datetime.combine(target-DAY, datetime.min.time(), UK).replace(hour=12)
    def series(name):
        return get(f'forecast/{name}/day-ahead/history?publishTime={iso(prior)}&format=json')
    return pair(series('demand'),series('indicated'),target.isoformat())


def windows(actual, forecast, drm, end):
    try:
        year = end.replace(year=end.year-1)
    except ValueError:
        year = end.replace(year=end.year-1,day=28)
    output = []
    for label, start in [('24h',end-DAY),('7d',end-7*DAY),('30d',end-30*DAY),('12m',year)]:
        rows, errors = [], []
        lo, hi = iso(start), iso(end)
        for t in sorted(actual):
            if not lo <= t < hi:
                continue
            mw = actual[t]
            point = dict(time=t,mw=mw)
            if t in forecast:
                expected, margin = forecast[t]
                point.update(forecast=expected, indicated=expected+margin,
                             pct=round(100*mw/(expected+margin),1))
                errors.append(abs(mw-expected))
            rows.append(point)
        matched = [r for r in rows if 'pct' in r]
        margins = [dict(time=t,mw=round(v)) for t,v in drm.items() if lo <= t < hi]
        output.append(dict(label=label, count=len(rows), expected=(end-start)//HALF,
                           peak=max(rows,key=lambda x:x['mw'],default=None),
                           high=max(matched,key=lambda x:x['mw']/x['indicated'],default=None),
                           matched=len(matched), mae=round(sum(errors)/len(errors)) if errors else None,
                           thin=min(margins,key=lambda x:x['mw'],default=None), margins=len(margins)))
    return output


def notices(rows, now):
    periods = {}
    for r in sorted(rows,key=lambda x:x['publishTime']):
        kind = r['warningType'].strip().upper()
        if kind not in ('ELECTRICITY MARGIN NOTICE','EMN'):
            continue
        issued = r['publishTime']
        body = ' '.join(r['warningText'].upper().replace('\\N',' ').split())
        cancelled = bool(re.search(r'CANCELLATION|CANCELLED|WITHDRAWN',body))
        match = re.search(r'FROM\s+(\d{1,2}):?(\d{2})\s*(?:HRS?)?\s+TO\s+(\d{1,2}):?(\d{2})\s*(?:HRS?)?\s+ON\s+(?:[A-Z]+\s+)?(\d{1,2}/\d{1,2}/\d{4})',body)
        item = dict(issued=issued,status='Cancelled' if cancelled else 'Check notice')
        key = issued
        if match:
            try:
                a,b,c,d = map(int,match.groups()[:4])
                base = datetime.strptime(match[5],'%d/%m/%Y').replace(tzinfo=UK)
                start = base.replace(hour=a,minute=b)
                end = base+DAY if (c,d)==(24,0) else base.replace(hour=c,minute=d)
                if end<=start:
                    end+=DAY
                key = iso(start)+'/'+iso(end)
                item.update(start=iso(start),end=iso(end))
                if not cancelled:
                    item['status'] = 'Scheduled' if now<start else 'Active' if now<end else 'Expired'
            except ValueError:
                pass
        periods[key] = item
    return sorted(periods.values(),key=lambda r:r['issued'],reverse=True)


def get_notices(now):
    return notices(dataset('SYSWARN',now-timedelta(days=6,hours=23,minutes=59),now),now)


def derated(lo,hi):
    rows = get(f'forecast/system/loss-of-load?from={iso(lo)}&to={iso(hi)}&format=json')
    return {r['startTime']:r['deratedMargin'] for r in sorted(rows,key=lambda r:r['publishTime'])
            if r['forecastHorizon']==1 and number(r.get('deratedMargin')) and r['publishTime'] < r['startTime']}


def rollup(actual, forecast, drm, now):
    import calendar
    end = now.replace(minute=30 if now.minute>=30 else 0,second=0,microsecond=0)
    data = windows(actual,forecast,drm,end)
    series = {}
    for item in data:
        k = item['label']
        if k=='12m':
            def ago(n):
                y,m = divmod(end.year*12+end.month-1-n,12)
                return end.replace(year=y,month=m+1,day=min(end.day,calendar.monthrange(y,m+1)[1]))
            breaks = [iso(ago(i)) for i in range(12,-1,-1)]
        else:
            width = HALF if k=='24h' else DAY
            breaks = [iso(end-i*width) for i in range(item['expected']*HALF//width,-1,-1)]
        buckets = [None]*(len(breaks)-1)
        import bisect
        for t,mw in actual.items():
            i = bisect.bisect_right(breaks,t)-1
            if 0<=i<len(buckets) and (not buckets[i] or mw>buckets[i]['mw']):
                buckets[i] = dict(time=t,mw=mw,forecast=forecast[t][0] if t in forecast else None)
        series[k] = buckets
    return dict(end=iso(end),windows=data,series=series)


def record(archive, issued, rows):
    for r in rows:
        k = r['date']
        if k not in archive or archive[k]['pct'] < r['use_pct']:
            archive[k] = dict(issued=issued,forecast=r['demand_mw'],pct=r['use_pct'],spare=r['spare_mw'])


def old_peak(archive, actual, today):
    past = [k for k in archive if k < today]
    if not past:
        return None
    k = max(past,key=lambda t: archive[t]['pct'])
    observed = [v for t,v in actual.items() if stamp(t).astimezone(UK).date().isoformat()==k]
    return dict(archive[k],date=k,outturn=max(observed,default=None))


def history(now=None, days=(), prior=None):
    now = now or datetime.now(UTC)
    today = now.astimezone(UK).date()
    cutoff = iso(now-368*DAY)
    try:
        cache = json.loads(CACHE.read_text())
    except (OSError,ValueError):
        cache = {}
    actual, drm, fc = ({k:v for k,v in cache.get(name,{}).items() if k>=cutoff}
                       for name in ('actual','drm','forecast'))
    def pull(job):
        name,lo,hi = job
        try:
            if name=='actual':
                rows = dataset('INDO',lo,hi)
                return name,{r['startTime']:r['demand'] for r in sorted(rows,key=lambda r:r['publishTime'])
                             if number(r.get('demand')) and r['demand']>0 and stamp(r['startTime'])+HALF<=now}
            if name=='drm':
                return name,derated(lo,hi)
            return name, forecasts(lo)
        except FAIL:
            return name,{}
    def load(jobs):
        with ThreadPoolExecutor(max_workers=3) as pool:
            for name,rows in pool.map(pull,jobs):
                {'actual':actual,'drm':drm,'forecast':fc}[name].update(rows)
    jobs=[]
    for name,step,records in [('actual',26,actual),('drm',6,drm)]:
        first = max(now-368*DAY,stamp(max(records))-DAY) if records else now-368*DAY
        while first<now:
            last = min(first+step*DAY,now)
            jobs.append((name,first,last));first=last
    load(jobs)
    dates = {today-i*DAY for i in range(32)}
    for row in windows(actual,fc,drm,now.replace(minute=0,second=0,microsecond=0)):
        if row['peak']:
            dates.add(stamp(row['peak']['time']).astimezone(UK).date())
    have = {stamp(t).astimezone(UK).date() for t in fc}
    load([('forecast',d,None) for d in sorted(dates-have)])
    CACHE.parent.mkdir(exist_ok=True)
    tmp = CACHE.with_suffix('.json.tmp')
    tmp.write_text(json.dumps(dict(actual=actual,drm=drm,forecast=fc)))
    tmp.replace(CACHE)
    out = rollup(actual,fc,drm,now)
    try:
        out['notices'] = get_notices(now)
    except FAIL:
        out['notices'] = None
    archive = {k:v for k,v in (prior or {}).items() if k>=cutoff[:10]}
    record(archive,today.isoformat(),days)
    out['archive'] = archive
    out['past_peak'] = old_peak(archive, actual, today.isoformat())
    try:
        rows = get(f'forecast/system/loss-of-load?from={iso(now-HALF)}&to={iso(now+DAY)}&format=json')
        out['forward_margin'] = {r['startTime']:r['deratedMargin'] for r in sorted(rows,key=lambda r:r['publishTime'])
                                 if number(r.get('deratedMargin')) and r['publishTime'] <= iso(now) < r['startTime']}
    except FAIL:
        out['forward_margin'] = None
    out['checked'] = iso(now)
    return out


def alerts(state, now, warnings, power, drm):
    """Daily dedup per feed. Escalate on lost headroom; recognise withdrawn notices."""
    lines = []
    def when(t):
        return stamp(t).astimezone(UK).strftime('%a %d %b %H:%M')
    for n in warnings or []:
        key = 'notice:' + n.get('start', n['issued']) + '/' + n.get('end','')
        status = n['status']
        seen = state.get(key)
        if status in ('Active','Scheduled') and seen!='sent':
            lines.append(f"NESO margin notice: {when(n['start'])} to {when(n['end'])} UK.")
            state[key]='sent'
        elif status=='Cancelled' and seen=='sent':
            lines.append(f"NESO cancelled the notice for {when(n['start'])} UK.")
            state[key]='cancelled'
        elif status=='Check notice' and not seen and now-stamp(n['issued']) < timedelta(hours=24):
            lines.append(f"Check NESO margin notice issued {when(n['issued'])} UK. Window unclear.")
            state[key]='sent'
    risks = {}
    def candidate(source, t, spare, pct=None):
        if len(t)>10:
            if stamp(t)+HALF <= now:
                return
            day = stamp(t).astimezone(UK).date()
            label = when(t)+' UK'
        else:
            day = date.fromisoformat(t)
            label = day.strftime('%a %d %b')
        if day < now.astimezone(UK).date() or (spare>=3000 and (pct is None or pct<95)):
            return
        key = f'{source}:{day}'
        rank = 3 if spare<=0 else 2 if spare<1000 or (pct or 0)>=98 else 1
        if rank <= state.get(key,0):
            return
        amount = f"{abs(spare)/1000:.2f} GW " + ('shortfall' if spare < 0 else 'left')
        note = f"{source} · {label}: " + (f"{pct:.1f}% · " if pct is not None else '') + amount + '.'
        risks[key] = max(risks.get(key,(0,0,'')),(rank,-spare,note))
    for r in power.get('days',[]):
        candidate('Daily forecast after reserves',r['date'],r['spare_mw'],r['use_pct'])
    for r in power.get('slots',[]):
        candidate('Indicated forecast',r['date'],r['spare_mw'],r['use_pct'])
    for t,mw in drm.items():
        candidate('De-rated margin forecast',t,mw)
    for k,(rank,_,note) in risks.items():
        lines.append(note)
        state[k] = rank
    return lines


def snapshot_alerts(state, now, board):
    history = board.get('power_history') or {}
    if not history.get('checked'):
        return []
    checked = stamp(history['checked'])
    if checked > now or checked.astimezone(UK).date() != now.astimezone(UK).date():
        return []
    power = (board.get('spare_detail') or {}).get('power') or {}
    return alerts(state,now,history.get('notices'),power,history.get('forward_margin') or {})


def check_alerts(state_path):
    # Reuse the morning publication. Never query the feeds a second time.
    board = json.loads((Path(__file__).resolve().parent / 'docs' / 'latest.json').read_text())
    state = json.loads(state_path.read_text()) if state_path.exists() else {}
    changes = snapshot_alerts(state,datetime.now(UTC),board)
    state_path.parent.mkdir(parents=True,exist_ok=True)
    tmp = state_path.with_suffix('.tmp')
    tmp.write_text(json.dumps(state));tmp.replace(state_path)
    if changes:
        print('GB electricity · margin update')
        print('\n'.join(changes))
        print('https://hawkfry.github.io/uk-supply-watch/#electricity')
        if any('NESO' in line for line in changes):
            print('https://bmrs.elexon.co.uk/events')
