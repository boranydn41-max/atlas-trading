import io
import json
import sqlite3
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import Mock, patch

import atlas_breakout as policy
import atlas_dispatch as dispatch
import atlas_horizons as h
import atlas_scenario as risk
import atlas_telegram as tg
import atlas_validation as val
import atlas_visual as visual


def signal():
    plan=dict(lev=5,rr=2,entry=100,edge=101,sl=98,tp1=102,tp2=104,tp3=106,
              margin=20,risk=2,costBp=10)
    return dict(symbol='A&B_USDT',side=-1,kind='<test>',score='&',plan=plan,cash=200,
                frame=dict(c=100,t=6000),level=99,rv=2,expires=1800,maxMinutes=20)


class Delivery(unittest.TestCase):
    def test_text_then_chart(self):
        api=Mock(return_value=dict(message_id=7))
        a=signal()
        key='confirmed-break/ABC'
        item=dict(signal=a,candles=[[i*300,100,101,99,100,10] for i in range(20)])
        state=dict(pending={key:item},sent={})
        result=visual.deliver(api,'token','chat','',a,None)
        self.assertEqual(api.call_args.args[1],'sendMessage')
        data=api.call_args.kwargs
        self.assertFalse(data['disable_notification'])
        self.assertEqual(data['parse_mode'],'HTML')
        for word in ('SCALP','SHORT','&lt;test&gt;','A&amp;B','TP3','SL','&amp;'):
            self.assertIn(word,data['text'])
        dispatch.receipt(state,key,item,result['message_id'],100)
        state=json.loads(json.dumps(state))
        self.assertTrue(dispatch.duplicate(state,key))
        chart=state['pending']['chart/'+key]
        with patch('atlas_research.png',return_value=b'png'):
            visual.send_chart(api,'token','chat',chart)
        self.assertEqual(api.call_args.args[1],'sendPhoto')
        self.assertEqual(json.loads(api.call_args.kwargs['reply_parameters'])['message_id'],7)
        chart['candles']=None
        with self.assertRaises(ValueError):visual.send_chart(api,'token','chat',chart)
        self.assertEqual(api.call_count,2)
        self.assertTrue(dispatch.duplicate(state,key))

    def test_quiet(self):
        self.assertFalse(policy.permitted('research/routine'))
        self.assertFalse(policy.permitted('recovery/diagnostic-43-1'))
        self.assertTrue(policy.permitted('chart/confirmed-break/X'))

    def test_telegram_errors(self):
        with patch('urllib.request.build_opener') as make:
            for code in (429,409,503):
                make.return_value.open.side_effect=urllib.error.HTTPError(
                    'url',code,'error',{},io.BytesIO(b'{"parameters":{"retry_after":17}}'))
                with self.assertRaises(tg.BotError) as caught:tg.api('dummy','getUpdates')
                self.assertNotIn('dummy',str(caught.exception))
                self.assertIn(str(code),str(caught.exception))
                if code==429:self.assertEqual(caught.exception.retry_after,17)


class Research(unittest.TestCase):
    def test_aggregation(self):
        rows=[(i*60,1,2,1,1,2) for i in range(13)]
        self.assertEqual(h.aggregate(rows,60,180,725)['bars'][-1],(540,1,2,1,1,6))
        for bad in (rows[:4]+rows[5:],rows[:-2],rows+[(660,1,2,1,float('nan'),1)]):
            with self.assertRaises(ValueError):h.aggregate(bad,60,180,725)

    def test_scalp_without_daily(self):
        frames={k:dict(t=900,trend=1,bos=1,rv=2,atr=1) for k in ('1m','5m','15m')}
        rows=[(60*i,100,120,99,100+i,1) for i in range(3,15)]
        quote=dict(book_ticker=905,ask=115,buySlip10=1,rate=.001,spread=2)
        contract=dict(funding_interval=28800,taker_fee_rate=.0005)
        result=h.scan(frames,rows,[],quote,contract,905)
        self.assertEqual(result['/scalp']['side'],1)
        self.assertEqual(h.scan(frames,rows,[],quote,contract,970),{})

    def test_migration_and_quotes(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'legacy.db'
            db=sqlite3.connect(path)
            db.execute('create table trials(model,symbol,decision,until,spec,closed,net)')
            db.execute("insert into trials values('old','ABC',1,2,'{}',2,-0.1)")
            val.init(db)
            val.init(db)
            a=dict(at=100,expires=130,entry=100,side=1,cost=10,hold=15,stop=98)
            val.observe(db,'ABC',100,[],[],{'/scalp':a},dict(book_ticker=100,bid=99,ask=101))
            db.close()
            db=sqlite3.connect(path)
            val.observe(db,'ABC',200,[],[],{},dict(book_ticker=200,bid=104,ask=106))
            self.assertAlmostEqual(val.summary(db)['/scalp']['expectancy'],.049)
            self.assertEqual(db.execute('select net from trials').fetchone()[0],-.1)
            db.close()

    def test_weekly_alignment(self):
        rows=[(345600+i*86400,100,102,98,101,1) for i in range(28)]
        now=345600+28*86400+5
        week=h.aggregate(rows,86400,604800,now,345600)
        self.assertEqual(week['t'],now-5)
        self.assertEqual(week['bars'][-1][-1],7)
        with self.assertRaises(ValueError):h.aggregate(rows[:-1],86400,604800,now,345600)

    def test_macro(self):
        import atlas_feed
        db=atlas_feed.connect(':memory:')
        for t,p in [(300,100),(600,110),(1200,111)]:
            atlas_feed.accept(db,dict(source='TVC:DXY',t=t,n=5,value=p),t+1)
        series=h.macro_returns(db,1202)['TVC:DXY']
        self.assertEqual(list(series),[600])
        self.assertAlmostEqual(series[600],.1)
        self.assertEqual(h.macro_returns(db,1900),{})
        db.close()

    def test_chain_adapter(self):
        import atlas_discovery as disc
        with patch.dict(disc.cache,{}), patch('urllib.request.build_opener') as make:
            response=make.return_value.open.return_value.__enter__.return_value
            response.read.return_value=b'[{"name":"Example","tvl":120},{"name":"Bad","tvl":-1}]'
            self.assertEqual(disc.chain_tvl(),1)
            self.assertEqual(disc.cache['chainTVL']['chains'],{'Example':120})
            response.read.return_value=b'[]'
            with self.assertRaises(ValueError):disc.chain_tvl()

    def test_market_rate_limit(self):
        import atlas_radar
        import time
        with patch.object(atlas_radar,'pause',0),patch.object(atlas_radar.layers,'pace'),patch('urllib.request.urlopen') as request:
            request.side_effect=urllib.error.HTTPError('url',429,'busy',{'Retry-After':'90'},None)
            with self.assertRaises(urllib.error.HTTPError):atlas_radar.get('spot/tickers')
            self.assertGreater(atlas_radar.pause,time.monotonic()+88)

    def test_walk_forward(self):
        for v in (.01,-.01):
            self.assertEqual(val.walk_forward([(i*10,i*10+1,v) for i in range(70)])['eligible'],v>0)
        self.assertFalse(val.walk_forward([(i,100,.1) for i in range(70)])['eligible'])

    def test_risk(self):
        self.assertIsNone(risk.scenario('BTC_USDT','A',1,{}, {}, {},dict(positions={'BTC_USDT':{}}),100))
        self.assertEqual(risk.leverage('BTC','PUMP LONG'),10)
        self.assertEqual(policy.account_for('prop',dict(balance=1),[])['balance'],2000)

    def test_missed(self):
        db=sqlite3.connect(':memory:')
        val.init(db)
        for t,p in [(10,100),(3660,115)]:
            val.sample(db,'ABC',t,{},dict(book_ticker=t,bid=p,ask=p))
        self.assertEqual(db.execute('select model from rejected').fetchone()[0],'audit')
        db.close()


if __name__=='__main__':
    unittest.main()
