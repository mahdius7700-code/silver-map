"""Aerial (satellite) pictures of a plot for the engineering-council sheet:
a FAR view (where in the area) and a NEAR view (the plot itself), both with the plot outlined in yellow.
Tiles come from a web-map tile server (default: Esri World Imagery, needs internet). Pure Pillow + urllib."""
import io, math, urllib.request, concurrent.futures
from PIL import Image, ImageDraw

DEFAULT_URL = 'https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}'
UA = 'SilverMap/1.0 (survey office tool)'


def world_px(lat, lon, z):
    n = 256 * 2 ** z
    x = (lon + 180.0) / 360.0 * n
    y = (1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * n
    return x, y


def metres_per_px(lat, z): return 156543.03392 * math.cos(math.radians(lat)) / (2 ** z)


def _fetch(url, timeout=10):
    req = urllib.request.Request(url, headers={'User-Agent': UA})
    with urllib.request.urlopen(req, timeout=timeout) as r: return r.read()


def render(ll_ring, url_tpl, zoom, w=640, h=480, outline='#ffe000', width=3):
    """ll_ring: [(lon, lat), ...]. Returns (JPEG bytes, info). Raises RuntimeError when no tile can be fetched."""
    url_tpl = url_tpl or DEFAULT_URL
    clat = sum(p[1] for p in ll_ring) / len(ll_ring); clon = sum(p[0] for p in ll_ring) / len(ll_ring)
    cx, cy = world_px(clat, clon, zoom)
    x0, y0 = cx - w / 2, cy - h / 2
    tx0, ty0, tx1, ty1 = int(x0 // 256), int(y0 // 256), int((x0 + w) // 256), int((y0 + h) // 256)
    tiles = [(tx, ty) for ty in range(ty0, ty1 + 1) for tx in range(tx0, tx1 + 1)]
    if len(tiles) > 36: raise RuntimeError('تعداد کاشی‌های نقشه زیاد شد.')
    canvas = Image.new('RGB', (w, h), (60, 60, 60)); got = 0; err = ''

    def one(t):
        tx, ty = t
        n = 2 ** zoom
        return t, _fetch(url_tpl.format(z=zoom, x=tx % n, y=ty))
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as ex:
        for fut in [ex.submit(one, t) for t in tiles]:
            try:
                (tx, ty), data = fut.result()
                im = Image.open(io.BytesIO(data)).convert('RGB')
                canvas.paste(im, (int(tx * 256 - x0), int(ty * 256 - y0))); got += 1
            except Exception as e: err = str(e)[:80]
    if not got: raise RuntimeError('عکس هوایی گرفته نشد (اینترنت یا آدرس سرویس تصویر را بررسی کنید). ' + err)
    d = ImageDraw.Draw(canvas)
    pts = []
    for lon, lat in ll_ring:
        px, py = world_px(lat, lon, zoom); pts.append((px - x0, py - y0))
    xs = [p[0] for p in pts]; ys = [p[1] for p in pts]
    if max(xs) - min(xs) < 14 and max(ys) - min(ys) < 14:       # tiny on the picture: a small square so that it can be found
        mx, my = sum(xs) / len(xs), sum(ys) / len(ys); r = 9
        d.rectangle((mx - r, my - r, mx + r, my + r), outline=outline, width=2)
    d.line(pts + [pts[0]], fill=outline, width=width, joint='curve')
    out = io.BytesIO(); canvas.save(out, 'JPEG', quality=88)
    return out.getvalue(), {'tiles': got, 'of': len(tiles), 'zoom': zoom, 'mpp': metres_per_px(clat, zoom)}


def pick_zoom(ll_ring, fraction, view_px, lo=10, hi=19):
    """zoom at which the plot's longest side is about `fraction` of the picture width"""
    clat = sum(p[1] for p in ll_ring) / len(ll_ring)
    ext = max(max(p[0] for p in ll_ring) - min(p[0] for p in ll_ring), 1e-9) * 111320 * math.cos(math.radians(clat))
    ext = max(ext, (max(p[1] for p in ll_ring) - min(p[1] for p in ll_ring)) * 110540, 5.0)
    mpp = ext / (fraction * view_px)
    z = int(round(math.log2(156543.03392 * math.cos(math.radians(clat)) / mpp)))
    return max(lo, min(hi, z))


def far_and_near(ll_ring, url_tpl=None, size=(720, 540)):
    """-> {'far': jpeg, 'near': jpeg, 'zoom_far', 'zoom_near'}"""
    w, h = size
    zf = pick_zoom(ll_ring, 0.045, w, 12, 17)
    zn = pick_zoom(ll_ring, 0.62, w, 14, 19)
    far, i1 = render(ll_ring, url_tpl, zf, w, h, width=2)
    near, i2 = render(ll_ring, url_tpl, zn, w, h, width=3)
    return {'far': far, 'near': near, 'zoom_far': zf, 'zoom_near': zn}
