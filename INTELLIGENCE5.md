# Atlas Intelligence 5.0 preview

PAPER ve araştırma sürümü. Otomatik sinyal kapsamı artık yalnızca Atlas teknik modellerinin ileri test filtresini geçen kripto senaryolarıdır. Risk, takvim, tazelik ve pozisyon sınırları ayrıca uygulanır. PROP araştırması, 2.000 USD başlangıçlı ayrı defter ve var olan kayıtlar korunur. Kendi doğrulama geçmişi olmayan PROP sonuçları otomatik teyitli sinyal olarak gönderilmez. Eski PAPER denemeleri model onayı anlamına gelmez.

## Telegram

Ana metin HTML sendMessage ile iletilir. Teslim yanıtı runtime/telegram.json içine yazılırken bağımsız grafik işi aynı kayda eklenir. Grafik yalnız eşleşen kapanışlardan üretilir. İlgili komutlar /bildirim, /strateji, /kaynaklar, /audit, /scalp, /shortterm, /midterm ve /longterm. Önceki komutlar korunur. Telegram yanıtının kaybolduğu ağ zaman aşımlarında tekrar gönderim yerine belirsiz teslim kaydı tutulur. Uzak kabul ve yerel kayıt arasında süreç ölürse tek teslim garantisi yoktur.

## Araştırma sınırları

| Vade | Kapanışlar | Tetik | Gözlem süresi |
| --- | --- | --- | --- |
| Scalp | 1m 3m 5m 15m | Hacimli kırılım | 15 dk |
| Short | 5m 15m 30m 1h | VWAP ve retest | 4 saat |
| Mid | 1h 4h 1d | BOS ve ADX | 3 gün |
| Long | 4h 1d 1w | RSI ve trend | 21 gün |

3m ve UTC pazartesi başlangıçlı 1w serileri son dört eksiksiz dönemden hesaplanır. Daha yüksek zaman dilimleri aynı yönde olmalıdır. Vade gözlemleri yalnız araştırmadır. Ayrık kotasyon örnekleri aradaki TP ve SL sırasını ispatlamaz. Maliyet, gözlemdeki spread, ücret, 10 USD defter kayması ve mevcut mutlak funding oranının dönem sayısıyla çarpımından oluşan senaryodur. Gerçekleşmiş komisyon veya funding kaydı değildir.

runtime/validation.sqlite içindeki trials eski kararları korur. Yeni tablolar horizon_samples, horizon_closes, rejected ve audit_baseline. Üç ileri test bloğunda eğitim ve test ortalamaları pozitif, örnek sayısı en az 60 ve sonuç kapsamı en az %80 olmalıdır. Araştırma oranları işlem başınadır ve yıllıklaştırılmaz. Drawdown sıralı örneklerden türetilir. Eşzamanlı portföy özserisi değildir. /audit bir ila iki saat arayla gözlenen en az %10 yükselişleri ve risk/plan retlerini örnekler. Eksik kapsama ve olaylar arasındaki hareketler nedeniyle tam piyasa sayımı değildir.

## Northflank kontrol listesi

1. Mevcut /data biriminin kalıcı olduğunu panelden kontrol et. Çalışan servisin tutarlı yedeğini al. Bot sırlarını sadece runtime secrets içinde koru. Test kopyasına üretim tokeni verme.
2. Python 3.12 ile python -m compileall -q . ve python -m unittest discover -s tests -v çalıştır. Docker build için docker build -t atlas-preview . kullan.
3. İzole bir test birimiyle ATLAS_RESEARCH_ONLY=1 kullan. Bir yeniden başlatma sonrasında SQLite kayıtlarını ve runtime dosyalarını karşılaştır. Mount noktası kaydı tek başına kalıcılık ispatı sağlamaz.
4. status.budget, status.deepStats, status.restHealth, status.validation ve status.horizonStats alanlarını kontrol et. 0,2 vCPU ve 512 MiB planında tam yük testi yap. Ek ücretli kaynak oluşturma.
5. Yalnız inceleme ve kabul sonrasında main CI/CD akışına al. Eski polling çalışanını durdurup tek kopya başlat. Telegram HTML metni ve bağımsız grafik makbuzlarını doğrula. Sorunda önceki imaja dön ve /data birimini koru.
