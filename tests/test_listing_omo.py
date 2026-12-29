import unittest, tempfile
from pathlib import Path
from datetime import datetime, timezone
import atlas_listing_radar as radar
import atlas_omo_watch as omo

NOW=int(datetime(2026,12,29,8,0,tzinfo=timezone.utc).timestamp())

def upbit(**kw):
    row=dict(type='announcement',category='trade',event_type='CREATED',uuid='123',
             title='마그마(MAGMA) 신규 거래 지원 안내 (BTC, USDT 마켓)',
             url='https://www.upbit.com/service_center/notice?id=123',
             first_listed_at='2026-12-29T17:00:00+09:00',listed_at='2026-12-29T17:00:00+09:00',
             body='거래지원 개시 시점 : 12월 29일 19시 00분 예정')
    row.update(kw);return row

class RadarTests(unittest.TestCase):
    def test_listing_and_clock(self):
        e=radar.normalize('Upbit',upbit(),NOW)
        self.assertEqual(e['symbols'],['MAGMA'])
        self.assertIn('13:00 TSİ',radar.message(e))
    def test_ambiguous_opening(self):
        e=radar.normalize('Upbit',upbit(body='거래지원 개시 시점 : 12월 29일 19시 예정\n거래지원 시작 : 12월 29일 20시 예정'),NOW)
        self.assertIsNone(e['opening'])
    def test_unknown_opening(self):
        self.assertIsNone(radar.normalize('Upbit',upbit(body='거래지원 개시 시점 : 추후 공지'),NOW)['opening'])
    def test_untrusted_and_stale(self):
        self.assertIsNone(radar.normalize('Upbit',upbit(url='https://upbit.com.evil.test/service_center/notice'),NOW))
        self.assertIsNone(radar.normalize('Upbit',upbit(),NOW+901))
    def test_delist(self):
        e=radar.normalize('Upbit',upbit(title='마그마(MAGMA) 거래지원 종료 안내'),NOW)
        self.assertEqual(e['kind'],'delist')
        self.assertIsNone(e['opening'])
    def test_bithumb(self):
        r=dict(title='마그마(MAGMA) 원화 마켓 추가',categories=['마켓추가'],
               pc_url='https://feed.bithumb.com/notice/123',published_at='2026-12-29T17:00:00+09:00')
        self.assertEqual(radar.normalize('Bithumb',r,NOW)['symbols'],['MAGMA'])
    def test_bybit(self):
        r=dict(title='New Listing: Magma (MAGMA)',type={'key':'new_crypto'},
               url='https://announcements.bybit.com/en-US/article/listing-magma/',publishTime=NOW*1000)
        self.assertEqual(radar.normalize('Bybit',r,NOW)['kind'],'listing')
    def test_okx(self):
        r=dict(title='OKX to list Magma (MAGMA)',annType='announcements-new-listings',
               url='https://www.okx.com/help/list-magma',pTime=str(NOW*1000))
        self.assertEqual(radar.normalize('OKX',r,NOW)['kind'],'listing')
    def test_outbox_and_revised_reminders(self):
        with tempfile.TemporaryDirectory() as d:
            box=radar.Outbox(Path(d)/'a.sqlite')
            e=radar.normalize('Upbit',upbit(),NOW)
            self.assertTrue(box.put(e));self.assertFalse(box.put(e))
            key,_=box.pending(NOW)[0];box.ack(key)
            self.assertEqual(box.pending(NOW),[])
            self.assertEqual(len(box.due(NOW+3600)),1)
            update=radar.normalize('Upbit',upbit(event_type='UPDATED',listed_at='2026-12-29T17:02:00+09:00',body='거래지원 개시 시점 : 12월 29일 22시 예정'),NOW+120)
            self.assertTrue(box.put(update));self.assertEqual(box.due(NOW+3600),[])
            due=box.due(NOW+4*3600)
            self.assertEqual(len(due),1);box.ack_reminder(due[0][0],NOW+4*3600)
            self.assertEqual(box.due(NOW+4*3600),[])
    def test_gate_futures_filter(self):
        active=(NOW,{'MAGMA_USDT','BTC_USDT'})
        event=radar.normalize('Upbit',upbit(title='마그마(MAGMA) 및 에이씨엑스(ACX) 신규 거래 지원 안내'),NOW)
        filtered=radar.filter_event(event,NOW,active)
        self.assertEqual(filtered['symbols'],['MAGMA'])
        self.assertEqual(filtered['gate_contracts'],['MAGMA_USDT'])
        self.assertIn('Gate aktif USDT futures: MAGMA_USDT',radar.message(filtered))
        self.assertIsNone(radar.filter_event(event,NOW+120,active))
        self.assertEqual(radar.active_matches(['ACX'],NOW,active),[])
        self.assertEqual(radar.active_matches(['BTC'],NOW,active),['BTC_USDT'])
    def test_gate_delist_explicit_symbols(self):
        row=dict(title='Gate Will Delist ACX and MAGMA',url='https://www.gate.com/announcements/article/123',release='2026-12-29T08:00:00Z')
        event=radar.normalize('Gate',row,NOW)
        self.assertEqual(event['kind'],'delist')
        self.assertEqual(event['symbols'],['ACX','MAGMA'])
        self.assertEqual(radar.filter_event(event,NOW,(NOW,{'MAGMA_USDT'}))['symbols'],['MAGMA'])
        self.assertIsNone(radar.normalize('Gate',row,NOW+901))
    def test_omo(self):
        now=int(datetime(2026,12,29,14,10,tzinfo=timezone.utc).timestamp())
        rest={'XAU_USDT15':dict(t=now-600,bos=1,resistance=100.,c=100.8,atr=1.),
              'XAU_USDT60':dict(t=now-600,ema=[101.,99.],warm=60),
              'XAU_USDT5':dict(t=now,candles=[(now-300,100.1,101.,99.9,100.8,10.)])}
        p=omo.watch(rest,'XAU',now)
        self.assertEqual(p['stage'],'retest');self.assertEqual(p['risk'],5)
        rest['XAU_USDT60']['ema']=[99.,101.]
        self.assertIsNone(omo.watch(rest,'XAU',now))

if __name__=='__main__':unittest.main()
