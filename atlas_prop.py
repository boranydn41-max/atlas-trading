"""Independent USD analysis. No access to the trading journal or order APIs."""
from datetime import datetime,timezone
import math,time
import storage,atlas_scenario

ASSETS=('BTC','ETH','XAU','XAG','EURUSD','GBPUSD')
EQUITY=2000

# OMO 2-step reference only. Never infer real account balance, phase or
# add-ons from the internal Gate paper ledger.
OMO_REFERENCE = dict(initial=2000, phase1_target=120, phase2_target=160,
                     max_loss=160, static_floor=1840, daily_pct=.04,
                     m2_pct=.02, qualifying_days=4, qualifying_day_pct=.005,
                     combined_days=180, inactivity_days=30,
                     planned_risk=5, personal_daily_stop=10,
                     personal_weekly_stop=30, min_net_rr=2.0)

def omo_reference_text():
    return ('MAVEN OMO 2-STEP · 2000 USD başlangıç referansı (ek paket yok)\n'
            'Faz 1 +120 USD · Faz 2 +160 USD · her faz 4 kârlı gün, başlangıçta 10 USD/gün\n'
            'Statik taban 1840 USD · günlük %4, TSİ 03:00 reset · M2 açık zarar %2 (başlangıçta 40 USD)\n'
            'İlk M2: funded paylaşım %50 · ikinci M2: hesap kapanır; fazlar arası taşınır\n'
            '180 gün toplam · 30 gün hareketsizlik · challenge haber serbest; funded haber kâr sınırı %0,5\n'
            'Kişisel araştırma bütçesi: risk 5 USD, günlük 10 USD, haftalık 30 USD; net R:R >= 2 hedefi\n'
            'Maven equity, spread, lot, faz ve sözleşme doğrulanmadı. Gate verisi vekildir; emir/kopyalama yok.\n'
            'Kurallar: https://maventrading.com/omo-2-step')


def fx_frame(db,pair,now):
    rows=db.execute("select t,value,rsi,source from feed where key=? and n=5 and verified=1 and received<=? and t<=? order by t desc limit 22",(pair,now,now)).fetchall()
    if not rows or not 0<=now-rows[0][0]<300:return
    t,c,rsi,src=rows[0]
    if len(rows)<22 or any(a!=t-300*i or z!=src for i,(a,_,_,z) in enumerate(rows)):return
    prices=[a[1] for a in rows]
    high=max(prices[1:21])
    low=min(prices[1:21])
    return dict(t=t,c=c,rsi=rsi,src=src,bos=int(c>high)-int(c<low),support=low,resistance=high,
                closeVol=sum(abs(a-b) for a,b in zip(prices,prices[1:]))/21)

def profile(d,db,now):
    providers=d.get('providers',{})
    dt=datetime.fromtimestamp(now,timezone.utc)
    sessions=[k for k,a,b in [('Asya',0,8),('Londra',7,16),('New York',13,22)] if a<=dt.hour<b]
    if dt.weekday()>=5:sessions=['hafta sonu · FX/metal açılışı teyitsiz']
    calendar=[e for e in d.get('BLS',[]) if -900<=e[0]-now<=86400]
    macro={k:providers.get(k) for k in ('FED','ECB','ecbBasket','FRED:DGS2','FRED:DGS10','FRED:DFII10','FRED:DFEDTARU','BLS')}
    dx=d.get('TradingView',{}).get('DXY')
    macro['DXY']=dx if dx and 0<=now-dx[0]<900 else None
    events=[z for z in d.get('news',[]) if z[1] in ('FED','ECB') and z[5] and 0<=now-z[0]<=21600]
    balance=d.get('status',{}).get('propBalance',EQUITY)
    out=dict(utc=now,usd=balance,rulesVerified=False,sessionUTC=sessions,calendar=calendar,macro=macro,
             events=events,markets={})
    for a in ASSETS:
        fx=a.endswith('USD')
        sym=a+'_USDT'
        row=out['markets'][a]=dict(status='STALE',eligible=None,source='TradingView' if fx else 'Gate USDT proxy',
            reasons=['Firma kuralları, ürün koşulları ve maliyetler doğrulanmadı'])
        try:
            row['target']=atlas_scenario.leverage(a,'PROP')
            if a in ('XAU','XAG') or fx:
                if dt.weekday()>=5:row['reasons'].append('hafta sonu')
                if not macro['DXY']:row['reasons'].append('DXY eksik')
            if not isinstance(macro['BLS'],(float,int)) or not 0<=now-macro['BLS']<86400:row['reasons'].append('takvim eski')
            if any(abs(t-now)<=900 for t,_ in calendar) or any(now-z[0]<900 for z in events):row['reasons'].append('haber penceresi')
            import atlas_major,atlas_breakout
            if fx:
                rows=db.execute("select t,value,rsi,source from feed where key=? and n=15 and verified=1 and received<=? and t<=? order by t desc limit 22",(a,now,now)).fetchall()
                f=atlas_major.fx_close_frame(rows,now)
                if not f:
                    row['reasons'].append('15m kapanış kırılımı veya ardışık veri yok')
                    continue
            else:f=d.get('GateREST',{}).get(sym+'15')
            if not atlas_major.fresh(f,15,now):continue
            row.update(status='15m analiz',price=f['c'],bar=f['t'],rsi=f.get('rsi'),bos=f.get('bos',0),
                       support=f['support'],resistance=f['resistance'],source=f.get('src',row['source']))
            if fx:
                row['reasons'].append('yalnız kapanış verisi, gerçek ATR ve defter yok')
                continue
            if len(row['reasons'])>1:continue
            focus=atlas_breakout.focus(a,d,now)
            if not focus:
                row['reasons'].append('15m yapı / üst trend / sonraki 5m / akış teyidi eksik')
                continue
            _,f,side,level,kind=focus
            q=d.get('GateWS',{}).get(sym,{})
            m=d.get('GateContracts',{}).get(sym,{})
            projection=atlas_scenario.scenario(sym,kind,side,dict(f,breakLevel=level),q,m,dict(balance=balance),now)
            if projection:row['gateOnlyScenario']=projection
            else:row['reasons'].append('Gate risk kontrolünden geçmedi')
        except (ValueError,KeyError,TypeError,ArithmeticError) as e:row['error']=type(e).__name__
    return out

def summary(p):
    lines=['🎯 ATLAS | MAVEN OMO 2-STEP','━━━━━━━━━━━━━━',
           f"💼 PAPER: {p['usd']:.2f} USD | Maven gerçek bakiye değil",
           'Risk planı: $5/işlem · $10/gün · $30/hafta',
           'Faz 1: +$120 · Faz 2: +$160 · M2: %2',
           '📊 '+', '.join(p['sessionUTC'])]
    for a,row in p['markets'].items():
        price=row.get('price')
        label=f'{price:.8g}' if isinstance(price,(float,int)) else '—'
        reason=row.get('reasons',[])[1:]
        if row.get('status')=='STALE':status='⚪ Veri eksik/eski'
        elif row.get('gateOnlyScenario'):status='🟡 Gate araştırması'
        else:status='👀 Teyit bekleniyor'
        lines.append(f"{a} | {label} | {status}")
        if reason:lines.append('  '+reason[0])
    lines.append('Gate vekil fiyatları · FX kapanış verisi sınırlı.')
    lines.append('Gerçek broker kotasyonu ve hesap koşulları teyitsiz.')
    return '\n'.join(lines)

def worker(status):
    import sqlite3,json
    from pathlib import Path
    from contextlib import closing
    with closing(sqlite3.connect('file:atlas.sqlite?mode=ro',uri=True)) as db:
        while True:
            time.sleep(10)
            d=json.loads(Path('runtime/atlas.json').read_bytes())
            now=time.time()
            if not 0<=now-d['utc']<20:continue
            import atlas_major
            fx={}
            for pair in ('EURUSD','GBPUSD'):
                rows=db.execute("select t,value,rsi,source from feed where key=? and n=15 and verified=1 and received<=? and t<=? order by t desc limit 22",(pair,now,now)).fetchall()
                frame=atlas_major.fx_close_frame(rows,now)
                if frame:fx[pair]=frame
            status['majorFX']=fx
            p=profile(d,db,now)
            storage.atomic('runtime/prop2000.json',p)
            status['prop2000']=dict(t=now,text=summary(p))
