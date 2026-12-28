"""Separate project account discovery from live social post sampling."""
import os,re
from urllib.parse import urlsplit

# Exchange-specific identity, verified from its futures instrument and listing resources.
# This is a dated reference, not a claim that recent posts have been read.
GATE_REFERENCES={
    'BANK_USDT':dict(name='Lorenzo Protocol',checked='2026-12-28',
        source='https://www.mexc.com/announcements/article/initial-futures-listing-lorenzo-protocol-bank-usdt-m-futures-to-list-on-apr-18-2025-11-17827791523421',
        instrument='https://www.gate.com/en-uk/futures/USDT/BANK_USDT',
        accounts={'X':'https://x.com/LorenzoProtocol','Telegram':'https://t.me/lorenzoprotocol',
                  'Web':'https://lorenzo-protocol.xyz/'})
}

def profile_accounts(data):
    links=data.get('links') or {}
    out={}
    handle=links.get('twitter_screen_name')
    if isinstance(handle,str) and re.fullmatch(r'[A-Za-z0-9_]{1,15}',handle.lstrip('@')):
        out['X']='https://x.com/'+handle.lstrip('@')
    handle=links.get('telegram_channel_identifier')
    if isinstance(handle,str) and re.fullmatch(r'[A-Za-z0-9_]{5,32}',handle.lstrip('@')):
        out['Telegram']='https://t.me/'+handle.lstrip('@')
    u=links.get('subreddit_url')
    if isinstance(u,str):
        try:
            p=urlsplit(u)
            if p.scheme=='https' and p.hostname in ('reddit.com','www.reddit.com') and re.fullmatch(r'/r/[A-Za-z0-9_]+/?',p.path):
                out['Reddit']='https://www.reddit.com'+p.path
        except ValueError:pass
    return out

def identity(symbol,profile=None):
    p=profile or {}
    ref=GATE_REFERENCES.get(symbol,{})
    accounts=dict(ref.get('accounts',{}))
    # Provider metadata follows a verified chain-address mapping in atlas_agent.
    for k,v in (p.get('accounts') or {}).items():
        if k in ('X','Reddit','Telegram') and isinstance(v,str) and v.startswith('https://'):
            accounts[k]=v
    return dict(name=p.get('name') or ref.get('name'),accounts=accounts,
                source=ref.get('source'),instrument=ref.get('instrument'),checked=ref.get('checked'))

def lines(symbol,profile=None,samples=None):
    ident=identity(symbol,profile)
    accounts=ident['accounts']
    out=[]
    if accounts:
        out.append('Proje hesapları: '+' · '.join(k+' '+v for k,v in accounts.items()))
        if ident.get('source'):out.append('Hesap referansı ('+ident['checked']+'): '+ident['source'])
        if ident.get('instrument'):out.append('Gate varlık kimliği: '+ident['instrument'])
    else:
        out.append('Resmî hesap kimliği henüz doğrulanmadı; hesabın olmadığı anlamına gelmez.')
    for name,key in [('X','ATLAS_X_BEARER'),('Reddit','ATLAS_REDDIT_BEARER')]:
        sample=(samples or {}).get(name)
        if sample is not None:
            out.append(name+' canlı örneklem: '+str(sample.get('current',0))+' eşleşen özgün örnek (tüm paylaşımlar değil).')
        elif not os.getenv(key):
            out.append(name+' canlı paylaşım taraması: API erişimi yapılandırılmadı.')
        else:
            out.append(name+' canlı paylaşım taraması: güncel doğrulanmış örneklem alınamadı.')
    return out
