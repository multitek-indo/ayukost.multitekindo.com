# Status MQTT per kamar · R04

Dokumen ini mencatat perubahan versi 1.2.4. Untuk kontrol perangkat keras manual V1.2.5, lihat [panduan kontrol dan rollout](MANUAL-HARDWARE-CONTROL.md).

Server 1.2.4 memperbarui panel **Super Admin → Koneksi MQTT**. Paket Arduino WSS tetap 1.0.3. Perubahan panel tidak mengaktifkan AUTO, mengirim SET tambahan, atau memerlukan penggantian firmware.

## Membaca peta

**Topik balasan** menghitung langganan yang diterima broker. **Perangkat online** menghitung kamar dengan balasan baru yang cocok dan tanpa peringatan aktif. Satu kamar dapat menerima balasan sekaligus melaporkan gangguan, misalnya kontak bantu tidak sesuai. Kamar seperti itu masuk jumlah Gangguan. Jenis pengirim terlihat di detail kamar. Simulator dapat menjawab PING.

| Warna dan label | Arti | Tindakan |
| --- | --- | --- |
| Abu-abu · Belum diatur | Kamar belum memiliki profil MQTT aktif. | Periksa pilihan broker utama atau khusus. |
| Abu-abu · Belum terdeteksi | Ruang belum memiliki riwayat balasan yang sesuai sejak pencatatan dimulai. | Jika papan sudah dipasang, gunakan **Periksa jalur koneksi**. Periksa juga daya, Wi-Fi, jam, ID dan izin topik. |
| Hijau · Online | Balasan terbaru cocok dan tidak ada peringatan. | Cocokkan jenis pengirim, firmware dan identitas. |
| Kuning · Mencoba ulang | Server menunggu balasan baru dari kamar yang dikenali, termasuk setelah restart atau satu PING terlewat. | Periksa waktu laporan dan jumlah ping gagal. Server tetap mencoba. |
| Merah · Gangguan | Dua PING berturut-turut tidak dijawab pada kamar yang dikenali, atau ada masalah eksplisit. | Pilih kamar untuk membaca alasan. Jika banyak kamar terdampak, periksa jalur bersama lebih dulu. |

Klik label untuk memfilter peta. Klik sekali lagi untuk menampilkan semua kamar. Ketika laporan kedaluwarsa, nilai keluaran menjadi tidak diketahui. Waktu laporan terakhir dalam sesi tetap dapat ditampilkan. Warna menunjukkan kondisi komunikasi dan peringatan, bukan tegangan di kamar.

Kesalahan broker, ACL, publikasi yang gagal dikonfirmasi, ACK SET yang hilang, identitas yang berubah saat terikat dan laporan gangguan perangkat mendapat prioritas merah. Status **Mencoba ulang** menggambarkan upaya server, bukan bukti bahwa WiFiManager di lokasi sedang aktif. Kamar dengan AUTO tersimpan atau papan terikat tetap dianggap perlu menjawab. Aturan PING, batas kesegaran, keputusan sewa, pengunci Pantau dan syarat SET tetap berlaku.

## Contoh uji tanpa perangkat

Misalkan 60 topik diterima dan belum ada balasan, AUTO tersimpan nol, serta tidak ada kesalahan broker. Setelah 11 siklus tanpa balasan, harapkan 60 Belum terdeteksi, 0 Gangguan, 660 ping awal tanpa balasan, 0 timeout operasional. Bila satu papan kemudian menjawab dengan normal, petanya menjadi 1 Online dan 59 Belum terdeteksi. Total sebelumnya tetap terlihat.

- **Ping awal tanpa balasan** menghitung PING kedaluwarsa ketika kamar belum dikenali dan belum diwajibkan menjawab.
- **Timeout operasional** menghitung timeout lain, termasuk PING kamar yang dikenali, kegagalan konfirmasi publikasi dan ACK SET yang hilang. **Total timeout sesi** adalah jumlah kedua kategori. Pengelompokan dilakukan saat kejadian. Perangkat yang pulih tidak memindahkan angka lama.
- Interval rutin 30 detik, tenggat balasan 12 detik. Dalam kondisi ideal, setelah balasan terakhir, satu PING terlewat sekitar detik ke-42 dan dua sekitar detik ke-72. Uji manual, keterlambatan jaringan atau penyambungan ulang dapat mengubah waktunya. Dasbor memuat ulang setiap 5 detik.
- Penghitung berada di RAM dan diulang saat kanal dibuat ulang, misalnya layanan restart atau anggota profil berubah. Perintah uji pada kanal rutin ikut dihitung. **Periksa jalur koneksi** memakai klien terpisah.
- Kolom tambahan `devices.first_reply_at` mencatat waktu pertama balasan PING yang cocok dari pengirim berjenis `bench` atau `esp32` di kanal rutin, per nomor kamar sejak 1.2.4. Penulisan lewat antrean yang sama dengan log, tanpa pembaruan per heartbeat. Sebelum transaksi tersimpan, listrik padam dapat menghilangkan penanda ini. Data lama tidak diisi dengan perkiraan. Penanda tetap ada setelah ganti broker atau penghuni. Simulator hanya dikenali selama sesi kanal. Penanda tidak menyimpan atau memulihkan keluaran relay, sesi atau status online.
- Kamar yang sama sekali belum berhasil menjawab dapat tetap abu-abu meskipun perangkat sudah dipasang. Cocokkan dengan daftar pemasangan. Untuk kendala gunakan [panduan diagnostik](DIAGNOSTIK-LAPANGAN.md).

## Pembaruan dari 1.2.3 dalam mode Pantau

Gunakan terminal interaktif dan sumber 1.2.4 yang sudah diverifikasi. Jalankan dari direktori sumber rilis, di luar runtime /opt/ayukost. Hentikan input transaksi selama pergantian versi. Skrip perlu akses ke paket Python dan ruang untuk cadangan beserta rilis baru.

```bash
sudo bash deploy/upgrade.sh --check
sudo bash deploy/upgrade.sh --preproduction
systemctl is-active ayukost.service
curl -fsS --noproxy '*' http://127.0.0.1:18960/api/health
```

Pemeriksaan pertama tidak melakukan migrasi atau restart. Langkah kedua mencadangkan database dan kunci, menjalankan migrasi aditif, menyiapkan checkpoint runtime dan melakukan restart singkat. Jika ada AUTO tersimpan, hentikan proses dan tinjau bersama operator. Jangan mengedit data untuk melewati pemeriksaan.

Pastikan layanan aktif, versi 1.2.4 dan `monitor_only` bernilai true. Simpan lokasi cadangan. Muat ulang halaman dan cocokkan jumlah topik, balasan, gangguan serta AUTO. Contoh 660 di atas merupakan ilustrasi penghitung dan tidak perlu ditunggu.

Untuk membatalkan pembaruan terbaru dari revisi ini, jalankan `sudo bash deploy/upgrade.sh --rollback-r04` dari sumber 1.2.4. Jalankan pemeriksaan layanan kembali. Skrip memeriksa versi runtime, tujuan checkpoint serta AUTO tersimpan sebelum memulihkan aplikasi sebelumnya. Database dan kunci tetap digunakan, termasuk kolom tambahan. Pembaruan dari 1.2.3 yang sebelumnya memakai pengunci Pantau mempertahankan pengunci tersebut. Lihat [panduan VPS](VPS-PRODUKSI.md) untuk pemulihan data terpisah.

Jika systemd menolak start saat pergantian versi dengan hasil `start-limit-hit`, skrip menjalankan [reset-failed untuk ayukost.service](https://www.freedesktop.org/software/systemd/man/latest/systemctl.html) dan mencoba sekali lagi. Batas restart pada unit tetap berlaku. Bila gagal, periksa `journalctl -u ayukost.service -n 60 --no-pager` sebelum tindakan lanjutan.

## Cakupan uji

Uji otomatis menggunakan SQLite sementara, jam simulasi, Chromium serta broker TLS dan WSS sementara. Uji ini dapat dijalankan tanpa perangkat fisik melalui alur QA GitHub. Jangan menjalankan skrip instalasi khusus pengujian di VPS. Pengujian Wi-Fi, kehilangan daya, kontak dan beban fisik tetap terpisah. Lihat [perilaku firmware dan kontrol R03](RELIABILITY-R03.md).
