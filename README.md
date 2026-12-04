# DODNI // Yatırım

Banka döviz ve kıymetli maden portföyü için masaüstü istemcisi (Python), web/PWA arayüzü (Vercel) ve bulut senkronizasyonu (Supabase) sunan yatırım takip uygulaması.

## Özellikler
- **Masaüstü Uygulaması:** Python ile geliştirilmiş, PyInstaller ve Inno Setup ile paketlenmiş Windows kurulum sihirbazı (`DODNI_Yatirim_Kurulum.exe`).
- **Web ve PWA:** Mobil cihazlarda ve masaüstü tarayıcılarda adres çubuğu olmadan tam ekran çalışabilen arayüz (`dodni-yatirim.vercel.app`).
- **Canlı Kur Servisi:** Vercel üzerindeki `/api/kur` uç noktasıyla döviz ve kıymetli maden kurlarının güncellenmesi.
- **Bulut Eşitleme:** Supabase veritabanı ve Row Level Security (RLS) altyapısıyla cihazlar arası portföy senkronizasyonu.

## Kurulum ve Kullanım
1. **Windows Kurulumu:** Sağ paneldeki **Releases** bölümünden `v1.0` sürümüne girip `DODNI_Yatirim_Kurulum.exe` dosyasını indirerek kurabilirsin.
2. **Web / PWA:** `https://dodni-yatirim.vercel.app` adresini açıp tarayıcı menüsünden **Uygulamayı yükle** veya **Ana Ekrana Ekle** seçeneğini kullanabilirsin.
