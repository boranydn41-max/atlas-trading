"""Closed Gate candles, local event cache and Turkish market context."""
from datetime import datetime, timezone, timedelta
import math

CORE = ('BTC','ETH','XAU','XAG')
LABEL = {15:'15 dk',60:'1 saat',240:'4 saat'}
TR = timezone(timedelta(hours=3))
ARROW = {1:'↑',-1:'↓',0:'→'}


def bands(series, n):
    recent = series[-61:]
    if len(recent)<61 or any(b['t']-a['t']!=n*60 for a,b in zip(recent,recent[1:])):
        return {}
    widths = [200*(hi-lo)/(hi+lo) for lo,hi in (f['bb'] for f in recent)]
    rank = sum(v <= widths[-1] for v in widths[:-1])/60
    return dict(width=widths[-1], squeeze=rank<=.2 and widths[-1]<widths[-2],
                expanding=widths[-1]>widths[-2])


def valid(f,n,now):
    return bool(f and 0<=now-f.get('t',0)<60*n and
                all(isinstance(f.get(k),(int,float)) and math.isfinite(f[k])
                    for k in ('trend','rsi','c','support','resistance','rv')))


def complete(d,now):
    rest=(d or {}).get('GateREST',{})
    return all(valid(rest.get(a+'_USDT'+str(n)),n,now) for a in CORE for n in LABEL)


def missing_reason(asset,n,f,d,now):
    code=d.get('status',{}).get(asset+'_USDT'+str(n))
    if code:return ' · '+str(code)[:90]
    if f and isinstance(f.get('t'),(int,float)):
        return ' · son kapanış '+datetime.fromtimestamp(f['t'],TR).strftime('%H:%M TSİ')+' (eski veya eksik)'
    return ' · henüz geçerli kapanış yok'


def describe(f,n):
    text = [f"{LABEL[n]} {ARROW.get(f['trend'],'?')} · {f['c']:.7g} · RSI {f['rsi']:.1f} · hacim {f['rv']:.2f}×"]
    b = f.get('bandState')
    if b:
        state = 'sıkışma' if b['squeeze'] else 'genişliyor' if b['expanding'] else 'sıkışma yok'
        lo,hi = f['bb']
        text.append(f"BB {lo:.6g}–{hi:.6g} · genişlik %{b['width']:.2f} · {state}")
    else:
        text.append('BB kıyası için veri eksik')
    side = f.get('choch') or f.get('bos')
    structure = ('CHoCH' if f.get('choch') else 'BOS')+ARROW[side] if side else 'Yeni kırılım yok'
    text.append(f"{structure} · önceki 20 mum {f['support']:.7g}–{f['resistance']:.7g}")
    if f.get('fib') and len(f['fib'])==3:
        text.append('Fib 0.382/0.5/0.618 (20 mum aralığı): '+ ' / '.join(f'{x:.7g}' for x in f['fib']))
    if f.get('fvg'):
        direction,low,high = f['fvg'][-1]
        text.append(f"FVG{ARROW[direction]} {low:.7g}–{high:.7g}")
    return '\n'.join(text)


def fundamental(asset,d,now):
    import atlas_global
    key = asset+'/USD' if asset in ('XAU','XAG') else asset
    events = [e for e in atlas_global.recent if e.get('confirmed') and
              0<=now-e['published']<3600 and e.get('impact',{}).get(key,{}).get('direction') in ('+','-')
              and e.get('sources') and (asset in ('BTC','ETH') or e['channel'] not in ('crypto','adoption'))]
    lines = []
    for e in sorted(events,key=lambda e:e['published'],reverse=True)[:1]:
        source,item = next(iter(e['sources'].items()))
        impact = e['impact'][key]
        lines.append(f"Gündem · {source} · {item['title'][:130]}\n{item['url']}\nOlası etki ({impact['direction']}) · {impact['reason']}. {impact['counter']} Nedensellik teyitsiz.")
    if not lines:
        lines.append('Son saatin kayıtlarında yönlü makro haber eşleşmesi yok.')
    for t,title in d.get('BLS',[])[:12]:
        if 0<=t-now<=86400:
            lines.append(f"ABD BLS · {datetime.fromtimestamp(t,TR):%d.%m %H:%M} TSİ · {title[:90]}")
            break
    return '\n'.join(lines)


def report(asset,d,now,compact=False):
    rest=d.get('GateREST',{})
    frames={n:rest.get(asset+'_USDT'+str(n)) for n in LABEL}
    lines=[asset+' · Gate USDT '+('metal vekil kontratı' if asset in ('XAU','XAG') else 'vadeli')+' · kapanışlar']
    for n,f in frames.items():
        if not valid(f,n,now):
            lines.append(LABEL[n]+' · güncel veri bekleniyor'+missing_reason(asset,n,f,d,now))
        elif compact:
            b=f.get('bandState',{})
            lines.append(describe(f,n).splitlines()[0]+(' · BB sıkışması' if b.get('squeeze') else '')+
                         (' · CHoCH'+ARROW[f['choch']] if f.get('choch') else ''))
        else:
            lines.append(describe(f,n))
    if valid(frames[15],15,now) and (frames[15]['rsi']<=30 or frames[15]['rsi']>=70):
        lines.append('15 dk RSI uç bölgede. Ters tepki riski yüksek.')
    if all(valid(f,n,now) for n,f in frames.items()):
        f=frames[15]
        directions={v['trend'] for v in frames.values()}
        lines.append('Üç vadede satış baskısı.' if directions=={-1} else 'Üç vadede alım baskısı.' if directions=={1} else 'Vadeler aynı yönde değil. Dönüş teyitsiz.')
        low,high=f['support'],f['resistance']
        if f['c']<low:
            lines.append(f"{low:.7g} geri alınırsa aşağı kırılım zayıflar. Altında reddedilirse satış baskısı sürebilir.")
        elif f['c']>high:
            lines.append(f"{high:.7g} üzerinde tutunma yükselişi destekler. Altına kapanış kırılımı zayıflatır.")
        else:
            lines.append(f"15 dk · {low:.7g} altına kapanış ve başarısız geri test düşüşü, {high:.7g} üstünde tutunma yükselişi destekler.")
    else:
        lines.append('Eksik vadeler nedeniyle ortak yön yorumu bekliyor.')
    if not compact:
        lines.append(fundamental(asset,d,now))
    return '\n'.join(lines)


def dashboard(d,now):
    return '\n\n'.join(report(a,d,now,True) for a in CORE)


def sources(d,now):
    health=d.get('status',{}).get('social',{})
    states={'no credential':'anahtar yok','rate/auth backoff':'kota veya yetki beklemesi',
            'sampled':'örnek alındı','no fresh verified mapping':'güncel proje eşleşmesi yok'}
    lines=['Sosyal örnekleme · tüm paylaşımlar taranmaz']
    for source in ('X','Reddit'):
        value=health.get('sources',{}).get(source) if 0<=now-health.get('utc',0)<300 else None
        lines.append(source+' · '+states.get(value,str(value or 'güncel durum yok')))
    import atlas_global
    lines.append('Haber akışları · son başarılı kontrol (TSİ)')
    for name in ('FED','CoinDesk','Cointelegraph','Binance','OKX'):
        h=atlas_global.health.get(name,{})
        stamp=h.get('ok') or h.get('last')
        checked=datetime.fromtimestamp(stamp,TR).strftime('%H:%M') if stamp else 'kayıt yok'
        lines.append(f'{name} · {checked}'+(' · erişim hatası' if h.get('error') else '')+(' · eski' if stamp and now-stamp>600 else ''))
    lines.append('Binance RSS ve özel listeleme taraması ayrıdır.')
    return '\n'.join(lines)
