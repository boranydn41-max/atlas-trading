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
           f"Araştırma {a.get('score','—')}/100 · {p['lev']}x · Net 1:{p['rr']:.2f}",
           f"Giriş {min(p['entry'],p['edge']):.8g} – {max(p['entry'],p['edge']):.8g}",
           f"🔴 SL {p['sl']:.8g}   🟢 TP1 {p['tp1']:.8g} · TP2 {p['tp2']:.8g} · TP3 {p['tp3']:.8g}",
           f"Teminat {p['margin']:.3f} · Planlanan risk %{100*p['risk']/a['cash']:.3f}",
           f"⏱ {clock(a['expires'])} TRT son giriş · "+('PROP · Kurallar teyitsiz' if a.get('profile')=='prop' else 'KRİPTO')]
    if news:
        title,url=news
        if re.fullmatch(r'https://www.gate.com/announcements/article/\d+',url):
            lines.append(f'<a href="{url}">{escape(title[:120])}</a>')
    return '\n'.join(lines)

def card_image(a,rows=None):
    from PIL import Image,ImageDraw,ImageFont
    from io import BytesIO
    from functools import lru_cache
    signal=bool(a.get('plan'))
    p=a.get('plan') or {}
    f=a['frame']
    x=a.get('facts',{})
    green,red,blue,light,muted='#4BE5B0','#FF7488','#72BEFF','#F2F6FF','#A4B7D0'
    color=green if a['side']>0 else red
    im=Image.new('RGB',(1080,1920),'#091321')
    pen=ImageDraw.Draw(im)
    @lru_cache(None)
    def font(size,bold):
        return ImageFont.truetype('DejaVuSans'+('-Bold' if bold else '')+'.ttf',size)
    def line(y,text,size=36,fill=light,bold=False,left=64):
        text=' '.join(str(text).split())[:128]
        while size>26 and pen.textlength(text,font=font(size,bold))>1016-left:size-=2
        while pen.textlength(text,font=font(size,bold))>1016-left:text=text[:-2]+'…'
        pen.text((left,y),text,font=font(size,bold),fill=fill,anchor='lt')
    def panel(y,h,title):
        pen.rounded_rectangle((34,y,1046,y+h),28,'#122239')
        line(y+26,title,31,blue,True)
    line(45,'◆  ATLAS INTELLIGENCE     /     4.0',35,blue,True)
    line(114,('▲ ' if a['side']>0 else '▼ ')+a['kind']+'   '+a['symbol'].replace('_','/'),54,color,True)
    profile='PROP • Firma kuralları teyitsiz' if a.get('profile')=='prop' else 'KRİPTO'
    line(198,('TEYİTLİ PAPER   /   '+profile) if signal else 'ARAŞTIRMA   /   GİRİŞ TEYİDİ YOK',34,muted,True)
    line(263,f"Araştırma {a.get('score','—')}/100    •    Fiyat {num(p.get('entry',f['c']),'.8g')}    •    24s {num(a.get('day'),'+.2f')}%",38)
    if signal:
        panel(340,512,'01     İŞLEM SENARYOSU    /    USDT')
        line(416,f"●  Giriş    {min(p['entry'],p['edge']):.8g} – {max(p['entry'],p['edge']):.8g}",44,blue,True)
        line(491,f"{p['lev']}x    •    Teminat {p['margin']:.3f}    •    Net TP2   1:{p['rr']:.2f}")
        for i,k in enumerate(('sl','tp1','tp2','tp3')):
            line(565+70*(i//2),f"●  {k.upper()}   {p[k]:.8g}",39,red if not i else green,True,64+480*(i%2))
        line(714,f"Planlanan hesap riski   %{100*p['risk']/a['cash']:.3f}   /   {p['risk']:.4g} USDT",35)
        line(778,f"Maliyet {p['costBp']:.1f} bp   •   Tahmini tasfiye tamponu %{num(p.get('liquidationBufferPct'),'.2f')}",31,muted)
    else:
        panel(340,512,'01     KAPANMIŞ MUMLAR    /    5m')
        chart=Image.open(BytesIO(research.png(rows))).convert('RGB')
        chart.thumbnail((936,420))
        im.paste(chart,((1080-chart.width)//2,410))
    panel(880,384,'02     TEKNİK VERİLER    /    5m')
    line(961,f"RSI {num(f.get('rsi'),'.1f')}     CVD {num(x.get('cvd'),'+.4g')}     Hacim {a['rv']:.2f}×")
    line(1031,f"OI {num(x.get('oi'),'.5g' if a.get('profile')=='prop' else '+.2%')}     Funding {num(x.get('rate'),'+.3%')}")
    line(1101,f"Destek {num(f.get('support'))}    /    Direnç {num(f.get('resistance'))}")
    line(1171,'   •   '.join(label+(' ↑' if f[k]>0 else ' ↓') for k,label in [('bos','BOS'),('choch','CHoCH'),('retest','Retest')] if f.get(k)) or 'Yeni yapı kırılımı yok',36,color,True)
    panel(1290,274,'03     TEMEL ARAŞTIRMA')
    cap=a.get('cap') or {}
    line(1366,f"Değer $ {num(cap.get('market_cap'))}   FDV {num(cap.get('fully_diluted_valuation'))}   Dolaşım {num(cap.get('circulating_supply'))}" )
    h=a.get('repeat')
    line(1430,f"180 gün   •   {h['count']} bağımsız ≥2×   /   {h['threeX']} ≥3×" if h else '180 gün   •   Tekrarlayan hareket teyitsiz')
    line(1494,a.get('additional') or 'Haber veya sosyal artış teyitsiz',31,muted)
    panel(1590,212,'04     MAKRO PİYASA    /    DOMİNANS')
    for i,v in enumerate(a.get('dominance',[])[:2]):line(1665+60*i,v,34)
    line(1842,clock(a['sent'])+' TRT     •     '+('Giriş sonu '+clock(a['expires']) if signal else 'Puan kâr olasılığı değildir'),30,muted)
    out=BytesIO()
    im.save(out,'PNG',compress_level=2)
    return out.getvalue()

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
    try:
        photo=card_image(signal)
        if rows:
            from PIL import Image
            from io import BytesIO
            try:
                chart=Image.open(BytesIO(picture(signal,rows)))
                combined=Image.new('RGB',(1100,2650),'#091321')
                combined.paste(Image.open(BytesIO(photo)),(10,0))
                combined.paste(chart,(0,1920))
                buf=BytesIO()
                combined.save(buf,'PNG',compress_level=2)
                photo=buf.getvalue()
            except (ValueError,KeyError,TypeError,OSError):pass
    except Exception:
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
