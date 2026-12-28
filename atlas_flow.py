"""Public trades only. Missing or interrupted samples fall back to REST."""
import json, time, threading, math
from collections import deque
from contextlib import closing
import atlas_wire as wire

lock=threading.Lock()
tapes={}
bursts={}
def ingest(venue,z,now):
    future=venue=='future'
    s=z['contract' if future else 'currency_pair']
    t=float(z['create_time'])
    p=float(z['price'])
    v=float(z['size' if future else 'amount'])
    if not future:
        if z['side'] not in ('buy','sell'):return
        if z['side']=='sell':v=-v
    if not (0<=now-t<=10 and 0<p<1e20 and math.isfinite(v) and v):return
    key=venue,s
    with lock:
        q=tapes.setdefault(key,deque(maxlen=100))
        if q and (t<q[-1][0] or int(z['id'])<=q[-1][3]):return
        # Keep only fields used by the deep scanner and outcome tracking.
        q.append((t,p,v,int(z['id'])))
        if len(q)<20 or t-bursts.get(key,{}).get('time',0)<10:return
        if t-q[0][0]<2 and len(q)<q.maxlen:return
        sample=[i for i in q if t-i[0]<=60]
        if len(sample)<20:return
        move=100*(p/sample[0][1]-1)
        if abs(move)<.6:return
        delta=sum(i[2] for i in sample)
        volume=sum(abs(i[2]) for i in sample)
        if move*delta>0 and abs(delta)>.35*volume:
            bursts[key]=dict(time=t,move=move,cvd=delta,volume=volume,samples=len(sample))

def recent(venue,s,now):
    with lock:
        q=tapes.get((venue,s))
        if not q or len(q)<100 or not 0<=now-q[-1][0]<5:return
        return [dict(id=ident,create_time=t,price=p,size=v,amount=abs(v),side='buy' if v>0 else 'sell')
                for t,p,v,ident in q]

def merge(pool,now):
    with lock:items=list(bursts.items())
    for (venue,s),b in items:
        if venue in pool.get(s,{}) and 0<=now-b['time']<30:
            pool[s][venue].update(burst=b,priority=50+abs(b['move']))

def live_candidates(pool,now):
    # Do not mutate the universe shared by scanner threads.
    with lock:items=list(bursts.items())
    result={}
    for (venue,s),b in items:
        if venue in pool.get(s,{}) and 0<=now-b['time']<10:
            result.setdefault(s,{})[venue]=dict(pool[s][venue],burst=b)
    return result

def stream(venue,status):
    import atlas_radar as radar
    future=venue=='future'
    channel='futures' if future else 'spot'
    endpoint=(wire.HOST,wire.PATH) if future else ('api.gateio.ws','/ws/v4/')
    label='flow_'+venue
    delay=5
    while True:
        stamp,pool=radar.universe
        import atlas_history
        names=sorted((s for s,row in pool.items() if venue in row),key=lambda s:(s not in atlas_history.watch,s))
        if not names or time.time()-stamp>90:
            time.sleep(3)
            continue
        try:
            with closing(wire.Socket(*endpoint)) as ws:
                started=ping=time.time()
                ack=0
                batches=[names[i:i+50] for i in range(0,len(names),50)]
                for batch in batches:
                    ws.send(json.dumps(dict(time=int(time.time()),event='subscribe',channel=channel+'.trades',payload=batch)))
                    response=time.time()
                    while True:
                        msg=json.loads(ws.recv())
                        now=time.time()
                        if msg.get('error'):raise ValueError('subscription')
                        if msg.get('event')=='subscribe':
                            if msg.get('result',{}).get('status')!='success':raise ValueError('ack')
                            ack+=len(batch)
                            status[label]=dict(subscribed=ack,utc=now)
                            break
                        consume(venue,msg,now)
                        if now-response>10:raise TimeoutError()
                    time.sleep(.25)
                delay=5
                while True:
                    msg=json.loads(ws.recv())
                    now=time.time()
                    if msg.get('error'):raise ValueError('stream')
                    consume(venue,msg,now)
                    if now-ping>=10:
                        ping=now
                        ws.send(json.dumps(dict(time=int(now),channel=channel+'.ping')))
                        status[label]=dict(subscribed=ack,utc=now)
                        if now-started>600 and set(names)!={s for s,r in radar.universe[1].items() if venue in r}:break
        except Exception as e:
            status[label]=dict(error=type(e).__name__,utc=time.time())
        finally:
            with lock:
                for data in (tapes,bursts):
                    for key in list(data):
                        if key[0]==venue:data.pop(key,None)
        time.sleep(delay)
        delay=min(300,delay*2)

def consume(venue,msg,now):
    if msg.get('event')!='update':return
    rows=msg['result']
    batch=rows if isinstance(rows,list) else [rows]
    if len(batch)>1:batch=sorted(batch,key=lambda z:int(z['id']))
    for z in batch:
        try:ingest(venue,z,now)
        except (KeyError,TypeError,ValueError):continue
