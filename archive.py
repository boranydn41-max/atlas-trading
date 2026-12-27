"""Gate USDT futures history: monthly public archive + recent REST. UTC."""
import csv, gzip, io, json, math, sqlite3, time, urllib.request, urllib.error
from pathlib import Path
from datetime import datetime, timezone
from market import ASSETS

DAY=86400
CACHE=Path('gate_archive_cache')

def valid_rate(t,r):
    return t>0 and min(t%60,(-t)%60)<=2 and math.isfinite(r)

class Funding(dict):
    """Exact UTC seconds are authoritative. Minute keys only index events."""
    def __init__(self,records):
        super().__init__(records)
        self.minutes={}
        for t,r in sorted(self.items()):
            self.minutes.setdefault(t//60*60,[]).append((t,r))

def iso(t):return datetime.fromtimestamp(t,timezone.utc).isoformat()

def db(path='history.sqlite'):
    con=sqlite3.connect(path,timeout=30)
    con.executescript('''
    CREATE TABLE IF NOT EXISTS contracts(symbol TEXT PRIMARY KEY, meta TEXT, fetched INT);
    CREATE TABLE IF NOT EXISTS bars(symbol TEXT,t INT,o REAL,h REAL,l REAL,c REAL,v REAL,PRIMARY KEY(symbol,t)) WITHOUT ROWID;
    CREATE TABLE IF NOT EXISTS rates(symbol TEXT,t INT,r REAL,PRIMARY KEY(symbol,t)) WITHOUT ROWID;
    ''')
    return con

def fetch(path):
    req=urllib.request.Request('https://api.gateio.ws/api/v4/futures/usdt/'+path,headers={'X-Gate-Size-Decimal':'1'})
    for i in range(3):
        try:
            time.sleep(.12)
            with urllib.request.urlopen(req,timeout=30) as res:
                data=json.load(res)
                if not isinstance(data,list):raise ValueError('unexpected format')
                return data
        except urllib.error.HTTPError as e:
            if e.code not in (429,500,502,503,504) or i==2:raise
            time.sleep(2**i)
        except OSError:
            if i==2:raise
            time.sleep(2**i)

def parse(z):
    t=int(z['t'])
    o,h,l,c,v=[float(z[k]) for k in 'ohlcv']
    if t%60 or not all(map(math.isfinite,(o,h,l,c,v))) or not 0<l<=min(o,c)<=max(o,c)<=h or v<0:
        raise ValueError('invalid OHLCV')
    return t,o,h,l,c,v

def months(a,b):
    x=datetime.fromtimestamp(a,timezone.utc).replace(day=1,hour=0,minute=0,second=0,microsecond=0)
    while x.timestamp()<b:
        y=x.replace(year=x.year+1,month=1) if x.month==12 else x.replace(month=x.month+1)
        yield x.strftime('%Y%m'),int(x.timestamp()),int(y.timestamp())
        x=y

def archive_rows(name,kind,ym,cacheable):
    path=CACHE/kind/ym/(name+'-'+ym+'.csv.gz')
    if cacheable and path.exists():
        raw=path.read_bytes()
    else:
        url=f'https://download.gatedata.org/futures_usdt/{kind}/{ym}/{name}-{ym}.csv.gz'
        req=urllib.request.Request(url,headers={'User-Agent':'GateAI-history/1.0'})
        for attempt in range(3):
            try:
                with urllib.request.urlopen(req,timeout=90) as res:raw=res.read()
                break
            except urllib.error.HTTPError as e:
                if e.code not in (429,500,502,503,504) or attempt==2:raise
                time.sleep(2**attempt)
            except OSError:
                if attempt==2:raise
                time.sleep(2**attempt)
    # Validate gzip and CSV contents before caching.
    decoded=gzip.decompress(raw).decode('utf-8-sig')
    records=[]
    for row in csv.reader(io.StringIO(decoded)):
        if not row or all(not s.strip() for s in row):continue
        if row[0].strip().lower() in ('timestamp','time','t'):continue
        if kind=='candlesticks_1m':
            if len(row)!=6:raise ValueError(f'unexpected candle CSV column count: {len(row)}')
            t,v,c,h,l,o=row
            records.append((name,*parse(dict(t=t,o=o,h=h,l=l,c=c,v=v))))
        else:
            if len(row)!=2:raise ValueError(f'unexpected funding CSV column count: {len(row)}')
            t,r=int(row[0]),float(row[1])
            if not valid_rate(t,r):raise ValueError('invalid funding row')
            records.append((name,t,r))
    if not records:raise ValueError('empty archive')
    if cacheable and not path.exists():
        path.parent.mkdir(parents=True,exist_ok=True)
        tmp=path.with_suffix('.tmp');tmp.write_bytes(raw);tmp.replace(path)
    return records

def explain(exc):
    if isinstance(exc,urllib.error.HTTPError):
        return f'HTTP {exc.code}: {exc.read(500).decode(errors="replace")}'
    return f'{type(exc).__name__}: {exc}'

def sync(con,m,a,b):
    name=m['name']; a=((a+59)//60)*60; b=(b//60)*60
    with con:con.execute('INSERT OR REPLACE INTO contracts VALUES(?,?,?)',(name,json.dumps(m),int(time.time())))
    # Stay safely within Gate's observed 10,000 recent 1m candle restriction.
    now=int(time.time())//60*60
    recent=max(a,now-9500*60)
    problems=[]
    for kind,table,lo,sql in (
        ('candlesticks_1m','bars',a,'INSERT OR REPLACE INTO bars VALUES(?,?,?,?,?,?,?)'),
        ('funding_applies','rates',a-DAY,'INSERT OR REPLACE INTO rates VALUES(?,?,?)')):
        for ym,ms,me in months(lo,b):
            left,right=max(lo,ms),min(b,me)
            if kind=='candlesticks_1m' and left>=recent:continue
            if kind=='funding_applies' and ms>=recent:continue
            if kind=='candlesticks_1m' and con.execute('SELECT count(*) FROM bars WHERE symbol=? AND t>=? AND t<?',(name,left,right)).fetchone()[0]==(right-left)//60:continue
            try:
                rows=archive_rows(name,kind,ym,me<=now)
                rows=[r for r in rows if left<=r[1]<right]
                with con:con.executemany(sql,rows)
                print(f'{name} {kind} {ym}: {len(rows)} rows',flush=True)
            except Exception as exc:
                msg=f'{name} {kind} {ym}: {explain(exc)}';problems.append(msg);print('WARNING',msg,flush=True)
    for start in range(recent,b,900*60):
        end=min(b,start+900*60)
        if con.execute('SELECT count(*) FROM bars WHERE symbol=? AND t>=? AND t<?',(name,start,end)).fetchone()[0]==(end-start)//60:continue
        try:
            data=fetch(f'candlesticks?contract={name}&interval=1m&from={start}&to={end-1}')
            rows=[(name,*parse(z)) for z in data if start<=int(z['t'])<end]
            with con:con.executemany('INSERT OR REPLACE INTO bars VALUES(?,?,?,?,?,?,?)',rows)
            print(f'{name} REST {iso(start)}: {len(rows)} candles',flush=True)
        except Exception as exc:
            msg=f'{name} REST {iso(start)}: {explain(exc)}';problems.append(msg);print('WARNING',msg,flush=True)
    for start in range(max(a-DAY,recent-DAY),b,3*DAY):
        end=min(b,start+3*DAY)
        try:
            data=fetch(f'funding_rate?contract={name}&from={start}&to={end-1}&limit=100')
            rows=[(name,int(z['t']),float(z['r'])) for z in data if start<=int(z['t'])<end]
            if any(not valid_rate(t,r) for _,t,r in rows):raise ValueError('invalid funding')
            with con:con.executemany('INSERT OR REPLACE INTO rates VALUES(?,?,?)',rows)
        except Exception as exc:
            msg=f'{name} funding REST: {explain(exc)}';problems.append(msg);print('WARNING',msg,flush=True)
    count=con.execute('SELECT count(*) FROM bars WHERE symbol=? AND t>=? AND t<?',(name,a,b)).fetchone()[0]
    print(f'{name}: {count}/{max(0,(b-a)//60)} expected minutes; {len(problems)} download warnings',flush=True)
    if count<max(0,(b-a)//60):print('WARNING: incomplete candle history; do not assume gaps are trades.',flush=True)
    if problems:print('WARNING: verify funding and date coverage before trusting backtest.',flush=True)

def download(con,a,b):
    listing=fetch('contracts')
    for asset in ASSETS:
        hits=[z for z in listing if z['name'] in [k+asset+'_USDT' for k in ('','1000','10000','1000000')] and z.get('status')=='trading' and z.get('type')=='direct' and z.get('in_delisting') is False]
        if len(hits)!=1:
            print(asset,'unverified',flush=True);continue
        m=hits[0];print(m['name'],m['status'],flush=True)
        try:sync(con,m,max(a,int(m.get('launch_time') or 0)//60*60),b)
        except Exception as exc:print(asset,'partial',explain(exc),flush=True)

def aggregate(rows,minutes):
    if minutes==1:return rows
    out=[]
    for i,(t,o,*_) in enumerate(rows):
        if t%(minutes*60) or i+minutes>len(rows) or rows[i+minutes-1][0]!=t+(minutes-1)*60:continue
        block=rows[i:i+minutes]
        out.append((t,o,max(x[2] for x in block),min(x[3] for x in block),block[-1][4],sum(x[5] for x in block)))
    return out

def load(con,name,a,b):
    rows=list(con.execute('SELECT t,o,h,l,c,v FROM bars WHERE symbol=? AND t>=? AND t<? ORDER BY t',(name,a,b)))
    rates=Funding(con.execute('SELECT t,r FROM rates WHERE symbol=? AND t>=? AND t<? ORDER BY t',(name,a-DAY,b)))
    return rows,rates

def coverage(rows,rates):
    if not rows:return {'minutes':0}
    a,b=rows[0][0],rows[-1][0]+60
    return dict(start=iso(a),end_exclusive=iso(b),days=(b-a)/DAY,missing_minutes=(b-a)//60-len(rows),counts={str(n)+'m':len(aggregate(rows,n)) for n in (1,5,15,60,240)},funding_records=len(rates))

def repair(con):
    """Only missing funding months and missing minute intervals within REST reach."""
    now=int(time.time())//60*60
    archive_online=rest_online=True
    for name,meta in con.execute('select symbol,meta from contracts').fetchall():
        if name not in [s+'_USDT' for s in ASSETS]:continue
        a,last=con.execute('select min(t),max(t) from bars where symbol=?',(name,)).fetchone()
        if not a:continue
        interval=int(json.loads(meta)['funding_interval'])
        counts=[0,0]
        def insert(records):
            # Nearby immutable exchange prints are one settlement, never double charge.
            with con:
                for _,ts,r in records:
                    if not valid_rate(ts,r):continue
                    duplicate=con.execute('select 1 from rates where symbol=? and t between ? and ?',(name,ts-4,ts+4)).fetchone()
                    if not duplicate:
                        con.execute('insert into rates values(?,?,?)',(name,ts,r))
                        counts[0]+=1
        def missing(x,y):
            seq=[x]+[z[0] for z in con.execute('select t from rates where symbol=? and t>=? and t<? order by t',(name,x,y))]+[y]
            return len(seq)==2 or max(b-a for a,b in zip(seq,seq[1:]))>interval+4
        for ym,x,y in months(a,now):
            if y>now or not missing(max(a,x),y):continue
            cached=(CACHE/'funding_applies'/ym/(name+'-'+ym+'.csv.gz')).exists()
            if not cached and not archive_online:continue
            try:insert(archive_rows(name,'funding_applies',ym,True))
            except Exception as e:
                if isinstance(e,urllib.error.URLError) and not isinstance(e,urllib.error.HTTPError):archive_online=False
                print(name,ym,'funding',type(e).__name__)
        left=max(a,now-9500*60)
        have={r[0] for r in con.execute('select t from bars where symbol=? and t>=?',(name,left))}
        while left<now and rest_online:
            if left in have:
                left+=60
                continue
            right=left+60
            while right<now and right not in have and right-left<900*60:right+=60
            try:
                got=fetch(f'candlesticks?contract={name}&interval=1m&from={left}&to={right-1}')
                rows=[(name,*parse(z)) for z in got if left<=int(z['t'])<right]
                with con:counts[1]+=con.executemany('insert or ignore into bars values(?,?,?,?,?,?,?)',rows).rowcount
            except Exception as e:
                print(name,'REST',type(e).__name__)
                if isinstance(e,urllib.error.URLError) and not isinstance(e,urllib.error.HTTPError):rest_online=False
            left=right
        for x in range(max(a,now-31*DAY),now,3*DAY):
            y=min(x+3*DAY,now)
            if not rest_online or not missing(x,y):continue
            try:
                data=fetch(f'funding_rate?contract={name}&from={x}&to={y-1}&limit=100')
                insert([(name,int(z['t']),float(z['r'])) for z in data if x<=int(z['t'])<y])
            except Exception as e:
                print(name,'rate',type(e).__name__)
                if isinstance(e,urllib.error.URLError) and not isinstance(e,urllib.error.HTTPError):rest_online=False
        print(name,'added funding/minutes',counts,flush=True)
