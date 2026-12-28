import json,os,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
import atlas_llm as m

class LLMTests(unittest.TestCase):
    def fixture(self):
        raw='YAYINLA\nProje <test> duyurusu araştırıldı.'
        return dict(status='completed',output=[
            dict(type='web_search_call',status='completed'),
            dict(type='message',role='assistant',content=[dict(type='output_text',text=raw,annotations=[
                dict(type='url_citation',url='https://example.com/project',title='Project <official>',end_index=len(raw))
            ])])])
    def test_explicit_enable_and_secret(self):
        with patch.dict(os.environ,{},clear=True):
            self.assertEqual(m.mode(),'disabled')
            self.assertFalse(m.offer(dict(symbol='TEST_USDT',kind='early'),100000))
            os.environ['ATLAS_LLM_ENABLED']='1'
            self.assertEqual(m.mode(),'missing_key')
            os.environ['OPENAI_API_KEY']='test-secret'
            self.assertEqual(m.mode(),'enabled')
    def test_real_search_and_citations_required(self):
        data=self.fixture()
        result=m.parse(data)
        self.assertEqual(result['searches'],1)
        self.assertIn('&lt;test&gt;',m.cited_html(result))
        self.assertIn('href="https://example.com/project"',m.cited_html(result))
        data['output'].pop(0)
        self.assertIsNone(m.parse(data))
        data=self.fixture()
        data['output'][1]['content'][0]['annotations']=[]
        self.assertIsNone(m.parse(data))
        data=self.fixture()
        data['output'][1]['content'][0]['text']='ELE\nRisk.'
        self.assertIsNone(m.parse(data))
    def test_public_allowlist_and_freshness(self):
        now=100000
        market=dict(day=18,price=2,liquid=True,volume=2000000,private='no')
        frames={'5m':dict(t=now-60,rv=2,rsi=58,secret='x'),'15m':dict(t=now-60,rsi=55,adx=30),'1h':dict(t=now-4000,rsi=80)}
        flow=dict(cvd=50,flowTime=now-1,spotDelta=10,spotTime=now-10,oi=.02,oiTime=now-700)
        p=m.packet('TEST_USDT',now,frames,flow,dict(id='test-coin',token='not included'),market)
        self.assertNotIn('secret',json.dumps(p))
        self.assertNotIn('private',json.dumps(p))
        self.assertNotIn('1h',p['frames'])
        self.assertNotIn('oi',p['flow'])
        self.assertTrue(m.early_ready(p,market))
        self.assertFalse(m.early_ready(p,dict(market,day=100)))
    def test_persistent_call_limit(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(m,'LEDGER',Path(tmp)/'budget.json'),patch.dict(os.environ,{'ATLAS_LLM_DAILY_REQUESTS':'2'}):
            self.assertEqual(m.reserve(100000,'A'),(True,1))
            self.assertEqual(m.reserve(100010,'B'),(False,1))
            self.assertEqual(m.reserve(100061,'A'),(False,1))
            self.assertEqual(m.reserve(100061,'B'),(True,2))
            self.assertEqual(m.reserve(100122,'C'),(False,2))
            self.assertEqual(m.reserve(186500,'C'),(True,1))
    def test_unsafe_links_blocked(self):
        self.assertFalse(m.safeurl('javascript:alert(1)'))
        self.assertFalse(m.safeurl('https://user:pass@example.com'))
        self.assertFalse(m.safeurl('https://example.com/\n'))
if __name__=='__main__':unittest.main()
