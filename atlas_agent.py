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

def research_candidates(now):
    # Current early band first, then accelerating pre-band candidates and retained cohort.
    # Prefetch is research only; it never changes the automatic report/entry gate.
    import atlas_cohort,atlas_radar as r,atlas_research_alerts as a
    current=candidates(now)
    seen={z['symbol'] for z in current}
    with r.scan_lock:
        stamp,pool=r.universe
        ct,active=r.contract_index
    pre=[]
    if 0<=now-ct<150:
        pre=[dict(z,prefetch=True) for z in a.early_band(pool,stamp,now,active,minimum=0,maximum=10)
             if z['day']<10 and z['liquid'] and z['acceleration'] and z['symbol'] not in seen][:6]
    seen.update(z['symbol'] for z in pre)
    return current+pre+[z for z in atlas_cohort.active(now) if z['symbol'] not in seen]

def mapped(now):
    import atlas_social,atlas_discovery
    return atlas_social.mapping(atlas_discovery.cache,now)

def profile_target(now):
    names=mapped(now)
    band=research_candidates(now)
    todo=[(z['symbol'],names[z['symbol'][:-5]]) for z in band if z['symbol'][:-5] in names]
    todo=[(s,c) for s,c in todo if re.fullmatch('[a-z0-9-]{1,100}',c) and now-profiles.get(c,{}).get('checked',0)>=3600 and now-attempts.get(('cg',c),0)>=300]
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
        homepage=homepage,cap=cap,accounts=__import__('atlas_social_identity').profile_accounts(data))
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
        band=research_candidates(now)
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
    import atlas_tavily
    web=atlas_tavily.get(symbol,now)
    if web.get('identity')!=cid:web={}
    return dict(id=cid,profile=p if 0<=now-p.get('checked',0)<3600 else {},
        media=n if 0<=now-n.get('t',0)<600 else {},web=web)


def report(row,z,now,context_data,official=(),social=None):
    """Only notify a genuinely researched early-band candidate, not a ticker or a 5m BOS."""
    if gate_reason(row,z,now,context_data,official):return
    if row.get('symbol')!=z.get('symbol') or not 0<=now-row.get('checked',0)<90 or not 10<=z['day']<=30:return
    if not z.get('liquid'):return
    fs=row.get('frames') or {}
    f,h=fs.get('5m') or {},fs.get('15m') or {}
    x=row.get('micro') or {}
    if not (0<=now-f.get('t',0)<300 and 0<=now-h.get('t',0)<900):return
    def number(v):return isinstance(v,(int,float)) and math.isfinite(v)
    if not all(number(v) for v in (f.get('rv'),f.get('rsi'),h.get('rsi'),h.get('adx'))):return
    if not (0<=now-x.get('flowTime',0)<90 and number(x.get('cvd')) and x['cvd']>0):return
    if f['rv']<1.5:return
    spot=x.get('spotDelta') if 0<=now-x.get('spotTime',0)<90 else None
    oi=x.get('oi') if 0<=now-x.get('oiTime',0)<610 else None
    if number(spot) and spot<0:return
    p=context_data.get('profile') or {}
    cap=(row.get('fundamental') or {}).get('cap') or p.get('cap') or {}
    if not 0<=now-cap.get('t',0)<3600:cap={}
    media_context=context_data.get('media') or {}
    news=media_context.get('items') or []
    searched=bool(media_context.get('ok') and 0<=now-media_context.get('t',0)<600)
    web=verified_search(context_data,now)
    project=bool(p.get('description') or p.get('categories'))
    has_cap=number(cap.get('market_cap')) and cap['market_cap']>0
    if not (project or has_cap or official or news):return
    # A high-evidence market observation need not await an external news provider.
    # The message explicitly separates incomplete news research from verified fundamentals.
    if not (searched or official or web or strong_preliminary(row,z,now,context_data)):return
    name=escape(row['symbol'].replace('_','/'))
    label='ARAŞTIRILMIŞ ERKEN MOMENTUM' if searched or official or web else 'ERKEN MOMENTUM · HABER TEYİTSİZ'
    lines=['⚡ <b>ATLAS · '+label+'</b>',f'<b>{name} · 24s +%{z["day"]:.2f}</b>',
        '━━━━━━━━━━━━━━━','<b>📊 Teknik ve emir akışı</b>',
        f'Fiyat {z["price"]:.8g} · 5m göreli hacim {f["rv"]:.2f}×',
        f'5m RSI {f["rsi"]:.1f} · 15m RSI {h["rsi"]:.1f} · ADX {h["adx"]:.1f}',
        f'15m trend '+{1:'yukarı',-1:'aşağı',0:'nötr'}.get(h.get('trend'),'belirsiz'),
        f'Vadeli CVD {x["cvd"]:.6g}']
    if number(spot):lines.append(f'Spot akış {spot:.6g}')
    if number(oi):lines.append(f'OI değişim oranı %{100*oi:+.2f}')
    if f['rsi']>=75:lines.append('Risk: 5m RSI yüksek, hareketi kovalamak için giriş teyidi yok.')
    if h.get('trend')==-1:lines.append('Risk: 15m trend aşağı; henüz dönüş kanıtı yok.')
    lines.append('<b>🌐 Proje ve temel araştırma</b>')
    if project:
        lines.append(escape(p.get('name','')+' · '+', '.join(p.get('categories',[]))))
        if p.get('description'):lines.append('CoinGecko proje özeti: '+escape(p['description'][:240]))
        if p.get('homepage'):lines.append('Proje bağlantısı: '+escape(p['homepage']))
    if has_cap:
        lines.append(f'Piyasa değeri {cap["market_cap"]:,.0f} USD')
        for k,label in [('fully_diluted_valuation','FDV (USD)'),('circulating_supply','Dolaşım'),('max_supply','Maksimum arz')]:
            if number(cap.get(k)):lines.append(f'{label}: {cap[k]:,.0f}')
    cid=context_data.get('id')
    if isinstance(cid,str) and re.fullmatch('[a-z0-9-]{1,100}',cid):
        lines.append('Kimlik ve veri: https://www.coingecko.com/en/coins/'+cid)
    for item in list(official)[:2]:
        lines.append('Resmî/izlenen kaynak: '+escape(str(item.get('source',''))+' · '+str(item.get('title',''))[:160]+' · '+str(item.get('url',''))))
    for item in news[:2]:
        lines.append('GDELT haber adayı (nedensellik teyitsiz): '+escape(item['title'][:160])+' · '+escape(item['url']))
    import atlas_social_identity
    lines.extend(escape(v) for v in atlas_social_identity.lines(row['symbol'],p,social))
    if searched:lines.append('GDELT: son 24 saat proje adıyla tarandı; eşleşen başlık '+str(len(news))+'.')
    if web:
        lines.append('Tavily: '+str(len(web.get('items',[])))+' proje başlığı eşleşti; sonuçlar bağımsız teyit değildir.')
        if not web.get('items'):lines.append('Güncel aramada ilgili başlık bulunmadı.')
        for item in web.get('items',[])[:2]:
            lines.append('Arama adayı: '+escape(item['title'][:120])+' · '+escape(item['url']))
    elif not searched and not official:lines.append('Haber taraması tamamlanmadı veya kaynak erişilemedi. Bu rapor bir haber teyidi değildir.')
    if not official and not news:lines.append('Yükselişin nedeni henüz doğrulanmadı; proje verisi katalizör değildir.')
    lines.append('Araştırma gözlemi · Giriş önerisi değil.')
    return '\n'.join(lines)

def gate_reason(row,z,now,context_data,official=()):
    """Explicit reasons for the rule-based report. Empty means eligible."""
    if not 10<=z.get('day',0)<=30:return 'early_band_exited'
    if not z.get('liquid'):return 'liquidity_or_spread'
    if not row or row.get('symbol')!=z.get('symbol') or not 0<=now-row.get('checked',0)<90:return 'deep_data_missing_or_stale'
    fs=row.get('frames') or {}
    f,h=fs.get('5m') or {},fs.get('15m') or {}
    x=row.get('micro') or {}
    if not (0<=now-f.get('t',0)<300 and 0<=now-h.get('t',0)<900):return 'closed_frames_missing_or_stale'
    def number(v):return isinstance(v,(int,float)) and math.isfinite(v)
    if not all(number(v) for v in (f.get('rv'),f.get('rsi'),h.get('rsi'),h.get('adx'))):return 'indicators_missing'
    if not 0<=now-x.get('flowTime',0)<90 or not number(x.get('cvd')):return 'fresh_flow_missing'
    if x['cvd']<=0:return 'buyer_flow_not_confirmed'
    if f['rv']<1.5:return 'relative_volume_below_1_5'
    if 0<=now-x.get('spotTime',0)<90 and number(x.get('spotDelta')) and x['spotDelta']<0:return 'negative_spot_flow'
    p=context_data.get('profile') or {}
    cap=(row.get('fundamental') or {}).get('cap') or p.get('cap') or {}
    if not 0<=now-cap.get('t',0)<3600:cap={}
    media_context=context_data.get('media') or {}
    news=media_context.get('items') or []
    if not (p.get('description') or p.get('categories') or (number(cap.get('market_cap')) and cap['market_cap']>0) or official or news):
        return 'fundamental_evidence_missing' if context_data.get('id') else 'verified_identity_missing'
    if not (official or (media_context.get('ok') and 0<=now-media_context.get('t',0)<600) or verified_search(context_data,now) or strong_preliminary(row,z,now,context_data)):return 'news_search_not_completed'
    return ''

def strong_preliminary(row,z,now,context_data):
    """Only high-evidence observations with verified identity + real project/cap data."""
    if not z.get('acceleration') or not context_data.get('id'):return False
    f=(row.get('frames') or {}).get('5m') or {}
    h=(row.get('frames') or {}).get('15m') or {}
    x=row.get('micro') or {}
    p=context_data.get('profile') or {}
    cap=(row.get('fundamental') or {}).get('cap') or p.get('cap') or {}
    def number(v):return isinstance(v,(int,float)) and math.isfinite(v)
    project=bool(p.get('description') or p.get('categories'))
    has_cap=number(cap.get('market_cap')) and cap['market_cap']>0 and 0<=now-cap.get('t',0)<3600
    return bool((project or has_cap) and f.get('rv',0)>=2 and h.get('trend')==1
        and number(h.get('rsi')) and 50<=h['rsi']<=78 and h.get('adx',0)>=20
        and x.get('samples',0)>=20 and x.get('cvd',0)>0
        and 0<=now-x.get('spotTime',0)<90 and number(x.get('spotDelta')) and x['spotDelta']>0)

def verified_search(context_data,now):
    """Only a completed search for the current verified identity, not a ticker-only match."""
    w=context_data.get('web') or {}
    cid=context_data.get('id')
    return w if cid and w.get('identity')==cid and w.get('ok') and 0<=now-w.get('t',0)<900 else {}
