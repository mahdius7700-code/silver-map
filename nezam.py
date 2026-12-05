"""«کروکی نقشه زمین مطابق نظام مهندسی»: one landscape sheet with
  top-left  : aerial picture (far view) + an inset (near view)           (red frame)
  top-right : thematic map (reference-map layers + legend) with a star   (green frame)
  bottom    : left info table (editable rows) + disclaimer | middle two UTM tables (cabin, then whole plot) + stamp box with two signature
              boxes | right sketch of the plot with its side lengths and the cabin drawn again, bigger, beside it with an arrow (blue frame)
Designed in A4-landscape units (297 x 210); A3 is the same drawing at a larger physical size."""
import math, re
from xml.sax.saxutils import escape
import survey as sv

W, H = 297.0, 210.0
RED, GREEN, BLUE, ORANGE = '#e11d1d', '#2e9e3a', '#2b6cd4', '#f08a1c'

DEFAULT_TITLE = 'کروکی نقشه زمین مطابق نظام مهندسی'
DEFAULT_DISCLAIMER = ('ثبت نقاط با توجه به درخواست و تعرفه متقاضی تهیه شده و مالکی بر مالکیت و تصرف ایشان نبوده و هیچگونه مسئولیتی در خصوص مساحت و حدود و ثغور '
                      'اراضی با سایر همسایگان متوجه کارشناس و تایید کننده نمی باشد. دقت نقاط برداشت شده درحد عملکرد دستگاه GPS دستی و شرایط منطقه ای می باشد. '
                      'هرگونه قلم خوردگی یا مخدوش بودن نقشه مورد تایید نبوده و نقشه فاقد اعتبار می باشد. تصویر قطعه برداشت شده فاقد مقیاس می باشد.')
DEFAULT_ROWS = [
    {'label': 'امضاء یا اثر انگشت متقاضی', 'value': '', 'auto': '', 'tall': True},
    {'label': 'نام متقاضی', 'value': '', 'auto': 'applicant'},
    {'label': 'شهرستان', 'value': '', 'auto': 'county'},
    {'label': 'نام روستا/منطقه', 'value': '', 'auto': 'village'},
    {'label': 'تاریخ تهیه نقشه', 'value': '', 'auto': 'date'},
    {'label': 'شماره پروانه اشتغال', 'value': '', 'auto': 'permit'},
    {'label': 'مهر و امضاء کارشناس', 'value': '', 'auto': '', 'tall': True},
    {'label': 'شماره همراه', 'value': '', 'auto': 'mobile'},
    {'label': 'شماره ملی', 'value': '', 'auto': 'national_id'},
    {'label': 'مساحت زمین', 'value': '', 'auto': 'area_total'},
    {'label': 'مساحت زمین بدون اتاقک', 'value': '', 'auto': 'area_no_cabin'},
    {'label': 'مساحت اتاقک', 'value': '', 'auto': 'area_cabin'},
    {'label': 'مساحت افزایش ظرفیت', 'value': '', 'auto': ''},
    {'label': 'شماره تماس کارشناس', 'value': '', 'auto': 'surveyor_phone'},
    {'label': 'نوع کاربری فعلی عرصه', 'value': '', 'auto': ''},
    {'label': 'کاربری مورد درخواست', 'value': '', 'auto': ''},
]


def rtl(s):
    s = str(s)
    return '\u200f' + s + '\u200f' if any('\u0600' <= c <= '\u06ff' for c in s) else s


def num(v, nd=2, sep='/'):
    t = ('%.*f' % (nd, v)).rstrip('0').rstrip('.') if nd else '%d' % round(v)
    return t.replace('.', sep)


def T(x, y, s, size, anchor='middle', bold=False, fill='#000', extra=''):
    return '<text x="%.2f" y="%.2f" font-size="%.2f" text-anchor="%s"%s fill="%s"%s>%s</text>' % (x, y, size, anchor, ' font-weight="bold"' if bold else '', fill, extra, escape(rtl(s)))


def frame(x, y, w, h, col, sw=.5): return '<rect x="%.2f" y="%.2f" width="%.2f" height="%.2f" fill="none" stroke="%s" stroke-width="%.2f"/>' % (x, y, w, h, col, sw)


def wrap(text, chars):
    lines, cur = [], ''
    for w in str(text).split():
        if cur and len(cur) + 1 + len(w) > chars: lines.append(cur); cur = w
        else: cur = (cur + ' ' + w).strip()
    if cur: lines.append(cur)
    return lines or ['']


def centroid(pts):
    a = sv.signed_area(pts)
    if abs(a) < 1e-9: return (sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts))
    cx = cy = 0.0
    for i in range(len(pts)):
        x0, y0 = pts[i]; x1, y1 = pts[(i + 1) % len(pts)]; f = x0 * y1 - x1 * y0; cx += (x0 + x1) * f; cy += (y0 + y1) * f
    return (cx / (6 * a), cy / (6 * a))


# ------------------------------------------------------------------ panels
def image_panel(x, y, w, h, uri, col, label='', clip_id='c'):
    out = ['<clipPath id="%s"><rect x="%.2f" y="%.2f" width="%.2f" height="%.2f"/></clipPath>' % (clip_id, x, y, w, h)]
    if uri: out.append('<image href="%s" x="%.2f" y="%.2f" width="%.2f" height="%.2f" preserveAspectRatio="xMidYMid slice" clip-path="url(#%s)"/>' % (uri, x, y, w, h, clip_id))
    else:
        out.append('<rect x="%.2f" y="%.2f" width="%.2f" height="%.2f" fill="#e9eaec"/>' % (x, y, w, h))
        if label: out.append(T(x + w / 2, y + h / 2, label, 3.4, fill='#8a8f98'))
    return ''.join(out)


def north(x, y, s=7):
    return ('<g><rect x="%.2f" y="%.2f" width="%.2f" height="%.2f" fill="#fff" fill-opacity=".85" stroke="#333" stroke-width=".2"/>'
            '<polygon points="%.2f,%.2f %.2f,%.2f %.2f,%.2f %.2f,%.2f" fill="#222"/>%s</g>') % (
        x, y, s, s * 1.25, x + s / 2, y + s * .22, x + s * .78, y + s * 1.0, x + s / 2, y + s * .82, x + s * .22, y + s * 1.0, T(x + s / 2, y + s * .2, 'N', s * .26, bold=True))


def aerial_panel(x, y, w, h, far, near, attr=''):
    out = [image_panel(x, y, w, h, far, RED, 'تصویر هوایی (دور)', 'cA')]
    iw, ih = w * 0.34, h * 0.40
    ix, iy = x + 1.2, y + h - ih - 1.2
    out.append(image_panel(ix, iy, iw, ih, near, RED, 'نمای نزدیک', 'cI'))
    out.append(frame(ix, iy, iw, ih, '#ffffff', 1.2))
    out.append(north(x + 1.5, y + 1.5))
    if attr: out.append(T(x + w - 1.5, y + h - 1.2, attr, 2.0, 'end', fill='#fff', extra=' stroke="#000" stroke-width=".25" paint-order="stroke"'))
    out.append(frame(x, y, w, h, RED, .8))
    return ''.join(out)


def theme_panel(x, y, w, h, fragment='', uri='', star=None):
    out = []
    if fragment:
        out.append('<svg x="%.2f" y="%.2f" width="%.2f" height="%.2f" viewBox="0 0 %.2f %.2f">%s</svg>' % (x, y, w, h, w, h, fragment))
    elif uri:
        out.append(image_panel(x, y, w, h, uri, GREEN, '', 'cT'))
        if star:
            sx, sy = x + star[0] * w, y + star[1] * h; r1, r2 = w * 0.022, w * 0.009
            pts = ' '.join('%.2f,%.2f' % (sx + (r1 if i % 2 == 0 else r2) * math.sin(math.pi * i / 5), sy - (r1 if i % 2 == 0 else r2) * math.cos(math.pi * i / 5)) for i in range(10))
            out.append('<polygon points="%s" fill="#e11d1d" stroke="#fff" stroke-width=".4"/>' % pts)
    else: out.append(image_panel(x, y, w, h, '', GREEN, 'نقشه موضوعی', 'cT'))
    out.append(north(x + 1.5, y + 1.5))
    out.append(frame(x, y, w, h, GREEN, .8))
    return ''.join(out)


def info_table(x, y, w, h, title, rows, disclaimer):
    """the left table. rows: [{'label','value','tall'}]. Font size is reduced until everything fits."""
    for size in (3.0, 2.8, 2.6, 2.4, 2.2, 2.0, 1.85, 1.7):
        lab_w = w * 0.40; val_w = w - lab_w
        dis_lines = wrap(disclaimer, int(w / (size * 0.5)))
        dis_h = len(dis_lines) * size * 1.3 + 2 if disclaimer else 0
        title_h = size * 3.0
        hs = []
        for r in rows:
            lv = wrap(r.get('value', ''), max(int(val_w / (size * 0.5)), 4)); ll = wrap(r.get('label', ''), max(int(lab_w / (size * 0.5)), 4))
            hs.append(max(max(len(lv), len(ll)) * size * 1.35 + 1.4, size * 2.6 if not r.get('tall') else size * 5.2))
        if title_h + sum(hs) + dis_h <= h: break
    out = [frame(x, y, w, title_h + sum(hs), '#000', .35), T(x + w / 2, y + title_h * .68, title, size * 1.3, bold=True)]
    yy = y + title_h
    out.append('<line x1="%.2f" y1="%.2f" x2="%.2f" y2="%.2f" stroke="#000" stroke-width=".3"/>' % (x, yy, x + w, yy))
    for r, rh in zip(rows, hs):
        out.append('<line x1="%.2f" y1="%.2f" x2="%.2f" y2="%.2f" stroke="#000" stroke-width=".25"/>' % (x, yy + rh, x + w, yy + rh))
        out.append('<line x1="%.2f" y1="%.2f" x2="%.2f" y2="%.2f" stroke="#000" stroke-width=".25"/>' % (x + val_w, yy, x + val_w, yy + rh))
        ll = wrap(r.get('label', ''), max(int(lab_w / (size * 0.5)), 4)); lv = wrap(r.get('value', ''), max(int(val_w / (size * 0.5)), 4))
        top = yy + (rh - len(ll) * size * 1.35) / 2 + size * 1.05
        for i, ln in enumerate(ll): out.append(T(x + w - 1.2, top + i * size * 1.35, ln, size, 'end', True))
        topv = yy + (rh - len(lv) * size * 1.35) / 2 + size * 1.05
        for i, ln in enumerate(lv): out.append(T(x + val_w - 1.2, topv + i * size * 1.35, ln, size, 'end'))
        yy += rh
    if disclaimer:
        for i, ln in enumerate(dis_lines): out.append(T(x + w, yy + size * 1.5 + i * size * 1.3, ln, size, 'end'))
    return ''.join(out)


def utm_tables(x, y, w, h, tables):
    """tables: [[(e, n), ...], ...] stacked with a gap, each with its own header and its own 1..n numbering"""
    tables = [t for t in tables if t]
    if not tables: return ''
    gap = 3.0; rows = sum(len(t) + 1 for t in tables)
    rh = min(5.2, (h - gap * (len(tables) - 1)) / max(rows, 1)); fs = rh * 0.62
    cw = [w * .18, w * .41, w * .41]
    out = []; yy = y
    for t in tables:
        th = rh * (len(t) + 1)
        out.append(frame(x, yy, w, th, '#000', .3))
        out.append('<rect x="%.2f" y="%.2f" width="%.2f" height="%.2f" fill="#e8e8e8" stroke="#000" stroke-width=".25"/>' % (x, yy, w, rh))
        xs = [x, x + cw[0], x + cw[0] + cw[1], x + w]
        for c, lab in enumerate(('ID', 'utm_x', 'utm_y')): out.append(T((xs[c] + xs[c + 1]) / 2, yy + rh * .68, lab, fs, bold=True))
        for i, (e, n) in enumerate(t, 1):
            ry = yy + i * rh
            out.append('<line x1="%.2f" y1="%.2f" x2="%.2f" y2="%.2f" stroke="#000" stroke-width=".2"/>' % (x, ry, x + w, ry))
            for c, v in enumerate((str(i), num(e, 4), num(n, 4))): out.append(T((xs[c] + xs[c + 1]) / 2, ry + rh * .68, v, fs))
        for c in (1, 2): out.append('<line x1="%.2f" y1="%.2f" x2="%.2f" y2="%.2f" stroke="#000" stroke-width=".2"/>' % (xs[c], yy, xs[c], yy + th))
        yy += th + gap
    return ''.join(out)


def stamp_box(x, y, w, h):
    bw, bh = w * 0.43, h * 0.66; gx = (w - 2 * bw) / 3
    out = [frame(x, y, w, h, ORANGE, .8)]
    for i in range(2): out.append(frame(x + gx + i * (bw + gx), y + (h - bh) / 2, bw, bh, '#555', .3))
    return ''.join(out)


def _arrow(x1, y1, x2, y2, col=BLUE, sw=.3):
    ang = math.atan2(y2 - y1, x2 - x1); L = 2.4
    p1 = (x2 - L * math.cos(ang - .4), y2 - L * math.sin(ang - .4)); p2 = (x2 - L * math.cos(ang + .4), y2 - L * math.sin(ang + .4))
    return '<line x1="%.2f" y1="%.2f" x2="%.2f" y2="%.2f" stroke="%s" stroke-width="%.2f"/><polygon points="%.2f,%.2f %.2f,%.2f %.2f,%.2f" fill="%s"/>' % (x1, y1, x2, y2, col, sw, x2, y2, p1[0], p1[1], p2[0], p2[1], col)


def sketch_panel(x, y, w, h, whole, cabin):
    """the plot with numbered points and side lengths; the cabin drawn at its place and again, bigger, beside it with an arrow"""
    out = [frame(x, y, w, h, BLUE, .8), north(x + 1.5, y + 1.5)]
    if not whole or len(whole) < 3: return ''.join(out)
    pw = w * (0.66 if cabin else 0.92)
    area_box = (x + 3, y + 10, pw, h - 15)                          # leave room for the north arrow
    minx, maxx = min(p[0] for p in whole), max(p[0] for p in whole); miny, maxy = min(p[1] for p in whole), max(p[1] for p in whole)
    bw, bh = max(maxx - minx, 1e-6), max(maxy - miny, 1e-6); mar = 7.0
    sc = min((area_box[2] - 2 * mar) / bw, (area_box[3] - 2 * mar) / bh)
    ox = area_box[0] + (area_box[2] - bw * sc) / 2; oy = area_box[1] + (area_box[3] - bh * sc) / 2
    P = lambda p: (ox + (p[0] - minx) * sc, oy + (maxy - p[1]) * sc)
    pts = [P(p) for p in whole]; c = P(centroid(whole))
    out.append('<polygon points="%s" fill="#c9edb1" stroke="#2f6b1f" stroke-width=".35"/>' % ' '.join('%.2f,%.2f' % q for q in pts))
    n = len(pts)

    def label_edges(pp, ww, cc, size, suffix, minlen):
        res = []
        for i in range(len(pp)):
            a, b = pp[i], pp[(i + 1) % len(pp)]; Ln = sv.dist(ww[i], ww[(i + 1) % len(ww)])
            if sv.dist(a, b) < minlen: continue
            mx, my = (a[0] + b[0]) / 2, (a[1] + b[1]) / 2; dx, dy = mx - cc[0], my - cc[1]; d = math.hypot(dx, dy) or 1
            ang = math.degrees(math.atan2(b[1] - a[1], b[0] - a[0]))
            if ang > 90: ang -= 180
            if ang < -90: ang += 180
            tx, ty = mx + dx / d * size * 0.95, my + dy / d * size * 0.95
            res.append('<text x="%.2f" y="%.2f" font-size="%.2f" text-anchor="middle" fill="#1f2937" transform="rotate(%.1f %.2f %.2f)">%s</text>' % (tx, ty, size, ang, tx, ty, ('%.2f' % Ln).rstrip('0').rstrip('.') + suffix))
        return ''.join(res)
    out.append(label_edges(pts, whole, c, 2.0, 'm', 6.0))
    for i, q in enumerate(pts, 1):
        dx, dy = q[0] - c[0], q[1] - c[1]; d = math.hypot(dx, dy) or 1
        out.append('<circle cx="%.2f" cy="%.2f" r=".55" fill="#7a1f1f"/>' % q + T(q[0] + dx / d * 2.4, q[1] + dy / d * 2.4 + .7, str(i), 2.3, fill='#7a1f1f'))
    out.append(T(c[0], c[1], 'S=%.2fM²' % sv.area(whole), 2.9, bold=True))
    if cabin and len(cabin) >= 3:
        cp = [P(p) for p in cabin]; cc = (sum(p[0] for p in cp) / len(cp), sum(p[1] for p in cp) / len(cp))
        out.append('<polygon points="%s" fill="#e6b8f5" stroke="#6b2d8a" stroke-width=".3"/>' % ' '.join('%.2f,%.2f' % q for q in cp))
        bx0, by0, bx1, by1 = x + w * 0.70, y + 12, x + w - 4, y + 12 + h * 0.34              # enlarged copy goes in the top-right corner
        cminx, cmaxx = min(p[0] for p in cabin), max(p[0] for p in cabin); cminy, cmaxy = min(p[1] for p in cabin), max(p[1] for p in cabin)
        cw, ch = max(cmaxx - cminx, 1e-6), max(cmaxy - cminy, 1e-6)
        s2 = min((bx1 - bx0 - 12) / cw, (by1 - by0 - 12) / ch)
        ex = bx0 + (bx1 - bx0 - cw * s2) / 2; ey = by0 + (by1 - by0 - ch * s2) / 2 + 3
        E = lambda p: (ex + (p[0] - cminx) * s2, ey + (cmaxy - p[1]) * s2)
        ep = [E(p) for p in cabin]; ecc = (sum(p[0] for p in ep) / len(ep), sum(p[1] for p in ep) / len(ep))
        out.append('<polygon points="%s" fill="#e6b8f5" stroke="#6b2d8a" stroke-width=".35"/>' % ' '.join('%.2f,%.2f' % q for q in ep))
        out.append(label_edges(ep, cabin, ecc, 2.0, 'M', 4.0))
        for i, q in enumerate(ep, 1):
            dx, dy = q[0] - ecc[0], q[1] - ecc[1]; d = math.hypot(dx, dy) or 1
            out.append(T(q[0] + dx / d * 2.2, q[1] + dy / d * 2.2 + .7, str(i), 2.0, fill='#6b2d8a'))
        out.append(T(ecc[0], by1 + 1.5, 'A=%.2fM²' % sv.area(cabin), 2.6, bold=True))
        near = min(ep, key=lambda q: sv.dist(q, cc))
        out.append(_arrow(cc[0], cc[1], near[0] - (near[0] - cc[0]) * 0.02, near[1] - (near[1] - cc[1]) * 0.02))
    return ''.join(out)


# ------------------------------------------------------------------ the sheet
def resolve_rows(d, areas):
    """fill the automatic values (areas) of the rows; other automatic keys come in d['values'] from the client"""
    vals = dict(d.get('values') or {})
    if areas.get('total') is not None: vals.setdefault('area_total', '%s متر مربع' % num(areas['total']))
    if areas.get('cabin') is not None:
        vals['area_cabin'] = '%s متر مربع' % num(areas['cabin']); vals['area_no_cabin'] = '%s متر مربع' % num(areas['total'] - areas['cabin'])
    elif areas.get('total') is not None: vals['area_no_cabin'] = ''
    rows = []
    for r in (d.get('rows') or DEFAULT_ROWS):
        v = r.get('value', '')
        if not str(v).strip() and r.get('auto'): v = vals.get(r['auto'], '')
        if r.get('auto') in ('area_total', 'area_no_cabin', 'area_cabin') and r['auto'] in vals: v = vals[r['auto']]
        rows.append({'label': r.get('label', ''), 'value': v, 'tall': bool(r.get('tall'))})
    return rows


def theme_box():
    """size (in sheet units) of the thematic-map panel: the renderer needs it before the sheet is built"""
    iw = W - 10.0; ax_w = iw * 0.535
    return iw - ax_w - 3.0, 99.0


def build_sheet(d, theme_fragment=''):
    """d: {'paper','title','whole','cabin','whole_utm','cabin_utm','rows','values','disclaimer','aerial':{'far','near','attr'},'theme':{'image','star'}}
    -> (svg text, info dict)"""
    paper = d.get('paper', 'A4'); PW, PH = (420.0, 297.0) if paper == 'A3' else (297.0, 210.0)
    whole = [tuple(map(float, p)) for p in (d.get('whole') or [])]; cabin = [tuple(map(float, p)) for p in (d.get('cabin') or [])]
    wu = [tuple(map(float, p)) for p in (d.get('whole_utm') or d.get('whole') or [])]; cu = [tuple(map(float, p)) for p in (d.get('cabin_utm') or d.get('cabin') or [])]
    areas = {'total': sv.area(whole) if len(whole) >= 3 else None, 'cabin': sv.area(cabin) if len(cabin) >= 3 else None}
    rows = resolve_rows(d, areas)
    M = 5.0; iw = W - 2 * M; top_h = 99.0; gap = 3.0
    bx, by = M, M + top_h + gap; bh = H - M - by
    ax_w = iw * 0.535
    S = ['<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 %.0f %.0f" width="%.0fmm" height="%.0fmm" style="background:#fff;font-family:Tahoma,Arial;direction:ltr">' % (W, H, PW, PH)]
    ae = d.get('aerial') or {}; th = d.get('theme') or {}
    S.append(aerial_panel(M, M, ax_w, top_h, ae.get('far'), ae.get('near'), ae.get('attr', '')))
    S.append(theme_panel(M + ax_w + gap, M, iw - ax_w - gap, top_h, theme_fragment, th.get('image'), th.get('star')))
    lw = iw * 0.325; mw = iw * 0.30; rw = iw - lw - mw - 2 * gap
    S.append(info_table(bx, by, lw, bh, d.get('title') or DEFAULT_TITLE, rows, d.get('disclaimer', DEFAULT_DISCLAIMER)))
    mx = bx + lw + gap; stamp_h = 21.0
    S.append(utm_tables(mx, by, mw, bh - stamp_h - gap, [cu, wu]))
    S.append(stamp_box(mx, by + bh - stamp_h, mw, stamp_h))
    S.append(sketch_panel(mx + mw + gap, by, rw, bh, whole, cabin if len(cabin) >= 3 else None))
    S.append('</svg>')
    return ''.join(S), {'areas': areas, 'paper': paper}
