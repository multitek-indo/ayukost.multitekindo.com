# Kontrol perangkat keras manual — V1.2.5

Super Admin dapat meminta target ON/OFF sementara untuk satu kamar dari **Koneksi MQTT**. Perintah menggunakan Bridge MQTT produksi dan `Channel.send_one` yang sudah ada; fitur ini tidak membuat publisher kedua dan tidak mengubah firmware ESP32 WSS 1.0.3 atau perilaku BENCH.

## Pengaman dan arbitrasi

- Kontrol manual hanya tersedia untuk ESP32 yang online, terhubung, dan identitas papannya terikat ke kamar tersebut, selama kamar tetap dalam mode AUTO. Data contoh, simulator, papan BENCH, revisi usang, kondisi peringatan, SET yang masih menunggu, dan antrean audit yang tidak sehat akan ditolak.
- Dashboard meminta lease selama 300 detik. API menerima durasi integer ketat 1–300 detik. Lease aktif tidak dapat ditimpa; batalkan lebih dahulu.
- Bridge mengurutkan SET manual dan jadwal lewat kanal kamar yang sama. Sebelum mengirim SET QoS 1 non-retained, Bridge meminta PING berkorelasi yang segar untuk override tersebut. PUBACK broker saja bukan ACK ESP32.
- Saat lease berakhir atau dibatalkan, Bridge membuang konfirmasi lama dan mengikuti target jadwal terbaru setelah PING baru. Lease juga dibatalkan jika AUTO, jadwal, konfigurasi/profil, identitas papan, koneksi/sesi MQTT, Monitor Only, atau kesehatan audit berubah. Perintah manual tidak diantrekan untuk perangkat offline.
- Override hanya berada di memori proses. Restart layanan membuang lease; saat tersambung kembali, AUTO mencocokkan jadwal terkini setelah PING baru. Database dan keluaran firmware tidak dipakai untuk menyimpan atau memulihkan target manual.
- Penerimaan permintaan, pembatalan, serta pembatalan otomatis/kedaluwarsa dicatat dengan aktor, kamar, target dan hasil. Penerimaan API berarti **server menerima permintaan terbatas tersebut**, bukan berarti MQTT menerbitkan perintah atau ESP32 telah bertindak.

## Membaca status perangkat

Dialog kamar memisahkan status berikut:

| Tampilan | Yang dikonfirmasi |
| --- | --- |
| Diterima server / override aktif | Server memiliki lease aktif di memori. |
| SET terkirim · menunggu ACK | Bridge mengirim SET lewat kanal produksi; belum ada ACK ESP32 yang cocok. |
| ACK ESP32 | Balasan yang cocok dengan SET produksi diterima. Waktu ACK ditampilkan; tanpa ACK, hasilnya belum diketahui. |
| Kontak bantu | Umpan balik kontak tambahan opsional yang dilaporkan ESP32. Ini terpisah dari keluaran logis dan ACK. |
| Target jadwal | Target kalender terkini yang akan diikuti AUTO setelah lease manual berakhir. |
| Sisa override | Sisa waktu lease, maksimal 300 detik. |

ACK mengonfirmasi laporan keluaran logis ESP32, bukan posisi kontak relay, tegangan listrik, atau keselamatan instalasi. Lakukan uji commissioning dengan beban listrik utama terisolasi. Teknisi berkualifikasi harus memeriksa GPIO, kontak umpan balik terisolasi dan relay sesuai prosedur lokasi sebelum beban disambungkan.

## Kontrak API

- `POST /api/mqtt/{room}/manual` menerima `{ "target": true|false, "duration": 1..300, "control_revision": "..." }`. Hanya Super Admin yang dapat menggunakannya; pemeriksaan CSRF/header dan cookie yang berlaku tetap diwajibkan. Respons berisi `accepted`, kamar/perangkat, target, waktu akhir dan revisi lease.
- `DELETE /api/mqtt/{room}/manual` menerima `{ "revision": "..." }` dan hanya membatalkan lease yang cocok. Revisi usang menghasilkan conflict, bukan membatalkan permintaan yang lebih baru.
- `GET /api/mqtt` melaporkan `manual_override`, `manual_target`, `manual_remaining`, `manual_ack_at` dan revisi lease per kamar. `contact` tetap menjadi kolom umpan balik perangkat keras yang terpisah.
- `AYUKOST_MONITOR_ONLY=1` global memblokir perintah baru dan membatalkan lease aktif. Jangan melepas pengunci produksi untuk mengatasi penolakan API.

## Rollout dan rollback VPS

Jangan deploy atau merge tanpa persetujuan eksplisit. Tinjau pull request dan hasil CI yang berhasil terlebih dahulu. Pastikan jadwal pemeliharaan, backup terenkripsi di luar VPS yang masih berlaku, akses SSH pemulihan, serta rencana commissioning perangkat keras yang aman. Jangan mengubah database produksi sebagai langkah rollout.

Dari checkout V1.2.5 yang sudah diverifikasi di VPS, jalankan preflight dan rollout hanya setelah mendapat persetujuan:

```bash
sudo bash deploy/upgrade.sh --check
sudo bash deploy/upgrade.sh
systemctl is-active ayukost.service
curl -fsS --noproxy '*' http://127.0.0.1:18960/api/health
sudo journalctl -u ayukost.service -n 40 --no-pager
```

Pastikan health melaporkan versi `1.2.5`, nilai `monitor_only` yang diharapkan dan layanan aktif. Upgrade memasang `manual_control.py` bersama aplikasi; tidak ada migrasi skema database untuk lease manual. Uji dashboard dengan ESP32 uji AUTO pada konfigurasi terisolasi. Verifikasi penerimaan server, ACK yang cocok, umpan balik kontak jika ada, pembatalan, kedaluwarsa, perubahan jadwal, putus koneksi dan restart sebelum commissioning perangkat keras.

Jika rollback disetujui dan runtime V1.2.5 masih menjadi checkpoint terbaru, jalankan sekali dari checkout sumber:

```bash
sudo bash deploy/upgrade.sh --rollback
systemctl is-active ayukost.service
curl -fsS --noproxy '*' http://127.0.0.1:18960/api/health
```

Rollback memulihkan runtime aplikasi dan unit systemd sebelumnya; database dan firmware tidak dikembalikan. V1.2.5 tidak menambahkan data manual yang persisten. Pastikan versi health lama dan kondisi Monitor Only. Perintah rollback umum ditujukan untuk instalasi produksi; `--rollback-r05` hanya untuk pengujian rollback pra-produksi dan mensyaratkan pengunci pantau.

## Bukti pengujian dan batasan tersisa

Pengujian API dan kanal otomatis memverifikasi hak akses, validasi ketat, konflik revisi, pengunci global, status lease, pembatalan, alur PING/SET berkorelasi, serta pemisahan ACK dan umpan balik kontak. Gangguan broker/jaringan dan perilaku relay listrik tetap memerlukan pengujian integrasi terisolasi dan commissioning fisik. Bridge berjalan dalam satu proses; jangan menjalankan beberapa worker Uvicorn terhadap broker yang sama.
