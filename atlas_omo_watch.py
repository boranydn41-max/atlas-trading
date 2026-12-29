"""Read-only OMO research, independent from Gate paper execution and real-account state."""
from datetime import datetime, timezone
from html import escape
import math

ASSETS=('XAU','EURUSD','XAG','BTC','ETH','GBPUSD')
RISK_USD=5.0

def fresh(f,n,now):
    return isinstance(f,dict) and isinstance(f.get('t'),(int,float)) and 0<=now-f['t']<n*60

def watch(rest,asset,now):
    """Evaluate latest closed 15m BOS then a subsequent closed 5m retest.
    This is a candidate observation, not executable broker pricing."""
    try:
        dt=datetime.fromtimestamp(now,timezone.utc)
        # Conservative UTC overlap/session windows; no weekend FX/metal observations.
        if asset in ('XAU','XAG') and (dt.weekday()>=5 or not (8<=dt.hour<10 or 14<=dt.hour<17)):
            return None
        s=asset+'_USDT'
        f,h,m=[rest.get(s+str(n)) for n in (15,60,5)]
        if not all(fresh(v,n,now) for v,n in ((f,15),(h,60),(m,5))): return None
        ema20,ema50=h['ema'][:2]
        side=int(ema20>ema50)-int(ema20<ema50)
        if not side or h.get('warm',0)<51:return None
        atr=float(f['atr'])
        if not math.isfinite(atr) or atr<=0:return None
        # Recover recent BOS from the official candle-derived event list.
        level=f['resistance' if side>0 else 'support'] if f.get('bos')==side else None
        broken=f['t'] if level is not None else None
        if level is None:
            # Events do not store direction; infer only from a matching explicit prior retest.
            if f.get('retest')!=side or f.get('previousBos')!=side:return None
            match=[x for x in f.get('events',[]) if len(x)>=3 and x[0]==f['t']-900]
            if len(match)!=1:return None
            broken,_,level=match[0]
        if not isinstance(level,(int,float)) or not math.isfinite(level) or level<=0 or side*(f['c']-level)<=0:return None
        bars=m.get('candles',[])
        if not bars:return None
        latest=bars[-1]
        if len(latest)!=6 or latest[0]+300!=m['t']:return None
        t,o,high,low,c,v=latest
        if not all(isinstance(x,(int,float)) and math.isfinite(x) for x in latest) or not 0<low<=min(o,c)<=max(o,c)<=high:return None
        # 5m candle must OPEN at/after confirmed BOS; no look-ahead.
        if t<broken:
            return dict(stage='watch',side=side,level=level,bar=broken)
        tol=.15*atr
        touched=(low<=level+tol and low>=level-atr) if side>0 else (high>=level-tol and high<=level+atr)
        confirmed=touched and side*(c-level)>0 and side*(c-o)>0
        if not confirmed:
            if side*(c-level)<=0:return None
            return dict(stage='watch',side=side,level=level,bar=broken)
        stop=min(low,level)-tol if side>0 else max(high,level)+tol
        dist=abs(c-stop)
        if not 0<dist<=.02*c:return None
        target=c+side*2.5*dist
        if target<=0:return None
        return dict(stage='retest',side=side,level=level,bar=m['t'],reference=c,stop=stop,target=target,
                    grossRR=2.5,risk=RISK_USD)
    except (KeyError,TypeError,ValueError,IndexError,OverflowError):return None

def observations(d,now):
    rest=d.get('GateREST',{})
    for asset in ASSETS:
        # FX source supplies close-only rows, not broker OHLC; no fabricated retest.
        if asset.endswith('USD'):continue
        p=watch(rest,asset,now)
        if not p:continue
        direction='LONG' if p['side']>0 else 'SHORT'
        if p['stage']=='watch':
            text=(f'👀 <b>ATLAS OMO | {asset}/USD | {direction} TAKİP</b>\n'
                  f'━━━━━━━━━━━━━━\n15M kırılım: {p["level"]:.8g}\n'
                  '1H EMA20/50 uyumlu · 5M retest bekleniyor.\n'
                  'Giriş, SL ve TP henüz oluşmadı.')
        else:
            entry,sl,tp=p['reference'],p['stop'],p['target']
            dist=abs(entry-sl)
            t1=entry+p['side']*dist
            t2=entry+p['side']*2*dist
            text=(f'{"🟢" if p["side"]>0 else "🔴"} <b>ATLAS OMO | {asset}/USD | {direction} ARAŞTIRMA</b>\n'
                  '━━━━━━━━━━━━━━\n1H trend · 15M BOS · 5M retest ✓\n'
                  f'🎯 Referans giriş: {entry:.8g}\n'
                  f'🛑 SL: {sl:.8g} | %{100*dist/entry:.2f}\n'
                  f'🥉 TP1: {t1:.8g} | %{100*dist/entry:.2f}\n'
                  f'🥈 TP2: {t2:.8g} | %{200*dist/entry:.2f}\n'
                  f'🥇 TP3: {tp:.8g} | %{100*abs(tp-entry)/entry:.2f}\n'
                  '⚖️ Brüt R/R 1:2.5 · planlanan risk 5 USD\n'
                  'Maliyet sonrası R/R ve lot: manuel kontrol.')
        text+='\nGate vekil fiyatı · Maven kotasyonu değil. Gerçek hesap ve haber koşulları teyitsiz. Emir değil.'
        yield f'research/omo/{asset}/{p["stage"]}/{p["bar"]}/{p["side"]}',text


def register(book,uid,d,now):
    """Keep at most one reference watch per asset. Not an order or paper fill."""
    if uid in book:return True
    parts=uid.split('/')
    if len(parts)!=6 or parts[:2]!=['research','omo'] or parts[3]!='retest':return False
    asset=parts[2]
    if asset not in ASSETS:return False
    if any(p.get('asset')==asset for p in book.values()):return False
    p=watch(d.get('GateREST',{}),asset,now)
    if not p or p['stage']!='retest' or uid!=f'research/omo/{asset}/retest/{p["bar"]}/{p["side"]}':return False
    book[uid]=dict(p,asset=asset,created=now,highest=0)
    return True


def followups(book,sent,d,now):
    """Observe fresh executable-side proxy quotes after actual message delivery.
    Report observed levels, never pretend execution, fill, realized P/L or full tick coverage."""
    for uid,p in list(book.items()):
        delivered=sent.get(uid)
        if not isinstance(delivered,(int,float)):
            if now-p['created']>300:book.pop(uid,None)
            continue
        if now-delivered>=3600:
            book.pop(uid,None)
            yield uid+'/end',f'⌛ ATLAS OMO | {p["asset"]}/USD\n60 dk referans takibi bitti. Gerçek pozisyon bilgisi yok.'
            continue
        q=d.get('GateWS',{}).get(p['asset']+'_USDT',{})
        ts=q.get('book_ticker')
        px=q.get('bid' if p['side']>0 else 'ask')
        if not all(isinstance(v,(int,float)) and math.isfinite(v) for v in (ts,px)) or px<=0:continue
        if not (delivered<=ts<=now and now-ts<10 and ts>p.get('lastQuote',0)):continue
        p.update(lastQuote=ts,lastPrice=px)
        side,entry,sl,target=(p[k] for k in ('side','reference','stop','target'))
        if side*(px-sl)<=0:
            book.pop(uid,None)
            yield uid+'/sl',f'🛑 ATLAS OMO | {p["asset"]}/USD\nSL referansına ulaşıldı: {px:.8g}\nSeviye: {sl:.8g} · Gate gözlemi, işlem sonucu değil.'
            continue
        dist=abs(entry-sl)
        levels=(entry+side*dist,entry+side*2*dist,target)
        crossed=max((i for i,level in enumerate(levels,1) if side*(px-level)>=0),default=0)
        if crossed>p['highest']:
            p['highest']=crossed
            if crossed==3:book.pop(uid,None)
            yield uid+f'/tp{crossed}',f'🎯 ATLAS OMO | {p["asset"]}/USD\nTP{crossed} referansı görüldü: {px:.8g}\nSeviye: {levels[crossed-1]:.8g} · Gate gözlemi, gerçekleşen kâr değil.'


def tracking_summary(book,sent,now):
    lines=['📡 ATLAS | OMO REFERANS TAKİBİ','━━━━━━━━━━━━━━']
    for uid,p in book.items():
        delivery=sent.get(uid)
        age=now-p.get('lastQuote',0)
        current=f'{p["lastPrice"]:.8g} · {int(age)} sn önce' if 'lastPrice' in p and 0<=age<10 else 'güncel kotasyon bekleniyor'
        if not delivery:current='Telegram teslimatı bekleniyor'
        lines.append(f'{p["asset"]}/USD · {"LONG" if p["side"]>0 else "SHORT"}')
        lines.append(f'Giriş {p["reference"]:.8g} | SL {p["stop"]:.8g} | TP3 {p["target"]:.8g}')
        lines.append('Son fiyat: '+current)
    if not book:lines.append('Aktif referans takibi yok.')
    lines.append('Gate vekil fiyatı; gerçek Maven işlemi değildir.')
    return '\n'.join(lines)
