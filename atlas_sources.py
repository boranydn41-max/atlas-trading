"""Read-only reference series. No trading inputs or secrets on disk."""
import json, math, os, time, urllib.request, urllib.error
from datetime import datetime, timezone
from pathlib import Path
from xml.etree import ElementTree as ET
import storage
from atlas_core import TF, INTERVAL

_key=None
LEDGER=Path('runtime/cg_budget.json')
SAMPLES=Path('runtime/cg_global.json')
WINDOW=31*86400
LIMIT=10000
BASE='https://api.coingecko.com/api/v3/'
MARKETS='coins/markets?vs_currency=usd&order=market_cap_desc&per_page=125&page=1&sparkline=false'

def clipboard():
    """Keep the existing launcher entry point. Windows Entry handles Ctrl+V."""
    import tkinter as tk
    from tkinter import simpledialog, messagebox
    global _key
    root=tk.Tk()
    root.withdraw()
    title='Atlas · CoinGecko Demo'
    try:
        while True:
            entry=simpledialog.askstring(title,
                'API anahtarını yazın veya Ctrl+V ile yapıştırın.\n'
                'Tamam ile doğrulayın. İptal ile bu adımı atlayın.',
                parent=root,show='*')
            if entry is None:return
            candidate=entry.strip()
            if not candidate or not candidate.isascii() or not candidate.isprintable() or ' ' in candidate:
                messagebox.showerror(title,'Anahtar boş veya geçersiz karakter içeriyor.',parent=root)
                continue
            try:
                data=fetch('global',candidate)
                if not isinstance(data,dict) or not isinstance(data.get('data'),dict) or 'total_market_cap' not in data['data']:
                    error='CoinGecko beklenen yanıtı vermedi.'
                else:
                    _key=candidate
                    print('CoinGecko Demo · API isteği başarılı.',flush=True)
                    return
            except urllib.error.HTTPError as exc:
                error=f'CoinGecko doğrulaması başarısız · HTTP {exc.code}'
                exc.close()
            except (OSError,urllib.error.URLError):
                error='CoinGecko bağlantısı kurulamadı. HTTP yanıtı alınamadı.'
            except Exception:
                error='CoinGecko yanıtı doğrulanamadı.'
            messagebox.showerror(title,error,parent=root)
    finally:
        root.destroy()

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args):return None

def fetch(endpoint,candidate=None):
    req=urllib.request.Request(BASE+endpoint,headers={'Accept':'application/json','User-Agent':'GateAI/2.1.2'})
    key=candidate or _key or os.getenv('COINGECKO_DEMO_KEY')
    if key:req.add_unredirected_header('x-cg-demo-api-key',key)
    with urllib.request.build_opener(NoRedirect).open(req,timeout=12) as response:
        return json.load(response)

def problem(exc):
    if isinstance(exc,urllib.error.HTTPError):return 'HTTP '+str(exc.code)
    if isinstance(exc,urllib.error.URLError):
        import socket,ssl
        cause=exc.reason
        if isinstance(cause,ssl.SSLCertVerificationError):
            return 'TLS sertifika '+str(cause.verify_code)+' '+cause.verify_message[:100]
        if isinstance(cause,ssl.SSLError):
            return 'TLS '+str(cause.library)+' '+str(cause.reason or type(cause).__name__)
        kind='DNS' if isinstance(cause,socket.gaierror) else 'TLS' if isinstance(cause,ssl.SSLError) else 'timeout' if isinstance(cause,TimeoutError) else type(cause).__name__
        return 'network '+kind+' '+str(getattr(cause,'winerror',None) or getattr(cause,'errno',''))
    return type(exc).__name__

def budget(calls,now):
    # Reserve 2% and one hourly supply refresh. Count even failed attempts.
    calls=[t for t in calls if t>now-WINDOW]
    free=int(LIMIT*.98)-len(calls)
    if free<=0:return calls,0
    horizon=WINDOW if not calls else max(300,WINDOW-(now-min(calls)))
    available=free-math.ceil(horizon/3600)
    interval=next((n for n in (300,900,3600,14400,86400) if math.ceil(horizon/n)<=available),86400)
    return calls,interval

def values(data,now):
    t=int(data['updated_at'])
    total=float(data['total_market_cap']['usd'])
    pct=data['market_cap_percentage']
    btc,eth,usdt=(float(pct[k]) for k in ('btc','eth','usdt'))
    if not 0<=now-t<=900:raise ValueError('age')
    if not (math.isfinite(total) and total>0 and min(btc,eth,usdt)>0 and btc+eth+usdt<100):
        raise ValueError('range')
    return dict(t=t,USDT=usdt,BTC=btc,TOTAL=total,TOTAL2=total*(1-btc/100),TOTAL3=total*(1-(btc+eth)/100))

def sample(points,row,now):
    # Sample at UTC polling boundaries. Never fill gaps or reuse provider timestamps.
    slot=int(now//300)*300
    if points and (row['t']<=points[-1]['t'] or slot<=points[-1]['slot']):return False
    points.append(dict(row,slot=slot))
    del points[:-12000]
    return True

def indicators(points,now):
    from atlas_watch import rsi14
    result={}
    for n in INTERVAL:
        step=n*60
        end=int(now//step)*step
        by_end={}
        for x in points:
            boundary=((x['t']+step-1)//step)*step
            if boundary<=end and 0<=boundary-x['t']<=min(900,step):
                by_end[boundary]=x
        seq=[]
        while end in by_end and len(seq)<250:
            seq.append(by_end[end])
            end-=step
        result[INTERVAL[n]]=dict(count=len(seq),asOf=seq[0]['t'] if seq else None,**{
            k:rsi14([x[k] for x in reversed(seq)]) for k in ('USDT','BTC','TOTAL','TOTAL2','TOTAL3')})
    return result

def cycle(health,update,now):
    state=json.loads(LEDGER.read_bytes()) if LEDGER.exists() else {'calls':[]}
    calls,interval=budget(state['calls'],now)
    # Reserve free-plan capacity for candidate research rather than spending it all on dominance.
    if interval:interval=max(900,interval)
    state['calls']=calls
    research_calls=state.setdefault('agentCalls',{})
    for name in ('caps','profile'):
        research_calls[name]=[t for t in research_calls.get(name,[]) if 0<=now-t<86400]
    health['cgBudget']=dict(used=len(calls),limit=LIMIT,interval=interval)
    if health.get('supplyChecked',0)<now-600 and isinstance(health.get('supply'),dict):
        health['supply']='expired'
    if 'cgGlobal' not in health and SAMPLES.exists():
        try:
            points=json.loads(SAMPLES.read_bytes())
            if points and 0<=now-points[-1]['t']<900:
                health['cgGlobal']=dict(points[-1],checked=points[-1]['t'],cached=True,rsi=indicators(points,now))
        except (OSError,ValueError,KeyError,TypeError):pass
    if 'cgGlobal' in health and not 0<=now-health['cgGlobal']['t']<=900:
        health['cgPrevious']=health.pop('cgGlobal')
        health['cgErrorglobal']='STALE'
    if not interval:return
    import atlas_discovery as discovery
    if discovery.cache.get('gateTime'):
        # Do not lose verified chain/address mappings on a same-day restart.
        for filename,keys in [('cg_catalog_cache.json',('cgIds','cgTime')),('cg_cap_cache.json',('caps',))]:
            if keys[0] in discovery.cache:continue
            try:
                saved=json.loads((discovery.ROOT/filename).read_bytes())
                if isinstance(saved.get(keys[0]),dict) and all(k in saved for k in keys):
                    if 'cgTime' in keys and not 0<=now-float(saved['cgTime'])<172800:continue
                    discovery.cache.update({k:saved[k] for k in keys})
            except (OSError,TypeError,ValueError,AttributeError):pass
    # 31-day upper bound under normal cadence: global 2976, supply 744,
    # catalog 31, candidate caps/profile 2232 each, trending 744 = 8959.
    # All attempts, including failures, still count toward the shared 9800-call ceiling.
    jobs=[('global','global',interval),('supply',MARKETS,max(3600,interval))]
    if discovery.cache.get('gateTime'):
        jobs.append(('catalog','coins/list?include_platform=true',86400))
        ids=discovery.cg_targets()
        if ids:
            import atlas_agent
            names=atlas_agent.mapped(now)
            early=list(dict.fromkeys(names[z['symbol'][:-5]] for z in atlas_agent.research_candidates(now) if z['symbol'][:-5] in names))
            caps=discovery.cache.get('caps',{})
            missing=[cid for cid in early if not 0<=now-caps.get(cid,{}).get('t',0)<600]
            page=int(now//14400)%math.ceil(len(ids)/100)
            rotated=ids[100*page:100*page+100]
            chosen=list(dict.fromkeys(missing[:40]+early[:40]+rotated))[:100]
            # New pump candidates can trigger a budgeted batch immediately, not at the next hourly slot.
            if len(research_calls['caps'])<72 and (missing or now-state.get('caps',0)>=1800):
                jobs.append(('caps','coins/markets?vs_currency=usd&per_page=100&ids='+','.join(chosen),60))
            target=atlas_agent.profile_target(now)
            if target and len(research_calls['profile'])<72:
                symbol,cid=target
                if now-atlas_agent.attempts.get(('cg',cid),0)>=300:
                    jobs.append(('profile','coins/'+cid+'?localization=false&tickers=false&market_data=true&community_data=false&developer_data=false&sparkline=false',60))
    jobs.append(('trending','search/trending',max(3600,interval)))
    health['cgAgentBudget']={k:dict(used=len(v),limit24h=72) for k,v in research_calls.items()}
    for name,endpoint,period in jobs:
        if len(calls)>=int(LIMIT*.98):break
        slot=int(now//period)*period
        if state.get(name,0)>=slot or now<state.get('retry',0):continue
        state[name]=now
        calls.append(now)
        if name in research_calls:research_calls[name].append(now)
        if name=='profile':atlas_agent.attempts['cg',cid]=now
        storage.atomic(LEDGER,state)
        health['cgBudget']=dict(used=len(calls),limit=LIMIT,interval=interval)
        try:
            payload=fetch(endpoint)
            checked=time.time()
            if name=='profile':
                atlas_agent.attempts['cg',cid]=checked
                atlas_agent.store_profile(cid,payload,checked)
            elif name=='catalog':discovery.cg_catalog(payload)
            elif name=='caps':discovery.cg_caps(payload,checked)
            elif name=='trending':
                items={entry['item']['id']:dict(name=entry['item'].get('name')) for entry in payload.get('coins',[])[:20] if isinstance(entry.get('item',{}).get('id'),str)}
                discovery.cache['trending']=dict(t=checked,items=items)
                health['cgTrending']=dict(t=checked,count=len(items))
            elif name=='supply':
                discovery.cg_caps(payload,checked)
                update(payload,checked)
                health['supplyChecked']=checked
            else:
                row=values(payload['data'],checked)
                points=json.loads(SAMPLES.read_bytes()) if SAMPLES.exists() else []
                if sample(points,row,now):storage.atomic(SAMPLES,points)
                if points[-1]['t']>row['t']:raise ValueError('out of order')
                health['cgGlobal']=dict(row,checked=checked,rsi=indicators(points,now))
            if name=='catalog':
                storage.atomic(discovery.ROOT/'cg_catalog_cache.json',dict(cgIds=discovery.cache['cgIds'],cgTime=discovery.cache['cgTime']))
            elif name in ('supply','caps') and discovery.cache.get('gateTime') and discovery.cache.get('caps'):
                storage.atomic(discovery.ROOT/'cg_cap_cache.json',dict(caps=discovery.cache['caps']))
            health.pop('cgError'+name,None)
        except Exception as exc:
            reason=problem(exc)
            if type(exc) is ValueError and str(exc) in ('age','range','out of order'):
                reason={'age':'eski veya ileri zaman','range':'geçersiz değer','out of order':'sırasız veri'}[str(exc)]
            health['cgError'+name]=reason
            if getattr(exc,'code',0) in (401,403) and name in ('catalog','caps'):continue
            if getattr(exc,'code',0) in (401,403,429):
                state['retry']=now+max(3600,interval)
                storage.atomic(LEDGER,state)
                break

def collect(health,update):
    while True:
        try:
            cycle(health,update,time.time())
            health.pop('cgStorage',None)
        except Exception as exc:health['cgStorage']=problem(exc)
        time.sleep(60-time.time()%60+1)

def basket(xml,now):
    day=next(x for x in ET.fromstring(xml).iter() if 'time' in x.attrib)
    date=day.attrib['time']
    stamp=datetime.fromisoformat(date).replace(tzinfo=timezone.utc).timestamp()
    if not 0<=now-stamp<5*86400:raise ValueError('date')
    rates={x.attrib['currency']:float(x.attrib['rate']) for x in day}
    usd=rates['USD']
    if not all(math.isfinite(rates[k]) and rates[k]>0 for k in ('USD','JPY','GBP','CAD','SEK','CHF')):
        raise ValueError('rates')
    v=50.14348112*usd**(-.576)*(rates['JPY']/usd)**.136*(usd/rates['GBP'])**(-.119)
    v*=(rates['CAD']/usd)**.091*(rates['SEK']/usd)**.042*(rates['CHF']/usd)**.036
    return dict(date=date,value=v,checked=now,fx={'EUR/USD':usd,'GBP/USD':usd/rates['GBP']})

def ecb_context():
    """Do not change the process-wide TLS policy or trust extra roots."""
    import ssl,sys
    if sys.platform=='win32' and sys.version_info>=(3,10):
        try:
            try:import truststore
            except ImportError:from pip._vendor import truststore
            context=truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            if context.check_hostname and context.verify_mode==ssl.CERT_REQUIRED:
                return context,'Windows '+truststore.__name__+' '+getattr(truststore,'__version__','')
        except (ImportError,AttributeError,OSError,RuntimeError):pass
    return ssl.create_default_context(),'Python SSL'

def ecb_once(health):
    context,health['ecbTLS']=ecb_context()
    errors=[]
    for name,limit in [('daily',100000),('hist-90d',1000000)]:
        try:
            url='https://www.ecb.europa.eu/stats/eurofxref/eurofxref-'+name+'.xml'
            with urllib.request.urlopen(url,timeout=12,context=context) as res:
                if res.status!=200:raise ValueError('ECB HTTP')
                data=basket(res.read(limit),time.time())
            health['ecbBasket']=dict(data,endpoint=name)
            health.pop('ecbError',None)
            return True
        except Exception as exc:errors.append(name+' '+problem(exc))
    health['ecbError']=' / '.join(errors)
    return False

def ecb(health):
    while True:
        try:ok=ecb_once(health)
        except Exception as exc:
            health['ecbError']=problem(exc)
            ok=False
        time.sleep(3600 if ok else 900)


def summary(h,now):
    lines=[]
    g=h.get('cgGlobal')
    if g:
        age=int(now-g['t'])
        if 0<=age<=900:
            lines.append(f"CoinGecko Global · {age} sn · USDT %{g['USDT']:.3f} · BTC %{g['BTC']:.2f}")
            lines.append('USD · '+' · '.join(f"{k} {g[k]/1e9:.2f} mlr" for k in ('TOTAL','TOTAL2','TOTAL3')))
            lines.append('CG örnek RSI14 (70/30) · USDT / BTC / TOTAL / TOTAL2 / TOTAL3')
            for label,r in g['rsi'].items():
                values=' / '.join(f'{r[k]:.1f}' if r[k] is not None else '—' for k in ('USDT','BTC','TOTAL','TOTAL2','TOTAL3'))
                lines.append(f"{label} {values}" if r['count']>=15 else f"{label} {r['count']}/15")
        else:lines.append(f'CG Global eski · {age} sn')
    elif 'cgBudget' in h:lines.append('CG Global bekleniyor')
    b=h.get('cgBudget')
    if b:
        period=str(b['interval']//60)+' dk' if b['interval'] else 'durdu'
        lines.append(f"CG yerel 31 gün {b['used']}/{b['limit']} · {period}")
    if 'supplyChecked' in h:
        supply=h.get('supply')
        lines.append(f"Arz {len(supply) if isinstance(supply,dict) else 0}/125 · kontrol {int(now-h['supplyChecked'])} sn önce")
    if h.get('cgStale'):
        age,coin=h['cgStale'][0]
        lines.append(f"Eski bileşen {len(h['cgStale'])} · {coin} kontrolde {age} sn")
    e=h.get('ecbBasket')
    if e and now-e['checked']<86400:
        lines.append(f"ECB günlük DXY sepet tahmini {e['value']:.3f} · {e['date']} (ICE verisi değil)")
        fx=e.get('fx',{})
        if fx:lines.append('ECB günlük referans · '+' · '.join(f'{k} {v:.5f}' for k,v in fx.items()))
    for key,label in [('cgErrorglobal','CG Global'),('cgErrorsupply','CG arz'),('cgStorage','CG kayıt'),('ecbError','ECB')]:
        if key in h:lines.append(label+' · '+h[key])
    return lines

