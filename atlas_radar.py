"""Public Gate v4 snapshots. No account API."""
import json, math, re, statistics, time, urllib.request, urllib.parse
from urllib.error import HTTPError
from atlas_core import frames, INTERVAL, plan
import storage, atlas_layers as layers, sys
from concurrent.futures import ThreadPoolExecutor, wait, FIRST_COMPLETED
from functools import lru_cache
from urllib.parse import quote
import atlas_strategies as strategy
from pathlib import Path
from collections import defaultdict, Counter

F='futures/usdt/'
S='spot/'
WAIT,NEAR,PENDING,OK='BEKLE','YAKIN TAKİP','TEYİT BEKLİYOR','TEYİTLİ SANAL SİNYAL'
latest={}
held=()
books={}
pause=0

def get(path,**kw):
    global pause
    layers.pace(sys.modules[__name__])
    req=urllib.request.Request('https://api.gateio.ws/api/v4/'+path+'?'+urllib.parse.urlencode(kw),
                               headers={'X-Gate-Size-Decimal':'1'})
    try:
        with urllib.request.urlopen(req,timeout=6) as r:
            if not r.url.startswith('https://api.gateio.ws/'):raise ValueError('host')
            raw=r.read()
            with scan_lock:
                traffic['bytes']+=len(raw)
                traffic['requests']+=1
            return json.loads(raw)
    except HTTPError as e:
        if e.code==429:
            pause=time.monotonic()+max(60,int(e.headers.get('Retry-After') or 60))
        raise

def num(x):
    v=float(x)
    if not math.isfinite(v):raise ValueError('finite')
    return v

screen=layers.scan

def bars(rows,side,n,now,chart=None):
    step=n*60
    end=int(now-3)//step*step
    out=[]
    for x in rows:
        if side==S:
            if str(x[-1]).lower()!='true':continue
            t=x[0]
            vals=[x[i] for i in (5,3,4,2,6)]
        else:t=x['t'];vals=[x[i] for i in 'ohlcv']
        if int(t)+step<=end:out.append((int(t),*map(num,vals)))
    out.sort()
    if len(set(x[0] for x in out))!=len(out):raise ValueError('duplicate')
    if not out or out[-1][0]+step!=end:raise ValueError('stale')
    # A new contiguous warm-up needs 51 bars plus nine further observations.
    if len(out)<60:raise ValueError('history')
    if out[-60][0]!=end-60*step:raise ValueError('gap')
    fs=list(frames(out,n))
    if len(fs)<10:raise ValueError('history')
    if fs[-1]['t']!=end:raise ValueError('stale')
    if fs[-1]['warm']<60 or fs[-10]['t']!=end-9*step:raise ValueError('gap')
    if chart is not None:
        chart.extend(out[-min(130 if n==1 else 60,fs[-1]['warm']):])
    import atlas_technical
    atlas_technical.enrich(out,fs)
    if n==5:
        fs[-1]['overlay']=[[f['t'],f['ema'][0],*f['bb'],f['rsi']] for f in fs[-60:]]
    return fs

def returns(fs):
    return {b['t']:b['c']/a['c']-1 for a,b in zip(fs,fs[1:]) if b['t']==a['t']+300}

def correlations(series):
    out={}
    for a,x in series.items():
        for b,y in series.items():
            if a>=b:continue
            ts=x.keys()&y.keys()
            if len(ts)>=30:
                try:out[a+'/'+b]=[statistics.correlation([x[t] for t in ts],[y[t] for t in ts]),len(ts)]
                except statistics.StatisticsError:pass
    return out

def classify(fs,x):
    f,p=fs[-1],fs[-2]
    c=f['c']
    high=max(x['day'],100*(c/fs[-10]['c']-1))
    tier=max([i for i in (20,50,100,200) if high>=i],default=0)
    d=-1 if tier else 1
    reasons=[]
    risks=[]
    def test(cond,label):
        if cond:reasons.append(label)
    oi=x.get('oi')
    rate=x.get('rate')
    cvd=x['cvd']
    move=c/p['c']-1
    squeeze=('short' if move>0 else 'long') if oi is not None and oi<-.005 and abs(move)>.008 else None
    if x['spread']>12 or x['volume']<1e6 or x['depth']<3000:risks.append('likidite/spread')
    if f['atr']/c>.045 or abs(x['imbalance'])>.85 or f['rv']>15:risks.append('manipülasyon riski')
    if rate is None or oi is None or x.get('basis') is None:risks.append('vadeli/spot veri eksik')
    elif abs(rate)>.001 or abs(x['basis'])>.012 or abs(oi)>.12:risks.append('funding/baz/likidasyon')
    liq=x.get('liquidations',{}).get('short_liq_usd' if d<0 else 'long_liq_usd')
    if liq is not None and num(liq)>x['volume']*.001:risks.append('liquidation')
    if squeeze or (d<0 and move>0 and (rate or 0)<0):risks.append('squeeze riski')
    test(f['rv']>=1.6,'göreli hacim')
    test(cvd*d>0,'CVD')
    test(x['imbalance']*d>.12,'derinlik')
    test(any(a['div']==d for a in fs[-8:]),'RSI uyumsuzluğu')
    test(oi is not None and oi>0,'OI artışı')
    test(d*x.get('spotMove',0)>0,'spot yönü')
    if d>0:
        width=lambda a:(a['bb'][1]-a['bb'][0])/a['c']
        test(width(p)<statistics.mean(map(width,fs[-10:-2]))*.8,'sıkışma')
        if high>=12 or f['rsi']>=75 or c>f['vwap']+3*f['atr']:risks.append('geç hareket')
        trigger=f['bos']==1 and f['rv']>=1.6 and cvd>0 and x.get('spotMove',0)>0
        stage='kırılım teyidi' if trigger else 'hareket başlangıcı' if move>0 and f['rv']>1.3 else 'birikim araştırması'
    else:
        test(f['macd'][2]<p['macd'][2],'momentum kaybı')
        test(any(a['sweep']==-1 for a in fs[-8:]),'likidite süpürmesi')
        test(any(a['choch']==-1 for a in fs[-8:]),'CHoCH')
        test(p['bos']==-1,'BOS')
        test(f['retest']==-1,'retest')
        test(cvd<0 and c<f['vwap'],'dağıtım')
        trigger=p['bos']==-1 and f['retest']==-1 and cvd<0 and move<=0 and 'momentum kaybı' in reasons
        stage='short dönüşü' if trigger else 'tükenme araştırması'
    score=len(reasons)*10
    state=WAIT if risks or score<30 else OK if trigger and score>=50 else PENDING if score>=40 else NEAR
    if d>0 and (high>=12 or f['rsi']>=75 or c>f['vwap']+3*f['atr']):stage='geç hareket'
    return dict(side=d,stage=stage,tier=tier,score=score,state=state,reasons=reasons,risks=risks,
        squeeze=squeeze,trendChange=f['trend']!=p['trend'],bar=f['t'],price=c,
        zone=[c-.3*f['atr'],c+.3*f['atr']],sl=c-d*1.5*f['atr'],tp=c+d*3*f['atr'],
        divergence=dict(cvd=move*cvd<0,oi=None if oi is None else move*oi<0,
                        funding=None if rate is None else move*rate<0))

def book(s,m):
    b=get(F+'order_book',contract=s,limit=20)
    now=time.time()
    stamp=num(b['current'])
    if abs((stamp/1000 if stamp>1e11 else stamp)-now)>6:raise ValueError('stale book')
    bid,ask=[num(b[k][0]['p']) for k in ('bids','asks')]
    if not 0<bid<=ask:raise ValueError('cross')
    a,bv=[sum(abs(num(y['s'])) for y in b[k] if abs(num(y['p'])/ref-1)<=.003)
          for k,ref in [('asks',ask),('bids',bid)]]
    def impact(levels,ref):
        remaining=10.0
        filled=0
        for level in levels:
            price=num(level['p'])
            quantity=min(remaining/price,abs(num(level['s']))*num(m['quanto_multiplier']))
            filled+=quantity
            remaining-=price*quantity
            if remaining<1e-8:return abs(10/filled/ref-1)*1e4
    return dict(buySlip10=impact(b['asks'],ask),sellSlip10=impact(b['bids'],bid),book_ticker=now,bid=bid,ask=ask,depth=min(a,bv)*bid*num(m['quanto_multiplier']),
        askDepth=a,bidDepth=bv,imbalance=(bv-a)/(bv+a),spread=1e4*(ask-bid)/bid,
        rate=num(m['funding_rate']),mark=num(m['mark_price']))

@lru_cache(maxsize=192)
def closed_bars(base,s,n,end):
    params={'contract':s} if base==F else {'currency_pair':s}
    raw=get(base+'candlesticks',interval=layers.periods[n],limit=220,**params)
    buf=[]
    data=bars(raw,base,n,end+3,buf)
    layers.enrich(data[-1],buf,data,n)

    # Cache only successful completed intervals. Keep full return history for 5m.
    return (data if n==5 else data[-1:]),buf

def detail(s,row):
    side=F if 'future' in row else S
    params={'contract':s} if side==F else {'currency_pair':s}
    chart=[]
    minutes=[]
    snapshot=time.time()
    def series(n,base=side,args=params):
        end=int(snapshot-3)//(60*n)*(60*n)
        data,buf=closed_bars(base,s,n,end)
        if n==5 and base==side:chart.extend(buf)
        if n==1 and base==side:minutes[:]=buf
        return data
    fs=series(5)
    multi={'5m':fs[-1]}
    for n in (15,30,60,240,1440):
        try:multi[INTERVAL[n]]=series(n)[-1]
        except (ValueError,KeyError,IndexError,OSError):multi[INTERVAL[n]]=None
    try:multi['1m']=series(1)[-1]
    except Exception:multi['1m']=None
    # Refresh changed intervals before obtaining the execution book.
    now=time.time()
    previous=snapshot
    snapshot=now
    for n,label in layers.periods.items():
        if int(now-3)//(60*n)==int(previous-3)//(60*n):continue
        if n==5:
            chart.clear()
            fs=series(n)
            multi[label]=fs[-1]
        else:
            try:multi[label]=series(n)[-1]
            except (ValueError,KeyError,OSError,IndexError):multi[label]=None
    x=dict(row.get('future') or row['spot'])
    import atlas_flow
    trades=atlas_flow.recent('future' if side==F else 'spot',s,time.time()) or get(side+'trades',limit=100,**params)
    flow=[]
    prices=[]
    for z in sorted(trades,key=lambda z:num(z['create_time'])):
        if 0<=time.time()-num(z['create_time'])<=90:
            if z.get('price'):prices.append(num(z['price']))
            flow.append(num(z['size']) if side==F else num(z['amount'])*(1 if z['side']=='buy' else -1))
    if 'spot' in row and side==F:
        try:
            tape=atlas_flow.recent('spot',s,time.time()) or get(S+'trades',currency_pair=s,limit=100)
            amounts=[num(z['amount'])*(1 if z['side']=='buy' else -1) for z in tape if 0<=time.time()-num(z['create_time'])<=90]
            if amounts:
                x['spotTime']=max(num(z['create_time']) for z in tape if 0<=time.time()-num(z['create_time'])<=90)
                x['spotDelta']=sum(amounts)
        except Exception:pass
    if not flow:raise ValueError('no trades')
    x.update(flowTime=max(num(z['create_time']) for z in trades if 0<=time.time()-num(z['create_time'])<=90),cvd=sum(flow),samples=len(flow),depth=0,imbalance=0)
    if len(prices)==len(flow) and len(flow)>=20:
        midpoint=len(flow)//2
        x['negativeCvd']=prices[-1]>prices[0] and sum(flow)<0
        x['buyFading']=sum(v>0 for v in flow[midpoint:])/(len(flow)-midpoint)<sum(v>0 for v in flow[:midpoint])/midpoint
    if side==S:x.update(spotDelta=sum(flow),spotTime=x['flowTime'])
    if len(flow)>=20:
        x['repeatRatio']=max(Counter(map(abs,flow)).values())/len(flow)
    m=None
    if side==F:
        if 'spot' in row:
            try:sp=series(5,S,{'currency_pair':s})
            except (ValueError,KeyError,OSError,IndexError):sp=[]
            if sp and sp[-1]['t']==fs[-1]['t']:
                x['day']=max(x['day'],row['spot']['day'])
                x.update(basis=fs[-1]['c']/sp[-1]['c']-1,spotMove=sp[-1]['c']/sp[-2]['c']-1)
        stats=get(F+'contract_stats',contract=s,interval='5m',limit=4)
        vals={int(z['time']):num(z['open_interest']) for z in stats}
        t=max(vals,default=0)
        if 0<=time.time()-t<=610 and vals.get(t-300):
            x['oiTime']=t
            x['openInterest']=vals[t]
            x['oi']=vals[t]/vals[t-300]-1
            last=next(z for z in stats if int(z['time'])==t)
            x['liquidations']={k:last.get(k) for k in ('long_liq_usd','short_liq_usd')}
        m=get(F+'contracts/'+quote(s,safe=''))
        x.update(book(s,m))
        x['fee']=num(m['taker_fee_rate'])
    else:
        b=get(S+'order_book',currency_pair=s,limit=20)
        a,v=[sum(num(z[0])*num(z[1]) for z in b[k]) for k in ('asks','bids')]
        x.update(depth=min(a,v),imbalance=(v-a)/(v+a))
    r=classify(fs,x)
    if x.get('repeatRatio',0)>.75:
        r['risks'].append('tekrarlanan boyutlar · wash trading incele')
        r['state']=WAIT
    if r['side']==1 and x.get('spotDelta',0)<=0:
        r['risks'].append('spot alımı teyitsiz')
        r['state']=WAIT
    if r['side']<0:
        if x.get('negativeCvd'):r['reasons'].append('örnek fiyat ↑ CVD ↓')
        if x.get('buyFading'):r['reasons'].append('alıcı payı azalıyor')
        if x.get('rate',0)>.0005:r['reasons'].append('yüksek funding')
        if fs[-2]['bos']==1 and fs[-1]['c']<fs[-2]['resistance']:r['reasons'].append('başarısız kırılım')
        if x.get('spotDelta',0)>0:r['risks'].append('spot alımları ters');r['state']=WAIT
    if not s.endswith('_USDT'):
        r['risks'].append('USDT dışı · yalnız izleme')
        r['state']=WAIT
    if r['side']==-1 and not any(k in r['reasons'] for k in ('CHoCH','retest','likidite süpürmesi','dağıtım')):
        r['state']=WAIT
    r['chart']=chart
    r['changes']={str(n):multi[label].get('changes',{}).get(str(n)) for n,label in INTERVAL.items() if multi.get(label)}
    if multi.get('1m'):
        r['changes'].update({k:multi['1m'].get('changes',{}).get(k) for k in ('1','3')})
    r['changes']['1440']=(row.get('future') or row['spot'])['day']
    width=lambda a:(a['bb'][1]-a['bb'][0])/a['c']
    r['priorCompression']=width(fs[-2])/max(1e-12,statistics.mean(map(width,fs[-10:-2])))
    if 'future' in row:x['futureDay']=row['future']['day']
    r['compression']=width(fs[-1])/max(1e-12,statistics.mean(map(width,fs[-10:-1])))
    if not m or m.get('name')!=s or m.get('status')!='trading' or m.get('in_delisting') or m.get('is_pre_market') or m.get('type')!='direct' or any(not f for f in multi.values()) or multi['15m']['trend']!=r['side']:
        r['risks'].append('kontrat/üst zaman teyitsiz')
        r['state']=WAIT
    if multi.get('1m') and time.time()-multi['1m']['t']>=60:
        multi['1m']=None
        r['state']=WAIT
        r['risks'].append('1m yenilenmeli')
    if time.time()-r['bar']>=300:
        r.update(state=WAIT,quality='STALE')
        r['risks'].append('5m yenilenmeli')
    if m:
        for key in ('funding_next_apply','funding_interval','quanto_multiplier','order_price_round','order_size_min','order_size_max'):
            if num(m[key])<=0:raise ValueError('contract')
    result=dict(r,symbol=s,micro=x,frames=multi,checked=time.time(),contract=m)
    if r['side']<0 and r['state']==OK:
        import atlas_notes
        if not atlas_notes.qualify(result):
            result['state']=WAIT
            result['risks'].append('tükenme teyidi yetersiz')
    if m:
        import atlas_technical,atlas_validation,atlas_global,queue
        try:
            stamp=time.time()
            result['setups']=atlas_technical.evaluate(result,stamp,atlas_global.active.get(s))
            atlas_validation.jobs.put_nowait((s,stamp,minutes,result['setups']))
        except queue.Full:result['validation']='queue full'
        except (KeyError,IndexError,TypeError,ValueError,ArithmeticError) as exc:
            result['technicalError']=type(exc).__name__
    return result,returns(fs)

core_returns={}
def detail_retry(s,row):
    result=detail(s,row)
    if result[0].get('quality')=='STALE':
        # Closed series are keyed by end time. Only newly closed buckets miss cache.
        return detail(s,row)
    return result

def rank(rows,now):
    return sorted((r for r in rows if r.get('quality')!='STALE' and 0<=now-r['checked']<150 and 0<=now-r['bar']<300),
        key=lambda r:([WAIT,NEAR,PENDING,OK].index(r['state']),r['score']),reverse=True)

import threading
universe=(0,{})
contract_index=(0,set())
contract_types=(0,{})
research_contracts=(0,{})
research_tickers=(0,{})
movement_quotes=(0,{})
scan_lock=threading.Lock()
tracking={}
traffic=Counter()

def wide(status,err):
    global universe, movement_quotes, research_tickers
    old={}
    cycles=0
    while True:
        start=time.time()
        try:
            errors={}
            def tick(base):
                try:return get(base+'tickers')
                except Exception as e:errors[base]=err(e);return []
            spot,futures=tick(S),tick(F)
            rejected=[]
            if futures:
                research_tickers=(time.time(),{z['contract']:z for z in futures if isinstance(z,dict) and z.get('contract')})
            checked,active=contract_index
            verified=bool(active) and 0<=time.time()-checked<150
            if verified:
                quoted={z.get('contract') for z in futures}
                rejected.extend(('future/'+s,'ticker missing') for s in sorted(active-quoted))
                rejected.extend(('future/'+str(s),'inactive/unsupported') for s in quoted-active)
                futures=[z for z in futures if z.get('contract') in active]
            if verified and futures:
                movement_quotes = (time.time(), {z['contract']:z.get('last') for z in futures})
            pool=screen(spot,futures,old,time.time(),rejected)
            status['perpetuals']=dict(verified=verified,active=len(active),eligible=sum('future' in a for a in pool.values()))
            import atlas_flow
            atlas_flow.merge(pool,time.time())
            status['exclusions']=dict(Counter(reason for key,reason in rejected))
            status['apiFailures']=errors.copy()

            partial=bool(errors or not spot or not futures)
            cycles+=int(not partial and bool(pool))
            now=time.time()
            with scan_lock:
                status['coverage']=dict(status.get('coverage',{}),universe=len(spot)+len(futures),
                    scanned=sum(map(len,pool.values())),utc=now,cycles=cycles,partial=partial)
                universe=(now,pool)
            status.pop('wideError',None)
            storage.atomic('runtime/scan_exclusions.json',dict(utc=now,api=errors,rejected=rejected,
                sources={S:len(spot),F:len(futures)},passed={k:sum(k in market for market in pool.values()) for k in ('spot','future')}))
        except Exception as e:status['wideError']=err(e)
        time.sleep(max(5,20-time.time()+start))


def run(status,err):
    global latest
    seen,cache,series={},{},{}
    log=Path('runtime/deep_times.json')
    try:layers.deep_times.update(json.loads(log.read_bytes()))
    except (ValueError,OSError):pass
    seen.update({s:v['attempt'] for s,v in layers.deep_times.items()})
    workers=ThreadPoolExecutor(3)
    started=time.time()
    successful=set()
    first_seen={}
    total=0
    known=set()
    listed={}
    while True:
        start=time.time()
        try:
            errors={}
            with scan_lock:stamp,pool=universe
            if not pool or not 0<=start-stamp<135:
                status['radar']='Güncel geniş tarama bekleniyor'
                time.sleep(3)
                continue
            import atlas_discovery as discovery
            try:caps=discovery.fundamentals(start)
            except (ValueError,OSError,TypeError,KeyError):caps={}
            # Keep provenance even for markets without a resolvable on-chain identity.
            sectors=defaultdict(list)
            flows=defaultdict(list)
            for symbol,market in pool.items():
                if symbol.endswith('_USDT') and 'spot' in market:
                    for tag in discovery.cache.get('tags',{}).get(symbol[:-5],[]):
                        sectors[tag].append(market['spot']['day'])
                        if market['spot']['observed']:flows[tag].append(market['spot']['growth'])
            status['sectors']=sorted([(round(statistics.median(v),2),k,len(v)) for k,v in sectors.items() if len(v)>=4],reverse=True)[:5]
            rotation={tag:statistics.median(v) for tag,v in flows.items() if len(v)>=4 and statistics.median(v)>0 and statistics.median(sectors[tag])>0}
            status['sectorFlow']=sorted(rotation.items(),key=lambda x:x[1],reverse=True)[:3]
            if not status['coverage']['partial']:
                if known:listed.update({s:start for s in pool.keys()-known})
                known.update(pool)
                listed={s:t for s,t in listed.items() if start-t<86400}
            status['newMarkets']=sorted(listed,key=listed.get,reverse=True)[:12]
            try:
                context=discovery.market_context(pool,caps,start)
                status.pop('contextError',None)
            except (KeyError,ValueError,AttributeError,TypeError,IndexError) as exc:
                status['contextError']=err(exc)
                context={}
            status['fundamentals']=dict(pairs=len(context),matchedCaps=sum(bool(z.get('cap')) for z in context.values()),
                matchedDex=sum(bool(z.get('dex')) for z in context.values()))
            storage.atomic('runtime/fundamental_scan.json',dict(utc=start,markets=context))
            def priority(s):
                x=pool[s].get('future',pool[s].get('spot'))
                return max(v['priority'] for v in pool[s].values())+min(18,(start-seen.get(s,0))/40)-min(5,x['spread']/20)
            pumps={s:max(v['day'] for v in row.values()) for s,row in pool.items() if max(v['day'] for v in row.values())>=20}
            leaders=sorted(pool,key=priority,reverse=True)
            early=[s for s in leaders if s not in pumps and 'future' in pool[s] and 'spot' in pool[s]]
            quiet=sorted((s for s in leaders if s.endswith('_USDT') and s not in pumps and abs(pool[s].get('spot',pool[s].get('future'))['move'])<1),
                         key=lambda s:max(v['growth'] for v in pool[s].values()),reverse=True)
            small=[s for s in quiet if 0<(caps.get(s[:-5],{}).get('market_cap') or 0)<1e9]
            # Recheck potential invalidations before rotating through cold symbols.
            follow=[s for s,r in cache.items() if s in pool and any(strategy.eligible(c) for c in r.get('cards',{}).values())]
            follow=list(dict.fromkeys([s for s,t in tracking.copy().items() if t>start and s in pool]+follow))
            targets=layers.choose(pool,seen,leaders,early,quiet,small,pumps,listed,follow,start)
            # Keep rotating cold futures and early setups alongside high-priority pumps.
            due=sorted(set(follow),key=lambda k:seen.get(k,0))
            focus=[a+'_USDT' for a in layers.props if a+'_USDT' in pool]
            hot=[s for s in leaders if start-seen.get(s,0)>15 and any(
                abs(v['move'])>=.5 or v['growth']>=.005 or v.get('burst') for v in pool[s].values())]
            import atlas_social,atlas_history,atlas_flow
            bursts=atlas_flow.live_candidates(pool,start)
            def priority_row(s):
                return {**pool[s],**bursts.get(s,{})}
            repeats={s for s in atlas_history.watch if s in pool and 'future' in pool[s] and atlas_history.context(s,start)}
            def research_rank(s):
                score=strategy.pump_priority(priority_row(s))
                if s in repeats:
                    score+=3+atlas_history.similarity(atlas_history.context(s,start))
                if any(z.get('rising') for z in atlas_social.context(s,start).values()):score+=1
                if context.get(s,{}).get('project'):score+=1
                if s in layers.highlights and start-layers.highlights[s]<300:score+=2
                return score
            pump=sorted((s for s in pool if 'future' in pool[s] and (strategy.pump_priority(priority_row(s)) or s in repeats) and start-seen.get(s,0)>=20),
                        key=lambda s:(-research_rank(s)-min(14,(start-seen.get(s,start-300))/60),seen.get(s,0)))
            import atlas_research_alerts
            contract_stamp,active=contract_index
            band=atlas_research_alerts.early_band(pool,stamp,start,active) if 0<=start-contract_stamp<150 else []
            # Oldest first within the band; reserve urgent and fair slots independently.
            due_band=[z for z in band if start-seen.get(z['symbol'],0)>=60]
            urgent_band=[z['symbol'] for z in due_band if z['acceleration']]
            fair_band=[z['symbol'] for z in sorted(due_band,key=lambda z:seen.get(z['symbol'],0))]
            band_slots=list(dict.fromkeys(urgent_band[:1]+fair_band[:3]))[:3]
            status['earlyBandDeep']=dict(t=start,total=len(band),due=len(due_band),scheduled=band_slots,
                maxWaitSeconds=max((int(start-seen[z['symbol']]) for z in due_band if z['symbol'] in seen),default=0),
                neverScanned=sum(z['symbol'] not in seen for z in band))
            cold=sorted((s for s in pool if 'future' in pool[s]),key=lambda s:seen.get(s,0))
            import atlas_global
            import atlas_catalyst
            news_focus={**atlas_global.active,**atlas_catalyst.focus(start)}
            news=[s for s,t in news_focus.items() if s in pool and 0<=start-t<=3600 and start-seen.get(s,0)>35]
            news.sort(key=lambda s:seen.get(s,0))
            # Reserve early slots for repeat observations before cold rotation.
            rechecks=[s for s in due if start-seen.get(s,0)>=90 and start-seen.get(s,0)<=600]
            status['priorityRechecks']=len(rechecks)
            targets=list(dict.fromkeys(band_slots+rechecks[:2]+news[:2]+pump[:2]+cold[:2]+rechecks[2:4]+news[2:3]+pump[2:3]+targets[:2]+early[:1]+hot[:5]+due[:3]+focus+targets[2:]+due[3:]))
            hot=set(hot+pump[:3])
            targets=[s for s in targets if s in hot or start-seen.get(s,0)>=
                     (300 if layers.deep_times.get(s,{}).get('error') in ('history','gap','stale') else 15)]
            deep=0
            attempts=0
            full=0
            evaluated=[]
            cutoff=start-180
            cache={s:v for s,v in cache.items() if s in pool and v['checked']>=cutoff}
            for sym,item in list(cache.items()):
                if not 0<=start-item['bar']<300:
                    cache[sym]=dict(item,quality='STALE',cards={},state=WAIT)
            series={s:v for s,v in series.items() if s in cache}
            jobs={}
            queue=iter(targets)
            while True:
                while len(jobs)<3 and time.time()-start<22:
                    s=next(queue,None)
                    if s is None:break
                    jobs[workers.submit(detail_retry,s,pool[s])]=s
                    status['deepWorkers']=len(jobs)
                if not jobs:break
                done,_=wait(jobs,return_when=FIRST_COMPLETED)
                for job in done:
                    s=jobs.pop(job)
                    status['deepWorkers']=len(jobs)
                    attempts+=1
                    seen[s]=time.time()
                    record=layers.deep_times.setdefault(s,{})
                    record['attempt']=seen[s]
                    try:
                        row,series[s]=job.result()
                        if row.get('quality')=='STALE':raise ValueError('stale')
                        row['history180']=atlas_history.context(s,time.time())
                        row['newMarket']=s in listed
                        row['fundamental']=dict(context.get(s,{}),attention=atlas_social.context(s,time.time()))
                        row['sectors']=[(k,rotation[k]) for k in discovery.cache.get('tags',{}).get(s.rsplit('_',1)[0],[]) if k in rotation][:2]
                        row['cards']=strategy.evaluate(row,time.time())
                        info=row['fundamental']
                        if info.get('cap'):
                            cap=info['cap']
                            supply=cap.get('total_supply')
                            share=cap.get('circulating_supply')
                            info['circulatingRatio']=share/supply if supply and share is not None else None
                            mc,fdv=cap.get('market_cap'),cap.get('fully_diluted_valuation')
                            info['valuationMultiple']=fdv/mc if mc and fdv else None
                        if row['frames']['5m']['bos']:
                            tracking[s]=max(tracking.get(s,0),time.time()+600)
                        # A valid book, flow and two or more closed series are the minimum for deep coverage.
                        if sum(bool(f) for f in row['frames'].values())<2:raise ValueError('history')
                        record['lastGood']=dict(bar=row['bar'],price=row['price'],changes=row['changes'])
                        evaluated.append(row)
                        successful.add(s)
                        cache[s]=row
                        record.update(success=row['checked'],error=None,quality='OK',
                                      decisions={k:dict(score=c['score'],need=c['need'],risks=c['risks'],
                                      confirmed=c['confirmed']) for k,c in row['cards'].items()})
                        full+=int(all(row['frames'].values()))
                        deep+=1
                        total+=1
                        latest=dict(utc=time.time(),rows=rank(cache.values(),time.time()),count=len(pool),pumps=pumps)
                    except Exception as e:
                        record['error']=errors[s]=layers.failure(e)
                        record['quality']='STALE'
                        if s in cache:
                            cache[s]=dict(cache[s],quality='STALE',state=WAIT,cards={})
                            latest=dict(latest,rows=rank(cache.values(),time.time()))
                        series.pop(s,None)
            import atlas_health
            status['candleCache']=closed_bars.cache_info()._asdict()
            status['filters']=atlas_health.filters(evaluated,time.time())
            storage.atomic('runtime/strategy_filters.json',dict(utc=time.time(),attempts=attempts,analyzed=len(evaluated),filters=status['filters']))
            storage.atomic(log,layers.deep_times)
            status['deepErrors']=dict(Counter(v for k,v in errors.items() if k not in (S,F)))
            rows=rank(cache.values(),time.time())
            corr=correlations({**core_returns.copy(),**{r['symbol']:series[r['symbol']] for r in rows}})
            latest=dict(utc=time.time(),count=len(pool),pumps=pumps,newMarkets=listed,rows=rows,errors=errors,correlations=corr)
            storage.atomic('runtime/radar.json',dict(latest,markets=pool))
            for symbol in pool:first_seen.setdefault(symbol,start)
            waits={s:max(0,time.time()-(layers.deep_times.get(s,{}).get('success') or first_seen[s])) for s in pool}
            storage.atomic('runtime/deep_pending.json',dict(utc=time.time(),pending=sorted(pool.keys()-successful,key=waits.get,reverse=True)))
            status['deepStats']=dict(unique=len(successful),elapsed=int(time.time()-started),oldest=max(waits,key=waits.get),maxWait=int(max(waits.values())),pending=len(pool.keys()-successful))
            with scan_lock:
                status['coverage']=dict(status['coverage'],deep=deep,deepTotal=total,full=full,attempts=attempts,deepUtc=time.time())
            status['radar']=str(status['coverage'])
        except Exception as e:status['radar']=str(e) if type(e)==ConnectionError else err(e)
        time.sleep(max(2,25-time.time()+start))

def monitor(status,err):
    while True:
        for s in held:
            try:
                m=get(F+'contracts/'+quote(s,safe=''))
                books[s]=book(s,m)
                status.pop('monitor:'+s,None)
            except Exception as e:status['monitor:'+s]=err(e)
        time.sleep(3)

def allowed(st,p):
    positions=list(st['positions'].values())+[p]
    # Treat all instruments as perfectly correlated during shocks.
    risk=sum(max(z.get('stopRisk',0),z['qty']*(abs(z['entry']-z['sl'])+2*z['entry']*(z['fee']+z['slip']))) for z in positions)
    return risk<=st['balance']*.01 and sum(z['qty']*z['entry'] for z in positions)<=st['balance']*.95

def entries(st,now,core):
    global held
    events=[]
    for r in latest.get('rows',[]):
        s=r['symbol']
        if not s.endswith('_USDT') or s in core or len(held)>=3 or sum(bool(p.get('radar')) for p in st['positions'].values())>=3 or r['state']!=OK or s in st['positions']:continue
        q,m,d=r['micro'],r['contract'],r['side']
        evidence={}
        if 'cards' in r:
            if not strategy.future(r):continue
            cards=strategy.evaluate(r,now)
            evidence={k:v['score'] for k,v in cards.items() if k not in (strategy.EARLY,strategy.MOMENTUM,strategy.PUMP) and v['confirmed'] and ((d==1)==(k==strategy.LONG))}
            if not evidence:continue
        if not 0<=now-r['bar']<=120 or not 0<=now-q['book_ticker']<=6:continue
        if st['seen'].get('radar:'+s,0)>=r['bar']:continue
        st['seen']['radar:'+s]=r['bar']
        price=q['ask' if d>0 else 'bid']
        p=plan(m,st['balance'],price,d,r['frames']['5m']['atr'])
        why=[]
        if not p or not allowed(st,p) or float(p['contracts'])>.1*min(q['askDepth'],q['bidDepth']):why.append('risk/derinlik')
        if not r['zone'][0]<=price<=r['zone'][1]:why.append('bölge dışı')
        if float(m['funding_next_apply'])<=now or int(m['funding_interval'])<=0:why.append('funding')
        if not why:
            st['positions'][s]=dict(p,n=5,method=max(evidence,key=evidence.get) if evidence else ('early' if d>0 else 'exhaustion'),radar=True,
                opened=now,researchScores=evidence,rate=q['rate'],next=float(m['funding_next_apply']),interval=int(m['funding_interval']))
        events.append(dict(t=now,event='watch' if why else 'open',symbol=s,n=5,side=d,plan=p,
            blocked=why,method=r['stage'],zone=r['zone'],micro=q))
    held=tuple(s for s,p in st['positions'].items() if p.get('radar'))
    return events

def performance(st,p,net):
    stats=st.setdefault('performance',{})
    for name in ('ALL',p['method']):
        a=stats.setdefault(name,dict(n=0,wins=0,profit=0,loss=0,net=0,peak=0,dd=0,base=st['balance']-net))
        a['n']+=1
        a['wins']+=int(net>0)
        a['winRate']=a['wins']/a['n']
        a['profit']+=max(net,0)
        a['loss']+=max(-net,0)
        a['pf']=a['profit']/a['loss'] if a['loss'] else None
        a['net']+=net
        a['peak']=max(a['peak'],a['net'])
        a['dd']=max(a['dd'],(a['peak']-a['net'])/(a['base']+a['peak']))
        a['return']=a['net']/a['base']
        for k in ('mfe','mae'):a[k]=a.get(k,0)+p.get(k,0)


# Separate read-only sweep. Never pass non-USDT pairs to the paper strategy.
CHART_BASES=(S,F,'futures/btc/','futures/usd1/','delivery/usdt/')

def chart_markets(base,tickers):
    field='currency_pair' if base==S else 'contract'
    return {(base,z[field]) for z in tickers if isinstance(z,dict)
            and isinstance(z.get(field),str) and z[field]}

def chart_scan(status):
    layers.rotation(status)
