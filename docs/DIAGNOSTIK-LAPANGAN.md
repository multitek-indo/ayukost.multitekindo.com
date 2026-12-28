# AyuKost · Demo dan diagnostik ESP32 WSS 1.0.1

**Super Admin → Koneksi MQTT → pilih kamar → Periksa jalur koneksi.** Mulai dari sini ketika ada gangguan. Pemeriksaan mengirim satu ping dengan ID baru dan tidak mengubah jadwal atau status keluaran. Otomatisasi yang sudah aktif tetap berjalan sendiri.

**Batas uji** — [Controller Arduino WSS 1.0.1](../firmware/src/AyuKost%20V1.0.cpp) dan [paket Arduino IDE](../firmware/src/AyuKost_WSS_1.0.1_Arduino_IDE.zip) menggunakan `BENCH_MODE=true`. ON/OFF mengubah status di RAM. GPIO 25, driver, kontak relay, tegangan dan beban belum teruji. Tulisan `[RELAY]` di Serial Monitor juga mengacu pada RAM. Jangan menyimpulkan ada atau tidaknya tegangan dari layar.

## Demo satu papan

1. Gunakan papan tanpa beban pada broker LAB terpisah tanpa penerusan ke produksi. Pastikan satu papan dan satu akun perangkat untuk satu kamar, tanpa simulator pada topik yang sama. Cocokkan label, `ROOM`, ID klien dan profil WSS port 443 jalur `/mqtt`. Contoh kamar 60 memakai `ayukost-esp-60`. Akun dasbor mengirim ke `ayukost/v1/60/cmd` dan membaca `ayukost/v1/60/state`. Akun papan memiliki arah izin sebaliknya.
2. Periksa [syarat tombol BENCH](MQTT.md#tombol-perintah-bench). Khusus proses LAB, `AYUKOST_BENCH_BROKER` harus persis cocok dengan `host:port` profil TLS berakun dan berpassword. Pilih kamar dalam mode pantau tanpa data contoh. Pengunci server `AYUKOST_MONITOR_ONLY=1` selalu memblokir ON/OFF. Pertahankan pengunci tersebut di lingkungan yang memakainya. Pemeriksaan ping tetap tersedia.
3. Buka Serial Monitor pada 115200 baud. Cari `[MQTT] Subscription ready`. Jalankan **Periksa jalur koneksi**. Cocokkan ID ping dengan `[TX]` pada papan, periksa jenis **ESP32 uji** dan catat nilai awal. Untuk pengulangan terukur gunakan **Diagnostik · 3 ping** dan unduh hasilnya.
4. Buka lagi kamar yang sama. Pilih **Kirim ON** dan konfirmasi. Server memeriksa identitas lewat ping baru, memvalidasi sesi serta konfigurasi lagi, lalu mengirim satu SET. Cocokkan **ACK BENCH ON** dengan ID, kamar, perangkat, `op=set`, `kind=bench` dan `on=true` di `[TX]`. Pilih **Periksa jalur koneksi** untuk membaca ulang ON menggunakan ID ping berbeda.
5. Ulangi langkah tersebut dengan **Kirim OFF**. Harus ada ID SET baru, ACK OFF, dan hasil ping OFF. Pastikan tidak ada SET di kamar lain. Target jadwal, laporan rutin dan ACK otomatis memiliki arti terpisah. Laporan rutin dapat menyusul ACK.
6. Untuk uji negatif, putuskan hanya koneksi papan LAB. Jalankan pemeriksaan sekali. Jika broker tetap menjawab, layar menunjukkan PUBACK dan balasan perangkat belum pasti. Sambungkan kembali, pastikan ping pulih dan baca status aktual. Jangan memutus papan milik penghuni.

Jika ping awal gagal sebelum SET, server dapat menyatakan bahwa perintah belum dikirim. Jika waktu habis sesudah pengiriman, hasilnya **belum pasti**. Jangan langsung mengulang. Periksa ID di Serial Monitor, log aplikasi dan hasil ping baru. Menutup dasbor tidak menarik pesan yang sudah diterbitkan. Aplikasi tidak mengulang SET manual. QoS 1 memungkinkan pengiriman ganda di jaringan.

## Menentukan bagian yang perlu diperiksa

| Hasil yang terlihat | Pemeriksaan berikutnya |
|---|---|
| Browser offline atau API tidak terjangkau | Coba dasbor dari jaringan kedua. Jika hanya satu perangkat gagal, periksa koneksi perangkat itu. Jika keduanya gagal, periksa akses ke VPS, proxy, sesi dan layanan aplikasi. Belum ada hasil pengujian broker. |
| MQTT rutin putus, sesi uji mendapat balasan | Jalur baru dari VPS berfungsi saat diuji. Periksa proses bridge, batas sesi, izin profil dan log layanan dasbor. |
| MQTT rutin aktif, login uji gagal | Periksa kebijakan client ID dan kuota koneksi tambahan. Ada sesi tetap serta satu klien sementara `ayu-diag-*` atau `ayu-lab-*`. |
| Kedua koneksi gagal | Ikuti rincian DNS, TLS, WSS, login atau timeout. Periksa listener dan log EMQX dari sisi pengelola broker. Bandingkan dengan akses dari jaringan independen. Timeout dari VPS saja belum membedakan gangguan internet, proxy dan broker mati. |
| Login berhasil, langganan gagal | Periksa ACL subscribe topik `state` untuk akun dasbor. Tahap sesudahnya belum diuji. |
| Langganan berhasil, PUBACK tidak diterima | Periksa koneksi dan hak publish topik `cmd`. Cari ID ping di log broker bila tersedia. |
| PUBACK ada, balasan tidak cocok atau tidak ada | PUBACK mengonfirmasi tahap MQTT di broker. Periksa penerusan pesan, izin dua arah dan papan. Jika perangkat lain pada profil yang sama online, dahulukan pemeriksaan kamar itu. Jika seluruh profil terdampak, periksa juga jaringan bersama dan ACL. |
| Ping cocok dan ACK BENCH cocok | Jalur komunikasi logis berfungsi pada waktu uji. Periksa aspek fisik secara terpisah bersama teknisi. Jenis `sim` hanya menunjukkan tanggapan simulator. |

**Bukti dari papan** — Setiap sekitar 60 detik baris `[SYSTEM]` memuat WiFi, MQTT, RSSI, Heap dan Relay. Jika WiFi bernilai 0, periksa daya, konfigurasi Wi-Fi dan jangkauan. Jika WiFi bernilai 1 dan MQTT 0, periksa akses internet, sinkronisasi jam, WSS, akun dan SUBACK. Jika keduanya 1, cari `[DROP]` untuk alasan paket ditolak atau `[TX]` dengan ID yang sama. TX berarti balasan masuk antrean firmware. Bila dasbor belum menerimanya, telusuri jalur balik melalui broker.

**Catatan uji** — Simpan waktu WIB, kamar, lokasi, ID papan, ID SET, ID ping baca ulang, durasi, nilai logis, serta tahap pertama yang gagal. Hindari menyalin kredensial atau data penghuni. Durasi dihitung di VPS dari pengiriman paket sampai balasan yang cocok, tanpa waktu login MQTT atau akses browser. Jumlah kamar online berasal dari status rutin pada profil yang sama, tanpa ping massal.

## Bukti yang dihasilkan QA

Dalam lingkungan uji terpisah dengan Docker, Git, g++ dan dependensi Python CI, jalankan `python tests/mqtt_integration.py --wss`. Pengujian memakai Mosquitto WSS lokal dengan kredensial sementara. Setelah uji 60 simulator, klien kamar 60 digantikan oleh [adaptor uji](../tests/wss_host.py) yang menjalankan pemroses C++ asli. Tes membandingkan isi sumber controller dengan isi ZIP Arduino, memeriksa revisi ArduinoJson 7.3.1, lalu memverifikasi ACK dan ping baca ulang untuk ON dan OFF. Variabel `ARDUINOJSON_DIR` dapat menunjuk checkout Git lokal versi tersebut.

Transport WSS sisi papan dijalankan oleh adaptor di komputer. Pengujian ini tidak menjalankan Wi-Fi, ESP-IDF atau rangkaian relay pada papan nyata. Bukti lapangan tetap memerlukan pencocokan dengan papan dan broker LAB yang akan digunakan.
