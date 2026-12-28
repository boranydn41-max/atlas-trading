import csv,os,time,sqlite3,json,statistics,itertools,urllib.request,hashlib,secrets
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime
from http.server import BaseHTTPRequestHandler,HTTPServer
from datetime import datetime,timezone
from atlas_core import TF,math
KEYS='DXY USDT.D BTC.D TOTAL TOTAL2 TOTAL3 SPX NASDAQ VIX US02Y US10Y REAL FED CPI PPI PCE NFP calendar ETF regulation whale exchange_in exchange_out onchain unlock supply project listing geopolitics industrial XAU_OPEN XAG_OPEN news'.split()
TV={'TVC:DXY':'DXY','TVC:US02Y':'US02Y','TVC:US10Y':'US10Y','SP:SPX':'SPX','NASDAQ:IXIC':'NASDAQ','CBOE:VIX':'VIX',**{'CRYPTOCAP:'+k:k for k in KEYS[1:6]}}
TV.update({f'{vendor}:{pair}':pair for vendor in ('FX','OANDA','FOREXCOM') for pair in ('EURUSD','GBPUSD')})
KEYS.extend(('EURUSD','GBPUSD','BRENT','WTI'))
TV.update({'TVC:UKOIL':'BRENT','TVC:USOIL':'WTI'})
def connect(path='atlas.sqlite'):
    db=sqlite3.connect(path,timeout=10)
    db.executescript("""pragma journal_mode=WAL;
    create table if not exists feed(key text,n int,t int,value real,rsi real,source text,verified int,received real,primary key(key,n,t));
    create table if not exists news(id text primary key,t int,source text,asset text,importance int,bias int,verified int,title text,received real);""")
    return db

def accept(db,z,now):
    src=z['source']
    key=TV.get(src,z.get('key'))
    t=int(z['t'])
    n=int(z.get('n',5))
    if key not in KEYS or not isinstance(src,str) or len(src)>120 or not src or not 0<=now-t<=86400:raise ValueError()
    if 'title' in z:
        title=' '.join(z['title'].split())[:400]
        if not title or z['bias'] not in (-1,0,1) or z['importance'] not in (1,2,3):raise ValueError()
        ident=hashlib.sha256(''.join(filter(str.isalnum,title.lower())).encode()).hexdigest()
        with db:db.execute('insert or ignore into news values(?,?,?,?,?,?,?,?,?)',(ident,t,src,z.get('asset','ALL'),z['importance'],z['bias'],int(z.get('verified') is True),title,now))
        return
    v=float(z['value'])
    r=float(z['rsi']) if key in ('USDT.D','EURUSD','GBPUSD') and z.get('rsi') is not None else None
    if key in ('EURUSD','GBPUSD') and r is None:raise ValueError()
    if key in ('EURUSD','GBPUSD') and (src not in TV or not 0<=r<=100):raise ValueError()
    if n not in (1,*TF,1440) or not math.isfinite(v):raise ValueError()
    if src in TV and (t%(n*60) or now-t>120 or v<=0 or (key.endswith('.D') and v>100)):raise ValueError()
    if key=='USDT.D' and (src!='CRYPTOCAP:USDT.D' or not 0<v<=100 or (r is not None and not 0<=r<=100)):raise ValueError()
    if key=='USDT.D' and r is None:
        from atlas_watch import rsi14
        rows=db.execute('select t,value from feed where key=? and source=? and n=? and verified=1 and t<? and received<=? order by t desc limit 249',(key,src,n,t,now))
        values=[v]
        for ts,value in rows:
            if ts!=t-len(values)*n*60:break
            values.append(value)
        r=rsi14(values[::-1])
    with db:db.execute('insert or ignore into feed values(?,?,?,?,?,?,?,?)',(key,n,t,v,r,src,int(src in TV or z.get('verified') is True),now))

def serve():
    secret=os.getenv('ATLAS_HOOK','')
    if len(secret)<24:
        print('Webhook kapali | ATLAS_HOOK >=24')
        return
    host='0.0.0.0' if os.getenv('ATLAS_TV_PUBLIC')=='1' else '127.0.0.1'
    db=connect()
    class Handle(BaseHTTPRequestHandler):
        def log_message(self,*args):pass
        def do_POST(self):
            try:
                self.connection.settimeout(3)
                size=int(self.headers['Content-Length'])
                if not 0<size<=8192 or self.path not in ('/alert','/tv'):raise ValueError()
                if host!='127.0.0.1' and self.path!='/tv':raise ValueError()
                z=json.loads(self.rfile.read(size))
                if not secrets.compare_digest(secret,z.pop('token')):raise ValueError()
                if self.path=='/tv' and (z.get('source') not in TV or set(z)-{'rsi'}!={'source','n','t','value'}):raise ValueError()
                if z.get('source') in ('FED','ECB'):raise ValueError()
                if self.path=='/tv' and (type(z['n']) is not int or type(z['t']) is not int
                        or isinstance(z['value'],bool) or isinstance(z.get('rsi'),bool)):raise ValueError()
                accept(db,z,time.time())
                if self.path=='/tv':health['tvLastAccepted']=time.time()
                self.send_response(204)
            except Exception:
                if self.path=='/tv':health['tvRejected']=health.get('tvRejected',0)+1
                self.send_response(400)
            self.end_headers()
    class LocalServer(HTTPServer):
        allow_reuse_address=False
    try:server=LocalServer((host,8787),Handle)
    except OSError as exc:
        health['hook']='error '+str(exc.errno)
        return
    health['hook']=host+':8787/tv'
    server.serve_forever()

def context(db,t):
    data={}
    for k,n,ts,v,r,src in db.execute('select key,n,t,value,rsi,source from feed where verified=1 and t between ? and ? and received<=? order by t',(t-86400,t,t)):
        if k=='USDT.D' and (r is None or t-ts>=n*60):continue
        if t-ts<= (60 if k.endswith('_OPEN') else n*60+120 if src in TV else max(900,n*60+120)):
            data[k+(':'+str(n) if k=='USDT.D' else '')]=[ts,v,r,src]
    news=db.execute('select t,source,asset,importance,bias,verified,title from news where t between ? and ? and received<=? order by t desc limit 30',(t-21600,t,t)).fetchall()
    return data,news

def correlations(db,t):
    series={}
    for k,n,ts,v in db.execute('select key,n,t,value from feed where verified=1 and t between ? and ? order by t',(t-31*86400,t)):
        if k not in TV.values():series.setdefault((k,n),{})[ts]=v
    out={}
    for (a,n),(b,m) in itertools.combinations(series,2):
        if n!=m:continue
        x,y=series[a,n],series[b,m]
        step=n*60
        times=x.keys()&y.keys()
        for days in (1,7,30):
            pairs=[((x[i]-x[i-step])/abs(x[i-step]),(y[i]-y[i-step])/abs(y[i-step])) for i in sorted(times) if i-step>=t-days*86400 and i-step in times and x[i-step] and y[i-step]]
            if len(pairs)>=8:
                try:out[f'{a}/{b}/{n}m/{days}d']=[statistics.correlation(*zip(*pairs)),len(pairs)]
                except statistics.StatisticsError:pass
    return out

def request(url):
    return urllib.request.Request(url,headers={'User-Agent':'GateAI/1.0 (personal economic calendar and RSS reader)','Accept':'application/rss+xml, application/xml, text/calendar, */*;q=0.5','Accept-Language':'en-US,en;q=0.8'})

def failure(exc):
    code=getattr(exc,'code',None)
    if code:return f'HTTP {code} {exc.reason}'
    cause=getattr(exc,'reason',exc)
    return type(cause).__name__+' '+str(getattr(cause,'winerror',''))

def poll():
    db=connect()
    while True:
        for src,url in [('FED','https://www.federalreserve.gov/feeds/press_monetary.xml'),('ECB','https://www.ecb.europa.eu/rss/press.html'),('CoinDesk','https://www.coindesk.com/arc/outboundfeeds/rss/')]:
            try:
                with urllib.request.urlopen(request(url),timeout=8) as res:
                    root=ET.fromstring(res.read(2000000))
                health[src]=time.time()
                for item in root.findall('.//{*}item'):
                    title=item.findtext('{*}title')
                    raw=item.findtext('{*}pubDate')
                    ts=parsedate_to_datetime(raw).timestamp() if raw else datetime.fromisoformat(item.findtext('{*}date').replace('Z','+00:00')).timestamp()
                    if 0<=time.time()-ts<=86400:
                        asset=next((a for a in 'BTC ETH XRP PEPE RIVER XAU XAG'.split() if a in title.upper().split()),'ALL')
                        accept(db,dict(source=src,key='news',t=ts,title=title,asset=asset,importance=3 if src in ('FED','ECB') else 1,verified=src in ('FED','ECB'),bias=0),time.time())
            except Exception as e:health[src]=failure(e)
        time.sleep(300)
health={}
calendar=[]
def bls():
    from zoneinfo import ZoneInfo
    while True:
        try:
            with urllib.request.urlopen(request('https://www.bls.gov/schedule/news_release/bls.ics'),timeout=10) as res:
                body=res.read(3000000).decode('utf8')
            events=[]
            for chunk in body.split('BEGIN:VEVENT')[1:]:
                fields={line.split(':',1)[0].split(';')[0]:line.split(':',1)[1] for line in chunk.split('END:VEVENT')[0].splitlines() if ':' in line}
                raw=fields.get('DTSTART','')
                if 'T' not in raw:continue
                t=datetime.strptime(raw.rstrip('Z'),'%Y%m%dT%H%M%S').replace(tzinfo=timezone.utc if raw.endswith('Z') else ZoneInfo('America/New_York')).timestamp()
                if t>=time.time()-1800:events.append((t,fields.get('SUMMARY','BLS')))
            if not events:raise ValueError()
            calendar[:]=sorted(events)
            health['BLS']=time.time()
        except Exception as e:health['BLS']=failure(e)
        time.sleep(1800)

def fred():
    db=connect()
    for_delay=900
    while True:
        for name,key in [('DFII10','REAL'),('DTWEXBGS','BroadUSD'),('DGS2','US02Y'),('DGS10','US10Y'),('VIXCLS','VIX'),('SP500','SPX'),('NASDAQCOM','NASDAQ'),('CPIAUCSL','CPI'),('PPIACO','PPI'),('PCEPI','PCE'),('PAYEMS','NFP'),('DFEDTARU','FED')]:
            try:
                url='https://fred.stlouisfed.org/graph/fredgraph.csv?id='+name
                with urllib.request.urlopen(url,timeout=8) as res:
                    rows=list(csv.reader(res.read(4000000).decode().splitlines()))
                valid=(row for row in reversed(rows) if len(row)==2 and row[1] not in ('','.'))
                date,value=next(valid)
                previous,base=next(valid)
                health['FRED:'+name]=dict(date=date,value=float(value),checked=time.time(),key=key,previous=previous,delta=float(value)-float(base))
            except Exception as e:health['FRED:'+name]=type(e).__name__
        time.sleep(for_delay)


# CoinGecko universe and timestamps differ from CRYPTOCAP. Display only.
def cg_time(x,now):
    try:
        dt=datetime.fromisoformat(x['last_updated'].replace('Z','+00:00'))
        if dt.tzinfo is None:raise ValueError()
        ts=dt.timestamp()
    except (KeyError,AttributeError,ValueError,OverflowError,OSError):
        raise ValueError('timestamp') from None
    if ts>now+10:raise ValueError('future timestamp')
    if now-ts>600:raise ValueError('stale component')
    return ts

def cg_values(rows,now):
    if len(rows)!=125 or len({x['id'] for x in rows})!=125:raise ValueError('coverage')
    caps={}
    timestamps=[]
    for x in rows:
        timestamps.append(cg_time(x,now))
        try:v=float(x.get('market_cap'))
        except (TypeError,ValueError,OverflowError):raise ValueError('market cap') from None
        if not math.isfinite(v) or v<=0:raise ValueError('market cap')
        caps[x['id']]=v
    if not {'bitcoin','ethereum','tether'}<=caps.keys():raise ValueError('missing benchmark')
    total=sum(caps.values())
    ex=total-caps['bitcoin']
    return dict(source='CoinGecko /coins/markets USD top 125',checked=now,oldest=min(timestamps),
                total=total,exBTC=ex,exBTCETH=ex-caps['ethereum'],
                btcPct=100*caps['bitcoin']/total,usdtPct=100*caps['tether']/total)

def update_cg(rows,now):
    if not isinstance(rows,list):raise ValueError('response')
    rows=[x for x in rows if isinstance(x,dict) and isinstance(x.get('id'),str) and x['id']]
    supply={}
    stale=[]
    for x in rows:
        try:cg_time(x,now)
        except ValueError as exc:
            if str(exc)=='stale component':
                ts=datetime.fromisoformat(x['last_updated'].replace('Z','+00:00')).timestamp()
                ident=x['id']
                if not all(c.isascii() and (c.isalnum() or c=='-') for c in ident):ident='?'
                stale.append((int(now-ts),ident[:48]))
            continue
        vals={k:v for k in ('circulating_supply','total_supply','max_supply')
              if isinstance((v:=x.get(k)),(int,float)) and math.isfinite(v) and v>=0}
        if vals:supply[x['id']]=dict(last_updated=x['last_updated'],**vals)
    health['cgStale']=sorted(stale,reverse=True)
    health['supply']=supply or 'no fresh supply'
    try:health['CoinGecko']=cg_values(rows,now)
    except ValueError as exc:
        health['CoinGecko']='top 125: '+str(exc)
        if stale:
            age,coin=max(stale)
            health['CoinGecko']+=f' ({len(stale)}; {coin} {age}s > 600s)'

def coingecko():
    import atlas_sources
    atlas_sources.collect(health,update_cg)

def transfers(txs,labels):
    large=[]
    for tx in txs:
        if not tx['status']['confirmed'] or any(i['is_coinbase'] for i in tx['vin']):continue
        for v in tx['vout']:
            amount=int(v['value'])/1e8
            address=v.get('scriptpubkey_address')
            if amount>=100 or address in labels:
                large.append(dict(txid=tx['txid'],btc=amount,destination=labels.get(address),
                                  block=tx['status']['block_height']))
    return large

def bitcoin():
    import re
    from pathlib import Path
    base='https://mempool.space/api/'
    def read(path):
        with urllib.request.urlopen(base+path,timeout=8) as res:return res.read(5000000)
    while True:
        try:
            block=read('blocks/tip/hash').decode().strip()
            if not re.fullmatch('[0-9a-f]{64}',block):raise ValueError()
            path=Path('runtime/btc_labels.json')
            labels=json.loads(path.read_bytes()) if path.exists() else {}
            txs=json.loads(read('block/'+block+'/txs/0'))
            if not 0<=time.time()-txs[0]['status']['block_time']<=3600:raise ValueError()
            health['Bitcoin']=dict(source='mempool.space',checked=time.time(),block=block,
                sample=len(txs),outputs=transfers(txs,labels))
        except Exception as e:health['Bitcoin']=failure(e)
        time.sleep(300)

