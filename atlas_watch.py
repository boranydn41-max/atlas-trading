"""Read-only diagnostics. Never open paper accounts or write atlas.json."""
import os,time,json,urllib.request,copy
from pathlib import Path
from statistics import mean
import sys
import atlas_live as live
import storage
from atlas_core import TF,INTERVAL
from atlas_feed import failure

def rsi14(values):
    if len(values)<15:return None
    diffs=[b-a for a,b in zip(values,values[1:])]
    gain=mean(max(d,0) for d in diffs[:14])
    loss=mean(max(-d,0) for d in diffs[:14])
    for d in diffs[14:]:
        gain=(13*gain+max(d,0))/14
        loss=(13*loss+max(-d,0))/14
    return 100*gain/(gain+loss) if gain+loss else None

def sampled(points,n,now):
    # No interpolation. Use only distinct provider timestamps at a boundary.
    period=60*n
    end=int(now//period)*period
    series=[]
    while len(series)<250:
        ts=max((t for t in points if end-120<=t<=end),default=None)
        if ts is None:break
        series.append(points[ts])
        end-=period
    return dict(count=len(series),rsi14=rsi14(series[::-1]),signal=False)

def fetch(url):
    headers={'Accept':'application/json'}
    if 'api.coingecko.com' in url and os.getenv('COINGECKO_DEMO_KEY'):
        headers['x-cg-demo-api-key']=os.environ['COINGECKO_DEMO_KEY']
    with urllib.request.urlopen(urllib.request.Request(url,headers=headers),timeout=8) as res:
        return json.load(res)

def collect():
    # Separate series. Neither provider supplies confirmed TradingView bars.
    points={'usdt':{},'btc':{}}
    while True:
        try:
            data=fetch('https://api.coingecko.com/api/v3/global')['data']
            ts=int(data['updated_at'])
            now=time.time()
            if not 0<=now-ts<=600:raise ValueError('stale')
            values={k:float(data['market_cap_percentage'][k]) for k in points}
            if not all(0<v<100 for v in values.values()):raise ValueError('domain')
            for key,v in values.items():
                points[key][ts]=v
                if len(points[key])>3100:del points[key][min(points[key])]
            result=dict(source='CoinGecko /global',t=ts,percent=values,
                        indicative={k:{INTERVAL[n]:sampled(seq,n,now) for n in TF} for k,seq in points.items()})
        except Exception as exc:result=dict(error=failure(exc),signal=False)
        storage.atomic('runtime/watch_dominance.json',dict(checked=time.time(),**result))
        time.sleep(300)

def display_only():
    # Consume existing CoinGecko snapshots without any external connections.
    from collections import deque
    history=deque(maxlen=3000)
    last=0
    target='runtime/dominance_live.json'
    while True:
        try:
            d=json.loads(Path('runtime/atlas.json').read_bytes())
            now=time.time()
            raw=d['providers'].get('CoinGecko')
            if not (0<=now-d['utc']<=10 and isinstance(raw,dict) and
                    0<=now-raw['checked']<=310 and 0<=raw['checked']-raw['oldest']<=120):
                raise ValueError('no recent snapshot')
            if raw['checked']>last:
                if not all(0<raw[k]<100 for k in ('btcPct','usdtPct')):raise ValueError('range')
                if not history or raw['oldest']>history[-1]['oldest']:history.append(raw)
                last=raw['checked']
            out={}
            for key in ('usdtPct','btcPct'):
                out[key]={}
                for n in TF:
                    step=60*n
                    end=int(now//step)*step
                    # At most one distinct observation per period, no carry forward.
                    values={int((x['checked']+step-1e-6)//step)*step:x for x in history}
                    series=[]
                    while end in values:
                        x=values[end]
                        if end-x['oldest']>min(300,step) or x['checked']>end:break
                        series.append(x[key])
                        end-=step
                    out[key][INTERVAL[n]]=dict(observations=len(series),rsi14=rsi14(series[::-1]))
            result=dict(source=raw['source'],asOf=raw['checked'],oldest=raw['oldest'],
                        totalUSD=raw['total'],usdtUSD=raw['usdtPct']*raw['total']/100,
                        usdtPct=raw['usdtPct'],btcPct=raw['btcPct'],indicative=out,
                        confirmedCandles=False,DXY=None)
        except (ValueError,OSError,KeyError,TypeError) as e:
            result={'unavailable':type(e).__name__}
        storage.atomic(target,dict(result,readAt=time.time(),pid=os.getpid(),signal=False))
        time.sleep(10)

def main():
    for fn in (live.contracts,live.stream,live.candles,collect):live.spawn(fn)
    while True:
        now=time.time()
        with live.lock:snap=copy.deepcopy(live.quotes)
        for q in snap.values():
            q['fresh']=live.fresh(q,now)
            q['stale']=live.stale(q,now)
        charts={s+str(n):f for (s,n),f in live.charts.copy().items() if 0<=now-f['t']<n*60}
        valid={s:m for s,m in live.meta.items() if 0<=now-m['checked']<=120}
        detail=dict(utc=now,pid=os.getpid(),GateContracts=valid,GateWS=snap,GateREST=charts,status=live.status.copy())
        storage.atomic('runtime/watch_gate.json',detail)
        print(f"PID {os.getpid()} | Gate REST {len(valid)}/7 | WS {sum(q['fresh'] for q in snap.values())}/7 | {len(charts)}/35 | {live.status.get('REST','...')}",flush=True)
        time.sleep(3)

if __name__=='__main__':
    os.chdir(Path(__file__).resolve().parent)
    if '--local' in sys.argv:
        with storage.exclusive('atlas_dominance'):
            display_only()
    with storage.exclusive('atlas_watch'):
        try:main()
        except KeyboardInterrupt:pass
