"""Public research data only. Never infer a token identity from its ticker."""
import json, math, re, time, urllib.request, statistics
from collections import defaultdict,Counter
from pathlib import Path
from xml.etree import ElementTree
import storage, atlas_radar as gate

ROOT=Path('runtime')
DEX='https://api.dexscreener.com/'
CHAINS={'ETH':'ethereum','BSC':'bsc','SOL':'solana','BASE':'base','ARBITRUM':'arbitrum',
        'ARBITRUMONE':'arbitrum','OP':'optimism','MATIC':'polygon','POLYGON':'polygon','AVAX_C':'avalanche'}
CG={'ethereum':'ethereum','binance-smart-chain':'bsc','solana':'solana','base':'base',
    'arbitrum-one':'arbitrum','optimistic-ethereum':'optimism','polygon-pos':'polygon','avalanche':'avalanche'}
cache={}
health={}

def identity(chain,address):
    if not isinstance(address,str):return None
    if chain=='solana':
        alphabet='123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz'
        if not 32<=len(address)<=44 or not all(c in alphabet for c in address):return None
        v=0
        for c in address:v=v*58+alphabet.index(c)
        if (v.bit_length()+7)//8+len(address)-len(address.lstrip('1'))!=32:return None
    elif chain in CG.values() and re.fullmatch('0x[0-9a-fA-F]{40}',address) and int(address,16):
        address=address.lower()
    else:return None
    return chain+':'+address

def number(v):
    try:
        n=float(v)
        if math.isfinite(n) and n>=0:return n
    except (TypeError,ValueError,OverflowError):pass

def catalog(rows):
    index=defaultdict(set)
    tags={}
    for x in rows:
        s=x['currency']
        tags[s]=[str(k.get('name') if isinstance(k,dict) else k)[:48] for k in x.get('category') or []]
        for c in x.get('chains') or []:
            key=identity(CHAINS.get(c.get('name')),c.get('addr'))
            if key:index[key].add(s)
    if not index:raise ValueError('addresses')
    return {k:sorted(v) for k,v in index.items()},tags

def cg_catalog(rows):
    ids=defaultdict(set)
    for x in rows:
        for chain,addr in (x.get('platforms') or {}).items():
            key=identity(CG.get(chain),addr)
            if key:ids[key].add(x['id'])
    if not ids:raise ValueError('platforms')
    cache['cgIds']={k:next(iter(v)) for k,v in ids.items() if len(v)==1}
    cache['cgTime']=time.time()

def cg_targets():
    if time.time()-cache.get('cgTime',0)>172800 or time.time()-cache.get('gateTime',0)>7200:return []
    return sorted({cache['cgIds'][k] for k,v in cache.get('gate',{}).items()
                   if len(v)==1 and k in cache['cgIds'] and re.fullmatch('[a-z0-9-]+',cache['cgIds'][k])})

def cg_caps(rows,now):
    from atlas_feed import cg_time
    caps=cache.get('caps',{}).copy()
    for x in rows:
        try:stamp=cg_time(x,now)
        except ValueError:continue
        caps[x['id']]=dict(t=stamp,**{k:number(x.get(k)) for k in
            ('market_cap','fully_diluted_valuation','circulating_supply','total_supply','max_supply')})
    cache['caps']=caps

def fundamentals(now):
    if now-cache.get('gateTime',0)>7200 or now-cache.get('cgTime',0)>172800:return {}
    bycoin=defaultdict(set)
    for k,v in cache.get('gate',{}).items():
        cid=cache.get('cgIds',{}).get(k)
        if len(v)==1 and cid:bycoin[v[0]].add(cid)
    out={}
    for s,ids in bycoin.items():
        if len(ids)!=1:continue
        cid=next(iter(ids))
        info=cache.get('caps',{}).get(cid)
        if info and 0<=now-info['t']<86400:out[s]=dict(info,id=cid)
    return out

def public(url,body=None):
    req=urllib.request.Request(url, None if body is None else json.dumps(body).encode(),
        {'User-Agent':'Atlas/2.1.2','Content-Type':'application/json','Accept':'application/json'})
    with urllib.request.urlopen(req,timeout=10) as res:return json.load(res)

def dex_pairs(profiles,rows,idx,now,rejected=None):
    out=[]
    rejected=Counter() if rejected is None else rejected
    for x in rows:
        if not isinstance(x,dict) or not isinstance(x.get('baseToken'),dict):
            rejected['baz token eksik']+=1
            continue
        chain=x.get('chainId')
        base=x.get('baseToken') or {}
        key=identity(chain,base.get('address'))
        if not key or key not in profiles:
            rejected['zincir veya baz adres uyuşmuyor']+=1
            continue
        pair=identity(chain,x.get('pairAddress'))
        if not pair:
            rejected['geçersiz çift adresi']+=1
            continue
        ts=number(x.get('pairCreatedAt'))
        tx=x.get('txns') or {}
        verified=idx.get(key,[])
        out.append(dict(token=key,pair=pair,symbol=re.sub('[^a-zA-Z0-9_-]','',str(base.get('symbol','')))[:20],
            gate=verified[0] if len(verified)==1 else None,
            ageHours=(now-ts/1000)/3600 if ts and ts<=now*1000 else None,
            liquidity=number((x.get('liquidity') or {}).get('usd')),
            volume={n:number((x.get('volume') or {}).get(n)) for n in ('m5','h1','h24')},
            trades={n:{k:number((tx.get(n) or {}).get(k)) for k in ('buys','sells')} for n in ('m5','h1','h24')},
            cap=number(x.get('marketCap')),fdv=number(x.get('fdv')),boost=number((x.get('boosts') or {}).get('active'))))
    return out

def dex():
    now=time.time()
    groups=defaultdict(set)
    invalid=Counter()
    skipped=Counter()
    audit=dict(utc=now,http=[],profileRejects=invalid,pairRejects=skipped,complete=False)
    def request(endpoint,label):
        record=dict(endpoint=label)
        audit['http'].append(record)
        try:
            req=urllib.request.Request(DEX+endpoint,headers={'Accept':'application/json','User-Agent':'Atlas/3.2'})
            with urllib.request.urlopen(req,timeout=10) as res:
                record['status']=res.status
                if res.status!=200:raise ValueError('DEX HTTP')
                data=json.load(res)
            if not isinstance(data,list):raise ValueError('DEX schema')
            record['rows']=len(data)
            return data
        except Exception as e:
            from atlas_sources import problem
            record.update(error=problem(e),status=getattr(e,'code',record.get('status')))
            raise
    try:
        raw=request('token-profiles/latest/v1','profiles')
        audit['received']=len(raw)
        for x in raw:
            chain=x.get('chainId') if isinstance(x,dict) else None
            if chain not in CG.values():
                invalid['desteklenmeyen zincir']+=1
                continue
            key=identity(chain,x.get('tokenAddress'))
            if not key:invalid['geçersiz adres']+=1
            elif key in groups[chain]:invalid['tekrar']+=1
            else:groups[chain].add(key)
        count=sum(map(len,groups.values()))
        audit['processed']=count
        idx=cache.get('gate',{}) if now-cache.get('gateTime',0)<7200 else {}
        pairs=[]
        failed=0
        for chain,keys in groups.items():
            addresses=sorted(k.split(':')[1] for k in keys)
            for i in range(0,len(addresses),30):
                batch=addresses[i:i+30]
                time.sleep(.5)
                try:rows=request('tokens/v1/'+chain+'/'+','.join(batch),chain)
                except Exception as exc:
                    if getattr(exc,'code',0)==429:raise
                    failed+=len(batch)
                    continue
                pairs.extend(dex_pairs(keys,rows,idx,now,skipped))
        pairs.sort(key=lambda p:p['liquidity'] or 0,reverse=True)
        unique=len({p['token'] for p in pairs})
        audit.update(pairCount=len(pairs),tokensWithPairs=unique,noValidPair=count-unique-failed,
                     fetchFailed=failed,complete=not failed,matchedTokens=len({p['token'] for p in pairs if p['gate']}))
        if failed and failed==count:raise ConnectionError('DEX pairs')
        data=dict(utc=now,profiles=count,verifiedCatalog=bool(idx),audit=audit,
                  early=[x for x in pairs if not x['gate']],matched=[x for x in pairs if x['gate']])
        storage.atomic(ROOT/'dex_discovery.json',data)
        cache['dex']=data
    finally:
        cache['dexAudit']=audit
        storage.atomic(ROOT/'dex_http.json',audit)

def currencies():
    cache['gate'],cache['tags']=catalog(gate.get('spot/currencies'))
    cache['gateTime']=time.time()

def announcements():
    res=public('https://api.gateio.ws/api/v4/ann/list_article',
               dict(page='1',size='50',timer='7',lang='en',pinned=0))
    items=[]
    for a in res['data']['list']:
        title=' '.join(a['title'].split())[:200]
        if re.search(r'list(?:ing|s|ed)?\b|launch|premiere|delist|trading start|perpetual|unlock|vesting|partnership|collaboration|migration|upgrade',title,re.I):
            items.append(dict(title=title,release=a['release_time'],url='https://www.gate.com/announcements/article/'+str(int(a['id']))))
    storage.atomic(ROOT/'listing_news.json',dict(utc=time.time(),items=items))
    cache['listings']=items

def releases(project,repo):
    url='https://github.com/'+repo+'/releases.atom'
    with urllib.request.urlopen(url,timeout=10) as r:root=ElementTree.fromstring(r.read(2000000))
    items=[]
    for entry in root.findall('{*}entry')[:5]:
        link=entry.find('{*}link').get('href','')
        if link.startswith('https://github.com/'+repo+'/releases/'):
            items.append(dict(title=entry.findtext('{*}title')[:120],updated=entry.findtext('{*}updated'),url=link))
    cache['news:'+project]=items

def gate_news_worker():
    """Refresh the exchange's official announcements independently of slow DEX work."""
    delay=60
    while True:
        try:
            announcements()
            health['GateNews']=dict(t=time.time(),ok=True)
            delay=60
        except Exception as e:
            health['GateNews']=dict(t=time.time(),ok=False,error=type(e).__name__,code=getattr(e,'code',None))
            delay=min(900,max(120,delay*2))
        time.sleep(delay)

def candidate_news(symbol,now):
    """Match only explicit Gate ticker mentions, with a fresh source and timestamp."""
    from datetime import datetime
    if not health.get('GateNews',{}).get('ok') or not 0<=now-health['GateNews']['t']<300:return []
    asset=symbol.removesuffix('_USDT')
    if not re.fullmatch(r'[A-Z0-9]{2,20}',asset):return []
    pattern=r'\('+re.escape(asset)+r'\)|\b'+re.escape(asset)+r'[/\-](?:USDT|USD)\b|\
          'ETH':(3600,lambda:releases('ETH','ethereum/go-ethereum')),
          'BTC':(3600,lambda:releases('BTC','bitcoin/bitcoin')),
          'ICP':(3600,lambda:releases('ICP','dfinity/ic'))}
    due={}
    while True:
        for name,(period,fn) in jobs.items():
            if time.time()<due.get(name,0):continue
            try:
                fn()
                health[name]=dict(t=time.time(),ok=True)
            except Exception as e:
                health[name]=dict(t=time.time(),ok=False,error=type(e).__name__,code=getattr(e,'code',None))
            due[name]=time.time()+period
        time.sleep(10)



def market_context(pool,caps,now):
    """Join only chain/address verified external records to Gate catalogue IDs."""
    dex=cache.get('dex',{})
    pairs=defaultdict(list)
    if 0<=now-dex.get('utc',0)<900:
        for p in dex.get('matched',[]):
            if p.get('gate'):pairs[p['gate']].append(p)
    tags=cache.get('tags',{}) if 0<=now-cache.get('gateTime',0)<7200 else {}
    results={}
    for symbol,market in pool.items():
        asset=symbol.rsplit('_',1)[0]
        item=dict(categories=tags.get(asset,[]),spot='spot' in market,futures='future' in market)
        if asset in caps:item['cap']=caps[asset]
        if pairs.get(asset):
            p=pairs[asset][0]
            item['dex']={key:p.get(key) for key in ('token','pair','liquidity','volume','trades','cap','fdv','ageHours')}
            item['dexChecked']=dex['utc']
        if 0<=now-health.get(asset,{}).get('t',0)<7200 and cache.get('news:'+asset):
            item['project']=cache['news:'+asset][0]
        results[symbol]=item
    return results
+re.escape(asset)+r'\b'
    out=[]
    for item in cache.get('listings',[]):
        try:
            ts=datetime.fromisoformat(item['release'].replace('Z','+00:00')).timestamp()
            if 0<=now-ts<86400 and re.search(pattern,item['title']):
                out.append(dict(source='Gate resmî duyuru',title=item['title'],url=item['url'],published=ts))
        except (TypeError,KeyError,ValueError,AttributeError):continue
    return sorted(out,key=lambda v:v['published'],reverse=True)[:2]

def run():
    import threading
    threading.Thread(target=gate_news_worker,daemon=True,name='GateNews').start()
    jobs={'Gate':(3600,currencies),'DEX':(300,dex),
          'ETH':(3600,lambda:releases('ETH','ethereum/go-ethereum')),
          'BTC':(3600,lambda:releases('BTC','bitcoin/bitcoin')),
          'ICP':(3600,lambda:releases('ICP','dfinity/ic'))}
    due={}
    while True:
        for name,(period,fn) in jobs.items():
            if time.time()<due.get(name,0):continue
            try:
                fn()
                health[name]=dict(t=time.time(),ok=True)
            except Exception as e:
                health[name]=dict(t=time.time(),ok=False,error=type(e).__name__,code=getattr(e,'code',None))
            due[name]=time.time()+period
        time.sleep(10)



def market_context(pool,caps,now):
    """Join only chain/address verified external records to Gate catalogue IDs."""
    dex=cache.get('dex',{})
    pairs=defaultdict(list)
    if 0<=now-dex.get('utc',0)<900:
        for p in dex.get('matched',[]):
            if p.get('gate'):pairs[p['gate']].append(p)
    tags=cache.get('tags',{}) if 0<=now-cache.get('gateTime',0)<7200 else {}
    results={}
    for symbol,market in pool.items():
        asset=symbol.rsplit('_',1)[0]
        item=dict(categories=tags.get(asset,[]),spot='spot' in market,futures='future' in market)
        if asset in caps:item['cap']=caps[asset]
        if pairs.get(asset):
            p=pairs[asset][0]
            item['dex']={key:p.get(key) for key in ('token','pair','liquidity','volume','trades','cap','fdv','ageHours')}
            item['dexChecked']=dex['utc']
        if 0<=now-health.get(asset,{}).get('t',0)<7200 and cache.get('news:'+asset):
            item['project']=cache['news:'+asset][0]
        results[symbol]=item
    return results
