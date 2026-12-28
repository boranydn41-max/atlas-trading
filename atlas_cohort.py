"""Persistent discovery cohort. Detection is not a trade or a delivered report."""
import json, math, threading, time
from pathlib import Path
import storage

PATH=Path('runtime/research_cohort.json')
TRACK_SECONDS=7200
RETENTION=86400
lock=threading.Lock()
records={}
loaded=False

def update(state,band,pool,stamp,now,active):
    if not 0<=now-stamp<=45:return False
    changed=False
    for s,r in list(state.items()):
        if now-r['first']>=RETENTION:
            del state[s]
            changed=True
            continue
        if now-r['first']>=TRACK_SECONDS or s not in active:continue
        x=pool.get(s,{}).get('future') or {}
        try:day=float(x['day']); price=float(x['last'])
        except (KeyError,TypeError,ValueError):continue
        if not math.isfinite(day) or not math.isfinite(price) or price<=0:continue
        if stamp<=r.get('lastStamp',0):continue
        r.update(lastStamp=stamp,day=day,price=price,peakDay=max(day,r['peakDay']))
        if day>30 and not r.get('leftBand'):
            r['leftBand']=stamp
            changed=True
    for z in band:
        s=z['symbol']
        if s in state or not z.get('liquid'):continue
        state[s]=dict(symbol=s,first=stamp,firstDay=z['day'],firstPrice=z['price'],
            day=z['day'],price=z['price'],peakDay=z['day'],lastStamp=stamp,acceleration=bool(z.get('acceleration')))
        changed=True
    return changed

def active(now):
    with lock:
        return [dict(r) for r in records.values() if 0<=now-r['first']<TRACK_SECONDS]

def summary(now):
    with lock:
        rows=[dict(r) for r in records.values() if 0<=now-r['first']<RETENTION]
    return dict(t=now,detected24h=len(rows),tracking=sum(now-r['first']<TRACK_SECONDS for r in rows),
        crossed30=sum(bool(r.get('leftBand')) for r in rows),
        reached100=sum(r['peakDay']>=100 for r in rows),
        examples=sorted(rows,key=lambda r:r['first'],reverse=True)[:8])

def worker(status):
    global loaded
    import atlas_radar as radar,atlas_research_alerts as alerts
    with lock:
        if not loaded:
            if PATH.exists():
                data=json.loads(PATH.read_text())
                if not isinstance(data,dict):raise ValueError('cohort format')
                records.update(data)
            loaded=True
    last_save=0
    last_stamp=0
    while True:
        now=time.time()
        with radar.scan_lock:
            stamp,pool=radar.universe
            ct,contracts=radar.contract_index
        if stamp>last_stamp and 0<=now-stamp<=45 and 0<=now-ct<150:
            band=alerts.early_band(pool,stamp,now,contracts)
            with lock:
                changed=update(records,band,pool,stamp,now,contracts)
                if changed or now-last_save>=60:
                    storage.atomic(PATH,records)
                    last_save=now
            last_stamp=stamp
        for r in active(now):
            if r['symbol'] in pool and r['symbol'] in contracts:
                radar.tracking[r['symbol']]=max(radar.tracking.get(r['symbol'],0),now+120)
        status['researchCohort']=summary(now)
        time.sleep(5)
