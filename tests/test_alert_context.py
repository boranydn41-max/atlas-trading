import tempfile
import unittest
from pathlib import Path
from queue import Queue
from threading import Event
from unittest.mock import patch
import atlas_event_watch as watch
import atlas_brief
import atlas_outlook
import atlas_dispatch
from atlas_listing_radar import Outbox

NOW=1800000006
SYM='LIT_USDT'


class ContextTests(unittest.TestCase):
    def test_news_identity_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            box=Outbox(Path(tmp)/'test.db')
            with patch('atlas_agent.context',return_value={}), patch('atlas_discovery.candidate_news',return_value=[]), patch('atlas_catalyst.context',return_value=[]), patch('atlas_tavily.research') as research:
                self.assertIn('kimliği henüz doğrulanamadı',watch.rapid_context(SYM,box,NOW))
                research.assert_not_called()

    def test_official_before_web(self):
        with tempfile.TemporaryDirectory() as tmp:
            box=Outbox(Path(tmp)/'test.db')
            e=dict(source='Gate',title='LIT listing',url='https://www.gate.com/announcements/test',published=NOW-90)
            with patch('atlas_discovery.candidate_news',return_value=[e]),patch('atlas_catalyst.context',return_value=[]),patch('atlas_tavily.research') as search:
                text=watch.rapid_context(SYM,box,NOW)
                self.assertIn(e['url'],text)
                self.assertIn('nedensellik teyitsiz',text)
                search.assert_not_called()

    def test_followup_survives_news_error(self):
        jobs, stop, received=Queue(),Event(),[]
        jobs.put((SYM,42,'first'))
        def deliver(mid,text):
            received.append((mid,text))
            stop.set()
        with patch('atlas_event_watch.rapid_technical',return_value='15 dk RSI 62 · D 2 / R 3'), patch('atlas_event_watch.rapid_context',side_effect=TimeoutError):
            watch.rapid_enrich(jobs,stop,deliver,None)
        self.assertEqual(received[0][0],42)
        for item in ('LIT_USDT','15 dk RSI 62','tamamlanamadı','İşlem sinyali değildir'):
            self.assertIn(item,received[0][1])

    def test_outlook_missing_reason(self):
        d={'status':{'XAU_USDT15':'HTTP 429'}}
        self.assertIn('HTTP 429',atlas_outlook.report('XAU',d,NOW))

    def test_outlook_waits_for_new_candles(self):
        hour=NOW//3600*3600
        self.assertFalse(atlas_brief.brief_ready(hour+10,{}))
        self.assertFalse(atlas_brief.brief_ready(hour+180,{}))
        self.assertTrue(atlas_brief.brief_ready(hour+420,{}))
        self.assertFalse(atlas_brief.brief_ready(hour+600,{}))
        with patch('atlas_outlook.complete',return_value=True):
            self.assertTrue(atlas_brief.brief_ready(hour+120,{}))

    def test_group_incident(self):
        history={}
        state={'coverage':{'partial':True,'utc':NOW,'deepUtc':NOW},'flow_spot':{'error':'test'},'flow_future':{'error':'test'}}
        self.assertFalse(list(atlas_dispatch.incident_messages(state,{'ok':1},NOW,NOW,history)))
        state['coverage'].update(utc=NOW+91,deepUtc=NOW+91)
        rows=list(atlas_dispatch.incident_messages(state,{'ok':1},NOW,NOW+91,history))
        self.assertEqual(len(rows),1)
        self.assertIn('spot canlı akış',rows[0][1])
        self.assertIn('vadeli canlı akış',rows[0][1])
