import unittest
import atlas_major as m

class MajorTests(unittest.TestCase):
    def frames(self,side=1):
        now=100000
        f=dict(t=now-400,bos=side,c=105 if side==1 else 95,
               resistance=100,support=100,atr=2,rv=2,adx=25,
               rsi=57 if side==1 else 43,trend=side)
        low=dict(t=now-100,c=f['c'],trend=side,rsi=f['rsi'],rv=1.4)
        return now,{'15m':f,'5m':low,'1h':dict(t=now-1000,trend=side),
                    '4h':dict(t=now-10000,trend=side)}
    def test_prop_long_and_short(self):
        for side in (-1,1):
            now,frames=self.frames(side)
            self.assertEqual(m.prop_context(frames,now),(side,100))
    def test_5m_alone_never_enough(self):
        now,frames=self.frames()
        frames['15m']['bos']=0
        self.assertIsNone(m.prop_context(frames,now))
    def test_stale_or_conflicting_trend_rejected(self):
        now,frames=self.frames()
        frames['4h']['trend']=-1
        self.assertIsNone(m.prop_context(frames,now))
        now,frames=self.frames()
        frames['5m']['t']=frames['15m']['t']
        self.assertIsNone(m.prop_context(frames,now))
    def test_major_observation_independent_of_entry(self):
        now,frames=self.frames(-1)
        rest={'XRP_USDT15':frames['15m'],'XRP_USDT5':frames['5m'],'XRP_USDT60':frames['1h'],'XRP_USDT240':frames['4h']}
        events=list(m.observations({'GateREST':rest},now))
        self.assertEqual(len(events),1)
        self.assertIn('XRP_USDT/15/',events[0][0])
        self.assertIn('işlem emri değil',events[0][1])
    def test_countertrend_small_break_is_suppressed(self):
        now,frames=self.frames()
        frames['1h']['trend']=-1
        frames['4h']['trend']=-1
        rest={'ETH_USDT15':frames['15m'],'ETH_USDT60':frames['1h'],'ETH_USDT240':frames['4h']}
        self.assertEqual(list(m.observations({'GateREST':rest},now)),[])
        frames['15m'].update(open=100,rv=4,rsi=74)
        events=list(m.observations({'GateREST':rest},now))
        self.assertEqual(len(events),1)
        self.assertIn('dönüş teyitsiz',events[0][1])
        self.assertIn('RSI uç bölgede',events[0][1])
    def test_fx_15m_and_contiguous_only(self):
        t=99000;now=t+100
        rows=[(t-i*900,1.2 if i==0 else 1.1-i*.001,55,'OANDA:EURUSD') for i in range(22)]
        self.assertEqual(m.fx_close_frame(rows,now)['bos'],1)
        rows[1]=(t-1800,1.1,55,'OANDA:EURUSD')
        self.assertIsNone(m.fx_close_frame(rows,now))
if __name__=='__main__':unittest.main()
