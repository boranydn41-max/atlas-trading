"""One poller, independent command, schedule and outbound workers."""
import json, os, queue, threading, time, re
from pathlib import Path
import atlas_research as research
import atlas_radar as radar
import atlas_telegram as tg
import storage
import atlas_notes as notes
import atlas_bulletin as ui
import atlas_health as healthcheck
import atlas_tracking
import atlas_breakout as breaks
import atlas_research_alerts as research_alerts

HELP='/scalp /shortterm /midterm /longterm /kaynaklar /audit /prop /durum /rapor /pump /pumplong /momentum /long /short /pumpshort /analiz BTC /erken /grafik BTC 5m /radar /performans /makro /strateji /haber /tekrar /bildirim /katalizor /yardim'


def urgent_research(card,previous,now):
    if card['kind'] not in (ui.st.EARLY,ui.st.PUMP,ui.st.MOMENTUM):return False
    if card['risks'] or card['need'] or card['score']<85 or not ui.st.eligible(card):return False
    if previous and now-previous['t']<3600:
        return card['score']>=previous['score']+15 or (card['confirmed'] and not previous['confirmed'])
    return True

def research_candidate(row,card,now):
    """A selective observation, not an entry authorisation."""
    if not card or card.get('score',0)<60:return False
    if ui.st.eligible(card) and not card.get('risks'):return True
    if card['kind'] not in (ui.st.EARLY,ui.st.PUMP,ui.st.MOMENTUM) or card['score']<75:return False
    x=row.get('micro') or {}
    f=(row.get('frames') or {}).get('5m') or {}
    day=x.get('futureDay',x.get('day'))
    if not isinstance(day,(int,float)) or not 0<=day<=30:return False
    if not 0<=now-row.get('checked',0)<90 or not 0<=now-f.get('t',0)<300:return False
    if not 0<=now-x.get('flowTime',0)<90 or not 0<=now-x.get('spotTime',0)<90:return False
    if (x.get('cvd') or 0)<=0 or (x.get('spotDelta') or 0)<=0 or f.get('rv',0)<1.6:return False
    if any(not (risk.startswith('eksik dilim ') or risk in ('defter yenilenmeli','türev veya baz eksik')) for risk in card.get('risks',[])):return False
    p=card.get('parts',{})
    return all(k in p for k in ('pozitif CVD','spot alım','hacim anomalisi')) and any(k in p for k in ('birikim','daralan bant','yukarı yapı','kırılım','OI artışı'))


def growth_context(row,now,reasons=None):
    """Research-only quality gate. Initial thresholds, not calibrated probabilities."""
    import math
    fs=row.get('frames') or {}; x=row.get('micro') or {}
    def reject(reason):
        if reasons is not None:reasons[reason]+=1
        return None
    if row.get('quality')=='STALE' or not 0<=now-row.get('checked',0)<120:return reject('derin analiz eski')
    f,m,h=(fs.get(k) or {} for k in ('5m','15m','1h'))
    for z,period in ((f,300),(m,900),(h,3600)):
        if not 0<=now-z.get('t',0)<period:return reject('5m/15m/1h veri eksik/eski')
    def finite(*values):return all(isinstance(v,(int,float)) and math.isfinite(v) for v in values)
    price=f.get('c'); atr=f.get('atr'); vw=f.get('vwap'); day=x.get('futureDay',x.get('day'))
    bid=x.get('bid'); oi=x.get('oi'); cvd=x.get('cvd'); spot=x.get('spotDelta')
    if not finite(price,atr,vw,day,bid,oi,cvd,spot,f.get('rsi'),m.get('rsi'),h.get('rsi'),f.get('rv'),m.get('adx')):return reject('indikatör/spot/OI verisi eksik')
    if min(price,atr,vw,bid)<=0 or not -5<=day<=30:return reject('günlük hareket aralık dışında')
    if f['rsi']>=75 or m['rsi']>=78 or h['rsi']>=80 or price>vw+3*atr:return reject('RSI/VWAP uzama')
    if x.get('volume',0)<1e6 or x.get('depth',0)<3000 or not 0<=x.get('spread',999)<=12:return reject('likidite/spread')
    if x.get('repeatRatio',0)>.75 or x.get('negativeCvd') or x.get('buyFading'):return reject('zayıflayan akış/işlem örüntüsü')
    if not (0<=now-x.get('flowTime',0)<90 and 0<=now-x.get('spotTime',0)<90 and 0<=now-x.get('oiTime',0)<610 and 0<=now-x.get('book_ticker',0)<60):return reject('akış/defter/OI eski')
    if min(cvd,spot)<=0 or not 0<=oi<=.12 or f['rv']>15:return reject('spot/vadeli/OI yönü veya aşırı hacim')
    if abs(x.get('rate') or 0)>.001 or abs(x.get('basis') or 0)>.012:return reject('funding/baz aşırılığı')
    if m.get('trend')==-1 or h.get('trend')==-1:return reject('15m/1h trend ters')
    levels=[z.get('resistance') for z in (f,m,h)]
    if not all(finite(v) and v>0 for v in levels):return reject('direnç verisi eksik')
    ref=max(price,bid)
    overhead=min((v for v in levels if v>ref),default=None)
    room=(overhead/ref-1)*100 if overhead else None
    # A base can be near resistance; it is not an accepted breakout.
    a=m.get('advanced') or {}; fa=f.get('advanced') or {}
    base=(a.get('squeeze') or a.get('phase')=='birikim adayı' or fa.get('phase')=='birikim adayı')
    changes=row.get('changes') or {}; move=changes.get('15')
    if base and finite(move) and abs(move)<=2 and f['rsi']<68 and 1.15<=f['rv'] and price<=vw+1.5*atr and f.get('bos')!=1:
        return dict(stage='ERKEN BİRİKİM',room=room,flow=x['flowTime'],spot=x['spotTime'])
    # Continuing momentum needs accepted structure, not simply a candle near resistance.
    if m.get('adx',0)<20 or m.get('trend')!=1 or h.get('trend')!=1:return reject('birikim yok/trend gücü yetersiz')
    if not (f.get('retest')==1 or m.get('retest')==1 or (m.get('bos')==1 and bid>=m['resistance'])):return reject('kırılım/retest teyitsiz')
    if bid<vw or (room is not None and room<max(1.0,100*atr/ref)):return reject('VWAP/direnç mesafesi')
    if f['rv']<1.3:return reject('göreli hacim düşük')
    return dict(stage='TREND DEVAMI',room=room,flow=x['flowTime'],spot=x['spotTime'])


def growth_sample(previous,evidence,now):
    if not evidence:return None,False
    if not previous or now-previous['at']>600 or previous['stage']!=evidence['stage']:
        return dict(evidence,at=now),False
    ready=(evidence['flow']-previous['flow']>=90 and evidence['spot']-previous['spot']>=90)
    return previous,ready


def observed_technical(row,now):
    """Closed-bar evidence only; no plan, no order, no claimed win rate."""
    import math
    if not ui.st.future(row) or row.get('quality')=='STALE':return []
    if not 0<=now-row.get('checked',0)<120:return []
    x=row.get('micro') or {}
    if x.get('volume',0)<1e6 or x.get('spread',999)>12 or x.get('depth',0)<3000:return []
    if x.get('repeatRatio',0)>.75:return []
    result=[]
    for k,period in (('5m',300),('15m',900),('1h',3600)):
        f=(row.get('frames') or {}).get(k) or {}
        a=f.get('advanced') or {}
        if not a or not 0<=now-f.get('t',0)<period:continue
        bb=f.get('bb') or []
        macd=f.get('macd') or []
        price=f.get('c')
        rv=f.get('rv')
        rsi=f.get('rsi')
        prior=a.get('priorRSI')
        delta=a.get('histDelta')
        if len(bb)!=2 or len(macd)<3:continue
        if not all(isinstance(v,(float,int)) and math.isfinite(v) for v in (price,rv,rsi,prior,delta,*bb,macd[2])):continue
        if not 1.5<=rv<=15 or not price>0 or not 0<bb[0]<bb[1]:continue
        for side in (1,-1):
            outside=price>bb[1] if side>0 else price<bb[0]
            impulse=side*delta>0 and side*(rsi-prior)>0
            div=any(v[1]==side and v[2]=='normal' for v in a.get('divergence',[]) if len(v)>=3)
            turn=(prior<30<=rsi if side>0 else prior>70>=rsi)
            kind=None
            if a.get('squeeze') and a.get('expanding') and outside and impulse:
                kind='Bollinger sıkışması açılıyor'
            elif div and impulse and (f.get('choch')==side or a.get('fake')==side):
                kind='RSI/MACD uyumsuzluğu ve yapı dönüşü'
            elif turn and impulse and rv>=2:
                kind='RSI uç bölgeden dönüş'
            elif f.get('bos')==side and impulse and rv>=2 and side*macd[2]>0:
                kind='Hacimli momentum ve yapı değişimi'
            if kind:
                result.append(dict(kind=kind,side=side,frame=k,bar=f['t'],rv=rv))
    return result


def report_due(now,slot):
    return int(now//300)!=slot


def command(m,chat,now):
    words=m.get('text','').strip().split()
    origin=m.get('chat',{})
    if not words or origin.get('type')!='private' or str(origin.get('id'))!=chat or str(m.get('from',{}).get('id'))!=chat or not -10<=now-m.get('date',0)<300:return
    cmd=words[0].split('@')[0].lower()
    if cmd.startswith('/') and cmd in HELP.split():return cmd,' '.join(words[1:3]).upper()


def answer(cmd,arg,d,now):
    import atlas_horizons as horizons
    if cmd in horizons.RULES:return ui.esc(horizons.report(cmd,radar.latest.get('rows',[]),now))
    if cmd=='/audit':return ui.esc(horizons.audit_report())
    if cmd=='/kaynaklar':return ui.esc(horizons.sources(now))+'\n'+answer('/haber',arg,d,now)
    if cmd=='/yardim':return HELP
    if cmd=='/strateji':
        import atlas_validation
        lines=[]
        for name,z in {**atlas_validation.reports,**(d or {}).get('status',{}).get('horizonStats',{})}.items():
            net=z.get('expectancy')
            lines.append(f"{name} · {z.get('count',0)}/{z['recorded']} · net beklenti "+('—' if net is None else f"{net:+.3%}")+
                         (' · PAPER uygun' if z.get('eligible') else ' · araştırma'))
        return ui.esc('\n'.join(lines) or 'Örnek bekleniyor')
    if cmd=='/katalizor':
        import atlas_catalyst as cat
        rows=sorted((e for e in cat.events.copy().values() if 0<=now-e['published']<86400),key=lambda e:e['published'],reverse=True)[:8]
        return ui.esc('🌐 ATLAS · KATALİZÖR RADARI\n'+('\n\n'.join(e['symbol']+' · '+e['kind']+' · '+e['source']+'\n'+e['title']+'\n'+e['url'] for e in rows) if rows else 'Son 24 saatte eşleşen yeni olay yok. Kaynak erişimi: /haber'))
    if cmd=='/haber':
        import atlas_global
        sources=atlas_global.health.copy()
        import atlas_feeds,atlas_discovery
        for name in ('Reuters','AP'):
            if name not in atlas_feeds.FEEDS:sources[name]=dict(error='RSS tanımlı değil')
        for name in ('BTC','ETH','ICP','GateNews'):
            info=atlas_discovery.health.get(name,{})
            sources[name]=dict(ok=info.get('t',0)) if info.get('ok') else dict(error=info.get('error','veri yok'))
        for name in ('X','Reddit'):
            sources[name]=dict(error=(d or {}).get('status',{}).get('social',{}).get('sources',{}).get(name,'veri yok'))
        return ui.esc('\n'.join(k+' · '+('erişildi' if 0<=now-z.get('ok',0)<300 else str(z.get('error','eski'))) for k,z in sources.items()) or 'Kaynaklar kontrol ediliyor')
    if cmd=='/tekrar':
        import atlas_history
        return ui.esc(atlas_history.report(arg,now))
    if cmd=='/makro':
        if not d:return 'Güncel veri bekleniyor.'
        cross=d.get('status',{}).get('crossAsset',{})
        lines=[f"{pair} {v:+.2f} (n={n})" for pair,(v,n) in cross.items() if 'BTC_USDT' in pair or 'ETH_USDT' in pair]
        return ui.esc(tg.details(d,now)+notes.macro(d,now)+'\n5m korelasyon · Gate perp vekilleri · nedensellik göstermez\n'+
                      ('\n'.join(lines[:30]) or 'Eşzamanlı veri yetersiz'))
    return ui.answer(cmd,arg,d,now)


def research_brief(row,d,now):
    import atlas_catalyst as cat
    fs=row.get('frames') or {}
    def fmt(v,p='.5g'):return format(v,p) if isinstance(v,(int,float)) else '—'
    cap=(row.get('fundamental') or {}).get('cap') or {}
    lines=['🧭 1D / 4H / 1H / 15M']
    for k,period in (('1d',86400),('4h',14400),('1h',3600),('15m',900)):
        z=fs.get(k) or {};a=z.get('advanced') or {}
        if not 0<=now-z.get('t',0)<period:lines.append(k+' · veri eksik/eski');continue
        trend={1:'↑',-1:'↓',0:'→'}.get(z.get('trend'),'—')
        band='sıkışma' if a.get('squeeze') else 'genişliyor' if a.get('expanding') else '—' if not a else 'dengeli'
        lines.append(f"{k.upper()} {trend} RSI {fmt(z.get('rsi'),'.0f')} ADX {fmt(z.get('adx'),'.0f')} · BB {band} · MACD Δ {fmt(a.get('histDelta'),'.2g')}")
    lines.append('💰 MC $'+fmt(cap.get('market_cap'))+' · FDV $'+fmt(cap.get('fully_diluted_valuation'))+' · Arz '+fmt(cap.get('circulating_supply'))+'/'+fmt(cap.get('max_supply')))
    lines.append('Unlock takvimi teyitsiz.')
    if cat.attention(row['symbol'],now):lines.append('CoinGecko arama trendinde (sosyal duygu değil).')
    social=(row.get('fundamental') or {}).get('attention') or {}
    samples=[k+' '+str(v.get('current',0))+'/'+str(v.get('previous',0))+' özgün örnek' for k,v in social.items() if 0<=now-v.get('t',0)<900]
    lines.append('Sosyal: '+(' · '.join(samples) if samples else 'güncel X/Reddit örneği yok'))
    news=cat.context(row['symbol'],now)
    lines.append('Katalizör: '+news[0]['source']+' · '+news[0]['kind']+' · '+news[0]['url'] if news else 'Yeni katalizör doğrulanmadı.')
    lines.append(ui.economic(d or {},now))
    return '\n'.join(lines)


def technical_snapshot(r,d,now):
    """Descriptive closed-candle research, independent of entry eligibility."""
    import atlas_technical as tech
    fs=r.get('frames') or {}
    def fmt(v, spec='.4g'):
        return format(v,spec) if isinstance(v,(int,float)) else 'eksik'
    def direction(v):
        return {1:'↑',-1:'↓',0:'→'}.get(v,'—')
    lines=[ui.bold('📊 ATLAS · TEKNİK ARAŞTIRMA · '+r['symbol'].replace('_','/')),
           ui.esc('Gate USDT verisi · PAPER · emir değil'),
           ui.bold('🧭 Çoklu zaman dilimi')]
    for n,k in reversed(list(tech.PERIODS.items())):
        f=fs.get(k)
        if not f:
            lines.append(ui.esc(k+' · veri eksik'));continue
        age=now-f.get('t',0)
        fresh='güncel' if 0<=age<n*60+3 else 'eski'
        lines.append(ui.esc(f"{k} {direction(f.get('trend'))} · RSI {fmt(f.get('rsi'),'.1f')} · ADX {fmt(f.get('adx'),'.1f')} · {fresh}"))
    for k in ('1h','15m','5m'):
        f=fs.get(k) or {};a=f.get('advanced') or {}
        if not f:continue
        lines.append(ui.bold('📈 '+k+' · İndikatörler'))
        bb=f.get('bb') or [];macd=f.get('macd') or []
        lines.append(ui.esc('Bollinger '+(' / '.join(fmt(v) for v in bb) if bb else 'eksik')+' · '+('genişliyor' if a.get('expanding') else 'sıkışma' if a.get('squeeze') else 'dengeli' if a else 'durum eksik')))
        lines.append(ui.esc('MACD histogram '+fmt(macd[2] if len(macd)>2 else None)+' · Δ '+fmt(a.get('histDelta'))))
        lines.append(ui.esc('EMA9/21 '+fmt(a.get('ema9'))+' / '+fmt(a.get('ema21'))+' · VWAP '+fmt(f.get('vwap'))))
        lines.append(ui.esc('Destek '+fmt(f.get('support'))+' · Direnç '+fmt(f.get('resistance'))+' · Hacim '+fmt(f.get('rv'),'.2f')+'×'))
        div=a.get('divergence') or []
        lines.append(ui.esc('Uyumsuzluk: '+(', '.join(str(v[0])+' '+direction(v[1])+' '+str(v[2]) for v in div) if div else 'saptanmadı' if a else 'veri eksik')+' · '+str(a.get('phase','birikim verisi eksik'))))
    x=r.get('micro') or {}
    lines.append(ui.bold('💰 Para akışı'))
    lines.append(ui.esc('CVD '+fmt(x.get('cvd'))+' · Spot '+fmt(x.get('spotDelta'))+' · OI '+fmt(x.get('oi'),'.2%')+' · Funding '+fmt(x.get('rate'),'.3%')))
    lines.append(ui.bold('🌍 Temel / makro'))
    lines.append(ui.esc(ui.optional_context(r,now))[:600])
    lines.append(ui.esc(research_brief(r,d or {},now)))
    setups=r.get('setups') or []
    lines.append(ui.bold('🎯 Strateji sonucu'))
    lines.append(ui.esc('Araştırma adayları: '+', '.join(s['kind'] for s in setups[:5]) if setups else 'Teyitli yeni kurulum yok. Bu, teknik analizin yapılmadığı anlamına gelmez.'))
    lines.append(ui.esc('İşlem seviyesi veya kâr garantisi verilmez; ayrı risk teyidi gerekir.'))
    return '\n'.join(lines)


def transition(old,r):
    active=r['state'] in (radar.OK,radar.PENDING)
    if old and old['active'] and (not active or old['side']!=r['side']):return 'Önceki aday geçersiz'
    if not active:return
    if not old or not old['active']:return 'Yeni aday'
    if r['score']>old['score'] or (r['state']==radar.OK and old['state']!=radar.OK):return 'Teyit güçlendi'


def oriented(r,c):
    f=r['frames']['5m']
    side=-1 if c['kind'] in (ui.st.SHORT,ui.st.FADE) else 1
    return dict(r,sl=f['c']-side*1.5*f['atr']) if ui.st.eligible(c) else dict(r,sl=None,zone=None)


def duplicate(state,key):
    return any(key in state.get(bucket,{}) for bucket in ('sent','pending','failed'))


def receipt(state,key,item,mid,now):
    state['pending'].pop(key)
    state['sent']={k:t for k,t in state['sent'].items() if now-t<86400}
    state['sent'][key]=now
    if item.get('signal'):
        state['pending']['chart/'+key]=dict(policy=2,t=now,priority=1,parent=mid,
            chartSignal=item['signal'],candles=item.get('candles'),photo=None,text='')
    return dict(t=now,key=key,message_id=mid)


def run(status):
    token=(tg._secret or os.getenv('ATLAS_TG_TOKEN','')).strip()
    chat=os.getenv('ATLAS_TG_CHAT','').strip()
    if not token or not chat.isdecimal():raise ValueError('configuration')
    bot=tg.api(token,'getMe')['id']
    path=Path('runtime/telegram.json')
    try:state=json.loads(path.read_bytes())
    except FileNotFoundError:state={}
    if state.get('bot')!=bot or state.get('chat')!=chat:
        state=dict(bot=bot,chat=chat,offset=0,sent={},propLedger=state.get('propLedger',dict(balance=2000.0,closed=[])))
    state.setdefault('pending',{})
    state['pending']={k:v for k,v in state['pending'].items() if breaks.permitted(k) and (not k.startswith('confirmed-break/') or v.get('policy')==3)
                      and (k.startswith(('cmd/','part/cmd/')) or v.get('policy') in (2,3))}
    history=state.setdefault('confirmedBreaks',{})
    prop=state.setdefault('propLedger',dict(balance=2000.0,closed=[]))
    status['propBalance']=prop['balance']
    lock=threading.RLock()
    jobs=queue.Queue(32)
    photos=queue.Queue(12)
    def save():
        state['failed']={k:v for k,v in state.get('failed',{}).items() if time.time()-v<86400}
        storage.atomic(path,state)
    def put(key,text,photo=None,rich=False,priority=2,proof=None,signal=None,candles=None):
        with lock:
            if not breaks.permitted(key):return
            if duplicate(state,key):return
            if len(state['pending'])>=(128 if priority==0 else 112):
                status['deliveryOverflow']=time.time()
                return
            if rich and len(text)>3900:
                import html
                text=html.unescape(re.sub('<[^>]*>','',text))[:3900]
                rich=False
            state['pending'][key]=dict(policy=3,signal=signal,candles=candles,text=text[:3900],t=time.time(),photo=photo,rich=rich,priority=priority,proof=proof)
            save()
    def send_pages(key,text,proof=None):
        chunks=ui.pages(text)
        with lock:
            for i,part in enumerate(chunks,1):
                k=key if i==1 else f'part/{key}/{i}'
                put(k,part,rich=True,priority=1,proof=dict(proof,page=i,pages=len(chunks)) if proof else None)

    def worker(name,fn):
        delay=1
        while True:
            try:
                fn()
                delay=1
            except Exception as exc:
                status[name]=str(exc) if isinstance(exc,tg.BotError) else type(exc).__name__
                if name=='poll' and isinstance(exc,tg.BotError) and 'HTTP 409 ' in str(exc):
                    status['pollConflict']=time.time()
                    time.sleep(300)
                    continue
                time.sleep(max(delay,getattr(exc,'retry_after',0)))
                delay=min(delay*2,60)
    def poll():
        updates=tg.api(token,'getUpdates',offset=state['offset'],timeout=12,limit=25,allowed_updates=['message'])
        if status.get('poll') not in (None,'aktif'):
            status['pollRecovered']=time.time()

        status['poll']='aktif'
        for u in updates:
            uid=u['update_id']
            if uid<state['offset']:continue
            args=command(u.get('message',{}),chat,time.time())
            with lock:
                if args:
                    key='cmd/'+str(uid)
                    state.setdefault('requests',{})[key]=args
                    status['lastCommand']=dict(t=time.time(),key=key,cmd=args[0])
                state['offset']=uid+1
                save()
    scheduled=set()
    def respond():
        with lock:items=list(state.get('requests',{}).items())
        for key,(cmd,arg) in items:
            if cmd in ('/analiz','/grafik'):
                if key not in scheduled and not jobs.full():
                    scheduled.add(key)
                    jobs.put_nowait((key,cmd,arg))
                continue
            now=time.time()
            if cmd=='/bildirim':
                with lock:
                    auto=lambda k:not k.startswith(('cmd/','part/cmd/'))
                    receipts=[z for z in state.get('receipts',[]) if auto(z['key'])]
                    pending=sum(auto(k) for k in state['pending'])
                    failed=sum(auto(k) and now-t<86400 for k,t in state.get('failed',{}).items())
                    latest=receipts[-1] if receipts else {}
                diag=status.get('growthScan',{})
                detail=['📡 ATLAS · BİLDİRİM KONTROLÜ','PAPER · otomatik bildirim tanısı',
                        'Planlayıcı: '+str(status.get('schedule','başlıyor')),
                        'Son araştırma turu: '+(notes.stamp(diag['t']) if diag.get('t') else 'henüz yok'),
                        'İncelenen güncel aday: '+str(len(radar.latest.get('rows',[]))),
                        'Geniş radar piyasa sayısı: '+str(radar.latest.get('count',0)),
                        'Birikim/devam ilk örnek: '+str(status.get('growthScan',{}).get('first',0)),
                        'Birikim/devam iki ayrı örnek: '+str(status.get('growthScan',{}).get('ready',0)),
                        'Birikim engelleri: '+str(status.get('growthScan',{}).get('reasons',{})),
                        'Öncelikli tekrar taraması: '+str(status.get('priorityRechecks',0)),
                        'Grafik hatası: '+str(status.get('chartFailure','yok')),
                        'Başlıca filtre engelleri: '+str(diag.get('reasons','henüz yok')),
                        'Kuyrukta otomatik: '+str(pending),
                        'Son otomatik teslim: '+(notes.stamp(latest['t'])+' · '+latest['key'] if latest else 'kayıt yok'),
                        '24 saatte kayıtlı otomatik hata: '+str(failed),
                        'Son süresi dolan: '+str(status.get('expiredDelivery','yok')),
                        'Son teslim hatası: '+str(status.get('failedDelivery','yok')),
                        'Telegram: '+str(status.get('telegram','başlıyor')),
                        'Haber olayları: '+str(status.get('globalNews',{}).get('active',0)),
                        'Aktif katalizör coinleri: '+str(status.get('catalystNews',{}).get('active',0)),
                        'Komut yanıtı otomatik sinyal testi değildir.']
                send_pages(key,ui.esc('\n'.join(detail)))
            else:send_pages(key,answer(cmd,arg,tg.snapshot(now),now))
            with lock:
                state['requests'].pop(key,None)
                save()
        time.sleep(.5)
    def analyze():
        key,cmd,arg=jobs.get()
        with lock:
            if key not in state.get('requests',{}):return
        try:
            words=arg.split()
            symbol=words[0]
            if cmd=='/grafik':
                r=research.chart_request(symbol,words[1].lower() if len(words)>1 else '5m')
                f=r['frames'][r['interval']]
                put(key,f"{symbol} — GATE — {r['interval']} · {notes.stamp(f['t'])}\n"+notes.structure(f))
            else:
                r=research.lookup(symbol)
                d=tg.snapshot(time.time())
                now=time.time()
                text=technical_snapshot(r,d,now)
                r=dict(r,sl=None,zone=None)
                send_pages(key,text)
            photos.put_nowait((key,r))
        except Exception as exc:
            put(key,'Grafik veya analiz için yeterli güncel veri alınamadı. Örnek /grafik BTC 5m · /analiz SKYAI')
            status['commandError']=notes.layers.failure(exc)
        with lock:
            state['requests'].pop(key,None)
            scheduled.discard(key)
            save()
    def chart():
        key,r=photos.get()
        try:
            data=research.png(r)
            filename=Path('runtime')/('chart_'+re.sub('[^a-zA-Z0-9]','_',key)+'.png')
            filename.write_bytes(data)
            status['chart']=dict(t=time.time(),symbol=r['symbol'],bytes=len(data))
            put(key+'/png',r['symbol']+' · Gate '+r.get('interval','5m')+' UTC',filename.name)
        except Exception as exc:
            put(key+'/error','Grafik oluşturulamadı. Güncel mumları /grafik ile tekrar sorgulayın.')
            raise
    def send():
        with lock:pair=min(state['pending'].items(),key=lambda x:(x[1].get('priority',2),x[1]['t']),default=None)
        if not pair:
            time.sleep(.3)
            return
        key,item=pair
        if not breaks.permitted(key) or (key.startswith('confirmed-break/') and not item.get('signal')):
            with lock:
                state['pending'].pop(key,None)
                save()
            return
        signal=item.get('signal')
        if (time.time()-item['t']>(10 if signal else 120 if key.startswith('research/') else 300) or
            signal and (time.time()+5>=signal['expires'] or time.time()-signal['sent']+signal['plan']['age']>=15)):

            with lock:
                state['pending'].pop(key)
                expired=item.get('photo') or ''
                if re.fullmatch(r'chart_[a-f0-9]{20}\.png',expired):
                    (Path('runtime')/expired).unlink(missing_ok=True)
                status['expiredDelivery']=key
                save()
            return
        photo=item['photo']
        file=Path('runtime')/Path(photo).name if photo else None
        if file and (not re.fullmatch(r'chart_\w+\.png',photo) or not file.exists()):
            if signal:
                with lock:
                    state['pending'].pop(key)
                    status['failedDelivery']=key
                    save()
                return
            file=None
        if file and not signal and len(item['text'].encode('utf-16-le'))//2>1000:
            file=None
        try:
            if item.get('chartSignal'):
                import atlas_visual
                result=atlas_visual.send_chart(tg.api,token,chat,item)
            elif item.get('signal'):
                import atlas_visual
                result=atlas_visual.deliver(tg.api,token,chat,item['text'],item['signal'],item.get('candles'))
            elif file:result=tg.api(token,'sendPhoto',chat_id=chat,caption=item['text'],photo=file.read_bytes())
            else:
                parent=next((z['message_id'] for z in reversed(state.get('receipts',[]))
                             if key=='invalidated/'+z['key'] or key.startswith('outcome/'+z['key']+'/')),None)
                reply={'reply_parameters':dict(message_id=parent,allow_sending_without_reply=True)} if parent else {}
                result=tg.api(token,'sendMessage',**reply,chat_id=chat,text=item['text'],**({'parse_mode':'HTML','link_preview_options':{'is_disabled':True}} if item.get('rich') else {}))
        except Exception as exc:
            if signal and isinstance(exc,(TimeoutError,OSError)):
                # Telegram might already have accepted this POST. Avoid replaying an ambiguous send.
                with lock:
                    state['pending'].pop(key)
                    state.setdefault('failed',{})[key]=time.time()
                    status['unknownDelivery']=key
                    save()
                return
            if item.get('chartSignal') and not getattr(exc,'retry_after',0):
                with lock:
                    state['pending'].pop(key)
                    state.setdefault('failed',{})[key]=time.time()
                    status['chartFailure']=dict(key=key,error=type(exc).__name__)
                    save()
                return
            if isinstance(exc,tg.BotError) and 'HTTP 400 ' in str(exc):
                with lock:
                    if file and not signal:
                        state['pending'][key]['photo']=None
                        status['photoFallback']=key
                        file.unlink(missing_ok=True)
                        save()
                        return
                    state['pending'].pop(key)
                    state.setdefault('failed',{})[key]=time.time()
                    status['failedDelivery']=key
                    save()
            raise
        mid=result['message_id']
        if type(mid)!=int or mid<=0:raise ValueError('message_id')
        now=time.time()
        with lock:
            status['lastDelivery']=receipt(state,key,item,mid,now)
            if item.get('proof'):status['lastDelivery']['proof']=item['proof']
            state['receipts']=(state.get('receipts',[])+[status['lastDelivery']])[-300:]
            status['telegram']='aktif'
            save()
        if file:file.unlink(missing_ok=True)
        time.sleep(1.15)
    save()
    status['notificationMode']='PAPER · doğrulanmış modeller, haber ve kritik durumlar'
    status['telegram']='aktif'
    for name,fn in [('poll',poll),('telegram',send),('commands',respond),('analysisCommand',analyze),('chartWorker',chart)]:
        threading.Thread(target=worker,args=(name,fn),daemon=True).start()
    with lock:
        watch=state.setdefault('watch',{})
        stories=state.setdefault('stories',{})
        for key,value in watch.items():
            if value.get('watch') and time.time()-value['checked']<1800:
                radar.tracking[key.split('/',1)[1]]=value['checked']+1800
    last=time.time()
    last_wide=0
    started=last
    growth_samples={}
    growth_ready={}
    growth_checked={}
    def refresh_growth(rows,now):
        from collections import Counter
        reasons=Counter()
        growth_ready.clear()
        for sym,sample in list(growth_samples.items()):
            if now-sample['at']>600:
                growth_samples.pop(sym,None)
                growth_checked.pop(sym,None)
        for row in radar.rank(rows,now):
            sym=row['symbol']
            if sym in notes.layers.props or sym.rsplit('_',1)[0] in notes.layers.props or not ui.st.future(row):continue
            try:ev=growth_context(row,now,reasons)
            except (KeyError,TypeError,ValueError,ArithmeticError):
                reasons['değerlendirme hatası']+=1
                continue
            if not ev:
                if row['checked']>growth_checked.get(sym,0) and sym in growth_samples:
                    growth_samples.pop(sym,None)
                    growth_checked.pop(sym,None)
                continue
            prev,ready=growth_sample(growth_samples.get(sym),ev,now)
            growth_samples[sym]=prev
            growth_checked[sym]=row['checked']
            radar.tracking[sym]=max(radar.tracking.get(sym,0),now+600)
            if ready:growth_ready[sym]=ev
        status['growthScan']=dict(t=now,first=len(growth_samples),ready=len(growth_ready),reasons=dict(reasons.most_common(5)))
    def schedule():
        nonlocal last,last_wide
        time.sleep(2)
        now=time.time()
        if now-last>30:status['gapSeconds']=int(now-last)
        last=now
        d=tg.snapshot(now)
        with lock:
            for key,msg in incidents(status,d,started,now,state.setdefault('health33',{})):
                if key.startswith(('critical/','recovery/')):put(key,msg,priority=0)
                else:audit(state,key,msg,now)
        import atlas_global
        atlas_global.drain(put,now)
        if not d:return
        rows=radar.latest.get('rows',[])
        with lock:
            refresh_growth(rows,now)
            changed=False
            # Research notifications are not entry authorisations.
            with radar.scan_lock:
                stamp,pool=radar.universe
            if 0<=now-stamp<=45:
                import atlas_flow
                fast=atlas_flow.live_candidates(pool,now)
                for uid,text in research_alerts.wide(fast,stamp,now,state.setdefault('wideResearch',{})):
                    audit(state,uid,text,now)
                    changed=True
            if stamp>last_wide:
                last_wide=stamp
                if 0<=now-stamp<=90:
                    for uid,text in research_alerts.wide(pool,stamp,now,state.setdefault('wideResearch',{})):
                        audit(state,uid,text,now)
                        changed=True
            for row in radar.rank(rows,now):
                early=ui.st.evaluate(row,now).get(ui.st.EARLY)
                if early and ui.st.eligible(early) and not early['risks']:
                    base=history.setdefault('base/'+row['symbol'],dict(bar=row['bar']))
                    if row['bar']-base['bar']>900:base['bar']=row['bar']
            last_entry=prop.get('lastEntry')
            for uid,text in outcomes(history,state['sent'],now,prop,d.get('GateWS')):
                put(uid,text,priority=0)
                changed=True
            changed=changed or prop.get('lastEntry')!=last_entry
            status['propBalance']=d['propBalance']=prop['balance']
            for uid,text in invalidations(history,state['sent'],rows,d,now):
                put(uid,text,priority=0)
                changed=True
            for uid,text in breaks.alerts(history,d,rows,now):
                signal=next(v for v in history.values() if v.get('uid')==uid)
                sym=signal['symbol']
                candles=next((r.get('chart') for r in rows if r['symbol']==sym and r.get('bar')==signal['bar']),None)
                if not candles:candles=d.get('GateREST',{}).get(sym+'5',{}).get('candles')
                put(uid,text,rich=True,priority=0,signal=signal,candles=candles)
                changed=True
            for url,text in atlas_tracking.news(stories,now):
                if re.fullmatch(r'https://www.gate.com/announcements/article/\d+',url) and re.search(r'\b(will list|trading starts|launches perpetual)\b',text,re.I) and not atlas_global.identify(text):
                    put('verified-news/gate/'+url.split('/')[-1],text,priority=1)
                notes.updates.append((now,text))
            for ident,label,row,card in atlas_tracking.events(watch,d,rows,now):
                notes.updates.append((now,ident+' · '+label))
                if row and card and ui.st.eligible(card) and (card['kind']==ui.st.EARLY or not card['confirmed']):
                    item=research_alerts.tracked(ident,label,row,card,now,state.setdefault('trackedResearch',{}))
                    if (item and now-state.setdefault('wideResearch',{}).get(row['symbol'],0)>=research_alerts.COOLDOWN
                        and sum(0<=now-t<300 for t in state['wideResearch'].values())<6):
                        audit(state,*item,now)
                        state['wideResearch'][row['symbol']]=now
                changed=True
            status['watchCount']=sum(bool(item.get('watch')) for item in watch.values())
            status['schedule']='aktif'
            if changed or now-state.get('checkpoint',0)>=60:
                state['checkpoint']=now
                save()
    worker('schedule',schedule)

def incidents(status,d,started,now,history):
    c=status.get('coverage',{})
    issues={'snapshot':not d,'gate':now-c.get('utc',started)>100,
            'deep':now-c.get('deepUtc',started)>150,
            'Gate-partial':bool(c.get('partial')),
            'contracts':status.get('perpetuals',{}).get('verified') is False}
    for venue in ('spot','future'):
        v=status.get('flow_'+venue,{})
        issues['WS-'+venue]=(bool(v.get('error')) or now-v.get('utc',started)>90) and bool(c.get('partial'))
    for code,failed in issues.items():
        rec=history.setdefault(code,{})
        if not failed:
            rec.pop('since',None)
            if rec.get('active') and now-rec.setdefault('clear',now)>=60:
                rec['active']=False
                yield f'recovery/{code}/{int(now)}', 'Atlas PAPER · Veri akışı düzeldi · '+code
            continue
        rec.pop('clear',None)
        since=rec.setdefault('since',now)
        if now-since>=90 and not rec.get('active'):
            rec['active']=True
            yield f'critical/{code}/{int(now)}','Atlas PAPER · Veri kesintisi · '+code

def audit(state,key,text,now):
    state['internalWatch']=(state.get('internalWatch',[])+[dict(key=key,text=text,t=now)])[-200:]

def official(d,now):
    import hashlib
    for ts,source,asset,importance,bias,verified,title in d.get('news',[]):
        if source not in ('FED','ECB') or not verified or importance!=3 or not 0<=now-ts<600:continue
        if not re.search(r'interest rate|monetary policy|FOMC statement|federal funds|liquidity facility',title,re.I):continue
        ident=hashlib.sha256((source+title).encode()).hexdigest()[:24]
        yield 'verified-news/'+ident,source+' · '+title

def invalidations(history,sent,rows,d,now):
    frames={r['symbol']:r['frames']['5m'] for r in radar.rank(rows,now)}
    for key,old in list(history.items()):
        if old.get('uid') not in sent or old.get('invalid') or old.get('closed') or now-old['sent']>3600:continue
        if now>old.get('expires',now) and not old.get('entered'):continue
        s=old['symbol']
        f=frames.get(s) or d.get('GateREST',{}).get(s+'5')
        if not f or not 0<=now-f['t']<300 or f['t']<=old['bar']:continue
        if old.get('entered') and old.get('profile')=='prop':continue
        if old['side']*(f['c']-old['level'])<=0:
            old['invalid']=True
            yield 'invalidated/'+old['uid'],f"{s} · Önceki kırılım geçersiz. 5m kapanış {f['c']:.8g}, seviye {old['level']:.8g}."

def settle_prop(prop,a,price,now):
    if a.get('profile')!='prop' or a.get('settled') or prop is None:return
    p=a['plan']
    pnl=p['qty']*(a['side']*(price-a['fill'])-p['entry']*p['costBp']/10000)
    prop['balance']+=pnl
    prop['closed']=(prop['closed']+[dict(uid=a['uid'],t=now,exit=price,net=pnl)])[-200:]
    a['settled']=True

def outcomes(history,sent,now,prop=None,quotes=None):
    import atlas_flow
    for a in list(history.values()):
        uid=a.get('uid')
        if not uid or (uid not in sent and not a.get('entered')) or not a.get('plan') or a.get('invalid') or a.get('closed'):continue
        if now-sent.get(uid,a.get('sent',0))>60*a.get('maxMinutes',60):
            if a.get('entered') and a.get('profile')=='prop' and not a.get('closed'):
                q=(quotes or {}).get(a['symbol'],{})
                if q.get('fresh') and 0<=now-q.get('book_ticker',0)<10:
                    price=q['bid' if a['side']>0 else 'ask']
                    settle_prop(prop,a,price,now)
                    a['closed']=True
                    yield 'outcome/'+uid+'/time',f"PROP PAPER · {a['symbol']} · 1 saatlik senaryo sonu {price:.8g}"
            continue
        if not a.get('entered') and now>a['expires']+10:continue
        with atlas_flow.lock:
            tape=list(atlas_flow.tapes.get(('future',a['symbol']),()))
        p=a['plan']
        for ts,price,_,ident in tape:
            if ts<=sent.get(uid,a.get('sent',0)) or not 0<=now-ts<=10 or ident<=a.get('cursor',-1):continue
            a['cursor']=ident
            if not a.get('entered'):
                if ts<=a['expires'] and min(p['entry'],p['edge'])<=price<=max(p['entry'],p['edge']):
                    a['entered']=ts
                    a['fill']=price
                    if prop is not None and a.get('profile')=='prop':prop['lastEntry']=ts
                continue
            side=a['side']
            if side*(price-p['sl'])<=0:
                a['closed']=True
                label='SL'
            else:
                reached=max([i for i in (1,2,3) if p.get('tp'+str(i)) and side*(price-p['tp'+str(i)])>=0] or [0])
                if reached<=a.get('hit',0):continue
                a['hit']=reached
                label='TP'+str(reached)
                if reached==3:a['closed']=True
            if a.get('closed'):settle_prop(prop,a,price,now)
            color='🔴' if label=='SL' else '🟢'
            yield 'outcome/'+uid+'/'+label,f"{color} PAPER · {a['symbol']} · {label} seviyesine ulaşıldı. Gate işlem fiyatı {price:.8g}. Sanal seviye takibi."
            if a.get('closed'):break
