"""Telegram HTML renderer. Escape every market, provider and user-originated field."""
import html,time,sqlite3,json
from urllib.parse import quote
from collections import defaultdict
import atlas_notes as notes
import atlas_health as health
import atlas_radar as radar
import atlas_strategies as st
import atlas_research as research

KINDS=(st.PUMP,st.EARLY,st.MOMENTUM,st.LONG,st.SHORT,st.FADE)
def esc(text):return html.escape(str(text),quote=False)
def bold(text):return '<b>'+esc(text)+'</b>'
def fmt(v):return 'eksik' if v is None else f'{v:.7g}'
def pct(v):return 'eksik' if v is None else f'{v:+.3%}'
def title(k):return st.ICONS[k]+' '+k

def coverage(d):
    s=d['status'];c=s.get('coverage',{});v=s.get('rotation',{});b=s.get('deepStats',{})
    ext=s.get('extraCoverage') or (0,0)
    total=c.get('universe',0)+ext[0];scanned=c.get('scanned',0)+ext[1]
    elapsed=max(1,d.get('utc',0)-d.get('started',0))
    lines=[f"Piyasa {total} · taranan {scanned} · taranmayan {total-scanned}",
        f"Geniş tur {c.get('cycles',0)} · teknik tur {v.get('cycles',0)} · {notes.stamp(c.get('utc'))}",
        f"Teknik başarı {v.get('success',0)}/{v.get('attempts',0)} · benzersiz {v.get('unique','—')} · bekleyen {v.get('missing','—')}",
        f"Derin son tur {c.get('deep',0)}/{c.get('attempts',0)} · altı dilim {c.get('full',0)}",
        f"Derin toplam {c.get('deepTotal',0)} · farklı çift {b.get('unique','—')} · bekleyen {b.get('pending','—')}"]
    if elapsed>=60:
        lines.append(f"Dakikada teknik {60*v.get('success',0)/elapsed:.1f} · derin {60*c.get('deepTotal',0)/elapsed:.1f}")
    for label,obj in [('Teknik',v),('Derin',b)]:
        if 'maxWait' in obj:lines.append(f"{label} en uzun bekleme {obj['maxWait']//60} dk · {obj['oldest']}")
    if c.get('partial') or v.get('failedSources') or not s.get('extraCoverage'):lines.append('Eksik kaynak var. Sayılar yanıt veren pazarlarla sınırlı.')
    return '\n'.join(lines)

def ranked(now,rows=None):
    groups={k:[] for k in KINDS}
    for r in radar.rank(radar.latest.get('rows',[]) if rows is None else rows,now):
        for kind,c in st.evaluate(r,now).items():
            if st.eligible(c):groups[kind].append((r,c))
    for items in groups.values():items.sort(key=lambda item:(-item[1]['score'],len(item[1]['risks']),-item[0]['checked']))
    return groups

def verdict(c):
    if not st.eligible(c):return 'Teyit yok'
    if c['confirmed']:return 'İZLE · araştırma teyitli, paper açılışı ayrı'
    return 'TEYİT BEKLENİYOR' if c['need'] or c['risks'] else 'İZLE'

def economic(d,now):
    g=d.get('providers',{}).get('cgGlobal',{})
    if not 0<=now-g.get('t',0)<=900:return 'Güncel dominans yok.'
    v=g.get('rsi',{}).get('5m',{}).get('USDT')
    if v is None:return 'USDT dominansı RSI serisi eksik.'
    return f"USDT dominansı RSI {v:.1f} · "+('yüksek, LONG için ters risk' if v>=70 else 'düşük, SHORT için ters risk' if v<=30 else 'nötr bölge')

def optional_context(r,now):
    try:
        base=notes.contextual(r,now)
        facts=[base]
        history=r.get('history180') or {}
        if history.get('count',0)>=2:
            facts.append(f"180 gün · {history['count']} ayrı ≥2x hareket · {history.get('threeX',0)} adet ≥3x · {history.get('hours',0)}/4320 saat")
        attention=(r.get('fundamental') or {}).get('attention') or {}
        rising=[f"{source}: {sample.get('current',0)} yeni / {sample.get('previous',0)} önceki özgün gönderi"
                for source,sample in attention.items()
                if sample.get('rising') and 0<=now-sample.get('t',0)<900]
        if rising:facts.append("Sosyal ilgi · "+' · '.join(rising))
        return ' · '.join(facts)
    except (ValueError,KeyError,TypeError,AttributeError,IndexError):return 'DEX veya proje verisi eksik.'

def message(r,c,d,now):
    k=c['kind'];side=-1 if k in (st.SHORT,st.FADE) else 1
    f=r['frames']['5m'];x=r['micro'];price=f['c'];atr=f['atr']
    levels=[price+side*j*atr for j in (-1.5,1.5,3)]
    ok=k!=st.EARLY and st.eligible(c) and min(levels)>0
    bias=st.direction(st.current(r['frames'],now))
    fresh=0<=now-x.get('flowTime',r['checked'])<=90
    parts=', '.join(f"{key} +{v}" for key,v in c['parts'].items()) or 'Teyit yok'
    needs=c['need']+c['risks']
    if bias and bias!=side:needs=needs+['üst trend ters']
    if not fresh:needs=needs+['güncel işlem akışı']
    if (x.get('oiTime') and now-x['oiTime']>610):needs=needs+['OI eski']
    momentum=f['macd'][2]*side>0
    aligned=fresh and x['cvd']*side>0 and momentum
    why=('Momentum ve net akış aynı yönde.' if aligned else 'Momentum ve net akış birlikte teyit vermiyor.')
    if k==st.EARLY:
        why+=' '+' · '.join(label+' '+(f"{r['changes'][n]:+.2f}%" if r.get('changes',{}).get(n) is not None else 'eksik') for n,label in zip(('5','15','60','240','1440'),('5m','15m','1h','4h','24h')))
    if f['rv']<1:why+=' Hacim ortalamanın altında.'
    if x.get('oi') is not None and x.get('oiTime',r['checked'])>=now-610:
        if x['oi']>0 and aligned:why+=' Açık pozisyon artışı harekete katılımı destekliyor.'
        elif x['oi']<0 and aligned:why+=' Açık pozisyon düşüyor, hareket kapanışlardan kaynaklanabilir.'
    if k!=st.EARLY:
        change=r.get('changes',{}).get('5')
        if change is not None:why+=f" 5m değişim {change:+.2f}%."
    if not st.eligible(c):why='Aday filtresini geçmedi. '+why
    name=r['symbol'].replace('_','/')
    route='futures/USDT/' if r.get('contract') else 'trade/'
    lines=[bold(f"{st.ICONS[k]} {name} — {k}"),
        bold(f"Araştırma puanı {c['score']}/100 · {c['band']}")+' (olasılık değil)',
        esc(f"Fiyat {fmt(price)} · {notes.stamp(f['t'])} · 5m kapanış"),
        esc(f"Piyasa yapısı · Üst yön {notes.trend(bias)}. "+notes.structure(f)),
        esc(f"Hacim {f['rv']:.2f} kat · CVD örneği {fmt(x.get('cvd')) if fresh else 'eski'} · spot net {fmt(x.get('spotDelta')) if fresh and 0<=now-x.get('spotTime',r['checked'])<=90 else 'eski'}"),
        esc(f"OI değişimi {pct(x.get('oi')) if 'OI eski' not in needs else 'eski'} · Funding {pct(x.get('rate'))}"),
        bold('Gerekçe')+' '+esc(why),esc(economic(d,now)+' '+notes.risk(d,now)),
        bold('Teyitler')+' '+esc(parts),bold('Eksik ve riskler')+' '+esc(', '.join(dict.fromkeys(needs)) or 'Portföy kontrolü ayrıca uygulanır.'),
        esc(optional_context(r,now))]
    if ok:
        lines.extend([esc(f"Paper giriş bölgesi {fmt(price-.3*atr)}–{fmt(price+.3*atr)}"),
            esc(f"Stop / geçersizlik {fmt(levels[0])}"),esc(f"TP1 {fmt(levels[1])} · TP2 {fmt(levels[2])}"),
            'Brüt risk/getiri 1:1 ve 1:2 · bölge ortasından'])
    else:lines.append('Paper seviyeleri verilmedi.')
    lines.extend([bold('Sonuç · '+verdict(c)),f'<a href="https://www.gate.com/{route}{quote(r["symbol"],safe="")}">Gate grafiği</a>'])
    return '\n'.join(lines)

def short_list(k,items):
    lines=[bold(title(k)+' adayları')]
    if not items:lines.append('Kriterleri karşılayan aday yok.')
    for i,(r,c) in enumerate(items[:5],1):
        f=r['frames']['5m']
        reason=', '.join(f'{label} +{v}' for label,v in sorted(c['parts'].items(),key=lambda a:-a[1]))
        missing=list(dict.fromkeys(c['need']+c['risks']))
        if c['score']<st.STRONG:missing.append('güçlü aday puanı')
        label='ARAŞTIRMA TEYİTLİ' if c['confirmed'] else 'İZLEME'
        lines.append(bold(f"{i}. {r['symbol'].replace('_','/')} · {c['score']}/100 · {label}"))
        lines.append(esc(f"5m {fmt(f['c'])} · {notes.stamp(f['t'])} · hacim {f['rv']:.2f} kat"))
        lines.append(esc('Gerekçe · '+(reason or 'teyit yok')))
        lines.append(esc('Beklenen · '+(', '.join(missing) or 'paper risk ve portföy kontrolü')))
    return '\n'.join(lines)

def sources(d,now):
    import atlas_discovery as discovery
    audit=d.get('status',{}).get('dexAudit') or discovery.cache.get('dexAudit',{})
    dex=discovery.cache.get('dex',{})
    if not 0<=now-dex.get('utc',0)<900:
        return 'DEX eksik veya eski. Gate araştırması bağımsız devam ediyor.'
    prefix='DEX'
    if audit and (not audit.get('complete') or audit.get('utc',0)>dex.get('utc',0)):prefix+=' · kısmi veya son istek başarısız'
    early=dex.get('early',[])
    matched=dex.get('matched',[])
    n=len({p['token'] for p in early+matched})
    return f"{prefix} · {dex.get('profiles','—')} profil · {n} token · {len(early)+len(matched)} çift · {len(matched)} eşleşen çift"

def paper_positions(d):
    lines=[bold('PAPER · gerçekleşmiş sanal açılışlar')]
    for symbol,p in d.get('positions',{}).items():
        lines.append(esc(f"{symbol} · {'LONG' if p['side']>0 else 'SHORT'} · giriş {fmt(p['entry'])} · stop {fmt(p['sl'])} · hedef {fmt(p['tp'])}"))
    if len(lines)==1:lines.append('Açık paper pozisyonu yok.')
    return '\n'.join(lines)

def pages(text,limit=3650):
    # Each HTML tag closes on its own line. Keep all candidate lines and all five ranks.
    chunks=[]
    page=''
    for section in text.split('\n\n'):
        blocks=[section] if len(section)<=limit else section.splitlines()
        for block in blocks:
            if page and len(page)+len(block)+2>limit:
                chunks.append(page)
                page=''
            page+=('\n\n' if page else '')+block
    if page:chunks.append(page)
    return chunks

def prop(a,d,now,compact):
    c=st.prop(a,d,now)
    body=notes.prop(a,d,now,compact)
    if compact:
        reason=next(iter(c['need']+c['risks']),None)
        return esc(f"{c['score']}/100 · "+body+(' · eksik '+reason if reason else ''))
    points=', '.join(f'{k} +{v}' for k,v in c['parts'].items())
    return bold(f"🥇 {a} · {c['score']}/100 · {c['band']}")+'\n'+esc(body)+'\n'+esc(points or 'Puanlanan teyit yok')+'\n'+esc('Eksik teyit · '+(', '.join(c['need']+c['risks']) or 'firma limitleri bilinmiyor'))

def report(d,now):
    phase,reason=health.stage(d,now)
    if phase in ('waiting','error'):
        return bold(health.status_message(d,now))+'\nEARLY PUMP · LONG · SHORT · PUMP SHORT · PROP (XAU / XAG / BTC) · MAKRO · DEX\nTARAMA ve GÜNCELLEMELER veri geldikçe yayınlanacak.'
    rows=radar.rank(radar.latest.get('rows',[]),now)
    groups=ranked(now,rows)
    changes=[esc(t) for ts,t in list(notes.updates) if 0<=now-ts<=300]
    sections=[bold('ATLAS INTELLIGENCE 4.0 · PAPER · '+notes.stamp(now)),'Puanlar araştırma önceliğini gösterir.']
    if phase=='partial':sections[1]+=' '+reason
    sections.extend(short_list(k,groups[k]) if rows else bold(title(k))+' · Güncel analiz bekleniyor.' for k in KINDS)
    sections.extend([bold('🥇 XAU / XAG / BTC / ETH analizleri · PROP')+'\n'+'\n'.join(prop(a,d,now,True) for a in st.layers.props)+'\nGate metalleri spot fiyatlardan ayrışabilir.',
        bold('🌍 MAKRO VE DOMİNANS')+'\n'+esc(notes.macro(d,now))+'\n'+esc(notes.risk(d,now)),
        bold('📊 TARAMA KAPSAMI')+'\n'+esc(coverage(d)+'\n'+health.explain(rows,d,now)),
        bold('GÜNCELLEMELER')+'\n'+('\n'.join(changes[-4:]) or 'Yeni değişiklik yok.'),
        bold('DEX')+'\n'+esc(sources(d,now))])
    sections.append(paper_positions(d))
    if rows:sections.append(esc(health.funnel_text(health.filters(rows,now))))
    return '\n\n'.join(sections)

def outcomes(now):
    # Observe only fills tagged by the 3.2 engine. Never replay historical signals.
    groups=defaultdict(list)
    with sqlite3.connect('file:atlas.sqlite?mode=ro',uri=True) as db:
        for payload, in db.execute("select payload from events where t>=? and json_extract(payload,'$.event') in ('SL','TP')",(now-30*86400,)):
            e=json.loads(payload)
            for k,v in e.get('position',{}).get('researchScores',{}).items():groups[k+' · '+st.band(v)].append(e['net'])
    return '\n'.join(f"{k} · {len(v)} kapanış · zararlı {sum(n<0 for n in v)} · net {sum(v):+.6f} USDT" for k,v in groups.items()) or '3.2 puanlı kapanış henüz yok.'

def answer(cmd,arg,d,now):
    if not d or cmd=='/erken':return esc(notes.answer(cmd,arg,d,now))
    if cmd=='/rapor':return report(d,now)
    if cmd=='/prop' and 0<=now-d.get('status',{}).get('prop2000',{}).get('t',0)<45:
        return esc(d['status']['prop2000']['text'])
    if cmd=='/prop':return '\n\n'.join(prop(a,d,now,False) for a in st.layers.props)+'\n'+esc(notes.macro(d,now))
    if cmd=='/performans':return esc(notes.answer(cmd,arg,d,now)+'\nSon 30 gün\n'+outcomes(now))
    if cmd=='/durum':return esc(health.status_message(d,now)+'\n'+coverage(d)+'\n'+notes.answer(cmd,arg,d,now).removeprefix(notes.coverage(d)).lstrip())
    if health.stage(d,now)[0] in ('waiting','error'):return esc(health.status_message(d,now))
    rows=radar.rank(radar.latest.get('rows',[]),now)
    if not rows:return esc(coverage(d)+'\n'+health.explain(rows,d,now))
    groups=ranked(now,rows)
    if cmd=='/radar':return esc(coverage(d)+'\n'+health.funnel_text(health.filters(rows,now)))+'\n\n'+'\n\n'.join(short_list(k,groups[k]) for k in KINDS)
    k={'/pumplong':st.PUMP,'/pump':st.EARLY,'/momentum':st.MOMENTUM,'/long':st.LONG,'/short':st.SHORT,'/pumpshort':st.FADE}[cmd]
    if not groups[k]:return short_list(k,[])+'\n'+esc(health.explain(rows,d,now))
    text=message(*groups[k][0],d,now)
    if len(groups[k])>1:text+='\n\n'+short_list(k,groups[k][1:5])
    return text

def change(old,c):
    active=st.eligible(c) and c['score']>=st.STRONG
    previous=old and old.get('active')
    if previous and not active:
        if any('eski' in risk or 'eksik dilim' in risk or 'teyitsiz' in risk for risk in c['risks']):return 'Veri eksik · teyit askıda'
        return 'İzlemeye geriledi' if st.eligible(c) else 'Aday geçersiz'
    if not active:return
    if not previous:return 'Yeni güçlü aday'
    if set(old.get('risks',[]))!=set(c['risks']):return 'Risk değişti'
    if set(c['parts'])-set(old.get('parts',[])) or (not old.get('confirmed') and c['confirmed']):return 'Yeni teyit'
    if set(old.get('parts',[]))-set(c['parts']):return 'Teyit zayıfladı'


def automatic(prior,d,now,rows):
    for r in radar.rank(rows,now):
        symbol=r['symbol']
        choices=st.evaluate(r,now)
        for k in KINDS:
            key=k+'/'+symbol
            old=prior.get(key)
            if not old and k not in choices:continue
            c=choices.get(k) or st.card(k,{},['aktif kontrat doğrulanamadı'])
            if old and old.get('checked')==r['checked']:continue
            event=change(old,c)
            if not event and not old:continue
            active=st.eligible(c) and c['score']>=st.STRONG
            if event:
                uid=f"signal/{key}/{int(r['checked']*1000)}"
                caption=event+' · '+symbol+' · '+k
                text=bold(event)+'\n'+message(r,c,d,now)
                yield uid,text,r,c,caption
            prior[key]=dict(active=active,checked=r['checked'],confirmed=c['confirmed'],parts=list(c['parts']),risks=c['risks'])
