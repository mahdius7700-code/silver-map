"""Minimal QR code encoder (byte mode, error-correction level M, versions 1-10). Pure Python."""
# (ecc codewords per block, [(blocks, data codewords per block), ...]) for level M
_EC = {1: (10, [(1, 16)]), 2: (16, [(1, 28)]), 3: (26, [(1, 44)]), 4: (18, [(2, 32)]), 5: (24, [(2, 43)]),
       6: (16, [(4, 27)]), 7: (18, [(4, 31)]), 8: (22, [(2, 38), (2, 39)]), 9: (22, [(3, 36), (2, 37)]), 10: (26, [(4, 43), (1, 44)])}
_ALIGN = {1: [], 2: [6, 18], 3: [6, 22], 4: [6, 26], 5: [6, 30], 6: [6, 34], 7: [6, 22, 38], 8: [6, 24, 42], 9: [6, 26, 46], 10: [6, 28, 50]}

_EXP = [0] * 512; _LOG = [0] * 256
_x = 1
for _i in range(255):
    _EXP[_i] = _x; _LOG[_x] = _i
    _x <<= 1
    if _x & 0x100: _x ^= 0x11D
for _i in range(255, 512): _EXP[_i] = _EXP[_i - 255]

def _mul(a, b): return 0 if a == 0 or b == 0 else _EXP[_LOG[a] + _LOG[b]]

def _rs(data, n):
    gen = [1]
    for i in range(n):
        nxt = [0] * (len(gen) + 1)
        for j, g in enumerate(gen):
            nxt[j] ^= g; nxt[j + 1] ^= _mul(g, _EXP[i])
        gen = nxt
    rem = [0] * n
    for b in data:
        f = b ^ rem[0]; rem = rem[1:] + [0]
        for i in range(n): rem[i] ^= _mul(gen[i + 1], f)
    return rem

def _capacity(v): return sum(b * d for b, d in _EC[v][1])

def encode(text):
    data = text.encode('utf-8')
    for v in range(1, 11):
        cc = 8 if v < 10 else 16
        if 4 + cc + 8 * len(data) <= 8 * _capacity(v): break
    else: raise ValueError('text too long for QR')
    bits = [0, 1, 0, 0] + [(len(data) >> (cc - 1 - i)) & 1 for i in range(cc)]
    for b in data: bits += [(b >> (7 - i)) & 1 for i in range(8)]
    cap = 8 * _capacity(v); bits += [0] * min(4, cap - len(bits))
    while len(bits) % 8: bits.append(0)
    cw = [int(''.join(map(str, bits[i:i + 8])), 2) for i in range(0, len(bits), 8)]
    pad = [0xEC, 0x11]
    while len(cw) < _capacity(v): cw.append(pad[(len(cw) - len(bits) // 8) % 2])
    ecn, groups = _EC[v]; blocks = []; pos = 0
    for nb, dl in groups:
        for _ in range(nb): blocks.append(cw[pos:pos + dl]); pos += dl
    ecs = [_rs(b, ecn) for b in blocks]; final = []
    for i in range(max(len(b) for b in blocks)):
        for b in blocks:
            if i < len(b): final.append(b[i])
    for i in range(ecn):
        for e in ecs: final.append(e[i])
    return _build(v, final)

def _build(v, codewords):
    size = 17 + 4 * v
    mod = [[False] * size for _ in range(size)]; fn = [[False] * size for _ in range(size)]
    def setf(x, y, dark):
        if 0 <= x < size and 0 <= y < size: mod[y][x] = bool(dark); fn[y][x] = True
    for i in range(size): setf(6, i, i % 2 == 0); setf(i, 6, i % 2 == 0)
    for cx, cy in ((3, 3), (size - 4, 3), (3, size - 4)):
        for dy in range(-4, 5):
            for dx in range(-4, 5):
                d = max(abs(dx), abs(dy)); setf(cx + dx, cy + dy, d not in (2, 4))
    pos = _ALIGN[v]
    for i, cx in enumerate(pos):
        for j, cy in enumerate(pos):
            if (i == 0 and j == 0) or (i == 0 and j == len(pos) - 1) or (i == len(pos) - 1 and j == 0): continue
            for dy in range(-2, 3):
                for dx in range(-2, 3): setf(cx + dx, cy + dy, max(abs(dx), abs(dy)) != 1)
    def fmt(mask):
        d = (0 << 3) | mask; r = d                      # level M -> format bits 00
        for _ in range(10): r = (r << 1) ^ ((r >> 9) * 0x537)
        bits = ((d << 10) | r) ^ 0x5412
        g = lambda i: (bits >> i) & 1
        for i in range(6): setf(8, i, g(i))
        setf(8, 7, g(6)); setf(8, 8, g(7)); setf(7, 8, g(8))
        for i in range(9, 15): setf(14 - i, 8, g(i))
        for i in range(8): setf(size - 1 - i, 8, g(i))
        for i in range(8, 15): setf(8, size - 15 + i, g(i))
        setf(8, size - 8, True)
    fmt(0)
    if v >= 7:
        r = v
        for _ in range(12): r = (r << 1) ^ ((r >> 11) * 0x1F25)
        bits = (v << 12) | r
        for i in range(18):
            a, b = size - 11 + i % 3, i // 3; setf(a, b, (bits >> i) & 1); setf(b, a, (bits >> i) & 1)
    i = 0; total = len(codewords) * 8
    for right in range(size - 1, 0, -2):
        if right == 6: right = 5
        for vert in range(size):
            for j in range(2):
                x = right - j; up = ((right + 1) & 2) == 0; y = size - 1 - vert if up else vert
                if not fn[y][x] and i < total:
                    mod[y][x] = bool((codewords[i >> 3] >> (7 - (i & 7))) & 1); i += 1
    masks = [lambda x, y: (x + y) % 2 == 0, lambda x, y: y % 2 == 0, lambda x, y: x % 3 == 0, lambda x, y: (x + y) % 3 == 0,
             lambda x, y: (x // 3 + y // 2) % 2 == 0, lambda x, y: x * y % 2 + x * y % 3 == 0,
             lambda x, y: (x * y % 2 + x * y % 3) % 2 == 0, lambda x, y: ((x + y) % 2 + x * y % 3) % 2 == 0]
    best, best_p = None, None
    for m in range(8):
        grid = [row[:] for row in mod]
        for y in range(size):
            for x in range(size):
                if not fn[y][x] and masks[m](x, y): grid[y][x] = not grid[y][x]
        p = _penalty(grid)
        if best_p is None or p < best_p: best, best_p, bm = grid, p, m
    mod = best; fmt(bm)
    for y in range(size):                                    # re-apply format modules on the chosen grid
        pass
    # format bits live in fn modules of `mod` copy: rebuild from `fmt` into best grid
    final = [row[:] for row in best]
    return _apply_format(final, size, bm)

def _apply_format(grid, size, mask):
    d = (0 << 3) | mask; r = d
    for _ in range(10): r = (r << 1) ^ ((r >> 9) * 0x537)
    bits = ((d << 10) | r) ^ 0x5412
    g = lambda i: bool((bits >> i) & 1)
    def s(x, y, val): grid[y][x] = val
    for i in range(6): s(8, i, g(i))
    s(8, 7, g(6)); s(8, 8, g(7)); s(7, 8, g(8))
    for i in range(9, 15): s(14 - i, 8, g(i))
    for i in range(8): s(size - 1 - i, 8, g(i))
    for i in range(8, 15): s(8, size - 15 + i, g(i))
    s(8, size - 8, True)
    return grid

def _penalty(g):
    n = len(g); p = 0
    for rows in (g, [list(c) for c in zip(*g)]):
        for row in rows:
            run = 1
            for i in range(1, n):
                if row[i] == row[i - 1]: run += 1
                else:
                    if run >= 5: p += 3 + run - 5
                    run = 1
            if run >= 5: p += 3 + run - 5
    for y in range(n - 1):
        for x in range(n - 1):
            if g[y][x] == g[y][x + 1] == g[y + 1][x] == g[y + 1][x + 1]: p += 3
    dark = sum(sum(r) for r in g); p += abs(dark * 20 - n * n * 10) // (n * n) * 10
    return p

def svg(text, px=6, border=4):
    m = encode(text); n = len(m); s = (n + 2 * border) * px
    path = ''.join(f'M{(x + border) * px},{(y + border) * px}h{px}v{px}h-{px}z' for y in range(n) for x in range(n) if m[y][x])
    return f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {s} {s}" width="{s}" height="{s}"><rect width="{s}" height="{s}" fill="#fff"/><path d="{path}" fill="#000"/></svg>'
