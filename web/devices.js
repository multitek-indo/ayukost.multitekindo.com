'use strict';

let mqttData = null, deviceFilter = '', loadingDevices = false;
const powerLabel = on => on == null ? '—' : on ? 'ON' : 'OFF';
const currentDevice = n => mqttData.devices.find(d => d.room === Number(n));
const messageTime = seconds => new Date(seconds*1000).toLocaleString('id-ID',
  {day:'numeric',month:'short',hour:'2-digit',minute:'2-digit',second:'2-digit',timeZone:'Asia/Jakarta'})+' WIB';
const kindName = d => ({sim:'Simulator', bench:'ESP32 uji', esp32:'ESP32'})[d.kind] || 'Perangkat';
const presenceLabels = {
  online:['active','Online'], retrying:['grace','Mencoba ulang'], fault:['off','Gangguan'],
  unseen:['empty','Belum terdeteksi'], unconfigured:['empty','Belum diatur']
};
// Older API responses may be briefly visible during a runtime rollback.
const presenceOf = d => d.presence || (!d.configured?'unconfigured':d.warning?'fault':d.online?'online':'retrying');
const deviceState = d => presenceLabels[presenceOf(d)][0];
const deviceLabel = d => d.warning || (d.online ? kindName(d)+' online' : presenceLabels[presenceOf(d)][1]);

function brokerFields(b) {
  return `<label>Host, IPv4 atau URL WSS<input required name="host" value="${esc(b.host)}" maxlength="300"
      placeholder="wss://broker.example:443/mqtt" autocapitalize="off" spellcheck="false"></label>
    <div class="pair">
      <label>Port<input required type="number" name="port" min="1" max="65535" value="${b.port}"></label>
      <label class="check"><input name="tls" type="checkbox" ${b.tls?'checked':''}>TLS</label>
    </div>
    <label>Username MQTT<input name="username" autocomplete="off" maxlength="128" value="${esc(b.username)}" placeholder="Username broker" autocapitalize="off" spellcheck="false"></label>
    <label>Password MQTT<input type="password" name="password" autocomplete="new-password" maxlength="512"
      placeholder="${b.saved?'Tersimpan · kosongkan jika tetap':'Password broker'}"></label>
    <small>WSS memakai port 443, TLS dan jalur /mqtt. Untuk MQTT TCP dengan TLS, gunakan nama host dan port 8883. Tanpa TLS hanya untuk IP loopback.</small>`;
}
function brokerSummary(b) {
  if (!b.active) return b.host ? 'Broker utama dijeda. Simpan untuk menghubungkan.' : 'Broker utama belum diatur.';
  const inherited=b.devices.filter(d=>!d.custom);
  if (!inherited.length) return 'Semua kamar memakai broker khusus.';
  const count=inherited.filter(d=>d.connected).length;
  const transport=b.tls && b.port===443?'WSS /mqtt':b.tls?'MQTT TLS':'MQTT lokal';
  const warning=inherited.find(d=>!d.connected && d.warning)?.warning;
  const status=count ? 'Langganan topik balasan diterima untuk '+count+' dari '+inherited.length+' kamar.' : warning ? '' : 'Menghubungkan…';
  return [transport+' · '+b.host+':'+b.port, status, warning].filter(Boolean).join(' ');
}
function affectedRooms(room) {
  return mqttData.devices
    .filter(d=>d.stored_automatic && (room ? d.room===Number(room) : !d.custom))
    .map(d=>d.room);
}
function impactText(rooms) {
  return rooms.length ? 'Perubahan profil akan mengembalikan '+rooms.length+
    ' kamar ke Pantau ('+rooms.map(n=>num(n)).join(', ')+'). Output terakhir bisa tetap ON.' : '';
}
function operationSummary(b) {
  const o=b.operations;
  if (!o) return '';
  const details=[
    o.stale ? 'Pembaruan bridge tertunda' : 'Bridge diperbarui '+o.snapshot_age+' dtk lalu',
    'AUTO tersimpan '+o.stored,
    'AUTO offline '+o.offline_auto.length,
    'Target berbeda '+o.mismatch.length,
    'Timeout operasional '+(o.operational_timeouts ?? o.timeouts),
    'Antrean log '+o.log_queue
  ];
  if (o.paused) details.push('SET otomatis ditahan karena pencatatan tertunda');
  if (b.monitor_only && o.stored) details.push('Periksa AUTO tersimpan sebelum melepas pengunci');
  const faults=b.devices.filter(d=>presenceOf(d)==='fault').length;
  if (faults) details.unshift('Gangguan di '+faults+' kamar');
  const warn=faults||o.stale||o.paused||o.offline_auto.length||o.mismatch.length||(b.monitor_only&&o.stored);
  const totals=o.initial_timeouts==null?'':'<small>Ping awal tanpa balasan '+esc(o.initial_timeouts)+
    ' · Total timeout sesi '+esc(o.timeouts)+' · Penghitung dimulai ulang saat kanal dibuat ulang.</small>';
  return '<div class="'+(warn?'notice':'preview')+'">'+esc(details.join(' · '))+'</div>'+totals;
}
function mqttPage(b) {
  mqttData=b;
  deviceFilter='';
  return `${b.monitor_only?'<div class="notice">Pra-produksi · Hanya pantau dan uji balasan. Perintah ON/OFF dinonaktifkan di server.</div>':''}
    <section class="metrics mqttMetrics" id="mqttMetrics">${deviceMetrics()}</section>
    <div id="operationSummary" role="status">${operationSummary(b)}</div>
    <div class="deviceLayout">
      <section class="panel">
        <div class="panelTitle"><h2>Broker utama</h2>${icon('wifi',22)}</div>
        <p>Satu profil untuk semua kamar yang tidak memakai profil khusus.</p>
        <div id="brokerSummary" role="status">${esc(brokerSummary(b))}</div>
        <form id="brokerForm">${brokerFields(b)}
          <div class="error" role="alert"></div>
          <button class="primary wide">${icon('wifi',17)}Simpan & hubungkan</button>
          ${b.host?`<button type="button" class="dangerText wide" ${action('deleteMqtt')}>Hapus broker utama</button>`:''}
        </form>
        <div class="preview"><strong>Dampak perubahan profil</strong>
          <p>Profil identik mempertahankan AUTO. Perubahan broker utama mengembalikan kamar pengikut ke Pantau. Profil khusus tetap berlaku.</p></div>
      </section>
      <section class="panel deviceMap">
        <div class="panelTitle"><h2>Perangkat per kamar</h2><span class="badge planned">1 kamar · 1 ESP32</span></div>
        <p>Pilih kamar untuk uji manual ESP32, pengaturan broker khusus, atau aktivasi jadwal.</p>
        <div id="deviceLive">${deviceCells()}</div>
        <small class="syncLabel" id="deviceSync">Diperbarui setiap 5 detik</small>
      </section>
    </div>`;
}
function deviceMetrics() {
  const units=mqttData.devices;
  const metrics=[
    ['mainMetric','Kamar terdaftar',units.length,'building','900 VA per kamar'],
    ['planned','Topik balasan',units.filter(d=>d.connected).length,'wifi','Langganan diterima'],
    ['active','Perangkat online',units.filter(d=>presenceOf(d)==='online').length,'check','Balasan tanpa gangguan'],
    ['grace','Mode otomatis',units.filter(d=>d.automatic).length,'bolt','Mengikuti jadwal sewa']
  ];
  return metrics.map(([key,title,value,ic,hint])=>`<div class="metric ${key}">
    <span class="metricTitle">${title}</span>${key==='mainMetric'?'':`<span class="symbol">${icon(ic,21)}</span>`}
    <span class="amount">${value}<small> / ${units.length}</small></span><small>${hint}</small></div>`).join('');
}
function deviceCells() {
  const rows=mqttData.devices;
  const countFor=k=>rows.filter(d=>presenceOf(d)===k).length;
  const legend=Object.entries(presenceLabels)
    .filter(([k])=>k!=='unconfigured'||countFor(k)||deviceFilter===k)
    .map(([k,[color,title]])=>`<button class="${color}" ${action('deviceFilter',k)}
    aria-pressed="${deviceFilter===k}"><i></i>${title} <b>${countFor(k)}</b></button>`).join('');
  const cells=rows.filter(d=>!deviceFilter||presenceOf(d)===deviceFilter).map(d=>{
    const text=esc(`Kamar ${num(d.room)} · ${deviceLabel(d)} · ${d.custom?'Khusus':'Utama'}`);
    return `<button class="cell ${deviceState(d)} ${d.custom?'custom':''}" ${action('device',d.room)}
      aria-label="${text}" title="${text}">${num(d.room)}${icon(d.automatic?'bolt':d.configured?'wifi':'plus',15)}</button>`;
  }).join('');
  const guide=countFor('unseen') && (!deviceFilter||deviceFilter==='unseen') ?
    '<p class="deviceHint">Belum terdeteksi berarti belum ada balasan yang cocok. Jika ESP32 sudah dipasang, pilih kamar lalu <strong>Periksa jalur koneksi</strong>.</p>' : '';
  return `<div class="legend">${legend}</div>${guide}${cells?`<div class="grid">${cells}</div>`:noData('Tidak ada perangkat dalam filter ini.')}
    <div class="deviceNote"><span>${icon('bolt',15)}Otomatis</span><span>${icon('wifi',15)}Pantau</span><span><i></i>Broker khusus</span></div>`;
}
function deviceStatus(d,ack={}) {
  // Both timestamps have second precision. A conflicting sample in the same
  // second may still predate the manual ACK. Keep the two sources separate.
  const waiting=d.online && (d.seen<Number(ack.at) ||
    (d.seen===Number(ack.at) && powerLabel(d.reported)!==ack.on));
  return `<div class="resident"><span class="tile ${deviceState(d)}">${icon('wifi')}</span>
    <span><strong>${d.device}</strong><small>${esc(deviceLabel(d))}</small></span>
    <span class="badge ${d.automatic?'active':'planned'}">${d.automatic?'Otomatis':'Pantau'}</span></div>
    <dl>${pair(d.custom?'Broker khusus':'Broker utama',d.host?esc(d.host)+':'+d.port:'—')}
      ${pair('Koneksi broker',d.connected?'Terhubung':d.configured?'Terputus':'Belum diatur')}
      ${pair('Lokasi',esc(roomById(d.room)?.location || 'Belum diatur'))}
      ${pair('Target jadwal',powerLabel(d.target))}
      ${pair('Override manual',d.manual_override?'Aktif':'Tidak aktif')}
      ${pair('Target manual',powerLabel(d.manual_target))}
      ${pair('ACK manual ESP32',d.manual_ack_at?messageTime(d.manual_ack_at):d.manual_override?(d.manual_sent?'SET terkirim · menunggu ACK':'Menunggu SET'):'—')}
      ${pair('Sisa override',d.manual_override?`${d.manual_remaining} detik`:'—')}
      ${pair('Laporan rutin',waiting?'Menunggu pembaruan':powerLabel(d.reported))}
      ${pair('Laporan terakhir sesi ini',!waiting && d.seen?messageTime(d.seen):'—')}
      ${pair('Balasan pertama papan',d.first_reply_at?stamp(d.first_reply_at)+' WIB':'Belum tercatat')}
      ${pair('Ping gagal beruntun',d.missed_pings??'—')}
      ${pair('Ping awal tanpa balasan',d.initial_timeouts??'—')}
      ${pair('Timeout operasional',d.initial_timeouts==null?'—':d.timeouts-d.initial_timeouts)}
      ${pair('Firmware',esc(d.firmware||'Belum dilaporkan'))}
      ${pair('ID papan',esc(d.board||'Belum dilaporkan'))}
      ${pair('Kontak bantu',d.contact==null?'Belum terverifikasi':powerLabel(d.contact))}
      ${pair('ACK otomatis terakhir',d.ack?messageTime(d.ack):'—')}</dl>
    ${presenceOf(d)==='unseen'?'<p>Belum ada balasan yang cocok sejak pencatatan dimulai. Jika papan sudah terpasang, periksa daya, Wi-Fi, ID dan izin topik.</p>':''}
    ${presenceOf(d)==='retrying'?'<p>Menunggu balasan baru. Dua ping beruntun tanpa balasan memicu status Gangguan.</p>':''}
    <small>ACK mengonfirmasi output logis. Status kontak memerlukan input terpisah. Tegangan belum diukur.</small>
    ${mqttData.monitor_only&&d.stored_automatic?'<p>AUTO tersimpan, terkunci oleh server.</p>':''}
    ${d.online && d.kind==='esp32' && d.reported!==d.target ? '<p>Target jadwal berbeda dari laporan perangkat. Periksa mode dan koneksi.</p>':''}
    <div class="topics"><small>Perintah</small><code>${d.cmd}</code><small>Balasan</small><code>${d.state}</code></div>
    ${d.wifi_unsaved?'<p>Profil Wi-Fi belum tersimpan. Periksa NVS sebelum memutus daya.</p>':''}
    ${d.sample?'<p>Data contoh hanya dapat dipantau.</p>':''}
    ${d.online && d.kind!=='esp32'?'<p>Mode otomatis memerlukan ESP32 fisik.</p>':''}
    <button class="secondary wide" ${action('manualCheck',d.room)}>Diagnostik · 3 ping</button>
    <div class="actions"><button class="secondary" ${action('probe',d.room)} ${d.connected?'':'disabled'}>Uji balasan</button>
    <button class="${d.automatic?'dangerText':'secondary'}" ${action('modeConfirm',d.room)}
      ${!d.stored_automatic&&(mqttData.monitor_only||!d.online||d.warning||d.kind!=='esp32'||d.sample)?'disabled':''}>${d.stored_automatic?'Hentikan otomatis':'Aktifkan otomatis'}</button></div>`;
}
function manualBlock(d) {
  if (mqttData.monitor_only) return 'Monitor Only mengunci semua perintah ON/OFF.';
  if (d.manual_override) return 'Override aktif. Batalkan terlebih dahulu untuk mengirim target baru.';
  if (!d.stored_automatic || !d.automatic) return 'Aktifkan mode Otomatis terlebih dahulu.';
  if (d.sample) return 'Kamar berisi data contoh.';
  if (!d.online || !d.connected || d.warning) return 'Perlu ESP32 online dengan koneksi dan identitas sehat.';
  if (d.kind!=='esp32' || !d.bound_board || d.bound_board!==d.board) return 'Identitas papan belum dikonfirmasi oleh AUTO.';
  if (!d.control_revision) return 'Revisi kontrol belum tersedia. Muat ulang status.';
  return '';
}
function manualButtons(d) {
  const reason=manualBlock(d);
  const disabled=reason?'disabled':'';
  return `<section class="preview benchPanel" id="manualButtons">
    <strong>Override fisik · maksimal 5 menit</strong>
    <p>${reason || 'Permintaan berlaku 300 detik; setelah itu kontrol kembali ke jadwal terbaru.'}</p>
    <div class="actions">
      <button class="primary" ${action('manualOn',d.room)} ${disabled}>Kirim ON</button>
      <button class="secondary" ${action('manualOff',d.room)} ${disabled}>Kirim OFF</button>
      ${d.manual_override?`<button class="dangerText" ${action('manualCancel',d.room)}>Kembali ke Otomatis</button>`:''}
    </div>
    <small id="manualResult" role="status"></small>
  </section>`;
}
async function sendManual(d,target) {
  const buttons=$('#manualButtons');
  if (!data?.user.admin || !buttons || manualBlock(d)) return;
  const label=powerLabel(target);
  if (!window.confirm(`Kirim ${label} ke ${d.device} (kamar ${num(d.room)}) selama maksimal 5 menit? Periksa kontak relay secara terpisah.`)) return;
  buttons.querySelectorAll('button').forEach(button=>button.disabled=true);
  const output=$('#manualResult');
  output.textContent='Mengirim permintaan ke server…';
  try {
    const result=await api('mqtt/'+d.room+'/manual','POST',
      {target,duration:300,control_revision:d.control_revision},AbortSignal.timeout(10000));
    if (!result.accepted || result.room!==d.room || result.device!==d.device || result.target!==target || !result.revision)
      throw Error('Penerimaan server tidak cocok dengan permintaan.');
    output.textContent=`Diterima server · target ${label} · berlaku sampai ${messageTime(result.expires)}. Menunggu ACK ESP32; kontak relay ditampilkan terpisah.`;
  } catch (err) {
    output.textContent='Permintaan tidak terkonfirmasi. '+err.message;
  } finally {
    if (buttons.isConnected) {
      const message=output.textContent;
      buttons.outerHTML=manualButtons(currentDevice(d.room));
      $('#manualResult').textContent=message;
    }
  }
}
async function cancelManual(d) {
  if (!data?.user.admin || !d.manual_override || !d.manual_revision) return;
  try {
    await api('mqtt/'+d.room+'/manual','DELETE',{revision:d.manual_revision},AbortSignal.timeout(10000));
  } catch (err) {
    $('#manualResult').textContent='Override tidak dibatalkan. '+err.message;
  }
}
function benchBlock(d) {
  if (mqttData.monitor_only) return 'Mode pantau server mengunci semua perintah ON/OFF.';
  if (d.sample || d.automatic) return 'Pilih kamar tanpa data contoh dan tanpa otomatisasi.';
  if (!d.online || !d.connected || d.warning) return 'Tunggu balasan BENCH yang valid.';
  if (d.kind!=='bench') return 'Hanya untuk firmware BENCH di papan uji.';
  if (!d.bench_revision) return 'Broker LAB belum diizinkan di server.';
  return '';
}

function benchButtons(d) {
  const reason=benchBlock(d);
  const disabled=reason?'disabled':'';
  return `<strong>Perintah MQTT · BENCH</strong>
    <p>${reason || 'Satu perintah ke RAM papan uji. Jadwal sewa tetap.'}</p>
    <div class="actions">
      <button class="primary" ${action('benchOn',d.room)} ${disabled}>Kirim ON</button>
      <button class="secondary" ${action('benchOff',d.room)} ${disabled}>Kirim OFF</button>
    </div>`;
}

async function sendBench(d,on) {
  const output=$('#benchResult');
  if (!data?.user.admin || !output || benchBlock(d)) return;
  const label=powerLabel(on);
  if (!window.confirm(`Kirim ${label} ke ${d.device} (kamar ${num(d.room)})? Pastikan broker LAB terisolasi dan papan tanpa beban.`)) return;
  const buttons=$('#benchButtons');
  buttons.querySelectorAll('button').forEach(b=>b.disabled=true);
  output.textContent='Menunggu ping dan ACK '+label+'…';
  try {
    const ack=await api('mqtt/'+d.room+'/bench','POST',{on,revision:d.bench_revision},AbortSignal.timeout(36000));
    if (ack.room!==d.room || ack.device!==d.device || ack.on!==on || !ack.id)
      throw Error('Balasan tidak sesuai dengan perintah.');
    const latency=Number.isFinite(ack.elapsed_ms)?' · '+ack.elapsed_ms+' ms':'';
    output.textContent='ACK BENCH '+label+latency+' · '+messageTime(ack.at)+' · ID '+ack.id+
      '. Gunakan Periksa jalur koneksi untuk membaca ulang.';
    output.dataset.at=ack.at;
    output.dataset.on=label;
    if (output.isConnected && dialog.open) $('#deviceStatus').innerHTML=deviceStatus(d,output.dataset);
  } catch (err) {
    output.textContent='Belum terkonfirmasi. '+err.message;
  } finally {
    if (buttons.isConnected) buttons.innerHTML=benchButtons(d);
  }
}

function deviceDialog(d) {
  modal(`Kamar ${num(d.room)} · MQTT`,`<section class="preview benchPanel">
    <div id="benchButtons">${benchButtons(d)}</div>
    <small id="benchResult" role="status"></small>
    </section>
    ${manualButtons(d)}
    <button class="secondary wide traceButton" ${action('trace',d.room)}>${icon('wifi',17)}Periksa jalur koneksi</button>
    <div id="deviceStatus" data-number="${d.room}">${deviceStatus(d)}</div>
    <small id="probeResult" role="status"></small>
    <button class="link wide" ${action('custom',d.room)}>${icon('edit',16)}${d.custom?'Ubah':'Atur'} broker khusus</button>`);
}
function routeSummary(r) {
  if (!r.connected) return 'Koneksi uji dari VPS ke broker gagal. '+(r.bridge?
    'Koneksi rutin masih aktif. Periksa batas sesi dan izin klien uji.':
    'Periksa jaringan VPS, layanan broker dan log EMQX. Status broker dari lokasi lain belum diketahui.');
  if (!r.subscribed) return 'Periksa izin baca topik state pada akun dasbor.';
  if (!r.published) return 'Periksa izin kirim topik cmd dan koneksi broker.';
  if (!r.reply) return (r.peers_online?'Kamar lain pada profil ini masih online. ':
    r.peers?'Semua kamar di profil ini belum terpantau online. Periksa juga jaringan bersama dan izin broker. ':'')+
    'Periksa daya papan, Wi-Fi, jam, ID dan izin topik di Serial Monitor. PUBACK hanya mengonfirmasi penerimaan di broker.';
  if (!r.bridge) return 'Jalur uji berfungsi. Koneksi rutin dasbor bermasalah. Periksa sesi MQTT dan izin akun dasbor.';
  if (r.kind==='bench') return 'Papan menjawab dalam mode BENCH. ON/OFF berlaku di RAM. GPIO dan relay fisik tidak diuji.';
  if (r.kind==='sim') return 'Simulator menjawab. Papan fisik belum diuji.';
  return 'Perangkat menjawab. Laporan GPIO belum membuktikan posisi kontak atau tegangan. Minta teknisi memeriksa jalur keluaran.';
}

function routeReport(r) {
  const step=(name,ok,pass,fail)=>`<li class="${ok===null?'empty':ok?'active':'off'}">
    <span>${icon(ok===null?'clock':ok?'check':'x',15)}</span>${name}
    <b>${esc(ok===null?'Belum diuji':ok?pass:fail)}</b></li>`;
  return `<small>${esc(r.device)} · ${messageTime(r.at)}</small>
    <ul class="routeSteps">
      ${step('Dasbor → API',true,'Terhubung')}
      ${step('MQTT rutin',r.bridge,'Terhubung','Terputus')}
      ${step('VPS → broker',r.connected,'Login berhasil','Gagal')}
      ${step('Langganan state',r.connected?r.subscribed:null,'Diterima','Gagal')}
      ${step('Kirim ping',r.subscribed?r.published:null,'PUBACK','Gagal')}
      ${step('Balasan perangkat',r.published?r.reply:null,r.elapsed_ms+' ms','Belum pasti')}
    </ul>
    ${r.reply?`<strong>${kindName(r)} · ${powerLabel(r.on)}</strong>` : ''}
    <div class="preview"><strong>Hasil pemeriksaan</strong>
      ${r.reason?`<p>${esc(r.reason)}</p>`:''}<p>${esc(routeSummary(r))}</p>
      ${r.warning?`<p>Pesan koneksi rutin · ${esc(r.warning)}</p>`:''}
    </div>
    <small>${r.peers?`Kamar lain pada profil ini · ${r.peers_online}/${r.peers} online`:'Tidak ada kamar lain pada profil ini.'}</small>
    ${r.id?`<small>ID ping · ${esc(r.id)}</small>`:''}`;
}

async function traceRoom(d) {
  if (!data?.user.admin) return;
  modal('Jalur koneksi · Kamar '+num(d.room),
    `<section id="traceReport" role="status"><p>Memeriksa jalur dari VPS ke broker dan perangkat. Hanya ping, tanpa ON/OFF…</p></section>
    <button class="secondary wide" ${action('trace',d.room)} disabled>Periksa lagi</button>`);
  const area=$('#traceReport'), again=area.nextElementSibling;
  const controller=new AbortController();
  const stop=()=>controller.abort();
  const timer=setTimeout(stop,30000);
  dialog.addEventListener('close',stop,{once:true});
  try {
    const result=await api('mqtt/'+d.room+'/diagnose','POST',{},controller.signal);
    if (result.room!==d.room || result.device!==d.device) throw Error('Identitas perangkat tidak cocok.');
    area.innerHTML=routeReport(result);
  } catch (err) {
    area.textContent=navigator.onLine===false?'Browser melaporkan offline. Periksa jaringan HP atau komputer.':
      err.message+' Pemeriksaan belum tuntas. Kondisi broker dan perangkat belum dapat dipastikan.';
  } finally {
    clearTimeout(timer);
    dialog.removeEventListener('close',stop);
    again.disabled=false;
  }
}

function deviceSettings(d) {
  const initial = d.custom ? d : {host:d.host,port:d.port,username:'',tls:d.tls,saved:false};
  modal('Broker khusus · Kamar '+num(d.room), `<p>Koneksi ini hanya digunakan oleh ${d.device}. Perubahan profil akan mengembalikan perangkat ke Pantau.</p>
    <form id="customForm" data-number="${d.room}">${brokerFields(initial)}
    <button class="primary wide">Simpan & hubungkan</button>
    ${d.custom?`<button class="dangerText wide" type="button" ${action('inherit',d.room)}>Kembali ke broker utama</button>`:''}
    </form>`);
}
async function pollDevices() {
  if (!data?.user.admin || page!=='mqtt' || busy || loadingDevices || document.hidden || !$('#deviceLive')
      || (dialog.open && !$('#deviceStatus'))) return;
  const serial=ticket;
  const host=$('#deviceLive');
  loadingDevices=true;
  try {
    const result=await api('mqtt','GET',{},AbortSignal.timeout(10000));
    if (serial!==ticket || busy || page!=='mqtt' || !host.isConnected) return;
    // Keep configuration fields and the pending confirmation untouched.
    if (dialog.open && !$('#deviceStatus')) return;
    const previous=mqttData;
    mqttData=result;
    $('#mqttMetrics').innerHTML=deviceMetrics();
    $('#operationSummary').innerHTML=operationSummary(result);
    $('#brokerSummary').textContent=brokerSummary(result);
    host.innerHTML=deviceCells();
    $('#deviceSync').textContent='Diperbarui setiap 5 detik';
    const detail=$('#deviceStatus');
    if (detail) {
      const unit=currentDevice(detail.dataset.number);
      const old=previous.devices.find(d=>d.room===unit.room);
      const bench=$('#benchResult');
      if (old?.bench_revision!==unit.bench_revision || old?.kind!==unit.kind) {
        bench.textContent='';
        delete bench.dataset.at;
        delete bench.dataset.on;
      }
      $('#benchButtons').innerHTML=benchButtons(unit);
      const manual=$('#manualButtons');
      const manualMessage=$('#manualResult')?.textContent || '';
      manual.outerHTML=manualButtons(unit);
      $('#manualResult').textContent=manualMessage;
      detail.innerHTML=deviceStatus(unit,bench.dataset);
      const probe=$('#probeResult');
      if (probe?.dataset.stale) {
        probe.textContent='Koneksi dasbor pulih. Ulangi uji untuk memeriksa balasan.';
        delete probe.dataset.stale;
      }
      if (probe?.dataset.token) {
        if (unit.completed_probe===probe.dataset.token) {
          probe.textContent=unit.probe_ok ? 'Balasan uji diterima · '+messageTime(unit.seen) : 'Uji gagal. Tidak ada balasan yang sesuai.';
          delete probe.dataset.token;
        } else if (!unit.connected || Date.now()>Number(probe.dataset.deadline)) {
          probe.textContent='Balasan uji belum terkonfirmasi. Periksa koneksi lalu ulangi.';
          delete probe.dataset.token;
        }
      }
    }
  } catch {
    if (serial!==ticket || !host.isConnected) return;
    const detail=$('#deviceStatus');
    if (detail) {
      dialog.querySelectorAll('#benchButtons button, #manualButtons button, #deviceStatus button').forEach(b => b.disabled=true);
      $('#probeResult').textContent='Status kedaluwarsa. Tunggu koneksi dasbor pulih.';
      delete $('#probeResult').dataset.token;
      $('#probeResult').dataset.stale='1';
    }
    if ($('#operationSummary')) $('#operationSummary').textContent='Data operasi kedaluwarsa.';
    if ($('#brokerSummary')) $('#brokerSummary').textContent='Status broker belum dapat diperbarui.';
    if ($('#deviceSync')) $('#deviceSync').textContent=navigator.onLine===false?
      'Browser melaporkan offline. Periksa Wi-Fi atau data seluler.':'API dasbor tidak dapat dijangkau. Status broker dan papan belum dapat dipastikan.';
  } finally { loadingDevices=false; }
}
setInterval(pollDevices,5000);

// A guided run uses only the existing read-only status and ping APIs.
function manualDialog(d) {
  const room=roomById(d.room);
  const blocked=!d.connected ? 'Hubungkan broker dahulu.' :
    d.automatic ? 'Uji terpandu hanya tersedia dalam mode pantau.' :
    d.sample ? 'Kamar berisi data contoh. Pilih kamar uji tanpa data contoh.' : '';
  modal('Uji manual · Kamar '+num(d.room), `<div id="manualCheck" data-room="${d.room}">
    <dl>${pair('Lokasi',esc(room.location || 'Belum diatur'))}
      ${pair('ID yang diharapkan',esc(d.device))}
      ${pair('Mode',d.automatic?'Otomatis':'Pantau')}
      ${pair('Target jadwal',powerLabel(d.target))}</dl>
    <p>Cocokkan ID dan nomor kamar dengan label papan dan Serial Monitor. Tiga ping memeriksa jalur balasan tanpa mengirim perintah listrik.</p>
    <button class="primary wide" ${action('startCheck',d.room)} ${blocked?'disabled':''}>ID sesuai · Mulai 3 ping</button>
    <ol id="checkLog"></ol>
    <div role="status" id="checkStatus">${blocked || 'Batas waktu 35 detik per ping. Tutup untuk menghentikan uji berikutnya.'}</div>
    <button class="secondary wide" ${action('saveCheck',d.room)} hidden>Unduh hasil uji</button>
  </div>`);
}

async function startManualCheck(d) {
  const panel=$('#manualCheck');
  if (!data?.user.admin || !panel || +panel.dataset.room!==d.room || panel.dataset.started) return;
  panel.dataset.started='1';
  panel.querySelector('[data-action=startCheck]').disabled=true;
  const status=$('#checkStatus'), log=$('#checkLog');
  const controller=new AbortController();
  let timeout;
  const stop=()=>controller.abort();
  dialog.addEventListener('close',stop,{once:true});
  const active=()=>dialog.open && panel.isConnected;
  const signal=controller.signal;
  const tokens=new Set();
  let kind='';
  try {
    for (let i=1;i<=3;i++) {
      const deadline=Date.now()+35000;
      clearTimeout(timeout);
      timeout=setTimeout(stop,35000);
      const checkTime=()=>{
        if (!active() || signal.aborted || Date.now()>=deadline) throw Error('Batas waktu terlewati.');
      };
      const readUnit=async()=>{
        const snapshot=await api('mqtt','GET',{},signal);
        checkTime();
        const u=snapshot.devices.find(unit=>unit.room===d.room);
        if (!u?.connected) throw Error('Broker terputus. Periksa jaringan dan izin topik.');
        if (u.automatic || u.sample || u.device!==d.device || u.host!==d.host || u.port!==d.port ||
            u.custom!==d.custom || u.version!==d.version || u.target!==d.target)
          throw Error('Konfigurasi atau jadwal berubah. Buka kembali detail kamar.');
        return u;
      };
      status.textContent='Ping '+i+'/3 · Menunggu balasan…';
      await readUnit();
      const {probe}=await api('mqtt/'+d.room+'/test','POST',{},signal);
      checkTime();
      if (!probe || tokens.has(probe)) throw Error('Penanda ping tidak valid.');
      tokens.add(probe);
      while (true) {
        await new Promise(resolve=>setTimeout(resolve,1200));
        checkTime();
        const unit=await readUnit();
        if (unit.completed_probe!==probe) continue;
        if (!unit.probe_ok || !unit.online || !unit.seen || typeof unit.reported!=='boolean')
          throw Error('Balasan tidak terkonfirmasi. Cek daya, Wi-Fi, jam, ID dan ACL papan.');
        if (!['esp32','bench','sim'].includes(unit.kind) || (kind && kind!==unit.kind))
          throw Error('Jenis perangkat berubah. Periksa ID ganda dan topik.');
        kind=unit.kind;
        const entry=document.createElement('li');
        entry.textContent=messageTime(unit.seen)+' · '+kindName(unit)+' · '+powerLabel(unit.reported);
        log.append(entry);
        break;
      }
    }
    status.textContent='3/3 balasan cocok. '+(kind==='sim'?'Hanya simulator.':'Komunikasi teruji. Kontak relay dan tegangan belum diverifikasi.');
  } catch (err) {
    if (active()) status.textContent='Uji dihentikan · '+log.children.length+'/3. '+
      (signal.aborted?'Batas waktu terlewati. Periksa jaringan dan ulangi.':err.message);
  } finally {
    clearTimeout(timeout);
    dialog.removeEventListener('close',stop);
    if (active()) {
      panel.querySelector('p').hidden=true;
      panel.querySelector('[data-action=startCheck]').hidden=true;
      panel.querySelector('[data-action=saveCheck]').hidden=false;
    }
  }
}

function saveCheck(id) {
  const panel=$('#manualCheck');
  if (!panel || panel.dataset.room!==id || !data?.user.admin) return;
  const lines=['Uji komunikasi · Kamar '+num(id)+' · '+currentDevice(id).device,
    'Diunduh '+new Date().toISOString()+' · '+data.user.name,
    'Target jadwal saat uji '+powerLabel(currentDevice(id).target),
    ...Array.from(panel.querySelectorAll('li'),el=>el.textContent),$('#checkStatus').textContent,
    'Uji ping saja. Tanpa perintah ON/OFF atau verifikasi listrik fisik.'];
  const file=document.createElement('a');
  file.href=URL.createObjectURL(new Blob([lines.join('\n')],{type:'text/plain;charset=utf-8'}));
  file.download='uji-esp32-'+num(id)+'.txt';
  file.click();
  setTimeout(()=>URL.revokeObjectURL(file.href),30000);
}
