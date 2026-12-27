"""Public Gate WS. Prefer the project's websocket-client, with a TLS fallback."""
import ssl,socket,base64,hashlib,os,json,time,sys,struct
from pathlib import Path
from contextlib import closing
HOST='fx-ws.gateio.ws'
PATH='/v4/ws/usdt'

class Socket:
    def __init__(self,host=HOST,path=PATH):
        with socket.create_connection((host,443),timeout=10) as raw:
            self.s=ssl.create_default_context().wrap_socket(raw,server_hostname=host)
        self.file=self.s.makefile('rb')
        key=base64.b64encode(os.urandom(16)).decode()
        self.s.sendall((f'GET {path} HTTP/1.1\r\nHost: {host}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\nX-Gate-Size-Decimal: 1\r\n\r\n').encode())
        if self.file.readline(1024).split()[1]!=b'101':raise ConnectionError()
        headers={}
        for _ in range(64):
            line=self.file.readline(4096).strip()
            if not line:break
            k,v=line.split(b':',1)
            headers[k.lower()]=v.strip()
        expected=base64.b64encode(hashlib.sha1((key+'258EAFA5-E914-47DA-95CA-C5AB0DC85B11').encode()).digest())
        if headers.get(b'sec-websocket-accept')!=expected:raise ConnectionError()
    def send(self,data,op=1):
        if isinstance(data,str):data=data.encode()
        mask=os.urandom(4)
        n=len(data)
        length=bytes([128+n]) if n<126 else b'\xfe'+struct.pack('!H',n)
        self.s.sendall(bytes([128+op])+length+mask+bytes(x^mask[i%4] for i,x in enumerate(data)))
    def recv(self):
        buf=bytearray()
        while True:
            a,b=self.file.read(2)
            op=a&15
            if b>=128 or a&112 or op not in (0,1,9,10):raise ConnectionError()
            size=int.from_bytes(self.file.read(2 if b==126 else 8),'big') if b>=126 else b
            if size+len(buf)>4000000:raise ValueError()
            data=self.file.read(size)
            if len(data)!=size:raise ConnectionError()
            if op==9:self.send(data,10)
            elif op!=10:
                buf.extend(data)
                if a&128:return bytes(buf)
    def close(self):
        self.file.close()
        self.s.close()

def messages(names):
    if 'vendor' not in sys.path:sys.path.insert(0,'vendor')
    try:from websocket import create_connection
    except (ImportError,OSError):ws=Socket()
    else:ws=create_connection('wss://'+HOST+PATH,timeout=10,header=['X-Gate-Size-Decimal: 1'])
    with closing(ws):
        def sub(channel,payload):
            ws.send(json.dumps(dict(time=int(time.time()),event='subscribe',channel='futures.'+channel,payload=payload)))
        for channel in ('tickers','book_ticker','trades','public_liquidates'):sub(channel,list(names))
        for sym in names:
            sub('obu',['ob.'+sym+'.50'])
            sub('contract_stats',[sym,'1m'])
        books={}
        ping=time.time()
        while True:
            if time.time()-ping>12:
                ping=time.time()
                ws.send(json.dumps(dict(time=int(ping),channel='futures.ping')))
            msg=json.loads(ws.recv())
            if msg.get('channel')=='futures.obu' and 'result' in msg and isinstance(msg['result'],dict) and 's' in msg['result']:
                msg=depth(books,msg['result'])
                if not msg:continue
            yield msg

def depth(books,x):
    sym=x['s'].split('.')[1]
    end=int(x['u'])
    if x.get('full'):
        book={'a':{},'b':{}}
    else:
        book=books.get(sym)
        if not book:raise ConnectionError('no snapshot')
        if end<=book['id']:return
        if int(x['U'])>book['id']+1:raise ConnectionError('depth gap')
    levels={}
    for side in ('a','b'):
        half=book[side]
        for price,size in x.get(side,[]):
            price,size=float(price),float(size)
            if not 0<price<1e20 or not 0<=size<1e30:raise ValueError()
            if size:half[price]=size
            else:half.pop(price,None)
        keys=sorted(half,reverse=side=='b')
        for price in keys[50:]:del half[price]
        levels[side]=[dict(p=k,s=half[k]) for k in keys[:20]]
    book['id']=end
    books[sym]=book
    if not all(levels.values()) or levels['a'][0]['p']<=levels['b'][0]['p']:raise ConnectionError('invalid depth')
    return dict(time_ms=x['t'],event='all',channel='futures.order_book',result=dict(contract=sym,bids=levels['b'],asks=levels['a'],id=end))


def update(state,msg,now):
    channel=msg['channel'].split('.')[-1]
    if msg.get('event') not in ('update','all'):return
    ts=float(msg.get('time_ms',0))/1000 or float(msg['time'])
    if not -2<=now-ts<=10:return
    result=msg['result']
    for x in result if isinstance(result,list) else [result]:
        sym=x.get('contract',x.get('s'))
        if sym not in state:continue
        z=state[sym]
        if ts<z.get(channel,0):continue
        if channel=='book_ticker':
            bid,ask=float(x['b']),float(x['a'])
            if not 0<bid<=ask<1e20:continue
            z.update(bid=bid,ask=ask,spread=10000*(ask-bid)/bid,bboSource='book_ticker')
        elif channel=='tickers':
            z.update(last=float(x['last']),mark=float(x['mark_price']),index=float(x['index_price']),rate=float(x['funding_rate']),volume24=float(x['volume_24h']))
            if 'total_size' in x and ts-z.get('contract_stats',0)>90:z.update(oi=float(x['total_size']),oiSource='tickers')
        elif channel=='contract_stats':
            oi=float(x['open_interest'])
            z.update(oi=oi,oiSource=channel,oiDelta=oi-z.get('oi',oi),priceDelta=z.get('last',0)-z.get('base',z.get('last',0)),base=z.get('last',0))
        elif channel=='order_book':
            if 'bids' not in x:continue
            b,a=[sum(abs(float(i['s'])) for i in x[k]) for k in ('bids','asks')]
            if not min(a,b)>0:continue
            if x.get('id') and x['bids'] and x['asks']:
                bid,ask=float(x['bids'][0]['p']),float(x['asks'][0]['p'])
                if 0<bid<ask and ts>=z.get('book_ticker',0):
                    z.update(bid=bid,ask=ask,spread=10000*(ask-bid)/bid,book_ticker=ts,bboSource='obu')
            z.update(depthID=x.get('id'),imbalance=(b-a)/(a+b),bidDepth=b,askDepth=a)
        elif channel=='trades':
            if int(x['id'])<=z.get('tradeID',-1):continue
            q=float(x['size'])
            z.update(tradeID=int(x['id']),price=float(x['price']),buy=z.get('buy',0)+max(q,0),sell=z.get('sell',0)+max(-q,0),cvd=z.get('cvd',0)+q)
        elif channel=='public_liquidates':
            z.update(liqSize=float(x['size']),liqPrice=float(x['price']),liqTime=x['time'])
        else:continue
        z[channel]=ts
