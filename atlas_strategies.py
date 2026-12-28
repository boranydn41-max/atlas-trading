"""Independent read-only scorecards. No order or paper entry functions."""
import time
import atlas_layers as layers

EARLY,LONG,SHORT,FADE,PROP='EARLY PUMP','LONG','SHORT','PUMP SHORT','PROP'
PUMP='PUMP LONG'
MOMENTUM='MOMENTUM LONG'
ICONS={PUMP:'🔥',MOMENTUM:'📈',EARLY:'🚀',LONG:'🟢',SHORT:'🔴',FADE:'📉',PROP:'🥇'}
BANDS=((85,'Öncelikli'),(75,'Güçlü'),(60,'İzleme'),(0,'Yetersiz veri veya puan'))
WATCH,STRONG=BANDS[2][0],BANDS[1][0]
MAX_MOVE={'5':1,'15':2,'60':4,'240':7,'1440':10}
RV_EARLY,RV_TREND,COMPRESS,EXTENSION=1.6,1.15,.8,20
# label : points. Each card adds to exactly 100. Required evidence is separate.
WEIGHTS={
 PUMP:{'birikim':15,'yukarı yapı':15,'pozitif CVD':15,'spot alım':10,'hacim anomalisi':15,'OI artışı':10,'defter':10,'üst yön':5,'10–30':5},
 MOMENTUM:{'ivme':20,'hacim anomalisi':15,'pozitif CVD':15,'spot alım':10,'kırılım':15,'defter':10,'OI artışı':10,'üst yön':5},
 EARLY:{'yatay fiyat':15,'hacim anomalisi':20,'daralan bant':10,'pozitif CVD':12,'spot alım':13,'OI artışı':10,'short sıkışması':5,'DEX hızlanması':5,'yeni piyasa':5,'resmî gelişme':5},
 LONG:{'üst yön':18,'yukarı yapı':18,'retest':12,'dip süpürmesi':7,'yükseliş FVG':5,'momentum':12,'hacim':10,'pozitif CVD':10,'spot alım':8},
 SHORT:{'üst yön':18,'destek kırıldı':20,'başarısız retest':16,'negatif momentum':14,'negatif CVD':14,'satış baskısı':10,'hacim':8},
 FADE:{'uzama':10,'negatif ayrışma':15,'başarısız kırılım':12,'tepe süpürmesi':10,'aşağı CHoCH':13,'OI çözülmesi':8,'yüksek fonlama':7,'negatif CVD':15,'başarısız retest':10},
 PROP:{'üst yön':20,'alt yön':15,'retest':15,'hacim':10,'akış':15,'likidite':10,'momentum':5,'seans':5,'makro mevcut':5}}
REQUIRED={
 PUMP:('birikim','yukarı yapı','pozitif CVD','spot alım','hacim anomalisi','OI artışı','defter','üst yön'),
 MOMENTUM:('ivme','hacim anomalisi','pozitif CVD','spot alım','kırılım','defter'),
 EARLY:('yatay fiyat','hacim anomalisi','pozitif CVD','spot alım'),
 LONG:('üst yön','yukarı yapı','momentum','hacim','pozitif CVD'),
 SHORT:('üst yön','destek kırıldı','başarısız retest','negatif momentum','negatif CVD','satış baskısı'),
 FADE:('uzama','negatif CVD','başarısız retest'),
 PROP:('üst yön','alt yön','retest','hacim','akış','likidite')}
if any(sum(w.values())!=100 or min(w.values())<0 or not set(REQUIRED[k])<=w.keys() for k,w in WEIGHTS.items()):
    raise ValueError('strategy configuration')

def band(score):
    return next(name for minimum,name in BANDS if score>=minimum)

def card(kind,checks,missing=(),risks=()):
    weights=WEIGHTS[kind]
    yes={key:v for key,v in weights.items() if checks.get(key)}
    need=[key for key in REQUIRED[kind] if key not in yes]+list(missing)
    value=sum(yes.values())
    return dict(kind=kind,score=value,band=band(value),parts=yes,need=need,risks=list(dict.fromkeys(risks)),
                confirmed=not need and not risks and value>=STRONG)

def current(frames,now):
    return {k:f for n,k in layers.periods.items() if (f:=frames.get(k)) and 0<=now-f['t']<n*60}

def direction(fs):
    votes=[fs[k]['trend'] for k in ('1h','4h','1d') if k in fs]
    return next((v for v in (1,-1) if votes.count(v)>=2),0)

def future(r):
    m=r.get('contract') or {}
    return bool(m.get('name')==r['symbol'] and m.get('status')=='trading' and m.get('type')=='direct'
                and not m.get('in_delisting') and not m.get('is_pre_market'))

def evidence(symbol,now):
    import atlas_discovery as disc
    c=disc.cache
    base=symbol.rsplit('_',1)[0]
    dex=c.get('dex',{})
    active=False
    if 0<=now-dex.get('utc',0)<600:
        for p in dex.get('matched',[]):
            if p['gate']!=base or p['boost'] or not p['liquidity']:continue
            a,b=p['trades']['m5'],p['trades']['h1']
            if None not in (*a.values(),*b.values()) and a['buys']>a['sells'] and sum(a.values())>=10 and 12*sum(a.values())>2*sum(b.values()):
                active=True;break
    release=False
    if 0<=now-disc.health.get(base,{}).get('t',0)<7200:
        from datetime import datetime
        for item in c.get('news:'+base,[]):
            try:release|=0<=now-datetime.fromisoformat(item['updated'].replace('Z','+00:00')).timestamp()<86400
            except (ValueError,KeyError,TypeError,AttributeError):continue
    return active,release

def pump_priority(row):
    x=row.get('future')
    if not x:return 0
    band=10<=x['day']<=30
    burst=(x.get('burst') or {}).get('cvd',0)>0
    accumulation=x['growth']>=.005 and abs(x['move'])<1
    spot=row.get('spot',{})
    joint=burst and (spot.get('burst') or {}).get('cvd',0)>0
    early=x['day']<30 and x['growth']>=.005 and 0<=x['move']<1
    score=5*band+3*burst+2*accumulation+3*joint+2*early+int(x['move']>=.5)
    return max(0,score-5) if x['day']>=70 else score

def evaluate(r,now):
    fs=current(r['frames'],now)
    f=fs.get('5m')
    if r.get('quality')=='STALE' or not f or not 0<=now-r['checked']<150:return {}
    x=r['micro']
    has_fut=future(r)
    flow=0<=now-x.get('flowTime',0)<=90 and x.get('cvd') is not None
    cvd=x.get('cvd',0) if flow else 0
    spot=x.get('spotDelta',0) if flow and 0<=now-x.get('spotTime',0)<=90 else 0
    oi=x.get('oi') if has_fut and 0<=now-x.get('oiTime',0)<=610 else None
    rate=x.get('rate') if has_fut else None
    upper=direction(fs)
    change=r.get('changes',{})
    flat=all(stamp in fs for stamp in ('5m','15m','1h','4h')) and all(change.get(k) is not None and abs(change[k])<v for k,v in MAX_MOVE.items())
    huge=(x.get('day') or 0)>=EXTENSION or r.get('tier',0)>=EXTENSION
    squeeze=(rate or 0)<-.0003 and (oi or 0)>0 and cvd>0
    try:dex,news=evidence(r['symbol'],now)
    except (TypeError,ValueError,KeyError,AttributeError,IndexError):
        dex,news=False,False
    risks=[]
    if x.get('imbalance') is None or x.get('depth',0)<=0:risks.append('defter eksik')
    if not flow:risks.append('akış eski')
    if has_fut and (x.get('spotDelta') is None or not 0<=now-x.get('spotTime',0)<=90):
        risks.append('spot akış eksik veya eski')
    if len(fs)<len(layers.periods):risks.append('eksik dilim '+','.join(k for k in layers.periods.values() if k not in fs))
    if x.get('spread',999)>12 or x.get('depth',0)<3000 or x.get('volume',0)<1e6:risks.append('likidite veya spread')
    if x.get('repeatRatio',0)>.75 or f['rv']>15 or f['atr']/f['c']>.045:risks.append('olağandışı işlem')
    if has_fut and (oi is None or rate is None or x.get('basis') is None):risks.append('türev veya baz eksik')
    if abs(rate or 0)>.001 or abs(oi or 0)>.12 or abs(x.get('basis') or 0)>.012:risks.append('türev aşırılığı')
    if abs(x.get('imbalance',0))>.85:risks.append('tek taraflı defter')
    if not has_fut:risks.append('aktif vadeli teyitsiz')
    if has_fut and not 0<=now-x.get('book_ticker',0)<15:risks.append('defter yenilenmeli')
    if not r['symbol'].endswith('_USDT'):risks.append('USDT dışı')
    up=f['bos']==1 or f['choch']==1 or f.get('mss')==1 or f['retest']==1
    down=f['bos']==-1 or f['retest']==-1
    general={'pozitif CVD':cvd>0,'negatif CVD':cvd<0,'spot alım':spot>0,'hacim':f['rv']>=RV_TREND,
             'başarısız retest':f['retest']==-1}
    buying=risks+(['spot satış'] if spot<0 else [])
    selling=risks+(['spot alım ters'] if spot>0 else [])
    checks=dict(general)
    checks.update({'yatay fiyat':flat and not huge,'hacim anomalisi':f['rv']>=RV_EARLY,
        'daralan bant':r.get('compression',1)<COMPRESS,'OI artışı':(oi or 0)>0,'short sıkışması':squeeze,
        'DEX hızlanması':dex,'yeni piyasa':r.get('newMarket',False),'resmî gelişme':news})
    out={EARLY:card(EARLY,checks,[] if checks['daralan bant'] or checks['OI artışı'] else ['sıkışma veya OI artışı'],
                    buying+(['hareket uzamış'] if f['rsi']>=70 else []))}
    checks={**general,'üst yön':upper==1,'yukarı yapı':up,'retest':f['retest']==1,
        'dip süpürmesi':f['sweep']==1,'yükseliş FVG':any(g[0]==1 for g in f['fvg']),
        'momentum':f['macd'][2]>0 and f['rsi']>50}
    out[LONG]=card(LONG,checks,[] if f['bos']==1 or f['retest']==1 else ['kırılım veya retest'],
                   buying+(['uzama'] if huge or f['rsi']>=75 else []))
    out[EARLY]['confirmed']=False
    if not has_fut:return out
    moves=[change.get(k) for k in ('1','3','5','15')]
    accelerating=all(v is not None and v>0 for v in moves) and moves[1]>=.6 and moves[2]>=1
    momentum={**general,'ivme':accelerating,'hacim anomalisi':f['rv']>=RV_EARLY,
              'kırılım':f['bos']==1 or f['retest']==1,'defter':x.get('imbalance',0)>0,
              'OI artışı':(oi or 0)>0,'üst yön':upper==1}
    pumpchecks={**momentum,'birikim':r.get('priorCompression',1)<COMPRESS,
        'yukarı yapı':f['bos']==1 or f['retest']==1,'10–30':10<=x.get('futureDay',x.get('day',0))<=30}
    blockers=buying.copy()
    if x.get('futureDay',x.get('day',0))>=70:blockers.append('günlük hareket uzamış')
    if not accelerating or f['rsi']>=82 or (change.get('5') or 0)>6:blockers.append('ivme veya uzama')
    liquid=x.get('liquidations') or {}
    if any(float(v or 0)>x.get('volume',0)*.001 for v in liquid.values()):blockers.append('likidasyon şoku')
    out[PUMP]=card(PUMP,pumpchecks,risks=blockers)
    guard=buying.copy()
    if x.get('futureDay',x.get('day',0))>=70 or upper<0 or f['rsi']>=85 or f['macd'][2]<=0 or (change.get('5') or 0)>8:
        guard.append('ters trend veya aşırı ivme')
    out[MOMENTUM]=card(MOMENTUM,momentum,risks=guard)
    checks={**general,'üst yön':upper==-1,'destek kırıldı':down,
        'negatif momentum':f['macd'][2]<0 and f['rsi']<50,
        'satış baskısı':spot<0 or (flow and 0<=now-x.get('book_ticker',0)<15 and x.get('imbalance',0)<-.12)}
    out[SHORT]=card(SHORT,checks,risks=selling)
    checks={**general,'uzama':huge,'negatif ayrışma':(flow and x.get('negativeCvd')) or f['div']==-1,
        'başarısız kırılım':'başarısız kırılım' in r['reasons'],'tepe süpürmesi':f['sweep']==-1 or 'likidite süpürmesi' in r['reasons'],
        'aşağı CHoCH':f['choch']==-1 or 'CHoCH' in r['reasons'],'OI çözülmesi':(oi or 0)<0,'yüksek fonlama':(rate or 0)>.0005}
    need=[]
    if not any(checks[k] for k in ('tepe süpürmesi','başarısız kırılım','aşağı CHoCH')):need.append('reddedilme')
    if not any(checks[k] for k in ('negatif ayrışma','OI çözülmesi','yüksek fonlama')):need.append('tükenme')
    if not (f['bos']==-1 or f['choch']==-1 or (f.get('previousBos')==-1 and f['retest']==-1)):
        need.append('negatif yapı kırılımı')
    if not down or f['macd'][2]>=0 or f['rsi']>=50:
        need.append('destek kaybı ve negatif momentum')
    if not (f.get('previousBos')==-1 or f['bos']==-1):
        need.append('destek altında kapanış')
    out[FADE]=card(FADE,checks,need,selling)
    return out

def eligible(c):
    p=c['parts'];kind=c['kind']
    if c['score']<WATCH:return False
    if kind==PUMP:return not c['need'] and not c['risks']
    if kind==MOMENTUM:return not c['need'] and not c['risks']
    if kind==EARLY:return all(k in p for k in REQUIRED[kind]) and not c['need'] and 'hareket uzamış' not in c['risks']
    if kind==FADE:return not c['need'] and not c['risks'] and 'uzama' in p and 'negatif CVD' in p and any(k in p for k in ('tepe süpürmesi','başarısız kırılım','aşağı CHoCH'))
    if kind==SHORT:return 'destek kırıldı' in p and 'negatif CVD' in p and 'negatif momentum' in p
    return 'yukarı yapı' in p and 'üst yön' in p and 'momentum' in p and 'pozitif CVD' in p and 'uzama' not in c['risks']

def prop(a,d,now):
    s=a+'_USDT'
    fs=current({k:d.get('propMinutes',{}).get(a) if n==1 else d.get('GateREST',{}).get(s+str(n)) for n,k in layers.periods.items()},now)
    side=direction(fs)
    f=fs.get('5m',{})
    q=d.get('GateWS',{}).get(s,{})
    p=d.get('providers',{})
    fresh=q.get('fresh') and 0<=now-q.get('trades',0)<60
    checks={'üst yön':bool(side),'alt yön':side and all(fs.get(k,{}).get('trend')==side for k in ('1m','15m')),
        'retest':side and f.get('retest')==side,'hacim':f.get('rv',0)>=RV_TREND,
        'akış':fresh and side*q.get('pressure',0)>0,'likidite':fresh and q.get('spread',999)<=(12 if a in ('BTC','ETH') else 5),
        'momentum':side*(f.get('rsi',50)-50)>0,'seans':bool(fs.get('1h',{}).get('sessions')),
        'makro mevcut':all(isinstance(p.get(k),dict) and 0<=now-p[k]['checked']<1800 for k in ('FRED:DGS10','FRED:DFEDTARU'))}
    from atlas_notes import risk
    risks=[] if risk(d,now).startswith('Takvim') else ['haber penceresi']
    if len(fs)<len(layers.periods):risks.append('dilim eksik')
    if a in ('XAU','XAG'):
        dx=d.get('TradingView',{}).get('DXY')
        if not dx or not 0<=now-dx[0]<900:risks.append('DXY teyidi yok')
    return card(PROP,checks,risks=risks)
