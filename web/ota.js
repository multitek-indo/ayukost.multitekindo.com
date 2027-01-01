'use strict';
const otaLabels = {
  queued:'Antre', precheck:'Memeriksa', downloading:'Mengunduh', ready:'Siap diaktifkan',
  activating:'Menunggu boot', verifying:'Uji mandiri', succeeded:'Berhasil', failed:'Gagal',
  rolled_back:'Kembali ke versi lama', cancelling:'Menunggu pembatalan', cancelled:'Dibatalkan',
  unknown:'Perlu rekonsiliasi', canary:'Uji satu papan', staged:'Maksimal tiga papan', halted:'Dihentikan'
};
const otaLabel = key => esc(otaLabels[key] || key);
const otaActive = job => !['succeeded','failed','cancelled','rolled_back'].includes(job.state);
const otaButton = (key, id, text, disabled=false) =>
  `<button class="secondary" ${action(key,id)} ${disabled?'disabled':''}>${text}</button>`;
let otaView;
function otaPage(view) {
  otaView = view;
  if (!view.enabled) return `<section class="panel spacious"><h2>OTA dinonaktifkan</h2>
    <p>Pembaruan hanya tersedia di server LAB dengan kunci publik dan papan uji terdaftar.</p>
    <p>ESP32 lama memerlukan pemasangan firmware awal melalui USB.</p>
    ${otaButton('otaRefresh','','Periksa lagi')}</section>
    <section class="panel spacious"><h2>Repository firmware</h2>
      <p>Penyimpanan rilis tidak mengirim perintah ke ESP32. Distribusi dan aktivasi tetap terkunci.</p>
      ${view.repository_enabled?otaButton('otaUpload','','Tambah rilis'):'<p>Repository belum dikonfigurasi.</p>'}
      ${(view.releases||[]).map(r=>`<details><summary>${esc(r.release_id)} · ${esc(r.version)}</summary>
        <p>${num(r.size)} byte · Versi minimum ${esc(r.minimum_version)}</p>
        <small>SHA-256</small><code>${esc(r.sha256)}</code></details>`).join('')||noData('Belum ada rilis bertanda tangan.')}
    </section>
    <section class="panel spacious"><h2>Inventaris firmware</h2>
      <p>Monitoring saja. Versi ditampilkan dari balasan MQTT perangkat online; kesiapan OTA belum diverifikasi.</p>
      <div class="tableWrap"><table><thead><tr><th>Kamar</th><th>Status</th><th>Identitas papan</th><th>Firmware</th></tr></thead>
      <tbody>${(view.devices||[]).map(d=>`<tr><td>${num(d.room)}</td><td>${esc(d.online?'Online':d.presence==='unseen'?'Belum terdeteksi':'Offline / gangguan')}</td><td>${esc(d.board||'—')}</td><td>${esc(d.version||'—')}</td></tr>`).join('')}</tbody></table></div>
    </section>`;
  const running = view.jobs.filter(otaActive);
  const ready = view.devices.filter(d=>!d.reason && !running.some(j=>j.room===d.room));
  return `<div class="otaPanels">
    <section class="panel spacious">
      <div class="panelTitle"><h2>${view.production_pilot?'Firmware pilot produksi':'Firmware LAB'}</h2>${otaButton('otaRefresh','','Perbarui status')}</div>
      <p>${ready.length} dari ${view.devices.length} papan siap · ${running.length} job aktif · Aktivasi ${view.activation?'perlu persetujuan':'terkunci'}</p>
      <p>Uji satu papan hingga berhasil. Setelah itu, maksimal tiga papan sekaligus. Aktivasi memulai ulang ESP32 dan dapat memutus listrik.</p>
      <div class="actions">${otaButton('otaUpload','','Tambah rilis')}
        <button class="primary" ${action('otaStart')} ${view.production_pilot||!ready.length||!view.releases.some(r=>r.rollout!=='halted')?'disabled':''}>Pilih papan</button>
      </div>
      ${view.releases.map(r=>`<details><summary>${esc(r.release_id)} · ${otaLabel(r.rollout)}</summary>
        <p>Mulai versi ${esc(r.minimum_version)} · ${r.size} byte · GPIO umpan balik ${r.contact_pin<0?'nonaktif':r.contact_pin}</p>
        <small>SHA-256</small><code>${esc(r.sha256)}</code></details>`).join('')||noData('Belum ada rilis bertanda tangan.')}
    </section>
    <section class="panel spacious">
      <h2>Proses dan riwayat</h2>
      <div id="otaJobs" aria-live="polite">${view.jobs.map(j=>{
        const d=view.devices.find(u=>u.room===j.room);
        const canActivate=view.activation && d?.activation && !d.manual && !d.reason;
        return `<article class="otaJob"><div><strong>Kamar ${num(j.room)} · ${esc(j.release_id)}</strong>
          <p>${otaLabel(j.state)} · ${stamp(j.updated_at)} WIB</p>
          ${j.state==='downloading'?`<progress max="100" value="${j.progress}"></progress> ${j.progress}%`:''}
          ${j.state==='ready' && !canActivate?'<small>Aktivasi terkunci. Periksa izin LAB, koneksi, override dan target relay OFF.</small>':''}
          </div><div class="actions">
          ${j.state==='ready'?otaButton('otaActivate',j.id,'Aktifkan',!canActivate):''}
          ${['queued','precheck','downloading','ready'].includes(j.state)?otaButton('otaCancel',j.id,'Batalkan'):''}
          ${j.state==='unknown'?otaButton('otaReconcile',j.id,'Cocokkan status'):''}
          ${otaButton('otaHistory',j.id,'Riwayat')}</div></article>`;
      }).join('')||noData('Belum ada pembaruan.')}</div>
    </section>
    <section class="panel spacious"><h2>Kesiapan perangkat</h2>
      <div class="tableWrap"><table><thead><tr><th>Kamar</th><th>Identitas papan</th><th>Firmware</th><th>Kesiapan</th></tr></thead>
      <tbody>${view.devices.map(d=>`<tr><td>${num(d.room)}</td><td>${esc(d.board||'—')}</td><td>${esc(d.version||'—')}</td>
        <td>${esc(d.reason || (d.manual?'Override aktif':'Siap · slot '+d.slot+' byte'))}</td></tr>`).join('')}</tbody></table></div>
    </section></div>`;
}
async function otaClick(button) {
  const {action:key,id}=button.dataset;
  if (key==='otaRefresh') return render();
  if (key==='otaUpload' && otaView.automatic_signing) return modal('Upload firmware',`<form id="otaRelease">
    <p>Unggah aplikasi universal ESP32. Signing otomatis; distribusi tetap terkunci.</p>
    <label>Firmware .bin<input type="file" name="binary" accept=".bin" required></label>
    <label>Versi target<input name="version" placeholder="1.0.4" pattern="[0-9]+\\.[0-9]+\\.[0-9]+" required></label>
    <label>Versi minimum<input name="minimum" placeholder="1.0.3" pattern="[0-9]+\\.[0-9]+\\.[0-9]+" required></label>
    <label>Konfirmasi password Super Admin<input type="password" name="confirm" autocomplete="current-password" required></label>
    <label>GPIO feedback<select name="pin"><option value="-1">Nonaktif</option><option value="32">32</option><option value="33">33</option></select></label>
    <button class="primary wide">Verifikasi dan simpan</button></form>`);
  if (key==='otaUpload') return modal('Tambah rilis bertanda tangan',`<form id="otaRelease">
    <p>Gunakan aplikasi universal dari proses penandatanganan offline. Kunci privat tetap di luar server.</p>
    <label>firmware.bin<input type="file" name="binary" accept=".bin" required></label>
    <label>manifest.json<input type="file" name="manifest" accept=".json" required></label>
    <label>manifest.sig<input type="file" name="signature" accept=".sig" required></label>
    <button class="primary wide">Verifikasi dan simpan</button></form>`);
  if (key==='otaStart') return modal('Unduh ke slot cadangan',`<form id="otaDownload">
    <p>Perangkat tetap menjalankan firmware lama hingga aktivasi disetujui.</p>
    <label>Rilis<select name="release" required><option value="">Pilih rilis</option>
      ${otaView.releases.filter(r=>r.rollout!=='halted').map(r=>`<option value="${esc(r.release_id)}">${esc(r.version)} · ${otaLabel(r.rollout)}</option>`).join('')}</select></label>
    <label>Perangkat<select name="room" required><option value="">Pilih satu papan</option>
      ${otaView.devices.filter(d=>!d.reason && !otaView.jobs.some(j=>otaActive(j) && j.room===d.room)).map(d=>`<option value="${d.room}">Kamar ${num(d.room)} · ${esc(d.board)} · ${esc(d.version)}</option>`).join('')}</select></label>
    <button class="primary wide">Mulai unduhan</button></form>`);
  const job=otaView.jobs.find(j=>j.id===id);
  if (!job) throw Error('Muat ulang status OTA.');
  if (key==='otaHistory') {
    const info=await api('ota/jobs/'+id);
    return modal('Riwayat kamar '+num(job.room),`<p>${esc(job.release_id)} · ${esc(job.board)}</p>
      ${info.events.map(e=>`<p>${stamp(e.at)} · ${otaLabel(e.state)}<br><small>${esc(e.actor)} · ${esc(e.reason)} · revisi ${e.revision}</small></p>`).join('')}`);
  }
  if (key==='otaConfirm') {
    if (+$('#confirmOtaRoom').value!==job.room) throw Error('Nomor kamar belum cocok.');
    await api('ota/jobs/'+id+'/'+button.dataset.op,'POST',{revision:+button.dataset.rev,confirm_room:job.room});
    return changed('Permintaan dicatat. Periksa status perangkat.');
  }
  const [op,title,hint] = {
    otaActivate:['activate','Aktifkan dan reboot','Pastikan beban utama terisolasi dan relay OFF. Reboot dapat memutus listrik.'],
    otaCancel:['cancel','Batalkan unduhan','Tunggu konfirmasi papan bila perintah sudah dikirim.'],
    otaReconcile:['reconcile','Cocokkan status','Gunakan laporan PING terbaru. Perintah tidak dikirim ulang.']
  }[key];
  modal(title,`<p>Kamar <b>${num(job.room)}</b> · ${esc(job.board)} · ${esc(job.release_id)}</p><p>${hint}</p>
    <label>Ketik nomor kamar untuk konfirmasi<input id="confirmOtaRoom" type="number" min="1" max="60"></label>
    <div class="actions"><button class="secondary" ${action('close')}>Tutup</button>
      <button class="${op==='activate'?'danger':'primary'}" ${action('otaConfirm',id)} data-op="${op}" data-rev="${job.revision}">${title}</button></div>`);
}
async function otaDownload(inputs) {
  const device=otaView.devices.find(d=>d.room===+inputs.room);
  await api('ota/jobs','POST',{room:device.room,revision:device.revision,release_id:inputs.release});
  return changed('Unduhan masuk antrean. Aktivasi tetap terpisah.');
}
async function otaUpload({manifest,signature,binary,version,minimum,pin,confirm}) {
  if (otaView.automatic_signing && !manifest) {
    if (!binary?.size || binary.size>16777216) throw Error('Ukuran firmware tidak valid.');
    const response=await fetch('/api/ota/releases/automatic',{method:'PUT',body:binary,headers:{
      'Content-Type':'application/octet-stream','X-AyuKost':'1',
      'X-OTA-Confirm':btoa(String.fromCharCode(...new TextEncoder().encode(confirm))),
      'X-OTA-Version':version,'X-OTA-Minimum-Version':minimum,'X-OTA-Contact-Pin':pin
    }});
    if (response.status===401) return signedOut();
    if (!response.ok) {
      const messages={403:'Akses atau konfirmasi password ditolak.',404:'Firmware repository tidak tersedia.',408:'Upload melewati batas waktu.',409:'Validasi firmware, versi atau signing gagal.',413:'Ukuran request melebihi batas upload.',415:'Format upload tidak sesuai.',503:'Layanan signing sibuk atau tidak tersedia.',507:'Ruang penyimpanan tidak cukup.'};
      throw Error('HTTP '+response.status+': '+(messages[response.status]||'Upload firmware gagal.'));
    }
    return changed('Firmware diverifikasi dan disimpan. Distribusi tetap terkunci.');
  }
  if (!binary.size || binary.size>16777216 || manifest.size>512 || signature.size>72)
    throw Error('Ukuran berkas di luar batas.');
  const encode=async file=>btoa(String.fromCharCode(...new Uint8Array(await file.arrayBuffer())));
  const response=await fetch('/api/ota/releases',{method:'PUT',body:binary,headers:{
    'Content-Type':'application/octet-stream','X-AyuKost':'1',
    'X-OTA-Manifest':await encode(manifest),'X-OTA-Signature':await encode(signature)
  }});
  if (response.status===401) return signedOut();
  if (!response.ok) throw Error('Rilis ditolak. Periksa versi, tanda tangan dan berkas aplikasi.');
  return changed('Rilis diverifikasi dan disimpan.');
}
setInterval(()=>{
  if (page==='ota' && data?.user.admin && !document.hidden && !busy && !dialog.open && otaView)
    run(render);
},10000);
