"""Replay recorded decisions against later closed bars, never against the decision candle."""
import json
import queue
import sqlite3
import time
from contextlib import closing
from statistics import mean
from atlas_technical import MODELS

jobs=queue.Queue(32)
reports={}


def replay(signal,bars):
    start=(int(signal['at'])//60+1)*60
    side=signal['side']
    plan=signal['plan']
    entry=None
    for i,(t,o,h,l,c,v) in enumerate(bars):
        if t!=start+i*60 or v<=0 or not 0<l<=min(o,c)<=max(o,c)<=h:return
        if entry is None:
            if not min(plan['entry'],plan['edge'])<=o<=max(plan['entry'],plan['edge']):return
            entry=o
        adverse,favorable=(l,h) if side==1 else (h,l)
        if side*(adverse-plan['sl'])<=0:
            exit_price=min(o,plan['sl']) if side==1 else max(o,plan['sl'])
        elif side*(favorable-plan['tp3'])>=0:
            exit_price=plan['tp3']
        elif i+1==signal['minutes']:
            exit_price=c
        else:continue
        return t+60,side*(exit_price/entry-1)-plan['costBp']/10000


def walk_forward(rows):
    """Expanding calibration windows, three non-overlapping later blocks, purge open trades."""
    rows=sorted(rows)
    size=len(rows)//5
    result=dict(samples=len(rows),eligible=False,folds=[],meanNet=mean(r[2] for r in rows) if rows else None)
    if size<12:return result
    for i in range(2,5):
        test=rows[i*size:(i+1)*size if i<4 else None]
        train=[r[2] for r in rows[:i*size] if r[1]<test[0][0]]
        if len(train)<20:return result
        result['folds'].append(dict(train=mean(train),test=mean(r[2] for r in test)))
    result['eligible']=result['meanNet']>0 and all(min(z.values())>0 for z in result['folds'])
    return result


def init(db):
    db.executescript("""
    CREATE TABLE IF NOT EXISTS trials(
        model TEXT, symbol TEXT, decision INTEGER, until INTEGER, spec TEXT,
        closed INTEGER, net REAL, PRIMARY KEY(model,symbol,decision));
    CREATE INDEX IF NOT EXISTS due_trials ON trials(symbol,closed,until);
    """)


def observe(db,symbol,now,bars,signals):
    with db:
        for model,at,spec in db.execute('select model,decision,spec from trials where symbol=? and closed is null and until<=?',
                                         (symbol,now)):
            signal=json.loads(spec)
            outcome=replay(signal,[z for z in bars if z[0]>at and z[0]+60<=now])
            if outcome:
                db.execute('update trials set closed=?,net=? where model=? and symbol=? and decision=?',
                           (*outcome,model,symbol,at))
        for signal in signals:
            at=int(signal['at'])
            if db.execute('select 1 from trials where model=? and symbol=? and until>? limit 1',
                          (signal['kind'],symbol,at)).fetchone():continue
            end=(at//60+1+signal['minutes'])*60
            db.execute('insert or ignore into trials values(?,?,?,?,?,NULL,NULL)',
                       (signal['kind'],symbol,at,end,json.dumps(signal)))


def evaluate(db):
    result={}
    for name in MODELS:
        rows=db.execute('select decision,closed,net from trials where model=? and net is not null',(name,)).fetchall()
        report=walk_forward(rows)
        report['recorded']=db.execute('select count(*) from trials where model=?',(name,)).fetchone()[0]
        # Reject incomplete coverage rather than selecting only successful fills.
        report['eligible'] &= report['samples']>=.8*report['recorded']
        result[name]=report
    return result


def worker(status):
    global reports
    with closing(sqlite3.connect('runtime/validation.sqlite')) as db:
        init(db)
        due=0
        while True:
            now=time.time()
            if now>=due:
                with db:db.execute('delete from trials where decision<?',(now-180*86400,))
                reports=evaluate(db)
                status['validation']=reports
                due=now+600
            try:job=jobs.get(timeout=10)
            except queue.Empty:continue
            observe(db,*job)


if __name__=='__main__':
    import sys
    with closing(sqlite3.connect('file:'+sys.argv[1]+'?mode=ro',uri=True)) as db:
        print(json.dumps(evaluate(db),ensure_ascii=False,indent=2))
