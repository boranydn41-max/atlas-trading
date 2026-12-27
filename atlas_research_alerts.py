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
