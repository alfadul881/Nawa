// Generic seat-map reader. Finds a grid of similar small clickable cells (seats), groups them into rows,
// reads row labels, maps each seat's visual signature to the page legend (Available/Occupied/...),
// and finds blocks of N adjacent available seats. No site-specific selectors.
(args) => {
  const need = Math.max(1, args.need || 1);
  const clean = (t) => (t || '').replace(/\s+/g, ' ').trim();
  const LEG = [
    [/^(available|free|open|متاح|متاحة|متوفر)$/i, 'available'],
    [/^(selected|your seats?|chosen|مختار|محدد|اختيارك)$/i, 'selected'],
    [/^(occupied|sold|sold out|booked|reserved|taken|unavailable|blocked|house seats?|محجوز|محجوزة|مباع|غير متاح|مشغول)$/i, 'unavailable'],
    [/^(wheelchair|accessible|companion|ذوي الاحتياجات)$/i, 'accessible'],
  ];
  const vis = (el) => {
    const r = el.getBoundingClientRect();
    if (r.width < 6 || r.height < 6) return null;
    const s = getComputedStyle(el);
    if (s.visibility === 'hidden' || s.display === 'none' || parseFloat(s.opacity) === 0) return null;
    return r;
  };
  const rgb = (c) => { const m = (c || '').match(/[\d.]+/g); return m ? m.map(Number) : null; };
  const isClear = (c) => !c || /transparent/.test(c) || (rgb(c) && rgb(c).length === 4 && rgb(c)[3] === 0);
  const sigOf = (el) => {
    const s = getComputedStyle(el);
    let bg = s.backgroundColor;
    if (['circle', 'rect', 'path', 'use', 'g', 'polygon'].includes(el.tagName.toLowerCase()) && s.fill && s.fill !== 'none') bg = s.fill;
    if (isClear(bg)) { // look one level inside (icon seats)
      const inner = el.querySelector && el.querySelector('div,span,svg,i,img');
      if (inner) { const si = getComputedStyle(inner); if (!isClear(si.backgroundColor)) bg = si.backgroundColor; else if (si.fill && si.fill !== 'none' && !isClear(si.fill)) bg = si.fill; }
    }
    return { bg: isClear(bg) ? 'clear' : bg, border: s.borderTopWidth !== '0px' ? s.borderTopColor : 'none', op: s.opacity, cur: s.cursor };
  };
  const key = (g) => `${g.bg}|${g.border}|${g.op}`;

  // 1) candidate cells: small, roughly square, short or empty text
  const cand = [];
  for (const el of document.querySelectorAll('td,div,span,button,li,a,circle,rect,path,use,g,svg,i')) {
    const r = vis(el);
    if (!r || r.width > 70 || r.height > 70 || r.width / r.height > 2.2 || r.height / r.width > 2.2) continue;
    const t = clean(el.textContent);
    if (t.length > 4 || /^[A-Z\u0621-\u064A]{1,2}$/.test(t)) continue; // row labels are not seats
    cand.push({ el, r, t });
  }
  // dominant size bucket
  const buckets = {};
  for (const c of cand) { const k = Math.round(c.r.width / 4) + 'x' + Math.round(c.r.height / 4); (buckets[k] = buckets[k] || []).push(c); }
  let seats = Object.values(buckets).sort((a, b) => b.length - a.length)[0] || [];
  // drop nested duplicates (same rect)
  const seen = new Set();
  seats = seats.filter((c) => { const k = Math.round(c.r.left) + ',' + Math.round(c.r.top); if (seen.has(k)) return false; seen.add(k); return true; });
  if (seats.length < 8) return { found: false, reason: 'no seat grid detected on this page (try look)' };
  const seatSet = new Set(seats.map((c) => c.el));
  // Seats without visible text: take the label from data-seat / aria-label / title (e.g. "F7", "Row F Seat 7").
  for (const c of seats) {
    if (c.t) continue;
    const ds = c.el.dataset || {};
    const raw = clean(ds.seat || ds.seatId || ds.seatName || ds.label || c.el.getAttribute('aria-label') || c.el.getAttribute('title') || '');
    const m = raw.match(/\b([A-Z\u0621-\u064A]{1,2})\s?-?(\d{1,3})\b/i) || raw.match(/row\s*([A-Z\u0621-\u064A]{1,2})\D+?(\d{1,3})/i);
    if (m) { c.attrRow = m[1].toUpperCase(); c.t = m[2]; }
    else { const n = raw.match(/^\d{1,3}$/); if (n) c.t = n[0]; }
  }

  // 2) legend: keyword text + nearest small swatch
  const legend = [];
  for (const el of document.querySelectorAll('div,span,li,p,label,small,td')) {
    const own = clean(Array.from(el.childNodes).filter((n) => n.nodeType === 3).map((n) => n.textContent).join(' ')) || (el.children.length === 0 ? clean(el.textContent) : '');
    if (!own || own.length > 25) continue;
    const hit = LEG.find(([re]) => re.test(own));
    if (!hit) continue;
    let sw = null;
    const pool = [...el.children, el.previousElementSibling, el.parentElement && el.parentElement.firstElementChild].filter(Boolean);
    for (const p of pool) { const r = vis(p) || (p.getBoundingClientRect().width >= 6 ? p.getBoundingClientRect() : null); if (p !== el && r && r.width <= 40 && r.height <= 40 && !clean(p.textContent)) { sw = p; break; } }
    if (!sw || seatSet.has(sw)) continue;
    legend.push({ label: own, meaning: hit[1], sig: sigOf(sw) });
  }
  const dist = (a, b) => {
    if (a === 'clear' || b === 'clear') return a === b ? 0 : 999;
    const x = rgb(a), y = rgb(b); if (!x || !y) return 999;
    return Math.hypot(x[0] - y[0], x[1] - y[1], x[2] - y[2]);
  };
  const sigMeaning = {};
  const sigs = {};
  for (const c of seats) { c.sig = sigOf(c.el); c.k = key(c.sig); sigs[c.k] = (sigs[c.k] || 0) + 1; }
  for (const k of Object.keys(sigs)) {
    const g = seats.find((c) => c.k === k).sig;
    let best = null, bd = 1e9;
    for (const L of legend) { const d = dist(g.bg, L.sig.bg); if (d < bd) { bd = d; best = L; } }
    sigMeaning[k] = best && bd < 120 ? best.meaning : 'unknown';
    if (g.cur !== 'pointer' && sigMeaning[k] === 'available') sigMeaning[k] = 'unknown';
  }
  // class/aria hints override when present
  for (const c of seats) {
    const cls = (typeof c.el.className === 'string' ? c.el.className : (c.el.className && c.el.className.baseVal) || '') + ' ' + (c.el.getAttribute('aria-label') || '') + ' ' + (c.el.getAttribute('title') || '');
    c.state = /\b(sold|occupied|booked|reserved|taken|unavailable|disabled)\b/i.test(cls.replace(/hover:\S+/g, '')) || c.el.getAttribute('aria-disabled') === 'true' ? 'unavailable'
      : /\b(selected|chosen)\b/i.test(cls.replace(/hover:\S+/g, '')) || c.el.getAttribute('aria-pressed') === 'true' ? 'selected'
      : sigMeaning[c.k];
  }

  // Spacer cells: when seats carry numbers, empty cells of unknown state are layout gaps, not seats.
  const withText = seats.filter((c) => c.t).length;
  if (withText >= seats.length * 0.6) seats = seats.filter((c) => c.t || c.state !== 'unknown');

  // 3) rows by y, row labels from short letter texts on the same line outside the seats
  seats.sort((a, b) => a.r.top - b.r.top);
  const rows = [];
  for (const c of seats) {
    const cy = c.r.top + c.r.height / 2;
    let row = rows.find((R) => Math.abs(R.cy - cy) < c.r.height * 0.5);
    if (!row) { row = { cy, seats: [] }; rows.push(row); }
    row.seats.push(c);
  }
  const letters = Array.from(document.querySelectorAll('td,th,div,span,p,text')).filter((e) => e.children.length === 0 && /^[A-Zء-ي]{1,2}$/.test(clean(e.textContent)) && !seatSet.has(e) && vis(e));
  const headings = Array.from(document.querySelectorAll('td,th,div,span,p,h3,h4,h5')).filter((e) => {
    const t = clean(e.textContent); return e.children.length <= 1 && t.length >= 3 && t.length <= 40 && /[A-Za-z؀-ۿ]{3}/.test(t) && !seatSet.has(e) && vis(e);
  });
  const xs = seats.map((c) => c.r.left), xmin = Math.min(...xs), xmax = Math.max(...seats.map((c) => c.r.right));
  for (const R of rows) {
    R.seats.sort((a, b) => a.r.left - b.r.left);
    const lab = letters.find((e) => { const r = e.getBoundingClientRect(); return Math.abs(r.top + r.height / 2 - R.cy) < 10; });
    R.label = lab ? clean(lab.textContent) : '';
    if (!R.label) {
      const cnt = {}; for (const c of R.seats) if (c.attrRow) cnt[c.attrRow] = (cnt[c.attrRow] || 0) + 1;
      R.label = Object.entries(cnt).sort((x, y) => y[1] - x[1]).map((e) => e[0])[0] || '';
    }
    const above = headings.map((e) => ({ e, r: e.getBoundingClientRect() }))
      .filter((h) => h.r.bottom <= R.cy && h.r.left < xmax && h.r.right > xmin && R.cy - h.r.bottom < 400)
      .sort((a, b) => b.r.bottom - a.r.bottom)[0];
    R.zone = above ? clean(above.e.textContent) : '';
  }
  rows.sort((a, b) => a.cy - b.cy);
  for (let i = rows.length - 1; i >= 0; i--) if (rows[i].seats.every((c) => c.state === 'unknown')) rows.splice(i, 1);

  // 4) adjacency (gaps larger than 1.6x the row's median spacing break a block: aisles)
  const blocks = [];
  for (const R of rows) {
    const gaps = R.seats.slice(1).map((c, i) => c.r.left - R.seats[i].r.left).sort((a, b) => a - b);
    const med = gaps.length ? gaps[Math.floor(gaps.length / 2)] : 0;
    let run = [];
    const flush = () => { if (run.length >= need) blocks.push({ row: R.label, zone: R.zone, seats: run.map((c) => c.t || '?'), ids: run.map((c) => +c.el.getAttribute('data-nawa-id') || null), size: run.length }); run = []; };
    R.seats.forEach((c, i) => {
      const gapOk = i === 0 || (c.r.left - R.seats[i - 1].r.left) <= med * 1.6;
      if (!gapOk) flush();
      if (c.state === 'available') run.push(c); else flush();
    });
    flush();
  }
  const summary = rows.map((R) => `${R.label || '?'}${R.zone ? ' [' + R.zone + ']' : ''}: ` +
    R.seats.map((c) => `${c.t || '·'}${c.state === 'available' ? '' : c.state === 'selected' ? '*' : c.state === 'unavailable' ? 'x' : '?'}`).join(' '));
  return {
    found: true,
    legend: legend.map((L) => `${L.label}=${L.meaning} (${L.sig.bg})`),
    signatures: Object.entries(sigs).map(([k, n]) => `${sigMeaning[k]}: ${n} seats [${k}]`),
    rows: summary,
    selected: rows.flatMap((R) => R.seats.filter((c) => c.state === 'selected').map((c) => `${R.label || '?'}${c.t || '?'}`)),
    index: args.index ? Object.fromEntries(rows.flatMap((R) => R.seats.map((c) => { c.el.setAttribute('data-nawa-seat', `${R.label || '?'}${c.t || '?'}`); return c; }).map((c) => [`${R.label || '?'}${c.t || '?'}`,
      [Math.round(c.r.left + c.r.width / 2), Math.round(c.r.top + c.r.height / 2), c.state]]))) : undefined,
    blocks: blocks.slice(0, 30),
    note: 'Row listing left-to-right as displayed. x = unavailable, * = selected, ? = state unknown (check with look).',
  };
}
