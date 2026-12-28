"""Bounded, read-only RSS/Atom clients. A reachable web page isn't a feed."""
from datetime import datetime
from email.utils import parsedate_to_datetime
import json
import os
from urllib.parse import urlsplit
from urllib.request import Request, build_opener
from xml.etree import ElementTree as ET

from atlas_sources import NoRedirect

# Require publisher-owned URLs. No scraping or unofficial mirrors.
FEEDS = {
    'BBC': 'https://feeds.bbci.co.uk/news/world/rss.xml',
    'AA': 'https://www.aa.com.tr/en/rss/default?cat=world',
    'WhiteHouse': 'https://www.whitehouse.gov/feed/',
    'Pentagon': 'https://www.defense.gov/DesktopModules/ArticleCS/RSS.ashx?ContentType=9&Site=945&max=10',
    'State': 'https://www.state.gov/rss-feed/press-releases/',
    'FED': 'https://www.federalreserve.gov/feeds/press_monetary.xml',
    'ECB': 'https://www.ecb.europa.eu/rss/press.html',
    'BOE': 'https://www.bankofengland.co.uk/rss/news',
    'BOJ': 'https://www.boj.or.jp/en/rss/whatsnew.xml',
    'BLS': 'https://www.bls.gov/feed/bls_latest.rss',
    'OPEC': 'https://www.opec.org/rss.xml',
    'EIA': 'https://www.eia.gov/rss/todayinenergy.xml',
    'CoinDesk': 'https://www.coindesk.com/arc/outboundfeeds/rss/',
    'Cointelegraph': 'https://cointelegraph.com/rss',
    'SEC': 'https://www.sec.gov/newsroom/press-releases.rss',
    'Binance': 'https://www.binance.com/en/support/announcement/rss',
    'Kraken': 'https://blog.kraken.com/feed',
    'Coinbase': 'https://www.coinbase.com/blog/landing/rss',
    'Strategy': 'https://www.strategy.com/press/rss',
}
# No generic RSS endpoint is assumed for wire services. Only an explicitly
# configured publisher-hosted feed can be polled. Never store feed credentials.
for publisher, suffix in [('Reuters','reuters.com'),('AP','apnews.com')]:
    url=os.getenv('ATLAS_'+publisher.upper()+'_RSS','')
    host=urlsplit(url).hostname or ''
    if url.startswith('https://') and (host==suffix or host.endswith('.'+suffix)) and not urlsplit(url).username:
        FEEDS[publisher]=url

# Availability checks only. These landing pages are not parsed as news.
CHECKS = {
    'Reuters': 'https://www.reuters.com/world/',
    'AP': 'https://apnews.com/world-news',
    'Gate': 'https://api.gateio.ws/api/v4/futures/usdt/tickers',
    'X': 'https://api.x.com/2/tweets/search/recent?query=bitcoin',
    'Reddit': 'https://oauth.reddit.com/r/Bitcoin/new.json?limit=1',
    'BTC': 'https://github.com/bitcoin/bitcoin/releases.atom',
    'ETH': 'https://github.com/ethereum/go-ethereum/releases.atom',
    'ICP': 'https://github.com/dfinity/ic/releases.atom',
}


def stamp(raw):
    try:
        dt = datetime.fromisoformat(raw.replace('Z', '+00:00'))
    except ValueError:
        dt = parsedate_to_datetime(raw)
    if not dt or not dt.tzinfo:
        raise ValueError('timezone')
    return int(dt.timestamp())


def trusted(source, url):
    try:
        parsed=urlsplit(url)
        if parsed.username or parsed.port not in (443,None):return False
        host=parsed.hostname or ''
    except ValueError:return False
    allowed = {
        'Reuters': ('reuters.com',), 'AP': ('apnews.com',),
        'BBC': ('bbc.com', 'bbc.co.uk'), 'Gate': ('www.gate.com',),
        'BTC': ('github.com',), 'ETH': ('github.com',), 'ICP': ('github.com',),
    }.get(source, ((urlsplit(FEEDS.get(source, '')).hostname or '').removeprefix('www.'),))
    return (url.startswith('https://') and len(url) < 400 and not any(c.isspace() for c in url)
            and any(h and (host == h or host.endswith('.'+h)) for h in allowed))


def parse(source, raw):
    if len(raw) > 1_500_000 or b'<!ENTITY' in raw.upper():
        raise ValueError('feed limit')
    root = ET.fromstring(raw)
    result = []
    for item in (root.findall('.//{*}item') + root.findall('.//{*}entry'))[:50]:
        try:
            link = item.find('{*}link')
            url = (link.get('href') or link.text or '').strip()
            title = ' '.join(item.findtext('{*}title').split())[:240]
            when = next(item.findtext('{*}'+k) for k in ('published','pubDate','date','updated')
                        if item.findtext('{*}'+k))
            if title and trusted(source, url):
                occurred = item.findtext('{*}eventTime')
                result.append(dict(source=source, title=title, url=url, published=stamp(when),
                                   occurred=stamp(occurred) if occurred else None))
        except (AttributeError, TypeError, ValueError, StopIteration, OverflowError):
            continue
    if not result:
        raise ValueError('no usable articles')
    return result


def fetch(source, headers):
    url = FEEDS.get(source) or CHECKS[source]
    request = Request(url, headers={'User-Agent':'AtlasPaper/4.2 RSS monitor', **headers})
    with build_opener(NoRedirect).open(request, timeout=6) as response:
        raw = response.read(1_500_001)
        items = parse(source, raw) if source in FEEDS or source in ('BTC','ETH','ICP') else []
        for key, name in [('ETag','If-None-Match'),('Last-Modified','If-Modified-Since')]:
            if response.headers.get(key):
                headers[name] = response.headers[key]
        return items


def probe(source):
    try:
        rows = fetch(source, {})
        return 'feed '+str(len(rows)) if rows else 'HTTP only, no feed verified'
    except Exception as exc:
        return str(getattr(exc,'code',getattr(exc,'reason',type(exc).__name__)))[:100]


if __name__ == '__main__':
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(3) as pool:
        names = list(FEEDS)+list(CHECKS)
        print(json.dumps(dict(zip(names,pool.map(probe,names))),ensure_ascii=False,indent=2))
