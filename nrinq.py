"""Answered natural-resources inquiries: read the text of an answer (PDF) and the list row it came from, and pull out what is
needed to find the customer's plot: the area(s), the plate number(s) and long numbers (a tracking code may be printed there)."""
import re
import vakalat

_NUM = r'\d[\d,٬.٫/]*'


def pdf_text(raw):
    """text of the first extractor that finds any ('' for a scanned / image-only PDF)"""
    for _name, fn in vakalat.EXTRACTORS:
        try: t = fn(raw)
        except Exception: continue
        if t and t.strip(): return t
    return ''


def clean(text):
    """one normalised line of text; digits that came out reversed (visual order) are turned back"""
    t = vakalat.norm_fa(text)
    if vakalat.digits_reversed(text): t = re.sub(r'\d[\d,./]*', lambda m: m.group()[::-1], t)
    return re.sub(r'\s+', ' ', t)


def to_float(s):
    """first number in s (Persian digits, «٬ ,» thousands, «٫ /» decimal point) or None"""
    m = re.search(_NUM, vakalat.norm_fa(s))
    if not m: return None
    x = m.group().replace('٬', '').replace(',', '').replace('٫', '.').replace('/', '.').rstrip('.')
    try: return float(x)
    except ValueError: return None


def same_area(a, b, tol=0.5):
    return a is not None and b is not None and abs(a - b) <= tol


def _areas(t):
    out = []
    for m in list(re.finditer(r'مساحت([^0-9]{0,40})(' + _NUM + ')', t)) + list(re.finditer(r'(' + _NUM + r')\s*(?:متر\s*مربع|مترمربع)', t)):
        v = to_float(m.group(m.lastindex))
        if v and v > 0 and v not in out: out.append(v)
    return out


def analyze(text, cells=(), heads=()):
    """{'areas': [float], 'plates': [str], 'runs': [str]} from the PDF text and the row of the list"""
    t = clean(text); row = clean(' | '.join(cells))
    areas = _areas(t)
    for i, h in enumerate(heads):                                   # a column called «مساحت» in the list
        if 'مساحت' in vakalat.norm_fa(h) and i < len(cells):
            v = to_float(cells[i])
            if v and v > 0 and v not in areas: areas.append(v)
    for v in _areas(row):
        if v not in areas: areas.append(v)
    plates = []
    for m in re.finditer(r'پلاک([^0-9]{0,30})(\d+)(?:\s*[/\-]\s*(\d+))?', t + ' ' + row):
        for g in (m.group(2), m.group(3)):
            if g and g.lstrip('0') not in plates: plates.append(g.lstrip('0'))
    runs = sorted(set(re.findall(r'(?<!\d)\d{6,}(?!\d)', t + ' ' + row)))
    return {'areas': areas, 'plates': plates, 'runs': runs}
