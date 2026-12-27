import math, time, json, datetime as dt
from statistics import mean
from pathlib import Path
from dataclasses import dataclass
from decimal import Decimal as D, ROUND_FLOOR, ROUND_CEILING
START=18.78414291
def day(t): return dt.datetime.fromtimestamp(t,dt.timezone(dt.timedelta(hours=3))).date().isoformat()
def ema(xs,n):
    y=[xs[0]]
    for x in xs[1:]: y.append(y[-1]+2*(x-y[-1])/(n+1))
    return y
def rsi(c):
    z=[b-a for a,b in zip(c[-15:],c[-14:])]
    return 100*sum(max(x,0) for x in z)/sum(map(abs,z)) if any(z) else 50
def analyze(rows,ctx):
    # start timestamp, open, high, low, close, volume
    t,o,h,l,c,v=map(list,zip(*rows))
    if len(c)<150 or any(b-a!=300 for a,b in zip(t,t[1:])): raise ValueError('bars')
    atr=mean(max(b-a,abs(b-p),abs(a-p)) for b,a,p in zip(h[-14:],l[-14:],c[-15:-1]))
    if min(atr,sum(v[-48:]),mean(v[-22:-2]))<=0: raise ValueError('volume')
    ht=[x for i,x in zip(t,c) if (i+300)%900==0]
    mac=[a-b for a,b in zip(ema(c,12),ema(c,26))]
    vw=sum((a+b+x)*w/3 for a,b,x,w in zip(h[-48:],l[-48:],c[-48:],v[-48:]))/sum(v[-48:])
    vp={}
    for x,w in zip(c[-96:],v[-96:]):
        k=round(x/atr)
        vp[k]=vp.get(k,0)+w
    poc=max(vp,key=vp.get)*atr
    high,low=max(h[-22:-2]),min(l[-22:-2])
    trend=ema(ht,12)[-1]-ema(ht,30)[-1]
    rv=v[-2]/mean(v[-22:-2])
    r=rsi(c)
    out=[]
    for d in (1,-1):
        x=[d*a for a in c]
        top,bot=(h,l) if d==1 else ([-a for a in l],[-a for a in h])
        level=max(top[-22:-2])
        bos=x[-2]>level
        retest=level-.5*atr<=bot[-1]<=level+.25*atr and x[-1]>level
        choch=bos and x[-3]<x[-13] and top[-3]<top[-13]
        mss=choch and x[-2]-o[-2]*d>atr
        fvg=any(bot[i]>top[i-2] and min(x[i:])>top[i-2] for i in range(-10,-1))
        inv=any(top[i]<bot[i-2] and x[-3]<=bot[i-2]<x[-2] for i in range(-15,-2))
        sweep=any(bot[i]<min(bot[i-10:i])<x[i] for i in range(-8,-1))
        ob=next((i for i in range(-3,-13,-1) if x[i]<d*o[i]),None)
        block=bool(ob and bos and bot[ob]<=bot[-1]<=top[ob])
        breaker=any(x[i]>d*o[i] and x[i+1]<bot[i] and x[-3]<=top[i]<x[-2] and bot[-1]<=top[i] for i in range(-18,-3))
        div=bot[-1]<bot[-6] and d*(r-rsi(c[:-5]))>0
        fake=bos and (x[-1]<=level or top[-2]-x[-2]>atr or rv<1.3)
        flags=dict(bos=bos,retest=retest,htf=d*trend>0,volume=rv>=1.3,
            structure=choch or mss,gap=fvg or inv,zone=block or breaker,sweep=sweep,
            momentum=div or 0<d*(r-50)<25,macd=d*(mac[-1]-ema(mac,9)[-1])>0,
            ema=x[-1]>d*ema(c,21)[-1],value=x[-1]>max(d*vw,d*poc),
            oi=ctx.get('oi',0)>0,flow=d*ctx.get('cvd',0)>0,book=d*ctx.get('book',0)>.1,
            funding=d*ctx.get('rate',1*d)<.0003,macro=d*ctx.get('bias',0)>0)
        weights=[15,15,12,10,4,5,4,3,4,4,3,3,4,4,4,3,3]
        score=sum(w for w,k in zip(weights,flags.values()) if k)
        out.append(dict(d=d,score=score,ok=bos and retest and flags['htf'] and not fake and not ctx.get('halt'),
          technical=d*(min(bot[-3:])-.25*atr),atr=atr,rsi=r,vwap=vw,poc=poc,resistance=high,support=low,
          choch=choch,mss=mss,fvg=fvg,ifvg=inv,block=block,breaker=breaker,div=div,fake=fake,rv=rv,flags=flags))
    if ctx.get('research_sides'):return out
    return max(out,key=lambda a:(a['ok'],a['score']))
