// Injected into every frame. Numbers the visible interactive elements and returns a compact description.
// Values of sensitive fields (passwords, card numbers, CVV, OTP) are never read.
(args) => {
  const { startId, maxScan } = args;
  const SENSITIVE = /(pass|pwd|card|cc-|cvv|cvc|otp|one-time|pin|security.?code|iban)/i;
  const INTERACTIVE = 'a[href],button,input,select,textarea,summary,[role=button],[role=link],[role=tab],[role=option],[role=checkbox],[role=radio],[role=menuitem],[role=menuitemradio],[role=combobox],[role=switch],[role=gridcell],[role=treeitem],[onclick],[contenteditable=true],[tabindex]:not([tabindex="-1"])';
  const STATE_RE = /\b(selected|active|disabled|sold|soldout|unavailable|booked|taken|reserved|occupied|available|blocked|wheelchair|vip|premium|checked|current)\b/gi;

  const vis = (el) => {
    const r = el.getBoundingClientRect();
    if (r.width < 2 || r.height < 2) return null;
    const s = getComputedStyle(el);
    if (s.visibility === 'hidden' || s.display === 'none' || parseFloat(s.opacity) === 0) return null;
    return r;
  };
  const clean = (t) => (t || '').replace(/\s+/g, ' ').trim();
  // Ids from earlier snapshots must not survive on elements that are now hidden (single-page checkouts keep old
  // steps in the DOM): a stale duplicate id would make a click land on an invisible earlier step.
  document.querySelectorAll('[data-nawa-id]').forEach((e) => e.removeAttribute('data-nawa-id'));
  const isSensitive = (el) => {
    if (el.type === 'password') return true;
    const ac = el.getAttribute && (el.getAttribute('autocomplete') || '');
    if (/cc-|one-time-code/.test(ac)) return true;
    const sig = [el.name, el.id, el.getAttribute && el.getAttribute('placeholder'), el.getAttribute && el.getAttribute('aria-label')].join(' ');
    return el.tagName === 'INPUT' && SENSITIVE.test(sig);
  };

  const set = new Set();
  const found = [];
  for (const el of document.querySelectorAll(INTERACTIVE)) { if (!set.has(el)) { set.add(el); found.push(el); } }
  // Elements that are clickable only by script (cursor:pointer) - common for seat maps, calendars, city pickers, cards.
  // Only elements intersecting the viewport (+1 screen) are style-checked, so large pages and late portals are covered.
  let scanned = 0;
  const all = document.querySelectorAll('div,span,li,td,p,img,svg,circle,rect,path,g,use,label,h3,h4,h5,section,article');
  for (const el of all) {
    if (++scanned > maxScan) break;
    if (set.has(el) || el.closest(INTERACTIVE)) continue;
    const r = el.getBoundingClientRect();
    if (r.width < 2 || r.height < 2 || r.bottom < -innerHeight || r.top > innerHeight * 2) continue;
    let s;
    try { s = getComputedStyle(el); } catch (e) { continue; }
    if (s.cursor !== 'pointer') continue;
    const p = el.parentElement;
    if (p && getComputedStyle(p).cursor === 'pointer' && clean(p.innerText) === clean(el.innerText)) continue; // wrapper chain: keep outermost
    set.add(el); found.push(el);
  }
  // Visually hidden radios/checkboxes (custom styled): expose their visible label instead.
  for (let i = 0; i < found.length; i++) {
    const el = found[i];
    if (el.tagName === 'INPUT' && /radio|checkbox/.test(el.type) && !vis(el)) {
      const lab = el.closest('label') || (el.id && document.querySelector(`label[for="${CSS.escape(el.id)}"]`)) || el.parentElement;
      if (lab && vis(lab)) {
        lab.__nawaInput = el;
        if (!set.has(lab)) { set.add(lab); found[i] = lab; }
      }
    }
  }

  const out = [];
  let id = startId;
  for (const el of found) {
    const r = vis(el);
    if (!r) continue;
    const tag = el.tagName.toLowerCase();
    const role = el.getAttribute('role') || '';
    const sensitive = isSensitive(el);
    let label = el.getAttribute('aria-label') || '';
    if (!label && el.labels && el.labels.length) label = el.labels[0].innerText;
    if (!label) label = el.innerText || '';
    if (!label && el.querySelector) { const t = el.querySelector('title'); if (t) label = t.textContent; }
    if (!label) label = el.getAttribute('title') || el.getAttribute('alt') || el.getAttribute('placeholder') || el.getAttribute('name') || '';
    if (!label) {
      const d = el.dataset || {};
      label = Object.entries(d).filter(([k]) => !k.startsWith('nawa')).slice(0, 4).map(([k, v]) => `${k}=${v}`).join(' ');
    }
    if (!label && tag === 'img') label = (el.getAttribute('src') || '').split('/').pop();
    label = clean(label).slice(0, 120);
    const cls = (typeof el.className === 'string' ? el.className : (el.className && el.className.baseVal) || '');
    const states = new Set((cls.match(STATE_RE) || []).map((x) => x.toLowerCase()));
    if (el.disabled || el.getAttribute('aria-disabled') === 'true') states.add('disabled');
    if (el.checked || el.getAttribute('aria-checked') === 'true' || (el.__nawaInput && el.__nawaInput.checked)) states.add('checked');
    if (el.__nawaInput) states.add(el.__nawaInput.type);
    if (!clean(el.innerText || '') || ['circle', 'rect', 'path', 'g', 'use', 'svg'].includes(tag)) {
      // Colour lets the model map seats/cells to a legend (e.g. grey = taken).
      const cs = getComputedStyle(el);
      const col = tag === 'svg' || cs.fill === 'none' || !['circle', 'rect', 'path', 'g', 'use'].includes(tag) ? cs.backgroundColor : cs.fill;
      if (col && !/rgba\(0, 0, 0, 0\)|transparent/.test(col)) states.add('color=' + col.replace(/\s/g, ''));
    }
    if (el.getAttribute('aria-selected') === 'true') states.add('selected');
    if (el.getAttribute('aria-pressed') === 'true') states.add('pressed');
    if (el.getAttribute('aria-expanded') !== null) states.add('expanded=' + el.getAttribute('aria-expanded'));
    let value = '';
    if (!sensitive && (tag === 'input' || tag === 'textarea')) value = clean(el.value).slice(0, 60);
    if (tag === 'select') {
      const opts = Array.from(el.options).slice(0, 25).map((o) => clean(o.text) + (o.selected ? '*' : ''));
      value = opts.join(' | ');
    }
    el.setAttribute('data-nawa-id', String(id));
    out.push({
      id, tag, role, type: el.getAttribute('type') || '', label, value,
      href: tag === 'a' ? (el.getAttribute('href') || '').slice(0, 150) : '',
      states: Array.from(states), sensitive,
      x: Math.round(r.left + r.width / 2), y: Math.round(r.top + r.height / 2), w: Math.round(r.width), h: Math.round(r.height),
      inView: r.bottom > 0 && r.right > 0 && r.top < innerHeight && r.left < innerWidth,
    });
    id++;
  }

  const body = document.body;
  const text = body ? clean(body.innerText).slice(0, 60000) : '';
  const busy = !!document.querySelector('[aria-busy=true]') ||
    Array.from(document.querySelectorAll('[class*=spinner],[class*=loading],[class*=loader],[class*=skeleton]')).some((e) => vis(e));
  const html = document.documentElement.innerHTML.slice(0, 400000).toLowerCase();
  const flags = [];
  if (document.querySelector('input[type=password]')) flags.push('login_form');
  if (/recaptcha|hcaptcha|challenges\.cloudflare|turnstile|captcha/.test(html)) flags.push('captcha_possible');
  if (/just a moment|checking your browser|checking if the site connection is secure|please wait while we verify|لحظة من فضلك|جاري التحقق/.test(text.toLowerCase().slice(0, 1500))) flags.push('challenge');
  if (/verify you are (a )?human|access denied|request blocked|unusual traffic|you have been blocked|sorry, you have been blocked|attention required! \| cloudflare|error 1020|تم حظر/.test(text.toLowerCase().slice(0, 3000))) flags.push('access_block');
  return {
    elements: out, nextId: id, text, busy, flags,
    scrollY: Math.round(scrollY), scrollH: Math.round(document.documentElement.scrollHeight), viewH: innerHeight, viewW: innerWidth,
    title: document.title, lang: document.documentElement.lang || '', dir: document.documentElement.dir || '',
  };
}
