"""Read-only Turkish report. Atlas owns all Codex calls and all positions."""
from datetime import datetime,timezone,timedelta
from pathlib import Path
import json,math,os,time,tempfile
import storage
from atlas_core import TF,dominance,regime,setup,DOM_LABEL,DOM_UPPER,DOM_LOWER,dominance_config
from atlas_check import check
from atlas_watch import rsi14

R=Path('runtime')
LABEL={5:'5M',15:'15M',60:'1H',240:'4H'}
TR=timezone(timedelta(hours=3))
def clock(t):
    return datetime.fromtimestamp(t,TR).strftime('%d.%m %H.%M.%S')

def num(x):
    if x==0:return '0'
    return (f'{x:,.10f}' if abs(x)<.001 else f'{x:,.2f}' if abs(x)>=100 else f'{x:,.6f}').rstrip('0').rstrip('.').translate(str.maketrans(',.','.,'))

def band(a,b):
    return num(a)+'–'+num(b)

def gaps(items,inv=False):
    return ', '.join(('↑' if (side>0)!=inv else '↓')+band(lo,hi) for side,lo,hi in items) or '—'

def structure(f):
    out=[]
    for key,label in [('bos','BOS'),('choch','CHoCH'),('sweep','süpürme'),('retest','test'),('div','RSI uyumsuzluğu')]:
        if f[key]:out.append(label+('↑' if f[key]>0 else '↓'))
    return ', '.join(out) or '—'

def scenario(f):
    up=f['trend']>0
    lo,hi=f['support'],f['resistance']
    pivot=f['vwap']
    strength=f['adx']>=18
    direction='yukarı' if up else 'aşağı'
    aligned=(f['rsi']-50)*f['trend']>0 and f['macd'][2]*f['trend']>0
    quality='momentum uyumlu' if aligned else 'momentum teyidi eksik'
    if f['rv']<1.15:quality+=', hacim zayıf'
    if f['sweep']:quality+=', '+('alt' if f['sweep']>0 else 'üst')+' sınır süpürüldü'
    if not strength:quality+=', ADX düşük'
    cont,rev=(hi,lo) if up else (lo,hi)
    follow,reverse=('üstü','altı') if up else ('altı','üstü')
    return (f"EMA yönü {direction}, {quality}",f"{num(cont)} {follow}",f"{num(rev)} {reverse}",f"{band(lo,hi)} · VWAP {num(pivot)}")

def micro(q,t):
    stale=q.get('stale',[])
    if not q.get('fresh') or stale:
        return 'Mikro teyit kapalı. Eksik veya eski alanlar '+(', '.join(stale) or 'WS verisi')+'.'
    p=q['last']
    flow=q['buy60']-q['sell60']
    ob=q['imbalance']
    text=[f"Son {num(p)} · spread {num(round(q['spread'],2))} bp · oturum CVD {num(round(q['cvd'],3))} · son 60 sn net {num(round(flow,3))} · defter {ob:+.2f} · OI {num(q['oi'])} · funding %{q['rate']*100:+.5f}."]
    if abs(q['rate'])>.0002:
        if q['rate']*flow<0:text.append('Funding yönü ile agresif akış ayrışıyor. Tek başına sıkışma teyidi yok.')
        else:text.append('Akış funding ödeyen tarafta. Aynı yönde pozisyon taşımak maliyetli.')
    if not flow:text.append('Son pencerede net işlem baskısı yok.')
    elif abs(ob)<.1:text.append('Derinlik dengeli. Akış için belirgin defter teyidi yok.')
    elif flow*ob<0:text.append('Agresif işlemler ve bekleyen emirler ters yönde.')
    else:text.append(('Alıcılar' if flow>0 else 'Satıcılar')+' hem akışta hem derinlikte ağır basıyor.')
    if flow*q['cvd']<0:text.append('Son dakika akışı oturumun birikimli yönüne karşı.')
    if 'oiDelta' in q and 0<=t-q.get('contract_stats',0)<=90:
        oi,dp=q['oiDelta'],q['priceDelta']
        if oi==0 or dp==0:why='Fiyat ve OI birlikte yön teyidi vermiyor.'
        elif oi>0:why='Açık pozisyon artışı '+('yükselişe' if dp>0 else 'düşüşe')+' eşlik ediyor. Yeni pozisyonların tarafı kesin değil.'
        else:why=('Yükseliş short kapanışlarıyla' if dp>0 else 'Düşüş long kapanışlarıyla')+' uyumlu olabilir.'
        text.append(f"Son istatistik {clock(q['contract_stats'])} · Δ fiyat {num(round(dp,12))} · Δ OI {num(round(oi,4))}. {why}")
    else:text.append('Eşzamanlı fiyat ve OI değişimi eksik. Sıkışma çıkarımı yok.')
    if q['rate']:text.append(('Long' if q['rate']>0 else 'Short')+' tarafı funding öder. Bu tek başına yön teyidi sağlamaz.')
    text.append(f"Fiyat {clock(q['tickers'])} · defter {clock(q['order_book'])} · son işlem {clock(q['trades'])}.")
    return ' '.join(text)

def hypothesis(closes):
    # Only for independently licensed, continuous, real closed dominance candles.
    if len(closes)<15:return None,'Yetersiz kapanış'
    current=rsi14(closes)
    if len(closes)<16:return current,'Geçiş için bir kapanış daha gerekli'
    prev=rsi14(closes[:-1])
    if current is None or prev is None:return None,'Değişim yok'
    method,side=dominance(prev,current)
    if not side:return current,'Yeni eşik geçişi yok'
    return current,('Long' if side>0 else 'Short')+' araştırması · '+('doğrudan geçiş' if method=='cross' else 'eşikten dönüş')

def closed_series(rows,n,now):
    end=int(now//(60*n))*60*n
    seq=[]
    for row in reversed(rows):
        if row.get('closed') is not True or row.get('end')!=end or row.get('minutes')!=n:break
        if not 0<row.get('close',0)<=100 or not 0<=row.get('received',0)-end<=120 or row['received']>now:break
        seq.append(row['close'])
        end-=60*n
    return seq[::-1]

def confirmations(d,n,side):
    notes=[]
    for s,m in d['GateContracts'].items():
        if m['asset'] in ('XAU','XAG'):continue
        f,g=[d['GateREST'].get(s+str(k)) for k in (n,TF[n])]
        if check(f,n,d['utc']) or check(g,TF[n],d['utc']):
            notes.append(m['asset']+' mum eksik')
            continue
        chosen,tests=setup(f,g)
        reasons=[]
        if chosen!=side:reasons.append('yapı')
        if g['trend']!=side:reasons.append('üst yön')
        if not tests['volume']:reasons.append('hacim')
        if (f['rsi']-50)*side<=0:reasons.append('RSI')
        if not tests['strength']:reasons.append('ADX')
        q=d['GateWS'].get(s,{})
        if not q.get('fresh'):reasons.append('WS eksik')
        elif q['imbalance']*side<-.35 or q.get('pressure',0)*side<-.65:reasons.append('akış ters')
        notes.append(m['asset']+' '+('/'.join(reasons) if reasons else 'uyumlu'))
    return ' · '.join(notes)

def dominance_view(d):
    now=d['utc']
    cg=d['providers'].get('CoinGecko')
    lines=[f'## Dominans ve {DOM_LABEL} izlemesi']
    if isinstance(cg,dict) and 0<=now-cg['checked']<=310:
        lines.append(f"**CoinGecko ilk 125** · USDT %{cg['usdtPct']:.4f} · BTC %{cg['btcPct']:.4f} · alım {clock(cg['checked'])} · en eski bileşen {clock(cg['oldest'])}. Bunlar anlık paylar. RSI girdisi değiller.")
    else:lines.append('CoinGecko ilk 125 güncel ölçüm bekliyor.')
    from atlas_sources import summary
    lines.extend(summary(d['providers'],now))
    tv=d.get('TradingView',{})
    lines.append('**TradingView** · '+' · '.join(k+' '+(num(tv[k][1])+' '+clock(tv[k][0]) if k in tv else 'yok') for k in ('BTC.D','DXY')))
    lines.append(f'RSI14 aşağıdan {DOM_UPPER} veya üzerine gelirse LONG, yukarıdan {DOM_LOWER} veya altına gelirse SHORT fırsatı izlenir. {DOM_UPPER} altına dönüş LONG, {DOM_LOWER} üstüne dönüş SHORT teyididir. RSI için 15, ilk geçiş için 16 ardışık kapanış gerekir. CoinGecko ve TradingView serileri birleştirilmez.')
    licensed=R/'usdt_d_closed.json'
    src={}
    if licensed.exists():
        try:
            raw=json.loads(licensed.read_text(encoding='utf-8-sig'))
            if raw.get('licensed') is True and raw.get('symbol')=='USDT.D' and raw.get('source') not in (None,'','CoinGecko','TradingView','CRYPTOCAP:USDT.D'):src=raw
        except (OSError,ValueError,AttributeError):pass
    for n,label in {**LABEL,1440:'1D'}.items():
        v=tv.get('USDT.D:'+str(n))
        shown=f"TradingView kapanış %{v[1]:.4f} · RSI14 {v[2]:.2f} · {clock(v[0])}" if v and v[0]==int(now//(60*n))*60*n else 'TradingView kapanışı yok'
        try:seq=closed_series(src.get('bars',{}).get(str(n),[]),n,now)
        except (KeyError,ValueError,TypeError,AttributeError):seq=[]
        r,note=hypothesis(seq)
        if len(seq)>=16 and r is not None:
            prev=rsi14(seq[:-1])
            if prev is not None:
                _,side=dominance(prev,r)
                if side and n in TF:note+=' · Yalnız izleme. Eksik teyitler · '+confirmations(d,n,side)
        lines.append(f"- {label} · {shown} · Bağımsız kaynak {src.get('source','yok')} · {len(seq)} kapanış · RSI14 "+(f'{r:.2f}' if r is not None else '—')+' · '+note)
    return lines

def fmt_news(d,a):
    eligible=[z for z in d['news'] if z[2] in (a,'ALL') and 0<=d['utc']-z[0]<=21600]
    trusted=[z for z in eligible if z[5]]
    if trusted:return ' / '.join(f"{z[1]} {clock(z[0])} · {z[-1][:170]}" for z in trusted[:2])
    focus={'BTC':'Madencilik veya ETF akışı','ETH':'Ağ veya ETF akışı','XRP':'Regülasyon veya arz','PEPE':'Listeleme veya arz','RIVER':'Kilit açılımı veya proje duyurusu','XAU':'Merkez bankası alımı veya jeopolitik gelişme','XAG':'Sanayi talebi veya arz'}
    return focus[a]+' için son altı saatte izlenen kaynaklarda doğrulanmış yeni kayıt yok.'

def asset(d,a):
    now=d['utc']
    s=next((s for s,m in d['GateContracts'].items() if m['asset']==a),None)
    if not s:return ['## '+a,'Aktif kontrat teyidi yok.']
    q=d['GateWS'].get(s,{})
    fs={n:d['GateREST'].get(s+str(n)) for n in LABEL}
    fs={n:f for n,f in fs.items() if not check(f,n,now)}
    metal=a in ('XAU','XAG')
    macro={'BTC':'USDT payının yönü ile DXY hareketi birlikte doğrulanmadan dolar kaynaklı yön çıkarılamaz.',
           'XAU':'Gün içi reel faiz ve dolar değişimi için eşzamanlı veri gerekiyor.',
           'XAG':'Faiz duyarlılığı yanında sanayi talebi ve altın/gümüş oranı izlenmeli.'}.get(a,'BTC ağırlığı ile BTC dışı piyasa değerinin birlikte değişimi doğrulanmadığı için altcoin rotasyonu varsayılmadı.')
    if metal and 'XAU/XAG' in d['macro']:macro+=f" Gate altın/gümüş oranı {d['macro']['XAU/XAG'][1]:.2f}."
    out=['## '+a,'**Makro** · '+macro,'**Temel** · '+fmt_news(d,a),'**Mikro** · '+micro(q,now)]
    if not fs:return out+['Kapanmış teknik veri yok.']
    summary=[]
    if 5 in fs and 240 in fs:
        f=fs[5]
        summary.append('5M ve 4H EMA yönleri '+('uyumlu.' if f['trend']==fs[240]['trend'] else 'çelişiyor.'))
        if q.get('fresh'):
            summary.append('Anlık fiyat 5M VWAP '+('üzerinde.' if q['last']>f['vwap'] else 'seviyesinde veya altında.'))
            flow=q['buy60']-q['sell60']
            if flow*(f['rsi']-50)<0:summary.append('Son dakika işlem baskısı 5M RSI yönüne ters.')
            if q['imbalance']*f['trend']<-.25:summary.append('Defter kısa vadeli trendin karşısında.')
    out.append('**Teknik** · '+' '.join(summary))
    table=['| Periyot | Kapanış TSİ | Fiyat | RSI14 | ADX | Hacim | Yapı | FVG | iFVG | Likidite adayları ↓ / ↑ |',
           '|---|---|---:|---:|---:|---:|---|---|---|---|']
    scenarios=['| Periyot | Eğilim ve teyit | Devam | Dönüş riski | Yatay bant ve denge |',
               '|---|---|---|---|---|']
    for n,label in LABEL.items():
        if n not in fs:
            table.append(f'| {label} | Güncel kapanış bekleniyor |'+ ' — |'*8)
            continue
        f=fs[n]
        liq=' / '.join(num(f['swing'][key][0]) if key in f['swing'] else '—' for key in ('1','-1'))
        table.append(f"| {label} | {clock(f['t'])[-8:]} | {num(f['c'])} | {f['rsi']:.1f} | {f['adx']:.1f} | {f['rv']:.2f}× | {structure(f)} | {gaps(f['fvg'])} | {gaps(f['ifvg'],True)} | {liq} |")
        scenarios.append('| '+label+' | '+' | '.join(scenario(f))+' |')
    out.extend(['\n'.join(table),'\n'.join(scenarios)])
    reasons=[]
    if metal and (regime(now) in ('holiday','weekend') or d['macro'].get(a+'_OPEN',[0,0])[1]!=1):reasons.append('Tatil veya dayanak seansı teyitsiz')
    if not q.get('fresh'):reasons.append('Mikro veri eksik')
    if q.get('spread',0)>(5 if metal else 12):reasons.append('Spread sınırı aşıldı')
    names={'BOS/retest yok':'kırılım veya yeniden test yok','sweep/retest yok':'süpürme veya yeniden test yok','ust trend ters':'üst trend ters','giris suresi doldu':'giriş süresi doldu','acildi':'sanal giriş açıldı'}
    for k,v in d['confirmations'].get(s,{}).items():reasons.append(k.upper()+' '+names.get(v,v))
    out.append('**Atlas kararı** · '+' · '.join(reasons))
    return out

def render(d):
    t=d['utc']
    tickers=[s for s,q in d['GateWS'].items() if q.get('fresh')]
    lines=['# Atlas · Beş dakikalık piyasa özeti',
           f"**{clock(t)} TSİ** · Atlas {d['version']} · {len(tickers)}/7 tam mikro veri · {d['balance']:.4f} USDT · Açık pozisyon {len(d['positions'])}",
           'Python özeti · [İlk Codex değerlendirmesi](analysis_codex.md) · [İlk kaynak kaydı](analysis_first.json)',
           '## Piyasa görünümü']
    groups={'yukarı':[],'aşağı':[],'karışık':[]}
    for s,m in d['GateContracts'].items():
        fs=[d['GateREST'].get(s+str(n)) for n in LABEL]
        if any(check(x,n,t) for n,x in zip(LABEL,fs)):continue
        bias=sum(x['trend'] for x in fs)
        groups['yukarı' if bias==4 else 'aşağı' if bias==-4 else 'karışık'].append(m['asset'])
    if len(tickers)<7:lines.append('Mikro veri eksik · '+', '.join(s for s in d['GateContracts'] if s not in tickers))
    lines.append('Dört periyotta EMA20/50 yönü · '+' · '.join(k+' '+(', '.join(v) or '—') for k,v in groups.items()))
    cautions=[]
    for s,m in d['GateContracts'].items():
        f=d['GateREST'].get(s+'5')
        h=d['GateREST'].get(s+'60')
        q=d['GateWS'].get(s,{})
        if check(f,5,t) or check(h,60,t) or not q.get('fresh'):continue
        if h['trend']*(f['rsi']-50)<0 and h['adx']>=20:cautions.append(m['asset']+' 5M momentumu saatlik trende ters')
        if f['bos'] and f['rv']>=2:cautions.append(m['asset']+' 5M hacimli kırılım')
        if abs(q['imbalance'])>.60 and q['imbalance']*(q['buy60']-q['sell60'])<0:cautions.append(m['asset']+' derinlik ve akış ayrışıyor')
    if cautions:lines.append('**Öne çıkanlar** · '+' · '.join(cautions))
    p=d['providers']
    refs=[]
    for key,desc in [('DGS2','2Y'),('DGS10','10Y'),('DFII10','10Y reel'),('VIXCLS','VIX'),('DTWEXBGS','BroadUSD')]:
        v=p.get('FRED:'+key)
        if isinstance(v,dict):refs.append(f"{desc} {num(v['value'])} ({v['date']})")
    lines.append('**FRED** · '+' · '.join(refs)+'. BroadUSD ayrı bir günlük endekstir. DXY yerine kullanılmaz. Önceki günlerin ölçümleri gün içi teyide katılmaz.')
    if d['BLS']:
        lines.append('**BLS** · '+' · '.join(clock(ts)+' '+name for ts,name in d['BLS'] if ts>=t)[:350])
    seen=set()
    for ts,source,a,imp,side,verified,title in d['news']:
        if (ts,source) in seen:continue
        seen.add((ts,source))
        lines.append(f"- {source} · {clock(ts)} · "+('teyitli' if verified else 'teyitsiz, yön puanı yok')+' · '+title.replace('\n',' ')[:180])
        if len(seen)>=3:break
    import atlas_digest
    lines.extend(atlas_digest.lines(d))
    lines.extend(dominance_view(d))
    lines+=['## Senaryolar nasıl okunur?',
        'Devam ve dönüş sütunları ilgili periyotta kapanış ve başarılı yeniden test gerektiren izleme seviyeleridir. Yatay bandın alt ve üst uçları önceki 20 mumun destek ve direncidir. Oklar boşluğun yönünü, iFVG sütunu son mumda tersine dönen boşluğu gösterir. Likidite adayları teyitli salınım dip ve tepeleridir. Bu seviyelerde emir biriktiği doğrulanmış değildir.',
        'CVD bağlantı boyunca biriken kontrat farkıdır. Net akış son 60 saniyeye veya bağlantı daha yeniyse mevcut süreye aittir. Farklı kontratların ham adetleri karşılaştırılamaz. Atlas puanı kazanma olasılığı değildir.']
    for a in ('BTC','ETH','XRP','PEPE','RIVER','XAU','XAG'):lines.extend(asset(d,a))
    lines+=['## Codex notu']
    ai=R/'atlas_ai.txt'
    first=R/'analysis_codex.md'
    if ai.exists() and first.exists() and ai.stat().st_mtime>first.stat().st_mtime and ai.stat().st_size:
        lines.append('Son otomatik yorum · '+clock(ai.stat().st_mtime)+' TSİ. Aşağıdaki yorum kendi veri zamanına aittir.')
        lines.append(ai.read_text(encoding='utf8')[:15000])
    else:
        lines.append('İlk değerlendirmeden sonra yeni otomatik yorum yok. İlk Codex görüşü aşağıda ayrı zaman damgasıyla korunuyor.')
        if first.exists():lines.append(first.read_text(encoding='utf-8-sig').replace('# Atlas · Codex','### Atlas · Codex',1))
    return '\n\n'.join(lines)+'\n'

def replace_text(path,content):
    with tempfile.NamedTemporaryFile(mode='w',encoding='utf8',dir=path.parent,delete=False) as f:
        tmp=Path(f.name)
        f.write(content)
    try:
        for wait in (.04,.1,.25,.5,None):
            try:
                tmp.replace(path)
                return
            except PermissionError:
                if wait is None:raise
                time.sleep(wait)
    finally:tmp.unlink(missing_ok=True)

def update():
    d=json.loads((R/'atlas.json').read_bytes())
    now=time.time()
    if not 0<=now-d['utc']<=10:raise ValueError('stale')
    text=render(d)
    replace_text(R/'analysis_latest.md',text)
    return d['utc']

def serve():
    target=R/'analysis_status.json'
    while True:
        try:
            ts=update()
            due=(int((time.time()-45)//300)+1)*300+45
            state=dict(pid=os.getpid(),dominanceConfig=dominance_config(),snapshot=ts,updated=time.time(),next=due)
        except Exception as e:
            due=time.time()+15
            state=dict(pid=os.getpid(),dominanceConfig=dominance_config(),error=type(e).__name__,next=due)
            try:
                if time.time()-(R/'atlas.json').stat().st_mtime>15:
                    replace_text(R/'analysis_latest.md',f'# USDT.D RSI14 {DOM_LABEL} · Canlı veri bekleniyor\n\nAtlas kaydı eski. Yeni sinyal değerlendirilmedi. [İlk Codex analizi](analysis_codex.md)\n')
            except OSError:pass
        try:storage.atomic(target,state)
        except OSError:pass
        time.sleep(max(1,due-time.time()))

if __name__=='__main__':
    os.chdir(Path(__file__).resolve().parent)
    with storage.exclusive('atlas_analysis'):serve()

