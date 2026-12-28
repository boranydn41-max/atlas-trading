# Atlas Intelligence 4.0 · PAPER

Northflank için tek kopyalı Python 3.12 arka plan servisi. Gerçek emir göndermez. Gate özel anahtarı gerekmez. Araştırma puanı kâr olasılığı değildir.

## Northflank

1. Önce çalışan sürümün veri birimini yedekleyin. Aynı Telegram botunu kullanan eski servisi durdurun. Aynı veri dizininde yalnızca bir çalışan kullanın.
2. Depo kökünde Dockerfile ile derleyin. Başlangıç komutu imajda tanımlıdır. Hedef 0,2 vCPU ve 512 MB RAM. Kalıcı diski /data dizinine bağlayın. Disk yoksa yeniden dağıtımda bakiye, geçmiş ve önbellek kaybolabilir.
3. Northflank çalışma zamanı sırlarına ATLAS_TG_TOKEN ve ATLAS_TG_CHAT ekleyin. Özel sohbet açıp sayısal kullanıcı kimliğinizi kullanın. ATLAS_RESEARCH_ONLY=1 yalnız veri toplama modudur. Telegram ve bildirime bağlı PROP takibi kapalı kalır.
4. İlk açılışta intelligence-4.0 | PAPER kaydını, ardından dakika sayaçlarını ve /data/runtime/atlas.json zamanını izleyin. /durum, /grafik BTC 5m, /makro, /tekrar, /tekrar BTC ve /prop ile kontrol edin. Bekleyen veya eski veri bir teyit sayılmaz.
5. CPU, RAM, disk, Telegram gecikmesi, Gate kota hataları ve güncel kontrat kapsamını izleyin. İlk 180 günlük geçmiş taraması kademelidir. Kapsama, çevrim süresi ve canlı yük garantisi yoktur. Sorun olursa yeni kopyayı durdurup önceki imaj ve yedeğe dönün.

## Kaynaklar ve bildirimler

Gate genel REST ve WebSocket, CoinGecko Global, DexScreener, Gate duyuruları, BTC/ETH/ICP sürüm kayıtları, FED, ECB, FRED ve BLS ağ erişimi gerektirir. COINGECKO_DEMO_KEY, ATLAS_X_BEARER ve ATLAS_REDDIT_BEARER isteğe bağlıdır. Sosyal örnekler haber teyidi sayılmaz. Kilit açılımı ve ortaklık taraması erişilebilen duyurularla sınırlıdır. Kapsamlı token takvimi yoktur.

Rutin araştırma en fazla 30 dakikada bir gönderilir. EARLY PUMP, PUMP LONG ve MOMENTUM LONG için en az 85 puanlı, gerekli kontrolleri tam ve engelsiz yeni veya güçlenmiş adaylar iki dakikalık ayrı sınır kullanır. PAPER kırılımı ayrıca 5m kapanışı ve sonraki 1m teyidi ister. /yardim komutları listeler.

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
docker build -t atlas-intelligence:4.0 .
```

Kartlar için DejaVu Sans gereklidir. Kurumsal CA kullanılan derleme ortamlarında Docker BuildKit ile --secret id=build_ca,src=/etc/ssl/certs/ca-certificates.crt kullanılabilir. TLS denetimi açık kalır.
