"""Opt-in, read-only exchange listing alerts. No LLM or order endpoints."""
import base64, hashlib, hmac, json, os, re, sqlite3, threading, time, uuid
from contextlib import contextmanager
from datetime import datetime, timezone, timedelta
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import Request, build_opener
from urllib.error import HTTPError

KST = timezone(timedelta(hours=9))
TR = timezone(timedelta(hours=3))
MAX_AGE = 900
# Canonical HTTPS redirect destination verified from the live Northflank worker.
BITHUMB_URL = 'https://feed-api.bithumb.com:443/v1/notices?count=20'
UPBIT_URL = 'wss://api.upbit.com/websocket/v1/private'
BYBIT_URL = 'https://api.bybit.com/v5/announcements/index?locale=en-US&limit=20'
OKX_URL = 'https://www.okx.com/api/v5/support/announcements'


def stamp(value):
    dt = datetime.fromisoformat(value.replace('Z', '+00:00'))
    return int((dt if dt.tzinfo else dt.replace(tzinfo=KST)).timestamp())


def trusted(source, url):
    if source == 'Binance':
        return bool(re.fullmatch(r'https://www\.binance\.com/en/support/announcement/detail/[a-f0-9]{32}', url or ''))
    try:
        u = urlsplit(url)
        hosts = {'Upbit': {'upbit.com', 'www.upbit.com'}, 'Bithumb': {'feed.bithumb.com'}, 'Bybit': {'announcements.bybit.com'}, 'OKX': {'www.okx.com','okx.com'}, 'Gate': {'www.gate.com'}}
        return (u.scheme == 'https' and u.hostname in hosts[source] and not u.username
                and u.port in (None, 443) and len(url) <= 400
                and not any(c.isspace() for c in url)
                and (u.path == '/service_center/notice' if source == 'Upbit' else u.path.startswith('/notice/') if source == 'Bithumb' else u.path.startswith('/en-US/article/') if source == 'Bybit' else u.path.startswith('/help/') if source == 'OKX' else bool(re.fullmatch(r'/announcements/article/\d+',u.path))))
    except (ValueError, TypeError, KeyError):
        return False


def opening_time(body, revised):
    """Only explicit Korean trading-start lines with date and clock; never guess from publish time."""
    if not isinstance(body,str): return None
    found=set()
    for line in body[:30000].splitlines():
        if not re.search(r'거래\s*지원\s*(?:개시|시작)|거래\s*(?:개시|시작)',line): continue
        if re.search(r'미정|추후|별도\s*공지|예정\s*없',line): continue
        dates=re.findall(r'(?:(20\d{2})\s*년\s*)?(\d{1,2})\s*월\s*(\d{1,2})\s*일',line)
        clocks=re.findall(r'(?:(오전|오후)\s*)?(\d{1,2})\s*(?:시(?:\s*(\d{1,2})\s*분)?|:\s*(\d{2}))',line)
        if len(dates)!=1 or len(clocks)!=1: continue
        y,m,d=dates[0]; ap,h,mi1,mi2=clocks[0]; h=int(h)
        if ap:
            if not 1<=h<=12: continue
            h=h%12+(12 if ap=='오후' else 0)
        base=datetime.fromtimestamp(revised,KST)
        # An omitted year is only accepted within 30 days of the official notice.
        for year in ([int(y)] if y else [base.year-1,base.year,base.year+1]):
            try: ts=int(datetime(year,int(m),int(d),h,int(mi1 or mi2 or 0),tzinfo=KST).timestamp())
            except ValueError: continue
            if -86400<=ts-revised<=30*86400: found.add(ts)
    return next(iter(found)) if len(found)==1 else None


def explicit_symbols(title):
    matches=re.findall(r'\(([A-Z0-9]{2,20})\)|\b([A-Z0-9]{2,20})[/_-](?:USDT|USD|KRW|BTC)\b|\$([A-Z0-9]{2,20})\b',title)
    # Common English announcement format: "will delist ACX, XYZ" or "will list ACX".
    for group in re.findall(r'\b(?i:delist(?:ing)?|list(?:ing)?|remove)\s+([A-Z0-9]{2,20}(?:\s*(?:,| and )\s*[A-Z0-9]{2,20})*)\b',title):
        matches.extend((x,'','') for x in re.findall(r'[A-Z0-9]{2,20}',group))
    return list(dict.fromkeys(x for group in matches for x in group if x and x not in ('KRW','USDT','USDC','USD','EUR','ETF','API','VIP','UTC','KST','APR','NFT','TRADING','SPOT','FUTURES','PERPETUAL','NEW','THE','AND','ALL')))


def active_matches(symbols, now, index=None):
    """None = unavailable/stale index; [] = fresh index but no active contract."""
    if index is None:
        import atlas_radar
        index=atlas_radar.contract_index
    checked,active=index
    if not 0<=now-checked<120 or not active: return None
    return sorted({s+'_USDT' for s in symbols if s+'_USDT' in active})


def filter_event(e,now,index=None):
    """Keep the original source/title; identify only exact active Gate symbols."""
    matches=active_matches(e.get('symbols',[]),now,index)
    if matches is None:return None
    return dict(e,gate_contracts=matches, symbols=[s.removesuffix('_USDT') for s in matches])


def normalize(source, row, now):
    """Return a fresh, listing-related official event or None; never infer an opening time."""
    try:
        title = ' '.join(row['title'].split())[:500]
        if not title or re.search(r'에어드랍|에어드롭|이벤트', title, re.I):
            return None
        kind='listing'
        if source == 'Binance':
            if re.search(r'\b(?:delist\w*|suspend\w*|postpone\w*|cancel\w*|remove\w*)\b',title,re.I):
                return None
            if not re.search(r'\b(?:will list|to list|new listing|will launch|launches)\b',title,re.I):
                return None
            ident = row['code']
            url = 'https://www.binance.com/en/support/announcement/detail/' + ident
            first = revised = int(row['releaseDate']) // 1000
            updated = False
        elif source == 'Upbit':
            if row.get('type') != 'announcement' or row.get('category') != 'trade':
                return None
            if row.get('event_type') not in ('CREATED', 'UPDATED'):
                return None
            if re.search(r'거래\s*지원\s*종료|상장\s*폐지',title): kind='delist'
            elif re.search(r'거래\s*유의',title): kind='warning'
            elif not re.search(r'신규\s*거래\s*지원|거래\s*지원\s*개시|마켓\s*추가|신규\s*상장', title):
                return None
            ident, url = str(row['uuid']), row['url']
            first, revised = stamp(row['first_listed_at']), stamp(row['listed_at'])
            updated = row['event_type'] == 'UPDATED'
        elif source == 'Bithumb':
            if not isinstance(row.get('categories'), list): return None
            if re.search(r'거래\s*지원\s*종료|상장\s*폐지',title): kind='delist'
            elif re.search(r'거래\s*유의',title): kind='warning'
            elif not ('마켓추가' in row['categories'] or re.search(r'마켓\s*추가|신규\s*상장',title)): return None
            url = row['pc_url']
            ident = urlsplit(url).path
            first = stamp(row['published_at'])
            revised = max(first, stamp(row.get('modified_at') or row['published_at']))
            updated = revised > first
        elif source == 'Bybit':
            key=row['type']['key']
            if key=='new_crypto': kind='listing'
            elif key=='delistings' or re.search(r'\bdelist(?:ing|ed)?\b',title,re.I): kind='delist'
            else: return None
            url=row['url']; ident=urlsplit(url).path
            # dateTimestamp is author-controlled and not a substitute for publishTime.
            first=revised=int(row['publishTime'])//1000
            updated=False
        elif source == 'OKX':
            kind='delist' if re.search(r'\bdelist(?:ing|ed)?\b',title,re.I) else 'listing'
            if kind=='listing' and row.get('annType')!='announcements-new-listings': return None
            url=row['url']; ident=urlsplit(url).path
            first=revised=int(row['pTime'])//1000
            updated=False
        elif source == 'Gate':
            if re.search(r'\b(?:delist\w*|cease trading|remove trading)\b',title,re.I):kind='delist'
            elif re.search(r'\b(?:will list|to list|new listing|trading starts|launches perpetual|spot trading|listing)\b',title,re.I):kind='listing'
            else:return None
            url=row['url'];ident=urlsplit(url).path
            dt=datetime.fromisoformat(row['release'].replace('Z','+00:00'))
            if dt.tzinfo is None:dt=dt.replace(tzinfo=timezone.utc)
            first=revised=int(dt.timestamp())
            updated=False
        else:
            return None
        if not ident or not trusted(source, url) or not -30 <= now-revised <= MAX_AGE:
            return None
        symbols = explicit_symbols(title)
        if source == 'Binance':
            symbols += sorted(set(re.findall(r'\b([A-Z0-9]{2,20})USDT\b',title))-set(symbols))
            if not symbols:return None
        revision = hashlib.sha256(f'{revised}|{title}'.encode()).hexdigest()
        return dict(source=source, ident=ident, revision=revision, title=title, url=url,
                    first=first, revised=revised, updated=updated, symbols=symbols, kind=kind,
                    opening=opening_time(row.get('body'),revised) if source=='Upbit' and kind=='listing' else None)
    except (KeyError, ValueError, TypeError, AttributeError, OverflowError):
        return None


def message(e):
    label = {'listing':'LİSTELEME', 'delist':'İŞLEMDEN KALDIRMA', 'warning':'İŞLEM RİSKİ'}[e.get('kind','listing')]
    label += ' · GÜNCELLEME' if e['updated'] else ' · YENİ DUYURU'
    opening = ('İşlem başlangıcı: '+datetime.fromtimestamp(e['opening'],TR).strftime('%d.%m.%Y %H:%M TSİ')+' (duyuru metni)') if e.get('opening') else 'İşlem başlangıcı: resmî kaynakta kontrol et; otomatik doğrulanmadı.'
    when = datetime.fromtimestamp(e['revised'], TR).strftime('%d.%m %H:%M:%S TSİ')
    assets = ', '.join(e['symbols']) or 'Sembolü kaynakta kontrol et'
    futures = ', '.join(e.get('gate_contracts',[]))
    return (f'🚨 ATLAS RADAR · {label}\nBorsa: {e["source"]}\nVarlık: {assets}\n'
            f'Duyuru zamanı: {when}\n{e["title"]}\n{e["url"]}\n'
            f'{opening}\n'
            + (f'Gate aktif USDT futures: {futures}\nSembol eşleşmesi; token kimliği ve anlık emir durumu ayrıca kontrol edilmeli.\n' if futures else '')
            + 'Haber uyarısıdır; teknik teyit veya işlem emri değildir.')


def jwt(access, secret):
    def enc(raw): return base64.urlsafe_b64encode(raw).rstrip(b'=').decode()
    def obj(x): return enc(json.dumps(x, separators=(',', ':')).encode())
    data = obj({'alg':'HS512','typ':'JWT'}) + '.' + obj({'access_key':access,'nonce':str(uuid.uuid4())})
    return data + '.' + enc(hmac.new(secret.encode(), data.encode(), hashlib.sha512).digest())


class Outbox:
    def __init__(self, path):
        self.path = str(path)
        with self.db() as c:
            c.execute('CREATE TABLE IF NOT EXISTS listings (id TEXT PRIMARY KEY, ts INTEGER, payload TEXT, sent INTEGER DEFAULT 0)')
            c.execute('CREATE TABLE IF NOT EXISTS openings (event TEXT PRIMARY KEY, revised INTEGER, payload TEXT)')
            c.execute('CREATE TABLE IF NOT EXISTS reminders (id TEXT PRIMARY KEY, ts INTEGER)')
    @contextmanager
    def db(self):
        c = sqlite3.connect(self.path, timeout=8)
        try:
            with c: yield c
        finally:
            c.close()
    def put(self, e):
        key = e['source'] + '/' + e['ident'] + '/' + e['revision']
        with self.db() as c:
            raw=json.dumps(e,ensure_ascii=False)
            inserted=c.execute('INSERT OR IGNORE INTO listings(id,ts,payload) VALUES(?,?,?)',(key,e['revised'],raw)).rowcount==1
            if inserted and e.get('kind','listing')=='listing':
                c.execute('INSERT INTO openings(event,revised,payload) VALUES(?,?,?) ON CONFLICT(event) DO UPDATE SET revised=excluded.revised,payload=excluded.payload WHERE excluded.revised>=openings.revised',(e['source']+'/'+e['ident'],e['revised'],raw))
            return inserted
    def pending(self, now):
        with self.db() as c:
            c.execute('DELETE FROM listings WHERE ts < ?', (now-7*86400,))
            return [(key,json.loads(raw)) for key,raw in c.execute('SELECT id,payload FROM listings WHERE sent=0 AND ts>=? ORDER BY ts LIMIT 20',(now-MAX_AGE,))]
    def due(self, now):
        with self.db() as c:
            c.execute('DELETE FROM openings WHERE revised < ?',(now-32*86400,))
            c.execute('DELETE FROM reminders WHERE ts < ?',(now-32*86400,))
            done={x[0] for x in c.execute('SELECT id FROM reminders')}
            result=[]
            for event,raw in c.execute('SELECT event,payload FROM openings'):
                e=json.loads(raw)
                opening=e.get('opening')
                if not opening or opening<=now:continue
                for minutes in (60,15,5):
                    ts=opening-minutes*60
                    key=f'{event}/{opening}/{minutes}'
                    if 0<=now-ts<90 and key not in done:
                        result.append((key,e,minutes))
            return result[:20]
    def ack_reminder(self,key,now):
        with self.db() as c:
            c.execute('INSERT OR IGNORE INTO reminders(id,ts) VALUES(?,?)',(key,now))
    def ack(self, key):
        with self.db() as c:
            c.execute('UPDATE listings SET sent=1 WHERE id=?',(key,))


def ingest(box, source, row):
    e = normalize(source, row, time.time())
    if e: box.put(e)


def error_label(exc):
    code = getattr(exc,'code',None) or getattr(exc,'status_code',None)
    return f'HTTP {code}' if isinstance(code,int) else type(exc).__name__


def bithumb(box, stop):
    from atlas_sources import NoRedirect
    delay = 15
    previous = None
    while not stop.is_set():
        try:
            req = Request(BITHUMB_URL, headers={'Accept':'application/json','User-Agent':'AtlasListingRadar/1.0'})
            with build_opener(NoRedirect).open(req,timeout=10) as res:
                raw = res.read(500001)
            if len(raw)>500000: raise ValueError('response limit')
            rows = json.loads(raw)
            if not isinstance(rows,list) or not rows or not all(isinstance(r,dict) and 'title' in r and 'published_at' in r for r in rows):
                raise ValueError('schema')
            for row in rows[:20]: ingest(box,'Bithumb',row)
            status, delay = 'response parsed', 15
        except Exception as exc:
            status, delay = error_label(exc), min(300, max(60 if isinstance(exc, HTTPError) and exc.code==429 else 30,delay*2))
        if status != previous: print('ATLAS LISTING | Bithumb | '+status,flush=True); previous=status
        stop.wait(delay)


def bybit(box, stop):
    from atlas_sources import NoRedirect
    delay=30
    previous=None
    while not stop.is_set():
        try:
            req=Request(BYBIT_URL,headers={'Accept':'application/json','User-Agent':'AtlasListingRadar/1.0'})
            with build_opener(NoRedirect).open(req,timeout=10) as res: raw=res.read(500001)
            if len(raw)>500000: raise ValueError('response limit')
            payload=json.loads(raw)
            if payload.get('retCode')!=0: raise ValueError('provider error')
            rows=payload['result']['list']
            if not isinstance(rows,list): raise ValueError('schema')
            for row in rows[:20]: ingest(box,'Bybit',row)
            status,delay='response parsed',30
        except Exception as exc:
            status,delay=error_label(exc),min(300,max(60,delay*2))
        if status!=previous: print('ATLAS LISTING | Bybit | '+status,flush=True); previous=status
        stop.wait(delay)


def okx(box,stop):
    from atlas_sources import NoRedirect
    delay=60
    previous=None
    while not stop.is_set():
        try:
            req=Request(OKX_URL,headers={'Accept':'application/json','Accept-Language':'en-US','User-Agent':'AtlasListingRadar/1.0'})
            with build_opener(NoRedirect).open(req,timeout=10) as res: raw=res.read(500001)
            if len(raw)>500000:raise ValueError('response limit')
            payload=json.loads(raw)
            if payload.get('code')!='0':raise ValueError('provider error')
            rows=payload['data'][0]['details']
            if not isinstance(rows,list):raise ValueError('schema')
            for row in rows[:20]:ingest(box,'OKX',row)
            status,delay='response parsed',60
        except Exception as exc:
            status,delay=error_label(exc),min(300,max(60,delay*2))
        if status!=previous:print('ATLAS LISTING | OKX | '+status,flush=True);previous=status
        stop.wait(delay)


def upbit(box, stop, access, secret):
    import websocket
    delay = 10
    while not stop.is_set():
        ws = None
        try:
            ws = websocket.create_connection(UPBIT_URL,header=['Authorization: Bearer '+jwt(access,secret)],timeout=20,redirect_limit=0)
            ws.send(json.dumps([{'ticket':str(uuid.uuid4())},{'type':'announcement','categories':['trade'],'include_body':True},{'format':'DEFAULT'}]))
            print('ATLAS LISTING | Upbit | connected, awaiting events',flush=True)
            while not stop.is_set():
                try: raw = ws.recv()
                except websocket.WebSocketTimeoutException:
                    ws.ping(); continue
                if not raw or len(raw)>500000: raise ValueError('empty or oversized message')
                row = json.loads(raw)
                if not isinstance(row,dict) or 'error' in row: raise ValueError('subscription error')
                if row.get('status')=='UP': continue
                delay = 10
                ingest(box,'Upbit',row)
        except Exception as exc:
            print('ATLAS LISTING | Upbit | '+error_label(exc),flush=True)
            delay = min(300,delay*2)
        finally:
            if ws is not None:
                try: ws.close()
                except Exception: pass
        stop.wait(delay)


def gate_cache(box,stop):
    """Use existing Gate announcement worker; no additional provider calls."""
    import atlas_discovery
    previous=None
    while not stop.is_set():
        now=time.time()
        try:
            health=atlas_discovery.health.get('GateNews',{})
            if health.get('ok') and 0<=now-health.get('t',0)<150:
                for row in list(atlas_discovery.cache.get('listings',[]))[:50]:ingest(box,'Gate',row)
                status='cache parsed'
            else:status='waiting for fresh cache'
        except Exception as exc:status=error_label(exc)
        if status!=previous:print('ATLAS LISTING | Gate | '+status,flush=True);previous=status
        stop.wait(5)


def sender(box,stop,token,chat):
    from atlas_telegram import api
    while not stop.is_set():
        delay = 2
        try:
            for key,e in box.pending(time.time()):
                if stop.is_set(): break
                filtered=filter_event(e,time.time())
                if filtered is None: break  # wait for fresh market index; don't discard the alert
                if not filtered['gate_contracts']:
                    print('ATLAS LISTING | filtered | no active Gate USDT contract',flush=True)
                    box.ack(key)
                    continue
                api(token,'sendMessage',chat_id=chat,text=message(filtered),disable_web_page_preview=True)
                box.ack(key)
                if stop.wait(1): break
            for key,e,minutes in box.due(time.time()):
                if stop.is_set():break
                filtered=filter_event(e,time.time())
                if filtered is None:break
                if not filtered['gate_contracts']:
                    box.ack_reminder(key,time.time())
                    continue
                text=f'⏰ ATLAS RADAR · {minutes} dakika kala hatırlatma\n'+message(filtered)
                api(token,'sendMessage',chat_id=chat,text=text,disable_web_page_preview=True)
                box.ack_reminder(key,time.time())
                if stop.wait(1):break
        except Exception as exc:
            print('ATLAS LISTING | Telegram | '+error_label(exc),flush=True)
            delay=max(30,min(600,getattr(exc,'retry_after',30) or 30))
        stop.wait(delay)


def start(stop):
    if os.getenv('ATLAS_LISTING_RADAR','1')!='1' or os.getenv('ATLAS_RESEARCH_ONLY')=='1': return []
    token, chat = os.getenv('ATLAS_TG_TOKEN',''), os.getenv('ATLAS_TG_CHAT','')
    if not token or not chat.isdecimal(): return []
    box = Outbox(Path('runtime')/'listing_radar.sqlite')
    jobs=[(bithumb,(box,stop)),(bybit,(box,stop)),(okx,(box,stop)),(gate_cache,(box,stop)),(sender,(box,stop,token,chat))]
    import atlas_event_watch as watch
    import atlas_pump_lifecycle as pump_lifecycle
    jobs.append((pump_lifecycle.worker,(box,stop,token,chat)))
    jobs.extend([(watch.binance,(box,stop)),(watch.worker,(box,stop,token,chat)),
                 (watch.rapid_worker,(box,stop,token,chat)),(watch.catalyst_worker,(box,stop,token,chat))])
    access,secret=os.getenv('ATLAS_UPBIT_ACCESS_KEY',''),os.getenv('ATLAS_UPBIT_SECRET_KEY','')
    if access and secret: jobs.append((upbit,(box,stop,access,secret)))
    else: print('ATLAS LISTING | Upbit | credentials not configured',flush=True)
    threads=[]
    for fn,args in jobs:
        t=threading.Thread(target=fn,args=args,name='listing-'+fn.__name__,daemon=True);t.start();threads.append(t)
    return threads
