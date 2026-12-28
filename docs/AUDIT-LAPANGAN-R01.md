# AyuKost · Audit kesiapan lapangan R01

28 Desember 2026 WIB · Lanjutan AYUKOST-V1.2-RELEASE-QA-02 · [Acuan main c8c1da6](https://github.com/multitek-indo/ayukost.multitekindo.com/commit/c8c1da61a88570548f718ccb155ae7d163361742)

**Keputusan teknis** — Lanjutkan uji komunikasi satu papan di LAB. Tunda kendali listrik kamar sampai identitas, umpan balik fisik, pemulihan dan prosedur darurat terbukti. Hasil 16/16 UAT pada laporan AYUKOST-PROGRESS-001 R01 adalah laporan tim untuk V1.2. Audit ini memeriksa kode, riwayat GitHub dan pengujian terisolasi. Konfigurasi VPS, ACL EMQX, papan terpasang, beban listrik dan cadangan aktual belum diperiksa langsung.

## 1. Jejak kegagalan CI

| Bukti | Temuan | Verifikasi |
|---|---|---|
| [MQTT gagal](https://github.com/multitek-indo/ayukost.multitekindo.com/actions/runs/52155605224/job/161276440970) | Aktivasi otomatis dari simulator kamar 60 mendapat 409 sesuai pengaman server. Ekspektasi tes sebelumnya salah. | [c2a548f](https://github.com/multitek-indo/ayukost.multitekindo.com/commit/c2a548f5e34a4fae7bb777f956e5848a54129535) menguji penolakan lebih dulu. Identitas esp32 hanya ditiru dalam tes terisolasi. |
| [Bench gagal](https://github.com/multitek-indo/ayukost.multitekindo.com/actions/runs/52155605224/job/161276441099) | PlatformIO ikut membangun controller Arduino WSS dan gagal menemukan WiFiManager.h. | Filter sumber di [platformio.ini](../firmware/platformio.ini) membangun main.cpp saja. Kompilasi controller WSS Arduino tetap terpisah. |
| [PR #3](https://github.com/multitek-indo/ayukost.multitekindo.com/pull/3) | Sudah digabung ke cabang backend V1.1, lalu masuk main melalui PR #2. | [5/5 pada PR #3](https://github.com/multitek-indo/ayukost.multitekindo.com/actions/runs/52161894547) dan [6/6 pada main](https://github.com/multitek-indo/ayukost.multitekindo.com/actions/runs/52178516113), termasuk WSS. |
| [PR #4](https://github.com/multitek-indo/ayukost.multitekindo.com/pull/4) | Perubahan login dan alat diagnosis. [CI tahap pertama](https://github.com/multitek-indo/ayukost.multitekindo.com/actions/runs/52227880231) lulus 6/6. | Periksa enam job pada SHA terakhir sebelum merge. Jangan memakai hasil commit sebelumnya sebagai bukti versi akhir. |

## 2. Risiko dan kriteria penerimaan

P0 menghalangi aktivasi fisik. P1 perlu diselesaikan sebelum memperluas pilot. P2 menyangkut dukungan operasional. Ini skenario risiko berdasarkan kode dan laporan R01 halaman 4–6, bukan catatan insiden aktual.

| Prioritas dan kondisi | Mekanisme saat ini dan dampak | Bukti yang harus tersedia |
|---|---|---|
| P0 · ID salah, papan tertukar, ID ganda | [Bridge](../mqtt_service.py) mencocokkan topik, kamar, perangkat, ID pesan, operasi dan tenggat. Dua papan dengan konfigurasi sama atau label tertukar belum dapat dibedakan dari balasan saja. | Inventaris nomor kamar, lokasi, ID, nomor seri dan akun unik. Uji satu papan terisolasi, cabut dari jaringan uji, buktikan hanya kamarnya kehilangan respons. Verifikasi izin per topik dan ketiadaan klien ganda pada broker. |
| P0 · Relay macet, kontak tidak berubah | [Controller WSS](../firmware/src/AyuKost%20V1.0.cpp) 1.0.1 memakai BENCH_MODE=true. Status berasal dari RAM. Mode perangkat keras membaca GPIO. ACK lama tetap dapat terlihat setelah putus koneksi. | Pisahkan target, laporan logis, waktu ACK, kontak bantu dan tegangan. Teknisi memverifikasi rangkaian, proteksi dan pemutusan darurat. Uji ketidakcocokan kontak dengan perangkat uji dan bukti alarm. Jangan menganggap ping sukses sebagai izin aktivasi. |
| P0 · Salah mengaktifkan otomatisasi | [API](../app.py) menguji status online, jenis esp32, data contoh, versi dan target. Aktivasi bisa langsung mengikuti target OFF pada kamar kosong, terjadwal atau menunggak. Menonaktifkan otomatisasi hanya menghentikan perintah baru. | Pastikan target WIB dan kebijakan pengelola sudah benar. Verifikasi pengunci monitor_only di LAB. Jangan memakai perubahan sewa, pembayaran, mode otomatis atau profil broker untuk memancing uji ON/OFF. |
| P0 · Server, broker, Wi-Fi atau internet terputus saat jatuh tempo | Jadwal ada di server. Saat terputus papan yang tetap berdaya mempertahankan output. Ping berkala 30 detik, tenggat pesan 12 detik, jeda koneksi ulang server sampai 60 detik. Tidak ada jaminan perubahan tepat tengah malam saat offline. | Uji terpisah sebelum dan sesudah 00.00 WIB. Pastikan status menjadi tidak diketahui, balasan lama diabaikan, lalu status segar mendahului rekonsiliasi target terbaru. Tetapkan petugas dan prosedur ketika data kedaluwarsa. |
| P0 · PLN pulih, jam salah atau memori gagal | Pada mode perangkat keras output diinisialisasi OFF sebelum pemulihan status. NVS menyimpan waktu dan status bersama. Belum ada validasi bahwa status masih cocok dengan jadwal setelah padam. Kegagalan simpan dapat membiarkan output lama. BENCH melewati jalur GPIO dan NVS. | Uji putus daya terkontrol di LAB, boot ulang, jam belum sinkron, data kosong dan kesalahan memori. Rekam transisi oleh teknisi. Setujui kebijakan pemulihan dan jeda sebelum memasang ke penghuni. |
| P1 · Putus serentak atau satu ACL ditolak | Profil utama berbagi koneksi. Profil khusus berdiri sendiri. Perubahan anggota dapat membentuk ulang kanal. Menyimpan broker utama mengembalikan semua kamar pewaris ke pantau. | Uji 1, 5, 20, 60 klien pada jaringan target. Catat waktu pulih per kamar, kehilangan ACK, identitas ganda, CPU, memori, antrean dan latensi API. Pastikan tidak ada perintah lintas kamar. |
| P1 · Perpanjangan, kas dan data bersamaan | [Kalender](../billing.py) mengikuti WIB, batas putus inklusif dan penagihan bulanan dari tanggal awal. Versi kamar mencegah dua perubahan dengan versi sama. Perpanjangan satu bulan dapat tetap menunggak. Transaksi kas terpisah dari perpanjangan. | Simulasikan akhir bulan, tahun kabisat, dua operator, koneksi terputus sesudah simpan dan transaksi ulang. Cocokkan kas dengan sewa. ID formulir baru dapat mencatat transaksi tambahan. |
| P1 · Identitas, KTP dan checkout | Registrasi dan unggah foto dilakukan terpisah. Koreksi nama/tanggal atau checkout dapat menghapus profil. Riwayat lama tidak menyimpan identitas lengkap. Akun pengelola aktif dapat mengakses foto dan kas. | Uji kegagalan unggah serta pergantian penghuni. Tetapkan akses, masa simpan dan jejak akses foto. Untuk riwayat baru, tetapkan data minimum yang boleh disimpan sebelum mengubah penyimpanan. Jangan mengaitkan penghuni saat ini ke peristiwa lama atau menyalin foto ke log. |
| P1 · Backup, disk penuh, rollback | [Backup lokal](../deploy/backup.sh) berisi SQLite dan kunci. Foto dan rahasia broker terenkripsi, data kontak dan kas ada di SQLite. [Restore offline](../deploy/prepare_restore.py) membuang sesi dan mematikan otomatisasi. Rollback runtime mempertahankan data. | Validasi cadangan terenkripsi di luar VPS dan kapasitas disk. Latih restore terpisah, cocokkan 60 ID, jumlah akun, profil, foto uji dan kas. Catat waktu pemulihan dan batas kehilangan data yang disetujui. |
| P1 · Beban dan satu proses | [Unit systemd](../deploy/ayukost.service) menetapkan satu worker, CPUQuota 40%, MemoryMax 256M dan batas konkurensi 32. Pengolahan foto dan ekspor besar dibatasi satu proses sekaligus. Ekspor maksimal 5.000 baris. | Uji unduhan, unggah dan koneksi ulang bersamaan. Periksa error 503, restart, waktu tulis SQLite, durasi ACK dan beban aktual sebelum mengubah batas. |
| P2 · Branding dan sesi | Halaman login sebelumnya memuat teks tetap dan hanya menautkan SVG. Nama kos sekarang publik melalui GET /api/branding. | Uji tab baru, logout, sesi kedaluwarsa, kembali ke tab, nama panjang dan teks mirip HTML. Periksa cache proxy bila ikon lama masih tampil. Jangan masukkan data privat pada nama kos. |

## 3. Panduan uji Super Admin

Catatan versi berikutnya — Simulasi lokal R01 di bawah diganti dengan [perintah BENCH di broker LAB terisolasi](MQTT.md#tombol-perintah-bench). Panel tiga ping kini bernama **Diagnostik · 3 ping**. Langkah berikut mendokumentasikan kondisi saat audit R01.

1. Siapkan papan uji terpisah dari beban dan broker LAB yang terisolasi. Periksa [kontrak MQTT](MQTT.md), identitas, akun dan izin. Pastikan mode pantau, tanpa data contoh di kamar uji. Jangan mengubah konfigurasi produksi untuk menjalankan pengujian.
2. Buka **Koneksi MQTT → nomor kamar → Uji manual ESP32**. Cocokkan ID di layar, label fisik, lokasi dan Serial Monitor. Pilih **ID sesuai · Mulai 3 ping**.
3. Setiap ping memakai endpoint uji yang sudah ada. Antarmuka menunggu token penyelesaian yang sesuai, status online dan hasil positif. Batas 35 detik per langkah termasuk antrean dan pembaruan layar. Menutup dialog menghentikan langkah berikutnya. Ping yang telah masuk antrean bisa tetap selesai.
4. Periksa jenis balasan. Simulator hanya menguji perangkat lunak. Tiga respons BENCH membuka simulasi ON/OFF lokal selama 15 detik. Tombol ini tidak menghasilkan SET, tidak mengubah mode dan tidak memerlukan pengembalian otomatis. Mode otomatis yang sudah aktif tidak dapat memakai uji terpandu.
5. Pilih **Unduh hasil uji** sebelum menutup dialog. Simpan berkas per kamar bersama catatan instalasi. Log aplikasi mencatat aktor dan kamar saat ping masuk antrean. Berkas hasil di browser memuat waktu, akun, ID, laporan digital dan hasil pengecekan. Waktu yang ditampilkan berasal dari status terakhir, bukan pengukuran latensi jaringan.
6. Jika gagal, pisahkan masalah broker, ACL, identitas, waktu, koneksi papan dan jaringan browser. Ulangi setelah penyebab diperiksa. Jika jenis perangkat berubah atau ada keraguan pemetaan, hentikan perluasan.

## 4. Urutan perluasan dan pemulihan

| Cakupan | Syarat melanjutkan |
|---|---|
| 1 kamar LAB | 3/3 ping sesuai, uji negatif saat papan offline, bukti identitas. Selesaikan seluruh P0 sebelum uji fisik berizin. |
| 5 kamar | Bukti uji satu kamar diterima. Uji isolasi, gangguan, jam, perpindahan jadwal dan pemulihan. |
| 20 kamar | Tidak ada salah kamar atau gangguan kritis terbuka. Pantau broker dan VPS saat sambung ulang serta aktivitas administrasi. |
| 60 kamar | Verifikasi setiap papan, catatan gangguan dan pemulihan, prosedur operator, serta persetujuan pengelola dan teknisi. |

Hentikan perluasan bila identitas ganda, status tidak diketahui berkepanjangan, ketidaksesuaian kontak atau kegagalan pemulihan muncul. Bawa sistem ke kondisi aman sesuai prosedur lokasi. Mode pantau tidak menjamin output OFF.

**Sebelum merge** — jalankan QA dashboard, mqtt, mqtt-wss, esp32-bench, installer dan upgrade untuk commit yang sama. Periksa diff terhadap main. Versi health masih 1.2.2, jadi gunakan SHA untuk membedakan cabang ini. Sebelum deploy terpisah, catat SHA lama, verifikasi snapshot dan rencana pemulihan [VPS](VPS-PRODUKSI.md). Selama PR belum diterapkan, pembatalan cukup dengan tidak menggabungkannya.
