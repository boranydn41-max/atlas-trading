"""Catalyst-first research, no trade permission."""
import hashlib,json,re
from urllib.parse import urlsplit
from urllib.request import Request,build_opener
import atlas_feeds as feeds
from atlas_sources import NoRedirect
events={}
EXCHANGES={'OKX','Binance','Coinbase','Kraken','Gate'}
MEDIA={'CoinDesk','Cointelegraph'}
OKX='https://www.okx.com/api/v5/support/announcements?annType=announcements-new-listings'

def fetch_okx(headers):
    req=Request(OKX,headers={'Accept':'application/json','Accept-Language':'en-US','User-Agent':'AtlasPaper/4.3',**headers})
    with build_opener(NoRedirect).open(req,timeout=6) as resp:raw=resp.read(500001)
    if len(raw)>500000:raise ValueError('response size')
    data=json.loads(raw)
    if data.get('code')!='0':raise ValueError('OKX response')
    out=[]
    for page in data.get('data',[])[:1]:
        for z in page.get('details',[])[:20]:
            if z.get('annType')!='announcements-new-listings':continue
            try:out.append(dict(source='OKX',title=z['title'][:240],url=z['url'],published=int(z['pTime'])/1000))
            except (KeyError,ValueError,TypeError):continue
    return out

def trusted(item):
    if item.get('source')=='OKX':
        try:
            u=urlsplit(item['url'])
            return u.scheme=='https' and u.hostname in ('www.okx.com','okx.com') and not u.username and u.port in (None,443) and u.path.startswith('/help/') and len(item['url'])<400 and not any(c.isspace() for c in item['url'])
        except (KeyError,ValueError,TypeError):return False
    return item.get('source') in EXCHANGES|MEDIA and feeds.trusted(item['source'],item.get('url',''))

def classify(item,pool,names,now):
    title=item.get('title','');src=item.get('source');pub=item.get('published',0)
    if not 0<=now-pub<=3600 or not trusted(item) or '?' in title or re.search(r'\b(?:delist\w*|rumou?r\w*|unconfirmed|denies|denied|fake|scam|airdrop|giveaway|contest|maintenance|suspend\w*|postpone\w*|cancel\w*)\b',title,re.I):return []
    listing=src in EXCHANGES and re.search(r'\b(?:will list|to list|lists|listed|listing|trading begins|trading starts|trading support|launches spot trading)\b',title,re.I)
    if listing:
        kind='Borsa kotasyon duyurusu'
        if re.search(r'\b(?:futures|perpetual|margin|options|new trading pair)\b',title,re.I):kind='Yeni ürün/çift (ilk spot listeleme değil)'
    elif src in MEDIA and re.search(r'\b(?:partners? with|partnership|collaborat\w* with|signs? (?:an? )?(?:agreement|deal)|strategic investment|funding round|mainnet launch|mainnet upgrade|integration with|mergers?|merges? with|acquisitions?|acquires?|acquired by|token burns?|token unlocks?|security breaches?|exploits?|hacks?)\b',title,re.I):
        kind='Proje gelişmesi / basın haberi'
    else:return []
    matches=re.findall(r'\(([A-Z0-9]{2,15})\)|\b([A-Z0-9]{2,15})[/\-](?:USDT|USD|KRW)\b|\$([A-Z0-9]{2,15})\b',title)
    assets={v for group in matches for v in group if v and v not in ('USD','USDT','USDC','EUR','KRW')}
    out=[]
    normalized=' '.join(re.findall(r'[a-z0-9]+',title.lower()))
    if src in MEDIA and not assets:
        # Accept the mapped project name plus an explicit uppercase ticker.
        assets = {a for a,cid in names.items() if len(cid)>=4 and
                  re.search(r'\b'+re.escape(cid.replace('-',' '))+r'\b',normalized) and
                  (re.search(r'\b'+re.escape(a)+r'\b',title) or
                   (len(cid.split('-'))>=2 and len(cid)>=9))}
    for asset in sorted(assets):
        sym=asset+'_USDT'
        if 'future' not in pool.get(sym,{}):continue
        name=names.get(asset,'').replace('-',' ')
        if src in MEDIA and (len(name)<4 or not re.search(r'\b'+re.escape(name)+r'\b',normalized)):continue
        out.append(dict(id=hashlib.sha256((src+'|'+item['url']+'|'+sym).encode()).hexdigest()[:20],symbol=sym,kind=kind,source=src,title=title,url=item['url'],published=pub,identity='Gate sembol adayı; borsalar arası token adresi teyitsiz'))
    return out

def focus(now):
    out={}
    for e in list(events.values()):
        if 0<=now-e['published']<3600:
            s=e['symbol'];out[s]=max(out.get(s,0),e['published'])
    return out

def ingest(items,pool,now):
    import atlas_social,atlas_discovery
    names=atlas_social.mapping(atlas_discovery.cache,now)
    changed=False
    for item in items:
        try:rows=classify(item,pool,names,now)
        except (KeyError,ValueError,TypeError):continue
        for row in rows:
            if row['id'] not in events:events[row['id']]=row;changed=True
    for k,e in list(events.items()):
        if not 0<=now-e['published']<86400:events.pop(k,None);changed=True
    return changed

def context(symbol,now):
    return sorted((e for e in list(events.values()) if e['symbol']==symbol and 0<=now-e['published']<86400),key=lambda e:e['published'],reverse=True)[:2]

def attention(symbol,now):
    import atlas_social,atlas_discovery
    data=atlas_discovery.cache.get('trending',{})
    if not 0<=now-data.get('t',0)<7200:return None
    cid=atlas_social.mapping(atlas_discovery.cache,now).get(symbol.removesuffix('_USDT'))
    return data.get('items',{}).get(cid)
