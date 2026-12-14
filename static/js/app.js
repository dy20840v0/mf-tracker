/* 厦航积分票跟踪器 - frontend */
const $ = (id) => document.getElementById(id);
const state = {
  meta: null,
  prices: [],
  tracks: [],
  settings: null,
  month: new Date().toISOString().slice(0, 7),
  selected: null,
  currentPage: 'calendar',
};

async function api(path, options = {}) {
  const opts = { headers: { 'Content-Type': 'application/json' }, ...options };
  if (opts.body && typeof opts.body !== 'string') opts.body = JSON.stringify(opts.body);
  const res = await fetch(path, opts);
  const data = await res.json().catch(() => ({}));
  if (!res.ok || data.ok === false) throw new Error(data.error || `HTTP ${res.status}`);
  return data.data !== undefined ? data.data : data;
}

/* ---------- UI state persistence (localStorage) ---------- */
const UI_STATE_KEY = 'xiamenAirTracker.uiState';

function saveUiState() {
  try {
    const origin = $('origin').value.trim().toUpperCase() || 'XMN';
    const destination = $('destination').value.trim().toUpperCase() || 'PEK';
    localStorage.setItem(UI_STATE_KEY, JSON.stringify({
      origin,
      destination,
      cabin: $('cabin').value,
      month: state.month,
      currentPage: state.currentPage,
      selected: state.selected,
      selectedKey: state.selected ? `${origin}|${destination}|${state.month}` : null,
    }));
  } catch (e) { /* localStorage may be unavailable */ }
}

function restoreUiState() {
  let saved = {};
  try { saved = JSON.parse(localStorage.getItem(UI_STATE_KEY) || '{}') || {}; } catch (e) {}
  if (saved.origin) $('origin').value = saved.origin;
  if (saved.destination) $('destination').value = saved.destination;
  if (saved.cabin) $('cabin').value = saved.cabin;
  if (saved.month) state.month = saved.month;
  state.currentPage = saved.currentPage || 'calendar';
  const key = `${$('origin').value.trim().toUpperCase()}|${$('destination').value.trim().toUpperCase()}|${state.month}`;
  state.selected = (saved.selected && saved.selectedKey === key) ? saved.selected : null;
  state.detailSilent = true; // suppress scroll/toast while restoring on load
  return saved;
}

let toastTimer;
function toast(msg) {
  const el = $('toast');
  el.textContent = msg;
  el.classList.add('show');
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => el.classList.remove('show'), 2600);
}

function fmtMiles(n) {
  if (!n && n !== 0) return '—';
  return n >= 10000 ? (n / 10000).toFixed(1).replace(/\.0$/, '') + '万' : n.toLocaleString('zh-CN');
}
function todayStr() { return new Date().toISOString().slice(0, 10); }

/* ---------- tabs ---------- */
function switchTab(name) {
  state.currentPage = name;
  saveUiState();
  document.querySelectorAll('.tab').forEach(t => t.classList.toggle('active', t.dataset.tab === name));
  document.querySelectorAll('.page').forEach(p => p.classList.toggle('active', p.id === `page-${name}`));
  if (name === 'tracks') loadTracks();
  if (name === 'alerts') loadAlerts();
  if (name === 'settings') { loadSettings(); loadLogs(); }
}

/* ---------- meta ---------- */
async function loadMeta() {
  state.meta = await api('/api/meta');
  const list = $('airportList');
  list.innerHTML = state.meta.airports
    .map(a => `<option value="${a.code}">${a.name} (${a.code})</option>`).join('');
  $('providerSelect').innerHTML = state.meta.providers
    .map(p => `<option value="${p.value}">${p.label}</option>`).join('');
  $('providerSelect').value = state.meta.provider || 'demo';
  updateProviderHint();
  updateStatus();
}

function updateStatus() {
  const s = state.meta?.scheduler;
  if (!s) return;
  $('statusText').textContent = s.running ? `自动刷新 · ${s.interval_minutes}分钟` : '调度未运行';
  $('statusPill').style.opacity = s.running ? '1' : '.55';
}

function updateProviderHint() {
  const v = $('providerSelect').value;
  const hints = {
    demo: '使用内置的确定性模拟数据，无需登录即可体验全部功能。适合先熟悉界面。',
    playwright: '通过本机浏览器采集厦航官网积分票价。需先打开登录窗口完成一次登录，并配置查询 URL。',
    custom_api: '调用您自己的接口，需提供 URL 模板与价格字段的 JSON 路径。',
    manual: '只读取您手动录入的价格，系统负责跟踪与提醒。',
  };
  $('providerHint').textContent = hints[v] || '';
  $('scraperSettings').style.display = v === 'playwright' ? 'block' : 'none';
  $('apiSettings').style.display = v === 'custom_api' ? 'block' : 'none';
}

/* ---------- calendar ---------- */
function buildCalendarShell() {
  const head = ['一', '二', '三', '四', '五', '六', '日'];
  $('calendarHead').innerHTML = head.map(h => `<div>周${h}</div>`).join('');
}

async function loadPrices() {
  const origin = $('origin').value.trim().toUpperCase() || 'XMN';
  const destination = $('destination').value.trim().toUpperCase() || 'PEK';
  const cabin = $('cabin').value;
  saveUiState();
  try {
    state.prices = await api(`/api/prices?origin=${origin}&destination=${destination}&month=${state.month}&cabin=${cabin}`);
    renderCalendar();
  } catch (e) { toast('加载价格失败：' + e.message); }
}

function priceClass(miles, all) {
  if (!miles) return 'none';
  const vals = all.filter(p => p.miles).map(p => p.miles).sort((a, b) => a - b);
  if (!vals.length) return 'mid';
  const q1 = vals[Math.floor(vals.length * 0.33)];
  const q2 = vals[Math.floor(vals.length * 0.66)];
  if (miles <= q1) return 'cheap';
  if (miles <= q2) return 'mid';
  return 'high';
}

function renderCalendar() {
  const [year, mon] = state.month.split('-').map(Number);
  const first = new Date(year, mon - 1, 1);
  const startOffset = (first.getDay() + 6) % 7; // Monday first
  const days = new Date(year, mon, 0).getDate();
  const map = {};
  state.prices.forEach(p => { map[p.flight_date] = p; });
  const trackedDates = new Set(state.tracks.filter(t => t.enabled).map(t => t.flight_date));
  const today = todayStr();

  let html = '';
  for (let i = 0; i < startOffset; i++) html += '<div class="day empty"></div>';
  for (let d = 1; d <= days; d++) {
    const ds = `${year}-${String(mon).padStart(2, '0')}-${String(d).padStart(2, '0')}`;
    const p = map[ds];
    const cls = priceClass(p?.miles, state.prices);
    const past = ds < today ? ' past' : '';
    const isToday = ds === today ? ' today' : '';
    const tracked = trackedDates.has(ds) ? ' tracked' : '';
    const priceHtml = p ? `<div class="price">${fmtMiles(p.miles)}<span style="font-size:10px"> 分</span></div>
                           <div class="tax">¥${Math.round(p.taxes || 0)} 税费</div>`
                        : `<div class="price" style="font-size:13px">—</div><div class="tax">暂无数据</div>`;
    html += `<div class="day ${cls}${past}${isToday}${tracked}" data-date="${ds}">
               <div class="dnum">${d}</div>${priceHtml}</div>`;
  }
  $('calendarGrid').innerHTML = html;
  document.querySelectorAll('.day[data-date]').forEach(el => {
    el.addEventListener('click', () => selectDay(el.dataset.date));
  });
  const times = state.prices.map(p => p.fetched_at).filter(Boolean).sort();
  $('lastUpdate').textContent = times.length ? `最近更新：${times[times.length - 1]}` : '';
}

async function selectDay(ds) {
  state.selected = ds;
  saveUiState();
  const origin = $('origin').value.toUpperCase(), destination = $('destination').value.toUpperCase();
  const cabin = $('cabin').value;
  const p = state.prices.find(x => x.flight_date === ds);
  if (!p) {
    if (!state.detailSilent) toast('该日期暂无积分票数据，可先刷新价格');
    return;
  }
  $('detailCard').style.display = 'block';
  $('detailTitle').textContent = `${origin} → ${destination} · ${ds}`;
  $('detailSub').textContent = `${p.cabin} · ${p.flight_no || '航班待定'} ${p.dep_time || ''} · 数据来源：${p.source}`;
  $('detailStats').innerHTML = `
    <div class="stat"><div class="lbl">所需积分</div><div class="val">${p.miles.toLocaleString('zh-CN')}</div></div>
    <div class="stat"><div class="lbl">税费约</div><div class="val">¥${Math.round(p.taxes || 0)}</div></div>
    <div class="stat"><div class="lbl">采集时间</div><div class="val" style="font-size:12px">${p.fetched_at || '—'}</div></div>`;
  $('targetMiles').value = '';
  const existing = state.tracks.find(t => t.origin === origin && t.destination === destination && t.flight_date === ds && t.cabin === cabin);
  $('trackHint').textContent = existing ? `已在跟踪中（目标：${existing.target_miles ? fmtMiles(existing.target_miles) : '未设置'}）` : '';
  $('addTrackBtn').textContent = existing ? '更新跟踪' : '添加跟踪';
  try {
    const history = await api(`/api/history?origin=${origin}&destination=${destination}&date=${ds}&cabin=${cabin}`);
    renderHistory(history);
  } catch (e) { $('historyChart').innerHTML = ''; }
  if (!state.detailSilent) $('detailCard').scrollIntoView({ behavior: 'smooth', block: 'nearest' });
  state.detailSilent = false;
}

function renderHistory(history) {
  const data = [...history].reverse();
  if (!data.length) { $('historyChart').innerHTML = '<div class="hint">暂无历史数据</div>'; return; }
  const w = 600, h = 150, pad = 22;
  const vals = data.map(d => d.miles);
  const min = Math.min(...vals) * 0.95, max = Math.max(...vals) * 1.05;
  const pts = vals.map((v, i) => {
    const x = pad + (i / Math.max(1, vals.length - 1)) * (w - pad * 2);
    const y = h - pad - ((v - min) / Math.max(1, max - min)) * (h - pad * 2);
    return [x, y];
  });
  const path = pts.map((p, i) => `${i ? 'L' : 'M'}${p[0].toFixed(1)},${p[1].toFixed(1)}`).join(' ');
  const area = `${path} L${pts[pts.length-1][0]},${h-pad} L${pts[0][0]},${h-pad} Z`;
  const dots = pts.map((p, i) => `<circle cx="${p[0].toFixed(1)}" cy="${p[1].toFixed(1)}" r="3" fill="#0b5cab"><title>${data[i].recorded_at} · ${data[i].miles.toLocaleString()} 分</title></circle>`).join('');
  $('historyChart').innerHTML = `<svg viewBox="0 0 ${w} ${h}" preserveAspectRatio="none">
    <defs><linearGradient id="grad" x1="0" x2="0" y1="0" y2="1">
      <stop offset="0%" stop-color="#0b5cab" stop-opacity=".22"/><stop offset="100%" stop-color="#0b5cab" stop-opacity="0"/>
    </linearGradient></defs>
    <path d="${area}" fill="url(#grad)"/><path d="${path}" fill="none" stroke="#0b5cab" stroke-width="2"/>${dots}</svg>`;
}

/* ---------- tracks ---------- */
async function loadTracks() {
  state.tracks = await api('/api/tracks');
  $('trackCount').textContent = state.tracks.length;
  renderTracks();
  if (state.currentPage === 'calendar') renderCalendar();
}

function renderTracks() {
  const tbody = $('tracksTable').querySelector('tbody');
  if (!state.tracks.length) {
    tbody.innerHTML = '<tr><td colspan="9" style="text-align:center;color:var(--muted);padding:30px">暂无跟踪，去日历中选择日期添加吧。</td></tr>';
    return;
  }
  tbody.innerHTML = state.tracks.map(t => `
    <tr>
      <td class="strong">${t.origin} → ${t.destination}</td>
      <td>${t.flight_date}</td>
      <td>${t.cabin}</td>
      <td class="strong">${t.last_miles ? fmtMiles(t.last_miles) : '—'}</td>
      <td>${t.baseline_miles ? fmtMiles(t.baseline_miles) : '—'}</td>
      <td>${t.lowest_miles ? fmtMiles(t.lowest_miles) : '—'}</td>
      <td><input type="number" value="${t.target_miles || ''}" placeholder="未设置" class="target-inline" data-id="${t.id}" style="width:100px;height:30px;padding:0 8px;border:1px solid var(--line);border-radius:6px"></td>
      <td><span class="tag ${t.enabled ? 'on' : 'off'}">${t.enabled ? '跟踪中' : '已暂停'}</span></td>
      <td class="row-actions">
        <button onclick="saveTarget(${t.id})">保存</button>
        <button onclick="toggleTrack(${t.id}, ${t.enabled})">${t.enabled ? '暂停' : '启用'}</button>
        <button class="danger" onclick="removeTrack(${t.id})">删除</button>
      </td>
    </tr>`).join('');
}

async function saveTarget(id) {
  const input = document.querySelector(`.target-inline[data-id="${id}"]`);
  const val = input.value.trim();
  await api(`/api/tracks/${id}`, { method: 'PUT', body: { target_miles: val ? Number(val) : null } });
  toast('目标价已保存');
  await loadTracks();
}
async function toggleTrack(id, enabled) {
  await api(`/api/tracks/${id}`, { method: 'PUT', body: { enabled: enabled ? 0 : 1 } });
  await loadTracks();
}
async function removeTrack(id) {
  if (!confirm('确定删除这条跟踪吗？')) return;
  await api(`/api/tracks/${id}`, { method: 'DELETE' });
  toast('已删除');
  await loadTracks();
}

async function addTrack(origin, destination, flightDate, cabin, target) {
  try {
    await api('/api/tracks', { method: 'POST', body: {
      origin, destination, flight_date: flightDate, cabin, target_miles: target || null,
    }});
    toast('已添加跟踪');
    await loadTracks();
  } catch (e) { toast('添加失败：' + e.message); }
}

/* ---------- alerts ---------- */
async function loadAlerts() {
  const alerts = await api('/api/alerts');
  const tbody = $('alertsTable').querySelector('tbody');
  if (!alerts.length) {
    tbody.innerHTML = '<tr><td colspan="8" style="text-align:center;color:var(--muted);padding:30px">暂无提醒记录</td></tr>';
    return;
  }
  tbody.innerHTML = alerts.map(a => `<tr>
    <td>${a.created_at}</td><td class="strong">${a.origin} → ${a.destination}</td>
    <td>${a.flight_date}</td><td>${fmtMiles(a.old_miles)}</td><td class="strong">${fmtMiles(a.new_miles)}</td>
    <td style="color:#16794a;font-weight:700">-${fmtMiles(a.drop_miles)}</td>
    <td>${a.channels || '—'}</td><td><span class="tag ${a.status === 'sent' ? 'ok' : 'fail'}">${a.status === 'sent' ? '已推送' : '失败'}</span></td>
  </tr>`).join('');
}

/* ---------- settings ---------- */
async function loadSettings() {
  const s = await api('/api/settings');
  state.settings = s;
  $('providerSelect').value = s.provider || 'demo';
  updateProviderHint();
  $('refreshInterval').value = s.refresh_interval_minutes || 30;
  const sc = s.scraper || {};
  $('scraperUrl').value = sc.search_url_template || '';
  $('scraperSelector').value = sc.price_selector || '';
  $('scraperHeadless').checked = !!sc.headless;
  const apiCfg = s.custom_api || {};
  $('apiUrl').value = apiCfg.url_template || '';
  $('apiPath').value = apiCfg.price_json_path || '';
  const n = s.notifiers || {};
  $('wecomEnabled').checked = !!n.wecom?.enabled;
  $('wecomWebhook').value = n.wecom?.webhook || '';
  $('dingEnabled').checked = !!n.dingtalk?.enabled;
  $('dingWebhook').value = n.dingtalk?.webhook || '';
  $('dingSecret').value = n.dingtalk?.secret || '';
  $('scEnabled').checked = !!n.serverchan?.enabled;
  $('scKey').value = n.serverchan?.sendkey || '';
  $('mailEnabled').checked = !!n.email?.enabled;
  $('mailHost').value = n.email?.smtp_host || '';
  $('mailPort').value = n.email?.smtp_port || 465;
  $('mailUser').value = n.email?.smtp_user || '';
  $('mailPass').value = n.email?.smtp_password || '';
  $('mailRecipients').value = n.email?.recipients || '';
  $('mailSsl').checked = n.email?.use_ssl !== false;
  $('webhookEnabled').checked = !!n.webhook?.enabled;
  $('webhookUrl').value = n.webhook?.url || '';
}

async function saveDataSource() {
  const payload = {
    provider: $('providerSelect').value,
    refresh_interval_minutes: Number($('refreshInterval').value) || 30,
    scraper: {
      ...(state.settings?.scraper || {}),
      search_url_template: $('scraperUrl').value.trim(),
      price_selector: $('scraperSelector').value.trim(),
      headless: $('scraperHeadless').checked,
    },
    custom_api: {
      ...(state.settings?.custom_api || {}),
      url_template: $('apiUrl').value.trim(),
      price_json_path: $('apiPath').value.trim(),
    },
  };
  await api('/api/settings', { method: 'POST', body: payload });
  state.settings = await api('/api/settings');
  state.meta = await api('/api/meta');
  updateStatus();
  toast('数据源设置已保存');
}

async function saveNotifiers() {
  const n = {
    wecom: { enabled: $('wecomEnabled').checked, webhook: $('wecomWebhook').value.trim() },
    dingtalk: { enabled: $('dingEnabled').checked, webhook: $('dingWebhook').value.trim(), secret: $('dingSecret').value.trim() },
    serverchan: { enabled: $('scEnabled').checked, sendkey: $('scKey').value.trim() },
    email: {
      enabled: $('mailEnabled').checked, smtp_host: $('mailHost').value.trim(),
      smtp_port: Number($('mailPort').value) || 465, smtp_user: $('mailUser').value.trim(),
      smtp_password: $('mailPass').value, sender: $('mailUser').value.trim(),
      recipients: $('mailRecipients').value.trim(), use_ssl: $('mailSsl').checked,
    },
    webhook: { enabled: $('webhookEnabled').checked, url: $('webhookUrl').value.trim(), method: 'POST' },
  };
  await api('/api/settings', { method: 'POST', body: { notifiers: n } });
  state.settings = await api('/api/settings');
  toast('提醒设置已保存');
}

async function testNotify() {
  try {
    const res = await api('/api/settings/test-notification', { method: 'POST', body: {} });
    const lines = Object.entries(res).map(([k, v]) => `${k}: ${v.ok ? '成功' : '失败 - ' + v.detail}`);
    toast(lines.join(' | ') || '未配置任何渠道');
    alert('测试结果：\n' + lines.join('\n'));
  } catch (e) { toast('测试失败：' + e.message); }
}

async function loadLogs() {
  const logs = await api('/api/logs');
  $('logList').innerHTML = logs.map(l => `<div class="log-item">
    <span class="t">${l.created_at}</span>
    <span class="s ${l.status}">${l.status}</span>
    <span>${l.provider}</span><span>${l.detail || ''}</span>
  </div>`).join('') || '<div class="hint">暂无日志</div>';
}

/* ---------- events ---------- */
function bindEvents() {
  document.querySelectorAll('.tab').forEach(t => t.addEventListener('click', () => switchTab(t.dataset.tab)));
  $('swapBtn').addEventListener('click', () => {
    const a = $('origin').value; $('origin').value = $('destination').value; $('destination').value = a;
    loadPrices();
  });
  $('monthPicker').value = state.month;
  $('monthPicker').addEventListener('change', e => { state.month = e.target.value; loadPrices(); });
  function shiftMonth(delta) {
    const [y, m] = state.month.split('-').map(Number);
    const d = new Date(y, m - 1 + delta, 1);
    state.month = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}`;
    $('monthPicker').value = state.month;
    loadPrices();
  }
  $('prevMonth').addEventListener('click', () => shiftMonth(-1));
  $('nextMonth').addEventListener('click', () => shiftMonth(1));
  ['origin', 'destination', 'cabin'].forEach(id => $(id).addEventListener('change', loadPrices));
  $('refreshBtn').addEventListener('click', async () => {
    const btn = $('refreshBtn');
    const box = $('refreshProgress');
    const fill = $('progressFill');
    const label = $('progressText');
    btn.disabled = true; btn.textContent = '刷新中…';
    box.hidden = false; box.classList.remove('error');
    fill.style.width = '0%';
    label.textContent = '正在启动刷新…';
    try {
      const res = await api('/api/prices/refresh', { method: 'POST', body: {
        origin: $('origin').value.toUpperCase(), destination: $('destination').value.toUpperCase(),
        cabin: $('cabin').value, month: state.month,
      }});
      const jobId = res.job_id;
      const total = res.total || 1;
      // Poll until the background job finishes.
      let last = null;
      while (true) {
        await new Promise(r => setTimeout(r, 800));
        const job = await api(`/api/refresh-status/${jobId}`);
        const pct = job.status === 'done' ? 100
          : Math.round((job.done || 0) / (job.total || total) * 100);
        fill.style.width = `${Math.min(100, pct)}%`;
        label.textContent = job.message || `${job.done}/${job.total}`;
        if (job.status !== 'running') { last = job; break; }
      }
      if (last.status === 'error') {
        box.classList.add('error');
        label.textContent = '刷新失败：' + (last.error || '未知错误');
        toast('刷新失败：' + (last.error || '未知错误'));
      } else {
        const fetched = last.result ? last.result.fetched : 0;
        label.textContent = `完成：获取 ${fetched} 个日期的价格`;
        toast(`已获取 ${fetched}/${last.result ? last.result.requested : total} 个日期的价格`);
        await loadPrices();
        await loadTracks();
        setTimeout(() => { box.hidden = true; }, 2500);
      }
    } catch (e) {
      box.classList.add('error');
      label.textContent = '刷新失败：' + e.message;
      toast('刷新失败：' + e.message);
    } finally {
      btn.disabled = false; btn.textContent = '刷新价格';
    }
  });
  $('closeDetail').addEventListener('click', () => { $('detailCard').style.display = 'none'; state.selected = null; saveUiState(); });
  $('addTrackBtn').addEventListener('click', () => {
    if (!state.selected) return;
    addTrack($('origin').value.toUpperCase(), $('destination').value.toUpperCase(),
             state.selected, $('cabin').value, $('targetMiles').value);
  });
  $('checkNowBtn').addEventListener('click', async () => {
    try {
      const res = await api('/api/check-now', { method: 'POST', body: {} });
      toast(`检查完成，触发 ${res.fired.length} 条提醒`);
      await loadTracks(); await loadAlerts();
    } catch (e) { toast('检查失败：' + e.message); }
  });
  $('addTrackManualBtn').addEventListener('click', () => {
    $('manualTrackCard').style.display = 'block';
    if (!$('mDate').value) $('mDate').value = todayStr();
  });
  $('cancelManualTrack').addEventListener('click', () => $('manualTrackCard').style.display = 'none');
  $('saveManualTrack').addEventListener('click', () => {
    addTrack($('mOrigin').value.toUpperCase(), $('mDestination').value.toUpperCase(),
             $('mDate').value, $('mCabin').value, $('mTarget').value);
    $('manualTrackCard').style.display = 'none';
  });
  $('refreshAlerts').addEventListener('click', loadAlerts);
  $('providerSelect').addEventListener('change', updateProviderHint);
  $('saveSettingsBtn').addEventListener('click', saveDataSource);
  $('saveNotifiersBtn').addEventListener('click', saveNotifiers);
  $('testNotifyBtn').addEventListener('click', testNotify);
  $('refreshLogs').addEventListener('click', loadLogs);
  $('openLoginBtn').addEventListener('click', async () => {
    try {
      const res = await api('/api/provider/open-login', { method: 'POST', body: {
        provider: 'playwright', scraper: {
          headless: false,
          search_url_template: $('scraperUrl').value.trim(),
          price_selector: $('scraperSelector').value.trim(),
        },
      }});
      toast(res.message);
    } catch (e) { toast('打开失败：' + e.message); }
  });
}

async function init() {
  buildCalendarShell();
  bindEvents();
  restoreUiState();
  $('monthPicker').value = state.month;
  $('origin').value = $('origin').value.toUpperCase();
  $('destination').value = $('destination').value.toUpperCase();
  await loadMeta();
  await Promise.all([loadTracks(), loadPrices()]);
  // restore last active tab (state.currentPage already set by restoreUiState)
  document.querySelectorAll('.tab').forEach(t => t.classList.toggle('active', t.dataset.tab === state.currentPage));
  document.querySelectorAll('.page').forEach(p => p.classList.toggle('active', p.id === `page-${state.currentPage}`));
  if (state.currentPage === 'tracks') loadTracks();
  if (state.currentPage === 'alerts') loadAlerts();
  if (state.currentPage === 'settings') { loadSettings(); loadLogs(); }
  // restore selected day detail
  if (state.selected) await selectDay(state.selected);
  state.detailSilent = false;
}

init().catch(e => toast('初始化失败：' + e.message));
