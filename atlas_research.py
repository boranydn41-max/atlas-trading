"""Read-only research presentation. No order API."""
import json, re, sqlite3, subprocess, tempfile, time
from pathlib import Path
import atlas_radar as radar
import atlas_discovery as discovery


def utc(t):
    return time.strftime('%Y-%m-%d %H:%M:%S',time.gmtime(t)) if t else '—'


def png(r):
    label=r.get('interval','5m')
    step=next(n*60 for n,k in radar.layers.periods.items() if k==label)
    f=r['frames'][label]
    rows=r['chart']
    if len(rows)<2 or rows[-1][0]+step!=f['t'] or any(b[0]-a[0]!=step for a,b in zip(rows,rows[1:])):
        raise ValueError('chart gap')
    from cloud_chart import render
    return render(r,step)


def lookup(symbol):
    if not re.fullmatch(r'\w{1,36}',symbol):raise ValueError('symbol')
    s=symbol if '_' in symbol else symbol+'_USDT'
    for r in radar.rank(radar.latest.get('rows',[]),time.time()):
        if r['symbol']==s:return r
    pool=radar.screen(radar.get(radar.S+'tickers'),radar.get(radar.F+'tickers'),{},time.time())
    return radar.detail(s,pool[s])[0]


def dexlink(pair):
    return 'https://dexscreener.com/'+pair['pair'].replace(':','/')


def chart_request(symbol,label):
    if not re.fullmatch(r'\w{1,36}',symbol):raise ValueError('symbol')
    s=symbol if '_' in symbol else symbol+'_USDT'
    n=next(n for n,k in radar.layers.periods.items() if k==label)
    for base in (radar.F,radar.S):
        rows=[]
        try:f=radar.layers.technical(base,s,n,rows)
        except (ValueError,KeyError,IndexError,OSError):continue
        direction=f['trend']
        return dict(symbol=s,interval=label,contract=base==radar.F,frames={label:f},chart=rows,
            zone=[f['c']-.3*f['atr'],f['c']+.3*f['atr']] if direction else None,
            sl=f['c']-direction*1.5*f['atr'] if direction else None)
    raise ValueError('history')


def daily(day):
    with sqlite3.connect('file:atlas.sqlite?mode=ro',uri=True) as db:
        rows=[json.loads(p) for p, in db.execute('select payload from events where t>=? and t<?',(day,day+86400))]
    exits=[e for e in rows if e['event'] in ('SL','TP')]
    lines=[f"{utc(day)[:10]} UTC · paper {len(exits)} kapanış · net {sum(e['net'] for e in exits):.6f} USDT · zararlı {sum(e['net']<0 for e in exits)}"]
    for e in exits[-6:]:
        p=e['position']
        lines.append(f"{e['symbol']} · {utc(e['t'])} UTC · {p['entry']:.7g} → {e['price']:.7g} · net {e['net']:+.6f} USDT")
        if 'mfe' in p and 'mae' in p:lines.append(f"En iyi {p['mfe']:+.2%} · en kötü {p['mae']:+.2%}")
        if 'commission' in e:lines.append(f"Komisyon {e['commission']:.6f} USDT")
    return '\n'.join(lines)
