"""Read a single current Atlas snapshot. No trading, no archive access."""
from pathlib import Path
from datetime import datetime,timezone
import json,time
from atlas_core import regime

def utc(t):
    return datetime.fromtimestamp(t,timezone.utc).strftime('%d.%m.%Y %H:%M:%S UTC')
def num(v):
    return f'{v:.8g}'
def capture():
    best=None
    for _ in range(150):
        try:d=json.loads(Path('runtime/atlas.json').read_bytes())
        except (OSError,ValueError):time.sleep(.1);continue
        now=d['utc']
        if d.get('pid') and len(d['GateContracts'])==7 and 0<=time.time()-now<8 and len(d['GateREST'])==35:
            count=sum(bool(x.get('fresh')) for x in d['GateWS'].values())
            if not best or count>=best[0]:best=count,d
            if count==7:break
        time.sleep(.1)
    if not best or time.time()-best[1]['utc']>18:raise RuntimeError('Güncel 7/7 Atlas kaydı yok')
    return best[1]

def report(d):
    now=d['utc']
    out=['# Atlas canlı piyasa raporu',utc(now),f"Sanal bakiye {d['balance']:.4f} USDT · Açık pozisyon {len(d['positions'])} · Rejim {regime(now)}",
         '## Veri kapsamı','Gate REST kapanmış mumları ve Gate WS kotasyonları aynı Atlas kaydından alındı. Fiyatlar USDT, akışlar kontrat cinsindendir. OI kaynağında tickers, Gate total_size alanını ifade eder. Funding dönemliktir. Pozitif derinlik dengesinde ilk 20 seviyede alış miktarı daha yüksek.']
    for src in ('FED','BLS','CoinDesk'):
        t=d['providers'].get(src)
        out.append(f"- {src} son sorgu {utc(t) if isinstance(t,(int,float)) else t}")
    out+=['## Makro ve olay takvimi','FRED verileri son yayımlanan gözlemlerdir. Gün içi teyit için kullanılmadı.','| FRED | Gözlem tarihi | Değer |','|---|---|---:|']
    for k,x in d['providers'].items():
        if k.startswith('FRED:') and isinstance(x,dict):out.append(f"| {k} | {x['date']} | {x['value']} |")
    cg=d['providers'].get('CoinGecko')
    if isinstance(cg,dict):
        out.append(f"CoinGecko ilk 125 · USDT %{cg['usdtPct']:.5f} · BTC %{cg['btcPct']:.5f} · Toplam {cg['total']:,.0f} USD · En eski bileşen {utc(cg['oldest'])} · Alım {utc(cg['checked'])}. Yalnızca referans. Bu değerlerin TradingView ile eşzamanlı farkı ölçülemedi.")
    for k in ('USDT.D:5','USDT.D:15','USDT.D:60','USDT.D:240','BTC.D','DXY','TOTAL','TOTAL2','TOTAL3'):
        x=d.get('TradingView',{}).get(k)
        out.append(f"- {k} "+(f"{x[1]} · RSI {x[2]} · {utc(x[0])}" if x else 'veri yok'))
    for t,title in d['BLS'][:3]:out.append(f'- BLS · {utc(t)} · {title}')
    for t,src,a,imp,bias,verified,title in d['news'][:6]:
        out.append(f"- {src} · {utc(t)} · {a} · "+('doğrulanmış' if verified else 'bağımsız teyit yok')+f' · {title}')
    ratio=d['macro'].get('XAU/XAG')
    if ratio:out.append(f"- Gate altın/gümüş oranı {ratio[1]:.3f}")
    for a in 'BTC ETH XRP PEPE RIVER XAU XAG'.split():
        if not any(m['asset']==a for m in d['GateContracts'].values()):
            out.extend(['## '+a,'Güncel kontrat ve mum doğrulaması eksik. Teknik yön, emir akışı ve varlık bazında sinyal hesaplanmadı. Makro ve temel veriler tek başına giriş için yetersiz.'])
    for s,m in d['GateContracts'].items():
        a=m['asset']
        q=d['GateWS'].get(s,{})
        out+=['## '+a, f"Gate {s} · Minimum {m['order_size_min']} kontrat · Çarpan {m['quanto_multiplier']} · Kontrol {utc(m['checked'])}"]
        if q.get('fresh'):
            out.append(f"**Mikro piyasa** · {utc(q['tickers'])} · Son {num(q['last'])} · Mark {num(q['mark'])} · Endeks {num(q['index'])} · Spread {q['spread']:.3f} bp · Funding %{q['rate']*100:.5f} · OI {num(q['oi'])} ({q.get('oiSource')}).")
            delta=q.get('buy60',0)-q.get('sell60',0)
            if 'buy60' not in q:out.append('Son 60 saniye için kesintisiz kayıt doğrulanmadı. Net akış bilinmiyor.')
            side='alım' if delta>0 else 'satış' if delta<0 else 'dengeli'
            out.append(f"Son 60 sn net akış {delta:+.3f} ({side}) · Oturum CVD {q['cvd']:+.3f} · Derinlik dengesi {q['imbalance']:+.3f}. "+('Defter ve akış ters yönde.' if delta*q['imbalance']<0 else 'Defter ve akışta belirgin yön çatışması yok.'))
            if 'oiDelta' in q:out.append(f"Son OI değişimi {q['oiDelta']:+g} · Aynı aralıktaki fiyat farkı {q['priceDelta']:+g}.")
            if q.get('public_liquidates'):out.append(f"Son likidasyon bildirimi {utc(q['public_liquidates'])} · {q['liqSize']} kontrat.")
        else:out.append('Mikro piyasa teyidi eksik. '+', '.join(q.get('stale',[])))
        out+=['**Teknik görünüm**','| Periyot | UTC kapanış | Son | EMA20/50 | RSI14 | ADX | ATR | MACD hist. | Hacim katı | Destek – direnç | Yapı |','|---|---|---:|---|---:|---:|---:|---:|---:|---|---|']
        trends=[]
        for n,label in [(5,'5m'),(15,'15m'),(60,'1h'),(240,'4h'),(1440,'1g')]:
            f=d['GateREST'].get(s+str(n))
            if not f or not 0<=now-f['t']<n*60 or f['t']>f['received'] or f['t']%(60*n):
                out.append(f'| {label} | Kapanış bekleniyor |'+ ' — |'*9)
                continue
            trends.append(f['trend'])
            tags=' '.join(k+('↑' if f[k]>0 else '↓') for k in ('bos','choch','sweep','retest','div') if f[k]) or 'kırılım yok'
            out.append(f"| {label} | {utc(f['t'])[:16]} | {num(f['c'])} | {num(f['ema'][0])}/{num(f['ema'][1])} | {f['rsi']:.1f} | {f['adx']:.1f} | {num(f['atr'])} | {num(f['macd'][2])} | {f['rv']:.2f} | {num(f['support'])} – {num(f['resistance'])} | {tags} |")
        if trends:out.append(f"EMA20, {len(trends)} kapanışın {trends.count(1)} tanesinde EMA50 üzerinde. "+('Zaman dilimleri farklı yönlere işaret ediyor.' if len(set(trends))>1 else 'EMA yönleri uyumlu.'))
        if len(trends)==5:
            fast=d['GateREST'][s+'5']
            slow=d['GateREST'][s+'240']
            out.append(f"5m VWAP {num(fast['vwap'])} · EMA100/200 {num(fast['ema'][2])}/{num(fast['ema'][3])} · Bollinger {num(fast['bb'][0])} · {num(fast['bb'][1])} · Fibonacci {', '.join(map(num,fast['fib']))}.")
            out.append(f"5m FVG {fast['fvg'] or 'yok'} · iFVG {fast['ifvg'] or 'yok'} · Son blok {fast['block'] or 'yok'} · Salınımlar {fast['swing']}.")
            opposite=[]
            if fast['trend']!=slow['trend']:opposite.append('5m ve 4h trend yönleri farklı')
            if fast['trend']*fast['macd'][2]<0:opposite.append('5m MACD histogramı EMA yönüne ters')
            if fast['rv']<1.15:opposite.append('5m hacim eşiğin altında')
            if fast['adx']<18:opposite.append('5m ADX zayıf')
            if q.get('fresh') and q['imbalance']*fast['trend']<0:opposite.append('defter dengesi kısa trende ters')
            out.append('**Karşıt bulgular** · '+(', '.join(opposite) or 'Belirgin çatışma tespit edilmedi. Giriş için yapı teyidi yine de gerekli.'))
        out.append('**Makro** · '+({'XAU':'Reel faiz ve dolar gün içi teyidi eksik.','XAG':'Reel faiz ve sanayi talebi için eşzamanlı teyit yok.','BTC':'Dolar ve stabil para dominansı ile hareketin teyidi yapılamadı.'}.get(a,'BTC dominansı ve BTC dışı piyasa değerinden güncel sermaye akışı teyidi alınamadı.')))
        verified=[z[-1] for z in d['news'] if z[5] and z[2] in (a,'ALL')]
        out.append('**Temel** · '+(' / '.join(verified) if verified else 'İzlenen son altı saatte bu varlığa uygulanabilecek doğrulanmış haber kaydı yok.'))
        if a in ('XAU','XAG'):out.append('Dayanak seansı ve tatil filtresi teyitsizken yeni giriş kapalı.')
        out.append('**Teyit durumu** · '+' · '.join(f'{k} {v}' for k,v in d['confirmations'][s].items()))
    return '\n\n'.join(out).replace('|\n\n|','|\n|')+'\n'

if __name__=='__main__':
    d=capture()
    Path('reports/Atlas_Canli.md').write_text(report(d),encoding='utf8')
    Path('runtime/atlas_verified.json').write_text(json.dumps(d),encoding='utf8')
    print(utc(d['utc']),d['pid'],sum(q.get('fresh',False) for q in d['GateWS'].values()))
