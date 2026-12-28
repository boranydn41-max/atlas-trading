import io
import unittest
from unittest.mock import patch
from contextlib import closing
from PIL import Image

import atlas_breakout as breakout
import atlas_dispatch as dispatch
import atlas_feed as feed
import atlas_history as history
import atlas_layers as layers
import atlas_scenario as scenario
import atlas_sources as sources
import atlas_strategies as st
import atlas_visual as visual

NOW=86400*200+65

def setup_row():
    frame=dict(c=100,t=NOW-65,bos=1,rv=2,adx=25,rsi=61,atr=.7,trend=1,
               support=98,resistance=99.5,macd=[1,.2,.8],retest=0,choch=0,
               sweep=0,fvg=[],div=0)
    frames={label:dict(frame,t=NOW//(n*60)*n*60) for n,label in layers.periods.items()}
    x=dict(ask=100,bid=99.99,askDepth=100000,bidDepth=100000,spread=1,mark=100,
           cvd=42,spotDelta=15,flowTime=NOW,spotTime=NOW,oiTime=NOW,book_ticker=NOW,
           rate=.0001,day=16,oi=.02,basis=.001,volume=2e6,depth=50000,imbalance=.3)
    m=dict(name='TEST_USDT',status='trading',type='direct',leverage_max=100,leverage_min=1,
           funding_next_apply=NOW+1500,quanto_multiplier=.001,order_price_round=.01,
           order_size_min=1,order_size_max=100000,maintenance_rate=.005,taker_fee_rate=.0004)
    return dict(symbol=m['name'],frames=frames,checked=NOW,bar=frame['t'],micro=x,
                changes={'1':.4,'3':.7,'5':1.3,'15':1.8},contract=m,priorCompression=.6,
                reasons=[],score=90,state='BEKLE')

class Tests(unittest.TestCase):
    def test_six_strategies(self):
        row=setup_row()
        cards=st.evaluate(row,NOW)
        self.assertEqual(len(cards),6)
        self.assertTrue(cards[st.PUMP]['confirmed'])
        self.assertFalse(cards[st.EARLY]['confirmed'])
        self.assertEqual(breakout.assess(row,{},NOW)[2],st.PUMP)
        for key in ('flowTime','spotTime','oiTime','book_ticker'):
            stale=setup_row()
            del stale['micro'][key]
            self.assertIsNone(breakout.assess(stale,{},NOW))
        row['frames']['1m']['t']-=60
        self.assertIsNone(breakout.assess(row,{},NOW))

    def test_exhaustion(self):
        row=setup_row()
        row['micro'].update(oi=-.02,cvd=-42,spotDelta=-10,day=90,negativeCvd=True)
        f=row['frames']['5m']
        f.update(bos=-1,previousBos=-1,retest=-1,choch=-1,sweep=-1,div=-1)
        self.assertFalse(st.evaluate(row,NOW)[st.FADE]['confirmed'])
        f.update(rsi=39,macd=[-1,-.2,-.8])
        self.assertTrue(st.evaluate(row,NOW)[st.FADE]['confirmed'])
        row['micro']['cvd']=2
        self.assertFalse(st.evaluate(row,NOW)[st.FADE]['confirmed'])

    def test_priority_and_throttle(self):
        x=dict(move=.7,growth=.01,burst=dict(cvd=3),day=15)
        self.assertGreater(st.pump_priority(dict(future=x,spot=x)),st.pump_priority(dict(future=dict(x,day=90))))
        card=st.evaluate(setup_row(),NOW)[st.PUMP]
        self.assertTrue(dispatch.urgent_research(card,{},NOW))
        self.assertFalse(dispatch.urgent_research(card,dict(t=NOW-20,score=99,confirmed=True),NOW))
        self.assertFalse(dispatch.urgent_research(dict(card,risks=['stale']),{},NOW))

    def test_independent_pumps(self):
        seq=[(i*3600,c,1) for i,c in enumerate([1]*40+[3]*30+[1]*40+[2.1]*4)]
        data=history.summary(seq,seq[-1][0])
        self.assertEqual((data['count'],data['threeX']),(2,1))
        self.assertGreater(data['events'][0]['before']['accumulationHours'],24)
        self.assertEqual(data['events'][0]['before']['volume6hRatio'],1)

    def test_dominance(self):
        with closing(feed.connect(':memory:')) as db:
            for i in range(1,16):
                feed.accept(db,dict(source='CRYPTOCAP:USDT.D',n=5,t=i*300,value=5+i*.01),i*300)
                data,_=feed.context(db,i*300)
                if i<15:self.assertFalse(data)
            self.assertEqual(data['USDT.D:5'][2],100)
            feed.accept(db,dict(source='CRYPTOCAP:USDT.D',n=5,t=5100,value=5),5100)
            self.assertFalse(feed.context(db,5100)[0])
        points=[dict(t=i*300,USDT=i,BTC=i,TOTAL=i,TOTAL2=i,TOTAL3=i) for i in range(1,16)]
        self.assertEqual(sources.indicators(points,4500)['5m']['USDT'],100)
        del points[3]
        self.assertIsNone(sources.indicators(points,4500)['5m']['USDT'])

    def test_portfolios(self):
        d=dict(balance=18.78,positions={})
        self.assertEqual(breakout.account_for('prop',d,[])['balance'],2000)
        self.assertEqual(breakout.account_for('crypto',d,[])['balance'],18.78)
        a=dict(profile='prop',uid='p',side=1,fill=100,plan=dict(entry=100,qty=1,costBp=10))
        prop=dict(balance=2000,closed=[])
        dispatch.settle_prop(prop,a,101,NOW)
        dispatch.settle_prop(prop,a,101,NOW)
        self.assertAlmostEqual(prop['balance'],2000.9)
        self.assertEqual(len(prop['closed']),1)

    def test_signal_and_risk(self):
        row=setup_row()
        book={}
        d=dict(balance=18.78,positions={})
        # Legacy breakout is not entry authorization; inject a validated result
        # to exercise delivery and unchanged account-risk enforcement.
        self.assertEqual(list(breakout.alerts(book,d,[row],NOW)),[])
        setup=dict(side=1,level=99.5,kind='EARLY PUMP')
        with patch.object(breakout,'validated',return_value=setup):
            messages=list(breakout.alerts(book,d,[row],NOW))
            self.assertEqual(len(messages),1)
            self.assertEqual(list(breakout.alerts(book,d,[row],NOW)),[])
        a=next(iter(book.values()))
        self.assertEqual(a['plan']['lev'],10)
        self.assertLessEqual(a['plan']['risk'],18.78*.0025)
        self.assertGreater(a['plan']['liquidationBufferPct'],0)
        self.assertLess(len(messages[0][1]),3900)
        image=Image.open(io.BytesIO(visual.card_image(a)))
        self.assertEqual(image.size,(1080,1920))
        image.verify()
        for atr,level in [(3,99.5),(.01,99.99)]:
            f=dict(row['frames']['5m'],atr=atr,breakLevel=level)
            self.assertIsNone(scenario.scenario(row['symbol'],st.PUMP,1,f,row['micro'],row['contract'],d,NOW))
        row['micro']['mark']=80
        with patch.object(breakout,'validated',return_value=setup):
            self.assertEqual(list(breakout.alerts({},d,[row],NOW)),[])

    def test_research_card(self):
        row=setup_row()
        f=row['frames']['5m']
        row['chart']=[[f['t']-600,99,100,98,99,1],[f['t']-300,99,101,98,100,2]]
        a=dict(symbol=row['symbol'],kind=st.EARLY,frame=f,rv=2,score=82,side=1,sent=NOW)
        Image.open(io.BytesIO(visual.card_image(a,row))).verify()

    def test_flow_and_fill(self):
        import atlas_flow as flow
        symbol='PAPER_USDT'
        self.addCleanup(flow.tapes.pop,('future',symbol),None)
        self.addCleanup(flow.bursts.pop,('future',symbol),None)
        for i in range(100):
            flow.ingest('future',dict(contract=symbol,create_time=NOW-9+i*.09,
                                     id=i,price=100 if i<99 else 104,size=1),NOW)
        self.assertEqual(len(flow.recent('future',symbol,NOW)),100)
        self.assertIn(symbol,flow.live_candidates({symbol:{'future':{}}},NOW))
        a=dict(profile='prop',symbol=symbol,side=1,uid='u',sent=NOW-20,expires=NOW+10,
               plan=dict(entry=100,edge=100.1,sl=99,tp1=101,tp2=102,tp3=103,qty=1,costBp=10))
        ledger=dict(balance=2000,closed=[])
        events=list(dispatch.outcomes({'p':a},{'u':NOW-20},NOW,ledger))
        self.assertEqual([key for key,_ in events],['outcome/u/entry','outcome/u/TP3'])
        self.assertTrue(a['closed'])
        self.assertAlmostEqual(ledger['balance'],2003.9)

    def test_technical_intervals(self):
        from atlas_core import frames
        for n in layers.periods:
            bars=[(i*n*60,100+i,102+i,99+i,101+i,10+i) for i in range(100)]
            series=list(frames(bars,n))
            f=layers.enrich(series[-1],bars,series,n)
            for key in 'rsi macd adx atr ema vwap bb bos choch mss fvg support resistance retest sweep rv div'.split():
                self.assertIn(key,f)

    def test_history_cutoff(self):
        with closing(feed.connect(':memory:')) as db:
            db.execute('create table derivatives(s,slot,t,oi,rate,primary key(s,slot))')
            db.execute('create table evidence(s,url,published,observed,source)')
            db.execute("insert into evidence values ('TEST_USDT','url',?,?, 'Gate')",(NOW-60,NOW+1))
            row=setup_row()
            row['micro']['openInterest']=25
            history.capture(db,[row],NOW)
            event=dict(start=NOW+3600,before={})
            history.enrich_event(db,'TEST_USDT',event)
            self.assertEqual(event['before']['derivatives'][0]['oi'],25)
            self.assertEqual(event['before']['catalysts'],[])

    def test_prop_leverage(self):
        from unittest.mock import patch
        with patch.dict('os.environ',ATLAS_ETH_LEVERAGE='12'):
            self.assertEqual(scenario.leverage('ETH','PROP'),12)
        self.assertEqual(scenario.leverage('BTC','PROP'),20)
        for asset in ['XAU','XAG','EURUSD','GBPUSD']:
            self.assertEqual(scenario.leverage(asset,'PROP'),100)

    def test_hook(self):
        import json, os, secrets
        from unittest.mock import patch
        from http.server import HTTPServer
        from http.client import HTTPConnection
        secret=secrets.token_hex(32)
        connect=feed.connect
        now=NOW
        def probe(server):
            for token,status in [('invalid',400),(secret,204)]:
                conn=HTTPConnection(*server.server_address,timeout=3)
                conn.request('POST','/tv',json.dumps(dict(token=token,source='CRYPTOCAP:USDT.D',
                             n=5,t=now-65,value=5)))
                server.handle_request()
                self.assertEqual(conn.getresponse().status,status)
                conn.close()
            server.server_close()
        init=HTTPServer.__init__
        with patch.dict(os.environ,ATLAS_HOOK=secret,ATLAS_TV_PUBLIC='0'), \
             patch.object(HTTPServer,'serve_forever',probe), \
             patch.object(HTTPServer,'__init__',lambda self,addr,handler:init(self,('127.0.0.1',0),handler)), \
             patch('time.time',return_value=now), \
             patch.object(feed,'connect',lambda: connect(':memory:')):
            feed.serve()
        self.assertEqual(feed.health['tvLastAccepted'],now)
