"""Closed 5m bars only. No order or journal access."""
import json
import math
import sqlite3
import statistics
import time
from contextlib import closing
from datetime import datetime, timezone, timedelta
from urllib.request import urlopen

SYMBOLS = ('BTC','ETH','XAU','XAG','EURUSD','GBPUSD')
TR = timezone(timedelta(hours=3))


def closes(symbol, end):
    if symbol not in SYMBOLS:
        return []
    if symbol in SYMBOLS[-2:]:
        with closing(sqlite3.connect('file:atlas.sqlite?mode=ro', uri=True)) as db:
            rows = db.execute("""SELECT t,value,source FROM feed WHERE key=? AND n=5
                AND verified=1 AND received<=? AND t BETWEEN ? AND ? ORDER BY t""",
                (symbol,time.time(),end-99*300,end)).fetchall()
        if len({r[2] for r in rows}) != 1:
            return []
        series = {t:v for t,v,_ in rows}
        if len(series) != len(rows):
            return []
    else:
        url = ('https://api.gateio.ws/api/v4/futures/usdt/candlesticks'
               f'?contract={symbol}_USDT&interval=5m&limit=105')
        with urlopen(url, timeout=8) as resp:
            series = {int(r['t'])+300:float(r['c']) for r in json.load(resp)}
    values = []
    for i in range(100):
        value = series.get(end-i*300)
        if value is None or not math.isfinite(value) or value <= 0:
            break
        values.append(value)
    return values[::-1]


def indicators(p):
    ema = statistics.mean(p[:20])
    for v in p[20:]:
        ema += (v-ema)*2/21
    changes = [b-a for a,b in zip(p,p[1:])]
    gain = sum(max(d,0) for d in changes[:14])/14
    loss = sum(max(-d,0) for d in changes[:14])/14
    for d in changes[14:]:
        gain = (13*gain+max(d,0))/14
        loss = (13*loss+max(-d,0))/14
    rsi = 100*gain/(gain+loss) if gain+loss else 50
    mid = statistics.mean(p[-20:])
    radius = 2*statistics.pstdev(p[-20:])
    return ema,rsi,mid-radius,mid+radius,2*radius/mid


def signals(p):
    if len(p)<52:
        return []
    a,b,c = p[-3:]
    prev,brk,confirm = [indicators(p[:i]) for i in (-2,-1,None)]
    result = []
    # Freeze the pre-break range. Ignore consecutive new highs/lows.
    history = p[-22:-2]
    high, low = max(history), min(history)
    if a <= max(p[-23:-3]) and min(b,c) > high:
        result.append(f'Piyasa yapısı: 20 mumluk direnç aşıldı ({high:.9g})')
    if a >= min(p[-23:-3]) and max(b,c) < low:
        result.append(f'Piyasa yapısı: 20 mumluk destek kırıldı ({low:.9g})')
    if a<=prev[0] and b>brk[0] and c>confirm[0]:
        result.append('EMA20 yukarı kırıldı')
    if a>=prev[0] and b<brk[0] and c<confirm[0]:
        result.append('EMA20 aşağı kırıldı')
    if prev[1]<=30<brk[1] and confirm[1]>30:
        result.append('RSI14 yeniden 30 üzerinde')
    if prev[1]>=30>brk[1] and confirm[1]<30:
        result.append('RSI14 30 altına indi')
    widths = sorted(indicators(p[:i])[4] for i in range(-32,-2))
    if prev[4]<=widths[5] and brk[4]>prev[4] and prev[2]<=a<=prev[3]:
        if b>brk[3] and c>brk[3]:
            result.append('Bollinger sıkışması sonrası üst bant kırıldı')
        if b<brk[2] and c<brk[2]:
            result.append('Bollinger sıkışması sonrası alt bant kırıldı')
    return result


def worker(token, chat):
    db = sqlite3.connect('runtime/prop_alerts.sqlite')
    db.execute('CREATE TABLE IF NOT EXISTS sent(symbol TEXT PRIMARY KEY, bar INTEGER)')
    done = set()
    last = None
    while True:
        time.sleep(5)
        end = int(time.time())//300*300
        if end != last:
            done.clear()
            last = end
        if time.time()-end > 120:
            continue
        for symbol in SYMBOLS:
            if symbol in done:
                continue
            try:
                if db.execute('SELECT 1 FROM sent WHERE symbol=? AND bar>=?',(symbol,end)).fetchone():
                    done.add(symbol)
                    continue
                p = closes(symbol,end)
                if not p:
                    continue
                events = signals(p)
                if not events:
                    done.add(symbol)
                    continue
                if not 0<=time.time()-end<=120:
                    break
                source = 'TradingView' if symbol in SYMBOLS[-2:] else 'Gate USDT'
                stamp = datetime.fromtimestamp(end,TR).strftime('%d.%m %H:%M')
                msg = (f'PROP · {symbol} · 5 dk teyit\n'+'\n'.join(events)
                       +f'\nKapanış {p[-1]:.9g} · RSI14 {indicators(p)[1]:.1f}'
                       +f'\n{stamp} TSİ · {source}')
                payload = json.dumps(dict(chat_id=chat,text=msg)).encode()
                from urllib.request import Request
                req = Request(f'https://api.telegram.org/bot{token}/sendMessage',
                              data=payload,headers={'Content-Type':'application/json'})
                done.add(symbol)
                with urlopen(req,timeout=10) as resp:
                    if json.load(resp).get('ok'):
                        with db:
                            db.execute('INSERT OR REPLACE INTO sent VALUES (?,?)',(symbol,end))
            except Exception as exc:
                print('PROP',symbol,type(exc).__name__,flush=True)
            time.sleep(1)
        time.sleep(15)
