import unittest
from unittest.mock import patch
import atlas_research_alerts as alerts
import atlas_visual as visual

class PumpMilestonesTest(unittest.TestCase):
    def test_large_moves_are_not_rejected_above_30_percent(self):
        now=200000
        pool={s+'_USDT':{'future':dict(day=day,last=1.2,volume=500000,spread=8)}
              for s,day in [('MAGMA',120),('HOME',105),('FRUX',22),('OTHER',4)]}
        events=alerts.pump_milestones(pool,now-5,now,set(pool),{})
        self.assertEqual([(s,l) for l,_,s,_ in events],
                         [('MAGMA_USDT',100),('HOME_USDT',100),('FRUX_USDT',20)])
        self.assertTrue(all('emri değildir' in text for _,_,_,text in events))
        history={'MAGMA_USDT':dict(t=now-60,level=100)}
        self.assertNotIn('MAGMA_USDT',[e[2] for e in alerts.pump_milestones(pool,now-5,now,set(pool),history)])
        self.assertEqual(alerts.pump_milestones(pool,now-46,now,set(pool),{}),[])
        self.assertEqual(alerts.pump_milestones(pool,now,now,set(),{}),[])
        self.assertEqual([e[2] for e in alerts.pump_milestones(pool,now,now,{'FRUX_USDT'}, {})],['FRUX_USDT'])

class TextFirstTest(unittest.TestCase):
    def test_chart_failure_does_not_retry_or_erase_text(self):
        calls=[]
        def api(token,method,**kwargs):
            calls.append(method)
            if method=='sendPhoto':raise RuntimeError('mock media failure')
            self.assertFalse(kwargs['disable_notification'])
            return {'message_id':12}
        with patch.object(visual,'picture',return_value=b'chart'):
            result=visual.deliver(api,'mock','1','text',{},[])
        self.assertEqual(calls,['sendMessage','sendPhoto'])
        self.assertEqual(result['message_id'],12)
        self.assertTrue(result['atlas_chart_failed'])

if __name__=='__main__':unittest.main()
