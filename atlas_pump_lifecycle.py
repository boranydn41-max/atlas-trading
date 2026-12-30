"""Independent pump lifecycle monitoring. No paper or live order permission."""
import math,re,time
from atlas_quality import NONCRYPTO,KNOWN_NONCRYPTO

health={}

def num(x):
    v=float(x)
    if not math.isfinite(v):raise ValueError('nonfinite')
    return v

def candidates(contracts,tickers,previous=None):
    """Include premarket without spot identity, and extreme movers even after restart."""
    previous=previous or {}
    out=[]
    for s,row in tickers.items():
        m=contracts.get(s)
        if not m or not re.fullmatch('[A-Z0-9]{1,24}_USDT',s):continue
        asset=s[:-5]
        kind=str(m.get('contract_type') or '').lower()
        if asset in KNOWN_NONCRYPTO or asset in ('BTC','ETH') or kind in NONCRYPTO:continue
        if m.get('status')!='trading' or m.get('in_delisting') or m.get('type')!='direct':continue
        try:
            price,day,high,low=(num(row[k]) for k in ('last','change_percentage','high_24h','low_24h'))
            vol=num(row.get('volume_24h_quote') or row.get('volume_24h_settle'))
            bid,ask=num(row['highest_bid']),num(row['lowest_ask'])
            if not 0<low<=price<=high or not 0<bid<=ask:continue
            span=100*(high/low-1)
            pre=m.get('is_pre_market') is True
            # Premarket spot mapping is intentionally not mandatory.
            if vol<(50000 if pre else 250000):continue
            old=previous.get(s)
            jump=100*(price/old-1) if old and old>0 else 0
            if day<20 and span<50 and jump<3:continue
            out.append(dict(symbol=s,price=price,day=day,high=high,low=low,span=span,volume=vol,
                            spread=100*(ask/bid-1),pre=pre,jump=jump,kind=kind))
        except (TypeError,ValueError,KeyError,ZeroDivisionError):continue
    return sorted(out,key=lambda x:(-(x['day']>=100 or x['span']>=150),-max(x['day'],x['span']),x['symbol']))

def closed(rows,n,now):
    step=n*60
    end=int((now-3)//step)*step
    data={}
    for r in rows:
        t=int(r['t'])
        if t+step>end:continue
        if t%step or t in data:raise ValueError('invalid candle time')
        o,h,l,c,v=(num(r[k]) for k in 'ohlcv')
        if not 0<l<=min(o,c)<=max(o,c)<=h or v<0:raise ValueError('invalid candle')
        data[t]=(t,o,h,l,c,v)
    out=[]
    t=end-step
    while t in data:
        out.append(data[t]);t-=step
    return list(reversed(out))

def reversal(rows,n,now,observed_high):
    """Fresh break + failed retest after a pump; never RSI-only short.
    Only use the contiguous actual closed candles; no future candles or synthetic gaps.
    """
    bars=closed(rows,n,now)
    if len(bars)<10:return None
    last=bars[-1]
    # Retest must be the latest completed candle; break at most three candles earlier.
    for j in range(len(bars)-2,max(7,len(bars)-5),-1):
        b=bars[j]
        prev=bars[j-8:j]
        # A confirmed local trough within the eight candles preceding the break.
        pivots=[prev[k][3] for k in range(1,len(prev)-1)
                if prev[k][3]<prev[k-1][3] and prev[k][3]<=prev[k+1][3]]
        if not pivots:continue
        level=pivots[-1]
        if b[4]>=level*.997 or b[1]<level or prev[-1][4]<level:continue
        mean=sum(z[5] for z in prev)/len(prev)
        if mean<=0 or b[5]<mean*1.2:continue
        if any(z[4]>=level for z in bars[j+1:]):continue
        if not last[3]<=level*1.005 or last[2]<level*.995 or last[4]>=last[1]:continue
        if observed_high<=level or last[4]>observed_high*.93:continue
        return dict(level=level,break_t=b[0]+n*60,retest_t=last[0]+n*60,close=last[4],
                    invalidation=max(z[2] for z in bars[j+1:]),rv=b[5]/mean)
    return None

def phase(x,previous_day=None):
    # A 24-hour gain is not represented as a fresh 1-minute pump.
    if x['day']>=100 or x['span']>=150:return 'extreme'
    if x['day']>=30 or (x['jump']>=5 and (x['pre'] or x['day']>=10)):return 'building'
    return None

def init(box):
    with box.db() as db:
        db.execute('CREATE TABLE IF NOT EXISTS pump_lifecycle(symbol TEXT,stage TEXT,ts INTEGER,PRIMARY KEY(symbol,stage))')

def send_stage(box,x,stage,send,now,setup=None):
    s=x['symbol']
    with box.db() as db:
        seen=db.execute('SELECT ts FROM pump_lifecycle WHERE symbol=? AND stage=?',(s,stage)).fetchone()
        recent=db.execute('SELECT COUNT(*) FROM pump_lifecycle WHERE stage=? AND ts>?',(stage,now-3600)).fetchone()[0]
    if stage=='building' and recent>=3:return False
    if seen and 0<=now-seen[0]<21600:return False
    label='ÖN PİYASA · ' if x['pre'] else ''
    if stage=='short_retest':
        text=(f"📉 PUMP SONRASI KIRILIM + RETEST · {label}{s}\n"
              f"5 dk kapanış {setup['close']:.8g} · kırılan bölge {setup['level']:.8g}\n"
              f"Retest tepesi {setup['invalidation']:.8g} · kırılım hacmi {setup['rv']:.1f}×\n"
              "Aşağı yönlü yapı gözlemi; bölgenin geri alınması senaryoyu bozar. "
              "Giriş/stop emri veya doğrulanmış işlem sinyali değildir.")
    else:
        title='AŞIRI PUMP / SHORT İZLEME' if stage=='extreme' else 'PUMP GELİŞİMİ'
        text=(f"🚨 {title} · {label}{s}\n"
              f"Gate son fiyat {x['price']:.8g} · 24s %{x['day']:+.2f}\n"
              f"24s dip/tepe {x['low']:.8g}–{x['high']:.8g} · aralık %{x['span']:.1f}\n"
              f"24s işlem hacmi {x['volume']:,.0f} USDT · spread %{x['spread']:.2f}\n"
              "Hareketin nedeni teyitsiz. Kırılım ve başarısız retest ayrı izleniyor; "
              "tek başına yükseliş short gerekçesi değildir.")
    if not x['kind']:text+='\nVarlık sınıfı borsa metadata alanında belirtilmemiş.'
    if x['pre']:text+='\nÖn piyasa: fiyat, likidite ve dönüşüm riski yüksek; normal paper girişlerinden ayrı.'
    if x['spread']>.6:text+='\nGeniş spread: işlem kalitesi teyitsiz.'
    receipt=send(text)
    if not isinstance(receipt,dict) or type(receipt.get('message_id'))!=int or receipt['message_id']<=0:
        raise RuntimeError('Telegram receipt missing')
    with box.db() as db:
        db.execute('INSERT OR REPLACE INTO pump_lifecycle VALUES (?,?,?)',(s,stage,now))
    health.update(lastDelivery=now,lastSymbol=s,lastStage=stage)
    health['delivered']=health.get('delivered',0)+1
    return True

def worker(box,stop,token,chat):
    import atlas_radar as radar
    import atlas_telegram
    from atlas_listing_radar import error_label
    init(box)
    previous={}
    last_stamp=0
    last={}
    def send(text):
        return atlas_telegram.api(token,'sendMessage',chat_id=chat,text=text,disable_web_page_preview=True)
    while not stop.is_set():
        now=time.time()
        try:
            ct,contracts=radar.research_contracts
            tt,tickers=radar.research_tickers
            health.update(checked=now,contracts=len(contracts),
                          premarket=sum(m.get('is_pre_market') is True for m in contracts.values()))
            if not (contracts and tickers and 0<=now-ct<120 and 0<=now-tt<45):
                health['state']='research metadata stale'
                stop.wait(5);continue
            if tt==last_stamp:
                stop.wait(5);continue
            ranked=candidates(contracts,tickers,previous if 0<tt-last_stamp<=60 else {})
            previous={}
            for s,z in tickers.items():
                try:previous[s]=num(z['last'])
                except (TypeError,ValueError,KeyError):continue
            last_stamp=tt
            health.update(state='watching',candidates=len(ranked),
                          top=[(z['symbol'],round(z['day'],1)) for z in ranked[:5]])
            # Announce at most two new stages per scan; do not wait for TA or AI.
            sent=0
            for x in ranked:
                stage=phase(x)
                if stage and send_stage(box,x,stage,send,now):
                    sent+=1
                    if sent>=2:break
            # Extreme movers rechecked independently of early-alert cooldown.
            due=[x for x in ranked if (x['day']>=50 or x['span']>=100) and now-last.get(x['symbol'],0)>=55]
            for x in sorted(due,key=lambda z:(last.get(z['symbol'],0),-z['span']))[:3]:
                s=x['symbol'];last[s]=now
                try:
                    raw=radar.get(radar.F+'candlesticks',contract=s,interval='5m',limit=80)
                    setup=reversal(raw,5,time.time(),x['high'])
                    if setup:send_stage(box,x,'short_retest',send,time.time(),setup)
                    health['lastTechnical']=time.time()
                except Exception as exc:health['technicalError']=error_label(exc)
            last={s:t for s,t in last.items() if now-t<3600}
            health.pop('error',None)
        except Exception as exc:
            health['error']=error_label(exc)
            stop.wait(max(15,min(600,getattr(exc,'retry_after',15) or 15)))
        stop.wait(5)
