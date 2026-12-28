"""Optional public attention samples, never a trade confirmation."""
import os,re,json,time,urllib.request,urllib.parse
from datetime import datetime
import storage

def mapping(cache,now):
    if not 0<=now-cache.get('gateTime',0)<7200 or not 0<=now-cache.get('cgTime',0)<172800:return {}
    ids={}
    reverse={}
    for address,assets in cache.get('gate',{}).items():
        name=cache.get('cgIds',{}).get(address)
        if len(assets)!=1 or not name:continue
        ids.setdefault(assets[0],set()).add(name)
        reverse.setdefault(name,set()).add(assets[0])
    return {a:next(iter(ns)) for a,ns in ids.items() if len(ns)==1 and len(reverse[next(iter(ns))])==1}

def measure(posts,symbol,project,now):
    seen=set()
    authors=set()
    counts=[0,0]
    rejected=0
    for t,user,body in sorted(posts,reverse=True):
        clean=re.sub(r'https?://\S+','',body.lower())
        normalized=' '.join(re.findall('[a-z0-9]+',clean))
        if (not 0<=now-t<1800 or not user or user.lower() in ('automoderator','[deleted]') or
            user.lower().endswith('bot') or user in authors or normalized in seen or
            len(normalized)<30 or re.search(r'airdrop|guaranteed|giveaway|join my|100x',clean) or
            not re.search(r'\$'+re.escape(symbol.lower())+r'\b',clean) or
            not re.search(r'\b'+re.escape(project.replace('-',' '))+r'\b',normalized)):
            rejected+=1
            continue
        seen.add(normalized)
        authors.add(user)
        counts[int(now-t>=900)]+=1
    return dict(current=counts[0],previous=counts[1],rejected=rejected,
                rising=counts[1]>=3 and counts[0]>=2*counts[1])

def fetch(source,token,symbol):
    if source=='X':
        base='https://api.x.com/2/tweets/search/recent?'
        args={'query':'$'+symbol+' -is:retweet','tweet.fields':'created_at,author_id','max_results':100}
    else:
        base='https://oauth.reddit.com/r/CryptoCurrency/search?'
        args={'q':'$'+symbol,'restrict_sr':'on','sort':'new','limit':100}
    req=urllib.request.Request(base+urllib.parse.urlencode(args),headers={'User-Agent':'windows:AtlasPaper:3.3'})
    req.add_unredirected_header('Authorization','Bearer '+token)
    with urllib.request.urlopen(req,timeout=8) as r:
        if not r.url.startswith(base):raise ValueError('redirect')
        data=json.loads(r.read(3000000))
    if source=='X':
        if 'meta' not in data:raise ValueError('response')
        return [(datetime.fromisoformat(z['created_at'].replace('Z','+00:00')).timestamp(),z['author_id'],z['text']) for z in data.get('data',[])]
    return [(z['created_utc'],z.get('author') or '',z['title']+' '+z.get('selftext','')) for z in (i['data'] for i in data['data']['children'])]

samples={}
def worker(status):
    import atlas_radar as radar,atlas_discovery as discovery
    index=0
    while True:
        time.sleep(60)
        now=time.time()
        names=mapping(discovery.cache,now)
        stamp,pool=radar.universe
        import atlas_catalyst
        focus=atlas_catalyst.focus(now)
        candidates=sorted((s for s in pool if s.endswith('_USDT') and 'future' in pool[s] and s[:-5] in names),
                           key=lambda s:(s in focus,radar.strategy.pump_priority(pool[s])),reverse=True)
        health={}
        for source,var in [('X','ATLAS_X_BEARER'),('Reddit','ATLAS_REDDIT_BEARER')]:
            token=os.getenv(var)
            if not token:health[source]='no credential';continue
            if not candidates or not 0<=now-stamp<90:health[source]='no verified mapping';continue
            s=candidates[index%min(10,len(candidates))]
            try:
                posts=fetch(source,token,s[:-5])
                result=measure(posts,s[:-5],names[s[:-5]],time.time())
                samples[s,source]=dict(t=now,**result)
                health[source]='sampled'
            except Exception as exc:health[source]=getattr(exc,'code',type(exc).__name__)
        index+=1
        status['social']=dict(utc=now,sources=health)
        storage.atomic('runtime/attention.json',dict(status=status['social'],samples={'/'.join(k):v for k,v in samples.copy().items() if now-v['t']<900}))

def context(s,now):
    return {src:v for (sym,src),v in samples.copy().items() if sym==s and 0<=now-v['t']<900}
