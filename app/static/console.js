let consolePw = sessionStorage.getItem('ops_pw') || '';
let selectedId = null;

const authOverlay = document.getElementById('authOverlay');
const authErr = document.getElementById('authErr');
const loginForm = document.getElementById('loginForm');
const pwInput = document.getElementById('pwInput');
const demoLoginBtn = document.getElementById('demoLoginBtn');
const seedDemoBtn = document.getElementById('seedDemoBtn');
const logoutBtn = document.getElementById('logoutBtn');

const fSearch = document.getElementById('fSearch');
const fBrand = document.getElementById('fBrand');
const fReason = document.getElementById('fReason');
const fState = document.getElementById('fState');
const fAttn = document.getElementById('fAttn');
const convRowsEl = document.getElementById('convRows');
const detailPanelEl = document.getElementById('detailPanel');
const metricsGridEl = document.getElementById('metricsGrid');

const urlParams = new URLSearchParams(window.location.search);
const initialAwbParam = urlParams.get('awb') || '';
const initialIdParam = urlParams.get('id') || '';
if (initialAwbParam) fSearch.value = initialAwbParam;
if (initialIdParam) selectedId = initialIdParam;

function esc(s) {
  const d = document.createElement('div');
  d.textContent = s == null ? '' : String(s);
  return d.innerHTML;
}

function fmtDate(iso) {
  if (!iso) return '';
  try {
    return new Date(iso).toLocaleString([], { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' });
  } catch {
    return iso;
  }
}

async function apiFetch(url, opts = {}) {
  const headers = Object.assign({}, opts.headers || {});
  if (consolePw) headers['X-Console-Password'] = consolePw;
  const res = await fetch(url, Object.assign({}, opts, { headers }));
  if (res.status === 401) {
    authOverlay.classList.remove('hidden');
    throw new Error('Unauthorized');
  }
  return res;
}

async function checkSessionInfo() {
  try {
    const res = await fetch('/api/console/session-info');
    if (!res.ok) return;
    const data = await res.json();
    if (data.using_dev_default_password) {
      demoLoginBtn.classList.remove('hidden');
    }
  } catch {}
}

async function performLogin(pw) {
  authErr.textContent = '';
  const res = await fetch('/api/console/login', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ password: pw }),
  });
  if (!res.ok) {
    authErr.textContent = 'Invalid console password';
    return false;
  }
  consolePw = pw;
  sessionStorage.setItem('ops_pw', consolePw);
  authOverlay.classList.add('hidden');
  await refreshAll();
  return true;
}

loginForm.addEventListener('submit', async e => {
  e.preventDefault();
  await performLogin(pwInput.value.trim());
});

demoLoginBtn.addEventListener('click', async () => {
  await performLogin('dellivery-ops-dev');
});

logoutBtn.addEventListener('click', () => {
  consolePw = '';
  sessionStorage.removeItem('ops_pw');
  authOverlay.classList.remove('hidden');
});

seedDemoBtn.addEventListener('click', async () => {
  seedDemoBtn.disabled = true;
  seedDemoBtn.textContent = 'Seeding...';
  try {
    await apiFetch('/api/console/demo-seed', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ reset: true }),
    });
    selectedId = null;
    await refreshAll();
  } finally {
    seedDemoBtn.disabled = false;
    seedDemoBtn.textContent = 'Reset Demo Queue';
  }
});

async function loadMetrics() {
  if (!consolePw) return;
  const res = await apiFetch('/api/metrics');
  const m = await res.json();
  const rescuedPct = m.rescued_rate != null ? `${Math.round(m.rescued_rate * 1000) / 10}%` : '0%';
  const medMin = m.median_time_to_resolve_minutes != null ? `${m.median_time_to_resolve_minutes}m` : '—';
  const cpr = m.cost_breakdown_inr && m.cost_breakdown_inr.cost_per_rescue != null
    ? `₹${m.cost_breakdown_inr.cost_per_rescue}`
    : '—';
  const cards = [
    { val: `${m.contacted} / ${m.total_ndrs}`, lbl: 'Contacted / Total NDRs' },
    { val: `${m.resolved}`, lbl: 'Resolved' },
    { val: `${m.provisionally_rescued} (${rescuedPct})`, lbl: 'Provisionally Rescued' },
    { val: medMin, lbl: 'Median Time to Resolve' },
    { val: `${m.needs_attention_count ?? 0}`, lbl: 'Needs Attention' },
    { val: `${m.opted_out ?? 0}`, lbl: 'STOP Opt-Outs' },
    { val: cpr, lbl: 'Cost / Rescue' },
  ];
  metricsGridEl.innerHTML = cards.map(c =>
    `<div class="metric"><div class="val">${esc(c.val)}</div><div class="lbl">${esc(c.lbl)}</div></div>`
  ).join('');
}

async function loadList() {
  if (!consolePw) return;
  const qs = new URLSearchParams();
  if (fSearch.value.trim()) qs.set('search', fSearch.value.trim());
  if (fBrand.value.trim()) qs.set('brand', fBrand.value.trim());
  if (fReason.value) qs.set('reason', fReason.value);
  if (fState.value) qs.set('state', fState.value);
  if (fAttn.checked) qs.set('needs_attention', 'true');

  const res = await apiFetch(`/api/conversations?${qs.toString()}`);
  const data = await res.json();
  const items = data.items || [];
  if (!selectedId && items.length) {
    selectedId = items[0].id;
  }
  convRowsEl.innerHTML = items.map(it => {
    const cls = it.id === selectedId ? 'row active' : 'row';
    const attn = it.needs_attention ? '<span class="attn-dot" title="Needs Ops Attention">&#9679;</span>' : '';
    const cityAge = `${it.city || '—'} · ${it.age_minutes ?? 0}m`;
    return `<tr class="${cls}" data-conv-id="${esc(it.id)}">
      <td><strong>${esc(it.awb)}</strong><br><small>${esc(it.brand)} &middot; ${esc(it.masked_phone)}</small></td>
      <td><small>${esc(it.reason_code)}</small></td>
      <td>${esc(it.language)}</td>
      <td><span class="pill ${esc(it.state)}">${esc(it.state)}</span>${attn}</td>
      <td><small>${esc(cityAge)}</small></td>
    </tr>`;
  }).join('') || '<tr><td colspan="5" class="empty-state">No conversations match current filters. Try clicking "Reset Demo Queue" above.</td></tr>';

  convRowsEl.querySelectorAll('tr.row').forEach(row => {
    row.addEventListener('click', () => {
      selectedId = row.getAttribute('data-conv-id');
      loadList();
      loadDetail();
    });
  });

  if (selectedId && items.some(it => it.id === selectedId)) {
    await loadDetail();
  }
}

async function loadDetail() {
  if (!selectedId || !consolePw) return;
  const res = await apiFetch(`/api/conversations/${encodeURIComponent(selectedId)}`);
  if (!res.ok) return;
  const d = await res.json();
  const c = d.conversation;
  const s = d.shipment;
  const msgs = (d.messages || []).map(m =>
    `<div class="bubble ${esc(m.sender)}">${esc(m.text)}<div class="b-meta">${esc(m.sender)} &middot; ${esc(fmtDate(m.at))}</div></div>`
  ).join('');
  const outboxHtml = (d.outbox || []).length
    ? (d.outbox || []).map(o => `<span class="pill ${esc(o.status === 'succeeded' ? 'done' : 'handoff')}">TMS Outbox: ${esc(o.action)} (${esc(o.status)})</span>`).join(' ')
    : '<span class="pill">TMS Outbox: none yet</span>';
  const tl = (d.timeline || []).map(ev =>
    `<div class="tl-item"><div><span class="kind">${esc(ev.type)}</span> &mdash; ${esc(ev.detail)}</div><div class="muted">${esc(fmtDate(ev.at))}</div></div>`
  ).join('');
  const isHuman = c.state === 'human';

  detailPanelEl.innerHTML = `
    <div class="detail-head">
      <div>
        <h3>${esc(c.awb)} (${esc(s.brand)})</h3>
        <small>${esc(s.reason_code)} &middot; COD ₹${esc(s.cod_amount)} &middot; ${esc(s.city || '')} ${esc(s.pincode || '')}</small>
      </div>
      <div style="display:flex;gap:6px;flex-wrap:wrap">
        <a class="btn btn-primary" href="${esc(c.chat_url)}" target="_blank" rel="noopener">Open Customer Chat &#8599;</a>
        ${isHuman
          ? `<button class="btn btn-outline" id="releaseBtn" type="button">Release Back to Agent</button>`
          : `<button class="btn btn-warn" id="takeoverBtn" type="button">Take Over</button>`}
      </div>
    </div>
    <div>
      <strong>State:</strong> <span class="pill ${esc(c.state)}">${esc(c.state)}</span> &nbsp;
      <strong>Outcome:</strong> ${esc(c.outcome || '—')} &nbsp;
      <strong>Lang:</strong> ${esc(c.language)} &nbsp;
      ${outboxHtml}
    </div>
    <div class="chat-box">${msgs}</div>
    ${isHuman ? `<div class="reply-row">
      <input id="humanMsg" type="text" placeholder="Reply as Dellivery Ops specialist (PII/promise warnings checked)..." />
      <button class="btn btn-primary" id="humanSendBtn" type="button">Send</button>
    </div>` : '<small style="color:var(--muted)">Click "Take Over" to pause automated agent turns and message the customer directly.</small>'}
    <div class="timeline"><strong>Masked Audit Timeline (${(d.timeline || []).length})</strong>${tl}</div>
  `;

  const takeoverBtn = document.getElementById('takeoverBtn');
  if (takeoverBtn) takeoverBtn.addEventListener('click', () => takeoverConv(c.id));

  const releaseBtn = document.getElementById('releaseBtn');
  if (releaseBtn) releaseBtn.addEventListener('click', () => releaseConv(c.id));

  const humanSendBtn = document.getElementById('humanSendBtn');
  if (humanSendBtn) humanSendBtn.addEventListener('click', () => sendHumanReply(c.id));
}

async function takeoverConv(id) {
  await apiFetch(`/api/conversations/${encodeURIComponent(id)}/takeover`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ owner: 'ops-lead' }),
  });
  await refreshAll();
}

async function releaseConv(id) {
  await apiFetch(`/api/conversations/${encodeURIComponent(id)}/release`, { method: 'POST' });
  await refreshAll();
}

async function sendHumanReply(id) {
  const inp = document.getElementById('humanMsg');
  const txt = inp ? inp.value : '';
  if (!txt.trim()) return;
  const res = await apiFetch(`/api/conversations/${encodeURIComponent(id)}/reply`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ text: txt }),
  });
  const data = await res.json();
  if (data.warning) {
    alert('Safety warning: ' + data.warning);
  }
  await refreshAll();
}

async function refreshAll() {
  if (!consolePw) return;
  await loadMetrics();
  await loadList();
}

[fSearch, fBrand, fReason, fState, fAttn].forEach(el => {
  el.addEventListener('input', loadList);
  el.addEventListener('change', loadList);
});

async function boot() {
  await checkSessionInfo();
  if (!consolePw) {
    authOverlay.classList.remove('hidden');
    return;
  }
  try {
    await refreshAll();
  } catch {}
}

boot();
setInterval(() => {
  if (consolePw) refreshAll().catch(() => {});
}, 3000);
