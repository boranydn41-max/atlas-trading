"""Independent public-market observations for the private listing radar."""
import json
import math
import re
import time
from urllib.request import Request, build_opener

BINANCE = 'https://www.binance.com/bapi/composite/v1/public/cms/article/list/query?type=1&catalogId=48&pageNo=1&pageSize=10'
WINDOW = 12 * 3600
qualified = {}


def binance(box, stop):
    from atlas_sources import NoRedirect
    from atlas_listing_radar import ingest, error_label
    delay = 30
    last_notice = 0
    while not stop.is_set():
        try:
            with build_opener(NoRedirect).open(Request(BINANCE), timeout=6) as response:
                data = json.loads(response.read(500001))
            if data['code'] != '000000':
                raise ValueError('Binance CMS')
            newest = 0
            for catalog in data['data']['catalogs']:
                if str(catalog['catalogId']) == '48':
                    for row in catalog['articles']:
                        newest = max(newest, int(row['releaseDate']) // 1000)
                        ingest(box, 'Binance', row)
            if not newest:
                raise ValueError('empty listing catalog')
            if time.time()-newest > 86400 and time.time()-last_notice > 1800:
                print('ATLAS Binance CMS latest article age (hours)', int((time.time()-newest)/3600), flush=True)
                last_notice = time.time()
            delay = 30
        except Exception as exc:
            print('ATLAS Binance CMS', error_label(exc), flush=True)
            delay = min(600, delay * 2)
        stop.wait(delay)


def detect(rows, now, since=0):
    """Compare six closed five-minute buckets with the preceding half hour."""
    if since > now:
        return
    end = int(now//60)*60
    bars = {int(r['t']): r for r in rows}
    times = range(end-3600,end,60)
    if any(t not in bars for t in times):
        return
    volumes = [float(bars[t]['v']) for t in times]
    if not all(math.isfinite(v) and v>=0 for v in volumes):
        return
    blocks = [sum(volumes[i:i+5]) for i in range(0,60,5)]
    baseline, recent = sum(blocks[:6]), blocks[6:]
    if not baseline or sum(recent)<1.5*baseline:
        return
    if sum(b>a for a,b in zip(recent,recent[1:]))<4 or sum(recent[3:])<=sum(recent[:3]):
        return
    if max(volumes[30:]) > .35*sum(recent):
        return
    opening = float(bars[end-1800]['o'])
    close = float(bars[end-60]['c'])
    mid = float(bars[end-900]['o'])
    if not all(math.isfinite(x) and x>0 for x in (opening,close,mid)):
        return
    if close < opening*1.01 or close<=mid:
        return
    return end,close,100*(close/opening-1),sum(recent)/baseline


def social_evidence(symbol, now):
    import atlas_social
    return ', '.join(f"{source} {item['previous']}→{item['current']} yazar"
                     for source,item in atlas_social.context(symbol,now).items()
                     if item.get('rising') and 0<=now-item['t']<600)


def positive(e):
    title = e.get('title','')
    if re.search(r'\b(?:terminate\w*|denies|reject\w*|ends?|ending|cancell?\w*|rumou?r\w*|lawsuit|hack\w*|exploit\w*|suspend\w*|delist\w*|postpone\w*|fails?|fake|scam|not|no|may|could)\b|\?',title,re.I):
        return False
    if e.get('source') in ('CoinDesk','Cointelegraph'):
        return bool(re.search(r'\b(?:partners? with|partnership|collaborat\w* with|integration with|strategic investment|funding round|mainnet launch)\b',title,re.I))
    return e.get('kind') in ('listing','Borsa kotasyon duyurusu','Yeni ürün/çift (ilk spot listeleme değil)')


def targets(box, events, now, active):
    result = {}
    excluded = set()
    with box.db() as db:
        records = db.execute('SELECT payload FROM listings WHERE ts BETWEEN ? AND ? ORDER BY ts', (now-WINDOW, now))
        for raw, in records:
            e = json.loads(raw)
            if e.get('kind') in ('warning','delist'):
                excluded.update(a+'_USDT' for a in e['symbols'])
            if positive(e):
                for asset in e['symbols']:
                    symbol = asset + '_USDT'
                    if symbol in active and e['revised'] > result.get(symbol, (0,))[0]:
                        result[symbol] = (e['revised'], e['source']+' · '+e['title'][:180], e['url'])
    for e in list(events.values()):
        symbol = e['symbol']
        if (positive(e) and symbol in active and 0 <= now-e['published'] <= WINDOW
                and e['published'] > result.get(symbol, (0,))[0]):
            result[symbol] = (e['published'], e['source']+' · '+e['title'][:180], e['url'])
    import atlas_social
    for symbol,_ in atlas_social.samples.copy():
        if symbol in active and social_evidence(symbol,now):
            result.setdefault(symbol,(0,'Sosyal ilgi',''))
    return {s:e for s,e in result.items() if s not in excluded}


def research(symbol, now, blocked_until=0):
    import atlas_agent as agent
    ctx = agent.context(symbol, now)
    if not ctx.get('id'):
        return 'Proje kimliği doğrulanamadı. Haber araması yapılmadı.', blocked_until
    name = ctx.get('profile', {}).get('name') or ctx['id'].replace('-', ' ')
    if len(' '.join(re.findall('[A-Za-z0-9]+', name))) < 4:
        return 'Proje adı arama için fazla kısa.', blocked_until
    cached = ctx.get('media') or {}
    if cached.get('ok') and cached.get('items'):
        items = cached['items']
    elif now < blocked_until:
        return 'GDELT erişimi beklemede. Tarama tamamlanamadı.', blocked_until
    else:
        try:
            items = agent.search_media(name, now)
        except Exception as exc:
            if getattr(exc, 'code', None) in (401,403,429):
                blocked_until = now + 300
            return f'{name} · GDELT taraması tamamlanamadı ({type(exc).__name__}{" HTTP "+str(exc.code) if getattr(exc,"code",None) else ""}).', blocked_until
    if not items:
        return f'{name} · GDELT son 24 saat sonuçlarında proje adıyla eşleşen başlık bulunamadı.', blocked_until
    item = items[0]
    return (f"{name} · GDELT haber adayı (son 24 saat)\n{item['title']}\n"
            f"{item['url']}\nFiyat hareketiyle bağlantısı doğrulanmadı."), blocked_until


def enrich(jobs, stop, edit):
    from queue import Empty
    blocked = 0
    while not stop.is_set():
        try:
            symbol, mid, header = jobs.get(timeout=1)
        except Empty:
            continue
        try:
            result, blocked = research(symbol, time.time(), blocked)
            edit(mid, header + result + '\nİşlem sinyali değildir.')
        except Exception as exc:
            print('ATLAS movement research failed', symbol, type(exc).__name__, flush=True)
        stop.wait(6)


def scan(box, watches, fetch, send, now, jobs=None):
    for symbol, (since, source, url) in watches.items():
        if not re.fullmatch('[A-Z0-9]{1,24}_USDT', symbol):
            continue
        try:
            with box.db() as db:
                prior = db.execute('SELECT ts FROM movement WHERE symbol=?', (symbol,)).fetchone()
            if prior and now-prior[0] < 3600:
                continue
            evidence = social_evidence(symbol, now)
            if not since and not evidence:
                continue
            hit = detect(fetch(symbol), now, since)
            if not hit:
                continue
            t, price, change, ratio = hit
            header = (f'📈 {symbol} · Gate · son 30 dk (kapalı mumlar)\n'
                      f'{price:.8g} USDT · +%{change:.2f} · Hacim {ratio:.2f}× (önceki 30 dk)\n'
                      'Hacim 5 dakikalık gruplarda en az 4 kez arttı.\n')
            if evidence:
                header += f'Sosyal ilgi · ardışık iki 15 dk · {evidence}. Duygu yönü bilinmiyor.\n'
            detail = (f'{source}\n{url}\nDuyuru ve hareket arasındaki bağ teyitsiz.\n'
                      if since else 'Kayıtlı olumlu duyuru eşleşmesi yok.\n')
            receipt = send(header + detail + 'İşlem sinyali değildir.')
            with box.db() as db:
                db.execute('INSERT OR REPLACE INTO movement VALUES (?,?)', (symbol, now))
            if not since and jobs is not None and receipt:
                from queue import Full
                try:
                    jobs.put_nowait((symbol, receipt['message_id'], header))
                except Full:
                    print('ATLAS movement research queue full', symbol, flush=True)
            qualified[symbol] = now
            print('ATLAS movement sent', symbol, t, flush=True)
        except Exception as exc:
            print('ATLAS movement failed', symbol, type(exc).__name__, flush=True)


rapid_health = {}
catalyst_health = {}
CORE = {'BTC_USDT','ETH_USDT','XAU_USDT','XAG_USDT'}


def quote_candidates(history, current, now):
    """Nominate symbols from recent broad quotes across several horizons."""
    stamp, after = current
    if not 0 <= now-stamp < 45:
        return []
    scores = {}
    windows = ((20,5,60,1.5),(60,40,85,1.6),
               (300,270,330,4.0),(900,860,940,8.0))
    for target, minimum, maximum, threshold in windows:
        options = [(t,p) for t,p in history if minimum <= stamp-t <= maximum]
        if not options:
            continue
        _, before = min(options,key=lambda item:abs(stamp-item[0]-target))
        for symbol, raw in after.items():
            try:
                base, price = float(before.get(symbol)), float(raw)
                if not all(math.isfinite(x) and x>0 for x in (base,price)):
                    continue
                score = abs(100*(price/base-1))/threshold
                if score >= 1:
                    scores[symbol] = max(scores.get(symbol,0),score)
            except (TypeError,ValueError,OverflowError):
                continue
    return sorted(scores.items(),key=lambda x:(-x[1],x[0]))


def rapid_detect(rows, now, thresholds=((1,2),(5,5),(15,10))):
    """Compare closed 1m/5m/15m returns with preceding 20m average volume."""
    end = int((now-3)//60)*60
    try:
        bars = {int(r['t']):r for r in rows}
        if len(bars)!=len(rows):
            return None
        for n,threshold in thresholds:
            ts = list(range(end-(20+n)*60,end,60))
            if any(t not in bars for t in ts):
                continue
            vols = [float(bars[t]['v']) for t in ts]
            opening = float(bars[ts[20]]['o'])
            close = float(bars[ts[-1]]['c'])
            if not all(math.isfinite(v) and v>=0 for v in vols) or not all(
                    math.isfinite(x) and x>0 for x in (opening,close)):
                continue
            baseline = sum(vols[:20])/20
            if not baseline:
                continue
            ratio = sum(vols[20:])/n/baseline
            change = 100*(close/opening-1)
            if abs(change)>=threshold and ratio>=2:
                return end,n,close,change,ratio
    except (KeyError,ValueError,TypeError,OverflowError):
        return None


def rapid_context(symbol,box,now,identity=None):
    """Evidence first: exchange notices, cached project news, then budgeted search."""
    import atlas_agent, atlas_catalyst, atlas_discovery, atlas_tavily
    official=[]
    asset=symbol.removesuffix('_USDT')
    with box.db() as db:
        for raw, in db.execute('SELECT payload FROM listings WHERE ts BETWEEN ? AND ? ORDER BY ts DESC LIMIT 100',(now-86400,now)):
            e=json.loads(raw)
            if asset in e.get('symbols',[]):
                official.append((e['source'],e['title'],e['url'],e['revised']))
    for e in atlas_discovery.candidate_news(symbol,now)+atlas_catalyst.context(symbol,now):
        official.append((e['source'],e['title'],e['url'],e['published']))
    seen=set()
    lines=[]
    for source,title,url,ts in sorted(official,key=lambda x:x[3],reverse=True):
        if url in seen or not 0<=now-ts<86400 or not atlas_agent.safeurl(url):continue
        seen.add(url)
        lines.append(f"{source} · {time.strftime('%d.%m %H:%M',time.gmtime(ts+10800))} TSİ\n{title[:180]}\n{url}")
        if len(lines)>=2:break
    if lines:
        return 'Haber eşleşmeleri (nedensellik teyitsiz):\n'+'\n'.join(lines)
    ctx=atlas_agent.context(symbol,now) or identity or {}
    if not ctx.get('id'):
        return 'Haber: Borsa kayıtlarında eşleşme yok; token kimliği henüz doğrulanamadı.'
    web=ctx.get('web') or {}
    if not web.get('ok') and atlas_tavily.enabled():
        web=atlas_tavily.research(symbol,ctx,'auto') or {}
    items=web.get('items',[]) if web.get('ok') else []
    for item in items[:2]:
        if atlas_agent.safeurl(item.get('url')):
            lines.append(f"{item['title'][:180]}\n{item['url']}\nYayın: {item.get('publication_date') or 'doğrulanmadı'}")
    if lines:
        return 'Web haber adayları (olay zamanı ve fiyat etkisi teyitsiz):\n'+'\n'.join(lines)
    if ctx.get('identityQuality'):
        name=ctx['profile']['name']
        try:
            matches=atlas_agent.search_media(name,now)
        except Exception as exc:
            from atlas_listing_radar import error_label
            return f'Haber: {name} ({ctx["identityQuality"]}); arama başarısız ({error_label(exc)}).'
        if matches:
            return f'{name} · {ctx["identityQuality"]}\nHaber adayı: {matches[0]["title"]}\n{matches[0]["url"]}\nOlay zamanı ve nedensellik teyitsiz.'
        return f'{name} · {ctx["identityQuality"]}\nSon 24 saat taramasında eşleşen haber adayı bulunamadı.'
    result,_=research(symbol,now)
    return 'Haber araştırması: '+result


def rapid_technical(symbol,now):
    import atlas_radar as radar
    import atlas_outlook, atlas_quality
    lines=['Teknik görünüm · Gate vadeli · kapanmış mumlar']
    valid={}
    for n in (15,60,240):
        label=atlas_outlook.LABEL[n]
        try:
            f,source=atlas_quality.frame(symbol,n,time.time())
            if not atlas_outlook.valid(f,n,time.time()):raise ValueError('stale')
            direction={1:'↑',-1:'↓',0:'yatay'}.get(f['trend'],'?')
            lines.append(f"{label} {direction} · RSI {f['rsi']:.1f} · D {f['support']:.7g} / R {f['resistance']:.7g}"+(' · '+source if source!='Gate native' else ''))
            if n==15:
                if f.get('bb'):
                    lines.append('15 dk BB '+'–'.join(f'{x:.7g}' for x in f['bb']))
                if f.get('fib'):
                    lines.append('15 dk Fib aralık seviyeleri: '+ ' / '.join(f'{x:.7g}' for x in f['fib']))
                if f.get('bos') or f.get('choch'):
                    lines.append('15 dk yapı kırılımı '+('↑' if (f.get('choch') or f['bos'])>0 else '↓'))
            valid[n]=f
        except Exception as exc:
            lines.append(label+' · veri alınamadı ('+radar.layers.failure(exc)+')')
    if 60 in valid and 240 in valid:
        a,b=valid[60]['trend'],valid[240]['trend']
        lines.append('Üst vadeler '+('alım yönlü.' if a==b==1 else 'satış yönlü.' if a==b==-1 else 'karışık; ortak yön yok.'))
    if 15 in valid:
        f=valid[15]
        lines.append(f"15 dk izlenecek koşullar: {f['resistance']:.7g} üstü kapanış ve geri test; {f['support']:.7g} altı kapanış ve başarısız geri test. Teyit gelmeden yön kesin değil.")
    else:
        lines.append('15 dk giriş teyidi yok; eksik veriyle işlem bölgesi verilmedi.')
    return '\n'.join(lines)


def rapid_enrich(jobs,stop,deliver,box):
    from queue import Empty
    from atlas_listing_radar import error_label
    while not stop.is_set():
        try:symbol,mid,header=jobs.get(timeout=1)
        except Empty:continue
        rapid_health['researchState']='running'
        rapid_health['researchSymbol']=symbol
        try:
            technical=rapid_technical(symbol,time.time())
            try:news=rapid_context(symbol,box,time.time())
            except Exception as exc:news='Haber araştırması tamamlanamadı ('+error_label(exc)+').'
            deliver(mid,'🔎 '+symbol+' · Hareket araştırması\n'+technical+'\n\n'+news+'\n\nİşlem sinyali değildir.')
            rapid_health.update(researchState='delivered',lastResearch=time.time())
            rapid_health.pop('researchError',None)
        except Exception as exc:
            rapid_health.update(researchState='error',researchError=error_label(exc))
            print('ATLAS rapid enrichment failed',symbol,error_label(exc),flush=True)
        finally:jobs.task_done()
        stop.wait(6)


def rapid_scan(box,symbol,fetch,send,now,jobs=None):
    """Independent observational alert, never sets qualified or authorizes entry."""
    if not re.fullmatch('[A-Z0-9]{1,24}_USDT',symbol):
        return
    with box.db() as db:
        prior=db.execute('SELECT ts FROM rapid_movement WHERE symbol=?',(symbol,)).fetchone()
    if prior and now-prior[0]<900:
        return
    rows=fetch(symbol)
    hit=rapid_detect(rows,now)
    if not hit:
        return
    _,n,price,change,ratio=hit
    header=(f'⚡ ERKEN HAREKET · {symbol} · Gate {n} dk (kapalı mum)\n'
            f'{price:.8g} USDT · %{change:+.2f} · Göreceli hacim {ratio:.2f}×\n'+
            ('Haber ve çoklu zaman dilimi araştırması başlatılıyor.\n' if jobs is not None else 'Haber teyidi yapılmadı.\n'))
    receipt=send(header+'İşlem sinyali değildir.')
    if not isinstance(receipt,dict) or type(receipt.get('message_id'))!=int or receipt['message_id']<=0:
        raise RuntimeError('Telegram receipt missing')
    with box.db() as db:
        db.execute('INSERT OR REPLACE INTO rapid_movement VALUES (?,?)',(symbol,now))
    rapid_health['lastDelivery']=now
    rapid_health['delivered']=rapid_health.get('delivered',0)+1
    if jobs is not None:
        from queue import Full
        try:jobs.put_nowait((symbol,receipt['message_id'],header))
        except Full:
            rapid_health.update(researchState='queue full',researchSymbol=symbol)
            print('ATLAS rapid research queue full',symbol,flush=True)


def catalyst_scan(box,events,active,send,now):
    """Send fresh mapped media catalysts independently of price or LLM gates."""
    delivered=0
    for e in sorted(list(events.values()),key=lambda e:e.get('published',0),reverse=True):
        if delivered>=3:
            break
        if (e.get('symbol') not in active or e.get('source') not in ('CoinDesk','Cointelegraph')
                or not 0<=now-e.get('published',0)<=900 or not e.get('id')):
            continue
        from atlas_catalyst import trusted
        if not trusted(e):
            continue
        with box.db() as db:
            prior=db.execute('SELECT 1 FROM catalyst_notice WHERE id=?',(e['id'],)).fetchone()
        if prior:continue
        title=str(e.get('title',''))[:240]
        receipt=send(f"📰 HABER ADAYI · {e['symbol']}\n{e['source']} · {title}\n{e['url']}\n"
             "Basın haberi; token eşleşmesi ve fiyat etkisi kesin değil. İşlem sinyali değildir.")
        if not isinstance(receipt,dict) or type(receipt.get('message_id'))!=int or receipt['message_id']<=0:
            raise RuntimeError('Telegram receipt missing')
        with box.db() as db:
            db.execute('INSERT OR IGNORE INTO catalyst_notice VALUES (?,?)',(e['id'],now))
        delivered+=1
        catalyst_health['lastDelivery']=now
        catalyst_health['delivered']=catalyst_health.get('delivered',0)+1


def selected_scan(box,symbol,fetch,send,now,market_row,classes,has_catalyst=False):
    """Research first, send one material observation, with persistent hourly limits."""
    import atlas_quality as quality
    import atlas_agent
    if not re.fullmatch('[A-Z0-9]{1,24}_USDT',symbol):
        return
    ctx=atlas_agent.context(symbol,now)
    if not quality.crypto_contract(symbol,classes,spot=bool(market_row.get('spot')),mapped=bool(ctx.get('id'))):
        rapid_health['filteredAsset']=rapid_health.get('filteredAsset',0)+1
        return
    if not quality.liquid(market_row.get('future',{})):
        rapid_health['filteredLiquidity']=rapid_health.get('filteredLiquidity',0)+1
        return
    with box.db() as db:
        prior=db.execute('SELECT ts FROM rapid_movement WHERE symbol=?',(symbol,)).fetchone()
        recent=db.execute('SELECT COUNT(*) FROM rapid_movement WHERE ts>?',(now-3600,)).fetchone()[0]
    if (prior and now-prior[0]<3600) or recent>=4:
        return
    rows=fetch(symbol)
    hits=[rapid_detect(rows,now,thresholds=(spec,)) for spec in quality.thresholds(has_catalyst)]
    hits=[hit for hit in hits if quality.meaningful(hit,has_catalyst)]
    if not hits:
        rapid_health['filteredSmall']=rapid_health.get('filteredSmall',0)+1
        return
    _,n,price,change,ratio=max(hits,key=lambda h:abs(h[3]))
    if not ctx.get('id') and market_row.get('spot'):
        try:ctx=quality.gate_identity(symbol)
        except Exception:ctx={}
    name=(ctx.get('profile') or {}).get('name') or ''
    technical=rapid_technical(symbol,time.time())
    try:news=rapid_context(symbol,box,time.time(),ctx)
    except Exception as exc:
        from atlas_listing_radar import error_label
        news='Haber araştırması başarısız ('+error_label(exc)+').'
    if time.time()-now>120:
        rapid_health['researchState']='expired before delivery'
        return
    side='YÜKSELİŞ' if change>0 else 'SERT DÜŞÜŞ'
    text=(f"🔎 {side} RADARI · {symbol}"+(f" · {name}" if name else '')+
          f"\n{n} dk kapanmış hareket %{change:+.2f} · {price:.8g} USDT · hacim {ratio:.2f}×"+
          f"\n24s vadeli hacim {float(market_row['future']['volume']):,.0f} USDT"+
          '\n\n'+technical+'\n\n'+news+
          '\n\nAraştırma bildirimi; işlem sinyali değildir.')
    receipt=send(text)
    if not isinstance(receipt,dict) or type(receipt.get('message_id'))!=int or receipt['message_id']<=0:
        raise RuntimeError('Telegram receipt missing')
    with box.db() as db:
        db.execute('INSERT OR REPLACE INTO rapid_movement VALUES (?,?)',(symbol,now))
    rapid_health.update(lastDelivery=time.time(),researchState='delivered',lastResearch=time.time())
    rapid_health['delivered']=rapid_health.get('delivered',0)+1


def rapid_worker(box, stop, token, chat):
    """Bounded independent rapid scanner. No dependency on the 30m signal gate."""
    from collections import deque
    from queue import Queue
    from threading import Thread
    import atlas_catalyst, atlas_radar, atlas_telegram, market
    from atlas_listing_radar import error_label
    with box.db() as db:
        db.execute('CREATE TABLE IF NOT EXISTS rapid_movement(symbol TEXT PRIMARY KEY, ts INTEGER)')
    history=deque(maxlen=120)
    candidates={}
    last={}
    attempts=deque()
    last_stamp=0
    paused_until=0
    jobs=Queue(maxsize=20)

    def fetch(symbol):
        return market.get(f'candlesticks?contract={symbol}&interval=1m&limit=42',decimal=True)

    def send(text):
        return atlas_telegram.api(token,'sendMessage',chat_id=chat,text=text,disable_web_page_preview=True)

    def deliver(mid,text):
        return atlas_telegram.api(token,'sendMessage',chat_id=chat,text=text,reply_parameters={'message_id':mid,'allow_sending_without_reply':True},disable_web_page_preview=True)

    # Production now sends the single completed research message via selected_scan.
    while not stop.is_set():
        now=time.time()
        try:
            checked,active=atlas_radar.contract_index
            current=atlas_radar.movement_quotes
            stamp,quotes=current
            rapid_health.update(checked=now,quoteAge=round(now-stamp,1) if stamp else None,
                                active=len(active),queued=len(candidates))
            if not (active and 0<=now-checked<120):
                rapid_health['state']='contract index stale'
                stop.wait(3)
                continue
            if not (quotes and 0<=now-stamp<45):
                rapid_health['state']='quotes stale'
                stop.wait(3)
                continue
            if stamp!=last_stamp:
                for symbol,score in quote_candidates(history,current,now):
                    if symbol in active and symbol not in CORE:
                        candidates[symbol]=(now,score)
                history.append(current)
                last_stamp=stamp
            # News candidates get watched even before their first rapid quote change.
            event_targets=targets(box,atlas_catalyst.events,now,active)
            for symbol,(published,_,_) in event_targets.items():
                if symbol not in CORE and published and 0<=now-published<900:
                    candidates.setdefault(symbol,(now,1))
            candidates={s:v for s,v in candidates.items() if s in active and 0<=now-v[0]<180}
            last={s:t for s,t in last.items() if now-t<3600}
            while attempts and now-attempts[0]>=60: attempts.popleft()
            rapid_health.update(state='rate backoff' if now<paused_until else 'watching',
                                queued=len(candidates),attempts60s=len(attempts),
                                historySeconds=round(stamp-history[0][0]) if history else 0)
            if now>=paused_until:
                due=sorted((s for s in candidates if now-last.get(s,0)>=35),
                           key=lambda s:(last.get(s,0),-candidates[s][1],s))
                for symbol in due[:min(2,max(0,10-len(attempts)))]:
                    if stop.is_set(): return
                    tick=time.time()
                    last[symbol]=tick
                    attempts.append(tick)
                    rapid_health['lastAttempt']=tick
                    try:
                        ut,pool=atlas_radar.universe
                        ct,classes=atlas_radar.contract_types
                        if not (0<=tick-ut<120 and 0<=tick-ct<120):
                            rapid_health['state']='market metadata stale'
                            continue
                        selected_scan(box,symbol,fetch,send,tick,pool.get(symbol,{}),classes,
                                      bool(event_targets.get(symbol,(0,))[0]))
                        rapid_health['lastCheckOK']=time.time()
                        rapid_health.pop('error',None)
                    except Exception as exc:
                        rapid_health['error']=error_label(exc)
                        retry=getattr(exc,'retry_after',None)
                        if retry or getattr(exc,'code',None)==429:
                            paused_until=time.time()+max(60,float(retry or 60))
                            break
                        print('ATLAS rapid scan',symbol,error_label(exc),flush=True)
        except Exception as exc:
            rapid_health['error']=error_label(exc)
            rapid_health['state']='worker error'
            print('ATLAS rapid worker',error_label(exc),flush=True)
        stop.wait(3)


def catalyst_worker(box,stop,token,chat):
    import atlas_catalyst, atlas_radar, atlas_telegram
    from atlas_listing_radar import error_label
    with box.db() as db:
        db.execute('CREATE TABLE IF NOT EXISTS catalyst_notice(id TEXT PRIMARY KEY, ts INTEGER)')
    def send(text):
        return atlas_telegram.api(token,'sendMessage',chat_id=chat,text=text,disable_web_page_preview=True)
    while not stop.is_set():
        delay=15
        try:
            now=time.time()
            checked,active=atlas_radar.contract_index
            catalyst_health.update(checked=now,active=len(active),state='watching' if 0<=now-checked<120 else 'contract index stale')
            if active and 0<=now-checked<120:
                with box.db() as db:
                    db.execute('DELETE FROM catalyst_notice WHERE ts<?',(now-86400,))
                catalyst_scan(box,atlas_catalyst.events,active,send,now)
                catalyst_health.pop('error',None)
        except Exception as exc:
            catalyst_health['error']=error_label(exc)
            delay=max(30,min(600,getattr(exc,'retry_after',30) or 30))
        stop.wait(delay)


def worker(box, stop, token, chat):
    import atlas_catalyst, atlas_radar, atlas_telegram, market
    with box.db() as db:
        db.execute('CREATE TABLE IF NOT EXISTS movement(symbol TEXT PRIMARY KEY, ts INTEGER)')
    last = {}

    def fetch(symbol):
        return market.get(f'candlesticks?contract={symbol}&interval=1m&limit=62')

    def send(text):
        return atlas_telegram.api(token, 'sendMessage', chat_id=chat, text=text, disable_web_page_preview=True)

    def edit(mid, text):
        atlas_telegram.api(token, 'editMessageText', chat_id=chat, message_id=mid,
                           text=text, disable_web_page_preview=True)

    from queue import Queue
    from threading import Thread
    jobs = Queue(maxsize=20)
    Thread(target=enrich, args=(jobs, stop, edit), daemon=True).start()
    while not stop.is_set():
        try:
            now = time.time()
            checked, active = atlas_radar.contract_index
            if 0 <= now-checked < 120 and active:
                watches = targets(box, atlas_catalyst.events, now, active)
                for asset in ('BTC','ETH','XAU','XAG'):
                    watches.pop(asset+'_USDT', None)
                for symbol in sorted(watches, key=lambda s: last.get(s, 0))[:10]:
                    if stop.is_set():
                        return
                    if int(time.time()//60) == int(last.get(symbol,0)//60):
                        continue
                    last[symbol] = time.time()
                    scan(box, {symbol: watches[symbol]}, fetch, send, last[symbol], jobs)
                    stop.wait(.25)
        except Exception as exc:
            print('ATLAS movement worker', type(exc).__name__, flush=True)
        stop.wait(2)
