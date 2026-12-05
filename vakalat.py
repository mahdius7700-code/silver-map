"""Reads an Iranian official power-of-attorney PDF (سند وکالت‌نامه): who is the principal (موکل) and who are the agents (وکلا).
Text-based PDFs only. Several extractors are tried (PyMuPDF, pypdf, pdftotext, pdfminer): the Persian text of these PDFs is stored
as Arabic presentation forms and, depending on the library, digits come out reversed - so the text is normalised and every national
code is validated with its check digit (both orientations are tried)."""
import re, io, os, unicodedata, subprocess, shutil, tempfile

_DIG = str.maketrans('۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩', '01234567890123456789')
_BIDI = dict.fromkeys(map(ord, '\u200c\u200d\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069\u0640\ufeff'), None)


def norm_fa(s):
    """presentation forms -> normal letters, Arabic yeh/kaf -> Persian, all digits -> 0-9, invisible bidi marks removed"""
    s = unicodedata.normalize('NFKC', str(s or ''))
    s = s.replace('ي', 'ی').replace('ك', 'ک').replace('ى', 'ی').replace('ۀ', 'ه').replace('ة', 'ه')
    return s.translate(_DIG).translate(_BIDI)


def key(s):
    """for comparing names: letters only"""
    return re.sub(r'[^\w]', '', norm_fa(s)).lower()


def valid_nid(s):
    s = str(s or '')
    if not re.fullmatch(r'\d{10}', s) or len(set(s)) == 1: return False
    t = sum(int(s[i]) * (10 - i) for i in range(9)) % 11
    return (t < 2 and int(s[9]) == t) or (t >= 2 and int(s[9]) == 11 - t)


def digits_reversed(text):
    """Some extractors return numbers in visual order (digits reversed). Dates tell which one we have:
    1405/08/25 is normal, 52/80/5041 is reversed."""
    normal = rev = 0
    for a, b, c in re.findall(r'(?<!\d)(\d{1,4})/(\d{1,2})/(\d{1,4})(?!\d)', norm_fa(text)):
        if len(a) == 4 and a[:2] in ('13', '14'): normal += 1
        if len(c) == 4 and c[::-1][:2] in ('13', '14') and len(a) <= 2: rev += 1
    return rev > normal


def _fix_nid(d, rev=False):
    """d: 10 digits as found; returns (digits, ok). The orientation found from the dates is tried first, then the other one."""
    for c in ((d[::-1], d) if rev else (d, d[::-1])):
        if valid_nid(c): return c, True
    return (d[::-1] if rev else d), False


# ------------------------------------------------------------------ text extraction
def _fitz_text(raw):
    import fitz
    with fitz.open(stream=raw, filetype='pdf') as doc:
        return '\n'.join(p.get_text() for p in doc)


def _pypdf_text(raw):
    from pypdf import PdfReader
    return '\n'.join((p.extract_text() or '') for p in PdfReader(io.BytesIO(raw)).pages)


def _pdftotext_text(raw):
    exe = shutil.which('pdftotext')
    if not exe: raise RuntimeError('no pdftotext')
    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, 'a.pdf'); open(p, 'wb').write(raw)
        return subprocess.run([exe, p, '-'], capture_output=True, timeout=60).stdout.decode('utf-8', 'replace')


def _pdfminer_text(raw):
    from pdfminer.high_level import extract_text
    return extract_text(io.BytesIO(raw))


EXTRACTORS = (('pymupdf', _fitz_text), ('pypdf', _pypdf_text), ('pdftotext', _pdftotext_text), ('pdfminer', _pdfminer_text))


# ------------------------------------------------------------------ parsing
_TITLE = r'(?:آقای|آقا|اقای|خانم|جناب\s*آقای|سرکار\s*خانم)'
_PERSON = re.compile(r'^\s*(?:\d{1,2}\s+)?' + _TITLE + r'\s+(.+?)\s*\d{0,2}\s*$')
_NID = re.compile(r'شماره\s*ملی\s*[:：]?\s*(\d{10})')


def _section(lines, names, stops):
    """lines between a header line (exactly one of `names`) and the next header line (one of `stops`)"""
    start = next((i for i, l in enumerate(lines) if l.strip(' :') in names), None)
    if start is None: return []
    out = []
    for l in lines[start + 1:]:
        if l.strip(' :') in stops: break
        out.append(l)
    return out


def _people(block, rev=False):
    res, cur = [], None
    for i, l in enumerate(block):
        m = _PERSON.match(l)
        if m and len(m.group(1)) >= 3 and ':' not in m.group(1):
            cur = {'name': re.sub(r'\s+', ' ', m.group(1)).strip(), 'national_id': '', 'nid_ok': False}
            res.append(cur); continue
        if cur and not cur['national_id']:
            m2 = _NID.search(l)
            if m2: cur['national_id'], cur['nid_ok'] = _fix_nid(m2.group(1), rev)
    # a few extractors put the number on the line before the person: take the closest unclaimed one
    if any(not p['national_id'] for p in res):
        txt = ' '.join(block)
        ids = [_fix_nid(x, rev) for x in _NID.findall(txt)]
        free = [x for x in ids if x[0] not in {p['national_id'] for p in res}]
        for p in res:
            if not p['national_id'] and free: p['national_id'], p['nid_ok'] = free.pop(0)
    return res


def parse_text(text):
    lines = [re.sub(r'\s+', ' ', norm_fa(l)).strip() for l in str(text).splitlines()]
    lines = [l for l in lines if l]
    rev = digits_reversed(text)
    stops = {'وکلا', 'وکیل', 'سایر اطلاعات', 'شرایط و متون حقوقی', 'هزینه های قانونی'}
    pr = _people(_section(lines, {'موکل', 'موکلین'}, stops), rev)
    ag = _people(_section(lines, {'وکلا', 'وکیل'}, {'سایر اطلاعات', 'موکل', 'شرایط و متون حقوقی'}), rev)
    m = re.search(r'شناسه\s*سند\s*[:：]?\s*(\d{12,20})', norm_fa(text))
    kind = 'وکالت‌نامه' if re.search(r'سند\s*وکالت\s*نامه', ' '.join(lines)) else ''
    did = (m.group(1)[::-1] if (m and rev) else (m.group(1) if m else ''))
    return {'principals': pr, 'agents': ag, 'doc_id': did, 'kind': kind, 'reversed_digits': rev}


def read_pdf(raw):
    """-> {'principals': [...], 'agents': [...], 'doc_id', 'extractor'} ; raises RuntimeError when nothing can be read"""
    errs = []
    best = None
    for name, fn in EXTRACTORS:
        try: txt = fn(raw)
        except Exception as e:
            errs.append(f'{name}: {str(e)[:60]}'); continue
        r = parse_text(txt)
        r['extractor'] = name
        good = [p for p in r['principals'] if p['nid_ok']]
        if r['principals'] and len(good) == len(r['principals']): return r        # every national code checks out
        if r['principals'] and (best is None or len(good) > len([p for p in best['principals'] if p['nid_ok']])): best = r
    if best: return best
    raise RuntimeError('متن PDF خوانده نشد (' + '؛ '.join(errs or ['موکل پیدا نشد']) + '). اگر PDF اسکن/عکس است باید دستی بررسی شود.')


def title_of(principals):
    """file / document name, e.g. «علی احمدی» or «علی احمدی و رضا محمدی»"""
    names = [p['name'] for p in principals if p.get('name')]
    return ' و '.join(names) if names else 'نامشخص'


def similar(a, b):
    import difflib
    a, b = key(a), key(b)
    return difflib.SequenceMatcher(None, a, b).ratio() if a and b else 0.0
