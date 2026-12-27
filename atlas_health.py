"""Operational state derived from the current engine only."""
from collections import Counter
import time

def stage(d,now):
    if not d:return 'waiting','Güncel motor kaydı bekleniyor.'
    s=d.get('status',{})
    c=s.get('coverage',{})
    age=now-d.get('started',now)
    if now-d.get('utc',now)>=15:return 'error','Motor kaydı güncel değil.'
    if not c.get('scanned') or not 0<=now-c.get('utc',0)<150:
        if s.get('apiFailures') or s.get('wideError') or age>=120:
            return 'error','Gate taramasında güncel sonuç yok. Bağlantı yeniden deneniyor.'
        return 'waiting','Gate piyasa listesi ve ilk fiyatlar alınıyor.'
    if not c.get('deepTotal') or not s.get('rotation',{}).get('attempts'):
        if age>=180:return 'partial','Teknik veya derin analiz henüz sonuç vermedi.'
        return 'waiting',f"Gate {c['scanned']} piyasa taradı. Teknik ve derin analizler hazırlanıyor."
    if now-c.get('deepUtc',c.get('utc',0))>180:return 'partial','Derin tarama gecikti.'
    if c.get('partial'):return 'partial','Gate kaynaklarının bir bölümü eksik.'
    return 'ready','Veri akışı etkin.'

def summary_status(d,now):
    c=d.get('status',{}).get('coverage',{})
    s=d.get('status',{})
    p=d.get('providers',{})
    g=p.get('cgGlobal',{})
    dex=s.get('discovery',{}).get('DEX',{})
    return dict(pid=d.get('pid'),snapshot=d.get('utc'),scanned=c.get('scanned',0),
                technical=s.get('rotation',{}).get('success',0),deep=c.get('deepTotal',0),
                cg=g.get('t') if 0<=now-g.get('t',0)<900 else None,
                dex=dex.get('t') if dex.get('ok') and 0<=now-dex['t']<900 else None,
                props=[a for a in ('BTC','ETH','XAU','XAG') if 0<=now-d.get('GateREST',{}).get(a+'_USDT5',{}).get('t',0)<305],
                stage=stage(d,now)[0])

def proof_pair(receipts,start):
    reports=[x for x in receipts if x.get('t',0)>=start and x.get('message_id',0)>0 and
             x.get('key','').startswith('summary/') and x.get('proof',{}).get('stage')=='ready' and
             all(x['proof'].get(k) for k in ('scanned','technical','deep','props'))]
    accepted={x['key'] for x in receipts if x.get('t',0)>=start and x.get('message_id',0)>0}
    reports=[x for x in reports if all('part/'+x['key']+'/'+str(i) in accepted for i in range(2,x['proof'].get('pages',1)+1))]
    for a,b in reversed(list(zip(reports,reports[1:]))):
        if (a['proof']['pid']==b['proof']['pid'] and a['message_id']!=b['message_id']
            and 270<=b['t']-a['t']<=330 and b['proof']['snapshot']>a['proof']['snapshot']
            and int(b['key'].split('/')[1])==int(a['key'].split('/')[1])+1):
            return [a['message_id'],b['message_id']]
    return []

def reasons(rows,now):
    import atlas_strategies as strategy
    counts=Counter()
    for r in rows:
        cards=strategy.evaluate(r,now)
        if any(strategy.eligible(c) for c in cards.values()):
            counts['izleme veya üstü']+=1
            continue
        if not cards:counts['veri eski']+=1;continue
        c=max(cards.values(),key=lambda x:x['score'])
        if 'akış eski' in c['risks']:reason='akış eski'
        elif c['score']<strategy.WATCH:reason='puan eşiği altı'
        elif c['need']:reason='eksik '+c['need'][0]
        elif c['risks']:reason=c['risks'][0]
        else:reason='yapı veya yön teyitsiz'
        counts[reason]+=1
    return dict(counts)

def explain(rows,d,now):
    s=d.get('status',{})
    reasons_now=reasons(rows,now)
    line=f"Güncel derin inceleme {len(rows)} · yapı, hacim, momentum, akış ve türev teyidi"
    if reasons_now:line+='\n'+', '.join(f'{k} {v}' for k,v in reasons_now.items())
    else:line+='\nGüncel aday değerlendirmesi bekleniyor.'
    labels={'history':'geçmiş kısa','stale':'eski mum','gap':'mum boşluğu','no trades':'işlem yok','rollover':'mum değişimi'}
    errors=s.get('deepErrors',{})
    if errors:line+='\nSon tur veri engelleri · '+', '.join(f'{labels.get(k,k)} {v}' for k,v in errors.items())
    return line

def status_message(d,now):
    code,reason=stage(d,now)
    label={'waiting':'⏳ Veri toplanıyor','error':'⚠️ Veri bağlantısı sorunu','partial':'⚠️ Kısmi veri','ready':'Veri hazır'}
    return label[code]+'\n'+reason


def filters(rows,now):
    """Count independent tests as well as sequential passes; no entry decisions here."""
    import atlas_strategies as st
    out={k:dict(evaluated=0,score=0,listed=0,mandatory=0,confirmed=0,passed=Counter(),excluded=Counter())
         for k in (st.PUMP,st.EARLY,st.MOMENTUM,st.LONG,st.SHORT,st.FADE)}
    for row in rows:
        cards=st.evaluate(row,now)
        for kind,item in out.items():
            c=cards.get(kind)
            if not c:
                item['excluded']['aktif vadeli yok' if not st.future(row) and kind in (st.SHORT,st.FADE) else 'güncel seri yok']+=1
                continue
            item['evaluated']+=1
            item['passed'].update(c['parts'].keys())
            if c['score']<st.WATCH:
                item['excluded']['puan eşiği']+=1
                continue
            item['score']+=1
            if not st.eligible(c):
                item['excluded'][(c['need'] or c['risks'] or ['teknik yapı'])[0]]+=1
                continue
            item['listed']+=1
            if not c['need']:item['mandatory']+=1
            if c['confirmed']:item['confirmed']+=1
    return out

def funnel_text(counts):
    lines=['Filtreler · değerlendirilen → ≥60 → liste → zorunlu teyit → araştırma teyidi']
    for kind,v in counts.items():
        lines.append(kind+' · '+' → '.join(str(v[k]) for k in ('evaluated','score','listed','mandatory','confirmed')))
    return '\n'.join(lines)
