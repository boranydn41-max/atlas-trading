import unittest
from atlas_agent import report
from atlas_breakout import permitted
from atlas_discovery import identity

class AgentTests(unittest.TestCase):
    def test_legacy_routes_blocked(self):
        for key in ('research/SKYAI_USDT/SHORT/1/66','research/tech/BANK_USDT/1','research/observed/BANK_USDT/5m/1/-1','research/early-band/AIOT_USDT/10/1'):
            self.assertFalse(permitted(key),key)
        for key in ('research/agent/AIOT_USDT/1','research/major/BTC_USDT/15/1/-1','research/catalyst/id/news','outcome/id/TP1','cmd/1'):
            self.assertTrue(permitted(key),key)
    def test_source_and_flow_gates(self):
        now=100000
        row=dict(symbol='AIOT_USDT',checked=now-10,frames={'5m':dict(t=now-60,rv=2,rsi=60),'15m':dict(t=now-300,rsi=58,adx=24,trend=1)},micro=dict(flowTime=now-2,cvd=100,spotTime=now-2,spotDelta=50,oiTime=now-2,oi=.02))
        z=dict(symbol='AIOT_USDT',day=16.55,price=.06562,liquid=True)
        ctx=dict(id='test-project',profile=dict(name='Test Project',description='Protocol fixture',categories=['DeFi']),media=dict(t=now-20,ok=True,items=[]))
        self.assertIsNone(report(row,z,now,{}))
        self.assertIsNone(report(row,z,now,dict(id='test-project',profile=ctx['profile'])))
        self.assertIn('GDELT:',report(row,z,now,ctx))
        self.assertIn('Yükselişin nedeni henüz doğrulanmadı',report(row,z,now,ctx))
        self.assertIsNone(report(row,dict(z,day=300),now,ctx))
        row['micro']['cvd']=-100
        self.assertIsNone(report(row,z,now,ctx))
    def test_strong_early_evidence_without_news_access(self):
        now=100000
        row=dict(symbol='BANK_USDT',checked=now-10,frames={'5m':dict(t=now-60,rv=3,rsi=65),'15m':dict(t=now-300,rsi=60,adx=24,trend=1)},micro=dict(flowTime=now-2,cvd=100,samples=35,spotTime=now-2,spotDelta=50))
        z=dict(symbol='BANK_USDT',day=18,price=.1,liquid=True,acceleration=True)
        ctx=dict(id='test-project',profile=dict(name='Test Project',description='Protocol fixture'),media=dict(ok=False,t=now-20))
        result=report(row,z,now,ctx)
        self.assertIn('HABER TEYİTSİZ',result)
        self.assertIn('Haber taraması tamamlanmadı',result)
        self.assertIsNone(report(row,z,now,{}))
        row['frames']['15m']['trend']=-1
        self.assertIsNone(report(row,z,now,ctx))
    def test_sui_identity(self):
        self.assertEqual(identity('sui','0xabc::coin::COIN'),identity('sui','0x'+'abc'.zfill(64)+'::coin::COIN'))
        self.assertIsNone(identity('sui','MAGMA'))
if __name__=='__main__':unittest.main()
