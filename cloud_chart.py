"""Portable Pillow chart. Real OHLC only; no invented candles or forecasts."""
from io import BytesIO
from datetime import datetime, timezone
import math
from PIL import Image, ImageDraw, ImageFont

BG='#101822'; PANEL='#172333'; WHITE='#eef4ff'; MUTED='#a7b6c9'; GRID='#2c3b4d'; GREEN='#3ed9a2'; RED='#ff707a'; BLUE='#75aaff'; GOLD='#ffce75'
def render(r,step):
    rows=r['chart'][-64:]; f=r['frames'][r.get('interval','5m')]; signal=r.get('signal') or {}
    if len(rows)<2:raise ValueError('chart length')
    for t,o,h,l,c,v in rows:
        if not all(math.isfinite(float(x)) for x in (t,o,h,l,c,v)) or not 0<l<=min(o,c)<=max(o,c)<=h or v<0:raise ValueError('invalid OHLC')
    levels=[]
    def add(key,value,color):
        if value is not None and math.isfinite(float(value)) and value>0:levels.append((key,float(value),color))
    if signal:
        for k,label,col in [('tp3','TP3',GREEN),('tp2','TP2',GREEN),('tp1','TP1',GREEN),('entry','ENTRY',BLUE),('sl','STOP',RED),('level','BREAK',GOLD)]:add(label,signal.get(k),col)
    else:
        add('SUPPORT',f.get('support'),BLUE);add('RESISTANCE',f.get('resistance'),GOLD);add('VWAP',f.get('vwap'),MUTED)
    prices=[v for _,o,h,l,c,_ in rows for v in (h,l)]+[v for _,v,_ in levels]
    low,high=min(prices),max(prices); span=max(high-low,high*.0001);low-=span*.09;high+=span*.09
    im=Image.new('RGB',(1100,730),BG);d=ImageDraw.Draw(im)
    def font(n,bold=False):
        try:return ImageFont.truetype('/usr/share/fonts/truetype/dejavu/DejaVuSans'+('-Bold' if bold else '')+'.ttf',n)
        except OSError:return ImageFont.load_default(size=n)
    def text(pos,s,n=19,fill=WHITE,bold=False,anchor=None):d.text(pos,str(s),font=font(n,bold),fill=fill,anchor=anchor)
    def y(p):return 118+(high-p)/(high-low)*410
    def price(p):return f'{p:.8g}'
    title=r['symbol'].replace('_','/')+'  |  '+r.get('interval','5m').upper()
    text((28,20),'ATLAS  /  PAPER',19,BLUE,True)
    text((28,48),title,33,WHITE,True)
    text((1070,30),datetime.fromtimestamp(f['t'],timezone.utc).strftime('%d %b %H:%M UTC'),17,MUTED,anchor='ra')
    if signal:
        direction=signal.get('direction','');text((1070,60),f"{direction}  {signal.get('lev','')}x  |  {signal.get('kind','')}",20,GREEN if direction=='LONG' else RED,True,anchor='ra')
    else:text((1070,60),'RESEARCH / NO TRADE SIGNAL',17,MUTED,True,anchor='ra')
    d.rounded_rectangle((22,102,1078,630),radius=12,fill=PANEL)
    for i in range(6):
        v=low+(high-low)*i/5;yy=y(v);d.line((38,yy,820,yy),fill=GRID,width=1);text((44,yy-3),price(v),13,MUTED,anchor='ld')
    x0,x1=45,817; dx=(x1-x0)/len(rows);w=max(3,int(dx*.62));maxvol=max(z[5] for z in rows) or 1
    if signal and signal.get('edge') and signal.get('entry'):
        ya,yb=sorted([y(signal['edge']),y(signal['entry'])]);d.rectangle((x0,ya,x1,max(ya+2,yb)),fill='#274366')
    for i,(t,o,h,l,c,v) in enumerate(rows):
        x=x0+(i+.5)*dx;col=GREEN if c>=o else RED
        d.line((x,y(h),x,y(l)),fill=col,width=2)
        ya,yb=sorted((y(o),y(c)));d.rectangle((x-w/2,ya,x+w/2,max(ya+2,yb)),fill=col)
        d.rectangle((x-w/2,610-60*v/maxvol,x+w/2,610),fill=col)
    overlay={z[0]:z[1:] for z in f.get('overlay',[])}
    points=[overlay.get(z[0]+step) for z in rows]
    if len(points)>1 and all(points):
        strategy=signal.get('kind') or r.get('strategy','')
        bands=strategy in ('Bollinger Squeeze','Ortalamaya Dönüş')
        for j in ([1,2] if bands else [0]):
            d.line([(x0+(i+.5)*dx,max(110,min(530,y(z[j])))) for i,z in enumerate(points)],fill=BLUE if bands else GOLD,width=2)
        text((850,555),'BB 20/2' if bands else 'EMA 20',17,BLUE if bands else GOLD)
        d.line([(x0+(i+.5)*dx,610-z[3]*.6) for i,z in enumerate(points)],fill=WHITE,width=2)
        text((850,584),f'RSI14 {points[-1][3]:.1f}',17,WHITE)
    # Collision-free right labels with connectors to exact price.
    ordered=sorted(levels,key=lambda z:y(z[1])); pos=[]
    for label,v,col in ordered:pos.append(max(y(v),pos[-1]+29 if pos else 120))
    if pos and pos[-1]>523:
        shift=pos[-1]-523;pos=[z-shift for z in pos]
    for (label,v,col),yy in zip(ordered,pos):
        actual=y(v)
        for x in range(38,820,14):d.line((x,actual,min(x+8,820),actual),fill=col,width=1)
        d.line((820,actual,842,yy),fill=col,width=1)
        text((850,yy),label+' '+price(v),16,col,True,anchor='lm')
    text((42,615),'VOLUME',13,MUTED)
    for i in sorted(set((0,len(rows)//2,len(rows)-1))):
        text((x0+(i+.5)*dx,645),datetime.fromtimestamp(rows[i][0],timezone.utc).strftime('%d/%m %H:%M'),14,MUTED,anchor='ma')
    if signal:
        text((28,680),f"Net R/R TP2  {signal.get('rr',0):.2f}    |    Margin  {signal.get('margin',0):.4g} USDT    |    Planned risk  {signal.get('risk',0):.4g} USDT",20,WHITE,True)
    else:text((28,680),'Closed Gate candles  |  Real prices  |  Research only',20,MUTED)
    out=BytesIO();im.save(out,format='PNG');return out.getvalue()
