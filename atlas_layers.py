"""Read-only rotation. Every market has its own attempt and success clocks."""
import json, time, threading, math
from pathlib import Path
from collections import Counter,defaultdict
from concurrent.futures import ThreadPoolExecutor
import storage

periods={1:'1m',5:'5m',15:'15m',60:'1h',240:'4h',1440:'1d'}
props=('XAU','XAG','BTC','ETH')
history={}
gate_lock=threading.Lock()
next_request=0
highlights={}
deep_times={}
prop_frames={}


def pace(r):
    global next_request
    with gate_lock:
        time.sleep(max(0,max(next_request,r.pause)-time.monotonic()))
        next_request=time.monotonic()+.19


def failure(exc):
    if getattr(exc,'code',None):return 'HTTP '+str(exc.code)
    if isinstance(exc,ValueError):
        return str(exc) if str(exc) in ('gap','duplicate','no trades','rollover','stale book','contract','cross','finite','history','stale') else 'geçersiz veri'
    return type(exc).__name__


def scan(spot,fut,old,now,rejected=None):
    import atlas_radar as r,re
    pool=defaultdict(dict)
    def reject(key,reason):
        if rejected is not None:rejected.append((key,reason))
    for kind,rows in [('spot',spot),('future',fut)]:
        for i,z in enumerate(rows):
            key=kind+'/'+str(i)
            try:
                s=z['contract' if kind=='future' else 'currency_pair']
                key=kind+'/'+str(s)
                if not isinstance(s,str) or not re.fullmatch(r'\w+_[A-Za-z0-9]+',s):
                    reject(key,'filtre · sembol');continue
                if kind=='spot' and re.search(r'[235][LS]$',s.rsplit('_',1)[0]):
                    reject(key,'leveraged token');continue
                if kind in pool.get(s,{}):reject(key,'filtre · tekrar');continue
                values={}
                for field,value in [('fiyat',z.get('last')),('alış',z.get('highest_bid')),('satış',z.get('lowest_ask')),
                    ('hacim',z.get('quote_volume') if kind=='spot' else z.get('volume_24h_quote') or z.get('volume_24h_settle')),('değişim',z.get('change_percentage'))]:
                    try:values[field]=r.num(value)
                    except (TypeError,ValueError):reject(key,'eksik · '+field);break
                else:
                    c,bid,ask,vol,change=values.values()
                    if c<=0:reject(key,'filtre · fiyat');continue
                    if not 0<bid<=ask:reject(key,'filtre · geçersiz defter');continue
                    if vol<=0:reject(key,'filtre · hacim yok');continue
                    t,p,v=old.get((kind,s),(now,c,vol))
                    old[kind,s]=now,c,vol
                    fresh=0<now-t<=150
                    move=100*(c/p-1) if fresh else 0
                    growth=vol/v-1 if fresh else 0
                    try:
                        high,low=map(r.num,(z['high_24h'],z['low_24h']))
                        amplitude=100*(high/low-1) if high>=low>0 else None
                    except (KeyError,ValueError,TypeError):amplitude=None
                    pool[s][kind]=dict(last=c,day=change,move=move,volume=vol,spread=1e4*(ask-bid)/bid,
                        range24=amplitude,observed=fresh,growth=growth,
                        priority=abs(move)*4+max(0,growth)*200+(8 if fresh and growth>.005 and abs(move)<.6 else 0)+min(5,abs(change)/10))
            except (KeyError,TypeError,AttributeError):reject(key,'eksik · kayıt')
    return pool


def enrich(f,rows,series,n):
    recent=rows[-21:-1]
    f['previousBos']=series[-2]['bos'] if len(series)>1 and series[-2]['t']==f['t']-n*60 else 0
    tol=.12*f['atr']
    f.update(high=rows[-1][2],low=rows[-1][3],open=rows[-1][1],
        eqHigh=sum(abs(x[2]-f['resistance'])<=tol for x in recent)>=2,
        eqLow=sum(abs(x[3]-f['support'])<=tol for x in recent)>=2,
        mss=f['choch'] if abs(f['c']-rows[-1][1])>=.8*f['atr'] else 0,
        events=[[a['t'],'CHoCH' if a['choch'] else 'BOS',a['resistance'] if a['bos']>0 else a['support']]
                for a in series[-60:] if a['bos']][-4:])
    for minutes in (1,3,5,15,60,240,1440):
        k=minutes//n
        if k and minutes%n==0 and len(rows)>k and rows[-1][0]-rows[-1-k][0]==60*minutes:
            f.setdefault('changes',{})[str(minutes)]=100*(f['c']/rows[-1-k][4]-1)
    if n==60:
        day=f['t']//86400*86400
        sessions={}
        for name,a,b in [('Asya',0,8),('Londra',8,16),('New York',13,22)]:
            part=[x for x in rows if day+a*3600<=x[0]<day+b*3600]
            if part and part[0][0]==day+a*3600 and len(part)==min(b-a,(f['t']-day)//3600-a):
                sessions[name]=[min(x[3] for x in part),max(x[2] for x in part)]
        f['sessions']=sessions
    return f


def technical(base,s,n,chart=None):
    import atlas_radar as r
    end=int(time.time()-3)//(60*n)*(60*n)
    data,rows=r.closed_bars(base,s,n,end)
    if chart is not None:chart.extend(rows)
    return data[-1].copy()


def inspect(pair):
    base,s=pair
    out=dict(checked=time.time(),frames={},errors={})
    for n in (5,15,60):
        try:
            f=technical(base,s,n)
            out['frames'][periods[n]]={k:f[k] for k in ('t','c','trend','rv','rsi','bos','adx','atr')}
        except Exception as e:out['errors'][periods[n]]=failure(e)
    return ''.join(pair),out


def rotation(status):
    import atlas_radar as r
    path=Path('runtime/gate_charts.json')
    try:results=json.loads(path.read_bytes())['markets']
    except (ValueError,OSError,KeyError):results={}
    active=set()
    markets={}
    failures={}
    extras={}
    refresh=save=attempts=success=cycles=0
    visited=set()
    started=time.time()
    first={}
    completed=set()
    with ThreadPoolExecutor(3) as pool:
        while True:
            try:
                now=time.time()
                if now>=refresh:
                    for base in r.CHART_BASES:
                        try:
                            tickers=r.get(base+'tickers')
                            markets[base]=r.chart_markets(base,tickers)
                            if base not in (r.S,r.F):
                                excluded=[]
                                extra=scan([],tickers,history,now,excluded)
                                extras[base]=(len(tickers),len(extra))
                                storage.atomic('runtime/extra_'+base.replace('/','_')+'.json',dict(utc=now,markets=extra,rejected=excluded))
                            failures.pop(base,None)
                        except Exception as e:
                            failures[base]=failure(e)
                            extras.pop(base,None)
                    status['extraCoverage']=[sum(v[i] for v in extras.values()) for i in range(2)]
                    active=set().union(*markets.values())
                    visited.intersection_update(active)
                    for pair in active:first.setdefault(''.join(pair),now)
                    refresh=now+300
                if not active:
                    status['chartScan']='Piyasa listesi alınamadı'
                    time.sleep(15);continue
                pending=sorted(active-visited,key=lambda p:(results.get(''.join(p),{}).get('checked',0),p))
                if not pending:
                    cycles+=1;visited.clear();continue
                batch=pending[:3]
                for key,out in pool.map(inspect,batch):
                    attempts+=1
                    old=results.get(key,{})
                    out['lastSuccess']=old.get('lastSuccess')
                    if len(out['frames'])>=2:
                        success+=1
                        completed.add(key)
                        out['lastSuccess']=time.time()
                    out['quality']='OK' if len(out['frames'])>=2 else 'STALE'
                    if out['quality']=='STALE':
                        out['previous']=old.get('previous') or old.get('frames',{})
                    f=out['frames'].get('5m')
                    if f:
                        out.update(f)
                        if f['rv']>=1.6 or f['bos']:highlights[key.split('/')[-1]]=time.time()
                    results[key]=out
                visited.update(batch)
                waited={k:max(0,time.time()-(results.get(k,{}).get('lastSuccess') or first[k])) for k in map(''.join,active)}
                missing=[k for k in waited if k not in completed]
                status['rotation']=dict(unique=len(waited)-len(missing),missing=len(missing),oldest=max(waited,key=waited.get),maxWait=int(max(waited.values())),elapsed=int(time.time()-started),total=len(active),visited=len(visited),attempts=attempts,success=success,cycles=cycles,failedSources=len(failures))
                status['chartScan']=f"{len(visited)}/{len(active)} · çoklu analiz {success}/{attempts} · tur {cycles}"
                if now>=save:
                    storage.atomic(path,dict(utc=now,markets=results,errors=failures,missing=missing))
                    save=now+30
            except Exception as e:
                status['chartScan']=failure(e)
                time.sleep(10)


def prop_worker(status):
    import atlas_radar as r
    with ThreadPoolExecutor(3) as executor:
        while True:
            def fetch(a):
                try:prop_frames[a]=technical(r.F,a+'_USDT',1)
                except Exception as e:status['prop'+a]=failure(e)
                else:status.pop('prop'+a,None)
            list(executor.map(fetch,props))
            time.sleep(max(5,65-time.time()%60))


def contextual_targets(pool,now):
    import atlas_discovery as discovery
    c=discovery.cache
    dex=c.get('dex',{})
    watch=set()
    if 0<=now-dex.get('utc',0)<900:
        for pair in dex.get('matched',[]):
            if pair['boost']:continue
            tx=pair['trades']
            a,b=tx['m5'],tx['h1']
            if None in (*a.values(),*b.values()):continue
            if a['buys']>a['sells'] and sum(a.values())>=10 and sum(a.values())*12>2*sum(b.values()):
                watch.add(pair['gate']+'_USDT')
    if now-discovery.health.get('GateNews',{}).get('t',0)<1800:
        import re
        for item in c.get('listings',[]):
            for base in re.findall(r'\(([A-Z0-9]{2,24})\)',item['title']):watch.add(base+'_USDT')
    return watch.intersection(pool)


def choose(pool,seen,leaders,early,quiet,small,pumps,listed,follow,now):
    # Reserve two oldest symbols before any ranked queue. Stable priority on ties.
    order=[]
    try:context=contextual_targets(pool,now)
    except (TypeError,ValueError,KeyError,AttributeError,IndexError):context=set()
    paired=[s for s in leaders if isinstance(pool,dict) and 'future' in pool[s] and 'spot' in pool[s]]
    recent=[s for s,t in highlights.copy().items() if 0<=now-t<600]
    for seq,count in [(pool,2),(follow,2),(paired[:16],3),(quiet[:20],2),(pumps,2),(listed,1),
                      (context,1),(small,1),(recent,3),(early[:30],3),(leaders[:60],10),(pool,12)]:
        options=[s for s in seq if s in pool and s not in order]
        order.extend(sorted(options,key=lambda s:seen.get(s,0))[:count])
    return order
