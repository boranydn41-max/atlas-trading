"""Read-only Turkish research messages."""
import time, math
from collections import deque
import atlas_discovery as discovery
import atlas_layers as layers
import atlas_radar as radar
import atlas_research as research

updates=deque(maxlen=30)

def num(x):
    return f'{x:.7g}' if isinstance(x,(int,float)) and math.isfinite(x) else 'eksik'

def stamp(t):
    return time.strftime('%d.%m %H:%M UTC',time.gmtime(t)) if t else 'bekleniyor'

def trend(v):
    return {1:'yukarı',-1:'aşağı',0:'yatay'}.get(v,'eksik')

def current(fs,now):
    return {k:f for n,k in layers.periods.items() if (f:=fs.get(k)) and 0<=now-f['t']<60*n+5}

def bias(fs):
    votes=[fs[k]['trend'] for k in ('1d','4h','1h') if k in fs]
    return None if len(votes)<3 else 1 if votes.count(1)>=2 else -1 if votes.count(-1)>=2 else 0

def structure(f):
    flags=[k+' '+trend(f[v]) for k,v in [('MSS','mss'),('CHoCH','choch'),('BOS','bos'),('retest','retest'),('süpürme','sweep')] if f.get(v)]
    if f.get('eqHigh'):flags.append('eşit tepeler')
    if f.get('eqLow'):flags.append('eşit dipler')
    if f.get('fvg'):
        _,lo,hi=f['fvg'][-1]
        flags.append(f'dengesizlik {num(lo)}–{num(hi)}')
    return f"Destek {num(f['support'])}, direnç {num(f['resistance'])}. "+(', '.join(flags) or 'Yeni kırılım yok.')

def macro(d,now):
    p=d.get('providers',{})
    g=p.get('cgGlobal',{})
    lines=[]
    if 0<=now-g.get('t',0)<=900:
        rsi=g.get('rsi',{}).get('5m',{}).get('USDT')
        lines.append(f"CoinGecko · BTC %{g['BTC']:.2f}, USDT %{g['USDT']:.2f} · USDT RSI14 5m {num(rsi)} · {int(now-g['t'])} sn önce")
    else:lines.append('Dominans eksik veya eski.')
    rates=[]
    for k,label in [('DFEDTARU','Fed üst sınır'),('DGS2','2Y'),('DGS10','10Y')]:
        v=p.get('FRED:'+k)
        if isinstance(v,dict):rates.append(f"{label} %{num(v['value'])} ({v['date']})")
    lines.append(' · '.join(rates) or 'Faiz ve tahvil verisi eksik.')
    b=p.get('ecbBasket',{})
    dx=d.get('TradingView',{}).get('DXY')
    if dx and 0<=now-dx[0]<900:lines.append('DXY '+num(dx[1]))
    elif b and 0<=now-b['checked']<86400:lines.append(f"ECB sepet tahmini {num(b['value'])} ({b['date']}) · ICE DXY değil")
    else:lines.append('DXY ve ECB tahmini eksik.')
    return '\n'.join(lines)

def risk(d,now):
    events=[(t,title) for t,title in d.get('BLS',[]) if abs(t-now)<=1800]
    events.extend((z[0],z[-1]) for z in d.get('news',[]) if z[5] and z[3]>=3 and abs(z[0]-now)<=1800)
    if events:
        t,title=min(events,key=lambda e:abs(e[0]-now))
        return ('Öncesi' if t>now else 'Sonrası')+f" · {stamp(t)} {title[:65]}"
    return 'Takvim kapsamı sınırlı.'

def prop(a,d,now,short=False):
    s=a+'_USDT'
    snap=d.get('GateREST',{})
    fs=current({k:(d.get('propMinutes',{}).get(a) if n==1 else snap.get(s+str(n))) for n,k in layers.periods.items()},now)
    f=fs.get('5m')
    if not f:return a+' · Güncel 5m kapanışı bekleniyor.'
    direction=bias(fs)
    q=d.get('GateWS',{}).get(s,{})
    pressure=q.get('pressure') if q.get('fresh') and now-q.get('trades',0)<=60 else None
    aligned=bool(direction and len(fs)==len(layers.periods) and fs['15m']['trend']==fs['1m']['trend']==direction)
    event=risk(d,now)
    valid=aligned and pressure is not None and direction*pressure>0 and f['rv']>=1.15 and f['retest']==direction and event.startswith('Takvim')
    verdict='İZLE' if valid else 'BEKLE'
    level=f['resistance' if direction==1 else 'support']
    cue=('Üst yön netleşmeli' if not direction else f"{num(level)} {'üstünde' if direction>0 else 'altında'} kapanış ve retest")
    y=fs.get('1d',{})
    h=fs.get('1h',{})
    zone='prim' if f['c']>(y.get('high',0)+y.get('low',0))/2 else 'iskonto'
    sessions=' · '.join(f'{k} {num(v[0])}–{num(v[1])}' for k,v in h.get('sessions',{}).items())
    daily=f"Dün {num(y['low'])}–{num(y['high'])}, {zone}" if 'low' in y else 'Dünkü aralık eksik'
    if len(fs)<len(layers.periods):event+=' Eksik: '+', '.join(k for k in layers.periods.values() if k not in fs)+'.'
    if len({fs[k]['trend'] for k in ('1d','4h','1h') if k in fs})>1:event+=' Üst zamanlar çelişkili.'
    if a in ('XAU','XAG'):
        usd=d.get('TradingView',{}).get('DXY')
        yields=d.get('providers',{}).get('FRED:DGS10')
        if not usd or not 0<=now-usd[0]<900:event+=' Güncel DXY teyidi yok.'
        if isinstance(yields,dict) and direction and direction*yields.get('delta',0)>0:
            event+=' ABD 10Y değişimi metal yönüyle çelişebilir.'
            verdict='BEKLE'
    if short:return f"{a} {num(f['c'])} · {trend(direction)} · {verdict} · {cue}"
    lines=[f'{a} — PROP — 5m', 'Durum: '+('Retest' if f['retest'] else 'Kırılım' if f['bos'] else 'Teyit bekliyor'),
           f"Fiyat: {num(f['c'])} · {stamp(f['t'])}",
           f"Ana trend: {trend(direction)} · 1D / 4H / 1H "+' / '.join(trend(fs.get(k,{}).get('trend')) for k in ('1d','4h','1h')),
           'Teknik yapı: '+structure(f),daily+' · '+(sessions or 'Seans aralığı eksik'),
           f"Hacim ve akış: {f['rv']:.2f} kat · 60 sn net baskı "+(f"{pressure:+.0%}" if pressure is not None else 'eksik')+f" · RSI {f['rsi']:.0f}",
           'Seçim: Prop takibi · '+('15m ve 1m ana yönle uyumlu' if aligned else 'alt zaman teyidi eksik veya ters'),
           'Teyit: '+cue,
           'Paper: '+(('LONG' if direction>0 else 'SHORT')+' araştırması · geçersiz '+num(f['support' if direction>0 else 'resistance']) if direction else 'Yön oluşmadan seviye yok.'),
           'Risk: '+event+(' Gate ürünü spot '+a+'USD fiyatından ayrışabilir.' if a in ('XAU','XAG') else ''),
           'Sonuç: '+verdict]
    return '\n'.join(lines)

def qualify(r):
    x=r['micro'];f=r['frames']['5m']
    if r['state'] not in (radar.PENDING,radar.OK) or r['risks']:return ''
    if r['side']<0:
        rejection=any(k in r['reasons'] for k in ('CHoCH','likidite süpürmesi','başarısız kırılım'))
        weakness=x.get('negativeCvd') or x.get('buyFading') or (x.get('rate') or 0)>.0005 or (x.get('oi') or 0)<0
        return 'SHORT' if r['tier'] and rejection and weakness and f['retest']==-1 and x['cvd']<0 and r['state']==radar.OK else ''
    changes=r.get('changes',{})
    flat=all(changes.get(k) is not None and abs(changes[k])<cap for k,cap in zip(('5','15','60','240','1440'),(1,2,4,7,10)))
    buying=x['cvd']>0 and x.get('spotDelta',0)>0
    if flat and buying and f['rv']>=1.6 and ((x.get('oi') or 0)>0 or r.get('compression',1)<.8) and f['rsi']<70:return 'EARLY PUMP'
    if buying and r['state']==radar.OK and f['bos']==1:return 'LONG'
    return ''

def picks(now,rows=None):
    groups={'EARLY PUMP':[],'LONG':[],'SHORT':[]}
    for r in radar.rank(radar.latest.get('rows',[]) if rows is None else rows,now):
        kind=qualify(r)
        if kind and len(current(r['frames'],now))>=5:groups[kind].append(r)
    return groups

def reason(r):
    x=r['micro'];f=r['frames']['5m']
    parts=[f"hacim {f['rv']:.2f} kat"]
    if r['side']<0:parts.extend([k for k in r['reasons'] if k in ('CHoCH','likidite süpürmesi','başarısız kırılım','retest','alıcı payı azalıyor','örnek fiyat ↑ CVD ↓')])
    elif r.get('changes',{}).get('5') is not None:parts.append(f"5m {r['changes']['5']:+.2f}%")
    if x.get('oi') is not None:parts.append(f"açık pozisyon {x['oi']:+.2%}")
    if r.get('compression',1)<.8:parts.append(f"bant daralması %{100*(1-r['compression']):.0f}")
    if r.get('newMarket'):parts.append('yeni görülen piyasa')
    for k,v in r.get('sectors',[])[:1]:parts.append(f"{k} hacim medyanı {v:+.2%}")
    if r.get('squeeze')=='short' or ((x.get('rate') or 0)<-.0003 and (x.get('oi') or 0)>0 and x['cvd']>0):
        parts.append('short sıkışması riski')
    return ', '.join(parts)

def contextual(r,now):
    base=r['symbol'].rsplit('_',1)[0]
    c=discovery.cache
    fund=discovery.fundamentals(now).get(base)
    facts=[]
    if fund:
        facts.append(f"Değer USD {num(fund['market_cap'])}, FDV {num(fund['fully_diluted_valuation'])}")
        facts.append(f"Dolaşım {num(fund['circulating_supply'])} / maksimum {num(fund['max_supply'])}")
        if fund['total_supply'] and fund['circulating_supply'] is not None:facts.append(f"dolaşım {fund['circulating_supply']/fund['total_supply']:.0%}")
    else:facts.append('Arz teyitsiz')
    dex=c.get('dex',{})
    if 0<=now-dex.get('utc',0)<900:
        for p in dex.get('matched',[]):
            if p['gate']!=base:continue
            tx=p['trades']
            if all(tx[k][j] is not None for k in ('m5','h1') for j in ('buys','sells')):
                a,b=[sum(tx[k].values()) for k in ('m5','h1')]
                if a>=10 and a*12>2*b and not p['boost']:facts.append(f"DEX {a} işlem/5dk, {b}/saat · organikliği teyitsiz")
            facts.append(research.dexlink(p));break
    news=c.get('news:'+base,[]) if now-discovery.health.get(base,{}).get('t',0)<7200 else []
    listings=[x for x in c.get('listings',[]) if '('+base+')' in x['title']] if now-discovery.health.get('GateNews',{}).get('t',0)<1800 else []
    items=news+listings
    from datetime import datetime,timezone
    for item in items[:3]:
        try:
            dt=datetime.fromisoformat((item.get('release') or item['updated']).replace('Z','+00:00'))
            if not dt.tzinfo or not 0<=now-dt.timestamp()<7*86400:continue
            source='Gate' if 'release' in item else 'GitHub / '+base
            facts.append(f"{source} · {dt.astimezone(timezone.utc):%d.%m.%Y %H:%M} UTC · {item['title']} · {item['url']}")
        except (KeyError,TypeError,ValueError,AttributeError):continue
    if not items:facts.append('Yeni katalizör teyitsiz')
    return ' · '.join(facts)

def brief(r,now=None):
    now=now or time.time()
    f=r['frames']['5m'];x=r['micro']
    kind=qualify(r)
    frames=current(r['frames'],now)
    side=r['side']
    direction=bias(frames)
    stale=not radar.rank([r],now)
    caution=list(r['risks'])
    if direction!=side:caution.append('üst zaman teyidi yok')
    if len(frames)<6:caution.append('eksik veya eski zaman dilimi')
    if stale:caution.append('veri eski')
    verdict='BEKLE' if not kind or stale else 'İZLE' if caution or kind=='EARLY PUMP' else 'PAPER '+kind
    phase='Tükenme' if kind=='SHORT' else 'Birikim' if kind=='EARLY PUMP' else 'Retest' if f['retest'] else 'Kırılım' if f['bos'] else 'Teyit bekliyor'
    changes=r.get('changes',{})
    delta=' · '.join(f"{label} {changes[k]:+.2f}%" if changes.get(k) is not None else label+' eksik' for k,label in zip(('5','15','60','240','1440'),('5m','15m','1h','4h','24h')))
    level=f['resistance' if side>0 else 'support']
    cue=f"{num(level)} "+('üstünde kalıcılık ve spot alımı' if side>0 else 'altında başarısız geri dönüş ve satış')
    tv=r['symbol'].replace('_','')+('.P' if r['contract'] else '')
    return '\n'.join([f"{r['symbol']} — {kind or 'TEKNİK İNCELEME'} — 5m",
        'Durum: '+phase,f"Fiyat: {num(f['c'])} · {stamp(f['t'])} · kapanış",delta,
        'Ana trend: '+trend(direction),'Teknik yapı: '+structure(f),
        f"Hacim ve akış: {f['rv']:.2f} kat · örnek CVD {num(x['cvd'])} · spot net {num(x.get('spotDelta'))} · fonlama "+(f"{x['rate']:+.4%}" if x.get('rate') is not None else 'eksik'),
        'Seçim: '+(reason(r) if kind else 'Güçlü aday şartları oluşmadı.'),'Teyit: '+cue,
        (f"Paper: bölge {num(r['zone'][0])}–{num(r['zone'][1])} · geçersiz {num(r['sl'])} · hedef {num(r['tp'])}" if kind else 'Paper: teyit yok, işlem senaryosu açılmadı.'),
        'Risk: '+', '.join(caution+[f"alış-satış farkı {x['spread']:.1f} bp"]),contextual(r,now),
        'Sonuç: '+verdict,'https://www.tradingview.com/chart/?symbol=GATEIO%3A'+tv])

def coverage(d):
    st=d['status'];c=st.get('coverage',{});v=st.get('rotation',{})
    extra=st.get('extraCoverage')
    reasons=' · '.join(f"{k} {n}" for k,n in st.get('exclusions',{}).items())
    return '\n'.join([f"Gate {c.get('scanned','—')}/{c.get('universe','—')} · {stamp(c.get('utc'))} · {c.get('cycles',0)} tam tur",
        (f'Diğer vadeli {extra[1]}/{extra[0]}' if extra else 'Diğer vadeli kapsamı bekleniyor'),
        f"Dönüşümlü {v.get('visited',0)}/{v.get('total','—')} · ≥2 zaman dilimi {v.get('success',0)}/{v.get('attempts',0)} deneme",
f"Derin son tur {c.get('deep',0)}/{c.get('attempts','—')} · altı dilim {c.get('full','—')} · oturum {c.get('deepTotal','—')}",
        'Elenen: '+(reasons or 'ayrıntı yok')+(' · API yanıtı eksik' if c.get('partial') else '')])

def dex(now,limit=2):
    d=discovery.cache.get('dex',{})
    if not 0<=now-d.get('utc',0)<900:return 'DEX verisi eksik veya eski.'
    seen=set();lines=[]
    for p in sorted(d['early'],key=lambda p:p['ageHours'] if p['ageHours'] is not None else math.inf):
        if p['token'] in seen or p['ageHours'] is None or p['ageHours']>24:continue
        seen.add(p['token'])
        lines.append(f"{p['symbol']} · {p['ageHours']:.1f} saat · likidite USD {num(p['liquidity'])} · {research.dexlink(p)}")
        if len(lines)>=limit:break
    return '\n'.join(lines) or 'Son 24 saatte yeni çift yok.'

def answer(cmd,arg,d,now):
    if cmd=='/erken':return 'DEX · Gate eşleşmesi doğrulanmadı\n'+dex(now,8)
    if not d:return 'Güncel piyasa verisi bekleniyor.'
    st=d['status']
    if cmd=='/performans':return f"Paper {d['balance']:.6f} USDT · {len(d['positions'])} açık\n"+research.daily(int(now//86400)*86400)
    if cmd=='/prop':return '\n\n'.join(prop(a,d,now) for a in layers.props)+'\n'+macro(d,now)
    if cmd=='/durum':
        health=[k+(' bağlı' if v['ok'] else ' kesik') for k,v in st.get('discovery',{}).items()]
        return '\n'.join([coverage(d),' · '.join(health),'Gate WS '+str(st.get('WS','—'))+' · Telegram '+str(st.get('telegram','—')),
            'API kesintileri · '+(', '.join(st.get('apiFailures',{})) or 'kaydedilmedi'),
            'ECB '+str(d.get('providers',{}).get('ecbError','hata kaydı yok')),macro(d,now),
            'Derin analiz eksikleri · '+(', '.join(f"{k} {v}" for k,v in st.get('deepErrors',{}).items()) or 'yok')])
    groups=picks(now)
    kind={'/pump':'EARLY PUMP','/long':'LONG','/short':'SHORT'}.get(cmd)
    if kind:
        if groups[kind]:return '\n\n'.join(brief(r,now) for r in groups[kind][:2])
        rows=radar.rank(radar.latest.get('rows',[]),now)
        reason_text={'EARLY PUMP':'Yatay fiyat, hacim ve net alım birlikte doğrulanmadı.',
            'SHORT':'Yükseliş sonrası reddedilme, satış ve retest birlikte doğrulanmadı.',
            'LONG':'Kırılım ve spot alım teyidi birlikte oluşmadı.'}
        return f"{kind} · Teyitli aday bulunamadı. "+(f"{len(rows)} güncel inceleme. "+reason_text[kind] if rows else 'Yeni derin analiz bekleniyor.')
    sections=[]
    for k,rows in groups.items():
        sections.append(k+'\n'+('\n'.join(r['symbol']+' · '+reason(r) for r in rows[:2]) or 'Teyitli aday yok.'))
    if cmd=='/radar':return coverage(d)+'\n'+'\n'.join(sections)
    changes=[msg for t,msg in list(updates) if 0<=now-t<=300]
    return '\n\n'.join(['ATLAS 3.1 · '+stamp(now)+' · PAPER','PROP\n'+'\n'.join(prop(a,d,now,True) for a in layers.props)+'\nGate metalleri spot XAUUSD/XAGUSD fiyatından ayrışabilir.',
        *sections,'YENİ DEX · Gate eşleşmesi teyitsiz\n'+dex(now),'GÜNCELLEMELER\n'+('\n'.join(changes[-4:]) or 'Değişiklik yok.'),
        'MAKRO VE DOMİNANS\n'+macro(d,now),'TARAMA\n'+coverage(d)])
