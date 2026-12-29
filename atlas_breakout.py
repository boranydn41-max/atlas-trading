"""Notification policy. Never place or authorize an order."""
import time
import atlas_scenario as scenarios
from html import escape
from urllib.parse import quote
import atlas_strategies as st
import atlas_notes as notes
import atlas_radar as radar

FOCUS=('BTC','ETH','XAU','XAG')
COOLDOWN=1800

def permitted(key):
    # Quarantine automatic altcoin SHORT scenarios until a directional live audit.
    # Keep PROP, historical PAPER outcomes and explicit user analysis available.
    parts=key.split('/')
    if len(parts)==4 and parts[0]=='confirmed-break' and parts[2]=='-1':
        return False
    if key.startswith('research/'):
        return key.startswith(('research/agent/','research/major/','research/catalyst/','research/omo/'))
    return key!='critical/probe33' and key.startswith(('cmd/','part/cmd/','confirmed-break/','critical/','verified-news/','outcome/','invalidated/','recovery/'))

def crossed(f,one):
    # A wick or a 1m bar contained in the breakout candle cannot confirm.
    side=f.get('bos',0)
    origin=f['t']
    if side in (-1,1):
        level=f['resistance' if side==1 else 'support']
    elif f.get('retest') in (-1,1):
        side=f['retest']
        previous=[e for e in f.get('events',[]) if e[0]==origin-300]
        if not previous:return
        level=previous[-1][2]
        if f.get('previousBos')!=side:return
    else:return
    if one['t']<=origin or (one['c']-level)*side<=0 or (f['c']-level)*side<=0:return
    if f.get('rv',0)<st.RV_TREND or f.get('adx',0)<18 or (f['rsi']-50)*side<=0:return
    return side,level

def assess(row,d,now):
    fs=st.current(row['frames'],now)
    if len(fs)!=len(st.layers.periods) or not st.future(row):return
    f=fs['5m']
    result=crossed(f,fs['1m'])
    if not result:return
    side,level=result
    sym=row['symbol']
    if not sym.endswith('_USDT') or st.direction(fs)!=side or fs['15m']['trend']!=side:return
    if not notes.risk(d,now).startswith('Takvim') or d.get('macro',{}).get('calendar',[0,0])[1]:return
    x=row['micro']
    if not 0<=now-x.get('book_ticker',0)<15 or x.get('cvd',0)*side<=0:return
    if (x.get('bid' if side>0 else 'ask',level)-level)*side<=0:return
    if x.get('imbalance',0)*side<-.35:return
    cards=st.evaluate(row,now)
    kinds=[st.PUMP,st.MOMENTUM,st.LONG] if side>0 else [st.FADE,st.SHORT]
    accepted=[cards[k] for k in kinds if k in cards and cards[k]['confirmed'] and st.eligible(cards[k])]
    if not accepted:return
    return side,level,accepted[0]['kind']

def focus(a,d,now):
    s=a+'_USDT'
    q=d.get('GateWS',{}).get(s,{})
    m=d.get('GateContracts',{}).get(s,{})
    if not q.get('fresh') or not 0<=now-q.get('book_ticker',0)<8 or not 0<=now-q.get('trades',0)<60:return
    if not st.future(dict(symbol=s,contract=m)) or not 0<=now-m.get('checked',0)<120:return
    frames=st.current({k:d.get('propMinutes',{}).get(a) if n==1 else d.get('GateREST',{}).get(s+str(n)) for n,k in st.layers.periods.items()},now)
    if not all(k in frames for k in ('5m','15m','1h','4h')):return
    import atlas_major
    result=atlas_major.prop_context(frames,now)
    if not result:return
    side,level=result
    if q.get('pressure',0)*side<=0 or q.get('imbalance',0)*side<-.35 or side*q.get('rate',0)>.001:return
    if (q.get('bid' if side>0 else 'ask',level)-level)*side<=0:return
    if not notes.risk(d,now).startswith('Takvim') or d.get('macro',{}).get('calendar',[0,0])[1]:return
    metal=a in ('XAU','XAG')
    if q.get('spread',999)>(5 if metal else 12):return
    if metal:
        from atlas_core import regime
        if d.get('macro',{}).get(a+'_OPEN',[0,0])[1]!=1 or regime(now) in ('holiday','weekend'):return
        dx=d.get('TradingView',{}).get('DXY')
        if not dx or not 0<=now-dx[0]<900:return
    f=dict(frames['15m'],periodMinutes=15)
    return s,f,side,level,'PROP 15M LONG' if side>0 else 'PROP 15M SHORT'

def account_for(profile,d,live):
    import atlas_prop
    account=(dict(balance=d.get('propBalance',atlas_prop.EQUITY),positions={})
             if profile=='prop' else dict(d))
    plans=[v['plan'] for v in live if v.get('profile','crypto')==profile
           and v['symbol'] not in account.get('positions',{})]
    return dict(account,signalRisk=sum(p['risk'] for p in plans),
                signalMargin=sum(p['margin'] for p in plans))


def validated(row,d,now):
    """Re-check all inputs at dispatch. Never trust an earlier score or cached plan."""
    import atlas_technical as tech
    import atlas_validation as validation
    import atlas_global
    if not row.get('setups') or not any(v['eligible'] for v in validation.reports.values()):return
    if not notes.risk(d,now).startswith('Takvim') or d.get('macro',{}).get('calendar',[0,0])[1]:return
    for setup in tech.evaluate(row,now,atlas_global.active.get(row['symbol'])):
        if validation.reports.get(setup['kind'],{}).get('eligible'):
            return setup

def alerts(history,d,rows,now):
    found=[]
    contexts={}
    for asset in FOCUS:
        item=focus(asset,d,now)
        if item:
            sym=item[0]
            found.append((*item,d['GateWS'][sym],d['GateContracts'][sym],'prop','—',{}))
    for row in radar.rank(rows,now):
        s=row['symbol']
        if s in ('BTC_USDT','ETH_USDT','XRP_USDT','XAU_USDT','XAG_USDT'):continue
        import atlas_technical,atlas_validation
        candidate=validated(row,d,now)
        # Legacy altcoin 5m breakout is not a validated trading model.
        # It can still be examined via research/analysis commands.
        result=(candidate['side'],candidate['level'],candidate['kind']) if candidate else None
        if result:
            fs=st.current(row.get('frames',{}),now)
            f15=fs.get('15m',{})
            side=result[0]
            if side<0:continue  # automatic altcoin SHORT quarantine
            # No isolated 5m entry, and no chasing extremely extended RSI.
            if f15.get('trend')!=side or not 32<=f15.get('rsi',-1)<=72:continue
            if side<0 and (f15.get('bos')!=-1 and f15.get('retest')!=-1 or st.direction(fs)!=-1):continue
            if side<0 and fs.get('5m',{}).get('rsi',0)<30:continue

            f=row['frames']['5m']
            if candidate:
                floor,_=atlas_technical.MODELS[candidate['kind']]
                f=dict(f,atr=f['atr']*floor/1.5,advancedSignal=True)
            ctx=row.get('fundamental',{})
            multiple=ctx.get('valuationMultiple')
            contexts[s]=' · '.join(src+' ilgi artışı (örnek)' for src,z in ctx.get('attention',{}).items() if z.get('rising') and 0<=now-z.get('t',0)<900)
            try:
                if st.evidence(s,now)[1]:contexts[s]+=' · resmî proje sürümü'
            except (TypeError,KeyError,ValueError,AttributeError):pass
            if multiple is not None:f=dict(f,valuation=multiple)
            found.append((s,f,*result,row['micro'],row['contract'],'crypto','—' if candidate else st.evaluate(row,now)[result[2]]['score'],ctx))
    for s,f,side,level,kind,x,m,profile,score,ctx in sorted(found,key=lambda row:row[4]!=st.PUMP):
        live=[v for v in history.values() if v.get('plan') and not v.get('closed') and not v.get('invalid')
              and (now-v['sent']<=3600 or v.get('profile')=='prop') and (now<v['expires'] or v.get('entered'))]
        if any(v['symbol']==s and v.get('profile','crypto')==profile for v in live):continue
        account=account_for(profile,d,live)
        early=history.get('base/'+s,{})
        if profile=='crypto' and side>0 and kind==st.LONG and 0<f['t']-early.get('bar',-10000)<=900:
            kind='EARLY PUMP LONG'
        plan=scenarios.scenario(s,kind,side,dict(f,breakLevel=level),x,m,account,now)
        if not plan:continue
        key=('prop/' if profile=='prop' else '')+s+'/'+str(side)
        old=history.get(key,{})
        if old.get('bar',0)>=f['t']:continue
        changed=bool(old.get('level') and not old.get('invalid') and
            abs(level-old['level'])>=max(1.5*f['atr'],.005*level))
        urgent=kind==st.PUMP and isinstance(score,(float,int)) and score>=85 and (changed or old.get('kind')!=kind)
        if now-old.get('sent',-COOLDOWN)<(300 if urgent else 600 if changed else COOLDOWN):continue
        uid='confirmed-break/'+key+'/'+str(f['t'])
        import atlas_visual
        import atlas_discovery as discovery
        from datetime import datetime
        import re
        news=None
        for item in discovery.cache.get('listings',[]):
            try:
                ts=datetime.fromisoformat(item['release'].replace('Z','+00:00')).timestamp()
                if not 0<=now-ts<=3600:continue
                if not re.search(r'\('+re.escape(s[:-5])+r'\)',item['title']):continue
                news=(atlas_visual.clock(ts)+' TRT · Gate · '+item['title'],item['url'])
                break
            except (TypeError,KeyError,ValueError,AttributeError):continue
        if changed and now-old['sent']<3600:kind+=' · güncellendi'
        radar.tracking[s]=now+3600
        frame={k:f[k] for k in ('c','t','support','resistance','vwap','rsi','bos','retest','choch','overlay') if k in f}
        a=dict(bar=f['t'],sent=now,uid=uid,level=level,sl=plan['sl'],side=side,symbol=s,
               expires=min(now+300,f['t']+60*f.get('periodMinutes',5)),periodMinutes=f.get('periodMinutes',5),plan=plan,rv=f['rv'],cash=account['balance'],profile=profile,score=score,
               day=x.get('futureDay',x.get('day')),cap=ctx.get('cap') or {},
               dominance=atlas_visual.dominance(d,now),
               frame=frame,kind=kind)
        if f.get('advancedSignal'):
            a['advancedSignal']=True
            a['maxMinutes']=atlas_technical.MODELS[kind.split(' ·')[0]][1]
        if a['expires']-now<12:continue
        import atlas_history
        a['repeat']=atlas_history.context(s,now)
        a['additional']=contexts.get(s,'') if profile=='crypto' else '15m yapı + sonraki 5m kapanışı · yeni modelin getirisi ve firma kuralları doğrulanmadı'
        if news:a['additional']=news[0]+(' · '+a['additional'] if a['additional'] else '')
        a['facts']={k:x[k] for k in ('cvd','pressure','oi','rate','spotDelta','spread') if x.get(k) is not None}
        history[key]=a
        yield uid,atlas_visual.caption(a,news)

def levels(f,side,x,m):
    import math
    price=x['ask' if side>0 else 'bid']
    fee=float(m.get('taker_fee_rate',.0005))
    spread=x['spread']/1e4
    slip=max(2,float(x.get('buySlip10') or 0),float(x.get('sellSlip10') or 0))/1e4
    funding=abs(float(x['rate']))
    if not all(math.isfinite(v) and v>=0 for v in (fee,spread,slip,funding)):return
    cost=price*(2*fee+spread+2*slip+funding)
    tick=float(m.get('order_price_round') or price*1e-8)
    dist=math.ceil(1.5*f['atr']/tick)*tick
    if not 0<=cost<dist/2 or 2*dist>=price:return
    end=price+side*.1*f['atr']
    sl=price-side*dist
    tp=price+side*2*dist
    rr=(2*dist-cost)/(dist+cost)
    return (f'PAPER · Giriş {min(price,end):.8g}–{max(price,end):.8g} · SL {sl:.8g} · TP {tp:.8g}\n'
            f'Kotasyonda net ödül/risk {rr:.2f} · tahmini gidiş dönüş {cost/price*1e4:.1f} bp '
            f'(komisyon, spread, kayma, 1 dönem mutlak funding)')
