/* پاسخ استعلام منابع طبیعی: ربات دریافت + صندوق + تطبیق با مشتری‌ها.
   این فایل خودش به index.html اضافه می‌شود (app.py هنگام باز شدن صفحه تگ آن را می‌گذارد)؛ به index.html دست نزنید. */
(() => {
  const ST = {box: ['', 'در صندوق (قطعه‌ی مطابق پیدا نشد)'], review: ['bad', 'نیاز به بررسی (چند قطعه جور است)'], attached: ['ok', 'به مشتری ضمیمه شد']};
  const F = {f: '', q: ''};
  const list = () => S.nrans || [];

  /* ---- sidebar link + badge ---- */
  const nav = document.querySelector('.nav[data-n=vakalat]');
  if (nav) nav.insertAdjacentHTML('afterend', '<a class="btn nav" href="#/nrans" data-n="nrans">پاسخ استعلام منابع طبیعی <span class="tag" id="nrans-n" style="display:none"></span></a>');
  const badge = () => {
    const n = list().filter(r => r.status !== 'attached').length, e = document.getElementById('nrans-n');
    if (e) { e.textContent = n ? fd(n) : ''; e.style.display = n ? 'inline-block' : 'none'; }
  };

  /* ---- hook into the router and applyRole of index.html ---- */
  const _route = window.route, _apply = window.applyRole;
  /* the page's own version number is fixed in index.html (22); show the number the server really runs instead */
  let serverVer = null;
  fetch('/api/version').then(r => r.json()).then(j => { serverVer = j.version; applyRole(); }).catch(() => {});
  window.applyRole = function () {
    _apply.apply(this, arguments);
    const v = document.getElementById('ver');
    if (v && serverVer) v.textContent = 'نسخه ' + fd(serverVer);
    badge();
  };
  window.route = function () {
    const h = location.hash || '#/dash';
    if (!h.startsWith('#/nrans')) return _route.apply(this, arguments);
    document.querySelectorAll('.nav').forEach(n => n.classList.toggle('on', n.dataset.n === 'nrans'));
    $('#main').innerHTML = dateBar() + view() + foot();
    applyRole();
    autoPoll();
  };
  window.onhashchange = window.route;

  /* ---- view ---- */
  const propOptions = () => {
    const ok = new Set(S.cases.filter(c => !c.temp).map(c => c.id));
    return S.properties.filter(p => ok.has(p.parent)).map(p => {
      const c = S.cases.find(x => x.id == p.parent);
      return `<option value="${p.id}">${esc(name(clientOf(c)))} — ${esc(p.title || 'ملک')}${p.area ? ' — ' + fd(p.area) + ' مترمربع' : ''}</option>`;
    }).join('');
  };

  function item(r, opts) {
    const st = ST[r.status] || ['', r.status];
    const cands = (r.cands || []).map(c => `<button class="btn sm" data-ni="attach" data-id="${r.id}" data-p="${c.prop_id}">${esc(c.name)} — ${esc(c.title || 'ملک')} — ${fd(c.area)} مترمربع${c.plate_hit ? ' ✓ پلاک' : ''}</button>`).join(' ');
    return `<div class="li" style="align-items:flex-start;gap:10px"><div style="flex:1">
      <b>${esc(r.label || 'پاسخ استعلام')}</b> <span class="tag ${st[0]}">${esc(st[1])}</span>
      <div class="mut">مساحت‌های خوانده‌شده: ${(r.areas || []).length ? (r.areas || []).map(a => fd(a)).join(' ، ') + ' مترمربع' : '—'}${(r.plates || []).length ? ' — پلاک: ' + (r.plates || []).map(fd).join(' ، ') : ''} — دریافت ${fd(r.found || '')}</div>
      ${r.note ? `<div class="err">${esc(r.note)}</div>` : ''}
      ${(r.links || []).map(l => `<div class="mut">ضمیمه به: <a class="link" href="#/case/${l.case_id}">${esc(l.name)}</a></div>`).join('')}
      ${r.status !== 'attached' ? `<div style="margin-top:6px">${cands ? '<div class="mut">قطعه‌های هم‌مساحت (برای ضمیمه کلیک کنید):</div>' + cands : ''}
        <div class="dtn" style="margin-top:6px"><select class="ni-man" style="max-width:340px"><option value="">اتصال دستی به قطعه…</option>${opts}</select><button class="btn sm" data-ni="manual" data-id="${r.id}">اتصال</button></div></div>` : ''}
    </div><div class="dtn"><a class="btn sm" href="/api/nrans/file/${r.id}" target="_blank">مشاهده</a> <a class="btn sm" href="/api/nrans/file/${r.id}?dl=1">دانلود</a> <button class="btn sm dg adm-only" data-ni="del" data-id="${r.id}">حذف</button></div></div>`;
  }

  function view() {
    const s = S.settings, all = list().slice().sort((a, b) => b.id - a.id), q = (F.q || '').trim();
    const cnt = {attached: 0, box: 0, review: 0};
    all.forEach(r => cnt[r.status] = (cnt[r.status] || 0) + 1);
    const rows = all.filter(r => (!F.f || r.status === F.f) && (!q || [r.label, (r.areas || []).join(' '), (r.plates || []).join(' ')].join(' ').includes(toEn(q)) || (r.label || '').includes(q)));
    const opts = rows.some(r => r.status !== 'attached') ? propOptions() : '';
    return `<h1>پاسخ استعلام منابع طبیعی</h1>
    <div class="card"><h2>ربات دریافت پاسخ‌ها</h2>
      <p class="mut">ربات وارد سامانه می‌شود، همه‌ی پاسخ‌های داده‌شده را دانلود می‌کند، مساحت را از آن‌ها می‌خواند و با مساحت قطعه‌ی مشتری‌ها تطبیق می‌دهد. هر پاسخی که با یک قطعه جور شود در مدارک همان پرونده ذخیره می‌شود؛ بقیه در صندوق زیر می‌مانند و بعد از ثبت مشتری با «تطبیق» دوباره بررسی می‌شوند.</p>
      <div class="acts"><button class="btn" data-act="nr-open">باز کردن سامانه</button>
        <select id="ni-from">${[['login', 'شروع از ورود'], ['nav', 'شروع از رفتن به فهرست درخواست‌ها'], ['scan', 'شروع از دریافت پاسخ‌ها (فهرست باز است)']].map(([k, l]) => `<option value="${k}">${l}</option>`).join('')}</select>
        <button class="btn pri" data-ni="start">شروع ربات</button><button class="btn dg" data-act="auto-stop">توقف</button></div>
      <div id="vk-st" class="mut" style="margin-top:8px"></div>
      <details><summary>تنظیمات ربات</summary><div class="f">
        <div><label>متن منو/دکمه‌ی رفتن به فهرست درخواست‌ها (چند گزینه با | جدا شود؛ خالی = لیست درخواست | درخواست‌های من | کارتابل)</label><input id="ni-nav" value="${esc(s.ni_nav || '')}"></div>
        <div><label>اختلاف مجاز مساحت (مترمربع)</label><input id="ni-tol" inputmode="decimal" value="${esc(fd(s.ni_tol == null ? 0.5 : s.ni_tol))}"></div></div>
        <div class="acts"><button class="btn" data-ni="save">ذخیره</button></div></details></div>
    <div class="card"><h2>صندوق پاسخ‌ها <span class="mut">(${fd(all.length)} پاسخ — ضمیمه‌شده ${fd(cnt.attached || 0)}، در صندوق ${fd(cnt.box || 0)}، نیاز به بررسی ${fd(cnt.review || 0)})</span></h2>
      <div class="acts"><button class="btn pri" data-ni="match">تطبیق (بعد از اضافه کردن مشتری)</button>
        ${[['', 'همه'], ['box', 'در صندوق'], ['review', 'نیاز به بررسی'], ['attached', 'ضمیمه‌شده']].map(([k, l]) => `<button class="btn sm ${F.f === k ? 'pri' : ''}" data-ni="tab" data-k="${k}">${l}</button>`).join('')}
        <input id="ni-q" placeholder="جستجو: عنوان، مساحت یا پلاک" value="${esc(F.q || '')}" style="min-width:220px"></div>
      ${rows.map(r => item(r, opts)).join('') || '<div class="mut">پاسخی در این بخش نیست.</div>'}</div>`;
  }

  /* ---- actions ---- */
  document.addEventListener('click', async e => {
    const b = e.target.closest('[data-ni]');
    if (!b) return;
    const a = b.dataset.ni, id = Number(b.dataset.id);
    try {
      if (a === 'tab') { F.f = b.dataset.k; return route(); }
      if (a === 'start') {
        const r = await api('POST', '/api/bot/ni', {start: ($('#ni-from') || {}).value || 'login'});
        if (!r.ok) return toast(r.msg || 'شروع نشد');
        toast('ربات دریافت پاسخ‌ها شروع شد.'); return autoPoll();
      }
      if (a === 'save') {
        const tol = Number(toEn($('#ni-tol').value).replace('/', '.'));
        await api('PUT', '/api/settings', {ni_nav: $('#ni-nav').value.trim(), ni_tol: isNaN(tol) || tol < 0 ? 0.5 : tol});
        toast('ذخیره شد.'); return refresh(true);
      }
      if (a === 'match') {
        const r = await api('POST', '/api/nrans/match', {});
        toast(fd(r.attached) + ' پاسخ به مشتری وصل شد، ' + fd(r.left) + ' مورد هنوز مطابقی ندارد.');
        return refresh();
      }
      if (a === 'attach' || a === 'manual') {
        const p = a === 'attach' ? Number(b.dataset.p) : Number(b.closest('.dtn').querySelector('.ni-man').value);
        if (!p) return toast('قطعه را انتخاب کنید.');
        const r = await api('POST', '/api/nrans/attach', {id, property_id: p});
        toast(r.ok ? 'در مدارک پرونده ذخیره شد.' : (r.msg || 'ضمیمه نشد'));
        return refresh();
      }
      if (a === 'del') {
        if (!confirm('این پاسخ از صندوق حذف شود؟ (نسخه‌ی ضمیمه‌شده در مدارک مشتری می‌ماند.)')) return;
        await del('nrans', id); return refresh();
      }
    } catch (err) { if (err.message !== 'locked' && err.message !== 'forbidden') toast('خطا: ' + err.message); }
  });
  document.addEventListener('input', e => {
    if (e.target.id !== 'ni-q') return;
    F.q = e.target.value; route();
    const el = $('#ni-q'); if (el) { el.focus(); el.setSelectionRange(el.value.length, el.value.length); }
  });
  badge();
})();
