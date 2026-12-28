"""Optional private Telegram chat. Never log URLs or credentials."""
import json, os, time, urllib.request
from pathlib import Path
import storage
import atlas_radar as radar

def fmt(r):
    x=r['micro']
    side='LONG' if r['side']==1 else 'SHORT'
    evidence=', '.join(r['reasons']) or 'teyit yok'
    opposite=', '.join(r['risks']) or 'belirgin engel yok'
    return (f"{r['symbol']} {side} 5m {r['price']:.8g} · {r['stage']} · {r['state']} · puan {r['score']}\n"
            f"{evidence} · Karşıt {opposite}\nBölge {r['zone'][0]:.8g}–{r['zone'][1]:.8g} "
            f"SL {r['sl']:.8g} hedef {r['tp']:.8g}\nSpread {x['spread']:.2f} bp, kayma 2 bp/yön, "
            f"komisyon {x.get('fee','eksik')}, funding {x.get('rate','eksik')}, CVD {x['cvd']:g} ({x['samples']} işlem)")

def report(d,cmd,now):
    rows=radar.rank(radar.latest.get('rows',[]),now)
    if cmd=='/performans':
        return '\n'.join(f"{k} · {v['n']} işlem · net {v['net']:.5f} USDT · başarı {v['winRate']:.1%} · PF {v['pf']} · DD {v['dd']:.2%}" for k,v in d['performance'].items()) or 'Yeni kapanış yok'
    if cmd in ('/long','/short','/pump'):
        rows=[r for r in rows if r['state']!=radar.WAIT and (r['side']==(-1 if cmd=='/short' else 1))]
    if cmd=='/short':rows=[r for r in rows if r['state']==radar.OK]
    if cmd=='/pump':
        rows=[r for r in rows if r['stage']!='geç hareket' and r['micro'].get('spotDelta',0)>0]
    prices=' · '.join(f"{s.split('_')[0]} {q['last']:g}" for s,q in d['GateWS'].items() if q.get('fresh'))
    return (f"Atlas SANAL · {d['balance']:.4f} USDT · {len(d['positions'])} açık · {len(rows)} inceleme\n"
        +(details(d,now) if cmd in ('/rapor','/durum') else '')+(prices or 'Güncel ana akış eksik')+'\n'+('\n'.join(map(fmt,rows[:4])) or 'Güncel aday yok'))

def alerts(d,now,include_radar=True):
    if include_radar:
        for r in radar.rank(radar.latest.get('rows',[]),now):
            if r['state'] in (radar.OK,radar.PENDING):
                yield f"{r['symbol']}/{r['bar']}/{r['state']}",fmt(r)
    for symbol,bar in d.get('breakouts',{}).items():
        if 0<=now-bar<120:
            yield f'break/{symbol}/{bar}',f'{symbol} · 5m hacimli kırılım · göreli hacim ≥ 2, ADX ≥ 25'
    for ts,source,asset,importance,bias,verified,title in d.get('news',[]):
        if verified and importance==3 and 0<=now-ts<300:
            yield f'news/{ts}/{asset}',f'Önemli haber · {asset} · {source}\n{title}'
    for e in d['signals']:
        if e['event'] not in ('open','SL','TP') or now-e['t']>300:continue
        p=e.get('position') or e['plan']
        action={'open':'Açıldı','SL':'Stop ile kapandı','TP':'Hedefte kapandı'}[e['event']]
        result=f" · Net {e['net']:+.6f} USDT" if 'net' in e else ''
        yield str(e['t'])+e['symbol']+e['event'],(
            f"{e['symbol']} — PAPER {'LONG' if p['side']==1 else 'SHORT'} — {p.get('n',e.get('n'))}m\n"
            f"{action} · {time.strftime('%H:%M:%S UTC',time.gmtime(e['t']))}{result}\n"
            f"Giriş {p['entry']:.8g} · Stop {p['sl']:.8g} · Hedef {p['tp']:.8g}"
            +(f" · Çıkış {e['price']:.8g}" if e['event']!='open' else ''))


import re, urllib.error

_secret=None

def enabled():
    return bool(_secret or os.getenv('ATLAS_TG_TOKEN'))

def clipboard():
    global _secret
    _secret=read_clipboard('Bot bilgisini',r'[0-9]+:[A-Za-z0-9_-]{25,}')

def read_clipboard(label,pattern,optional=False):
    import tkinter as tk, msvcrt
    root=tk.Tk()
    root.withdraw()
    try:
        while True:
            print(label,"panoya kopyalayın, yapıştırmadan Enter'a basın (pano temizlenir).","Esc: atla" if optional else "",flush=True)
            while True:
                key=msvcrt.getwch()
                if optional and key=='\x1b':return None
                if key=='\r':break
                if key=='\x03':raise KeyboardInterrupt
            try:
                value=root.clipboard_get().strip()
                if re.fullmatch(pattern,value):
                    root.clipboard_clear()
                    return value
            except tk.TclError:
                pass
            print('Pano okunamadı veya biçim geçersiz.')
    finally:
        root.destroy()

def details(d,now):
    tv=d.get('TradingView',{})
    def value(n):
        row=tv.get(f'USDT.D:{n}')
        if not row or row[3]!="CRYPTOCAP:USDT.D" or not 0<=now-row[0]<60*n:return '—'
        return f'{row[2]:.5g} ({int(now-row[0])} sn)'
    lines=['TradingView · USDT.D RSI14 (70/30) '+' · '.join(f'{label} {value(n)}' for label,n in zip(('5m','15m','1h','4h','1D'),(5,15,60,240,1440)))]
    for k in ('BTC.D','DXY','TOTAL','TOTAL2','TOTAL3'):
        row=tv.get(k)
        if row:lines.append(f'TV {k} {row[1]:.6g} · {int(now-row[0])} sn')
    from atlas_sources import summary
    try:lines.extend(summary(d.get('providers',{}),now))
    except (ValueError,TypeError,KeyError,AttributeError):lines.append('Referans verisi eksik')
    scan=d.get('status',{}).get('chartScan')
    if scan:lines.append('Gate 5m · '+str(scan))
    cg=d.get('providers',{}).get('CoinGecko')
    if isinstance(cg,dict) and 0<=now-cg['checked']<=310:
        lines.append(f"CoinGecko ilk 125 ({int(now-cg['oldest'])} sn) · BTC %{cg['btcPct']:.2f} · USDT %{cg['usdtPct']:.2f}")
    broad=d.get('macro',{}).get('reference:BroadUSD')
    if broad:lines.append(f"BroadUSD {broad[1]:g} · {broad[3]}")
    for symbol,q in d.get('GateWS',{}).items():
        if q.get('fresh') and all(k in q for k in ('oi','cvd','rate')):
            lines.append(f"{symbol} OI {q['oi']:g} · CVD {q['cvd']:g} · funding {q['rate']:.4%}")
    return '\n'.join(lines)+'\n'

class BotError(Exception):pass

def api(token,method,**args):
    import uuid
    from atlas_sources import NoRedirect
    if method=='sendPhoto':
        tag=uuid.uuid4().hex
        photo=args.pop('photo')
        body=''.join(f'--{tag}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n' for k,v in args.items())
        body+=(f'--{tag}\r\nContent-Disposition: form-data; name="photo"; filename="atlas.png"\r\nContent-Type: image/png\r\n\r\n')
        payload=body.encode()+photo+f'\r\n--{tag}--\r\n'.encode()
        mime='multipart/form-data; boundary='+tag
    else:
        payload=json.dumps(args).encode()
        mime='application/json'
    req=urllib.request.Request('https://api.telegram.org/bot'+token+'/'+method,payload,{'Content-Type':mime})
    try:
        with urllib.request.build_opener(NoRedirect).open(req,timeout=28) as res:
            if res.status!=200:raise BotError('HTTP '+str(res.status))
            data=json.load(res)
        if data.get('ok') is True:
            result=data['result']
            if method.startswith('send') and (not isinstance(result,dict) or type(result.get('message_id'))!=int or result['message_id']<=0):
                raise BotError('message_id eksik')
            return result
        code=data.get('error_code')
        if code==429:
            error=BotError('Telegram HTTP 429')
            try:error.retry_after=max(1,int(data['parameters']['retry_after']))
            except (TypeError,ValueError,KeyError):error.retry_after=60
            raise error
    except urllib.error.HTTPError as exc:
        code=exc.code
        if code==429:
            error=BotError('Telegram HTTP 429')
            try:error.retry_after=max(1,int(json.load(exc)['parameters']['retry_after']))
            except Exception:error.retry_after=60
            finally:exc.close()
            raise error from None
        exc.close()
    reason={400:'istek veya sohbet kimliği geçersiz',401:'kimlik doğrulanamadı',
            403:'bot engelli veya erişim yok',404:'bot adresi geçersiz',
            409:'webhook veya başka polling oturumu etkin',429:'istek sınırı'}.get(code,'Telegram servis hatası')
    raise BotError(f'{method} HTTP {code if isinstance(code,int) else "?"} · {reason}')

published=None

def snapshot(now):
    try:
        d=json.loads(Path('runtime/atlas.json').read_bytes())
        if d.get('pid')!=os.getpid() or not published or d.get('started')!=published[2]:return
        if 0<=now-d['utc']<15 and all(k in d for k in ('balance','positions','GateWS','signals','performance')):return d
    except (OSError,ValueError,KeyError,TypeError):pass

def run(status):
    import atlas_dispatch
    atlas_dispatch.run(status)
