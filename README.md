# DODNI // Yatırım

Banka döviz ve kıymetli maden portföyü için masaüstü istemcisi (Python), web/PWA arayüzü (Vercel) ve bulut senkronizasyonu (Supabase) sunan yatırım takip uygulaması.

## Özellikler
- **Masaüstü Uygulaması:** PyQt5 ile geliştirilmiş, PyInstaller ve Inno Setup ile paketlenmiş Windows kurulum sihirbazı.
- **Web ve PWA:** Mobil cihazlarda ve tarayıcılarda tam ekran, çevrimdışı açılabilen arayüz (`dodni-yatirim.vercel.app`).
- **Canlı Kur Servisi:** Vercel üzerindeki `/api/kur` uç noktasıyla döviz ve kıymetli maden kurları.
- **Bulut Eşitleme:** Supabase + Row Level Security. Cihazlar arasında veri farkı olduğunda hangi verinin korunacağı sorulur.
- **Gerçekleşen Kâr/Zarar:** Satışlarda, satıştaki banka alış kuru ile ağırlıklı ortalama maliyet arasındaki fark hesaplanır.
- **Geçmiş Tarihli İşlem:** İşlemler tarih sırasına göre hesaplanır; yetersiz bakiyeyle satış engellenir.
- **Hedef Kur Alarmları:** Seçili bankaya göre kurulur, otomatik kur güncellemesiyle (5/15/30 dk) kontrol edilir.

## v1.2 Yenilikleri
- Masaüstü tarih seçici, açılır takvim ve ay menüsünün koyu temada beyaz üstüne beyaz görünme sorunu düzeltildi
- Masaüstüne Aydınlık / Karanlık tema geçiş butonu eklendi (cihaza özel saklanır, bulut çakışması oluşturmaz)
- Canlı Kurlar tablosunda 12 varlığın tamamı (`XPD` dahil) varsayılan pencerede kesilmeden görünüyor

## v1.1 Yenilikleri
- Bulut çakışmasında onay penceresi (veri kaybı önlendi), açılışta otomatik bulut kontrolü
- İşlem tarihi seçimi, satış miktarı kontrolü, gerçekleşen K/Z kartı ve sütunu
- Mobilde Japon Yeni (100 Yen) ve Suudi Riyali kur hesabı düzeltildi
- Veriler artık `%APPDATA%\DODNI_Yatirim\data` klasöründe (eski veriler otomatik taşınır)
- Bulut oturumu Windows DPAPI ile şifreli saklanır
- Silme onayı, hata yakalayıcı, yasal uyarı ve "tahmini kur" etiketleri

## Kurulum ve Kullanım
1. **Windows:** Sağ paneldeki **Releases** bölümünden en güncel `DODNI_Yatirim_Kurulum_v1.2.exe` dosyasını indirip kurun.
2. **Web / PWA:** `https://dodni-yatirim.vercel.app` adresini açıp tarayıcı menüsünden **Uygulamayı yükle** veya **Ana Ekrana Ekle** seçeneğini kullanın.
3. **Android (TWA / APK):** Uygulama **PWABuilder / Trusted Web Activity (TWA)** uyumludur (`icon-192.png`, `icon-512.png`, `sw.js` ve `.well-known/assetlinks.json` hazırdır). Paket adı: `app.vercel.dodni_yatirim.twa`. Doğrulama dosyası sayesinde APK kurulduğunda tarayıcı adres çubuğu olmadan tam ekran uygulama olarak açılır.

## Yasal Uyarı
Bu uygulama yalnızca kişisel takip amacıyla geliştirilmiştir; bankalar veya Yahoo Finance ile resmi bağlantısı yoktur. Banka kurları, sabitlenmedikçe makas ayarına göre hesaplanan tahmini değerlerdir. Yatırım tavsiyesi değildir.
