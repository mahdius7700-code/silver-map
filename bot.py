import threading, queue, os, subprocess, socket, time, re, glob
from urllib.parse import urlparse

# ============================================================== labels / field maps
# gender etc. are normal <select> boxes in the portal; the lists below only say WHICH app field goes to WHICH portal label.
# 'dep' = the options of this list are loaded after the previous list was chosen (province -> unit ...), so we wait for them.
IDENT = [('نام', 'first', {}), ('نام خانوادگی', 'last', {}), ('جنسیت', 'gender', {}), ('نام پدر', 'father', {}),
         ('شماره شناسنامه', 'sh_no', {}), ('شماره ملی', 'national_id', {}), ('سری شناسنامه', 'sh_series', {}),
         ('سریال شناسنامه', 'sh_serial', {}), ('محل صدور', '__place', {}), ('تاریخ تولد', 'birth_date', {}),
         ('محل تولد', 'birth_place', {}), ('کدپستی محل اقامت', 'postal', {}), ('رایانامه', 'email', {}),
         ('تلفن همراه', 'mobile', {}), ('تلفن ثابت', 'phone', {'prefix': True}), ('نشانی محل اقامت', 'address', {})]

PROP = [('استان', 'province', {}), ('واحد ثبتی', 'reg_unit', {'dep': True}), ('بخش ثبتی', 'reg_section', {'dep': True}),
        ('ناحیه ثبتی', 'reg_district', {'dep': True}), ('پلاک اصلی', 'main_plate', {}), ('پلاک فرعی', 'sub_plate', {}),
        ('نوع ملک', 'ptype', {}), ('شماره دفتر', 'book_no', {}), ('شماره صفحه', 'page_no', {}),
        ('متن و میزان سهم', 'share', {}), ('نشانی', 'p_address', {}), ('کدپستی ملک', 'p_postal', {}),
        ('مساحت طبق نقشه', 'area', {'prefix': True}),
        ('طول جغرافیایی بر حسب', '__lon', {'prefix': True}), ('عرض جغرافیایی بر حسب', '__lat', {'prefix': True}),
        ('موضوع درخواست', 'subject', {}), ('مستند مالکیت', 'doc', {}),
        ('مالک عرصه', '__owner_land', {'dep': True}), ('مالک اعیان', '__owner_build', {'dep': True}),
        ('عنوان موسسه غیردولتی', 'org', {}), ('شماره قرارداد', 'contract_no', {}), ('تاریخ قرارداد', 'contract_date', {}),
        ('محل دفترخانه', 'office_place', {'dep': True}), ('شماره دفترخانه', 'office_no', {}), ('نام دفترخانه', 'office_name', {'dep': True})]

NEXT_TEXTS = ['مرحله بعد', 'مرحله بعدی', 'ثبت و ادامه', 'ادامه', 'بعدی']
SAVE_TEXTS = ['ذخیره مدارک', 'ذخیره مدرک', 'ذخیره', 'ثبت مدارک', 'ثبت', 'بارگذاری', 'ارسال']
CONFIRM_TEXTS = ['انتخاب', 'تایید', 'تأیید', 'ثبت', 'اعمال']
DOC_KEYS = {'id': ['تصویر صفحه اول شناسنامه و تصویر کارت ملی', 'شناسنامه و کارت ملی', 'شناسنامه', 'کارت ملی'],
            'deed': ['تصویر مبایعه نامه قرارداد', 'مبایعه نامه', 'مبایعه', 'قرارداد', 'سند مالکیت', 'سند'],
            'map': ['گواهی تعیین مختصات ملک', 'تعیین مختصات', 'گواهی تعیین مالکیت', 'نقشه', 'گواهی']}


# ============================================================== text helpers (Persian-safe matching)
_AR = str.maketrans({'ي': 'ی', 'ى': 'ی', 'ك': 'ک', 'ئ': 'ی', 'ؤ': 'و', 'ۀ': 'ه', 'ة': 'ه', 'أ': 'ا', 'إ': 'ا', 'آ': 'ا'})
_DG = str.maketrans('۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩', '01234567890123456789')


def norm(s):
    s = str(s or '').translate(_AR).translate(_DG)
    s = re.sub(r'[\u064B-\u065F\u0670\u200c\u200d\u200e\u200f]', '', s)
    return re.sub(r'[\W_]', '', s, flags=re.U).lower()


_PRE = sorted(['حوزهثبتملک', 'حوزهثبتی', 'حوزهثبت', 'حوزه', 'استان', 'شهرستان', 'بخش', 'شهر'], key=len, reverse=True)


def core(n):
    for p in _PRE:
        if n.startswith(p) and len(n) > len(p) + 1:
            return n[len(p):]
    return n


def ratio(a, b):
    if not a or not b: return 0.0
    prev = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        cur = [i]
        for j, y in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (x != y)))
        prev = cur
    return 1 - prev[-1] / max(len(a), len(b))


def best_idx(opts, want, thr=0.8):
    """index of the option that matches `want` best (exact, same core, contained, then fuzzy spelling)"""
    W = norm(want)
    if not W: return None
    items = [(norm(o), i) for i, o in enumerate(opts)]
    items = [(n, i) for n, i in items if n]
    for n, i in items:
        if n == W: return i
    cw = core(W)
    for n, i in items:
        if core(n) == cw: return i
    cont = [(abs(len(n) - len(W)), i) for n, i in items if len(W) >= 3 and (W in n or (len(n) >= 3 and n in W))]
    if cont: return min(cont)[1]
    best = (0.0, None)
    for n, i in items:
        r = ratio(core(n), cw)
        if r > best[0]: best = (r, i)
    return best[1] if best[0] >= thr else None


def norm_coord(s):
    """decimal degrees for the portal ("51.354788"); accepts DMS like 51°21'17" or '51 21 17'"""
    t = str(s or '').translate(_DG).replace('٫', '.').replace('٬', '').replace('،', '.').replace('/', '.')
    if re.search(r'[°\'"′″]', t) or len(re.findall(r'\d+(?:\.\d+)?', t)) >= 2:
        nums = [float(x) for x in re.findall(r'\d+(?:\.\d+)?', t)][:3]
        v = sum(n / (60 ** k) for k, n in enumerate(nums))
    else:
        m = re.search(r'\d+(?:\.\d+)?', t)
        if not m: return ''
        v = float(m.group())
    return ('%.6f' % v).rstrip('0').rstrip('.')


def _clean_opts(opts):
    return [o for o in opts if o.strip() and not norm(o).startswith('انتخاب') and norm(o) not in ('', 'همه')]


def build_items(client, prop, what):
    """what: all | ident | prop  -> list of items for the bot"""
    d = dict(client or {}); d.update(prop or {})
    items = []

    def add(pairs):
        for label, k, opt in pairs:
            if k == '__place':
                parts = {'province': d.get('issue_province', ''), 'county': d.get('issue_county', ''),
                         'bakhsh': d.get('issue_bakhsh', ''), 'city': d.get('issue_city', '')}
                if not any(parts.values()) and str(d.get('issue_place', '')).strip():
                    parts['city'] = str(d['issue_place']).strip()          # old data: one free text
                if any(parts.values()):
                    items.append({'label': label, 'kind': 'place', 'parts': parts})
                continue
            if k == '__lon': v = norm_coord(d.get('lon', ''))
            elif k == '__lat': v = norm_coord(d.get('lat', ''))
            elif k == '__owner_land':
                if 'عرصه' not in str(d.get('subject', '')): continue
                v = str(d.get('owner_land') or d.get('owner') or 'شخص')
            elif k == '__owner_build':
                if 'اعیان' not in str(d.get('subject', '')): continue
                v = str(d.get('owner_build') or 'شخص')
            else: v = str(d.get(k, '')).strip()
            if v.strip(): items.append({'label': label, 'value': v, 'k': k, **opt})

    if what in ('all', 'ident'): add(IDENT)
    if what in ('all', 'prop'): add(PROP)
    return items


# ============================================================== JS injected into the portal pages
LIB_JS = r"""
(() => {
 if (window.__sm) return;
 const D = '۰۱۲۳۴۵۶۷۸۹', A = '٠١٢٣٤٥٦٧٨٩';
 const N = s => (s == null ? '' : String(s)).replace(/[۰-۹]/g, c => D.indexOf(c)).replace(/[٠-٩]/g, c => A.indexOf(c))
   .replace(/[يى]/g, 'ی').replace(/ك/g, 'ک').replace(/ئ/g, 'ی').replace(/ؤ/g, 'و').replace(/[ۀة]/g, 'ه').replace(/[أإآ]/g, 'ا')
   .replace(/[\u064B-\u065F\u0670\u200c\u200d\u200e\u200f]/g, '').replace(/[^\p{L}\p{N}]/gu, '').toLowerCase();
 const vis = e => { if (!e || !e.getClientRects) return false; if (!e.getClientRects().length) return false;
   const s = getComputedStyle(e); return s.visibility !== 'hidden' && s.display !== 'none' && !!(e.offsetWidth || e.offsetHeight || e.getClientRects().length); };
 const CTRL = 'input:not([type=hidden]):not([type=checkbox]):not([type=radio]):not([type=submit]):not([type=button]):not([type=image]):not([type=file]):not([type=reset]),select,textarea';
 const BT = 'button,input[type=submit],input[type=button],input[type=image],a,[role=button]';
 let seq = 0;
 const rootEl = r => r ? document.querySelector(r) : document.body;
 const FOLLOW = Node.DOCUMENT_POSITION_FOLLOWING;
 const labelNodes = (L, prefix, root) => {
   const ex = [], pre = [], w = document.createTreeWalker(root, NodeFilter.SHOW_TEXT); let n;
   while (n = w.nextNode()) {
     const p = n.parentElement;
     if (!p || /^(SCRIPT|STYLE|OPTION|TEXTAREA|NOSCRIPT|SELECT)$/.test(p.tagName) || !vis(p)) continue;
     const x = N(n.textContent); if (!x) continue;
     if (x === L) ex.push(n);
     else if (x.startsWith(L) && (x.slice(L.length) === 'بههمراهکد' || (prefix && x.length - L.length <= 16))) pre.push(n);
   }
   return ex.length ? ex : pre;
 };
 const controlFor = (n, root) => {
   const lab = n.parentElement.closest('label');
   if (lab && lab.control && vis(lab.control) && lab.control.matches(CTRL)) return lab.control;
   return [...root.querySelectorAll(CTRL)].filter(vis).find(x => n.compareDocumentPosition(x) & FOLLOW);
 };
 const mark = s => {
   const root = rootEl(s.root); if (!root) return null;
   for (const n of labelNodes(N(s.label), s.prefix, root)) {
     const c = controlFor(n, root); if (!c) continue;
     const id = 'c' + (++seq); c.setAttribute('data-sm', id);
     const info = {id, tag: c.tagName, type: c.type || '', ro: !!(c.readOnly || c.disabled)};
     if (c.tagName === 'SELECT') { info.opts = [...c.options].map(o => o.text.trim()); info.sel = c.selectedIndex >= 0 ? c.options[c.selectedIndex].text.trim() : ''; }
     else info.val = c.value;
     return info;
   }
   return null;
 };
 const byId = id => document.querySelector('[data-sm="' + id + '"]');
 const opts = id => { const c = byId(id); return c && c.options ? [...c.options].map(o => o.text.trim()) : []; };
 const getVal = id => { const c = byId(id); if (!c) return ''; return c.tagName === 'SELECT' ? (c.selectedIndex >= 0 ? c.options[c.selectedIndex].text.trim() : '') : c.value; };
 const fire = (c, ev) => c.dispatchEvent(new Event(ev, {bubbles: true}));
 const setText = (id, v) => {
   const c = byId(id); if (!c) return null;
   const proto = c.tagName === 'TEXTAREA' ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
   Object.getOwnPropertyDescriptor(proto, 'value').set.call(c, v);
   ['input', 'keyup', 'change', 'blur'].forEach(e => fire(c, e)); return c.value;
 };
 const setSel = (id, i) => { const c = byId(id); if (!c) return null; c.selectedIndex = i; fire(c, 'input'); fire(c, 'change'); return getVal(id); };
 const findRoot = labels => {
   const nodes = []; for (const l of labels) { const n = labelNodes(N(l), false, document.body)[0]; if (!n) return null; nodes.push(n); }
   let e = nodes[0].parentElement;
   while (e && !nodes.every(n => e.contains(n))) e = e.parentElement;
   if (!e) return null; e.setAttribute('data-sm-root', '1'); return '[data-sm-root="1"]';
 };
 const hasLabel = ls => ls.some(l => labelNodes(N(l), false, document.body).length > 0);
 const markBtn = (texts, o) => {
   o = o || {}; const root = rootEl(o.root); if (!root) return null;
   let els = [...root.querySelectorAll(BT)].filter(e => vis(e) && !e.disabled && e.getAttribute('aria-disabled') !== 'true');
   if (o.after) { const a = byId(o.after); if (a) els = els.filter(e => a.compareDocumentPosition(e) & FOLLOW); }
   const tx = e => N(e.tagName === 'INPUT' ? (e.value || e.alt || e.title) : (e.innerText || e.textContent || e.title || ''));
   els.sort((a, b) => (a.tagName === 'A') - (b.tagName === 'A'));
   for (const t of texts) {
     const T = N(t);
     let m = els.find(e => tx(e) === T);
     if (!m && o.starts) m = els.find(e => { const x = tx(e); return x.startsWith(T) && x.length <= T.length + 8; });
     if (m) { const id = 'b' + (++seq); m.setAttribute('data-sm', id); return {id, text: (m.tagName === 'INPUT' ? m.value : (m.innerText || m.textContent || '')).trim()}; }
   }
   if (o.has) {   // looser pass: any visible element (even a styled div/span) whose own text contains the wanted text
     const wide = [...root.querySelectorAll(BT + ',[onclick],.btn,span,div,label,td')].filter(e => vis(e) && e.children.length <= 2 && !e.disabled);
     for (const pass of [1, 0]) {
       let pool = wide;
       if (pass && o.after) { const a = byId(o.after); if (a) pool = wide.filter(e => a.compareDocumentPosition(e) & FOLLOW); }
       for (const t of texts) {
         const T = N(t);
         const c = pool.filter(e => { const x = tx(e); return x && x.includes(T) && x.length <= T.length + 12; }).sort((a, b) => tx(a).length - tx(b).length);
         if (c.length) { const m = c[0], id = 'b' + (++seq); m.setAttribute('data-sm', id); return {id, text: (m.innerText || m.value || m.textContent || '').trim()}; }
       }
     }
   }
   return null;
 };
 const clickables = () => [...new Set([...document.querySelectorAll(BT + ',[onclick],.btn,button').values()].filter(e => vis(e)).map(e => (e.tagName === 'INPUT' ? (e.value || e.title) : (e.innerText || e.textContent || e.title || '')).trim().replace(/\s+/g, ' ')).filter(t => t && t.length < 40))].slice(0, 30);
 const markChecks = () => [...document.querySelectorAll('input[type=checkbox]')].filter(c => vis(c) && !c.checked && !c.disabled)
   .map(c => { const id = 'k' + (++seq); c.setAttribute('data-sm', id); return id; });
 const markFile = o => {
   o = o || {}; let fs = [...document.querySelectorAll('input[type=file]')].filter(f => !f.disabled);
   if (o.after) { const a = byId(o.after); if (a) { const f2 = fs.filter(f => a.compareDocumentPosition(f) & FOLLOW); if (f2.length) fs = f2; } }
   if (!fs.length) return null; const id = 'f' + (++seq); fs[0].setAttribute('data-sm', id); return id;
 };
 const listSelects = () => [...document.querySelectorAll('select')].filter(vis).map(c => {
   const id = 's' + (++seq); c.setAttribute('data-sm', id); return {id, opts: [...c.options].map(o => o.text.trim())}; });
 const fileCount = () => document.querySelectorAll('input[type=file]').length;
 const alerts = () => {
   const out = [], re = /(خطا|حجم|مجاز|نامعتبر|ناموفق|مشکل)/;
   for (const e of document.querySelectorAll('div,span,p,li,td,font,label')) {
     if (e.children.length > 2 || !vis(e)) continue;
     const t = (e.innerText || '').trim(); if (t && t.length < 160 && re.test(t)) out.push(t);
   }
   return [...new Set(out)].slice(0, 6);
 };
 const sig = () => location.href + '|' + (document.body ? document.body.innerText.length : 0) + '|' + document.querySelectorAll('input,select,textarea,button').length;
 const debug = () => {
   const cs = [...document.querySelectorAll('input,select,textarea')].filter(vis), t = [];
   const w = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT); let n;
   while ((n = w.nextNode()) && t.length < 18) { const s = n.textContent.trim(), p = n.parentElement;
     if (s && s.length < 30 && p && vis(p) && !/^(SCRIPT|STYLE)$/.test(p.tagName)) t.push(s); }
   return location.href.slice(0, 90) + ' | controls: ' + cs.length + ' | ' + t.join(' ¦ ');
 };
 const snapshot = async () => {
   const clone = document.documentElement.cloneNode(true);
   clone.querySelectorAll('script,noscript').forEach(e => e.remove());
   const orig = [...document.querySelectorAll('link[rel=stylesheet],style')], cl = [...clone.querySelectorAll('link[rel=stylesheet],style')];
   orig.forEach((o, i) => { try { const r = o.sheet && o.sheet.cssRules; if (!r) return;
     let css = ''; for (const x of r) css += x.cssText + '\n'; const s = document.createElement('style'); s.textContent = css; cl[i].replaceWith(s); } catch (e) {} });
   const oi = [...document.querySelectorAll('input,textarea,select')], ci = [...clone.querySelectorAll('input,textarea,select')];
   oi.forEach((o, i) => { const c = ci[i]; if (!c) return;
     if (o.tagName === 'TEXTAREA') c.textContent = o.value;
     else if (o.tagName === 'SELECT') [...c.options].forEach((op, k) => { if (o.options[k] && o.options[k].selected) op.setAttribute('selected', ''); else op.removeAttribute('selected'); });
     else if (o.type === 'checkbox' || o.type === 'radio') { if (o.checked) c.setAttribute('checked', ''); else c.removeAttribute('checked'); }
     else c.setAttribute('value', o.value); });
   const imgs = [...document.images], cimgs = [...clone.querySelectorAll('img')];
   await Promise.all(imgs.slice(0, 25).map(async (im, i) => { try {
     const ctl = new AbortController(); setTimeout(() => ctl.abort(), 6000);
     const r = await fetch(im.currentSrc || im.src, {credentials: 'include', signal: ctl.signal}); const b = await r.blob();
     const u = await new Promise(res => { const f = new FileReader(); f.onload = () => res(f.result); f.readAsDataURL(b); });
     if (cimgs[i]) { cimgs[i].setAttribute('src', u); cimgs[i].removeAttribute('srcset'); } } catch (e) {} }));
   const head = clone.querySelector('head') || clone.insertBefore(document.createElement('head'), clone.firstChild);
   const base = document.createElement('base'); base.href = location.href; head.insertBefore(base, head.firstChild);
   const m = document.createElement('meta'); m.setAttribute('charset', 'utf-8'); head.insertBefore(m, head.firstChild);
   return '<!DOCTYPE html>' + clone.outerHTML;
 };
 window.__sm = {N, mark, opts, getVal, setText, setSel, findRoot, hasLabel, markBtn, clickables, markChecks, markFile, listSelects, fileCount, alerts, sig, debug, snapshot};
})()
"""

# keep window.print() from opening the native print box while we capture the preview (only while __smCapture is on)
INIT_JS = r"""
(() => { try { const o = window.print; window.__smHold = false;
  try { if (window.opener && window.opener.__smCapture) window.__smHold = true; } catch (e) {}
  window.print = function () { let h = window.__smHold; try { h = h || (window.top && window.top.__smCapture); } catch (e) {}
    if (h) { window.__printCalled = true; return; } return o.apply(this, arguments); }; } catch (e) {} })()
"""

# ============================================================== natural-resources inquiry portal (second robot)
NR_PHASES = ['login', 'req', 'service', 'applicant', 'plot', 'docs', 'final']
NR_PHASE_FA = {'login': 'ورود', 'req': 'ثبت درخواست', 'service': 'خدمت و مرجع', 'applicant': 'سمت متقاضی و مساحت',
               'plot': 'KML و مشخصات قطعه', 'docs': 'بارگذاری مدارک', 'final': 'تایید نهایی'}

NR_JS = r"""
(() => {
 if (window.__nr) return;
 const N = window.__sm.N;
 const vis = e => { if (!e || !e.getClientRects || !e.getClientRects().length) return false; const s = getComputedStyle(e); return s.visibility !== 'hidden' && s.display !== 'none'; };
 let seq = 0; const FOLLOW = Node.DOCUMENT_POSITION_FOLLOWING;
 const textNodes = L => { const out = [], w = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT); let n;
   while (n = w.nextNode()) { const p = n.parentElement; if (!p || /^(SCRIPT|STYLE|OPTION|NOSCRIPT)$/.test(p.tagName) || !vis(p)) continue;
     const x = N(n.textContent); if (x && (x === L || (x.startsWith(L) && x.length - L.length <= 16))) out.push(n); } return out; };
 const TRIG = '.v-select,.v-autocomplete,.v-input__slot,.v-field,select,input:not([type=hidden]):not([type=checkbox]):not([type=radio]):not([type=file]):not([type=button]):not([type=submit]),[role=combobox],.select2-selection,.ng-select,.selectize-input,.chosen-container,.vs__dropdown-toggle,.el-select,.ant-select,.multiselect,.dropdown-toggle,.form-select';
 const triggerNear = label => { const L = N(label);
   for (const n of textNodes(L)) { const c = [...document.querySelectorAll(TRIG)].filter(vis).find(x => n.compareDocumentPosition(x) & FOLLOW);
     if (c) { const id = 't' + (++seq); c.setAttribute('data-nr', id); return id; } } return null; };
 const OPT = '.v-list-item,.v-list-item__title,[role=option],.q-item,.mat-option,.MuiAutocomplete-option,li,.select2-results__option,.ng-option,.dropdown-item,.el-select-dropdown__item,.vs__dropdown-option,.option,.item,.chosen-results li';
 const options = (toks, ordered) => { const T = toks.map(N), res = [];
   for (const e of document.querySelectorAll(OPT)) { if (!vis(e) || e.children.length > 3) continue;
     const x = N(e.innerText || e.textContent || ''); if (x && T.every(t => x.includes(t))) res.push({e, x}); }
   if (!ordered) res.sort((a, b) => a.x.length - b.x.length);
   return res.slice(0, 5).map(r => { const id = 'o' + (++seq); r.e.setAttribute('data-nr', id); return {id, text: (r.e.innerText || '').trim()}; }); };
 const rowText = f => { let e = f, best = f; while (e.parentElement && e.parentElement.querySelectorAll('input[type=file]').length === 1) { e = e.parentElement; best = e; }
   return N(best.innerText || best.textContent || ''); };
 const fileByRow = words => { const fs = [...document.querySelectorAll('input[type=file]')].filter(f => !f.disabled && !f.getAttribute('data-nr-used'));
   for (const f of fs) { const t = rowText(f); if (words.some(w => t.includes(N(w)))) { const id = 'u' + (++seq); f.setAttribute('data-nr', id); f.setAttribute('data-nr-used', '1'); return id; } }
   return null; };
 const anyFile = () => { const f = [...document.querySelectorAll('input[type=file]')].filter(f => !f.disabled && !f.getAttribute('data-nr-used'))[0];
   if (!f) return null; const id = 'u' + (++seq); f.setAttribute('data-nr', id); f.setAttribute('data-nr-used', '1'); return id; };
 const fileCount = () => document.querySelectorAll('input[type=file]').length;
 const mobileBox = () => { const hint = e => N([e.placeholder, e.getAttribute('aria-label'), e.name, e.id, e.title].join(' '));
   const lab = [...document.querySelectorAll('input')].filter(vis).find(e => /موبایل|همراه|mobile|phone/.test(hint(e)));
   if (lab) { const id = 'm' + (++seq); lab.setAttribute('data-nr', id); return id; }
   for (const n of textNodes(N('شماره موبایل')).concat(textNodes(N('موبایل')))) { const c = [...document.querySelectorAll('input:not([type=hidden]):not([type=checkbox]):not([type=radio])')].filter(vis).find(x => n.compareDocumentPosition(x) & FOLLOW);
     if (c) { const id = 'm' + (++seq); c.setAttribute('data-nr', id); return id; } } return null; };
 const fieldRoot = el => el.closest('.v-input,.v-text-field,.v-select,.v-autocomplete,.form-group,fieldset,.mat-form-field') || el.parentElement;
 const valueNear = label => { const id = triggerNear(label); if (!id) return ''; const el = document.querySelector('[data-nr="' + id + '"]'); if (!el) return '';
   if (el.tagName === 'SELECT') return el.selectedIndex >= 0 ? (el.options[el.selectedIndex].text || '').trim() : '';
   if (el.value !== undefined && String(el.value).trim()) return String(el.value).trim();
   const root = fieldRoot(el), sel = root && root.querySelector('.v-select__selection,.v-select__selections,.v-autocomplete__selection,.v-chip,[class*=selection]');
   return sel ? (sel.innerText || '').replace(/\s+/g, ' ').trim() : ''; };
 const fieldState = label => { const id = triggerNear(label); if (!id) return null; const el = document.querySelector('[data-nr="' + id + '"]'); const root = fieldRoot(el);
   const err = !!(root && (/error|invalid/i.test(root.className) || root.querySelector('[class*="error--text"],[class*="--error"],.is-invalid,.has-error')));
   return {value: valueNear(label), error: err}; };
 const btnNear = label => { const L = N(label);
   for (const n of textNodes(L)) { let e = n.parentElement;
     for (let k = 0; k < 8 && e; k++, e = e.parentElement) { const bs = [...e.querySelectorAll('button,.v-btn,[role=button],a.btn')].filter(vis);
       if (bs.length) { const top = n.parentElement.getBoundingClientRect().top; bs.sort((a, b) => Math.abs(a.getBoundingClientRect().top - top) - Math.abs(b.getBoundingClientRect().top - top));
         const id = 'b' + (++seq); bs[0].setAttribute('data-nr', id); return id; } } } return null; };
 window.__nr = {triggerNear, options, fileByRow, anyFile, fileCount, mobileBox, valueNear, btnNear, fieldState};
})()
"""

# ============================================================== vakalat (power of attorney) robot
VK_PHASES = ['login', 'nav', 'scan']
VK_PHASE_FA = {'login': 'ورود', 'nav': 'رفتن به «اسناد رسمی من»', 'scan': 'خواندن فهرست و دریافت وکالتنامه‌ها'}

VK_JS = r"""
(() => {
 if (window.__vk) return;
 const N = window.__sm.N;
 const vis = e => { if (!e || !e.getClientRects || !e.getClientRects().length) return false; const s = getComputedStyle(e); return s.visibility !== 'hidden' && s.display !== 'none'; };
 let seq = 0;
 const dig = s => String(s || '').replace(/[۰-۹]/g, c => '۰۱۲۳۴۵۶۷۸۹'.indexOf(c)).replace(/[٠-٩]/g, c => '٠١٢٣٤٥٦٧٨٩'.indexOf(c));
 const rows = () => {
   const out = [];
   let trs = [...document.querySelectorAll('tr')].filter(vis);
   if (!trs.length) trs = [...document.querySelectorAll('[role=row]')].filter(vis);
   let hdr = null, cols = {};
   for (const tr of trs) { const cells = [...tr.children]; const T = cells.map(c => N(c.innerText || ''));
     const a = T.findIndex(t => t.includes('شمارهپرونده')), b = T.findIndex(t => t.includes('نوعسند'));
     if (a >= 0 && b >= 0) { hdr = tr; cols = {no: a, type: b, date: T.findIndex(t => t.includes('تاریخسند')), ops: T.findIndex(t => t.includes('عملیات'))}; break; } }
   if (!hdr) return {err: 'header', rows: []};
   let after = false;
   for (const tr of trs) { if (tr === hdr) { after = true; continue; } if (!after) continue;
     const cells = [...tr.children]; if (cells.length <= Math.max(cols.no, cols.type)) continue;
     const no = dig(cells[cols.no].innerText).replace(/\D/g, ''); if (!no) continue;
     let btn = null; const scope = cols.ops >= 0 && cells[cols.ops] ? cells[cols.ops] : tr;
     for (const e of scope.querySelectorAll('button,a,[role=button],span,div')) { if (vis(e) && N(e.innerText || '') === N('سند') && e.children.length <= 1) { btn = e; break; } }
     let id = null; if (btn) { id = 'v' + (++seq); btn.setAttribute('data-vk', id); }
     out.push({no, type: (cells[cols.type].innerText || '').trim(), date: cols.date >= 0 ? dig(cells[cols.date].innerText).trim() : '', btn: id}); }
   return {err: '', rows: out};
 };
 const total = () => { const m = dig(document.body.innerText).match(/مجموع\s*(\d+)/); return m ? parseInt(m[1]) : 0; };
 const inTable = e => !!e.closest('table,[role=table],[role=grid],tbody,thead');
 const goPage = n => { const want = String(n); let best = null;
   for (const e of document.querySelectorAll('a,button,li,span,div,[role=button]')) { if (!vis(e) || inTable(e) || e.children.length > 1) continue;
     if (dig((e.innerText || '').trim()) !== want) continue; const r = e.getBoundingClientRect(); const area = r.width * r.height;
     if (!best || area < best.area) best = {e, area}; }
   if (best) { const id = 'p' + (++seq); best.e.setAttribute('data-vk', id); return id; }
   for (const e of document.querySelectorAll('a,button,li,[role=button]')) { if (!vis(e) || inTable(e)) continue;
     const t = N((e.getAttribute('aria-label') || '') + ' ' + (e.getAttribute('title') || '')); if (/next|بعدی|صفحهبعد/.test(t)) { const id = 'p' + (++seq); e.setAttribute('data-vk', id); return id; } }
   return null; };
 window.__vk = {rows, total, goPage};
})()
"""

# ============================================================== answered natural-resources inquiries robot
NI_PHASES = ['login', 'nav', 'scan']
NI_PHASE_FA = {'login': 'ورود', 'nav': 'رفتن به فهرست درخواست‌ها', 'scan': 'دریافت پاسخ استعلام‌ها'}

NI_JS = r"""
(() => {
 if (window.__ni) return;
 const N = window.__sm.N;
 const vis = e => { if (!e || !e.getClientRects || !e.getClientRects().length) return false; const s = getComputedStyle(e); return s.visibility !== 'hidden' && s.display !== 'none'; };
 let seq = 0;
 const DL = /دانلود|دریافت|download|پاسخاستعلام|مشاهدهپاسخ|فایلپاسخ/;
 const rows = () => {
   let trs = [...document.querySelectorAll('tr')].filter(vis);
   if (!trs.length) trs = [...document.querySelectorAll('[role=row]')].filter(vis);
   let heads = []; const out = [];
   for (const tr of trs) {
     const cells = [...tr.children];
     if (tr.querySelector('th') || tr.closest('thead') || cells.some(c => c.getAttribute('role') === 'columnheader')) { heads = cells.map(c => (c.innerText || '').replace(/\s+/g, ' ').trim()); continue; }
     if (cells.length < 2) continue;
     const T = cells.map(c => (c.innerText || '').replace(/\s+/g, ' ').trim());
     if (!T.some(t => t)) continue;
     let btn = null;
     for (const e of tr.querySelectorAll('button,a,[role=button],i,span,svg')) { if (!vis(e)) continue;
       const t = N([e.innerText, e.getAttribute('title'), e.getAttribute('aria-label'), e.getAttribute('class'), e.getAttribute('href'), e.getAttribute('download') !== null ? 'download' : ''].join(' '));
       if (DL.test(t)) { btn = e.closest('button,a,[role=button]') || e; break; } }
     let id = null; if (btn) { id = 'q' + (++seq); btn.setAttribute('data-vk', id); }
     out.push({cells: T, heads, btn: id});
   }
   return {rows: out};
 };
 window.__ni = {rows};
})()
"""

# ============================================================== browser launch
PORT = 9333
EDGE_PATHS = [
    r'C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe',
    r'C:\Program Files\Microsoft\Edge\Application\msedge.exe',
    r'C:\Program Files\Google\Chrome\Application\chrome.exe',
    r'C:\Program Files (x86)\Google\Chrome\Application\chrome.exe',
]
PREFER = 'chrome'
CHROME_PATHS = [r'C:\Program Files\Google\Chrome\Application\chrome.exe', r'C:\Program Files (x86)\Google\Chrome\Application\chrome.exe',
                os.path.expandvars(r'%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe')]
EDGE_ONLY = [r'C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe', r'C:\Program Files\Microsoft\Edge\Application\msedge.exe']


def port_open():
    s = socket.socket()
    s.settimeout(0.5)
    try:
        return s.connect_ex(('127.0.0.1', PORT)) == 0
    finally:
        s.close()


def browser_candidates():
    c = EDGE_ONLY + CHROME_PATHS if PREFER == 'edge' else CHROME_PATHS + EDGE_ONLY
    c += ['/usr/bin/google-chrome', '/usr/bin/chromium'] + glob.glob('/opt/pw-browsers/chromium-*/chrome-linux/chrome')
    e = os.environ.get('SM_CHROME')
    return ([e] if e else []) + c


def launch_browser(profile):
    exe = next((p for p in browser_candidates() if os.path.isfile(p)), None)
    if not exe:
        raise RuntimeError('Chrome یا Edge پیدا نشد.')
    os.makedirs(profile, exist_ok=True)
    args = [exe, f'--remote-debugging-port={PORT}', f'--user-data-dir={profile}', '--no-first-run', '--no-default-browser-check']
    if os.environ.get('SM_HEADLESS'): args += ['--headless=new', '--no-sandbox', '--disable-gpu']
    subprocess.Popen(args + ['about:blank'])
    for _ in range(60):
        if port_open():
            return
        time.sleep(0.5)
    raise RuntimeError('مرورگر باز نشد.')


class Stopped(Exception):
    pass


# ============================================================== the bot
class Bot:
    def __init__(self, profile_dir):
        self.profile = profile_dir
        self.q = queue.Queue()
        self.t = None
        self.stop_ev = threading.Event()
        self.st = self._blank()
        self.learned = {}
        self.html_to_pdf = None      # set by app.py: html -> pdf bytes
        self.on_code = None          # set by app.py: (case_id, prop_id, code, file_no) -> None
        self.on_pdf = None           # set by app.py: (pdf bytes, case_id, prop_id) -> doc id
        self.on_vk = None            # set by app.py: (profile, record dict incl. pdf bytes) -> None
        self.on_nr = None            # set by app.py: (case_id, prop_id, code) -> None   (natural-resources tracking code)
        self.on_ni = None            # set by app.py: (record dict incl. pdf bytes) -> None   (answered natural-resources inquiry)
        self._nr_pg = None           # the tab the natural-resources flow lives in (the portal may open a new tab)
        self.go_ev = threading.Event()   # the person pressed «ادامه» while the robot waits for them
        self._hooked = set()
        self.last_cmd = None
        self.done_docs = set()
        self._ctx_init = set()

    # ---------------- status / logging
    def _blank(self):
        return {'running': False, 'phase': '', 'msg': '', 'awaiting': False, 'ask': False, 'log': [], 'error': '', 'done': False, 'seq': 0, 'details': [], 'resume': ''}

    def log(self, msg, phase=None, awaiting=None, error=None):
        s = self.st
        s['msg'] = msg
        if phase is not None: s['phase'] = phase
        if awaiting is not None: s['awaiting'] = awaiting
        if error is not None: s['error'] = error
        s['log'].append(time.strftime('%H:%M:%S') + '  ' + msg)
        s['log'] = s['log'][-60:]
        s['seq'] += 1

    def status(self):
        return dict(self.st)

    def resume(self):
        """continue from the step that stopped (not from the beginning)"""
        if self.st.get('running'): return {'ok': False, 'msg': 'ربات در حال اجراست.'}
        ph = self.st.get('resume')
        if not self.last_cmd or not ph: return {'ok': False, 'msg': 'مرحله‌ای برای ادامه وجود ندارد؛ از «شروع ربات» استفاده کنید.'}
        if self.last_cmd.get('flow') == 'vk':
            old = list(self.st.get('log') or [])
            r = self.start_vk(dict(self.last_cmd, start=ph, resume=True))
            if r.get('ok'): self.st['log'] = old + ['— ادامه از مرحله‌ی «%s» —' % VK_PHASE_FA.get(ph, ph)] + self.st['log']
            return r
        if self.last_cmd.get('flow') == 'ni':
            old = list(self.st.get('log') or [])
            r = self.start_ni(dict(self.last_cmd, start=ph, resume=True))
            if r.get('ok'): self.st['log'] = old + ['— ادامه از مرحله‌ی «%s» —' % NI_PHASE_FA.get(ph, ph)] + self.st['log']
            return r
        if self.last_cmd.get('flow') == 'nr':
            old = list(self.st.get('log') or [])
            r = self.start_nr(dict(self.last_cmd, start=ph, resume=True))
            if r.get('ok'): self.st['log'] = old + ['— ادامه از مرحله‌ی «%s» —' % NR_PHASE_FA.get(ph, ph)] + self.st['log']
            return r
        old = list(self.st.get('log') or [])
        r = self.start_auto(dict(self.last_cmd, start=ph, resume=True))
        if r.get('ok'):
            self.st['log'] = old + ['— ادامه از مرحله‌ی «%s» —' % {'form': 'پر کردن فرم', 'wait': 'کپچا و ثبت', 'rep': 'نماینده', 'docs': 'مدارک', 'print': 'چاپ'}.get(ph, ph)] + self.st['log']
        return r

    def pop_learned(self):
        l, self.learned = self.learned, {}
        return l

    def stop(self):
        self.stop_ev.set()

    # ---------------- thread / queue
    def _ensure_thread(self):
        if self.t is None or not self.t.is_alive():
            self.t = threading.Thread(target=self._loop, daemon=True)
            self.t.start()

    def call(self, cmd, timeout=150):
        if self.st.get('running'):
            return {'ok': False, 'msg': 'ربات خودکار در حال اجراست؛ اول «توقف» را بزنید.'}
        self._ensure_thread()
        done, box = threading.Event(), {}
        self.q.put((cmd, done, box))
        if not done.wait(timeout):
            return {'ok': False, 'msg': 'پاسخی از مرورگر نیامد.'}
        return box

    def start_auto(self, cmd):
        if self.st.get('running'):
            return {'ok': False, 'msg': 'ربات در حال اجراست.'}
        self.stop_ev.clear()
        self.st = self._blank()
        self.st['running'] = True
        self.log('شروع…', phase=cmd.get('start', 'form'))
        self._ensure_thread()
        self.q.put((dict(cmd, type='auto'), None, {}))
        return {'ok': True}

    def start_vk(self, cmd):
        if self.st.get('running'):
            return {'ok': False, 'msg': 'ربات در حال اجراست.'}
        self.stop_ev.clear(); self.go_ev.clear()
        if cmd.get('start', 'login') == 'login': self._nr_pg = None
        self.st = self._blank()
        self.st['running'] = True; self.st['flow'] = 'vk'
        self.log('شروع ربات وکالتنامه‌ها…', phase=cmd.get('start', 'login'))
        self._ensure_thread()
        self.q.put((dict(cmd, type='vk', flow='vk'), None, {}))
        return {'ok': True}

    def start_ni(self, cmd):
        if self.st.get('running'):
            return {'ok': False, 'msg': 'ربات در حال اجراست.'}
        self.stop_ev.clear(); self.go_ev.clear()
        if cmd.get('start', 'login') == 'login': self._nr_pg = None
        self.st = self._blank()
        self.st['running'] = True; self.st['flow'] = 'ni'
        self.log('شروع ربات دریافت پاسخ استعلام‌های منابع طبیعی…', phase=cmd.get('start', 'login'))
        self._ensure_thread()
        self.q.put((dict(cmd, type='ni', flow='ni'), None, {}))
        return {'ok': True}

    def start_nr(self, cmd):
        if self.st.get('running'):
            return {'ok': False, 'msg': 'ربات در حال اجراست.'}
        self.stop_ev.clear(); self.go_ev.clear()
        if cmd.get('start', 'login') == 'login': self._nr_pg = None
        self.st = self._blank()
        self.st['running'] = True; self.st['flow'] = 'nr'
        self.log('شروع ربات استعلام منابع طبیعی…', phase=cmd.get('start', 'login'))
        self._ensure_thread()
        self.q.put((dict(cmd, type='nr', flow='nr'), None, {}))
        return {'ok': True}

    def go(self):
        """the person pressed «ادامه»"""
        self.go_ev.set()

    def _connect(self, p):
        if not port_open():
            launch_browser(self.profile)
        return p.chromium.connect_over_cdp(f'http://127.0.0.1:{PORT}')

    def _loop(self):
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            browser = None
            while True:
                cmd, done, box = self.q.get()
                kind = cmd.get('type')
                try:
                    if browser is None or not browser.is_connected() or not port_open():
                        browser = self._connect(p)
                    ctx = browser.contexts[0]
                    self._init_ctx(ctx)
                    if kind == 'open':
                        self._do_open(ctx, cmd, box)
                    elif kind == 'fill':
                        page = self._portal_page(ctx, cmd)
                        if not page:
                            box.update(ok=False, msg='صفحه سامانه ثبت در مرورگر ربات باز نیست. اول «باز کردن سامانه ثبت» را بزنید و فرم را همان‌جا باز کنید.')
                        else:
                            res = self.fill_items(page, ctx, cmd['items'])
                            box.update(res)
                    elif kind == 'auto':
                        self._run_auto(ctx, cmd)
                    elif kind == 'nr':
                        self._run_nr(ctx, cmd)
                    elif kind == 'vk':
                        self._run_vk(ctx, cmd)
                    elif kind == 'ni':
                        self._run_ni(ctx, cmd)
                except Stopped:
                    self.log('ربات متوقف شد. با «ادامه از همین‌جا» می‌توانید از همان مرحله ادامه دهید.', awaiting=False)
                except Exception as e:
                    browser = None
                    msg = 'خطا: ' + str(e)[:300]
                    box.update(ok=False, msg=msg)
                    if kind in ('auto', 'nr', 'vk'): self.log(msg, awaiting=False, error=msg)
                finally:
                    if kind in ('auto', 'nr', 'vk'):
                        self.st['running'] = False
                        self.st['done'] = True
                        self.st['awaiting'] = False
                        self.st['ask'] = False
                    if done: done.set()

    # ---------------- browser/page helpers
    def _init_ctx(self, ctx):
        if id(ctx) in self._ctx_init: return
        self._ctx_init.add(id(ctx))
        try: ctx.add_init_script(INIT_JS)
        except Exception: pass
        try: ctx.on('page', lambda pg: self._hook(pg))
        except Exception: pass
        for pg in list(ctx.pages): self._hook(pg)

    def _hook(self, page):
        if id(page) in self._hooked: return
        self._hooked.add(id(page))
        try:
            page.set_default_timeout(8000)
            page.on('dialog', lambda d: (self._safe(d.accept)))     # alert/confirm of the portal: accept
        except Exception: pass
        try:        # the portal can contain `debugger;` statements: never let a tab freeze on "Debugger paused"
            cdp = page.context.new_cdp_session(page)
            cdp.send('Debugger.enable')
            cdp.send('Debugger.setSkipAllPauses', {'skip': True})
            cdp.on('Debugger.paused', lambda e: self._safe(lambda: cdp.send('Debugger.resume')))
        except Exception: pass

    @staticmethod
    def _safe(fn):
        try: fn()
        except Exception: pass

    def _do_open(self, ctx, cmd, box):
        old = list(ctx.pages)
        page = ctx.new_page()
        self._hook(page)
        for pg in old:
            try:
                if pg.url == 'about:blank': pg.close()
            except Exception:
                pass
        try:
            page.goto(cmd['url'], timeout=60000, wait_until='domcontentloaded')
            box.update(ok=True, msg='مرورگر باز شد. وارد سامانه شوید و به صفحه فرم بروید.')
        except Exception:
            box.update(ok=True, msg='مرورگر باز شد ولی سایت کامل بارگذاری نشد. آدرس را خودتان در مرورگر باز کنید.')
        page.bring_to_front()

    def _portal_page(self, ctx, cmd):
        host = urlparse(cmd.get('url', '')).netloc
        cands = [pg for pg in ctx.pages if not pg.url.startswith(('about:', 'http://127.0.0.1:5050', 'http://localhost:5050', 'edge:', 'chrome:'))]
        match = [pg for pg in cands if host and host in pg.url]
        pick = match or cands
        if not pick: return None
        page = pick[-1]
        self._hook(page)
        return page

    def wait_for(self, cond, timeout, every=1.0):
        t0 = time.time()
        while time.time() - t0 < timeout:
            if self.stop_ev.is_set(): raise Stopped()
            try:
                r = cond()
                if r: return r
            except Stopped: raise
            except Exception: pass
            time.sleep(every)
        return None

    def _settle(self, page, ms=450):
        try: page.wait_for_timeout(ms)
        except Exception: pass
        try: page.wait_for_load_state('networkidle', timeout=2500)
        except Exception: pass

    def _retry(self, page, fn, n=3):
        last = None
        for _ in range(n):
            try:
                return fn()
            except Exception as e:
                last = e
                m = str(e).lower()
                if any(w in m for w in ('context', 'navigat', 'detached', 'destroyed')):
                    try: page.wait_for_load_state('domcontentloaded', timeout=8000)
                    except Exception: pass
                    time.sleep(0.7)
                    continue
                raise
        raise last

    def _frames(self, page):
        return [f for f in page.frames if not f.is_detached()]

    def _js(self, fr, expr, arg=None):
        fr.evaluate(LIB_JS)
        return fr.evaluate(expr, arg) if arg is not None else fr.evaluate(expr)

    def _find(self, page, spec):
        for fr in self._frames(page):
            try:
                info = self._js(fr, '(s)=>__sm.mark(s)', spec)
            except Exception:
                continue
            if info: return fr, info
        return None, None

    def _btn(self, page, texts, **o):
        for fr in self._frames(page):
            try:
                b = self._js(fr, '([t,o])=>__sm.markBtn(t,o)', [texts, o])
            except Exception:
                continue
            if b: return fr, b
        return None, None

    def _rx(self, t):
        """loose regex for a Persian label (ZWNJ / spaces / Arabic yeh-kaf variants)"""
        out = ''
        for ch in t:
            if ch in ' \u200c': out += '[\\s\u200c]*'
            elif ch in 'یي': out += '[یي]'
            elif ch in 'کك': out += '[کك]'
            else: out += re.escape(ch)
        return out

    def _click_text(self, page, texts, first_frame=None, after=None):
        """find a clickable by its text (button, link, styled div...) in any frame and click it; returns its text or None"""
        frs = ([first_frame] if first_frame is not None else []) + [f for f in self._frames(page) if f is not first_frame]
        for fr in frs:
            try:
                b = self._js(fr, '([t,o])=>__sm.markBtn(t,o)', [texts, {'has': True, 'after': after if fr is first_frame else None}])
            except Exception:
                continue
            if not b: continue
            loc = fr.locator('[data-sm="%s"]' % b['id'])
            for how in ('normal', 'force', 'js'):
                try:
                    if how == 'normal': loc.click(timeout=5000)
                    elif how == 'force': loc.click(timeout=3000, force=True)
                    else: loc.evaluate('e => e.click()')
                    return b['text']
                except Exception:
                    continue
        for fr in frs:                      # last resort: Playwright's own text search
            for t in texts:
                try:
                    loc = fr.get_by_text(re.compile(self._rx(t))).last
                    if loc.count() and loc.is_visible():
                        try: loc.click(timeout=4000)
                        except Exception: loc.click(timeout=3000, force=True)
                        return t
                except Exception:
                    continue
        return None

    def _clickables(self, page):
        out = []
        for fr in self._frames(page)[:4]:
            try: out += self._js(fr, '()=>__sm.clickables()')
            except Exception: pass
        return ' ¦ '.join(dict.fromkeys(out))[:300]

    def _debug(self, page):
        out = []
        for fr in self._frames(page)[:4]:
            try: out.append(self._js(fr, '()=>__sm.debug()'))
            except Exception: pass
        return ' || '.join(out)

    def _sig(self, page):
        out = []
        for fr in self._frames(page)[:4]:
            try: out.append(self._js(fr, '()=>__sm.sig()'))
            except Exception: out.append('x')
        return '#'.join(out)

    def _form_visible(self, page):
        for fr in self._frames(page):
            try:
                if self._js(fr, '()=>__sm.hasLabel(["پلاک اصلی","نام پدر"])'): return True
            except Exception: pass
        return False

    # ---------------- filling
    def _learn(self, key, opts):
        o = _clean_opts(opts)
        if len(o) >= 1: self.learned[key] = o[:600]

    def _fill_one(self, page, it, cx):
        spec = {'label': it['label'], 'prefix': bool(it.get('prefix'))}
        fr, info = self._find(page, spec)
        if not info:
            return False, 'در صفحه پیدا نشد'
        val = it['value']
        if info['tag'] == 'SELECT':
            opts = info['opts']
            idx = best_idx(opts, val)
            t0 = time.time()
            while idx is None and it.get('dep') and time.time() - t0 < 9:
                self._settle(page, 500)
                try: opts = self._js(fr, '(i)=>__sm.opts(i)', info['id'])
                except Exception: break
                idx = best_idx(opts, val)
            key = it['label'] + ('|' + cx.get('province', '') if it['label'] == 'واحد ثبتی' else
                                 '|' + cx.get('reg_unit', '') if it['label'] in ('بخش ثبتی', 'ناحیه ثبتی') else '')
            self._learn(key, opts)
            if idx is None:
                return False, 'گزینه «%s» در لیست سامانه نبود (گزینه‌ها: %s)' % (val, '، '.join(_clean_opts(opts)[:8]) or 'خالی')
            chosen = opts[idx]
            loc = fr.locator('[data-sm="%s"]' % info['id'])
            try: loc.select_option(index=idx, timeout=5000)
            except Exception: self._js(fr, '([i,k])=>__sm.setSel(i,k)', [info['id'], idx])
            self._settle(page)
            got = self._js(fr, '(i)=>__sm.getVal(i)', info['id'])
            if norm(got) != norm(chosen):
                self._js(fr, '([i,k])=>__sm.setSel(i,k)', [info['id'], idx])       # second try: plain events
                self._settle(page)
                got = self._js(fr, '(i)=>__sm.getVal(i)', info['id'])
                if norm(got) != norm(chosen): return False, 'انتخاب ثبت نشد'
            if it['label'] == 'استان': cx['province'] = chosen
            if it['label'] == 'واحد ثبتی': cx['reg_unit'] = chosen
            return True, chosen
        if info.get('ro'):
            return False, 'فیلد فقط‌خواندنی است'
        got = self._js(fr, '([i,v])=>__sm.setText(i,v)', [info['id'], val])
        a, b = norm(got), norm(val)
        if a != b and re.sub(r'\D', '', a) != re.sub(r'\D', '', b) and b not in a:
            return False, 'مقدار ثبت نشد (سامانه: «%s»)' % (got or '')[:30]
        return True, ''

    def fill_items(self, page, ctx, items):
        details, cx = [], {}
        try: page.bring_to_front()
        except Exception: pass
        for it in items:
            if self.stop_ev.is_set() and self.st.get('running'): raise Stopped()
            try:
                if it.get('kind') == 'place':
                    ok, why = self._retry(page, lambda: self._fill_place(page, ctx, it))
                else:
                    ok, why = self._retry(page, lambda: self._fill_one(page, it, cx))
            except Stopped: raise
            except Exception as e:
                ok, why = False, 'خطا: ' + str(e)[:80]
            details.append({'label': it['label'], 'ok': ok, 'why': '' if ok else why})
        bad = [d for d in details if not d['ok']]
        res = {'ok': True, 'filled': len(details) - len(bad), 'missing': [d['label'] + ' — ' + d['why'] for d in bad],
               'details': details, 'learned': self.pop_learned()}
        if bad: res['debug'] = self._debug(page)
        return res

    # ---------------- "محل صدور": small window (or modal) with country/province/county/bakhsh/city + «انتخاب»
    def _fill_place(self, page, ctx, it):
        p = it['parts']
        fr, info = self._find(page, {'label': it['label']})
        if not info: return False, 'در صفحه پیدا نشد'
        before = list(ctx.pages)
        loc = fr.locator('[data-sm="%s"]' % info['id'])
        try:
            loc.click(timeout=4000)
        except Exception:
            try: self._js(fr, '(i)=>{const c=document.querySelector(\'[data-sm="\'+i+\'"]\');c.focus();c.click()}', info['id'])
            except Exception: pass
        levels = [('کشور', 'ایران'), ('استان', p.get('province')), ('شهرستان', p.get('county')), ('بخش', p.get('bakhsh')), ('شهر', p.get('city'))]

        def locate():
            new = [x for x in ctx.pages if x not in before and not x.is_closed()]
            if new:
                pg = new[-1]
                self._hook(pg)
                try: pg.wait_for_load_state('domcontentloaded', timeout=8000)
                except Exception: pass
                return pg, None
            for f in self._frames(page):
                try:
                    r = self._js(f, '()=>__sm.findRoot(["کشور","شهرستان"])')
                except Exception:
                    r = None
                if r: return page, (f, r)
            return None
        got = self.wait_for(locate, 8, 0.4)
        if not got:
            return False, 'پنجره‌ی انتخاب محل صدور باز نشد'
        pop, scope = got
        root = scope[1] if scope else None
        frs = [scope[0]] if scope else self._frames(pop)
        path = []
        for lab, want in levels:
            if not want: continue

            def attempt(lab=lab, want=want):
                for f in frs:
                    try:
                        inf = self._js(f, '(s)=>__sm.mark(s)', {'label': lab, 'root': root})
                    except Exception:
                        continue
                    if not inf or inf['tag'] != 'SELECT': continue
                    i = best_idx(inf['opts'], want)
                    if i is not None: return f, inf, i
                return None
            r = self.wait_for(attempt, 10, 0.5)
            if not r:
                try:
                    f0 = frs[0]
                    inf = self._js(f0, '(s)=>__sm.mark(s)', {'label': lab, 'root': root})
                    if inf and inf.get('opts'): self._learn('ج|' + lab + ('|' + '|'.join(path) if path else ''), inf['opts'])
                except Exception: pass
                return False, 'در پنجره‌ی محل صدور «%s» پیدا نشد (%s)' % (want, lab)
            f, inf, i = r
            self._learn('ج|' + lab + ('|' + '|'.join(path) if path else ''), inf['opts'])
            try: f.locator('[data-sm="%s"]' % inf['id']).select_option(index=i, timeout=5000)
            except Exception: self._js(f, '([a,b])=>__sm.setSel(a,b)', [inf['id'], i])
            path.append(inf['opts'][i])
            self._settle(pop, 700)
        def is_open():
            if pop is not page: return not pop.is_closed()
            for f in frs:
                try:
                    if self._js(f, '()=>__sm.findRoot(["کشور","شهرستان"])'): return True
                except Exception: pass
            return False

        def press():
            for loose in (False, True):          # exact text first, then any visible element containing the text
                for f in frs:
                    try:
                        b = self._js(f, '([t,o])=>__sm.markBtn(t,o)', [['انتخاب'] + CONFIRM_TEXTS[1:], {'root': root, 'has': loose}])
                    except Exception:
                        continue
                    if not b: continue
                    loc = f.locator('[data-sm="%s"]' % b['id'])
                    for how in ('normal', 'force', 'js'):
                        try:
                            if how == 'normal': loc.click(timeout=4000)
                            elif how == 'force': loc.click(timeout=3000, force=True)
                            else: loc.evaluate('e => e.click()')
                            return True
                        except Exception: continue
            return False
        if not press(): return False, 'دکمه‌ی «انتخاب» در پنجره‌ی محل صدور پیدا نشد'
        t0 = time.time()
        while is_open() and time.time() - t0 < 4: time.sleep(0.3)
        if is_open():                            # still open: press once more, then Playwright's own text search
            press(); time.sleep(1.2)
            if is_open():
                for f in frs:
                    try:
                        l = f.get_by_text(re.compile(r'^\s*انتخاب\s*$')).last
                        if l.count(): l.click(timeout=3000, force=True); break
                    except Exception: pass
                time.sleep(1.0)
        self._settle(page, 600)
        fr2, inf2 = self._find(page, {'label': it['label']})
        v = ''
        if inf2:
            v = inf2.get('val', '')
        if not v: return False, 'پس از انتخاب، مقدار محل صدور در فرم نشست'
        return True, v

    # ============================================================ automatic flow
    def _run_auto(self, ctx, cmd):
        phases = ['form', 'wait', 'rep', 'docs', 'print']
        start = cmd.get('start', 'form')
        self.last_cmd = {k: v for k, v in cmd.items() if k not in ('type',)}
        if not cmd.get('resume'): self.done_docs = set()
        for ph in phases[phases.index(start):]:
            self.st['resume'] = ph
            if self.stop_ev.is_set(): raise Stopped()
            page = self._portal_page(ctx, cmd)
            if not page:
                self.log('صفحه سامانه ثبت در مرورگر ربات باز نیست. اول «باز کردن سامانه ثبت» را بزنید.', awaiting=False, error='no page')
                return
            getattr(self, 'ph_' + ph)(ctx, page, cmd)
            if self.st.get('error'): return
        self.st['resume'] = ''
        self.log('پایان. مرحله «مرسوله پستی» را خودتان انجام دهید.', phase='end', awaiting=False)

    def _fail(self, page, msg):
        d = self._debug(page) if page else ''
        self.log(msg, awaiting=False, error=msg)
        if d: self.st['log'].append('   ' + d[:400])

    def _click_next(self, page, what):
        fr, b = self._btn(page, NEXT_TEXTS)
        if not b:
            self._fail(page, 'دکمه‌ی «مرحله بعد» در %s پیدا نشد.' % what)
            return False
        sig = self._sig(page)
        fr.locator('[data-sm="%s"]' % b['id']).click(timeout=6000)
        self.log('«%s» زده شد.' % b['text'])
        self.wait_for(lambda: self._sig(page) != sig, 20, 0.7)
        self._settle(page, 700)
        return True

    # ---- phase 1: identity + property
    def ph_form(self, ctx, page, cmd):
        self.log('پر کردن فرم هویت و ملک…', phase='form')
        res = self.fill_items(page, ctx, cmd.get('items') or [])
        self.st['details'] = res['details']
        self.learned.update(res.get('learned') or {})
        if res['missing']:
            self.log('%d مورد پر نشد: %s' % (len(res['missing']), ' | '.join(res['missing'])[:600]))
        else:
            self.log('همه‌ی فیلدها پر شد (%d مورد).' % res['filled'])
        try:
            page.bring_to_front()
            page.evaluate('window.scrollTo(0, document.body.scrollHeight)')
        except Exception: pass

    def ph_wait(self, ctx, page, cmd):
        try: page.bring_to_front()
        except Exception: pass
        self.log('منتظر شما: کد امنیتی (کپچا) را وارد کنید و «ثبت و ادامه» را بزنید. بعد از رفتن به مرحله‌ی بعد، ربات خودکار ادامه می‌دهد.', phase='captcha', awaiting=True)
        cnt = [0]

        def gone():
            cnt[0] = cnt[0] + 1 if not self._form_visible(page) else 0
            return cnt[0] >= 2
        seen = {}

        def done():
            if gone(): return True
            t = self._popup_text(page)
            if t: seen['t'] = t; return True
            return False
        if not self.wait_for(done, 45 * 60, 1.0):
            self.log('زمان انتظار برای ادامه تمام شد.', awaiting=False, error='timeout'); return
        if seen.get('t'):
            self._handle_registered(page, cmd, seen['t'])
        else:
            self.log('وارد مرحله‌ی بعد شد. (پنجره‌ی کد ورود دیده نشد؛ کد را خودتان در پرونده ذخیره کنید.)', awaiting=False)
        self._settle(page, 800)

    # ---- the small "registered" popup that shows the login code
    _DIG = str.maketrans('۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩', '01234567890123456789')

    @classmethod
    def _nt(cls, t):
        """normalise text of the portal: Arabic yeh/kaf, Persian digits, zero-width chars"""
        return (t or '').translate(_AR).translate(cls._DIG).replace('\u200c', ' ').replace('\u200f', '').replace('\u200e', '')

    def _popup_text(self, page):
        """the small window «درخواست شما با شماره … در سامانه ثبت گردید» (buttons: چاپ / صفحه بعدی)"""
        for fr in self._frames(page):
            try:
                t = fr.evaluate("() => document.body ? document.body.innerText : ''") or ''
                btns = self._js(fr, '()=>__sm.clickables()') or []
            except Exception: continue
            t = self._nt(t)
            has_btn = any('صفحه بعدی' in self._nt(b) or 'صفحه بعد' == self._nt(b).strip() for b in btns)
            if re.search(r'\d{6,}', t) and (re.search(r'ثبت\s*(گردید|شد)|شماره\s*ورود', t) and has_btn or re.search(r'در\s*سامانه\s*ثبت\s*(گردید|شد)', t)):
                return t
        return None

    def _handle_registered(self, page, cmd, text):
        text = self._nt(text)
        m = re.search(r'با\s*شماره\s*(\d{6,})', text) or re.search(r'شماره\s*ورود[^0-9]{0,20}(\d{6,})', text) or re.search(r'(\d{8,})', text)
        code = m.group(1) if m else ''
        if code:
            try:
                if self.on_code: self.on_code(cmd.get('case_id'), cmd.get('prop_id'), code, '')
                self.log('ثبت شد. شماره ورود «%s» در پرونده (بخش کد ورود) ذخیره شد.' % code, awaiting=False)
            except Exception as e:
                self.log('شماره ورود «%s» خوانده شد ولی ذخیره نشد: %s' % (code, str(e)[:100]), awaiting=False)
        else:
            self.log('پنجره‌ی ثبت دیده شد ولی شماره ورود را نتوانستم بخوانم. آن را خودتان در پرونده بنویسید و «صفحه بعدی» را بزنید.', awaiting=True)
            self.wait_for(lambda: not self._popup_text(page), 30 * 60, 1.0)
            self.log('ادامه…', awaiting=False); return
        sig = self._sig(page)
        clicked = self._click_text(page, ['صفحه بعدی', 'صفحه بعد', 'مرحله بعدی', 'مرحله بعد'])
        if not clicked:
            self._fail(page, 'دکمه‌ی «صفحه بعدی» در پنجره پیدا نشد. دکمه‌های دیده‌شده: ' + (self._clickables(page) or '—'))
            return
        self.log('«%s» (در پنجره) زده شد.' % clicked)
        self.wait_for(lambda: self._sig(page) != sig or not self._popup_text(page), 20, 0.7)

    # ---- phase 2: representative page: nothing to edit, just next
    def ph_rep(self, ctx, page, cmd):
        self.log('مرحله‌ی نماینده — رفتن به مرحله‌ی بعد…', phase='rep', awaiting=False)
        if self._form_visible(page):
            self._fail(page, 'هنوز در صفحه‌ی فرم هستید؛ اول «ثبت و ادامه» را بزنید.'); return
        self._settle(page, 900)
        self._click_next(page, 'مرحله‌ی نماینده')

    # ---- phase 3: documents
    def _has_file(self, page):
        for fr in self._frames(page):
            try:
                if self._js(fr, '()=>__sm.fileCount()'): return True
            except Exception: pass
        return False

    def _upload_one(self, page, d):
        keys = DOC_KEYS[d['cat']]
        sel = None
        for fr in self._frames(page):
            try: lst = self._js(fr, '()=>__sm.listSelects()')
            except Exception: continue
            for s in lst:
                for k in keys:
                    kn = norm(k)
                    for i, o in enumerate(s['opts']):
                        if kn and kn in norm(o):
                            sel = (fr, s, i); break
                    if sel: break
                if sel: break
            if sel: break
        if not sel:
            return False, 'در لیست نوع مدرک سامانه گزینه‌ی «%s» پیدا نشد' % d['name']
        fr, s, i = sel
        loc = fr.locator('[data-sm="%s"]' % s['id'])
        try: loc.select_option(index=i, timeout=5000)
        except Exception: self._js(fr, '([a,b])=>__sm.setSel(a,b)', [s['id'], i])
        self._settle(page, 700)
        fid = None
        for f2 in [fr] + [x for x in self._frames(page) if x is not fr]:
            try: fid = self._js(f2, '([a])=>__sm.markFile({after:a})', [s['id']])
            except Exception: fid = None
            if fid: fr = f2; break
        if not fid:
            return False, 'دکمه‌ی انتخاب فایل (Choose file) پیدا نشد'
        fr.locator('[data-sm="%s"]' % fid).set_input_files(d['path'])
        self.log('فایل «%s» (%d کیلوبایت) انتخاب شد.' % (d['name'], round(os.path.getsize(d['path']) / 1024)))
        before = set()
        try: before = set(self._js(fr, '()=>__sm.alerts()'))
        except Exception: pass
        clicked = self._click_text(page, SAVE_TEXTS, first_frame=fr, after=fid)
        if not clicked:
            return False, 'دکمه‌ی «ذخیره مدارک» پیدا نشد. دکمه‌های دیده‌شده در صفحه: ' + (self._clickables(page) or '—')
        self.log('روی «%s» کلیک شد.' % clicked)
        self._settle(page, 1500)
        try: after = [a for a in self._js(fr, '()=>__sm.alerts()') if a not in before]
        except Exception: after = []
        if after: return False, 'سامانه پیام داد: ' + ' / '.join(after)[:160]
        return True, ''

    def ph_docs(self, ctx, page, cmd):
        self.log('مرحله‌ی بارگذاری مدارک…', phase='docs', awaiting=False)
        docs = cmd.get('docs') or []
        if not docs:
            self._fail(page, 'مدرک آماده‌ای برای بارگذاری نیست (عنوان مدارک را شناسنامه/کارت ملی، سند، نقشه بگذارید).'); return
        if not self.wait_for(lambda: self._has_file(page), 40, 1.0):
            self._fail(page, 'صفحه‌ی بارگذاری مدارک (دکمه‌ی انتخاب فایل) پیدا نشد.'); return
        for d in docs:
            if d['name'] in self.done_docs:
                self.log('«%s» قبلاً بارگذاری شده؛ رد شد.' % d['name']); continue
            ok, why = self._retry(page, lambda d=d: self._upload_one(page, d))
            if not ok:
                self._fail(page, 'بارگذاری «%s» انجام نشد: %s' % (d['name'], why)); return
            self.done_docs.add(d['name'])
            self.log('«%s» ذخیره شد.' % d['name'])
        self._click_next(page, 'مرحله‌ی مدارک')
        self.log('در مرحله‌ی پرداخت هستید. پرداخت را خودتان انجام دهید؛ ربات منتظر مرحله‌ی چاپ می‌ماند.', phase='pay', awaiting=True)

    # ---- phase 4: print -> keep PDF in the case -> next
    def ph_print(self, ctx, page, cmd):
        self.log('منتظر رسیدن به مرحله‌ی چاپ (بعد از پرداخت)…', phase='pay', awaiting=True)
        found = self.wait_for(lambda: self._btn(page, ['چاپ'], starts=True)[1] and True, 60 * 60, 1.5)
        if not found:
            self.log('زمان انتظار برای مرحله‌ی چاپ تمام شد.', awaiting=False, error='timeout'); return
        self.log('مرحله‌ی چاپ.', phase='print', awaiting=False)
        self._settle(page, 800)
        for fr in self._frames(page):                                   # the "I agree..." tick(s)
            try:
                ids = self._js(fr, '()=>__sm.markChecks()')
                for i in ids: fr.locator('[data-sm="%s"]' % i).check(timeout=4000)
                if ids: self.log('تیک موافقت زده شد.')
            except Exception: pass
        pdfs, popups = [], []
        before = list(ctx.pages)
        ctx.on('response', lambda r: pdfs.append(r) if 'application/pdf' in (r.headers.get('content-type', '') or '') else None)
        try: page.evaluate('window.__smCapture=true')
        except Exception: pass
        fr, b = self._btn(page, ['چاپ'], starts=True)
        if not b:
            self._fail(page, 'دکمه‌ی چاپ پیدا نشد.'); return
        fr.locator('[data-sm="%s"]' % b['id']).click(timeout=6000)
        self.log('«چاپ» زده شد؛ گرفتن پیش‌نمایش…')
        self.wait_for(lambda: [x for x in ctx.pages if x not in before] or pdfs, 8, 0.4)
        self._settle(page, 1200)
        pdf = None
        for r in pdfs:
            try:
                bd = r.body()
                if bd[:4] == b'%PDF': pdf = bd; break
            except Exception: pass
        if pdf is None:
            news = [x for x in ctx.pages if x not in before and not x.is_closed()]
            target = news[-1] if news else page
            self._hook(target)
            try: target.wait_for_load_state('load', timeout=8000)
            except Exception: pass
            try:
                html = None
                for f in self._frames(target):
                    try:
                        h = self._js(f, '()=>__sm.snapshot()')
                        if h and (html is None or len(h) > len(html)): html = h
                    except Exception: pass
                if not html: raise RuntimeError('محتوای صفحه‌ی چاپ خوانده نشد')
                if not self.html_to_pdf: raise RuntimeError('تبدیل به PDF در دسترس نیست')
                pdf = self.html_to_pdf(html)
            except Exception as e:
                self._reset_capture(ctx)
                self._fail(page, 'ساخت PDF فرم ثبت اولیه ناموفق بود: %s. به مرحله‌ی بعد نمی‌روم؛ پیش‌نمایش را دستی ذخیره کنید.' % str(e)[:150]); return
        self._reset_capture(ctx)
        try:
            did = self.on_pdf(pdf, cmd.get('case_id'), cmd.get('prop_id')) if self.on_pdf else None
        except Exception as e:
            self._fail(page, 'ذخیره‌ی PDF در پرونده انجام نشد: %s. به مرحله‌ی بعد نمی‌روم.' % str(e)[:150]); return
        if not did:
            self._fail(page, 'ذخیره‌ی PDF در پرونده انجام نشد. به مرحله‌ی بعد نمی‌روم.'); return
        self.log('«فرم ثبت اولیه» (PDF) در پرونده ذخیره شد. پیش‌نمایش باز می‌ماند تا خودتان هم چاپ کنید.')
        try: page.bring_to_front()
        except Exception: pass
        if self._click_next(page, 'مرحله‌ی چاپ'):
            self.log('به مرحله‌ی مرسوله‌ی پستی رسید؛ آن را خودتان ثبت کنید.', phase='end', awaiting=False)

    def _reset_capture(self, ctx):
        for pg in list(ctx.pages):
            try: pg.evaluate('()=>{window.__smCapture=false;window.__smHold=false}')
            except Exception: pass

    # ============================================================ natural-resources inquiry robot
    # Everything here finds things by their visible Persian text (labels / buttons / option texts), like the registry robot.
    # When something cannot be found or filled, the robot does NOT guess: it stops, says what is wrong and waits for «ادامه».
    @staticmethod
    def county_name(raw):
        s = str(raw or '').strip()
        for _ in range(3):
            s = re.sub(r'^\s*(حوزه\s*ثبت\s*(ملک|ی)?|حوزه|شهرستان)\s*', '', s)
        return s.strip()

    def _nr_js(self, fr, expr, arg=None):
        fr.evaluate(LIB_JS); fr.evaluate(NR_JS)
        return fr.evaluate(expr, arg) if arg is not None else fr.evaluate(expr)

    def _ask(self, page, msg, timeout=60 * 60):
        """stop and wait until the person fixes something by hand and presses «ادامه» (or stops the robot)"""
        self.go_ev.clear()
        self.st['ask'] = True
        try: page.bring_to_front()
        except Exception: pass
        self.log(msg, awaiting=True)
        ok = self.wait_for(lambda: self.go_ev.is_set(), timeout, 0.7)
        self.st['ask'] = False
        self.go_ev.clear()
        self.log('ادامه…', awaiting=False)
        return bool(ok)

    def _has_text(self, page, words):
        W = [norm(w) for w in words if norm(w)]
        for fr in self._frames(page):
            try: t = norm(fr.evaluate("() => document.body ? document.body.innerText : ''") or '')
            except Exception: continue
            if any(w in t for w in W): return True
        return False

    def _nr_click(self, page, texts, what, wait=15, optional=False):
        got = self.wait_for(lambda: self._click_text(page, texts), wait, 1.0)
        if got:
            self.log('«%s» زده شد.' % got)
            self._settle(page, 900)
            return True
        if not optional:
            self._fail(page, 'دکمه‌ی «%s» پیدا نشد. دکمه‌های دیده‌شده: %s' % (what, self._clickables(page) or '—'))
        return False

    def _nr_select(self, fr, s, i):
        loc = fr.locator('[data-sm="%s"]' % s['id'])
        try: loc.select_option(index=i, timeout=5000)
        except Exception: self._js(fr, '([a,b])=>__sm.setSel(a,b)', [s['id'], i])
        self._settle(page=fr.page, ms=900)

    def _nr_choose(self, page, tokens, labels=(), query='', timeout=20, prefer_end='', first=False):
        """choose an option whose text contains ALL tokens: a normal <select> (found by its options, so no label is needed),
        else a custom search drop-down opened next to one of `labels`. Returns the chosen text or None."""
        T = [norm(t) for t in tokens if norm(t)]
        PE = norm(prefer_end)
        t0, last_custom = time.time(), 0

        def native():
            best = None
            for fr in self._frames(page):
                try: lst = self._js(fr, '()=>__sm.listSelects()')
                except Exception: continue
                for s in lst:
                    ms = [(0 if (PE and norm(o).endswith(PE)) else 1, len(norm(o)), i) for i, o in enumerate(s['opts']) if T and all(t in norm(o) for t in T)]
                    if ms:
                        m = min(ms)
                        if best is None or m < best[0]: best = (m, fr, s, m[2])
            return best
        while time.time() - t0 < timeout:
            if self.stop_ev.is_set(): raise Stopped()
            r = native()
            if r:
                _, fr, s, i = r
                self._nr_select(fr, s, i)
                return s['opts'][i]
            if labels and time.time() - t0 > 2 and time.time() - last_custom > 5:
                last_custom = time.time()
                got = self._nr_custom(page, labels, query or ' '.join(tokens), tokens, first)
                if got: return got
            time.sleep(0.8)
        return None

    def _nr_custom(self, page, labels, query, tokens, first=False):
        """custom drop-down (Vuetify & co): open it next to its label, click the matching item; if the list does not show it, type the
        search text(s) (`query` may be a list: tried one after the other) and look again. first=True: take the first real item of the list."""
        queries = list(query) if isinstance(query, (list, tuple)) else [query]

        def pick_option():
            for f2 in self._frames(page):
                try: opts = self._nr_js(f2, '([w,o])=>__nr.options(w,o)', [list(tokens), bool(first)])
                except Exception: continue
                for o in opts:
                    if first and norm(o['text']).startswith('انتخاب'): continue
                    try:
                        f2.locator('[data-nr="%s"]' % o['id']).click(timeout=3000)
                        self._settle(page, 900)
                        return o['text']
                    except Exception: continue
            return None
        for lab in labels:
            for fr in self._frames(page):
                try: tid = self._nr_js(fr, '(l)=>__nr.triggerNear(l)', lab)
                except Exception: continue
                if not tid: continue
                loc = fr.locator('[data-nr="%s"]' % tid)
                try: loc.click(timeout=3000)
                except Exception:
                    try: loc.click(timeout=2000, force=True)
                    except Exception: continue
                time.sleep(0.9)
                got = pick_option()
                if got: return got
                for q in queries:
                    if not q: continue
                    try:
                        page.keyboard.press('Control+A'); page.keyboard.press('Backspace')      # clear the previous search text
                        page.keyboard.type(q, delay=60)
                    except Exception: pass
                    time.sleep(1.5)
                    got = pick_option()
                    if got: return got
                try: page.keyboard.press('Escape')
                except Exception: pass
        return None

    def _nr_text(self, page, labels, value):
        """type `value` into the box called one of `labels` (label text first, then placeholder / aria-label)"""
        for lab in labels:
            try:
                ok, why = self._fill_one(page, {'label': lab, 'value': str(value), 'prefix': True}, {})
                if ok: return True
            except Stopped: raise
            except Exception: pass
        for lab in labels:
            for fr in self._frames(page):
                for getter in (fr.get_by_placeholder, fr.get_by_label):
                    try:
                        loc = getter(re.compile(self._rx(lab))).first
                        if loc.count() and loc.is_visible():
                            loc.fill(str(value), timeout=3000)
                            return True
                    except Exception: continue
        return False

    def _nr_field(self, page, labels, value, first_if_missing=False, dep=True, kind='select'):
        """one field of the plot form.
        kind='select': a native <select> (found by its label) or a custom drop-down list (opened next to its label) -> the item containing `value`
        kind='text'  : a text box; kind='either': text box first (e.g. «تعداد»), then drop-down.
        Dependent lists (county after province ...) are waited for when dep=True."""
        wait = 12 if dep else 5
        t0 = time.time()
        while True:
            for lab in labels:
                try: fr, info = self._find(page, {'label': lab, 'prefix': True})
                except Exception: fr, info = None, None
                tag = (info or {}).get('tag')
                if tag == 'SELECT' and kind != 'text':
                    try:
                        ok, why = self._fill_one(page, {'label': lab, 'value': str(value), 'prefix': True, 'dep': dep}, {})
                        if ok: return True
                    except Stopped: raise
                    except Exception: pass
                    if first_if_missing:
                        real = [(i, o) for i, o in enumerate(info['opts']) if o in _clean_opts(info['opts'])]
                        if real:
                            self._nr_select(fr, {'id': info['id']}, real[0][0])
                            self.log('در «%s» گزینه‌ی «%s» انتخاب شد (گزینه‌ی «%s» نبود).' % (lab, real[0][1], value)); return True
                elif kind in ('text', 'either') and tag in ('INPUT', 'TEXTAREA'):
                    try:
                        ok, why = self._fill_one(page, {'label': lab, 'value': str(value), 'prefix': True}, {})
                        if ok: return True
                    except Stopped: raise
                    except Exception: pass
            if kind == 'text':
                if self._nr_text(page, labels, value): return True
            else:
                got = self._nr_custom(page, labels, [str(value)], [str(value)])
                if got: return True
                if first_if_missing:
                    got = self._nr_custom(page, labels, [], [], first=True)
                    if got:
                        self.log('در «%s» گزینه‌ی «%s» انتخاب شد (گزینه‌ی «%s» نبود).' % (labels[0], got, value)); return True
            if time.time() - t0 >= wait: return False
            if self.stop_ev.is_set(): raise Stopped()
            time.sleep(1.2)

    def _nr_next(self, page, what, gone=None):
        """«تایید و ادامه»; if the page does not move on, tell the person what the page says and wait"""
        for attempt in range(3):
            sig = self._sig(page)
            if not self._nr_click(page, ['تایید و ادامه', 'تأیید و ادامه', 'تایید و ادامه ', 'ادامه'], 'تایید و ادامه (%s)' % what, wait=15, optional=(attempt > 0)):
                if attempt == 0: return False
            if self.wait_for(lambda: self._sig(page) != sig, 12, 0.7):
                self._settle(page, 1200)
                if not gone or not self._has_text(page, gone): return True
            msgs = []
            for fr in self._frames(page):
                try: msgs += self._js(fr, '()=>__sm.alerts()')
                except Exception: pass
            self._ask(page, 'بعد از «تایید و ادامه» صفحه جلو نرفت%s. مشکل را در مرورگر برطرف کنید (یا خودتان «تایید و ادامه» را بزنید) و «ادامه» را بزنید.' % ((' — پیام سامانه: ' + ' / '.join(dict.fromkeys(msgs))[:200]) if msgs else ''))
            if self._sig(page) != sig: self._settle(page, 700); return True
        self._fail(page, 'صفحه بعد از «تایید و ادامه» جلو نرفت (%s).' % what)
        return False

    # ---------------- the flow
    def _run_nr(self, ctx, cmd):
        start = cmd.get('start', 'login')
        self.last_cmd = {k: v for k, v in cmd.items() if k != 'type'}
        for ph in NR_PHASES[NR_PHASES.index(start):]:
            self.st['resume'] = ph
            if self.stop_ev.is_set(): raise Stopped()
            page = self._nr_page(ctx, cmd)
            if not page:
                self.log('صفحه‌ی سامانه‌ی استعلام در مرورگر ربات باز نیست. اول «باز کردن سامانه استعلام» را بزنید.', awaiting=False, error='no page')
                return
            self.log('مرحله‌ی «%s»…' % NR_PHASE_FA[ph], phase='nr-' + ph)
            getattr(self, 'nr_' + ph)(ctx, page, cmd)
            if self.st.get('error'): return
        self.st['resume'] = ''
        self.log('پایان. استعلام ثبت شد و کد رهگیری در پرونده ذخیره شد.', phase='end', awaiting=False)

    def _nr_read(self, page, labels):
        """the text a field shows right now (selected option / typed value); '' when empty or not found"""
        for lab in labels:
            for fr in self._frames(page):
                try: v = self._nr_js(fr, '(l)=>__nr.valueNear(l)', lab)
                except Exception: continue
                if v: return v
        return ''

    def _nr_state(self, page, labels):
        for lab in labels:
            for fr in self._frames(page):
                try: st = self._nr_js(fr, '(l)=>__nr.fieldState(l)', lab)
                except Exception: continue
                if st: return st.get('value') or '', bool(st.get('error'))
        return '', False

    def _nr_choose_file(self, page, do_click, path, what):
        """do_click() presses the upload button; the file dialog that opens is answered with `path` (no real dialog appears)"""
        try:
            with page.expect_file_chooser(timeout=10000) as fc:
                do_click()
            fc.value.set_files(path)
            self.log('«%s»: فایل «%s» انتخاب شد.' % (what, os.path.basename(path)))
            return True
        except Stopped: raise
        except Exception as e:
            self.log('«%s»: پنجره‌ی انتخاب فایل باز نشد (%s).' % (what, str(e)[:60]))
            return False

    def _nr_page(self, ctx, cmd):
        pg = self._nr_pg
        try:
            if pg is not None and not pg.is_closed():
                self._hook(pg); return pg
        except Exception: pass
        self._nr_pg = None
        return self._portal_page(ctx, cmd)

    def _mobile_box(self, page):
        for fr in self._frames(page):
            try:
                tid = self._nr_js(fr, '()=>__nr.mobileBox()')
                if tid: return fr, tid
            except Exception: pass
        return None

    # 1) open the people's gate, stop at the mobile-number box (login is done by hand: SMS code)
    def _logged_in(self, page):
        """inside the portal after login: the welcome window / «ثبت درخواست» button exist and no login box or landing button is left.
        (Do NOT look for the words «ثبت درخواست» in the page text: the news ticker of the landing page has them too.)"""
        if self._has_text(page, ['درگاه متقاضیان مردمی']) or self._mobile_box(page): return False
        fr, b = self._btn(page, ['بستن', 'ثبت درخواست'])
        return bool(b)

    def nr_login(self, ctx, page, cmd):
        try: page.bring_to_front()
        except Exception: pass
        before = set(ctx.pages)
        if self._has_text(page, ['درگاه متقاضیان مردمی']):
            if not self._nr_click(page, ['درگاه متقاضیان مردمی', 'متقاضیان مردمی'], 'درگاه متقاضیان مردمی', wait=25): return
            time.sleep(1.5)
            new = [p for p in ctx.pages if p not in before and not p.is_closed()]
            if new:                                           # the gate opened in a new tab: continue there
                self._nr_pg = page = new[-1]
                self._hook(page)
                try: page.bring_to_front(); page.wait_for_load_state('domcontentloaded', timeout=15000)
                except Exception: pass
                self.log('درگاه در تب جدید باز شد.')
            self._settle(page, 1200)
        elif self._logged_in(page) and not self._mobile_box(page):
            self.log('به نظر می‌رسد قبلاً وارد شده‌اید؛ ادامه می‌دهم.'); return
        box = self.wait_for(lambda: self._mobile_box(page), 20, 1.0)
        if box:
            try: box[0].locator('[data-nr="%s"]' % box[1]).click(timeout=3000)
            except Exception: pass
        else:
            self.log('کادر شماره موبایل را پیدا نکردم؛ خودتان وارد شوید.')
        self.go_ev.clear()
        self.st['ask'] = True
        self.log('منتظر شما: شماره موبایل را وارد کنید، کد پیامک‌شده را بزنید و وارد شوید. بعد از ورود ربات خودکار ادامه می‌دهد (یا خودتان «ادامه» را بزنید).', awaiting=True)
        cnt = [0]

        def logged():
            if self.go_ev.is_set(): return True
            cnt[0] = cnt[0] + 1 if self._logged_in(page) else 0
            return cnt[0] >= 2
        got = self.wait_for(logged, 30 * 60, 1.0)
        self.st['ask'] = False; self.go_ev.clear()
        if not got:
            self.log('زمان انتظار برای ورود تمام شد.', awaiting=False, error='timeout'); return
        self.log('وارد سامانه شدید.', awaiting=False)
        self._settle(page, 900)

    # 2) close the welcome window, «ثبت درخواست», accept the terms
    def nr_req(self, ctx, page, cmd):
        self._nr_click(page, ['بستن'], 'بستن', wait=8, optional=True)
        if not self._nr_click(page, ['ثبت درخواست'], 'ثبت درخواست', wait=25): return
        terms = ['شرایط فوق را می‌پذیرم', 'شرایط فوق را میپذیرم', 'شرایط فوق را قبول', 'شرایط فوق']
        if not self._nr_click(page, terms, 'شرایط فوق را می‌پذیرم', wait=20, optional=True):
            ticked = 0
            for fr in self._frames(page):
                try:
                    for i in self._js(fr, '()=>__sm.markChecks()'):
                        fr.locator('[data-sm="%s"]' % i).check(timeout=3000); ticked += 1
                except Exception: pass
            if ticked: self.log('تیک پذیرش شرایط زده شد.')
            if not self._nr_click(page, ['ادامه', 'تایید و ادامه', 'مرحله بعد'], 'ادامه بعد از شرایط', wait=6, optional=True) and not ticked:
                self._fail(page, 'گزینه‌ی «شرایط فوق را می‌پذیرم» پیدا نشد. دکمه‌های دیده‌شده: ' + (self._clickables(page) or '—')); return

    # 3) service: «خدمات - استعلام», sub-service, مرجع مستعلم, letter number + date
    def nr_service(self, ctx, page, cmd):
        pl = cmd['plot']
        r = self._nr_choose(page, ['خدمت استعلام'], labels=['نوع خدمت'], timeout=30) or self._nr_choose(page, ['خدمات استعلام'], labels=['نوع خدمت'], timeout=4)
        if not r: self._fail(page, 'در لیست نوع خدمت گزینه‌ی «خدمت - استعلام» پیدا نشد.'); return
        self.log('نوع خدمت: «%s».' % r)
        sub = cmd.get('sub') or 'صدور گواهی ملی و مستثنیات'
        r = self._nr_choose(page, [sub], labels=['زیر مجموعه خدمت', 'زیرمجموعه خدمت'], timeout=25)
        if not r:
            self._fail(page, 'در «زیر مجموعه خدمت» گزینه‌ی دارای «%s» پیدا نشد. (متن را در تنظیمات تغییر دهید.)' % sub); return
        self.log('زیرمجموعه خدمت: «%s».' % r)
        county = self.county_name(pl.get('county'))
        r = self._nr_choose(page, ['منابع طبیعی شهرستان'], labels=['مرجع مستعلم'], query=['منابع طبیعی شهرستان'], timeout=30)      # exactly this item, no county name appended
        if not r:
            self._ask(page, 'در «مرجع مستعلم» گزینه‌ی «منابع طبیعی شهرستان» پیدا نشد. آن را خودتان انتخاب کنید و «ادامه» را بزنید.')
        else: self.log('مرجع مستعلم: «%s».' % r)
        bad = []
        if not self._nr_text(page, ['شماره نامه استعلام', 'شماره نامه'], cmd['letter_no']): bad.append('شماره نامه استعلام')
        if not self._nr_text(page, ['تاریخ نامه استعلام', 'تاریخ نامه'], cmd['letter_date']): bad.append('تاریخ نامه استعلام')
        if bad:
            self._ask(page, 'این کادرها خودکار پر نشد: %s. (شماره: %s — تاریخ: %s) خودتان پر کنید و «ادامه» را بزنید.' % ('، '.join(bad), cmd['letter_no'], cmd['letter_date']))
        else: self.log('شماره و تاریخ نامه‌ی استعلام وارد شد.')
        self._nr_next(page, 'خدمت و مرجع', ['مرجع مستعلم'])

    # 4) applicant: اصیل + area
    def nr_applicant(self, ctx, page, cmd):
        r = self._nr_choose(page, ['اصیل'], labels=['سمت متقاضی'], timeout=30)
        if not r: self._fail(page, 'در «سمت متقاضی» گزینه‌ی «اصیل» پیدا نشد.'); return
        self.log('سمت متقاضی: «%s».' % r)
        if not self._nr_text(page, ['مساحت موقعیت زمین', 'مساحت'], cmd['plot']['area']):
            self._ask(page, 'کادر «مساحت» خودکار پر نشد. مساحت (%s) را خودتان وارد کنید و «ادامه» را بزنید.' % cmd['plot']['area'])
        else: self.log('مساحت %s وارد شد.' % cmd['plot']['area'])
        self._nr_next(page, 'سمت متقاضی', ['سمت متقاضی'])

    # 5) KML (blue «بارگذاری فایل» button) + province / county / bakhsh / city (= the county chosen) / count / plate / document type / address
    def nr_plot(self, ctx, page, cmd):
        pl = cmd['plot']
        if not self.wait_for(lambda: self._has_text(page, ['بارگذاری فایل']), 45, 1.0):
            self._fail(page, 'دکمه‌ی آبی «بارگذاری فایل» (صفحه‌ی تعیین موقعیت زمین) پیدا نشد.'); return
        ok = self._nr_choose_file(page, lambda: self._click_text(page, ['بارگذاری فایل']), cmd['kml'], 'بارگذاری فایل KML')
        if not ok:                                                           # a plain <input type=file> instead of a dialog
            fid = None
            for fr in self._frames(page):
                try: fid = self._nr_js(fr, '()=>__nr.anyFile()')
                except Exception: fid = None
                if fid: fr.locator('[data-nr="%s"]' % fid).set_input_files(cmd['kml']); ok = True; break
        if not ok:
            self._ask(page, 'فایل KML خودکار بارگذاری نشد. آن را خودتان با دکمه‌ی «بارگذاری فایل» بارگذاری کنید و «ادامه» را بزنید.')
        else:
            self.log('منتظر خوانده‌شدن فایل KML…')
            got = self.wait_for(lambda: self._nr_read(page, ['مساحت پولیگون نهایی', 'مساحت پولیگون']), 90, 1.5)
            if got: self.log('KML خوانده شد (مساحت پولیگون: %s).' % got)
            else: self._ask(page, 'بعد از بارگذاری KML مساحت پولیگون نمایش داده نشد. صفحه را بررسی کنید و بعد «ادامه» را بزنید.')
        county = self.county_name(pl.get('county'))
        bad, chosen_county = [], county
        steps = [(['استان'], pl['province'], False, False, 'select'), (['شهرستان'], county, False, True, 'select'), (['بخش'], 'مرکزی', True, True, 'select'),
                 ('CITY', None, False, True, 'select'),
                 (['تعداد قطعات زمین متقاضی', 'تعداد قطعات'], '1', False, False, 'either'), (['شماره پلاک اصلی', 'پلاک اصلی'], pl['plate'], False, False, 'text'),
                 (['نوع سند'], 'سایر', False, False, 'select'), (['آدرس محلی زمین', 'آدرس محلی', 'آدرس'], pl['address'], False, False, 'text')]
        lists_broken = False
        for labels, val, first, dep, kd in steps:
            if self.stop_ev.is_set(): raise Stopped()
            city = labels == 'CITY'
            if city:                                          # «شهر یا آبادی» = whatever was chosen as «شهرستان»
                labels = ['شهر یا آبادی', 'شهر / آبادی', 'شهر/آبادی', 'شهر و یا آبادی', 'آبادی']; val = chosen_county
            if lists_broken and dep:
                bad.append('%s (%s)' % (labels[0], val)); continue
            ok = self._nr_field(page, labels, val, first, dep, kd)
            if ok: self.log('«%s» پر شد.' % labels[0])
            else:
                bad.append('%s (%s)' % (labels[0], val))
                if labels[0] in ('استان', 'شهرستان'):
                    lists_broken = True
                    self._ask(page, '«%s» خودکار انتخاب نشد (مقدار برنامه: %s). آن را خودتان انتخاب کنید و «ادامه» را بزنید؛ بقیه را ربات پر می‌کند.' % (labels[0], val))
                    lists_broken = False; bad.pop()
            if labels[0] == 'شهرستان':                        # read back what the portal shows now: that exact text goes into «شهر یا آبادی»
                shown = self._nr_read(page, ['شهرستان'])
                if shown: chosen_county = shown; self.log('شهرستان انتخاب‌شده: «%s».' % shown)
        if bad:
            self._ask(page, 'این موارد خودکار پر نشد: %s. خودتان پر کنید و «ادامه» را بزنید.' % ' | '.join(bad))
        self._nr_next(page, 'مشخصات قطعه', ['شماره پلاک اصلی'])

    # 6) documents: two rows with an upward-arrow button each. Letter first, wait until it is uploaded, then the sketch map.
    def nr_docs(self, ctx, page, cmd):
        if not self.wait_for(lambda: self._has_text(page, ['تصویر نامه استعلام', 'اسکن نقشه']), 45, 1.0):
            self._fail(page, 'صفحه‌ی بارگذاری مدارک (تصویر نامه‌ی استعلام / اسکن نقشه‌ی زمین) پیدا نشد.'); return
        rows = (('تصویر نامه‌ی استعلام', ['تصویر نامه استعلام', 'نامه استعلام'], cmd['letter']), ('اسکن نقشه‌ی زمین', ['اسکن نقشه زمین', 'اسکن نقشه', 'نقشه زمین'], cmd['map']))
        for title, labels, path in rows:
            if self.stop_ev.is_set(): raise Stopped()
            done = False; had_err_before = self._nr_state(page, labels)[1]
            self.log('«%s»: %s' % (title, 'خالی (قرمز)' if had_err_before else 'وضعیت کادر خوانده شد') + ' — حجم فایل %d کیلوبایت' % (os.path.getsize(path) // 1024))
            for lab in labels:
                for fr in self._frames(page):
                    try: bid = self._nr_js(fr, '(l)=>__nr.btnNear(l)', lab)
                    except Exception: bid = None
                    if not bid: continue
                    loc = fr.locator('[data-nr="%s"]' % bid)
                    if self._nr_choose_file(page, lambda loc=loc: loc.click(timeout=5000), path, title): done = True; break
                if done: break
            if not done:                                          # a plain file input as the last resort
                fid = None
                for fr in self._frames(page):
                    try: fid = self._nr_js(fr, '(w)=>__nr.fileByRow(w)', labels)
                    except Exception: fid = None
                    if fid: fr.locator('[data-nr="%s"]' % fid).set_input_files(path); done = True; self.log('«%s» از راه ورودی فایل انتخاب شد.' % title); break
            if not done:
                self._ask(page, 'دکمه‌ی بارگذاری «%s» پیدا نشد یا فایل انتخاب نشد. خودتان این فایل را بارگذاری کنید (%s) و «ادامه» را بزنید.' % (title, os.path.basename(path))); continue
            self.log('منتظر تمام‌شدن بارگذاری «%s» (ممکن است یک یا چند دقیقه طول بکشد)…' % title)
            had_err0 = had_err_before
            had_err = had_err0
            def ready(labels=labels, had_err=had_err):
                v, e = self._nr_state(page, labels)
                return bool(v) or (had_err and not e)
            ok = self.wait_for(ready, 150, 1.5)
            if ok: self.log('«%s» بارگذاری شد.' % title); self._settle(page, 1500)
            else:
                self.log('نشانه‌ی پایان بارگذاری «%s» را ندیدم؛ ۲۰ ثانیه‌ی دیگر صبر می‌کنم.' % title)
                self._settle(page, 20000)
            try: msgs = [m for fr in self._frames(page) for m in self._js(fr, '()=>__sm.alerts()')]
            except Exception: msgs = []
            if msgs: self._ask(page, 'سامانه پیام داد: %s. مشکل را برطرف کنید و «ادامه» را بزنید.' % ' / '.join(dict.fromkeys(msgs))[:200])
        self._nr_next(page, 'مدارک', ['تصویر نامه استعلام'])

    # 7) preview -> «تایید نهایی» -> read the tracking code
    def _nr_read_code(self, page):
        for fr in self._frames(page):
            try: t = self._nt(fr.evaluate("() => document.body ? document.body.innerText : ''") or '')
            except Exception: continue
            m = (re.search(r'کد\s*رهگیری[^0-9]{0,40}(\d{5,})', t) or re.search(r'رهگیری[^0-9]{0,60}(\d{5,})', t)
                 or re.search(r'شماره\s*پیگیری[^0-9]{0,40}(\d{5,})', t) or re.search(r'پیگیری[^0-9]{0,60}(\d{5,})', t))
            if m: return m.group(1)
        return None

    def nr_final(self, ctx, page, cmd):
        self.log('منتظر لود پیش‌نمایش…')
        self._settle(page, 5000)
        if not self._nr_click(page, ['تایید نهایی', 'تأیید نهایی'], 'تایید نهایی', wait=30): return
        code = self.wait_for(lambda: self._nr_read_code(page), 40, 1.0)
        if not code:
            self._ask(page, 'کد رهگیری را نتوانستم از صفحه بخوانم. آن را خودتان در بخش «کد رهگیری منابع طبیعی» پرونده بنویسید و «ادامه» را بزنید.')
            self.log('تمام شد (کد ذخیره نشد).', awaiting=False)
            return
        try:
            if self.on_nr: self.on_nr(cmd.get('case_id'), cmd.get('prop_id'), code)
            self.log('کد رهگیری منابع طبیعی «%s» برای «%s» در پرونده ذخیره شد.' % (code, cmd['plot'].get('title') or 'قطعه'), awaiting=False)
        except Exception as e:
            self.log('کد رهگیری «%s» خوانده شد ولی ذخیره نشد: %s. آن را دستی بنویسید.' % (code, str(e)[:100]), awaiting=False)


    # ============================================================ vakalat robot (list of «اسناد رسمی من» -> PDFs -> names)
    def _run_vk(self, ctx, cmd):
        start = cmd.get('start', 'login')
        self.last_cmd = {k: v for k, v in cmd.items() if k != 'type'}
        for ph in VK_PHASES[VK_PHASES.index(start):]:
            self.st['resume'] = ph
            if self.stop_ev.is_set(): raise Stopped()
            page = self._nr_page(ctx, cmd)
            if not page:
                self.log('صفحه‌ی سامانه‌ی وکالتنامه در مرورگر ربات باز نیست. اول «باز کردن سامانه» را بزنید.', awaiting=False, error='no page')
                return
            self.log('مرحله‌ی «%s»…' % VK_PHASE_FA[ph], phase='vk-' + ph)
            getattr(self, 'vk_' + ph)(ctx, page, cmd)
            if self.st.get('error'): return
        self.st['resume'] = ''
        self.log('پایان.', phase='end', awaiting=False)

    def _vk_logged(self, page):
        return self._has_text(page, ['اجرای اسناد رسمی', 'املاک و کاداستر']) and not self._mobile_box(page)

    def vk_login(self, ctx, page, cmd):
        try: page.bring_to_front()
        except Exception: pass
        if self._vk_logged(page) or self._has_text(page, ['فهرست اسناد']):
            self.log('به نظر می‌رسد قبلاً وارد شده‌اید؛ ادامه می‌دهم.'); return
        box = self.wait_for(lambda: self._mobile_box(page), 15, 1.0)
        if box:
            try: box[0].locator('[data-nr="%s"]' % box[1]).click(timeout=3000)
            except Exception: pass
        self.go_ev.clear()
        self.st['ask'] = True
        self.log('منتظر شما: شماره موبایل را وارد کنید، کد پیامک‌شده را بزنید و وارد شوید. بعد از ورود ربات خودکار ادامه می‌دهد (یا خودتان «ادامه» را بزنید).', awaiting=True)
        cnt = [0]

        def logged():
            if self.go_ev.is_set(): return True
            cnt[0] = cnt[0] + 1 if self._vk_logged(page) else 0
            return cnt[0] >= 2
        got = self.wait_for(logged, 30 * 60, 1.0)
        self.st['ask'] = False; self.go_ev.clear()
        if not got:
            self.log('زمان انتظار برای ورود تمام شد.', awaiting=False, error='timeout'); return
        self.log('وارد سامانه شدید.', awaiting=False)
        self._settle(page, 900)

    def vk_nav(self, ctx, page, cmd):
        if not self._has_text(page, ['فهرست اسناد']):
            if not self._has_text(page, ['اسناد رسمی من']):
                if not self._nr_click(page, ['اسناد رسمی'], 'اسناد رسمی', wait=30): return
            if not self._nr_click(page, ['اسناد رسمی من'], 'اسناد رسمی من', wait=30): return
        if not self.wait_for(lambda: self._has_text(page, ['فهرست اسناد']), 40, 1.0):
            self._fail(page, 'صفحه‌ی «فهرست اسناد» باز نشد.'); return
        self._settle(page, 1500)

    def _vk_rows(self, page, timeout=40):
        def get():
            for fr in self._frames(page):
                try:
                    r = self._nr_js_vk(fr, '()=>__vk.rows()')
                except Exception: continue
                if r and r.get('rows'):
                    r['fr'] = fr; return r
            return None
        return self.wait_for(get, timeout, 1.0)

    def _nr_js_vk(self, fr, expr, arg=None):
        fr.evaluate(LIB_JS); fr.evaluate(VK_JS)
        return fr.evaluate(expr, arg) if arg is not None else fr.evaluate(expr)

    def _vk_total(self, page):
        for fr in self._frames(page):
            try:
                t = self._nr_js_vk(fr, '()=>__vk.total()')
                if t: return t
            except Exception: pass
        return 0

    def _vk_go(self, page, n):
        for fr in self._frames(page):
            try: pid = self._nr_js_vk(fr, '(n)=>__vk.goPage(n)', n)
            except Exception: continue
            if pid:
                try: fr.locator('[data-vk="%s"]' % pid).click(timeout=4000); return True
                except Exception: continue
        return False

    def _vk_pdf(self, ctx, page, row):
        """click «سند» of a row and catch the PDF: a download, a PDF response, or a PDF opened in a new tab.
        The event handlers only note what happened; all Playwright calls are made from this loop (calling Playwright inside a handler can fail)."""
        import tempfile, base64
        events = []

        def on_dl(d): events.append(('dl', d))

        def on_resp(r):
            try:
                if 'pdf' in (r.headers.get('content-type', '') or '').lower() or r.url.lower().split('?')[0].endswith('.pdf'): events.append(('resp', r))
            except Exception: pass

        def on_page(p):
            events.append(('pop', p)); p.on('response', on_resp)
        page.on('download', on_dl); page.on('response', on_resp); ctx.on('page', on_page)
        pops = []
        try:
            row['fr'].locator('[data-vk="%s"]' % row['btn']).click(timeout=5000)
            t0 = time.time(); last_pop_try = 0
            while time.time() - t0 < 30:
                if self.stop_ev.is_set(): raise Stopped()
                while events:
                    kind, o = events.pop(0)
                    if kind == 'dl':
                        try:
                            tmp = os.path.join(tempfile.mkdtemp(), 'v.pdf'); o.save_as(tmp)
                            b = open(tmp, 'rb').read()
                            if b[:4] == b'%PDF': return b
                        except Exception: pass
                    elif kind == 'resp':
                        try:
                            b = o.body()
                            if b[:4] == b'%PDF': return b
                        except Exception: pass
                    elif kind == 'pop': pops.append(o)
                if pops and time.time() - last_pop_try > 1.5 and time.time() - t0 > 2:
                    last_pop_try = time.time()
                    for pop in pops:
                        try:
                            if pop.is_closed(): continue
                            pop.wait_for_load_state('domcontentloaded', timeout=5000)
                            b64 = pop.evaluate("""async()=>{const r=await fetch(location.href);const u=new Uint8Array(await r.arrayBuffer());let s='';for(let i=0;i<u.length;i+=8192)s+=String.fromCharCode.apply(null,u.subarray(i,i+8192));return btoa(s)}""")
                            b = base64.b64decode(b64)
                            if b[:4] == b'%PDF': return b
                        except Stopped: raise
                        except Exception: pass
                time.sleep(0.4)
            return None
        finally:
            for ev, fn in (('download', on_dl), ('response', on_resp)):
                try: page.remove_listener(ev, fn)
                except Exception: pass
            try: ctx.remove_listener('page', on_page)
            except Exception: pass
            for pop in pops:
                try: pop.close()
                except Exception: pass

    def vk_scan(self, ctx, page, cmd):
        import random, vakalat
        want = norm(cmd.get('type_text') or 'وکالتنامه')
        seen = set(str(x) for x in (cmd.get('seen') or []))
        new, skipped_type, skipped_seen, failed, pageno, pages = 0, 0, 0, [], 1, 0
        while True:
            if self.stop_ev.is_set(): raise Stopped()
            res = self._vk_rows(page)
            if not res:
                self._fail(page, 'ردیف‌های جدول «فهرست اسناد» پیدا نشد (ستون‌های «شماره پرونده» و «نوع سند»).'); return
            if not pages:
                tot = self._vk_total(page)
                pages = max(1, -(-tot // max(1, len(res['rows'])))) if tot else 0
                self.log('مجموع %s سند%s.' % (tot or '؟', (' در %d صفحه' % pages) if pages else ''))
            self.log('صفحه‌ی %d: %d ردیف.' % (pageno, len(res['rows'])))
            for r in res['rows']:
                if self.stop_ev.is_set(): raise Stopped()
                if want not in norm(r['type']): skipped_type += 1; continue
                if r['no'] in seen: skipped_seen += 1; continue
                if not r.get('btn'): failed.append(r['no']); self.log('دکمه‌ی «سند» ردیف %s پیدا نشد.' % r['no']); continue
                r['fr'] = res['fr']
                raw = self._vk_pdf(ctx, page, r)
                if not raw:
                    failed.append(r['no']); self.log('فایل وکالتنامه‌ی %s دریافت نشد (بعداً دوباره امتحان می‌شود).' % r['no']); continue
                info, err = None, ''
                try: info = vakalat.read_pdf(raw)
                except RuntimeError as e: err = str(e)
                try:
                    if self.on_vk: self.on_vk(cmd.get('profile', 'default'), {'list_no': r['no'], 'type': r['type'], 'date': r['date'], 'pdf': raw, 'info': info, 'err': err})
                except Exception as e:
                    failed.append(r['no']); self.log('ذخیره‌ی %s ناموفق بود: %s' % (r['no'], str(e)[:100])); continue
                seen.add(r['no']); new += 1
                self.log('وکالتنامه‌ی %s — %s' % (r['no'], vakalat.title_of(info['principals']) if info else 'خوانده نشد (در صندوق: نیاز به بررسی)'))
                time.sleep(random.uniform(1.5, 3.0))
            if pages and pageno >= pages: break
            pageno += 1
            sig = '|'.join(x['no'] for x in res['rows'])
            if not self._vk_go(page, pageno):
                if not pages: break
                self._ask(page, 'نتوانستم به صفحه‌ی %d بروم. خودتان صفحه‌ی %d را باز کنید و «ادامه» را بزنید.' % (pageno, pageno))
            def changed():
                rr = self._vk_rows(page, 1)
                return rr and '|'.join(x['no'] for x in rr['rows']) != sig
            if not self.wait_for(changed, 20, 1.0):
                self.log('صفحه‌ی %d باز نشد؛ پایان پیمایش.' % pageno); break
        self.log('تمام شد: %d وکالتنامه‌ی جدید، %d از قبل دیده‌شده، %d سند از نوع دیگر%s.' % (new, skipped_seen, skipped_type, ('، %d مورد ناموفق' % len(failed)) if failed else ''), awaiting=False)




    # ============================================================ answered inquiries robot (list of requests -> answer PDFs)
    def _run_ni(self, ctx, cmd):
        start = cmd.get('start', 'login')
        self.last_cmd = {k: v for k, v in cmd.items() if k != 'type'}
        for ph in NI_PHASES[NI_PHASES.index(start):]:
            self.st['resume'] = ph
            if self.stop_ev.is_set(): raise Stopped()
            page = self._nr_page(ctx, cmd)
            if not page:
                self.log('صفحه‌ی سامانه‌ی منابع طبیعی در مرورگر ربات باز نیست. اول «باز کردن سامانه» را بزنید.', awaiting=False, error='no page')
                return
            self.log('مرحله‌ی «%s»…' % NI_PHASE_FA[ph], phase='ni-' + ph)
            getattr(self, 'ni_' + ph)(ctx, page, cmd)
            if self.st.get('error'): return
        self.st['resume'] = ''
        self.log('پایان.', phase='end', awaiting=False)

    def ni_login(self, ctx, page, cmd):
        self.nr_login(ctx, page, cmd)               # same sign-in as the inquiry robot (mobile + SMS code by hand)

    def _ni_rows(self, page, timeout=40):
        def get():
            for fr in self._frames(page):
                try:
                    fr.evaluate(LIB_JS); fr.evaluate(NI_JS)
                    r = fr.evaluate('()=>__ni.rows()')
                except Exception: continue
                if r and r.get('rows'):
                    r['fr'] = fr; return r
            return None
        return self.wait_for(get, timeout, 1.0)

    def ni_nav(self, ctx, page, cmd):
        """go to the list of requests: the menu text is a setting; when it is not found the person opens the list and presses «ادامه»"""
        if self._ni_rows(page, 3): return
        words = [w.strip() for w in (cmd.get('nav_text') or '').split('|') if w.strip()] or ['لیست درخواست', 'درخواست‌های من', 'کارتابل']
        if self._nr_click(page, words, words[0], wait=10, optional=True): self._settle(page, 1500)
        if self._ni_rows(page, 20): return
        self._ask(page, 'فهرست درخواست‌ها (جدول پاسخ استعلام‌ها) را خودتان باز کنید و «ادامه» را بزنید.')
        if not self._ni_rows(page, 15):
            self._fail(page, 'جدول درخواست‌ها پیدا نشد.')

    def ni_scan(self, ctx, page, cmd):
        import random, hashlib, nrinq
        seen = set(str(x) for x in (cmd.get('seen') or []))
        new, skipped_seen, no_btn, failed, pageno, pages = 0, 0, 0, [], 1, 0
        while True:
            if self.stop_ev.is_set(): raise Stopped()
            res = self._ni_rows(page)
            if not res:
                self._fail(page, 'ردیف‌های جدول درخواست‌ها پیدا نشد.'); return
            if not pages:
                tot = self._vk_total(page)
                pages = max(1, -(-tot // max(1, len(res['rows'])))) if tot else 0
            self.log('صفحه‌ی %d: %d ردیف.' % (pageno, len(res['rows'])))
            for r in res['rows']:
                if self.stop_ev.is_set(): raise Stopped()
                key = hashlib.sha1('|'.join(r['cells']).encode('utf-8')).hexdigest()[:16]
                if key in seen: skipped_seen += 1; continue
                if not r.get('btn'): no_btn += 1; continue          # not answered yet: no download button
                r['fr'] = res['fr']
                raw = self._vk_pdf(ctx, page, r)
                if not raw:
                    failed.append(key); self.log('پاسخ ردیف «%s» دریافت نشد (بعداً دوباره امتحان می‌شود).' % ' '.join(r['cells'])[:50]); continue
                try:
                    if self.on_ni: self.on_ni({'key': key, 'cells': r['cells'], 'heads': r['heads'], 'pdf': raw})
                except Exception as e:
                    failed.append(key); self.log('ذخیره‌ی پاسخ ناموفق بود: %s' % str(e)[:100]); continue
                seen.add(key); new += 1
                self.log('پاسخ دریافت شد: %s' % ' '.join(r['cells'])[:60])
                time.sleep(random.uniform(1.5, 3.0))
            if pages and pageno >= pages: break
            pageno += 1
            sig = '|'.join('|'.join(x['cells']) for x in res['rows'])
            if not self._vk_go(page, pageno):
                if not pages: break
                self._ask(page, 'نتوانستم به صفحه‌ی %d بروم. خودتان صفحه‌ی %d را باز کنید و «ادامه» را بزنید.' % (pageno, pageno))
            def changed():
                rr = self._ni_rows(page, 1)
                return rr and '|'.join('|'.join(x['cells']) for x in rr['rows']) != sig
            if not self.wait_for(changed, 20, 1.0):
                self.log('صفحه‌ی %d باز نشد؛ پایان پیمایش.' % pageno); break
        self.log('تمام شد: %d پاسخ جدید، %d از قبل دیده‌شده، %d ردیف بدون پاسخ%s.' % (new, skipped_seen, no_btn, ('، %d مورد ناموفق' % len(failed)) if failed else ''), awaiting=False)
