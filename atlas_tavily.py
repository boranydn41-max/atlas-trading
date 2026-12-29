"""Quota-limited public web search. Search snippets are evidence candidates, not verified events."""
import json,os,re,time,threading
from pathlib import Path
from urllib.request import Request,build_opener
from urllib.parse import urlsplit
import storage
from atlas_llm import NoRedirect,safeurl

LEDGER=Path('runtime/tavily_budget.json')
lock=threading.Lock()
cache={}
attempts={}
health={}
busy=set()

def enabled():
    return os.getenv('ATLAS_GEMINI_ENABLED')=='1' and bool(os.getenv('TAVILY_API_KEY','').strip())

def reserve(now,kind):
    with lock:
        data=json.loads(LEDGER.read_text()) if LEDGER.exists() else {'calls':[]}
        calls=[x for x in data['calls'] if 0<=now-x['t']<31*86400]
        day=[x for x in calls if now-x['t']<86400]
        if len(calls)>=900 or len(day)>=28 or (kind=='auto' and (sum(x['kind']=='auto' for x in day)>=18 or sum(x['kind']=='auto' and now-x['t']<3600 for x in day)>=3)):
            return False,len(day),len(calls)
        calls.append(dict(t=now,kind=kind))
        storage.atomic(LEDGER,dict(calls=calls))
        return True,len(day)+1,len(calls)

def query_for(symbol,identity,kind='chat'):
    if symbol=='MACRO':
        return 'latest crypto macro market Federal Reserve inflation dollar gold silver exchange listings Binance OKX Bybit Gate today'
    if not re.fullmatch('[A-Z0-9_]{2,32}',symbol):return None
    asset=symbol.removesuffix('_USDT')
    p=identity.get('profile') or {}
    name=p.get('name') or str(identity.get('id') or '').replace('-',' ')
    name=' '.join(re.findall(r'[A-Za-z0-9]+',name))[:100]
    if not name and kind=='auto':return None
    majors={'BTC':'Bitcoin','ETH':'Ethereum','XRP':'XRP Ripple','XAU':'gold XAUUSD','XAG':'silver XAGUSD','EURUSD':'EUR USD forex','GBPUSD':'GBP USD forex'}
    subject=('"'+name+'" '+asset) if name else majors.get(asset,asset+' cryptocurrency Gate USDT')
    if asset in ('XAU','XAG','EURUSD','GBPUSD'):return subject+' latest macro economic data central bank news last 24 hours'
    return subject+' latest official announcement partnership listing unlock news X posts last 24 hours'

def parse(data):
    rows=data.get('results')
    if not isinstance(rows,list):raise ValueError('search response')
    out=[];seen=set()
    for v in rows:
        if not isinstance(v,dict):continue
        url=v.get('url')
        if not safeurl(url) or url in seen:continue
        title=' '.join(str(v.get('title') or '').split())[:160]
        snippet=' '.join(str(v.get('content') or '').split())[:650]
        if not title or not snippet:continue
        seen.add(url)
        host=urlsplit(url).hostname.lower()
        out.append(dict(url=url,title=title,snippet=snippet,
            source=host,indexed_social=host in ('x.com','www.x.com','twitter.com','www.twitter.com'),
            publication_date=str(v.get('published_date') or '')[:50]))
        if len(out)>=5:break
    return out

def relevant(rows,symbol,identity):
    """Conservative title-based identity screen. A search hit is not a verified catalyst."""
    if symbol=='MACRO' or symbol.removesuffix('_USDT') in ('BTC','ETH','XRP','XAU','XAG','EURUSD','GBPUSD'):return rows
    asset=symbol.removesuffix('_USDT')
    profile=identity.get('profile') or {}
    name=' '.join(re.findall(r'[A-Za-z0-9]+',profile.get('name') or str(identity.get('id') or '').replace('-',' ')))
    if not name or not re.fullmatch(r'[A-Z0-9]{2,20}',asset):return []
    out=[]
    for row in rows:
        title=row.get('title','')
        # Require an exact ticker with explicit crypto context, or a project-name phrase.
        explicit=bool(re.search(r'\
    body=dict(query=q,search_depth='basic',auto_parameters=False,max_results=5,
              time_range='week',include_published_date=True,include_answer=False,include_raw_content=False)
    if focus=='social':body['include_domains']=['x.com','twitter.com']
    req=Request('https://api.tavily.com/search',json.dumps(body).encode(),method='POST',headers={'Content-Type':'application/json'})
    req.add_unredirected_header('Authorization','Bearer '+os.environ['TAVILY_API_KEY'].strip())
    with build_opener(NoRedirect).open(req,timeout=15) as r:raw=r.read(1000001)
    if len(raw)>1000000:raise ValueError('response_size')
    return parse(json.loads(raw))

def get(symbol,now,focus='general'):
    key=symbol if focus=='general' else symbol+':X'
    with lock:z=cache.get(key)
    return z if z and 0<=now-z['t']<900 else {}

def research(symbol,identity,kind='chat',focus='general'):
    now=time.time()
    key=symbol if focus=='general' else symbol+':X'
    z=get(symbol,now,focus)
    if z and z.get('identity')==identity.get('id'):return z
    if not enabled():return {}
    q=query_for(symbol,identity,kind)
    if not q:return {}
    with lock:
        if key in busy or now-attempts.get(key,0)<180 or now<health.get('retryAt',0):return {}
        attempts[key]=now
        busy.add(key)
    try:
        allowed,day,month=reserve(now,kind)
        health.update(used24h=day,used31d=month)
        if not allowed:return {}
        rows=relevant(request(q,focus),symbol,identity)
        z=dict(t=time.time(),ok=True,items=rows,identity=identity.get('id'),query=q)
        with lock:cache[key]=z
        health.update(lastSuccess=z['t'],lastSymbol=symbol,lastCount=len(rows),error=None)
        return z
    except Exception as e:
        code=getattr(e,'code',None)
        health.update(error=code or type(e).__name__,retryAt=time.time()+(900 if code in (401,403,429,432,433) else 60))
        return {}
    finally:
        with lock:
            busy.discard(key)
            for k,v in list(cache.items()):
                if now-v['t']>3600:cache.pop(k,None)
            for k,t in list(attempts.items()):
                if now-t>86400:attempts.pop(k,None)

def worker(status):
    import atlas_agent as a
    while True:
        now=time.time()
        if enabled():
            # Search current candidates before retained ones, without requiring technical qualification.
            candidates=a.research_candidates(now)
            candidates=sorted(candidates,key=lambda z:(not bool(z.get('acceleration')),attempts.get(z['symbol'],0)))
            for z in candidates:
                s=z['symbol']
                ctx=a.context(s,now)
                if not ctx.get('id') or get(s,now) or now-attempts.get(s,0)<3600:continue
                research(s,ctx,'auto')
                break
        status['tavily']=dict(health,enabled=enabled(),cached=len(cache),t=time.time())
        time.sleep(60)
+re.escape(asset)+r'\b|\('+re.escape(asset)+r'\)|\b'+re.escape(asset)+r'[/_-]USDT\b',title))
        named=bool(re.search(r'\b'+re.escape(name)+r'\b',title,re.I))
        crypto=bool(re.search(r'\b(?:crypto|token|coin|blockchain|protocol|network|airdrop|mainnet|listing|delist\w*|staking|unlock|web3|defi|depin|exchange)\b',title,re.I))
        if explicit or named and crypto:out.append(row)
    return out


def request(q,focus='general'):
    body=dict(query=q,search_depth='basic',auto_parameters=False,max_results=5,
              time_range='week',include_published_date=True,include_answer=False,include_raw_content=False)
    if focus=='social':body['include_domains']=['x.com','twitter.com']
    req=Request('https://api.tavily.com/search',json.dumps(body).encode(),method='POST',headers={'Content-Type':'application/json'})
    req.add_unredirected_header('Authorization','Bearer '+os.environ['TAVILY_API_KEY'].strip())
    with build_opener(NoRedirect).open(req,timeout=15) as r:raw=r.read(1000001)
    if len(raw)>1000000:raise ValueError('response_size')
    return parse(json.loads(raw))

def get(symbol,now,focus='general'):
    key=symbol if focus=='general' else symbol+':X'
    with lock:z=cache.get(key)
    return z if z and 0<=now-z['t']<900 else {}

def research(symbol,identity,kind='chat',focus='general'):
    now=time.time()
    key=symbol if focus=='general' else symbol+':X'
    z=get(symbol,now,focus)
    if z and z.get('identity')==identity.get('id'):return z
    if not enabled():return {}
    q=query_for(symbol,identity,kind)
    if not q:return {}
    with lock:
        if key in busy or now-attempts.get(key,0)<180 or now<health.get('retryAt',0):return {}
        attempts[key]=now
        busy.add(key)
    try:
        allowed,day,month=reserve(now,kind)
        health.update(used24h=day,used31d=month)
        if not allowed:return {}
        rows=request(q,focus)
        z=dict(t=time.time(),ok=True,items=rows,identity=identity.get('id'),query=q)
        with lock:cache[key]=z
        health.update(lastSuccess=z['t'],lastSymbol=symbol,lastCount=len(rows),error=None)
        return z
    except Exception as e:
        code=getattr(e,'code',None)
        health.update(error=code or type(e).__name__,retryAt=time.time()+(900 if code in (401,403,429,432,433) else 60))
        return {}
    finally:
        with lock:
            busy.discard(key)
            for k,v in list(cache.items()):
                if now-v['t']>3600:cache.pop(k,None)
            for k,t in list(attempts.items()):
                if now-t>86400:attempts.pop(k,None)

def worker(status):
    import atlas_agent as a
    while True:
        now=time.time()
        if enabled():
            # Search current candidates before retained ones, without requiring technical qualification.
            candidates=a.research_candidates(now)
            candidates=sorted(candidates,key=lambda z:(not bool(z.get('acceleration')),attempts.get(z['symbol'],0)))
            for z in candidates:
                s=z['symbol']
                ctx=a.context(s,now)
                if not ctx.get('id') or get(s,now) or now-attempts.get(s,0)<3600:continue
                research(s,ctx,'auto')
                break
        status['tavily']=dict(health,enabled=enabled(),cached=len(cache),t=time.time())
        time.sleep(60)
