"""Read-only linear scenarios. No exchange or account writes."""
import math,os

def leverage(asset,kind):
    if 'PUMP' in kind:return 10
    if asset=='BTC':return 20
    if asset in ('XAU','XAG','EURUSD','GBPUSD'):return 100
    if asset=='ETH':return int(os.getenv('ATLAS_ETH_LEVERAGE','10'))
    if 'PUMP' in kind or 'MOMENTUM' in kind:return 10
    n=int(os.getenv('ATLAS_ALT_LEVERAGE','7'))
    if not 7<=n<=15:raise ValueError('alt leverage')
    return n

def risk_used(d):
    return sum(max(p.get('stopRisk',0),p['qty']*(abs(p['entry']-p['sl'])+
        2*p['entry']*(p['fee']+p['slip'])+p['entry']*abs(p.get('rate',0)))) for p in d.get('positions',{}).values())

def scenario(sym,kind,side,f,x,m,d,now):
    try:
        if side not in (-1,1) or sym in d.get('positions',{}):return
        price=float(x['ask' if side>0 else 'bid'])
        lev=leverage(sym.split('_')[0],kind)
        if not 1<=lev<=float(m['leverage_max']) or lev<float(m['leverage_min']):return
        period=f.get('periodMinutes',5)
        if period not in (5,15):return
        if not 0<=now-x['book_ticker']<15 or not 0<=now-f['t']<60*period:return
        if float(m['funding_next_apply'])<=now:return
        unit,tick,step,mm,fee=map(float,(m['quanto_multiplier'],m['order_price_round'],
            m['order_size_min'],m['maintenance_rate'],m['taker_fee_rate']))
        cash=float(d['balance'])
        atr=float(f['atr'])
        if any(not math.isfinite(float(x[k])) for k in ('ask','bid','askDepth','bidDepth')):return
        spread=max(float(x['spread'])/10000,float(x['ask'])/float(x['bid'])-1)
        slip=max(.0003,float(x.get('buySlip10') or 0)/10000,float(x.get('sellSlip10') or 0)/10000)
        rate=abs(float(x['rate']))
        if not all(math.isfinite(v) and v>0 for v in (price,unit,tick,step,cash,atr,mm)):return
        if not all(math.isfinite(v) and v>=0 for v in (fee,spread,slip,rate)) or not 0<x['bid']<=x['ask']:return
        # Place stop beyond structural invalidation and volatility distance, rounded out.
        level=f.get('breakLevel',f['resistance' if side>0 else 'support'])
        dist=math.ceil(max(1.5*atr,side*(price-level)+.2*atr)/tick)*tick
        edge=price+side*.1*atr
        loss=dist+.1*atr
        cost=max(price,edge)*(spread+2*slip+2*fee+rate)
        # Stress closing fees and higher maintenance on a short price move.
        buffer=1/lev-(mm+fee)*1.02
        mark=float(x['mark'])
        if not math.isfinite(mark) or mark<=0 or abs(mark-price)/price>=buffer*.2:return
        # Worst entry, current adverse mark gap and an additional 25% buffer.
        gap=max(0,side*(price-mark))
        if buffer<=0 or gap+loss+cost>=.75*buffer*min(price,edge):return
        if loss/min(price,edge)>.02 or cost>=.5*dist:return
        used=risk_used(d)+d.get('signalRisk',0)
        budget=min(cash*.0025,cash*.01-used)
        available=cash*.95-d.get('signalMargin',0)-sum(p.get('margin',p['entry']*p['qty']) for p in d.get('positions',{}).values())
        limit=min(float(m['order_size_max']),float(m.get('market_order_size_max') or m['order_size_max']),
                  .05*min(x['askDepth'],x['bidDepth']))
        size=math.floor(min(limit,budget/(loss+cost)/unit,available/(max(price,edge)/lev+cost)/unit)/step)*step
        if size<step or size*unit*price<float(m.get('order_value_min') or 0):return
        qty=size*unit
        rr=(2*dist-.1*atr-cost)/(loss+cost)
        if rr<1.25:return
        return dict(entry=price,edge=edge,sl=price-side*dist,tp1=price+side*dist,
            tp2=price+side*2*dist,tp3=price+side*3*dist,
            rr=rr,qty=qty,contracts=size,margin=qty*max(price,edge)/lev,risk=qty*(loss+cost),
            liquidationBufferPct=100*(buffer-(gap+loss+cost)/min(price,edge)),costBp=1e4*cost/price,lev=lev,age=int(now-x['book_ticker']),barAge=int(now-f['t']))
    except (TypeError,ValueError,KeyError,OverflowError,ZeroDivisionError):return

def render(p):
    target=f" · TP3 {p['tp3']:.8g}" if p['tp3'] else ''
    return (f"PAPER senaryo · {p['lev']}x · giriş {min(p['entry'],p['edge']):.8g}–{max(p['entry'],p['edge']):.8g}\n"
        f"SL {p['sl']:.8g} · TP1 {p['tp1']:.8g} · TP2 {p['tp2']:.8g}{target}\n"
        f"{p['contracts']:g} kontrat ({p['qty']:.7g} birim) · teminat {p['margin']:.3f} USDT · risk {p['risk']:.3f} USDT\n"
        f"Net ödül/risk TP2 {p['rr']:.2f} · maliyet {p['costBp']:.1f} bp (komisyon, spread, kayma, funding)\n"
        f"Defter {p['age']} sn · kapanış {p['barAge']} sn önce. Senaryolar birlikte açılmaz.")
