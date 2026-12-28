"""Telegram HTML and real, closed Gate candles for confirmed setups."""
from html import escape
from datetime import datetime,timezone,timedelta
import math,re
import atlas_research as research

def clock(t):
    return datetime.fromtimestamp(t,timezone(timedelta(hours=3))).strftime('%d.%m %H:%M:%S')

def num(value,fmt='.6g'):
    return format(value,fmt) if isinstance(value,(int,float)) and math.isfinite(value) else '—'

def dominance(d,now):
    g=d.get('providers',{}).get('cgGlobal') or {}
    lines=[]
    if 0<=now-g.get('t',0)<900:
        rsi=g.get('rsi',{}).get('5m',{})
        value=rsi.get('USDT') if 0<=now-(rsi.get('asOf') or 0)<600 else None
        lines.append(f"CG   USDT.D %{num(g.get('USDT'),'.2f')}   BTC.D %{num(g.get('BTC'),'.2f')}   RSI {num(value,'.1f')}")
    tv=d.get('TradingView',{})
    row=tv.get('USDT.D:5')
    if row and row[3]=='CRYPTOCAP:USDT.D' and 0<=now-row[0]<300:
        lines.append(f"TV   USDT.D %{row[1]:.2f}   RSI14 5m {num(row[2],'.1f')}")
    return lines or ['Güncel dominans verisi yok']

def caption(a,news=None):
    p=a['plan']
    icon='🟢' if a['side']>0 else '🔴'
    name=escape(a['symbol'].replace('_','/'))
    lines=[f"🚀 <b>ATLAS INTELLIGENCE · PAPER</b>",
           f"{icon} <b>{escape(a['kind'])} · {name} · {'LONG' if a['side']>0 else 'SHORT'}</b>",
           f"Yön araştırma puanı {escape(str(a.get('score','—'))[:24])}/100 · olasılık değildir · {int(p['lev'])}x · Net 1:{p['rr']:.2f}",
           f"Giriş {min(p['entry'],p['edge']):.8g} – {max(p['entry'],p['edge']):.8g}",
           f"🔴 SL {p['sl']:.8g}   🟢 TP1 {p['tp1']:.8g} · TP2 {p['tp2']:.8g} · TP3 {p['tp3']:.8g}",
           f"Teminat {p['margin']:.3f} · Planlanan risk %{100*p['risk']/a['cash']:.3f}",
           f"⏱ {clock(a['expires'])} TRT son giriş · "+('PROP · Kurallar teyitsiz' if a.get('profile')=='prop' else 'KRİPTO')]
    minutes=int(a.get('maxMinutes',60))
    horizon='SCALP' if minutes<=30 else 'SHORT TERM'
    lines.insert(2,f'<b>{horizon}</b> · azami {minutes} dk')
    lines.append(f"5m kapanış {a['frame']['c']:.8g} · yapı seviyesi {a['level']:.8g} · bağıl hacim {a['rv']:.2f}x")
    if a.get('advancedSignal'):lines.append('Maliyet sonrası ileri test filtresi geçti')
    if news:
        title,url=news
        if re.fullmatch(r'https://www.gate.com/announcements/article/\d+',url):
            lines.append(f'<a href="{url}">{escape(title[:120])}</a>')
    return '\n'.join(lines)

def picture(a,rows):
    f=a['frame']
    if not rows or len(rows)<20 or rows[-1][4]!=f['c']:raise ValueError('no matching chart')
    for t,o,h,l,c,v in rows:
        if not all(math.isfinite(z) for z in (t,o,h,l,c,v)) or not 0<l<=min(o,c)<=max(o,c)<=h or v<0:
            raise ValueError('invalid bar')
    return research.png(dict(symbol=a['symbol'],contract=True,frames={'5m':f},chart=rows,signal=dict(
        kind=a['kind'],direction='LONG' if a['side']==1 else 'SHORT',profile=a.get('profile','crypto'),
        level=a['level'],**a['plan'])))

def deliver(api,token,chat,text,signal,rows):
    text=caption(signal)
    return api(token,'sendMessage',chat_id=chat,text=text,parse_mode='HTML',
               disable_notification=False,link_preview_options={'is_disabled':True})


def send_chart(api,token,chat,item):
    data=picture(item['chartSignal'],item['candles'])
    if not data or len(data)>10_000_000:
        raise ValueError('chart size')
    return api(token,'sendPhoto',chat_id=chat,photo=data,disable_notification='true',
               reply_parameters='{"message_id":%d,"allow_sending_without_reply":true}' % item['parent'])
