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

HELP='/prop /durum /rapor /pump /pumplong /momentum /long /short /pumpshort /analiz BTC /erken /grafik BTC 5m /radar /performans /makro /strateji /haber /tekrar /bildirim /katalizor /yardim'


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


def growth_context(row,now):
    """Research-only quality gate. Initial thresholds, not calibrated probabilities."""
    import math
    fs=row.get('frames') or {}; x=row.get('micro') or {}
    if row.get('quality')=='STALE' or not 0<=now-row.get('checked',0)<120:return None
    f,m,h=(fs.get(k) or {} for k in ('5m','15m','1h'))
    for z,period in ((f,300),(m,900),(h,3600)):
        if not 0<=now-z.get('t',0)<period:return None
    def finite(*values):return all(isinstance(v,(int,float)) and math.isfinite(v) for v in values)
    price=f.get('c'); atr=f.get('atr'); vw=f.get('vwap'); day=x.get('futureDay',x.get('day'))
    bid=x.get('bid'); oi=x.get('oi'); cvd=x.get('cvd'); spot=x.get('spotDelta')
    if not finite(price,atr,vw,day,bid,oi,cvd,spot,f.get('rsi'),m.get('rsi'),h.get('rsi'),f.get('rv'),m.get('adx')):return None
    if min(price,atr,vw,bid)<=0 or not -5<=day<=30:return None
    if f['rsi']>=75 or m['rsi']>=78 or h['rsi']>=80 or price>vw+3*atr:return None
    if x.get('volume',0)<1e6 or x.get('depth',0)<3000 or not 0<=x.get('spread',999)<=12:return None
    if x.get('repeatRatio',0)>.75 or x.get('negativeCvd') or x.get('buyFading'):return None
    if not (0<=now-x.get('flowTime',0)<90 and 0<=now-x.get('spotTime',0)<90 and 0<=now-x.get('oiTime',0)<610 and 0<=now-x.get('book_ticker',0)<60):return None
    if min(cvd,spot)<=0 or not 0<=oi<=.12 or f['rv']>15:return None
    if abs(x.get('rate') or 0)>.001 or abs(x.get('basis') or 0)>.012:return None
    if m.get('trend')==-1 or h.get('trend')==-1:return None
    levels=[z.get('resistance') for z in (f,m,h)]
    if not all(finite(v) and v>0 for v in levels):return None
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
    if m.get('adx',0)<20 or m.get('trend')!=1 or h.get('trend')!=1:return None
    if not (f.get('retest')==1 or m.get('retest')==1 or (m.get('bos')==1 and bid>=m['resistance'])):return None
    if bid<vw or (room is not None and room<max(1.0,100*atr/ref)):return None
    if f['rv']<1.3:return None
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
    if cmd=='/yardim':return HELP
    if cmd=='/strateji':
        import atlas_validation
        return ui.esc('\n'.join(f"{k} · {v['samples']}/{v['recorded']} · "+('PAPER uygun' if v['eligible'] else 'araştırma') for k,v in atlas_validation.reports.items()) or 'Örnek bekleniyor')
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
        return ui.esc(tg.details(d,now)+notes.macro(d,now))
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
        band='sıkışma' if a.get('squeeze') else 'genişliyor' if a.get('expanding') else 'dengeli' if a else '—'
        lines.append(f"{k.upper()} {trend} RSI {fmt(z.get('rsi'),'.0f')} ADX {fmt(z.get('adx'),'.0f')} · BB {band} · MACD Δ {fmt(a.get('histDelta'),'.2g')}")
    lines.append('💰 MC 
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
    lines.append(ui.esc(ui.economic(d or {},now)))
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
    state['pending']={k:v for k,v in state['pending'].items() if breaks.permitted(k)
                      and (k.startswith(('cmd/','part/cmd/')) or v.get('policy')==2)}
    history=state.setdefault('confirmedBreaks',{})
    prop=state.setdefault('propLedger',dict(balance=2000.0,closed=[]))
    status['propBalance']=prop['balance']
    lock=threading.RLock()
    jobs=queue.Queue(32)
    photos=queue.Queue(12)
    def save():storage.atomic(path,state)
    def put(key,text,photo=None,rich=False,priority=2,proof=None,signal=None,candles=None):
        with lock:
            if not breaks.permitted(key):return
            if key in state['sent'] or key in state['pending'] or key in state.get('failed',{}):return
            if rich and len(text)>3900:
                import html
                text=html.unescape(re.sub('<[^>]*>','',text))[:3900]
                rich=False
            state['pending'][key]=dict(policy=2,signal=signal,candles=candles,text=text[:3900],t=time.time(),photo=photo,rich=rich,priority=priority,proof=proof)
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
                diag=status.get('researchScan',{})
                detail=['📡 ATLAS · BİLDİRİM KONTROLÜ','PAPER · otomatik bildirim tanısı',
                        'Planlayıcı: '+str(status.get('schedule','başlıyor')),
                        'Son araştırma turu: '+(notes.stamp(diag['t']) if diag.get('t') else 'henüz yok'),
                        'İncelenen güncel aday: '+str(diag.get('rows',0)),
                        'Araştırma filtresini geçen: '+str(diag.get('qualified',0)),
                        'Teknik kurulumlu aday: '+str(diag.get('technical',0)),
                        'Geniş radar piyasa sayısı: '+str(radar.latest.get('count',0)),
                        'Önemli teknik gözlem: '+str(status.get('observationScan',{}).get('qualified',0)),
                        'Birikim/devam ilk örnek: '+str(status.get('growthScan',{}).get('first',0)),
                        'Birikim/devam iki ayrı örnek: '+str(status.get('growthScan',{}).get('ready',0)),
                        'Son gözlem turu: '+(notes.stamp(status['observationScan']['t']) if status.get('observationScan',{}).get('t') else 'henüz yok'),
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
            if item.get('signal'):
                import atlas_visual
                result=atlas_visual.deliver(tg.api,token,chat,item['text'],item['signal'],item.get('candles'))
            elif file:result=tg.api(token,'sendPhoto',chat_id=chat,caption=item['text'],photo=file.read_bytes())
            else:result=tg.api(token,'sendMessage',chat_id=chat,text=item['text'],**({'parse_mode':'HTML','link_preview_options':{'is_disabled':True}} if item.get('rich') else {}))
        except tg.BotError as exc:
            if 'HTTP 400 ' in str(exc):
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
            state['pending'].pop(key)
            state['sent']={k:t for k,t in state['sent'].items() if now-t<86400}
            state['sent'][key]=now
            status['lastDelivery']=dict(t=now,key=key,message_id=mid)
            if item.get('proof'):status['lastDelivery']['proof']=item['proof']
            state['receipts']=(state.get('receipts',[])+[status['lastDelivery']])[-300:]
            status['telegram']='aktif'
            save()
        if file:file.unlink(missing_ok=True)
        time.sleep(1.15)
    save()
    status['notificationMode']='PAPER · teyitli sinyal/haber/arıza + seçilmiş araştırma; rutin 30 dk, güçlü gelişme 2 dk'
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
        growth_ready.clear()
        for sym,sample in list(growth_samples.items()):
            if now-sample['at']>600:
                growth_samples.pop(sym,None)
                growth_checked.pop(sym,None)
        for row in radar.rank(rows,now):
            sym=row['symbol']
            if sym in notes.layers.props or sym.rsplit('_',1)[0] in notes.layers.props or not ui.st.future(row):continue
            try:ev=growth_context(row,now)
            except (KeyError,TypeError,ValueError,ArithmeticError):continue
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
        status['growthScan']=dict(t=now,first=len(growth_samples),ready=len(growth_ready))
    def growth_allowed(sym,now,early=False):
        ev=growth_ready.get(sym)
        if not ev:return False
        if early!=(ev['stage']=='ERKEN BİRİKİM'):return False
        old=state.get('growthSent',{}).get(sym,{})
        return now-old.get('t',0)>=300 and (old.get('stage')!=ev['stage'] or now-old.get('t',0)>=3600)
    def growth_sent(sym,now):
        old=state.setdefault('growthSent',{})
        old[sym]=dict(t=now,stage=growth_ready[sym]['stage'])
        state['growthSent']={k:v for k,v in old.items() if now-v['t']<86400}
    def growth_label(sym):
        ev=growth_ready[sym]
        room=ev['room']
        return ev['stage']+' · '+('Üst direnç mesafesi %'+format(room,'.2f') if room is not None else 'İncelenen seviyelerde üst direnç yok; daha uzak seviyeler belirsiz')+'\nSpot/vadeli pozitif akış: en az 90 sn ayrı iki gözlem (kesintisiz akış garantisi değil).'
    def queue_research(rows,d,now):
        # Strong developments have a separate, bounded fast path.
        # This is observation only; confirmed breakout alerts keep their separate fast path.
        digest=state.setdefault('researchDigest',{})
        by_candidate=digest.setdefault('byCandidate',{})
        limited=now-digest.get('last',0)<1800
        if limited and now-digest.get('urgent',0)<120:return False
        if now-digest.get('evaluated',0)<5:return False
        digest['evaluated']=now
        choices=[]
        order=(ui.st.PUMP,ui.st.EARLY,ui.st.MOMENTUM,ui.st.LONG,ui.st.FADE,ui.st.SHORT)
        bonuses={ui.st.PUMP:25,ui.st.EARLY:18,ui.st.MOMENTUM:12,ui.st.LONG:10,ui.st.FADE:5,ui.st.SHORT:4}
        severe=('manipülasyon riski','likidite/spread','likidite veya spread','wash trading','tekrarlanan boyutlar')
        ranked=radar.rank(rows,now)
        from collections import Counter
        reasons=Counter()
        for row in ranked:
            if not row.get('symbol','').endswith('_USDT') or not ui.st.future(row):
                reasons['vadeli kontrat teyitsiz']+=1
                continue
            try:cards=ui.st.evaluate(row,now)
            except (ValueError,KeyError,TypeError,AttributeError,IndexError):
                reasons['değerlendirme hatası']+=1
                continue
            if not cards:
                reasons['güncel strateji verisi yok']+=1
                continue
            best=max(cards.values(),key=lambda z:z['score'])
            if not any(research_candidate(row,z,now) for z in cards.values()):
                reasons[(best.get('risks') or best.get('need') or ['puan/kanıt eşiği'])[0]]+=1
            history180=row.get('history180') or {}
            x=row.get('micro') or {}
            day=x.get('futureDay',x.get('day'))
            for kind in order:
                card=cards.get(kind)
                if not research_candidate(row,card,now):continue
                if kind in (ui.st.PUMP,ui.st.EARLY,ui.st.MOMENTUM,ui.st.LONG) and row['symbol'].rsplit('_',1)[0] not in notes.layers.props:
                    if not growth_allowed(row['symbol'],now,early=kind==ui.st.EARLY):
                        reasons['birikim/devam teyidi']+=1
                        continue
                repeated=history180.get('count',0)>=2
                minimum=(50 if repeated else 55) if kind==ui.st.PUMP else (55 if repeated else 60) if kind==ui.st.EARLY else 65 if kind in (ui.st.FADE,ui.st.SHORT) else 60
                if card.get('score',0)<minimum:continue
                risk_text=' '.join(card.get('risks',[])+row.get('risks',[])).lower()
                if any(term in risk_text for term in severe):continue
                bonus=bonuses[kind]
                if repeated:bonus+=min(12,history180.get('count',0)*2)
                bonus+=min(10,history180.get('threeX',0)*5)
                if day is not None and 10<=day<=30:bonus+=8
                choices.append((card['score']+bonus,card['score'],row['checked'],row,card,kind,day,history180))
                break
        status['researchScan']=dict(t=now,rows=len(ranked),qualified=len(choices),technical=sum(bool(r.get('setups')) for r in ranked),reasons=' · '.join(f'{k}: {v}' for k,v in reasons.most_common(4)) or 'yok')
        choices.sort(key=lambda item:(-item[0],-item[1],-item[2]))
        for _,score,_,row,card,kind,day,history180 in choices:
            ident=kind+'/'+row['symbol']
            previous=by_candidate.get(ident,{})
            urgent=limited and urgent_research(card,previous,now)
            if limited and not urgent:continue
            if previous.get('bar')==row['bar'] and score<=previous['score']:continue
            improved=score>=previous.get('score',0)+15 or (card.get('confirmed') and not previous.get('confirmed'))
            if now-previous.get('t',0)<3600 and not improved:continue
            symbol=row['symbol']
            key='research/'+symbol+'/'+kind.replace(' ','_')+'/'+str(row['bar'])+'/'+str(score)
            import atlas_visual
            f=row['frames']['5m']
            ctx=row.get('fundamental') or {}
            rising=[k for k,z in ctx.get('attention',{}).items() if z.get('rising') and 0<=now-z.get('t',0)<900]
            info=dict(symbol=symbol,kind=kind,frame=f,rv=f['rv'],facts=row['micro'],score=score,
                      day=day,repeat=history180,cap=ctx.get('cap'),sent=now,
                      side=-1 if kind in (ui.st.FADE,ui.st.SHORT) else 1,
                      additional=' · '.join(k+' ilgi artışı' for k in rising),
                      dominance=atlas_visual.dominance(d,now))
            text=f"🔎 {kind} · {symbol.replace('_','/')} · {score}/100\nAraştırma · Giriş teyidi yok. " + ' · '.join(list(card['parts'])[:4])
            text+='\nVeri anı: '+notes.stamp(row['checked'])+'\n'+research_brief(row,d,now)
            if kind in (ui.st.PUMP,ui.st.EARLY,ui.st.MOMENTUM,ui.st.LONG) and symbol in growth_ready:text+='\n'+growth_label(symbol)
            if card.get('need'):text+='\nEksik teyit: '+', '.join(card['need'])
            if card.get('risks'):text+='\nVeri sınırlaması: '+', '.join(card['risks'])
            filename=None
            try:
                import hashlib
                image=atlas_visual.card_image(info,row)
                name='chart_'+hashlib.sha256(key.encode()).hexdigest()[:20]+'.png'
                (Path('runtime')/name).write_bytes(image)
                filename=name
            except Exception as exc:
                status['researchChartError']=type(exc).__name__
            put(key,text,filename,priority=1 if urgent else 2)
            if kind in (ui.st.PUMP,ui.st.EARLY,ui.st.MOMENTUM,ui.st.LONG) and symbol in growth_ready:growth_sent(symbol,now)
            if urgent:digest['urgent']=now
            else:digest['last']=now
            by_candidate[ident]=dict(t=now,score=score,confirmed=bool(card.get('confirmed')),bar=row['bar'])
            digest['byCandidate']={k:v for k,v in by_candidate.items() if now-v.get('t',0)<7*86400}
            status['lastResearchAlert']=dict(t=now,symbol=symbol,kind=kind,score=score,history180=history180.get('count',0))
            return True
        return False

    def technical_alert(rows,d,now):
        import atlas_technical as tech,atlas_global,hashlib
        seen=state.setdefault('technicalSeen',{})
        if now-seen.get('last',0)<120:return
        for row in radar.rank(rows,now):
            sym=row['symbol']
            if not row.get('setups') or now-seen.get(sym,0)<1800:continue
            # Reuse validated research observations while the closed candle is still current.
            # Never use this path for an actionable trade.
            if not 0<=now-row.get('checked',0)<90:continue
            valid=[s for s in row['setups'] if 0<=now-s.get('at',0)<90]
            if not valid:continue
            valid=[s for s in valid if s['side']<0 or sym.rsplit('_',1)[0] in notes.layers.props or growth_allowed(sym,now,early=s['kind']=='EARLY PUMP')]
            if not valid:continue
            setup=next((s for s in valid if s['kind']=='Haber İvmesi'),valid[0])
            if any(a.get('symbol')==sym and now-a.get('sent',0)<300 for a in history.values()):continue
            key=f"research/tech/{sym}/{setup['bar']}"
            text=tech.summary(row,setup).replace('\\n','\n')+'\nVeri anı: '+notes.stamp(setup['at'])+'\n'+research_brief(row,d,now)
            if setup['side']>0 and sym in growth_ready:text+='\n'+growth_label(sym)
            name='chart_'+hashlib.sha256(key.encode()).hexdigest()[:20]+'.png'
            try:(Path('runtime')/name).write_bytes(research.png(dict(row,strategy=setup['kind'])))
            except (ValueError,OSError,KeyError):name=None
            seen['last']=seen[sym]=now
            put(key,text,name,priority=2)
            if setup['side']>0 and sym in growth_ready:growth_sent(sym,now)
            return

    def observation_alert(rows,d,now):
        from collections import Counter
        import hashlib
        seen=state.setdefault('observationSeen',{})
        choices=[]
        for row in radar.rank(rows,now):
            try:
                sym=row['symbol']
                events=observed_technical(row,now)
                if sym.rsplit('_',1)[0] not in notes.layers.props:
                    events=[e for e in events if e['side']>0 and growth_allowed(sym,now)]
                    f=row['frames'].get('5m') or {}
                    if growth_allowed(sym,now,early=True) and f.get('advanced') and len(f.get('bb') or [])==2:
                        events.append(dict(kind='Direnç öncesi birikim',side=1,frame='5m',bar=f['t'],rv=f['rv']))
                choices.extend((event['rv'],row,event) for event in events)
            except (KeyError,TypeError,ValueError,IndexError):continue
        status['observationScan']=dict(t=now,qualified=len({r['symbol'] for _,r,_ in choices}))
        if now-seen.get('last',0)<600:return
        for _,row,event in sorted(choices,key=lambda x:x[0],reverse=True):
            sym=row['symbol']
            if now-seen.get(sym,0)<3600 or now-state.get('technicalSeen',{}).get(sym,0)<300:continue
            if any(a.get('symbol')==sym and now-a.get('sent',0)<300 for a in history.values()):continue
            key=f"research/observed/{sym}/{event['frame']}/{event['bar']}/{event['side']}"
            if key in state['sent'] or key in state['pending'] or key in state.get('failed',{}):continue
            f=row['frames'][event['frame']]
            a=f['advanced']
            x=row['micro']
            def flow(k,t,age):
                v=x.get(k)
                return f'{v:+.4g}' if isinstance(v,(int,float)) and 0<=now-x.get(t,0)<age else 'güncel veri yok'
            lines=['🔎 ATLAS · ÖNEMLİ TEKNİK BULGU',
                   sym.replace('_','/')+' · '+event['frame']+' · '+event['kind'],
                   'Yukarı yönlü gözlem' if event['side']>0 else 'Aşağı yönlü gözlem',
                   f"Fiyat {f['c']:.7g} · Hacim {f['rv']:.2f}× · RSI {f['rsi']:.1f} · ADX {f['adx']:.1f}",
                   f"Bollinger {f['bb'][0]:.7g}–{f['bb'][1]:.7g} · MACD Δ {a['histDelta']:+.4g}",
                   'CVD '+flow('cvd','flowTime',90)+' · Spot '+flow('spotDelta','spotTime',90),
                   'OI '+flow('oi','oiTime',610)+' (oran)',
                   f"Destek {f['support']:.7g} · Direnç {f['resistance']:.7g}",
                   'Mum kapanışı: '+notes.stamp(event['bar']),
                   ui.optional_context(row,now)[:220],
                   'Araştırma bulgusu; tam işlem teyidi yok. Giriş, SL ve TP verilmez.']
            lines.insert(-1,research_brief(row,d,now))
            if event['side']>0 and sym in growth_ready:lines.insert(-1,growth_label(sym))
            name=None
            try:
                name='chart_'+hashlib.sha256(key.encode()).hexdigest()[:20]+'.png'
                (Path('runtime')/name).write_bytes(research.png(dict(row,sl=None,zone=None)))
                lines.append('Grafik: 5m referans')
            except (ValueError,OSError,KeyError,TypeError,IndexError):name=None
            put(key,'\n'.join(lines),name,priority=2)
            if event['side']>0 and sym in growth_ready:growth_sent(sym,now)
            seen['last']=seen[sym]=now
            state['observationSeen']={k:v for k,v in seen.items() if now-v<86400}
            save()
            return

    def catalyst_alert(rows,d,now):
        import atlas_catalyst as cat
        seen=state.setdefault('catalystSent',{})
        if now-seen.get('last',0)<45:return
        for e in sorted(cat.events.copy().values(),key=lambda a:a['published'],reverse=True):
            if not 0<=now-e['published']<3600:continue
            sym=e['symbol'];ident=e['id']
            row=next((r for r in rows if r['symbol']==sym and 0<=now-r['checked']<120),None)
            stage='analysis' if row else 'news'
            if ident+'/analysis' in seen or ident+'/'+stage in seen:continue
            key='research/catalyst/'+ident+'/'+stage
            if key in state['pending'] or key in state['sent']:continue
            lines=['🌐 ATLAS · KATALİZÖR ARAŞTIRMASI',sym.replace('_','/')+' · '+e['kind'],
                   e['source']+' · '+notes.stamp(e['published']),e['title'],e['url'],e['identity'],
                   'Duyuru yükseliş garantisi değildir; önceden fiyatlanmış olabilir.']
            if row:
                lines.append(research_brief(row,d,now))
                lines.append(growth_label(sym) if sym in growth_ready else 'Birikim/devam teyidi henüz yok.')
            else:lines.append('Derin tarama önceliklendirildi; güncel sonuç henüz yok.')
            put(key,'\n'.join(lines),priority=1)
            seen[ident+'/'+stage]=seen['last']=now
            state['catalystSent']={k:v for k,v in seen.items() if now-v<86400}
            save()
            return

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
            catalyst_alert(rows,d,now)
            changed=queue_research(rows,d,now)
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
            technical_alert(rows,d,now)
            observation_alert(rows,d,now)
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
+fmt(cap.get('market_cap'))+' · FDV 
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
    lines.append(ui.esc(ui.economic(d or {},now)))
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
    state['pending']={k:v for k,v in state['pending'].items() if breaks.permitted(k)
                      and (k.startswith(('cmd/','part/cmd/')) or v.get('policy')==2)}
    history=state.setdefault('confirmedBreaks',{})
    prop=state.setdefault('propLedger',dict(balance=2000.0,closed=[]))
    status['propBalance']=prop['balance']
    lock=threading.RLock()
    jobs=queue.Queue(32)
    photos=queue.Queue(12)
    def save():storage.atomic(path,state)
    def put(key,text,photo=None,rich=False,priority=2,proof=None,signal=None,candles=None):
        with lock:
            if not breaks.permitted(key):return
            if key in state['sent'] or key in state['pending'] or key in state.get('failed',{}):return
            if rich and len(text)>3900:
                import html
                text=html.unescape(re.sub('<[^>]*>','',text))[:3900]
                rich=False
            state['pending'][key]=dict(policy=2,signal=signal,candles=candles,text=text[:3900],t=time.time(),photo=photo,rich=rich,priority=priority,proof=proof)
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
                diag=status.get('researchScan',{})
                detail=['📡 ATLAS · BİLDİRİM KONTROLÜ','PAPER · otomatik bildirim tanısı',
                        'Planlayıcı: '+str(status.get('schedule','başlıyor')),
                        'Son araştırma turu: '+(notes.stamp(diag['t']) if diag.get('t') else 'henüz yok'),
                        'İncelenen güncel aday: '+str(diag.get('rows',0)),
                        'Araştırma filtresini geçen: '+str(diag.get('qualified',0)),
                        'Teknik kurulumlu aday: '+str(diag.get('technical',0)),
                        'Geniş radar piyasa sayısı: '+str(radar.latest.get('count',0)),
                        'Önemli teknik gözlem: '+str(status.get('observationScan',{}).get('qualified',0)),
                        'Birikim/devam ilk örnek: '+str(status.get('growthScan',{}).get('first',0)),
                        'Birikim/devam iki ayrı örnek: '+str(status.get('growthScan',{}).get('ready',0)),
                        'Son gözlem turu: '+(notes.stamp(status['observationScan']['t']) if status.get('observationScan',{}).get('t') else 'henüz yok'),
                        'Başlıca filtre engelleri: '+str(diag.get('reasons','henüz yok')),
                        'Kuyrukta otomatik: '+str(pending),
                        'Son otomatik teslim: '+(notes.stamp(latest['t'])+' · '+latest['key'] if latest else 'kayıt yok'),
                        '24 saatte kayıtlı otomatik hata: '+str(failed),
                        'Son süresi dolan: '+str(status.get('expiredDelivery','yok')),
                        'Son teslim hatası: '+str(status.get('failedDelivery','yok')),
                        'Telegram: '+str(status.get('telegram','başlıyor')),
                        'Haber olayları: '+str(status.get('globalNews',{}).get('active',0)),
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
            if item.get('signal'):
                import atlas_visual
                result=atlas_visual.deliver(tg.api,token,chat,item['text'],item['signal'],item.get('candles'))
            elif file:result=tg.api(token,'sendPhoto',chat_id=chat,caption=item['text'],photo=file.read_bytes())
            else:result=tg.api(token,'sendMessage',chat_id=chat,text=item['text'],**({'parse_mode':'HTML','link_preview_options':{'is_disabled':True}} if item.get('rich') else {}))
        except tg.BotError as exc:
            if 'HTTP 400 ' in str(exc):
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
            state['pending'].pop(key)
            state['sent']={k:t for k,t in state['sent'].items() if now-t<86400}
            state['sent'][key]=now
            status['lastDelivery']=dict(t=now,key=key,message_id=mid)
            if item.get('proof'):status['lastDelivery']['proof']=item['proof']
            state['receipts']=(state.get('receipts',[])+[status['lastDelivery']])[-300:]
            status['telegram']='aktif'
            save()
        if file:file.unlink(missing_ok=True)
        time.sleep(1.15)
    save()
    status['notificationMode']='PAPER · teyitli sinyal/haber/arıza + seçilmiş araştırma; rutin 30 dk, güçlü gelişme 2 dk'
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
        growth_ready.clear()
        for sym,sample in list(growth_samples.items()):
            if now-sample['at']>600:
                growth_samples.pop(sym,None)
                growth_checked.pop(sym,None)
        for row in radar.rank(rows,now):
            sym=row['symbol']
            if sym in notes.layers.props or sym.rsplit('_',1)[0] in notes.layers.props or not ui.st.future(row):continue
            try:ev=growth_context(row,now)
            except (KeyError,TypeError,ValueError,ArithmeticError):continue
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
        status['growthScan']=dict(t=now,first=len(growth_samples),ready=len(growth_ready))
    def growth_allowed(sym,now,early=False):
        ev=growth_ready.get(sym)
        if not ev:return False
        if early!=(ev['stage']=='ERKEN BİRİKİM'):return False
        old=state.get('growthSent',{}).get(sym,{})
        return now-old.get('t',0)>=300 and (old.get('stage')!=ev['stage'] or now-old.get('t',0)>=3600)
    def growth_sent(sym,now):
        old=state.setdefault('growthSent',{})
        old[sym]=dict(t=now,stage=growth_ready[sym]['stage'])
        state['growthSent']={k:v for k,v in old.items() if now-v['t']<86400}
    def growth_label(sym):
        ev=growth_ready[sym]
        room=ev['room']
        return ev['stage']+' · '+('Üst direnç mesafesi %'+format(room,'.2f') if room is not None else 'İncelenen seviyelerde üst direnç yok; daha uzak seviyeler belirsiz')+'\nSpot/vadeli pozitif akış: en az 90 sn ayrı iki gözlem (kesintisiz akış garantisi değil).'
    def queue_research(rows,d,now):
        # Strong developments have a separate, bounded fast path.
        # This is observation only; confirmed breakout alerts keep their separate fast path.
        digest=state.setdefault('researchDigest',{})
        by_candidate=digest.setdefault('byCandidate',{})
        limited=now-digest.get('last',0)<1800
        if limited and now-digest.get('urgent',0)<120:return False
        if now-digest.get('evaluated',0)<5:return False
        digest['evaluated']=now
        choices=[]
        order=(ui.st.PUMP,ui.st.EARLY,ui.st.MOMENTUM,ui.st.LONG,ui.st.FADE,ui.st.SHORT)
        bonuses={ui.st.PUMP:25,ui.st.EARLY:18,ui.st.MOMENTUM:12,ui.st.LONG:10,ui.st.FADE:5,ui.st.SHORT:4}
        severe=('manipülasyon riski','likidite/spread','likidite veya spread','wash trading','tekrarlanan boyutlar')
        ranked=radar.rank(rows,now)
        from collections import Counter
        reasons=Counter()
        for row in ranked:
            if not row.get('symbol','').endswith('_USDT') or not ui.st.future(row):
                reasons['vadeli kontrat teyitsiz']+=1
                continue
            try:cards=ui.st.evaluate(row,now)
            except (ValueError,KeyError,TypeError,AttributeError,IndexError):
                reasons['değerlendirme hatası']+=1
                continue
            if not cards:
                reasons['güncel strateji verisi yok']+=1
                continue
            best=max(cards.values(),key=lambda z:z['score'])
            if not any(research_candidate(row,z,now) for z in cards.values()):
                reasons[(best.get('risks') or best.get('need') or ['puan/kanıt eşiği'])[0]]+=1
            history180=row.get('history180') or {}
            x=row.get('micro') or {}
            day=x.get('futureDay',x.get('day'))
            for kind in order:
                card=cards.get(kind)
                if not research_candidate(row,card,now):continue
                if kind in (ui.st.PUMP,ui.st.EARLY,ui.st.MOMENTUM,ui.st.LONG) and row['symbol'].rsplit('_',1)[0] not in notes.layers.props:
                    if not growth_allowed(row['symbol'],now,early=kind==ui.st.EARLY):
                        reasons['birikim/devam teyidi']+=1
                        continue
                repeated=history180.get('count',0)>=2
                minimum=(50 if repeated else 55) if kind==ui.st.PUMP else (55 if repeated else 60) if kind==ui.st.EARLY else 65 if kind in (ui.st.FADE,ui.st.SHORT) else 60
                if card.get('score',0)<minimum:continue
                risk_text=' '.join(card.get('risks',[])+row.get('risks',[])).lower()
                if any(term in risk_text for term in severe):continue
                bonus=bonuses[kind]
                if repeated:bonus+=min(12,history180.get('count',0)*2)
                bonus+=min(10,history180.get('threeX',0)*5)
                if day is not None and 10<=day<=30:bonus+=8
                choices.append((card['score']+bonus,card['score'],row['checked'],row,card,kind,day,history180))
                break
        status['researchScan']=dict(t=now,rows=len(ranked),qualified=len(choices),technical=sum(bool(r.get('setups')) for r in ranked),reasons=' · '.join(f'{k}: {v}' for k,v in reasons.most_common(4)) or 'yok')
        choices.sort(key=lambda item:(-item[0],-item[1],-item[2]))
        for _,score,_,row,card,kind,day,history180 in choices:
            ident=kind+'/'+row['symbol']
            previous=by_candidate.get(ident,{})
            urgent=limited and urgent_research(card,previous,now)
            if limited and not urgent:continue
            if previous.get('bar')==row['bar'] and score<=previous['score']:continue
            improved=score>=previous.get('score',0)+15 or (card.get('confirmed') and not previous.get('confirmed'))
            if now-previous.get('t',0)<3600 and not improved:continue
            symbol=row['symbol']
            key='research/'+symbol+'/'+kind.replace(' ','_')+'/'+str(row['bar'])+'/'+str(score)
            import atlas_visual
            f=row['frames']['5m']
            ctx=row.get('fundamental') or {}
            rising=[k for k,z in ctx.get('attention',{}).items() if z.get('rising') and 0<=now-z.get('t',0)<900]
            info=dict(symbol=symbol,kind=kind,frame=f,rv=f['rv'],facts=row['micro'],score=score,
                      day=day,repeat=history180,cap=ctx.get('cap'),sent=now,
                      side=-1 if kind in (ui.st.FADE,ui.st.SHORT) else 1,
                      additional=' · '.join(k+' ilgi artışı' for k in rising),
                      dominance=atlas_visual.dominance(d,now))
            text=f"🔎 {kind} · {symbol.replace('_','/')} · {score}/100\nAraştırma · Giriş teyidi yok. " + ' · '.join(list(card['parts'])[:4])
            text+='\nVeri anı: '+notes.stamp(row['checked'])
            if kind in (ui.st.PUMP,ui.st.EARLY,ui.st.MOMENTUM,ui.st.LONG) and symbol in growth_ready:text+='\n'+growth_label(symbol)
            if card.get('need'):text+='\nEksik teyit: '+', '.join(card['need'])
            if card.get('risks'):text+='\nVeri sınırlaması: '+', '.join(card['risks'])
            filename=None
            try:
                import hashlib
                image=atlas_visual.card_image(info,row)
                name='chart_'+hashlib.sha256(key.encode()).hexdigest()[:20]+'.png'
                (Path('runtime')/name).write_bytes(image)
                filename=name
            except Exception as exc:
                status['researchChartError']=type(exc).__name__
            put(key,text,filename,priority=1 if urgent else 2)
            if kind in (ui.st.PUMP,ui.st.EARLY,ui.st.MOMENTUM,ui.st.LONG) and symbol in growth_ready:growth_sent(symbol,now)
            if urgent:digest['urgent']=now
            else:digest['last']=now
            by_candidate[ident]=dict(t=now,score=score,confirmed=bool(card.get('confirmed')),bar=row['bar'])
            digest['byCandidate']={k:v for k,v in by_candidate.items() if now-v.get('t',0)<7*86400}
            status['lastResearchAlert']=dict(t=now,symbol=symbol,kind=kind,score=score,history180=history180.get('count',0))
            return True
        return False

    def technical_alert(rows,d,now):
        import atlas_technical as tech,atlas_global,hashlib
        seen=state.setdefault('technicalSeen',{})
        if now-seen.get('last',0)<120:return
        for row in radar.rank(rows,now):
            sym=row['symbol']
            if not row.get('setups') or now-seen.get(sym,0)<1800:continue
            # Reuse validated research observations while the closed candle is still current.
            # Never use this path for an actionable trade.
            if not 0<=now-row.get('checked',0)<90:continue
            valid=[s for s in row['setups'] if 0<=now-s.get('at',0)<90]
            if not valid:continue
            valid=[s for s in valid if s['side']<0 or sym.rsplit('_',1)[0] in notes.layers.props or growth_allowed(sym,now,early=s['kind']=='EARLY PUMP')]
            if not valid:continue
            setup=next((s for s in valid if s['kind']=='Haber İvmesi'),valid[0])
            if any(a.get('symbol')==sym and now-a.get('sent',0)<300 for a in history.values()):continue
            key=f"research/tech/{sym}/{setup['bar']}"
            text=tech.summary(row,setup).replace('\\n','\n')+'\nVeri anı: '+notes.stamp(setup['at'])
            if setup['side']>0 and sym in growth_ready:text+='\n'+growth_label(sym)
            name='chart_'+hashlib.sha256(key.encode()).hexdigest()[:20]+'.png'
            try:(Path('runtime')/name).write_bytes(research.png(dict(row,strategy=setup['kind'])))
            except (ValueError,OSError,KeyError):name=None
            seen['last']=seen[sym]=now
            put(key,text,name,priority=2)
            if setup['side']>0 and sym in growth_ready:growth_sent(sym,now)
            return

    def observation_alert(rows,d,now):
        from collections import Counter
        import hashlib
        seen=state.setdefault('observationSeen',{})
        choices=[]
        for row in radar.rank(rows,now):
            try:
                sym=row['symbol']
                events=observed_technical(row,now)
                if sym.rsplit('_',1)[0] not in notes.layers.props:
                    events=[e for e in events if e['side']<0 or growth_allowed(sym,now)]
                    f=row['frames'].get('5m') or {}
                    if growth_allowed(sym,now,early=True) and f.get('advanced') and len(f.get('bb') or [])==2:
                        events.append(dict(kind='Direnç öncesi birikim',side=1,frame='5m',bar=f['t'],rv=f['rv']))
                choices.extend((event['rv'],row,event) for event in events)
            except (KeyError,TypeError,ValueError,IndexError):continue
        status['observationScan']=dict(t=now,qualified=len({r['symbol'] for _,r,_ in choices}))
        if now-seen.get('last',0)<600:return
        for _,row,event in sorted(choices,key=lambda x:x[0],reverse=True):
            sym=row['symbol']
            if now-seen.get(sym,0)<3600 or now-state.get('technicalSeen',{}).get(sym,0)<300:continue
            if any(a.get('symbol')==sym and now-a.get('sent',0)<300 for a in history.values()):continue
            key=f"research/observed/{sym}/{event['frame']}/{event['bar']}/{event['side']}"
            if key in state['sent'] or key in state['pending'] or key in state.get('failed',{}):continue
            f=row['frames'][event['frame']]
            a=f['advanced']
            x=row['micro']
            def flow(k,t,age):
                v=x.get(k)
                return f'{v:+.4g}' if isinstance(v,(int,float)) and 0<=now-x.get(t,0)<age else 'güncel veri yok'
            lines=['🔎 ATLAS · ÖNEMLİ TEKNİK BULGU',
                   sym.replace('_','/')+' · '+event['frame']+' · '+event['kind'],
                   'Yukarı yönlü gözlem' if event['side']>0 else 'Aşağı yönlü gözlem',
                   f"Fiyat {f['c']:.7g} · Hacim {f['rv']:.2f}× · RSI {f['rsi']:.1f} · ADX {f['adx']:.1f}",
                   f"Bollinger {f['bb'][0]:.7g}–{f['bb'][1]:.7g} · MACD Δ {a['histDelta']:+.4g}",
                   'CVD '+flow('cvd','flowTime',90)+' · Spot '+flow('spotDelta','spotTime',90),
                   'OI '+flow('oi','oiTime',610)+' (oran)',
                   f"Destek {f['support']:.7g} · Direnç {f['resistance']:.7g}",
                   'Mum kapanışı: '+notes.stamp(event['bar']),
                   ui.optional_context(row,now)[:220],
                   'Araştırma bulgusu; tam işlem teyidi yok. Giriş, SL ve TP verilmez.']
            if event['side']>0 and sym in growth_ready:lines.insert(-1,growth_label(sym))
            name=None
            try:
                name='chart_'+hashlib.sha256(key.encode()).hexdigest()[:20]+'.png'
                (Path('runtime')/name).write_bytes(research.png(dict(row,sl=None,zone=None)))
                lines.append('Grafik: 5m referans')
            except (ValueError,OSError,KeyError,TypeError,IndexError):name=None
            put(key,'\n'.join(lines),name,priority=2)
            if event['side']>0 and sym in growth_ready:growth_sent(sym,now)
            seen['last']=seen[sym]=now
            state['observationSeen']={k:v for k,v in seen.items() if now-v<86400}
            save()
            return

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
            changed=queue_research(rows,d,now)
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
            technical_alert(rows,d,now)
            observation_alert(rows,d,now)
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
+fmt(cap.get('fully_diluted_valuation'))+' · Arz '+fmt(cap.get('circulating_supply'))+'/'+fmt(cap.get('max_supply')))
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
    lines.append(ui.esc(ui.economic(d or {},now)))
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
    state['pending']={k:v for k,v in state['pending'].items() if breaks.permitted(k)
                      and (k.startswith(('cmd/','part/cmd/')) or v.get('policy')==2)}
    history=state.setdefault('confirmedBreaks',{})
    prop=state.setdefault('propLedger',dict(balance=2000.0,closed=[]))
    status['propBalance']=prop['balance']
    lock=threading.RLock()
    jobs=queue.Queue(32)
    photos=queue.Queue(12)
    def save():storage.atomic(path,state)
    def put(key,text,photo=None,rich=False,priority=2,proof=None,signal=None,candles=None):
        with lock:
            if not breaks.permitted(key):return
            if key in state['sent'] or key in state['pending'] or key in state.get('failed',{}):return
            if rich and len(text)>3900:
                import html
                text=html.unescape(re.sub('<[^>]*>','',text))[:3900]
                rich=False
            state['pending'][key]=dict(policy=2,signal=signal,candles=candles,text=text[:3900],t=time.time(),photo=photo,rich=rich,priority=priority,proof=proof)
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
                diag=status.get('researchScan',{})
                detail=['📡 ATLAS · BİLDİRİM KONTROLÜ','PAPER · otomatik bildirim tanısı',
                        'Planlayıcı: '+str(status.get('schedule','başlıyor')),
                        'Son araştırma turu: '+(notes.stamp(diag['t']) if diag.get('t') else 'henüz yok'),
                        'İncelenen güncel aday: '+str(diag.get('rows',0)),
                        'Araştırma filtresini geçen: '+str(diag.get('qualified',0)),
                        'Teknik kurulumlu aday: '+str(diag.get('technical',0)),
                        'Geniş radar piyasa sayısı: '+str(radar.latest.get('count',0)),
                        'Önemli teknik gözlem: '+str(status.get('observationScan',{}).get('qualified',0)),
                        'Birikim/devam ilk örnek: '+str(status.get('growthScan',{}).get('first',0)),
                        'Birikim/devam iki ayrı örnek: '+str(status.get('growthScan',{}).get('ready',0)),
                        'Son gözlem turu: '+(notes.stamp(status['observationScan']['t']) if status.get('observationScan',{}).get('t') else 'henüz yok'),
                        'Başlıca filtre engelleri: '+str(diag.get('reasons','henüz yok')),
                        'Kuyrukta otomatik: '+str(pending),
                        'Son otomatik teslim: '+(notes.stamp(latest['t'])+' · '+latest['key'] if latest else 'kayıt yok'),
                        '24 saatte kayıtlı otomatik hata: '+str(failed),
                        'Son süresi dolan: '+str(status.get('expiredDelivery','yok')),
                        'Son teslim hatası: '+str(status.get('failedDelivery','yok')),
                        'Telegram: '+str(status.get('telegram','başlıyor')),
                        'Haber olayları: '+str(status.get('globalNews',{}).get('active',0)),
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
            if item.get('signal'):
                import atlas_visual
                result=atlas_visual.deliver(tg.api,token,chat,item['text'],item['signal'],item.get('candles'))
            elif file:result=tg.api(token,'sendPhoto',chat_id=chat,caption=item['text'],photo=file.read_bytes())
            else:result=tg.api(token,'sendMessage',chat_id=chat,text=item['text'],**({'parse_mode':'HTML','link_preview_options':{'is_disabled':True}} if item.get('rich') else {}))
        except tg.BotError as exc:
            if 'HTTP 400 ' in str(exc):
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
            state['pending'].pop(key)
            state['sent']={k:t for k,t in state['sent'].items() if now-t<86400}
            state['sent'][key]=now
            status['lastDelivery']=dict(t=now,key=key,message_id=mid)
            if item.get('proof'):status['lastDelivery']['proof']=item['proof']
            state['receipts']=(state.get('receipts',[])+[status['lastDelivery']])[-300:]
            status['telegram']='aktif'
            save()
        if file:file.unlink(missing_ok=True)
        time.sleep(1.15)
    save()
    status['notificationMode']='PAPER · teyitli sinyal/haber/arıza + seçilmiş araştırma; rutin 30 dk, güçlü gelişme 2 dk'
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
        growth_ready.clear()
        for sym,sample in list(growth_samples.items()):
            if now-sample['at']>600:
                growth_samples.pop(sym,None)
                growth_checked.pop(sym,None)
        for row in radar.rank(rows,now):
            sym=row['symbol']
            if sym in notes.layers.props or sym.rsplit('_',1)[0] in notes.layers.props or not ui.st.future(row):continue
            try:ev=growth_context(row,now)
            except (KeyError,TypeError,ValueError,ArithmeticError):continue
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
        status['growthScan']=dict(t=now,first=len(growth_samples),ready=len(growth_ready))
    def growth_allowed(sym,now,early=False):
        ev=growth_ready.get(sym)
        if not ev:return False
        if early!=(ev['stage']=='ERKEN BİRİKİM'):return False
        old=state.get('growthSent',{}).get(sym,{})
        return now-old.get('t',0)>=300 and (old.get('stage')!=ev['stage'] or now-old.get('t',0)>=3600)
    def growth_sent(sym,now):
        old=state.setdefault('growthSent',{})
        old[sym]=dict(t=now,stage=growth_ready[sym]['stage'])
        state['growthSent']={k:v for k,v in old.items() if now-v['t']<86400}
    def growth_label(sym):
        ev=growth_ready[sym]
        room=ev['room']
        return ev['stage']+' · '+('Üst direnç mesafesi %'+format(room,'.2f') if room is not None else 'İncelenen seviyelerde üst direnç yok; daha uzak seviyeler belirsiz')+'\nSpot/vadeli pozitif akış: en az 90 sn ayrı iki gözlem (kesintisiz akış garantisi değil).'
    def queue_research(rows,d,now):
        # Strong developments have a separate, bounded fast path.
        # This is observation only; confirmed breakout alerts keep their separate fast path.
        digest=state.setdefault('researchDigest',{})
        by_candidate=digest.setdefault('byCandidate',{})
        limited=now-digest.get('last',0)<1800
        if limited and now-digest.get('urgent',0)<120:return False
        if now-digest.get('evaluated',0)<5:return False
        digest['evaluated']=now
        choices=[]
        order=(ui.st.PUMP,ui.st.EARLY,ui.st.MOMENTUM,ui.st.LONG,ui.st.FADE,ui.st.SHORT)
        bonuses={ui.st.PUMP:25,ui.st.EARLY:18,ui.st.MOMENTUM:12,ui.st.LONG:10,ui.st.FADE:5,ui.st.SHORT:4}
        severe=('manipülasyon riski','likidite/spread','likidite veya spread','wash trading','tekrarlanan boyutlar')
        ranked=radar.rank(rows,now)
        from collections import Counter
        reasons=Counter()
        for row in ranked:
            if not row.get('symbol','').endswith('_USDT') or not ui.st.future(row):
                reasons['vadeli kontrat teyitsiz']+=1
                continue
            try:cards=ui.st.evaluate(row,now)
            except (ValueError,KeyError,TypeError,AttributeError,IndexError):
                reasons['değerlendirme hatası']+=1
                continue
            if not cards:
                reasons['güncel strateji verisi yok']+=1
                continue
            best=max(cards.values(),key=lambda z:z['score'])
            if not any(research_candidate(row,z,now) for z in cards.values()):
                reasons[(best.get('risks') or best.get('need') or ['puan/kanıt eşiği'])[0]]+=1
            history180=row.get('history180') or {}
            x=row.get('micro') or {}
            day=x.get('futureDay',x.get('day'))
            for kind in order:
                card=cards.get(kind)
                if not research_candidate(row,card,now):continue
                if kind in (ui.st.PUMP,ui.st.EARLY,ui.st.MOMENTUM,ui.st.LONG) and row['symbol'].rsplit('_',1)[0] not in notes.layers.props:
                    if not growth_allowed(row['symbol'],now,early=kind==ui.st.EARLY):
                        reasons['birikim/devam teyidi']+=1
                        continue
                repeated=history180.get('count',0)>=2
                minimum=(50 if repeated else 55) if kind==ui.st.PUMP else (55 if repeated else 60) if kind==ui.st.EARLY else 65 if kind in (ui.st.FADE,ui.st.SHORT) else 60
                if card.get('score',0)<minimum:continue
                risk_text=' '.join(card.get('risks',[])+row.get('risks',[])).lower()
                if any(term in risk_text for term in severe):continue
                bonus=bonuses[kind]
                if repeated:bonus+=min(12,history180.get('count',0)*2)
                bonus+=min(10,history180.get('threeX',0)*5)
                if day is not None and 10<=day<=30:bonus+=8
                choices.append((card['score']+bonus,card['score'],row['checked'],row,card,kind,day,history180))
                break
        status['researchScan']=dict(t=now,rows=len(ranked),qualified=len(choices),technical=sum(bool(r.get('setups')) for r in ranked),reasons=' · '.join(f'{k}: {v}' for k,v in reasons.most_common(4)) or 'yok')
        choices.sort(key=lambda item:(-item[0],-item[1],-item[2]))
        for _,score,_,row,card,kind,day,history180 in choices:
            ident=kind+'/'+row['symbol']
            previous=by_candidate.get(ident,{})
            urgent=limited and urgent_research(card,previous,now)
            if limited and not urgent:continue
            if previous.get('bar')==row['bar'] and score<=previous['score']:continue
            improved=score>=previous.get('score',0)+15 or (card.get('confirmed') and not previous.get('confirmed'))
            if now-previous.get('t',0)<3600 and not improved:continue
            symbol=row['symbol']
            key='research/'+symbol+'/'+kind.replace(' ','_')+'/'+str(row['bar'])+'/'+str(score)
            import atlas_visual
            f=row['frames']['5m']
            ctx=row.get('fundamental') or {}
            rising=[k for k,z in ctx.get('attention',{}).items() if z.get('rising') and 0<=now-z.get('t',0)<900]
            info=dict(symbol=symbol,kind=kind,frame=f,rv=f['rv'],facts=row['micro'],score=score,
                      day=day,repeat=history180,cap=ctx.get('cap'),sent=now,
                      side=-1 if kind in (ui.st.FADE,ui.st.SHORT) else 1,
                      additional=' · '.join(k+' ilgi artışı' for k in rising),
                      dominance=atlas_visual.dominance(d,now))
            text=f"🔎 {kind} · {symbol.replace('_','/')} · {score}/100\nAraştırma · Giriş teyidi yok. " + ' · '.join(list(card['parts'])[:4])
            text+='\nVeri anı: '+notes.stamp(row['checked'])
            if kind in (ui.st.PUMP,ui.st.EARLY,ui.st.MOMENTUM,ui.st.LONG) and symbol in growth_ready:text+='\n'+growth_label(symbol)
            if card.get('need'):text+='\nEksik teyit: '+', '.join(card['need'])
            if card.get('risks'):text+='\nVeri sınırlaması: '+', '.join(card['risks'])
            filename=None
            try:
                import hashlib
                image=atlas_visual.card_image(info,row)
                name='chart_'+hashlib.sha256(key.encode()).hexdigest()[:20]+'.png'
                (Path('runtime')/name).write_bytes(image)
                filename=name
            except Exception as exc:
                status['researchChartError']=type(exc).__name__
            put(key,text,filename,priority=1 if urgent else 2)
            if kind in (ui.st.PUMP,ui.st.EARLY,ui.st.MOMENTUM,ui.st.LONG) and symbol in growth_ready:growth_sent(symbol,now)
            if urgent:digest['urgent']=now
            else:digest['last']=now
            by_candidate[ident]=dict(t=now,score=score,confirmed=bool(card.get('confirmed')),bar=row['bar'])
            digest['byCandidate']={k:v for k,v in by_candidate.items() if now-v.get('t',0)<7*86400}
            status['lastResearchAlert']=dict(t=now,symbol=symbol,kind=kind,score=score,history180=history180.get('count',0))
            return True
        return False

    def technical_alert(rows,d,now):
        import atlas_technical as tech,atlas_global,hashlib
        seen=state.setdefault('technicalSeen',{})
        if now-seen.get('last',0)<120:return
        for row in radar.rank(rows,now):
            sym=row['symbol']
            if not row.get('setups') or now-seen.get(sym,0)<1800:continue
            # Reuse validated research observations while the closed candle is still current.
            # Never use this path for an actionable trade.
            if not 0<=now-row.get('checked',0)<90:continue
            valid=[s for s in row['setups'] if 0<=now-s.get('at',0)<90]
            if not valid:continue
            valid=[s for s in valid if s['side']<0 or sym.rsplit('_',1)[0] in notes.layers.props or growth_allowed(sym,now,early=s['kind']=='EARLY PUMP')]
            if not valid:continue
            setup=next((s for s in valid if s['kind']=='Haber İvmesi'),valid[0])
            if any(a.get('symbol')==sym and now-a.get('sent',0)<300 for a in history.values()):continue
            key=f"research/tech/{sym}/{setup['bar']}"
            text=tech.summary(row,setup).replace('\\n','\n')+'\nVeri anı: '+notes.stamp(setup['at'])
            if setup['side']>0 and sym in growth_ready:text+='\n'+growth_label(sym)
            name='chart_'+hashlib.sha256(key.encode()).hexdigest()[:20]+'.png'
            try:(Path('runtime')/name).write_bytes(research.png(dict(row,strategy=setup['kind'])))
            except (ValueError,OSError,KeyError):name=None
            seen['last']=seen[sym]=now
            put(key,text,name,priority=2)
            if setup['side']>0 and sym in growth_ready:growth_sent(sym,now)
            return

    def observation_alert(rows,d,now):
        from collections import Counter
        import hashlib
        seen=state.setdefault('observationSeen',{})
        choices=[]
        for row in radar.rank(rows,now):
            try:
                sym=row['symbol']
                events=observed_technical(row,now)
                if sym.rsplit('_',1)[0] not in notes.layers.props:
                    events=[e for e in events if e['side']<0 or growth_allowed(sym,now)]
                    f=row['frames'].get('5m') or {}
                    if growth_allowed(sym,now,early=True) and f.get('advanced') and len(f.get('bb') or [])==2:
                        events.append(dict(kind='Direnç öncesi birikim',side=1,frame='5m',bar=f['t'],rv=f['rv']))
                choices.extend((event['rv'],row,event) for event in events)
            except (KeyError,TypeError,ValueError,IndexError):continue
        status['observationScan']=dict(t=now,qualified=len({r['symbol'] for _,r,_ in choices}))
        if now-seen.get('last',0)<600:return
        for _,row,event in sorted(choices,key=lambda x:x[0],reverse=True):
            sym=row['symbol']
            if now-seen.get(sym,0)<3600 or now-state.get('technicalSeen',{}).get(sym,0)<300:continue
            if any(a.get('symbol')==sym and now-a.get('sent',0)<300 for a in history.values()):continue
            key=f"research/observed/{sym}/{event['frame']}/{event['bar']}/{event['side']}"
            if key in state['sent'] or key in state['pending'] or key in state.get('failed',{}):continue
            f=row['frames'][event['frame']]
            a=f['advanced']
            x=row['micro']
            def flow(k,t,age):
                v=x.get(k)
                return f'{v:+.4g}' if isinstance(v,(int,float)) and 0<=now-x.get(t,0)<age else 'güncel veri yok'
            lines=['🔎 ATLAS · ÖNEMLİ TEKNİK BULGU',
                   sym.replace('_','/')+' · '+event['frame']+' · '+event['kind'],
                   'Yukarı yönlü gözlem' if event['side']>0 else 'Aşağı yönlü gözlem',
                   f"Fiyat {f['c']:.7g} · Hacim {f['rv']:.2f}× · RSI {f['rsi']:.1f} · ADX {f['adx']:.1f}",
                   f"Bollinger {f['bb'][0]:.7g}–{f['bb'][1]:.7g} · MACD Δ {a['histDelta']:+.4g}",
                   'CVD '+flow('cvd','flowTime',90)+' · Spot '+flow('spotDelta','spotTime',90),
                   'OI '+flow('oi','oiTime',610)+' (oran)',
                   f"Destek {f['support']:.7g} · Direnç {f['resistance']:.7g}",
                   'Mum kapanışı: '+notes.stamp(event['bar']),
                   ui.optional_context(row,now)[:220],
                   'Araştırma bulgusu; tam işlem teyidi yok. Giriş, SL ve TP verilmez.']
            if event['side']>0 and sym in growth_ready:lines.insert(-1,growth_label(sym))
            name=None
            try:
                name='chart_'+hashlib.sha256(key.encode()).hexdigest()[:20]+'.png'
                (Path('runtime')/name).write_bytes(research.png(dict(row,sl=None,zone=None)))
                lines.append('Grafik: 5m referans')
            except (ValueError,OSError,KeyError,TypeError,IndexError):name=None
            put(key,'\n'.join(lines),name,priority=2)
            if event['side']>0 and sym in growth_ready:growth_sent(sym,now)
            seen['last']=seen[sym]=now
            state['observationSeen']={k:v for k,v in seen.items() if now-v<86400}
            save()
            return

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
            changed=queue_research(rows,d,now)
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
            technical_alert(rows,d,now)
            observation_alert(rows,d,now)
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
