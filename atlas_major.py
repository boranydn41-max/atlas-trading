"""Major market observations and higher-timeframe context; no order APIs."""
import math
from html import escape

MAJORS=('BTC','ETH','XRP','XAU','XAG')
PROP=('BTC','ETH','XAU','XAG','EURUSD','GBPUSD')
PERIODS=(15,60,240)

def fresh(f,n,now):
    return bool(f and isinstance(f.get('t'),(int,float)) and 0<=now-f['t']<60*n)

def structural(f,n,now):
    if not fresh(f,n,now):return
    side=f.get('bos',0) or f.get('retest',0)
    if side not in (-1,1):return
    if f.get('bos')==side:
        level=f.get('resistance' if side>0 else 'support')
    else:
        if f.get('previousBos')!=side:return
        matches=[v[2] for v in f.get('events',[]) if len(v)>=3 and v[0]==f['t']-n*60]
        if not matches:return
        level=matches[-1]
    c,atr,rv,adx,rsi=(f.get(k) for k in ('c','atr','rv','adx','rsi'))
    if not all(isinstance(v,(int,float)) and math.isfinite(v) for v in (c,atr,rv,adx,rsi,level)):return
    if min(c,atr,level)<=0 or rv<1.5 or adx<22 or side*(rsi-50)<2:return
    if side*(c-level)<=0:return
    return side,level

def momentum(f,n,now):
    if not fresh(f,n,now):return
    c,o,atr,rv,adx,rsi=(f.get(k) for k in ('c','open','atr','rv','adx','rsi'))
    if not all(isinstance(v,(int,float)) and math.isfinite(v) for v in (c,o,atr,rv,adx,rsi)):return
    if min(c,o,atr)<=0 or rv<2 or adx<22:return
    side=1 if c>o else -1
    if abs(c-o)<1.5*atr or side*(rsi-50)<2:return
    return side,100*(c/o-1)

def observations(d,now):
    from atlas_outlook import CORE,report
    grouped={}
    for key,text in raw_observations(d,now):
        symbol=key.split('/')[2]
        if not symbol.endswith('_USDT') or not key.startswith('research/major/'):
            yield key,text
            continue
        n,t=map(int,key.split('/')[3:5])
        if now-t>600 or now-t<15:
            continue
        if symbol not in grouped or (t,n)>grouped[symbol][:2]:
            grouped[symbol]=(t,n,key,text)
    for symbol,(t,n,key,text) in grouped.items():
        asset=symbol[:-5]
        rest=d.get('GateREST',{})
        if any(not fresh(rest.get(symbol+str(period)),period,now) for period in PERIODS):
            continue
        if asset in CORE:
            text=text.split('━')[0]+escape(report(asset,d,now))+'\nPiyasa gözlemi, işlem emri değil.'
        yield key,text


def raw_observations(d,now):
    import atlas_omo_watch
    yield from atlas_omo_watch.observations(d,now)
    rest=d.get('GateREST',{})
    for asset in MAJORS:
        sym=asset+'_USDT'
        for n in PERIODS:
            f=rest.get(sym+str(n))
            event=structural(f,n,now)
            impulse=momentum(f,n,now)
            if not event and not impulse:continue
            side,level=event if event else (impulse[0],None)
            h=rest.get(sym+'60') or {}
            g=rest.get(sym+'240') or {}
            direction=lambda x,period: {1:'↑',-1:'↓',0:'nötr'}.get(x.get('trend'),'belirsiz') if fresh(x,period,now) else 'veri eski'
            ht=h.get('trend') if fresh(h,60,now) else None
            gt=g.get('trend') if fresh(g,240,now) else None
            # Small countertrend breaks are not major events. Keep exceptional impulses,
            # but label them as countertrend observations, not reversals.
            counter=ht==-side or gt==-side
            if n==15 and counter and not (impulse and impulse[0]==side and f['rv']>=3):continue
            if n==15 and not counter and ht!=side and gt!=side and not impulse:continue
            upper='1H '+direction(h,60)+' · 4H '+direction(g,240)
            label=('Yukarı yapı kırılımı' if side>0 else 'Aşağı yapı kırılımı') if event else ('Güçlü yükseliş' if side>0 else 'Güçlü düşüş')
            if counter:label='Üst trende karşı güçlü tepki — dönüş teyitsiz'
            elif ht==side and gt==side:label+=' — üst trend uyumlu'
            else:label+=' — üst trend teyidi sınırlı'
            text=f"📡 <b>ATLAS · MAJÖR PİYASA</b>\n<b>{asset} · {n}m · {label}</b>\n━━━━━━━━━━━━━━━\n"
            text+=f"Fiyat {f['c']:.8g} · RSI {f['rsi']:.1f} · ADX {f['adx']:.1f}\nGöreli hacim {f['rv']:.2f}× · {upper}\n"
            if level is not None:text+=f"Kırılan seviye {level:.8g}\n"
            if impulse:text+=f"Mum gövdesi değişimi %{impulse[1]:+.2f}\n"
            if (side>0 and f['rsi']>=70) or (side<0 and f['rsi']<=30):text+='Risk: RSI uç bölgede; yeni giriş teyidi değil.\n'
            if counter:text+='Risk: Üst zaman dilimi ters; trend dönüşü doğrulanmadı.\n'
            text+='Gate USDT '+('metal vekil kontratı' if asset in ('XAU','XAG') else 'perpetual')+' · Piyasa gözlemi, işlem emri değil.'
            yield f'research/major/{sym}/{n}/{f["t"]}/{side}',text
    for pair in ('EURUSD','GBPUSD'):
        f=d.get('status',{}).get('majorFX',{}).get(pair)
        if not fresh(f,15,now) or not f.get('bos'):continue
        side=f['bos']
        if side not in (-1,1):continue
        level=f['resistance' if side>0 else 'support']
        text=f"🌐 <b>ATLAS · PROP FX ARAŞTIRMA</b>\n<b>{pair} · 15m · {'Yukarı' if side>0 else 'Aşağı'} kapanış kırılımı</b>\nFiyat {f['c']:.6g} · Seviye {level:.6g} · RSI {f['rsi']:.1f}\nKaynak {escape(f['src'])}\nYalnız kapanış serisi; broker OHLC, hacim ve spread yok. İşlem senaryosu değil."
        yield f'research/major/{pair}/15/{f["t"]}/{side}',text

def prop_context(frames,now):
    """15m structure first, then a subsequent closed 5m execution confirmation."""
    f=frames.get('15m')
    event=structural(f,15,now)
    if not event:return
    side,level=event
    h,g,low=(frames.get(k) for k in ('1h','4h','5m'))
    if not all(fresh(v,n,now) for v,n in ((h,60),(g,240),(low,5))):return
    if h.get('trend')!=side or g.get('trend')!=side:return
    if low['t']<=f['t'] or low.get('trend')!=side or side*(low.get('c',level)-level)<=0:return
    if not isinstance(low.get('rsi'),(int,float)) or side*(low['rsi']-50)<=0:return
    if low.get('rv',0)<1.15:return
    return side,level

def fx_close_frame(rows,now):
    """15m close-only series, 22 contiguous closes from one explicitly identified vendor."""
    if len(rows)<22:return
    rows=rows[:22]
    t,c,rsi,src=rows[0]
    if not 0<=now-t<900 or t%900:return
    if any(ts!=t-i*900 or source!=src or not isinstance(v,(float,int)) or not math.isfinite(v) or v<=0 for i,(ts,v,_,source) in enumerate(rows)):return
    if not isinstance(rsi,(float,int)) or not math.isfinite(rsi) or not 0<=rsi<=100:return
    high=max(z[1] for z in rows[1:21])
    low=min(z[1] for z in rows[1:21])
    side=int(c>high)-int(c<low)
    if not side or side*(rsi-50)<2:return
    # Reject tiny close-only moves relative to the recent close-to-close changes.
    avg=sum(abs(a[1]-b[1]) for a,b in zip(rows[1:],rows[2:]))/20
    if avg<=0 or side*(c-(high if side>0 else low))<.25*avg:return
    return dict(t=t,c=c,rsi=rsi,src=src,bos=side,support=low,resistance=high)
