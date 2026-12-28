"""Replay recorded decisions against later closed bars, never against the decision candle."""
import json
import math
import atlas_horizons as horizons
from statistics import stdev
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


def metrics(values):
    gains=sum(max(0,v) for v in values)
    losses=-sum(min(0,v) for v in values)
    equity=peak=1.
    drawdown=0.
    for v in values:
        equity*=1+v
        peak=max(peak,equity)
        drawdown=max(drawdown,1-equity/peak)
    report=dict(count=len(values),netSum=sum(values),maxDrawdown=drawdown,
                profitFactor=gains/losses if losses else None,
                winRate=sum(v>0 for v in values)/len(values) if values else None,
                expectancy=mean(values) if values else None)
    if len(values)>=30:
        sd=stdev(values)
        downside=math.sqrt(sum(min(v,0)**2 for v in values)/len(values))
        report.update(sharpe=mean(values)/sd if sd else None,
                      sortino=mean(values)/downside if downside else None)
    return report


def walk_forward(rows):
    """Expanding calibration windows, three non-overlapping later blocks, purge open trades."""
    rows=sorted(rows)
    size=len(rows)//5
    result=dict(samples=len(rows),eligible=False,folds=[],meanNet=mean(r[2] for r in rows) if rows else None)
    result.update(metrics([r[2] for r in sorted(rows,key=lambda z:z[1])]))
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
    CREATE TABLE IF NOT EXISTS horizon_samples(
        symbol TEXT, horizon TEXT, at INTEGER, due INTEGER, spec TEXT, net REAL, reason TEXT,
        PRIMARY KEY(symbol,horizon,at));
    CREATE INDEX IF NOT EXISTS horizon_open ON horizon_samples(symbol,reason,due);
    CREATE TABLE IF NOT EXISTS horizon_closes(
        symbol TEXT,horizon TEXT,at INTEGER,closed INTEGER,PRIMARY KEY(symbol,horizon,at));
    CREATE TABLE IF NOT EXISTS audit_baseline(symbol TEXT PRIMARY KEY, at INTEGER, price REAL, stage TEXT);
    CREATE TABLE IF NOT EXISTS rejected(symbol TEXT, model TEXT, at INTEGER, reason TEXT,
        PRIMARY KEY(symbol,model,at));
    CREATE TABLE IF NOT EXISTS trials(
        model TEXT, symbol TEXT, decision INTEGER, until INTEGER, spec TEXT,
        closed INTEGER, net REAL, PRIMARY KEY(model,symbol,decision));
    CREATE INDEX IF NOT EXISTS due_trials ON trials(symbol,closed,until);
    """)


def sample(db,symbol,now,candidates,x):
    # Sparse quotes cannot establish the order of intrabar TP/SL touches.
    if not 0<=now-x.get('book_ticker',0)<15:return
    if not 0<x.get('bid',0)<=x.get('ask',0)<math.inf:return
    mid=(x['bid']+x['ask'])/2
    previous=db.execute('select at,price,stage from audit_baseline where symbol=?',(symbol,)).fetchone()
    if previous and 3600<=now-previous[0]<=7200 and mid>=previous[1]*1.1:
        reason=previous[2]
        if db.execute('select 1 from rejected where symbol=? and at>=?',(symbol,previous[0]-300)).fetchone():
            reason='risk/plan filtresi'
        db.execute('insert or ignore into rejected values(?,?,?,?)',(symbol,'audit',int(now),reason))
        horizons.recent.append(f"{symbol} · {mid/previous[1]-1:+.1%} · {reason}")
    if not previous or now-previous[0]>=3600:
        db.execute('insert or replace into audit_baseline values(?,?,?,?)',
                   (symbol,int(now),mid,'vade adayı vardı' if candidates else 'vade teyidi veya veri eksik'))
    for cmd,at,due,spec in db.execute(
            'select horizon,at,due,spec from horizon_samples where symbol=? and reason is null',(symbol,)).fetchall():
        a=json.loads(spec)
        side=a['side']
        risk=abs(a['entry']-a['stop'])
        move=side*(mid-a['entry'])
        reason='SL' if move<=-risk else 'TP' if move>=2*risk else 'time' if now>=due else None
        if not reason:continue
        late=now-due>min(3600,a['hold']*6)
        net=None if late else move/a['entry']-a['cost']/10000
        db.execute('insert or replace into horizon_closes values(?,?,?,?)',(symbol,cmd,at,int(now)))
        db.execute('update horizon_samples set net=?,reason=? where symbol=? and horizon=? and at=?',
                   (net,'missing' if late else reason,symbol,cmd,at))
    for cmd,a in candidates.items():
        if not a['at']<=now<a['expires']:continue
        if db.execute('select 1 from horizon_samples where symbol=? and horizon=? and due>?',
                      (symbol,cmd,now)).fetchone():continue
        db.execute('insert or ignore into horizon_samples values(?,?,?,?,?,NULL,NULL)',
                   (symbol,cmd,int(now),int(now+a['hold']*60),json.dumps(a)))


def summary(db):
    result={}
    for cmd in horizons.RULES:
        rows=db.execute('''select net,reason,at,closed from horizon_samples
                           left join horizon_closes using(symbol,horizon,at)
                           where horizon=? order by at''',(cmd,)).fetchall()
        stats=walk_forward([(at,end,v) for v,r,at,end in rows if v is not None and end is not None])
        # Observed quotes alone cannot qualify a strategy for dispatch.
        stats.update(eligible=False,recorded=len(rows),
                     tp=sum(r=='TP' for _,r,_,_ in rows),sl=sum(r=='SL' for _,r,_,_ in rows))
        result[cmd]=stats
    return result


def observe(db,symbol,now,bars,signals,candidates=None,x=None):
    with db:
        if x:sample(db,symbol,now,candidates or {},x)
        for model,at,spec in db.execute('select model,decision,spec from trials where symbol=? and closed is null and until<=? and until>=?',
                                         (symbol,now,now-7800)):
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
                with db:
                    db.execute('delete from horizon_closes where at<?',(now-365*86400,))
                    db.execute('delete from horizon_samples where at<?',(now-365*86400,))
                    db.execute('delete from rejected where at<?',(now-180*86400,))
                status['horizonStats']=summary(db)
                reports=evaluate(db)
                status['validation']=reports
                due=now+600
            with db:
                while not horizons.events.empty():
                    sym,kind,at=horizons.events.get_nowait()
                    db.execute('insert or ignore into rejected values(?,?,?,?)',
                               (sym,kind,int(at)//300*300,'scenario'))
                    horizons.recent.append(sym+' · '+kind+' · risk/plan filtresi')
            try:job=jobs.get(timeout=10)
            except queue.Empty:continue
            observe(db,*job)


if __name__=='__main__':
    import sys
    with closing(sqlite3.connect('file:'+sys.argv[1]+'?mode=ro',uri=True)) as db:
        print(json.dumps(evaluate(db),ensure_ascii=False,indent=2))
