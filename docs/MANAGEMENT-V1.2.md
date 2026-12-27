# AyuKost 1.2.1

Rilis aplikasi untuk satu lokasi berisi 60 kamar. Lihat [panduan VPS](VPS-PRODUKSI.md) untuk pemasangan, pemindahan data, verifikasi dan rollback. Hasil CI per commit tersedia pada [PR #2](https://github.com/multitek-indo/ayukost.multitekindo.com/pull/2/checks).

## Perubahan dari V1.2 LAB

- Registrasi lengkap mengikuti kamar yang dipilih. Form menolak data usang ketika pengelola lain mengubah sewa. Jumlah bulan dibayar, kompensasi dan versi berasal dari satu pembacaan.
- Mengganti nama atau tanggal masuk menghapus kaitan identitas lama dan foto. Dasbor meminta konfirmasi. Akhiri sewa sebelum mendaftarkan orang berbeda. Setelah registrasi, unggah foto merupakan langkah terpisah. Bila gagal, periksa profil sebelum mengulang.
- Foto JPEG/PNG diperiksa sampai tahap dekode. Batas 2 MiB dan 16 megapiksel per foto. Unduhan dari dasbor memeriksa versi kamar. Sistem memproses satu permintaan besar sekaligus. Ulangi beberapa saat kemudian bila layanan sedang sibuk.
- Kas tetap dicatat manual. Konfirmasi pembayaran sewa hanya memperpanjang periode. Pengiriman ulang dari form yang sama memakai ID transaksi yang sama. Membuka form baru membuat ID baru. Periksa riwayat bila koneksi terputus.
- Laporan Excel dan PDF dibatasi 5.000 transaksi per periode. Ekspor menulis baris bertahap. Bila periode terlalu besar, pilih rentang yang lebih pendek.
- Pembaruan menambah kolom opsional dan indeks unik untuk ID permintaan kas. Baris lama tetap dapat dibaca. Kode reset aktif dipertahankan saat upgrade. Snapshot untuk migrasi dilengkapi checksum.
- Topik, interlock dan jadwal MQTT tetap mengikuti [kontrak perangkat](MQTT.md). Dashboard menonaktifkan tombol aktivasi untuk simulator dan bench. Build PlatformIO standar hanya untuk bench.

## Ruang lingkup pengujian

Periksa job dashboard, MQTT, installer, upgrade dan ESP32 bench untuk SHA yang dipasang. Job dashboard menjalankan tes API dan Chromium. Uji MQTT memakai broker TLS sementara dengan 60 klien simulasi dan emulasi identitas perangkat di satu kamar. Uji upgrade mencakup pemulihan runtime lama dan persiapan snapshot terpisah.

CI tidak menguji akun EMQX milik operator, rute WSS publik, ESP32 lapangan, kontaktor atau tegangan kamar. Sebelum kontrol fisik, uji terpisah dengan teknisi yang bertanggung jawab. Jangan mengaktifkan otomatisasi selama migrasi.

## Data pribadi

Admin dan pengelola aktif dapat membuka profil, mengunduh foto, dan mengakses kas. Batasi akun kepada petugas berwenang. Foto dan kredensial broker memakai Fernet, sedangkan data kontak dan kas ada di SQLite tanpa enkripsi aplikasi. Lindungi volume, kunci, salinan dan hasil ekspor. Tentukan masa retensi dan pemusnahan cadangan. Penghapusan profil aktif tidak menghapus salinan lama.
