"""Conservative public market research; no order methods."""
import math
import re
import time

# Known Gate TradFi symbols, also reject published noncrypto contract classifications.
NONCRYPTO={'stocks','stock','metals','metal','indices','index','forex','fx','commodities','commodity','etf','tradfi','equity','equities'}
KNOWN_NONCRYPTO={'XUNCE','TENCENT','MEITUAN','XIAOMI','KUAISHOU','ZHIPU','XAU','XAG','EURUSD','GBPUSD','USOIL','UKOIL'}
CRYPTO={'crypto','cryptocurrency','cryptocurrencies','digital_assets','digital_asset'}


def crypto_contract(symbol, classifications, spot=False, mapped=False):
    asset=symbol.removesuffix('_USDT')
    kind=str(classifications.get(symbol) or '').strip().lower()
    if asset in KNOWN_NONCRYPTO or kind in NONCRYPTO:
        return False
    if kind and kind not in CRYPTO:
        return False
    # Blank/unknown classification is not enough to call a futures product crypto.
    return kind in CRYPTO or bool(spot or mapped)


def liquid(row):
    try:
        volume,spread=float(row['volume']),float(row['spread'])
        return math.isfinite(volume) and math.isfinite(spread) and volume>=250000 and 0<=spread<=60
    except (KeyError,ValueError,TypeError):
        return False


def thresholds(has_catalyst):
    # Minor moves are research candidates internally, not automatic messages.
    return ((1,2),(5,5),(15,10)) if has_catalyst else ((1,5),(5,7),(15,12))


def meaningful(hit,has_catalyst):
    if not hit:return False
    _,n,_,change,ratio=hit
    if not all(math.isfinite(v) for v in (change,ratio)):return False
    if change<0:
        # Do not notify routine pullbacks.
        return abs(change)>={1:8,5:10,15:15}[n] and ratio>=3
    return change>=dict(thresholds(has_catalyst))[n] and ratio>=(2 if has_catalyst else 3)


def aggregate(rows,source_minutes,target_minutes,end):
    """Rebuild OHLCV only from every real, closed component candle on the same market."""
    step=source_minutes*60
    target=target_minutes*60
    if target%step or target<=step or end%target:
        raise ValueError('interval')
    indexed={}
    for row in rows:
        t=int(row['t'])
        if t+step>end:continue
        if t%step or t in indexed:raise ValueError('duplicate')
        o,h,l,c,v=(float(row[k]) for k in 'ohlcv')
        if not all(math.isfinite(x) for x in (o,h,l,c,v)) or not 0<l<=min(o,c)<=max(o,c)<=h or v<0:
            raise ValueError('finite')
        indexed[t]=(o,h,l,c,v)
    if not indexed:raise ValueError('history')
    out=[]
    start=(min(indexed)+target-1)//target*target
    for t in range(start,end,target):
        parts=[indexed.get(k) for k in range(t,t+target,step)]
        if any(p is None for p in parts):
            # Leave the bucket absent; never fabricate a flat candle.
            continue
        out.append(dict(t=t,o=parts[0][0],h=max(p[1] for p in parts),l=min(p[2] for p in parts),
                        c=parts[-1][3],v=sum(p[4] for p in parts)))
    return out


def frame(symbol,n,now):
    import atlas_radar as radar
    end=int((now-3)//(60*n))*60*n
    try:
        data,_=radar.closed_bars(radar.F,symbol,n,end)
        return data[-1],'Gate native'
    except ValueError as exc:
        if str(exc) not in ('gap','history','stale'):raise
    lower={15:5,60:15,240:60}[n]
    # 110 target bars: allows a real 60+ contiguous bar warmup.
    raw=radar.get(radar.F+'candlesticks',contract=symbol,
                  interval=radar.layers.periods[lower],limit=110*(n//lower)+5)
    rebuilt=aggregate(raw,lower,n,end)
    data=radar.bars(rebuilt,radar.F,n,end+3)
    return data[-1],f'Gate {lower}m gerçek mumlarından'


def gate_identity(symbol):
    """Exchange-name fallback: explicitly not a chain-address match."""
    import atlas_radar as radar
    if not re.fullmatch(r'[A-Z0-9]{1,24}_USDT',symbol):return {}
    asset=symbol.removesuffix('_USDT')
    if asset in KNOWN_NONCRYPTO:return {}
    row=radar.get('spot/currency_pairs/'+symbol)
    if row.get('id')!=symbol or row.get('base')!=asset or row.get('quote')!='USDT':return {}
    if row.get('trade_status') not in ('tradable','buyable','sellable'):return {}
    name=' '.join(str(row.get('base_name') or '').split())
    if len(name)<4 or len(name)>100 or name.casefold()==asset.casefold():return {}
    return {'id':'gate:'+symbol,'profile':{'name':name},'identityQuality':'Gate spot varlık adı; zincir adresi teyitsiz'}
