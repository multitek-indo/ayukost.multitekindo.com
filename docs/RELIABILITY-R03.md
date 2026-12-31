# AyuKost R03 · server 1.2.3 dan Arduino WSS 1.0.3

Arsip versi 1.2.3. Panduan terbaru tersedia di [Status MQTT per kamar dan pembaruan VPS 1.2.4](MQTT-STATUS-R04.md).

## Memperbarui VPS yang sudah terpasang

Gunakan checkout tepercaya untuk revisi yang sudah lulus QA. Perintah ini dijalankan dari akar revisi tersebut pada VPS Debian/Ubuntu dengan satu layanan ayukost.service, runtime /opt/ayukost dan SQLite di /var/lib/ayukost. Siapkan terminal interaktif, koneksi paket Python, ruang untuk rilis baru dan cadangan, serta jadwal pemeliharaan. Hindari perubahan sewa selama perpindahan versi.

1. Jalankan pemeriksaan tanpa migrasi atau restart.

   ```bash
   sudo bash deploy/upgrade.sh --check
   ```

2. Jika ada AUTO tersimpan, pembaruan Pantau berhenti. Tinjau kondisi setiap kamar bersama operator. Mode Pantau menghentikan perintah baru, posisi kontak yang ada harus diverifikasi di lokasi. Hindari melepas pengunci atau mengedit DB untuk melewati pemeriksaan.

3. Saat siap, jalankan pembaruan dalam mode Pantau.

   ```bash
   sudo bash deploy/upgrade.sh --preproduction
   systemctl is-active ayukost.service
   curl -fsS --noproxy '*' http://127.0.0.1:18960/api/health
   ```

   Skrip menyiapkan lingkungan Python baru, mencadangkan DB dan kunci, menjalankan migrasi aditif, menyimpan runtime dan unit sebelumnya lalu mengganti aplikasi. Layanan mengalami jeda. Drop-in systemd lama dipertahankan. Pengecekan AUTO diulang sesudah layanan berhenti. Bila validasi aplikasi baru gagal, skrip berusaha mengembalikan aplikasi lama. Simpan lokasi cadangan dan amankan salinan terenkripsi di luar VPS.

4. Pastikan versi 1.2.3 dan monitor_only bernilai true. Mode simulation berarti belum ada broker aktif. Mode monitor memakai PING tanpa SET. Pastikan tidak ada perubahan akun, kamar, kas, dan konfigurasi. Buka ulang dasbor, lalu lihat **Koneksi MQTT**. Bandingkan status perangkat dan jalankan tiga ping pada papan LAB. Health hanya memeriksa layanan dan DB. Kesehatan bridge, ketidaksesuaian target, status AUTO tersimpan dan kegagalan log ada di panel admin.

5. Jika harus membatalkan pembaruan terbaru, pastikan tidak ada jadwal yang sedang diaktifkan. Gunakan perintah berikut dari revisi R03.

   ```bash
   sudo bash deploy/upgrade.sh --rollback-r03
   ```

   Pemeriksaan memastikan checkpoint cocok dengan runtime dan tidak ada AUTO tersimpan. Rollback runtime mempertahankan DB serta kolom tambahan. Pengunci yang dibuat khusus saat pembaruan dilepas saat kembali ke runtime sebelumnya. Periksa ulang versi, mode, dan status kamar. Untuk pemulihan DB terpisah lihat [panduan VPS](VPS-PRODUKSI.md). Jangan menyalakan dua bridge ke kamar yang sama.

## Alur operasi

- Simpan ulang profil yang sama tidak mereset AUTO. Perubahan profil memerlukan daftar persis kamar AUTO terdampak dan mengembalikannya ke Pantau. Bila dialog aktivasi lama atau terjadi konflik, muat ulang panel lalu cocokkan ID, target, lokasi, dan profil. Penghentian AUTO tetap tersedia. Pengunci server juga memblokir SET BENCH.
- Perpanjangan satu bulan dapat sekaligus menambah pemasukan bila nominal diisi. Kosongkan bila pembayaran sudah dicatat. Data contoh tidak dapat menambah kas lewat perpanjangan. Registrasi, pembayaran dan checkout baru menyimpan nama dalam riwayat yang terlihat oleh peran dengan akses riwayat kamar. Foto dan nomor identitas tidak disalin ke log. Riwayat lama tidak diisi ulang. Checkout mengubah target menjadi OFF dan mempertahankan AUTO kamar. Pastikan laporan OFF dan keadaan kontak sebelum serah terima.
- Backend menuntut PING segar sesuai versi sewa dan profil sebelum SET. SUBACK parsial dicoba lagi untuk kamar yang ditolak. Timeout publish tunggal memicu PING baru setelah jeda, gangguan transport tetap menyambung ulang kanal. Penulis log MQTT terpisah memakai antrean RAM 256 entri dengan penahanan SET otomatis saat ada galat penulisan atau antrean mencapai 192. Kegagalan daya mendadak dapat menghilangkan log yang belum ditulis. Periksa disk dan log layanan jika ada alarm.
- Tidak ada aktivasi manual produksi. Untuk uji ON/OFF RAM gunakan prosedur [broker LAB terisolasi](MQTT.md) pada server khusus uji. Jangan melepas pengunci pra-produksi demi demonstrasi.

## Kompatibilitas firmware

Pasang server lebih dulu. VPS tidak melakukan flash jarak jauh. [ZIP 1.0.3](../firmware/src/AyuKost_WSS_1.0.3_Arduino_IDE.zip) tetap BENCH secara bawaan. Gunakan header privat per papan. Jangan memasukkan sandi ke Git. Lihat [Wi-Fi](ESP32-WIFI.md).

- Firmware baru mengirim versi, ID papan dan ID sesi MQTT. HARDWARE hanya menerima SET dengan sesi yang cocok. Saat AUTO diaktifkan dengan papan baru, backend menyimpan ID papan. Jika ID berubah, SET ditahan sampai operator memeriksa ulang perangkat dan mengonfirmasi lagi. Klien lama tanpa ID papan belum mendapat perlindungan identitas yang sama. Gunakan akun dan ACL unik per papan.
- Mode HARDWARE memulai GPIO dalam keadaan OFF. ON dari NVS tidak dipulihkan sendiri. Menunggu waktu valid, sambungan, PING dan SET yang sah dapat membuat kamar yang sudah membayar tetap OFF saat server tidak terjangkau. Selama hanya jaringan yang hilang, keluaran sebelumnya bertahan. Jadwal tetap dihitung di VPS. Tidak ada jaminan pemutusan tepat waktu saat offline. Setujui kebijakan ini dan siapkan prosedur lokal sebelum menghubungkan beban. Jangan melakukan downgrade pada perangkat terhubung ke beban karena rekaman 1.0.2 lama dapat berisi ON.
- Kontak bantu bersifat opsional dan dinonaktifkan secara bawaan. Untuk uji terisolasi, teknisi harus lebih dahulu memvalidasi input kontak aktif LOW yang sesuai dan mengatur AYUKOST_CONTACT_PIN pada header pribadi ke GPIO 32 atau 33. Setelah jeda stabilisasi 1,5 detik, balasan dapat berisi status kontak. Ketidaksesuaian menahan SET dan memerlukan pemeriksaan. Ini bukan pengukuran tegangan. Jangan hubungkan listrik jaringan ke GPIO.
- Uji 1, 5, 20, lalu 60 papan. Simulasikan daya padam melewati tengah malam WIB, IP hilang, NTP terputus, EMQX dan VPS mati, izin topik ditolak, pergantian perangkat, kontak tidak sesuai dan disk lambat. Catat durasi pulih, umur laporan, ACK, kontak, jumlah restart dan konsumsi memori. Hentikan perluasan bila terjadi salah kamar atau perubahan tanpa izin.

## Verifikasi lokal pada komputer uji

Gunakan Python 3.12 dengan requirements.txt, httpx 0.28.1 dan g++ C++17.

```bash
python3 -m unittest discover -s tests -v
python3 firmware/package_wss.py --check
node --check web/dashboard.js
node --check web/devices.js
bash -n deploy/upgrade.sh
```

Tes tambahan R03 berada di tests/test_reliability.py dan tests/test_wifi_recovery.py. Uji upgrade penuh berjalan di mesin GitHub Actions sementara. Jangan menjalankan fixture instalasi CI di VPS.
