// Support console: sign-in, chat, approvals and the reviewer queue.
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
    d.append(b, s);
    if (!r.own_case) {
      const yes = document.createElement('button'), no = document.createElement('button');
      yes.textContent = 'Approve'; no.textContent = 'Reject'; no.className = 'secondary';
      yes.onclick = () => decide(true, r.thread_id);
      no.onclick = () => decide(false, r.thread_id);
      d.append(yes, no);
    }
    box.append(d);
  });
}

function render(x) {
  thread = x.thread_id;
  if (x.status === 'approval_required') {
    approval.classList.remove('hidden');
    $('#approvalText').textContent = `Order ${x.approval.order_id} · $${x.approval.amount} · ${x.approval.reason}`;
    // Staff never decide their own case, so the buttons stay in the queue for someone else.
    $('#approvalButtons').classList.add('hidden');
    bubble('A reviewer must approve this refund. You will see the decision here.', 'ai');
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

async function decide(approved, caseId) {
  try {
    const data = await post('/api/approve', { thread_id: caseId, approved });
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
  newCase();
  if (isStaff()) await loadQueue();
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
$('#yes').onclick = () => decide(true, thread);
$('#no').onclick = () => decide(false, thread);
if (token) showApp().catch(signOut);
