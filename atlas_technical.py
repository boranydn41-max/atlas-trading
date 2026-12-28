"""Closed-bar features. Never interpolate missing candles or estimate tick volume."""
from statistics import median

PERIODS = {1:'1m',5:'5m',15:'15m',30:'30m',60:'1h',240:'4h',1440:'1d'}


def profile(rows):
    """Approximate profile: assign candle volume to typical-price bins."""
    lo=min(r[3] for r in rows)
    step=(max(r[2] for r in rows)-lo)/24
    if not step:return {}
    bins=[0.0]*24
    for _,o,h,l,c,v in rows:
        bins[min(23,int(((h+l+c)/3-lo)/step))]+=v
    target=sum(bins)*.70
    if not target:return {}
    left=right=peak=bins.index(max(bins))
    total=bins[peak]
    while total<target:
        if right==23 or (left and bins[left-1]>bins[right+1]):
            left-=1
            total+=bins[left]
        else:
            right+=1
            total+=bins[right]
    return dict(poc=lo+(peak+.5)*step,val=lo+left*step,vah=lo+(right+1)*step,
                method='Yaklaşık · mum hacmi / tipik fiyat')


def patterns(rows,atr):
    """Fit three preceding six-bar envelopes. Require a close outside to complete."""
    high=[r[2] for r in rows]
    low=[r[3] for r in rows]
    close=rows[-1][4]
    result={}
    tol=.35*atr
    def add(name,done):
        result[name]='tamamlandı' if done else 'oluşuyor'
    H=[max(high[i:i+6]) for i in (-19,-13,-7)]
    L=[min(low[i:i+6]) for i in (-19,-13,-7)]
    up=close>H[-1]
    down=close<L[-1]
    dh=H[-1]-H[0]
    dl=L[-1]-L[0]
    def slope(a):
        return int(a[2]>a[1]>a[0])-int(a[2]<a[1]<a[0])
    h,l=slope(H),slope(L)
    if max(H)-min(H)<=tol and l==1 and dl>atr:add('Yükselen üçgen',up)
    if max(L)-min(L)<=tol and h==-1 and dh<-atr:add('Düşen üçgen',down)
    pole=rows[-20][4]-rows[-26][4]
    if h==-1 and l==1 and dl-dh>atr:
        add('Simetrik üçgen',up or down)
        if abs(pole)>4*atr:add('Flama',up if pole>0 else down)
    if h==l and h:
        if dl-dh>tol:add('Yükselen kama' if h>0 else 'Düşen kama',down if h>0 else up)
        if abs(dh-dl)<tol and pole*h<-4*atr:add('Bayrak',up if pole>0 else down)
    for sign,values,names in [(1,high,('Çift tepe','OBO')),(-1,low,('Çift dip','TOBO'))]:
        z=[v*sign for v in values]
        piv=[i for i in range(len(z)-36,len(z)-2) if z[i]>max(z[i-2:i]+z[i+1:i+3])]
        for count,name in enumerate(names,2):
            points=piv[-count:]
            if len(points)<count or min(b-a for a,b in zip(points,points[1:]))<4:continue
            a,b=points[0],points[-1]
            if abs(z[a]-z[b])>tol:continue
            if count==3 and z[points[1]]<max(z[a],z[b])+atr:continue
            neck=min(min(z[i+1:j]) for i,j in zip(points,points[1:]))
            if min(z[a],z[b])-neck>=atr:add(name,sign*close<neck)
    return result


def enrich(rows,series):
    f=series[-1]
    rows=rows[-f['warm']:]
    if len(rows)<60:return
    closes=[r[4] for r in rows]
    c=closes[-1]
    ema9=ema21=closes[0]
    gain=loss=plus=minus=obv=0.
    for i in range(1,len(rows)):
        _,o,h,l,p,v=rows[i]
        delta=p-closes[i-1]
        ema9+=(p-ema9)/5
        ema21+=(p-ema21)/11
        gain+=(max(0,delta)-gain)/min(21,i)
        loss+=(max(0,-delta)-loss)/min(21,i)
        u=h-rows[i-1][2]
        d=rows[i-1][3]-l
        plus+=((u if u>max(0,d) else 0)-plus)/min(14,i)
        minus+=((d if d>max(0,u) else 0)-minus)/min(14,i)
        obv+=v*((delta>0)-(delta<0))
        if i==len(rows)-6:prior_obv=obv
        if i==len(rows)-2:prior_ema=ema21
    typ=[(h+l+p)/3 for _,o,h,l,p,v in rows]
    flow=[(typ[i]-typ[i-1],typ[i]*rows[i][5]) for i in range(len(rows)-14,len(rows))]
    pos=sum(v for d,v in flow if d>0)
    neg=sum(v for d,v in flow if d<0)
    anchor=max(range(len(rows)-50,len(rows)),key=lambda i:rows[i][5])
    avwap=sum(r[5]*p for r,p in zip(rows[anchor:],typ[anchor:]))/sum(r[5] for r in rows[anchor:])
    def mid(n,end):
        batch=rows[end-n:end]
        return (max(r[2] for r in batch)+min(r[3] for r in batch))/2
    cloud=None
    if len(rows)>=78:
        end=len(rows)-26
        cloud=sorted([(mid(9,end)+mid(26,end))/2,mid(52,end)])
    widths=[(z['bb'][1]-z['bb'][0])/z['c'] for z in series[-41:]]
    rsi=[z['rsi'] for z in series[-14:]]
    prev=series[-2]
    divergence=[]
    for sign,k in ((1,3),(-1,2)):
        prices=[r[k] for r in rows[-len(series):]]
        pivots=[i for i in range(max(2,len(prices)-35),len(prices)-2)
                if all(sign*(prices[i]-prices[j])<0 for j in (i-2,i-1,i+1,i+2))]
        if len(pivots)<2:continue
        a,b=pivots[-2:]
        if b<len(prices)-5:continue
        for name,indicator in [('RSI',lambda t:t['rsi']),('MACD',lambda t:t['macd'][2])]:
            move=prices[b]-prices[a]
            if move*(indicator(series[b])-indicator(series[a]))<0:
                divergence.append((name,sign,'gizli' if sign*move>0 else 'normal'))
    hi=max(r[2] for r in rows[-51:-1])
    lo=min(r[3] for r in rows[-51:-1])
    recent=rows[-11:-1]
    older=rows[-21:-11]
    structure=[]
    for k,fn,labels in [(2,max,('HH','LH')),(3,min,('HL','LL'))]:
        change=fn(z[k] for z in recent)-fn(z[k] for z in older)
        if change:structure.append(labels[int(change<0)])
    tight=len(widths)>=21 and widths[-2]<=sorted(widths[:-2])[len(widths[:-2])//5]
    phase='belirsiz'
    if max(r[2] for r in recent)-min(r[3] for r in recent)<4*f['atr']:
        phase='birikim adayı' if obv>prior_obv else 'dağıtım adayı' if obv<prior_obv else 'yatay'
    # Hypotheses use only completed bars and an ATR-scaled tolerance.
    kc=(f['ema'][0]-1.5*f['atr'],f['ema'][0]+1.5*f['atr'])
    prior=rows[-21:-1]
    tol=.12*f['atr']
    block=prev.get('block')
    block_side=next((z['bos'] for z in reversed(series[:-1]) if z['bos']),0)
    overlap=bool(block and rows[-1][3]<=block[1] and rows[-1][2]>=block[0])
    broken=bool(block and ((block_side==1 and c<block[0]) or (block_side==-1 and c>block[1])))
    hypotheses=dict(equalHigh=sum(abs(r[2]-f['resistance'])<=tol for r in prior)>=2,
                    equalLow=sum(abs(r[3]-f['support'])<=tol for r in prior)>=2,
                    mss=f['choch'] if abs(c-rows[-1][1])>f['atr'] else 0,
                    breaker=broken,mitigation=overlap and not broken)
    f['advanced']=dict(keltner=kc,insideKeltner=kc[0]>0 and kc[0]<f['bb'][0]<f['bb'][1]<kc[1],
        hypotheses=hypotheses,ema9=ema9,ema21=ema21,priorEMA=prior_ema,
        sma50=sum(closes[-50:])/50,sma200=sum(closes[-200:])/200 if len(rows)>=200 else None,
        plus=100*plus/f['atr'],minus=100*minus/f['atr'],obv=obv,obvDelta=obv-prior_obv,
        rsi21=100*gain/(gain+loss) if gain+loss else None,
        stoch=100*(rsi[-1]-min(rsi))/(max(rsi)-min(rsi)) if len(rsi)==14 and max(rsi)>min(rsi) else None,
        mfi=100*pos/(pos+neg) if pos+neg else None,avwap=avwap,
        ichimoku=dict(tenkan=mid(9,len(rows)),kijun=mid(26,len(rows)),cloud=cloud),
        extension=[lo-.618*(hi-lo),hi+.618*(hi-lo)],profile=profile(rows[-50:]),
        squeeze=tight,width=widths[-1],expanding=widths[-1]>widths[-2]*1.1,
        histDelta=f['macd'][2]-prev['macd'][2],divergence=divergence,
        priorRSI=prev['rsi'],priorClose=prev['c'],priorVWAP=prev['vwap'],priorBB=prev['bb'],
        phase=phase,structure=structure,patterns=patterns(rows,f['atr']),
        fake=1 if prev['bos']==-1 and c>prev['support'] else -1 if prev['bos']==1 and c<prev['resistance'] else 0,
        regime='yüksek oynaklık' if widths[-1]>1.6*median(widths) else 'düşük oynaklık' if widths[-1]<.7*median(widths) else 'trend' if f['adx']>=25 else 'yatay')


# Entries use different structural invalidations. ATR floors can only tighten risk controls.
MODELS={
 'Bollinger Squeeze':(1.6,30),'RSI Uyumsuzluğu':(1.8,45),'RSI Dönüşü':(1.6,20),
 'EMA Devamı':(1.7,60),'MACD İvmesi':(1.6,30),'Destek Direnç':(1.5,45),
 'Likidite Süpürmesi':(1.8,20),'Birikim Kırılımı':(1.7,45),'EARLY PUMP':(1.9,20),
 'PUMP LONG':(1.8,30),'MOMENTUM LONG':(1.7,15),'PUMP SHORT':(1.9,15),'Haber İvmesi':(2.,15),
 'VWAP Dönüşü':(1.5,20),'Ortalamaya Dönüş':(1.6,20),'Çoklu Trend':(1.8,60),
}


def derivatives(x,move):
    oi=x.get('oi')
    if oi is None or not move or not oi:return 'OI yönü belirsiz'
    if oi<0:return 'short kapanışı olası' if move>0 else 'long tasfiyesi olası'
    return 'yükselişte yeni pozisyon' if move>0 else 'düşüşte yeni pozisyon'


def evaluate(row,now,news_time=None):
    import atlas_strategies as st
    from atlas_scenario import scenario
    fs=row['frames']
    if not st.future(row) or not 0<=now-row['checked']<15:return []
    if any(not fs.get(k) or not fs[k].get('advanced') or not 0<=now-fs[k]['t']<n*60
           for n,k in PERIODS.items()):return []
    x=row['micro']
    if any(not 0<=now-x.get(k,0)<age for k,age in
           [('flowTime',90),('spotTime',90),('oiTime',610),('book_ticker',15)]):return []
    if any(x.get(k) is None for k in ('spotDelta','oi','rate','basis','cvd','imbalance')):return []
    cards=st.evaluate(row,now)
    if not cards:return []
    one,f,m,half=[fs[k] for k in ('1m','5m','15m','30m')]
    a=f['advanced']
    b=m['advanced']
    trend=st.direction(fs)
    level=f['c']
    results=[]
    news=news_time is not None and 0<=now-news_time<900 and one['t']>news_time
    for side in (1,-1):
        buy=side==1
        # Retain shared spread, basis, stale data and manipulation vetoes.
        if cards[st.MOMENTUM if buy else st.SHORT]['risks'] and not (
                buy and cards[st.MOMENTUM]['risks']==['ters trend veya aşırı ivme']):continue
        if min(side*x['cvd'],side*x['spotDelta'])<=0 or side*x['imbalance']<-.2:continue
        if any(float(z or 0)>x['volume']*.001 for z in (x.get('liquidations') or {}).values()):continue
        if (one['c']-one['advanced']['priorClose'])*side<=0:continue
        if buy and (x.get('futureDay',x['day'])>=70 or f['rsi']>=85):continue
        boundary=m['resistance' if buy else 'support']
        extreme=f['low' if buy else 'high']
        index=int(buy)
        impulse=a['histDelta']*side>0 and (f['rsi']-a['priorRSI'])*side>0
        aligned=(trend==side and half['trend']==side and m['trend']==side)
        trend_ma=side*(a['ema9']-a['ema21'])>0 and side*(a['ema21']-f['ema'][1])>0
        di=(a['plus']-a['minus'])*side>0
        cloud=b['ichimoku']['cloud']
        value=a['profile'].get('poc')
        flow=a['obvDelta']*side>0 and f['rv']>1.15
        div=any(d==side and (kind=='normal' or aligned) for name,d,kind in a['divergence'])
        def add(name,test,invalid):
            if not test or not invalid or (level-invalid)*side<=0:return
            if (x['bid' if buy else 'ask']-invalid)*side<=0:return
            floor,minutes=MODELS[name]
            frame=dict(f,breakLevel=invalid,atr=f['atr']*floor/1.5)
            plan=scenario(row['symbol'],name,side,frame,x,row['contract'],dict(balance=2000),now)
            if not plan:return
            results.append(dict(kind=name,side=side,level=invalid,minutes=minutes,plan=plan,
                                trend=trend,at=now,bar=one['t'],symbol=row['symbol']))
        add('Bollinger Squeeze',b['squeeze'] and b['expanding'] and flow and
            side*(m['c']-m['bb'][index])>0 and impulse,m['bb'][index])
        add('RSI Uyumsuzluğu',div and impulse and (f['choch']==side or a['fake']==side),extreme)
        add('RSI Dönüşü',impulse and a['stoch'] is not None and a['mfi'] is not None and
            (a['priorRSI']<30<=f['rsi'] and a['stoch']>20 and a['mfi']<50 if buy else
             a['priorRSI']>70>=f['rsi'] and a['stoch']<80 and a['mfi']>50),extreme)
        add('EMA Devamı',aligned and trend_ma and di and f['adx']>=20 and
            (a['priorClose']-a['priorEMA'])*side<=0 and (level-a['ema21'])*side>0,a['ema21'])
        add('MACD İvmesi',impulse and f['macd'][2]*side>0 and b['histDelta']*side>0 and
            flow and (x['oi']>0) and half['trend']==side,a['ema9'])
        add('Destek Direnç',m['bos']==side and m['rv']>1.3 and half['trend']==side,boundary)
        add('Likidite Süpürmesi',f['sweep']==side and impulse and flow,extreme)
        add('Birikim Kırılımı',buy and b['phase']=='birikim adayı' and m['bos']==1 and flow and x['oi']>0,m['resistance'])
        add('EARLY PUMP',buy and st.eligible(cards[st.EARLY]) and not cards[st.EARLY]['risks']
            and impulse and flow and x['oi']>0,a['avwap'])
        add('PUMP LONG',buy and cards[st.PUMP]['confirmed'] and st.eligible(cards[st.PUMP])
            and impulse and flow and x['oi']>0 and f['bos']==1,f['resistance'])
        add('MOMENTUM LONG',buy and cards[st.MOMENTUM]['confirmed'] and impulse,a['ema9'])
        add('PUMP SHORT',not buy and cards[st.FADE]['confirmed'] and impulse,f['high'])
        add('Haber İvmesi',news and impulse and flow and x['oi']>0 and side*x['imbalance']>.12 and
            one['rv']>=1.5 and one['bos']==side,one['support' if buy else 'resistance'])
        add('VWAP Dönüşü',side*(a['priorClose']-a['priorVWAP'])<=0 and
            side*(level-f['vwap'])>0 and side*(level-a['avwap'])>0 and flow,f['vwap'])
        add('Ortalamaya Dönüş',f['adx']<20 and value and side*(value-level)>f['atr']
            and side*(a['priorClose']-a['priorBB'][1-index])<0 and
            side*(level-f['bb'][1-index])>0 and impulse,extreme)
        add('Çoklu Trend',aligned and trend_ma and cloud and a['sma200'] and
            side*(a['sma50']-a['sma200'])>0 and side*(m['c']-cloud[index])>0 and
            side*(b['ichimoku']['tenkan']-b['ichimoku']['kijun'])>0 and
            a['rsi21'] is not None and side*(a['rsi21']-50)>0 and di and impulse and
            side*(f['ema'][2]-f['ema'][3])>0,a['ema21'])
    return results


def summary(row,setup):
    fs=row['frames']
    f=fs['5m']
    x=row['micro']
    a=f['advanced']
    side=setup['side']
    arrows={1:'↑',-1:'↓',0:'→'}
    trends='  '.join(k+arrows[fs[k]['trend']] for k in reversed(PERIODS.values()))
    div=', '.join(n+' '+arrows[s]+' '+kind for n,s,kind in a['divergence']) or 'uyumsuzluk yok'
    dist=100*(f['resistance' if side>0 else 'support']/f['c']-1)
    pattern=' · '.join(k+' '+v for k,v in a['patterns'].items())
    return '\\n'.join([
        f"🔥 {setup['kind']} {arrows[side]} · {row['symbol']} · Araştırma",
        trends, f"Ana trend {arrows[setup['trend']]} · {a['regime']} · {a['phase']}",
        f"RSI {f['rsi']:.1f} · {div} · ADX {f['adx']:.1f}",
        f"EMA9/21 {arrows[int(a['ema9']>a['ema21'])-int(a['ema9']<a['ema21'])]} · VWAP {f['vwap']:.6g} · MACD Δ {a['histDelta']:+.3g}",
        ('Bant genişliyor' if a['expanding'] else 'Sıkışma' if a['squeeze'] else 'Bant dengeli')+' · '+' '.join(a['structure']),
        pattern, f"Vadeli CVD {x['cvd']:+.4g} · Spot {x['spotDelta']:+.4g} · Hacim {f['rv']:.1f}×",
        f"OI {x['oi']:+.2%} · Funding {x['rate']:.3%} · "+derivatives(x,f['c']-a['priorClose']),
        f"Destek/direnç mesafesi {dist:+.2f}% · "+('uzama riski' if abs(x['day'])>30 else 'erken aşama teyitsiz'),
        f"Karşıt risk · akışın dönmesi. {setup['level']:.7g} "+('altı' if side>0 else 'üstü')+' geçersiz.',
        'PAPER emri yok · araştırma sonucu'])
