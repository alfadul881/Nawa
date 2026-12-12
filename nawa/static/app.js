// Nawa web client: chat, live progress (SSE), browser previews, recommendation cards, authorization, memory panel.
const $ = (s, el = document) => el.querySelector(s);
const chat = $('#chat');
let cid = localStorage.getItem('nawa_cid') || newId();
let currentRun = null;
let lastRequest = '';

function newId() { const id = Math.random().toString(36).slice(2, 12); localStorage.setItem('nawa_cid', id); return id; }
const isAr = (t) => /[؀-ۿ]/.test(t || '');
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
function md(s) { // minimal, safe markdown: bold, links, line breaks
  return esc(s).replace(/\*\*(.+?)\*\*/g, '<b>$1</b>').replace(/\[([^\]]+)\]\((https?:[^)\s]+)\)/g, '<a href="$2" target="_blank" rel="noopener">$1</a>');
}
function scroll() { chat.scrollTop = chat.scrollHeight; }

function addMsg(role, text) {
  const d = document.createElement('div');
  d.className = `msg ${role}`;
  d.innerHTML = `<div class="bubble" dir="${isAr(text) ? 'rtl' : 'auto'}">${md(text)}</div>`;
  chat.appendChild(d); scroll(); return d;
}

function progressBox() {
  const p = document.createElement('div');
  p.className = 'progress';
  p.innerHTML = `<div class="head"><span class="status">Working…</span><span class="clock">0s</span></div><div class="workers"></div>`;
  chat.appendChild(p); scroll(); return p;
}

async function send(text) {
  lastRequest = text;
  addMsg('user', text);
  const r = await fetch('/api/chat', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ conversation_id: cid, text }) });
  if (!r.ok) { addMsg('assistant', 'Could not reach Nawa server.'); return; }
  follow((await r.json()).run_id);
}

function follow(runId) {
  currentRun = runId;
  $('#stop').hidden = false; $('#send').hidden = true;
  const box = progressBox();
  const workers = {};
  const started = Date.now();
  const clock = setInterval(() => { $('.clock', box).textContent = Math.round((Date.now() - started) / 1000) + 's'; }, 1000);
  const es = new EventSource(`/api/runs/${runId}/events`);
  const W = (id, title) => {
    if (!workers[id]) {
      const el = document.createElement('div');
      el.className = 'worker';
      el.innerHTML = `<img alt="live browser view"><div><div><span class="w-title"></span><span class="w-status">running</span></div><div class="w-act"></div><ul class="findings"></ul></div>`;
      $('.w-title', el).textContent = title || id;
      $('img', el).onclick = (e) => zoom(e.target.src);
      $('.workers', box).appendChild(el);
      workers[id] = el;
    }
    return workers[id];
  };
  es.onmessage = (m) => {
    const ev = JSON.parse(m.data);
    switch (ev.type) {
      case 'status': $('.status', box).textContent = ev.text; break;
      case 'ack': addMsg('assistant', ev.text); chat.appendChild(box); break;
      case 'plan': if (ev.mode !== 'research') box.remove(); else $('.status', box).textContent = 'Checking ' + ev.tasks.length + ' source(s) in parallel…'; break;
      case 'worker_start': W(ev.worker, ev.title); break;
      case 'action': $('.w-act', W(ev.worker, ev.title)).textContent = ev.text; break;
      case 'screen': $('img', W(ev.worker, ev.title)).src = `/api/runs/${runId}/screen/${ev.worker}?s=${ev.step}`; break;
      case 'finding': { const li = document.createElement('li'); li.textContent = ev.finding.summary; li.dir = 'auto'; $('.findings', W(ev.worker, ev.title)).appendChild(li); break; }
      case 'worker_done': { const s = $('.w-status', W(ev.worker, ev.title)); s.textContent = FRIENDLY[ev.status] || ev.status; s.className = 'w-status st-' + ev.status;
        const act = $('.w-act', W(ev.worker)); act.textContent = '';
        const dev = document.createElement('span'); dev.className = 'dev-only'; dev.textContent = ev.error ? ('⚠ ' + ev.error) : (ev.summary || ''); act.appendChild(dev); break; }
      case 'interim': renderFinal(ev, runId, true); break;
      case 'authorize_request': setTimeout(() => authorize(ev.option), 300); break;
      case 'takeover': showTakeover(ev, runId, box); break;
      case 'takeover_end': { const t = $('.takeover', box); if (t) t.remove(); break; }
      case 'saved': $('.w-act', W(ev.worker)).textContent = 'Saved: ' + ev.files.join(', '); break;
      case 'memory': break;
      case 'final': renderFinal(ev, runId); break;
      case 'metrics': { const d = document.createElement('div'); d.className = 'metrics dev-only';
        d.textContent = `${ev.duration_s}s · est. ${ev.cost_sar_estimated.toFixed(3)} SAR · `;
        const a = document.createElement('a'); a.href = `/api/runs/${runId}/diagnostics`; a.target = '_blank'; a.textContent = 'diagnostics'; d.appendChild(a);
        chat.appendChild(d); scroll(); break; }
      case 'done': es.close(); clearInterval(clock); $('.status', box).textContent = 'Done'; finish(); break;
    }
    scroll();
  };
  es.onerror = () => { es.close(); clearInterval(clock); finish(); };
}

function finish() { currentRun = null; $('#stop').hidden = true; $('#send').hidden = false; }

function showTakeover(ev, runId, box) {
  // Secure takeover: the customer acts in the Nawa browser window. Nawa is paused: no screenshots, no AI.
  const t = document.createElement('div'); t.className = 'takeover'; t.dir = 'auto';
  t.innerHTML = `<b>Your turn: ${esc(ev.what)}</b>${ev.site ? ' on ' + esc(ev.site) : ''}${ev.amount ? ' · amount shown: <b>' + esc(ev.amount) + '</b>' : ''}
    <div>${esc(ev.instructions || '')}</div>
    <div class="muted">Use the Nawa browser window on this computer. Nawa is paused and sees nothing until you press Done.
    Never type card details or codes into this chat.</div>
    <div class="row"><button class="primary t-done">Done</button><button class="t-cancel">I didn't finish</button></div>`;
  const send = (done) => fetch(`/api/runs/${runId}/resume`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ done }) });
  $('.t-done', t).onclick = () => send(true);
  $('.t-cancel', t).onclick = () => send(false);
  box.querySelectorAll('.worker img').forEach((i) => { i.removeAttribute('src'); });
  box.appendChild(t);
}

function renderBooking(b, runId) {
  const c = document.createElement('div'); c.className = 'card booking'; c.dir = 'auto';
  const files = (b.files || []).map((f) => `<a href="/api/tickets/${encodeURIComponent(f)}" target="_blank">${esc(f)}</a>`).join(' · ');
  c.innerHTML = `<span class="badge v">confirmed by the site</span>
    <div class="t">${esc(b.film || '')} · ${esc(b.cinema || '')}</div>
    <div class="meta">${esc((b.start || '').replace('T', ' '))} · seats ${esc(b.seats || '')}</div>
    <div class="p">Reference ${esc(b.reference)} · paid ${esc(b.paid || '')}</div>
    ${files ? `<div class="meta">Tickets: ${files}</div>` : ''}
    <div class="row">${b.start ? `<a class="btn" href="/api/runs/${runId}/calendar.ics">Add to calendar</a>` : ''}
    <button class="copy">Copy</button><button class="share">Share</button>
    <a class="btn wa" target="_blank" rel="noopener">WhatsApp</a></div>`;
  const text = `🎬 ${b.film || ''}\n📍 ${b.cinema || ''}\n🕒 ${(b.start || '').replace('T', ' ')}\n💺 ${b.seats || ''}\n🎟 Ref ${b.reference}`;
  $('.copy', c).onclick = () => navigator.clipboard.writeText(text);
  $('.share', c).onclick = () => navigator.share ? navigator.share({ title: b.film || 'Movie', text }) : navigator.clipboard.writeText(text);
  $('.wa', c).href = 'https://wa.me/?text=' + encodeURIComponent(text);
  chat.appendChild(c);
}

const FRIENDLY = { success: 'done', partial: 'partly checked', blocked: 'not responding', unavailable: 'not available', failed: 'couldn’t check' };

function renderFinal(ev, runId, interim) {
  addMsg('assistant', ev.message || '');
  if (ev.booking) renderBooking(ev.booking, runId);
  const recs = ev.recommendations || [];
  if (recs.length) {
    const g = document.createElement('div'); g.className = 'cards';
    recs.forEach((r) => {
      const c = document.createElement('div'); c.className = 'card'; c.dir = isAr(r.title + r.details) ? 'rtl' : 'ltr';
      c.innerHTML = `${r.image_url ? `<img src="${esc(r.image_url)}" alt="" loading="lazy" referrerpolicy="no-referrer" onerror="this.remove()">` : ''}
        <span class="badge ${r.verified ? 'v' : 'u'}">${r.verified ? 'verified' : 'unverified'}</span>
        <div class="t">${esc(r.title)}</div><div class="meta">${esc(r.provider)} · ${esc(r.when)}</div>
        <div class="p">${esc(r.price)}</div><div>${esc(r.details)}</div><div class="meta">${esc(r.why)}</div>
        <div class="row">${r.url ? `<a class="btn" href="${esc(r.url)}" target="_blank" rel="noopener">Open</a>` : ''}
        <button class="copy">Copy</button><button class="share">Share</button>
        ${!interim && ev.purchase_offer && ev.purchase_offer.available && r.verified && r.total_amount > 0 ? '<button class="primary book">Book this…</button>' : ''}</div>`;
      const text = `${r.title}\n${r.provider} · ${r.when}\n${r.price}\n${r.details}\n${r.url}`;
      $('.copy', c).onclick = () => navigator.clipboard.writeText(text);
      $('.share', c).onclick = () => navigator.share ? navigator.share({ title: r.title, text, url: r.url || undefined }) : navigator.clipboard.writeText(text);
      const b = $('.book', c); if (b) b.onclick = () => authorize(r);
      g.appendChild(c);
    });
    chat.appendChild(g);
  }
  if (ev.unknowns && ev.unknowns.length) {
    const u = document.createElement('div'); u.className = 'unknowns'; u.dir = 'auto';
    u.innerHTML = '<b>Not verified:</b> ' + ev.unknowns.map(esc).join(' · ');
    chat.appendChild(u);
  }
  if (!interim && ev.purchase_offer && ev.purchase_offer.available && ev.purchase_offer.prompt) addMsg('assistant', ev.purchase_offer.prompt);
  if (ev.error) { const d = document.createElement('div'); d.className = 'muted dev-only'; d.textContent = 'Diagnostic: ' + ev.error; chat.appendChild(d); }
  scroll();
}

function authorize(rec) {
  $('#modal-body').innerHTML = `<p><b>${esc(rec.provider)}</b><br>${esc(rec.title)}<br>${esc(rec.when)}<br>${esc(rec.details)}<br><b>${esc(rec.price)}</b></p>
    <p>Maximum you authorize: <input id="auth-max" type="number" step="0.01" min="0" value="${esc(String(rec.total_amount))}" style="width:7em">
    <br><span class="muted">Seat-page total ${esc(String(rec.total_amount))}. Sites can add online booking fees at checkout; raise the maximum if you
    accept them. Above this amount Nawa stops before payment and asks again.</span></p>`;
  $('#modal').hidden = false;
  $('#modal-cancel').onclick = () => { $('#modal').hidden = true; };
  $('#modal-ok').onclick = async () => {
    const max = parseFloat($('#auth-max').value) || rec.total_amount;
    rec = { ...rec, total_amount: max };
    $('#modal').hidden = true;
    addMsg('user', `✅ Authorized: ${rec.title} (up to ${max})`);
    const r = await fetch('/api/authorize', { method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ conversation_id: cid, option: rec, request_text: lastRequest, confirm: true }) });
    follow((await r.json()).run_id);
  };
}

function zoom(src) { const z = document.createElement('div'); z.className = 'zoom'; z.innerHTML = `<img src="${src}">`; z.onclick = () => z.remove(); document.body.appendChild(z); }

// ---- panel ----
async function loadPanel() {
  const m = await (await fetch('/api/memory')).json();
  $('#mem-on').checked = m.enabled;
  $('#mem-list').innerHTML = m.items.map((i) => `<li dir="auto">${esc(i.key)}: <b>${esc(i.value)}</b> <span class="muted">(${esc(i.status)})</span> <a href="#" data-k="${esc(i.key)}">delete</a></li>`).join('') || '<li class="muted">Nothing remembered yet</li>';
  $('#mem-list').querySelectorAll('a[data-k]').forEach((a) => a.onclick = async (e) => { e.preventDefault(); await fetch('/api/memory/' + encodeURIComponent(a.dataset.k), { method: 'DELETE' }); loadPanel(); });
  const c = await (await fetch('/api/costs')).json();
  $('#costs').innerHTML = `<b>${c.total_sar_estimated.toFixed(3)} SAR</b> of ${c.budget_sar} SAR budget<br><span class="muted">${esc(c.note)}</span><ul>` +
    c.breakdown.map((b) => `<li>${esc(b.model)} / ${esc(b.purpose)}: ${b.calls} calls, ${b.cost_sar} SAR</li>`).join('') + '</ul>';
  const k = await (await fetch('/api/knowledge')).json();
  $('#sites').innerHTML = k.sites.map((s) => `<li>${esc(s.domain)} <span class="muted">${esc(s.category)} ✓${s.successes} ✗${s.failures}</span></li>`).join('') || '<li class="muted">None yet</li>';
  const runs = await (await fetch('/api/runs')).json();
  $('#diag').innerHTML = runs.slice(0, 15).map((r) => `<li><a href="/api/runs/${r.run_id}/diagnostics" target="_blank">${esc(r.request.slice(0, 40))}</a> <span class="muted">${esc(r.status)} ${Math.round(r.duration_s)}s ${(+r.cost_sar).toFixed(3)} SAR</span></li>`).join('');
}
$('#btn-panel').onclick = () => { const p = $('#panel'); p.hidden = !p.hidden; if (!p.hidden) loadPanel(); };
$('#mem-on').onchange = (e) => fetch('/api/memory/enabled/' + e.target.checked, { method: 'POST' });
$('#mem-form').onsubmit = async (e) => { e.preventDefault(); const key = $('#mem-key').value.trim(), value = $('#mem-val').value.trim(); if (!key) return;
  await fetch('/api/memory', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ key, value, status: 'confirmed' }) }); $('#mem-key').value = $('#mem-val').value = ''; loadPanel(); };
$('#btn-new').onclick = () => { cid = newId(); chat.innerHTML = ''; greet(); };

// ---- composer ----
const input = $('#input');
input.addEventListener('input', () => { input.style.height = 'auto'; input.style.height = Math.min(input.scrollHeight, 140) + 'px'; });
input.addEventListener('keydown', (e) => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); $('#composer').requestSubmit(); } });
$('#composer').onsubmit = (e) => { e.preventDefault(); const t = input.value.trim(); if (!t || currentRun) return; input.value = ''; input.style.height = 'auto'; send(t); };
$('#stop').onclick = () => currentRun && fetch(`/api/runs/${currentRun}/stop`, { method: 'POST' });

// Takeovers for runs this tab is not following (started elsewhere, or the tab was reloaded).
setInterval(async () => {
  try {
    const list = await (await fetch('/api/takeovers')).json();
    const shown = new Set([...document.querySelectorAll('.takeover[data-run]')].map((e) => e.dataset.run));
    document.querySelectorAll('.takeover[data-run]').forEach((e) => { if (!list.find((t) => t.run_id === e.dataset.run)) e.remove(); });
    for (const t of list) if (!shown.has(t.run_id) && t.run_id !== currentRun) {
      const holder = document.createElement('div'); chat.appendChild(holder);
      showTakeover(t, t.run_id, holder); holder.querySelector('.takeover').dataset.run = t.run_id; scroll();
    }
  } catch (e) { /* server restarting */ }
}, 3000);

function greet() {
  fetch('/api/greeting').then((r) => r.json()).then((g) => addMsg('assistant', g.text))
    .catch(() => addMsg('assistant', 'Hi, I’m Nawa. أهلاً! ايش تبغاني أسوي لك اليوم؟'));
}
// Developer details (timings, cost, diagnostics, internal errors) are hidden unless switched on.
const devOn = () => localStorage.getItem('nawaDev') === '1';
document.body.classList.toggle('dev', devOn());
$('#dev-on').checked = devOn();
$('#dev-on').onchange = (e) => { localStorage.setItem('nawaDev', e.target.checked ? '1' : '0'); document.body.classList.toggle('dev', e.target.checked); };
greet();
fetch('/api/health').then((r) => r.json()).then((h) => {
  if (!h.llm_key_configured) addMsg('assistant', '⚠ No model API key configured (ANTHROPIC_API_KEY in .env). I can’t think until it’s set.');
  else if (h.budget_sar <= h.spent_sar_estimated) addMsg('assistant', `⚠ Budget limit reached (NAWA_BUDGET_SAR=${h.budget_sar}). Raise it in .env to continue.`);
});
