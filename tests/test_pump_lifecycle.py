import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import atlas_pump_lifecycle as pump
from atlas_listing_radar import Outbox

END=1800000000
NOW=END+6
SYM='PAPER_USDT'
META={'status':'trading','type':'direct','in_delisting':False,'is_pre_market':True}
# Screenshot-shaped fixture, not downloaded historical market data.
TICK={'last':'2.41438','change_percentage':'1661.68','high_24h':'4','low_24h':'0.13650',
      'volume_24h_quote':'3670000','highest_bid':'2.41','lowest_ask':'2.42'}

def reversal_fixture():
    values=[
        (2.3,2.45,2.2,2.4,100),(2.4,2.55,2.3,2.5,100),
        (2.5,2.6,2.2,2.3,100),(2.3,2.4,2.0,2.1,100),
        (2.1,2.45,2.08,2.4,100),(2.4,2.5,2.10,2.4,100),
        (2.4,2.5,2.12,2.35,100),(2.35,2.45,2.14,2.4,100),
        (2.4,2.45,2.16,2.35,100),(2.35,2.45,2.18,2.3,100),
        (2.3,2.35,1.75,1.85,220),(1.93,2.005,1.8,1.87,150)]
    return [dict(t=END-(len(values)-i)*300,o=o,h=h,l=l,c=c,v=v)
            for i,(o,h,l,c,v) in enumerate(values)]

class PumpLifecycleTests(unittest.TestCase):
    def test_paper_premarket_included_without_spot_or_identity(self):
        rows=pump.candidates({SYM:META},{SYM:TICK})
        self.assertEqual(len(rows),1)
        self.assertTrue(rows[0]['pre'])
        self.assertEqual(pump.phase(rows[0]),'extreme')
        self.assertAlmostEqual(rows[0]['day'],1661.68)

    def test_not_normal_execution_filter(self):
        import atlas_live
        active,_=atlas_live.select_contracts([dict(META,name=SYM)],NOW)
        self.assertNotIn(SYM,active)

    def test_stock_and_nontrading_excluded(self):
        contracts={'XUNCE_USDT':META,'STOCK_USDT':dict(META,contract_type='stocks'),
                   SYM:dict(META,status='delisting')}
        self.assertFalse(pump.candidates(contracts,{s:TICK for s in contracts}))

    def test_large_rise_not_short_confirmation(self):
        rows=reversal_fixture()
        self.assertIsNone(pump.reversal(rows[:-2],5,NOW,4))
        rows[-1].update(o=1.93,h=2.3,l=1.8,c=2.2)
        self.assertIsNone(pump.reversal(rows,5,NOW,4))

    def test_closed_break_and_failed_retest(self):
        rows=reversal_fixture()
        signal=pump.reversal(rows,5,NOW,4)
        self.assertIsNotNone(signal)
        self.assertEqual(signal['level'],2.0)
        self.assertEqual(signal['retest_t'],END)
        self.assertIsNone(pump.reversal(rows,5,NOW+300,4))
        self.assertIsNone(pump.reversal(rows[:6]+rows[7:],5,NOW,4))

    def test_separate_stage_receipt_and_dedup(self):
        with tempfile.TemporaryDirectory() as tmp:
            box=Outbox(Path(tmp)/'test.db')
            pump.init(box)
            x=pump.candidates({SYM:META},{SYM:TICK})[0]
            sent=[]
            def send(text):
                sent.append(text)
                return {'message_id':len(sent)}
            with self.assertRaises(RuntimeError):
                pump.send_stage(box,x,'extreme',lambda t:None,NOW)
            self.assertTrue(pump.send_stage(box,x,'extreme',send,NOW))
            self.assertFalse(pump.send_stage(box,x,'extreme',send,NOW+5))
            signal=pump.reversal(reversal_fixture(),5,NOW,4)
            self.assertTrue(pump.send_stage(box,x,'short_retest',send,NOW+5,signal))
            self.assertEqual(len(sent),2)
            self.assertIn('ÖN PİYASA',sent[0])
            self.assertIn('KIRILIM + RETEST',sent[1])

    def test_small_move_not_alert(self):
        x=dict(day=2.9,span=12,jump=3,pre=False)
        self.assertIsNone(pump.phase(x))
