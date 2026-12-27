from signals import *
import urllib.request,sys
from concurrent.futures import ThreadPoolExecutor
ASSETS='BTC ETH XAU XRP PEPE RIVER'.split()
def get(path,*,decimal=False):
    url='https://api.gateio.ws/api/v4/futures/usdt/'+path
    target=urllib.request.Request(url,headers={'X-Gate-Size-Decimal':'1'}) if decimal else url
    with urllib.request.urlopen(target,timeout=6) as f:
        if not f.url.startswith('https://api.gateio.ws/'):raise ValueError()
        return json.load(f)
def contracts():
    data=get('contracts')
    out={}
    for a in ASSETS:
        matches=[m for m in data if m['name'] in [p+a+'_USDT' for p in ('','1000','10000','1000000')]]
        active=[m for m in matches if m.get('status')=='trading' and m.get('in_delisting') is False and m['type']=='direct']
        print(a,[(m['name'],m.get('status')) for m in matches])
        if len(active)==1:out[active[0]['name']]=active[0]
    if not out:raise ValueError('contracts')
    return out
def bars(name,limit=240,end=None):
    path='candlesticks?contract='+name+'&interval=5m'
    data=get(path+('&limit='+str(limit) if end is None else f'&from={end-limit*300}&to={end-1}'))
    return sorted([[int(z['t'])]+[float(z[k]) for k in 'ohlcv'] for z in data if int(z['t'])+300<=(end or time.time())])
sources='DXY USDT.D BTC.D US10Y FED calendar news unlock'.split()
def macro(t):
    # Optional timestamped local snapshots supplied by external collectors
    p=Path('feeds.json')
    feeds=json.loads(p.read_text(encoding='utf8')) if p.exists() else {}
    config=Path('providers.json')
    if config.exists():
        urls=json.loads(config.read_text(encoding='utf8'))
        def read(k):
            url=urls[k]
            if not url.startswith('https://'):return
            try:
                with urllib.request.urlopen(url,timeout=3) as f:
                    if not f.url.startswith('https://'):return
                    value=json.loads(f.read(65536))
                    if isinstance(value.get('time'),(float,int)) and value.get('bias') in (-1,0,1):
                        return value
            except Exception:return
        with ThreadPoolExecutor(8) as pool:
            keys=[k for k in sources if k in urls]
            for key,value in zip(keys,pool.map(read,keys)):
                if value:feeds[key]=value
    fresh={k:z for k,z in feeds.items() if k in sources and 0<=t-z['time']<=900 and z['bias'] in (-1,0,1)}
    return dict(bias=sum(z['bias'] for z in fresh.values()),halt=any(z.get('halt') for z in fresh.values()),sources=list(fresh))
def snapshot(old,flow):
    m=contracts()
    with ThreadPoolExecutor(6) as pool:
        rows=dict(zip(m,pool.map(bars,m)))
    t=time.time()
    ctx=macro(t)
    result={}
    for name,z in m.items():
        if rows[name][-1][0]!=int(t//300)*300-300 or float(z['funding_next_apply'])<=t:raise ValueError('stale')
        oi=float(z['position_size'])
        result[name]=(z,rows[name],dict(ctx,oi=oi-old.get(name,oi),rate=float(z['funding_rate']),cvd=flow.get(name,0)))
        old[name]=oi
    return result
def stream(names):
    import subprocess
    sys.path.insert(0,str(Path('vendor').resolve()))
    try:
        import websocket
    except ImportError:
        yield from windows_stream(names)
        return
    if not callable(getattr(websocket,'create_connection',None)):
        raise ModuleNotFoundError('websocket-client')
    ws=websocket.create_connection('wss://fx-ws.gateio.ws/v4/ws/usdt',timeout=8)
    try:
        for channel in ('futures.book_ticker','futures.trades'):
            ws.send(json.dumps(dict(time=int(time.time()),channel=channel,event='subscribe',payload=list(names))))
        ping=time.time()
        while True:
            if time.time()-ping>12:
                ws.send(json.dumps(dict(time=int(time.time()),channel='futures.ping')))
                ping=time.time()
            msg=json.loads(ws.recv())
            if msg.get('error'):raise ValueError('subscription')
            if msg.get('event')=='update':yield msg['channel'],msg['result']
    finally:ws.close()
def windows_stream(names):
    import subprocess
    cmd=['powershell.exe','-NoProfile','-NonInteractive','-File',str(Path('stream.ps1').resolve()),','.join(names)]
    with subprocess.Popen(cmd,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,creationflags=subprocess.CREATE_NO_WINDOW) as proc:
        try:
            for line in proc.stdout:
                msg=json.loads(line)
                if msg.get('error'):raise ValueError('subscription')
                if msg.get('event')=='update':yield msg['channel'],msg['result']
            raise ConnectionError('stream')
        finally:
            proc.kill()
