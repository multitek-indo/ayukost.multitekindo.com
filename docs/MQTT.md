# AyuKost · MQTT satu ESP32 per kamar

## Pembaruan di VPS yang sudah aktif

Sumber rilis adalah `main`. Gunakan Python 3.11 atau lebih baru. Jangan jalankan installer baru pada VPS yang sudah berisi data. Lakukan pembaruan dari terminal interaktif sebagai root.

```bash
(
  set -euo pipefail
  cd /opt/ayukost-src
  test -z "$(git status --porcelain)" || { echo 'Checkout belum bersih. Hentikan upgrade.'; exit 1; }
  git fetch origin refs/heads/main:refs/remotes/origin/main
  git merge-base --is-ancestor HEAD refs/remotes/origin/main || { echo 'Riwayat lokal perlu diperiksa.'; exit 1; }
  if git show-ref --verify --quiet refs/heads/main; then
    git merge-base --is-ancestor refs/heads/main refs/remotes/origin/main
    git switch main
  else
    git switch --no-track -c main refs/remotes/origin/main
  fi
  git merge --ff-only refs/remotes/origin/main
  test "$(git rev-parse HEAD)" = "$(git rev-parse refs/remotes/origin/main)"
  git log -1 --format='%H %s'
  bash deploy/upgrade.sh
)
```

Periksa SHA rilis dari GitHub sebelum memulai. Blok di atas mengambil ref `main` secara eksplisit, termasuk pada salinan lama yang dibuat dengan `--single-branch`. Jika cabang lokal `main` belum tersedia, Git membuatnya tanpa mengubah pengaturan pelacakan. Gunakan blok yang sama pada upgrade berikutnya. Jika ada perubahan lokal atau riwayat menyimpang, hentikan pembaruan untuk pemeriksaan.

Saat konfigurasi reset belum ada, isikan **password sementara untuk reset pengelola** dua kali. Jika sudah ada, pembaruan mempertahankan konfigurasi dan kode reset yang masih berlaku.

Skrip menyiapkan Python secara terpisah, membuat salinan SQLite dan kunci broker, menambahkan tabel/kolom yang diperlukan, menyimpan runtime sebelumnya lalu memulai ulang hanya AyuKost. Konfigurasi tambahan systemd untuk Cloudflare tetap dipakai. Pada kegagalan pemeriksaan HTTP setelah pergantian, skrip mengembalikan runtime dan unit lama. Database dipertahankan karena perubahan skema bersifat aditif. Broker lama belum aktif sampai super admin menyimpan ulang. Pada pembaruan berikutnya, profil yang telah diaktifkan tetap aktif.

```bash
systemctl is-active ayukost.service
curl -fsS http://127.0.0.1:18960/api/health
curl -fsS https://ayukost.multitekindo.com/api/health
journalctl -u ayukost.service -n 25 --no-pager
```

Periksa `"version":"1.2.1"`. Penanda `"release":"mqtt-1"` dipertahankan untuk kompatibilitas. Mode awal `simulation` normal jika belum ada broker yang diaktifkan. Muat ulang halaman dengan Ctrl+F5. Untuk kembali ke aplikasi sebelumnya, jalankan `bash /opt/ayukost-src/deploy/upgrade.sh --rollback` sekali dari terminal root. Rollback menghentikan koneksi MQTT jika versi sebelumnya hanya mendukung simulasi. Kode reset yang masih aktif tidak bisa diselesaikan pada versi lama. Selesaikan pemulihan akun sebelum rollback terencana.

## Konfigurasi broker

1. Gunakan broker MQTT TLS atau WSS yang dapat diakses dari VPS dan jaringan ESP. Gunakan broker atau ruang topik terisolasi per instalasi. Rute HTTPS Cloudflare untuk dashboard tidak menyediakan layanan broker.
2. Masuk sebagai super admin. Di **Koneksi MQTT → Broker utama**, isi hostname tanpa skema, port, username, dan password akun dashboard di broker. Aktifkan TLS. Port 443 memilih WebSocket Secure pada jalur `/mqtt`, sedangkan 8883 memakai MQTT TCP dengan TLS. Untuk EMQX di balik proxy WSS, pastikan jalur dan port cocok dengan sisi publik proxy. Koneksi tanpa TLS hanya diterima untuk IP loopback di VPS. Untuk CA privat, instal CA pada trust store VPS dan ESP. Jangan mematikan verifikasi sertifikat.
3. Klik **Simpan & hubungkan**. Seluruh kamar yang mengikuti profil ini masuk mode pantau. Angka broker menunjukkan jumlah kamar yang jalur MQTT-nya tersambung. Kamar dengan profil utama memakai satu koneksi bersama. Tiap profil khusus punya koneksi sendiri.
4. Untuk mengatur koneksi terpisah, pilih nomor kamar lalu **Atur broker khusus**. Menghapus profil khusus mengembalikan kamar ke broker utama dalam mode pantau. Menghapus profil utama tidak memutus profil khusus.
5. Periksa **Perangkat online**. Hanya balasan yang sesuai dengan ID permintaan aktif, ID perangkat, nomor kamar, topik dan jenis permintaan yang diterima. Balasan lama atau retained diabaikan. Tombol **Uji balasan** mengantrekan ping tanpa mengubah output.
6. Periksa target sewa, identitas dan laporan sebelum mengaktifkan **Otomatis** untuk satu kamar. Tindakan ini dapat langsung mengirim ON atau OFF. Kamar kosong atau belum masuk memiliki target OFF. Penghuni dalam kompensasi memiliki target ON. Data contoh tidak dapat diotomatisasi. Mematikan otomatisasi menghentikan perintah baru dan mempertahankan keadaan terakhir di perangkat.
7. Setelah perpanjangan atau jatuh tempo, bandingkan **Target jadwal**, **Laporan perangkat** dan **ACK perintah**. Target dan balasan digital tidak membuktikan tegangan tersedia di kamar. Saat jaringan putus server tidak dapat mengubah output. Setelah koneksi pulih, server meminta status segar sebelum memutuskan apakah ada perbedaan yang perlu dikirim.

## Pemetaan otomatis

| Kamar | ID perangkat | Dashboard menerbitkan | ESP menerbitkan |
| --- | --- | --- | --- |
| 01 | `ayukost-esp-01` | `ayukost/v1/01/cmd` | `ayukost/v1/01/state` |
| 02 | `ayukost-esp-02` | `ayukost/v1/02/cmd` | `ayukost/v1/02/state` |
| 60 | `ayukost-esp-60` | `ayukost/v1/60/cmd` | `ayukost/v1/60/state` |

Gunakan akses broker terpisah untuk dashboard dan perangkat. Akun dashboard membutuhkan izin publish pada `cmd` dan subscribe/read pada `state` untuk nomor kamar yang dikelolanya. Akun perangkat hanya boleh membaca `cmd` serta menulis `state` di kamarnya sendiri. Contoh entri ACL Mosquitto untuk integrator:

```text
user ayukost-dashboard
topic write ayukost/v1/+/cmd
topic read ayukost/v1/+/state

user ayukost-esp-01
topic read ayukost/v1/01/cmd
topic write ayukost/v1/01/state
```

Sesuaikan ACL untuk setiap akun. Jangan memakai broker publik anonim. ID dan topik membantu pencocokan, sedangkan autentikasi dan otorisasi tetap dijalankan broker. Pengaturan di dashboard tidak membuat akun broker atau menyalin password ke ESP.

## Kontrak pesan

JSON UTF-8, waktu Unix milidetik dan jam perangkat tersinkronisasi. Dashboard menerbitkan QoS 1 tanpa retain. Payload `ping` tidak memiliki `on`. Balasan `ping` dan `set` sama-sama mengembalikan nilai boolean `on` perangkat. Contoh struktur berikut berisi waktu ilustratif dan tidak dapat diputar ulang.

```json
{"room":1,"device":"ayukost-esp-01","id":"51579bcaaaf14f6408113380","op":"set","ts":1800000000000,"expires":1800000012000,"on":true}
```

```json
{"room":1,"device":"ayukost-esp-01","id":"51579bcaaaf14f6408113380","op":"set","kind":"bench","on":true}
```

Jenis `sim` untuk simulator Python, `bench` untuk firmware uji, `esp32` untuk firmware lapangan. Kolom `kind` adalah laporan klien. Validasi identitas dan ACL di broker tetap diperlukan. Waktu tunggu 12 detik, ping berkala 30 detik, pemeriksaan jadwal sekitar 2 detik, pembaruan halaman MQTT 5 detik. Jika tidak menerima ACK, server menandai status tidak diketahui dan meminta status kembali. Jika broker terputus, koneksi dicoba ulang dengan jeda bertahap sampai 60 detik.

## Simulasikan 60 ESP melalui broker uji

Jalankan hanya pada broker uji yang terpisah dari perangkat fisik. Gunakan akun simulator dengan izin baca semua topik `cmd` dan tulis semua topik `state`. Isikan hostname dan akun uji Anda. Password diminta tanpa tampil di terminal.

```bash
cd /opt/ayukost
runuser -u ayukost -- .venv/bin/python -B esp_simulator.py \
  --host mqtt.example.com --port 8883 --user simulator --first 1 --last 60
```

Untuk uji satu kamar, set `--first 1 --last 1`. Jangan menjalankan simulator pada topik yang sama dengan ESP fisik. Pada port 443 dengan TLS, simulator juga menggunakan WSS `/mqtt`. Pastikan 60 kamar online dan uji balasan. Simulator dan perangkat bench hanya dapat dipantau. Server menolak aktivasi otomatis untuk keduanya. Hentikan simulator dengan Ctrl+C. Pengujian integrasi dalam CI memakai Mosquitto temporer dengan sertifikat uji dan 60 klien berbeda.

## ESP32 uji

Target PlatformIO hanya mengompilasi `src/main.cpp` untuk MQTT TCP dengan TLS. Berkas `src/AyuKost V1.0.cpp` merupakan controller WSS terpisah untuk Arduino-ESP32 3.x. Pada controller WSS terpisah tersebut, `setup()` memanggil `configureRelay()` dan menginisialisasi GPIO 25 sekalipun `BENCH_MODE` aktif. Gunakan hanya target bench `main.cpp` untuk uji tanpa GPIO. Jangan gabungkan dua entry point atau menganggap build bench memvalidasi controller lapangan. Buka folder `firmware` menggunakan PlatformIO. Untuk setiap papan, salin `src/secrets.example.h` ke `src/secrets.h` dan isi ROOM 1–60, Wi-Fi, broker TLS, akun khusus perangkat, serta root CA PEM yang benar. Jangan masukkan file rahasia ke Git. Build, upload dan buka serial monitor 115200 pada komputer yang tersambung ke ESP32.

```bash
cd firmware
cp -n src/secrets.example.h src/secrets.h
# Isi src/secrets.h sebelum menjalankan perintah berikut.
pio run
pio run --target upload
pio device monitor --baud 115200
```

Firmware menjawab perintah MQTT melalui status logis di RAM dan mencetaknya ke serial. Tidak ada aktivasi GPIO atau kontaktor. Perangkat lapangan memerlukan pengujian terpisah untuk umpan balik fisik, interlock, proteksi, pemulihan saat jaringan putus, dan mekanisme darurat sebelum dipakai di kamar berpenghuni.

## Reset password pengguna

Buka **Pengguna → Reset password** di akun pengelola yang aktif. Super admin menerima kode satu kali yang berlaku 15 menit. Kirim kode secara pribadi. Login dengan password sementara memunculkan formulir kode dan password pribadi baru. Sesi lama dicabut, dan password sementara tidak memberi akses dashboard. Jika kode kedaluwarsa, lakukan reset baru. Pengguna yang dinonaktifkan dan super admin tidak dapat direset dengan tombol ini.

Untuk menetapkan ulang password sementara secara lokal dari terminal root:

```bash
cd /opt/ayukost
runuser -u ayukost -- env AYUKOST_DATA=/var/lib/ayukost .venv/bin/python -B storage.py reset-default
```
