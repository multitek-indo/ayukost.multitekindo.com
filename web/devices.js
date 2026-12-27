'use strict';

let mqttData = null, deviceFilter = '', loadingDevices = false;
const powerLabel = on => on == null ? '—' : on ? 'ON' : 'OFF';
const currentDevice = n => mqttData.devices.find(d => d.room === Number(n));
const messageTime = seconds => new Date(seconds*1000).toLocaleString('id-ID',
  {day:'numeric',month:'short',hour:'2-digit',minute:'2-digit',second:'2-digit',timeZone:'Asia/Jakarta'})+' WIB';
const kindName = d => ({sim:'Simulator', bench:'ESP32 uji', esp32:'ESP32'})[d.kind] || 'Perangkat';
const deviceState = d => !d.configured ? 'empty' : d.warning ? 'off' : d.online ? 'active' : 'grace';
const deviceLabel = d => !d.configured ? 'Belum diatur' : d.warning || (d.online ?
  kindName(d)+' online' : d.connected ? 'Menunggu balasan' : 'Menghubungkan');
const summaryNames = {active:'Online',grace:'Menunggu',off:'Gangguan',empty:'Belum diatur'};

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
  const status=count ? 'Terhubung untuk '+count+' dari '+inherited.length+' kamar.' : warning ? '' : 'Menghubungkan…';
  return [transport+' · '+b.host+':'+b.port, status, warning].filter(Boolean).join(' ');
}
function mqttPage(b) {
  mqttData=b;
  deviceFilter='';
  return `${b.monitor_only?'<div class="notice">Pra-produksi · Hanya pantau dan uji balasan. Perintah ON/OFF dinonaktifkan di server.</div>':''}
    <section class="metrics mqttMetrics" id="mqttMetrics">${deviceMetrics()}</section>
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
        <div class="preview"><strong>Mode pantau saat disimpan</strong>
          <p>Menyimpan broker utama menghentikan otomatisasi semua kamar yang mengikuti profil ini. Pengaturan khusus tetap berlaku.</p></div>
      </section>
      <section class="panel deviceMap">
        <div class="panelTitle"><h2>Perangkat per kamar</h2><span class="badge planned">1 kamar · 1 ESP32</span></div>
        <p>Pilih nomor kamar untuk menguji koneksi, mengatur broker khusus, atau mengaktifkan jadwal.</p>
        <div id="deviceLive">${deviceCells()}</div>
        <small class="syncLabel" id="deviceSync">Diperbarui setiap 5 detik</small>
      </section>
    </div>`;
}
function deviceMetrics() {
  const units=mqttData.devices;
  const metrics=[
    ['mainMetric','Kamar terdaftar',units.length,'building','900 VA per kamar'],
    ['planned','Broker tersambung',units.filter(d=>d.connected).length,'wifi','Kamar dengan jalur MQTT'],
    ['active','Perangkat online',units.filter(d=>d.online).length,'check','Balasan diterima'],
    ['grace','Mode otomatis',units.filter(d=>d.automatic).length,'bolt','Mengikuti jadwal sewa']
  ];
  return metrics.map(([key,title,value,ic,hint])=>`<div class="metric ${key}">
    <span class="metricTitle">${title}</span>${key==='mainMetric'?'':`<span class="symbol">${icon(ic,21)}</span>`}
    <span class="amount">${value}<small> / ${units.length}</small></span><small>${hint}</small></div>`).join('');
}
function deviceCells() {
  const rows=mqttData.devices;
  const legend=Object.entries(summaryNames).map(([k,title])=>`<button class="${k}" ${action('deviceFilter',k)}
    aria-pressed="${deviceFilter===k}"><i></i>${title} <b>${rows.filter(d=>deviceState(d)===k).length}</b></button>`).join('');
  const cells=rows.filter(d=>!deviceFilter||deviceState(d)===deviceFilter).map(d=>{
    const text=esc(`Kamar ${num(d.room)} · ${deviceLabel(d)} · ${d.custom?'Khusus':'Utama'}`);
    return `<button class="cell ${deviceState(d)} ${d.custom?'custom':''}" ${action('device',d.room)}
      aria-label="${text}" title="${text}">${num(d.room)}${icon(d.automatic?'bolt':d.configured?'wifi':'plus',15)}</button>`;
  }).join('');
  return `<div class="legend">${legend}</div>${cells?`<div class="grid">${cells}</div>`:noData('Tidak ada perangkat dalam filter ini.')}
    <div class="deviceNote"><span>${icon('bolt',15)}Otomatis</span><span>${icon('wifi',15)}Pantau</span><span><i></i>Broker khusus</span></div>`;
}
function deviceStatus(d) {
  return `<div class="resident"><span class="tile ${deviceState(d)}">${icon('wifi')}</span>
    <span><strong>${d.device}</strong><small>${esc(deviceLabel(d))}</small></span>
    <span class="badge ${d.automatic?'active':'planned'}">${d.automatic?'Otomatis':'Pantau'}</span></div>
    <dl>${pair(d.custom?'Broker khusus':'Broker utama',d.host?esc(d.host)+':'+d.port:'—')}
      ${pair('Koneksi broker',d.connected?'Terhubung':d.configured?'Terputus':'Belum diatur')}
      ${pair('Target jadwal',powerLabel(d.target))}
      ${pair('Laporan perangkat',powerLabel(d.reported))}
      ${pair('Balasan terakhir',d.seen?messageTime(d.seen):'—')}
      ${pair('ACK perintah',d.ack?messageTime(d.ack):'—')}</dl>
    <div class="topics"><small>Perintah</small><code>${d.cmd}</code><small>Balasan</small><code>${d.state}</code></div>
    ${d.sample?'<p>Data contoh hanya dapat dipantau.</p>':''}
    ${d.online && d.kind!=='esp32'?'<p>Perangkat uji hanya dapat dipantau. Mode otomatis memerlukan ESP32 fisik.</p>':''}
    <div class="actions"><button class="secondary" ${action('probe',d.room)} ${d.connected?'':'disabled'}>Uji balasan</button>
    <button class="${d.automatic?'dangerText':'primary'}" ${action('modeConfirm',d.room)}
      ${!d.automatic&&(mqttData.monitor_only||!d.online||d.kind!=='esp32'||d.sample)?'disabled':''}>${d.automatic?'Hentikan otomatis':'Aktifkan otomatis'}</button></div>`;
}
function deviceDialog(d) {
  modal(`Kamar ${num(d.room)} · MQTT`,`<div id="deviceStatus" data-number="${d.room}">${deviceStatus(d)}</div>
    <small id="probeResult" role="status"></small>
    <button class="link wide" ${action('custom',d.room)}>${icon('edit',16)}${d.custom?'Ubah':'Atur'} broker khusus</button>`);
}
function deviceSettings(d) {
  const initial = d.custom ? d : {host:d.host,port:d.port,username:'',tls:d.tls,saved:false};
  modal('Broker khusus · Kamar '+num(d.room), `<p>Koneksi ini hanya digunakan oleh ${d.device}. Setelah disimpan, perangkat masuk mode pantau.</p>
    <form id="customForm" data-number="${d.room}">${brokerFields(initial)}
    <button class="primary wide">Simpan & hubungkan</button>
    ${d.custom?`<button class="dangerText wide" type="button" ${action('inherit',d.room)}>Kembali ke broker utama</button>`:''}
    </form>`);
}
async function pollDevices() {
  if (!data?.user.admin || page!=='mqtt' || busy || loadingDevices || document.hidden || !$('#deviceLive')) return;
  const serial=ticket;
  const host=$('#deviceLive');
  loadingDevices=true;
  try {
    const result=await api('mqtt');
    if (serial!==ticket || busy || page!=='mqtt' || !host.isConnected) return;
    // Keep configuration fields and the pending confirmation untouched.
    if (dialog.open && !$('#deviceStatus')) return;
    mqttData=result;
    $('#mqttMetrics').innerHTML=deviceMetrics();
    $('#brokerSummary').textContent=brokerSummary(result);
    host.innerHTML=deviceCells();
    $('#deviceSync').textContent='Diperbarui setiap 5 detik';
    const detail=$('#deviceStatus');
    if (detail) {
      const unit=currentDevice(detail.dataset.number);
      detail.innerHTML=deviceStatus(unit);
      const probe=$('#probeResult');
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
    if ($('#brokerSummary')) $('#brokerSummary').textContent='Status broker belum dapat diperbarui.';
    if ($('#deviceSync')) $('#deviceSync').textContent='Koneksi dasbor terputus. Status terakhir mungkin kedaluwarsa.';
  } finally { loadingDevices=false; }
}
setInterval(pollDevices,5000);
