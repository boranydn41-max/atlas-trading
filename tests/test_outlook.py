import unittest
from unittest.mock import patch
import atlas_outlook as view
import atlas_major
import atlas_dispatch
import atlas_event_watch as watch
import atlas_social

NOW=1800000050


def snapshot():
    f=dict(t=NOW-50,trend=-1,bos=-1,choch=-1,c=95,open=101,support=100,
           resistance=110,atr=2,adx=35,rsi=25,rv=3,fvg=[(-1,97,99)],
           bb=[95,105],bandState=dict(width=10,squeeze=True,expanding=False))
    return dict(GateREST={'BTC_USDT'+str(n):f.copy() for n in view.LABEL})


class OutlookTests(unittest.TestCase):
    def test_merge(self):
        events=list(atlas_major.observations(snapshot(),NOW))
        self.assertEqual(len(events),1)
        for word in ('CHoCH↓','FVG↓','sıkışma','RSI uç','4 saat','1 saat','15 dk','geri alınırsa'):
            self.assertIn(word,events[0][1])

    def test_stale(self):
        d=snapshot()
        d['GateREST']['BTC_USDT240']['t']-=14400
        self.assertFalse(list(atlas_major.observations(d,NOW)))
        self.assertIn('güncel veri bekleniyor',atlas_dispatch.answer('/detay','BTC',d,NOW))

    def test_squeeze(self):
        rows=[dict(t=i*900,bb=(95,105)) for i in range(61)]
        self.assertFalse(view.bands(rows,15)['squeeze'])
        rows[-1]['bb']=(99,101)
        self.assertTrue(view.bands(rows,15)['squeeze'])
        del rows[3]
        self.assertFalse(view.bands(rows,15))

    def test_social(self):
        sample=dict(t=NOW,rising=True,current=9,previous=3)
        with patch.dict(atlas_social.samples,{('CETUS_USDT','X'):sample},clear=True):
            self.assertIn('3→9',watch.social_evidence('CETUS_USDT',NOW))
            self.assertFalse(watch.social_evidence('CETUS_USDT',NOW+600))
            self.assertFalse(watch.social_evidence('FHE_USDT',NOW))

    def test_status(self):
        d=dict(status=dict(social=dict(utc=NOW,sources={'X':'no credential','Reddit':'sampled'})))
        text=atlas_dispatch.answer('/kaynak','',d,NOW)
        self.assertIn('anahtar yok',text)
        self.assertIn('örnek alındı',text)

    def test_new_hashtags_unique_authors(self):
        posts=[(NOW-10,'u'+str(i),f'#CETUS Cetus Protocol liquidity update for pools {i}') for i in range(6)]
        self.assertTrue(atlas_social.measure(posts,'CETUS','cetus-protocol',NOW)['rising'])
        self.assertFalse(atlas_social.measure(posts[:1]*10,'CETUS','cetus-protocol',NOW)['rising'])

    def test_named_project(self):
        import atlas_catalyst as cat
        item=dict(source='CoinDesk',url='https://www.coindesk.com/test',published=NOW,
                  title='Cetus Protocol partners with Acme')
        result=cat.classify(item,{'CETUS_USDT':{'future':True}},{'CETUS':'cetus-protocol'},NOW)
        self.assertEqual(result[0]['symbol'],'CETUS_USDT')
