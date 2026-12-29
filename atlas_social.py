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
            not re.search(r'[$#]'+re.escape(symbol.lower())+r'\b',clean) or
            not re.search(r'\b'+re.escape(project.replace('-',' '))+r'\b',normalized)):
            rejected+=1
            continue
        seen.add(normalized)
        authors.add(user)
        counts[int(now-t>=900)]+=1
    return dict(current=counts[0],previous=counts[1],rejected=rejected,
                rising=counts[0]>=max(6,2*counts[1]))

def fetch(source,token,symbol):
    if source=='X':
        base='https://api.x.com/2/tweets/search/recent?'
        args={'query':'($'+symbol+' OR #'+symbol+') -is:retweet','tweet.fields':'created_at,author_id','max_results':100}
    else:
        base='https://oauth.reddit.com/r/CryptoCurrency/search?'
        args={'q':'$'+symbol+' OR #'+symbol,'restrict_sr':'on','sort':'new','limit':100}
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
    attempts={}
    cooldown={}
    previous=(0,{})
    while True:
        time.sleep(60)
        now=time.time()
        names=mapping(discovery.cache,now)
        stamp,pool=radar.universe
        import atlas_catalyst,atlas_research_alerts
        focus=atlas_catalyst.focus(now)
        current=radar.movement_quotes
        if 0<=now-current[0]<60 and 0<current[0]-previous[0]<=150:
            for sym,price in current[1].items():
                try:
                    base=float(previous[1].get(sym))
                    if base>0 and float(price)/base>=1.015:focus[sym]=now
                except (ValueError,TypeError):continue
        previous=current
        contract_stamp,active=radar.contract_index
        band=atlas_research_alerts.early_band(pool,stamp,now,active) if 0<=now-contract_stamp<150 else []
        early={z['symbol']:z for z in band}
        import atlas_cohort
        for z in atlas_cohort.active(now):early.setdefault(z['symbol'],z)
        candidates=[s for s in pool if s.endswith('_USDT') and 'future' in pool[s] and s[:-5] in names
                    and (s in early or s in focus or radar.strategy.pump_priority(pool[s])>0)]
        health={}
        for source,var in [('X','ATLAS_X_BEARER'),('Reddit','ATLAS_REDDIT_BEARER')]:
            token=os.getenv(var)
            if not token:health[source]='no credential';continue
            if now<cooldown.get(source,0):health[source]='rate/auth backoff';continue
            if not candidates or not 0<=now-stamp<90:health[source]='no fresh verified mapping';continue
            # Prioritize the early band and rotate fairly rather than sampling a fixed top ten.
            ordered=sorted(candidates,key=lambda s:(now-attempts.get((s,source),0)<300,s not in focus,s not in early,attempts.get((s,source),0),
                           not early.get(s,{}).get('acceleration',False),s not in focus,s))
            s=ordered[0]
            attempts[s,source]=now
            try:
                posts=fetch(source,token,s[:-5])
                result=measure(posts,s[:-5],names[s[:-5]],time.time())
                samples[s,source]=dict(t=time.time(),**result)
                health[source]='sampled'
            except Exception as exc:
                code=getattr(exc,'code',None)
                health[source]=code or type(exc).__name__
                if code in (401,403,429):cooldown[source]=now+(900 if code in (401,403) else 300)
        attempts={k:t for k,t in attempts.items() if now-t<86400}
        status['earlySocial']=dict(t=now,total=len(band),mapped=sum(z['symbol'][:-5] in names for z in band),
            sampled={src:sum(0<=now-(samples.get((sym,src),{}).get('t') or 0)<900 for sym in early) for src in ('X','Reddit')},
            perSourceBudget='one request per cycle; API access required')
        status['social']=dict(utc=now,sources=health)
        storage.atomic('runtime/attention.json',dict(status=status['social'],samples={'/'.join(k):v for k,v in samples.copy().items() if now-v['t']<900}))

def context(s,now):
    return {src:v for (sym,src),v in samples.copy().items() if sym==s and 0<=now-v['t']<900}
