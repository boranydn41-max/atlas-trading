import unittest
from atlas_dispatch import research_delivery_state
from atlas_research_alerts import early_band
from atlas_agent import research_candidates
from unittest.mock import patch

class PrefetchReceiptTests(unittest.TestCase):
    def test_research_prefetch_does_not_change_alert_band(self):
        now=100000
        def market(day):
            return {'future':dict(day=day,last=1.0,volume=2000000,spread=10,move=.7,growth=.002,observed=True)}
        pool={'BANK_USDT':market(8),'MAGMA_USDT':market(20),'LATE_USDT':market(50)}
        active=set(pool)
        self.assertEqual([z['symbol'] for z in early_band(pool,now,now,active)],['MAGMA_USDT'])
        self.assertEqual([z['symbol'] for z in early_band(pool,now,now,active,minimum=0,maximum=10)],['BANK_USDT'])
        with patch('atlas_radar.universe',(now,pool)),patch('atlas_radar.contract_index',(now,active)),patch('atlas_cohort.active',return_value=[]):
            found=research_candidates(now)
        self.assertEqual([z['symbol'] for z in found],['MAGMA_USDT','BANK_USDT'])
        self.assertTrue(found[-1]['prefetch'])
    def test_pending_is_not_delivered(self):
        now=100000
        state={'agentDelivered':{'BANK_USDT':now},'pending':{'research/agent/BANK_USDT/1':{}},
            'sent':{'research/agent/llm/MAGMA_USDT/2':now-20,'research/agent/SKYAI_USDT/3':now-4000,
                    'research/agent/llm/major/BTC_USDT/4':now-10}}
        sent,pending=research_delivery_state(state,now)
        self.assertEqual(sent,{'MAGMA_USDT':now-20})
        self.assertEqual(pending,{'BANK_USDT'})
        state['pending'].clear()
        self.assertNotIn('BANK_USDT',research_delivery_state(state,now)[0])
        state['sent']['research/agent/BANK_USDT/1']=now
        self.assertIn('BANK_USDT',research_delivery_state(state,now)[0])
if __name__=='__main__':unittest.main()
