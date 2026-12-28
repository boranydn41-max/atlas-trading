"""Closed-bar research only. Never promotes a horizon observation to a trade."""
import math
import time
import queue
from collections import deque

# frames, model, stop ATR, entry validity, holding minutes
RULES={
    '/scalp':(('1m','3m','5m','15m'),'Hacim kırılımı',1.2,60,15),
    '/shortterm':(('5m','15m','30m','1h'),'VWAP devamı',1.6,300,240),
    '/midterm':(('1h','4h','1d'),'Yapı kırılımı',2.,3600,4320),
    '/longterm':(('4h','1d','1w'),'Haftalık trend',2.8,14400,30240),
}
SECONDS={'1m':60,'3m':180,'5m':300,'15m':900,'30m':1800,'1h':3600,
         '4h':14400,'1d':86400,'1w':604800}
events=queue.Queue(128)
recent=deque(maxlen=20)


def aggregate(rows,step,width,now,offset=0):
    end=(int(now-3)-offset)//width*width+offset
    data=[r for r in rows if r[0]<end]
    count=width//step
    if width%step or len(data)<count*4:raise ValueError('history')
    result=[]
    for i in range(4,0,-1):
        t=end-i*width
        chunk=data[len(data)-i*count:len(data)-(i-1)*count]
        for j,(ts,o,h,l,c,v) in enumerate(chunk):
            if ts!=t+j*step or not all(map(math.isfinite,(o,h,l,c,v))) or v<0 or not 0<l<=min(o,c)<=max(o,c)<=h:
                raise ValueError('invalid or missing bar')
        result.append((t,chunk[0][1],max(r[2] for r in chunk),min(r[3] for r in chunk),
                       chunk[-1][4],sum(r[5] for r in chunk)))
    delta=result[-1][4]-result[0][4]
    return dict(t=end,c=result[-1][4],trend=(delta>0)-(delta<0),bars=result)


def scan(frames,minutes,days,x,m,now):
    frames=dict(frames)
    for k,rows,step,offset in [('3m',minutes,60,0),('1w',days,86400,345600)]:
        try:frames[k]=aggregate(rows,step,SECONDS[k],now,offset)
        except (ValueError,TypeError):pass
    out={}
    for cmd,(keys,model,multiple,ttl,hold) in RULES.items():
        if any(not frames.get(k) or not 0<=now-frames[k]['t']<SECONDS[k] for k in keys):continue
        f,*higher=[frames[k] for k in keys]
        side=higher[-1]['trend']
        if side not in (-1,1) or any(z['trend']!=side for z in higher):continue
        if cmd=='/scalp':trigger=f.get('bos')==side and f['rv']>=1.5
        elif cmd=='/shortterm':trigger=f.get('retest')==side and side*(f['c']-f['vwap'])>0
        elif cmd=='/midterm':trigger=f.get('bos')==side and f['adx']>=20
        else:trigger=f['trend']==side and side*(f['rsi']-50)>5
        if not trigger or not 0<=now-x.get('book_ticker',0)<15:continue
        try:
            price=x['ask' if side>0 else 'bid']
            slip=x['buySlip10' if side>0 else 'sellSlip10']
            funding=abs(x['rate'])*math.ceil(hold*60/float(m['funding_interval']))
            cost=2*float(m['taker_fee_rate'])*10000+x['spread']+2*max(2,slip)+funding*10000
            stop=price-side*multiple*f['atr']
            if not all(math.isfinite(v) and v>0 for v in (price,cost,stop,f['atr'])):continue
        except (KeyError,ValueError,TypeError,ArithmeticError):continue
        out[cmd]=dict(model=model,side=side,entry=price,stop=stop,cost=cost,at=now,
                      expires=min(now+ttl,*(frames[k]['t']+SECONDS[k] for k in keys)),hold=hold)
    return out


def report(cmd,rows,now):
    keys,model,_,_,hold=RULES[cmd]
    lines=[cmd[1:].upper()+' · '+model+' · araştırma', ' / '.join(keys)+f' · {hold} dk']
    for row in rows:
        a=row.get('horizons',{}).get(cmd)
        if a and a['at']<=now<a['expires']:
            lines.append(f"{row['symbol']} {'LONG' if a['side']==1 else 'SHORT'} · gözlem {a['entry']:.6g} · SL {a['stop']:.6g} · tahmini {a['cost']:.1f} bp")
    return '\n'.join(lines if len(lines)>2 else lines+['Güncel aday yok veya veri eksik.'])


def reject(symbol,model,now):
    try:events.put_nowait((symbol,model,now))
    except queue.Full:return False
    return True


def audit_report():
    return '\n'.join(list(recent)[-10:]) or 'Henüz kayıtlı eleme veya kaçan hareket yok.'


def sources(now):
    import atlas_global,atlas_discovery,atlas_feed,atlas_radar
    lines=['Kaynak · son başarı yaşı · kayıt · hata · kota bilinmiyor']
    for name,z in atlas_global.health.copy().items():
        t=z.get('ok') or z.get('last')
        age=str(int(now-t))+' sn' if t else '—'
        lines.append(f"{name} · {age} · {z.get('count','—')} · {z.get('error','—')}")
    for name,z in atlas_discovery.health.copy().items():
        t=z.get('t') if z.get('ok') else z.get('last')
        age=str(int(now-t))+' sn' if t else '—'
        lines.append(f"{name} · {age} · {z.get('count') or '—'} · {z.get('error','—')}")
    for name,z in atlas_feed.health.copy().items():
        if name.startswith('FRED:') and isinstance(z,dict):
            lines.append(f"{name} · {int(now-z['checked'])} sn · {z['date']}")
    t=atlas_radar.traffic.get('lastSuccess')
    lines.append('Gate REST · '+(str(int(now-t))+' sn' if t else '—'))
    lines.append('X/Reddit yetkili erişim · RSS ve zincir TVL anahtarsız · TVL kaynak zamanı bilinmiyor')
    return '\n'.join(lines)


class Budget:
    def __init__(self):
        self.last=time.monotonic(),time.process_time()
        self.level=0

    def sample(self,status):
        now,cpu=time.monotonic(),time.process_time()
        usage=(cpu-self.last[1])/max(.001,now-self.last[0])
        self.last=now,cpu
        try:
            import resource
            with open('/sys/fs/cgroup/memory.current') as stream:
                memory=int(stream.read())/1048576
        except (ImportError,OSError,ValueError):memory=None
        load=max(usage/.2,(memory or 0)/512)
        self.level=min(2,self.level+1) if load>.85 else max(0,self.level-1) if load<.70 else self.level
        status['budget']=dict(cpuCores=round(usage,3),memoryMiB=memory,level=self.level)
        return 3-self.level


def macro_returns(db,now):
    """Only time-aligned observations from the existing verified TV feed."""
    from atlas_feed import TV
    prices={}
    for key,t,value,src in db.execute(
            'select key,t,value,source from feed where verified=1 and n=5 and t between ? and ?',
            (now-86400,now)):
        if TV.get(src)==key and math.isfinite(value) and value>0:
            prices.setdefault(src,{})[t]=value
    return {src:{t:p/series[t-300]-1 for t,p in series.items() if t-300 in series}
            for src,series in prices.items() if series and now-max(series)<600}
