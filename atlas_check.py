"""Validate current JSON only. Does not access the paper account."""
from pathlib import Path
import json,math,time,os
import atlas_live as live
from atlas_report import report
from atlas_core import INTERVAL,TF

FIELDS='rsi div ema macd atr adx vwap bb support resistance swing bos choch fvg ifvg block sweep retest rv trend fib'.split()
def check(f,n,now):
    if not f:return ['missing']
    issues=[key for key in FIELDS if key not in f]
    if not 0<=now-f['t']<60*n or f['t']%(60*n) or not f['t']<=f['received']<=now+2:issues.append('timestamp')
    if f.get('warm',0)<200:issues.append('warmup')
    for key,count in {'ema':4,'macd':3,'bb':2,'fib':3}.items():
        if len(f.get(key,[]))!=count or not all(map(math.isfinite,f.get(key,[]))):issues.append(key)
    for key in 'rsi atr adx rv vwap support resistance'.split():
        if not math.isfinite(f.get(key,math.nan)):issues.append(key)
    if not 0<=f.get('rsi',-1)<=100 or not 0<=f.get('adx',-1)<=100 or f.get('atr',0)<=0:issues.append('range')
    return issues

def read():
    d=json.loads(Path('runtime/atlas.json').read_bytes())
    now=time.time()
    if not 0<=now-d['utc']<8:raise ValueError('Atlas verisi eski')
    path=Path('runtime/watch_gate.json')
    if path.exists():
        watch=json.loads(path.read_bytes())
        if 0<=now-watch['utc']<8 and len(watch['GateContracts'])>len(d['GateContracts']):
            for k in ('GateContracts','GateREST','GateWS','utc'):d[k]=watch[k]
            d['sourcePID']=watch['pid']
    d['GateContracts']={s:m for s,m in d['GateContracts'].items() if 0<=now-m['checked']<=120}
    d['confirmations']={}
    audit={}
    for s,m in d['GateContracts'].items():
        q=d['GateWS'].get(s,{})
        q['stale']=live.stale(q,now)
        q['fresh']=not q['stale']
        d['confirmations'][s]={}
        for n in INTERVAL:
            name=s+str(n)
            f=d['GateREST'].get(name)
            audit[name]=check(f,n,now)
            if audit[name]:d['GateREST'].pop(name,None)
            elif f:live.charts[s,n]=f
        live.meta[s]=m
        for n in TF:
            d['confirmations'][s][INTERVAL[n]]=live.explain(s,n,now)
    d['audit']=audit
    return d

if __name__=='__main__':
    os.chdir(Path(__file__).resolve().parent)
    d=read()
    valid=sum(not v for v in d['audit'].values())
    ws=sum(bool(q.get('fresh')) for q in d['GateWS'].values())
    summary=f"Gate kontrat {len(d['GateContracts'])}/7 · Tüm gerekli WS alanları güncel {ws}/7 · Zaman ve gösterge kontrolü {valid}/35."
    print(summary)
    print({s:q.get('stale') for s,q in d['GateWS'].items()})
    Path('reports/Atlas_Kontrol.md').write_text(report(d)+'\n'+summary+'\n',encoding='utf8')
    live.storage.atomic('reports/Atlas_Kontrol.json',d)
