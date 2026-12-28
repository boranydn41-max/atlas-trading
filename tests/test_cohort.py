import unittest
from atlas_cohort import update,TRACK_SECONDS,RETENTION
from atlas_agent import gate_reason

class CohortTests(unittest.TestCase):
    def test_detect_early_and_keep_after_exit(self):
        now=100000
        state={}
        sym='MAGMA_USDT'
        active={sym,'LATE_USDT'}
        band=[dict(symbol=sym,day=19,price=1.0,liquid=True,acceleration=True)]
        self.assertTrue(update(state,band,{},now,now,active))
        self.assertEqual(state[sym]['firstDay'],19)
        pool={sym:{'future':dict(day=120,last=2)},'LATE_USDT':{'future':dict(day=300,last=3)}}
        self.assertTrue(update(state,[],pool,now+20,now+20,active))
        self.assertEqual(state[sym]['firstDay'],19)
        self.assertEqual(state[sym]['peakDay'],120)
        self.assertEqual(state[sym]['leftBand'],now+20)
        self.assertNotIn('LATE_USDT',state)
        self.assertFalse(update(state,[],pool,now-1,now+21,active))
        update(state,[],pool,now+RETENTION,now+RETENTION,active)
        self.assertEqual(state,{})
    def test_stale_discovery_rejected(self):
        self.assertFalse(update({},[],{},100,200,set()))
    def test_explain_missing_data(self):
        z=dict(symbol='MAGMA_USDT',day=20,liquid=True)
        self.assertEqual(gate_reason(None,z,100000,{}),'deep_data_missing_or_stale')
        self.assertEqual(gate_reason(None,dict(z,day=100),100000,{}),'early_band_exited')
        self.assertEqual(gate_reason(None,dict(z,liquid=False),100000,{}),'liquidity_or_spread')

if __name__=='__main__':unittest.main()
