import unittest
from unittest.mock import patch
from datetime import datetime
from collections import deque

import atlas_brief as brief
import atlas_dispatch as dispatch
import atlas_feed
import atlas_global
import atlas_breakout

NOW = datetime(2026,12,31,21,0,tzinfo=brief.TR).timestamp()


class BriefTests(unittest.TestCase):
    def test_midnight(self):
        with patch.object(atlas_feed,'calendar',[(NOW+10799,'today'),(NOW+10800,'tomorrow')]), patch.object(atlas_feed,'health',{'BLS':NOW}):
            text = dispatch.answer('/yarin','',{},NOW)
            self.assertIn('01.01',text)
            self.assertIn('tomorrow',text)
            self.assertNotIn('today',text)
            self.assertIn('erişilemiyor',brief.agenda(NOW+4000))

    def test_notes(self):
        event = dict(confirmed=True,published=NOW-900,impact={'BTC':{}},channel='tight',
                     label='Faiz',subject='Fed',sources={'FED':dict(title='release',url='https://www.federalreserve.gov/')})
        with patch.object(brief,'history',deque([(NOW-900,{'BTC':100}),(NOW,{'BTC':98})])),patch.object(atlas_global,'recent',(event,)):
            text = dispatch.answer('/piyasa','',{},NOW)
            self.assertIn('Yayından bu yana BTC -2.00%',text)
            self.assertIn('federalreserve.gov',text)
            self.assertIn('neden göstermez',text)
            self.assertNotIn('Yayından',brief.note(NOW+90)[0])
            event['confirmed']=False
            self.assertNotIn('federalreserve.gov',brief.note(NOW)[0])

    def test_schedule(self):
        keys=[]
        def put(key,text,priority):
            self.assertTrue(atlas_breakout.permitted(key))
            if key not in keys:keys.append(key)
        with patch.object(brief,'history',deque()),patch.object(brief,'last_check',0):
            for t,p in [(NOW,100),(NOW+180,100),(NOW+420,100),(NOW+900,97)]:
                brief.tick(t,{'GateWS':{'BTC_USDT':dict(fresh=True,trades=t,last=p)}},put)
                if t<NOW+420:self.assertNotIn('brief',[k.split('/')[-2] for k in keys])
        self.assertEqual([k.split('/')[-2] for k in keys],['agenda','brief','btc-move'])
