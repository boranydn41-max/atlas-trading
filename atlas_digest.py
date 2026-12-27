"""Read-only dashboard additions."""
import json
from pathlib import Path
from atlas_radar import rank

def lines(d):
    now=d['utc']
    data=d['macro']
    providers=d['providers']
    out=['## Canlı radar ve veri kapsamı']
    try:
        scan=json.loads(Path('runtime/radar.json').read_bytes())
        if not 0<=now-scan['utc']<150:raise ValueError()
        rows=rank(scan['rows'],now)
        out.append(f"{scan['count']} USDT paritesi · {len(rows)} güncel ayrıntı · {len(scan['pumps'])} paritede en az %20 yükseliş")
        if scan.get('newMarkets'):out.append('İlk kez gözlenen pariteler · '+', '.join(list(scan['newMarkets'])[:10]))
        for r in rows[:12]:
            x=r['micro']
            out.append(f"- {r['symbol']} · {r['stage']} · {r['state']} · {r['score']} puan · CVD {x['cvd']:g} ({x['samples']} işlem) · "+', '.join(r['reasons']+r['risks']))
        if scan['errors']:out.append('Eksik sorgular · '+', '.join(scan['errors']))
    except (ValueError,KeyError,OSError):out.append('Güncel radar verisi eksik.')
    missing=[k for k in ('BTC.D','TOTAL','TOTAL2','TOTAL3','DXY','exchange_in','exchange_out','whale','unlock','listing','project') if k not in data]
    if not any(k.startswith('USDT.D:') for k in data):missing.append('USDT.D webhook')
    for k in ('DFEDTARU','CPIAUCSL','PCEPI','VIXCLS','DGS2','DGS10'):
        ref=providers.get('FRED:'+k)
        if isinstance(ref,dict) and 'delta' in ref:
            out.append(f"{ref['key']} · {ref['previous']} → {ref['date']} değişimi {ref['delta']:+.4g} (seri birimi)")
    if not d['BLS']:missing.append('BLS')
    for k in ('Bitcoin','supply'):
        if not isinstance(providers.get(k),dict):missing.append(k)
    for k in ('FED','CPI','PPI','PCE','VIX'):
        v=data.get('reference:'+k)
        if v:out.append(f"{k} · {v[1]:g} · {v[3]}")
        elif k not in data:missing.append(k)
    out.append('Eksik kaynak veya ölçüm · '+', '.join(missing))
    btc=providers.get('Bitcoin')
    if isinstance(btc,dict):
        out.append(f"BTC son blok · {btc['sample']} işlem örneği · {len(btc['outputs'])} büyük veya etiketli çıktı. Para üstü olabilir.")
    for k,v in d.get('performance',{}).items():
        out.append(f"{k} · {v['n']} kapanış · getiri {v['return']:.2%} · başarı {v['winRate']:.2%} · azami düşüş {v['dd']:.2%}")
    return out


