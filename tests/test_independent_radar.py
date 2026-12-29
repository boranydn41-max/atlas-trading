import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import atlas_event_watch as watch
import atlas_catalyst as catalyst
from atlas_listing_radar import Outbox

NOW=1800000006
END=1800000000
SYM='MAGMA_USDT'


def candles(n=1, change=3, ratio=3):
    rows=[]
    for i in range(42):
        t=END-(42-i)*60
        step=i-(42-n)
        o=100 if step<0 else 100*(1+change*step/(100*n))
        c=100 if step<0 else 100*(1+change*(step+1)/(100*n))
        rows.append(dict(t=t,o=o,c=c,v=100 if step<0 else 100*ratio))
    return rows


class IndependentRadarTests(unittest.TestCase):
    def setUp(self):
        directory=tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.box=Outbox(Path(directory.name)/'radar.db')
        with self.box.db() as db:
            db.execute('CREATE TABLE rapid_movement(symbol TEXT PRIMARY KEY,ts INTEGER)')
            db.execute('CREATE TABLE catalyst_notice(id TEXT PRIMARY KEY,ts INTEGER)')
        self.sent=[]

    def send(self,text):
        self.sent.append(text)
        return {'message_id':len(self.sent)}

    def test_rapid_pump_and_dump(self):
        for change in (3,-3,20):
            hit=watch.rapid_detect(candles(change=change),NOW)
            self.assertEqual(hit[1],1)
            self.assertAlmostEqual(hit[3],change)
            self.assertEqual(hit[4],3)

    def test_sustained_5m_and_15m(self):
        self.assertEqual(watch.rapid_detect(candles(5,6),NOW)[1],5)
        self.assertEqual(watch.rapid_detect(candles(15,12),NOW)[1],15)

    def test_no_volume_no_alert(self):
        self.assertIsNone(watch.rapid_detect(candles(change=20,ratio=1),NOW))

    def test_open_missing_duplicate_nonfinite_and_stale_bars(self):
        rows=candles()
        self.assertIsNone(watch.rapid_detect(rows[:-1],NOW))
        self.assertIsNone(watch.rapid_detect(rows+[rows[-1]],NOW))
        self.assertIsNone(watch.rapid_detect(rows,NOW+60))
        rows[-1]['v']=float('nan')
        self.assertIsNone(watch.rapid_detect(rows,NOW))
        flat=candles(change=0)
        flat.append(dict(t=END,o=100,c=125,v=10000))
        self.assertIsNone(watch.rapid_detect(flat,NOW))

    def test_rolling_candidate_without_sudden_tick(self):
        history=[(NOW-300,{'MAGMA_USDT':'100'}),(NOW-20,{'MAGMA_USDT':'104'})]
        current=(NOW,{'MAGMA_USDT':'105','INVALID_USDT':'nan'})
        self.assertEqual(watch.quote_candidates(history,current,NOW)[0][0],SYM)
        self.assertFalse(watch.quote_candidates(history,current,NOW+46))
        self.assertFalse(watch.quote_candidates([(NOW-900,{SYM:'100'})],(NOW,{SYM:'100.1'}),NOW))

    def test_independent_and_persistent_dedup(self):
        with patch.dict(watch.qualified,{},clear=True):
            watch.rapid_scan(self.box,SYM,lambda s:candles(),self.send,NOW)
            watch.rapid_scan(self.box,SYM,lambda s:candles(),self.send,NOW+10)
            self.assertEqual(len(self.sent),1)
            self.assertIn('İşlem sinyali değildir',self.sent[0])
            self.assertNotIn(SYM,watch.qualified)
        reopened=Outbox(self.box.path)
        watch.rapid_scan(reopened,SYM,lambda s:candles(),self.send,NOW+20)
        self.assertEqual(len(self.sent),1)

    def test_failed_delivery_does_not_start_cooldown(self):
        with self.assertRaises(RuntimeError):
            watch.rapid_scan(self.box,SYM,lambda s:candles(),lambda t:None,NOW)
        watch.rapid_scan(self.box,SYM,lambda s:candles(),self.send,NOW)
        self.assertEqual(len(self.sent),1)

    def test_catalyst_independent_and_dedup(self):
        item=dict(title='Magma (MAGMA) announces merger with Acme',
                  source='CoinDesk',url='https://www.coindesk.com/example',
                  published=NOW-60)
        events=catalyst.classify(item,{SYM:{'future':True}},{'MAGMA':'magma'},NOW)
        self.assertEqual(len(events),1)
        for active in (set(),{SYM},{SYM}):
            watch.catalyst_scan(self.box,dict(enumerate(events)),active,self.send,NOW)
        self.assertEqual(len(self.sent),1)
        self.assertIn('HABER ADAYI',self.sent[0])
        self.assertIn(item['url'],self.sent[0])

    def test_stale_catalyst(self):
        e=dict(id='stale',symbol=SYM,published=NOW-901,source='CoinDesk',
               title='Magma partnership',url='https://www.coindesk.com/example')
        watch.catalyst_scan(self.box,{'stale':e},{SYM},self.send,NOW)
        self.assertEqual(self.sent,[])
