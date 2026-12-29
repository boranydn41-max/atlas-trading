"""Independent public-market observations for the private listing radar."""
import json
import math
import re
import time
from urllib.request import Request, build_opener

BINANCE = 'https://www.binance.com/bapi/composite/v1/public/cms/article/list/query?type=1&catalogId=48&pageNo=1&pageSize=10'
WINDOW = 12 * 3600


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


def detect(rows, now, since):
    bars = {int(r['t']): r for r in rows}
    minute = int(now // 60) * 60
    for t in (minute, minute - 60):
        if t + 60 <= since or since > now or any(t-i*60 not in bars for i in range(21)):
            continue
        bar = bars[t]
        opening, close = float(bar['o']), float(bar['c'])
        volumes = [float(bars[t-i*60]['v']) for i in range(21)]
        if not all(math.isfinite(x) and x >= 0 for x in [opening, close, *volumes]):
            continue
        mean = sum(volumes[1:]) / 20
        if not opening or not mean:
            continue
        change = 100 * (close / opening - 1)
        ratio = volumes[0] / mean
        if change >= 2 and ratio >= 2:
            return t, close, change, ratio, t == minute


def targets(box, events, now, active):
    result = {}
    with box.db() as db:
        records = db.execute('SELECT payload FROM listings WHERE ts BETWEEN ? AND ?', (now-WINDOW, now))
        for raw, in records:
            e = json.loads(raw)
            if e.get('kind') == 'listing':
                for asset in e['symbols']:
                    symbol = asset + '_USDT'
                    if symbol in active and e['revised'] > result.get(symbol, (0,))[0]:
                        result[symbol] = (e['revised'], e['source'], e['url'])
    for e in list(events.values()):
        symbol = e['symbol']
        if (symbol in active and 0 <= now-e['published'] <= WINDOW
                and e['published'] > result.get(symbol, (0,))[0]):
            result[symbol] = (e['published'], e['source'], e['url'])
    return result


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
            if prior and prior[0] >= since and now-prior[0] < 900:
                continue
            hit = detect(fetch(symbol), now, since)
            if not hit:
                continue
            t, price, change, ratio, live = hit
            state = 'açık mum' if live else 'kapanmış mum'
            note = 'Sembol eşleşmesi, nedensellik ve token kimliği teyitsiz. ' if since else ''
            header = (f'⚡ {symbol} · Gate 1 dk · {state}\n'
                      f'{price:.8g} USDT · +%{change:.2f} · Hacim {ratio:.2f}× (önceki 20 dk)\n')
            detail = f'{source} · {url}\n{note}' if since else 'Fiyat ve hacim alarmı. Kayıtlı duyuru eşleşmesi yok.\n'
            receipt = send(header + detail + 'İşlem sinyali değildir.')
            with box.db() as db:
                db.execute('INSERT OR REPLACE INTO movement VALUES (?,?)', (symbol, now))
            if not since and jobs is not None and receipt:
                from queue import Full
                try:
                    jobs.put_nowait((symbol, receipt['message_id'], header))
                except Full:
                    print('ATLAS movement research queue full', symbol, flush=True)
            print('ATLAS movement sent', symbol, t, flush=True)
        except Exception as exc:
            print('ATLAS movement failed', symbol, type(exc).__name__, flush=True)


def movers(previous, current, now, candidates):
    stamp, prices = current
    old, baseline = previous
    if 0 <= now-stamp < 45 and 5 <= stamp-old <= 60:
        for symbol, price in prices.items():
            try:
                base = float(baseline.get(symbol))
                if base > 0 and float(price) / base >= 1.015:
                    candidates[symbol] = stamp
            except (TypeError, ValueError):
                continue
    return {s:t for s,t in candidates.items() if 0 <= now-t < 90}


def worker(box, stop, token, chat):
    import atlas_catalyst, atlas_radar, atlas_telegram, market
    with box.db() as db:
        db.execute('CREATE TABLE IF NOT EXISTS movement(symbol TEXT PRIMARY KEY, ts INTEGER)')
    last = {}
    previous, candidates = (0, {}), {}

    def fetch(symbol):
        return market.get(f'candlesticks?contract={symbol}&interval=1m&limit=22')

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
                current = atlas_radar.movement_quotes
                candidates = movers(previous, current, now, candidates)
                previous = current
                for symbol in candidates.keys() & active:
                    watches.setdefault(symbol, (0, 'Hızlı hareket', ''))
                for symbol in sorted(watches, key=lambda s: last.get(s, 0))[:10]:
                    if stop.is_set():
                        return
                    if time.time()-last.get(symbol, 0) < 10:
                        continue
                    last[symbol] = time.time()
                    scan(box, {symbol: watches[symbol]}, fetch, send, last[symbol], jobs)
                    stop.wait(.25)
        except Exception as exc:
            print('ATLAS movement worker', type(exc).__name__, flush=True)
        stop.wait(2)
