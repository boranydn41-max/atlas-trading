import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import atlas_quality as quality
import atlas_event_watch as watch
from atlas_listing_radar import Outbox
from test_independent_radar import candles, NOW

SYM='MOVR_USDT'
MARKET={'spot':{'last':1},'future':{'volume':1000000,'spread':20}}


class QualityTests(unittest.TestCase):
    def test_asset_type(self):
        self.assertFalse(quality.crypto_contract('XUNCE_USDT',{},spot=True))
        self.assertFalse(quality.crypto_contract('ABC_USDT',{'ABC_USDT':'stocks'},mapped=True))
        self.assertFalse(quality.crypto_contract('UNKNOWN_USDT',{}))
        self.assertTrue(quality.crypto_contract(SYM,{},spot=True))
        self.assertTrue(quality.crypto_contract('MAGMA_USDT',{'MAGMA_USDT':'crypto'}))

    def test_materiality(self):
        self.assertFalse(quality.meaningful((NOW,1,3.58,2.58,31.1),False))
        self.assertFalse(quality.meaningful((NOW,1,.147,-2,4.16),False))
        self.assertTrue(quality.meaningful((NOW,1,2,5.5,3),False))
        self.assertTrue(quality.meaningful((NOW,1,2,2.5,2.1),True))
        self.assertTrue(quality.meaningful((NOW,5,2,20,3),False))
        self.assertFalse(quality.liquid({'volume':1000,'spread':20}))

    def test_aggregate_real_bars_only(self):
        rows=[dict(t=i*300,o=100+i,h=102+i,l=99+i,c=101+i,v=2) for i in range(7)]
        combined=quality.aggregate(rows,5,15,1800)
        self.assertEqual(combined,[dict(t=0,o=100,h=104,l=99,c=103,v=6),
                                   dict(t=900,o=103,h=107,l=102,c=106,v=6)])
        self.assertEqual(len(quality.aggregate(rows[:1]+rows[2:],5,15,1800)),1)
        with self.assertRaises(ValueError):quality.aggregate(rows+[rows[1]],5,15,1800)

    def test_identity_from_exchange(self):
        row=dict(id=SYM,base='MOVR',quote='USDT',base_name='Moonriver',trade_status='tradable')
        with patch('atlas_radar.get',return_value=row):
            self.assertEqual(quality.gate_identity(SYM)['profile']['name'],'Moonriver')
            row['base']='OTHER'
            self.assertEqual(quality.gate_identity(SYM),{})

    def test_fallback_same_market(self):
        with patch('atlas_radar.closed_bars',side_effect=ValueError('gap')),patch('atlas_radar.get',return_value=[] ) as get,patch('atlas_quality.aggregate',return_value=[{}]),patch('atlas_radar.bars',return_value=[{'c':2}]):
            f,source=quality.frame(SYM,15,NOW)
            self.assertEqual(f['c'],2)
            self.assertIn('5m',source)
            self.assertEqual(get.call_args.kwargs['contract'],SYM)

    def test_single_material_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            box=Outbox(Path(tmp)/'test.db')
            with box.db() as db:
                db.execute('CREATE TABLE rapid_movement(symbol TEXT PRIMARY KEY,ts INTEGER)')
            sent=[]
            def send(text):
                sent.append(text)
                return {'message_id':1}
            ctx={'id':'moonriver','profile':{'name':'Moonriver'}}
            with patch('atlas_agent.context',return_value=ctx),patch('atlas_event_watch.rapid_technical',return_value='15 dk teknik'),patch('atlas_event_watch.rapid_context',return_value='Haber kaynağı'),patch('atlas_event_watch.time.time',return_value=NOW):
                watch.selected_scan(box,SYM,lambda s:candles(change=2.9,ratio=15),send,NOW,MARKET,{})
                self.assertEqual(sent,[])
                watch.selected_scan(box,'XUNCE_USDT',lambda s:candles(change=20),send,NOW,MARKET,{})
                self.assertEqual(sent,[])
                for _ in range(2):
                    watch.selected_scan(box,SYM,lambda s:candles(change=20),send,NOW,MARKET,{})
            self.assertEqual(len(sent),1)
            self.assertIn('Moonriver',sent[0])
            self.assertIn('15 dk teknik',sent[0])
            self.assertIn('Haber kaynağı',sent[0])

    def test_context_uses_exchange_identity(self):
        with tempfile.TemporaryDirectory() as tmp:
            box=Outbox(Path(tmp)/'test.db')
            ctx={'id':'gate:'+SYM,'profile':{'name':'Moonriver'},'identityQuality':'Gate spot varlık adı'}
            with patch('atlas_agent.context',return_value={}),patch('atlas_discovery.candidate_news',return_value=[]),patch('atlas_catalyst.context',return_value=[]),patch('atlas_tavily.enabled',return_value=False),patch('atlas_agent.search_media',return_value=[{'title':'Moonriver token announcement','url':'https://example.com/news'}]) as search:
                text=watch.rapid_context(SYM,box,NOW,ctx)
                search.assert_called_once_with('Moonriver',NOW)
                self.assertIn('Moonriver token announcement',text)
                self.assertIn('nedensellik teyitsiz',text)
