"""HISTORICAL PUMP RADAR. Public hourly closes. No orders or Telegram access."""
import json,time,math,sqlite3,statistics,urllib.request,urllib.parse
from collections import deque
from pathlib import Path
from contextlib import closing
import storage

H=3600
WINDOW=180*24*H
CATEGORIES=(24,72,168)
ROOT=Path('runtime')
watch={}

def features(seq,i):
    if i<25 or seq[i][0]-seq[i-25][0]!=25*H:return {}
    prior=seq[i-24:i]
    baseline=statistics.mean(x[2] for x in prior)
    closes=[x[1] for x in prior]
    # Count contiguous closes inside a 5% range, capped at 72 hours.
    low=high=seq[i][1]
    hours=0
    for j in range(i,max(-1,i-72),-1):
        stamp,c,v=seq[j]
        if stamp!=seq[i][0]-(i-j)*H or v<=0:break
        low,high=min(low,c),max(high,c)
        if high>low*1.05:break
        hours+=1
    base=sum(x[2] for x in prior[:18])/18
    return dict(accumulationHours=hours,volume6hRatio=sum(x[2] for x in prior[18:])/6/base if base else None,
                day=100*(seq[i][1]/seq[i-24][1]-1),rv=seq[i][2]/baseline if baseline else None,
                width=100*(max(closes)/min(closes)-1),breakout=seq[i][1]>max(closes),
                fundamental=None)

def detect(seq):
    """Rows are (available-at close UTC, price, volume). Online state, no later bars in entry features."""
    lows={n:deque() for n in CATEGORIES}
    events=[]
    active=None
    last=None
    reset=0
    for i,(t,c,v) in enumerate(seq):
        if last is None or t-last!=H or v<=0 or seq[i-1][2]<=0:
            for q in lows.values():q.clear()
            last=t
            continue
        last=t
        prev=seq[i-1][1]
        sustained=min(c,prev)
        floor=max(c,prev)
        hits={}
        for n,q in lows.items():
            while q and q[0][0]<t-n*H:q.popleft()
            if q and sustained>=2*q[0][1]:
                start,base,j=q[0]
                hits[str(n)]=dict(start=start,base=base,confirmed=t,multiple=sustained/base,
                    pct=100*(sustained/base-1),hours=(t-start)//H)
            while q and q[-1][1]>=floor:q.pop()
            q.append((t,floor,i))
        if active:
            if sustained>active['peak']:
                active.update(peak=sustained,peakTime=t,correctionPct=0)
            active['correctionPct']=max(active['correctionPct'],100*(1-floor/active['peak']))
            if floor<=.70*active['peak'] and t-active['confirmed']>=24*H:
                active['reset']=t
                active=None
                for q in lows.values():q.clear()
                reset=t
                continue
        if not hits:continue
        if active is None:
            first=max(hits.values(),key=lambda z:z['multiple'])
            j=i-first['hours']
            active=dict(confirmed=t,start=first['start'],base=first['base'],peak=sustained,peakTime=t,
                        correctionPct=0,categories={},before=features(seq,j-1),atTrigger=features(seq,i))
            events.append(active)
        for n,z in hits.items():
            old=active['categories'].get(n)
            if old is None or old['multiple']<z['multiple']:
                active['categories'][n]=z
        active['risePct']=100*(active['peak']/active['base']-1)
        active['durationHours']=(active['peakTime']-active['start'])//H
    # Post-peak drawdown is descriptive only. Never used to select historical trades.
    for e in events:
        p=e['peakTime']
        later=[z for z in seq if p<z[0]<=p+72*H]
        e['post72Pct']=None
        if len(later)==72 and all(z[2]>0 for z in later):
            e['post72Pct']=max(0,100*(1-min(max(a[1],b[1]) for a,b in zip(later,later[1:]))/e['peak']))
    return events

def known(events,at):
    return sum(at-WINDOW<=e['start'] and e['confirmed']<=at for e in events)

def local(db,s):
    from archive import aggregate
    data=db.execute('select t,o,h,l,c,v from bars where symbol=? order by t',(s,)).fetchall()
    return [(t+H,c,v) for t,o,h,l,c,v in aggregate(data,60)]

def summary(seq,end):
    events=detect(seq)
    valid=[e for e in events if e['start']>=end-WINDOW and e['confirmed']<=end]
    current=features(seq,len(seq)-1) if seq and seq[-1][0]==end else {}
    compare={}
    for field in ('day','rv','width','accumulationHours','volume6hRatio'):
        vals=[e['before'][field] for e in valid if e['before'].get(field)!=None]
        if vals and current.get(field)!=None:
            compare[field]=dict(priorMedian=statistics.median(vals),current=current[field])
    return dict(asOf=end,last=seq[-1][0] if seq else None,hours=sum(end-WINDOW<t<=end for t,_,_ in seq),
                events=valid,count=len(valid),threeX=sum(any(z['multiple']>=3 for z in e['categories'].values()) for e in valid),
                current=current,comparison=compare)

def fetch(s,start,end):
    from archive import parse
    url='https://api.gateio.ws/api/v4/futures/usdt/candlesticks?'+urllib.parse.urlencode(
        dict(contract=s,interval='1h',**{'from':start,'to':end-1}))
    req=urllib.request.Request(url,headers={'X-Gate-Size-Decimal':'1'})
    with urllib.request.urlopen(req,timeout=10) as r:
        if not r.url.startswith('https://api.gateio.ws/'):raise ValueError('host')
        rows=json.loads(r.read(2000000))
    result={}
    for row in rows:
        t,o,h,l,c,v=parse(row)
        if not start<=t<end or t%H or t in result:raise ValueError('time')
        result[t]=(s,t+H,c,v)
    return list(result.values())

def update(db,s,end,sleep=time.sleep):
    start=end-WINDOW-192*H
    have={z[0]-H for z in db.execute('select t from candles where s=? and t>? and t<=?',(s,start,end))}
    db.execute('create table if not exists gaps(s text,t integer,retry integer,primary key(s,t)) without rowid')
    deferred={t for t, in db.execute('select t from gaps where s=? and retry>?',(s,end))}
    missing=[t for t in range(start,end,H) if t not in have and t not in deferred]
    while missing:
        a=missing[0]
        b=min(end,a+900*H)
        sleep(1.25)
        rows=fetch(s,a,b)
        have.update(r[1]-H for r in rows)
        with db:
            db.executemany('insert or ignore into candles values(?,?,?,?)',rows)
            db.executemany('insert or replace into gaps values(?,?,?)',[(s,t,end+24*H)
                for t in range(a,b,H) if t not in have and t<end-2*H])
        missing=[t for t in missing if t>=b]
    with db:
        db.execute('delete from candles where s=? and t<=?',(s,start))
        db.execute('delete from gaps where s=? and (t<? or retry<=?)',(s,start,end))
    return db.execute('select t,c,v from candles where s=? and t<=? order by t',(s,end)).fetchall()

def fundamentals(db,s,at):
    # Both publication and first local observation must precede the historical cutoff.
    rows=db.execute('select published,source from evidence where s=? and published between ? and ? and observed<=?',
                    (s,at-86400,at,at)).fetchall()
    return sorted({source for _,source in rows}) or None

def similarity(record):
    # Queue ranking only. No impact on confirmation or risk.
    if not record or record.get('count',0)<2:return 0
    votes=0
    for name in ('width','volume6hRatio','accumulationHours'):
        pair=record.get('comparison',{}).get(name)
        if pair and pair['priorMedian']>0 and .75<=pair['current']/pair['priorMedian']<=1.25:
            votes+=1
    return votes if votes>=2 else 0

def capture(db,rows,now):
    samples=[]
    for row in rows:
        x=row['micro']
        if not (row.get('contract') and 0<=now-x.get('oiTime',0)<=610
                and 0<=now-x.get('book_ticker',0)<15 and x.get('openInterest') and x.get('rate') is not None):continue
        samples.append((row['symbol'],int(now)//H,int(now),x['openInterest'],x['rate']))
    with db:
        db.executemany('insert or replace into derivatives values(?,?,?,?,?)',samples)

def enrich_event(db,s,event):
    at=event['start']-H
    before=event['before']
    before['fundamental']=fundamentals(db,s,at)
    before['catalysts']=[dict(published=t,source=k,url=url) for t,k,url in db.execute(
        'select published,source,url from evidence where s=? and published between ? and ? and observed<=? order by published desc limit 5',(s,at-86400,at,at))]
    before['derivatives']=[dict(t=t,oi=oi,funding=rate) for t,oi,rate in db.execute(
        'select t,oi,rate from derivatives where s=? and slot between ? and ? and t between ? and ? order by t',
        (s,at//H-24,at//H,at-86400,at))]

def observe(db,now):
    import atlas_discovery as discovery,re
    from datetime import datetime
    items=[]
    for key,group in discovery.cache.copy().items():
        if key!='listings' and not key.startswith('news:'):continue
        for row in group:
            try:
                t=datetime.fromisoformat((row.get('release') or row['updated']).replace('Z','+00:00'))
                if not t.tzinfo or not 0<=now-t.timestamp()<86400:continue
                if key=='listings':
                    names=re.findall(r'\(([A-Z0-9]{2,18})\)',row['title'])
                    if len(names)!=1:continue
                    asset=names[0]
                else:asset=key.split(':')[1]
                items.append((asset+'_USDT',row['url'],int(t.timestamp()),int(now),key))
            except (ValueError,TypeError,KeyError,AttributeError):continue
    with db:
        db.executemany('insert or ignore into evidence values(?,?,?,?,?)',items)
        db.execute('delete from evidence where observed<?',(now-WINDOW-86400,))

def worker(status):
    import atlas_radar as radar
    global watch
    folder=ROOT/'pump180'
    folder.mkdir(exist_ok=True)
    path=folder/'repeat.json'
    try:records=json.loads(path.read_bytes())['records']
    except (OSError,ValueError,KeyError):records={}
    due={}
    with closing(sqlite3.connect(folder/'cache.sqlite')) as db:
        db.execute('create table if not exists candles(s text,t integer,c real,v real,primary key(s,t)) without rowid')
        db.execute('create table if not exists evidence(s text,url text,published integer,observed integer,source text,primary key(s,url)) without rowid')
        db.execute('create table if not exists derivatives(s text,slot integer,t integer,oi real,rate real,primary key(s,slot)) without rowid')
        refreshed=sampled=saved=0
        while True:
            now=time.time()
            if now-sampled>=10:
                capture(db,radar.latest.get('rows',[]),now)
                sampled=now
            if now-refreshed>=300:
                db.execute('delete from derivatives where slot<?',((now-WINDOW)//H-25,))
                observe(db,now)
                refreshed=now
            stamp,active=radar.contract_index
            if not active or not 0<=now-stamp<150 or radar.pause>time.monotonic():
                time.sleep(10)
                continue
            end=int(now-60)//H*H
            watch={k:v for k,v in records.items() if k in active and v.get('count',0)>=2 and
                   0<=end-v.get('last',0)<=H and 0<=end-v['asOf']<=H and v.get('oldest',0)>=end-WINDOW}
            targets=[s for s in active if due.get(s,0)<=now and records.get(s,{}).get('asOf')!=end]
            status['pump180']=dict(active=len(active),updated=sum(records.get(s,{}).get('asOf')==end for s in active),
                                   repeat=len(watch),pending=len(targets))
            if not targets:
                time.sleep(15)
                continue
            pool=radar.universe[1]
            s=min(targets,key=lambda k:(records.get(k,{}).get('asOf',0),-radar.strategy.pump_priority(pool.get(k,{})),k))
            try:
                seq=update(db,s,end)
                item=summary(seq,end)
                for event in item['events']:
                    enrich_event(db,s,event)
                item['current']['fundamental']=fundamentals(db,s,end)
                item['comparison']['fundamental']=dict(current=item['current']['fundamental'],
                    before=[e['before']['fundamental'] for e in item['events']])
                import hashlib
                key=hashlib.sha256(s.encode()).hexdigest()[:24]
                storage.atomic(folder/(key+'.json'),dict(symbol=s,**item))
                records[s]=dict(asOf=end,last=item['last'] or 0,hours=item['hours'],count=item['count'],
                                oldest=min((e['start'] for e in item['events']),default=0),threeX=item['threeX'],file=key+'.json',comparison=item['comparison'])
                if item['count']>=2 and item['last']==end:watch[s]=records[s]
                if now-saved>=30 or len(targets)==1:
                    storage.atomic(path,dict(utc=time.time(),records=records,watchlist=sorted(watch)))
                    saved=now
            except Exception as e:
                due[s]=time.time()+1800
                status['pump180Error']=dict(symbol=s,type=type(e).__name__,code=getattr(e,'code',None))
                if getattr(e,'code',None)==429:time.sleep(max(120,int(e.headers.get('Retry-After') or 120)))
                else:time.sleep(10)
            time.sleep(.5)


def report(arg,now):
    from datetime import datetime,timezone
    import hashlib
    def day(t):
        return datetime.fromtimestamp(t,timezone.utc).strftime('%d.%m.%Y %H:%M')
    if not arg:
        names=sorted((s for s in watch.copy() if context(s,now)),key=lambda s:-watch.get(s,{}).get('count',0))
        return '180 gün · tekrar radarı · /tekrar BTC\n'+(', '.join(names[:40]) or 'Güncel, doğrulanmış tekrar yok.')
    s=arg.split()[0].upper().removesuffix('_USDT')+'_USDT'
    path=ROOT/'pump180'/(hashlib.sha256(s.encode()).hexdigest()[:24]+'.json')
    try:data=json.loads(path.read_bytes())
    except (OSError,ValueError):return s+' · Geçmiş henüz alınamadı.'
    if data['symbol']!=s or not 0<=now-data['asOf']<2*H+60:return s+' · Geçmiş güncel değil.'
    lines=[f"{s} · {data['hours']}/4320 saat · {data['count']} bağımsız hareket · UTC"]
    for e in reversed(data['events']):
        b=e['before']
        lines.append(f"{day(e['start'])} → {day(e['peakTime'])} · +%{e['risePct']:.1f} · {e['durationHours']} saat")
        ratio=b.get('volume6hRatio')
        lines.append(f"Birikim {b.get('accumulationHours','—')} saat · 6s/18s hacim "+(f'{ratio:.2f}×' if ratio is not None else '—'))
        samples=b.get('derivatives',[])
        if samples:
            a,z=samples[0],samples[-1]
            lines.append(f"OI {a['oi']:.5g} → {z['oi']:.5g} · Funding {a['funding']:.3%} → {z['funding']:.3%} ({len(samples)} gözlem)")
        else:lines.append('Tarihsel OI ve funding yok.')
        for item in b.get('catalysts',[]):
            lines.append(f"{day(item['published'])} · {item['source']} · {item['url']}")
    for k,label in [('width','Bant %'),('volume6hRatio','Hacim oranı'),('accumulationHours','Birikim (saat)')]:
        pair=data['comparison'].get(k)
        if pair:lines.append(f"{label} · geçmiş medyan {pair['priorMedian']:.2f} / şimdi {pair['current']:.2f}")
    return '\n'.join(lines)

def context(s,now):
    item=watch.get(s)
    return item if item and 0<=now-item['asOf']<2*H+60 and item.get('oldest',0)>=now-WINDOW else None

