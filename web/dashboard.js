'use strict';
const $ = selector => document.querySelector(selector);
const dialog = $('#dialog');
const pages = {
  home: ['Ringkasan', 'home'], rooms: ['Daftar kamar', 'door'],
  schedule: ['Jadwal listrik', 'calendar'], logs: ['Riwayat aktivitas', 'history'],
  users: ['Pengguna', 'users'], mqtt: ['Koneksi MQTT', 'wifi'], ota: ['Firmware OTA', 'grid'], cashflow: ['Cashflow','history'], property: ['Pengaturan kos','building']
};
const states = {
  active: ['Aktif', 'bolt'], grace: ['Kompensasi', 'clock'],
  off: ['Terputus', 'power'], empty: ['Kosong', 'door'], planned: ['Terjadwal', 'calendar']
};
const palettes = {jade:'Zamrud', blue:'Biru', indigo:'Ungu', berry:'Merah muda', orange:'Jingga'};
const modes = {light:['Terang','sun'],dark:['Gelap','moon'],system:['Sistem','system']};
let data, page = 'home', filter = '', query = '', layout = 'grid', eventRoom = 0;
let offset = 0, toastTimer, ticket = 0, busy = false, draftTheme;
const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({
  '&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;'
})[c]);
const num = id => String(id).padStart(2, '0');
const roomById = id => data.rooms.find(r => r.id === Number(id));
const fmt = (iso, full = false) => iso ? new Date(iso + 'T00:00:00Z').toLocaleDateString('id-ID',
  {day:'numeric',month:full?'long':'short',year:'numeric',timeZone:'UTC'}) : '—';
const stamp = seconds => new Date(seconds * 1000).toLocaleString('id-ID',
  {day:'numeric', month:'short', year:'numeric', hour:'2-digit', minute:'2-digit', timeZone:'Asia/Jakarta'});
const days = iso => Math.round((Date.parse(iso) - Date.parse(data.today)) / 86400000);
const label = r => `Kamar ${num(r.id)}${r.sample ? ' · Contoh' : ''}`;
const count = state => data.rooms.filter(r => r.state === state).length;
const badge = r => `<span class="badge ${r.state}">${icon(states[r.state][1],14)}${states[r.state][0]}</span>`;
const noData = message => `<div class="emptyMsg">${icon('info')}${message}</div>`;
const closeButton = `<button type="button" class="icon" aria-label="Tutup" data-action="close">${icon('x')}</button>`;
const selected = flag => flag ? 'selected' : '';
const action = (name, id = '') => `data-action="${name}" data-id="${id}"`;
const daily = r => {
  if (r.state === 'planned') return 'Masuk ' + fmt(r.start);
  if (!r.cutoff) return 'Belum dihuni';
  const n = days(r.cutoff);
  return n < 0 ? `Terputus ${-n} hari lalu` : n === 0 ? 'Terputus hari ini'
    : n === 1 ? 'Putus besok' : `Putus ${n} hari lagi`;
};
const attention = () => data.rooms.filter(r => r.state === 'off' || r.state === 'grace' ||
    (r.state === 'active' && days(r.due) <= 3)).sort((a,b) => a.cutoff.localeCompare(b.cutoff));
function theme(prefs) {
  document.documentElement.dataset.mode = prefs.mode;
  document.documentElement.dataset.palette = prefs.palette;
}
function toast(message) {
  clearTimeout(toastTimer);
  $('#toast').textContent = message;
  $('#toast').hidden = false;
  toastTimer = setTimeout(() => $('#toast').hidden = true, 4200);
}
function showBrand(name, title) {
  const brand = name || 'AyuKost';
  document.querySelectorAll('[data-property]').forEach(el => el.textContent = brand);
  document.title = title+' · '+brand;
}
let brandRequest = 0;
async function loadLoginBrand() {
  const request = ++brandRequest;
  try {
    const response = await fetch('/api/branding', {cache:'no-store'});
    if (!response.ok) return;
    const {name} = await response.json();
    if (!data && request===brandRequest && typeof name==='string') showBrand(name,'Masuk');
  } catch { /* Keep the last known name and the sign-in form usable offline. */ }
}
function signedOut() {
  ticket++;
  if (dialog.open) dialog.close();
  data = null;
  mqttData = null;
  $('#login').hidden = false;
  $('#shell').hidden = true;
  $('aside').classList.remove('open');
  $('#content').innerHTML = $('#nav').innerHTML = $('#account').innerHTML = dialog.innerHTML = '';
  $('#loginForm').reset();
  $('#loginForm .error').textContent = '';
  $('#loginForm').elements.password.type='password';
  $('#loginForm [data-action="eye"]').innerHTML = icon('eye');
  $('#loginForm [data-action="eye"]').setAttribute('aria-label','Tampilkan kata sandi');
  page='home'; cashStart=cashEnd=''; query=filter=''; eventRoom=0; layout='grid';
  theme({mode:'light',palette:'jade'});
  showBrand($('#login [data-property]').textContent, 'Masuk');
  loadLoginBrand();
}
async function api(path, method = 'GET', body = {}, signal) {
  let response;
  try {
    response = await fetch('/api/' + path, method === 'GET' ? {cache:'no-store',signal} : {
      method, signal, headers:{'Content-Type':'application/json','X-AyuKost':'1'}, body:JSON.stringify(body)
    });
  } catch {
    throw Error('Koneksi terputus. Periksa data terbaru sebelum mencoba lagi.');
  }
  if (response.status === 401 && path !== 'login') signedOut();
  const result = await response.json().catch(() => null);
  if (!response.ok || !result) throw Error(result?.detail || 'Layanan tidak tersedia. Coba lagi.');
  return result;
}
function clock() {
  if (!data) return;
  const now = new Date(Date.now() + offset);
  const date = now.toLocaleDateString('id-ID',{weekday:'long',day:'numeric',month:'long',year:'numeric',timeZone:'Asia/Jakarta'});
  const time = now.toLocaleTimeString('id-ID',{hour:'2-digit',minute:'2-digit',timeZone:'Asia/Jakarta'});
  $('#clock').innerHTML = `${date}<i></i>${time} WIB`;
}
function nav() {
  const admin = data.user.admin;
  $('.sim').innerHTML=icon(data.mode==='simulation'?'flask':'wifi',16)+({simulation:'Simulasi',monitor:'Pantau',auto:'Otomatis'})[data.mode];
  const link = key => `<button ${action('nav',key)} ${key===page?'aria-current="page"':''}>
    ${icon(pages[key][1])}${pages[key][0]}</button>`;
  $('#nav').innerHTML = `<small>Menu utama</small>${['home','rooms','schedule','logs','cashflow'].map(link).join('')}
    ${admin ? '<small>Administrasi</small>' + link('users') + link('mqtt') + link('ota') + link('property') : ''}`;
  const name = data.user.name;
  $('#account').innerHTML = `<span class="avatar">${esc(name.slice(0,1).toUpperCase())}</span>
    <span><strong>${esc(name)}</strong><small>${admin?'Super admin':'Pengelola'}</small></span>`;
  $('#pageTitle').textContent = pages[page][0];
  showBrand(data.property_name, pages[page][0]);
  $('.bell').classList.toggle('dot', attention().length > 0);
  $('#add').hidden = !['home','rooms'].includes(page);
  $('#add').disabled = !count('empty');
  clock();
}
function stats() {
  const occupied = 60 - count('empty') - count('planned');
  const on = data.rooms.filter(r => r.on).length;
  const tomorrow = data.rooms.filter(r => r.state==='grace' && days(r.cutoff)===1).length;
  const metric = (key, title, value, hint) => `<button class="metric ${key}" ${action('filterPage',key==='active'?'on':key)}>
    <span class="metricTitle">${title}</span><span class="symbol">${icon(states[key][1],22)}</span>
    <span class="amount">${value} <small>kamar</small></span><small>${hint}</small></button>`;
  return `<section class="metrics">
    <button class="metric mainMetric" ${action('filterPage','occupied')}>
      <span class="metricTitle">Kamar terisi</span>
      <span class="amount">${occupied}<small> / 60</small></span>
      <small>${count('empty')} kosong${count('planned')?' · '+count('planned')+' terjadwal':''}</small>
    </button>
    ${metric('active','Target menyala',on,'Termasuk '+count('grace')+' kompensasi')}
    ${metric('grace','Kompensasi',count('grace'),tomorrow ? tomorrow+' berakhir besok':'Target masih ON')}
    ${metric('off','Target terputus',count('off'),count('off')?'Menunggu pembayaran':'Tidak ada tunggakan')}
  </section>`;
}
function alertList(limit) {
  const rooms = attention().slice(0,limit);
  return rooms.map(r => `<button class="alertRow ${r.state}" ${action('room',r.id)}>
    <span class="tile">${num(r.id)}</span><span><strong>${esc(r.tenant)}</strong>
    <small>${r.state==='active'?'Tempo '+fmt(r.due):daily(r)}</small></span>${icon('next',17)}</button>`).join('')
    || (count('empty') === 60 && data.user.admin ?
      `<div class="startEmpty">${icon('building',34)}<strong>Mulai kelola kamar</strong>
      <p>Pilih kamar kosong untuk menambah penghuni atau coba data contoh.</p>
      <button class="secondary" ${action('simulation')}>Coba data contoh</button></div>`
      : noData('Tidak ada jadwal mendesak.'));
}
function legend() {
  return ['active','grace','off','empty','planned'].filter(k => k!=='planned'||count(k))
    .map(k => `<button ${action('legend',k)} aria-pressed="${filter===k}" class="${k}"><i></i>${states[k][0]} <b>${count(k)}</b></button>`).join('');
}
function viewToggle() {
  return `<div class="switch">${[['grid','Peta kamar'],['list','Tabel kamar']].map(([k,text]) =>
    `<button ${action('layout',k)} aria-pressed="${layout===k}" aria-label="${text}" title="${text}">${icon(k,18)}</button>`).join('')}</div>`;
}
function matchesRoom(r) {
  const q = query.trim().toLowerCase();
  return (!q || num(r.id).includes(q) || `kamar ${num(r.id)}`.includes(q) || r.tenant.toLowerCase().includes(q) || (r.location||'').toLowerCase().includes(q))
    && (!filter || r.state===filter || (filter==='on' && r.on) ||
      (filter==='occupied' && (r.on || r.state==='off')) || (filter==='alert' && attention().some(a => a.id===r.id)));
}
function roomsView() {
  let rooms = data.rooms.filter(matchesRoom);
  if (page==='schedule') {
    rooms = rooms.filter(r => r.start).sort((a,b) => a.cutoff.localeCompare(b.cutoff));
  }
  if (!rooms.length) return noData(page==='schedule'?'Tidak ada jadwal yang sesuai.':'Tidak ada kamar yang sesuai.');
  if (layout==='grid' && page!=='schedule') {
    return `<div class="grid">${rooms.map(r => {
      const name = esc(`Kamar ${num(r.id)} · ${r.tenant || 'Kosong'} · ${states[r.state][0]}`);
      return `<button class="cell ${r.state}" ${action('room',r.id)} title="${name}" aria-label="${name}">
        ${num(r.id)}${icon(states[r.state][1],15)}${r.location?`<small class="roomLocation">${esc(r.location)}</small>`:''}</button>`;
    }).join('')}</div>`;
  }
  return `<div class="tableWrap"><table><thead><tr><th>Kamar</th><th>Penghuni</th><th>Status</th>
    <th>Jatuh tempo</th><th>Kompensasi</th><th>Putus otomatis</th><th></th></tr></thead><tbody>
    ${rooms.map(r => `<tr ${action('room',r.id)}><td><button class="link" ${action('room',r.id)}>${num(r.id)}</button>${r.location?`<small class="roomLocation">${esc(r.location)}</small>`:''}</td>
      <td>${esc(r.tenant || '—')}${r.sample ? ' · Contoh' : ''}</td><td>${badge(r)}</td><td>${fmt(r.due)}</td>
      <td>${r.start?r.grace+' hari':'—'}</td><td>${fmt(r.cutoff)}</td><td>${icon('next',16)}</td></tr>`).join('')}
    </tbody></table></div>`;
}
function historyRows(list) {
  return list.map(e => `<div class="event"><span class="eventIcon">${icon(e.room?'door':'history',17)}</span>
    <span>${e.room?'<strong>Kamar '+num(e.room)+'</strong> · ':''}${esc(e.action)}
    <small>${esc(e.actor)}</small></span><time>${stamp(e.at)} WIB</time></div>`).join('') || noData('Belum ada aktivitas.');
}
function dashboard() {
  return stats()+`<div class="overview">
    <section class="panel map">
      <div class="panelTitle"><h2>Peta kamar</h2>${viewToggle()}</div>
      <div class="legend">${legend()}</div>
      <div id="roomData">${roomsView()}</div>
      <div class="panelBottom"><small>${icon('bolt',15)}900 VA per kamar</small>
        <button class="link" ${action('nav','rooms')}>Semua kamar ${icon('arrow',16)}</button></div>
    </section>
    <section class="panel alerts"><div class="panelTitle"><h2>Perlu perhatian</h2><span class="counter">${attention().length}</span></div>
      <div class="alertList">${alertList(5)}</div>
      <button class="link" ${action('attention')}>Lihat semua ${icon('arrow',16)}</button>
    </section>
  </div>
  <section class="panel recent"><div class="panelTitle"><h2>Aktivitas terbaru</h2>
    <button class="link" ${action('nav','logs')}>Lihat riwayat ${icon('arrow',16)}</button></div>
    ${historyRows(data.events)}</section>`;
}
function roomPage() {
  const schedule = page==='schedule';
  const options = {...Object.fromEntries(Object.entries(states).map(([k,v])=>[k,v[0]])),
    on:'Target menyala', occupied:'Terisi',alert:'Perlu perhatian'};
  if (schedule) delete options.empty;
  return `<section class="panel spacious">
    <div class="panelTitle"><h2>${schedule?'Urutan tanggal putus':'60 kamar · 900 VA per kamar'}</h2>${schedule?'':viewToggle()}</div>
    ${schedule?'<p>Jadwal berlaku pukul 00.00 WIB. Pilih kamar untuk mengatur periode atau kompensasi.</p>':''}
    <div class="filters"><label class="search">${icon('search',18)}<input aria-label="Cari kamar atau penghuni" type="search" id="search" placeholder="Cari kamar atau penghuni" value="${esc(query)}"></label>
      <select aria-label="Filter status" id="filter"><option value="">Semua status</option>
      ${Object.entries(options).map(([k,v])=>`<option value="${k}" ${selected(k===filter)}>${v}</option>`).join('')}</select></div>
    <div id="roomData">${roomsView()}</div></section>`;
}
function logsPage(list) {
  return `<section class="panel spacious"><div class="panelTitle"><h2>Catatan sistem</h2>
    <select id="eventRoom" aria-label="Riwayat kamar"><option value="0">Semua kamar</option>
    ${data.rooms.map(r=>`<option value="${r.id}" ${selected(r.id===eventRoom)}>Kamar ${num(r.id)}</option>`).join('')}</select></div>
    <div id="events">${historyRows(list)}</div><button class="secondary" id="more" ${action('more',list.at(-1)?.id)}
    ${list.length<50?'hidden':''}>Muat lebih banyak</button></section>`;
}
function usersPage(list) {
  return `<section class="panel spacious"><div class="panelTitle"><h2>Akses dasbor</h2>
    <button class="primary" ${action('newUser')}>${icon('plus',17)}Tambah pengguna</button></div>
    <p>Pengelola dapat mengatur sewa dan pembayaran. Pengaturan MQTT dan akun pengguna hanya untuk super admin.</p>
    ${list.map(u=>`<div class="user"><span class="avatar">${esc(u.name[0].toUpperCase())}</span>
      <span><strong>${esc(u.name)}</strong><small>${u.admin?'Super admin':'Pengelola'} · ${u.enabled?'Aktif':'Nonaktif'}${u.reset_until?(u.reset_until*1000>Date.now()+offset?' · Perlu ganti password':' · Reset kedaluwarsa'):''}</small></span>
      ${!u.admin&&u.enabled?`<button class="secondary" ${action('resetUser',esc(u.name))}>${icon('key',16)}Reset password</button>`:''}
      ${u.admin?'':`<button class="secondary" ${action(u.enabled?'disable':'enable',esc(u.name))}>${u.enabled?'Nonaktifkan':'Aktifkan'}</button>`}</div>`).join('')}</section>`;
}
let cashStart='',cashEnd='';
const rupiah = value => 'Rp '+Number(value).toLocaleString('id-ID');
function cashQuery(before=0){
  const q=new URLSearchParams();
  if(cashStart) q.set('start',cashStart);
  if(cashEnd) q.set('end',cashEnd);
  if(before) q.set('before',before);
  return '?'+q.toString();
}
function cashRows(rows){
  return rows.map(r=>`<tr><td>${esc(r.day)}</td><td>${r.direction==='income'?'Pemasukan':'Pengeluaran'}</td><td>${esc(r.category)}</td><td>${esc(r.description)}</td><td>${rupiah(r.amount)}</td><td>${esc(r.actor)}</td></tr>`).join('');
}
function cashflowPage(c){
  const q='?'+new URLSearchParams({start:c.start,end:c.end}).toString();
  return `<section class="panel spacious"><div class="panelTitle"><h2>Arus kas</h2><button class="primary" ${action('cashAdd')}>Tambah transaksi</button></div>
  <form id="cashFilter"><div class="pair"><label>Dari<input name="start" type="date" min="2000-01-01" max="2100-12-31" required value="${esc(c.start)}"></label><label>Sampai<input name="end" type="date" min="2000-01-01" max="2100-12-31" required value="${esc(c.end)}"></label></div><button class="secondary">Terapkan periode</button></form>
  <dl>${pair('Pemasukan',rupiah(c.income))}${pair('Pengeluaran',rupiah(c.expense))}${pair('Arus kas bersih periode',rupiah(c.net))}</dl>
  <div class="actions"><a class="secondary" href="/api/management/cashflow/export.xlsx${esc(q)}" download>Export Excel</a><a class="secondary" href="/api/management/cashflow/export.pdf${esc(q)}" download>Export PDF</a></div>
  <div class="tableWrap"><table><thead><tr><th>Tanggal</th><th>Jenis</th><th>Kategori</th><th>Deskripsi</th><th>Nominal</th><th>Pengguna</th></tr></thead><tbody id="cashRows">${cashRows(c.entries)}</tbody></table></div>
  <button class="secondary" ${action('cashMore',c.next_before||'')} ${c.next_before?'':'hidden'}>Muat lebih banyak</button></section>`;
}
function cashForm(){
  modal('Tambah transaksi',`<form id="cashForm"><label>Tanggal<input type="date" name="day" required value="${data.today}"></label><label>Jenis<select name="direction"><option value="income">Pemasukan</option><option value="expense">Pengeluaran</option></select></label><label>Nominal rupiah<input type="number" name="amount" required min="1" max="1000000000000" step="1"></label><label>Kategori<input name="category" required maxlength="80"></label><label>Deskripsi<input name="description" maxlength="500"></label><button class="primary wide">Simpan transaksi</button></form>`);
}
function propertyPage(){
  return `<section class="panel spacious"><h2>Nama kos</h2><form id="propertyForm"><label>Nama<input name="name" required maxlength="100" value="${esc(data.property_name)}"></label><small>Nama ini ditampilkan secara publik pada halaman masuk dan tab browser.</small><button class="primary">Simpan nama</button></form></section>
  <section class="panel spacious"><h2>Lokasi kamar</h2><form id="locationForm"><div class="pair"><label>Kamar awal<input type="number" name="first" min="1" max="60" required value="1"></label><label>Kamar akhir<input type="number" name="last" min="1" max="60" required value="10"></label></div><label>Label lokasi<input name="label" maxlength="80" placeholder="LANTAI 1"></label><button class="primary">Simpan lokasi</button></form><div class="tableWrap"><table><thead><tr><th>Kamar</th><th>Lokasi</th></tr></thead><tbody>${data.rooms.map(r=>`<tr><td>${num(r.id)}</td><td>${esc(r.location||'—')}</td></tr>`).join('')}</tbody></table></div></section>`;
}
async function occupantForm(r){
  if(!r) return toast('Tidak ada kamar kosong.');
  if(r.sample) return leaseForm(r);
  const result=await api('management/occupants/'+r.id);
  if(result.version!==r.version || result.sample) throw Error('Data kamar telah berubah. Buka kembali detailnya.');
  const p=result.profile||{};
  const field=(name,label,max)=>`<label>${label}<input name="${name}" required maxlength="${max}" value="${esc(p[name])}"></label>`;
  modal('Registrasi · '+label(r),`<form id="occupantForm" data-version="${result.version}">
  <label>Kamar<select name="room"><option value="${r.id}">Kamar ${num(r.id)} · ${esc(r.location||'')}</option></select></label>
  <label>Nama penghuni<input name="tenant" required maxlength="64" value="${esc(result.tenant)}"></label>
  ${field('phone','Nomor HP',40)}${field('address','Alamat asal',500)}${field('family_name','Nama keluarga / orang tua',100)}${field('family_phone','Nomor HP keluarga',40)}
  <label>Tanggal masuk<input name="start" type="date" required value="${esc(result.start||data.today)}"></label>
  <div class="pair"><label>Kompensasi (hari)<input name="grace" type="number" min="0" max="31" required value="${result.start?result.grace:3}"></label><label>Bulan dibayar<input name="paid" type="number" min="0" max="1200" required value="${result.paid}"></label></div>
  <label>Foto KTP (JPEG/PNG, maks. 2 MiB dan 16 MP)<input name="ktp" type="file" accept="image/jpeg,image/png"></label>
  ${p.has_ktp?`<a href="/api/management/occupants/${r.id}/ktp?version=${result.version}" download="ktp-kamar-${num(r.id)}">Unduh foto KTP tersimpan</a>`:''}
  <button class="primary wide">Simpan registrasi</button></form>`);
}
async function render() {
  const request = ++ticket;
  let html;
  if (page==='home') html=dashboard();
  if (page==='rooms'||page==='schedule') html=roomPage();
  if (page==='logs') html=logsPage(await api('events?room='+eventRoom));
  if (page==='users') html=usersPage(await api('users'));
  if (page==='ota') html=otaPage(await api('ota'));
  if (page==='mqtt') html=mqttPage(await api('mqtt'));
  if (page==='property') html=propertyPage();
  if (page==='cashflow') html=cashflowPage(await api('management/cashflow'+cashQuery()));
  if (request!==ticket || !data) return;
  const sample = data.rooms.some(r=>r.sample);
  const notice = sample ? `<div class="notice">${icon('flask',17)}<span>Kamar bertanda contoh hanya untuk uji coba. Kosongkan sebelum mengisi sewa asli.</span>
    ${data.user.admin?`<button class="link" ${action('clearSamples')}>Hapus contoh</button>`:''}</div>` : '';
  $('#content').innerHTML = notice+html;
}
async function refresh(quiet=false) {
  // Background polling must not invalidate a foreground save or navigation.
  if (quiet && (dialog.open || busy)) return;
  const request = ++ticket;
  const result = await api('dashboard');
  if (request !== ticket || (quiet && (dialog.open || busy))) return;
  const old = data;
  if (old && old.user.name!==result.user.name) {
    signedOut();
    toast('Sesi akun berubah. Masuk kembali.');
    return;
  }
  data = result;
  offset = data.now*1000 - Date.now();
  if (quiet && old && old.property_name===data.property_name && old.mode===data.mode && old.today===data.today && JSON.stringify(old.rooms)===JSON.stringify(data.rooms)
    && JSON.stringify(old.user)===JSON.stringify(data.user) && old.events[0]?.id===data.events[0]?.id) return;
  theme(data.user);
  if (!data.user.admin && ['users','mqtt','ota','property'].includes(page)) page='home';
  $('#login').hidden = true;
  $('#shell').hidden = false;
  nav();
  if (quiet && ['rooms','schedule'].includes(page) && old?.rooms.some(r=>r.sample)===data.rooms.some(r=>r.sample)) {
    $('#roomData').innerHTML=roomsView();
    return;
  }
  await render();
}
async function go(name, status='') {
  if (name!=='mqtt') mqttData=null;
  page = name; filter=status; query=''; layout=page==='home'?'grid':'list';
  if (page!=='logs') eventRoom=0;
  if (dialog.open) dialog.close();
  $('aside').classList.remove('open');
  window.scrollTo(0,0);
  nav();
  $('#content').innerHTML='';
  await render();
}

function modal(title, html) {
  dialog.innerHTML = `<div class="dialogTitle"><h2 id="dialogTitle">${esc(title)}</h2>${closeButton}</div>
    ${html}<div class="error" role="alert"></div>`;
  if (!dialog.open) dialog.showModal();
  dialog.scrollTop=0;
  dialog.querySelector('input[autofocus]')?.focus();
}
function confirmBox(title, text, key, id, button, danger=false) {
  modal(title, `<p>${text}</p><div class="actions"><button ${action('close')} class="secondary">Batal</button>
    <button class="${danger?'danger':'primary'}" ${action(key,id)}>${button}</button></div>`);
}
function pair(key, val) {
  return `<div><dt>${key}</dt><dd>${val}</dd></div>`;
}
function roomDetail(r) {
  if (!r.start) return leaseForm(r);
  modal(label(r), `<div class="resident"><span class="avatar">${esc(r.tenant[0].toUpperCase())}</span>
    <span><strong>${esc(r.tenant)}</strong><small>${r.va} VA · Target ${r.on?'menyala':'mati'}</small></span>${badge(r)}</div>
    <dl>${r.device?pair('Mode',r.device.automatic?'Otomatis':'Pantau')+pair('Balasan perangkat',r.device.online?kindName(r.device)+' · '+powerLabel(r.device.reported):'Belum terkonfirmasi'):''}${pair('Tanggal masuk',fmt(r.start,true))}${pair('Jatuh tempo',fmt(r.due,true))}
      ${pair('Kompensasi',r.grace+' hari')}${pair('Putus otomatis',fmt(r.cutoff)+' · 00.00 WIB')}</dl>
    <div class="preview"><strong>Periode berikutnya</strong>
      <p>Setelah pembayaran, jatuh tempo berpindah ke ${fmt(r.next_due,true)}. Jadwal putus pada ${fmt(r.next_cutoff,true)}.</p></div>
    <button class="primary wide" ${action('extend',r.id)}>${icon('calendar',18)}Lanjutkan periode</button>
    <div class="actions"><button class="secondary" ${action('edit',r.id)}>${icon('edit',16)}Ubah sewa</button>
      <button class="dangerText" ${action('end',r.id)}>Akhiri sewa</button></div>
    <button class="secondary wide" ${action('occupant',r.id)}>Registrasi / identitas penghuni</button>
    <button class="link wide" ${action('roomLog',r.id)}>Riwayat kamar ${icon('arrow',16)}</button>`);
}
function leaseForm(r) {
  if (!r && !count('empty')) return toast('Seluruh kamar sudah terisi atau terjadwal.');
  const editing = !!r?.start;
  const choices = (editing ? [r] : data.rooms.filter(x=>!x.start)).map(x =>
    `<option value="${x.id}" ${selected(r?.id===x.id)}>Kamar ${num(x.id)}</option>`).join('');
  modal(editing?'Ubah sewa · '+label(r):'Tambah penghuni',`
    <form id="leaseForm">
    ${!editing && r ? `<button type="button" class="secondary wide" ${action('occupant',r.id)}>Registrasi lengkap &amp; foto KTP</button>` : ''}
    ${r?.sample?'<p class="preview">Kamar contoh. Akhiri sewa contoh sebelum mendaftarkan penghuni asli.</p>':''}
    <div class="pair"><label>Nama penghuni<input name="tenant" placeholder="Nama lengkap" maxlength="64" required autofocus value="${esc(r?.tenant)}"></label>
    <label>Kamar<select name="room" ${editing?'disabled':''}>${choices}</select></label></div>
    <div class="pair"><label>Tanggal masuk<input required name="start" type="date" min="2000-01-01" max="2100-12-31" value="${r?.start||data.today}"></label>
    <label>Kompensasi (hari)<input required type="number" name="grace" min="0" max="31" value="${editing?r.grace:3}"></label></div>
    <label>Jumlah bulan yang sudah dibayar<input required name="paid" type="number" min="0" max="1200" value="${r?.paid||0}"></label>
    <small>Isi 0 jika belum dibayar atau 1 jika bulan pertama sudah lunas. Kompensasi berlaku setiap periode.</small>
    <div class="preview" id="preview"></div>
    <button class="primary wide">${icon('check',18)}Simpan sewa</button>
    </form>`);
  preview();
}
function preview() {
  const f = $('#leaseForm').elements;
  const a = new Date(f.start.value+'T00:00:00Z');
  if (!f.start.validity.valid || !f.grace.validity.valid || !f.paid.validity.valid) {
    $('#preview').textContent='Lengkapi tanggal dan periode.'; return;
  }
  const month = a.getUTCMonth() + Number(f.paid.value);
  const day = Math.min(a.getUTCDate(), new Date(Date.UTC(a.getUTCFullYear(),month+1,0)).getUTCDate());
  const due = new Date(Date.UTC(a.getUTCFullYear(),month,day));
  const end = new Date(+due+86400000*Number(f.grace.value));
  const iso = d => d.toISOString().slice(0,10);
  const result = iso(a)>data.today?'Terjadwal':iso(end)<=data.today?'Terputus':iso(due)<=data.today?'Kompensasi':'Aktif';
  $('#preview').innerHTML=`<strong>Target hari ini · ${result}</strong><p>Jatuh tempo ${fmt(iso(due))}<br>Putus ${fmt(iso(end))} pukul 00.00 WIB</p>`;
}
function themeForm() {
  const p = draftTheme;
  modal('Tampilan',`<p>Preferensi ini hanya berlaku untuk akun Anda.</p>
    <h3>Mode</h3><div class="modes">${Object.entries(modes).map(([k,v])=>
      `<button ${action('mode',k)} aria-pressed="${k===p.mode}">${icon(v[1])}${v[0]}</button>`).join('')}</div>
    <h3>Warna utama · ${palettes[p.palette]}</h3><div class="swatches">${Object.keys(palettes).map(k=>
      `<button ${action('palette',k)} class="swatch ${k}" aria-pressed="${k===p.palette}" title="${palettes[k]}"
        aria-label="${palettes[k]}">${k===p.palette?icon('check'):''}</button>`).join('')}</div>
    <button class="primary wide" ${action('saveTheme')}>Simpan tampilan</button>`);
}
function demo() {
  const available = data.user.admin && data.mode!=='auto' && count('empty')===60;
  modal('Jadwal dan perangkat',`<p>${data.mode==='simulation'?'Simulasi aktif. Belum ada koneksi MQTT yang diaktifkan.':data.mode==='monitor'?'Mode pantau aktif. Server memeriksa balasan perangkat tanpa mengirim perintah ON atau OFF.':'Otomatisasi aktif di kamar yang telah diizinkan. Periksa balasan perangkat di detail kamar.'}</p>
    <p>Setiap kamar memiliki daya nominal 900 VA. Status menyala dan terputus bukan hasil pembacaan perangkat.</p>
    ${available?`<div class="preview"><strong>Coba peta dengan data contoh</strong>
      <p>Isi 52 kamar dengan penghuni fiktif. Anda bisa membersihkan semua kamar contoh dari dasbor.</p></div>
      <button class="primary wide" ${action('loadSamples')}>Muat data contoh</button>`:''}`);
}
async function changed(message) {
  if (dialog.open) dialog.close();
  await refresh();
  toast(message);
}
async function click(button) {
  const {action:key,id} = button.dataset;
  if (key==='eye') {
    const field = $('#loginForm').elements.password;
    const hidden = field.type==='password';
    field.type=hidden?'text':'password';
    button.innerHTML=icon(hidden?'hide':'eye');
    button.setAttribute('aria-label',hidden?'Sembunyikan kata sandi':'Tampilkan kata sandi');
    return;
  }
  if (key==='close') {dialog.close();return;}
  if (!data) return;
  if (key.startsWith('ota') && data.user.admin && page==='ota') return otaClick(button);
  const r = roomById(id);
  switch (key) {
    case 'menu': $('aside').classList.toggle('open'); return;
    case 'resetUser':
      return confirmBox('Reset password',`Akhiri semua sesi <b>${esc(id)}</b> dan gunakan password sementara dari VPS? Kode sekali pakai akan muncul setelah reset dan berlaku 15 menit.`,'doReset',id,'Reset password',true);
    case 'doReset': {
      const reset=await api('users/'+id+'/reset','POST');
      modal('Kode pemulihan · '+id,`<p>Kirim kode ini secara pribadi kepada pengelola. Kode hanya ditampilkan sekali.</p>
        <div class="preview"><strong class="resetCode">${esc(reset.code)}</strong><p>Berlaku sampai ${stamp(reset.until)} WIB.</p></div>
        <p>Masuk dengan password sementara, lalu masukkan kode dan pilih password baru.</p>
        <button class="primary wide" ${action('resetDone')}>Selesai</button>`);
      return render();
    }
    case 'resetDone': dialog.close();return;
    case 'deviceFilter': deviceFilter=deviceFilter===id?'':id; $('#deviceLive').innerHTML=deviceCells(); return;
    case 'device': return deviceDialog(currentDevice(id));
    case 'trace': traceRoom(currentDevice(id)); return;
    case 'manualCheck': return manualDialog(currentDevice(id));
    case 'startCheck': startManualCheck(currentDevice(id)); return;
    case 'benchOn':
    case 'benchOff': return sendBench(currentDevice(id), key==='benchOn');
    case 'manualOn':
    case 'manualOff': return sendManual(currentDevice(id), key==='manualOn');
    case 'manualCancel': return cancelManual(currentDevice(id));
    case 'saveCheck': return saveCheck(id);
    case 'custom': return deviceSettings(currentDevice(id));
    case 'inherit': return confirmBox('Gunakan broker utama','Hapus kredensial khusus dan kembali ke mode pantau untuk kamar ini?','doInherit',id,'Gunakan broker utama');
    case 'doInherit': await api('mqtt/'+id,'DELETE',{confirm_rooms:affectedRooms(id)});return changed('Profil khusus dihapus.');
    case 'probe': {
      const result=await api('mqtt/'+id+'/test','POST');
      const output=$('#probeResult');
      if (!output) return;
      output.dataset.token=result.probe;
      output.dataset.deadline=Date.now()+35000;
      output.textContent='Uji terkirim ke antrean. Menunggu balasan perangkat.';
      return;
    }
    case 'modeConfirm': {
      const d=currentDevice(id);
      const stopping=d.stored_automatic;
      confirmBox('Kamar '+num(id),stopping?
        'Kembali ke Pantau? Perintah baru dihentikan. Posisi perangkat terakhir tidak diubah.':
        'Papan '+esc(d.board||d.device)+' di '+esc(d.host)+' melaporkan <b>'+powerLabel(d.reported)+
        '</b>. Target jadwal <b>'+powerLabel(d.target)+'</b>. Pastikan identitas dan lokasi kamar sudah sesuai.',
        'doMode',id,stopping?'Hentikan otomatis':'Aktifkan otomatis',!stopping);
      dialog.querySelector('[data-action=doMode]').dataset.request=JSON.stringify({
        automatic:!stopping, version:d.version, target:d.target, control_revision:d.control_revision
      });
      return;
    }
    case 'doMode': {
      await api('mqtt/'+id+'/mode','PUT',JSON.parse(button.dataset.request));
      return changed('Mode kamar '+num(id)+' diperbarui.');
    }
    case 'nav': return go(id);
    case 'filterPage': return go('rooms',id);
    case 'attention': return modal('Perlu perhatian',`<p>Terputus, dalam kompensasi, atau jatuh tempo dalam tiga hari.</p>${alertList(60)}`);
    case 'legend': filter=filter===id?'':id; return render();
    case 'layout': layout=id; return render();
    case 'room': return roomDetail(r);
    case 'roomLog': eventRoom=r.id; return go('logs');
    case 'add': return modal('Pilih kamar kosong', `<form id="chooseOccupant"><label>Kamar<select name="room">${data.rooms.filter(x=>!x.start).map(x=>`<option value="${x.id}">Kamar ${num(x.id)} · ${esc(x.location||'')}</option>`).join('')}</select></label><button class="primary wide">Lanjutkan</button></form>`);
    case 'occupant': return occupantForm(button.form?.id==='leaseForm' ? roomById(button.form.elements.room.value) : r);
    case 'cashAdd': return cashForm();
    case 'cashMore': { const result=await api('management/cashflow'+cashQuery(id)); $('#cashRows').insertAdjacentHTML('beforeend',cashRows(result.entries)); button.hidden=!result.next_before; button.dataset.id=result.next_before||''; return; }
    case 'edit': return leaseForm(r);
    case 'extend': {
      const note = days(r.next_cutoff)<=0?'Masih menunggak setelah satu periode. Target tetap OFF.'
        : r.start>data.today?'Target menjadi ON saat tanggal masuk.':'Target listrik menjadi ON.';
      return confirmBox('Konfirmasi pembayaran',`${label(r)} · ${esc(r.tenant)}<br><br>
        Pastikan pembayaran satu bulan telah diterima. Jatuh tempo berubah dari <b>${fmt(r.due)}</b> menjadi <b>${fmt(r.next_due)}</b>.
        <br><br>${note}${r.sample?'':'<br><br><label>Catat juga ke kas (Rp)<input id="renewalAmount" type="number" min="1" max="1000000000000" step="1" placeholder="Opsional"></label><small>Kosongkan bila sudah dicatat terpisah.</small>'}`,'paid',id,'Konfirmasi pembayaran');
    }
    case 'end': return confirmBox('Akhiri sewa',`Kosongkan ${label(r)} milik ${esc(r.tenant)}? Target listrik akan menjadi OFF dan jadwal, profil, serta foto KTP penghuni dihapus. Riwayat tetap tersimpan.${r.device?.automatic?' Izin AUTO mengikuti kamar. Periksa balasan OFF sebelum serah terima.':''}`,'vacate',id,'Akhiri sewa',true);
    case 'paid':
    case 'vacate': {
      const payload={version:r.version};
      const amount=$('#renewalAmount');
      if (key==='paid' && amount) {
        if (!amount.reportValidity()) return;
        if (amount.value) payload.cash_amount=Number(amount.value);
      }
      await api('rooms/'+id+'/'+(key==='paid'?'extend':'end'),'POST',payload);
      const checkout=r.device?.automatic?'Sewa diakhiri. Periksa laporan OFF.':'Sewa diakhiri.';
      return changed(key==='paid'?'Jatuh tempo baru · '+fmt(r.next_due):checkout);
    }
    case 'simulation': return demo();
    case 'loadSamples': await api('samples/load','POST'); return changed('52 kamar contoh siap diuji.');
    case 'clearSamples': return confirmBox('Bersihkan data contoh','Semua sewa bertanda contoh, termasuk perubahannya, akan dihapus. Sewa lainnya dan riwayat tetap tersimpan.','clearConfirmed','','Hapus contoh',true);
    case 'clearConfirmed': await api('samples/clear','POST'); return changed('Kamar contoh dikosongkan.');
    case 'theme': draftTheme={mode:data.user.mode,palette:data.user.palette}; return themeForm();
    case 'mode':
    case 'palette': draftTheme[key]=id; theme(draftTheme); return themeForm();
    case 'saveTheme': await api('theme','POST',draftTheme); data.user={...data.user,...draftTheme}; return changed('Tampilan disimpan.');
    case 'account': return modal('Akun · '+data.user.name,`<form id="passwordForm">
      <p>Setelah mengganti kata sandi, silakan masuk lagi di semua perangkat.</p>
      <label>Kata sandi saat ini<input type="password" name="old" autocomplete="current-password" required maxlength="128"></label>
      <label>Kata sandi baru<input type="password" name="new" minlength="12" maxlength="128" autocomplete="new-password" required placeholder="Minimal 12 karakter"></label>
      <button class="primary wide">Ganti kata sandi</button></form>`);
    case 'logout': await api('logout','POST'); return signedOut();
    case 'newUser': return modal('Tambah pengguna',`<form id="newUserForm">
      <p>Akun ini mendapatkan hak akses pengelola.</p>
      <label>Nama pengguna<input required name="username" autofocus pattern="[A-Za-z0-9._\\-]{3,32}" autocomplete="off" placeholder="3–32 karakter"></label>
      <label>Kata sandi<input type="password" name="password" required autocomplete="new-password" minlength="12" maxlength="128" placeholder="Minimal 12 karakter"></label>
      <button class="primary wide">Tambah pengguna</button></form>`);
    case 'disable': return confirmBox('Nonaktifkan pengguna',`Semua sesi akun ${esc(id)} akan diakhiri.`,'revoke',id,'Nonaktifkan',true);
    case 'revoke':
    case 'enable': await api('users/'+id,'PUT',{enabled:key==='enable'}); return changed('Akses pengguna diperbarui.');
    case 'deleteMqtt': return confirmBox('Hapus konfigurasi','Alamat dan kredensial broker akan dihapus. '+impactText(affectedRooms()),'deleteConfirmed','','Hapus',true);
    case 'deleteConfirmed': await api('mqtt','DELETE',{confirm_rooms:affectedRooms()}); return changed('Konfigurasi dihapus.');
    case 'more': {
      const list = await api(`events?room=${eventRoom}&before=${id}`);
      if (list.length) $('#events').insertAdjacentHTML('beforeend',historyRows(list));
      button.hidden=list.length<50;
      button.dataset.id=list.at(-1)?.id;
    }
  }
}
function confirmIdentityChange(room, fields) {
  return !room.start || (room.tenant===fields.tenant.trim() && room.start===fields.start) ||
    window.confirm('Mengubah nama atau tanggal masuk menghapus profil dan foto KTP lama. Untuk penghuni baru, akhiri sewa dahulu. Lanjutkan koreksi data?');
}
async function submit(form) {
  const inputs = Object.fromEntries(new FormData(form));
  switch (form.id) {
    case 'otaRelease': return otaUpload(inputs);
    case 'otaDownload': return otaDownload(inputs);
    case 'loginForm':
      if ((await api('login','POST',inputs)).reset_required) {
        return modal('Buat password baru',`<p>Gunakan kode 8 karakter dari super admin. Kode berlaku 15 menit sejak reset.</p>
          <form id="completeReset"><label>Kode pemulihan<input required autofocus name="code" minlength="8" maxlength="8" autocomplete="one-time-code"></label>
          <label>Password baru<input required type="password" name="new" minlength="12" maxlength="128" autocomplete="new-password" placeholder="Minimal 12 karakter"></label>
          <button class="primary wide">Simpan password</button></form>`);
      }
      form.reset();
      return refresh();
    case 'completeReset':
      await api('complete-reset','POST',{...Object.fromEntries(new FormData($('#loginForm'))),...inputs});
      signedOut();return toast('Password berhasil diganti. Masuk dengan password baru.');
    case 'leaseForm': {
      const r=roomById(form.elements.room.value);
      const payload={tenant:inputs.tenant.trim(), start:inputs.start, grace:+inputs.grace,
        paid:+inputs.paid,version:r.version};
      if(!confirmIdentityChange(r, payload)) return;
      await api('rooms/'+r.id,'PUT',payload);
      return changed('Sewa kamar '+num(r.id)+' disimpan.');
    }
    case 'propertyForm': await api('management/property','PUT',inputs); return changed('Nama kos disimpan.');
    case 'locationForm': await api('management/locations','PUT',{first:+inputs.first,last:+inputs.last,label:inputs.label}); return changed('Lokasi kamar disimpan.');
    case 'cashFilter': {
      if (inputs.start > inputs.end) throw Error('Tanggal akhir harus sama atau setelah tanggal awal.');
      const previous=[cashStart,cashEnd];
      cashStart=inputs.start; cashEnd=inputs.end;
      try { await render(); } catch(err) {
        if (data) [cashStart,cashEnd]=previous;
        throw err;
      }
      return;
    }
    case 'cashForm': {
      form.dataset.requestId ||= crypto.randomUUID();
      await api('management/cashflow','POST',{...inputs,amount:+inputs.amount,request_id:form.dataset.requestId});
      if (inputs.day < (cashStart||data.today.slice(0,8)+'01') || inputs.day > (cashEnd||data.today)) {
        cashStart=cashEnd=inputs.day;
      }
      return changed('Transaksi dicatat.');
    }
    case 'chooseOccupant': return occupantForm(roomById(inputs.room));
    case 'occupantForm': {
      const number=+form.elements.room.value;
      const version=+form.dataset.version;
      if(!confirmIdentityChange(roomById(number), inputs)) return;
      const file=form.elements.ktp.files[0];
      let image;
      if(file){
        if(!file.size) throw Error('Foto kosong. Pilih file lain.');
        if(file.size>2097152) throw Error('Foto maksimum 2 MiB.');
        image=await new Promise((resolve,reject)=>{const reader=new FileReader();reader.onload=()=>resolve(String(reader.result).split(',')[1]);reader.onerror=()=>reject(Error('Foto gagal dibaca.'));reader.readAsDataURL(file);});
      }
      const {room,ktp,...payload}=inputs;
      await api('management/occupants/'+number,'PUT',{...payload,grace:+inputs.grace,paid:+inputs.paid,version});
      if(image){
        try {await api('management/occupants/'+number+'/ktp','PUT',{image,version:version+1});}
        catch(err){
          if (!data) throw err;
          await refresh();
          const saved = data && roomById(number);
          if(saved?.version===version+1) await occupantForm(saved);
          else dialog.close();
          throw Error('Registrasi tersimpan. Periksa ulang foto sebelum mencoba lagi. '+err.message);
        }
      }
      return changed('Registrasi penghuni disimpan.');
    }
    case 'newUserForm': await api('users','POST',inputs); return changed('Pengguna ditambahkan.');
    case 'passwordForm': await api('password','POST',inputs); signedOut(); return toast('Kata sandi diganti. Masuk kembali.');
    case 'brokerForm':
    case 'customForm': {
      const path=form.id==='brokerForm'?'mqtt':'mqtt/'+form.dataset.number;
      const rooms=affectedRooms(form.dataset.number);
      if (rooms.length && !window.confirm(impactText(rooms)+' Profil identik tidak mengubah mode. Lanjutkan?')) return;
      const saved=await api(path,'PUT',{...inputs,host:inputs.host.trim(),port:+inputs.port,
        tls:!!inputs.tls,confirm_rooms:rooms});
      if (saved.unchanged) return changed('Profil identik. Mode kamar tetap.');
      return changed('Profil disimpan. Periksa status koneksi broker.');
    }
  }
}
async function run(task) {
  if (busy) return;
  busy=true;
  document.querySelectorAll('.error').forEach(el=>el.textContent='');
  try {
    await task();
  } catch (err) {
    if (err.message.startsWith('Data kamar')) {
      dialog.close();
      await refresh().catch(()=>{});
    }
    const target = dialog.open ? $('#dialog .error') : data ? $('#brokerForm .error') : $('#loginForm .error');
    if (target) target.textContent = err.message;
    else toast(err.message);
  } finally { busy=false; }
}
document.querySelectorAll('[data-icon]').forEach(el => el.innerHTML=icon(el.dataset.icon));
async function downloadFile(link) {
  const response = await fetch(link.href, {cache:'no-store'});
  if (response.status===401) signedOut();
  if (!response.ok) {
    const problem = await response.json().catch(()=>null);
    throw Error(problem?.detail || 'Unduhan gagal. Periksa koneksi dan coba lagi.');
  }
  const blob = await response.blob();
  const file = document.createElement('a');
  const extension = blob.type==='image/png' ? '.png' : '.jpg';
  file.download = response.headers.get('Content-Disposition')?.match(/filename="([^"]+)"/)?.[1] || link.download+extension;
  file.href = URL.createObjectURL(blob);
  file.click();
  setTimeout(()=>URL.revokeObjectURL(file.href), 30000);
}
document.addEventListener('click',event => {
  const link=event.target.closest('a[download]');
  if (link) { event.preventDefault(); run(()=>downloadFile(link)); return; }
  const button=event.target.closest('[data-action]');
  if (button) { event.preventDefault(); run(()=>click(button)); }
});
document.addEventListener('submit',event => {
  event.preventDefault(); run(()=>submit(event.target));
});
document.addEventListener('input',event => {
  if (event.target.name==='host' && /^wss:\/\//i.test(event.target.value.trim())) {
    const fields=event.target.form.elements;
    fields.port.value='443';
    fields.tls.checked=true;
  }
  if (event.target.closest('#leaseForm')) preview();
  if (event.target.id==='search') {
    query=event.target.value;
    $('#roomData').innerHTML=roomsView();
  }
});
document.addEventListener('change',event => {
  if (event.target.name==='tls') {
    const port=event.target.form.elements.port;
    if (['1883','8883'].includes(port.value)) port.value=event.target.checked?'8883':'1883';
  }
  if (event.target.id==='filter') {
    filter=event.target.value;
    $('#roomData').innerHTML=roomsView();
  }
  if (event.target.id==='eventRoom') {
    eventRoom=+event.target.value;
    run(render);
  }
});
document.addEventListener('keydown',event=>{
  if (event.key==='Escape'&&!dialog.open) $('aside').classList.remove('open');
});
dialog.addEventListener('close',()=>{
  if (data) theme(data.user);
  if (!dialog.open) dialog.innerHTML='';
});
document.addEventListener('visibilitychange',()=>{
  if (!document.hidden && !data && !$('#login').hidden) loadLoginBrand();
});
setInterval(clock, 10000);
setInterval(()=>{
  if (!data || document.hidden || dialog.open || busy || !['home','rooms','schedule'].includes(page)) return;
  refresh(true).catch(err=>{ if (data) toast(err.message); });
},30000);
refresh().catch(err=>{
  const unauth=err.message==='Silakan masuk kembali.';
  if ($('#login').hidden) signedOut();
  if (!unauth) $('#loginForm .error').textContent=err.message;
});
