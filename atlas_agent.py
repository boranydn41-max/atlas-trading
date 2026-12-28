"""Candidate-specific factual research; no order API, no claimed causal inference."""
import json, math, re, time
from datetime import datetime, timezone
from html import escape, unescape
from urllib.parse import urlencode,urlsplit
from urllib.request import Request,build_opener

profiles={}
media={}
attempts={}
def candidates(now):
    import atlas_radar as r,atlas_research_alerts as a
    stamp,pool=r.universe
    t,active=r.contract_index
    if not 0<=now-t<150:return []
    return a.early_band(pool,stamp,now,active)

def mapped(now):
    import atlas_social,atlas_discovery
    return atlas_social.mapping(atlas_discovery.cache,now)

def profile_target(now):
    names=mapped(now)
    band=candidates(now)
    todo=[(z['symbol'],names[z['symbol'][:-5]]) for z in band if z['symbol'][:-5] in names]
    todo=[(s,c) for s,c in todo if re.fullmatch('[a-z0-9-]{1,100}',c) and now-profiles.get(c,{}).get('checked',0)>=3600]
    return min(todo,key=lambda p:attempts.get(('cg',p[1]),0),default=None)

def safeurl(value):
    try:
        u=urlsplit(value)
        return value if u.scheme=='https' and u.hostname and not u.username and not u.password and u.port in (None,443) and len(value)<500 and not any(c.isspace() for c in value) else None
    except (TypeError,ValueError,AttributeError):return None

def store_profile(cid,data,now):
    import atlas_discovery as d
    if data.get('id')!=cid:raise ValueError('coin identity')
    clean=lambda v:' '.join(unescape(re.sub('<[^>]*>',' ',str(v or ''))).split())
    m=data.get('market_data') or {}
    from atlas_feed import cg_time
    try:t=cg_time(m,now)
    except ValueError:t=None
    cap={}
    if t:
        for k in ('market_cap','fully_diluted_valuation','total_volume'):
            v=d.number((m.get(k) or {}).get('usd'))
            if v is not None:cap[k]=v
        for k in ('circulating_supply','total_supply','max_supply'):
            v=d.number(m.get(k))
            if v is not None:cap[k]=v
        cap['t']=t
        if len(cap)>1:d.cache['caps']={**d.cache.get('caps',{}),cid:cap}
    links=data.get('links') or {}
    homepage=next((u for x in links.get('homepage',[]) if (u:=safeurl(x))),None)
    project=dict(checked=now,id=cid,name=clean(data.get('name'))[:120],
        description=clean((data.get('description') or {}).get('en'))[:500],
        categories=[clean(x)[:80] for x in (data.get('categories') or [])[:4]],
        homepage=homepage,cap=cap)
    profiles[cid]=project
    return project

def search_media(name,now):
    # GDELT seendate is indexing time, not confirmed publication or event time.
    from atlas_sources import NoRedirect
    q=' '.join(re.findall(r'[A-Za-z0-9]+',name))[:100]
    if len(q)<4:raise ValueError('ambiguous project name')
    url='https://api.gdeltproject.org/api/v2/doc/doc?'+urlencode(dict(query='"'+q+'" (crypto OR token OR blockchain)',mode='artlist',format='json',timespan='24h',maxrecords=20,sort='DateDesc'))
    req=Request(url,headers={'Accept':'application/json','User-Agent':'AtlasResearch/1.0'})
    with build_opener(NoRedirect).open(req,timeout=10) as r:raw=r.read(1000001)
    if len(raw)>1000000:raise ValueError('response size')
    data=json.loads(raw)
    if not isinstance(data.get('articles'),list):raise ValueError('article response')
    out=[]
    seen=set()
    for a in data['articles']:
        try:
            title=' '.join(str(a['title']).split())[:240]
            url=safeurl(a['url'])
            stamp=datetime.strptime(a['seendate'],'%Y%m%dT%H%M%SZ').replace(tzinfo=timezone.utc).timestamp()
            # Do not treat ambiguous title matches as proven project catalysts.
            normalized=' '.join(re.findall('[a-z0-9]+',title.lower()))
            if not url or not 0<=now-stamp<=86400 or not re.search(r'\b'+re.escape(q.lower())+r'\b',normalized):continue
            if normalized in seen:continue
            seen.add(normalized)
            out.append(dict(title=title,url=url,seen=stamp,source=urlsplit(url).hostname))
        except (KeyError,ValueError,TypeError):continue
    return out[:3]

def worker(status):
    backoff=0
    while True:
        now=time.time()
        names=mapped(now)
        band=candidates(now)
        eligible=[(z['symbol'],names[z['symbol'][:-5]]) for z in band if z['symbol'][:-5] in names]
        todo=[(s,c) for s,c in eligible if now-attempts.get(('news',c),0)>=300]
        if todo and now>=backoff:
            s,c=min(todo,key=lambda v:attempts.get(('news',v[1]),0))
            attempts['news',c]=now
            # Prefer the verified provider project name; otherwise use its verified ID, never ticker alone.
            name=profiles.get(c,{}).get('name') or c.replace('-',' ')
            try:media[c]=dict(t=time.time(),items=search_media(name,now),ok=True)
            except Exception as e:
                media[c]=dict(t=time.time(),ok=False,error=getattr(e,'code',None) or type(e).__name__)
                if getattr(e,'code',None) in (401,403,429):backoff=now+300
        status['agentResearch']=dict(t=now,band=len(band),mapped=len(eligible),
            profiles=sum(0<=now-profiles.get(c,{}).get('checked',0)<3600 for _,c in eligible),
            newsChecked=sum(0<=now-media.get(c,{}).get('t',0)<600 for _,c in eligible),
            newsOK=sum(bool(media.get(c,{}).get('ok')) and 0<=now-media[c]['t']<600 for _,c in eligible),
            latest={c:{k:v for k,v in z.items() if k!='items'} for c,z in list(media.items())[-12:]})
        for cache,field,ttl in ((profiles,'checked',86400),(media,'t',3600)):
            for c,z in list(cache.items()):
                if now-z.get(field,0)>ttl:cache.pop(c,None)
        time.sleep(60)

def context(symbol,now):
    cid=mapped(now).get(symbol.removesuffix('_USDT'))
    if not cid:return {}
    p=profiles.get(cid,{})
    n=media.get(cid,{})
    return dict(id=cid,profile=p if 0<=now-p.get('checked',0)<3600 else {},
        media=n if 0<=now-n.get('t',0)<600 else {})
