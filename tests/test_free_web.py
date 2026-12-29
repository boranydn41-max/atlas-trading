import os,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
import atlas_tavily as t
import atlas_gemini as g
import atlas_agent as a

class FreeWebTests(unittest.TestCase):
    def test_public_search_queries(self):
        self.assertIsNone(t.query_for('BANK_USDT',{},'auto'))
        self.assertIn('Lorenzo Protocol',t.query_for('BANK_USDT',{'id':'lorenzo-protocol','profile':{'name':'Lorenzo Protocol'}},'auto'))
        self.assertIn('gold XAUUSD',t.query_for('XAU_USDT',{}))
        self.assertIsNone(t.query_for('https://private.example',{}))
    def test_safe_sources_and_x(self):
        item=dict(title='Project update',content='Public excerpt',url='https://x.com/project/status/123',published_date='2026-12-29')
        out=t.parse({'results':[item,item,dict(item,url='javascript:bad')]})
        self.assertEqual(len(out),1)
        self.assertTrue(out[0]['indexed_social'])
        self.assertEqual(out[0]['publication_date'],'2026-12-29')
    def test_rolling_budget_and_pacing(self):
        with tempfile.TemporaryDirectory() as tmp,patch.object(t,'LEDGER',Path(tmp)/'budget.json'):
            now=100000
            for n in range(3):self.assertTrue(t.reserve(now+n,'auto')[0])
            self.assertFalse(t.reserve(now+3,'auto')[0])
            self.assertTrue(t.reserve(now+3,'chat')[0])
            self.assertTrue(t.reserve(now+3603,'auto')[0])
    def test_identity_bound_search(self):
        ctx=dict(id='magma-finance',web=dict(identity='magma-finance',ok=True,t=100000,items=[]))
        self.assertTrue(a.verified_search(ctx,100010))
        self.assertFalse(a.verified_search(ctx,101000))
        self.assertFalse(a.verified_search(dict(ctx,id='other'),100010))
    def test_provider_selection(self):
        with patch.dict(os.environ,{'ATLAS_GEMINI_ENABLED':'1','GROQ_API_KEY':'fixture','GEMINI_API_KEY':'fixture'},clear=True),patch.object(g,'provider_health',{}):
            self.assertEqual(g.mode(),'enabled')
            self.assertTrue(g.provider().startswith('Groq'))
            with patch.object(g,'groq_request',return_value='answer'):
                self.assertEqual(g.request('question',[],{}),'answer')
            with patch.object(g,'groq_request',side_effect=ValueError('fixture')):
                with self.assertRaises(ValueError):g.request('question',[],{})
            self.assertEqual(g.provider(),'Gemini')
            with patch.object(g,'gemini_request',return_value='fallback'):
                self.assertEqual(g.request('question',[],{}),'fallback')
    def test_actual_urls_appended(self):
        public={'markets':[{'web_search':{'items':[{'url':'https://example.com/source'}]}}]}
        with patch.object(g,'mode',return_value='enabled'),patch.object(g,'reserve',return_value=(True,1)),patch.object(g,'context_for',return_value=(['BANK'],public)),patch.object(g,'request',return_value='Research'):
            text,_,_=g.answer('BANK?',[],[],100000,{})
        self.assertIn('https://example.com/source',text)
if __name__=='__main__':unittest.main()
