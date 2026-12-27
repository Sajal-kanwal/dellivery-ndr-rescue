const scenarioTabsEl = document.getElementById('scenarioTabs');
const scenarioDescEl = document.getElementById('scenarioDesc');
const customFormEl = document.getElementById('customForm');
const toggleCustomBtn = document.getElementById('toggleCustomBtn');
const launchFreshBtn = document.getElementById('launchFreshBtn');
const cBrandEl = document.getElementById('cBrand');
const cReasonEl = document.getElementById('cReason');
const cLangEl = document.getElementById('cLang');

const simAwbEl = document.getElementById('simAwb');
const simReasonEl = document.getElementById('simReason');
const simStateEl = document.getElementById('simState');
const simBrandTitleEl = document.getElementById('simBrandTitle');
const simSubTitleEl = document.getElementById('simSubTitle');
const simLangBadgeEl = document.getElementById('simLangBadge');
const simBannerEl = document.getElementById('simBanner');
const simMessagesEl = document.getElementById('simMessages');
const simChipsEl = document.getElementById('simChips');
const simFormEl = document.getElementById('simForm');
const simInputEl = document.getElementById('simInput');
const simSendBtnEl = document.getElementById('simSendBtn');
const openChatLinkEl = document.getElementById('openChatLink');
const openConsoleLinkEl = document.getElementById('openConsoleLink');

const healthPillEl = document.getElementById('healthPill');
const healthTextEl = document.getElementById('healthText');
const liveMetricsGridEl = document.getElementById('liveMetricsGrid');
const brandRowsEl = document.getElementById('brandRows');

let scenarios = [];
let activeScenarioId = null;
let activeSession = null;

function esc(val) {
  const div = document.createElement('div');
  div.textContent = val == null ? '' : String(val);
  return div.innerHTML;
}

function fmtTime(iso) {
  if (!iso) return 'now';
  try {
    return new Date(iso).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
  } catch {
    return '';
  }
}

async function checkHealth() {
  try {
    const res = await fetch('/health');
    const data = await res.json();
    if (res.ok && data.ok) {
      healthPillEl.classList.remove('down');
      healthTextEl.textContent = 'API Healthy';
      return;
    }
  } catch {}
  healthPillEl.classList.add('down');
  healthTextEl.textContent = 'API Check Failed';
}

async function loadOverview() {
  try {
    const res = await fetch('/api/overview');
    if (!res.ok) return;
    const data = await res.json();
    const m = data.live || {};
    const rescuedPct = m.rescued_rate != null ? `${Math.round(m.rescued_rate * 1000) / 10}%` : '0%';
    const costPerRescue = m.cost_breakdown_inr && m.cost_breakdown_inr.cost_per_rescue != null
      ? `₹${m.cost_breakdown_inr.cost_per_rescue}`
      : '₹0';
    const cards = [
      { val: `${m.total_ndrs ?? 0}`, lbl: 'Active / Seeded NDRs' },
      { val: `${m.contacted ?? 0}`, lbl: 'Customers Reached on WhatsApp' },
      { val: `${m.provisionally_rescued ?? 0} (${rescuedPct})`, lbl: 'Provisionally Rescued' },
      { val: `${m.needs_attention_count ?? 0}`, lbl: 'Ops Takeover Queue' },
      { val: `${m.opted_out ?? 0}`, lbl: 'STOP Opt-Outs Enforced' },
      { val: costPerRescue, lbl: 'Avg Cost / Rescue' },
    ];
    liveMetricsGridEl.innerHTML = cards.map(c => `
      <div class="live-card">
        <div class="live-val">${esc(c.val)}</div>
        <div class="live-lbl">${esc(c.lbl)}</div>
      </div>
    `).join('');

    const brands = data.brands || [];
    brandRowsEl.innerHTML = brands.map(b => `
      <tr>
        <td><strong>${esc(b.brand)}</strong></td>
        <td>${esc(b.tone)}</td>
        <td class="mono">${esc((b.languages || []).join(', '))}</td>
        <td class="mono">${esc((b.actions || []).join(', '))}</td>
      </tr>
    `).join('');
  } catch {}
}

function renderScenarioButtons() {
  scenarioTabsEl.innerHTML = scenarios.map(s => `
    <button class="scen-btn ${s.id === activeScenarioId ? 'active' : ''}" type="button" data-id="${esc(s.id)}">
      <div class="scen-title">${esc(s.title)}</div>
      <div class="scen-meta">${esc(s.brand)} &middot; ₹${esc(s.cod_amount)}</div>
    </button>
  `).join('');

  scenarioTabsEl.querySelectorAll('.scen-btn').forEach(btn => {
    btn.addEventListener('click', () => {
      const id = btn.getAttribute('data-id');
      launchDemo({ scenario_id: id });
    });
  });

  const active = scenarios.find(s => s.id === activeScenarioId);
  if (active) {
    scenarioDescEl.textContent = active.description;
  }
}

function renderMessages(messages) {
  simMessagesEl.innerHTML = (messages || []).map(m => {
    const label = m.sender === 'human' ? 'Ops Specialist · ' : '';
    return `<div class="wa-msg ${esc(m.sender)}">${esc(m.text)}<div class="wa-meta">${label}${esc(fmtTime(m.at))}</div></div>`;
  }).join('');
  simMessagesEl.scrollTop = simMessagesEl.scrollHeight;
}

function updateStateBanner(state) {
  simStateEl.textContent = state || 'OPENED';
  simStateEl.className = `state-chip ${state || ''}`;
  if (state === 'done') {
    simBannerEl.textContent = 'TMS Write-Back Succeeded & Verified (Outbox Done). Click "Inspect in Ops" to view timeline.';
    simBannerEl.classList.remove('hidden');
  } else if (state === 'opted_out') {
    simBannerEl.textContent = 'Customer opted out via STOP. All outbound messaging is permanently blocked.';
    simBannerEl.classList.remove('hidden');
  } else if (state === 'closed') {
    simBannerEl.textContent = 'Conversation closed politely without unsafe promises or TMS mutation.';
    simBannerEl.classList.remove('hidden');
  } else if (state === 'handoff') {
    simBannerEl.textContent = 'Escalated to Human Ops Queue. Open Ops Console to take over & reply.';
    simBannerEl.classList.remove('hidden');
  } else {
    simBannerEl.classList.add('hidden');
  }
}

function renderQuickChips(quickReplies) {
  simChipsEl.innerHTML = (quickReplies || []).map(q => `
    <button class="wa-chip" type="button" data-reply="${esc(q.text)}">${esc(q.label)}</button>
  `).join('');

  simChipsEl.querySelectorAll('.wa-chip').forEach(btn => {
    btn.addEventListener('click', () => {
      sendSimMessage(btn.getAttribute('data-reply'));
    });
  });
}

async function launchDemo(payload) {
  simSendBtnEl.disabled = true;
  try {
    const res = await fetch('/api/demo/launch', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload || {}),
    });
    if (!res.ok) return;
    const data = await res.json();
    activeSession = data;
    activeScenarioId = data.scenario_id;

    simAwbEl.textContent = data.awb;
    simReasonEl.textContent = data.reason_code;
    simBrandTitleEl.textContent = `${data.brand} via Dellivery`;
    simSubTitleEl.textContent = `AWB ${data.awb} · COD ₹${data.cod_amount}`;
    simLangBadgeEl.textContent = (data.language || 'auto').toUpperCase();
    openChatLinkEl.href = data.chat_url;
    openConsoleLinkEl.href = data.console_url;

    updateStateBanner(data.state);
    renderScenarioButtons();
    renderMessages(data.messages);
    renderQuickChips(data.quick_replies);
    loadOverview();
  } finally {
    simSendBtnEl.disabled = false;
  }
}

async function refreshActiveChat() {
  if (!activeSession || !activeSession.chat_token) return;
  const res = await fetch(`/api/chat/${encodeURIComponent(activeSession.chat_token)}`);
  if (!res.ok) return;
  const data = await res.json();
  simLangBadgeEl.textContent = (data.language || activeSession.language || 'auto').toUpperCase();
  updateStateBanner(data.state);
  renderMessages(data.messages);
}

async function sendSimMessage(text) {
  if (!text || !text.trim() || !activeSession || !activeSession.chat_token) return;
  simSendBtnEl.disabled = true;
  try {
    await fetch(`/api/chat/${encodeURIComponent(activeSession.chat_token)}/messages`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ text }),
    });
    await refreshActiveChat();
    loadOverview();
  } finally {
    simSendBtnEl.disabled = false;
    simInputEl.focus();
  }
}

simFormEl.addEventListener('submit', async e => {
  e.preventDefault();
  const txt = simInputEl.value;
  if (!txt.trim()) return;
  simInputEl.value = '';
  await sendSimMessage(txt);
});

toggleCustomBtn.addEventListener('click', () => {
  customFormEl.classList.toggle('hidden');
});

customFormEl.addEventListener('submit', async e => {
  e.preventDefault();
  scenarioDescEl.textContent = `Custom session running for ${cBrandEl.value} (${cReasonEl.value}, ${cLangEl.value}).`;
  await launchDemo({
    scenario_id: activeScenarioId || 'unreachable_hinglish',
    brand: cBrandEl.value,
    reason_code: cReasonEl.value,
    language: cLangEl.value,
  });
});

launchFreshBtn.addEventListener('click', () => {
  launchDemo({ scenario_id: activeScenarioId || 'unreachable_hinglish' });
});

async function init() {
  checkHealth();
  await loadOverview();
  const res = await fetch('/api/demo/scenarios');
  if (res.ok) {
    const data = await res.json();
    scenarios = data.scenarios || [];
    const brands = data.brands || [];
    cBrandEl.innerHTML = brands.map(b => `<option value="${esc(b.brand)}">${esc(b.brand)}</option>`).join('');
    if (scenarios.length) {
      activeScenarioId = scenarios[0].id;
      await launchDemo({ scenario_id: activeScenarioId });
    }
  }
}

init();
