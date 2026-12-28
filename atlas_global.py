"""News hypotheses and point-in-time observations. No order or journal access."""
import hashlib
import json
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor

import atlas_feeds as feeds
import atlas_catalyst as catalyst
import storage

# Transmission channels. Signs are conditional scenarios, not probabilities.
RULES = [
 ('Ateşkes','relief',r'ceasefire|truce|ateşkes'),
 ('Askerî çatışma','risk',r'air ?strikes?|military (?:attack|operation|strike)|invades?|missile attack|bomb(?:s|ed|ing)|launches attacks?|attacks? (?:cuba|iran|israel)|declares war|askeri saldırı'),
 ('Enerji arz şoku','oil',r'(?:oil|crude|opec|hormuz|red sea|shipping|pipeline).{0,65}(?:disrupt|halt|cut|block|clos|attack|suspend|shortage)|(?:halt|cuts?|disrupt|block).{0,35}(?:oil|crude|shipping|hormuz)'),
 ('Yaptırım veya gerilim','risk',r'sanctions|trade embargo|military escalation|tariffs on'),
 ('Faiz artışı','tight',r'(?:raises?|hikes?|increases?).{0,30}(?:rates?|target range)|rate hike'),
 ('Faiz indirimi','ease',r'(?:cuts?|lowers?|reduces?).{0,30}(?:rates?|target range)|rate cut'),
 ('Para politikası kararı','uncertain',r'fomc statement|monetary policy decision|holds? rates|bank rate maintained'),
 ('Makro veri sürprizi','tight',r'(?:cpi|ppi|inflation|payrolls|nfp).{0,35}(?:hotter|above forecast|beats expectations)'),
 ('Makro soğuma','ease',r'(?:cpi|ppi|inflation|payrolls|nfp).{0,35}(?:cooler|below forecast|misses expectations)'),
 ('Ekonomik veri','uncertain',r'\bcpi\b|\bppi\b|\bnfp\b|employment situation|payrolls|price index|unexpected.{0,30}(gdp|unemployment|inflation)'),
 ('Bankacılık krizi','risk',r'bank run|bank.{0,24}(?:collapse|failure|bailout|insolven|liquidity crisis)'),
 ('ETF onayı','adoption',r'etf.{0,30}approv|approv.{0,35}etf'),
 ('Düzenleme','crypto',r'(?:sec|regulator).{0,35}(?:charges|bans|sues|crackdown)'),
 ('Borsa güvenlik olayı','crypto',r'(?:exchange|binance|coinbase|gate.io|bybit|kraken|okx).{0,45}(?:hack|exploit|breach|stolen|halts withdrawals)|hackers.{0,35}(?:exchange|binance|bybit)'),
 ('Sabit kurdan kopuş','crypto',r'(?:usdt|usdc|stablecoin).{0,30}(?:depeg|loses peg|breaks peg)'),
 ('Arz veya kotasyon riski','crypto',r'\bdelist|token unlock|vesting release'),
 ('Kurumsal kripto alımı','adoption',r'(?:strategy|tesla|company|treasury|firm).{0,35}(?:buys|acquires|purchases).{0,30}(?:btc|bitcoin|ethereum|eth)'),
 ('Siyasi açıklama','uncertain',r'(?:trump|president|prime minister).{0,60}(?:tariff|oil|crypto|central bank|trade|sanction)'),
]
CHANNELS = {
 'risk': ('Güvenli liman talebi ve riskten kaçış','Gerilim düşerse risk primi çözülebilir.', '+?---+--??--+-'),
 'relief': ('Risk priminin çözülmesi','Ateşkes bozulursa güvenli liman talebi dönebilir.', '-?+++-++--++-+'),
 'oil': ('Arz kaybı enerji maliyetini ve enflasyon baskısını artırabilir','Stoklar veya yeni arz kesintiyi dengeleyebilir.', '+?---+--++--++'),
 'tight': ('Daha yüksek iskonto oranı ve dolar talebi','Karar fiyatlandıysa ilk hareket sönebilir.', '-----+--??--++'),
 'ease': ('Düşen reel getiri ve likidite beklentisi','Resesyon korkusu riskli varlıkları baskılayabilir.', '+++++-++??++--'),
 'crypto': ('Likidite çekilmesi ve teminat satışları','İzolasyon veya hızlı geri ödeme bulaşmayı sınırlayabilir.', '??---?????????'),
 'adoption': ('Yeni fon girişi ve kurumsal talep','Önceden fiyatlama satış getirebilir.', '??+++?????????'),
 'uncertain': ('Beklenti farkı ve ayrıntılar gerekli','İlk fiyat hareketi tersine dönebilir.', '?'*14),
}
ASSETS = dict(zip(
 ('XAU/USD','XAG/USD','BTC','ETH','Altcoin','DXY','EUR/USD','GBP/USD','BRENT','WTI','S&P 500','NASDAQ','VIX','ABD 10Y'),
 ('reel getiri ve güvenli liman','sanayi talebi ve reel getiri','dolar likiditesi','ağ riski ve fonlama',
  'düşük derinlik ve kaldıraç','rezerv para talebi','ABD–Avrupa faiz farkı','ABD–İngiltere faiz farkı',
  'deniz ticareti ve arz','ABD stokları ve ihracat','şirket marjları','uzun vadeli nakit akışı',
  'korunma talebi','enflasyon ve tahvil talebi')))
TIMES = (1,5,15,30,60)
ROOT = Path('runtime')
active = {}
outbox = {}
health = {}


def impacts(channel):
    cause,counter,signs = CHANNELS[channel]
    return {asset:dict(direction=sign, reason=cause+' · '+reason, counter=counter,
                       short='koşullu' if sign!='?' else 'belirsiz',
                       medium='şok sürerse olası' if sign!='?' else 'belirsiz',
                       reliability='ölçüm yok', technical=None)
            for (asset,reason),sign in zip(ASSETS.items(), signs, strict=True)}


def identify(title):
    t = title.lower().replace('u.s.', 'us')
    if re.search(r'\?|rumou?r|unconfirmed|unverified|denies|denied|no evidence|false|hoax|fact.check|could |might |may |expected to|plans to|anniversary|last week|yesterday|years? ago|simulation|drill|not (?:attack|hack|cut|raise)|considering',t):
        return
    subjects = re.findall(r'\b(cuba|iran|israel|ukraine|russia|china|taiwan|lebanon|gaza|hormuz|red sea|opec|binance|bybit|coinbase|kraken|okx|usdt|usdc|fed|ecb|boe|boj|bitcoin|btc|eth|cpi|ppi|payrolls|trump)\b',t)
    for label,channel,pattern in RULES:
        if re.search(pattern,t):
            subject=next(iter(subjects),'')
            if 'cuba' in subjects:subject='cuba'
            if 'fed' in subjects or 'fomc' in t or 'federal reserve' in t:subject='fed'
            if 'hormuz' in subjects:subject='hormuz'
            return label,channel,subject


def ingest(events,item,now):
    pub=item['published']
    src=item['source']
    occurred=item.get('occurred')
    if not 0<=now-pub<=900 or not feeds.trusted(src,item['url']):return
    if occurred is not None and not 0<=pub-occurred<=900:return
    result=identify(item['title'])
    if not result:return
    label,channel,subject=result
    official=src in ('WhiteHouse','Pentagon','State','FED','BOE','BOJ','ECB','BLS','OPEC','EIA','SEC','Gate','Binance','Coinbase','Kraken','Strategy','BTC','ETH','ICP')
    # A company blog reporting on another actor is not primary evidence.
    scopes={
        'risk':('WhiteHouse','Pentagon','State','FED','ECB','BOE','BOJ'),
        'relief':('WhiteHouse','Pentagon','State'),
        'tight':('FED','ECB','BOE','BOJ','BLS'),
        'ease':('FED','ECB','BOE','BOJ','BLS'),
        'oil':('OPEC','EIA','WhiteHouse','State'),
        'adoption':('SEC','Strategy'),
        'crypto':('SEC','Gate','Binance','Coinbase','Kraken','BTC','ETH','ICP'),
        'uncertain':('FED','ECB','BOE','BOJ','BLS','WhiteHouse','State'),
    }
    official=official and src in scopes[channel]
    if label=='Askerî çatışma' and src not in ('Pentagon','WhiteHouse','State'):official=False
    if label=='Borsa güvenlik olayı' and subject and subject!=src.lower():official=False
    if not subject and not official:return
    if not subject and src in ('FED','ECB','BOE','BOJ'):subject=src.lower()
    if channel=='crypto' and src in ('Gate','Binance','Kraken','Coinbase'):
        subject=next(iter(re.findall(r'\(([A-Z0-9]{2,15})\)',item['title'])),subject)
    if label=='Askerî çatışma' and subject=='cuba' and re.search(r'\b(us|usa|united states|american|u\.s\.)',item['title'],re.I):
        subject='ABD–Küba'
    subject=subject or src
    if subject==src:
        subject+=' '+hashlib.sha256(item['title'].lower().encode()).hexdigest()[:8]
    key=label+'/'+subject
    e=events.get(key)
    if not e or now-e['published']>7200:
        e=events[key]=dict(id=hashlib.sha256((key+str(pub)).encode()).hexdigest()[:18],
            published=pub,occurred=occurred,subject=subject,label=label,channel=channel,
            sources={},observations={},confirmed=False,revision=0)
    if abs(pub-e['published'])>1800 and not (official and not e.get('official')):return
    if src in e['sources'] and item['url']==e['sources'][src]['url']:return
    e['sources'][src]=item
    # A syndicated copy with identical wording does not count twice.
    unique={re.sub(r'\W','',''.join(z['title'].lower())) for z in e['sources'].values()}
    if not official and len(unique)<2:return
    if e['confirmed'] and (not official or e.get('official')):return
    if e['confirmed'] and official and not e.get('official'):e['upgrade']='Resmî açıklama geldi'
    e.update(confirmed=True,official=official,revision=e['revision']+1,updated=now)
    return e


def prices(d,now,rows):
    result={}
    for sym,q in d.get('GateWS',{}).items():
        asset={'XAU':'XAU/USD','XAG':'XAG/USD'}.get(sym[:-5],sym[:-5])
        if asset not in ASSETS or not q.get('fresh') or not 0<=now-q.get('trades',0)<60:continue
        f=d.get('propMinutes',{}).get(sym[:-5]) or {}
        if not 0<=now-f.get('t',0)<60:f={}
        result[asset]=dict(price=q.get('price') or q['last'],t=q['trades'],source='Gate perpetual',
                           volume=q.get('buy60',0)+q.get('sell60',0) if 'buy60' in q else None,
                           cvd=q.get('cvd'),oi=q.get('oi'),rsi=f.get('rsi'),atr=f.get('atr'),bos=f.get('bos'))
    for asset,key in [('DXY','DXY'),('EUR/USD','EURUSD'),('GBP/USD','GBPUSD'),('BRENT','BRENT'),
                      ('WTI','WTI'),('S&P 500','SPX'),('NASDAQ','NASDAQ'),('VIX','VIX'),('ABD 10Y','US10Y')]:
        v=d.get('TradingView',{}).get(key)
        if v and 0<=now-v[0]<60:
            result[asset]=dict(price=v[1],t=v[0],rsi=v[2],source=v[3])
    for row in rows:
        if row['symbol'] not in ('SOL_USDT','XRP_USDT','ADA_USDT'):continue
        x=row['micro']
        if not row.get('contract') or not 0<=now-x.get('book_ticker',0)<15:continue
        result['Altcoin']=dict(price=(x['bid']+x['ask'])/2,t=x['book_ticker'],source=row['symbol']+' Gate vekil')
        break
    return result


def reaction(base,current):
    result={}
    for k,b in base.items():
        a=current.get(k)
        if not a or a['source']!=b['source'] or a['t']<=b['t'] or not b['price']:continue
        row=dict(pct=100*(a['price']/b['price']-1),source=a['source'],at=a['t'])
        for metric in ('volume','rsi','atr','oi','cvd','bos'):
            if a.get(metric) is not None and b.get(metric) is not None:
                row[metric]=a[metric]-b[metric]
        row['technical']=a.get('bos') if a.get('bos') and a['bos']*row['pct']>0 else None
        result[k]=row
    return result


def clock(t):
    return datetime.fromtimestamp(t,timezone.utc).strftime('%d.%m %H:%M') if t else 'bilinmiyor'


def caption(e,minutes=0):
    cause,counter,_=CHANNELS[e['channel']]
    lines=['🚨 '+('Güncelleme · ' if minutes or e['revision']>1 else '')+e['label']+' · '+e['subject'].split()[0].upper(),
           '🌍 '+cause,'🕒 UTC · Olay '+clock(e['occurred'])+' / Yayın '+clock(e['published'])]
    lines.insert(1, '🏛 Resmî açıklama' if e.get('official') else '🌐 Birden fazla yayın · resmî teyit yok')
    if e.get('upgrade'):lines.insert(1,'🔔 '+e['upgrade'])
    if not e.get('occurred'):lines.append('⏱ Ölçüm başlangıcı yayın zamanı')
    for sign,icon in [('+','🟢'),('-','🔴')]:
        names=[k for k,v in e['impact'].items() if v['direction']==sign]
        if names:lines.append(icon+' Olası '+('artış ' if sign=='+' else 'düşüş ')+', '.join(names))
    lines.append('⚠️ '+counter)
    changes=e['observations'].get(str(minutes),{})
    moves=sorted(changes.items(),key=lambda pair:-abs(pair[1]['pct']))[:3]
    lines.append(f'📈 {minutes} dk · '+', '.join(f"{k} {v['pct']:+.2f}%" for k,v in moves) if moves else '📈 Karşılaştırılabilir fiyat yok')
    lines.append('🎯 Yapı teyidi · '+(', '.join(k for k,v in moves if v['technical']) or 'yok')+' · İşlem sinyali değildir')
    for src,item in sorted(e['sources'].items(), key=lambda pair:pair[0] in ('BBC','AA','CoinDesk','Cointelegraph'))[:2]:
        link='🔗 '+src+' '+item['url']
        if len('\n'.join(lines))+len(link)<980:lines.append(link)
    return '\n'.join(lines)


def track(e,now,quotes):
    start=e['occurred'] or e['published']
    for n in TIMES:
        key=str(n)
        if key in e['observations'] or now<start+n*60:continue
        sample={k:v for k,v in quotes.items() if abs(v['t']-(start+n*60))<=30}
        changes=reaction(e['base'],sample)
        e['observations'][key]=changes
        for asset,v in changes.items():
            e['impact'][asset].update(reliability=v['source'],technical=v['technical'])
        strong=[(k,v['pct']) for k,v in changes.items() if abs(v['pct'])>=.8 and v['technical']]
        for k,pct in strong:
            last=e.setdefault('notified',{}).get(k,0)
            if abs(pct-last)>=.8:
                e['notified'][k]=pct
                return n
    return 0


def render(e,n,chart):
    from PIL import Image,ImageDraw,ImageFont
    from io import BytesIO
    import textwrap
    im=Image.new('RGB',(1080,1800),'#091321')
    draw=ImageDraw.Draw(im)
    y=42
    for i,line in enumerate(caption(e,n).splitlines()):
        if line.startswith('🔗'):continue
        color={'🟢':'#54eac2','🔴':'#ff8496','⚠':'#ffc475','🚨':'#83c8ff'}.get(line[0],'#e6effe')
        try:font=ImageFont.truetype('DejaVuSans-Bold.ttf' if not i else 'DejaVuSans.ttf',40 if not i else 34)
        except OSError:font=ImageFont.load_default(size=40 if not i else 34)
        for block in textwrap.wrap(line.split(' ',1)[-1],36 if not i else 46):
            draw.text((44,y),block,font=font,fill=color)
            y+=53
        y+=15
    if chart:
        im.paste(chart,(40,y))
        y+=chart.height
    buf=BytesIO()
    im.crop((0,0,1080,min(1800,y+40))).save(buf,'PNG',compress_level=2)
    return buf.getvalue()


def enqueue(e,n,d,now):
    import atlas_research
    from PIL import Image
    from io import BytesIO
    uid='verified-news/global/'+e['id']+f"/{e['revision']}/{n}"
    path=ROOT/('chart_'+hashlib.sha256(uid.encode()).hexdigest()[:20]+'.png')
    chart=None
    for s in ('BTC_USDT','ETH_USDT','XAU_USDT','XAG_USDT'):
        f=d.get('GateREST',{}).get(s+'5',{})
        if not 0<=now-f.get('t',0)<300 or not f.get('candles'):continue
        try:
            chart=Image.open(BytesIO(atlas_research.png(dict(symbol=s,frames={'5m':f},chart=f['candles']))))
            chart.thumbnail((1000,580))
            break
        except (ValueError,KeyError,TypeError,OSError):continue
    try:
        path.write_bytes(render(e,n,chart))
        filename=path.name
    except (ValueError,OSError):filename=None
    outbox[uid]=dict(text=caption(e,n),photo=filename,created=now)


def drain(put,now):
    for uid,item in outbox.copy().items():
        if 0<=now-item['created']<300:
            put(uid,item['text'],item['photo'],priority=0)
        elif item['photo']:
            (ROOT/Path(item['photo']).name).unlink(missing_ok=True)
        outbox.pop(uid,None)


def schedule(source,now,headers,job):
    old=health.get(source,{})
    try:
        articles=job.result()
        health[source]=dict(ok=now,count=len(articles))
        return articles,now+(120 if source not in ('BBC','AA','FED','Pentagon','WhiteHouse') else 90)
    except Exception as exc:
        code=getattr(exc,'code',None)
        if code==304 and old.get('ok'):
            health[source]=dict(ok=now,count=old.get('count',0))
            return [],now+120
        retry=(getattr(exc,'headers',None) or {}).get('Retry-After','')
        delay=max(300,min(3600,2*old.get('delay',150)))
        if retry:
            try:delay=max(delay,int(retry) if retry.isdecimal() else feeds.stamp(retry)-now)
            except (TypeError,ValueError):pass
        health[source]=dict(error=code or type(exc).__name__,delay=delay,last=old.get('ok') or old.get('last'))
        return [],now+delay


def worker(status):
    import atlas_radar as radar
    import atlas_discovery as discovery
    import atlas_telegram as tg
    from collections import deque
    global active
    path=ROOT/'global_news.json'
    try:
        saved=json.loads(path.read_bytes())
        events=saved['events']
        catalyst.events.update(saved.get('catalysts',{}))
        outbox.update(saved.get('pending',{}))
    except (OSError,ValueError,KeyError):events={}
    samples=deque(maxlen=110)
    due=dict.fromkeys((*feeds.FEEDS,'OKX'),0)
    headers={k:{} for k in due}
    running={}
    with ThreadPoolExecutor(2) as pool:
        while True:
            now=time.time()
            d=tg.snapshot(now) or {}
            quotes=prices(d,now,radar.latest.get('rows',[]))
            samples.append((now,quotes))
            articles=[]
            for src,job in list(running.items()):
                if not job.done():continue
                del running[src]
                rows,due[src]=schedule(src,now,headers[src],job)
                articles.extend(rows)
            for src in sorted(due,key=due.get):
                if len(running)>=2:break
                if due[src]<=now and src not in running:
                    running[src]=pool.submit(catalyst.fetch_okx,headers[src]) if src=='OKX' else pool.submit(feeds.fetch,src,headers[src])
            for k,src in [('listings','Gate'),('news:BTC','BTC'),('news:ETH','ETH'),('news:ICP','ICP')]:
                for z in discovery.cache.get(k,[])[:25]:
                    try:articles.append(dict(source=src,title=z['title'],url=z['url'],published=feeds.stamp(z.get('release') or z['updated'])))
                    except (KeyError,ValueError,TypeError):continue
            events={k:e for k,e in events.items() if 0<=now-e['published']<86400}
            stamp,universe=radar.universe
            dirty=catalyst.ingest(articles,universe,now) if 0<=now-stamp<150 else False
            status['catalystNews']=dict(active=len(catalyst.focus(now)),checked=now)
            for item in articles:
                try:e=ingest(events,item,now)
                except (ValueError,TypeError,KeyError):continue
                if not e:continue
                start=e['occurred'] or e['published']
                if 'base' not in e:
                    e['base']=next((q for t,q in reversed(samples) if 0<=start-t<=60),{})
                    e['impact']=impacts(e['channel'])
                if tg.enabled():enqueue(e,0,d,now)
                dirty=True
            live=[e for e in events.values() if e['confirmed'] and 0<=now-e['published']<=3700]
            focus={}
            for e in live:
                names=['BTC','ETH','SOL']
                if e['channel'] not in ('adoption','crypto'):names.extend(('XAU','XAG'))
                if e['channel']=='crypto':names.append(e['subject'].upper())
                for asset in names:
                    symbol=asset+'_USDT'
                    focus[symbol]=max(focus.get(symbol,0),e['published'])
            active=focus
            for e in live:
                before=len(e['observations'])
                n=track(e,now,quotes)
                if n and tg.enabled():enqueue(e,n,d,now)
                dirty |= before!=len(e['observations'])
            status['globalNews']=dict(sources=health.copy(),active=len(live),checked=now)
            if dirty or not path.exists() or now-path.stat().st_mtime>=60:
                storage.atomic(path,dict(events=events,catalysts=catalyst.events.copy(),pending=outbox.copy(),utc=now))
            time.sleep(3)
