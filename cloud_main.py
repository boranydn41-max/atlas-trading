"""Atlas read-only cloud worker. One replica; no real-order API."""
import os,sys,time,signal,threading,json,re
from pathlib import Path

def main():
    if os.getenv('ATLAS_RESEARCH_ONLY')=='1':
        os.environ.pop('ATLAS_TG_TOKEN',None)
        os.environ.pop('ATLAS_TG_CHAT',None)
        print('Research only | Telegram disabled',flush=True)
    elif not re.fullmatch(r"[0-9]+:[A-Za-z0-9_-]{25,}",os.getenv("ATLAS_TG_TOKEN", "").strip()) or not os.getenv("ATLAS_TG_CHAT", "").strip().isdecimal():
        print("CONFIG REQUIRED: ATLAS_TG_TOKEN and ATLAS_TG_CHAT (runtime secrets)",flush=True)
        return 2
    # Keep legacy radar, commands and listing workers off this Telegram channel.
    token = os.environ.pop('ATLAS_TG_TOKEN', '').strip()
    chat = os.environ.pop('ATLAS_TG_CHAT', '').strip()
    os.environ['ATLAS_AI']='0'
    # The optional TV listener defaults to loopback.
    data=Path(os.getenv('ATLAS_DATA_DIR','/data'))
    data.mkdir(parents=True,exist_ok=True)
    os.chdir(data)
    Path('runtime').mkdir(exist_ok=True)
    import storage,atlas_log,atlas_live
    def terminate(*_):raise KeyboardInterrupt
    signal.signal(signal.SIGTERM,terminate)
    def report():
        while True:
            time.sleep(60)
            try:
                d=json.loads(Path('runtime/atlas.json').read_bytes()); s=d.get('status',{}); c=s.get('coverage',{}); p=s.get('pump180',{}); r=s.get('rotation',{})
                print('ATLAS PAPER | build='+str(d.get('build'))+' | age='+str(round(time.time()-d['utc']))+'s | wide='+str(c.get('scanned',0))+' | tech='+str(r.get('success',0))+' | deep='+str(c.get('deepTotal',0))+' | history='+str(p.get('updated',0))+'/'+str(p.get('active',0))+' | repeat='+str(p.get('repeat',0))+' | tg='+str(s.get('telegram','pending'))+' | poll='+str(s.get('poll','pending'))+' | last delivery='+str(bool(s.get('lastDelivery')))+' | llm='+str(s.get('llmAgent',{}).get('mode','pending'))+' | cohort='+str(s.get('researchCohort',{}).get('detected24h',0))+' | qualified='+str(s.get('agentGates',{}).get('qualified',0)),flush=True)
            except (OSError,ValueError,KeyError,TypeError): print('ATLAS PAPER | snapshot pending',flush=True)
    with storage.exclusive('atlas'):
        atlas_log.install()
        Path('runtime/atlas.stop').unlink(missing_ok=True)
        print('ATLAS intelligence-5.3-web | PAPER | worker started; no live orders',flush=True)
        threading.Thread(target=report,daemon=True).start()
        if token and chat:
            import prop_alerts
            threading.Thread(target=prop_alerts.worker,args=(token,chat),daemon=True).start()
            print('PROP | 5m Telegram alerts enabled',flush=True)
        listing_stop=threading.Event()
        listing_threads=[]
        if os.getenv('ATLAS_LISTING_RADAR','1')=='1':
            try:
                import atlas_listing_radar
                listing_threads=atlas_listing_radar.start(listing_stop)
                print('ATLAS LISTING | workers='+str(len(listing_threads)),flush=True)
            except Exception as exc:
                print('ATLAS LISTING | startup failed | '+type(exc).__name__,flush=True)
        try:atlas_live.main()
        except KeyboardInterrupt:pass
        finally:
            listing_stop.set()
            for t in listing_threads:t.join(timeout=2)
            atlas_log.event('stop')
    return 0
if __name__=='__main__':sys.exit(main())

