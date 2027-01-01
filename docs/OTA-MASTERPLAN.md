# AyuKost 1.3.0-lab · Pembaruan ESP32 jarak jauh

**Status PARTIAL.** Dashboard dan firmware tersedia untuk pengujian terisolasi. OTA produksi tetap nonaktif. Pertahankan perangkat yang melayani kamar sampai seluruh uji fisik dan persetujuan rilis selesai.

## Coba dashboard tanpa papan

Pakai Linux atau WSL, Python 3.12 dan checkout terpisah dari instalasi aktif. Jalankan dari akar repo pada branch `feat/ayukost-v1.3.0-ota-management`.

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt httpx==0.28.1
.venv/bin/python tests/ota_demo.py
```

1. Buka [dashboard simulasi lokal](http://127.0.0.1:18961) pada mesin tersebut. Masuk sebagai `admin` dengan sandi acak yang muncul di terminal. Jangan bagikan sandinya.
2. Pilih **Administrasi → Firmware OTA → Pilih papan**. Gunakan rilis 1.0.5 dan kamar virtual 01 dengan firmware 1.0.4.
3. Klik **Mulai unduhan**. Tunggu sekitar 10–20 detik hingga **Siap diaktifkan**. Bisa juga menguji **Batalkan** sebelum aktivasi.
4. Klik **Aktifkan**, ketik nomor kamar dan konfirmasi **Aktifkan dan reboot**. Lihat **Riwayat** hingga status **Berhasil**. Gunakan **Perbarui status** jika perlu.
5. Tekan Ctrl+C untuk mengakhiri demo. Mulai ulang untuk mendapatkan simulasi baru.

Demo hanya mendengarkan di loopback. Jika demo berada di mesin LAB lain, jalankan `ssh -N -L 18961:127.0.0.1:18961 pengguna@host-lab` dari laptop, lalu buka alamat yang sama. Jangan membuka port ke publik. Demo menggunakan database sementara, berkas sintetis dan satu papan virtual. Publisher jaringan diganti di dalam proses uji. Pengunggahan rilis serta mutasi lain dibatasi. Demo tidak masuk installer.

## Alur pembaruan yang diimplementasikan

1. Papan lama WSS 1.0.3 memerlukan commissioning USB sekali. Identitas kamar dan kredensial masuk ke NVS `ayu_device/config` skema 1. Record lama yang rusak atau berbeda memerlukan penanganan lokal. Profil Wi-Fi, catatan relay dan log OTA memiliki namespace terpisah. CRC mendeteksi kerusakan data. NVS dan flash perlu proteksi fisik.
2. Mesin build offline menghasilkan aplikasi universal untuk ESP32 klasik dengan pin feedback, kunci publik dan origin HTTPS LAB tetap. Identitas kamar dibaca dari NVS. Simpan kunci privat dan binary commissioning hanya di tempat privat. Perubahan pin atau kunci memerlukan rencana migrasi.
3. Super Admin mengunggah tiga berkas. Server memverifikasi tanda tangan P-256/SHA-256 atas JSON kanonis, metadata, header aplikasi, marker universal, ukuran dan digest. Publikasi memakai direktori privat, berkas mode 0600, fsync dan rename. ID rilis tidak boleh ditimpa. Pemeriksaan marker membantu mencegah salah berkas, penanda tersebut tidak membuktikan kualitas firmware.
4. Satu channel MQTT yang sudah ada mengirim `op=ota` melalui `ayukost/v1/NN/cmd`, QoS 1 tanpa retain. Balasan melalui `ayukost/v1/NN/state` hanya diambil dari PING yang cocok dan masih berlaku. PING tetap hanya membaca status. SET dan ACK relay memiliki jalur sendiri. Perintah membawa ID, kamar, perangkat, board, sesi, job, rilis, revisi, urutan persisten serta waktu berlaku 12 detik. ACL broker wajib mencegah pengguna lain menulis perintah dan memalsukan balasan.
5. Worker OTA memeriksa tanda tangan, rentang versi, pin, kapasitas dan skema. ESP32 mengambil aplikasi melalui HTTPS dengan tiket sekali pakai, sertifikat CA dan origin tetap tanpa redirect. Data ditulis dalam potongan maksimal 2048 byte ke slot aplikasi nonaktif dengan batas waktu. Saat unduhan selesai, SHA-256 dan validasi aplikasi harus lulus. Bootloader dan tabel partisi tidak diubah oleh OTA.
6. Super Admin menyetujui aktivasi terpisah per kamar. Dashboard memerlukan konfirmasi kamar. Server menolak saat override manual aktif, kontak melaporkan ON, output atau target menyala, atau identitas berubah. Selama aktivasi belum tuntas, override baru ditahan. Firmware memeriksa kembali hash dari flash, izin HTTPS sekali pakai yang terikat job dan sesi, batas waktu dan relay OFF. Hanya setelah intent persisten tersimpan, firmware memilih slot dan reboot.
7. Pada boot tertunda, hook `verifyRollbackLater` menunda persetujuan bawaan Arduino. Firmware memeriksa konfigurasi, slot, digest, peluang rollback, penyimpanan relay, output awal OFF dan PING MQTT. SET ditahan saat uji mandiri. Batas uji 110 detik dan timer restart 115 detik. Kesuksesan dilaporkan setelah validasi eksplisit. Server meminta sesi boot baru, firmware dan ID job yang sesuai. Kehilangan daya saat transisi bisa menghasilkan status tidak pasti.
8. Satu papan pertama per rilis harus berhasil. Administrator dapat memilih papan berikutnya satu per satu, hingga tiga job aktif total. Status gagal, rollback atau tidak pasti menghentikan langkah baru rilis tersebut. Papan yang telanjur menerima izin reboot tidak bisa ditarik kembali. Kegagalan nyata memerlukan investigasi dan rilis dengan versi baru.

## Batas otorisasi dan pemulihan

- OTA mati secara default. Server hanya mengizinkan mode LAB, HTTPS, broker TLS yang ditentukan dan pasangan kamar serta ID board yang terdaftar. Konfigurasi ditolak di direktori produksi standar atau dengan nama broker produksi yang dikenal. Pakai broker, DNS, akun, CA tepercaya dan jaringan LAB tersendiri. Pembatasan nama host tidak dapat mengidentifikasi semua alias jaringan.
- Server menyimpan job dan audit revisi di `$AYUKOST_DATA/ota-lab/jobs.sqlite3`. Berkas rilis berada di `ota-lab/releases`. Data ini terpisah dari SQLite sewa. Backup reguler aplikasi belum memasukkan data OTA. Simpan salinan konsisten database job, rilis dan kunci publik sebelum mengganti server LAB. Pemulihan database lama dapat menyebabkan nomor urut ditolak papan. Hindari menghapus NVS untuk mengulang job.
- Saat server hidup kembali, antrean yang belum dikirim dibatalkan. Job lain yang masih berjalan masuk `unknown`. Pembatalan setelah perintah dikirim harus dikonfirmasi papan. **Cocokkan status** mengambil bukti terbaru dari papan yang sama. Tidak ada pengiriman otomatis ulang. Jika identitas, urutan, sesi, status boot atau revisi tidak dapat dibuktikan, hentikan uji dan periksa langsung melalui serial. Penggantian aplikasi server tidak mengubah slot boot ESP32.
- API Super Admin memakai sesi, validasi origin dan header aplikasi yang sama. `GET /api/ota` menampilkan status. `GET/PUT /api/ota/releases` mengelola rilis. `POST /api/ota/jobs` memulai unduhan. `GET /api/ota/jobs/{id}` menampilkan audit. Aksi POST per job meliputi `activate`, `cancel` dan `reconcile`. Dua endpoint perangkat menerima token Bearer terpisah pada `/api/ota/image/{id}` dan `/api/ota/permit/{id}`. Jangan log header Authorization, payload MQTT atau cookie. Nonaktifkan cache dan transformasi binary pada proxy.
- Manifest bertanda tangan mengikat konten aplikasi. Broker TLS, ACL dan endpoint HTTPS tetap bagian dari kepercayaan sistem. Belum ada pembuktian perangkat dengan kunci hardware, proteksi terhadap akses fisik, secure boot atau rotasi kunci jarak jauh di tahap ini.

## Uji LAB pada satu perangkat terpisah

**Syarat awal** gunakan papan cadangan, beban utama terisolasi, jaringan uji, akses USB untuk pemulihan, serta pengawasan teknisi. Reboot dapat memutus daya. Pastikan kondisi aman dengan pengukuran independen. Laporan GPIO25 dan kontak saja tidak membuktikan ketiadaan tegangan.

1. Catat serial board, ukuran flash, heap bebas saat WSS aktif, skema partisi, bootloader, polaritas relay dan pin feedback. Contoh pengujian build menggunakan ESP32 klasik, Arduino-ESP32 3.2.1, WiFiManager 2.0.17, ArduinoJson 7.3.1, flash 4 MB dan Minimal SPIFFS dengan dua slot 1.966.080 byte. Ini konfigurasi uji. Verifikasi partisi yang benar-benar terpasang sebelum flash USB. Perubahan partisi berisiko menghapus konfigurasi.
2. Siapkan kunci ECDSA P-256 terenkripsi secara offline, ekspor public key PEM. Simpan private key di luar Git, server, browser dan firmware. Gunakan file konfigurasi kamar privat berdasarkan `firmware/src/ayukost_config.example.h` dan ganti broker dengan endpoint WSS LAB, akun unik dan semua sandi contoh.
3. Buat sketch di luar checkout. Contoh berikut mengasumsikan variabel `LAB` menunjuk direktori privat absolut, file kunci sudah ada dan `ota.lab.example` telah diganti dengan host HTTPS LAB yang valid. Contoh awal hanya untuk unduh dan pembatalan.

```bash
python firmware/prepare_ota.py commission --isolated-hardware-lab \
  --config "$LAB/room01.h" --public-key "$LAB/public.pem" \
  --origin https://ota.lab.example --version 1.0.4 --pin -1 --output "$LAB/usb"
python firmware/prepare_ota.py universal --isolated-hardware-lab \
  --public-key "$LAB/public.pem" --origin https://ota.lab.example \
  --version 1.0.5 --pin -1 --output "$LAB/universal"
arduino-cli compile --fqbn esp32:esp32:esp32:PartitionScheme=min_spiffs \
  --output-dir "$LAB/bin" "$LAB/universal/AyuKost_OTA"
python firmware/sign_ota.py --private-key "$LAB/signing.pem" \
  --application "$LAB/bin/AyuKost_OTA.ino.bin" --version 1.0.5 \
  --minimum 1.0.4 --pin -1 --output "$LAB/signed"
```

4. Sketch `usb/AyuKost_OTA/AyuKost_OTA.ino` untuk commissioning lokal memakai GPIO25 aktif HIGH. Pin `-1` berarti feedback nonaktif. Pilih 32 atau 33 hanya dengan masukan kontak terisolasi yang sesuai. Gunakan opsi pin sama untuk kedua build dan penandatanganan. ZIP WSS 1.0.3 tetap untuk jalur lama. Jangan unggah binary commissioning, bootloader, partisi atau merged.
5. Server LAB terpisah menggunakan `AYUKOST_DATA` privat di luar direktori produksi, satu worker, proxy TLS, `AYUKOST_HTTPS=1`, `AYUKOST_HOSTS` yang sesuai, `AYUKOST_OTA_LAB=1`, `AYUKOST_OTA_LAB_BROKER` berupa hostname, dan `AYUKOST_OTA_LAB_BOARDS` misalnya `1=001122334455` dengan ID asli. Tempatkan public key di `$AYUKOST_DATA/ota-lab/public.pem` dalam direktori 0700. Pengunci monitor server akan memblokir job. Jangan mengubah pengunci VPS produksi. Akun MQTT board hanya boleh membaca cmd dan menulis state kamar tersebut. Akun hub memerlukan arah sebaliknya.
6. Di **Firmware OTA → Tambah rilis**, pilih `firmware.bin`, `manifest.json` dan `manifest.sig` dari direktori rilis hasil penandatanganan. Uji tolak, unduh, batal dan gangguan lebih dulu. Aktivasi terkunci secara independen pada server dan firmware. Pengujian aktivasi terkontrol memerlukan build baru dengan `--allow-lab-activation` pada papan LAB dan `AYUKOST_OTA_LAB_ACTIVATION=1` pada server LAB saja. Perubahan profil build menghasilkan binary berbeda, gunakan versi baru untuk rilis yang sudah pernah dipublikasikan.

## Daftar penerimaan fisik

| Uji | Bukti yang diperlukan | Status |
|---|---|---|
| USB dan NVS | Identitas unik, Wi-Fi tersimpan, CRC rusak ditolak, tidak tertukar antarkamar | UNVERIFIED |
| Flash dan heap | Ukuran kedua slot terukur, heap minimum saat WSS dan HTTPS, watermark stack dan durasi unduh | UNVERIFIED |
| Kehilangan Wi-Fi, listrik atau pembatalan saat unduh | Aplikasi lama tetap boot, tidak ada aktivasi spontan, job dapat diperiksa | UNVERIFIED |
| Aktivasi tanpa izin, replay, override, kontak ON | Tidak ada pemilihan slot baru atau reboot | UNVERIFIED |
| Boot valid dan boot gagal disengaja | Versi dan digest benar, kembali ke versi lama saat uji gagal, tidak ada loop reboot | UNVERIFIED |
| GPIO25 dan kontak | Rekaman startup, reset, kehilangan jaringan dan rollback, tidak ada pulsa ON tanpa keputusan server baru | UNVERIFIED |
| Satu papan lalu tiga | Hasil tiap board, beban server, latensi SET/PING dan catatan intervensi | UNVERIFIED |

## Checkpoint pengembangan

- Dasar branch terverifikasi `b23d102`, berasal dari `main` `4c3ea11`. Commit lokal terpisah `913b8cf` tidak tersedia dalam riwayat GitHub saat pekerjaan dilanjutkan. Hardening dan pengujian diterapkan ulang di atas branch yang tersedia.
- **VERIFIED lokal** untuk 100 tes Python (28 tes OTA), pemindaian Gitleaks 8.30.1 tanpa temuan, ZIP, build Arduino, tanda tangan sementara, parser C++ dan UI menggunakan data sintetis. Dispatcher diuji di loopback dengan broker TLS/WSS serta respons ESP32 simulasi. Permintaan unduhan dan izin perangkat diuji melalui ASGI. Pengujian ini belum menjalankan streaming HTTPS dari server ke flash ESP32 fisik.
- **UNVERIFIED** untuk hardware, jaringan lapangan, bootloader aktual dan uji instalasi serta rollback systemd di runner disposable. Simpan status produksi nonaktif sampai bukti fisik dan keputusan rilis tersedia. Perubahan AP otomatis dan koreksi override R01–R03 tetap ditunda.

Regresi dapat diulang dari akar repo dengan dependensi uji dan toolchain yang telah dipasang.

```bash
python -m unittest discover -s tests -v
python firmware/package_wss.py --check
python tests/ota_build.py
python tests/browser.py
python tests/mqtt_local.py
git diff --check
```

`tests/mqtt_local.py` memerlukan Mosquitto dengan TLS dan WebSockets. CI menyediakan skenario Docker terisolasi. Panduan teknis yang dipakai meliputi [OTA ESP-IDF 5.4.2](https://docs.espressif.com/projects/esp-idf/en/v5.4.2/esp32/api-reference/system/ota.html) dan [inisialisasi Arduino-ESP32 3.2.1](https://github.com/espressif/arduino-esp32/blob/3.2.1/cores/esp32/esp32-hal-misc.c).
