"""Persist monitoring separately from paper authorisation. No strategy thresholds here."""
import re,time
from datetime import datetime,timezone
import atlas_strategies as st
import atlas_radar as radar
import atlas_discovery as discovery

def events(book,d,rows,now):
    changed=[]
    for r in radar.rank(rows,now):
        sym=r['symbol']
        f=r['frames']['5m'];x=r['micro']
        for kind,c in st.evaluate(r,now).items():
            key=kind+'/'+sym
            prev=book.get(key,{})
            qualified=st.eligible(c)
            if not prev and not qualified:continue
            if prev.get('checked')==r['checked']:continue
            if not qualified and not prev.get('watch'):continue
            side=1 if kind in (st.PUMP,st.EARLY,st.MOMENTUM,st.LONG) else -1
            messages=[]
            new=not prev.get('watch')
            if new:
                stage='KEŞFEDİLDİ'
                messages.append('Erken birikim' if kind==st.EARLY else 'Tükenme başlangıcı' if kind==st.FADE else stage)
            elif not qualified:
                unavailable=any('eski' in x or 'eksik dilim' in x or 'teyitsiz' in x for x in c['risks'])
                stage='TEYİT BEKLENİYOR' if unavailable else 'GEÇERSİZ'
                if stage!=prev.get('stage'):messages.append(stage)
                if unavailable:
                    prev.update(stage=stage,observed=r['checked'])
                    continue
            elif c['confirmed']:
                stage='TEYİT TAMAM · paper risk denetimi bekleniyor'
            elif c['score']>=st.STRONG:stage='TEYİT BEKLENİYOR'
            else:stage='İZLENİYOR'
            if not new and qualified:
                if stage!=prev.get('stage'):messages.append(stage)
                if r['bar']>prev['bar']:
                    if f['bos']==side:messages.append('Direnç kırıldı' if side==1 else 'Destek kırıldı')
                    if f['choch'] or f.get('mss'):messages.append('Piyasa yapısı değişti')
                    if (f['rv']>=max(1.6,prev['rv']*1.5) and x.get('spotDelta',0)>max(0,prev['spot']*1.25)
                            and x['cvd']>0 and 0<=now-x.get('spotTime',r['checked'])<90):
                        messages.append('Hacim ve net alım güçlendi')
            if qualified:radar.tracking[sym]=now+1800
            book[key]=dict(paperAt=prev.get('paperAt',0),paper=prev.get('paper'),checked=r['checked'],watch=qualified,stage=stage,rv=f['rv'],bar=r['bar'],spot=x.get('spotDelta',0))
            if messages:changed.append((key,' · '.join(messages),r,c))
    for signal in d.get('signals',[]):
        action=signal.get('event')
        if action not in ('open','TP','SL'):continue
        symbol=signal.get('symbol')
        p=signal.get('position') or signal.get('plan') or {}
        if not symbol or not p.get('side'):continue
        kinds=(st.LONG,) if p['side']==1 else (st.FADE,st.SHORT)
        for kind in kinds:
            key=kind+'/'+symbol
            info=book.get(key)
            if not info or signal['t']<=info.get('paperAt',0) or signal['t']<info['checked']-150:continue
            info.update(paperAt=signal['t'],paper='PAPER İŞLEM KOŞULLARI OLUŞTU' if action=='open' else 'TAMAMLANDI')
            if action!='open':info['watch']=False
    for key,info in list(book.items()):
        if now-info['checked']>1800:
            book.pop(key)
            if info['watch']:changed.append((key,'Güncel analiz alınamadı, takip askıda',None,None))
    return changed

def news(state,now):
    # Baseline first pull. Never turn a ticker's first appearance into a confirmed listing.
    cache=discovery.cache
    groups={}
    if 'listings' in cache:groups['Gate']=cache['listings']
    for k,v in list(cache.items()):
        if k.startswith('news:'):groups[k]=v
    for group,items in groups.items():
        seen=state.get(group)
        links=[i['url'] for i in items]
        deferred=set()
        if seen is not None:
            for item in items:
                if item['url'] in seen:continue
                if group=='Gate' and not re.search(r'\blist(?:ing|s|ed)?\b|launch|premiere|delist|trading start|unlock|vesting|partnership|collaboration|migration|upgrade',item['title'],re.I):continue
                try:
                    t=datetime.fromisoformat(item.get('release') or item['updated'])
                    if not t.tzinfo:t=t.replace(tzinfo=timezone.utc)
                    if t.timestamp()>now:
                        deferred.add(item['url'])
                        continue
                    if now-t.timestamp()>86400:continue
                except (ValueError,TypeError,KeyError):continue
                yield item['url'],group+' · '+t.astimezone(timezone.utc).strftime('%d.%m.%Y %H:%M UTC')+' · '+item['title']+'\n'+item['url']
        state[group]=list(dict.fromkeys([url for url in links if url not in deferred]+(seen or [])))[:250]
