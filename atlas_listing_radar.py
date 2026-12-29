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
BITHUMB_URL = 'https://api.bithumb.com/v1/notices?count=20'
UPBIT_URL = 'wss://api.upbit.com/websocket/v1/private'


def stamp(value):
    dt = datetime.fromisoformat(value.replace('Z', '+00:00'))
    return int((dt if dt.tzinfo else dt.replace(tzinfo=KST)).timestamp())


def trusted(source, url):
    try:
        u = urlsplit(url)
        hosts = {'Upbit': {'upbit.com', 'www.upbit.com'}, 'Bithumb': {'feed.bithumb.com'}}
        return (u.scheme == 'https' and u.hostname in hosts[source] and not u.username
                and u.port in (None, 443) and len(url) <= 400
                and not any(c.isspace() for c in url)
                and (u.path == '/service_center/notice' if source == 'Upbit' else u.path.startswith('/notice/')))
    except (ValueError, TypeError, KeyError):
        return False


def normalize(source, row, now):
    """Return a fresh, listing-related official event or None; never infer an opening time."""
    try:
        title = ' '.join(row['title'].split())[:500]
        if not title or re.search(r'거래\s*지원\s*종료|상장\s*폐지|거래\s*유의|에어드랍|에어드롭|이벤트|delist', title, re.I):
            return None
        if source == 'Upbit':
            if row.get('type') != 'announcement' or row.get('category') != 'trade':
                return None
            if row.get('event_type') not in ('CREATED', 'UPDATED'):
                return None
            if not re.search(r'신규\s*거래\s*지원|거래\s*지원\s*개시|마켓\s*추가|신규\s*상장', title):
                return None
            ident, url = str(row['uuid']), row['url']
            first, revised = stamp(row['first_listed_at']), stamp(row['listed_at'])
            updated = row['event_type'] == 'UPDATED'
        elif source == 'Bithumb':
            if not isinstance(row.get('categories'), list) or '마켓추가' not in row['categories']:
                return None
            url = row['pc_url']
            ident = urlsplit(url).path
            first = stamp(row['published_at'])
            revised = max(first, stamp(row.get('modified_at') or row['published_at']))
            updated = revised > first + 60
        else:
            return None
        if not ident or not trusted(source, url) or not -30 <= now-revised <= MAX_AGE:
            return None
        symbols = [s for s in dict.fromkeys(re.findall(r'\(([A-Z0-9]{2,15})\)', title)) if s not in ('KRW','BTC','USDT')]
        revision = hashlib.sha256(f'{revised}|{title}'.encode()).hexdigest()
        return dict(source=source, ident=ident, revision=revision, title=title, url=url,
                    first=first, revised=revised, updated=updated, symbols=symbols)
    except (KeyError, ValueError, TypeError, AttributeError, OverflowError):
        return None


def message(e):
    label = 'LİSTELEME DUYURUSU GÜNCELLENDİ' if e['updated'] else 'YENİ LİSTELEME DUYURUSU'
    when = datetime.fromtimestamp(e['revised'], TR).strftime('%d.%m %H:%M:%S TSİ')
    assets = ', '.join(e['symbols']) or 'Sembolü kaynakta kontrol et'
    return (f'🚨 ATLAS RADAR · {label}\nBorsa: {e["source"]}\nVarlık: {assets}\n'
            f'Duyuru zamanı: {when}\n{e["title"]}\n{e["url"]}\n'
            'İşlem başlangıcı: resmî duyurudan kontrol et (otomatik doğrulanmadı).\n'
            'Haber uyarısıdır; teknik teyit veya işlem emri değildir.')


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
            return c.execute('INSERT OR IGNORE INTO listings(id,ts,payload) VALUES(?,?,?)', (key,e['revised'],json.dumps(e,ensure_ascii=False))).rowcount == 1
    def pending(self, now):
        with self.db() as c:
            c.execute('DELETE FROM listings WHERE ts < ?', (now-7*86400,))
            return [(key,json.loads(raw)) for key,raw in c.execute('SELECT id,payload FROM listings WHERE sent=0 AND ts>=? ORDER BY ts LIMIT 20',(now-MAX_AGE,))]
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


def upbit(box, stop, access, secret):
    import websocket
    delay = 10
    while not stop.is_set():
        ws = None
        try:
            ws = websocket.create_connection(UPBIT_URL,header=['Authorization: Bearer '+jwt(access,secret)],timeout=20,redirect_limit=0)
            ws.send(json.dumps([{'ticket':str(uuid.uuid4())},{'type':'announcement','categories':['trade'],'include_body':False},{'format':'DEFAULT'}]))
            print('ATLAS LISTING | Upbit | connected, awaiting events',flush=True)
            while not stop.is_set():
                raw = ws.recv()
                if not raw or len(raw)>500000: raise ValueError('empty or oversized message')
                row = json.loads(raw)
                if not isinstance(row,dict) or 'error' in row: raise ValueError('subscription error')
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


def sender(box,stop,token,chat):
    from atlas_telegram import api
    while not stop.is_set():
        delay = 2
        try:
            for key,e in box.pending(time.time()):
                if stop.is_set(): break
                api(token,'sendMessage',chat_id=chat,text=message(e),disable_web_page_preview=True)
                box.ack(key)
                if stop.wait(1): break
        except Exception as exc:
            print('ATLAS LISTING | Telegram | '+error_label(exc),flush=True)
            delay=max(30,min(600,getattr(exc,'retry_after',30) or 30))
        stop.wait(delay)


def start(stop):
    if os.getenv('ATLAS_LISTING_RADAR')!='1' or os.getenv('ATLAS_RESEARCH_ONLY')=='1': return []
    token, chat = os.getenv('ATLAS_TG_TOKEN',''), os.getenv('ATLAS_TG_CHAT','')
    if not token or not chat.isdecimal(): return []
    box = Outbox(Path('runtime')/'listing_radar.sqlite')
    jobs=[(bithumb,(box,stop)),(sender,(box,stop,token,chat))]
    access,secret=os.getenv('ATLAS_UPBIT_ACCESS_KEY',''),os.getenv('ATLAS_UPBIT_SECRET_KEY','')
    if access and secret: jobs.append((upbit,(box,stop,access,secret)))
    else: print('ATLAS LISTING | Upbit | credentials not configured',flush=True)
    threads=[]
    for fn,args in jobs:
        t=threading.Thread(target=fn,args=args,name='listing-'+fn.__name__,daemon=True);t.start();threads.append(t)
    return threads
