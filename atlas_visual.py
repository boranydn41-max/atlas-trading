"""Telegram HTML and real, closed Gate candles for confirmed setups."""
from html import escape
from datetime import datetime,timezone,timedelta
import math,re
import atlas_research as research

def clock(t):
    return datetime.fromtimestamp(t,timezone(timedelta(hours=3))).strftime('%d.%m %H:%M:%S')

def caption(a,news=None):
    p=a['plan']
    entry=p['entry']
    side=a['side']
    direction='🟢 LONG' if side>0 else '🔴 SHORT'
    label='Direnç kırıldı' if side>0 else 'Destek kırıldı'
    name=escape(a['symbol'].replace('_','/'))
    account='◆ PROP FIRM · 2.000 USD' if a.get('profile')=='prop' else '◈ CRYPTO GROWTH'
    lines=[f"<b>{account}  /  PAPER</b>",f"<b>{direction}   {name}   ·   {escape(a['kind'])}</b>",
           f"5m + 1m teyit   |   {p['lev']}x senaryo   |   {label} <code>{a['level']:.8g}</code>",
           '',f"🔵 <b>Giriş</b>  <code>{min(entry,p['edge']):.8g} – {max(entry,p['edge']):.8g}</code>"]
    for key in ('sl','tp1','tp2','tp3'):
        v=p.get(key)
        if v is None:continue
        lines.append(f"{'🔴' if key=='sl' else '🟢'} <b>{key.upper()}</b>  <code>{v:.8g}</code>   {side*(v/entry-1)*100:+.2f}%")
    lines.extend(['',f"<b>Risk / getiri</b>  1 ∶ {p['rr']:.2f} net TP2  ·  {p['costBp']:.1f} bp maliyet",
        f"{p['contracts']:g} kontrat · {p['qty']:.7g} birim · {p['margin']:.3f} USDT teminat",
        f"Hesap riski <b>%{100*p['risk']/a['cash']:.3f}</b>  ({p['risk']:.4g} USDT)",
        '',f"Hacim {a['rv']:.2f}× · üst yön ve net akış uyumlu · sonraki 1m teyidi",
        f"Defter {p['age']} sn · 5m kapanışı {p['barAge']} sn önce"])
    facts=a.get('facts',{})
    parts=[f'{label} {facts[k]:+.{precision}{fmt}}' for k,label,precision,fmt in (
        ('cvd','CVD',4,'g'),('pressure','Akış',2,'f'),('oi','OI',2,'%'),
        ('rate','Funding',3,'%'),('spotDelta','Spot Δ',4,'g'),('spread','Spread bp',1,'f')) if k in facts]
    if parts:lines.append(' · '.join(parts))
    if a.get('repeat'):
        h=a['repeat']
        lines.append(f"180 gün · ≥2× {h['count']} ayrı hareket · ≥3× {h['threeX']} · {h['hours']}/4320 saat")
    if a.get('additional'):lines.append(escape(a['additional']))
    if news:
        title,url=news
        if re.fullmatch(r'https://www.gate.com/announcements/article/\d+',url):
            lines.append(f'<a href="{url}">{escape(title[:92])}</a>')
    elif not a.get('additional'):lines.append('Doğrulanmış ek haber yok.')
    lines.append(f"<b>{clock(a['sent'])} → {clock(a['expires'])} TRT</b> · giriş geçerliliği")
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
    try:photo=picture(signal,rows)
    except Exception:photo=None
    # Telegram applies its caption limit after HTML parsing.
    from html import unescape
    def fits(value):
        return len(unescape(re.sub('<[^>]*>','',value)).encode('utf-16-le'))<=2048
    if photo and not fits(text) and signal.get('plan'):
        lines=text.splitlines()
        essential=lines[:12]
        if lines and lines[-1] not in essential:essential.append(lines[-1])
        # Keep complete HTML lines, never cut inside a tag.
        compact='\n'.join(essential)
        if fits(compact):text=compact
    if photo and fits(text):
        import atlas_telegram as tg
        try:return api(token,'sendPhoto',chat_id=chat,caption=text,parse_mode='HTML',photo=photo)
        except tg.BotError as exc:
            if 'HTTP 400 ' not in str(exc):raise
    return api(token,'sendMessage',chat_id=chat,text=text,parse_mode='HTML',link_preview_options={'is_disabled':True})
