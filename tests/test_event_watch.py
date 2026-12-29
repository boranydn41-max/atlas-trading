import tempfile
import unittest
from pathlib import Path

import atlas_event_watch as watch
import atlas_listing_radar as listings
import atlas_catalyst as cat

NOW = 1800000000
SYM = 'MAGMA_USDT'


def candles():
    volumes = [100]*6 + [110,140,170,200,240,290]
    return [dict(t=NOW-3600+i*60,v=volumes[i//5],o=100,c=103) for i in range(60)]


class EventTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.box = listings.Outbox(Path(folder.name)/'test.db')
        with self.box.db() as db:
            db.execute('CREATE TABLE movement(symbol TEXT PRIMARY KEY, ts INTEGER)')

    def listing(self, title):
        return listings.normalize('Binance', dict(title=title, code='a'*32, releaseDate=(NOW-90)*1000), NOW)

    def test_binance(self):
        e = self.listing('Binance Futures Will Launch MAGMAUSDT Perpetual Contract')
        self.assertEqual(e['symbols'], ['MAGMA'])
        self.assertFalse(self.listing('Binance Will Delist Magma (MAGMA)'))
        self.box.put(self.listing('Binance Will List Magma (MAGMA)'))
        self.assertFalse(watch.targets(self.box, {}, NOW, set()))
        self.assertIn(SYM, watch.targets(self.box, {}, NOW, {SYM}))
        self.assertFalse(watch.targets(self.box, {}, NOW+watch.WINDOW, {SYM}))

    def test_partnership(self):
        item = dict(title='MAGMA partners with Acme', source='CoinDesk',
                    url='https://www.coindesk.com/example', published=NOW-90)
        events = cat.classify(item, {SYM:{'future':True}}, {'MAGMA':'magma'}, NOW)
        self.assertIn(SYM, watch.targets(self.box, dict(enumerate(events)), NOW, {SYM}))
        self.assertFalse(cat.classify(item, {SYM:{'future':True}}, {'MAGMA':'other'}, NOW))

    def test_independent_and_deduplicated(self):
        sent = []
        targets = dict.fromkeys(['GRASS_USDT', SYM], (NOW-90, 'Binance', 'example'))
        for _ in range(2):
            watch.scan(self.box, targets, lambda s:candles(), sent.append, NOW)
        self.assertEqual(len(sent), 2)
        self.assertIn(SYM, sent[1])

    def test_retry(self):
        sent = []
        targets = {SYM:(NOW-90,'test','url')}
        def fail(text):
            raise TimeoutError()
        for send in [fail, sent.append]:
            watch.scan(self.box, targets, lambda s:candles(), send, NOW)
        self.assertEqual(len(sent), 1)

    def test_data(self):
        self.assertAlmostEqual(watch.detect(candles(), NOW)[2],3)
        self.assertFalse(watch.detect(candles(), NOW+60))
        self.assertFalse(watch.detect(candles()[:59], NOW))
        self.assertFalse(watch.detect(candles(), NOW, NOW+1))
        for key,value in [('c',95),('v',float('nan')),('v',80000)]:
            rows=candles()
            rows[-1][key]=value
            self.assertFalse(watch.detect(rows,NOW))
        rows=candles()
        for r in rows[30:]:r['v']=500
        self.assertFalse(watch.detect(rows,NOW))

    def test_without_news(self):
        sent=[]
        watch.scan(self.box,{SYM:(0,'','')},lambda s:candles(),sent.append,NOW)
        self.assertFalse(sent)
        self.assertFalse(watch.positive(dict(source='CoinDesk',title='Magma ends partnership')))

    def test_cetus_edit(self):
        from unittest.mock import patch
        from queue import Queue
        from threading import Event
        jobs, stop, sent = Queue(), Event(), []
        def send(text):
            sent.append(text)
            return {'message_id': 42}
        def edit(mid, text):
            stop.set()
            self.assertEqual(mid,42)
            sent.append(text)
        with patch('atlas_event_watch.social_evidence',return_value='X 4→11'):
            watch.scan(self.box, {'CETUS_USDT':(0,'','')}, lambda s:candles(),send,NOW,jobs)
        self.assertEqual(jobs.qsize(),1)
        with patch('atlas_agent.context',return_value={'id':'cetus-protocol'}), patch('atlas_agent.search_media',return_value=[dict(title='Cetus Protocol update',url='https://example.org/news')]) as search:
            watch.enrich(jobs,stop,edit)
            self.assertEqual(search.call_args.args[0],'cetus protocol')
        self.assertIn('CETUS_USDT',sent[1])
        self.assertIn('https://example.org/news',sent[1])

    def test_distinct_states(self):
        from unittest.mock import patch
        with patch('atlas_agent.context',return_value={}),patch('atlas_agent.search_media') as search:
            self.assertIn('kimliği',watch.research(SYM,NOW)[0])
            search.assert_not_called()
        with patch('atlas_agent.context',return_value={'id':'magma'}),patch('atlas_agent.search_media',return_value=[]) as search:
            self.assertIn('bulunamadı',watch.research(SYM,NOW)[0])
            search.side_effect=TimeoutError()
            self.assertIn('tamamlanamadı',watch.research(SYM,NOW)[0])
