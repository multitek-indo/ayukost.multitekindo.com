# Firmware Repository produksi
Target V1.3.2. Firmware 1.0.3 tetap digunakan untuk kontrol MQTT. Penyimpanan rilis tidak mengaktifkan OTA. Firmware lama tidak diasumsikan mendukung OTA.

## Provisioning
Pada komputer penandatangan offline, buat kunci khusus proyek (jangan menimpa kunci yang sudah ada):
```bash
umask 077
openssl ecparam -name prime256v1 -genkey -noout -out ayukost-signing.pem
openssl pkey -in ayukost-signing.pem -pubout -out public.pem
```
Kunci privat tidak boleh disalin ke VPS atau GitHub. Gunakan kunci yang sesuai dengan trust anchor firmware apabila OTA akan diuji. Salin public.pem saja ke lokasi sementara yang aman di VPS. Jangan mengganti trust key repository existing tanpa prosedur rotasi.
```bash
install -d -o ayukost -g ayukost -m 0700 /var/lib/ayukost/firmware-repository
test ! -e /var/lib/ayukost/firmware-repository/public.pem
install -o ayukost -g ayukost -m 0600 public.pem /var/lib/ayukost/firmware-repository/public.pem
```
Super Admin membuka Firmware OTA dan memeriksa repository. Tidak perlu mengaktifkan AYUKOST_OTA_LAB atau flag aktivasi.

## Upload
Gunakan firmware.bin, manifest.json canonical dan manifest.sig ECDSA P-256 dari pipeline penandatanganan existing. Validator masih mensyaratkan marker universal AYUKOST-OTA-LAB-1, schema ota-ab-v1, ESP32 classic, hash dan ukuran sesuai manifest. Binary 1.0.3 biasa tidak otomatis kompatibel. Upload tidak mengirim MQTT atau reboot.

## Backup dan recovery
Jalankan deploy/backup.sh sebagai root. Simpan salinan terenkripsi di lokasi terpisah. Verifikasi dari direktori snapshot dengan sha256sum -c SHA256SUMS. Restore repository hanya ketika layanan berhenti dan setelah backup terbaru; jangan menimpa repository aktif. Salin snapshot firmware-repository ke staging privat pada filesystem data, pastikan direktori 0700, file 0600, pemilik ayukost. Validasi semua rilis menggunakan ota_releases.open_release sebagai user ayukost sebelum memindahkan staging ke lokasi final. Pertahankan repository sebelumnya untuk rollback. Jangan mengganti broker.key atau database hanya untuk restore firmware. Restart service dan verifikasi /api/health serta katalog Super Admin. Recovery aktual masih perlu UAT.

## Acceptance
- Inventaris 60 kamar tetap tersedia tanpa public key.
- Room online firmware 1.0.3 tampil; versi offline belum persisten.
- Upload valid tersimpan, duplikat dan signature salah ditolak.
- Mode AUTO, jumlah kamar dan data penghuni tetap.
- OTA Coordinator tetap disabled.
- Wheelhouse root-only, instalasi offline jika lengkap.
- Backup dan restore diverifikasi.
