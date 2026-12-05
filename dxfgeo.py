"""Geometry + colours out of a DXF, for the reference («رفع تداخل») maps.
Reads LINE, LWPOLYLINE/POLYLINE (with arc bulges), CIRCLE, ARC, SOLID, SPLINE (as control polygon), TEXT/MTEXT, HATCH (filled regions,
polyline and edge boundaries, holes) and INSERT blocks (scale / rotation / nesting). Colours: entity colour, layer colour, true colour.
Pure Python."""
import math, re
import survey as sv

LIMIT_ENTITIES = 400000


# ------------------------------------------------------------------ colours
def aci_rgb(i):
    """AutoCAD colour index -> (r, g, b). 7 (white/black) is returned as dark grey so it is visible on a white page."""
    i = abs(int(i))
    base = {1: (255, 0, 0), 2: (255, 255, 0), 3: (0, 200, 0), 4: (0, 200, 220), 5: (0, 0, 255), 6: (200, 0, 200), 7: (40, 40, 40), 8: (128, 128, 128), 9: (170, 170, 170)}
    if i in base: return base[i]
    if 250 <= i <= 255: return [(51, 51, 51), (91, 91, 91), (132, 132, 132), (173, 173, 173), (214, 214, 214), (255, 255, 255)][i - 250]
    if 10 <= i <= 249:
        n = i - 10; hue = (n // 10) * 15 / 60.0; k = n % 10
        sat = 1.0 if k % 2 == 0 else 0.5; val = [1.0, 0.65, 0.5, 0.3, 0.15][k // 2]
        h = hue % 6; x = 1 - abs(h % 2 - 1)
        r, g, b = [(1, x, 0), (x, 1, 0), (0, 1, x), (0, x, 1), (x, 0, 1), (1, 0, x)][int(h) % 6]
        m = 1 - sat
        return tuple(int(255 * val * (c * sat + m)) for c in (r, g, b))
    return (40, 40, 40)


def hexcol(rgb): return '#%02x%02x%02x' % tuple(int(x) for x in rgb)


def true_rgb(v):
    v = int(v); return ((v >> 16) & 255, (v >> 8) & 255, v & 255)


# ------------------------------------------------------------------ low level
def _groups(text):
    out = []
    lines = text.splitlines()
    for i in range(0, len(lines) - 1, 2):
        try: out.append((int(lines[i].strip()), lines[i + 1].strip()))
        except ValueError: continue
    return out


def _split_sections(g):
    secs, cur, name = {}, None, None
    i = 0
    while i < len(g):
        c, v = g[i]
        if c == 0 and v == 'SECTION' and i + 1 < len(g) and g[i + 1][0] == 2:
            name = g[i + 1][1]; cur = []; secs[name] = cur; i += 2; continue
        if c == 0 and v == 'ENDSEC': cur = None; i += 1; continue
        if cur is not None: cur.append((c, v))
        i += 1
    return secs


def _entities(groups):
    """list of {'t': type, 'g': [(code, value)...]} ; a POLYLINE keeps its VERTEX entities under 'v'"""
    ents, st = [], {'cur': None, 'poly': None}

    def flush():
        cur = st['cur']
        if cur is None: return
        t = cur['t']
        if t == 'VERTEX' and st['poly'] is not None: st['poly']['v'].append(cur)
        elif t == 'SEQEND': st['poly'] = None
        else:
            ents.append(cur)
            if t == 'POLYLINE': cur['v'] = []; st['poly'] = cur
        st['cur'] = None
    for c, v in groups:
        if c == 0: flush(); st['cur'] = {'t': v, 'g': []}
        elif st['cur'] is not None: st['cur']['g'].append((c, v))
    flush()
    return ents


def _f(g, code, default=None):
    for c, v in g:
        if c == code:
            try: return float(v)
            except ValueError: return default
    return default


def _s(g, code, default=''):
    for c, v in g:
        if c == code: return v
    return default


def _i(g, code, default=None):
    x = _f(g, code)
    return default if x is None else int(x)


def bulge_pts(a, b, bulge, step_deg=8):
    """points of the arc from a to b with the given bulge (excluding b)"""
    if abs(bulge) < 1e-9: return [a]
    dx, dy = b[0] - a[0], b[1] - a[1]; chord = math.hypot(dx, dy)
    if chord < 1e-12: return [a]
    theta = 4 * math.atan(bulge); r = chord / (2 * math.sin(abs(theta) / 2)) if math.sin(abs(theta) / 2) else 0
    if not r: return [a]
    mx, my = (a[0] + b[0]) / 2, (a[1] + b[1]) / 2
    h = math.sqrt(max(r * r - (chord / 2) ** 2, 0)); sgn = 1 if bulge > 0 else -1
    if abs(theta) > math.pi: sgn = -sgn
    cx = mx - sgn * h * dy / chord; cy = my + sgn * h * dx / chord
    a0 = math.atan2(a[1] - cy, a[0] - cx); n = max(2, int(abs(math.degrees(theta)) / step_deg))
    return [(cx + r * math.cos(a0 + theta * k / n), cy + r * math.sin(a0 + theta * k / n)) for k in range(n)]


def _arc(c, r, a1, a2, ccw=True, step_deg=6):
    a1, a2 = math.radians(a1), math.radians(a2)
    if ccw:
        while a2 <= a1: a2 += 2 * math.pi
    else:
        while a2 >= a1: a2 -= 2 * math.pi
    n = max(2, int(abs(math.degrees(a2 - a1)) / step_deg))
    return [(c[0] + r * math.cos(a1 + (a2 - a1) * k / n), c[1] + r * math.sin(a1 + (a2 - a1) * k / n)) for k in range(n + 1)]


# ------------------------------------------------------------------ hatch
def _hatch_rings(g):
    """boundary rings of a HATCH entity (list of point lists)"""
    rings = []; i = 0; n = len(g)
    while i < n:
        c, v = g[i]
        if c == 92:
            flags = int(float(v)); i += 1; pts = []
            if flags & 2:                                              # polyline path: 72 has-bulge, 73 closed, 93 count, vertices
                has_b = False; cnt = 0
                while i < n and g[i][0] in (72, 73, 93): 
                    if g[i][0] == 72: has_b = int(float(g[i][1])) != 0
                    if g[i][0] == 93: cnt = int(float(g[i][1]))
                    i += 1
                verts = []
                while i < n and g[i][0] in (10, 20, 42):
                    if g[i][0] == 10: verts.append([float(g[i][1]), 0.0, 0.0])
                    elif g[i][0] == 20 and verts: verts[-1][1] = float(g[i][1])
                    elif g[i][0] == 42 and verts: verts[-1][2] = float(g[i][1])
                    i += 1
                for k, (x, y, b) in enumerate(verts):
                    nx, ny, _ = verts[(k + 1) % len(verts)]
                    pts += bulge_pts((x, y), (nx, ny), b) if has_b else [(x, y)]
            else:                                                      # edge path: 93 edge count, then edges (72 type)
                if i < n and g[i][0] == 93: i += 1
                while i < n and g[i][0] == 72:
                    et = int(float(g[i][1])); i += 1; e = []
                    while i < n and g[i][0] not in (72, 92, 97, 75, 76, 98, 450, 1001):
                        e.append(g[i]); i += 1
                    if et == 1: pts += [(_f(e, 10, 0), _f(e, 20, 0)), (_f(e, 11, 0), _f(e, 21, 0))]
                    elif et == 2: pts += _arc((_f(e, 10, 0), _f(e, 20, 0)), _f(e, 40, 0), _f(e, 50, 0), _f(e, 51, 360), (_i(e, 73, 1) == 1))
                    elif et == 3:
                        cx, cy, mx, my, ratio = _f(e, 10, 0), _f(e, 20, 0), _f(e, 11, 0), _f(e, 21, 0), _f(e, 40, 1)
                        a1, a2 = math.radians(_f(e, 50, 0)), math.radians(_f(e, 51, 360)); ccw = _i(e, 73, 1) == 1
                        if ccw:
                            while a2 <= a1: a2 += 2 * math.pi
                        else:
                            while a2 >= a1: a2 -= 2 * math.pi
                        major = math.hypot(mx, my); rot = math.atan2(my, mx); nn = max(8, int(abs(a2 - a1) / math.radians(6)))
                        for k in range(nn + 1):
                            t = a1 + (a2 - a1) * k / nn; px, py = major * math.cos(t), major * ratio * math.sin(t)
                            pts.append((cx + px * math.cos(rot) - py * math.sin(rot), cy + px * math.sin(rot) + py * math.cos(rot)))
                    else:                                              # spline: control polygon
                        xs = [float(v) for c2, v in e if c2 == 10]; ys = [float(v) for c2, v in e if c2 == 20]
                        pts += list(zip(xs, ys))
            dd = []
            for p in pts:
                if not dd or sv.dist(dd[-1], p) > 1e-9: dd.append(p)
            if len(dd) > 1 and sv.dist(dd[0], dd[-1]) < 1e-9: dd.pop()
            if len(dd) >= 3: rings.append(dd)
            continue
        i += 1
    return rings


# ------------------------------------------------------------------ main loader
def load(raw):
    """-> {'items': [...], 'texts': [...], 'layer_colors': {...}, 'bbox': (x0,y0,x1,y1)}
    item: {'k': 'line'|'region', 'layer', 'pts': [..] | 'rings': [[..],..], 'closed', 'color': '#rrggbb'}"""
    text = sv.decode_dxf(raw)
    secs = _split_sections(_groups(text))
    layer_color = {}
    tg = secs.get('TABLES') or []
    i = 0
    while i < len(tg):
        if tg[i] == (0, 'LAYER'):
            j = i + 1; name, col = '', 7
            while j < len(tg) and tg[j][0] != 0:
                if tg[j][0] == 2: name = tg[j][1]
                if tg[j][0] == 62:
                    try: col = int(float(tg[j][1]))
                    except ValueError: pass
                j += 1
            layer_color[name] = col; i = j
        else: i += 1
    blocks = {}
    bg = secs.get('BLOCKS') or []
    cur = None; base = (0.0, 0.0); acc = []
    for ent in _entities(bg):
        if ent['t'] == 'BLOCK': cur = _s(ent['g'], 2); base = (_f(ent['g'], 10, 0.0), _f(ent['g'], 20, 0.0)); acc = []; blocks[cur] = (base, acc)
        elif ent['t'] == 'ENDBLK': cur = None
        elif cur is not None: acc.append(ent)
    items, texts = [], []; count = [0]

    def eff_color(g, layer, by_block):
        tc = _i(g, 420)
        if tc is not None and tc > 0: return hexcol(true_rgb(tc))
        c = _i(g, 62, 256)
        if c == 0 and by_block: return by_block
        if c in (256, 0) or c is None: lc = layer_color.get(layer, 7); return hexcol(aci_rgb(lc))
        return hexcol(aci_rgb(c))

    def put(ents, M, ins_layer, ins_color, depth):
        for e in ents:
            if count[0] > LIMIT_ENTITIES: return
            g = e['g']; t = e['t']; layer = _s(g, 8, '0')
            if layer == '0' and ins_layer: layer = ins_layer
            col = eff_color(g, layer, ins_color)
            T = lambda p: M(p)
            if t == 'LINE':
                items.append({'k': 'line', 'layer': layer, 'pts': [T((_f(g, 10, 0), _f(g, 20, 0))), T((_f(g, 11, 0), _f(g, 21, 0)))], 'closed': False, 'color': col}); count[0] += 1
            elif t == 'LWPOLYLINE':
                verts = []
                for c, v in g:
                    if c == 10: verts.append([float(v), 0.0, 0.0])
                    elif c == 20 and verts: verts[-1][1] = float(v)
                    elif c == 42 and verts: verts[-1][2] = float(v)
                closed = bool((_i(g, 70, 0) or 0) & 1); pts = []
                for k, (x, y, b) in enumerate(verts):
                    nx, ny, _ = verts[(k + 1) % len(verts)]
                    if k == len(verts) - 1 and not closed: pts.append((x, y))
                    else: pts += bulge_pts((x, y), (nx, ny), b)
                if len(pts) >= 2: items.append({'k': 'line', 'layer': layer, 'pts': [T(p) for p in pts], 'closed': closed, 'color': col}); count[0] += 1
            elif t == 'POLYLINE':
                verts = [[_f(v['g'], 10, 0), _f(v['g'], 20, 0), _f(v['g'], 42, 0)] for v in e.get('v', []) if not ((_i(v['g'], 70, 0) or 0) & 16)]
                closed = bool((_i(g, 70, 0) or 0) & 1); pts = []
                for k, (x, y, b) in enumerate(verts):
                    nx, ny, _ = verts[(k + 1) % len(verts)]
                    if k == len(verts) - 1 and not closed: pts.append((x, y))
                    else: pts += bulge_pts((x, y), (nx, ny), b)
                if len(pts) >= 2: items.append({'k': 'line', 'layer': layer, 'pts': [T(p) for p in pts], 'closed': closed, 'color': col}); count[0] += 1
            elif t == 'CIRCLE':
                c0 = (_f(g, 10, 0), _f(g, 20, 0)); r = _f(g, 40, 0)
                if r > 0: items.append({'k': 'line', 'layer': layer, 'pts': [T((c0[0] + r * math.cos(2 * math.pi * k / 72), c0[1] + r * math.sin(2 * math.pi * k / 72))) for k in range(72)], 'closed': True, 'color': col}); count[0] += 1
            elif t == 'ARC':
                r = _f(g, 40, 0)
                if r > 0: items.append({'k': 'line', 'layer': layer, 'pts': [T(p) for p in _arc((_f(g, 10, 0), _f(g, 20, 0)), r, _f(g, 50, 0), _f(g, 51, 360))], 'closed': False, 'color': col}); count[0] += 1
            elif t == 'SPLINE':
                xs = [float(v) for c, v in g if c == 10]; ys = [float(v) for c, v in g if c == 20]
                fx = [float(v) for c, v in g if c == 11]; fy = [float(v) for c, v in g if c == 21]
                pts = list(zip(fx, fy)) if fx else list(zip(xs, ys))
                if len(pts) >= 2: items.append({'k': 'line', 'layer': layer, 'pts': [T(p) for p in pts], 'closed': bool((_i(g, 70, 0) or 0) & 1), 'color': col}); count[0] += 1
            elif t in ('SOLID', 'TRACE', '3DFACE'):
                p = [(_f(g, 10 + k, 0), _f(g, 20 + k, 0)) for k in range(4)]
                ring = [p[0], p[1], p[3], p[2]] if t != '3DFACE' else p
                items.append({'k': 'region', 'layer': layer, 'rings': [[T(q) for q in ring]], 'color': col}); count[0] += 1
            elif t == 'HATCH':
                rings = _hatch_rings(g)
                if rings:
                    hc = col
                    items.append({'k': 'region', 'layer': layer, 'rings': [[T(q) for q in r] for r in rings], 'color': hc, 'solid': (_i(g, 70, 1) == 1)}); count[0] += 1
            elif t in ('TEXT', 'MTEXT'):
                s = sv._unesc(_s(g, 1)) if hasattr(sv, '_unesc') else _s(g, 1)
                s = re.sub(r'\\[A-Za-z][^;]*;|[{}]', '', s)
                if s.strip(): texts.append((layer, *T((_f(g, 10, 0), _f(g, 20, 0))), s.strip()[:60], col)); count[0] += 1
            elif t == 'INSERT' and depth < 4:
                nm = _s(g, 2)
                if nm not in blocks: continue
                bbase, bents = blocks[nm]; ix, iy = _f(g, 10, 0), _f(g, 20, 0)
                sx = _f(g, 41, 1.0); sy = _f(g, 42, 1.0); rot = math.radians(_f(g, 50, 0))
                cr, sr = math.cos(rot), math.sin(rot)
                def M2(p, ix=ix, iy=iy, sx=sx, sy=sy, cr=cr, sr=sr, bbase=bbase, M=M):
                    x, y = (p[0] - bbase[0]) * sx, (p[1] - bbase[1]) * sy
                    return M((ix + x * cr - y * sr, iy + x * sr + y * cr))
                put(bents, M2, layer, col, depth + 1)
    put(_entities(secs.get('ENTITIES') or []), lambda p: (p[0], p[1]), '', None, 0)
    xs = [p[0] for it in items for p in (it['pts'] if it['k'] == 'line' else [q for r in it['rings'] for q in r])]
    ys = [p[1] for it in items for p in (it['pts'] if it['k'] == 'line' else [q for r in it['rings'] for q in r])]
    if not xs: raise ValueError('در این فایل DXF خط، پلی‌لاین یا هاچ پیدا نشد.')
    return {'items': items, 'texts': texts, 'layer_colors': {k: hexcol(aci_rgb(v)) for k, v in layer_color.items()}, 'bbox': (min(xs), min(ys), max(xs), max(ys))}
