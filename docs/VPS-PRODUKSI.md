# AyuKost 1.2.5 di VPS produksi

Panduan terbaru tersedia di [Manual hardware control V1.2.5](MANUAL-HARDWARE-CONTROL.md) dan [status MQTT R04](MQTT-STATUS-R04.md).

Untuk VPS baru, ikuti bagian 1–3, lalu 5–7. Untuk membawa data LAB V1.2, tambahkan bagian 4 **sebelum** mengarahkan domain. Untuk memperbarui instalasi yang sudah aktif, langsung ke bagian 8. Jangan menjalankan installer awal di atas instalasi yang sudah ada.

Satu instalasi mengelola satu kos dengan 60 kamar. Jalankan satu worker pada satu VPS aktif untuk setiap kelompok perangkat. Aplikasi menggunakan SQLite lokal. Broker MQTT, DNS dan konektor Cloudflare dikelola terpisah.

## 1. Siapkan sistem baru

Contoh menggunakan Ubuntu Server 24.04 LTS x86-64, Python 3.12, systemd, akun SSH dengan sudo dan akses ke GitHub serta PyPI. Interpreter minimum Python 3.11. Paket harus memiliki wheel untuk platform yang dipilih. Periksa ruang untuk database, cadangan, log dan salinan runtime. Nominal batas service bukan ukuran RAM minimum VPS.

```bash
sudo apt-get update
sudo apt-get install -y ca-certificates curl git iproute2 passwd python3 python3-venv util-linux
python3 --version
timedatectl status
df -h /opt /var
free -h
sudo ss -ltn 'sport = :18960'
```

Pastikan jam tersinkronisasi sebelum menguji broker. Perhitungan sewa menggunakan WIB. Jangan mengekspos TCP 18960 ke internet. Pastikan akses SSH pemulihan tetap tersedia.

## 2. Ambil sumber utama dan pasang

Contoh menggunakan checkout milik administrator di `/opt/ayukost-src`. Installer hanya untuk host bersih tanpa akun, unit dan data AyuKost sebelumnya. Periksa perintah satu per satu dan hentikan bila ada kegagalan.

```bash
sudo git clone --branch main https://github.com/multitek-indo/ayukost.multitekindo.com.git /opt/ayukost-src
cd /opt/ayukost-src
sudo git status --short --branch
sudo git log -1 --format='%H %s'
bash deploy/install.sh --check
sudo bash deploy/install.sh
```

Catat SHA yang lulus CI dan cocokkan sebelum instalasi. Untuk rilis tertentu gunakan `sudo git switch --detach SHA_YANG_SUDAH_DIVERIFIKASI` sebelum pemeriksaan. Isikan kata sandi awal admin dan kata sandi sementara reset pengelola, masing-masing dua kali. Gunakan nilai berbeda sepanjang 12–128 karakter dan simpan di pengelola kata sandi. Jika instalasi berhenti setelah akun atau data dibuat, periksa jurnal dan status unit sebelum mencoba lagi. Hindari menghapus data.

| Komponen | Lokasi |
| --- | --- |
| Checkout Git | `/opt/ayukost-src` |
| Runtime dan virtual environment | `/opt/ayukost`, `/opt/ayukost/.venv` |
| Database dan kunci | `/var/lib/ayukost/ayukost.sqlite3`, `/var/lib/ayukost/broker.key` |
| Systemd | `/etc/systemd/system/ayukost.service` dan drop-in `ayukost.service.d/` |
| Snapshot lokal | `/var/backups/ayukost/` |

## 3. Verifikasi lokal sebelum membuka domain

```bash
systemctl is-enabled ayukost.service
systemctl is-active ayukost.service
sudo ss -ltn 'sport = :18960'
curl -fsS --noproxy '*' http://127.0.0.1:18960/api/health
sudo journalctl -u ayukost.service -n 40 --no-pager
```

Harapkan `enabled`, `active`, satu listener di `127.0.0.1:18960`, dan respons berikut pada pemasangan kosong.

```json
{"service":"ayukost","mode":"simulation","release":"mqtt-1","version":"1.2.5","monitor_only":false}
```

Untuk login pertama jalankan dari **laptop** setelah mengganti pengguna dan alamat SSH.

```bash
ssh -o ExitOnForwardFailure=yes -N -L 127.0.0.1:18961:127.0.0.1:18960 USER_SSH@IP_VPS
```

Buka [dasbor lokal](http://127.0.0.1:18961), masuk sebagai `admin`, periksa 60 kamar dan keluar. Biarkan akun broker kosong. Akses HTTP ini digunakan sebelum opsi HTTPS diaktifkan.

## 4. Opsional — pindahkan data LAB V1.2

Langkah ini untuk tujuan baru yang belum menerima transaksi. Jika memulai dari kosong, lewati seluruh bagian ini. Lakukan latihan pemulihan offline lebih dulu dengan snapshot uji. Saat pemindahan final, catat jumlah akun, kamar berpenghuni, profil, transaksi, total kas per periode, dan mode tiap perangkat. Siapkan waktu pemeliharaan dan rencana operasi manual. Jangan membuka akses publik atau mengaktifkan kontrol otomatis pada dua host.

### 4.1 Buat snapshot konsisten di LAB

Gunakan skrip backup dari rilis ini meskipun checkout LAB masih berada di branch fitur. Di LAB, periksa SHA `origin/main` terhadap rilis yang ditinjau. Fetch tidak mengganti checkout maupun runtime. Jalankan berikut sebagai administrator dengan sudo.

```bash
cd /opt/ayukost-src
sudo git fetch origin refs/heads/main:refs/remotes/origin/main
sudo git log -1 --format='%H %s' origin/main
```

Saat siap untuk pemindahan final, hentikan pencatatan, catat status fisik dan hentikan layanan LAB. Untuk latihan offline, lewati perintah stop dan jangan menjalankan layanan hasil restore.

```bash
sudo systemctl stop ayukost.service
sudo systemctl show ayukost.service -p ActiveState
```

Pastikan LAB `inactive` untuk snapshot final. Cegah start otomatis LAB setelah reboot selama migrasi dengan `sudo systemctl disable ayukost.service`. Jalankan blok berikut di LAB.

```bash
(
  set -euo pipefail
  cd /opt/ayukost-src
  sudo git show origin/main:deploy/backup.sh | sudo bash
)
```

Catat direktori yang dicetak. Salinan harus berisi tepat `ayukost.sqlite3`, `broker.key` dan `SHA256SUMS`. Jangan menyalin file SQLite yang sedang aktif secara langsung. Jangan memasukkan berkas WAL atau SHM ke paket. Kehilangan kunci dapat membuat foto KTP dan rahasia broker tidak dapat dibaca.

### 4.2 Transfer privat ke produksi

Gunakan akun SSH tepercaya, verifikasi sidik jari host tujuan, dan ganti contoh variabel berikut di LAB. Direktori penerima harus baru. Transfer di bawah memakai SSH dan direktori privat sementara. Simpan salinan jangka panjang di penyimpanan terenkripsi terpisah.

```bash
(
  set -euo pipefail
  SNAP=/var/backups/ayukost/GANTI_DENGAN_NAMA_SNAPSHOT
  DEST=USER_SSH@IP_VPS_PRODUKSI
  sudo test -d "$SNAP"
  sudo -v
  sudo tar -C "$SNAP" -cf - ayukost.sqlite3 broker.key SHA256SUMS |
    ssh "$DEST" 'set -eu; umask 077; mkdir "$HOME/ayukost-import"; cd "$HOME/ayukost-import"; tar -xf -; sha256sum -c SHA256SUMS'
  sudo sha256sum "$SNAP/SHA256SUMS"
)
```

Di VPS tujuan, jalankan `sha256sum "$HOME/ayukost-import/SHA256SUMS"` dan bandingkan dengan hasil LAB melalui kanal tepercaya. Checksum membantu mendeteksi berkas yang berubah. Gunakan hanya snapshot dari sumber yang sah.

### 4.3 Siapkan salinan offline di tujuan

```bash
cd /opt/ayukost-src
sudo /opt/ayukost/.venv/bin/python -I deploy/prepare_restore.py \
  "$HOME/ayukost-import" /var/lib/ayukost-staged
```

Skrip menolak tujuan yang sudah ada. Skrip memeriksa checksum, integritas SQLite, relasi, pemetaan 60 kamar, admin aktif, serta dekripsi setiap kredensial dan foto yang tersedia. Tanpa data terenkripsi, pemeriksaan kunci terbatas pada format dan checksum. Periksa ringkasan yang dicetak. Salinan baru membuang sesi, membatalkan kode reset tertunda dan mengatur seluruh perangkat ke pantau. Kredensial MQTT, akun dan data sewa tetap tersedia. Akun yang masih menunggu reset perlu kode baru dari admin. Jangan lanjut bila ada ketidakcocokan.

### 4.4 Aktifkan hanya setelah LAB berhenti

Blok berikut memindahkan data instalasi kosong ke direktori cadangan di host tujuan. Gunakan hanya pada VPS baru dengan direktori data standar dan tanpa transaksi baru. Pastikan `/var/lib/ayukost` bukan mount terpisah atau symlink. Jika pemindahan terhenti, lihat bagian 8 sebelum melanjutkan.

```bash
sudo bash <<'SH'
set -euo pipefail
cd /var/lib
test -f ayukost-staged/ayukost.sqlite3
test -f ayukost-staged/broker.key
test -d ayukost && test ! -L ayukost
test ! -e ayukost-before-import && test ! -L ayukost-before-import
if mountpoint -q ayukost; then exit 1; fi
systemctl stop ayukost.service
chown -R ayukost:ayukost ayukost-staged
chmod 0700 ayukost-staged
chmod 0600 ayukost-staged/ayukost.sqlite3 ayukost-staged/broker.key
mv -T ayukost ayukost-before-import
mv -T ayukost-staged ayukost
systemctl start ayukost.service
SH
```

Ulangi verifikasi bagian 3. Mode yang diharapkan `monitor` bila ada broker aktif atau profil khusus, atau `simulation` bila belum ada. Jika mode `auto`, hentikan layanan dan periksa kembali sumber data. Gunakan akun dari LAB untuk login. Bandingkan seluruh catatan awal, termasuk kamar 15 bila dipakai di LAB. Periksa satu foto melalui akun yang berwenang. Hapus salinan transit privat setelah verifikasi dan backup terenkripsi selesai sesuai prosedur retensi.

## 5. HTTPS dan Cloudflare Tunnel

Contoh menggunakan konektor `cloudflared` pada VPS yang sama. Bila konektor belum tersedia, buat tunnel di [Cloudflare One](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/get-started/create-remote-tunnel/) dan ikuti perintah instalasi Linux yang diberikan untuk tunnel tersebut. Simpan token di tempat aman. Pada migrasi jangan menambah konektor produksi ke tunnel LAB aktif jika hal itu membuat permintaan terbagi ke dua VPS.

1. Siapkan hostname publik `ayukost.multitekindo.com` atau domain sendiri. Arahkan rute aplikasi ke `http://127.0.0.1:18960`. Pertahankan Host publik dan aktifkan HTTPS untuk pengunjung. Jangan aktifkan cache pada `/api/*`. Batasi akses dengan Cloudflare Access bila dipakai internal.
2. Ganti hostname pada konfigurasi berikut jika perlu. Pertahankan `127.0.0.1` agar pemeriksaan lokal dan upgrade berfungsi. Periksa dulu `sudo systemctl cat ayukost.service` agar tidak menggandakan pengaturan lama.

```bash
sudo install -d -m 0755 /etc/systemd/system/ayukost.service.d
sudo tee /etc/systemd/system/ayukost.service.d/https.conf >/dev/null <<'UNIT'
[Service]
Environment=AYUKOST_HOSTS=127.0.0.1,localhost,ayukost.multitekindo.com
Environment=AYUKOST_HTTPS=1
UNIT
sudo systemctl daemon-reload
sudo systemctl restart ayukost.service
curl -fsS --noproxy '*' -H 'Host: ayukost.multitekindo.com' http://127.0.0.1:18960/api/health
```

3. Sesudah pemeriksaan lokal lulus, alihkan rute ke tujuan. Verifikasi [health HTTPS](https://ayukost.multitekindo.com/api/health) dan login dari browser dengan domain yang sama. Dengan Access, autentikasi ke Access terlebih dahulu. Setelah HTTPS aktif, gunakan URL HTTPS untuk login. Health lokal tetap dapat dibaca.
4. Untuk reverse proxy lain, teruskan Host publik apa adanya, izinkan body 3 MiB untuk JSON foto, dan batasi origin ke loopback. Jangan membuka listener baru pada IP publik.

## 6. Konfigurasi EMQX dan penerimaan

Gunakan [panduan MQTT dan ACL](MQTT.md). Untuk pra-produksi, ikuti [prosedur LAB](MQTT.md#pra-produksi-di-vps-lab). Dashboard menerima nama host atau URL WSS lengkap. Gunakan TLS aktif, port 443 untuk WSS `/mqtt` atau 8883 untuk MQTT TCP TLS. Port dashboard 18960 terpisah dari port broker. Gunakan akun broker per perangkat dan hak akses topik per kamar.

| Pemeriksaan | Kriteria sebelum mulai mencatat |
| --- | --- |
| Aplikasi | Versi sesuai, health stabil, login/logout dan HTTPS berhasil |
| Data | 60 kamar, lokasi, jumlah akun dan profil, sewa, total kas dan ekspor cocok |
| Akses | Pengelola tidak bisa mengatur broker, akun, nama kos atau lokasi |
| Perangkat | Hanya satu server aktif, pantau dahulu, ID dan balasan sesuai kamar |
| Pemulihan | Snapshot baru tersedia dan uji persiapan offline berhasil |

Jangan aktifkan kontrol listrik hanya berdasarkan status online. Lakukan verifikasi fisik dan uji kegagalan di bawah pengawasan teknisi sebelum menyetujui otomatisasi per kamar. Simulator dan firmware bench tidak memenuhi syarat aktivasi. Pembacaan GPIO atau ACK tidak menunjukkan posisi kontak atau tegangan aktual.

## 7. Operasi rutin

```bash
cd /opt/ayukost-src
sudo bash deploy/backup.sh
systemctl show ayukost.service -p MemoryCurrent -p CPUUsageNSec -p TasksCurrent -p NRestarts
sudo journalctl -u ayukost.service --since '1 hour ago' --no-pager
```

Atur frekuensi backup sesuai batas kehilangan data yang dapat diterima, minimal sebelum upgrade dan migrasi. Pantau kapasitas disk. Salin keluar VPS dengan enkripsi, uji pemulihan berkala dan batasi retensi. Skrip backup tidak menjadwalkan pekerjaan atau menghapus salinan lama. Jangan mengunggah database, foto, kunci atau log sensitif ke GitHub.

| Gejala | Pemeriksaan pertama |
| --- | --- |
| HTTP 400 atau 403 saat login | Host, Origin, skema HTTPS, drop-in dan header proxy |
| HTTP 413 | Ukuran foto, resolusi, batas body proxy atau jumlah baris ekspor |
| HTTP 503 saat unggah atau ekspor | Tunggu permintaan besar selesai lalu periksa jurnal dan memori |
| Broker terhubung, ESP tidak online | ACL, waktu, topik, ID, kredensial unik, protokol TLS/WSS |
| Versi masih lama setelah pull | Git checkout dan runtime terpisah. Jalankan upgrade terencana |

## 8. Upgrade dan rollback

Untuk memperbarui LAB yang sudah berjalan, buat backup, pastikan checkout bersih, lalu gunakan [langkah upgrade dari main](MQTT.md). Upgrade mempertahankan profil aktif termasuk otomatisasi yang sudah disetujui. Rencanakan jeda dan kontrol manual. Perintah berikut mengembalikan runtime dan unit sebelumnya satu kali setelah upgrade. Database dan kunci tetap dipertahankan.

```bash
sudo bash /opt/ayukost-src/deploy/upgrade.sh --rollback
systemctl is-active ayukost.service
curl -fsS --noproxy '*' http://127.0.0.1:18960/api/health
```

Untuk membatalkan migrasi sebelum ada transaksi baru, tutup akses tujuan, hentikan dan nonaktifkan service tujuan, lalu pastikan tidak ada pengendali lain yang aktif. Kembalikan rute ke LAB dan jalankan `sudo systemctl enable --now ayukost.service` di LAB setelah memeriksa konfigurasi otomatisasinya. Verifikasi health, login dan status perangkat. Direktori `/var/lib/ayukost-before-import` di tujuan berisi instalasi kosong, bukan data LAB. Untuk mengulang impor, simpan direktori hasil percobaan secara terpisah ketika service berhenti dan pulihkan direktori kosong dengan nama semula.

Jika sudah ada perubahan di tujuan, hentikan pencatatan, buat snapshot kedua sisi, dan rekonsiliasi sewa, kas, akun serta perubahan perangkat sebelum memilih sumber aktif. Jangan menimpa transaksi baru dengan snapshot lama.
