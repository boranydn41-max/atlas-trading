import unittest
from unittest.mock import patch, Mock
from tempfile import TemporaryDirectory
from pathlib import Path
from PIL import Image

import atlas_feeds as feeds
import atlas_global as news

NOW=2000000000

def story(title,source='BBC',**kwargs):
    url=feeds.FEEDS[source].split('/',3)
    if source=='BBC':url[2]='www.bbc.com'
    return dict(dict(title=title,url='/'.join(url[:3])+'/story',source=source,published=NOW),**kwargs)


class News(unittest.TestCase):
    def test_cuba_fixture_not_a_live_claim(self):
        events={}
        first=story('US airstrikes on Cuba')
        self.assertIsNone(news.ingest(events,first,NOW))
        self.assertIsNone(news.ingest(events,first,NOW))
        second=story('United States launches military attack on Cuba','AA')
        e=news.ingest(events,second,NOW)
        self.assertEqual(e['channel'],'risk')
        self.assertEqual(e['subject'],'ABD–Küba')
        self.assertIsNone(news.ingest(events,second,NOW))
        self.assertEqual(len(events),1)

    def test_fed(self):
        e=news.ingest({},story('Fed unexpectedly raises rates by 50bp','FED'),NOW)
        self.assertEqual(news.impacts(e['channel'])['NASDAQ']['direction'],'-')
        self.assertEqual(news.impacts(e['channel'])['DXY']['direction'],'+')

    def test_energy(self):
        e=news.ingest({},story('Oil supply disrupted at Hormuz','EIA'),NOW)
        self.assertEqual(news.impacts(e['channel'])['BRENT']['direction'],'+')

    def test_hack(self):
        e=news.ingest({},story('Binance confirms exchange hack','Binance'),NOW)
        self.assertEqual(news.impacts(e['channel'])['BTC']['direction'],'-')
        self.assertEqual(news.impacts(e['channel'])['WTI']['direction'],'?')

    def test_false_old_and_spoofed(self):
        for item in [story('US denies airstrikes on Cuba','Pentagon'),
                     story('US airstrikes on Cuba','Pentagon',published=NOW-999),
                     story('US airstrikes on Cuba','Pentagon',occurred=NOW-90000),
                     story('US airstrikes on Cuba','Pentagon',url='https://defense.gov.invalid/x')]:
            self.assertIsNone(news.ingest({},item,NOW))

    def test_observation_windows(self):
        e=dict(published=NOW,occurred=None,base={'BTC':dict(price=100,source='Gate',t=NOW)},
               impact=news.impacts('risk'),observations={})
        for n in news.TIMES:
            now=NOW+n*60
            alert=news.track(e,now,{'BTC':dict(price=98,source='Gate',t=now,bos=-1)})
            self.assertEqual(alert,1 if n==1 else 0)
        self.assertEqual(len(e['observations']),5)
        self.assertFalse(news.reaction(e['base'],{}))
        self.assertFalse(news.reaction(e['base'],{'BTC':dict(source='different')}))

    def test_photo_queue(self):
        e=news.ingest({},story('Fed cuts rates','FED'),NOW)
        e['impact']=news.impacts(e['channel'])
        with TemporaryDirectory() as folder,patch.object(news,'ROOT',Path(folder)):
            news.enqueue(e,0,{},NOW)
            put=Mock()
            news.drain(put,NOW)
            put.assert_called_once()
            uid,text,name=put.call_args.args
            self.assertTrue(uid.startswith('verified-news/'))
            self.assertIn('İşlem sinyali değildir',text)
            self.assertLess(len(text),1024)
            Image.open(Path(folder)/name).verify()

    def test_rss_times(self):
        raw=b'<rss><item><title>Fed hikes rates</title><link>https://www.federalreserve.gov/a</link><pubDate>Sun, 18 Jan 2026 12:00:00 GMT</pubDate><eventTime>2026-01-18T11:58:00Z</eventTime></item></rss>'
        row=feeds.parse('FED',raw)[0]
        self.assertEqual(row['published']-row['occurred'],120)
        with self.assertRaises(ValueError):feeds.parse('BBC',raw)
