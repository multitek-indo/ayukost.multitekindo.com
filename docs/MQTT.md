# AyuKost · MQTT satu ESP32 per kamar

Panduan terbaru tersedia di [Manual hardware control V1.2.5](MANUAL-HARDWARE-CONTROL.md) dan [status MQTT R04](MQTT-STATUS-R04.md).

Untuk demonstrasi dan penelusuran gangguan, ikuti [panduan diagnostik lapangan WSS 1.0.3](DIAGNOSTIK-LAPANGAN.md). Menu **Periksa jalur koneksi** hanya mengirim satu ping. Kontrol BENCH tetap khusus LAB; kontrol fisik terbatas dijelaskan di [panduan V1.2.5](MANUAL-HARDWARE-CONTROL.md).

Baca [prosedur Wi-Fi, migrasi 1.0.1 dan uji pemulihan](ESP32-WIFI.md) sebelum menyalakan papan.

## Pra-produksi di VPS LAB

Gunakan **satu** cara upgrade untuk instalasi yang sudah berjalan. Untuk LAB gunakan blok di bawah dengan `--preproduction`. Bagian berikutnya menjelaskan upgrade reguler. Keduanya memerlukan terminal interaktif root, Python 3.11+, checkout bersih dan jadwal pemeliharaan untuk restart singkat AyuKost. Jangan menjalankan installer baru di atas data lama.

```bash
(
  set -euo pipefail
  cd /opt/ayukost-src
  test -z "$(git status --porcelain)" || { echo 'Periksa perubahan lokal dahulu.'; exit 1; }
  git fetch origin refs/heads/main:refs/remotes/origin/main
  git merge-base --is-ancestor HEAD refs/remotes/origin/main
  if git show-ref --verify --quiet refs/heads/main; then
    git merge-base --is-ancestor refs/heads/main refs/remotes/origin/main
    git switch main
  else
    git switch --no-track -c main refs/remotes/origin/main
  fi
  git merge --ff-only refs/remotes/origin/main
  test "$(git rev-parse HEAD)" = "$(git rev-parse refs/remotes/origin/main)"
  git log -1 --format='%H %s'
  bash deploy/upgrade.sh --preproduction
  systemctl is-active ayukost.service
  for f in app.py bench_commands.py mqtt_service.py storage.py esp_simulator.py web/dashboard.js web/devices.js; do
    cmp "$f" "/opt/ayukost/$f"
  done
  curl -fsS --noproxy '*' http://127.0.0.1:18960/api/health
  echo
)
```

- Periksa commit dan hasil QA sebelum menjalankan blok. Bila ada kamar otomatis, upgrade LAB dibatalkan. Tinjau kebutuhan penghuni dan jadwal sebelum beralih ke pantau. Jangan menjalankan dua pengendali untuk perangkat yang sama.
- Skrip mencadangkan SQLite dan kunci, menyimpan runtime sebelumnya, serta memasang drop-in `/etc/systemd/system/ayukost.service.d/90-ayukost-monitor-only.conf`. Verifikasi `"version":"1.2.5"`, `"monitor_only":true`, dan mode `simulation` atau `monitor`. Pengaturan ini bertahan setelah reboot dan upgrade berikutnya. Jika verifikasi layanan gagal saat upgrade, skrip memulihkan runtime lama. Untuk rollback manual gunakan `bash /opt/ayukost-src/deploy/upgrade.sh --rollback` dan periksa ulang health. Rollback ke versi lama bisa menghilangkan pengunci.
- Pengunci memblokir aktivasi otomatis dari API dan pengiriman `set` oleh bridge, termasuk untuk profil khusus. Koneksi, langganan dan `ping` tetap aktif. Status relay terakhir tidak diubah. Pengunci tidak mengatur aplikasi lain yang punya akses ke broker.
- Untuk kembali ke operasi normal, pastikan dulu tidak ada kamar bertanda otomatis di database, perangkat telah diuji fisik dan ada persetujuan operator. Pindahkan hanya drop-in tersebut keluar dari direktori unit, jalankan `systemctl daemon-reload` lalu `systemctl restart ayukost.service`. Verifikasi `"monitor_only":false` dan pantau sebelum mengaktifkan per kamar.

### Uji penerimaan EMQX

1. Muat ulang browser dengan Ctrl+F5. Masuk sebagai admin. Pastikan banner pra-produksi muncul di **Koneksi MQTT**. Masukkan hostname saja dengan port 443 dan TLS aktif, atau tempel URL berbentuk `wss://broker.example:443/mqtt`. Ganti domain contoh dengan domain broker. Form mengatur port dan TLS ketika URL WSS ditempel. Server menyimpan nama host saja. API menolak jalur lain, konflik port, parameter URL serta kredensial di dalam URL.
2. Isi akun broker khusus dashboard dan simpan. Kartu **Topik balasan** menghitung langganan yang diterima broker. Nilai 60/60 pada jalur broker tidak menyatakan ada 60 ESP online. Jika ada profil khusus, ringkasan utama hanya mencakup kamar yang mengikutinya.
3. Sambungkan satu ESP32 bench di kamar uji yang bebas perangkat lain. Pilih **Uji balasan**. Periksa jenis perangkat dan pesan **Balasan uji diterima**. Hanya respons yang terkait ping tersebut yang diterima. Verifikasi waktu WIB, nomor kamar, ID dan topik. Selama penguncian, tombol otomatis harus nonaktif.
4. Matikan hanya klien bench uji. Setelah ping berikutnya dan batas 12 detik, pastikan status online hilang sementara kamar lain tetap tersedia. Hidupkan kembali bench dan periksa pemulihan. Jangan memutus perangkat penghuni untuk tes ini.
5. Bila gagal, lihat pesan di broker utama, detail kamar dan `journalctl -u ayukost.service -n 50 --no-pager`. Periksa DNS, sertifikat, rute WebSocket, login dan ACL di EMQX sesuai pesan. Jangan menempelkan password atau token di tiket. Verifikasi hak publish cmd serta subscribe state untuk nomor kamar yang dikelola. Konfirmasi HTTP 101 hanya menguji pembukaan WebSocket.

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

Periksa `"version":"1.2.5"`. Penanda `"release":"mqtt-1"` dipertahankan untuk kompatibilitas. Mode awal `simulation` normal jika belum ada broker yang diaktifkan. Muat ulang halaman dengan Ctrl+F5. Untuk kembali ke aplikasi sebelumnya, jalankan `bash /opt/ayukost-src/deploy/upgrade.sh --rollback` sekali dari terminal root. Rollback menghentikan koneksi MQTT jika versi sebelumnya hanya mendukung simulasi. Kode reset yang masih aktif tidak bisa diselesaikan pada versi lama. Selesaikan pemulihan akun sebelum rollback terencana.

## Konfigurasi broker

1. Gunakan broker MQTT TLS atau WSS yang dapat diakses dari VPS dan jaringan ESP. Gunakan broker atau ruang topik terisolasi per instalasi. Rute HTTPS Cloudflare untuk dashboard tidak menyediakan layanan broker.
2. Masuk sebagai super admin. Di **Koneksi MQTT → Broker utama**, isi hostname atau URL WSS, port, username, dan password akun dashboard di broker. Aktifkan TLS. Port 443 memilih WebSocket Secure pada jalur `/mqtt`, sedangkan 8883 memakai MQTT TCP dengan TLS. Untuk EMQX di balik proxy WSS, pastikan jalur dan port cocok dengan sisi publik proxy. Koneksi tanpa TLS hanya diterima untuk IP loopback di VPS. Untuk CA privat, instal CA pada trust store VPS dan ESP. Jangan mematikan verifikasi sertifikat.
3. Klik **Simpan & hubungkan**. Profil identik mempertahankan mode. Jika profil berubah, konfirmasi daftar kamar AUTO yang akan kembali ke Pantau. Angka broker menunjukkan jumlah kamar yang jalur MQTT-nya tersambung. Kamar dengan profil utama memakai satu koneksi bersama. Tiap profil khusus punya koneksi sendiri.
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

Untuk uji satu kamar, set `--first 1 --last 1`. Jangan menjalankan simulator pada topik yang sama dengan ESP fisik. Pada port 443 dengan TLS, simulator juga menggunakan WSS `/mqtt`. Pastikan 60 kamar online dan uji balasan. Simulator hanya dapat dipantau. Perintah BENCH memerlukan broker LAB yang diizinkan secara eksplisit. Server menolak aktivasi otomatis untuk keduanya. Hentikan simulator dengan Ctrl+C. Pengujian integrasi dalam CI memakai Mosquitto temporer dengan sertifikat uji dan 60 klien berbeda.

## Tombol perintah BENCH

Buka **Super Admin → Koneksi MQTT → nomor kamar → Kirim ON / Kirim OFF**. Cocokkan ID di dialog dengan Serial Monitor dan konfirmasi perintah. Satu klik terkonfirmasi menghasilkan satu permintaan SET setelah ping baru. Tombol **Uji balasan** hanya mengirim ping. **Diagnostik · 3 ping** tetap tersedia secara terpisah. Tidak perlu mengubah sewa, pembayaran atau mengaktifkan mode otomatis.

### Syarat LAB

- Gunakan papan tanpa beban dan broker LAB terpisah yang tidak meneruskan pesan ke produksi. Pada firmware WSS gunakan `BENCH_MODE=true`. Controller lama dapat menerima format SET yang sama. HARDWARE WSS 1.0.3 memerlukan penanda sesi. Identitas BENCH saja tidak menjamin tidak ada penerima lain pada topik itu. Periksa ACL dan pastikan hanya satu papan berlangganan untuk setiap kamar uji.
- Secara bawaan tombol terkunci. Hanya pada proses uji terisolasi, tetapkan `AYUKOST_BENCH_BROKER` ke satu host dan port TLS yang cocok dengan profil kamar. Contoh konfigurasi untuk unit systemd LAB terpisah dengan WSS pada port 443 atau gunakan port 8883 untuk TCP TLS.

```ini
[Service]
Environment=AYUKOST_BENCH_BROKER=broker-lab.example:443
```

- Ganti contoh dengan alamat LAB yang sudah diverifikasi, tanpa skema atau jalur. Muat ulang konfigurasi dan mulai ulang hanya proses LAB setelah perubahan. Hapus variabel dan mulai ulang proses LAB untuk mengunci kembali. Jangan melepas pengunci pra-produksi untuk menjalankan uji ini. `AYUKOST_MONITOR_ONLY=1` selalu memblokir SET.
- Profil perlu TLS, akun, password, izin publish cmd dan subscribe state. Sediakan satu koneksi tambahan sementara untuk klien `ayu-lab-*`. Kamar harus dalam mode pantau, tanpa data contoh, dengan balasan BENCH online. Server menolak simulator, mode perangkat keras, sesi non-admin, revisi yang berubah, dan permintaan bersamaan saat pengujian berjalan.

### Hasil dan gangguan

Balasan sukses menampilkan **ACK BENCH**, ON/OFF, waktu dan ID pesan. Cocokkan dengan Serial Monitor. ACK otomatis tetap terpisah. Firmware BENCH menyimpan status logis di RAM sampai perintah lain atau reset. Tidak ada timer pengembalian, perubahan mode atau perintah ulangan dari aplikasi. MQTT QoS 1 dapat mengantarkan pesan duplikat. Paket tanpa retain berlaku 12 detik. Batas waktu operasi aplikasi 30 detik.

Jika ACK tidak diterima, hasil belum pasti. Periksa **Uji balasan** dan Serial Monitor sebelum memutuskan untuk mengulang. Menutup browser tidak membatalkan pesan yang sudah terbit. Periksa log layanan LAB untuk aktor, kamar, target dan hasil. Periksa waktu perangkat, topik dan ACL jika ping gagal. ACK BENCH tidak memverifikasi GPIO, kontak atau tegangan.

## ESP32 uji

Target PlatformIO hanya mengompilasi `src/main.cpp` untuk MQTT TCP dengan TLS. Berkas `src/AyuKost V1.0.cpp` merupakan controller WSS terpisah untuk Arduino-ESP32 3.x. Controller WSS 1.0.3 memisahkan konfigurasi per perangkat dan melewati inisialisasi GPIO relay serta pembacaan/penulisan status relay di NVS saat `BENCH_MODE=true`. Mode ini tidak mencegah firmware lain mengendalikan perangkat. Gunakan papan uji yang terpisah dari beban. Buka folder `firmware` menggunakan PlatformIO. Untuk setiap papan, salin `src/secrets.example.h` ke `src/secrets.h` dan isi ROOM 1–60, Wi-Fi, broker TLS, akun khusus perangkat, serta root CA PEM yang benar. Jangan masukkan file rahasia ke Git. Build, upload dan buka serial monitor 115200 pada komputer yang tersambung ke ESP32.

```bash
cd firmware
cp -n src/secrets.example.h src/secrets.h
# Isi src/secrets.h sebelum menjalankan perintah berikut.
pio run
pio run --target upload
pio device monitor --baud 115200
```

Firmware menjawab perintah MQTT melalui status logis di RAM dan mencetaknya ke serial. Tidak ada aktivasi GPIO atau kontaktor. Perangkat lapangan memerlukan pengujian terpisah untuk umpan balik fisik, interlock, proteksi, pemulihan saat jaringan putus, dan mekanisme darurat sebelum dipakai di kamar berpenghuni.

### Controller WSS dan pengujian lokal

Untuk controller WSS, gunakan Arduino-ESP32 3.2.1, WiFiManager 2.0.17 dan ArduinoJson 7.3.1. Salin `firmware/src/AyuKost V1.0.cpp` sebagai `ayukost.cpp` ke sketch Arduino tersendiri dengan file .ino kosong bernama sama dengan direktori sketch. Salin juga `ayukost_config.example.h`, duplikasi menjadi `ayukost_config.h` dan sesuaikan nomor kamar, URI, pengguna, password broker serta kata sandi AP unik. Jangan memasukkan konfigurasi lokal ke Git. Jangan sertakan `main.cpp` dari PlatformIO di sketch ini. Pertahankan `BENCH_MODE=true` selama pra-produksi. Perangkat menunggu SUBACK yang cocok untuk topik command. Tinjau ACL dan sambungkan ulang setelah koreksi jika ditolak.

Pada lingkungan pengujian Linux terpisah yang memiliki Mosquitto dengan WebSocket, mosquitto_passwd, OpenSSL, dependensi aplikasi dan httpx, jalankan `python tests/mqtt_local.py`. Pengujian hanya memakai broker sementara di loopback dan akun sintetis. Dua putaran memeriksa 60 klien pada TCP TLS dan WSS. Pengujian emulasi kontrol terpisah dari broker LAB. Jalankan tanpa variabel pengunci pada proses uji terisolasi ini agar skenario ON/OFF simulasi dapat berjalan.

## Reset password pengguna

Buka **Pengguna → Reset password** di akun pengelola yang aktif. Super admin menerima kode satu kali yang berlaku 15 menit. Kirim kode secara pribadi. Login dengan password sementara memunculkan formulir kode dan password pribadi baru. Sesi lama dicabut, dan password sementara tidak memberi akses dashboard. Jika kode kedaluwarsa, lakukan reset baru. Pengguna yang dinonaktifkan dan super admin tidak dapat direset dengan tombol ini.

Untuk menetapkan ulang password sementara secara lokal dari terminal root:

```bash
cd /opt/ayukost
runuser -u ayukost -- env AYUKOST_DATA=/var/lib/ayukost .venv/bin/python -B storage.py reset-default
```
