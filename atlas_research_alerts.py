"""Observation-only alerts. No order or paper entry permissions."""
import math

COOLDOWN=1800
MAX_PER_SCAN=3
# Uncalibrated initial research thresholds; not a trading strategy.
MIN_VOLUME=100_000
MAX_SPREAD=50
MOVE=2.0
SLOW_MOVE=.5
ROLLING_VOLUME_CHANGE=.005

def wide(pool,stamp,now,history):
    if not 0<=now-stamp<=90:return
    # Shared budget for wide and tracked alerts during correlated moves.
    slots=min(MAX_PER_SCAN,6-sum(0<=now-t<300 for t in history.values()))
    if slots<=0:return
    candidates=[]
    for symbol,market in pool.items():
        if not symbol.endswith('_USDT') or not market:continue
        venue=max(market,key=lambda k:(market[k].get('burst') or {}).get('move',0))
        if not market[venue].get('burst') and 'future' in market:venue='future'
        x=market[venue]
        burst=x.get('burst') or {}
        impulse=0<=now-burst.get('time',0)<30 and burst.get('move',0)>=.6
        if not x.get('observed') and not impulse:continue
        try:
            move,growth,volume,spread,day=(float(x[k]) for k in ('move','growth','volume','spread','day'))
        except (ValueError,TypeError,KeyError):continue
        if not all(map(math.isfinite,(move,growth,volume,spread,day))):continue
        if volume<MIN_VOLUME or not 0<=spread<=MAX_SPREAD:continue
        if not (impulse or move>=MOVE or (move>=SLOW_MOVE and growth>=ROLLING_VOLUME_CHANGE)):continue
        if now-history.get(symbol,0)<COOLDOWN:continue
        candidates.append((burst['move'] if impulse else move,symbol,day,growth,spread,impulse,venue))
    for move,symbol,day,growth,spread,impulse,venue in sorted(candidates,reverse=True)[:slots]:
        history[symbol]=now
        window='WS işlem akışı (≤60 sn)' if impulse else 'Son ticker araligi'
        text=(f'EARLY WATCH · RADAR IZLEME - {symbol} · {venue}\n'
              f'{window} fiyat: +%{move:.2f} | 24 saat degisim: %{day:.2f}\n'
              f'24 saatlik kayan hacim degisimi: %{growth*100:+.2f} | spread: {spread:.1f} bp\n'
              'Kayan hacim degisimi anlik islem hacmi degildir. '
              'Kontrat/teknik teyit bekleniyor. Islem sinyali degildir.')
        yield f'research-watch/wide/{symbol}/{int(stamp)}',text
    for key,t in list(history.items()):
        if now-t>86400:history.pop(key,None)

def tracked(ident,label,row,card,now,history):
    if not 0<=now-row['checked']<150 or now-history.get(ident,0)<COOLDOWN:return
    history[ident]=now
    risks=', '.join(card.get('risks',[])) or '-'
    need=', '.join(card.get('need',[])) or '-'
    text=(f'ARASTIRMA IZLEME - {ident}\n{label}\n'
          f'Puan: {card["score"]}/100 (olasilik degil)\n'
          f'Eksik teyit: {need}\nRiskler: {risks}\n'
          'Islem sinyali veya emir onayi degildir.')
    return f'research-watch/tracked/{ident}/{int(row["checked"])}',text


PUMP_LEVELS=(10,20,30,50,75,100,150,200,300,500)

def pump_milestones(pool,stamp,now,active,history):
    """Fresh verified perpetual ticker observations, not entry signals.
    Caller records only queued milestones. No deep-analysis dependency.
    """
    if not 0<=now-stamp<=45 or not active:return []
    candidates=[]
    for symbol,market in pool.items():
        if symbol not in active or not symbol.endswith('_USDT'):continue
        x=market.get('future') or {}
        try:
            day,price,volume,spread=(float(x[k]) for k in ('day','last','volume','spread'))
        except (KeyError,TypeError,ValueError):continue
        if not all(map(math.isfinite,(day,price,volume,spread))):continue
        if price<=0 or volume<=0 or spread<0:continue
        level=max((v for v in PUMP_LEVELS if day>=v),default=0)
        if not level:continue
        previous=history.get(symbol,{})
        if now-previous.get('t',0)<86400 and level<=previous.get('level',0):continue
        # High spread/low liquidity does not hide market events; label the limitation.
        risk=' · Düşük likidite/geniş spread' if volume<100000 or spread>50 else ''
        text=(f'🚨 <b>ATLAS · PUMP RADARI</b>\n'
              f'<b>{symbol.replace("_","/")} · 24s +%{day:.2f}</b>\n'
              '━━━━━━━━━━━━━━━\n'
              f'Eşik: +%{level} · Gate USDT perpetual\n'
              f'Fiyat: {price:.8g} · 24s kotasyon hacmi: {volume:,.0f}\n'
              f'Spread: {spread:.1f} bp{risk}\n'
              'Derin analiz için öncelikli inceleme. Bu bir piyasa hareketi uyarısıdır; giriş veya LONG/SHORT emri değildir.')
        candidates.append((level,day,symbol,text))
    return sorted(candidates,reverse=True)


def early_band(pool,stamp,now,active,minimum=10,maximum=30):
    """Every fresh verified perpetual in the +10..30% band, regardless of entry eligibility."""
    if not 0<=now-stamp<=45 or not active:return []
    out=[]
    for symbol,market in pool.items():
        if symbol not in active or not symbol.endswith('_USDT'):continue
        x=market.get('future') or {}
        try:day,price,volume,spread,move,growth=(float(x[k]) for k in ('day','last','volume','spread','move','growth'))
        except (KeyError,TypeError,ValueError):continue
        if not all(map(math.isfinite,(day,price,volume,spread,move,growth))):continue
        if not (minimum<=day<=maximum and price>0 and volume>0 and spread>=0):continue
        b=x.get('burst') or {}
        try:
            burst=bool(0<=now-float(b.get('time',0))<30 and float(b.get('move',0))>=.6 and float(b.get('cvd',0))>0 and int(b.get('samples',0))>=20)
        except (TypeError,ValueError,OverflowError):burst=False
        observed=bool(x.get('observed'))
        # Rolling 24h quote volume change is NOT a short-window volume ratio.
        acceleration=bool(burst or (observed and ((move>=.5 and growth>=.001) or (move>=0 and growth>=.005))))
        out.append(dict(symbol=symbol,day=day,price=price,volume=volume,spread=spread,move=move,
                        growth=growth,observed=observed,burst=burst,acceleration=acceleration,
                        liquid=volume>=100000 and spread<=50))
    return sorted(out,key=lambda z:(z['acceleration'],z['burst'],z['move'],z['growth']),reverse=True)

def early_events(candidates,history,now):
    """Observation notifications only. No late alerts, no entry recommendation."""
    for z in candidates:
        if not z['liquid'] or not z['acceleration']:continue
        old=history.get(z['symbol'],{})
        level=20 if z['day']>=20 else 10
        if now-old.get('t',0)<21600 and (level<=old.get('level',0) or now-old.get('t',0)<1800):continue
        yield z,level

def early_text(z,stamp,news=(),social=None,cap=None):
    from html import escape
    from datetime import datetime,timezone,timedelta
    symbol=escape(z['symbol'].replace('_','/'))
    lines=['⚡ <b>ATLAS · ERKEN MOMENTUM</b>',f'<b>{symbol} · 24s +%{z["day"]:.2f}</b>',
           '━━━━━━━━━━━━━━━','<b>📊 Ölçülen piyasa verisi</b>',
           f'Fiyat: {z["price"]:.8g} · 24s kotasyon hacmi: {z["volume"]:,.0f}',
           f'Spread: {z["spread"]:.1f} bp']
    if z['observed']:
        lines.extend([f'Son ticker aralığı fiyat: %{z["move"]:+.2f}',
                      f'Kayan 24s hacim değişimi: %{100*z["growth"]:+.3f} (anlık hacim oranı değil)'])
    if z['burst']:lines.append('Güncel WS alıcı yönlü işlem patlaması (en az 20 işlem).')
    lines.append('<b>🔎 Temel ve haber araştırması</b>')
    if cap:
        for k,label in [('market_cap','MC'),('fully_diluted_valuation','FDV'),('circulating_supply','Dolaşım')]:
            v=cap.get(k)
            if isinstance(v,(float,int)) and math.isfinite(v):lines.append(f'{label}: {v:,.0f}')
    if news:
        for n in news[:2]:
            lines.append(escape(str(n.get('source',''))+' · '+str(n.get('title',''))+' · '+str(n.get('url','')))[:650])
    else:lines.append('Erişilen kaynaklarda güncel katalizör eşleşmesi yok; haber olmadığı anlamına gelmez.')
    lines.append('Sosyal: '+(' · '.join(escape(k)+f' {v.get("current",0)} özgün örnek' for k,v in social.items()) if social else 'güncel doğrulanmış kimlikle X/Reddit örneği yok'))
    lines.extend(['Derin teknik/akış araştırması önceliklendirildi. Giriş teyidi henüz yok.',
                  datetime.fromtimestamp(stamp,timezone(timedelta(hours=3))).strftime('Veri: %d.%m %H:%M:%S TRT'),
                  'Piyasa gözlemi · İşlem önerisi değildir.'])
    return '\n'.join(lines)
