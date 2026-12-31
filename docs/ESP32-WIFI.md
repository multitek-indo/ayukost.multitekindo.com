# Pemulihan Wi-Fi AyuKost WSS 1.0.3

Gunakan [ZIP Arduino IDE 1.0.3](../firmware/src/AyuKost_WSS_1.0.3_Arduino_IDE.zip) untuk ESP32 klasik. Sumber utamanya tetap [AyuKost V1.0.cpp](../firmware/src/AyuKost%20V1.0.cpp). Target PlatformIO `main.cpp` terpisah. Gunakan [server 1.2.3](RELIABILITY-R03.md) sebelum menguji mode HARDWARE. Versi sebelumnya tidak mengirim ID sesi pada SET.

## Pemasangan satu papan LAB

1. Gunakan ESP32 uji tanpa beban, nomor kamar khusus dan broker LAB terisolasi. Simpan salinan privat `ayukost_config.h` lama. Instal esp32 3.2.1, WiFiManager 2.0.17 dan ArduinoJson 7.3.1.
2. Ekstrak ZIP ke folder baru. Salin kembali header pribadi tersebut atau isi contoh sesuai [petunjuk](../firmware/PETUNJUK.txt). Sandi portal wajib unik, 8–63 karakter. Nilai contoh `GANTI_PASSWORD_AP` akan mengunci portal. Jangan menaruh sandi router di source.
3. Buka `AyuKost_WSS.ino`, pastikan `BENCH_MODE=true`, pilih papan yang sesuai, Verify lalu Upload. Pertahankan skema partisi dan NVS lama. Jangan menghapus seluruh flash jika ingin migrasi otomatis.
4. Buka Serial Monitor 115200. Periksa versi, mode dan nomor kamar. Koneksi awal ditunda 250 ms per urutan kamar, hingga 14,75 detik untuk kamar 60. Jika belum ada profil terverifikasi, firmware mencoba profil SDK milik 1.0.1 bila tersedia.
5. Tanpa profil, hubungkan HP ke AP sesuai nomor kamar, misalnya `AyuKost-01`, lalu buka http://192.168.4.1/ dan pilih **Configure WiFi**. Untuk mengganti jaringan, tunggu startup selesai lalu tahan BOOT (GPIO 0) sekitar 5 detik hingga log `[WiFi] Setup AP` muncul. Lepaskan tombol. Jangan menahan BOOT ketika reset atau menyalakan papan.
6. Setelah mengirim formulir, lihat Serial Monitor. Tunggu `[WiFi] Profile verified` pada pendaftaran pertama, migrasi, atau penggantian profil. Pada boot berikutnya dengan profil terverifikasi, cari `[WiFi] Got IP` dan `[MQTT] Subscription ready`. Lanjutkan [pemeriksaan jalur dan uji ping](DIAGNOSTIK-LAPANGAN.md) dari Super Admin.

## Aturan pemulihan

| Keadaan | Tindakan firmware |
|---|---|
| Profil tersedia, router mati atau belum siap | Tetap di mode klien. Maksimal 15 detik per percobaan, jeda 10 detik antarpercobaan. Setelah tiga kegagalan matikan dan aktifkan ulang radio, baca ulang NVS dan coba profil cadangan bila ada. Bergantian tiap tiga kegagalan. |
| Belum ada profil | Buka portal. Batas 180 detik dihitung sejak portal dimulai. Lalu lintas HP tidak memperpanjang batas. Setelah portal tertutup, tunggu 10 detik lalu buka lagi jika belum ada profil. |
| Portal manual tanpa perubahan | Kembali ke profil utama saat portal berakhir. Menahan tombol terus-menerus hanya memicu satu pembukaan. |
| Jaringan baru gagal mendapat IP atau kehilangan IP saat validasi | Batalkan kandidat. Kembali ke profil sebelumnya, atau buka lagi portal bila belum ada profil. |
| IP baru stabil 30 detik dan waktu berhasil disinkronkan | Periksa kesesuaian profil aktif. Simpan jika berbeda. Jam lama yang masih valid belum memenuhi syarat sinkronisasi baru. |
| Kandidat mendapat IP tetapi NTP tidak berhasil selama 90 detik | Kembali ke profil sebelumnya bila ada. Pada pemasangan pertama tanpa alternatif, pertahankan koneksi dan tunggu NTP tanpa mengesahkan profil. Periksa DNS dan UDP 123 ke peladen waktu atau buka portal secara manual. |
| ISP, NTP atau EMQX bermasalah pada profil tersimpan, IP masih tersedia | Pertahankan Wi-Fi. Periksa keberhasilan NTP, WSS, akun dan izin topik secara terpisah. Tidak ada reboot Wi-Fi akibat MQTT putus. |
| Profil tersedia namun tidak mendapat IP selama 5 menit | Hanya mode BENCH yang meminta restart penuh. Siklus berulang sampai berhasil. Mode hardware terus mencoba melalui radio. |
| Task jaringan tidak memperbarui heartbeat selama 5 menit | Loop utama melaporkan kegagalan. Hanya BENCH yang melakukan restart. Mekanisme ini memerlukan loop utama tetap berjalan. Jika task macet di mode hardware, diperlukan penanganan teknisi. |

Batas waktu diperiksa oleh task. Pemrosesan HTTP yang sedang berlangsung bisa menunda penutupan sampai fungsi pustaka kembali. NTP membuktikan jalur ke peladen waktu pada saat itu. Status broker tetap diperiksa secara terpisah. Ketika BENCH reboot, status relay simulasi kembali OFF. Mode HARDWARE menunggu SET baru yang cocok dengan sesi sesudah boot. Selama server tidak terjangkau, keluaran setelah boot tetap OFF.

## Data dan pemulihan

- `ayu_wifi/profile` menyimpan konfigurasi utama, `ayu_backup/profile` menyimpan konfigurasi utama sebelumnya. Firmware memeriksa ukuran, versi, tanda validasi dan CRC. Sebelum mengganti profil, firmware menulis dan membaca kembali cadangan bila diperlukan. Saat penyimpanan gagal, firmware mencoba lagi setelah 10, 30, dan 120 detik. Jika tetap gagal, ulangi konfigurasi setelah memeriksa NVS. Reconnect dan penggunaan cadangan rutin tidak merotasi profil. Ruang `ayukost` milik relay tetap terpisah.
- CRC memeriksa kerusakan data. Firmware ini tidak menambahkan enkripsi NVS. Perlakukan papan, cadangan flash, dan header konfigurasi sebagai data privat. Kredensial Wi-Fi tidak dikirim lewat MQTT. Pada pergantian pemilik, perhatikan juga salinan lama di penyimpanan SDK.
- Untuk kembali ke [1.0.1](../firmware/src/AyuKost_WSS_1.0.1_Arduino_IDE.zip), hentikan uji, gunakan header privat yang sesuai, lalu upload paket lama pada papan LAB. Versi lama memakai penyimpanan Wi-Fi SDK dan mungkin memerlukan konfigurasi ulang. Mengunggah versi lama tidak menghapus dua profil 1.0.3.

## Uji penerimaan fisik sebelum perluasan

| Uji satu papan | Bukti yang dicatat |
|---|---|
| Migrasi dan siklus daya setelah verifikasi | Versi, kamar, log verifikasi pertama, koneksi ulang tanpa portal dan 3/3 ping sesuai. |
| Router terlambat menyala dan mati lebih dari lima menit | Waktu join, reset radio, reboot BENCH, pemulihan otomatis dan ID ping yang baru. |
| Portal diakses berulang dan sandi baru salah | Portal tidak diperpanjang oleh akses web. Profil lama masih berfungsi setelah reboot. |
| Jaringan kedua terverifikasi, kemudian dimatikan | Profil cadangan digunakan setelah tiga percobaan. Periksa bahwa kamar lain tetap online. |
| IP tersedia, internet terputus dan broker LAB terputus secara terpisah | Wi-Fi tetap terhubung. Cocokkan Serial Monitor, log broker dan hasil diagnostik dashboard. |

Catat hasil per kamar sebelum mengaktifkan lebih banyak papan. Jalankan `python3 firmware/package_wss.py --check` untuk memeriksa isi ZIP dan `python3 -m unittest discover -s tests -p test_wifi_recovery.py -v` untuk logika dengan jam serta I/O simulasi. CI mengompilasi ZIP untuk ESP32 klasik. Uji tersebut belum mengukur sinyal, flash fisik, pemadaman atau kontak relay.
