"""Read-only market collector and isolated local paper journal."""
import json,time,threading,os,subprocess,sys,copy
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
import atlas_radar as radar, atlas_telegram
import market,storage,atlas_feed as feed,atlas_wire as wire
from atlas_core import *

VERSION='5.6'
BUILD='intelligence-5.6-pump-lifecycle'
STARTED=time.time()
IDENTITY=dict(build=BUILD,pid=os.getpid(),ppid=os.getppid(),version=VERSION,started=STARTED)

ASSETS=tuple(dict.fromkeys(('BTC','ETH','XAU','XAG',*market.ASSETS)))
quotes={}
meta={}
charts={}
status={}
lock=threading.Lock()
def err(e):
    cause=getattr(e,'reason',e)
    return type(cause).__name__+' '+str(getattr(cause,'winerror',None) or getattr(e,'code',''))

def spawn(fn,*args):
    threading.Thread(target=fn,args=args,daemon=True).start()

def select_contracts(raw,now):
    active,checks={},{}
    by_name={x['name']:x for x in raw}
    for a in ASSETS:
        checks[a]='kontrat bulunamadi'
        for prefix in ('','1000','10000','1000000'):
            m=by_name.get(prefix+a+'_USDT')
            if not m:continue
            invalid=[k for k,v in dict(status='trading',in_delisting=False,type='direct').items() if m.get(k)!=v]
            if m.get('is_pre_market'):invalid.append('is_pre_market')
            for k in ('order_size_min','order_size_max','quanto_multiplier','order_price_round','funding_interval','funding_next_apply'):
                try:
                    v=float(m[k])
                    if not math.isfinite(v) or v<=0:invalid.append(k)
                except (TypeError,ValueError,KeyError):invalid.append(k)
            if invalid:
                checks[a]=','.join(f'{k}={m.get(k)}' for k in invalid)
                continue
            active[m['name']]=dict(m,checked=now,asset=a)
            checks[a]='aktif' if float(m['funding_next_apply'])>now else 'funding yenileniyor'
            break
    return active,checks

def contracts():
    first=True
    while True:
        try:
            raw=market.get('contracts',decimal=True)
            active,checks=select_contracts(raw,time.time())
            radar.research_contracts=(time.time(),{m['name']:m for m in raw if isinstance(m,dict) and m.get('name') and m.get('status')=='trading' and m.get('type')=='direct' and not m.get('in_delisting')})
            radar.contract_types=(time.time(),{m['name']:m.get('contract_type') for m in raw if m.get('name')})
            radar.contract_index=(time.time(),{m['name'] for m in raw if m.get('status')=='trading'
                and m.get('name','').endswith('_USDT') and m.get('type')=='direct'
                and not m.get('in_delisting') and not m.get('is_pre_market')})
            status['contracts']=checks
            if first:
                try:
                    old={x['name']:x.get('order_size_min') for x in market.get('contracts')}
                    status['minimumComparison']={k:[old.get(k),v['order_size_min']] for k,v in active.items()}
                    first=False
                except Exception as e:status['minimumComparison']=err(e)
            global meta
            meta=active
            status['REST']=str(len(meta))+'/7 '+time.strftime('%H:%M:%S',time.gmtime())
            time.sleep(60 if active else 10)
        except Exception as e:
            status['REST']=err(e)
            time.sleep(15)

def stream():
    delay=1
    while True:
        names=tuple(sorted(meta or {a+'_USDT' for a in ASSETS}))
        with lock:
            quotes.clear()
            quotes.update({s:{} for s in names})
        try:
            for msg in wire.messages(names):
                if meta and tuple(sorted(meta))!=names:break
                if msg.get('error'):
                    status[msg.get('channel','sub')]='subscription error'
                    continue
                with lock:wire.update(quotes,msg,time.time())
                delay=1
                status['WS']=time.strftime('%H:%M:%S',time.gmtime())
        except Exception as e:status['WS']=err(e)
        with lock:quotes.clear()
        time.sleep(delay)
        delay=min(30,delay*2)

candle_retry={}


def refresh(sym,n):
    if time.monotonic()<candle_retry.get((sym,n),0):return
    try:
        now=int(time.time())-3
        end=now//(60*n)*60*n
        if charts.get((sym,n),{}).get('t')==end:return
        rows=market.get(f'candlesticks?contract={sym}&interval={INTERVAL[n]}&limit=320',decimal=True)
        bars=sorted([(int(x['t']),*(float(x[k]) for k in 'ohlcv')) for x in rows if int(x['t'])+n*60<=end])
        if len(set(x[0] for x in bars))!=len(bars):raise ValueError('duplicate')
        if not bars or bars[-1][0]+n*60!=end:raise ValueError('stale')
        series=list(frames(bars,n))
        if not series:raise ValueError('history')
        f=series[-1]
        if n in (15,60,240):
            import atlas_outlook
            f['bandState']=atlas_outlook.bands(series,n)
        if f['t']!=end:raise ValueError('gap')
        if sym in ('XAU_USDT','XAG_USDT','BTC_USDT','ETH_USDT'):
            radar.layers.enrich(f,bars,series,n)
        if n==5:
            radar.core_returns[sym]=radar.returns(series)
            f['candles']=bars[-60:]
        charts[sym,n]=dict(f,source='Gate REST',opened=end-60*n,closed=end,received=time.time())
        status.pop(sym+str(n),None)
        candle_retry.pop((sym,n),None)
    except Exception as e:
        status[sym+str(n)]=radar.layers.failure(e)
        delay=60 if getattr(e,'code',None)==429 else 12
        candle_retry[sym,n]=time.monotonic()+delay

def candles():
    with ThreadPoolExecutor(4) as pool:
        while True:
            core=('BTC_USDT','ETH_USDT','XAU_USDT','XAG_USDT')
            symbols=sorted(list(meta),key=lambda s:(s not in core,s))
            ordered=[(s,n) for s in symbols if s in core for n in (15,60,240)]
            ordered.extend((s,n) for s in symbols for n in INTERVAL if (s,n) not in ordered)
            jobs=[pool.submit(refresh,s,n) for s,n in ordered]
            for job in jobs:job.result()
            time.sleep(7)

TTL={'book_ticker':10,'order_book':15,'tickers':90,'trades':180,'contract_stats':150}
def stale(q,now):
    ages=[k for k,limit in TTL.items() if (k!='contract_stats' or q.get('oiSource')==k) and not -2<=now-q.get(k,-1000)<=limit]
    if not ages:
        ages=[k for k in ('bid','ask','rate','last','mark','index','oi','imbalance','cvd') if not math.isfinite(q.get(k,math.nan))]
    return ages

def fresh(q,now):
    return not stale(q,now)

def tv_values(data):
    return {k:v for k,v in data.items() if feed.TV.get(v[3])==k.split(':')[0]}

labels={'higher':'ust trend ters','volume':'hacim <1.15x','momentum':'RSI yon teyidi yok','strength':'ADX <18'}
reasons_by_bar={}
def explain(s,n,now):
    f=charts.get((s,n))
    g=charts.get((s,TF[n]))
    if not f or not 0<=now-f['t']<60*n:return 'kapanis bekleniyor'
    if not g or not 0<=now-g['t']<60*TF[n]:return 'ust mum eksik'
    if (s,n) in reasons_by_bar and reasons_by_bar[s,n][0]==f['t']:return reasons_by_bar[s,n][1]
    metal=meta.get(s,{}).get('asset') in ('XAU','XAG')
    side,checks=setup(f,g,metal)
    if not side:return 'sweep/retest yok' if metal else 'BOS/retest yok'
    return ','.join(labels[k] for k,v in checks.items() if not v) or ('giris suresi doldu' if now-f['t']>120 else 'teyit bekliyor')

def decide(m,n,f,g,q,data,news,now,db,cash):
    a=m['asset']
    metal=a in ('XAU','XAG')
    side,tests=setup(f,g,metal)
    reasons=[]
    method=''
    if not metal:
        item=data.get('USDT.D:'+str(n))
        if item and item[0]==f['t']:
            prev=db.execute("select rsi from feed where key='USDT.D' and n=? and t=? and verified=1",(n,f['t']-60*n)).fetchone()
            if prev and prev[0] is not None and item[2] is not None:
                method,hyp=dominance(prev[0],item[2])
                if hyp:
                    if side!=hyp:reasons.append('USDT.D teknik yapi teyitsiz')
                    side=hyp
    if not side:return
    reasons.extend(k for k,v in tests.items() if not v)
    if metal and (data.get(a+'_OPEN',[0,0])[1]!=1 or regime(now) in ('holiday','weekend')):reasons.append('dayanak acikligi teyitsiz')
    context={}
    for key in (('DXY','REAL','US02Y','US10Y','XAU/XAG','industrial','geopolitics') if metal else ('DXY','BTC.D','TOTAL','TOTAL2','TOTAL3')):
        if key not in data:continue
        ts,v,_,src=data[key]
        if db is None:continue
        old=db.execute('select value from feed where key=? and source=? and verified=1 and t between ? and ? order by t desc limit 1',(key,src,ts-14400,ts-1)).fetchone()
        if old:context[key]=v-old[0]
    if metal and side*context.get('DXY',0)>0 and side*context.get('REAL',0)>0:reasons.append('DXY ve reel faiz ters')
    if not metal and side*context.get('DXY',0)>0 and side*context.get('TOTAL',0)<0:reasons.append('DXY ve TOTAL ters')
    if q.get('pressure',0)*side<-.65:reasons.append('agresif akis ters')
    if q['spread']>(5 if metal else 12):reasons.append('spread')
    if q['imbalance']*side<-.35:reasons.append('ters derinlik')
    if q['rate']*side>.001:reasons.append('funding')
    if any(z[5] and z[3]==3 and z[2] in (a,'ALL') and now-z[0]<900 for z in news):reasons.append('onemli haber')
    if data.get('calendar',[0,0])[1]:reasons.append('takvim')
    price=q['ask' if side>0 else 'bid']
    atr=f['atr']
    if abs(price-f['c'])>.3*atr:reasons.append('bolge disi')
    p=plan(m,cash,price,side,atr)
    if not p:reasons.append('minimum/risk')
    elif float(p['contracts'])>q['askDepth' if side>0 else 'bidDepth']*.1:reasons.append('likidite')
    entry=p['entry'] if p else price
    dist=abs(entry-p['sl']) if p else 1.5*atr
    return dict(t=now,symbol=m['name'],n=n,side=side,method=method or ('metal' if metal else 'structure'),
        technical=f,higher=g,quality='Gate REST+WS',micro=q,macro=data,news=news,regime=regime(now),
        zone=[f['c']-.3*atr,f['c']+.3*atr],sl=entry-side*dist,tp=[entry+side*dist,entry+2*side*dist],
        rr=2,score=25*sum(tests.values()),tests=tests,blocked=reasons,plan=p,
        macroChanges=context,rationale=dict(BOS=f['bos'],CHoCH=f['choch'],sweep=f['sweep'],retest=f['retest'],rsi=f['rsi'],
                       trend=g['trend'],relativeVolume=f['rv'],adx=f['adx'],imbalance=q['imbalance']))

def manage(st,s,q,now):
    p=st['positions'][s]
    if not -2<=now-q.get('book_ticker',0)<=8:
        p['quoteGap']=True
        return
    d=p['side']
    price=q['bid' if d>0 else 'ask']
    excursion=(price/p['entry']-1)*d
    p['mfe']=max(p.get('mfe',0),excursion)
    p['mae']=min(p.get('mae',0),excursion)
    valid=fresh(q,now) or (p.get('radar') and 'mark' in q and 'rate' in q)
    if now<p['next'] and valid:p['rate']=q['rate']
    if now>=p['next']:
        if now-p['next']>90 or not valid:p['fundingIncomplete']=True
        else:p['funding']+=p['qty']*q['mark']*p['rate']*d
        p['next']+=(1+int((now-p['next'])//p['interval']))*p['interval']
        return dict(t=now,event='funding-estimate',symbol=s,position=p.copy())
    if (price-p['sl'])*d<=0:why='SL'
    elif (price-p['tp'])*d>=0:why='TP'
    else:return
    net,cost,slip=settle(p,price)
    st['balance']+=net
    radar.performance(st,p,net)
    key=f"{s}/{p['n']}/{d}/{p['method']}"
    st['closed'].setdefault(key,[]).append([net,cost,slip,why])
    del st['positions'][s]
    return dict(t=now,event=why,symbol=s,price=price,net=net,commission=cost-p['funding'],slippage=slip,falseSignal=net<0,position=p)

def cycle(st,db,snap,now,data,news):
    events=[]
    for s in list(st['positions']):
        event=manage(st,s,radar.books.get(s,{}) if st['positions'][s].get('radar') else snap.get(s,{}),now)
        if event:events.append(event)
    for s,m in list(meta.items()):
        q=snap.get(s,{})
        if now-m['checked']>120 or now>=float(m['funding_next_apply']) or not fresh(q,now):continue
        candidates=[]
        for n,k in TF.items():
            f,g=charts.get((s,n)),charts.get((s,k))
            if not f or not g or not 0<=now-f['t']<=120 or not 0<=now-g['t']<60*k:continue
            key=s+str(n)
            if st['seen'].get(key,0)>=f['t']:continue
            if m['asset'] not in ('XAU','XAG') and now-f['t']<25 and data.get('USDT.D:'+str(n),[0])[0]!=f['t']:continue
            e=decide(m,n,f,g,q,data,news,now,db,st['balance'])
            st['seen'][key]=f['t']
            if e:candidates.append(e)
            else:events.append(dict(t=now,event='scan',symbol=s,n=n,bar=f['t']))
        for e in candidates:
            p=e['plan']
            if any(x['side']!=e['side'] for x in candidates):e['blocked'].append('MTF conflict')
            if s in st['positions']:e['blocked'].append('mevcut pozisyon')
            if p and not radar.allowed(st,p):e['blocked'].append('portfoy limiti')
            e['event']='watch' if e['blocked'] else 'open'
            reasons_by_bar[s,e['n']]=(e['technical']['t'],','.join(labels.get(x,x) for x in e['blocked']) or 'acildi')
            if not e['blocked']:
                st['positions'][s]=dict(p,n=e['n'],method=e['method'],opened=now,rate=q['rate'],
                    next=float(m['funding_next_apply']),interval=int(m['funding_interval']))
            events.append(e)
    return events
def stamp(t):
    return time.strftime('%m-%d %H:%M:%S',time.gmtime(t)) if t else '--'

def panel(st,snap,data,news,now,recent):
    tv=tv_values(data)
    fred=sum(k.startswith('reference:') for k in data)
    lines=[f"Atlas {VERSION} | PID {IDENTITY['pid']} | PPID {IDENTITY['ppid']} | Baslangic {stamp(STARTED)} UTC",
           f"GateAI | PAPER | {stamp(now)} UTC | {regime(now)} | {st['balance']:.4f} USDT | pozisyon {len(st['positions'])}",
           f"Gate REST {status.get('REST','...')}   Gate WS {status.get('WS','...')}   TradingView {len(tv)}   FRED {fred}   Codex {status.get('AI','kapali')}",
           'VARLIK   SON / SPREAD bp     CVD       OI        FUNDING    WS UTC     5m/15m/1h/4h RSI']
    for a in ASSETS:
        s=next((s for s,m in meta.items() if m['asset']==a),a+'_USDT')
        q=snap.get(s,{})
        rs=' / '.join(str(round(charts[s,n]['rsi'])) if (s,n) in charts and 0<=now-charts[s,n]['t']<60*n else '--' for n in TF)
        if all(k in q for k in ('last','spread','oi','rate','tickers')) and -2<=now-q['tickers']<=TTL['tickers']:
            row=f"{q['last']:10g} {q['spread']:5.1f} {format(q['cvd'],'g') if 'cvd' in q else '--':>10} {q['oi']:10g} {q['rate']:10.5f} {stamp(q['tickers'])[-8:]}"
        else:row='VERI YOK / ESKI - giris kapali'.ljust(59)
        lines.append(f'{a:7} {row}   {rs}')
        if s not in meta:lines.append('  '+status.get('contracts',{}).get(a,'REST bekleniyor'))
        else:
            if now-meta[s]['checked']>120:lines.append('  Giris kapali | kontrat kontrolu eski')
            if now>=float(meta[s]['funding_next_apply']):lines.append('  Giris kapali | funding saati yenilenmeli')
            if a in ('XAU','XAG') and (data.get(a+'_OPEN',[0,0])[1]!=1 or regime(now) in ('holiday','weekend')):
                lines.append('  Giris kapali | dayanak seansi teyitsiz veya tatil')
            missing=stale(q,now)
            if missing:lines.append('  Giris kapali | eksik/eski '+','.join(missing))
            lines.append('  '+' | '.join(f'{INTERVAL[n]} {explain(s,n,now)}' for n in TF))
    lines.append(f'USDT.D RSI14 {DOM_LABEL}   '+'   '.join(INTERVAL[n]+' '+(str(round(tv['USDT.D:'+str(n)][2],2)) if tv.get('USDT.D:'+str(n),[0,0,None])[2] is not None else '--') for n in TF))
    for sym,q in snap.items():
        if fresh(q,now):
            lines.append(f"{sym:14} WS {stamp(q['order_book'])} OBI {q['imbalance']:+.2f} 60s buy/sell {q.get('buy60',0):g}/{q.get('sell60',0):g} liq {q.get('liqSize','--')} {stamp(q.get('public_liquidates'))}")
    lines.append('TV   '+'   '.join(k+' '+(str(tv[k][1])+' '+stamp(tv[k][0]) if k in tv else 'bekleniyor') for k in ('BTC.D','DXY')))
    import atlas_sources
    for pair in ('EURUSD','GBPUSD'):
        if pair in tv:
            ts,value,rsi,src=tv[pair]
            lines.append(f'{pair} {value:.5f} · RSI14 {rsi:.1f} · {src} · {stamp(ts)}')
    lines.extend(atlas_sources.summary(feed.health.copy(),now))
    cg=feed.health.get('CoinGecko')
    if isinstance(cg,dict) and now-cg['checked']<=310:
        lines.append(f"CoinGecko 125 (ayri seri) {stamp(cg['oldest'])} USDT %{cg['usdtPct']:.4f} BTC %{cg['btcPct']:.2f} USD {cg['total']:,.0f} BTC haric {cg['exBTC']:,.0f} BTC+ETH haric {cg['exBTCETH']:,.0f}")
    elif isinstance(cg,str):lines.append('CoinGecko '+cg)
    lines.append('TV   '+'   '.join(k+' '+(str(tv[k][1])+' '+stamp(tv[k][0]) if k in tv else 'bekleniyor') for k in ('TOTAL','TOTAL2','TOTAL3')))
    lines.append('Webhook '+str(feed.health.get('hook','--'))+' | detay runtime/atlas.json')
    for s,p in st['positions'].items():lines.append(f"{s} {p['n']}m {p['side']:+} giris {p['entry']:g} SL {p['sl']:g} TP {p['tp']:g}")
    lines.append('Makro  '+'  '.join(f'{k} {v[1]:g} {v[3]} {stamp(v[0])}' for k,v in data.items())[:300])
    lines.append('RSS / Takvim  '+'  '.join(k+' '+(stamp(v) if isinstance(v,float) else str(v)) for k,v in feed.health.copy().items() if not k.startswith('FRED') and k!='hook' and not isinstance(v,dict)))
    for t,title in feed.calendar[:2]:lines.append('BLS '+stamp(t)+' '+title[:80])
    for row in news[:2]:lines.append(stamp(row[0])+' '+row[1]+' '+row[-1][:85])
    for e in recent:
        if 'tests' in e:
            lines.append(f"{stamp(e['t'])} {e['symbol']} {e['n']}m {'LONG' if e['side']==1 else 'SHORT'} {e['event']} {e['method']} {e['score']}/100")
            lines.append(f"  Giris {e['zone'][0]:g}-{e['zone'][1]:g} SL {e['sl']:g} TP {e['tp'][-1]:g} {','.join(e['blocked'])}")
            lines.append('  '+' '.join(f'{k}={v:.3g}' for k,v in e['rationale'].items()))
        else:lines.append(f"{stamp(e['t'])} {e['symbol']} {e['event']} {e.get('net',0):.5f}")
    lines.append('Radar '+str(status.get('radar','...'))+' | Telegram '+str(status.get('telegram','...')))
    for r in radar.rank(radar.latest.get('rows',[]),now)[:3]:
        lines.append(f"{r['symbol']} {r['stage']} {r['state']} {r['score']}")
    lines.append('Ayrinti runtime/atlas.json | Ctrl+C durdur | puan olasilik degildir')
    return '\n'.join(''.join(c if c.isprintable() else ' ' for c in line) for line in lines)

def movement(snap,frames_now,now):
    # Trigger once per completed 5m candle, without requiring a paper fill.
    moves=[]
    for s,q in snap.items():
        f=frames_now.get((s,5))
        if not f or not q.get('fresh') or not 0<=now-f['t']<120:continue
        if f['rv']>=2 and f['bos'] and f['adx']>=25:moves.append(s)
    return moves

def ai_due(important,st,now):
    return bool(important) and os.getenv('ATLAS_AI')=='1' and now-st.get('ai',0)>1800

def ai(payload):
    try:
        result=subprocess.run(['codex','exec','--ephemeral','--skip-git-repo-check','--sandbox','read-only','-'],
            input='Sadece verilen sayisal veriyi Turkce analiz et. Arac kullanma. Emir verme. UTC epoch zamanlari. '+json.dumps(payload),
            text=True,encoding='utf8',capture_output=True,timeout=90,creationflags=subprocess.CREATE_NO_WINDOW)
        if result.returncode:status['AI']='kota/hata'
        else:
            Path('runtime/atlas_ai.txt').write_text(result.stdout,encoding='utf8')
            status['AI']='ok' if result.stdout.strip() else 'bos yanit'
    except Exception as e:status['AI']=err(e)

def guard_legacy():
    # The first launcher released its lock before main(). Do not race it.
    # This port guard is for the Windows desktop only. Cloud containers are
    # isolated and already protected by storage.exclusive('atlas').
    if os.name != 'nt':
        return
    import socket
    with socket.socket() as probe:
        probe.setsockopt(socket.SOL_SOCKET,socket.SO_EXCLUSIVEADDRUSE,1)
        try:probe.bind(('127.0.0.1',8787))
        except OSError as exc:
            if getattr(exc,'winerror',None) in (10048,10013):
                raise SystemExit('8787 kullanimda veya engelli. Ikinci Atlas baslatilmadi.') from exc
            raise
    p=Path('runtime/atlas.json')
    if p.exists() and time.time()-p.stat().st_mtime<5:
        before=p.stat().st_mtime_ns
        time.sleep(2.4)
        if p.stat().st_mtime_ns!=before:raise SystemExit('atlas.json aktif. Ikinci Atlas baslatilmadi.')

def publish(detail):
    detail['status'].pop('engine',None)
    detail['status'].pop('snapshotError',None)
    try:
        retries=storage.atomic('runtime/atlas.json',detail)
    except OSError as e:
        status['snapshotError']=err(e)
        print('JSON kaydi ertelendi',err(e),flush=True)
        return False
    status.pop('snapshotError',None)
    status.pop('engine',None)
    status['lastSnapshot']=detail['utc']
    status['writeRetries']=status.get('writeRetries',0)+retries
    return True

def main():
    os.environ['ATLAS_AI']='0'
    guard_legacy()
    journal=storage.Journal('atlas.sqlite')
    db=feed.connect()
    st=journal.load() or dict(balance=18.78,seen={},positions={},closed={})
    for task in (contracts,stream,candles,feed.serve,feed.poll,feed.bls,feed.bitcoin,feed.fred,feed.coingecko):spawn(task)
    import atlas_analysis, atlas_watch, atlas_sources
    spawn(atlas_sources.ecb,feed.health)
    import atlas_discovery
    spawn(atlas_discovery.run)
    spawn(radar.chart_scan,status)
    spawn(radar.layers.prop_worker,status)
    def service(name,fn,*args):
        with storage.exclusive(name):
            while True:
                try:fn(*args)
                except Exception as e:
                    import atlas_log
                    atlas_log.event(name,e)
                    status[name]=err(e)
                time.sleep(15)
    import atlas_prop,atlas_social,atlas_history
    import atlas_global,atlas_validation
    spawn(service,'walk_forward',atlas_validation.worker,status)
    spawn(service,'global_news',atlas_global.worker,status)
    spawn(service,'atlas_pump180',atlas_history.worker,status)
    spawn(service,'atlas_prop',atlas_prop.worker,status)
    spawn(service,'atlas_social',atlas_social.worker,status)
    import atlas_agent
    import atlas_cohort
    spawn(service,'atlas_cohort',atlas_cohort.worker,status)
    spawn(service,'atlas_agent',atlas_agent.worker,status)
    import atlas_tavily
    spawn(service,'atlas_tavily',atlas_tavily.worker,status)
    import atlas_llm
    spawn(service,'atlas_llm',atlas_llm.worker,status)
    spawn(service,'atlas_analysis',atlas_analysis.serve)
    spawn(service,'atlas_dominance',atlas_watch.display_only)
    import atlas_flow
    for venue in ('spot','future'):spawn(atlas_flow.stream,venue,status)
    spawn(service,'atlas_wide',radar.wide,status,err)
    spawn(service,'atlas_radar',radar.run,status,err)
    spawn(service,'atlas_monitor',radar.monitor,status,err)
    if atlas_telegram.enabled():spawn(service,'atlas_telegram',atlas_telegram.run,status)
    else:status['telegram']='off'
    recent=deque(maxlen=3)
    notices=deque(maxlen=64)
    checkpoint=0
    last=lastCorr=heartbeat=0
    flows={}
    corr={}
    if os.getenv('ATLAS_AI')=='1':status['AI']='beklemede'
    if sys.stdout and sys.stdout.isatty():os.system('')
    while not Path('runtime/atlas.stop').exists():
        now=time.time()
        try:
            with lock:snap=copy.deepcopy(quotes)
            for symbol,q in snap.items():
                if 'cvd' in q:
                    window=flows.setdefault(symbol,deque(maxlen=320))
                    if window and (window[-1][1]>q['buy'] or window[-1][2]>q['sell'] or now-window[-1][0]>5):window.clear()
                    window.append((now,q['buy'],q['sell']))
                    while window and now-window[0][0]>60:window.popleft()
                    q['buy60']=q['buy']-window[0][1]
                    q['sell60']=q['sell']-window[0][2]
                    q['pressure']=(q['buy60']-q['sell60'])/(q['buy60']+q['sell60'] or 1)
                q['stale']=stale(q,now)
                q['fresh']=not q['stale']
                if 'oiDelta' in q:
                    q['divergence']=q['oiDelta']*q['priceDelta']<0
                    q['squeezeCandidate']=('short' if q['priceDelta']>0 else 'long') if q['oiDelta']<0 and q['priceDelta'] else None
            data,news=feed.context(db,now)
            if any(abs(now-t)<900 for t,_ in feed.calendar):data['calendar']=[now,1,None,'BLS']
            if all(s in snap and fresh(snap[s],now) for s in ('XAU_USDT','XAG_USDT')) and snap['XAG_USDT']['last']>0:
                data['XAU/XAG']=[min(snap[s]['tickers'] for s in ('XAU_USDT','XAG_USDT')),snap['XAU_USDT']['last']/snap['XAG_USDT']['last'],None,'Gate WS']
            for key,item in feed.health.copy().items():
                if key.startswith('FRED:') and isinstance(item,dict):
                    data['reference:'+item['key']]=[item['checked'],item['value'],None,key+' observation '+item['date']]
            analysis={k:v for k,v in data.items() if v[3] not in feed.TV or k.startswith('USDT.D:')}
            events=cycle(st,db,snap,now,analysis,news)
            core=set(meta)|{p+a+'_USDT' for a in ASSETS for p in ('','1000','10000','1000000')}
            if not data.get('calendar',[0,0])[1] and not any(z[5] and z[3]==3 and now-z[0]<900 for z in news):
                events.extend(radar.entries(st,now,core))
            else:radar.held=tuple(s for s,p in st['positions'].items() if p.get('radar'))
            moves=movement(snap,charts.copy(),now)
            important=bool(moves) or any(e.get('score')==100 and not e['blocked'] for e in events) or any(z[5] and z[3]==3 and now-z[0]<600 for z in news) or st.get('regime',regime(now))!=regime(now)
            if ai_due(important,st,now):
                st['ai']=now
                status['AI']='analiz'
                spawn(ai,dict(t=now,breakouts=moves,GateWS=snap,GateREST={s+str(n):f for (s,n),f in charts.copy().items()},macro=analysis,news=[z[:6] for z in news if z[5]],regime=regime(now)))
                events.append(dict(t=now,event='ai',breakouts=moves))
            if st.get('regime')!=regime(now):
                st['regime']=regime(now)
                events.append(dict(t=now,event='regime'))
            if events or (st['positions'] and now-checkpoint>=15):
                journal.commit(st,events)
                checkpoint=now
                notices.extend(e for e in events if e['event'] in ('open','TP','SL'))
                recent.extend(e for e in events if 'symbol' in e and e['event']!='scan')
            if now-lastCorr>=300:
                corr=radar.correlations(radar.core_returns.copy())
                lastCorr=now
            if now-last>=2:
                status['discovery']=atlas_discovery.health.copy()
                status['dexAudit']=atlas_discovery.cache.get('dexAudit')
                status['radarTraffic']=dict(radar.traffic)
                status['workers']=threading.active_count()
                detail=dict(utc=now,propMinutes=radar.layers.prop_frames.copy(),**IDENTITY,dominanceConfig=dominance_config(),TradingView=tv_values(data),ttlSeconds=TTL,
                    confirmations={s:{INTERVAL[n]:explain(s,n,now) for n in TF} for s in meta},status=status.copy(),GateWS=snap,GateContracts=meta,
                    GateREST={s+str(n):f for (s,n),f in charts.copy().items()},macro=data,news=news,providers=feed.health.copy(),
                    BLS=feed.calendar[:12],breakouts={s:charts[s,5]["t"] for s in moves},correlations=corr,positions=st['positions'],balance=st['balance'],
                    stats={k:metrics(v) for k,v in st['closed'].items()},signals=list(notices),recentSignals=list(recent),performance=st.get('performance',{}),radar=status.get('radar'))
                if publish(detail):
                    atlas_telegram.published=(now,detail['pid'],detail['started'])
                if now-heartbeat>=300:
                    import atlas_log
                    atlas_log.event('heartbeat')
                    heartbeat=now
                view=panel(st,snap,data,news,now,recent)
                try:
                    Path('runtime/atlas.txt').write_text(view,encoding='utf8')
                    status.pop('panelError',None)
                except OSError as exc:status['panelError']=err(exc)
                # A console encoding or a closed pipe must never roll back the engine loop.
                if sys.stdout and sys.stdout.isatty():
                    try:print('\033[2J\033[H'+view,flush=True)
                    except (OSError,UnicodeError,ValueError):status['console']='çıktı kullanılamıyor'
                last=now
        except Exception as e:
            import atlas_log
            atlas_log.event('engine',e)
            status['engine']=err(e)
            print('Engine',err(e),flush=True)
            st=journal.load() or dict(balance=18.78,seen={},positions={},closed={})
            time.sleep(2)
        time.sleep(.2)
if __name__=='__main__':
    os.chdir(Path(__file__).resolve().parent)
    with storage.exclusive('atlas'):
        try:main()
        except KeyboardInterrupt:pass
