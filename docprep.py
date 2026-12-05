"""Prepare the documents for the registration portal: every file must be a small JPEG (< 140 KB).
- identity: shenasnameh + national card images are put together on ONE A4 sheet
- deed / map: one image each, shrunk step by step until it fits
PDF sources need `pymupdf` (pip install pymupdf)."""
import os, io, base64
try:
    from PIL import Image, ImageOps, ImageChops
    HAVE_PIL = True
except Exception:          # no Pillow (e.g. pypi.org unreachable): the browser does the work, see prepare_js()
    HAVE_PIL = False

A4 = (1240, 1754)          # A4 at 150 dpi
LIMIT = 135_000            # bytes; the portal limit is 140 KB, keep a margin


def _flat(im):
    if im.mode in ('RGBA', 'LA', 'P'):
        im = im.convert('RGBA')
        bg = Image.new('RGB', im.size, 'white')
        bg.paste(im, mask=im.split()[-1])
        return bg
    return im.convert('RGB')


def load(path):
    """-> list of PIL images (one per page for a PDF, max 4)"""
    if os.path.splitext(path)[1].lower() == '.pdf':
        try:
            import fitz
        except ImportError:
            import shutil, subprocess, tempfile
            exe = shutil.which('pdftoppm')
            if not exe:
                raise RuntimeError('برای فایل PDF باید بسته‌ی pymupdf نصب باشد (start.bat را یک بار دیگر اجرا کنید) یا مدرک را به‌صورت عکس بارگذاری کنید.')
            with tempfile.TemporaryDirectory() as d:
                subprocess.run([exe, '-r', '150', '-l', '4', '-jpeg', path, os.path.join(d, 'p')], capture_output=True, timeout=300)
                return [_flat(Image.open(os.path.join(d, x))).copy() for x in sorted(os.listdir(d)) if x.endswith('.jpg')]
        out = []
        with fitz.open(path) as doc:
            for i in range(min(len(doc), 4)):
                pix = doc.load_page(i).get_pixmap(dpi=150)
                out.append(Image.frombytes('RGB', (pix.width, pix.height), pix.samples))
        return out
    return [_flat(ImageOps.exif_transpose(Image.open(path)))]


def _trim(im):
    """cut the empty white border of a scan (makes the content bigger on the page)"""
    try:
        bg = Image.new('RGB', im.size, (255, 255, 255))
        box = ImageChops.difference(im, bg).convert('L').point(lambda p: 255 if p > 22 else 0).getbbox()
        if box and (box[2] - box[0]) > im.width * .3 and (box[3] - box[1]) > im.height * .3:
            m = 12
            return im.crop((max(0, box[0] - m), max(0, box[1] - m), min(im.width, box[2] + m), min(im.height, box[3] + m)))
    except Exception:
        pass
    return im


def _fit(im, w, h):
    r = min(w / im.width, h / im.height)
    return im.resize((max(1, int(im.width * r)), max(1, int(im.height * r))), Image.LANCZOS)


def a4_sheet(images):
    """put 1-4 images on one white A4 page"""
    W, H = A4
    page = Image.new('RGB', A4, 'white')
    imgs = [_trim(i) for i in images][:4]
    n = len(imgs)
    m = 50
    if n == 1:
        cells = [(m, m, W - 2 * m, H - 2 * m)]
    elif n == 2:
        ch = (H - 3 * m) // 2
        cells = [(m, m, W - 2 * m, ch), (m, 2 * m + ch, W - 2 * m, ch)]
    else:
        cw, ch = (W - 3 * m) // 2, (H - 3 * m) // 2
        cells = [(m, m, cw, ch), (2 * m + cw, m, cw, ch), (m, 2 * m + ch, cw, ch), (2 * m + cw, 2 * m + ch, cw, ch)]
    for im, (x, y, w, h) in zip(imgs, cells):
        f = _fit(im, w, h)
        page.paste(f, (x + (w - f.width) // 2, y + (h - f.height) // 2))
    return page


def _gray_enough(im):
    """true only for (nearly) black-and-white scans; coloured documents keep their colour"""
    try:
        s = im.resize((120, 120)).convert('HSV').getchannel('S')
        return sum(s.getdata()) / (120 * 120) < 10
    except Exception:
        return False


def _encode(im, q):
    buf = io.BytesIO()
    im.save(buf, 'JPEG', quality=q, optimize=True, subsampling=2 if im.mode == 'RGB' else 0)
    return buf


def save_small(im, out, limit=LIMIT):
    """JPEG <= limit bytes. Order: full-quality colour first, then grayscale, only then smaller size / lower quality."""
    if max(im.size) > A4[1]:
        im = _fit(im, A4[1], A4[1])
    gray = im.convert('L')
    plan = [(im, (1.0, .9, .8), (86, 78, 70, 62)), (gray, (1.0, .9, .8, .7), (86, 78, 70, 62, 54)),
            (im, (.7, .6, .5), (62, 54, 46)), (gray, (.6, .5), (54, 46))]
    if _gray_enough(im): plan = plan[1:2] + plan[0:1] + plan[2:]
    for base, scales, quals in plan:
        for scale in scales:
            cur = base if scale == 1 else base.resize((max(1, int(base.width * scale)), max(1, int(base.height * scale))), Image.LANCZOS)
            for q in quals:
                buf = _encode(cur, q)
                if buf.tell() <= limit:
                    with open(out, 'wb') as f: f.write(buf.getvalue())
                    return {'path': out, 'size': buf.tell(), 'quality': q, 'scale': scale, 'px': cur.size, 'mode': cur.mode}
    raise RuntimeError('نتوانستم حجم فایل را زیر ۱۴۰ کیلوبایت ببرم (عکس خیلی پیچیده است).')


def prepare_pil(items, outdir):
    """items: [{'cat': 'id'|'deed'|'map', 'name': str, 'paths': [file, ...]}] -> same + 'path','size'"""
    os.makedirs(outdir, exist_ok=True)
    res = []
    for it in items:
        imgs = []
        for p in it['paths']:
            imgs += load(p)
        if it['cat'] == 'id':
            im = a4_sheet(imgs)
        elif len(imgs) == 1:
            im = _trim(imgs[0])
        else:
            im = a4_sheet(imgs)                 # multi-page PDF: pages together on one sheet
        info = save_small(im, os.path.join(outdir, it['cat'] + '.jpg'))
        res.append({**{k: v for k, v in it.items() if k != 'paths'}, **info})
    return res


# ---------------------------------------------------------------- one JPEG whose size lies in [lo, hi] bytes
def _pad_jpeg(data, target):
    """make a JPEG bigger by adding harmless comment segments (still a valid, identical picture)"""
    out = bytearray(data[:2]); need = target - len(data)
    while need > 0:
        n = min(65533, max(need - 4, 1)); out += b'\xff\xfe' + (n + 2).to_bytes(2, 'big') + b' ' * n; need -= n + 4
    out += data[2:]
    return bytes(out)


def fit_range(path_in, out, lo=100 * 1024, hi=150 * 1024):
    """Any image or PDF -> ONE jpeg file with lo <= size <= hi (the natural-resources portal wants 100-150 KB for the letter and the sketch).
    Several pages are put together on one A4 sheet. Big pictures are shrunk, tiny/light ones are enlarged or padded."""
    if not HAVE_PIL: raise RuntimeError('برای آماده‌سازی حجم فایل، بسته‌ی Pillow لازم است (start.bat را با اینترنت یک بار اجرا کنید).')
    imgs = load(path_in)
    im = a4_sheet(imgs) if len(imgs) > 1 else _trim(imgs[0])
    if max(im.size) > 3200: im = _fit(im, 3200, 3200)
    if _gray_enough(im): im = im.convert('L')

    def best_quality(img):
        a, b, found = 25, 95, None
        while a <= b:
            m = (a + b) // 2; buf = _encode(img, m).getvalue()
            if len(buf) <= hi: found = (m, buf); a = m + 1
            else: b = m - 1
        return found
    data = None
    for scale in (1.0, .85, .7, .55, .45, .35, .28, .2, .15):
        cur = im if scale == 1 else im.resize((max(1, int(im.width * scale)), max(1, int(im.height * scale))), Image.LANCZOS)
        f = best_quality(cur)
        if f: data = f[1]; break
    if data is None: raise RuntimeError('نتوانستم حجم فایل را زیر ۱۵۰ کیلوبایت ببرم.')
    if len(data) < lo:                                   # too light: enlarge the picture first, then pad if still short
        for up in (1.25, 1.5, 2.0, 2.5, 3.0, 4.0):
            big = im.resize((int(im.width * up), int(im.height * up)), Image.LANCZOS)
            f = best_quality(big)
            if f and len(f[1]) > len(data): data = f[1]
            if len(data) >= lo: break
        if len(data) < lo: data = _pad_jpeg(data, lo + 2048)
    assert lo <= len(data) <= hi, len(data)
    with open(out, 'wb') as fh: fh.write(data)
    return {'path': out, 'size': len(data)}


# ---------------------------------------------------------------- no-Pillow fallback: Chrome/Edge canvas
JS = r"""
async (job) => {
  const A4W = 1240, A4H = 1754, LIM = job.limit, out = [];
  const load = async (b64, mime) => { const bin = atob(b64), u = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i++) u[i] = bin.charCodeAt(i);
    return await createImageBitmap(new Blob([u], {type: mime}), {imageOrientation: 'from-image'}); };
  const fit = (w, h, bw, bh) => { const r = Math.min(bw / w, bh / h); return [Math.max(1, Math.round(w * r)), Math.max(1, Math.round(h * r))]; };
  const enc = (cv, q) => new Promise(res => cv.toBlob(b => res(b), 'image/jpeg', q));
  for (const it of job.items) {
    const bms = []; for (const f of it.files) bms.push(await load(f.b64, f.mime));
    let cv = document.createElement('canvas'), ctx;
    if (it.cat === 'id' || bms.length > 1) {
      cv.width = A4W; cv.height = A4H; ctx = cv.getContext('2d'); ctx.fillStyle = '#fff'; ctx.fillRect(0, 0, A4W, A4H);
      const m = 50, n = Math.min(bms.length, 4); let cells;
      if (n === 1) cells = [[m, m, A4W - 2*m, A4H - 2*m]];
      else if (n === 2) { const ch = Math.floor((A4H - 3*m) / 2); cells = [[m, m, A4W - 2*m, ch], [m, 2*m + ch, A4W - 2*m, ch]]; }
      else { const cw = Math.floor((A4W - 3*m) / 2), ch = Math.floor((A4H - 3*m) / 2);
        cells = [[m, m, cw, ch], [2*m + cw, m, cw, ch], [m, 2*m + ch, cw, ch], [2*m + cw, 2*m + ch, cw, ch]]; }
      for (let i = 0; i < n; i++) { const [x, y, w, h] = cells[i], b = bms[i], [fw, fh] = fit(b.width, b.height, w, h);
        ctx.drawImage(b, x + Math.floor((w - fw) / 2), y + Math.floor((h - fh) / 2), fw, fh); }
    } else {
      const b = bms[0], [fw, fh] = fit(b.width, b.height, A4H, A4H), k = Math.min(1, fw / b.width);
      cv.width = Math.round(b.width * k); cv.height = Math.round(b.height * k); ctx = cv.getContext('2d');
      ctx.fillStyle = '#fff'; ctx.fillRect(0, 0, cv.width, cv.height); ctx.drawImage(b, 0, 0, cv.width, cv.height);
    }
    const plan = [[false, [1, .9, .8], [.86, .78, .7, .62]], [true, [1, .9, .8, .7], [.86, .78, .7, .62, .54]],
                  [false, [.7, .6, .5], [.62, .54, .46]], [true, [.6, .5, .4], [.54, .46]]];
    let best = null;
    outer: for (const [gray, scales, quals] of plan) for (const sc of scales) {
      const c2 = document.createElement('canvas'); c2.width = Math.max(1, Math.round(cv.width * sc)); c2.height = Math.max(1, Math.round(cv.height * sc));
      const x2 = c2.getContext('2d'); x2.fillStyle = '#fff'; x2.fillRect(0, 0, c2.width, c2.height);
      if (gray) x2.filter = 'grayscale(1)';
      x2.drawImage(cv, 0, 0, c2.width, c2.height);
      for (const q of quals) { const blob = await enc(c2, q);
        if (blob.size <= LIM) { const buf = new Uint8Array(await blob.arrayBuffer()); let s = '';
          for (let i = 0; i < buf.length; i += 8192) s += String.fromCharCode.apply(null, buf.subarray(i, i + 8192));
          best = {b64: btoa(s), size: blob.size, quality: q, scale: sc, gray, px: [c2.width, c2.height]}; break outer; } } }
    out.push(best);
  }
  return out;
}
"""


def prepare_js(items, outdir, exe):
    """same result as prepare(), but done by Chrome/Edge (no Pillow, images only - PDF sources need pymupdf)"""
    if not exe:
        raise RuntimeError('Pillow نصب نیست و Chrome/Edge هم پیدا نشد؛ برای آماده‌سازی مدارک یکی از این‌ها لازم است.')
    import mimetypes
    from playwright.sync_api import sync_playwright
    os.makedirs(outdir, exist_ok=True)
    job = {'limit': LIMIT, 'items': []}
    for it in items:
        files = []
        for p in it['paths']:
            if os.path.splitext(p)[1].lower() == '.pdf':
                raise RuntimeError('فایل PDF بدون بسته‌ی pymupdf قابل پردازش نیست؛ مدرک را به‌صورت عکس (JPG/PNG) بارگذاری کنید.')
            files.append({'b64': base64.b64encode(open(p, 'rb').read()).decode(), 'mime': mimetypes.guess_type(p)[0] or 'image/jpeg'})
        job['items'].append({'cat': it['cat'], 'files': files})
    with sync_playwright() as pw:
        br = pw.chromium.launch(executable_path=exe, headless=True)
        try:
            pg = br.new_page(); pg.set_content('<html><body></body></html>')
            res = pg.evaluate(JS, job)
        finally:
            br.close()
    outl = []
    for it, r in zip(items, res):
        if not r:
            raise RuntimeError('نتوانستم حجم فایل را زیر ۱۴۰ کیلوبایت ببرم (عکس خیلی پیچیده است).')
        path = os.path.join(outdir, it['cat'] + '.jpg')
        with open(path, 'wb') as f: f.write(base64.b64decode(r['b64']))
        outl.append({**{k: v for k, v in it.items() if k != 'paths'}, 'path': path, 'size': r['size'], 'quality': r['quality'], 'scale': r['scale'], 'px': tuple(r['px']),
                     'mode': 'L' if r['gray'] else 'RGB'})
    return outl


def prepare(items, outdir, exe=None):
    return prepare_pil(items, outdir) if HAVE_PIL else prepare_js(items, outdir, exe)
