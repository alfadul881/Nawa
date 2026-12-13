// Nawa web client: chat, live progress (SSE), browser previews, recommendation cards, authorization, memory panel.
const $ = (s, el = document) => el.querySelector(s);
const chat = $('#chat');
let cid = localStorage.getItem('nawa_cid') || newId();
const customer = localStorage.getItem('nawa_customer') || (() => { const c = Array.from(crypto.getRandomValues(new Uint8Array(12)), (b) => b.toString(16).padStart(2, '0')).join(''); localStorage.setItem('nawa_customer', c); return c; })();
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
  // One rolling card per task: a single live preview and one plain line, updated in place.
  const p = document.createElement('div');
  p.className = 'progress';
  p.innerHTML = `<div class="live"><img class="thumb" alt="Live view of Nawa's browser" hidden>
      <div class="live-info"><div class="status">Working…</div><div class="sub"><span class="clock">0s</span></div>
      <div class="row"><button class="open-live" hidden>Open browser</button></div></div></div>
    <div class="workers dev-only"></div>`;
  chat.appendChild(p); scroll(); return p;
}

// ---- live browser side panel (Stop / Take control) ----
const live = { runId: null, worker: null, title: '', status: '', canControl: false };
function liveRender() {
  const panel = $('#live');
  if (panel.hidden) return;
  $('#live-status').textContent = live.status || '';
  const img = $('#live-img');
  if (live.src) img.src = live.src;
  $('#live-control').hidden = !(live.canControl && live.runId && live.worker);
  $('#live-stop').hidden = !live.runId;
}
function openLive() { $('#live').hidden = false; liveRender(); }
$('#live-close').onclick = () => { $('#live').hidden = true; };
$('#live-stop').onclick = () => live.runId && fetch(`/api/runs/${live.runId}/stop`, { method: 'POST' });
$('#live-control').onclick = async () => {
  if (!live.runId || !live.worker) return;
  live.status = 'Handing the browser to you…'; liveRender();
  await fetch(`/api/runs/${live.runId}/control`, { method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ worker: live.worker }) });
};

async function send(text) {
  lastRequest = text;
  addMsg('user', text);
  if (window.Notification && Notification.permission === 'default') Notification.requestPermission();
  const r = await fetch('/api/chat', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ conversation_id: cid, text, customer_id: customer }) });
  if (!r.ok) { addMsg('assistant', 'Could not reach Nawa server.'); return; }
  follow((await r.json()).run_id);
}

function follow(runId, replay = false) {
  currentRun = runId;
  $('#stop').hidden = false; $('#send').hidden = true;
  const box = progressBox();
  const workers = {}, titles = {}, active = new Set();
  let shown = null, switched = 0;
  const started = Date.now();
  const clock = setInterval(() => { $('.clock', box).textContent = Math.round((Date.now() - started) / 1000) + 's'; }, 1000);
  const es = new EventSource(`/api/runs/${runId}/events`);
  live.runId = runId; live.worker = null; live.src = ''; live.status = '';
  const setStatus = (t) => { $('.status', box).textContent = t; live.status = t; liveRender(); };
  const short = (t) => String(t || '').split(/\s[–—-]\s|:/)[0].trim();
  const W = (id, title) => { // developer view: one row per source
    if (title) titles[id] = title;
    if (!workers[id]) {
      const el = document.createElement('div');
      el.className = 'worker';
      el.innerHTML = `<div><div><span class="w-title"></span><span class="w-status">running</span></div><div class="w-act"></div><ul class="findings"></ul></div>`;
      $('.w-title', el).textContent = title || id;
      $('.workers', box).appendChild(el);
      workers[id] = el;
    }
    return workers[id];
  };
  const show = (id, step) => { // stick to one source for a few seconds so the preview doesn't flicker
    if (shown !== id && shown && active.has(shown) && Date.now() - switched < 6000) return false;
    if (shown !== id) { shown = id; switched = Date.now(); }
    const src = `/api/runs/${runId}/screen/${id}?s=${step}`;
    const img = $('.thumb', box); img.src = src; img.hidden = false;
    $('.open-live', box).hidden = false;
    live.worker = id; live.src = src; liveRender();
    return true;
  };
  $('.thumb', box).onclick = openLive;
  $('.open-live', box).onclick = openLive;
  let interims = [];
  es.onmessage = (m) => {
    const ev = JSON.parse(m.data);
    switch (ev.type) {
      case 'status': setStatus(ev.text); break;
      case 'ack': addMsg('assistant', ev.text); chat.appendChild(box); break;
      case 'plan': if (ev.mode !== 'research') box.remove(); else setStatus('Checking ' + ev.tasks.map((t) => short(t)).join(', ') + '…'); break;
      case 'worker_start': W(ev.worker, ev.title); active.add(ev.worker); break;
      case 'action': $('.w-act', W(ev.worker, ev.title)).textContent = ev.text;
        if (!shown || ev.worker === shown) setStatus(`${short(titles[ev.worker])}: ${ev.text}`); break;
      case 'screen': if (show(ev.worker, ev.step) && $('.w-act', W(ev.worker)).textContent)
          setStatus(`${short(titles[ev.worker])}: ${$('.w-act', W(ev.worker)).textContent}`); break;
      case 'finding': { const li = document.createElement('li'); li.textContent = ev.finding.summary; li.dir = 'auto'; $('.findings', W(ev.worker, ev.title)).appendChild(li); break; }
      case 'worker_done': { active.delete(ev.worker); if (shown === ev.worker) switched = 0;
        const s = $('.w-status', W(ev.worker, ev.title)); s.textContent = FRIENDLY[ev.status] || ev.status; s.className = 'w-status st-' + ev.status;
        const act = $('.w-act', W(ev.worker)); act.textContent = ev.error ? ('⚠ ' + ev.error) : (ev.summary || ''); break; }
      case 'interim': interims.push(...renderFinal(ev, runId, true)); break;
      case 'authorize_request': if (!replay) setTimeout(() => authorize(ev.option), 300); break;
      case 'takeover': showTakeover(ev, runId, box); setStatus(ev.reason === 'control' ? 'You have the browser' : 'Your turn: ' + ev.what); break;
      case 'takeover_end': { const t = $('.takeover', box); if (t) t.remove(); closeSecureBrowser(); setStatus('Carrying on…'); break; }
      case 'saved': $('.w-act', W(ev.worker)).textContent = 'Saved: ' + ev.files.join(', '); break;
      case 'memory': break;
      case 'final': interims.forEach((e) => e.remove()); interims = []; renderFinal(ev, runId); notify(ev); break;
      case 'metrics': { const d = document.createElement('div'); d.className = 'metrics dev-only';
        d.textContent = `${ev.duration_s}s · est. ${ev.cost_sar_estimated.toFixed(3)} SAR · `;
        const a = document.createElement('a'); a.href = `/api/runs/${runId}/diagnostics`; a.target = '_blank'; a.textContent = 'diagnostics'; d.appendChild(a);
        chat.appendChild(d); scroll(); break; }
      case 'done': es.close(); clearInterval(clock);
        $('.status', box).textContent = 'Done · ' + Math.round(ev.t || 0) + 's'; $('.thumb', box).hidden = true;
        $('.open-live', box).hidden = true; $('.clock', box).hidden = true;
        if (live.runId === runId) { live.runId = null; live.status = 'Finished'; liveRender(); }
        finish(); break;
    }
    scroll();
  };
  es.onerror = () => { es.close(); clearInterval(clock); finish(); };
}

function notify(ev) {
  // The customer may have switched apps or locked the phone while Nawa worked: tell them the answer is ready.
  if (!document.hidden || !window.Notification || Notification.permission !== 'granted') return;
  const body = String(ev.message || '').replace(/\*\*/g, '').slice(0, 140);
  navigator.serviceWorker && navigator.serviceWorker.ready
    ? navigator.serviceWorker.ready.then((r) => r.showNotification('Nawa', { body, icon: '/static/icon-192.png', tag: 'nawa' }))
    : new Notification('Nawa', { body });
}

// Reopened app: show the conversation's runs (results that finished while the app was closed, or a run still working).
async function restore() {
  try {
    const runs = await (await fetch(`/api/conversations/${cid}/runs`)).json();
    for (const r of runs) {
      addMsg('user', r.request); lastRequest = r.request;
      await new Promise((ok) => { follow(r.run_id, true); const t = setInterval(() => { if (currentRun !== r.run_id || !r.done) { clearInterval(t); ok(); } }, 150); });
    }
    return runs.length;
  } catch (e) { return 0; }
}

function finish() { currentRun = null; $('#stop').hidden = true; $('#send').hidden = false; }

function showTakeover(ev, runId, box) {
  // Secure takeover: the customer acts in the Nawa browser window. Nawa is paused: no screenshots, no AI.
  const t = document.createElement('div'); t.className = 'takeover'; t.dir = 'auto';
  t.innerHTML = `<b>Your turn: ${esc(ev.what)}</b>${ev.site ? ' on ' + esc(ev.site) : ''}${ev.amount ? ' · amount shown: <b>' + esc(ev.amount) + '</b>' : ''}
    <div>${esc(ev.instructions || '')}</div>
    <div class="muted">Use the secure browser that opens here. Nawa is paused and sees nothing until you press Done.
    Never type card details or codes into this chat.</div>
    <div class="row"><button class="t-open">Open secure browser</button></div>
    <div class="row"><button class="primary t-done">${ev.reason === 'control' ? 'Give it back to Nawa' : 'Done'}</button>${ev.reason === 'control' ? '' : '<button class="t-cancel">I didn\'t finish</button>'}</div>`;
  const send = (done) => fetch(`/api/runs/${runId}/resume`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ done }) });
  $('.t-done', t).onclick = () => send(true);
  const c = $('.t-cancel', t); if (c) c.onclick = () => send(false);
  $('.t-open', t).onclick = () => openSecureBrowser(runId, ev);
  if (live.remote !== false) setTimeout(() => openSecureBrowser(runId, ev), 200);
  box.querySelectorAll('.thumb').forEach((i) => { i.hidden = true; });
  box.appendChild(t);
}

// ---- secure in-app browser (customer takeover without installing anything) ----
let rb = null;
function openSecureBrowser(runId, ev) {
  if (rb && rb.runId === runId) { $('#rb').hidden = false; return; }
  if (rb) rb.ws.close();
  const proto = location.protocol === 'https:' ? 'wss' : 'ws';
  const ws = new WebSocket(`${proto}://${location.host}/api/runs/${runId}/remote`);
  rb = { runId, ws };
  const box = $('#rb'), img = $('#rb-img'), kb = $('#rb-kb');
  $('#rb-what').textContent = ev.what || 'Your turn';
  $('#rb-url').textContent = '';
  box.hidden = false;
  ws.onmessage = (m) => {
    const d = JSON.parse(m.data);
    if (d.t === 'frame') { img.src = 'data:image/jpeg;base64,' + d.img; $('#rb-url').textContent = d.url || ''; }
    if (d.t === 'end') closeSecureBrowser();
  };
  ws.onclose = () => { if (rb && rb.ws === ws) closeSecureBrowser(); };
  const pos = (e) => { const r = img.getBoundingClientRect(); return { x: (e.clientX - r.left) / r.width, y: (e.clientY - r.top) / r.height }; };
  const sendJ = (o) => ws.readyState === 1 && ws.send(JSON.stringify(o));
  img.onmousedown = (e) => { e.preventDefault(); sendJ({ t: 'mouse', type: 'mousePressed', ...pos(e) }); };
  img.onmouseup = (e) => { e.preventDefault(); sendJ({ t: 'mouse', type: 'mouseReleased', ...pos(e) }); kb.focus({ preventScroll: true }); };
  img.onwheel = (e) => { e.preventDefault(); sendJ({ t: 'wheel', ...pos(e), dx: e.deltaX, dy: e.deltaY }); };
  kb.oninput = () => { if (kb.value) { sendJ({ t: 'text', text: kb.value }); kb.value = ''; } };
  kb.onkeydown = (e) => { if (['Enter', 'Backspace', 'Tab', 'Escape', 'ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown', 'Delete'].includes(e.key)) { e.preventDefault(); sendJ({ t: 'key', key: e.key }); } };
  $('#rb-keyboard').onclick = () => kb.focus();
  $('#rb-done').onclick = () => fetch(`/api/runs/${runId}/resume`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ done: true }) });
  $('#rb-hide').onclick = () => { box.hidden = true; };
}
// ---- guided browsing: sites that refuse automated browsers; the customer taps, Nawa guides ----
async function startGuided(g) {
  addMsg('assistant', isAr(lastRequest) ? `أفتح لك ${g.provider} هنا. أنت تضغط وأنا أوجهك خطوة بخطوة.` : `Opening ${g.provider} here. You tap, I'll guide you step by step.`);
  const r = await fetch('/api/guided/start', { method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ url: g.url, provider: g.provider, goal: lastRequest, conversation_id: cid, customer_id: customer }) });
  if (!r.ok) { addMsg('assistant', 'I couldn’t open it right now.'); return; }
  const { guided_id } = await r.json();
  if (rb) rb.ws.close();
  const proto = location.protocol === 'https:' ? 'wss' : 'ws';
  const ws = new WebSocket(`${proto}://${location.host}/api/guided/${guided_id}/stream`);
  rb = { runId: 'g-' + guided_id, ws };
  const box = $('#rb'), img = $('#rb-img'), kb = $('#rb-kb');
  $('#rb-what').textContent = g.provider + ' · you tap, Nawa guides';
  $('#rb-guide').hidden = false; $('#rb-ask').hidden = false; $('#rb-back').hidden = false;
  $('#rb-say').textContent = isAr(lastRequest) ? 'لحظة، أشوف الصفحة…' : 'One moment, looking at the page…';
  $('#rb-done').textContent = 'Close';
  box.hidden = false;
  let lastGuide = 0, guiding = false;
  const ask = async () => {
    if (guiding) return; guiding = true; lastGuide = Date.now();
    try { const a = await (await fetch(`/api/guided/${guided_id}/guide`, { method: 'POST' })).json();
      if (a.say) $('#rb-say').textContent = a.say;
      if (a.saved) addMsg('assistant', (isAr(lastRequest) ? 'حفظت صفحة التأكيد: ' : 'Saved the confirmation page: ') + a.saved);
    } catch (e) {} finally { guiding = false; }
  };
  setTimeout(ask, 5000);
  ws.onmessage = (m) => {
    const d = JSON.parse(m.data);
    if (d.t === 'frame') { img.src = 'data:image/jpeg;base64,' + d.img; $('#rb-url').textContent = d.url || ''; }
    if (d.t === 'nav' && Date.now() - lastGuide > 6000) setTimeout(ask, 3000);
  };
  const pos = (e) => { const b = img.getBoundingClientRect(); return { x: (e.clientX - b.left) / b.width, y: (e.clientY - b.top) / b.height }; };
  const sendJ = (o) => ws.readyState === 1 && ws.send(JSON.stringify(o));
  img.onmousedown = (e) => { e.preventDefault(); sendJ({ t: 'mouse', type: 'mousePressed', ...pos(e) }); };
  img.onmouseup = (e) => { e.preventDefault(); sendJ({ t: 'mouse', type: 'mouseReleased', ...pos(e) }); kb.focus({ preventScroll: true }); };
  img.onwheel = (e) => { e.preventDefault(); sendJ({ t: 'wheel', ...pos(e), dx: e.deltaX, dy: e.deltaY }); };
  kb.oninput = () => { if (kb.value) { sendJ({ t: 'text', text: kb.value }); kb.value = ''; } };
  kb.onkeydown = (e) => { if (['Enter', 'Backspace', 'Tab', 'Escape', 'ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown', 'Delete'].includes(e.key)) { e.preventDefault(); sendJ({ t: 'key', key: e.key }); } };
  $('#rb-keyboard').onclick = () => kb.focus();
  $('#rb-ask').onclick = ask;
  $('#rb-back').onclick = () => sendJ({ t: 'back' });
  $('#rb-hide').onclick = () => { box.hidden = true; };
  $('#rb-done').onclick = () => { fetch(`/api/guided/${guided_id}/close`, { method: 'POST' }); closeSecureBrowser(); };
}

function closeSecureBrowser() { if (rb) { try { rb.ws.close(); } catch (e) {} } rb = null; $('#rb').hidden = true; $('#rb-img').removeAttribute('src');
  $('#rb-guide').hidden = true; $('#rb-ask').hidden = true; $('#rb-back').hidden = true; $('#rb-done').textContent = 'Done'; }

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
  // Returns the elements it added (an interim answer is replaced by the final one).
  const added = [];
  const m = addMsg('assistant', ev.message || ''); added.push(m);
  if (interim) m.classList.add('interim');
  if (ev.booking) renderBooking(ev.booking, runId);
  const recs = ev.recommendations || [];
  const canBook = (r) => !interim && ev.purchase_offer && ev.purchase_offer.available && r.verified && r.total_amount > 0;
  if (recs.length && !interim) {
    const g = document.createElement('div'); g.className = 'options';
    recs.slice(0, 3).forEach((r, i) => {
      const label = r.label || `${r.when} · ${r.price}`;
      const o = document.createElement('div'); o.className = 'option'; o.dir = isAr(label) ? 'rtl' : 'ltr';
      if (canBook(r)) {
        o.innerHTML = `<button class="${i === 0 ? 'primary ' : ''}book"></button>`;
        $('.book', o).textContent = (isAr(label) ? 'احجز: ' : 'Book ') + label;
        $('.book', o).onclick = () => authorize(r);
      } else if (r.url) {
        o.innerHTML = `<a class="btn" target="_blank" rel="noopener"></a>`;
        const a = $('a', o); a.href = r.url; a.textContent = label + ' ↗';
      } else { o.innerHTML = `<span class="muted"></span>`; $('span', o).textContent = label; }
      const d = document.createElement('details'); d.dir = 'auto';
      d.innerHTML = `<summary>details</summary><div class="meta">${esc(r.provider)} · ${esc(r.when)} · ${esc(r.price)}
        ${r.verified ? '' : ' · <span class="badge u">not confirmed on the cinema site</span>'}</div><div>${esc(r.details)}</div>
        <div class="row"><button class="copy">Copy</button><button class="share">Share</button></div>`;
      const text = `${r.title}\n${r.provider} · ${r.when}\n${r.price}\n${r.details}\n${r.url}`;
      $('.copy', d).onclick = () => navigator.clipboard.writeText(text);
      $('.share', d).onclick = () => navigator.share ? navigator.share({ title: r.title, text, url: r.url || undefined }) : navigator.clipboard.writeText(text);
      o.appendChild(d);
      g.appendChild(o);
    });
    chat.appendChild(g); added.push(g);
  }
  if (!interim && ev.guided && ev.guided.length) {
    const g = document.createElement('div'); g.className = 'options';
    ev.guided.forEach((x) => { const b = document.createElement('button'); b.className = 'book';
      b.textContent = isAr(lastRequest) ? `افتح ${x.provider} معي (أنت تضغط وأنا أوجهك)` : `Book on ${x.provider} together (you tap, I guide)`;
      b.onclick = () => startGuided(x); const o = document.createElement('div'); o.className = 'option'; o.appendChild(b); g.appendChild(o); });
    chat.appendChild(g); added.push(g);
  }
  if (!interim && ev.unknowns && ev.unknowns.length) {
    const u = document.createElement('div'); u.className = 'unknowns'; u.dir = 'auto';
    u.textContent = 'Not confirmed yet: ' + ev.unknowns.join(' · ');
    chat.appendChild(u); added.push(u);
  }
  if (!interim && ev.purchase_offer && ev.purchase_offer.available && ev.purchase_offer.prompt) added.push(addMsg('assistant', ev.purchase_offer.prompt));
  if (ev.error) { const d = document.createElement('div'); d.className = 'muted dev-only'; d.textContent = 'Diagnostic: ' + ev.error; chat.appendChild(d); }
  scroll();
  return added;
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
      body: JSON.stringify({ conversation_id: cid, option: rec, request_text: lastRequest, confirm: true, customer_id: customer }) });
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
$('#forget-logins').onclick = async () => { await fetch('/api/profile/' + customer, { method: 'DELETE' }); $('#forget-logins').textContent = 'Forgotten ✓'; };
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
restore().then((n) => { if (!n) greet(); });
if ('serviceWorker' in navigator) navigator.serviceWorker.register('/sw.js').catch(() => {});
fetch('/api/health').then((r) => r.json()).then((h) => {
  live.canControl = !!h.can_take_control; live.remote = !!h.remote_takeover;
  if (!h.llm_key_configured) addMsg('assistant', '⚠ No model API key configured (ANTHROPIC_API_KEY in .env). I can’t think until it’s set.');
  else if (h.budget_sar <= h.spent_sar_estimated) addMsg('assistant', `⚠ Budget limit reached (NAWA_BUDGET_SAR=${h.budget_sar}). Raise it in .env to continue.`);
});
