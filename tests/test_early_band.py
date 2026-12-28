import unittest
from atlas_research_alerts import early_band, early_events, early_text

class EarlyBandTest(unittest.TestCase):
    def row(self,day,move=.7,growth=.003,observed=True,spread=5):
        return {'future':dict(day=day,last=1.0,volume=2000000,spread=spread,
                              move=move,growth=growth,observed=observed)}

    def test_band_and_acceleration_are_separate(self):
        now=100000
        pool={'MAGMA_USDT':self.row(19.9),'HOME_USDT':self.row(23),
              'FRUX_USDT':self.row(12,move=0,growth=0),
              'LATE_USDT':self.row(300),'FLAT_USDT':self.row(5),
              'STALE_USDT':self.row(20,observed=False),
              'WIDE_USDT':self.row(22,spread=100)}
        candidates=early_band(pool,now-5,now,set(pool))
        self.assertEqual({z['symbol'] for z in candidates},
                         {'MAGMA_USDT','HOME_USDT','FRUX_USDT','STALE_USDT','WIDE_USDT'})
        events=list(early_events(candidates,{},now))
        self.assertEqual({(z['symbol'],level) for z,level in events},{('MAGMA_USDT',10),('HOME_USDT',20)})
        self.assertEqual(early_band(pool,now-46,now,set(pool)),[])
        self.assertEqual(early_band(pool,now,now,set()),[])
        self.assertEqual([z['symbol'] for z in early_band(pool,now,now,{'FRUX_USDT'})],['FRUX_USDT'])

    def test_no_duplicate_alert_for_same_band(self):
        now=100000
        pool={'MAGMA_USDT':self.row(23)}
        candidates=early_band(pool,now,now,set(pool))
        self.assertEqual(list(early_events(candidates,{'MAGMA_USDT':dict(t=now-60,level=20)},now)),[])
        self.assertEqual(list(early_events(candidates,{'MAGMA_USDT':dict(t=now-60,level=10)},now)),[])
        self.assertEqual(len(list(early_events(candidates,{'MAGMA_USDT':dict(t=now-1900,level=10)},now))),1)

    def test_text_has_actual_data_and_no_entry_claim(self):
        now=100000
        pool={'MAGMA_USDT':self.row(20)}
        z=early_band(pool,now,now,set(pool))[0]
        text=early_text(z,now)
        self.assertIn('+%20.00',text)
        self.assertIn('anlık hacim oranı değil',text)
        self.assertIn('Giriş teyidi henüz yok',text)
        self.assertIn('güncel doğrulanmış kimlikle X/Reddit örneği yok',text)

if __name__=='__main__':unittest.main()
