"""Reference maps («نقشه‌های رفع تداخل»): the boundary lines of a village / farm / city with several zone layers (main border,
agricultural-land zones, exceptions, national land ...). A customer's plot is laid over it:
  * overlap()      which zone layers the plot falls in, with the overlapping area
  * svg_preview()  a picture of the plot with some surroundings
  * append_plot()  a COPY of the mother DXF with the plot added on its own layer (the mother file is never touched)
  * convert()      DWG <-> DXF through the free ODA File Converter (if installed)
Pure Python (no numpy/shapely)."""
import os, re, math, glob, shutil, subprocess, tempfile
import survey as sv

PALETTE = ['#1f77b4', '#2ca02c', '#9467bd', '#ff7f0e', '#17becf', '#8c564b', '#bcbd22', '#e377c2', '#7f7f7f', '#0d9488', '#b45309', '#4f46e5']


# ------------------------------------------------------------------ geometry from a DXF
import dxfgeo


def _ring_area(r): return abs(sv.area(r))


def _region_area(rings):
    if not rings: return 0.0
    big = max(rings, key=_ring_area)
    return max(_ring_area(big) - sum(_ring_area(r) for r in rings if r is not big), 0.0)


def load_geometry(raw):
    """-> {'layers': {key: {'lines': [(pts, closed, color)], 'fills': [(rings, color)], 'regions': [(rings, color)], 'texts': [(x, y, s)], 'color'}}, 'bbox'}
    key = layer name; a layer that has HATCH fills of several colours is split per colour («LAYER | #00aa00») so that e.g. green and purple areas can be named separately."""
    d = dxfgeo.load(raw)
    colours = {}
    for it in d['items']:
        if it['k'] == 'region': colours.setdefault(it['layer'], set()).add(it['color'])
    layers = {}
    new = lambda col: {'lines': [], 'fills': [], 'regions': [], 'texts': [], 'color': col}
    for it in d['items']:
        if it['k'] == 'line':
            L = layers.setdefault(it['layer'], new(it['color']))
            L['lines'].append((it['pts'], it['closed'], it['color']))
            if it['closed'] and len(it['pts']) >= 3: L['regions'].append(([it['pts']], it['color']))
        else:
            key = it['layer'] + (' | ' + it['color'] if len(colours[it['layer']]) > 1 else '')
            L = layers.setdefault(key, new(it['color']))
            L['fills'].append((it['rings'], it['color'])); L['regions'].append((it['rings'], it['color']))
    for layer, x, y, t, col in d['texts']:                       # texts go to a key of their own layer when there is one
        key = layer if layer in layers else next((k for k in layers if k.startswith(layer + ' | ')), layer)
        layers.setdefault(key, new(col))['texts'].append((x, y, t))
    return {'layers': layers, 'bbox': d['bbox']}


def layer_summary(geom):
    out = []
    for name, L in geom['layers'].items():
        out.append({'name': name, 'n': len(L['lines']) + len(L['fills']), 'closed': len(L['regions']), 'fills': len(L['fills']),
                    'area': round(sum(_region_area(r) for r, _ in L['regions']), 1), 'color': L['color']})
    return sorted(out, key=lambda x: (-x['closed'], x['name']))


# ------------------------------------------------------------------ overlap (scan-line integration: 1-D exact on every row)
def _intervals(polys, y):
    xs = []
    for pts in polys:
        n = len(pts)
        for i in range(n):
            x1, y1 = pts[i]; x2, y2 = pts[(i + 1) % n]
            if y1 == y2: continue
            if (y1 <= y < y2) or (y2 <= y < y1): xs.append(x1 + (y - y1) * (x2 - x1) / (y2 - y1))
    xs.sort()
    return [(xs[i], xs[i + 1]) for i in range(0, len(xs) - 1, 2)]


def _union(iv):
    iv = sorted(iv); out = []
    for a, b in iv:
        if out and a <= out[-1][1]: out[-1] = (out[-1][0], max(out[-1][1], b))
        else: out.append((a, b))
    return out


def _inter_len(A, B):
    i = j = 0; s = 0.0
    while i < len(A) and j < len(B):
        lo, hi = max(A[i][0], B[j][0]), min(A[i][1], B[j][1])
        if hi > lo: s += hi - lo
        if A[i][1] < B[j][1]: i += 1
        else: j += 1
    return s


def _bbox(pts):
    xs = [p[0] for p in pts]; ys = [p[1] for p in pts]
    return min(xs), min(ys), max(xs), max(ys)


def overlap(ring, geom, rows=600):
    """-> {'plot_area', 'zones': [{'layer', 'area', 'pct', 'full'}]} for every key whose regions (closed outlines + hatch fills) overlap the plot"""
    px0, py0, px1, py1 = _bbox(ring); H = py1 - py0
    plot_area = sv.area(ring)
    if H <= 0 or plot_area <= 0: return {'plot_area': plot_area, 'zones': [], 'touched_layers': []}
    sel = {}
    for name, L in geom['layers'].items():
        rs = []
        for rings, _c in L['regions']:
            allp = [p for r in rings for p in r]
            x0, y0, x1, y1 = _bbox(allp)
            if x1 < px0 or x0 > px1 or y1 < py0 or y0 > py1: continue
            rs.append(rings)
        if rs: sel[name] = rs
    acc = {n: 0.0 for n in sel}; dy = H / rows
    for j in range(rows):
        y = py0 + (j + .5) * dy
        P = _union(_intervals([ring], y))
        if not P: continue
        for name, rs in sel.items():
            iv = []
            for rings in rs: iv += _intervals(rings, y)
            acc[name] += _inter_len(P, _union(iv)) * dy
    zones = []
    for name, a in acc.items():
        if a > plot_area * 1e-4:
            a = min(a, plot_area)
            zones.append({'layer': name, 'area': round(a, 2), 'pct': round(100 * a / plot_area, 1), 'full': a >= plot_area * .995})
    zones.sort(key=lambda z: -z['pct'])
    return {'plot_area': plot_area, 'zones': zones, 'touched_layers': sorted(sel)}


# ------------------------------------------------------------------ preview picture
def _seg_clip(a, b, x0, y0, x1, y1):
    def code(p): return (p[0] < x0) | ((p[0] > x1) << 1) | ((p[1] < y0) << 2) | ((p[1] > y1) << 3)
    ca, cb = code(a), code(b)
    for _ in range(12):
        if not (ca | cb): return a, b
        if ca & cb: return None
        c = ca or cb
        if c & 8: x, y = a[0] + (b[0] - a[0]) * (y1 - a[1]) / (b[1] - a[1]), y1
        elif c & 4: x, y = a[0] + (b[0] - a[0]) * (y0 - a[1]) / (b[1] - a[1]), y0
        elif c & 2: x, y = x1, a[1] + (b[1] - a[1]) * (x1 - a[0]) / (b[0] - a[0])
        else: x, y = x0, a[1] + (b[1] - a[1]) * (x0 - a[0]) / (b[0] - a[0])
        if c == ca: a, ca = (x, y), code((x, y))
        else: b, cb = (x, y), code((x, y))
    return None


def window(ring, margin=.7, min_size=40.0):
    x0, y0, x1, y1 = _bbox(ring); w, h = x1 - x0, y1 - y0
    m = max(w, h, min_size / 2) * margin
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    half = max(w, h) / 2 + m
    return cx - half * 1.5, cy - half, cx + half * 1.5, cy + half            # 3:2 landscape window


def guess_category(name):
    """«گیلان - رشت - روستای X» -> 'گیلان / رشت'; otherwise by a keyword (روستا / شهر / مزرعه ...)"""
    parts = [x.strip() for x in re.split(r'\s[-–—]\s|[_،,|/]', name) if x.strip()]
    if len(parts) >= 2: return ' / '.join(parts[:-1])
    for kw, cat in (('روستا', 'روستاها'), ('دهستان', 'دهستان‌ها'), ('مزرعه', 'مزارع'), ('شهر', 'شهرها'), ('بخش', 'بخش‌ها'), ('شهرستان', 'شهرستان‌ها')):
        if kw in name: return cat
    return ''


def clean_name(filename):
    n = os.path.splitext(os.path.basename(filename or ''))[0]
    return re.sub(r'\s+', ' ', n.replace('_', ' ')).strip() or 'نقشه'


def diagnose(ring, bbox):
    """why a plot may not show up on a reference map"""
    x0, y0, x1, y1 = _bbox(ring); bx0, by0, bx1, by1 = bbox
    if not (x1 < bx0 or x0 > bx1 or y1 < by0 or y0 > by1): return {'inside': True, 'msg': ''}
    dx = max(bx0 - x1, x0 - bx1, 0); dy = max(by0 - y1, y0 - by1, 0); d = math.hypot(dx, dy)
    hint = ''
    if abs(x1) <= 180 and abs(y1) <= 90: hint = ' مختصات قطعه ظاهراً درجه (جغرافیایی) است؛ باید UTM باشد.'
    elif abs(bx1) <= 180 and abs(by1) <= 90: hint = ' نقشه‌ی مادر ظاهراً مختصات جغرافیایی (درجه) دارد؛ باید UTM باشد.'
    elif d > 100000: hint = ' فاصله خیلی زیاد است؛ احتمالاً منطقه‌ی UTM یا Datum نقشه‌ی مشتری با نقشه‌ی مادر فرق دارد (در تنظیمات «زون UTM پیش‌فرض» را بررسی کنید).'
    return {'inside': False, 'distance': round(d, 1), 'msg': f'قطعه داخل محدوده‌ی این نقشه‌ی مادر نیست (حدود {d:,.0f} متر فاصله).{hint}'}


def _clip_poly(pts, x0, y0, x1, y1):
    """Sutherland-Hodgman against a rectangle (fine for filling concave polygons too)"""
    def edge(P, inside, inter):
        out = []
        for i in range(len(P)):
            a, b = P[i - 1], P[i]
            if inside(b):
                if not inside(a): out.append(inter(a, b))
                out.append(b)
            elif inside(a): out.append(inter(a, b))
        return out
    def ix(a, b, x): t = (x - a[0]) / (b[0] - a[0]); return (x, a[1] + t * (b[1] - a[1]))
    def iy(a, b, y): t = (y - a[1]) / (b[1] - a[1]); return (a[0] + t * (b[0] - a[0]), y)
    P = pts
    for ins, it in ((lambda p: p[0] >= x0, lambda a, b: ix(a, b, x0)), (lambda p: p[0] <= x1, lambda a, b: ix(a, b, x1)),
                    (lambda p: p[1] >= y0, lambda a, b: iy(a, b, y0)), (lambda p: p[1] <= y1, lambda a, b: iy(a, b, y1))):
        if not P: return []
        P = edge(P, ins, it)
    return P


def _light(c):
    c = c.lstrip('#'); r, g, b = int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16)
    return r > 235 and g > 235 and b > 235


def preview_data(ring, geom, ov, labels=None, max_segments=90000):
    """-> {'svg': <svg id=rf-svg> with the plot, the hatch fills and the reference lines of a LARGE window (original colours),
            'layers': [...], 'diag': {...}, 'view': [x, y, w, h]}"""
    from xml.sax.saxutils import escape
    labels = labels or {}
    diag = diagnose(ring, geom['bbox'])
    sx0, sy0, sx1, sy1 = window(ring, margin=.8)
    if not diag['inside']:
        bx0, by0, bx1, by1 = geom['bbox']; px0, py0, px1, py1 = _bbox(ring)
        ux0, uy0, ux1, uy1 = min(bx0, px0), min(by0, py0), max(bx1, px1), max(by1, py1); m = max(ux1 - ux0, uy1 - uy0) * .08
        sx0, sy0, sx1, sy1 = ux0 - m, uy0 - m, ux1 + m, uy1 + m
    sw = sx1 - sx0; sh = sy1 - sy0
    k = 1000.0 / sw
    big = max(sw, sh) * 8
    cx, cy = (sx0 + sx1) / 2, (sy0 + sy1) / 2
    wx0, wy0, wx1, wy1 = cx - big, cy - big, cx + big, cy + big
    T = lambda p: ((p[0] - cx) * k, -(p[1] - cy) * k)
    view = [(sx0 - cx) * k, -(sy1 - cy) * k, sw * k, sh * k]
    hit = {z['layer']: z for z in ov['zones']}
    S = ['<svg id="rf-svg" xmlns="http://www.w3.org/2000/svg" viewBox="%.2f %.2f %.2f %.2f" preserveAspectRatio="xMidYMid meet" style="width:100%%;height:100%%;display:block;background:#fff;touch-action:none;cursor:grab;direction:ltr;font-family:Tahoma,Arial">' % tuple(view)]
    lay = []; budget = max_segments
    for key, L in geom['layers'].items():
        fills, lines, texts = [], {}, []
        for rings, col in L['fills']:
            allp = [p for r in rings for p in r]
            x0, y0, x1, y1 = _bbox(allp)
            if x1 < wx0 or x0 > wx1 or y1 < wy0 or y0 > wy1 or _light(col): continue
            inside = x0 >= wx0 and x1 <= wx1 and y0 >= wy0 and y1 <= wy1
            d = []
            for r in rings:
                rr = r if inside else _clip_poly(r, wx0, wy0, wx1, wy1)
                if len(rr) >= 3: d.append('M' + 'L'.join('%.2f,%.2f' % T(p) for p in rr) + 'Z')
            if d: fills.append('<path d="%s" fill="%s" fill-opacity="%s" fill-rule="evenodd" stroke="none"/>' % (''.join(d), col, '.5' if key in hit else '.34'))
        for pts, closed, col in L['lines']:
            x0, y0, x1, y1 = _bbox(pts)
            if x1 < wx0 or x0 > wx1 or y1 < wy0 or y0 > wy1 or budget <= 0: continue
            seq = pts + ([pts[0]] if closed else [])
            for a_, b_ in zip(seq, seq[1:]):
                c = _seg_clip(a_, b_, wx0, wy0, wx1, wy1)
                if c: (ax, ay), (bx, by) = T(c[0]), T(c[1]); lines.setdefault(col, []).append('M%.2f,%.2f L%.2f,%.2f' % (ax, ay, bx, by)); budget -= 1
        for x, y, t in L['texts']:
            if sx0 <= x <= sx1 and sy0 <= y <= sy1 and len(texts) < 40:
                px, py = T((x, y)); texts.append('<text x="%.1f" y="%.1f" data-fs="9" fill="%s">%s</text>' % (px, py, L['color'], escape(_rtl_text(t))))
        if fills or lines or texts:
            S.append('<g data-layer="%s">' % escape(key) + ''.join(fills) + ''.join('<path d="%s" fill="none" stroke="%s" stroke-width="%s" vector-effect="non-scaling-stroke"/>' % (''.join(v), col, 2.4 if key in hit else 1.2) for col, v in lines.items()) + ''.join(texts) + '</g>')
            lay.append({'name': key, 'label': labels.get(key) or key, 'color': L['color'], 'hit': key in hit, 'pct': hit[key]['pct'] if key in hit else None, 'fills': bool(fills)})
    px = [T(p) for p in ring]
    pts = ' '.join('%.2f,%.2f' % q for q in px)
    plot_w = max(_bbox(ring)[2] - _bbox(ring)[0], _bbox(ring)[3] - _bbox(ring)[1])
    S.append('<g data-fixed="1"><polygon points="%s" fill="#e11d48" fill-opacity=".30" stroke="#fff" stroke-width="7" stroke-linejoin="round" vector-effect="non-scaling-stroke"/><polygon points="%s" fill="none" stroke="#e11d48" stroke-width="3" stroke-linejoin="round" vector-effect="non-scaling-stroke"/>' % (pts, pts))
    if not diag['inside'] or plot_w * k < 40:
        mx, my = sum(q[0] for q in px) / len(px), sum(q[1] for q in px) / len(px)
        S.append('<circle cx="%.1f" cy="%.1f" r="%.1f" fill="none" stroke="#e11d48" stroke-width="3" vector-effect="non-scaling-stroke"/>' % (mx, my, max(18, plot_w * k * 1.4)))
    n_ = len(px)
    for i, (x, y) in enumerate(px, 1):
        S.append('<circle cx="%.1f" cy="%.1f" r="3.4" data-r="3.4" fill="#e11d48"/><text x="%.1f" y="%.1f" data-fs="15" font-weight="bold" fill="#9f1239" stroke="#fff" stroke-width="3" paint-order="stroke">%d</text>' % (x, y, x + 6, y - 6, i))
        x2, y2 = px[i % n_]; Ln = sv.dist(ring[i - 1], ring[i % n_])
        S.append('<text x="%.1f" y="%.1f" data-fs="11" text-anchor="middle" fill="#334155" stroke="#fff" stroke-width="3" paint-order="stroke">%.2f</text>' % ((x + x2) / 2, (y + y2) / 2, Ln))
    mx, my = sum(q[0] for q in px) / n_, sum(q[1] for q in px) / n_
    S.append('<text x="%.1f" y="%.1f" data-fs="15" font-weight="bold" text-anchor="middle" fill="#9f1239" stroke="#fff" stroke-width="3" paint-order="stroke">%.1f m²</text></g></svg>' % (mx, my, ov['plot_area']))
    return {'svg': ''.join(S), 'layers': sorted(lay, key=lambda x: (not x['hit'], -(x['pct'] or 0), x['label'])), 'diag': diag, 'view': view}


def themed_svg(geom, center, width_m, box_w, box_h, labels=None, legend=True, star=True):
    """A thematic map for the engineering-council sheet: the hatch colours + lines of the reference map around `center` (a window `width_m`
    metres wide), a legend of the layers seen in it and a red star on the plot. Returns an SVG fragment of size box_w x box_h (units of the sheet)."""
    from xml.sax.saxutils import escape
    labels = labels or {}
    cx, cy = center; k = box_w / float(width_m); height_m = box_h / k
    wx0, wy0, wx1, wy1 = cx - width_m / 2, cy - height_m / 2, cx + width_m / 2, cy + height_m / 2
    T = lambda p: ((p[0] - cx) * k + box_w / 2, box_h / 2 - (p[1] - cy) * k)
    out = ['<rect width="%.2f" height="%.2f" fill="#f3f1e8"/>' % (box_w, box_h)]
    seen = []; lw = max(box_w / 900.0, .12)
    for key, L in geom['layers'].items():
        fills, lines, present = [], {}, False
        for rings, col in L['fills']:
            allp = [q for r in rings for q in r]; x0, y0, x1, y1 = _bbox(allp)
            if x1 < wx0 or x0 > wx1 or y1 < wy0 or y0 > wy1 or _light(col): continue
            inside = x0 >= wx0 and x1 <= wx1 and y0 >= wy0 and y1 <= wy1; d = []
            for r in rings:
                rr = r if inside else _clip_poly(r, wx0, wy0, wx1, wy1)
                if len(rr) >= 3: d.append('M' + 'L'.join('%.2f,%.2f' % T(q) for q in rr) + 'Z')
            if d: fills.append('<path d="%s" fill="%s" fill-opacity=".88" fill-rule="evenodd"/>' % (''.join(d), col)); present = True
        for pts, closed, col in L['lines']:
            x0, y0, x1, y1 = _bbox(pts)
            if x1 < wx0 or x0 > wx1 or y1 < wy0 or y0 > wy1: continue
            seq = pts + ([pts[0]] if closed else [])
            for a_, b_ in zip(seq, seq[1:]):
                c = _seg_clip(a_, b_, wx0, wy0, wx1, wy1)
                if c: (ax, ay), (bx, by) = T(c[0]), T(c[1]); lines.setdefault(col, []).append('M%.2f,%.2f L%.2f,%.2f' % (ax, ay, bx, by)); present = True
        if present:
            out.append(''.join(fills) + ''.join('<path d="%s" fill="none" stroke="%s" stroke-width="%.3f"/>' % (''.join(v), col, lw) for col, v in lines.items()))
            seen.append((key, L['color'], bool(L['fills'])))
    sx, sy = T(center)
    if star:                                                          # red star on the plot
        r1, r2 = box_w * 0.022, box_w * 0.009
        pts = ' '.join('%.2f,%.2f' % (sx + (r1 if i % 2 == 0 else r2) * math.sin(math.pi * i / 5), sy - (r1 if i % 2 == 0 else r2) * math.cos(math.pi * i / 5)) for i in range(10))
        out.append('<polygon points="%s" fill="#e11d1d" stroke="#fff" stroke-width="%.2f"/>' % (pts, box_w * 0.0025))
    if legend and seen:
        fs = max(box_w * 0.016, 1.6); rows = seen[:12]; lw_ = box_w * 0.30; lh = fs * 1.5 * len(rows) + fs
        lx, ly = box_w - lw_ - box_w * 0.012, box_h * 0.02
        out.append('<rect x="%.2f" y="%.2f" width="%.2f" height="%.2f" fill="#fff" fill-opacity=".9" stroke="#999" stroke-width="%.2f"/>' % (lx, ly, lw_, lh, lw))
        for i, (key, col, fl) in enumerate(rows):
            yy = ly + fs * 1.25 + i * fs * 1.5
            out.append('<rect x="%.2f" y="%.2f" width="%.2f" height="%.2f" fill="%s" fill-opacity="%s"/>' % (lx + fs * .4, yy - fs * .7, fs * 1.5, fs * .8, col, '.88' if fl else '1'))
            out.append('<text x="%.2f" y="%.2f" font-size="%.2f" text-anchor="end">%s</text>' % (lx + lw_ - fs * .4, yy, fs, escape(_rtl_text((labels.get(key) or key.split(' | ')[0])[:30]))))
    return ''.join(out)


def _rtl_text(s):
    s = str(s)
    return '\u200f' + s + '\u200f' if any('\u0600' <= c <= '\u06ff' for c in s) else s


def _in_win(p, x0, y0, x1, y1): return x0 <= p[0] <= x1 and y0 <= p[1] <= y1


# ------------------------------------------------------------------ DXF copy with the plot added (dialect aware, text level)
def _esc(s): return ''.join(c if 32 <= ord(c) < 127 else '\\U+%04X' % ord(c) for c in str(s))


def append_plot(raw, ring, name='PLOT', note='', layer='PLOT_OVERLAY', extent=None):
    """raw: bytes of the mother DXF -> bytes of a copy with the plot (closed polyline + point numbers + area text) on a new layer"""
    text = raw.decode('latin-1')                                   # lossless round trip of every byte
    nl = '\r\n' if '\r\n' in text[:2000] else '\n'
    L = text.split(nl)
    m = re.search(r'\$ACADVER\s*\n?\s*1\s*\n?\s*AC(\d+)', text.replace('\r', ''))
    ver = int(m.group(1)) if m else 1009
    r13 = ver >= 1012

    def pairs(a=0):
        for i in range(a, len(L) - 1, 2): yield i, L[i].strip(), L[i + 1].strip()
    # handles
    next_h = 0x10000
    if r13:
        hs = 0
        for i, c, v in pairs():
            if c in ('5', '105', '330', '340', '350', '360') and re.fullmatch(r'[0-9A-Fa-f]+', v or ''):
                hs = max(hs, int(v, 16))
            if c == '9' and v == '$HANDSEED' and i + 3 < len(L) and L[i + 2].strip() == '5':
                try: hs = max(hs, int(L[i + 3].strip(), 16) - 1)
                except ValueError: pass
        next_h = hs + 1
    handles = []

    def new_h():
        nonlocal next_h
        h = '%X' % next_h; next_h += 1; handles.append(h); return h
    # model space block record + layer table handles
    ms_h, layer_tbl_h, layer_tbl_end = None, None, None
    cur_tbl = None; last_handle = None
    for i, c, v in pairs():
        if c == '0' and v == 'TABLE': cur_tbl = {'start': i}
        if cur_tbl is not None and c == '5' and 'h' not in cur_tbl: cur_tbl['h'] = v
        if cur_tbl is not None and c == '2' and 'name' not in cur_tbl: cur_tbl['name'] = v
        if c == '0' and v == 'ENDTAB':
            if cur_tbl and cur_tbl.get('name') == 'LAYER': layer_tbl_h, layer_tbl_end = cur_tbl.get('h'), i
            cur_tbl = None
        if c == '0': last_handle = None
        if c == '5': last_handle = v
        if c == '2' and v.lower() == '*model_space' and last_handle: ms_h = ms_h or last_handle
    # ENTITIES end
    ent_end, in_ent = None, False
    for i, c, v in pairs():
        if c == '0' and v == 'SECTION' and i + 3 < len(L) and L[i + 2].strip() == '2' and L[i + 3].strip() == 'ENTITIES': in_ent = True
        elif in_ent and c == '0' and v == 'ENDSEC': ent_end = i; break
    if ent_end is None: raise ValueError('بخش ENTITIES در فایل DXF پیدا نشد.')
    use_layer = layer if layer_tbl_end is not None else '0'
    pt = [(float(x), float(y)) for x, y in ring]
    x0, y0, x1, y1 = _bbox(pt); th = max(max(x1 - x0, y1 - y0) * 0.025, 0.2)

    def head(kind):
        s = ['0', kind]
        if r13:
            s += ['5', new_h()] + (['330', ms_h] if ms_h else []) + ['100', 'AcDbEntity']
        return s + ['8', use_layer, '62', '1']
    E = []
    if r13:
        E += head('LWPOLYLINE') + ['100', 'AcDbPolyline', '90', str(len(pt)), '70', '1']
        for x, y in pt: E += ['10', '%.4f' % x, '20', '%.4f' % y]
    else:
        E += ['0', 'POLYLINE', '8', use_layer, '62', '1', '66', '1', '70', '1']
        for x, y in pt: E += ['0', 'VERTEX', '8', use_layer, '10', '%.4f' % x, '20', '%.4f' % y, '30', '0.0']
        E += ['0', 'SEQEND', '8', use_layer]

    def text(x, y, s, h):
        t = head('TEXT') + (['100', 'AcDbText'] if r13 else [])
        t += ['10', '%.4f' % x, '20', '%.4f' % y, '30', '0.0', '40', '%.3f' % h, '1', _esc(s)]
        return t + (['100', 'AcDbText'] if r13 else [])
    for i, (x, y) in enumerate(pt, 1): E += text(x + th * .4, y + th * .4, str(i), th)
    cx, cy = sum(p[0] for p in pt) / len(pt), sum(p[1] for p in pt) / len(pt)
    E += text(cx - th * 4, cy, ('%s  %.2f m2' % (name, sv.area(pt))) + (('  ' + note) if note else ''), th * 1.1)
    # locator: a big ring + a big label, sized to the whole mother map, so the plot can be found when the drawing is shown in full
    diag_ext = math.hypot(extent[2] - extent[0], extent[3] - extent[1]) if extent else max(x1 - x0, y1 - y0) * 20
    rr = max(max(x1 - x0, y1 - y0) * 1.5, diag_ext * 0.01); big = max(diag_ext * 0.012, th * 2)
    ring_ent = head('CIRCLE') + (['100', 'AcDbCircle'] if r13 else []) + ['10', '%.4f' % cx, '20', '%.4f' % cy, '30', '0.0', '40', '%.3f' % rr]
    E += ring_ent
    E += text(cx + rr * 1.1, cy + rr * 0.2, '%s  %.0f m2' % (name, sv.area(pt)), big)
    # layer record
    LAY = []
    if layer_tbl_end is not None:
        LAY = ['0', 'LAYER'] + (['5', new_h()] + (['330', layer_tbl_h] if layer_tbl_h else []) + ['100', 'AcDbSymbolTableRecord', '100', 'AcDbLayerTableRecord'] if r13 else [])
        LAY += ['2', layer, '70', '0', '62', '1', '6', 'CONTINUOUS']
    # splice (entities first because they come later in the file)
    L[ent_end:ent_end] = E
    if LAY: L[layer_tbl_end:layer_tbl_end] = LAY
    if r13 and handles:                                            # $HANDSEED -> first unused handle
        for i, c, v in pairs():
            if c == '9' and v == '$HANDSEED' and L[i + 2].strip() == '5': L[i + 3] = '%X' % next_h; break
    return nl.join(L).encode('latin-1')


# ------------------------------------------------------------------ DWG <-> DXF (ODA File Converter / LibreDWG)
def find_converter(custom=''):
    """(kind, path) or None. Looks at the path typed in the settings, every drive letter (Program Files, ODA ...), the registry and PATH."""
    custom = (custom or '').strip().strip('"')
    if custom:
        if os.path.isdir(custom):
            for n in ('ODAFileConverter.exe', 'ODAFileConverter'):
                if os.path.isfile(os.path.join(custom, n)): return ('oda', os.path.join(custom, n))
        elif os.path.isfile(custom): return ('oda', custom)
    env = os.environ.get('ODA_FILE_CONVERTER')
    if env and os.path.isfile(env): return ('oda', env)
    pats = []
    if os.name == 'nt':
        for d in 'CDEFGHIJKLMNOPQRSTUVWXYZ':
            for sub in ('Program Files\\ODA', 'Program Files (x86)\\ODA', 'ODA', 'Program Files', 'Program Files (x86)'):
                pats.append('%s:\\%s\\*\\ODAFileConverter.exe' % (d, sub)); pats.append('%s:\\%s\\*ODA*\\ODAFileConverter.exe' % (d, sub))
                pats.append('%s:\\%s\\ODAFileConverter.exe' % (d, sub))
        try:
            import winreg
            for root in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
                for sub in (r'SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall', r'SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall'):
                    try: k = winreg.OpenKey(root, sub)
                    except OSError: continue
                    for i in range(winreg.QueryInfoKey(k)[0]):
                        try:
                            sk = winreg.OpenKey(k, winreg.EnumKey(k, i))
                            nm = winreg.QueryValueEx(sk, 'DisplayName')[0]
                            if 'ODA File Converter' in str(nm):
                                for fld in ('InstallLocation', 'DisplayIcon'):
                                    try:
                                        v = str(winreg.QueryValueEx(sk, fld)[0]).strip('"').split(',')[0]
                                        pats.append(v if v.lower().endswith('.exe') else os.path.join(v, 'ODAFileConverter.exe'))
                                    except OSError: pass
                        except OSError: continue
        except ImportError: pass
    else:
        pats += ['/usr/bin/ODAFileConverter', '/opt/ODAFileConverter*/ODAFileConverter', '/opt/*/ODAFileConverter']
    for pat in pats:
        g = sorted(glob.glob(pat))
        if g: return ('oda', g[-1])
    p = shutil.which('ODAFileConverter')
    if p: return ('oda', p)
    p = shutil.which('dwg2dxf')
    if p: return ('libredwg', p)
    return None


def _work_dir():
    """ODA is a C++ program that mishandles non-ASCII paths (e.g. a Persian Windows user name): work in an ASCII-only folder"""
    cands = []
    if os.name == 'nt':
        cands += [os.environ.get('PUBLIC', ''), os.path.join(os.environ.get('SystemRoot', r'C:\\Windows'), 'Temp'), os.environ.get('PROGRAMDATA', ''), 'C:\\']
    cands.append(tempfile.gettempdir())
    for c in cands:
        if c and os.path.isdir(c) and all(ord(ch) < 128 for ch in c):
            try: return tempfile.mkdtemp(prefix='smconv_', dir=c)
            except OSError: continue
    return tempfile.mkdtemp(prefix='smconv_')


def convert(raw, src_ext, dst_ext, custom=''):
    """bytes of a .dwg/.dxf -> bytes of the other format. Raises RuntimeError with a Persian explanation."""
    conv = find_converter(custom)
    if not conv:
        raise RuntimeError('برنامه‌ی «ODA File Converter» پیدا نشد. اگر نصب است، مسیر کامل ODAFileConverter.exe را در تنظیمات (کارت نقشه) بنویسید و «تست ODA» را بزنید؛ یا فایل را در اتوکد با Save As به DXF تبدیل کنید.')
    kind, exe = conv
    work = _work_dir()
    try:
        i, o = os.path.join(work, 'in'), os.path.join(work, 'out'); os.makedirs(i); os.makedirs(o)
        sp = os.path.join(i, 'f.' + src_ext.strip('.')); open(sp, 'wb').write(raw)
        if kind == 'oda':
            cmd = [exe, i, o, 'ACAD2018', dst_ext.strip('.').upper(), '0', '1', 'f.' + src_ext.strip('.')]
        else:
            if dst_ext.strip('.').lower() != 'dxf': raise RuntimeError('LibreDWG فقط DWG را به DXF تبدیل می‌کند؛ برای ساخت DWG به «ODA File Converter» نیاز است.')
            cmd = [exe, '-o', os.path.join(o, 'f.dxf'), sp]
        try:
            r = subprocess.run(cmd, capture_output=True, timeout=240, creationflags=0x08000000 if os.name == 'nt' else 0)
        except subprocess.TimeoutExpired:
            raise RuntimeError('تبدیل بیش از ۴ دقیقه طول کشید و متوقف شد (ODA را یک بار دستی باز کنید و شرایط/لایسنس آن را تایید کنید).')
        except OSError as e:
            raise RuntimeError('اجرای ODA ناموفق بود: %s (مسیر: %s)' % (e, exe))
        outs = [x for x in os.listdir(o) if x.lower().endswith('.' + dst_ext.strip('.').lower())]
        if not outs:
            msg = (r.stderr or r.stdout or b'').decode('utf-8', 'replace').strip()[:300]
            raise RuntimeError('تبدیل فایل ناموفق بود (کد %s)%s. ODA را یک بار از منوی استارت باز کنید و در صورت پرسیدن، لایسنس را تایید کنید؛ فایل نباید در برنامه‌ی دیگری باز باشد.' % (r.returncode, (': ' + msg) if msg else ''))
        return open(os.path.join(o, outs[0]), 'rb').read()
    finally:
        shutil.rmtree(work, ignore_errors=True)


def diagnose_converter(custom=''):
    """for the settings page: where is ODA, and does a real round trip work?"""
    conv = find_converter(custom); out = {'found': bool(conv), 'path': conv[1] if conv else '', 'kind': conv[0] if conv else '', 'steps': []}
    if not conv:
        out['msg'] = 'ODA File Converter پیدا نشد. مسیر ODAFileConverter.exe را در کادر تنظیمات بنویسید (مثلاً C:\\Program Files\\ODA\\ODAFileConverter 26.5.0\\ODAFileConverter.exe).'
        return out
    tiny = ('0\r\nSECTION\r\n2\r\nENTITIES\r\n0\r\nLINE\r\n8\r\n0\r\n10\r\n0\r\n20\r\n0\r\n30\r\n0\r\n11\r\n10\r\n21\r\n10\r\n31\r\n0\r\n0\r\nENDSEC\r\n0\r\nEOF\r\n').encode()
    try:
        dwg = convert(tiny, 'dxf', 'dwg', custom); out['steps'].append(('DXF → DWG', True, '%d بایت' % len(dwg)))
        back = convert(dwg, 'dwg', 'dxf', custom); out['steps'].append(('DWG → DXF', True, '%d بایت' % len(back)))
        out['ok'] = True; out['msg'] = 'ODA درست کار می‌کند.'
    except RuntimeError as e:
        out['steps'].append(('تبدیل آزمایشی', False, str(e))); out['ok'] = False; out['msg'] = str(e)
    return out


def _nearest_aci(hexcol):
    c = hexcol.lstrip('#'); r, g, b = int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16)
    best, bd = 7, 1e9
    for i in list(range(1, 10)) + list(range(10, 250, 1)):
        R, G, B = dxfgeo.aci_rgb(i); d = (R - r) ** 2 + (G - g) ** 2 + (B - b) ** 2
        if d < bd: best, bd = i, d
    return best


def simple_dxf(geom, ring, name='PLOT', note=''):
    """a clean R12 DXF written from scratch: every line / hatch outline of the reference map (own layers and colours) + the plot on layer PLOT_OVERLAY. Opens everywhere."""
    names = list(geom['layers']) + ['PLOT_OVERLAY']
    safe, used = {}, set()
    for n in names:
        b = re.sub(r'_+', '_', re.sub(r'[^A-Za-z0-9_\-$]', '_', _esc(n))).strip('_')[:40] or 'LAYER'
        nm, k = b, 1
        while nm in used: k += 1; nm = '%s_%d' % (b, k)
        used.add(nm); safe[n] = nm
    safe['PLOT_OVERLAY'] = 'PLOT_OVERLAY'
    o = ['0', 'SECTION', '2', 'HEADER', '9', '$ACADVER', '1', 'AC1009', '0', 'ENDSEC', '0', 'SECTION', '2', 'TABLES', '0', 'TABLE', '2', 'LAYER', '70', str(len(names))]
    for n in names:
        col = 1 if n == 'PLOT_OVERLAY' else _nearest_aci(geom['layers'][n]['color'])
        o += ['0', 'LAYER', '2', safe[n], '70', '0', '62', str(col), '6', 'CONTINUOUS']
    o += ['0', 'ENDTAB', '0', 'ENDSEC', '0', 'SECTION', '2', 'ENTITIES']

    def poly(layer, pts, closed, color=None):
        o.extend(['0', 'POLYLINE', '8', layer, '66', '1', '70', '1' if closed else '0'] + (['62', str(color)] if color else []))
        for x, y in pts: o.extend(['0', 'VERTEX', '8', layer, '10', '%.4f' % x, '20', '%.4f' % y, '30', '0.0'])
        o.extend(['0', 'SEQEND', '8', layer])
    for n, L in geom['layers'].items():
        for pts, closed, col in L['lines']: poly(safe[n], pts, closed)
        for rings, col in L['fills']:
            for r in rings: poly(safe[n], r, True)
        for x, y, t in L['texts']: o.extend(['0', 'TEXT', '8', safe[n], '10', '%.4f' % x, '20', '%.4f' % y, '30', '0.0', '40', '2.0', '1', _esc(t)])
    pt = [(float(x), float(y)) for x, y in ring]
    poly('PLOT_OVERLAY', pt, True, 1)
    x0, y0, x1, y1 = _bbox(pt); th = max(max(x1 - x0, y1 - y0) * 0.025, 0.2)
    for i, (x, y) in enumerate(pt, 1): o.extend(['0', 'TEXT', '8', 'PLOT_OVERLAY', '62', '1', '10', '%.4f' % (x + th * .4), '20', '%.4f' % (y + th * .4), '30', '0.0', '40', '%.3f' % th, '1', str(i)])
    cx, cy = sum(p[0] for p in pt) / len(pt), sum(p[1] for p in pt) / len(pt)
    o.extend(['0', 'TEXT', '8', 'PLOT_OVERLAY', '62', '1', '10', '%.4f' % (cx - th * 4), '20', '%.4f' % cy, '30', '0.0', '40', '%.3f' % (th * 1.1), '1', _esc(('%s  %.2f m2' % (name, sv.area(pt))) + (('  ' + note) if note else ''))])
    bx0, by0, bx1, by1 = geom['bbox']; diag_ext = math.hypot(bx1 - bx0, by1 - by0); rr = max(max(x1 - x0, y1 - y0) * 1.5, diag_ext * 0.01); big = max(diag_ext * 0.012, th * 2)
    o.extend(['0', 'CIRCLE', '8', 'PLOT_OVERLAY', '62', '1', '10', '%.4f' % cx, '20', '%.4f' % cy, '30', '0.0', '40', '%.3f' % rr])
    o.extend(['0', 'TEXT', '8', 'PLOT_OVERLAY', '62', '1', '10', '%.4f' % (cx + rr * 1.1), '20', '%.4f' % (cy + rr * .2), '30', '0.0', '40', '%.3f' % big, '1', _esc('%s  %.0f m2' % (name, sv.area(pt)))])
    o.extend(['0', 'ENDSEC', '0', 'EOF'])
    return '\r\n'.join(o).encode('latin-1')
