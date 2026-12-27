"""One local writer per service. Transactions contain both books and their fills."""
import json,os,sqlite3,time,tempfile
from pathlib import Path
from contextlib import contextmanager

@contextmanager
def exclusive(name):
    Path('runtime').mkdir(exist_ok=True)
    with open(Path('runtime')/(name+'.lock'),'a+b') as f:
        if os.name=='nt':
            import msvcrt
            f.seek(0)
            try:msvcrt.locking(f.fileno(),msvcrt.LK_NBLCK,1)
            except OSError:raise SystemExit('Already running: '+name)
            try:yield
            finally:
                f.seek(0)
                msvcrt.locking(f.fileno(),msvcrt.LK_UNLCK,1)
        else:
            import fcntl
            try:fcntl.flock(f.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError:raise SystemExit('Already running: '+name)
            try:yield
            finally:fcntl.flock(f.fileno(),fcntl.LOCK_UN)
def atomic(path,obj):
    """Same-directory replacement. Never truncate a snapshot held by a reader."""
    p=Path(path)
    tmp=None
    try:
        with tempfile.NamedTemporaryFile('w',dir=p.parent,prefix=p.name+'.',suffix='.tmp',
                                         encoding='utf8',delete=False) as f:
            tmp=Path(f.name)
            json.dump(obj,f,allow_nan=False)
            f.flush()
            os.fsync(f.fileno())
        for attempt,delay in enumerate((.02,.04,.08,.16,.32,None)):
            try:
                tmp.replace(p)
                return attempt
            except OSError as exc:
                if delay is None or getattr(exc,'winerror',0) not in (5,32,33):raise
                time.sleep(delay)
    finally:
        if tmp is not None:
            try:tmp.unlink(missing_ok=True)
            except OSError:pass
class Journal:
    def __init__(self,path='paper.sqlite'):
        self.db=sqlite3.connect(path,timeout=10)
        self.db.executescript("""
        PRAGMA journal_mode=WAL;
        PRAGMA synchronous=FULL;
        CREATE TABLE IF NOT EXISTS current(id INTEGER PRIMARY KEY,state TEXT);
        CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY,t REAL,payload TEXT);
        """)
    def load(self):
        r=self.db.execute('select state from current where id=1').fetchone()
        return json.loads(r[0]) if r else None
    def commit(self,st,events):
        with self.db:
            self.db.execute('insert or replace into current values(1,?)',(json.dumps(st,allow_nan=False),))
            self.db.executemany('insert into events(t,payload) values(?,?)',[(e['t'],json.dumps(e,allow_nan=False)) for e in events])
