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
      case 'worker_done': { const s = $('.w-status', W(ev.worker, ev.title)); s.textContent = ev.status; s.className = 'w-status st-' + ev.status;
        $('.w-act', W(ev.worker)).textContent = ev.error ? ('⚠ ' + ev.error) : (ev.summary || ''); break; }
      case 'memory': break;
      case 'final': renderFinal(ev, runId); break;
      case 'metrics': { const d = document.createElement('div'); d.className = 'metrics';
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

function renderFinal(ev, runId) {
  addMsg('assistant', ev.message || '');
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
        ${ev.purchase_offer && ev.purchase_offer.available ? '<button class="primary book">Book this…</button>' : ''}</div>`;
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
  if (ev.purchase_offer && ev.purchase_offer.available && ev.purchase_offer.prompt) addMsg('assistant', ev.purchase_offer.prompt);
  if (ev.error) { const d = document.createElement('div'); d.className = 'muted'; d.textContent = 'Diagnostic: ' + ev.error; chat.appendChild(d); }
  scroll();
}

function authorize(rec) {
  $('#modal-body').innerHTML = `<p><b>${esc(rec.provider)}</b><br>${esc(rec.title)}<br>${esc(rec.when)}<br>${esc(rec.details)}<br><b>${esc(rec.price)}</b></p>`;
  $('#modal').hidden = false;
  $('#modal-cancel').onclick = () => { $('#modal').hidden = true; };
  $('#modal-ok').onclick = async () => {
    $('#modal').hidden = true;
    addMsg('user', `✅ Authorized: ${rec.title} (${rec.price})`);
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

function greet() { addMsg('assistant', 'Hi, I’m Nawa. Tell me what you need: movies, padel, chalets, restaurants… أهلاً، وش تبي أسوي لك اليوم؟'); }
greet();
fetch('/api/health').then((r) => r.json()).then((h) => {
  if (!h.llm_key_configured) addMsg('assistant', '⚠ No model API key configured (ANTHROPIC_API_KEY in .env). I can’t think until it’s set.');
  else if (h.budget_sar <= h.spent_sar_estimated) addMsg('assistant', `⚠ Budget limit reached (NAWA_BUDGET_SAR=${h.budget_sar}). Raise it in .env to continue.`);
});
