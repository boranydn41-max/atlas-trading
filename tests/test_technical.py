"""Deterministic fixtures only. Do not import into the deployment ledger."""
import io
import math
import sqlite3
import unittest
from contextlib import closing
from unittest.mock import patch, Mock
from PIL import Image
import atlas_breakout as breakout
import atlas_radar as radar
import atlas_technical as tech
import atlas_validation as validation
import atlas_visual as visual
import atlas_research as research
from test_intelligence import setup_row, NOW


def batch(n):
    end=NOW//(n*60)*n*60
    raw=[]
    for i in range(220):
        c=100+.25*math.sin(i*.5)+.001*i
        raw.append(dict(t=end-(220-i)*n*60,o=c-.1,h=c+.3,l=c-.3,c=c,v=100+i%10))
    bars=[]
    series=radar.bars(raw,radar.F,n,NOW,bars)
    radar.layers.enrich(series[-1],bars,series,n)
    return series[-1],bars


class Technical(unittest.TestCase):
    def test_closed_frames(self):
        for n in tech.PERIODS:
            f,bars=batch(n)
            a=f['advanced']
            self.assertTrue(0<=a['rsi21']<=100)
            self.assertTrue(0<=a['stoch']<=100)
            self.assertTrue(0<=a['mfi']<=100)
            self.assertTrue(a['sma200'])
            self.assertEqual(len(a['ichimoku']['cloud']),2)
            self.assertIn('Yaklaşık',a['profile']['method'])
            self.assertLessEqual(a['profile']['val'],a['profile']['poc'])
            self.assertGreaterEqual(a['profile']['vah'],a['profile']['poc'])
            self.assertEqual(bars[-1][0]+n*60,f['t'])

    def test_non_breakout_and_expiry(self):
        row=setup_row()
        fs=row['frames']={k:batch(n)[0] for n,k in tech.PERIODS.items()}
        f=fs['5m']
        f.update(c=100,bos=0,rv=2,vwap=99.9,rsi=52)
        f['advanced'].update(priorClose=99.7,priorVWAP=99.8,avwap=99.8,obvDelta=20)
        fs['1m']['advanced']['priorClose']=99
        fs['1m']['c']=100
        found=tech.evaluate(row,NOW)
        self.assertIn('VWAP Dönüşü',[r['kind'] for r in found])
        self.assertIn('OI',tech.summary(row,found[0]))
        row['setups']=found
        with patch.object(validation,'reports',{}):
            self.assertIsNone(breakout.validated(row,{},NOW))
        with patch.object(validation,'reports',{'VWAP Dönüşü':{'eligible':True}}):
            self.assertEqual(breakout.validated(row,{},NOW)['kind'],'VWAP Dönüşü')
        fs['30m']['t']-=1800
        self.assertFalse(tech.evaluate(row,NOW))

    def test_history_gates_all_models(self):
        with closing(sqlite3.connect(':memory:')) as db:
            validation.init(db)
            self.assertTrue({'PUMP LONG','EARLY PUMP','MOMENTUM LONG','PUMP SHORT'} <= tech.MODELS.keys())
            self.assertFalse(any(v['eligible'] for v in validation.evaluate(db).values()))
            for name,(_,duration) in tech.MODELS.items():
                for i in range(60):
                    t=NOW+i*7200
                    setup=dict(kind=name,minutes=duration,side=1,at=t,plan=dict(
                        entry=100,edge=100.05,sl=99,tp3=103,costBp=15))
                    validation.observe(db,'TEST',t,[],[setup])
                    # First open strictly after the decision. Both levels hit => stop first.
                    bars=[((t//60+1)*60,100,104,98 if i>=48 else 99.5,101,2)]
                    validation.observe(db,'TEST',t+4000,bars,[])
            for name,report in validation.evaluate(db).items():
                self.assertEqual(report['samples'],60,name)
                self.assertEqual(len(report['folds']),3)
                self.assertGreater(report['meanNet'],0)
                self.assertLess(report['folds'][-1]['test'],0)
                self.assertFalse(report['eligible'])

    def test_chart_and_telegram(self):
        f,bars=batch(5)
        chart=research.png(dict(symbol='TEST_USDT',frames={'5m':f},chart=bars,strategy='Bollinger Squeeze'))
        Image.open(io.BytesIO(chart)).verify()
        history={}
        row=setup_row()
        row['frames']['5m']['c']=f['c']
        row['frames']['5m']['overlay']=f['overlay']
        with patch.object(breakout,'validated',return_value=dict(side=1,level=99.5,kind='MOMENTUM LONG')):
            _,text=next(breakout.alerts(history,dict(balance=18.78),[row],NOW))
        api=Mock(return_value={'message_id':123})
        result=visual.deliver(api,None,None,text,next(iter(history.values())),bars)
        self.assertEqual(result['message_id'],123)
        self.assertEqual(api.call_args.args[1],'sendMessage')
        visual.send_chart(api,None,None,dict(chartSignal=next(iter(history.values())),candles=bars,parent=123))
        self.assertEqual(api.call_args.args[1],'sendPhoto')
        self.assertEqual(Image.open(io.BytesIO(api.call_args.kwargs['photo'])).size,(1100,730))

    def test_regime_and_oi(self):
        self.assertIn('short',tech.derivatives({'oi':-.02},.01))
        self.assertIn('yeni',tech.derivatives({'oi':.02},.01))
        self.assertIn('belirsiz',tech.derivatives({},.01))

    def test_formation_confirmation(self):
        bars=[(i,9,10,8,9,1) for i in range(60)]
        for i in range(18):
            bars[-19+i]=(i,9,10,7+i//6,9,1)
        self.assertEqual(tech.patterns(bars,1)['Yükselen üçgen'],'oluşuyor')
        bars[-1]=(60,9,11,9,11,1)
        self.assertEqual(tech.patterns(bars,1)['Yükselen üçgen'],'tamamlandı')
