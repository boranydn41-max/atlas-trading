import json,os,tempfile,unittest,queue
from pathlib import Path
from unittest.mock import patch
import atlas_gemini as g
import atlas_dispatch as d

class GeminiTests(unittest.TestCase):
    def test_mode_and_private_chat(self):
        m=dict(text="BANK neden yükseliyor? Peki MAGMA?",date=1000,chat=dict(id=123,type='private'),**{'from':dict(id=123)})
        with patch.dict(os.environ,{},clear=True):
            self.assertEqual(g.mode(),'disabled')
            self.assertIsNone(d.command(m,'123',1000))
            os.environ.update(ATLAS_GEMINI_ENABLED='1',GEMINI_API_KEY='fixture')
            self.assertEqual(d.command(m,'123',1000),('/sohbet',m['text']))
            self.assertIsNone(d.command(m,'124',1000))
            self.assertIsNone(d.command(dict(m,chat=dict(id=123,type='group')),'123',1000))
            self.assertEqual(d.command(dict(m,text='/analiz BANK'),'123',1000),('/analiz','BANK'))
            self.assertEqual(d.command(dict(m,text='/sohbet BANK neden yükseliyor?'),'123',1000),('/sohbet','BANK neden yükseliyor?'))
    def test_exact_asset_and_followup(self):
        self.assertEqual(g.symbols("BANK ve MAGMA/USDT ne durumda?",{'BANK','MAGMA','BTC'}),['BANK','MAGMA'])
        self.assertEqual(g.symbols("Peki neden?",{'BANK','BTC'},['BANK']),['BANK'])
        self.assertEqual(g.symbols("altın ve gümüş",{'XAU','XAG'}),['XAU','XAG'])
    def test_model_response_and_thought_filter(self):
        sample=dict(candidates=[dict(finishReason='STOP',content=dict(parts=[dict(text='internal',thought=True),dict(text='Araştırma sonucu')]))])
        self.assertEqual(g.parse(sample),'Araştırma sonucu')
        sample['candidates'][0]['finishReason']='MAX_TOKENS'
        with self.assertRaises(ValueError):g.parse(sample)
    def test_shared_budget(self):
        with tempfile.TemporaryDirectory() as t,patch.object(g,'LEDGER',Path(t)/'ledger.json'),patch.dict(os.environ,{'ATLAS_GEMINI_DAILY_REQUESTS':'4'}):
            now=100000
            self.assertEqual(g.reserve(now,'auto'),(True,1))
            self.assertEqual(g.reserve(now+10,'auto'),(True,2))
            self.assertEqual(g.reserve(now+20,'auto'),(False,2))
            self.assertEqual(g.reserve(now+20),(True,3))
            self.assertEqual(g.reserve(now+21),(False,3))
            self.assertEqual(g.reserve(now+30),(True,4))
            self.assertEqual(g.reserve(now+40),(False,4))
    def test_chat_history_bounded(self):
        h=[dict(role='user',text=str(i)) for i in range(20)]
        self.assertEqual(len(g.history_turns(h)),8)
        with patch.object(g,'mode',return_value='enabled'),patch.object(g,'reserve',return_value=(True,1)),patch.object(g,'context_for',return_value=(['BANK'],{'markets':[]})),patch.object(g,'request',return_value='Yanıt'):
            text,selected,memory=g.answer('Peki?',h,['BANK'],100000,{})
        self.assertEqual(text,'Yanıt')
        self.assertEqual(selected,['BANK'])
        self.assertEqual(len(memory),8)
    def test_auto_dedup(self):
        with patch.object(g,'auto_enabled',return_value=True),patch.object(g,'auto_pending',set()),patch.object(g,'auto_attempts',{}):
            q=queue.Queue(2)
            self.assertTrue(g.auto_offer(q,'BANK_USDT',1,{},100000))
            self.assertFalse(g.auto_offer(q,'BANK_USDT',1,{},100001))
            self.assertTrue(g.auto_waiting('BANK_USDT',100040))
            self.assertFalse(g.auto_waiting('BANK_USDT',100046))

if __name__=='__main__':unittest.main()
