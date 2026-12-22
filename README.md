# WinSound

Bilgisayar ile iPhone arasında Wi-Fi üzerinden ses aktarımı.

- **PC → Telefon:** Bilgisayarda çalan sesi telefonda dinle. Telefona uygulama kurmak gerekmez; Safari'den açılır, "Ana Ekrana Ekle" ile uygulama gibi kullanılır. Düşük gecikmeli (~0.1 sn) ve içinde gecikme testi var: ağına göre sesin bozulmadığı en küçük tamponu bulup uygular.
- **Telefon mikrofonu → PC:** iPhone'un mikrofonu bilgisayarda normal bir mikrofon gibi seçilir (Discord, oyun, toplantı).
- **Telefon → PC:** Bilgisayar, iPhone'un AirPlay listesinde hoparlör olarak görünür.

## Ubuntu 22.04

Terminale yapıştır:

```bash
wget -qO- https://raw.githubusercontent.com/Edmorne/WinSound/main/ubuntu/install.sh | bash
```

Kurulunca ikisi de bilgisayar açılınca kendiliğinden çalışır. Telefonda açılacak adres kurulumun sonunda yazar.

| Komut | Ne yapar |
|---|---|
| `winsound durum` | Çalışıyor mu, adres ne |
| `winsound guncelle` | En son sürüme günceller |
| `winsound isim "Yeni Ad"` | AirPlay'de görünen adı değiştirir |
| `winsound yeniden` | Yeniden başlatır |
| `winsound log` | Kayıtları izler |

Kaldırmak: `bash ~/.local/share/winsound/uninstall.sh` (veya depodaki `ubuntu/uninstall.sh`).

Ses yakalama PulseAudio/PipeWire "monitor" kaynağından, AirPlay alıcısı `shairport-sync` ile yapılır.

## Windows

1. Python 3 kur, sonra bu klasörde:
   ```
   python -m venv .venv
   .venv\Scripts\pip install pyaudiowpatch aiohttp cryptography
   ```
2. `WinSound.bat` ile başlat, telefonda pencerede yazan adresi aç.
3. AirPlay alıcısı için: `winget install leapbtw.uxplay`

4. Telefon mikrofonu için sanal ses kablosu gerekir: Steam kuruluysa "Steam Streaming Microphone" kendiliğinden kullanılır, yoksa [VB-CABLE](https://vb-audio.com/Cable/) kur.

## Telefon mikrofonu

1. Sayfada **Mikrofonu aç**'a bas; https adresine geçer. Safari ilk seferde güvenlik uyarısı gösterir (sertifikayı bilgisayarın kendisi üretir): **Ayrıntıları Göster → bu web sitesini ziyaret et**.
2. Tekrar **Mikrofonu aç**'a bas ve mikrofona izin ver.
3. Bilgisayardaki programda sayfada yazan mikrofonu seç.

## Telefonda kullanım

1. Safari'de bilgisayarın adresini aç (ör. `http://192.168.1.50:8765`).
2. **Paylaş → Ana Ekrana Ekle** ile kısayol yap.
3. **Gecikme testi**'ne bas; en uygun tampon bulunup uygulanır.
