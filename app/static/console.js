let selectedId = null;
let password = sessionStorage.getItem('console_pw') || '';
const replyDrafts = {};
let lastDetailSignature = '';

function headers() {
  const h = { 'Content-Type': 'application/json' };
  if (password) h['X-Console-Password'] = password;
  return h;
}

function escapeHtml(s) {
  const d = document.createElement('div');
  d.textContent = s == null ? '' : String(s);
  return d.innerHTML;
}

function pct(v) { return `${((v || 0) * 100).toFixed(1)}%`; }

async function apiFetch(url, opts = {}) {
  const res = await fetch(url, { ...opts, headers: { ...headers(), ...(opts.headers || {}) } });
  if (res.status === 401) {
    document.getElementById('authOverlay').style.display = 'grid';
    throw new Error('Unauthorized');
  }
  return res;
}

document.getElementById('loginForm').addEventListener('submit', async (e) => {
  e.preventDefault();
  const pw = document.getElementById('pwInput').value;
  const res = await fetch('/api/console/login', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ password: pw })
  });
  if (!res.ok) {
    document.getElementById('authErr').textContent = 'Invalid password';
    return;
  }
  password = pw;
  sessionStorage.setItem('console_pw', pw);
  document.getElementById('authOverlay').style.display = 'none';
  refreshAll();
});

async function loadMetrics() {
  const res = await apiFetch('/api/metrics');
  const m = await res.json();
  const brands = Object.keys(m.breakdowns?.brand || {}).sort();
  const brandSel = document.getElementById('fBrand');
  const currentBrand = brandSel.value;
  if (brands.length > 0 && brandSel.options.length <= 1) {
    brands.forEach(b => {
      const opt = document.createElement('option');
      opt.value = b; opt.textContent = b;
      brandSel.appendChild(opt);
    });
    brandSel.value = currentBrand;
  }

  const cpr = m.cost_breakdown_inr?.cost_per_rescue;
  const med = m.median_time_to_resolve_minutes;
  document.getElementById('metricsGrid').innerHTML = `
    <div class="metric-card"><div class="metric-label">Contacted</div><div class="metric-val">${pct(m.contacted_rate)}</div><div class="metric-note">${m.contacted} / ${m.total_ndrs} NDRs</div></div>
    <div class="metric-card"><div class="metric-label">Resolved</div><div class="metric-val">${pct(m.resolved_rate)}</div><div class="metric-note">${m.resolved} confirmed outcomes</div></div>
    <div class="metric-card"><div class="metric-label">Provisionally Rescued</div><div class="metric-val">${pct(m.rescued_rate)}</div><div class="metric-note">${m.provisionally_rescued} saved (awaiting delivery)</div></div>
    <div class="metric-card"><div class="metric-label">Median Resolve Time</div><div class="metric-val">${med == null ? '—' : med + 'm'}</div><div class="metric-note">From failed attempt</div></div>
    <div class="metric-card"><div class="metric-label">Cost / Rescue</div><div class="metric-val">${cpr == null ? '—' : '₹' + cpr}</div><div class="metric-note">Total ₹${m.cost_breakdown_inr?.total ?? 0}</div></div>
    <div class="metric-card"><div class="metric-label">Needs Attention</div><div class="metric-val" style="color:${m.needs_attention_count ? '#dc2626' : '#0f172a'}">${m.needs_attention_count}</div><div class="metric-note">RTO ${m.rto_confirmed} · Opt-out ${m.opted_out}</div></div>
  `;
}

async function loadList() {
  const p = new URLSearchParams();
  const search = document.getElementById('fSearch').value.trim();
  const brand = document.getElementById('fBrand').value;
  const reason = document.getElementById('fReason').value;
  const state = document.getElementById('fState').value;
  const attn = document.getElementById('fAttn').checked;
  if (search) p.set('search', search);
  if (brand) p.set('brand', brand);
  if (reason) p.set('reason', reason);
  if (state) p.set('state', state);
  if (attn) p.set('needs_attention', 'true');

  const res = await apiFetch('/api/conversations?' + p.toString());
  const data = await res.json();
  document.getElementById('convRows').innerHTML = data.items.map(c => `
    <tr class="row ${c.id === selectedId ? 'active' : ''}" onclick="selectConv('${c.id}')">
      <td>${c.needs_attention ? '<span class="attn-dot"></span>' : ''}${escapeHtml(c.awb)}</td>
      <td>${escapeHtml(c.brand)}</td>
      <td>${escapeHtml(c.reason_code)}</td>
      <td>${escapeHtml(c.language)}</td>
      <td><span class="pill ${escapeHtml(c.state)}">${escapeHtml(c.state)}</span></td>
      <td>${c.age_minutes}m</td>
    </tr>
  `).join('') || `<tr><td colspan="6" style="color:#64748b">No conversations match filters.</td></tr>`;
}

async function selectConv(id) {
  const inp = document.getElementById('humanReplyInput');
  if (selectedId && inp) replyDrafts[selectedId] = inp.value;
  selectedId = id;
  lastDetailSignature = '';
  await loadDetail(true);
  await loadList();
}

async function loadDetail(force = false) {
  if (!selectedId) return;
  const res = await apiFetch(`/api/conversations/${encodeURIComponent(selectedId)}`);
  const d = await res.json();
  const c = d.conversation;
  const s = d.shipment;
  const isHuman = c.state === 'human';
  const sig = `${c.id}|${c.state}|${d.messages.length}|${d.timeline.length}|${d.outbox.map(o => o.status + o.attempts).join(',')}`;
  if (!force && sig === lastDetailSignature) return;
  const activeInp = document.getElementById('humanReplyInput');
  const hadFocus = activeInp && document.activeElement === activeInp;
  if (activeInp) replyDrafts[c.id] = activeInp.value;
  lastDetailSignature = sig;

  document.getElementById('detailPanel').innerHTML = `
    <div class="detail-body">
      <div class="detail-header">
        <div>
          <div style="font-size:16px;font-weight:700">${escapeHtml(c.awb)} · ${escapeHtml(s.brand)}</div>
          <div style="font-size:12px;color:#64748b">${escapeHtml(s.reason_code)} · ${escapeHtml(s.masked_phone)} · ${escapeHtml(s.city || '')} · COD ₹${s.cod_amount}</div>
        </div>
        <div style="display:flex;gap:6px;flex-wrap:wrap">
          <a class="btn" href="${escapeHtml(c.chat_url)}" target="_blank">Open Chat</a>
          ${isHuman
            ? `<button class="btn warn" onclick="releaseConv('${c.id}')">Release to Agent</button>`
            : `<button class="btn primary" onclick="takeoverConv('${c.id}')">Human Takeover</button>`}
        </div>
      </div>

      <div class="chat-box">
        ${d.messages.map(m => `
          <div class="bubble ${escapeHtml(m.sender)}">
            <div style="font-size:10px;color:#64748b;font-weight:600">${escapeHtml(m.sender.toUpperCase())}</div>
            <div>${escapeHtml(m.text)}</div>
            ${m.warning ? `<div class="warning-tag">⚠ ${escapeHtml(m.warning)}</div>` : ''}
          </div>
        `).join('')}
      </div>

      <form class="reply-form" onsubmit="sendHumanReply(event, '${c.id}')">
        <input id="humanReplyInput" type="text" placeholder="Type human ops reply (agent stays silent once taken over)..." />
        <button type="submit" class="btn primary">Send Reply</button>
      </form>

      <div>
        <div style="font-size:12px;font-weight:700;margin-bottom:6px">Outbox Writes (${d.outbox.length})</div>
        <div style="font-size:12px;color:#475569">
          ${d.outbox.map(o => `<div>• <b>${escapeHtml(o.action)}</b> [${escapeHtml(o.status)}] attempts=${o.attempts} key=${escapeHtml(o.idempotency_key.slice(0,12))}</div>`).join('') || 'None yet'}
        </div>
      </div>

      <div>
        <div style="font-size:12px;font-weight:700;margin-bottom:6px">Masked Timeline</div>
        <div class="timeline">
          ${d.timeline.map(t => `<div class="tl-item"><b>${escapeHtml(t.type)}</b> — ${escapeHtml(t.detail)} <span style="color:#94a3b8">(${new Date(t.at).toLocaleTimeString()})</span></div>`).join('')}
        </div>
      </div>
    </div>
  `;
  const newInp = document.getElementById('humanReplyInput');
  if (newInp) {
    newInp.value = replyDrafts[c.id] || '';
    newInp.oninput = () => { replyDrafts[c.id] = newInp.value; };
    if (hadFocus) newInp.focus();
  }
}

async function takeoverConv(id) {
  await apiFetch(`/api/conversations/${id}/takeover`, { method: 'POST', body: JSON.stringify({ owner: 'ops' }) });
  await refreshAll();
}

async function releaseConv(id) {
  await apiFetch(`/api/conversations/${id}/release`, { method: 'POST' });
  await refreshAll();
}

async function sendHumanReply(e, id) {
  e.preventDefault();
  const inp = document.getElementById('humanReplyInput');
  const text = inp.value.trim();
  if (!text) return;
  inp.value = '';
  replyDrafts[id] = '';
  await apiFetch(`/api/conversations/${id}/reply`, {
    method: 'POST',
    body: JSON.stringify({ text, owner: 'ops' })
  });
  await refreshAll();
}

async function refreshAll() {
  try {
    await Promise.all([loadMetrics(), loadList(), loadDetail()]);
  } catch (e) {
    // Handled by auth overlay if 401
  }
}

refreshAll();
setInterval(refreshAll, 3000);
