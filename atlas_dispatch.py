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

HELP='/prop /durum /rapor /pump /pumplong /momentum /long /short /pumpshort /analiz BTC /erken /grafik BTC 5m /radar /performans /yardim'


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
    return ui.answer(cmd,arg,d,now)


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
    if state.get('bot')!=bot or state.get('chat')!=chat:state=dict(bot=bot,chat=chat,offset=0,sent={})
    state.setdefault('pending',{})
    state['pending']={k:v for k,v in state['pending'].items() if breaks.permitted(k)
                      and (k.startswith(('cmd/','part/cmd/')) or v.get('policy')==2)}
    history=state.setdefault('confirmedBreaks',{})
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
            send_pages(key,answer(cmd,arg,tg.snapshot(now),now))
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
                if d and symbol in notes.layers.props:
                    text=ui.prop(symbol,d,now,False)+'\n'+ui.esc(notes.macro(d,now))
                else:
                    cards=ui.st.evaluate(r,now)
                    best=max(cards.values(),key=lambda c:(ui.st.eligible(c),c['score']))
                    text=ui.message(r,best,d or {},now)
                    r=oriented(r,best)
                put(key,text,rich=True,priority=1)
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
        if (time.time()-item['t']>(10 if signal else 300) or
            signal and (time.time()+5>=signal['expires'] or time.time()-signal['sent']+signal['plan']['age']>=15)):

            with lock:
                state['pending'].pop(key)
                status['expiredDelivery']=key
                save()
            return
        photo=item['photo']
        file=Path('runtime')/Path(photo).name if photo else None
        if file and (not re.fullmatch(r'chart_\w+\.png',photo) or not file.exists()):
            with lock:
                state['pending'].pop(key)
                status['failedDelivery']=key
                save()
            return
        try:
            if item.get('signal'):
                import atlas_visual
                result=atlas_visual.deliver(tg.api,token,chat,item['text'],item['signal'],item.get('candles'))
            elif file:result=tg.api(token,'sendPhoto',chat_id=chat,caption=item['text'],photo=file.read_bytes())
            else:result=tg.api(token,'sendMessage',chat_id=chat,text=item['text'],**({'parse_mode':'HTML','link_preview_options':{'is_disabled':True}} if item.get('rich') else {}))
        except tg.BotError as exc:
            if 'HTTP 400 ' in str(exc):
                with lock:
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
    status['notificationMode']='PAPER · teyitli sinyal/haber/arıza + seçilmiş araştırma; araştırma en fazla 30 dk arayla'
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
    def queue_research(rows,d,now):
        # Send one evidence-led research card at most every 30 minutes.
        # This is observation only; confirmed breakout alerts keep their separate fast path.
        digest=state.setdefault('researchDigest',{})
        by_candidate=digest.setdefault('byCandidate',{})
        if now-digest.get('last',0)<1800:return False
        choices=[]
        order=(ui.st.PUMP,ui.st.EARLY,ui.st.MOMENTUM,ui.st.LONG,ui.st.FADE,ui.st.SHORT)
        bonuses={ui.st.PUMP:25,ui.st.EARLY:18,ui.st.MOMENTUM:12,ui.st.LONG:10,ui.st.FADE:5,ui.st.SHORT:4}
        severe=('manipülasyon riski','likidite/spread','likidite veya spread','wash trading','tekrarlanan boyutlar')
        for row in radar.rank(rows,now):
            if not row.get('symbol','').endswith('_USDT') or not ui.st.future(row):continue
            try:cards=ui.st.evaluate(row,now)
            except (ValueError,KeyError,TypeError,AttributeError,IndexError):continue
            history180=row.get('history180') or {}
            x=row.get('micro') or {}
            day=x.get('futureDay',x.get('day'))
            for kind in order:
                card=cards.get(kind)
                if not card or not ui.st.eligible(card) or card.get('risks'):continue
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
        choices.sort(key=lambda item:(-item[0],-item[1],-item[2]))
        for _,score,_,row,card,kind,day,history180 in choices:
            ident=kind+'/'+row['symbol']
            previous=by_candidate.get(ident,{})
            improved=score>=previous.get('score',0)+15 or (card.get('confirmed') and not previous.get('confirmed'))
            if now-previous.get('t',0)<3600 and not improved:continue
            symbol=row['symbol']
            key='research/'+symbol+'/'+kind.replace(' ','_')+'/'+str(row['bar'])+'/'+str(score)
            text=ui.message(row,card,d,now)
            if day is not None:text+='\n'+ui.esc(f'24 saatlik değişim: {day:+.2f}%')
            text+='\n\n'+ui.bold('ℹ️ ARAŞTIRMA BİLDİRİMİ')+'\n'+ui.esc('Bu kart emir değildir. Giriş/SL/TP yalnızca ayrı teyitli PAPER kırılım kartında yayımlanır.')
            put(key,text,rich=True,priority=2)
            try:
                import hashlib
                image=research.png(row)
                filename='chart_'+hashlib.sha256(key.encode()).hexdigest()[:20]+'.png'
                (Path('runtime')/filename).write_bytes(image)
                put(key+'/chart',f'📊 {symbol} · 5m mum grafiği · {notes.stamp(row["bar"])}',filename,priority=3)
            except Exception as exc:
                status['researchChartError']=type(exc).__name__
            digest['last']=now
            by_candidate[ident]=dict(t=now,score=score,confirmed=bool(card.get('confirmed')),bar=row['bar'])
            digest['byCandidate']={k:v for k,v in by_candidate.items() if now-v.get('t',0)<7*86400}
            status['lastResearchAlert']=dict(t=now,symbol=symbol,kind=kind,score=score,history180=history180.get('count',0))
            return True
        return False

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
        if not d:return
        rows=radar.latest.get('rows',[])
        with lock:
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
            for uid,text in outcomes(history,state['sent'],now):
                put(uid,text,priority=0)
                changed=True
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
            for uid,text in official(d,now):
                put(uid,text,priority=1)
            for url,text in atlas_tracking.news(stories,now):
                if re.fullmatch(r'https://www.gate.com/announcements/article/\d+',url) and re.search(r'\b(delist|delisting|will list|trading starts|launches perpetual)\b',text,re.I):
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
        if old['side']*(f['c']-old['level'])<=0:
            old['invalid']=True
            yield 'invalidated/'+old['uid'],f"{s} · Önceki kırılım geçersiz. 5m kapanış {f['c']:.8g}, seviye {old['level']:.8g}."

def outcomes(history,sent,now):
    import atlas_flow
    for a in list(history.values()):
        uid=a.get('uid')
        if not uid or uid not in sent or not a.get('plan') or a.get('invalid') or a.get('closed'):continue
        if now-sent[uid]>3600:continue
        if not a.get('entered') and now>a['expires']+10:continue
        with atlas_flow.lock:
            tape=list(atlas_flow.tapes.get(('future',a['symbol']),()))
        p=a['plan']
        for ts,price,_,z in tape:
            ident=int(z['id'])
            if ts<=sent[uid] or not 0<=now-ts<=10 or ident<=a.get('cursor',-1):continue
            a['cursor']=ident
            if not a.get('entered'):
                if ts<=a['expires'] and min(p['entry'],p['edge'])<=price<=max(p['entry'],p['edge']):
                    a['entered']=ts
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
            color='🔴' if label=='SL' else '🟢'
            yield 'outcome/'+uid+'/'+label,f"{color} PAPER · {a['symbol']} · {label} seviyesine ulaşıldı. Gate işlem fiyatı {price:.8g}. Sanal seviye takibi."
            if a.get('closed'):break
