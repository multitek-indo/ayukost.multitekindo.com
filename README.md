# AyuKost

**Branch uji 1.3.0-lab** · [Coba dashboard Firmware OTA tanpa ESP32](docs/OTA-MASTERPLAN.md#coba-dashboard-tanpa-papan). OTA produksi tetap nonaktif. Gunakan panduan produksi di bawah hanya dari branch rilis yang telah disetujui.

**[Manual hardware control V1.2.5 · ESP32 WSS 1.0.3](docs/MANUAL-HARDWARE-CONTROL.md)** · [Status perangkat R04](docs/MQTT-STATUS-R04.md) · [Paket Arduino IDE](firmware/src/AyuKost_WSS_1.0.3_Arduino_IDE.zip)

Dasbor 60 kamar × 900 VA, satu ESP32 per kamar. MQTT dua arah mendukung profil utama dan profil per kamar. Target mengikuti kalender WIB. Laporan perangkat dan target ditampilkan terpisah. Daya 900 VA adalah kapasitas nominal.

**[Pra-produksi MQTT 1.2.5 di LAB](docs/MQTT.md#pra-produksi-di-vps-lab)** · [Hasil QA](https://github.com/multitek-indo/ayukost.multitekindo.com/actions/workflows/qa.yml)

**[Instalasi VPS produksi dan migrasi dari LAB](docs/VPS-PRODUKSI.md)** · [Catatan versi 1.2.1](docs/MANAGEMENT-V1.2.md)

**Sudah terpasang di VPS?** Gunakan [panduan pembaruan, MQTT, simulator ESP32 dan reset password](docs/MQTT.md). Jangan menjalankan installer awal lagi.

## Instalasi pertama di VPS

Gunakan Debian atau Ubuntu dengan systemd, Python 3.11+ dan terminal interaktif. Proses memakai satu worker Uvicorn, SQLite lokal dan aset web lokal. Tidak perlu Docker, Node.js, layanan database terpisah atau CDN. Host harus bisa mengakses GitHub dan PyPI.

Jika paket prasyarat belum tersedia, pasang paket yang kurang. Installer tidak melakukan upgrade sistem.

```bash
sudo apt-get update
sudo apt-get install -y git python3 python3-venv curl iproute2 ca-certificates util-linux passwd
```

Gunakan cabang utama `main` untuk instalasi baru. Pilih lokasi checkout berbeda dari direktori instalasi `/opt/ayukost`.

```bash
sudo git clone --branch main https://github.com/multitek-indo/ayukost.multitekindo.com.git /opt/ayukost-src &&
cd /opt/ayukost-src &&
bash deploy/install.sh --check &&
sudo bash deploy/install.sh
```

Masukkan kata sandi awal akun `admin` dua kali saat diminta. Lalu atur password sementara untuk reset pengelola dua kali. Panjang masing-masing 12–128 karakter. Isian tidak terlihat saat diketik. Tidak ada kata sandi bawaan dalam kode. Klik nama akun di bilah samping untuk mengganti kata sandi. Semua sesi akun itu akan berakhir.

Pemasang memeriksa port TCP 18960 sebelum persiapan dan sebelum mendaftarkan layanan. Proses berhenti jika port sudah terpakai, nama pengguna sistem, unit, atau lokasi instalasi sudah ada. Jangan gunakan installer untuk memperbarui instalasi yang sudah berjalan.

**Verifikasi di VPS**

```bash
systemctl is-active ayukost.service
ss -ltn 'sport = :18960'
curl -fsS --noproxy '*' http://127.0.0.1:18960/api/health
sudo journalctl -u ayukost.service -n 30 --no-pager
```

Hasil yang diharapkan adalah `active`, listener `127.0.0.1:18960`, dan `{"service":"ayukost","mode":"simulation","release":"mqtt-1","version":"1.2.5","monitor_only":false}`.

**Akses dari laptop**

Buka terminal atau PowerShell baru di laptop. Ganti `USER_SSH` dan `IP_VPS` sesuai akses SSH Anda. Biarkan terminal terbuka.

```bash
ssh -o ExitOnForwardFailure=yes -N -L 127.0.0.1:18960:127.0.0.1:18960 USER_SSH@IP_VPS
```

Buka [http://127.0.0.1:18960](http://127.0.0.1:18960). Jika 18960 sudah digunakan di **laptop**, ubah bagian kiri menjadi `127.0.0.1:18961` dan buka port 18961. Port VPS tetap 18960. Tidak perlu mengubah firewall, DNS, Cloudflare Tunnel, Nginx atau aplikasi lain.

## Coba dalam beberapa menit

1. Masuk sebagai `admin`. Pilih **Simulasi → Muat data contoh** untuk mengisi 52 kamar fiktif saat semua kamar kosong. Contoh terdiri dari 44 aktif, 5 kompensasi, 3 terputus dan 8 kosong.
2. Pilih kamar merah **08 → Lanjutkan periode → Konfirmasi pembayaran**. Periksa jatuh tempo baru dan perubahan status. Konfirmasi hanya setelah menerima pembayaran.
3. Klik **Hapus contoh** dan konfirmasi. Ini membersihkan semua sewa contoh termasuk perubahannya. Sewa yang dibuat di kamar kosong dan catatan aktivitas tetap ada. Untuk mengalihkan satu kamar contoh ke penghuni asli, akhiri sewa contoh dahulu.
4. Pilih kamar kosong atau **Tambah penghuni**. Isi nama, tanggal masuk, kompensasi 0–31 hari serta jumlah bulan yang sudah lunas. Periksa pratinjau sebelum menyimpan.
5. Buka **Jadwal listrik** untuk melihat urutan tanggal putus. Gunakan pencarian dan filter di **Daftar kamar**. **Riwayat aktivitas** bisa difilter per kamar.
6. **Tampilan** menyimpan satu dari lima warna dan mode terang, gelap atau mengikuti sistem untuk setiap akun. Pada layar kecil buka menu kiri atas.

### Cara kalender bekerja

| Contoh untuk kamar 01 | Jatuh tempo | Putus pukul 00.00 WIB jika belum diperpanjang |
| --- | --- | --- |
| Masuk 5 Januari, 0 bulan dibayar, kompensasi 3 hari | 5 Januari | 8 Januari |
| Dikonfirmasi lunas satu bulan | 5 Februari | 8 Februari |
| Diperpanjang satu bulan lagi | 5 Maret | 8 Maret |

- Jika sudah membayar saat masuk, isi **1** sejak awal. Tanggal masuk menjadi patokan bulanan. Tanggal pembayaran tidak menggeser patokan.
- Kompensasi berlaku setiap bulan sampai diubah. Nilai 0 membuat target OFF sejak awal hari jatuh tempo. Mengubah sewa menghitung ulang status seketika.
- Tanggal 31 disesuaikan ke hari terakhir bulan pendek dan kembali ke 31 pada bulan yang memilikinya. Masa kompensasi bisa melintasi pergantian bulan atau tahun.
- Setiap konfirmasi menambah tepat satu bulan, termasuk pembayaran lebih awal. Jika tunggakan melebihi satu periode dan batas baru masih terlewati, target tetap OFF. Dialog menampilkan kondisi tersebut sebelum konfirmasi.
- Target kamar kosong dan yang belum memasuki tanggal masuk adalah OFF. Kompensasi termasuk dalam jumlah listrik menyala. Panel perhatian juga mencakup sewa aktif yang jatuh tempo dalam tiga hari.
- API menghitung status dari tanggal server pada setiap pembacaan. Proses latar belakang memeriksa transisi setiap 30 detik dan saat layanan dimulai. Dasbor aktif memperbarui ringkasan dan daftar setiap 30 detik ketika dialog tertutup. Setelah downtime, status terkini dipulihkan tanpa merekonstruksi semua transisi yang terlewat.
- Versi kamar dan transaksi SQLite mencegah dua konfirmasi bersamaan atas versi yang sama. Jika ada konflik, buka kembali detail. Bila koneksi gagal setelah menekan tombol, periksa riwayat terlebih dahulu.

## Hak akses dan penyimpanan

| Fitur | Super admin | Pengelola |
| --- | --- | --- |
| Kamar, sewa, pembayaran, jadwal dan riwayat kamar | Ya | Ya |
| Data penghuni, foto KTP, transaksi kas dan ekspor | Ya | Ya |
| Nama kos dan lokasi kamar | Ya | Tidak |
| Tema dan kata sandi sendiri | Ya | Ya |
| Tambah dan nonaktifkan pengelola, riwayat administrasi | Ya | Tidak |
| Pengaturan broker dan muat/hapus data contoh secara massal | Ya | Tidak |

Super admin mengatur host, port, pengguna, TLS, dan kata sandi di **Koneksi MQTT**. Profil identik mempertahankan mode. Perubahan profil mengembalikan kamar pengikut ke Pantau setelah konfirmasi daftar AUTO yang terdampak. Aktivasi otomatis dilakukan terpisah per kamar. API tidak mengembalikan kata sandi. Saat tujuan berubah, masukkan ulang kata sandi atau hapus konfigurasi sebelumnya. Gunakan kredensial uji selama tahap ini.

Kata sandi akun disimpan sebagai hash scrypt. Sesi berumur 8 jam. Aplikasi membatasi percobaan login dan perubahan kata sandi yang gagal secara global. Cookie menggunakan HttpOnly dan SameSite Strict. Instalasi awal dikhususkan untuk SSH port forwarding. Sebelum integrasi domain, ganti kata sandi uji, siapkan HTTPS, batasi host dengan `AYUKOST_HOSTS` dan aktifkan `AYUKOST_HTTPS=1` untuk cookie Secure. Lihat [panduan HTTPS dan Cloudflare Tunnel](docs/VPS-PRODUKSI.md).

## Operasi dan pemulihan

| Komponen | Lokasi atau batas |
| --- | --- |
| Aplikasi dan lingkungan Python | `/opt/ayukost` |
| SQLite dan kunci Fernet untuk MQTT dan foto KTP | `/var/lib/ayukost/ayukost.sqlite3` dan `/var/lib/ayukost/broker.key` |
| Unit dan akun terpisah | `/etc/systemd/system/ayukost.service` dan `ayukost` |
| Batas systemd | CPUQuota 40% dari satu inti, MemoryHigh 192 MiB, MemoryMax 256 MiB, TasksMax 48, Nice 10, IOWeight 10 |

Batas adalah konfigurasi layanan. Beban aktual bergantung pada VPS. Periksa penggunaan dengan `systemctl show ayukost.service -p MemoryCurrent -p CPUUsageNSec -p TasksCurrent`.

Cadangkan dari direktori checkout dengan `sudo bash deploy/backup.sh`. Skrip menggunakan SQLite backup API, menghapus sesi dari salinan, memeriksa integritas lalu menyalin kunci ke direktori privat baru di `/var/backups/ayukost`. Salinan lokal memuat data penghuni serta kunci yang dapat membuka kredensial broker. Simpan cadangan terpisah secara terenkripsi dan jangan unggah ke Git. Tanpa kunci yang cocok, foto KTP dan kredensial terenkripsi tidak dapat dipulihkan.

**Hentikan uji dan nonaktifkan autostart** tanpa menghapus data atau mengubah layanan lain.

```bash
sudo systemctl disable --now ayukost.service
```

Untuk mengaktifkan kembali, jalankan `sudo systemctl enable --now ayukost.service`. Untuk memulihkan snapshot V1.2, ikuti [prosedur verifikasi dan pemulihan offline](docs/VPS-PRODUKSI.md).

## Pengembangan dan QA

```bash
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
python storage.py init
python storage.py reset-default
python -m uvicorn app:app --host 127.0.0.1 --port 18960 --no-proxy-headers
```

Gunakan satu worker. Untuk tes di lingkungan pengembangan yang terpisah dari VPS, jalankan perintah berikut dari akar repo.

```bash
python -m pip install httpx==0.28.1 playwright
python -m unittest discover -s tests -v
python -m playwright install chromium
python tests/browser.py
```

Pengujian memakai database sementara dan data sintetis. Hasil tangkapan layar Chromium tersedia pada artefak `ayukost-preview` di GitHub Actions selama lima hari. Font Inter disertakan secara lokal dengan lisensi di [web/Inter-LICENSE.txt](web/Inter-LICENSE.txt).

**Batas tahap ini** — sistem menjalankan komunikasi MQTT. [Firmware uji](firmware/src/main.cpp) menggunakan status logis di RAM tanpa mengendalikan GPIO. Posisi kontak fisik dan tegangan belum diverifikasi.
