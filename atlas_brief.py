"""Turkish market notes using the local Gate, news and BLS feeds."""
from collections import deque
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3

TR = timezone(timedelta(hours=3))
history = deque(maxlen=240)
last_check = 0


def local(ts):
    return datetime.fromtimestamp(ts, TR)


def agenda(now):
    import atlas_feed as feed
    tomorrow = local(now).date() + timedelta(days=1)
    lines = [f"📅 Yarın · {tomorrow:%d.%m} TSİ"]
    stamp = feed.health.get('BLS')
    if isinstance(stamp, (float, int)) and 0 <= now-stamp < 3900:
        entries = [(t,title) for t,title in feed.calendar[:] if local(t).date() == tomorrow]
        for t,title in entries[:6]:
            lines.append(f"{local(t):%H:%M} ABD · {title[:110]}")
        if not entries:
            lines.append('ABD Çalışma İstatistikleri Bürosu takviminde kayıt yok.')
        lines.append('https://www.bls.gov/schedule/')
    else:
        lines.append('ABD BLS takvimi güncel değil veya erişilemiyor.')
    path = Path('runtime/listing_radar.sqlite')
    if path.is_file():
        db = sqlite3.connect(path.resolve().as_uri()+'?mode=ro', uri=True, timeout=.2)
        try:
            rows = [json.loads(r[0]) for r in db.execute('SELECT payload FROM openings')]
            for e in sorted(rows, key=lambda x:x.get('opening') or 0):
                if e.get('opening') and local(e['opening']).date() == tomorrow and len(lines)<13:
                    lines.append(f"{local(e['opening']):%H:%M} {e['source']} · {e['title'][:100]}\n{e['url']}")
        finally:
            db.close()
    return '\n'.join(lines)


def note(now):
    import atlas_global as news
    lines = [f"📊 Gate vadeli · {local(now):%H:%M} TSİ"]
    changes = {}
    samples = list(history)
    for asset in ('BTC','ETH'):
        points = [(t,q[asset]) for t,q in samples if asset in q]
        if not points or not 0 <= now-points[-1][0] < 45:
            lines.append(asset+' fiyatı güncel değil.')
            continue
        t, price = points[-1]
        base = next((v for ts,v in points if abs(ts-(t-900)) <= 15), None)
        detail = '15 dk veri birikiyor'
        if base:
            changes[asset] = 100*(price/base-1)
            detail = f"15 dk {changes[asset]:+.2f}%"
        lines.append(f"{asset} {price:,.2f} USDT · {detail}")
    if len(changes)==2:
        b, e = changes['BTC'], changes['ETH']
        if b*e > 0:
            lines.append('İki varlık da '+('geriledi.' if b<0 else 'yükseldi.'))
        elif b*e < 0:
            lines.append('BTC ve ETH farklı yönlerde hareket etti.')
    events = [e for e in news.recent if e.get('confirmed') and 0 <= now-e['published'] <= 3600 and 'BTC' in e.get('impact',{})]
    if not events:
        lines.append('Son saat için teyitli bir BTC haber eşleşmesi yok. Hareketin nedeni belirsiz.')
    for event in sorted(events,key=lambda z:z['published'],reverse=True)[:2]:
        t = event['published']
        lines.append(f"{local(t):%H:%M} · {event['label']} · {event['subject'][:60]}")
        cause, counter, _ = news.CHANNELS[event['channel']]
        lines.append(f'Olası etki · {cause}. {counter}.')
        prior = [v['BTC'] for ts,v in samples if 0<=t-ts<=30 and 'BTC' in v]
        if prior and samples and 'BTC' in samples[-1][1] and t<samples[-1][0]<=now<samples[-1][0]+45:
            lines.append(f"Yayından bu yana BTC {100*(samples[-1][1]['BTC']/prior[-1]-1):+.2f}%.")
        for source,item in list(event['sources'].items())[:2]:
            lines.append(f"{source} · {item['title'][:100]}\n{item['url']}")
    if events:
        lines.append('Zamanlama tek başına neden göstermez.')
    return '\n'.join(lines), changes


def brief_ready(now,d):
    import atlas_outlook
    minute=local(now).minute
    return 2<=minute<10 and (atlas_outlook.complete(d,now) or minute>=7)


def tick(now, d, put):
    global last_check
    if now-last_check < 10:
        return
    last_check = now
    prices = {}
    for asset in ('BTC','ETH'):
        q = (d or {}).get('GateWS',{}).get(asset+'_USDT',{})
        if q.get('fresh') and 0<=now-q.get('trades',0)<30:
            price = float(q.get('price') or q.get('last') or 0)
            if price>0:
                prices[asset] = price
    history.append((now,prices))
    stamp = local(now)
    text, changes = note(now)
    if stamp.hour == 21 and stamp.minute < 10:
        put(f'research/agent/market/agenda/{stamp:%Y%m%d}', agenda(now), priority=1)
    if prices and brief_ready(now,d):
        import atlas_outlook
        if (d or {}).get('GateREST'):
            text += '\n\n'+atlas_outlook.dashboard(d,now)
        put(f'research/agent/market/brief/{stamp:%Y%m%d%H}',text,priority=2)
    elif abs(changes.get('BTC',0)) >= 1.5:
        put(f'research/agent/market/btc-move/{int(now//1800)}',text,priority=1)
