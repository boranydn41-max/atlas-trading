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
            return f'{name} · GDELT taraması tamamlanamadı.', blocked_until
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
