"""Record locations and numeric codes only. Never serialize inputs or exceptions."""
import logging, logging.handlers, os, sys, threading, traceback, time
from pathlib import Path

log=logging.getLogger('atlas.safe')
log.propagate=False

def event(kind,exc=None):
    if not log.handlers:return
    fields=[kind,str(os.getpid())]
    if exc is not None:
        fields.append(type(exc).__name__)
        for key in ('winerror','errno','code'):
            code=getattr(exc,key,None)
            if type(code) is int:fields.append(f'{key}={code}')
        for frame in traceback.extract_tb(exc.__traceback__)[-6:]:
            fields.append(f'{Path(frame.filename).name}:{frame.lineno}')
    log.warning(' '.join(fields))

def install():
    path=Path('runtime/atlas_safe.log')
    previous=''
    if path.exists():
        with path.open('rb') as f:
            f.seek(max(0,path.stat().st_size-512))
            previous=f.read().decode('utf8','ignore').strip()
    handler=logging.handlers.RotatingFileHandler(path,maxBytes=512000,backupCount=3,encoding='utf8')
    fmt=logging.Formatter('%(asctime)s UTC %(message)s')
    fmt.converter=time.gmtime
    handler.setFormatter(fmt)
    log.addHandler(handler)
    if previous and ' stop ' not in previous.splitlines()[-1]:event('previous_unclean_exit')
    event('start')
    def fatal(typ,exc,tb):
        event('fatal',exc)
        print('Atlas durdu ·',typ.__name__,'· runtime/atlas_safe.log',file=sys.stderr)
    sys.excepthook=fatal
    threading.excepthook=lambda args:event('thread',args.exc_value)

