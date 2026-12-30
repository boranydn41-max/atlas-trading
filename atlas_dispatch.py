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

HELP='/detay /kaynak /piyasa /yarin /prop /durum /rapor /pump /pumplong /momentum /long /short /pumpshort /analiz BTC /erken /grafik BTC 5m /radar /performans /makro /strateji /haber /tekrar /bildirim /katalizor /ajan /sohbet /sohbettemizle /yardim'


def research_delivery_state(state,now):
    """Only a confirmed Telegram receipt starts cooldown; pending is a separate state."""
    def symbol(key):
        p=key.split('/')
        if len(p)==4 and p[:2]==['research','agent']:return p[2]
        if len(p)==5 and p[:3]==['research','agent','llm']:return p[3]
        return None
    sent={}
    for key,t in state.get('sent',{}).items():
        s=symbol(key)
        if s and 0<=now-t<3600:sent[s]=max(t,sent.get(s,0))
    pending={s for key in state.get('pending',{}) if (s:=symbol(key))}
    return sent,pending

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
    if cmd=='/sohbet':return cmd,' '.join(words[1:])[:1600]
    if cmd.startswith('/') and cmd in HELP.split():return cmd,' '.join(words[1:3]).upper()
    if not cmd.startswith('/'):
        import atlas_gemini
        if atlas_gemini.mode()=='enabled':return '/sohbet',m['text'].strip()[:1600]


def answer(cmd,arg,d,now):
    if cmd in ('/detay','/kaynak'):
        import atlas_outlook as view
        if cmd=='/kaynak':return ui.esc(view.sources(d or {},now))
        asset=arg.strip().upper().removesuffix('_USDT')
        if asset and asset not in view.CORE:return 'Kullanım · /detay BTC, ETH, XAU veya XAG'
        return ui.esc(view.report(asset,d or {},now) if asset else view.dashboard(d or {},now))
    if cmd in ('/piyasa','/yarin'):
        import atlas_brief
        return ui.esc(atlas_brief.agenda(now) if cmd=='/yarin' else atlas_brief.note(now)[0])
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
        band='sıkışma' if a.get('squeeze') else 'genişliyor' if a.get('expanding') else '—' if not a else 'dengeli'
        lines.append(f"{k.upper()} {trend} RSI {fmt(z.get('rsi'),'.0f')} ADX {fmt(z.get('adx'),'.0f')} · BB {band} · MACD Δ {fmt(a.get('histDelta'),'.2g')}")
    lines.append('💰 MC $'+fmt(cap.get('market_cap'))+' · FDV $'+fmt(cap.get('fully_diluted_valuation'))+' · Arz '+fmt(cap.get('circulating_supply'))+'/'+fmt(cap.get('max_supply')))
    lines.append('Unlock takvimi teyitsiz.')
    if cat.attention(row['symbol'],now):lines.append('CoinGecko arama trendinde (sosyal duygu değil).')
    import atlas_agent,atlas_social_identity,atlas_social
    profile=atlas_agent.context(row['symbol'],now).get('profile',{})
    lines.extend(atlas_social_identity.lines(row['symbol'],profile,atlas_social.context(row['symbol'],now)))
    import atlas_discovery
    news=cat.context(row['symbol'],now)+atlas_discovery.candidate_news(row['symbol'],now)
    news=sorted({z['url']:z for z in news}.values(),key=lambda z:z['published'],reverse=True)
    lines.append('Katalizör: '+news[0]['source']+' · '+news[0].get('kind',news[0].get('title',''))+' · '+news[0]['url'] if news else 'Erişilen kaynaklarda yeni katalizör eşleşmedi.')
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
    chats=queue.Queue(8)
    auto_chats=queue.Queue(2)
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
            if cmd in ('/sohbet','/sohbettemizle'):
                if key not in scheduled and not chats.full():
                    scheduled.add(key)
                    chats.put_nowait((key,cmd,arg))
                continue
            if cmd in ('/analiz','/grafik'):
                if key not in scheduled and not jobs.full():
                    scheduled.add(key)
                    jobs.put_nowait((key,cmd,arg))
                continue
            now=time.time()
            if cmd=='/ajan':
                import atlas_llm,atlas_gemini,atlas_tavily,atlas_event_watch,atlas_pump_lifecycle
                info=status.get('llmAgent',{}).copy()
                a=status.get('agentResearch',{})
                cohort=status.get('researchCohort',{})
                gates=status.get('agentGates',{})
                snapshot=tg.snapshot(now) or {}
                with lock:
                    receipts=[x for x in state.get('receipts',[]) if x.get('key','').startswith('research/agent/')]
                detail=['🧠 ATLAS · WEB ARAŞTIRMA AJANI',
                    'Sürüm: '+str(snapshot.get('build','snapshot yok')),
                    'AI sohbet: '+atlas_gemini.mode()+' · '+atlas_gemini.provider(),
                    'Son başarılı model: '+str(atlas_gemini.provider_health.get('lastProvider','yok')),
                    'Ön piyasa / pump yaşam döngüsü: '+str(atlas_pump_lifecycle.health.copy())[:600],
                    'Bağımsız erken radar: '+str(atlas_event_watch.rapid_health.copy())[:500],
                    'Bağımsız haber radarı: '+str(atlas_event_watch.catalyst_health.copy())[:350],
                    'Groq hata: '+str(atlas_gemini.provider_health.get('groqError') or 'yok')+' · '+str(atlas_gemini.provider_health.get('groqReason') or '-'),
                    'Gemini erişim: '+str(atlas_gemini.provider_health.get('geminiError') or 'yok')+' · '+str(atlas_gemini.provider_health.get('geminiReason') or '-'),
                    'Derin tarama hataları: '+str(status.get('deepErrors',{}))[:200],
                    'Derin tarama kapsamı: '+str(status.get('deepStats',{}).get('unique','henüz yok'))+' sembol',
                    'Erken derin tarama: '+str({k:v for k,v in status.get('earlyBandDeep',{}).items() if k in ('total','due','neverScanned','maxWaitSeconds','scheduled')})[:300],
                    'Tavily: '+('yapılandırıldı' if atlas_tavily.enabled() else 'kapalı'),
                    'Tavily son başarılı arama: '+str(atlas_tavily.health.get('lastSymbol','yok'))+' · '+str(atlas_tavily.health.get('lastCount',0))+' kaynak',
                    'Tavily hata: '+str(atlas_tavily.health.get('error') or 'yok'),
                    'Tavily kota (24s/31g): '+str(atlas_tavily.health.get('used24h',0))+'/28 · '+str(atlas_tavily.health.get('used31d',0))+'/900',
                    'Gemini son hata: '+str(status.get('geminiChat',{}).get('error') or 'yok'),
                    'Gemini son 24s istek: '+str(status.get('geminiChat',{}).get('used24h','henüz yok'))+'/'+str(atlas_gemini.limit()),
                    'OpenAI ücretli motor: '+atlas_llm.mode(),
                    'Son 24s erken yakalanan / 2s takip: '+str(cohort.get('detected24h',0))+'/'+str(cohort.get('tracking',0)),
                    'Takipte +30 üstüne geçen / +100 gören: '+str(cohort.get('crossed30',0))+'/'+str(cohort.get('reached100',0)),
                    'Proje / başarılı haber araştırması: '+str(a.get('profiles',0))+'/'+str(a.get('newsOK',0)),
                    'Son aday engelleri: '+str(gates.get('reasons',{})),
                    'Son teslim edilen ajan raporu: '+(notes.stamp(receipts[-1]['t'])+' '+receipts[-1]['key'] if receipts else 'yok'),
                    'OpenAI model: '+atlas_llm.MODEL,
                    'Son 24s kayıtlı API istekleri: '+str(info.get('used24h','henüz okunmadı'))+'/'+str(atlas_llm.limit()),
                    'Sonuç: '+str(info.get('lastResult','henüz doğrulanmadı')),
                    'Son hata: '+str(info.get('error','kayıt yok')),
                    'Erken bant / kimlik eşleşmesi: '+str(a.get('band',0))+'/'+str(a.get('mapped',0)),
                    'Kuyruk: '+str(info.get('queued',0)),
                    'LLM yoksa kurallı araştırma ayrı etiketlenir. Gerçek emir yok.']
                for x in cohort.get('examples',[])[:5]:
                    detail.append(x['symbol']+' · ilk +%'+format(x['firstDay'],'.1f')+' · tepe %'+format(x['peakDay'],'.1f')+' · '+notes.stamp(x['first']))
                for sym,reason in list(gates.get('symbols',{}).items())[:8]:
                    detail.append(sym+' · '+reason)
                send_pages(key,ui.esc('\n'.join(detail)))
            elif cmd=='/bildirim':
                with lock:
                    auto=lambda k:not k.startswith(('cmd/','part/cmd/'))
                    receipts=[z for z in state.get('receipts',[]) if auto(z['key'])]
                    pending=sum(auto(k) for k in state['pending'])
                    failed=sum(auto(k) and now-t<86400 for k,t in state.get('failed',{}).items())
                    latest=receipts[-1] if receipts else {}
                diag=status.get('researchScan',{})
                gates=status.get('agentGates',{})
                import atlas_validation
                models=atlas_validation.reports.copy()
                detail=['📡 ATLAS · BİLDİRİM KONTROLÜ','PAPER · otomatik bildirim tanısı',
                        'Planlayıcı: '+str(status.get('schedule','başlıyor')),
                        'Son araştırma turu: '+(notes.stamp(diag['t']) if diag.get('t') else 'henüz yok'),
                        'İncelenen güncel aday: '+str(diag.get('rows',0)),
                        'Araştırma filtresini geçen: '+str(diag.get('qualified',0)),
                        'Erken ajan aday/uygun: '+str(status.get('earlyBand',{}).get('total',0))+'/'+str(gates.get('qualified',0)),
                        'Erken ajan engelleri: '+str(gates.get('reasons',{})),
                        'Doğrulanmış model: '+str(sum(bool(v.get('eligible')) for v in models.values()))+'/'+str(len(models)),
                        'Sonuçlanmış / kayıtlı strateji örneği: '+str(sum(v.get('samples',0) for v in models.values()))+'/'+str(sum(v.get('recorded',0) for v in models.values()))+' (model başına en az 60 sonuç gerekir)',
                        'Teknik kurulumlu aday: '+str(diag.get('technical',0)),
                        'Geniş radar piyasa sayısı: '+str(radar.latest.get('count',0)),
                        'Önemli teknik gözlem: '+str(status.get('observationScan',{}).get('qualified',0)),
                        'Birikim/devam ilk örnek: '+str(status.get('growthScan',{}).get('first',0)),
                        'Birikim/devam iki ayrı örnek: '+str(status.get('growthScan',{}).get('ready',0)),
                        'Birikim engelleri: '+str(status.get('growthScan',{}).get('reasons',{})),
                        'Öncelikli tekrar taraması: '+str(status.get('priorityRechecks',0)),
                        'Otomatik teslim kanıtı: '+('kayıt var' if receipts else 'henüz yok'),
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
    def converse():
        try:key,cmd,arg=chats.get(timeout=.5)
        except queue.Empty:
            try:job=auto_chats.get_nowait()
            except queue.Empty:return
            import atlas_gemini
            try:atlas_gemini.auto_process(job,status.setdefault('geminiChat',{}))
            finally:auto_chats.task_done()
            return
        try:
            with lock:
                if key not in state.get('requests',{}):return
                memory=state.get('geminiMemory',{})
                history=list(memory.get('turns',[]))
                previous=list(memory.get('symbols',[]))
            import atlas_gemini
            if cmd=='/sohbettemizle':
                with lock:
                    state.pop('geminiMemory',None)
                    save()
                put(key,'Atlas yerel sohbet hafızası temizlendi. Sağlayıcı kayıtları bu işlemle silinmez.',priority=1)
                return
            if not arg:
                put(key,'Örnek: BANK ve MAGMA neden hareket ediyor? API aktifse normal mesaj da gönderebilirsin.',priority=1)
                return
            info=status.setdefault('geminiChat',{})
            info.update(mode=atlas_gemini.mode(),model=atlas_gemini.MODEL)
            text,selected,turns=atlas_gemini.answer(arg,history,previous,time.time(),info)
            if turns is not None:
                with lock:
                    state['geminiMemory']=dict(turns=turns,symbols=selected)
                    save()
            put(key,'🧠 ATLAS AI · '+str(info.get('provider') or 'Durum')+'\n'+text,priority=1)
        except Exception as exc:
            code=getattr(exc,'code',None)
            status.setdefault('geminiChat',{})['error']=code or type(exc).__name__
            put(key,'Yapay zekâ yanıtı alınamadı. /ajan ile hata koduna bakabilirsin. Piyasa taraması devam ediyor.',priority=1)
        finally:
            with lock:
                state.get('requests',{}).pop(key,None)
                scheduled.discard(key)
                save()
            chats.task_done()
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
        if file and not signal and not key.startswith('research/') and len(item['text'].encode('utf-16-le'))//2>1000:
            file=None
        if key.startswith('research/major/'):
            # Telegram has no idempotency key. On an ambiguous timeout or restart,
            # prefer not repeating the identical major observation.
            import hashlib
            fingerprint=hashlib.sha256(item['text'].encode('utf8')).hexdigest()
            with lock:
                attempts=state.setdefault('majorDeliveryAttempts',{})
                t=time.time()
                attempts={k:v for k,v in attempts.items() if 0<=t-v<3600}
                if fingerprint in attempts:
                    state['pending'].pop(key,None)
                    status['suppressedMajorDuplicate']=key
                    state['majorDeliveryAttempts']=attempts
                    save()
                    return
                attempts[fingerprint]=t
                state['majorDeliveryAttempts']=attempts
                save()
        try:
            if item.get('signal'):
                import atlas_visual
                result=atlas_visual.deliver(tg.api,token,chat,item['text'],item['signal'],item.get('candles'))
            elif file and key.startswith('research/'):
                # Research text is the primary notification. Never retry it because media failed.
                result=tg.api(token,'sendMessage',chat_id=chat,text=item['text'],disable_notification=False)
                try:
                    tg.api(token,'sendPhoto',chat_id=chat,caption='Atlas · araştırma grafiği',
                           photo=file.read_bytes(),disable_notification=True,
                           reply_parameters={'message_id':result['message_id']})
                except Exception:
                    result=dict(result,atlas_chart_failed=True)
            elif file:result=tg.api(token,'sendPhoto',chat_id=chat,caption=item['text'],photo=file.read_bytes())
            else:result=tg.api(token,'sendMessage',chat_id=chat,text=item['text'],**({'parse_mode':'HTML','link_preview_options':{'is_disabled':True}} if item.get('rich') else {}))
        except tg.BotError as exc:
            # Explicit rate-limit response means Telegram rejected the request.
            if key.startswith('research/major/') and 'HTTP 429' in str(exc):
                with lock:
                    state.get('majorDeliveryAttempts',{}).pop(fingerprint,None)
                    save()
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
            if result.get('atlas_chart_failed'):status['chartDeliveryFailed']=key
            if item.get('proof'):status['lastDelivery']['proof']=item['proof']
            state['receipts']=(state.get('receipts',[])+[status['lastDelivery']])[-300:]
            status['telegram']='aktif'
            save()
        if file:file.unlink(missing_ok=True)
        time.sleep(1.15)
    save()
    status['notificationMode']='PAPER · teyitli sinyal/haber/arıza + seçilmiş araştırma; rutin 30 dk, güçlü gelişme 2 dk'
    status['telegram']='aktif'
    for name,fn in [('poll',poll),('telegram',send),('commands',respond),('analysisCommand',analyze),('geminiChatWorker',converse),('chartWorker',chart)]:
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
            if sym in ('BTC_USDT','ETH_USDT','XRP_USDT','XAU_USDT','XAG_USDT'):continue
            if not row.get('setups') or now-seen.get(sym,0)<1800:continue
            # Reuse validated research observations while the closed candle is still current.
            # Never use this path for an actionable trade.
            if not 0<=now-row.get('checked',0)<90:continue
            valid=[s for s in row['setups'] if 0<=now-s.get('at',0)<90]
            if not valid:continue
            # Unvalidated technical observations remain on demand, not short entry notifications.
            valid=[s for s in valid if s['side']>0 and (sym.rsplit('_',1)[0] in notes.layers.props or growth_allowed(sym,now,early=s['kind']=='EARLY PUMP'))]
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
                if sym in ('BTC_USDT','ETH_USDT','XRP_USDT','XAU_USDT','XAG_USDT'):continue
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
            from atlas_listing_radar import active_matches
            if not active_matches([sym.removesuffix('_USDT')],now):continue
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
            for key,msg in incident_messages(status,d,started,now,state.setdefault('health33',{})):
                if key.startswith(('critical/','recovery/')):put(key,msg,priority=0)
                else:audit(state,key,msg,now)
        import atlas_global
        atlas_global.drain(put,now)
        try:
            import atlas_brief
            atlas_brief.tick(now,d,put)
            status.pop('briefError',None)
        except Exception as exc:
            status['briefError']=type(exc).__name__
        import atlas_agent,atlas_catalyst,atlas_discovery,atlas_social,atlas_llm,atlas_gemini
        candidates=atlas_agent.candidates(now)
        for z in candidates:
            radar.tracking[z['symbol']]=max(radar.tracking.get(z['symbol'],0),now+120)
        status['earlyBand']=dict(t=now,total=len(candidates),accelerating=sum(z['acceleration'] for z in candidates),
            symbols=[dict(symbol=z['symbol'],day=z['day']) for z in candidates[:30]])
        rows=radar.latest.get('rows',[])
        with lock:
            delivered,pending_research=research_delivery_state(state,now)
            by_symbol={row['symbol']:row for row in radar.rank(rows,now)}
            from collections import Counter
            reasons=Counter()
            per_symbol={}
            def blocked(symbol,reason):
                reasons[reason]+=1
                if len(per_symbol)<30:per_symbol[symbol]=reason
            completed=0
            for z in candidates:
                symbol=z['symbol']
                row=by_symbol.get(symbol)
                if not row:
                    blocked(symbol,'deep_data_missing_or_stale')
                    continue
                import atlas_event_watch
                verified=atlas_event_watch.qualified.get(symbol,0)
                if not 0<=now-verified<300:
                    blocked(symbol,'waiting_for_30m_volume_and_context')
                    continue
                ctx=atlas_agent.context(symbol,now)
                news=atlas_catalyst.context(symbol,now)+atlas_discovery.candidate_news(symbol,now)
                if symbol in delivered:
                    blocked(symbol,'recent_report_cooldown')
                    continue
                if symbol in pending_research:
                    blocked(symbol,'telegram_pending')
                    continue
                if atlas_llm.mode()=='enabled':
                    if not 0<=now-row.get('checked',0)<90:
                        blocked(symbol,'deep_data_missing_or_stale')
                        continue
                    packet=atlas_llm.packet(symbol,now,row.get('frames',{}),row.get('micro',{}),ctx,z,official=news,social=atlas_social.context(symbol,now))
                    if not atlas_llm.early_ready(packet,z):
                        blocked(symbol,'technical_or_flow_gate')
                        continue
                    if not packet.get('coingecko_id'):
                        blocked(symbol,'verified_identity_missing')
                        continue
                    result=atlas_llm.get(symbol,now)
                    if not result or result['payload']['kind']!='early' or result['payload'].get('coingecko_id')!=packet.get('coingecko_id'):
                        queued=atlas_llm.offer(packet,now)
                        blocked(symbol,'llm_queued' if queued else 'llm_pending_or_budget_or_cooldown')
                        continue
                    # Recheck live market evidence before delivery; never label old results as current.
                    text=atlas_llm.render(result)
                    key=f"research/agent/llm/{symbol}/{int(result['created'])}"
                else:
                    text=atlas_agent.report(row,z,now,ctx,news,atlas_social.context(symbol,now))
                    if not text:
                        blocked(symbol,atlas_agent.gate_reason(row,z,now,ctx,news) or 'report_not_ready')
                        continue
                    text=text.replace('ARAŞTIRILMIŞ ERKEN MOMENTUM','KURAL TABANLI ERKEN ARAŞTIRMA',1)
                    text=text.replace('ERKEN MOMENTUM · HABER TEYİTSİZ','ERKEN ARAŞTIRMA · HABER TEYİTSİZ',1)
                    if atlas_gemini.auto_enabled():
                        model_text=atlas_gemini.auto_get(symbol,row['bar'],now)
                        if model_text:
                            text=text.replace('KURAL TABANLI ERKEN ARAŞTIRMA','ATLAS + AI ERKEN ARAŞTIRMA',1)
                            text+='\n\n<b>AI yorumu (toplanan veriler ve varsa Tavily arama özetleri)</b>\n'+ui.esc(model_text)
                        else:
                            public=atlas_llm.packet(symbol,now,row.get('frames',{}),row.get('micro',{}),ctx,z,official=news,social=atlas_social.context(symbol,now))
                            if atlas_gemini.auto_offer(auto_chats,symbol,row['bar'],public,now) or atlas_gemini.auto_waiting(symbol,now):
                                blocked(symbol,'gemini_review_pending')
                                continue
                    key=f"research/agent/{symbol}/{row['bar']}"
                completed+=1
                put(key,text,rich=True,priority=1)
                if key in state['pending']:pending_research.add(symbol)
                save()
            status['agentQualified']=dict(t=now,total=completed,band=len(candidates))
            status['agentGates']=dict(t=now,reasons=dict(reasons),symbols=per_symbol,qualified=completed)
            state.pop('agentDelivered',None)  # discard old enqueue-based cooldown
            if not d:return
            status['researchScan']=dict(t=now,rows=len(by_symbol),qualified=completed,technical=sum(bool(r.get('setups')) for r in by_symbol.values()),reasons=' · '.join(f'{k}: {v}' for k,v in reasons.most_common(4)) or 'yok')
            refresh_growth(rows,now)
            # Observation-only notices are bounded by their own cooldown and evidence checks.
            # Do not bypass walk-forward validation or authorize any orders.
            if now-status.get('observationScan',{}).get('t',0)>=60:
                observation_alert(rows,d,now)
            # Catalyst headlines stay available via /katalizor. Movement alerts require 30m evidence.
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
            import atlas_major
            for uid,text in atlas_major.observations(d,now):
                put(uid,text,rich=True,priority=1)
                if uid.split('/')[2].endswith('_USDT'):continue
                if atlas_llm.mode()!='enabled' or uid.startswith('research/omo/'):continue
                symbol=uid.split('/')[2]
                frame=d.get('status',{}).get('majorFX',{}).get(symbol,{})
                packet=atlas_llm.packet(symbol,now,{'15m':frame},{},{},{},kind='major')
                packet['market_note']='Close-only FX feed; no broker OHLC or volume.'
                packet['event']=uid
                result=atlas_llm.get(symbol,now)
                if result and result['payload'].get('event')==uid:
                    put('research/agent/llm/major/'+symbol+'/'+str(int(result['created'])),atlas_llm.render(result),rich=True,priority=1)
                elif not result:
                    atlas_llm.offer(packet,now)
            for uid,text in breaks.alerts(history,d,rows,now):
                signal=next(v for v in history.values() if v.get('uid')==uid)
                sym=signal['symbol']
                period=signal.get('periodMinutes',5)
                candles=next((r.get('chart') for r in rows if period==5 and r['symbol']==sym and r.get('bar')==signal['bar']),None)
                if not candles:candles=d.get('GateREST',{}).get(sym+str(period),{}).get('candles')
                put(uid,text,rich=True,priority=0,signal=signal,candles=candles)
                changed=True
            # Legacy directional research is available on demand only.
            for url,text in atlas_tracking.news(stories,now):
                # Gate listing/delist Telegram delivery now belongs to the futures-filtered radar.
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

def incident_messages(status,d,started,now,history):
    """One infrastructure incident summary per transition, not one message per feed."""
    groups={'critical':[],'recovery':[]}
    for key,msg in incidents(status,d,started,now,history):
        kind,code,_=key.split('/',2)
        groups[kind].append(code)
    labels={'snapshot':'bot veri özeti','gate':'Gate REST taraması','deep':'derin tarama',
            'Gate-partial':'Gate REST eksik yanıt','contracts':'kontrat listesi',
            'WS-spot':'spot canlı akış','WS-future':'vadeli canlı akış'}
    for kind,codes in groups.items():
        if not codes:continue
        text='Atlas · '+('Veri kaynağı kesintisi' if kind=='critical' else 'Veri akışı düzeldi')
        text+='\n'+', '.join(labels.get(code,code) for code in codes)
        if kind=='critical':
            errors=status.get('apiFailures',{})
            if errors:text+='\nREST: '+str(errors)[:220]
            text+='\nEksik veriyle işlem teyidi üretilmez. /durum ile kontrol.'
        yield f"{kind}/{'-'.join(sorted(codes))}/{int(now)}",text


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
        period=old.get('periodMinutes',5)
        f=(frames.get(s) if period==5 else None) or d.get('GateREST',{}).get(s+str(period))
        if not f or not 0<=now-f['t']<period*60 or f['t']<=old['bar']:continue
        if old.get('entered') and old.get('profile')=='prop':continue
        if old['side']*(f['c']-old['level'])<=0:
            old['invalid']=True
            yield 'invalidated/'+old['uid'],f"{s} · Önceki kırılım geçersiz. {period}m kapanış {f['c']:.8g}, seviye {old['level']:.8g}."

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
        if not a.get('entered') and now>a['expires']+10:
            a['closed']=True
            yield 'outcome/'+uid+'/expired',f"PAPER · {a['symbol']} · Giriş süresi doldu; sanal pozisyon açılmadı."
            continue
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
                    yield 'outcome/'+uid+'/entry',f"📍 PAPER · {a['symbol']} · {'LONG' if a['side']>0 else 'SHORT'} sanal giriş {price:.8g} · SL {p['sl']:.8g} · TP1 {p['tp1']:.8g} · TP2 {p['tp2']:.8g} · TP3 {p['tp3']:.8g}. Gerçek emir yok."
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
