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
    def test_omo(self):
        now=int(datetime(2026,12,29,14,10,tzinfo=timezone.utc).timestamp())
        rest={'XAU_USDT15':dict(t=now-600,bos=1,resistance=100.,c=100.8,atr=1.),
              'XAU_USDT60':dict(t=now-600,ema=[101.,99.],warm=60),
              'XAU_USDT5':dict(t=now,candles=[(now-300,100.1,101.,99.9,100.8,10.)])}
        p=omo.watch(rest,'XAU',now)
        self.assertEqual(p['stage'],'retest');self.assertEqual(p['risk'],5)
        rest['XAU_USDT60']['ema']=[99.,101.]
        self.assertIsNone(omo.watch(rest,'XAU',now))

class AlertDeliveryTests(unittest.TestCase):
    def test_omo_policy(self):
        import ast
        tree=ast.parse(Path('atlas_breakout.py').read_text(encoding='utf-8-sig'))
        fn=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='permitted')
        namespace={}
        exec(compile(ast.Module(body=[fn],type_ignores=[]),'policy','exec'),namespace)
        allow=namespace['permitted']
        self.assertTrue(allow('research/omo/XAU/retest/123/1'))
        self.assertTrue(allow('research/omo/XAU/retest/123/1/tp2'))
        self.assertFalse(allow('research/unapproved/XAU'))
        self.assertFalse(allow('confirmed-break/ALT_USDT/-1/123'))

    def test_health_distinguishes_queue_from_delivery(self):
        import time
        radar.HEALTH.clear()
        try:
            radar.mark_health('Telegram','queue checked')
            self.assertIn('Bu oturumda duyuru teslimatı yok',radar.health_report(time.time()))
            radar.mark_health('Telegram','queue checked',event='test',delivered=time.time())
            self.assertIn('Son teslim:',radar.health_report(time.time()))
        finally:radar.HEALTH.clear()

    def test_omo_reference_followups_require_delivery_and_fresh_quote(self):
        now=int(datetime(2026,12,29,14,10,tzinfo=timezone.utc).timestamp())
        d={'GateREST':{'XAU_USDT15':dict(t=now-600,bos=1,resistance=100.,c=100.8,atr=1.),
                      'XAU_USDT60':dict(t=now-600,ema=[101.,99.],warm=60),
                      'XAU_USDT5':dict(t=now,candles=[(now-300,100.1,101.,99.9,100.8,10.)])}}
        uid,text=next((u,t) for u,t in omo.observations(d,now) if '/retest/' in u)
        self.assertIn('TP3:',text)
        self.assertIn('SL:',text)
        book={}
        self.assertTrue(omo.register(book,uid,d,now))
        plan=book[uid]
        dist=abs(plan['reference']-plan['stop'])
        d['GateWS']={'XAU_USDT':dict(book_ticker=now+2,bid=plan['reference']+2*dist+.001)}
        self.assertEqual(list(omo.followups(book,{},d,now+2)),[])
        self.assertEqual(list(omo.followups(book,{uid:now+3},d,now+3)),[])
        d['GateWS']['XAU_USDT']['book_ticker']=now+4
        result=list(omo.followups(book,{uid:now+3},d,now+4))
        self.assertEqual(result[0][0],uid+'/tp2')
        self.assertEqual(list(omo.followups(book,{uid:now+3},d,now+4)),[])
        d['GateWS']['XAU_USDT']=dict(book_ticker=now+5,bid=plan['target']+.01)
        self.assertEqual(list(omo.followups(book,{uid:now+3},d,now+20)),[])
        d['GateWS']['XAU_USDT']['book_ticker']=now+21
        self.assertEqual(list(omo.followups(book,{uid:now+3},d,now+21))[0][0],uid+'/tp3')
        self.assertNotIn(uid,book)

if __name__=='__main__':unittest.main()
