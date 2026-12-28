import math
from collections import deque
from decimal import Decimal as D
from datetime import datetime, timezone

TF={5:15,15:60,60:240,240:1440}
INTERVAL={5:'5m',15:'15m',30:'30m',60:'1h',240:'4h',1440:'1d'}

def regime(t):
    d=datetime.fromtimestamp(t,timezone.utc)
    if (d.month==12 and d.day>=26) or (d.month==1 and d.day<=5):return 'new-year'
    if d.strftime('%m%d') in ('1224','1225','0704'):return 'holiday'
    return 'weekend' if d.weekday()>4 else 'normal'

def frames(rows,n):
    q=deque(maxlen=25)
    last=None
    for t,o,h,l,c,v in rows:
        if t!=last:
            q.clear()
            e={}
            count=0
            gaps=[]
            block={}
            prior=0
            breakout=(0,0)
            piv={}
            div=0
        last=t+60*n
        if t%(60*n) or not all(map(math.isfinite,(o,h,l,c,v))) or not 0<l<=min(o,c)<=max(o,c)<=h or v<0:
            last=None
            continue
        count+=1
        def smooth(k,x,a):
            e[k]=e.get(k,x)*(1-a)+a*x
            return e[k]
        p=q[-1][3] if q else c
        u=h-q[-1][1] if q else 0
        d=q[-1][2]-l if q else 0
        a=1/max(1,min(count-1,14))
        gain=smooth('g',max(c-p,0),a)
        loss=smooth('l',max(p-c,0),a)
        r=100*gain/(gain+loss) if gain+loss else 50
        atr=smooth('a',max(h-l,h-p,p-l),a)
        plus=smooth('+',u if u>max(0,d) else 0,a)
        minus=smooth('-',d if d>max(0,u) else 0,a)
        dx=100*abs(plus-minus)/(plus+minus or 1)
        adx=smooth('dx',dx,1/min(14,max(1,count-14)))
        ma=[smooth(i,c,2/(i+1)) for i in (20,50,100,200,12,26)]
        mac=ma[4]-ma[5]
        sig=smooth('sig',mac,.2)
        if len(q)>=2:
            if l>q[-2][1]:gaps.append((1,q[-2][1],l))
            if h<q[-2][2]:gaps.append((-1,h,q[-2][2]))
        inv=[g for g in gaps if (c<g[1] if g[0]>0 else c>g[2])]
        gaps=[g for g in gaps[-12:] if g not in inv]
        if len(q)>=20:
            z=list(q)[-20:]
            H=max(x[1] for x in z)
            L=min(x[2] for x in z)
            rv=v*20/(sum(x[4] for x in z) or math.inf)
            bos=int(c>H)-int(c<L)
            sweep=int(l<L<c)-int(h>H>c)
            b,level=breakout
            ret=b if l<=level<=h and b*(c-level)>0 else 0
            breakout=(bos,H if bos>0 else L)
            trend=int(ma[0]>ma[1])-int(ma[0]<ma[1])
            change=bos if prior==-bos else 0
            if bos:
                prior=bos
                block=next((x[2:3]+x[1:2] for x in reversed(z) if bos*(x[3]-x[0])<0),None)
            div=0
            for side,j in ((1,2),(-1,1)):
                val=z[-2][j]
                if all(side*(x-val)>0 for x in (z[-4][j],z[-3][j],z[-1][j],l if side==1 else h)):
                    if side in piv:
                        old,rs=piv[side]
                        if side*(val-old)<0 and side*(z[-2][5]-rs)>0:div=side
                    piv[side]=(val,z[-2][5])
            if count>=51 and atr and rv:
                w=z[1:]+[(o,h,l,c,v,r)]
                mid=sum(x[3] for x in w)/20
                width=2*math.sqrt(sum((x[3]-mid)**2 for x in w)/20)
                vw=sum(sum(x[1:4])*x[4] for x in w)/(3*sum(x[4] for x in w))
                yield dict(t=last,c=c,atr=atr,rsi=r,div=div,ema=ma[:4],warm=count,
                    macd=[mac,sig,mac-sig],adx=adx,vwap=vw,bb=[mid-width,mid+width],
                    support=L,resistance=H,swing=piv.copy(),bos=bos,choch=change,
                    fvg=gaps[-1:],ifvg=inv[-1:],block=block,sweep=sweep,retest=ret,
                    rv=rv,trend=trend,fib=[L+(H-L)*i for i in (.382,.5,.618)])
        q.append((o,h,l,c,v,r))

def setup(f,g,metal=False):
    side=(f['sweep'] or f['retest']) if metal else (f['bos'] or f['retest'])
    tests=dict(higher=g['trend']==side,volume=f['rv']>=1.15,
               momentum=(f['rsi']-50)*side>0,strength=f['adx']>=18)
    return side,tests

# USDT.D only. Technical and metal RSI settings are independent.
DOM_UPPER,DOM_LOWER=70,30
DOM_LABEL=f'{DOM_UPPER}/{DOM_LOWER}'
def dominance_config():
    return dict(period=14,upper=DOM_UPPER,lower=DOM_LOWER,minutes=list(TF),modes=['cross','return'])

def dominance(prev,r):
    if not (0<=prev<=100 and 0<=r<=100):return '',0
    if prev<DOM_UPPER<=r:return 'cross',1
    if prev>DOM_LOWER>=r:return 'cross',-1
    if prev>=DOM_UPPER>r:return 'return',1
    if prev<=DOM_LOWER<r:return 'return',-1
    return '',0

def plan(m,cash,price,side,atr,slip=.0002):
    unit=float(m['quanto_multiplier'])
    fee=float(m['taker_fee_rate'])
    tick=float(m['order_price_round'])
    step=D(str(m['order_size_min']))
    if not all(math.isfinite(x) and x>0 for x in (unit,tick,float(step),cash,price,atr)) or not 0<=fee<.1:return
    if side not in (-1,1) or not 0<=slip<.1:return
    maintenance=float(m.get('maintenance_rate') or 0)
    if not 0<=maintenance<1:return
    entry=price*(1+side*slip)
    dist=math.ceil(1.5*atr/tick)*tick
    if 2*dist>=entry or dist/entry>.02:return
    # Fully collateralised linear PAPER exposure. Include one adverse funding interval.
    reserve=(entry+dist)*(2*(fee+slip)+abs(float(m.get('funding_rate') or 0)))
    if not math.isfinite(reserve) or dist+reserve+maintenance*(entry+dist)>=entry:return
    cap=min(cash*.005/(dist+reserve),cash*.95/(entry+reserve))/unit
    size=(min(D(str(cap)),D(str(m['order_size_max'])))//step)*step
    if size<step:return
    qty=float(size)*unit
    if qty*entry<float(m.get('order_value_min') or 0):return
    return dict(margin=qty*entry,leverage=1,stopRisk=qty*(dist+reserve),entry=entry,qty=float(size)*unit,contracts=str(size),side=side,
        sl=entry-side*dist,tp=entry+side*2*dist,fee=fee,funding=0,slip=slip)

def settle(p,price):
    out=price*(1-p['side']*p['slip'])
    commission=p['qty']*(p['entry']+out)*p['fee']
    cost=commission+p['funding']
    return (out-p['entry'])*p['side']*p['qty']-cost,cost,p['qty']*p['slip']*(price+p['entry']/(1+p['side']*p['slip']))

def metrics(rows):
    peak=bal=18.78
    dd=win=loss=cost=slip=0
    reasons={}
    for net,fee,s,why in rows:
        bal+=net
        peak=max(bal,peak)
        dd=max(dd,1-bal/peak)
        win+=max(net,0)
        loss+=max(-net,0)
        cost+=fee
        slip+=s
        reasons[why]=reasons.get(why,0)+1
    return dict(n=len(rows),net=bal-18.78,ret=bal/18.78-1,dd=dd,pf=win/loss if loss else None,
        expectancy=(win-loss)/len(rows) if rows else None,feesFunding=cost,slippage=slip,reasons=reasons)
