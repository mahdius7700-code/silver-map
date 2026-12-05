"""Survey helpers: ASCII-DXF reader/writer, geometry, UTM<->lat/lon, equal subdivision, KML, SVG sheet.
Pure Python (no third-party dependencies). pyproj is used only for the optional ED50 datum."""
import math, re, zipfile, io, datetime as _dt
from xml.sax.saxutils import escape

# ------------------------------------------------------------------ DXF reader
def _pairs(text):
    lines = text.splitlines()
    for i in range(0, len(lines) - 1, 2):
        try: yield int(lines[i].strip()), lines[i + 1].strip()
        except ValueError: continue

def decode_dxf(raw):
    if raw[:18] == b'AutoCAD Binary DXF':
        raise ValueError('فایل DXF باینری است؛ در AutoCAD با گزینه ASCII ذخیره کنید (Save As → DXF).')
    if raw[:4] in (b'AC10', b'AC12', b'AC14', b'AC15', b'AC18', b'AC21', b'AC24', b'AC27', b'AC32'):
        raise ValueError('این فایل DWG است. در AutoCAD با Save As آن را به DXF تبدیل کنید (یا ابزار رایگان ODA File Converter).')
    for enc in ('utf-8-sig', 'cp1256', 'latin-1'):
        try: return raw.decode(enc)
        except UnicodeDecodeError: continue
    return raw.decode('latin-1', 'replace')

def _unesc(s):
    return re.sub(r'\\U\+([0-9A-Fa-f]{4})', lambda m: chr(int(m.group(1), 16)), s).replace('%%c', 'Ø')

def parse_dxf(raw):
    """returns list of entities: {'t': 'poly'|'line'|'circle'|'arc'|'text', 'layer', ...}"""
    text = decode_dxf(raw)
    ents, cur, in_ent, poly = [], None, False, None
    def flush():
        nonlocal cur, poly
        if cur is None: return
        t = cur['type']
        if t == 'LINE' and 'x1' in cur and 'x2' in cur:
            ents.append({'t': 'line', 'layer': cur['layer'], 'pts': [(cur['x1'], cur['y1']), (cur['x2'], cur['y2'])], 'closed': False})
        elif t == 'LWPOLYLINE':
            ents.append({'t': 'poly', 'layer': cur['layer'], 'pts': cur['pts'], 'closed': bool(cur.get('flag', 0) & 1)})
        elif t == 'POLYLINE':
            poly = {'t': 'poly', 'layer': cur['layer'], 'pts': [], 'closed': bool(cur.get('flag', 0) & 1)}
        elif t == 'VERTEX' and poly is not None and 'x1' in cur:
            if not (cur.get('flag', 0) & 16): poly['pts'].append((cur['x1'], cur['y1']))
        elif t == 'SEQEND' and poly is not None:
            ents.append(poly); poly = None
        elif t == 'CIRCLE' and 'x1' in cur:
            ents.append({'t': 'circle', 'layer': cur['layer'], 'c': (cur['x1'], cur['y1']), 'r': cur.get('r', 0)})
        elif t == 'ARC' and 'x1' in cur:
            ents.append({'t': 'arc', 'layer': cur['layer'], 'c': (cur['x1'], cur['y1']), 'r': cur.get('r', 0), 'a0': cur.get('a0', 0), 'a1': cur.get('a1', 360)})
        elif t in ('TEXT', 'MTEXT') and 'x1' in cur and cur.get('s'):
            ents.append({'t': 'text', 'layer': cur['layer'], 'p': (cur['x1'], cur['y1']), 's': _unesc(cur['s']), 'h': cur.get('r', 1), 'rot': cur.get('a0', 0)})
        cur = None
    section = None; expect_name = False; skip_block = False
    for code, val in _pairs(text):
        if code == 0:
            if section == 'ENTITIES' and cur is not None: flush()
            if val == 'SECTION': expect_name = True; continue
            if val == 'ENDSEC': section = None; continue
            if section == 'ENTITIES':
                cur = {'type': val, 'layer': '0', 'pts': []}
            continue
        if expect_name and code == 2:
            section = val; expect_name = False; continue
        if section != 'ENTITIES' or cur is None: continue
        if code == 8: cur['layer'] = val
        elif code == 70:
            try: cur['flag'] = int(val)
            except ValueError: pass
        elif code == 10:
            x = float(val); cur['x1'] = x; cur['_lx'] = x
        elif code == 20:
            y = float(val); cur['y1'] = y
            if cur['type'] == 'LWPOLYLINE' and '_lx' in cur: cur['pts'].append((cur['_lx'], y))
        elif code == 11: cur['x2'] = float(val)
        elif code == 21: cur['y2'] = float(val)
        elif code == 40: cur['r'] = float(val)
        elif code == 50: cur['a0'] = float(val)
        elif code == 51: cur['a1'] = float(val)
        elif code in (1, 3) and cur['type'] in ('TEXT', 'MTEXT'): cur['s'] = cur.get('s', '') + val
    if section == 'ENTITIES' and cur is not None: flush()
    return ents

def arc_pts(e, step=6):
    a0, a1 = e['a0'], e['a1']
    if a1 <= a0: a1 += 360
    n = max(4, int((a1 - a0) / step))
    return [(e['c'][0] + e['r'] * math.cos(math.radians(a0 + (a1 - a0) * i / n)), e['c'][1] + e['r'] * math.sin(math.radians(a0 + (a1 - a0) * i / n))) for i in range(n + 1)]

# ------------------------------------------------------------------ geometry
def area(pts):
    s = 0.0
    for i in range(len(pts)):
        x1, y1 = pts[i]; x2, y2 = pts[(i + 1) % len(pts)]
        s += x1 * y2 - x2 * y1
    return abs(s) / 2

def signed_area(pts):
    return sum(pts[i][0] * pts[(i + 1) % len(pts)][1] - pts[(i + 1) % len(pts)][0] * pts[i][1] for i in range(len(pts))) / 2

def dist(a, b): return math.hypot(a[0] - b[0], a[1] - b[1])

def clean_ring(pts, tol=1e-6):
    out = []
    for p in pts:
        if not out or dist(p, out[-1]) > tol: out.append(p)
    if len(out) > 1 and dist(out[0], out[-1]) <= tol: out.pop()
    return out

def find_boundaries(ents):
    """closed polylines + closed loops made of LINEs; returns [{'layer','pts','area'}] largest first"""
    res = []
    for e in ents:
        if e['t'] == 'poly' and len(e['pts']) >= 3:
            p = clean_ring(e['pts'])
            closed = e['closed'] or (len(e['pts']) > 3 and dist(e['pts'][0], e['pts'][-1]) < 1e-6)
            if closed and len(p) >= 3: res.append({'layer': e['layer'], 'pts': p})
    segs = [e['pts'] for e in ents if e['t'] == 'line' or (e['t'] == 'poly' and not e['closed'])]
    segs2 = []
    for s in segs:
        for i in range(len(s) - 1): segs2.append((s[i], s[i + 1]))
    key = lambda p: (round(p[0], 3), round(p[1], 3))
    adj = {}
    for a, b in segs2:
        adj.setdefault(key(a), []).append((key(b), b)); adj.setdefault(key(b), []).append((key(a), a))
    seen = set()
    for start in list(adj):
        if start in seen: continue
        comp, stack = set(), [start]
        while stack:
            k = stack.pop()
            if k in comp: continue
            comp.add(k); stack.extend(n for n, _ in adj[k])
        seen |= comp
        if len(comp) >= 3 and all(len(adj[k]) == 2 for k in comp):
            ring, prev, k = [], None, start
            for _ in range(len(comp)):
                ring.append(k)
                nxt = [n for n, _ in adj[k] if n != prev]
                prev, k = k, (nxt[0] if nxt else adj[k][0][0])
            res.append({'layer': 'LINES', 'pts': [(float(a), float(b)) for a, b in ring]})
    for r in res: r['area'] = area(r['pts'])
    res.sort(key=lambda r: -r['area'])
    return [r for r in res if r['area'] > 1e-6]

def edge_info(pts):
    return [{'i': i, 'len': dist(pts[i], pts[(i + 1) % len(pts)])} for i in range(len(pts))]

# ------------------------------------------------------------------ subdivision
def _clip(poly, nx, ny, d, keep_less=True):
    """keep part where n·p <= d (or >= d). Sutherland–Hodgman against a half-plane."""
    def inside(p):
        v = nx * p[0] + ny * p[1]
        return v <= d + 1e-12 if keep_less else v >= d - 1e-12
    out = []
    for i in range(len(poly)):
        a, b = poly[i], poly[(i + 1) % len(poly)]
        ia, ib = inside(a), inside(b)
        if ia: out.append(a)
        if ia != ib:
            va, vb = nx * a[0] + ny * a[1] - d, nx * b[0] + ny * b[1] - d
            t = va / (va - vb)
            out.append((a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1])))
    return out

def split_equal(pts, n, axis='length', ref_edge=None):
    """Split a polygon into n equal-area parts with parallel cut lines.
    axis='length': parts are stacked along the longest side direction; 'width': along the perpendicular."""
    pts = clean_ring(pts)
    if ref_edge is None:
        ref_edge = max(range(len(pts)), key=lambda i: dist(pts[i], pts[(i + 1) % len(pts)]))
    a, b = pts[ref_edge], pts[(ref_edge + 1) % len(pts)]
    L = dist(a, b); ux, uy = (b[0] - a[0]) / L, (b[1] - a[1]) / L      # along longest edge
    nx, ny = (ux, uy) if axis == 'length' else (-uy, ux)               # sweep direction
    vals = [nx * p[0] + ny * p[1] for p in pts]
    lo, hi = min(vals), max(vals)
    total = area(pts)
    cuts = []
    for k in range(1, n):
        target = total * k / n
        l, h = lo, hi
        for _ in range(80):
            m = (l + h) / 2
            part = _clip(pts, nx, ny, m, True)
            if len(part) >= 3 and area(part) < target: l = m
            else: h = m
        cuts.append((l + h) / 2)
    bounds = [None] + cuts + [None]
    parts = []
    for i in range(n):
        poly = pts
        if bounds[i] is not None: poly = _clip(poly, nx, ny, bounds[i], False)
        if bounds[i + 1] is not None: poly = _clip(poly, nx, ny, bounds[i + 1], True)
        poly = clean_ring(poly, 1e-7)
        parts.append(poly)
    # remove collinear leftovers
    return [simplify(p) for p in parts]

def simplify(p, tol=1e-7):
    out = []
    n = len(p)
    for i in range(n):
        a, b, c = p[i - 1], p[i], p[(i + 1) % n]
        cross = (b[0] - a[0]) * (c[1] - b[1]) - (b[1] - a[1]) * (c[0] - b[0])
        if abs(cross) > tol * max(1, dist(a, b) * dist(b, c)): out.append(b)
    return out if len(out) >= 3 else p

# ------------------------------------------------------------------ UTM (WGS84, Krüger series) and optional ED50
_A = 6378137.0; _F = 1 / 298.257223563; _K0 = 0.9996
_N = _F / (2 - _F); _AA = _A / (1 + _N) * (1 + _N ** 2 / 4 + _N ** 4 / 64)
_AL = [_N / 2 - 2 * _N ** 2 / 3 + 5 * _N ** 3 / 16, 13 * _N ** 2 / 48 - 3 * _N ** 3 / 5, 61 * _N ** 3 / 240]
_BE = [_N / 2 - 2 * _N ** 2 / 3 + 37 * _N ** 3 / 96, _N ** 2 / 48 + _N ** 3 / 15, 17 * _N ** 3 / 480]
_E2 = _F * (2 - _F); _E = math.sqrt(_E2)

def utm_to_ll(e, n, zone, north=True):
    x = (e - 500000.0) / (_K0 * _AA); y = (n - (0 if north else 10000000.0)) / (_K0 * _AA)
    xi, eta = y, x
    for j, b in enumerate(_BE, 1):
        xi -= b * math.sin(2 * j * y) * math.cosh(2 * j * x)
        eta -= b * math.cos(2 * j * y) * math.sinh(2 * j * x)
    chi = math.asin(math.sin(xi) / math.cosh(eta))
    # conformal -> geodetic latitude
    lat = chi
    for c, k in ((_E2 / 2 + 5 * _E2 ** 2 / 24 + _E2 ** 3 / 12 + 13 * _E2 ** 4 / 360, 2),
                 (7 * _E2 ** 2 / 48 + 29 * _E2 ** 3 / 240 + 811 * _E2 ** 4 / 11520, 4),
                 (7 * _E2 ** 3 / 120 + 81 * _E2 ** 4 / 1120, 6), (4279 * _E2 ** 4 / 161280, 8)):
        lat += c * math.sin(k * chi)
    lon = math.radians((zone - 1) * 6 - 180 + 3) + math.atan2(math.sinh(eta), math.cos(xi))
    return math.degrees(lat), math.degrees(lon)

def ll_to_utm(lat, lon, zone):
    phi = math.radians(lat); lam = math.radians(lon) - math.radians((zone - 1) * 6 - 180 + 3)
    t = math.sinh(math.atanh(math.sin(phi)) - _E * math.atanh(_E * math.sin(phi)))
    xi = math.atan2(t, math.cos(lam)); eta = math.atanh(math.sin(lam) / math.sqrt(1 + t * t))
    x, y = eta, xi
    for j, a in enumerate(_AL, 1):
        y += a * math.sin(2 * j * xi) * math.cosh(2 * j * eta)
        x += a * math.cos(2 * j * xi) * math.sinh(2 * j * eta)
    return 500000.0 + _K0 * _AA * x, _K0 * _AA * y

def to_wgs84(e, n, zone, datum='WGS84', north=True):
    if datum == 'WGS84': return utm_to_ll(e, n, zone, north)
    try:
        from pyproj import Transformer
    except ImportError:
        raise ValueError('برای datum غیر از WGS84 باید pyproj نصب باشد (start.bat را دوباره اجرا کنید).')
    epsg = {'ED50': 23000 + zone}.get(datum)
    tr = Transformer.from_crs(f'EPSG:{epsg}', 'EPSG:4326', always_xy=True)
    lon, lat = tr.transform(e, n); return lat, lon

def looks_like_utm(pts):
    return all(100000 <= p[0] <= 900000 and 1000000 <= p[1] <= 9500000 for p in pts)

# ------------------------------------------------------------------ KML
def kml_doc(name, items):
    """items: list of dicts {name, desc, ring:[(lat,lon)], points:bool}; returns KML string"""
    def coords(ring):
        r = ring + [ring[0]]
        return ' '.join(f'{lon:.8f},{lat:.8f},0' for lat, lon in r)
    pm = []
    for it in items:
        pm.append(f'<Placemark><name>{escape(it["name"])}</name><description>{escape(it.get("desc", ""))}</description><styleUrl>#parcel</styleUrl>'
                  f'<Polygon><tessellate>1</tessellate><outerBoundaryIs><LinearRing><coordinates>{coords(it["ring"])}</coordinates></LinearRing></outerBoundaryIs></Polygon></Placemark>')
        if it.get('points'):
            for i, (lat, lon) in enumerate(it['ring'], 1):
                pm.append(f'<Placemark><name>{escape(it["name"])} - P{i}</name><Point><coordinates>{lon:.8f},{lat:.8f},0</coordinates></Point></Placemark>')
    return ('<?xml version="1.0" encoding="UTF-8"?>\n<kml xmlns="http://www.opengis.net/kml/2.2"><Document>'
            f'<name>{escape(name)}</name><Style id="parcel"><LineStyle><color>ff0000ff</color><width>2</width></LineStyle><PolyStyle><color>4d00ffff</color></PolyStyle></Style>'
            + ''.join(pm) + '</Document></kml>')

# ------------------------------------------------------------------ DXF writer (R12 ASCII, \U+ escapes for non-ASCII)
def _esc(s): return ''.join(c if ord(c) < 128 else '\\U+%04X' % ord(c) for c in str(s))

class DxfOut:
    def __init__(self, font='Tahoma'):
        self.layers = {'0'}; self.body = []; self.font = font
    def _l(self, layer): self.layers.add(layer)
    def line(self, a, b, layer='0'):
        self._l(layer); self.body.append(f'0\nLINE\n8\n{layer}\n10\n{a[0]:.4f}\n20\n{a[1]:.4f}\n30\n0.0\n11\n{b[0]:.4f}\n21\n{b[1]:.4f}\n31\n0.0\n')
    def poly(self, pts, layer='0', closed=True):
        self._l(layer); s = f'0\nPOLYLINE\n8\n{layer}\n66\n1\n70\n{1 if closed else 0}\n'
        for p in pts: s += f'0\nVERTEX\n8\n{layer}\n10\n{p[0]:.4f}\n20\n{p[1]:.4f}\n30\n0.0\n'
        self.body.append(s + f'0\nSEQEND\n8\n{layer}\n')
    def circle(self, c, r, layer='0'):
        self._l(layer); self.body.append(f'0\nCIRCLE\n8\n{layer}\n10\n{c[0]:.4f}\n20\n{c[1]:.4f}\n30\n0.0\n40\n{r:.4f}\n')
    def text(self, p, s, h, layer='0', rot=0, align=None):
        self._l(layer); a = ''
        if align == 'center': a = f'72\n1\n11\n{p[0]:.4f}\n21\n{p[1]:.4f}\n31\n0.0\n73\n2\n'
        elif align == 'right': a = f'72\n2\n11\n{p[0]:.4f}\n21\n{p[1]:.4f}\n31\n0.0\n73\n0\n'
        self.body.append(f'0\nTEXT\n8\n{layer}\n7\nSTD\n10\n{p[0]:.4f}\n20\n{p[1]:.4f}\n30\n0.0\n40\n{h:.4f}\n1\n{_esc(s)}\n50\n{rot:.3f}\n{a}')
    def dump(self):
        lay = ''.join(f'0\nLAYER\n2\n{n}\n70\n0\n62\n7\n6\nCONTINUOUS\n' for n in sorted(self.layers))
        return ('0\nSECTION\n2\nHEADER\n9\n$ACADVER\n1\nAC1009\n0\nENDSEC\n'
                '0\nSECTION\n2\nTABLES\n0\nTABLE\n2\nLTYPE\n70\n1\n0\nLTYPE\n2\nCONTINUOUS\n70\n0\n3\nSolid line\n72\n65\n73\n0\n40\n0.0\n0\nENDTAB\n'
                f'0\nTABLE\n2\nLAYER\n70\n{len(self.layers)}\n{lay}0\nENDTAB\n'
                f'0\nTABLE\n2\nSTYLE\n70\n1\n0\nSTYLE\n2\nSTD\n70\n0\n40\n0.0\n41\n1.0\n50\n0.0\n71\n0\n42\n2.5\n3\n{self.font}.ttf\n4\n\n0\nENDTAB\n0\nENDSEC\n'
                '0\nSECTION\n2\nENTITIES\n' + ''.join(self.body) + '0\nENDSEC\n0\nEOF\n')

# ------------------------------------------------------------------ sheet layout (shared by SVG/PDF and DXF)
PAPER = {'A4': (297.0, 210.0), 'A3': (420.0, 297.0)}
STRIP = 9.0                                   # height of the strip under the drawing window (disclaimer)
DISCLAIMER = 'برداشت نقاط با ارائه متقاضی انجام گردیده است و دلیل بر میزان و مالکیت آن نمی‌باشد.'
SCALES = [50, 100, 200, 250, 500, 1000, 1500, 2000, 2500, 5000, 10000, 25000]

def fa(s):
    return str(s).translate(str.maketrans('0123456789', '۰۱۲۳۴۵۶۷۸۹'))

def sheet_layout(pts_list, paper='A3', ctx_bounds=None, forced=None):
    """choose scale so that all given polygons (in metres) fit the drawing window."""
    W, H = PAPER[paper]
    m = 10.0
    side = 92.0 if paper == 'A3' else 70.0
    win = (m + 4, m + 4, W - m - side - 8, H - 2 * m - 8 - STRIP)   # x, y, w, h of drawing window (mm from top-left)
    xs = [p[0] for pl in pts_list for p in pl]; ys = [p[1] for pl in pts_list for p in pl]
    if ctx_bounds: xs += [ctx_bounds[0], ctx_bounds[2]]; ys += [ctx_bounds[1], ctx_bounds[3]]
    bw, bh = max(xs) - min(xs) or 1, max(ys) - min(ys) or 1
    usable_w, usable_h = win[2] - 24, win[3] - 24
    need = max(bw * 1000 / usable_w, bh * 1000 / usable_h)
    scale = next((s for s in SCALES if s >= need), int(math.ceil(need / 1000) * 1000))
    if forced: scale = int(forced)
    return {'W': W, 'H': H, 'win': win, 'scale': scale, 'cx': (max(xs) + min(xs)) / 2, 'cy': (max(ys) + min(ys)) / 2, 'm': m, 'side': side}

def make_xf(lay):
    wx, wy, ww, wh = lay['win']; k = 1000.0 / lay['scale']
    return lambda p: (wx + ww / 2 + (p[0] - lay['cx']) * k, wy + wh / 2 - (p[1] - lay['cy']) * k)

def _wrap(s, n):
    lines, cur = [], ''
    for w in str(s or '').split():
        if cur and len(cur) + 1 + len(w) > n: lines.append(cur); cur = w
        else: cur = (cur + ' ' + w).strip()
    if cur: lines.append(cur)
    return lines[:4] or ['']

def fmt_area(a):
    """1200.00 -> '1200', 1234.50 -> '1234.5' (also used for file names)"""
    t = f'{a:.2f}'.rstrip('0').rstrip('.')
    return t or '0'

def panel_items(d, lay, ring, utm):
    """The side panel as primitives, shared by the SVG/PDF and the DXF sheet (mm from the top-left of the sheet):
    ('rect',x,y,w,h,fill) | ('line',x1,y1,x2,y2) | ('text',x,y,str,size,anchor,bold)"""
    W, H = lay['W'], lay['H']; wx, wy, ww, wh = lay['win']
    px = wx + ww + 3; pw = W - lay['m'] - 3 - px; bottom = H - lay['m'] - 4
    f = d.get('fields', {}); n = len(ring); it = []
    y = wy
    it.append(('text', px + pw / 2, y + 5, d.get('title', 'نقشه کروکی قطعه'), 5, 'middle', True)); y += 9
    it.append(('text', px + pw / 2, y + 2, f.get('company', ''), 3.4, 'middle', False)); y += 7

    def table(rows, y, lw_frac=.36):
        lw = pw * lw_frac; cpl = max(10, int((pw - lw - 3) / 1.75))
        for lab, val in rows:
            lines = _wrap(val, cpl); h = max(6.2, 4.0 * len(lines) + 2.4)
            it.append(('rect', px, y, pw, h, 'none')); it.append(('line', px + pw - lw, y, px + pw - lw, y + h))
            it.append(('text', px + pw - 2, y + h / 2 + 1.1, lab, 2.9, 'end', True))
            for k, ln in enumerate(lines):
                it.append(('text', px + pw - lw - 2, y + h / 2 + 1.1 + (k - (len(lines) - 1) / 2) * 4.0, ln, 3.1, 'end', False))
            y += h
        return y
    # 1) applicant / area / plate / address
    y = table([('متقاضی', f.get('applicant', '')),
               ('مساحت قطعه', fa(f'{area(ring):.2f}') + ' مترمربع' + (' (قطعه ' + d['part_label'] + ')' if d.get('part_label') else '')),
               ('پلاک ثبتی', f.get('plate', '')), ('آدرس ملک', f.get('address', ''))], y) + 3
    # reserve the bottom: signature boxes + surveyor table
    sig_h = 16.0; sy = bottom - sig_h
    tbl_h = 2 * 6.2; ty = sy - 3 - tbl_h
    # 2) UTM coordinates table (a real grid)
    it.append(('text', px + pw / 2, y + 3, 'جدول مختصات (UTM)' if d.get('utm') else 'جدول مختصات (محلی — UTM وارد نشده)', 3.4, 'middle', True)); y += 5
    fr = [.13, .31, .31, .25]; xs = [px]
    for q in fr: xs.append(xs[-1] + q * pw)
    hh = 5.4; rh = 4.4
    maxrows = max(1, int((ty - 4 - (y + hh)) / rh)); rows_n = min(n, maxrows)
    it.append(('rect', px, y, pw, hh, '#eceff4'))
    for c, t in enumerate(('نقطه', 'X (Easting)', 'Y (Northing)', 'طول ضلع')):
        it.append(('text', (xs[c] + xs[c + 1]) / 2, y + 3.7, t, 2.6, 'middle', True))
    y0 = y; y += hh
    u = utm or ring
    for i in range(rows_n):
        it.append(('rect', px, y, pw, rh, 'none'))
        for c, t in enumerate((fa(i + 1), f'{u[i][0]:.3f}', f'{u[i][1]:.3f}', f'{dist(ring[i], ring[(i + 1) % n]):.2f}')):
            it.append(('text', (xs[c] + xs[c + 1]) / 2, y + 3.1, t, 2.6, 'middle', False))
        y += rh
    for c in range(1, 4): it.append(('line', xs[c], y0, xs[c], y))
    # 3) surveyor + mobile (no heading)
    table([('نقشه‌بردار', f.get('surveyor', '')), ('موبایل', f.get('surveyor_phone', ''))], ty)
    # 4) two small signature boxes
    bw = (pw - 3) / 2
    for k, lab in enumerate(('امضای متقاضی', 'امضای نقشه‌بردار')):       # right box = surveyor, left = applicant
        x = px + k * (bw + 3)
        it.append(('rect', x, sy, bw, sig_h, 'none')); it.append(('text', x + bw - 2, sy + 4.2, lab, 2.8, 'end', True))
    return it

def _rtl(s):
    """keep trailing/leading punctuation of Persian text on the correct side inside the LTR svg"""
    s = str(s)
    return '\u200f' + s + '\u200f' if any('\u0600' <= c <= '\u06ff' for c in s) else s

def svg_items(items):
    out = []
    for t in items:
        if t[0] == 'rect':
            _, x, y, w, h, fill = t
            out.append(f'<rect x="{x:.2f}" y="{y:.2f}" width="{w:.2f}" height="{h:.2f}" fill="{fill}" stroke="#000" stroke-width=".25"/>')
        elif t[0] == 'line':
            out.append(f'<line x1="{t[1]:.2f}" y1="{t[2]:.2f}" x2="{t[3]:.2f}" y2="{t[4]:.2f}" stroke="#000" stroke-width=".25"/>')
        else:
            _, x, y, s_, size, anchor, bold = t
            out.append(f'<text x="{x:.2f}" y="{y:.2f}" font-size="{size}" text-anchor="{anchor}"{" font-weight=\"bold\"" if bold else ""}>{escape(_rtl(s_))}</text>')
    return out

def svg_sheet(d, ctx=None):
    """d: {'ring':[(x,y)...], 'utm':[(e,n)...] optional, 'cuts': [rings of parts] optional, 'fields': {...}, 'paper': 'A3', 'title': str, 'part_label': str|None}"""
    ring = d['ring']; fields = d.get('fields', {}); paper = d.get('paper', 'A3')
    parts = d.get('parts') or []
    lay = sheet_layout([ring] + parts, paper, None, d.get('scale'))
    W, H = lay['W'], lay['H']; xf = make_xf(lay); wx, wy, ww, wh = lay['win']; scale = lay['scale']
    S = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}mm" height="{H}mm" viewBox="0 0 {W} {H}" style="font-family:Vazirmatn,Tahoma,Arial,sans-serif;direction:ltr">',
         f'<defs><clipPath id="win"><rect x="{wx}" y="{wy}" width="{ww}" height="{wh}"/></clipPath></defs>',
         f'<rect x="4" y="4" width="{W-8}" height="{H-8}" fill="#fff" stroke="#000" stroke-width=".7"/>',
         f'<rect x="{lay["m"]}" y="{lay["m"]}" width="{W-2*lay["m"]}" height="{H-2*lay["m"]}" fill="none" stroke="#000" stroke-width=".35"/>',
         f'<rect x="{wx}" y="{wy}" width="{ww}" height="{wh}" fill="none" stroke="#000" stroke-width=".35"/>']
    S.append('<g clip-path="url(#win)">')
    if ctx:
        for e in ctx['ents']:
            if e['t'] in ('line', 'poly') and len(e['pts']) >= 2:
                q = [xf(p) for p in e['pts']] + ([xf(e['pts'][0])] if e.get('closed') else [])
                S.append('<polyline fill="none" stroke="#9aa" stroke-width=".15" points="' + ' '.join(f'{a:.2f},{b:.2f}' for a, b in q) + '"/>')
            elif e['t'] == 'circle':
                c = xf(e['c']); S.append(f'<circle cx="{c[0]:.2f}" cy="{c[1]:.2f}" r="{e["r"]*1000/scale:.2f}" fill="none" stroke="#9aa" stroke-width=".15"/>')
            elif e['t'] == 'arc':
                q = [xf(p) for p in arc_pts(e)]; S.append('<polyline fill="none" stroke="#9aa" stroke-width=".15" points="' + ' '.join(f'{a:.2f},{b:.2f}' for a, b in q) + '"/>')
            elif e['t'] == 'text' and ctx.get('text', True):
                p = xf(e['p']); h = max(1.2, min(5, e['h'] * 1000 / scale))
                S.append(f'<text x="{p[0]:.2f}" y="{p[1]:.2f}" font-size="{h:.2f}" fill="#667" transform="rotate({-e["rot"]:.1f} {p[0]:.2f} {p[1]:.2f})">{escape(e["s"])}</text>')
    for gr in d.get('ghost') or []:
        S.append('<polygon fill="none" stroke="#6a8" stroke-width=".25" stroke-dasharray="1.5 1" points="' + ' '.join(f'{a:.2f},{b:.2f}' for a, b in [xf(p) for p in gr]) + '"/>')
    q = [xf(p) for p in ring]
    S.append('<polygon fill="rgba(0,160,150,.10)" stroke="#d00000" stroke-width=".5" points="' + ' '.join(f'{a:.2f},{b:.2f}' for a, b in q) + '"/>')
    for pr in parts:
        S.append('<polygon fill="none" stroke="#0050c8" stroke-width=".3" stroke-dasharray="2 1" points="' + ' '.join(f'{a:.2f},{b:.2f}' for a, b in [xf(p) for p in pr]) + '"/>')
        c = xf((sum(p[0] for p in pr) / len(pr), sum(p[1] for p in pr) / len(pr)))
        S.append(f'<text x="{c[0]:.2f}" y="{c[1]-0.8:.2f}" font-size="3.4" text-anchor="middle" fill="#0050c8" font-weight="bold">قطعه {fa(parts.index(pr)+1)}</text><text x="{c[0]:.2f}" y="{c[1]+3:.2f}" font-size="2.8" text-anchor="middle" fill="#0050c8">{area(pr):.2f} m²</text>')
    # dimensions + point numbers
    ccx, ccy = sum(p[0] for p in q) / len(q), sum(p[1] for p in q) / len(q)
    n = len(ring)
    for i in range(n):
        a, b = q[i], q[(i + 1) % n]; L = dist(ring[i], ring[(i + 1) % n])
        mx, my = (a[0] + b[0]) / 2, (a[1] + b[1]) / 2
        ang = math.degrees(math.atan2(b[1] - a[1], b[0] - a[0]))
        if ang > 90 or ang < -90: ang += 180
        dx, dy = mx - ccx, my - ccy; nl = math.hypot(dx, dy) or 1
        ex, ey = (b[0] - a[0]), (b[1] - a[1]); el = math.hypot(ex, ey) or 1
        nx_, ny_ = -ey / el, ex / el
        if nx_ * dx + ny_ * dy < 0: nx_, ny_ = -nx_, -ny_
        tx, ty = mx + nx_ * 2.6, my + ny_ * 2.6
        if el > 6: S.append(f'<text x="{tx:.2f}" y="{ty:.2f}" font-size="2.6" text-anchor="middle" fill="#000" transform="rotate({ang:.1f} {tx:.2f} {ty:.2f})">{L:.2f}</text>')
    for i, p in enumerate(q):
        dx, dy = p[0] - ccx, p[1] - ccy; nl = math.hypot(dx, dy) or 1
        tx, ty = p[0] + dx / nl * 4, p[1] + dy / nl * 4 + 1
        S.append(f'<circle cx="{p[0]:.2f}" cy="{p[1]:.2f}" r=".7" fill="#d00000"/><text x="{tx:.2f}" y="{ty:.2f}" font-size="3" text-anchor="middle" font-weight="bold">{i+1}</text>')
    S.append('</g>')
    # north arrow
    nxp, nyp = wx + 14, wy + 22
    S.append(f'<g><path d="M{nxp},{nyp-12} L{nxp-4},{nyp} L{nxp},{nyp-3} L{nxp+4},{nyp} Z" fill="#000"/><text x="{nxp}" y="{nyp-14}" font-size="4" text-anchor="middle" font-weight="bold">N</text></g>')
    S.append(f'<text x="{wx+ww-4}" y="{wy+wh-4}" font-size="3.2" text-anchor="end">1 : {scale}</text>')
    # strip under the drawing window: disclaimer on every sheet
    S.append(f'<rect x="{wx}" y="{wy+wh}" width="{ww}" height="{STRIP}" fill="none" stroke="#000" stroke-width=".25"/>'
             f'<text x="{wx+ww/2}" y="{wy+wh+STRIP/2+1.2}" font-size="3.2" text-anchor="middle" font-weight="bold">{escape(_rtl(DISCLAIMER))}</text>')
    S += svg_items(panel_items(d, lay, ring, d.get('utm')))
    S.append('</svg>')
    return '\n'.join(S), lay

def _clip_seg(a, b, xmin, ymin, xmax, ymax):
    dx, dy = b[0] - a[0], b[1] - a[1]; t0, t1 = 0.0, 1.0
    for p, q in ((-dx, a[0] - xmin), (dx, xmax - a[0]), (-dy, a[1] - ymin), (dy, ymax - a[1])):
        if p == 0:
            if q < 0: return None
        else:
            r = q / p
            if p < 0:
                if r > t1: return None
                t0 = max(t0, r)
            else:
                if r < t0: return None
                t1 = min(t1, r)
    return (a[0] + t0 * dx, a[1] + t0 * dy), (a[0] + t1 * dx, a[1] + t1 * dy)

def dxf_sheet(d, ctx=None, font='Tahoma'):
    """Same layout as svg_sheet but as DXF (units: mm on the sheet, model drawn at sheet scale)."""
    ring = d['ring']; fields = d.get('fields', {}); paper = d.get('paper', 'A3'); parts = d.get('parts') or []
    lay = sheet_layout([ring] + parts, paper, None, d.get('scale'))
    W, H = lay['W'], lay['H']; xf0 = make_xf(lay); xf = lambda p: (xf0(p)[0], H - xf0(p)[1])
    o = DxfOut(font); wx, wy, ww, wh = lay['win']
    def rect(x, y, w, h, layer): o.poly([(x, H - y), (x + w, H - y), (x + w, H - y - h), (x, H - y - h)], layer)
    rect(4, 4, W - 8, H - 8, 'FRAME'); rect(lay['m'], lay['m'], W - 2 * lay['m'], H - 2 * lay['m'], 'FRAME'); rect(wx, wy, ww, wh, 'FRAME')
    if ctx:
        for e in ctx['ents']:
            wb = (wx, H - wy - wh, wx + ww, H - wy)
            def segs(pts, closed):
                q2 = [xf(p) for p in pts]
                if closed: q2.append(q2[0])
                for i in range(len(q2) - 1):
                    c = _clip_seg(q2[i], q2[i + 1], *wb)
                    if c: o.line(c[0], c[1], 'CONTEXT')
            if e['t'] in ('line', 'poly') and len(e['pts']) >= 2: segs(e['pts'], e.get('closed', False))
            elif e['t'] == 'circle': segs([(e['c'][0] + e['r'] * math.cos(math.radians(a)), e['c'][1] + e['r'] * math.sin(math.radians(a))) for a in range(0, 360, 10)], True)
            elif e['t'] == 'arc': segs(arc_pts(e), False)
            elif e['t'] == 'text' and ctx.get('text', True):
                tp = xf(e['p'])
                if wb[0] <= tp[0] <= wb[2] and wb[1] <= tp[1] <= wb[3]: o.text(tp, e['s'], max(1.2, min(5, e['h'] * 1000 / lay['scale'])), 'CONTEXT', e['rot'])
    q = [xf(p) for p in ring]; o.poly(q, 'PARCEL')
    for gr in d.get('ghost') or []: o.poly([xf(p) for p in gr], 'SPLIT')
    for pr in parts: o.poly([xf(p) for p in pr], 'SPLIT')
    n = len(ring)
    for i in range(n):
        a, b = q[i], q[(i + 1) % n]; L = dist(ring[i], ring[(i + 1) % n])
        if dist(a, b) > 6:
            ang = math.degrees(math.atan2(b[1] - a[1], b[0] - a[0])); 
            if ang > 90 or ang < -90: ang += 180
            o.text(((a[0] + b[0]) / 2, (a[1] + b[1]) / 2 + 1.2), f'{L:.2f}', 2.6, 'DIM', ang)
        o.text((q[i][0] + 1.5, q[i][1] + 1.5), str(i + 1), 3, 'POINTS')
    rect(wx, wy + wh, ww, STRIP, 'FRAME')
    o.text((wx + ww / 2, H - (wy + wh + STRIP / 2 + 1.2)), DISCLAIMER, 3.2, 'TITLEBLOCK', align='center')
    for t in panel_items(d, lay, ring, d.get('utm')):
        if t[0] == 'rect':
            _, x, y, w, h, _f = t; rect(x, y, w, h, 'TABLE')
        elif t[0] == 'line': o.line((t[1], H - t[2]), (t[3], H - t[4]), 'TABLE')
        else:
            _, x, y, s_, size, anchor, bold = t
            if str(s_).strip(): o.text((x, H - y), s_, size, 'TITLEBLOCK', align={'middle': 'center', 'end': 'right'}.get(anchor))
    return o.dump()
