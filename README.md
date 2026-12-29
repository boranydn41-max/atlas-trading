# Atlas Intelligence 4.2 · PAPER

Northflank için tek kopyalı Python 3.12 arka plan servisi. Gerçek emir göndermez. Gate özel anahtarı gerekmez. Araştırma puanı kâr olasılığı değildir.

## Northflank

1. Önce çalışan sürümün veri birimini yedekleyin. Aynı Telegram botunu kullanan eski servisi durdurun. Aynı veri dizininde yalnızca bir çalışan kullanın.
2. Depo kökünde Dockerfile ile derleyin. Başlangıç komutu imajda tanımlıdır. Hedef 0,2 vCPU ve 512 MB RAM. Kalıcı diski /data dizinine bağlayın. Disk yoksa yeniden dağıtımda bakiye, geçmiş ve önbellek kaybolabilir.
3. Northflank çalışma zamanı sırlarına ATLAS_TG_TOKEN ve ATLAS_TG_CHAT ekleyin. Özel sohbet açıp sayısal kullanıcı kimliğinizi kullanın. ATLAS_RESEARCH_ONLY=1 yalnız veri toplama modudur. Telegram ve bildirime bağlı PROP takibi kapalı kalır.
4. İlk açılışta intelligence-4.2 | PAPER kaydını, ardından dakika sayaçlarını ve /data/runtime/atlas.json zamanını izleyin. /durum, /grafik BTC 5m, /makro, /tekrar, /tekrar BTC ve /prop ile kontrol edin. Bekleyen veya eski veri bir teyit sayılmaz.
5. CPU, RAM, disk, Telegram gecikmesi, Gate kota hataları ve güncel kontrat kapsamını izleyin. İlk 180 günlük geçmiş taraması kademelidir. Kapsama, çevrim süresi ve canlı yük garantisi yoktur. Sorun olursa yeni kopyayı durdurup önceki imaj ve yedeğe dönün.

## Kaynaklar ve bildirimler

Gate genel REST ve WebSocket, CoinGecko Global, DexScreener, Gate duyuruları, BTC/ETH/ICP sürüm kayıtları, FED, ECB, FRED ve BLS ağ erişimi gerektirir. COINGECKO_DEMO_KEY, ATLAS_X_BEARER ve ATLAS_REDDIT_BEARER isteğe bağlıdır. Sosyal örnekler haber teyidi sayılmaz. Kilit açılımı ve ortaklık taraması erişilebilen duyurularla sınırlıdır. Kapsamlı token takvimi yoktur.

Rutin araştırma en fazla 30 dakikada bir gönderilir. EARLY PUMP, PUMP LONG ve MOMENTUM LONG için en az 85 puanlı, gerekli kontrolleri tam ve engelsiz yeni veya güçlenmiş adaylar iki dakikalık ayrı sınır kullanır. Eski PAPER kırılım modeli ayrıca 5m kapanışı ve sonraki 1m teyidi ister. /yardim komutları listeler.

Tekrar radarı 24, 72 veya 168 saatlik pencerelerde iki kapanışla desteklenen en az 2× hareketleri arar. Yeni olay için önceki teyitten 24 saat ve zirveden %30 düzeltme gerekir. Birikim ölçümü en fazla 72 saat boyunca %5 bantta kalan kapanış sayısıdır. Son 6 saatin saatlik ortalama hacmi önceki 18 saatle karşılaştırılır. OI ve funding yalnız yerelde gözlenen saatlik örneklerdir. Tarihsel haber eşleşmesi nedensellik göstermez.

## Risk ve portföyler

Kripto günlüğü atlas.sqlite dosyasında korunur. Önceki 1× tam teminatlı simülasyon ve bildirimlerdeki kaldıraç senaryoları ayrıdır. Pump 10×, ATLAS_ALT_LEVERAGE 7–15, BTC 20×, ATLAS_ETH_LEVERAGE varsayılan 10×. PROP başlangıcı 2.000 USD olup bildirilen senaryoları runtime/telegram.json içindeki propLedger ile izler. Giriş bölgesine düşen ilk gözlenen işlemden sonra SL, TP3 veya bir saat sonrasındaki ilk güncel kotasyonla maliyet düşülerek kapanır. TP1 ve TP2 bilgilendirme amaçlıdır. Bağlantı kesintilerinde ara fiyatlar kaçabilir. Bot veya sohbet değişiminde açık bildirim takibi sıfırlanır.

XAU/XAG için Gate vekil fiyatları kullanılır. Metaller ve EURUSD/GBPUSD için 100× üst sınırdır. FX kapanışları tek başına işlem için yeterli değildir. Dayanak açılışı, derinlik, spread veya diğer zorunlu veriler eksikse senaryo açılmaz. Firma kuralları doğrulanmamıştır. Senaryo başına planlanan risk en fazla %0,25, toplam %1, fiyat stopu en fazla %2. Tasfiye hesabı tahminidir. Fiyat boşlukları ve kayma kaybı artırabilir.

## TradingView

ATLAS_HOOK olmadan dinleyici kapalıdır. En az 24 karakterlik rastgele bir sır tanımlandığında varsayılan adres 127.0.0.1 port 8787 olur. Yalnız gerektiğinde ATLAS_TV_PUBLIC=1 ile Northflank HTTPS girişini bu porta yönlendirin. Dış modda yalnız POST /tv kabul edilir. TLS ve istek sınırı uygulayın. Sırları loglamayın.

JSON alanları token, source, n, t, value ve isteğe bağlı rsi. USDT.D için source değeri CRYPTOCAP:USDT.D, n dakika, t kapanışın UTC Unix saniyesi, value yüzde değeridir. Kapanış en fazla 120 saniye gecikebilir. RSI gönderilmezse aynı aralıkta 15 kesintisiz kapanış gerekir. CoinGecko örnekleri ayrı gösterilir ve TradingView kapanışı yerine geçmez. EURUSD ve GBPUSD için RSI alanı zorunludur.

## Yerel test

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m unittest discover -s tests -v
docker build -t atlas-intelligence:4.2 .
```

Kartlar için DejaVu Sans gereklidir. Kurumsal CA kullanılan derleme ortamlarında Docker BuildKit ile --secret id=build_ca,src=/etc/ssl/certs/ca-certificates.crt kullanılabilir. TLS denetimi açık kalır.

## 4.1 · Olay takibi

`/haber` son kaynak durumlarını gösterir. `python atlas_feeds.py` herkese açık adresleri sınar. HTTP erişimi tek başına kullanılabilir haber akışı sayılmaz. BBC, AA, devlet, merkez bankası, enerji, şirket ve borsa akışları için yalnızca zaman damgalı, kaynak alan adına ait HTTPS bağlantılı RSS/Atom öğeleri kullanılır. Yönlendirmeler izlenmez. Reuters ve AP için varsayılan deneme yalnız ana sayfa erişimini ölçer. İzinli, yayıncıya ait gerçek bir akış varsa ATLAS_REUTERS_RSS veya ATLAS_AP_RSS ile tanımlanabilir. X ve Reddit mevcut erişim anahtarlarıyla ilgi örnekleridir. Haber teyidi sağlamazlar.

Ayrı çalışan iki ağ işiyle 90–120 saniye aralıklarını hedefler. Hata ve kota durumunda bekleme süresini artırır. İki farklı yayın ve farklı başlık veya konuyla ilgili birincil kaynak aranır. Bu yöntem bağımsız gazetecilik doğrulaması yapamaz. Alıntılanmış içerikleri, farklı dillerdeki eş anlamlı başlıkları ve sonradan düzeltilen haberleri kaçırabilir. Sınıflandırma İngilizce başlıklara odaklanır. Aktarım kanalları koşullu senaryolardır. İşlem yetkisi vermezler.

`runtime/global_news.json` son 24 saati tutar. Yayın 15 dakikadan eskiyse uyarı üretmez. Açık eventTime yoksa olay zamanı bilinmiyor diye işaretlenir. 1/5/15/30/60 dakika karşılaştırmaları için olaydan veya yayından önceki son dakika içinde kayıtlı fiyat gerekir. İzleme sırasında olmayan bir fiyat sonradan doldurulmaz. Kaynak değişirse kıyas yapılmaz. ATR oynaklık vekilidir. Gate metal kontratları ve tek altcoin örneği spot veya geniş endeks değildir. TradingView TVC:UKOIL, TVC:USOIL, TVC:US10Y, TVC:DXY, SP:SPX, NASDAQ:IXIC, CBOE:VIX ile desteklenen FX verisini 1 dakikalık kapanışlarda iletebilir. Yalnızca fiyat içeren serilerde türev teyidi yoktur. Fiyat değişimi en az %0,8 olup yapı kırılımı ile aynı yönü gösterirse ve son bildirime göre değişim yeterliyse takip bildirimi üretilir.

## 4.2 · Teknik değerlendirme

Geniş tarama ve öncelikli aday kuyruğundan sonra 1m, 5m, 15m, 30m, 1h, 4h ve 1D kapanışları önbelleğe alınır. Günlük, 4 saatlik ve saatlik eğilim birlikte değerlendirilir. Her yeni model 5m BOS gerektirmez. Formasyonlar son kapanış öncesi üç adet altı mumluk zarf ve yerel dönüşlerden türetilen sezgisel etiketlerdir. Hacim profili yaklaşık olup son 50 mumun hacmini tipik fiyatına göre 24 bölmeye atar. Anchored VWAP başlangıcı son 50 mumun en yüksek hacimli mumudur. İndikatör çizgileri yalnızca gerçek seri varsa eklenir.

`/strateji` 15 modelin işlem maliyeti sonrası değerlendirme durumunu gösterir. Canlı çalışırken yeni sinyallerin o anki parametreleri `/data/runtime/validation.sqlite` içinde saklanır. Başka bir geçmiş veritabanı kendiliğinden içe aktarılmaz. Tekrar değerlendirmek için aşağıdaki komutu çalıştırın.

```sh
python atlas_validation.py /data/runtime/validation.sqlite
```

- Her model ve sembolde örtüşen gözlem pencereleri çıkarılır. Karar mumuna giriş yapılmaz. Bir sonraki dakika açılışı giriş aralığında olmalıdır.
- Kapanmış 1m mumlarında SL ve TP3 aynı anda görülürse önce stop varsayılır. Süre bitiminde kapanış alınır. Spread, tahmini kayma, komisyon ve mutlak funding maliyetleri düşülür.
- En az 60 tamamlanmış örnek, kayıtların en az %80 kapsanması, pozitif toplam ortalama ve üç ileri dönem sınamasının her birinde hem önceki hem yeni bölümde pozitif net ortalama gerekir. Örtüşen eğitim sonuçları sınama döneminden çıkarılır. Bu eşikler model tercihleridir ve kâr güvencesi sağlamaz.
- Geçmiş akış bulunmuyorsa ilk kurulumda tüm yeni modeller araştırma modundadır. Eski Atlas 4.0 PAPER günlüğü ve klasik kırılım kontrolleri ayrı çalışmaya devam eder. Yeni modeller kâr kanıtı olarak mevcut journal sonuçlarını kullanmaz.

### Dağıtım kontrolü

Bu sürümün geliştirme ortamında BTC, ETH ve ICP GitHub Atom akışları okunabildi. Diğer 24 adres ağ geçidinde HTTP 403 döndürdü. Bu sonuç yayıncıların Northflank üzerinde erişilemez olduğunu göstermez. Canlı dağıtımdan sonra /haber ile her kaynağı kontrol edin. Yeni sürümün GitHub deployment kaydı, Northflank sayaçları, gerçek Telegram fotoğraf teslimatı ve yüklü çalışma ölçümleri ayrı doğrulanmalıdır.


## Atlas 5.0 — isteğe bağlı web araştırma ajanı

Varsayılan mod ücretsiz kaynaklara dayalı kurallı araştırmadır; LLM çağrısı yapılmaz.
OpenAI Responses API ile gerçek web araması ve muhakeme katmanı eklenmiştir.
Bu özellik ChatGPT Plus aboneliğinden ayrı API erişimi ve faturalandırma gerektirir.

Northflank **Runtime secrets** (yalnız kullanıcının maliyet onayı ile):
- OPENAI_API_KEY: ayrı proje anahtarı; GitHub, mesaj veya loglara yazılmaz.
- ATLAS_LLM_ENABLED=1: açıkça etkinleştirir. Yoksa hiçbir ücretli model çağrısı yapılmaz.
- ATLAS_LLM_DAILY_REQUESTS=12: kayan 24 saatte varsayılan 12 istek, üst sınır 48.
  Her istek en fazla 3 web aracı çağrısı ve 1800 çıktı tokeni ister.
  Bu istek sınırıdır; kesin USD maliyet sınırı değildir. API proje bütçesini ayrıca kontrol edin.
  Kalıcı /data diski yeniden dağıtımda sayaçların korunması için gereklidir.

Model: gpt-5.4-mini. Yalnızca doğrulanmış coin kimliği, güncel kamusal fiyat/teknik
verileri ve izinli haber/sosyal özetleri modele verilir; hesap/pozisyon/anahtar
verisi gönderilmez. Model gerçek web araması tamamlamalı ve alıntı sağlamalıdır.
Boş, ELE, eksik, hatalı veya eskimiş sonuçlar otomatik rapor olmaz.
15m+ majör uyarıları ve risk kontrollü PAPER senaryoları ayrı kalır.
X/Reddit'in tamamına erişim, her pump'ın tespiti ve strateji getirisi garanti değildir.

Telegram /ajan ile mod, son sonuç/hata, araştırma kapsamı ve istek sayısı kontrol edilir.
Web araştırma raporu ile kurallı rapor farklı başlık taşır. Gerçek emir gönderilmez.


## Atlas 5.2 — Gemini sohbeti

Gemini Hydrogen ile doğal dilde Türkçe Telegram sohbeti ve doğrulanmış
piyasa gözlemlerine model yorumu eklendi. Ayrı worker kullanır; mevcut
piyasa taraması, PAPER kayıtları ve /analiz komutları korunur.

Northflank Runtime secrets:
- GEMINI_API_KEY: Google AI Studio'da oluşturulmuş anahtar.
- ATLAS_GEMINI_ENABLED=1: kullanıcı açıkça etkinleştirmedikçe çağrı yoktur.
- ATLAS_GEMINI_DAILY_REQUESTS=20: varsayılan kayan 24 saat istek sınırı.
- ATLAS_GEMINI_AUTO=1: mevcut nitelikli erken araştırma raporlarına Gemini
  yorumu ekler (varsayılan; en fazla 8 otomatik istek/gün ve toplam sınırın
  yarısı). 0 yalnızca sohbeti bırakır.

Ücretsiz Google AI Studio projesi kullanın, faturalandırmayı etkinleştirmeyin.
Ücretsiz katmanda Google Search grounding yoktur; bu entegrasyon onu çağırmaz.
Model Atlas'ın mevcut kamuya açık Gate, CoinGecko ve haber araştırması
verilerini yorumlar; yeni web araması yaptığını iddia etmez. Sınırlı ücretsiz
kota, hizmet erişimi, kaynak gecikmeleri ve model kalitesi canlıda doğrulanmalıdır.
Google ücretsiz API kullanımında içerikleri ürün geliştirmede kullanabilir.
Telegram'a kişisel, finansal hesap veya gizli anahtar bilgisi yazmayın.
Sadece yetkili özel sohbetin doğal dil mesajları modele gönderilir. Son 8
konuşma mesajı (en çok 4 soru-cevap) runtime dosyasında tutulur; takip
sorularında önceki iki varlık hatırlanır. /sohbettemizle yerel hafızayı siler,
sağlayıcı kayıtlarını silmez.

Örnek: BANK ve MAGMA neden hareket ediyor? Sonrasında: Peki 15 dakikalık
yapı nasıl? /ajan komutu Gemini modunu, hatayı ve istek sayısını gösterir.
Model hatası ya da kota durumunda tarama sürer; otomatik raporlar mevcut
kanıt temelli kurallara geri döner. Model emir göndermez. Başarılı yazılım
testleri, canlı sağlayıcı erişimi veya piyasa performansı kanıtı değildir.


## Atlas 5.3 — free web research bridge

The existing opt-in ATLAS_GEMINI_ENABLED=1 now enables natural-language chat
through GROQ_API_KEY (preferred GPT-OSS 120B), or GEMINI_API_KEY. Provider errors
are reported; subsequent requests switch to Gemini during Groq backoff.
TAVILY_API_KEY adds basic public web search for selected early candidates and
chat questions. Explicit X/Twitter queries restrict results to indexed X domains.
No direct X firehose, private posts, or guaranteed coverage is implied.
Search snippets and publication dates are source candidates, not verified facts.
Sources and public market context are supplied to the model. Actual URLs returned
by search are appended to chat replies. Only public asset names, not raw user
chat text, are sent to the search provider; model providers receive the authorized
chat history and public research evidence. Do not send secrets or personal data.

Use free-tier accounts only and leave paid usage disabled. Existing shared model
request cap remains 20/day (up to 8 automatic). Tavily basic searches are capped
at 28/day, 900/rolling 31 days, 18 automatic/day and 3 automatic/hour. These are
local attempt limits, not a guarantee of zero bill; provider billing settings,
other clients and persistent runtime storage determine actual usage.
No additional key variables are necessary if all three are already present.
Check /ajan for provider, last successful Tavily search, quota and errors.
All trading remains PAPER. Live API availability, search quality and deployment
must be tested separately from fixture-based software tests.


## Atlas Listing Radar / OMO research

- Bithumb REST 15 s, Bybit REST 30 s, OKX REST 60 s; official sources only, backoff on failure. OKX documentation notes the response can lag ~5 minutes.
- Upbit private announcement WebSocket uses ATLAS_UPBIT_ACCESS_KEY and ATLAS_UPBIT_SECRET_KEY, with no trading or withdrawal permissions. Upbit only delivers real-time events, not snapshots. Do not log credentials. Unconfigured sources are not active.
- Enabled by default in Telegram worker mode; set ATLAS_LISTING_RADAR=0 to disable. Keep one worker with a persistent /data volume. Upbit explicitly parsed opening times in KST are rendered in TSİ; ambiguity is reported, not guessed. Reminders for confirmed times target 60/15/5 minutes before opening; latest received revision supersedes prior schedules. Telegram retry is at-least-once, not exactly-once.
- No LLM call is required for these alerts. No automatic orders. HTTP availability is not proof of actual delivery. Other exchanges and title formats are not yet comprehensively supported.
- OMO watch is a separate research message based on closed Gate proxy bars, 1H EMA20/50, 15m structure, and subsequent 5m retest. Broker spreads, size, account state, rules/add-ons and news restrictions still need manual verification; no real Maven positions or orders are read. FX currently supplies closes only, so no OHLC retest is inferred. No strategy profitability claim.
- Test: python -m unittest discover -s tests -p test_listing_omo.py -v

### Seçici 30 dakika radarı

ATLAS_LISTING_RADAR=1 ve mevcut özel Telegram ayarları ile çalışır. Binance CMS 48 katalog kontrolü 30 saniye hedefler. Hatalarda aralık uzar. Yeni duyuru bildirimi için mevcut 15 dakikalık tazelik sınırı geçerlidir. Eski veya eksik kaynaklar duyuru kaybına yol açabilir. Upbit anahtar gerektirir.

Hareket uyarısı için Gate aktif USDT vadeli kontratında son 60 kapalı dakika kesintisiz olmalıdır. Son 30 dk hacmi önceki yarım saatin en az 1,5 katı, fiyat artışı en az %1 olmalı. Altı 5 dk grubunda beş karşılaştırmanın en az dördünde hacim artmalı, ikinci 15 dk hacmi ve fiyatı da yükselmelidir. Tek dakika toplamın %35’ini aşarsa bildirim elenir. Aynı sembole saatte en fazla bir hareket alarmı gider.

Ek koşul olarak son 12 saatte kaydedilmiş listeleme veya olumlu gelişme adayı ya da güncel X/Reddit örneğinde artan ilgi gerekir. Başlık filtresi doğruluk veya fiyat etkisi garantisi vermez. Sosyal örnekleme doğrulanmış proje eşlemesi ve ATLAS_X_BEARER veya ATLAS_REDDIT_BEARER gerektirir. Kaynak başına dakikada en fazla bir aday örneklenir. İki 15 dk aralığında farklı yazar sayısı son aralıkta en az altı ve öncekinin en az iki katı olmalıdır. $ veya # etiketi ve proje adı aranır. İlgi artışı olumlu duygu anlamına gelmez. /kaynak örnekleme durumunu gösterir. Resmî listeleme, risk duyuruları ve açılış hatırlatmaları bağımsızdır. /katalizor eşleşen son haberleri gösterir.

### Çoklu zaman dilimi

/detay dört ana kontratı özetler. /detay BTC, /detay ETH, /detay XAU ve /detay XAG 15 dk, 1 saat ve 4 saat kapanışlarını, haber bağlamını ve varsa BLS takvimini verir. Metaller Gate vekil kontratıdır. Trend EMA20/50, RSI 14, BB 20 dönem ve 2 standart sapma kullanır. Bant genişliği önceki 60 ölçümün alt %20 diliminde ve daralıyorsa sıkışma işaretlenir. BOS önceki 20 mum aralığı dışına kapanıştır. CHoCH önceki kırılıma zıt BOS’tur. FVG son üç mumlu dengesizliklerden kapanışla aşılmamış en güncel alanı gösterir. Bu tanımlar başka göstergelerle farklı sonuç verebilir.

### Piyasa özeti

/piyasa güncel Gate BTC ve ETH vadeli fiyatlarını, yaklaşık 15 dakikalık hareketleri ve son saatteki doğrulanmış haberlerden olası etkileri gösterir. /yarin Türkiye saatine göre ertesi günün ABD BLS takvimini ve kaydedilmiş saatli açılışları listeler. Kapsam tüm ekonomi takvimi değildir.

Fiyat varsa saat başlarında özet, 21.00 TSİ civarında ertesi günün takvimi gönderilir. Saat başı özet penceresi dışında BTC 15 dakikada iki yönde de en az %1,5 değişirse yarım saatlik zaman dilimi başına bir ek uyarı kuyruklanır. Fiyat geçmişi yeniden başlatmada sıfırlanır. Bu özetler model anahtarı gerektirmez.
