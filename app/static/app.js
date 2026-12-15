// Support console: sign-in, chat, the reviewer queue and, for admins, the audit log and cost dashboard.
let thread = null;
let user = null;
let token = sessionStorage.getItem('token');
const $ = (s) => document.querySelector(s);
const chat = $('#chat'), events = $('#events'), approval = $('#approval');
const isStaff = () => user && (user.role === 'reviewer' || user.role === 'admin');

function bubble(text, cls) {
  const d = document.createElement('div');
  d.className = 'bubble ' + cls;
  d.textContent = text;
  chat.append(d);
  chat.scrollTop = chat.scrollHeight;
}

async function api(url, options = {}) {
  const headers = { 'Content-Type': 'application/json' };
  if (token) headers.Authorization = 'Bearer ' + token;
  const r = await fetch(url, { ...options, headers });
  if (r.status === 401 && url !== '/api/auth/login') { signOut(); throw Error('Your session ended. Please sign in again.'); }
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw Error(typeof j.detail === 'string' ? j.detail : 'Request failed');
  return j;
}
const post = (url, data) => api(url, { method: 'POST', body: JSON.stringify(data) });

async function refresh() {
  if (thread) {
    const rows = await api('/api/events/' + encodeURIComponent(thread));
    events.replaceChildren();
    rows.forEach((x) => {
      const d = document.createElement('div');
      d.className = 'event';
      const b = document.createElement('b');
      b.textContent = x.kind;
      const s = document.createElement('small');
      s.textContent = JSON.stringify(x.detail);
      d.append(b, s);
      events.append(d);
    });
  }
  if (isStaff()) await loadQueue();
  if (user && user.role === 'admin') { await loadAudit(); await loadUsage(); }
}

function el(tag, text, cls) {
  const d = document.createElement(tag);
  if (text !== undefined) d.textContent = text;
  if (cls) d.className = cls;
  return d;
}

async function loadQueue() {
  const rows = await api('/api/review/pending');
  const box = $('#queue');
  box.replaceChildren();
  if (!rows.length) { box.textContent = 'Nothing waiting.'; return; }
  rows.forEach((r) => {
    const d = document.createElement('div');
    d.className = 'event';
    const b = document.createElement('b');
    b.textContent = `${r.order_id} · $${r.amount} · ${r.customer || ''}`;
    const s = document.createElement('small');
    s.textContent = r.own_case ? 'Your own case: another reviewer must decide.' : `Opened by ${r.owner_email || 'unknown'}`;
    const progress = el('small', `Approvals: ${r.approvers.length} of ${r.approvals_needed}` +
      (r.approvers.length ? ` (${r.approvers.join(', ')})` : ''));
    d.append(b, s, progress);
    if (!r.own_case) {
      const reason = el('input');
      reason.placeholder = 'Reason for your decision (required)';
      reason.maxLength = 500;
      const no = el('button', 'Reject', 'secondary');
      no.onclick = () => decide(false, r.thread_id, reason.value);
      d.append(reason);
      if (r.i_approved) {
        d.append(el('small', 'You approved. A second reviewer must approve too.'));
      } else {
        const yes = el('button', 'Approve');
        yes.onclick = () => decide(true, r.thread_id, reason.value);
        d.append(yes);
      }
      d.append(no);
    }
    box.append(d);
  });
}

async function loadAudit() {
  const rows = await api('/api/admin/audit?limit=20');
  const box = $('#audit');
  box.replaceChildren();
  rows.forEach((r) => {
    const d = el('div', undefined, 'event');
    d.append(el('b', `#${r.seq} ${r.action} · ${r.outcome}`),
      el('small', `${new Date(r.at).toLocaleString()} · ${r.actor}${r.target ? ' → ' + r.target : ''}`));
    box.append(d);
  });
}

async function verifyAudit() {
  const v = await api('/api/admin/audit/verify');
  $('#auditStatus').textContent = v.ok
    ? `Chain intact: ${v.checked} entries. Latest hash ${v.head.slice(0, 12)}…`
    : `Chain broken at entry #${v.first_bad_seq}.`;
}

function render(x) {
  thread = x.thread_id;
  if (x.status === 'approval_required') {
    approval.classList.remove('hidden');
    $('#approvalText').textContent = `Order ${x.approval.order_id} · $${x.approval.amount} · ${x.approval.reason}`;
    // Decisions are made from the review queue, never on a case you opened.
    bubble(x.approval.approvals_needed > 1
      ? 'Two reviewers must approve this refund. You will see the decision here.'
      : 'A reviewer must approve this refund. You will see the decision here.', 'ai');
  } else {
    approval.classList.add('hidden');
    bubble(x.answer, 'ai');
  }
  refresh().catch((err) => bubble('Error: ' + err.message, 'ai'));
}

$('#form').addEventListener('submit', async (e) => {
  e.preventDefault();
  const input = $('#question'), q = input.value.trim();
  if (!q) return;
  input.value = '';
  bubble(q, 'user');
  try { render(await post('/api/chat', { question: q, thread_id: thread })); }
  catch (err) { bubble('Error: ' + err.message, 'ai'); }
});

async function decide(approved, caseId, reason) {
  if (!reason || reason.trim().length < 3) { alert('Please give a short reason for your decision.'); return; }
  try {
    const data = await post('/api/approve', { thread_id: caseId, approved, reason: reason.trim() });
    if (caseId === thread) render(data); else await refresh();
  } catch (err) { bubble('Error: ' + err.message, 'ai'); }
}

function newCase() {
  thread = null;
  approval.classList.add('hidden');
  chat.replaceChildren();
  events.textContent = 'Agent events will appear here.';
  bubble('Hi! Ask about an order, a refund or a policy. Try: "Where is ORD-1002?"', 'ai');
}

async function showApp() {
  user = await api('/api/auth/me');
  $('#who').textContent = `${user.email} · ${user.role}`;
  $('#session').classList.remove('hidden');
  $('#login').classList.add('hidden');
  $('#app').classList.remove('hidden');
  $('#queueBox').classList.toggle('hidden', !isStaff());
  $('#auditBox').classList.toggle('hidden', user.role !== 'admin');
  $('#usageBox').classList.toggle('hidden', user.role !== 'admin');
  newCase();
  if (isStaff()) await loadQueue();
  if (user.role === 'admin') { await loadAudit(); await loadUsage(); }
}

function signOut() {
  token = null; user = null; thread = null;
  sessionStorage.removeItem('token');
  $('#app').classList.add('hidden');
  $('#session').classList.add('hidden');
  $('#login').classList.remove('hidden');
}

$('#loginForm').addEventListener('submit', async (e) => {
  e.preventDefault();
  const err = $('#loginError');
  err.classList.add('hidden');
  try {
    const r = await post('/api/auth/login', { email: $('#email').value, password: $('#password').value });
    token = r.access_token;
    sessionStorage.setItem('token', token);
    $('#password').value = '';
    await showApp();
  } catch (ex) { err.textContent = ex.message; err.classList.remove('hidden'); }
});

$('#signout').onclick = signOut;
$('#new').onclick = newCase;
$('#verify').onclick = () => verifyAudit().catch((err) => { $('#auditStatus').textContent = err.message; });
// Cost and speed dashboard (admins only). Figures come from /api/admin/usage and /api/admin/traces.
const usd = (v) => '$' + (v >= 1 ? v.toFixed(2) : v >= 0.01 ? v.toFixed(4) : v.toFixed(6));
const num = (v) => Number(v || 0).toLocaleString();
const ms = (v) => (v >= 1000 ? (v / 1000).toFixed(2) + ' s' : Math.round(v) + ' ms');

function table(headers, rows) {
  const t = el('table');
  const h = el('tr');
  headers.forEach(([label, isNum]) => h.append(el('th', label, isNum ? 'n' : '')));
  t.append(h);
  rows.forEach((cells) => {
    const r = el('tr');
    cells.forEach((c, i) => r.append(el('td', String(c), headers[i][1] ? 'n' : '')));
    t.append(r);
  });
  return t;
}

async function loadUsage() {
  const days = $('#usageDays').value;
  const u = await api('/api/admin/usage?days=' + days);
  const t = u.totals;
  const req = u.latency_ms.request || { p50: 0, p95: 0 };
  $('#usageNote').textContent = u.estimated
    ? 'Some token counts are estimated (local mode). Costs use the price table in settings.'
    : 'Costs use the price table in settings and the token counts Bedrock returns.';
  const tiles = $('#tiles');
  tiles.replaceChildren();
  [[usd(t.cost_usd), 'Model cost'], [usd(t.cost_per_request_usd), 'Cost per request'],
   [num(t.requests), `Requests (${num(t.request_errors)} errors)`], [num(t.cases), 'Cases'],
   [num(t.input_tokens + t.output_tokens), `Tokens (${num(t.model_calls)} model calls)`],
   [ms(req.p50) + ' / ' + ms(req.p95), 'Request time p50 / p95']].forEach(([v, label]) => {
    const d = el('div', undefined, 'tile');
    d.append(el('b', v), el('span', label));
    tiles.append(d);
  });

  const byDay = $('#byDay');
  byDay.replaceChildren();
  const max = Math.max(...u.by_day.map((d) => d.cost_usd), 0);
  if (!u.by_day.length) byDay.textContent = 'No requests yet.';
  u.by_day.forEach((d) => {
    const row = el('div', undefined, 'bar');
    const bar = el('i');
    bar.style.width = (max ? (100 * d.cost_usd) / max : 0) + '%';
    const lane = el('div');
    lane.append(bar);
    row.append(el('span', d.day), lane, el('em', usd(d.cost_usd)));
    byDay.append(row);
  });

  $('#byModel').replaceChildren(table([['Model'], ['Calls', 1], ['Tokens', 1], ['Cost', 1], ['p95', 1]],
    u.by_model.map((m) => [m.model, num(m.calls), num(m.input_tokens + m.output_tokens), usd(m.cost_usd), ms(m.p95_ms)])));
  $('#byAgent').replaceChildren(table([['Agent'], ['Calls', 1], ['Tokens', 1], ['Cost', 1]],
    u.by_agent.map((a) => [a.agent, num(a.calls), num(a.tokens), usd(a.cost_usd)])));
  await loadTraces();
}

async function loadTraces() {
  const rows = await api('/api/admin/traces?limit=30');
  const box = $('#traces');
  box.replaceChildren();
  if (!rows.length) { box.textContent = 'No requests yet.'; return; }
  rows.forEach((r) => {
    const cls = 'event pick' + (r.status === 'error' ? ' err' : r.status === 'paused' ? ' paused' : '');
    const d = el('div', undefined, cls);
    d.append(el('b', `${r.name} · ${r.status}`),
      el('small', `${new Date(r.started_at).toLocaleString()} · ${ms(r.duration_ms)} · ${num(r.tokens)} tokens · ${usd(r.cost_usd)}`));
    d.onclick = () => {
      box.querySelectorAll('.picked').forEach((x) => x.classList.remove('picked'));
      d.classList.add('picked');
      showTrace(r.trace_id).catch((err) => { $('#waterfall').textContent = err.message; });
    };
    box.append(d);
  });
}

async function showTrace(id) {
  const t = await api('/api/admin/traces/' + encodeURIComponent(id));
  const box = $('#waterfall');
  box.classList.remove('hint');
  box.replaceChildren();
  const total = Math.max(...t.spans.map((s) => s.offset_ms + s.duration_ms), 1);
  const depth = {};
  t.spans.forEach((s) => { depth[s.id] = s.parent_id && depth[s.parent_id] !== undefined ? depth[s.parent_id] + 1 : 0; });
  $('#traceTitle').textContent = 'Trace' + (t.thread_id ? ` for case ${t.thread_id.slice(0, 8)}…` : '');
  t.spans.forEach((s) => {
    const row = el('div', undefined, 'span k-' + s.kind);
    const label = el('div');
    label.style.paddingLeft = depth[s.id] * 12 + 'px';
    const extra = s.model
      ? ` · ${num((s.input_tokens || 0) + (s.output_tokens || 0))} tok · ${s.cost_usd === null ? 'no price' : usd(s.cost_usd)}`
      : '';
    label.append(el('b', s.name), el('small', ` ${s.status} · ${ms(s.duration_ms)}${extra}`));
    const lane = el('div', undefined, 'lane');
    const bar = el('i');
    bar.style.left = (100 * s.offset_ms) / total + '%';
    bar.style.width = (100 * s.duration_ms) / total + '%';
    bar.title = `${s.kind}${s.agent ? ' · ' + s.agent : ''}`;
    lane.append(bar);
    row.append(label, lane);
    box.append(row);
  });
}

$('#usageRefresh').onclick = () => loadUsage().catch((err) => { $('#usageNote').textContent = err.message; });
$('#usageDays').onchange = $('#usageRefresh').onclick;
if (token) showApp().catch(signOut);
