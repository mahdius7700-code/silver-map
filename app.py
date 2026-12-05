import re, os, sys, json, sqlite3, io, zipfile, uuid, threading, webbrowser, shutil, time, hashlib, hmac, secrets
import datetime as dt, tempfile, socket, mimetypes
import urllib.request, urllib.error
from flask import Flask, request, jsonify, send_file, send_from_directory, abort, session, Response
import bot as botmod
import docprep
import survey as sv
import qr as qrmod
import subprocess, pathlib, urllib.parse
try:
    import pyzipper
except ImportError:
    pyzipper = None

VERSION = 25
BASE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(BASE, 'data')
FILES = os.path.join(DATA, 'files')
DB = os.path.join(DATA, 'db.sqlite')
os.makedirs(FILES, exist_ok=True)
if sys.stdout is None or sys.stderr is None:   # pythonw (no console)
    _log = open(os.path.join(DATA, 'app.log'), 'a', encoding='utf-8')
    sys.stdout = sys.stdout or _log
    sys.stderr = sys.stderr or _log
KINDS = ['clients', 'cases', 'properties', 'installments', 'payments', 'notes', 'reminders', 'documents',
         'expenses', 'smslog', 'inbox', 'vakalat', 'refmaps', 'nrans']
CASE_CHILDREN = ('properties', 'installments', 'payments', 'notes', 'reminders', 'expenses', 'smslog')
DEFAULT_SETTINGS = {
    'stages': ['عقد قرارداد', 'تکمیل مدارک', 'نقشه‌برداری', 'بنیاد مسکن', 'ثبت در سامانه', 'روزنامه', 'تحویل سند', 'تکمیل شد'],
    'url': '', 'backup_dir': '', 'backup_dir2': '', 'cloud_cmd': '', 'backup_password': '', 'open_browser': True, 'stage_alert_days': 30,
    'checklist': ['کارت ملی', 'شناسنامه', 'سند مالکیت', 'قرارداد امضاشده'],
    'contract_template': '',
    'tapin_token': '', 'tapin_shop_id': '', 'tapin_base': 'https://api.tapin.ir/api/v2/public',
    'tapin_ep_register': '/order/post/register/', 'tapin_ep_price': '/order/post/check-price/', 'tapin_ep_credit': '/transaction/credit/', 'tapin_ep_states': '/state/list/', 'tapin_ep_cities': '/city/list/',
    'tapin_register_type': 1, 'tapin_pay_type': 1, 'tapin_order_type': 1, 'tapin_content_type': 1, 'tapin_weight': 100,
    'tapin_boxes': [], 'tapin_presenter': '', 'tapin_recipients': [],
    'tapin_sender': {},
    'oda_path': '',
    'nezam_rows': None, 'nezam_disclaimer': '', 'nezam_title': '', 'nezam_permit': '', 'aerial_url': '', 'aerial_attr': '© Esri',
    'url_vk': '', 'vk_type': 'وکالتنامه', 'vk_name_default': 'پیش‌فرض (خودمان)', 'vk_name_colleague': 'همکار',
    'inq_url': '', 'inq_method': 'POST', 'inq_headers': '', 'inq_body': '', 'inq_ok_path': '',
    'url_nr': '', 'nr_sub': 'صدور گواهی ملی و مستثنیات', 'ni_nav': '', 'ni_tol': 0.5,
    'survey_zone': 39, 'survey_datum': 'WGS84', 'survey_font': 'Tahoma', 'survey_company': 'گروه مهندسی سیلور مپ',
    'browser': 'chrome', 'lan_upload': True, 'lan_full': True, 'lan_ip': '',
    'sms_enabled': False, 'sms_key': '', 'sms_from': '', 'sms_managers': [], 'staff': [],
    'sms_time': '09:00', 'sms_offsets': [0],
    't_contract': '{نام} عزیز، قرارداد شما با گروه مهندسی سیلور مپ منعقد شد. شماره پرونده: {شماره_پرونده}',
    't_stage': '{نام} عزیز، پرونده شما در مرحله «{مرحله}» می‌باشد. گروه مهندسی سیلور مپ',
    't_track': '{نام} عزیز، مرسوله پستی شما ارسال شد. کد رهگیری: {کد}',
    't_inst': '{نام} عزیز، سررسید قسط شما به مبلغ {مبلغ} ریال در تاریخ {تاریخ} است. لطفاً واریز نمایید. گروه مهندسی سیلور مپ',
}
app = Flask(__name__, static_folder=os.path.join(BASE, 'static'))
bot = botmod.Bot(os.path.join(DATA, 'browser'))

# ---------------------------------------------------------------- helpers
def db():
    c = sqlite3.connect(DB)
    c.row_factory = sqlite3.Row
    return c

def init():
    c = db()
    for k in KINDS:
        c.execute(f'CREATE TABLE IF NOT EXISTS {k}(id INTEGER PRIMARY KEY AUTOINCREMENT, parent INTEGER, data TEXT)')
    c.execute('CREATE TABLE IF NOT EXISTS settings(k TEXT PRIMARY KEY, v TEXT)')
    c.execute('CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY AUTOINCREMENT, username TEXT UNIQUE, first TEXT, last TEXT, role TEXT, pw TEXT, active INTEGER DEFAULT 1)')
    try: c.execute('ALTER TABLE users ADD COLUMN mobile TEXT')
    except sqlite3.OperationalError: pass
    c.execute('CREATE TABLE IF NOT EXISTS audit(id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, user_id INTEGER, uname TEXT, action TEXT, kind TEXT, rec_id INTEGER, case_id INTEGER, summary TEXT, changes TEXT, snapshot TEXT, restored INTEGER DEFAULT 0)')
    c.commit()
    h = raw_setting(c, 'pw_hash')                      # migrate the old single password into the first admin user
    if h and not c.execute('SELECT 1 FROM users LIMIT 1').fetchone():
        c.execute("INSERT INTO users(username,first,last,role,pw,active) VALUES('admin','مدیر','','admin',?,1)", (h,))
        set_raw(c, 'pw_hash', '')
    c.commit(); c.close()

def row(r):
    d = json.loads(r['data'] or '{}')
    d['id'] = r['id']; d['parent'] = r['parent']
    return d

def rows(c, kind):
    return [row(r) for r in c.execute(f'SELECT * FROM {kind}')]

def get_row(c, kind, i):
    r = c.execute(f'SELECT * FROM {kind} WHERE id=?', (i,)).fetchone()
    return row(r) if r else None

def patch_row(c, kind, i, upd):
    r = c.execute(f'SELECT * FROM {kind} WHERE id=?', (i,)).fetchone()
    if not r: return
    d = json.loads(r['data'] or '{}'); d.update(upd)
    c.execute(f'UPDATE {kind} SET data=? WHERE id=?', (json.dumps(d, ensure_ascii=False), i))
    c.commit()

def settings(c):
    s = dict(DEFAULT_SETTINGS)
    for r in c.execute('SELECT k,v FROM settings'):
        s[r['k']] = json.loads(r['v'])
    return s

def raw_setting(c, k):
    r = c.execute('SELECT v FROM settings WHERE k=?', (k,)).fetchone()
    return json.loads(r['v']) if r else None

def set_raw(c, k, v):
    c.execute('REPLACE INTO settings(k,v) VALUES(?,?)', (k, json.dumps(v, ensure_ascii=False)))
    c.commit()

FA = '۰۱۲۳۴۵۶۷۸۹'
def toen(s):
    return str(s or '').translate({ord(FA[i]): str(i) for i in range(10)} | {ord('٠١٢٣٤٥٦٧٨٩'[i]): str(i) for i in range(10)})
def fa(s):
    return str(s).translate({ord(str(i)): FA[i] for i in range(10)})
def money(n):
    try: return f'{int(n):,}'
    except Exception: return '0'

def g2j(gy, gm, gd):
    g = [0, 31, 59, 90, 120, 151, 181, 212, 243, 273, 304, 334]
    if gy > 1600: jy = 979; gy -= 1600
    else: jy = 0; gy -= 621
    gy2 = gy + 1 if gm > 2 else gy
    days = 365 * gy + (gy2 + 3) // 4 - (gy2 + 99) // 100 + (gy2 + 399) // 400 - 80 + gd + g[gm - 1]
    jy += 33 * (days // 12053); days %= 12053
    jy += 4 * (days // 1461); days %= 1461
    if days > 365: jy += (days - 1) // 365; days = (days - 1) % 365
    if days < 186: jm = 1 + days // 31; jd = 1 + days % 31
    else: jm = 7 + (days - 186) // 30; jd = 1 + (days - 186) % 30
    return jy, jm, jd

def j2g(jy, jm, jd):
    if jy > 979: gy = 1600; jy -= 979
    else: gy = 621
    days = 365 * jy + (jy // 33) * 8 + ((jy % 33) + 3) // 4 + 78 + jd + ((jm - 1) * 31 if jm < 7 else (jm - 7) * 30 + 186)
    gy += 400 * (days // 146097); days %= 146097
    if days > 36524:
        days -= 1
        gy += 100 * (days // 36524); days %= 36524
        if days >= 365: days += 1
    gy += 4 * (days // 1461); days %= 1461
    if days > 365: gy += (days - 1) // 365; days = (days - 1) % 365
    gd = days + 1
    sal = [0, 31, 29 if ((gy % 4 == 0 and gy % 100 != 0) or gy % 400 == 0) else 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]
    gm = 0
    while gm < 13 and gd > sal[gm]:
        gd -= sal[gm]; gm += 1
    return gy, gm, gd

def parse_j(s):
    try:
        p = [int(x) for x in toen(s).strip().replace('-', '/').split('/')]
        return dt.date(*j2g(*p))
    except Exception:
        return None

def today_j():
    t = dt.date.today(); j = g2j(t.year, t.month, t.day)
    return f'{j[0]}/{j[1]:02d}/{j[2]:02d}'

# ---------------------------------------------------------------- auth, users, audit
def hash_pw(pw, salt=None):
    salt = salt or secrets.token_hex(8)
    h = hashlib.pbkdf2_hmac('sha256', pw.encode(), salt.encode(), 100000).hex()
    return f'{salt}${h}'

def check_pw(pw, stored):
    try:
        salt, _ = stored.split('$')
        return hmac.compare_digest(hash_pw(pw, salt), stored)
    except Exception:
        return False

_kf = os.path.join(DATA, 'secret.key')
if not os.path.exists(_kf):
    open(_kf, 'w').write(secrets.token_hex(32))
app.secret_key = open(_kf).read()
app.permanent_session_lifetime = dt.timedelta(hours=10)
app.config['MAX_CONTENT_LENGTH'] = 200 * 1024 * 1024
LOCAL = ('127.0.0.1', '::1')
TRASH = os.path.join(FILES, '_trash')
KIND_FA = {'clients': 'مشتری', 'cases': 'پرونده', 'properties': 'ملک', 'installments': 'قسط', 'payments': 'واریزی', 'notes': 'توضیح',
           'reminders': 'یادآور', 'documents': 'مدرک', 'expenses': 'هزینه', 'inbox': 'فایل صندوق ورودی', 'vakalat': 'وکالتنامه', 'refmaps': 'نقشه رفع تداخل', 'nrans': 'پاسخ استعلام منابع طبیعی'}
IGNORE_DIFF = {'survey', 'stage_history'}
SECRET_KEYS = ('tapin_token', 'sms_key', 'backup_password', 'inq_headers', 'cloud_cmd')

def users_exist(c): return c.execute('SELECT 1 FROM users LIMIT 1').fetchone() is not None

def get_user(c, uid):
    r = c.execute('SELECT * FROM users WHERE id=?', (uid,)).fetchone()
    return dict(r) if r else None

def cur_user():
    uid = session.get('uid')
    if not uid: return None
    c = db(); u = get_user(c, uid); c.close()
    return u if u and u['active'] else None

def pub_user(u): return {'id': u['id'], 'username': u['username'], 'first': u['first'], 'last': u['last'], 'role': u['role'], 'active': bool(u['active']), 'mobile': u.get('mobile') or ''}

def role_ok():
    """True when the current user is an admin (or when no users exist yet)."""
    c = db(); need = users_exist(c); c.close()
    if not need: return True
    u = cur_user(); return bool(u and u['role'] == 'admin')

def forbid(msg='این کار فقط برای مدیر مجاز است.'):
    return jsonify(error='forbidden', msg=msg), 403

def trunc(v, n=160):
    s = v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)
    return s if len(s) <= n else s[:n] + '…'

def audit(c, action, kind='', rec_id=None, case_id=None, summary='', changes=None, snapshot=None, user=None, uname=None):
    u = user if user is not None else (cur_user() or {})
    name = uname or ((u.get('first', '') + ' ' + u.get('last', '')).strip() or u.get('username', '') or 'بدون ورود')
    c.execute('INSERT INTO audit(ts,user_id,uname,action,kind,rec_id,case_id,summary,changes,snapshot) VALUES(?,?,?,?,?,?,?,?,?,?)',
              (dt.datetime.now().strftime('%Y-%m-%d %H:%M:%S'), u.get('id'), name, action, kind, rec_id, case_id, summary,
               json.dumps(changes, ensure_ascii=False) if changes else None, json.dumps(snapshot, ensure_ascii=False) if snapshot else None))
    c.commit()

def case_desc(c, case_id):
    cs = get_row(c, 'cases', case_id) if case_id else None
    if not cs: return ''
    cl = get_row(c, 'clients', cs['parent']) or {}
    return f"پرونده {cs.get('file_no') or cs['id']} — {(cl.get('first', '') + ' ' + cl.get('last', '')).strip()}"

def brief(kind, d):
    g = d.get
    if kind == 'clients': return (g('first', '') + ' ' + g('last', '')).strip()
    if kind == 'payments': return f"{money(g('amount') or 0)} ریال {g('date', '')}"
    if kind == 'installments': return f"{g('date', '')} — {money(g('amount') or 0)}"
    if kind == 'documents': return g('title', '')
    if kind == 'inbox': return g('orig', '')
    if kind == 'vakalat': return (g('names', '') + ' ' + g('list_no', '')).strip()
    if kind == 'refmaps': return g('name', '')
    if kind == 'nrans': return g('label', '')
    if kind in ('notes', 'reminders'): return (g('text', '') or '')[:30]
    if kind == 'properties': return g('title', '')
    if kind == 'expenses': return f"{money(g('amount') or 0)} {g('desc', '')}"
    if kind == 'cases': return g('file_no', '')
    return ''

def case_of(kind, rid, parent):
    if kind == 'cases': return rid
    return parent if kind in CASE_CHILDREN or kind in ('documents', 'inbox') else None

def deny(msg, api):
    if api: return jsonify(error='forbidden', msg=msg), 403
    return Response(f'<meta charset="utf-8"><body dir="rtl" style="font-family:Tahoma;padding:28px;line-height:2">{msg}</body>', 403, content_type='text/html; charset=utf-8')

@app.before_request
def guard():
    p = request.path; api = p.startswith('/api/')
    if request.remote_addr not in LOCAL:                      # another computer / phone on the LAN
        c = db(); st = settings(c); need = users_exist(c); c.close()
        if p.startswith('/m/') or p.startswith('/api/m/'):    # phone upload pages (token protected)
            return None if st.get('lan_upload', True) else deny('بارگذاری از گوشی خاموش است.', api)
        if not st.get('lan_full', True): return deny('دسترسی از کامپیوترهای دیگر در تنظیمات برنامه خاموش است.', api)
        if not need: return deny('برای دسترسی از کامپیوترهای دیگر، ابتدا روی کامپیوتر اصلی در تنظیمات برنامه یک کاربر (مدیر) بسازید.', api)
        if p.startswith('/api/bot/'): return deny('ربات سامانه ثبت فقط روی کامپیوتر اصلی کار می‌کند.', True)
    if not api or p in ('/api/lock', '/api/login', '/api/version', '/api/shutdown') or p.startswith('/api/m/') or p.startswith('/api/reset/'): return None
    c = db(); need = users_exist(c); c.close()
    if need and not cur_user(): return jsonify(error='locked'), 401

@app.route('/api/lock')
def lock_status():
    c = db(); need = users_exist(c); c.close(); u = cur_user()
    return jsonify(locked=need, ok=(not need) or bool(u), user=pub_user(u) if u else None)

@app.route('/api/login', methods=['POST'])
def login():
    b = request.json or {}; c = db(); un = str(b.get('username', '')).strip().lower()
    r = c.execute('SELECT * FROM users WHERE username=?', (un,)).fetchone()
    if not r or not r['active'] or not check_pw(b.get('password', ''), r['pw']):
        audit(c, 'login_fail', summary=f'ورود ناموفق با نام کاربری «{un}»', user={}, uname=un or 'نامشخص'); c.close()
        return jsonify(ok=False, msg='نام کاربری یا رمز نادرست است.')
    session.permanent = True; session['uid'] = r['id']; u = dict(r)
    audit(c, 'login', summary=f'ورود به برنامه (از {request.remote_addr})', user=u); c.close()
    return jsonify(ok=True, user=pub_user(u))

@app.route('/api/logout', methods=['POST'])
def logout():
    u = cur_user()
    if u:
        c = db(); audit(c, 'logout', summary='خروج از برنامه', user=u); c.close()
    session.clear(); return jsonify(ok=True)

@app.route('/api/me/mobile', methods=['PUT'])
def my_mobile():
    u = cur_user(); b = request.json or {}
    if not u: return jsonify(ok=False, msg='ابتدا وارد شوید.')
    m = norm_phone(b.get('mobile', '')) if (b.get('mobile') or '').strip() else ''
    if (b.get('mobile') or '').strip() and not m: return jsonify(ok=False, msg='شماره موبایل معتبر نیست.')
    c = db(); c.execute('UPDATE users SET mobile=? WHERE id=?', (m, u['id'])); c.commit()
    audit(c, 'user', 'users', u['id'], None, 'ثبت/تغییر شماره موبایل برای بازیابی رمز', user=u); c.close()
    return jsonify(ok=True, mobile=m)

RESET = {}          # username -> {'h','salt','exp','tries','sent':[ts]}
RESET_IP = {}

def _reset_throttle(store, key, limit, window=3600):
    now = time.time(); L = [t for t in store.get(key, []) if now - t < window]
    if len(L) >= limit: store[key] = L; return False
    L.append(now); store[key] = L; return True

@app.route('/api/reset/request', methods=['POST'])
def reset_request():
    """forgot password: ONLY for admin accounts that have a mobile number saved; the 6-digit code is sent by SMS"""
    b = request.json or {}; un = str(b.get('username', '')).strip().lower(); local = request.remote_addr in LOCAL
    generic = jsonify(ok=True, msg='اگر این نام کاربری مدیر باشد و شماره‌ی موبایل برایش ثبت شده باشد، کد بازیابی پیامک می‌شود.')
    if not _reset_throttle(RESET_IP, request.remote_addr, 10): return jsonify(ok=False, msg='درخواست‌ها زیاد است؛ یک ساعت دیگر دوباره تلاش کنید.')
    ent = RESET.setdefault(un, {'sent': []})
    if not _reset_throttle(ent, 'sent', 3): return jsonify(ok=False, msg='برای این نام کاربری چند بار کد خواسته شده؛ یک ساعت دیگر دوباره تلاش کنید.')
    c = db(); st = settings(c)
    r = c.execute('SELECT * FROM users WHERE username=?', (un,)).fetchone(); u = dict(r) if r else None
    if not u or not u['active'] or u['role'] != 'admin':
        c.close(); return generic
    if not (u.get('mobile') or '').strip():
        c.close(); return jsonify(ok=False, msg='برای این مدیر شماره موبایل ثبت نشده است.') if local else generic
    if not st.get('sms_key') or not st.get('sms_from'):
        c.close(); return jsonify(ok=False, msg='سامانه‌ی پیامک در تنظیمات تنظیم نشده است.') if local else generic
    code = '%06d' % secrets.randbelow(1000000); salt = secrets.token_hex(8)
    ent.update({'salt': salt, 'h': hashlib.sha256((salt + code).encode()).hexdigest(), 'exp': time.time() + 600, 'tries': 0})
    ok, msg = ippanel_send(st, [u['mobile']], f'کد بازیابی رمز مدیر (گروه مهندسی سیلور مپ): {code}\nاعتبار: ۱۰ دقیقه')
    audit(c, 'user', 'users', u['id'], None, 'درخواست بازیابی رمز با پیامک' + ('' if ok else ' (ارسال ناموفق)'), user={}, uname=u['username']); c.close()
    if not ok and local: return jsonify(ok=False, msg='ارسال پیامک ناموفق بود: ' + str(msg))
    return generic

@app.route('/api/reset/confirm', methods=['POST'])
def reset_confirm():
    b = request.json or {}; un = str(b.get('username', '')).strip().lower(); code = toen(str(b.get('code', ''))).strip(); new = str(b.get('password', ''))
    bad = jsonify(ok=False, msg='کد نادرست یا منقضی است.')
    ent = RESET.get(un)
    if not ent or not ent.get('h') or ent.get('exp', 0) < time.time(): return bad
    ent['tries'] = ent.get('tries', 0) + 1
    if ent['tries'] > 5: ent['h'] = None; return jsonify(ok=False, msg='تعداد تلاش‌ها زیاد بود؛ دوباره کد بخواهید.')
    if not hmac.compare_digest(hashlib.sha256((ent['salt'] + code).encode()).hexdigest(), ent['h']): return bad
    if len(new) < 6: return jsonify(ok=False, msg='رمز جدید حداقل ۶ نویسه باشد.')
    c = db(); r = c.execute('SELECT * FROM users WHERE username=? AND role=? AND active=1', (un, 'admin')).fetchone()
    if not r: c.close(); return bad
    c.execute('UPDATE users SET pw=? WHERE id=?', (hash_pw(new), r['id'])); c.commit()
    audit(c, 'user', 'users', r['id'], None, 'بازیابی رمز مدیر با پیامک', user={}, uname=un); c.close()
    RESET.pop(un, None)
    return jsonify(ok=True, msg='رمز تغییر کرد. حالا وارد شوید.')

@app.route('/api/me/password', methods=['PUT'])
def my_password():
    u = cur_user(); b = request.json or {}
    if not u: return jsonify(ok=False, msg='ابتدا وارد شوید.')
    if not check_pw(b.get('old', ''), u['pw']): return jsonify(ok=False, msg='رمز فعلی نادرست است.')
    if len(b.get('new', '')) < 4: return jsonify(ok=False, msg='رمز جدید حداقل ۴ نویسه باشد.')
    c = db(); c.execute('UPDATE users SET pw=? WHERE id=?', (hash_pw(b['new']), u['id'])); c.commit()
    audit(c, 'user', 'users', u['id'], None, 'تغییر رمز خودش', user=u); c.close()
    return jsonify(ok=True)

@app.route('/api/users', methods=['GET', 'POST'])
def users_api():
    c = db()
    try:
        first_user = not users_exist(c)
        if request.method == 'GET':
            if not role_ok(): return forbid()
            return jsonify(ok=True, users=[pub_user(dict(r)) for r in c.execute('SELECT * FROM users ORDER BY id')])
        if not first_user and not role_ok(): return forbid()
        b = request.json or {}; un = str(b.get('username', '')).strip().lower()
        if not un or not b.get('first') or len(b.get('password', '')) < 4:
            return jsonify(ok=False, msg='نام، نام کاربری و رمز (حداقل ۴ نویسه) لازم است.')
        if c.execute('SELECT 1 FROM users WHERE username=?', (un,)).fetchone(): return jsonify(ok=False, msg='این نام کاربری قبلاً ثبت شده است.')
        role = 'admin' if first_user else ('admin' if b.get('role') == 'admin' else 'user')
        cur = c.execute('INSERT INTO users(username,first,last,role,pw,active) VALUES(?,?,?,?,?,1)', (un, b['first'].strip(), (b.get('last') or '').strip(), role, hash_pw(b['password'])))
        c.commit(); uid = cur.lastrowid
        if first_user: session.permanent = True; session['uid'] = uid
        audit(c, 'user', 'users', uid, None, f"ایجاد کاربر «{b['first']} {b.get('last') or ''}» ({un}) با نقش {'مدیر' if role == 'admin' else 'کاربر'}", user=get_user(c, uid) if first_user else None)
        return jsonify(ok=True, id=uid, first=first_user)
    finally:
        c.close()

@app.route('/api/users/<int:uid>', methods=['PUT', 'DELETE'])
def user_edit(uid):
    if not role_ok(): return forbid()
    c = db(); u = get_user(c, uid)
    if not u: c.close(); abort(404)
    admins = c.execute("SELECT COUNT(*) FROM users WHERE role='admin' AND active=1").fetchone()[0]
    me = cur_user() or {}
    if request.method == 'DELETE':
        if uid == me.get('id'): c.close(); return jsonify(ok=False, msg='نمی‌توانید خودتان را حذف کنید.')
        if u['role'] == 'admin' and u['active'] and admins <= 1: c.close(); return jsonify(ok=False, msg='آخرین مدیر قابل حذف نیست.')
        c.execute('DELETE FROM users WHERE id=?', (uid,)); c.commit()
        audit(c, 'user', 'users', uid, None, f"حذف کاربر «{u['first']} {u['last']}» ({u['username']})"); c.close(); return jsonify(ok=True)
    b = request.json or {}; ch = []
    role = 'admin' if b.get('role') == 'admin' else ('user' if 'role' in b else u['role']); active = int(bool(b['active'])) if 'active' in b else u['active']
    if (role != 'admin' or not active) and u['role'] == 'admin' and u['active'] and admins <= 1:
        c.close(); return jsonify(ok=False, msg='باید دست‌کم یک مدیر فعال بماند.')
    first = (b.get('first') or u['first']).strip(); last = (b.get('last') if 'last' in b else u['last']) or ''
    pw = u['pw']
    if b.get('password'):
        if len(b['password']) < 4: c.close(); return jsonify(ok=False, msg='رمز حداقل ۴ نویسه باشد.')
        pw = hash_pw(b['password']); ch.append('رمز جدید')
    if role != u['role']: ch.append(f"نقش → {'مدیر' if role == 'admin' else 'کاربر'}")
    if active != u['active']: ch.append('فعال' if active else 'غیرفعال')
    if first != u['first'] or last != u['last']: ch.append('نام')
    c.execute('UPDATE users SET first=?,last=?,role=?,active=?,pw=? WHERE id=?', (first, last, role, active, pw, uid)); c.commit()
    audit(c, 'user', 'users', uid, None, f"ویرایش کاربر «{first} {last}» ({u['username']}): " + '، '.join(ch or ['بدون تغییر'])); c.close()
    return jsonify(ok=True)

@app.route('/api/audit')
def audit_list():
    if not role_ok(): return forbid()
    q = request.args.get('q', '').strip(); un = request.args.get('user', '').strip(); cs = request.args.get('case', '').strip()
    sql = 'SELECT * FROM audit WHERE 1=1'; args = []
    if q: sql += ' AND summary LIKE ?'; args.append(f'%{q}%')
    if un: sql += ' AND uname=?'; args.append(un)
    if cs.isdigit(): sql += ' AND case_id=?'; args.append(int(cs))
    sql += ' ORDER BY id DESC LIMIT 400'
    c = db(); rs = c.execute(sql, args).fetchall(); names = [r[0] for r in c.execute('SELECT DISTINCT uname FROM audit ORDER BY uname')]; c.close()
    return jsonify(ok=True, users=names, items=[{'id': r['id'], 'ts': r['ts'], 'uname': r['uname'], 'action': r['action'], 'kind': r['kind'], 'case_id': r['case_id'],
                                                 'summary': r['summary'], 'changes': json.loads(r['changes']) if r['changes'] else None,
                                                 'can_restore': bool(r['snapshot']) and not r['restored'], 'restored': bool(r['restored'])} for r in rs])

@app.route('/api/audit/event', methods=['POST'])
def audit_event():
    b = request.json or {}
    if b.get('action') not in ('print', 'export', 'copy'): return jsonify(ok=False)
    c = db(); cid = int(b['case_id']) if str(b.get('case_id') or '').isdigit() else None
    audit(c, b['action'], '', None, cid, trunc(str(b.get('summary', '')), 200) + (f' — {case_desc(c, cid)}' if cid else '')); c.close()
    return jsonify(ok=True)

def trash_file(name):
    src = os.path.join(FILES, name or '')
    if name and os.path.isfile(src):
        os.makedirs(TRASH, exist_ok=True); shutil.move(src, os.path.join(TRASH, name))

@app.route('/api/audit/restore/<int:aid>', methods=['POST'])
def audit_restore(aid):
    if not role_ok(): return forbid()
    c = db(); a = c.execute('SELECT * FROM audit WHERE id=?', (aid,)).fetchone()
    if not a or not a['snapshot'] or a['restored']: c.close(); return jsonify(ok=False, msg='این مورد قابل بازگردانی نیست.')
    snap = json.loads(a['snapshot']); n = 0
    for x in snap['rows']:
        if x['kind'] in KINDS and not c.execute(f"SELECT 1 FROM {x['kind']} WHERE id=?", (x['id'],)).fetchone():
            c.execute(f"INSERT INTO {x['kind']}(id,parent,data) VALUES(?,?,?)", (x['id'], x['parent'], x['data'])); n += 1
    for f in snap.get('files', []):
        t = os.path.join(TRASH, f or '')
        if f and os.path.isfile(t): shutil.move(t, os.path.join(FILES, f))
    c.execute('UPDATE audit SET restored=1 WHERE id=?', (aid,)); c.commit()
    audit(c, 'restore', a['kind'], a['rec_id'], a['case_id'], 'بازگردانی: ' + (a['summary'] or '')); c.close()
    return jsonify(ok=True, restored=n)

# ---------------------------------------------------------------- backup
BK_LOCK = threading.Lock()
_bk_timer = None

def backup_dir(st=None):
    if st is None:
        c = db(); st = settings(c); c.close()
    d = st.get('backup_dir') or os.path.join(DATA, 'backups')
    os.makedirs(d, exist_ok=True)
    return d

def same_drive(d):
    return os.path.splitdrive(os.path.abspath(d))[0].upper() == os.path.splitdrive(BASE)[0].upper()

def cloud_root():
    """the folder a cloud client already syncs on this computer (OneDrive / Google Drive / Dropbox / iCloud). '' = none"""
    cands = []
    for k in ('OneDrive', 'OneDriveConsumer', 'OneDriveCommercial'):
        v = os.environ.get(k)
        if v: cands.append(v)
    home = os.path.expanduser('~')
    for n in ('OneDrive', 'Google Drive', 'GoogleDrive', 'My Drive', 'Dropbox', 'iCloudDrive'):
        cands.append(os.path.join(home, n))
    if os.name == 'nt':                               # Google Drive for desktop mounts a drive letter (G:\My Drive)
        for l in 'GHIJ':
            cands.append(l + ':\\My Drive')
    for p in cands:
        try:
            if p and os.path.isdir(p): return p
        except Exception: pass
    return ''

def backup_dir2(st=None):
    """the second backup folder that is copied automatically: the one in the settings, else
    «SilverMap-Backup» inside the cloud folder this computer already syncs. '' = off"""
    if st is None:
        c = db(); st = settings(c); c.close()
    if os.path.exists(os.path.join(BASE, 'nocloud.txt')) or os.path.exists(os.path.join(DATA, 'nocloud.txt')):
        return ''                                     # a «nocloud.txt» file in the project folder turns the cloud copy off
    d = (st.get('backup_dir2') or '').strip()
    if d == '-': return ''
    if d: return d
    root = cloud_root()
    return os.path.join(root, 'SilverMap-Backup') if root else ''

def cloud_copy(st, d, names):
    """copy each new backup ZIP into the cloud-synced folder. Nothing here talks to the internet:
    the cloud client that owns the folder uploads it. The last 30 daily copies are kept there too."""
    d2 = backup_dir2(st)
    if not d2 or os.path.abspath(d2) == os.path.abspath(d):
        return ''
    try:
        os.makedirs(d2, exist_ok=True)
    except Exception as e:
        print('cloud backup folder cannot be made:', e); return ''
    for n in names:
        src = os.path.join(d, n)
        if os.path.isfile(src):
            try: shutil.copyfile(src, os.path.join(d2, n))
            except Exception as e: print('cloud backup copy failed', n, e)
    old = sorted(f for f in os.listdir(d2) if f.startswith('daily-') and f.endswith('.zip'))
    for f in old[:-30]:
        try: os.remove(os.path.join(d2, f))
        except Exception: pass
    return d2

CLOUD_HIST = []          # the last cloud-command runs: {'ts','file','ok','msg'}
CLOUD_LOG = os.path.join(DATA, 'cloud.log')

def cloud_upload(paths):
    """run the cloud command the settings hold for each backup ZIP.
    {file} is replaced by the ZIP path in quotes, {path} without quotes. Any tool works:
    rclone (S3 / Drive / Dropbox / WebDAV / SFTP / ...), scp, rsync, curl (WebDAV), ftp, or a .bat."""
    c = db(); st = settings(c); c.close()
    cmd = (st.get('cloud_cmd') or '').strip()
    if not cmd: return
    for p in paths:
        if not os.path.isfile(p): continue
        line = cmd.replace('{file}', '"' + p + '"').replace('{path}', p)
        ts = dt.datetime.now().strftime('%Y-%m-%d %H:%M')
        try:
            r = subprocess.run(line, shell=True, capture_output=True, timeout=1800,
                               creationflags=(0x08000000 if os.name == 'nt' else 0))
            out = ((r.stdout or b'').decode('utf-8', 'ignore') + (r.stderr or b'').decode('utf-8', 'ignore')).strip()
            ok = r.returncode == 0
        except Exception as e:
            ok, out = False, str(e)
        h = {'ts': ts, 'file': os.path.basename(p), 'ok': ok, 'msg': out[-600:]}
        CLOUD_HIST.append(h); del CLOUD_HIST[:-20]
        try:
            with open(CLOUD_LOG, 'a', encoding='utf-8') as f:
                f.write(f"{ts} {'OK' if ok else 'FAIL'} {h['file']}\n{out[-2000:]}\n")
        except Exception: pass
        print('cloud upload', 'ok' if ok else 'failed', h['file'], out[:200])
        if not ok: break

def open_zip(path, mode, pw=''):
    if pyzipper and (pw or mode == 'r'):
        z = pyzipper.AESZipFile(path, mode, compression=zipfile.ZIP_DEFLATED,
                                encryption=pyzipper.WZ_AES if (mode == 'w' and pw) else None)
        if pw: z.setpassword(pw.encode())
        return z
    return zipfile.ZipFile(path, mode, zipfile.ZIP_DEFLATED)

def make_backup(kind='manual'):
    with BK_LOCK:
        c = db(); st = settings(c); c.close()
        d = backup_dir(st); now = dt.datetime.now()
        tmpdb = os.path.join(tempfile.gettempdir(), 'sm-' + uuid.uuid4().hex + '.sqlite')
        src = sqlite3.connect(DB); dst = sqlite3.connect(tmpdb); src.backup(dst); dst.close(); src.close()
        if kind == 'auto':
            names = ['auto-latest.zip', f'daily-{now:%Y%m%d}.zip']
        else:
            names = [f'{kind}-{now:%Y%m%d-%H%M%S}.zip']
        pw = st.get('backup_password') or ''
        out = os.path.join(d, names[0] + '.tmp')
        with open_zip(out, 'w', pw if pyzipper else '') as z:
            z.write(tmpdb, 'db.sqlite')
            z.writestr('meta.json', json.dumps({'version': VERSION, 'date': now.isoformat(), 'encrypted': bool(pw and pyzipper)}))
            for f in os.listdir(FILES):
                p = os.path.join(FILES, f)
                if os.path.isfile(p): z.write(p, 'files/' + f)
        os.remove(tmpdb)
        os.replace(out, os.path.join(d, names[0]))
        for n in names[1:]:
            shutil.copyfile(os.path.join(d, names[0]), os.path.join(d, n))
        dailies = sorted(f for f in os.listdir(d) if f.startswith('daily-'))
        for f in dailies[:-30]:
            os.remove(os.path.join(d, f))
        cloud_copy(st, d, names)
        if (st.get('cloud_cmd') or '').strip():
            threading.Thread(target=cloud_upload, daemon=True,
                             args=([os.path.join(d, n) for n in names],)).start()
        return names[0]

def schedule_backup():
    global _bk_timer
    if _bk_timer: _bk_timer.cancel()
    def go():
        try: make_backup('auto')
        except Exception as e: print('backup failed', e)
    _bk_timer = threading.Timer(25, go); _bk_timer.daemon = True; _bk_timer.start()

@app.after_request
def after(resp):
    p = request.path
    if (request.method in ('POST', 'PUT', 'DELETE') and p.startswith('/api/') and resp.status_code < 400
            and not p.startswith(('/api/backup', '/api/login', '/api/bot', '/api/sms', '/api/password'))):
        schedule_backup()
    return resp

def restore_zip(path, pw=''):
    make_backup('pre-restore')
    with open_zip(path, 'r', pw) as z:
        names = z.namelist()
        if 'db.sqlite' not in names: raise ValueError('فایل پشتیبان معتبر نیست.')
        tmp = os.path.join(tempfile.gettempdir(), 'sm-r-' + uuid.uuid4().hex)
        with open(tmp, 'wb') as f: f.write(z.read('db.sqlite'))
        t = sqlite3.connect(tmp); t.execute('SELECT count(*) FROM cases').fetchone(); t.close()
        shutil.copyfile(tmp, DB); os.remove(tmp)
        for n in names:
            if n.startswith('files/') and os.path.basename(n):
                dest = os.path.join(FILES, os.path.basename(n))
                if not os.path.exists(dest):
                    with open(dest, 'wb') as f: f.write(z.read(n))
    init()

@app.route('/api/backup/list')
def backup_list():
    if not role_ok(): return forbid()
    def lst(d):
        out = []
        if d and os.path.isdir(d):
            for f in os.listdir(d):
                if f.endswith('.zip'):
                    p = os.path.join(d, f)
                    out.append({'name': f, 'size': os.path.getsize(p), 'mtime': dt.datetime.fromtimestamp(os.path.getmtime(p)).strftime('%Y-%m-%d %H:%M')})
            out.sort(key=lambda x: x['mtime'], reverse=True)
        return out
    c = db(); st = settings(c); c.close()
    d = backup_dir(st); items = lst(d)
    own = (st.get('backup_dir2') or '').strip()
    d2 = backup_dir2(st); cloud = lst(d2)
    return jsonify(dir=d, same_drive=same_drive(d), items=items, aes=bool(pyzipper),
                   dir2=d2, cloud=cloud[:5], cloud_n=len(cloud), cloud_auto=bool(d2) and not own,
                   cloud_root=cloud_root(), cloud_cmd=(st.get('cloud_cmd') or ''),
                   cloud_hist=[dict(h) for h in reversed(CLOUD_HIST[-8:])],
                   cloud_same=bool(d2) and os.path.abspath(d2) == os.path.abspath(d),
                   cloud_same_drive=bool(d2) and same_drive(d2))

@app.route('/api/backup/cmd', methods=['POST'])
def backup_cmd():
    """the command that uploads each backup ZIP to any cloud server (rclone / scp / curl / ftp / .bat)"""
    if not role_ok(): return forbid()
    cmd = ((request.json or {}).get('cmd') or '').strip()
    c = db(); set_raw(c, 'cloud_cmd', cmd)
    if cmd: audit(c, 'settings', '', None, None, 'تنظیم دستور آپلود پشتیبان به سرور ابری')
    c.close()
    return jsonify(ok=True, cmd=cmd)

@app.route('/api/backup/cmd/test', methods=['POST'])
def backup_cmd_test():
    """run the command once on the newest backup file and return what the tool printed"""
    if not role_ok(): return forbid()
    cmd = ((request.json or {}).get('cmd') or '').strip()
    if not cmd: return jsonify(ok=False, msg='دستور خالی است.')
    d = backup_dir(); zips = sorted((os.path.join(d, f) for f in os.listdir(d) if f.endswith('.zip')),
                                   key=os.path.getmtime, reverse=True)
    if not zips:
        try: make_backup('manual')
        except Exception as e: return jsonify(ok=False, msg='اول پشتیبان‌گیری انجام نشد: ' + str(e))
        zips = sorted((os.path.join(d, f) for f in os.listdir(d) if f.endswith('.zip')),
                      key=os.path.getmtime, reverse=True)
    if not zips: return jsonify(ok=False, msg='فایل پشتیبانی پیدا نشد.')
    p = zips[0]; line = cmd.replace('{file}', '"' + p + '"').replace('{path}', p)
    try:
        r = subprocess.run(line, shell=True, capture_output=True, timeout=1800,
                           creationflags=(0x08000000 if os.name == 'nt' else 0))
    except Exception as e:
        return jsonify(ok=False, msg='اجرا نشد: ' + str(e))
    out = ((r.stdout or b'').decode('utf-8', 'ignore') + (r.stderr or b'').decode('utf-8', 'ignore')).strip()
    if r.returncode == 0:
        return jsonify(ok=True, file=os.path.basename(p), out=out[-1500:])
    return jsonify(ok=False, msg='دستور با خطا تمام شد (' + str(r.returncode) + ').', out=out[-1500:])

@app.route('/api/backup/run', methods=['POST'])
def backup_run():
    if not role_ok(): return forbid()
    try: return jsonify(ok=True, name=make_backup('manual'))
    except Exception as e: return jsonify(ok=False, msg='خطا: ' + str(e))

@app.route('/api/backup/dir', methods=['POST'])
def backup_setdir():
    if not role_ok(): return forbid()
    b = request.json or {}
    d = (b.get('dir') or '').strip()
    d2 = (b.get('dir2') or '').strip() if 'dir2' in b else None
    def writable(p, label):
        os.makedirs(p, exist_ok=True)
        t = os.path.join(p, '.w'); open(t, 'w').write('x'); os.remove(t)
    try:
        if d: writable(d, '')
    except Exception as e:
        return jsonify(ok=False, msg='این مسیر قابل نوشتن نیست: ' + str(e))
    if d2:
        try: writable(d2, '')
        except Exception as e:
            return jsonify(ok=False, msg='پوشه‌ی ابری (پوشه‌ی دوم) قابل نوشتن نیست: ' + str(e))
    c = db(); set_raw(c, 'backup_dir', d)
    if d2 is not None: set_raw(c, 'backup_dir2', d2)
    c.close()
    return jsonify(ok=True, dir=backup_dir(), same_drive=same_drive(backup_dir()), dir2=backup_dir2())

@app.route('/api/backup/restore', methods=['POST'])
def backup_restore():
    if not role_ok(): return forbid()
    try:
        if request.files.get('file'):
            tmp = os.path.join(tempfile.gettempdir(), 'sm-up-' + uuid.uuid4().hex + '.zip')
            request.files['file'].save(tmp); pw = request.form.get('password', '')
            try: restore_zip(tmp, pw)
            finally: os.remove(tmp)
        else:
            b = request.json or {}
            p = os.path.join(backup_dir(), os.path.basename(b['name']))
            restore_zip(p, b.get('password', ''))
        return jsonify(ok=True)
    except Exception as e:
        return jsonify(ok=False, msg='بازیابی انجام نشد (رمز یا فایل را بررسی کنید): ' + str(e)[:150])

# ---------------------------------------------------------------- SMS
def norm_phone(m):
    d = ''.join(ch for ch in toen(m) if ch.isdigit())
    if d.startswith('0098'): d = d[4:]
    elif d.startswith('98'): d = d[2:]
    d = d.lstrip('0')
    return '+98' + d if len(d) == 10 else None

def norm_from(s):
    s = toen(s).strip()
    if s.startswith('+'): return s
    d = ''.join(ch for ch in s if ch.isdigit())
    return '+' + d if d.startswith('98') else '+98' + d.lstrip('0')

def ippanel_send(st, phones, text):
    if not st.get('sms_key') or not st.get('sms_from'):
        return False, 'کلید API یا شماره ارسال‌کننده در تنظیمات وارد نشده است.'
    to = [p for p in (norm_phone(x) for x in phones) if p]
    if not to: return False, 'شماره موبایل معتبر نیست.'
    body = json.dumps({'sending_type': 'webservice', 'from_number': norm_from(st['sms_from']), 'message': text,
                       'params': {'recipients': to}}, ensure_ascii=False).encode('utf-8')
    req = urllib.request.Request('https://edge.ippanel.com/v1/api/send', data=body,
                                 headers={'Authorization': st['sms_key'].strip(), 'Content-Type': 'application/json'})
    try:
        with urllib.request.urlopen(req, timeout=25) as r:
            j = json.loads(r.read().decode('utf-8'))
    except urllib.error.HTTPError as e:
        try: j = json.loads(e.read().decode('utf-8'))
        except Exception: return False, f'خطای سامانه پیامک ({e.code})'
    except Exception as e:
        return False, 'اتصال به سامانه پیامک برقرار نشد: ' + str(e)[:100]
    m = (j.get('meta') or {})
    return bool(m.get('status')), m.get('message') or 'نامشخص'

def log_sms(c, case_id, to, text, ok, msg, kind):
    d = {'to': to, 'text': text, 'ok': ok, 'msg': msg, 'kind': kind, 'date': today_j(), 'time': dt.datetime.now().strftime('%H:%M')}
    c.execute('INSERT INTO smslog(parent,data) VALUES(?,?)', (case_id, json.dumps(d, ensure_ascii=False)))
    c.commit()

def fill(t, v):
    for k, x in v.items(): t = t.replace('{' + k + '}', str(x))
    return t

def case_vars(c, case_id):
    case = get_row(c, 'cases', case_id)
    if not case: return None, None, {}
    cl = get_row(c, 'clients', case['parent']) or {}
    paid = sum(float(p.get('amount') or 0) for p in rows(c, 'payments') if p['parent'] == case_id)
    total = float(case.get('total') or 0)
    v = {'نام': ((cl.get('first', '') + ' ' + cl.get('last', '')).strip()), 'مرحله': case.get('stage', ''),
         'مبلغ': fa(money(total)), 'مانده': fa(money(total - paid)), 'شماره_پرونده': fa(case.get('file_no', '') or case_id),
         'تاریخ': fa(today_j())}
    return case, cl, v

@app.route('/api/sms/send', methods=['POST'])
def sms_send():
    b = request.json or {}
    c = db(); st = settings(c)
    try:
        if not st['sms_enabled']: return jsonify(ok=False, msg='پیامک در تنظیمات فعال نیست.')
        case, cl, v = case_vars(c, int(b['case_id']))
        if not case: return jsonify(ok=False, msg='پرونده پیدا نشد.')
        if case.get('no_sms'): return jsonify(ok=False, msg='پیامک برای این پرونده خاموش است.')
        text = b.get('text') or fill(st.get('t_' + b['kind'], ''), v)
        ok, msg = ippanel_send(st, [cl.get('mobile', '')], text)
        log_sms(c, case['id'], cl.get('mobile', ''), text, ok, msg, b['kind'])
        return jsonify(ok=ok, msg=('ارسال شد.' if ok else 'ارسال نشد: ' + msg))
    finally:
        c.close()

@app.route('/api/sms/test', methods=['POST'])
def sms_test():
    if not role_ok(): return forbid()
    c = db(); st = settings(c); c.close()
    to = (request.json or {}).get('to', '')
    ok, msg = ippanel_send(st, [to], 'پیام آزمایشی گروه مهندسی سیلور مپ')
    return jsonify(ok=ok, msg=('ارسال شد.' if ok else 'ارسال نشد: ' + msg))

def staff_list(st):
    s = [x for x in st.get('staff', []) if x.get('mobile')]
    if not s: s = [{'name': 'مدیر', 'mobile': m} for m in st.get('sms_managers', []) if m]
    return s

def reminder_numbers(st, r, case):
    s = staff_list(st)
    want = r.get('to') or (case or {}).get('owner') or ''
    pick = [x['mobile'] for x in s if want and x.get('name') == want]
    return pick or [x['mobile'] for x in s]

def run_jobs():
    c = db(); st = settings(c)
    try:
        if not st['sms_enabled']: return
        now = dt.datetime.now(); today = now.date()
        try: h, m = [int(x) for x in toen(st['sms_time']).split(':')]
        except Exception: h, m = 9, 0
        send_t = dt.time(h, m)
        for r in rows(c, 'reminders'):
            managers = reminder_numbers(st, r, get_row(c, 'cases', r['parent']) if r.get('parent') else None)
            if r.get('sms') and not r.get('done') and not r.get('sms_sent') and managers and r.get('fails', 0) < 3:
                d = parse_j(r.get('date'))
                try: hh, mm = [int(x) for x in toen(r.get('time', '09:00')).split(':')]
                except Exception: hh, mm = 9, 0
                if d and dt.datetime.combine(d, dt.time(hh, mm)) <= now:
                    ok, msg = ippanel_send(st, managers, 'یادآور: ' + r.get('text', ''))
                    log_sms(c, r.get('parent') or 0, ','.join(managers), r.get('text', ''), ok, msg, 'reminder')
                    patch_row(c, 'reminders', r['id'], {'sms_sent': True} if ok else {'fails': r.get('fails', 0) + 1})
        cases = {x['id']: x for x in rows(c, 'cases')}
        for i in rows(c, 'installments'):
            if i.get('paid'): continue
            due = parse_j(i.get('date')); case = cases.get(i['parent'])
            if not due or not case or case.get('no_sms'): continue
            for off in st.get('sms_offsets', [0]):
                key = f'sent_{off}'
                if i.get(key) or i.get(f'fail_{off}', 0) >= 3: continue
                target = due - dt.timedelta(days=int(off))
                if today < target or (today == target and now.time() < send_t): continue
                if (today - target).days > 3:
                    patch_row(c, 'installments', i['id'], {key: 'skipped'}); continue
                _, cl, v = case_vars(c, case['id'])
                v.update({'مبلغ': fa(money(i.get('amount') or 0)), 'تاریخ': fa(i.get('date', ''))})
                text = fill(st['t_inst'], v)
                ok, msg = ippanel_send(st, [cl.get('mobile', '')], text)
                log_sms(c, case['id'], cl.get('mobile', ''), text, ok, msg, 'installment')
                patch_row(c, 'installments', i['id'], {key: True} if ok else {f'fail_{off}': i.get(f'fail_{off}', 0) + 1})
    finally:
        c.close()

def scheduler():
    time.sleep(8)
    while True:
        try: run_jobs()
        except Exception as e: print('job error', e)
        time.sleep(60)

# ---------------------------------------------------------------- CRUD
@app.route('/')
def index():
    with open(os.path.join(app.static_folder, 'index.html'), encoding='utf-8') as f: html = f.read()
    if 'nrans.js' not in html:                       # the page of «پاسخ استعلام منابع طبیعی» lives in static/nrans.js
        html = html.replace('</body>', '<script src="/static/nrans.js"></script></body>')
    return Response(html, content_type='text/html; charset=utf-8')

@app.route('/api/all')
def all_():
    c = db(); admin = role_ok()
    out = {k: [row(r) for r in c.execute(f'SELECT * FROM {k}' + (' ORDER BY id DESC LIMIT 400' if k == 'smslog' else ''))] for k in KINDS}
    out['settings'] = settings(c)
    if not admin:
        for k in SECRET_KEYS: out['settings'][k] = ''
    u = cur_user()
    out['me'] = pub_user(u) if u else None; out['users_exist'] = users_exist(c); out['is_admin'] = admin
    out['dataDir'] = DATA; out['baseDir'] = BASE; out['version'] = VERSION
    c.close()
    return jsonify(out)

@app.route('/api/settings', methods=['PUT'])
def put_settings():
    if not role_ok(): return forbid()
    c = db(); prev = settings(c); changed = []
    for k, v in request.json.items():
        if k in DEFAULT_SETTINGS:
            if prev.get(k) != v: changed.append(k)
            set_raw(c, k, v)
    if changed: audit(c, 'settings', '', None, None, 'تغییر تنظیمات: ' + '، '.join(changed))
    c.close()
    return jsonify(ok=True)

@app.route('/api/<kind>', methods=['POST'])
def create(kind):
    if kind not in KINDS: abort(404)
    body = request.json or {}
    parent = body.pop('parent', None)
    c = db()
    cur = c.execute(f'INSERT INTO {kind}(parent,data) VALUES(?,?)', (parent, json.dumps(body, ensure_ascii=False)))
    c.commit(); i = cur.lastrowid
    cid = case_of(kind, i, parent); b = brief(kind, body)
    ctx = case_desc(c, cid) if cid else ''
    audit(c, 'create', kind, i, cid, f"ایجاد {KIND_FA.get(kind, kind)}" + (f" «{b}»" if b else '') + (f" — {ctx}" if ctx else ''),
          changes={k: trunc(v) for k, v in body.items() if k not in IGNORE_DIFF and v not in ('', None, [], {})})
    c.close()
    return jsonify(id=i)

@app.route('/api/<kind>/<int:i>', methods=['PUT'])
def update(kind, i):
    if kind not in KINDS: abort(404)
    body = request.json or {}
    c = db()
    r = c.execute(f'SELECT * FROM {kind} WHERE id=?', (i,)).fetchone()
    if not r: c.close(); abort(404)
    d = json.loads(r['data'] or '{}')
    if kind == 'payments' and not role_ok():                  # users may add payments (and attach a receipt) but not rewrite the amount/date
        for k in ('amount', 'date'):
            if k in body and str(body[k]) != str(d.get(k, '')): c.close(); return forbid('تغییر مبلغ یا تاریخ واریزی فقط برای مدیر مجاز است.')
    parent = body.pop('parent', r['parent'])
    body.pop('id', None)
    ch = {k: [trunc(d.get(k, '')), trunc(v)] for k, v in body.items() if k not in IGNORE_DIFF and d.get(k) != v}
    d.update(body)
    c.execute(f'UPDATE {kind} SET parent=?, data=? WHERE id=?', (parent, json.dumps(d, ensure_ascii=False), i))
    c.commit()
    if ch:
        cid = case_of(kind, i, parent); b = brief(kind, d); ctx = case_desc(c, cid) if cid and kind != 'cases' else ''
        if kind == 'clients': ctx = ''
        audit(c, 'update', kind, i, cid, f"ویرایش {KIND_FA.get(kind, kind)}" + (f" «{b}»" if b else '') + (f" — {ctx}" if ctx else '') + (f" — {case_desc(c, i)}" if kind == 'cases' else ''), changes=ch)
    c.close()
    return jsonify(ok=True)

@app.route('/api/<kind>/<int:i>', methods=['DELETE'])
def delete(kind, i):
    if kind not in KINDS: abort(404)
    c = db()
    r = c.execute(f'SELECT * FROM {kind} WHERE id=?', (i,)).fetchone()
    if not r: c.close(); abort(404)
    d0 = json.loads(r['data'] or '{}'); cid = case_of(kind, i, r['parent'])
    if kind in ('cases', 'payments', 'documents', 'vakalat', 'refmaps', 'nrans') and not role_ok() and not (kind == 'cases' and d0.get('temp')):
        c.close(); return forbid('حذف پرونده، مدرک و واریزی فقط برای مدیر مجاز است.')
    snap = {'rows': [{'kind': kind, 'id': r['id'], 'parent': r['parent'], 'data': r['data']}], 'files': []}
    desc = f"حذف {KIND_FA.get(kind, kind)}" + (f" «{brief(kind, d0)}»" if brief(kind, d0) else '')
    if kind == 'cases':
        desc += f" — {case_desc(c, i)}"
        for k in CASE_CHILDREN + ('documents',):
            for x in c.execute(f'SELECT * FROM {k} WHERE parent=?', (i,)).fetchall():
                snap['rows'].append({'kind': k, 'id': x['id'], 'parent': x['parent'], 'data': x['data']})
                if k == 'documents': snap['files'].append(json.loads(x['data']).get('stored', ''))
            c.execute(f'DELETE FROM {k} WHERE parent=?', (i,))
    elif cid:
        desc += f" — {case_desc(c, cid)}"
    if kind in ('documents', 'inbox', 'vakalat', 'refmaps', 'nrans'): snap['files'].append(d0.get('stored', ''))
    c.execute(f'DELETE FROM {kind} WHERE id=?', (i,)); c.commit()
    for f in snap['files']: trash_file(f)
    audit(c, 'delete', kind, i, cid, desc, snapshot=snap); c.close()
    return jsonify(ok=True)

@app.route('/api/upload', methods=['POST'])
def upload():
    f = request.files['file']
    ext = os.path.splitext(f.filename)[1] or '.png'
    stored = uuid.uuid4().hex + ext
    f.save(os.path.join(FILES, stored))
    title = request.form.get('title') or os.path.splitext(f.filename)[0]
    d = {'title': title, 'stored': stored, 'ext': ext, 'date': request.form.get('date', '')}
    if request.form.get('kind') in ('bot', 'other'): d['kind'] = request.form['kind']
    if request.form.get('prop'): d['prop'] = request.form['prop']
    if request.form.get('lno'): d['lno'] = request.form['lno'].strip()
    if request.form.get('ldate'): d['ldate'] = request.form['ldate'].strip()
    c = db(); cid = int(request.form['case_id'])
    cur = c.execute('INSERT INTO documents(parent,data) VALUES(?,?)', (cid, json.dumps(d, ensure_ascii=False)))
    c.commit(); i = cur.lastrowid
    audit(c, 'create', 'documents', i, cid, f'بارگذاری مدرک «{title}» — {case_desc(c, cid)}'); c.close()
    return jsonify(id=i)

# ---------------------------------------------------------------- inbox + phone upload (QR)
MOBILE = {}

def _valid_ip(ip):
    try: n = [int(x) for x in ip.split('.')]
    except ValueError: return False
    if len(n) != 4 or any(x < 0 or x > 255 for x in n): return False
    return not (n[0] in (0, 127) or (n[0] == 169 and n[1] == 254) or n[0] >= 224)

def _rank(ip):
    n = [int(x) for x in ip.split('.')]
    if n[0] == 192 and n[1] == 168: return 0
    if n[0] == 10: return 1
    if n[0] == 172 and 16 <= n[1] <= 31: return 2
    return 3

def all_lan_ips():
    """Every usable IPv4 address of this computer, most likely LAN address first."""
    found = []
    for target in ('8.8.8.8', '10.255.255.255', '192.168.1.1', '192.168.0.1', '172.16.0.1'):
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try: s.settimeout(0.3); s.connect((target, 1)); found.append(s.getsockname()[0])
        except Exception: pass
        finally: s.close()
    try: found += socket.gethostbyname_ex(socket.gethostname())[2]
    except Exception: pass
    try: found += [x[4][0] for x in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)]
    except Exception: pass
    if os.name == 'nt':
        try:
            out = subprocess.run(['ipconfig'], capture_output=True, timeout=6, creationflags=0x08000000).stdout.decode('utf-8', 'ignore')
            for line in out.splitlines():
                if 'IPv4' in line: found += re.findall(r'(\d{1,3}(?:\.\d{1,3}){3})', line)
        except Exception: pass
    uniq = []
    for ip in found:
        if _valid_ip(ip) and ip not in uniq: uniq.append(ip)
    uniq.sort(key=_rank)
    return uniq

def lan_ip():
    ips = all_lan_ips()
    return ips[0] if ips else '127.0.0.1'

def mob_ok(tok):
    m = MOBILE.get(tok)
    return m if m and m['exp'] > time.time() else None

@app.route('/api/mobile/session', methods=['POST'])
def mobile_session():
    b = request.json or {}; cid = int(b.get('case_id') or 0)
    c = db(); st = settings(c); c.close()
    if not st.get('lan_upload', True): return jsonify(ok=False, msg='بارگذاری از گوشی در تنظیمات خاموش است.')
    tok = secrets.token_urlsafe(12); MOBILE[tok] = {'case_id': cid, 'uid': session.get('uid'), 'exp': time.time() + 8 * 3600}
    ip = st.get('lan_ip') or lan_ip(); url = f'http://{ip}:5050/m/{tok}'
    try: svg = qrmod.svg(url)
    except ValueError: svg = ''
    return jsonify(ok=True, url=url, svg=svg, ip=ip)

@app.route('/api/lan/info')
def lan_info():
    c = db(); need = users_exist(c); st = settings(c); c.close()
    ips = all_lan_ips(); man = (st.get('lan_ip') or '').strip()
    if man and man not in ips: ips.insert(0, man)
    return jsonify(ips=ips, port=5050, users=need)

def pdf_to_images(raw, dpi=200, max_pages=300):
    """PDF bytes -> [(image bytes, '.jpg'|'.png')], one per page. A scanned page that is a single full-page image keeps the ORIGINAL image
    (no quality loss); other pages are drawn at `dpi`. PyMuPDF, else the pdftoppm tool."""
    try:
        import fitz
    except ImportError:
        fitz = None
    out = []
    if fitz:
        doc = fitz.open(stream=raw, filetype='pdf')
        if len(doc) > max_pages: raise RuntimeError(f'PDF بیش از {max_pages} صفحه دارد.')
        for page in doc:
            done = False
            try:
                imgs = page.get_images(full=True)
                if len(imgs) == 1 and page.rotation == 0 and not page.get_text().strip():
                    xref = imgs[0][0]; info = doc.extract_image(xref)
                    inf = [i for i in page.get_image_info(xrefs=True) if i.get('xref') == xref]
                    t = inf[0].get('transform') if inf else None
                    bb = inf[0].get('bbox') if inf else None
                    if (info and info.get('ext') in ('jpeg', 'jpg', 'png') and t and abs(t[1]) < 1e-3 and abs(t[2]) < 1e-3 and t[0] > 0 and t[3] != 0
                            and bb and (bb[2] - bb[0]) >= page.rect.width * .9 and (bb[3] - bb[1]) >= page.rect.height * .9):
                        out.append((info['image'], '.jpg' if info['ext'] in ('jpeg', 'jpg') else '.png')); done = True
            except Exception: done = False
            if not done:
                pix = page.get_pixmap(dpi=dpi, alpha=False)
                try: out.append((pix.tobytes('jpeg', jpg_quality=92), '.jpg'))
                except TypeError: out.append((pix.tobytes('jpeg'), '.jpg'))
        return out
    exe = shutil.which('pdftoppm')
    if not exe: raise RuntimeError('برای تبدیل PDF به عکس بسته‌ی pymupdf لازم است (start.bat را یک بار با اینترنت اجرا کنید).')
    with tempfile.TemporaryDirectory() as d:
        sp = os.path.join(d, 'a.pdf'); open(sp, 'wb').write(raw)
        subprocess.run([exe, '-r', str(dpi), '-jpeg', '-jpegopt', 'quality=92', sp, os.path.join(d, 'p')], capture_output=True, timeout=600)
        files = sorted(x for x in os.listdir(d) if x.startswith('p') and x.endswith('.jpg'))
        if not files: raise RuntimeError('تبدیل PDF ناموفق بود.')
        return [(open(os.path.join(d, x), 'rb').read(), '.jpg') for x in files[:max_pages]]

def inbox_store(c, case_id, raw, filename, ext, user_name, uname):
    """one file into the inbox; a PDF becomes one image per page. Returns (number of inbox items, warning)"""
    base = os.path.splitext(filename or 'file')[0]; ts = dt.datetime.now().strftime('%Y-%m-%d %H:%M'); n = 0; warn = ''
    items = []
    if ext == '.pdf':
        try:
            pages = pdf_to_images(raw)
            items = [(b, e, f'{base} — صفحه {i}', {'src_pdf': filename, 'page': i}) for i, (b, e) in enumerate(pages, 1)]
        except RuntimeError as e:
            warn = str(e) + ' فایل PDF همان‌طور که هست در صندوق ماند.'
    if not items: items = [(raw, ext, filename, {})]
    for b, e, orig, extra in items:
        stored = uuid.uuid4().hex + e
        with open(os.path.join(FILES, stored), 'wb') as fh: fh.write(b)
        d = {'stored': stored, 'ext': e, 'orig': orig, 'ts': ts, 'user': user_name}; d.update(extra)
        cur = c.execute('INSERT INTO inbox(parent,data) VALUES(?,?)', (case_id or 0, json.dumps(d, ensure_ascii=False))); n += 1
    c.commit()
    audit(c, 'create', 'inbox', cur.lastrowid, case_id or None, f'دریافت فایل «{filename}» ({n} مورد) در صندوق ورودی', **({'uname': uname} if uname else {}))
    return n, warn

@app.route('/api/inbox/upload', methods=['POST'])
def inbox_upload():
    files = request.files.getlist('files'); cid = int(request.form.get('case_id') or 0)
    if not files: return jsonify(ok=False, msg='فایلی انتخاب نشده.')
    c = db(); u = cur_user(); total, warns = 0, []
    for f in files:
        ext = (os.path.splitext(f.filename)[1] or '.jpg').lower()
        if ext not in ('.jpg', '.jpeg', '.png', '.pdf', '.webp', '.heic'): warns.append(f'«{f.filename}»: نوع فایل مجاز نیست.'); continue
        n, w = inbox_store(c, cid, f.read(), f.filename, ext, (u or {}).get('first', ''), None)
        total += n
        if w: warns.append(w)
    c.close()
    return jsonify(ok=bool(total), count=total, warns=warns, msg='' if total else ' '.join(warns))

@app.route('/api/inbox/count')
def inbox_count():
    c = db(); n = c.execute('SELECT COUNT(*) FROM inbox').fetchone()[0]; c.close()
    return jsonify(n=n)

@app.route('/api/inbox/<int:i>/file')
def inbox_file(i):
    c = db(); r = c.execute('SELECT * FROM inbox WHERE id=?', (i,)).fetchone(); c.close()
    if not r: abort(404)
    p = os.path.join(FILES, json.loads(r['data'])['stored'])
    return send_file(p, mimetype=mimetypes.guess_type(p)[0] or 'application/octet-stream')

@app.route('/api/inbox/<int:i>/assign', methods=['POST'])
def inbox_assign(i):
    b = request.json or {}; c = db()
    r = c.execute('SELECT * FROM inbox WHERE id=?', (i,)).fetchone()
    cid = int(b.get('case_id') or 0)
    if not r or not get_row(c, 'cases', cid): c.close(); return jsonify(ok=False, msg='پرونده یا فایل پیدا نشد.')
    d = json.loads(r['data']); title = (b.get('title') or '').strip()
    if not title: c.close(); return jsonify(ok=False, msg='عنوان مدرک را وارد کنید.')
    doc = {'title': title, 'stored': d['stored'], 'ext': d.get('ext', ''), 'date': b.get('date', '')}
    if b.get('kind') in ('bot', 'other'): doc['kind'] = b['kind']
    if b.get('prop'): doc['prop'] = str(b['prop'])
    if b.get('lno'): doc['lno'] = str(b['lno']).strip()
    if b.get('ldate'): doc['ldate'] = str(b['ldate']).strip()
    cur = c.execute('INSERT INTO documents(parent,data) VALUES(?,?)', (cid, json.dumps(doc, ensure_ascii=False)))
    c.execute('DELETE FROM inbox WHERE id=?', (i,)); c.commit()
    audit(c, 'create', 'documents', cur.lastrowid, cid, f'ثبت مدرک «{title}» از صندوق ورودی — {case_desc(c, cid)}'); c.close()
    return jsonify(ok=True, id=cur.lastrowid)

MOBILE_HTML = """<!DOCTYPE html><html lang="fa" dir="rtl"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>بارگذاری مدارک</title>
<style>body{font-family:Tahoma,Vazirmatn,sans-serif;margin:0;padding:18px;background:#eef2f9;color:#0e1c3f}h2{margin:0 0 6px;font-size:18px}p{color:#5a6786;margin:4px 0 14px}
.b{display:block;background:#12307a;color:#fff;text-align:center;padding:18px;border-radius:18px;font-size:17px;margin:12px 0}.b.s{background:#fff;color:#12307a;border:2px solid #12307a}
#list div{background:#fff;border-radius:12px;padding:10px 14px;margin:6px 0;display:flex;justify-content:space-between}.ok{color:#1b8a5a}.er{color:#d64545}</style></head><body>
<h2>بارگذاری مدارک — گروه مهندسی سیلور مپ</h2><p>__WHO__</p>
<label class="b">📷 گرفتن عکس<input type="file" accept="image/*" capture="environment" multiple hidden id="cam"></label>
<label class="b s">🖼️ انتخاب از گالری / فایل PDF<input type="file" accept="image/*,application/pdf" multiple hidden id="gal"></label>
<p id="cnt"></p><div id="list"></div>
<script>const T="__TOKEN__";let done=0;
async function prep(f){return f}
async function send(files){for(const f0 of files){const row=document.createElement('div');row.innerHTML='<span>'+f0.name+'</span><span>در حال ارسال…</span>';document.getElementById('list').prepend(row);
 try{const f=await prep(f0),fm=new FormData();fm.append('file',f,f.name);const r=await fetch('/api/m/'+T+'/upload',{method:'POST',body:fm}),j=await r.json();
  if(j.ok){done++;row.lastChild.textContent='✓ ارسال شد';row.lastChild.className='ok'}else{row.lastChild.textContent='✗ '+(j.msg||'خطا');row.lastChild.className='er'}}catch(e){row.lastChild.textContent='✗ خطا در ارتباط';row.lastChild.className='er'}
 document.getElementById('cnt').textContent='ارسال‌شده: '+done}}
for(const id of['cam','gal'])document.getElementById(id).onchange=e=>{send([...e.target.files]);e.target.value=''}</script></body></html>"""

@app.route('/m/<tok>')
def mobile_page(tok):
    m = mob_ok(tok)
    if not m: return '<meta charset="utf-8"><body dir="rtl" style="font-family:Tahoma;padding:24px">این لینک منقضی شده است. در برنامه یک QR جدید بسازید.</body>', 410
    c = db(); who = ('فایل‌ها به ' + case_desc(c, m['case_id']) + ' ارسال می‌شود.') if m['case_id'] else 'فایل‌ها در «صندوق ورودی» برنامه می‌نشینند و بعداً دسته‌بندی می‌کنید.'; c.close()
    return MOBILE_HTML.replace('__TOKEN__', tok).replace('__WHO__', who)

@app.route('/api/m/<tok>/upload', methods=['POST'])
def mobile_upload(tok):
    m = mob_ok(tok)
    if not m: return jsonify(ok=False, msg='لینک منقضی شده است.'), 410
    f = request.files.get('file')
    if not f: return jsonify(ok=False, msg='فایلی نیامد.')
    ext = (os.path.splitext(f.filename)[1] or '.jpg').lower()
    if ext not in ('.jpg', '.jpeg', '.png', '.pdf', '.webp', '.heic'): return jsonify(ok=False, msg='نوع فایل مجاز نیست.')
    c = db(); u = get_user(c, m['uid']) if m.get('uid') else None
    n, warn = inbox_store(c, m['case_id'] or 0, f.read(), f.filename, ext, (u or {}).get('first', ''), ((u or {}).get('first', '') + ' ' + (u or {}).get('last', '')).strip() or 'گوشی'); c.close()
    return jsonify(ok=True, count=n, msg=warn)

@app.route('/api/file/<int:i>')
def file(i):
    c = db()
    r = c.execute('SELECT * FROM documents WHERE id=?', (i,)).fetchone(); c.close()
    if not r: abort(404)
    d = json.loads(r['data'])
    p = os.path.join(FILES, d['stored'])
    if request.args.get('inline'):
        return send_file(p, mimetype=mimetypes.guess_type(p)[0] or 'application/octet-stream')
    return send_file(p, as_attachment=True, download_name=d['title'] + d.get('ext', ''))

@app.route('/api/zip/<int:case_id>')
def zipall(case_id):
    c = db()
    rs = c.execute('SELECT * FROM documents WHERE parent=?', (case_id,)).fetchall(); c.close()
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as z:
        used = {}
        for r in rs:
            d = json.loads(r['data'])
            name = d['title'] + d.get('ext', '')
            used[name] = used.get(name, 0) + 1
            if used[name] > 1: name = f"{d['title']} ({used[name]}){d.get('ext', '')}"
            p = os.path.join(FILES, d['stored'])
            if os.path.isfile(p): z.write(p, name)
    buf.seek(0)
    return send_file(buf, as_attachment=True, download_name=f'case-{case_id}.zip', mimetype='application/zip')

@app.route('/api/bot/open', methods=['POST'])
def bot_open():
    c = db(); botmod.PREFER = settings(c).get('browser', 'chrome'); c.close()
    url = (request.json or {}).get('url', '').strip()
    if not url: return jsonify(ok=False, msg='آدرس سامانه ثبت را در تنظیمات وارد کنید.')
    return jsonify(bot.call({'type': 'open', 'url': url}))

def merge_learned(l):
    """remember the option lists the portal showed (provinces, registration units ...) so the app can offer them"""
    if not l: return
    c = db(); cur = settings(c).get('learned', {}) or {}
    cur.update(l)
    c.execute('REPLACE INTO settings(k,v) VALUES(?,?)', ('learned', json.dumps(cur, ensure_ascii=False)))
    c.commit(); c.close()

@app.route('/api/bot/fill', methods=['POST'])
def bot_fill():
    b = request.json
    c = db(); botmod.PREFER = settings(c).get('browser', 'chrome')
    cl = c.execute('SELECT * FROM clients WHERE id=?', (b['client_id'],)).fetchone()
    pr = c.execute('SELECT * FROM properties WHERE id=?', (b.get('property_id') or 0,)).fetchone()
    c.close()
    items = botmod.build_items(row(cl) if cl else {}, row(pr) if pr else {}, b.get('what', 'all'))
    if not items: return jsonify(ok=False, msg='اطلاعاتی برای پر کردن ذخیره نشده است.')
    c2 = db(); audit(c2, 'bot', 'properties', b.get('property_id') or None, None, 'پر کردن فرم سامانه ثبت' + (f" — {(row(cl).get('first','') + ' ' + row(cl).get('last','')).strip()}" if cl else '')); c2.close()
    res = bot.call({'type': 'fill', 'items': items, 'url': b.get('url', '')})
    merge_learned(res.pop('learned', None))
    return jsonify(res)

# ---- documents for the portal: classify by title, shrink to < 140 KB
DOC_NAMES = {'id': 'تصویر صفحه اول شناسنامه و تصویر کارت ملی در یک صفحه A4', 'deed': 'تصویر مبایعه نامه قرارداد در یک صفحه A4', 'map': 'گواهی تعیین مختصات ملک'}

def doc_cat(d):
    """what is this document for the bot? from the title: «نقشه…» map, «سند…» deed, شناسنامه, کارت ملی"""
    if d.get('cat') in ('shenas', 'melli', 'deed', 'map', 'prereg', 'nrletter', 'kml'): return d['cat']
    t = botmod.norm(d.get('title', ''))
    if 'فرمثبتاولیه' in t: return 'prereg'
    if 'kml' in t: return 'kml'
    if 'استعلام' in t or 'جهاد' in t: return 'nrletter'
    if 'نقشه' in t or 'گواهی' in t or 'مختصات' in t: return 'map'
    if 'سند' in t or 'مبایعه' in t or 'قرارداد' in t: return 'deed'
    if 'شناسنامه' in t: return 'shenas'
    if 'کارتملی' in t or 'ملی' in t or t.startswith('کارت'): return 'melli'
    return ''

def doc_kind(d):
    """'bot' = documents the registration robot may use, 'other' = kept only for the file (CRM)"""
    if d.get('kind') in ('bot', 'other'): return d['kind']
    return 'bot' if doc_cat(d) else 'other'

def prop_label(c, prop_id):
    r = c.execute('SELECT * FROM properties WHERE id=?', (int(prop_id or 0),)).fetchone() if str(prop_id or '').isdigit() else None
    if not r: return ''
    p = row(r)
    return (p.get('title') or 'ملک') + ((' — مساحت %s' % p.get('area')) if p.get('area') else '')

def prepare_docs(c, case_id, prop_id=None):
    """documents for ONE plot: its own file if it has one (id / deed / map), else the shared one (no plot).
    A map is never taken from another plot; with several plots an untagged map is refused."""
    pid = str(prop_id or '')
    rs = [row(r) for r in c.execute('SELECT * FROM documents WHERE parent=? ORDER BY id', (case_id,))]
    nprops = c.execute('SELECT COUNT(*) FROM properties WHERE parent=?', (case_id,)).fetchone()[0]
    g = {k: {'own': [], 'shared': []} for k in ('id', 'deed', 'map')}
    for d in rs:
        p = os.path.join(FILES, d.get('stored', ''))
        if not os.path.isfile(p) or doc_kind(d) == 'other': continue
        k = doc_cat(d)
        cat = {'shenas': 'id', 'melli': 'id', 'deed': 'deed', 'map': 'map'}.get(k)
        if not cat: continue
        dp = str(d.get('prop') or '')
        if dp and dp != pid: continue                      # belongs to another plot
        g[cat]['own' if dp else 'shared'].append(((0 if k == 'shenas' else 1), p))
    who = prop_label(c, pid) or 'این قطعه'
    items, warn = [], []
    pick = lambda cat: g[cat]['own'] or g[cat]['shared']
    ids = sorted(pick('id'))
    if ids: items.append({'cat': 'id', 'name': DOC_NAMES['id'], 'paths': [p for _, p in ids]})
    else: warn.append('شناسنامه/کارت ملی (%s)' % who)
    dd = pick('deed')
    if dd: items.append({'cat': 'deed', 'name': DOC_NAMES['deed'], 'paths': [dd[0][1]]})
    else: warn.append('مبایعه‌نامه/سند (%s)' % who)
    if g['map']['own']: items.append({'cat': 'map', 'name': DOC_NAMES['map'], 'paths': [g['map']['own'][0][1]]})
    elif g['map']['shared'] and nprops > 1:
        raise RuntimeError('پرونده چند قطعه دارد و نقشه‌ی «%s» مشخص نیست (نقشه‌ی موجود به قطعه‌ای وصل نشده). در بخش مدارک روی «ویرایش» بزنید و قطعه را انتخاب کنید.' % who)
    elif g['map']['shared']: items.append({'cat': 'map', 'name': DOC_NAMES['map'], 'paths': [g['map']['shared'][0][1]]})
    else: warn.append('گواهی تعیین مختصات (%s)' % who)
    out = os.path.join(DATA, 'tmp_upload', str(case_id))
    shutil.rmtree(out, ignore_errors=True)
    return (docprep.prepare(items, out, find_chrome()) if items else []), warn

def save_prereg_pdf(pdf, case_id, prop_id=None):
    if not case_id: raise RuntimeError('پرونده مشخص نیست')
    stored = uuid.uuid4().hex + '.pdf'
    with open(os.path.join(FILES, stored), 'wb') as f: f.write(pdf)
    c = db()
    lab = prop_label(c, prop_id)
    d = {'title': 'فرم ثبت اولیه' + (' — ' + lab if lab else ''), 'stored': stored, 'ext': '.pdf', 'date': today_j(), 'cat': 'prereg', 'kind': 'bot'}
    if prop_id: d['prop'] = str(prop_id)
    cur = c.execute('INSERT INTO documents(parent,data) VALUES(?,?)', (int(case_id), json.dumps(d, ensure_ascii=False)))
    c.commit(); i = cur.lastrowid
    audit(c, 'create', 'documents', i, int(case_id), 'ذخیره‌ی «فرم ثبت اولیه» (PDF) از سامانه ثبت', user={}, uname='ربات سامانه ثبت'); c.close()
    schedule_backup()
    return i

def save_portal_code(case_id, prop_id, code, no=''):
    c = db()
    r = c.execute('SELECT * FROM cases WHERE id=?', (int(case_id),)).fetchone()
    if not r: c.close(); raise RuntimeError('پرونده پیدا نشد')
    d = json.loads(r['data'] or '{}')
    lst = d.get('portal') or []
    pid = str(prop_id or '')
    for x in lst:
        if str(x.get('prop') or '') == pid and (x.get('code') == code or (not x.get('code') and not x.get('no'))):
            x['code'] = code
            if no: x['no'] = no
            break
    else:
        lst.append({'prop': pid, 'no': no, 'code': code, 'note': 'ثبت‌شده توسط ربات'})
    d['portal'] = lst
    c.execute('UPDATE cases SET data=? WHERE id=?', (json.dumps(d, ensure_ascii=False), int(case_id)))
    c.commit()
    audit(c, 'update', 'cases', int(case_id), int(case_id), 'ذخیره‌ی کد ورود سامانه ثبت (ربات)', user={}, uname='ربات سامانه ثبت')
    schedule_backup(); c.close()

bot.on_code = save_portal_code

@app.route('/api/bot/auto', methods=['POST'])
def bot_auto():
    b = request.json or {}
    c = db(); botmod.PREFER = settings(c).get('browser', 'chrome')
    case_id = b.get('case_id'); start = b.get('start', 'form')
    cs = c.execute('SELECT * FROM cases WHERE id=?', (case_id,)).fetchone()
    if not cs: c.close(); return jsonify(ok=False, msg='پرونده پیدا نشد.')
    cl = c.execute('SELECT * FROM clients WHERE id=?', (cs['parent'],)).fetchone()
    pr = c.execute('SELECT * FROM properties WHERE id=?', (b.get('property_id') or 0,)).fetchone()
    items, docs, warn = [], [], []
    if start == 'form':
        items = botmod.build_items(row(cl) if cl else {}, row(pr) if pr else {}, 'all')
        if not items: c.close(); return jsonify(ok=False, msg='اطلاعاتی برای پر کردن ذخیره نشده است.')
    if start in ('form', 'wait', 'rep', 'docs'):
        try: docs, warn = prepare_docs(c, case_id, b.get('property_id'))
        except Exception as e: c.close(); return jsonify(ok=False, msg='آماده‌سازی مدارک: ' + str(e))
    settings_url = settings(c).get('url', '')
    audit(c, 'bot', 'cases', case_id, case_id, 'ربات مرحله‌ای سامانه ثبت (شروع از «%s»)' % {'form': 'فرم', 'rep': 'نماینده', 'docs': 'مدارک', 'print': 'چاپ'}.get(start, start)); c.close()
    r = bot.start_auto({'items': items, 'docs': docs, 'start': start, 'case_id': case_id, 'prop_id': b.get('property_id'), 'url': b.get('url') or settings_url})
    if r.get('ok'):
        bot.log('مدارک آماده‌ی بارگذاری: ' + ('، '.join('%s (%d KB)' % (d['name'], round(d['size'] / 1024)) for d in docs) or 'هیچ'))
        if warn and start in ('form', 'wait', 'rep', 'docs'): bot.log('در پرونده پیدا نشد: ' + '، '.join(warn))
    return jsonify(r)

@app.route('/api/bot/resume', methods=['POST'])
def bot_resume():
    return jsonify(bot.resume())

@app.route('/api/bot/status')
def bot_status():
    merge_learned(bot.pop_learned())
    return jsonify(bot.status())

@app.route('/api/bot/stop', methods=['POST'])
def bot_stop():
    bot.stop()
    return jsonify(ok=True)

# ---- natural-resources inquiry robot (second portal)
def save_nr_code(case_id, prop_id, code):
    c = db()
    r = c.execute('SELECT * FROM cases WHERE id=?', (int(case_id),)).fetchone()
    if not r: c.close(); raise RuntimeError('پرونده پیدا نشد')
    d = json.loads(r['data'] or '{}')
    lst = d.get('nr') or []
    pid = str(prop_id or '')
    for x in lst:
        if str(x.get('prop') or '') == pid:
            x['code'] = code; x['date'] = today_j(); break
    else: lst.append({'prop': pid, 'code': code, 'date': today_j()})
    d['nr'] = lst
    c.execute('UPDATE cases SET data=? WHERE id=?', (json.dumps(d, ensure_ascii=False), int(case_id)))
    c.commit()
    audit(c, 'update', 'cases', int(case_id), int(case_id), 'ذخیره‌ی کد رهگیری استعلام منابع طبیعی (ربات)', user={}, uname='ربات منابع طبیعی')
    schedule_backup(); c.close()

bot.on_nr = save_nr_code

def pick_nr_doc(rs, cat, pid, nprops):
    """(doc, error): the plot's own document of this category, else the shared one (only if the case has one plot)"""
    own, shared = [], []
    for d in rs:
        if doc_cat(d) != cat or doc_kind(d) == 'other': continue
        if not os.path.isfile(os.path.join(FILES, d.get('stored', ''))): continue
        dp = str(d.get('prop') or '')
        if dp and dp != pid: continue
        (own if dp else shared).append(d)
    if own: return own[-1], ''
    if shared and nprops > 1: return None, 'مشخص نیست مربوط به کدام قطعه است (در بخش مدارک «ویرایش» بزنید و قطعه را انتخاب کنید)'
    if shared: return shared[-1], ''
    return None, 'در پرونده بارگذاری نشده'

@app.route('/api/bot/nr', methods=['POST'])
def bot_nr():
    b = request.json or {}
    c = db(); st = settings(c); botmod.PREFER = st.get('browser', 'chrome')
    case_id = int(b.get('case_id') or 0); start = b.get('start', 'login'); pid = str(b.get('property_id') or '')
    if start not in botmod.NR_PHASES: c.close(); return jsonify(ok=False, msg='مرحله‌ی شروع نامعتبر است.')
    cs = c.execute('SELECT * FROM cases WHERE id=?', (case_id,)).fetchone()
    pr = c.execute('SELECT * FROM properties WHERE id=?', (int(pid or 0),)).fetchone()
    if not cs or not pr: c.close(); return jsonify(ok=False, msg='پرونده یا قطعه پیدا نشد.')
    url = (st.get('url_nr') or '').strip()
    if not url: c.close(); return jsonify(ok=False, msg='آدرس سامانه‌ی استعلام منابع طبیعی را در تنظیمات وارد کنید.')
    p = row(pr); cd = row(cs)
    rs = [row(r) for r in c.execute('SELECT * FROM documents WHERE parent=? ORDER BY id', (case_id,))]
    nprops = c.execute('SELECT COUNT(*) FROM properties WHERE parent=?', (case_id,)).fetchone()[0]
    who = p.get('title') or 'قطعه'
    miss = []
    plot = {'title': who, 'province': (p.get('province') or '').strip(), 'county': (p.get('reg_unit') or '').strip(),
            'plate': toen(p.get('main_plate') or '').strip(), 'area': toen(p.get('area') or '').strip(),
            'address': (p.get('p_address') or cd.get('property_address') or '').strip()}
    for k, lab in (('province', 'استان'), ('county', 'واحد ثبتی (شهرستان)'), ('plate', 'پلاک اصلی'), ('area', 'مساحت'), ('address', 'نشانی ملک')):
        if not plot[k]: miss.append('%s در مشخصات قطعه‌ی «%s»' % (lab, who))
    letter, e1 = pick_nr_doc(rs, 'nrletter', pid, nprops)
    kml, e2 = pick_nr_doc(rs, 'kml', pid, nprops)
    mp, e3 = pick_nr_doc(rs, 'map', pid, nprops)
    if not letter: miss.append('نامه‌ی استعلام (عنوان مثلاً «نامه استعلام جهاد»): ' + e1)
    else:
        if not (letter.get('lno') or '').strip(): miss.append('شماره‌ی نامه‌ی استعلام (در «ویرایش» مدرک)')
        if not (letter.get('ldate') or '').strip(): miss.append('تاریخ نامه‌ی استعلام (در «ویرایش» مدرک)')
    if not kml: miss.append('فایل KML (عنوان مثلاً «فایل KML»): ' + e2)
    if not mp: miss.append('اسکن نقشه‌ی زمین (عنوان با «نقشه»): ' + e3)
    if miss and start != 'final': c.close(); return jsonify(ok=False, msg='این موارد کم است: ' + ' — '.join(miss))
    audit(c, 'bot', 'cases', case_id, case_id, 'ربات استعلام منابع طبیعی (شروع از «%s») — %s' % (botmod.NR_PHASE_FA.get(start, start), who)); c.close()
    F = lambda d: os.path.join(FILES, d['stored']) if d else ''
    # the portal accepts the letter and the sketch only between 100 and 150 KB: make such a JPEG from the stored file (pdf or image); the originals stay untouched
    letter_f, map_f = F(letter), F(mp)
    if start in ('login', 'req', 'service', 'applicant', 'plot', 'docs'):
        tmp = os.path.join(DATA, 'tmp'); os.makedirs(tmp, exist_ok=True)
        try:
            if letter: letter_f = docprep.fit_range(F(letter), os.path.join(tmp, f'nr-{case_id}-{pid}-letter.jpg'))['path']
            if mp: map_f = docprep.fit_range(F(mp), os.path.join(tmp, f'nr-{case_id}-{pid}-map.jpg'))['path']
        except RuntimeError as e:
            return jsonify(ok=False, msg='آماده‌سازی حجم نامه/نقشه: ' + str(e))
    cmd = {'url': url, 'start': start, 'case_id': case_id, 'prop_id': pid, 'sub': ((st.get('nr_sub') or '').strip() if (st.get('nr_sub') or '').strip() not in ('', 'تعیین نوع اراضی') else 'صدور گواهی ملی و مستثنیات'), 'plot': plot,
           'letter_no': toen((letter or {}).get('lno', '')).strip(), 'letter_date': toen((letter or {}).get('ldate', '')).strip(),
           'letter': letter_f, 'kml': F(kml), 'map': map_f}
    return jsonify(bot.start_nr(cmd))

@app.route('/api/bot/go', methods=['POST'])
def bot_go():
    bot.go()
    return jsonify(ok=True)



# ---------------------------------------------------------------- Survey (DXF -> sheet / KML)
def sv_path(pid, ext): return os.path.join(FILES, f'survey-{int(pid)}.{ext}')

def sv_load(pid):
    p = sv_path(pid, 'json')
    return json.load(open(p, encoding='utf-8')) if os.path.isfile(p) else None

@app.route('/api/survey/parse', methods=['POST'])
def survey_parse():
    f = request.files['file']; pid = int(request.form['property_id']); raw = f.read()
    try:
        c = db(); st = settings(c); c.close()
        raw = dxf_from_upload(raw, st)                      # DWG -> DXF when ODA File Converter / LibreDWG is installed
        ents = sv.parse_dxf(raw)
    except (ValueError, RuntimeError) as e: return jsonify(ok=False, msg=str(e))
    if not ents: return jsonify(ok=False, msg='هیچ موجودیتی در فایل خوانده نشد (فایل ASCII DXF لازم است).')
    cands = sv.find_boundaries(ents)
    json.dump({'ents': ents, 'cands': cands, 'name': f.filename}, open(sv_path(pid, 'json'), 'w', encoding='utf-8'), ensure_ascii=False)
    open(sv_path(pid, 'dxf'), 'wb').write(raw)
    return jsonify(ok=True, **sv_info(sv_load(pid)))

def sv_info(d):
    return {'name': d.get('name', ''), 'ents': len(d['ents']), 'cands': [{'idx': i, 'layer': c['layer'], 'area': round(c['area'], 2), 'n': len(c['pts'])} for i, c in enumerate(d['cands'])]}

@app.route('/api/survey/info/<int:pid>')
def survey_info(pid):
    d = sv_load(pid)
    return jsonify(ok=bool(d), **(sv_info(d) if d else {}))

def fit_similarity(src, dst):
    n = len(src); zc = sum(complex(*p) for p in src) / n; wc = sum(complex(*p) for p in dst) / n
    den = sum(abs(complex(*s) - zc) ** 2 for s in src) or 1
    a = sum((complex(*d) - wc) * (complex(*s) - zc).conjugate() for s, d in zip(src, dst)) / den
    b = wc - a * zc
    f = lambda p: ((a * complex(*p) + b).real, (a * complex(*p) + b).imag)
    return f, max(abs(complex(*f(s)) - complex(*d)) for s, d in zip(src, dst))

def sv_calc(b):
    data = sv_load(b['property_id'])
    if not data or not data['cands']: raise ValueError('ابتدا فایل DXF را بارگذاری کنید (مرز بسته‌ای در فایل پیدا نشد).')
    ring = sv.clean_ring([tuple(p) for p in data['cands'][int(b.get('cand') or 0)]['pts']])
    res = {'ring': ring, 'zone': int(b.get('zone') or 39), 'datum': b.get('datum') or 'WGS84', 'warnings': [], 'utm': None, 'georef': 'none'}
    fwd = None
    if sv.looks_like_utm(ring):
        res['utm'] = list(ring); res['georef'] = 'dxf'; fwd = lambda p: p
    else:
        man = b.get('manual') or []
        try:
            pts = [(float(sv_num(m[0])), float(sv_num(m[1]))) for m in man] if len(man) == len(ring) else None
        except (ValueError, TypeError, IndexError): pts = None
        if pts:
            fwd, err = fit_similarity(ring, pts); res['utm'] = pts; res['georef'] = 'manual'
            if err > 0.5: res['warnings'].append(f'مختصات UTM واردشده با هندسه نقشه {err:.2f} متر اختلاف دارد؛ مقادیر را بررسی کنید.')
    parts = []
    sp = b.get('split') or {}
    if int(sp.get('n') or 0) >= 2:
        for r in sv.split_equal(ring, int(sp['n']), sp.get('axis', 'length'), sp.get('ref')):
            parts.append({'ring': r, 'utm': [fwd(p) for p in r] if fwd else None})
        tot = sum(sv.area(p['ring']) for p in parts)
        if abs(tot - sv.area(ring)) > 0.01 * sv.area(ring): res['warnings'].append('جمع مساحت قطعات با مساحت کل برابر نیست (شکل پیچیده است)؛ نتیجه را بررسی کنید.')
    res['parts'] = parts
    return res, data

def sv_num(x): return str(x).translate({ord(FA[i]): str(i) for i in range(10)}).replace(',', '').replace('٫', '.').strip()

def sv_pages(res, data, b, st):
    fields = dict(b.get('fields') or {}); fields['company'] = st.get('survey_company') or ''
    ctx = {'ents': data['ents'] if b.get('context', True) else [], 'text': bool(b.get('ctx_text', True))}
    base = {'paper': b.get('paper') or 'A3', 'fields': fields, 'scale': b.get('scale') or None, 'title': b.get('title') or 'نقشه کروکی قطعه'}
    pages = [(dict(base, ring=res['ring'], utm=res['utm'], parts=[p['ring'] for p in res['parts']]), 'whole')]
    if b.get('include_parts', True):
        for i, p in enumerate(res['parts'], 1):
            pages.append((dict(base, ring=p['ring'], utm=p['utm'], ghost=[q['ring'] for q in res['parts'] if q is not p], parts=[], part_label=sv.fa(i)), f'part-{i}'))
    return pages, ctx

@app.route('/api/survey/compute', methods=['POST'])
def survey_compute():
    b = request.json or {}
    c = db(); st = settings(c); c.close()
    try:
        res, data = sv_calc(b)
        pages, ctx = sv_pages(res, data, b, st)
        pg = min(int(b.get('page') or 0), len(pages) - 1)
        svg, lay = sv.svg_sheet(pages[pg][0], ctx)
    except ValueError as e:
        return jsonify(ok=False, msg=str(e))
    ring = res['ring']; n = len(ring)
    pts = [{'i': i + 1, 'x': ring[i][0], 'y': ring[i][1], 'e': res['utm'][i][0] if res['utm'] else None, 'n': res['utm'][i][1] if res['utm'] else None,
            'len': sv.dist(ring[i], ring[(i + 1) % n])} for i in range(n)]
    parts = [{'area': sv.area(p['ring']), 'n': len(p['ring']), 'sides': [round(sv.dist(p['ring'][i], p['ring'][(i + 1) % len(p['ring'])]), 2) for i in range(len(p['ring']))], 'utm': p.get('utm')} for p in res['parts']]
    return jsonify(ok=True, georef=res['georef'], points=pts, area=sv.area(ring), perimeter=sum(x['len'] for x in pts), parts=parts, warnings=res['warnings'],
                   svg=svg, scale=lay['scale'], pages=[x[1] for x in pages], page=pg)

def find_chrome():
    c = os.environ.get('SM_PDF_CHROME') or os.environ.get('SM_CHROME')
    if c and os.path.isfile(c): return c
    for p in botmod.EDGE_PATHS + ['/opt/pw-browsers/chromium-1194/chrome-linux/chrome', '/usr/bin/chromium', '/usr/bin/google-chrome']:
        if os.path.isfile(p): return p
    return None

def html_to_pdf(html):
    exe = find_chrome()
    if not exe: raise RuntimeError('Edge یا Chrome پیدا نشد.')
    tmp = tempfile.mkdtemp(); hp = os.path.join(tmp, 's.html'); pp = os.path.join(tmp, 's.pdf')
    open(hp, 'w', encoding='utf-8').write(html)
    try:
        for mode in ('--headless=new', '--headless'):
            args = [exe, mode, '--disable-gpu', '--no-pdf-header-footer', '--user-data-dir=' + os.path.join(tmp, 'p'), '--print-to-pdf=' + pp, pathlib.Path(hp).as_uri()]
            if hasattr(os, 'geteuid') and os.geteuid() == 0: args.insert(2, '--no-sandbox')
            try: subprocess.run(args, timeout=60, capture_output=True, creationflags=0x08000000 if os.name == 'nt' else 0)
            except subprocess.TimeoutExpired: pass
            if os.path.isfile(pp) and os.path.getsize(pp) > 500: return open(pp, 'rb').read()
        raise RuntimeError('ساخت PDF ناموفق بود.')
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

def html_to_png(html, w_mm, h_mm, dpi=150):
    exe = find_chrome()
    if not exe: raise RuntimeError('Edge یا Chrome پیدا نشد.')
    tmp = tempfile.mkdtemp(); hp = os.path.join(tmp, 's.html'); pp = os.path.join(tmp, 's.png')
    open(hp, 'w', encoding='utf-8').write(html)
    wpx = int(round(w_mm * 96 / 25.4)); hpx = int(round(h_mm * 96 / 25.4))
    try:
        for mode in ('--headless=new', '--headless'):
            args = [exe, mode, '--disable-gpu', '--hide-scrollbars', '--user-data-dir=' + os.path.join(tmp, 'p'), '--force-device-scale-factor=%.4f' % (dpi / 96.0),
                    '--window-size=%d,%d' % (wpx, hpx), '--screenshot=' + pp, pathlib.Path(hp).as_uri()]
            if hasattr(os, 'geteuid') and os.geteuid() == 0: args.insert(2, '--no-sandbox')
            try: subprocess.run(args, timeout=60, capture_output=True, creationflags=0x08000000 if os.name == 'nt' else 0)
            except subprocess.TimeoutExpired: pass
            if os.path.isfile(pp) and os.path.getsize(pp) > 500: return open(pp, 'rb').read()
        raise RuntimeError('ساخت تصویر نقشه ناموفق بود.')
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

bot.html_to_pdf = html_to_pdf
bot.on_pdf = save_prereg_pdf

def sheets_html(pages, ctx):
    body = ''; paper = pages[0][0].get('paper', 'A3'); W, H = sv.PAPER[paper]
    for d, _ in pages:
        svg, _lay = sv.svg_sheet(d, ctx)
        body += f'<div class="pg">{svg}</div>'
    return (f'<!DOCTYPE html><html dir="ltr"><head><meta charset="utf-8">'
            f'<style>@page{{size:{W}mm {H}mm;margin:0}}html,body{{margin:0}}.pg{{width:{W}mm;height:{H}mm;overflow:hidden;page-break-after:always}}.pg:last-child{{page-break-after:auto}}svg{{display:block}}</style></head><body>{body}</body></html>')

@app.route('/api/survey/export', methods=['POST'])
def survey_export():
    b = request.json or {}; kind = b.get('kind')
    c = db(); st = settings(c); c.close()
    try:
        res, data = sv_calc(b); pages, ctx = sv_pages(res, data, b, st)
        label = sv.fmt_area(sv.area(res['ring']))                 # the file is named after the plot area, e.g. 1200.dxf
        if kind == 'html':
            return jsonify(ok=True, html=sheets_html(pages, ctx))
        if kind == 'pdf':
            return send_file(io.BytesIO(html_to_pdf(sheets_html(pages, ctx))), as_attachment=True, download_name=f'{label}.pdf', mimetype='application/pdf')
        if kind == 'dxf':
            outs = [(n, sv.dxf_sheet(d, ctx, st.get('survey_font') or 'Tahoma'), sv.fmt_area(sv.area(d['ring']))) for d, n in pages]
            if len(outs) == 1:
                return send_file(io.BytesIO(outs[0][1].encode('utf-8')), as_attachment=True, download_name=f'{label}.dxf', mimetype='application/dxf')
            buf = io.BytesIO(); used = set()
            with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as z:
                for n, t, a in outs:
                    fn = f'{a}.dxf'; k = 1
                    while fn in used: k += 1; fn = f'{a}_{k}.dxf'
                    used.add(fn); z.writestr(fn, t)
            buf.seek(0)
            return send_file(buf, as_attachment=True, download_name=f'{label}-dxf.zip', mimetype='application/zip')
        if kind == 'kml':
            if not res['utm']: raise ValueError('برای KML مختصات UTM نقاط لازم است (در جدول مختصات وارد کنید).')
            zone, datum = res['zone'], res['datum']
            conv = lambda ring: [sv.to_wgs84(e, n, zone, datum) for e, n in ring]
            fld = b.get('fields') or {}; nm = f'قطعه {label}' + (f' — {fld.get("applicant")}' if fld.get('applicant') else '')
            items = [{'name': nm + (' (کل)' if res['parts'] else ''), 'desc': f'مساحت: {sv.area(res["ring"]):.2f} مترمربع', 'ring': conv(res['utm']), 'points': bool(b.get('kml_points'))}]
            if b.get('include_parts', True):
                for i, p in enumerate(res['parts'], 1):
                    items.append({'name': f'{nm} — قسمت {i}', 'desc': f'مساحت: {sv.area(p["ring"]):.2f} مترمربع', 'ring': conv(p['utm']), 'points': bool(b.get('kml_points'))})
            return send_file(io.BytesIO(sv.kml_doc(nm, items).encode('utf-8')), as_attachment=True, download_name=f'{label}.kml', mimetype='application/vnd.google-earth.kml+xml')
        raise ValueError('نوع خروجی نامعتبر است.')
    except (ValueError, RuntimeError) as e:
        return jsonify(ok=False, msg=str(e)), 200

def doc_add(c, case_id, title, ext, raw, extra, uname=None):
    stored = uuid.uuid4().hex + ext
    with open(os.path.join(FILES, stored), 'wb') as f: f.write(raw)
    d = {'title': title, 'stored': stored, 'ext': ext, 'date': today_j()}; d.update(extra)
    cur = c.execute('INSERT INTO documents(parent,data) VALUES(?,?)', (int(case_id), json.dumps(d, ensure_ascii=False)))
    c.commit(); i = cur.lastrowid
    audit(c, 'create', 'documents', i, int(case_id), f'ذخیره‌ی «{title}» — {case_desc(c, int(case_id))}', **({'user': {}, 'uname': uname} if uname else {}))
    return i

@app.route('/api/survey/attach', methods=['POST'])
def survey_attach():
    """the person checked one sheet/part and says which plot it belongs to -> KML, DXF and the sheet image are saved in that plot's documents"""
    b = dict(request.json or {}); b['include_parts'] = True
    kinds = b.get('kinds') or ['kml', 'dxf', 'map']
    c = db(); st = settings(c)
    pr = c.execute('SELECT * FROM properties WHERE id=?', (int(b.get('target_property_id') or 0),)).fetchone()
    if not pr: c.close(); return jsonify(ok=False, msg='قطعه‌ی مقصد را انتخاب کنید.')
    tp, case_id = pr['id'], pr['parent']; lab = (row(pr).get('title') or '').strip() or f'ملک {tp}'
    try:
        res, data = sv_calc(b); pages, ctx = sv_pages(res, data, b, st)
        pg = min(int(b.get('page') or 0), len(pages) - 1); d = pages[pg][0]
    except ValueError as e:
        c.close(); return jsonify(ok=False, msg=str(e))
    ar = sv.area(d['ring']); a = sv.fmt_area(ar); made, errs = [], []
    if 'kml' in kinds:
        if not d.get('utm'): errs.append('KML ساخته نشد: مختصات UTM نقاط لازم است.')
        else:
            ring = [sv.to_wgs84(e, n, res['zone'], res['datum']) for e, n in d['utm']]
            nm = f'{lab} — {a} مترمربع'
            raw = sv.kml_doc(nm, [{'name': nm, 'desc': f'مساحت: {ar:.2f} مترمربع', 'ring': ring, 'points': bool(b.get('kml_points'))}]).encode('utf-8')
            title = f'KML مساحت {a} — {lab}'
            made.append({'kind': 'kml', 'title': title, 'id': doc_add(c, case_id, title, '.kml', raw, {'cat': 'kml', 'kind': 'bot', 'prop': str(tp)})})
    if 'dxf' in kinds:
        title = f'DXF {lab} — مساحت {a}'
        made.append({'kind': 'dxf', 'title': title, 'id': doc_add(c, case_id, title, '.dxf', sv.dxf_sheet(d, ctx, st.get('survey_font') or 'Tahoma').encode('utf-8'), {'kind': 'other', 'prop': str(tp)})})
    if 'map' in kinds:
        try:
            W, H = sv.PAPER[d.get('paper', 'A3')]
            png = html_to_png(sheets_html([(d, 'x')], ctx), W, H)
            title = f'نقشه کروکی {lab} — مساحت {a}'
            made.append({'kind': 'map', 'title': title, 'id': doc_add(c, case_id, title, '.png', png, {'cat': 'map', 'kind': 'bot', 'prop': str(tp)})})
        except RuntimeError as e: errs.append('تصویر نقشه ساخته نشد: ' + str(e))
    c.close(); schedule_backup()
    return jsonify(ok=bool(made), made=made, errs=errs, msg='' if made else ' '.join(errs))

# ---------------------------------------------------------------- engineering-council format sheet («کروکی مطابق نظام مهندسی»)
import nezam as nzm, aerial as aer, base64

def _pip(pt, poly):
    x, y = pt; ins = False; n = len(poly)
    for i in range(n):
        x1, y1 = poly[i]; x2, y2 = poly[(i + 1) % n]
        if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / ((y2 - y1) or 1e-12) + x1: ins = not ins
    return ins

@app.route('/api/nezam/dxf', methods=['POST'])
def nezam_dxf():
    f = request.files.get('file')
    if not f: return jsonify(ok=False, msg='فایل DXF را انتخاب کنید.')
    try:
        c = db(); st = settings(c); c.close()
        ents = sv.parse_dxf(dxf_from_upload(f.read(), st))
        cands = sv.find_boundaries(ents)
    except (ValueError, RuntimeError) as e:
        return jsonify(ok=False, msg=str(e))
    if not cands: return jsonify(ok=False, msg='در این DXF هیچ مرز بسته‌ای (پلی‌لاین بسته) پیدا نشد.')
    cands = cands[:12]
    whole = 0; cabin = None
    for i, cd in enumerate(cands[1:], 1):                       # the cabin: the biggest other ring that lies inside the whole plot
        cx = sum(p[0] for p in cd['pts']) / len(cd['pts']); cy = sum(p[1] for p in cd['pts']) / len(cd['pts'])
        if _pip((cx, cy), cands[0]['pts']): cabin = i; break
    return jsonify(ok=True, name=f.filename, whole=whole, cabin=cabin, cands=[{'idx': i, 'layer': cd['layer'], 'area': round(cd['area'], 2), 'n': len(cd['pts']),
                   'pts': [[round(p[0], 4), round(p[1], 4)] for p in cd['pts']], 'utm': bool(sv.looks_like_utm(cd['pts']))} for i, cd in enumerate(cands)])

@app.route('/api/nezam/aerial', methods=['POST'])
def nezam_aerial():
    b = request.json or {}; c = db(); st = settings(c); c.close()
    try:
        ring = [(float(x), float(y)) for x, y in (b.get('ring') or [])]
        if len(ring) < 3: return jsonify(ok=False, msg='مختصات UTM قطعه لازم است.')
        zone = int(b.get('zone') or st.get('survey_zone') or 39); datum = b.get('datum') or st.get('survey_datum') or 'WGS84'
        ll = []
        for e, n in ring:
            lat, lon = sv.to_wgs84(e, n, zone, datum); ll.append((lon, lat))
        r = aer.far_and_near(ll, (st.get('aerial_url') or '').strip() or None)
    except (RuntimeError, ValueError) as e:
        return jsonify(ok=False, msg=str(e))
    u = lambda bts: 'data:image/jpeg;base64,' + base64.b64encode(bts).decode()
    return jsonify(ok=True, far=u(r['far']), near=u(r['near']), attr=st.get('aerial_attr') or '', zoom_far=r['zoom_far'], zoom_near=r['zoom_near'])

def nezam_svg(b):
    c = db(); st = settings(c)
    d = dict(b); th = dict(d.get('theme') or {}); frag = ''
    d.setdefault('disclaimer', st.get('nezam_disclaimer') or nzm.DEFAULT_DISCLAIMER)
    if not (d.get('title') or '').strip(): d['title'] = st.get('nezam_title') or nzm.DEFAULT_TITLE
    if th.get('refmap_id'):
        rid, rd = _ref(c, th['refmap_id']); geom = ref_geom(rid, rd)
        wu = [(float(x), float(y)) for x, y in (d.get('whole_utm') or d.get('whole') or [])]
        if len(wu) >= 3:
            ctr = nzm.centroid(wu); bw, bh = nzm.theme_box()
            frag = rfm.themed_svg(geom, ctr, float(th.get('width_m') or 4000), bw, bh, {l['name']: l.get('label') or '' for l in rd.get('layers', [])})
    c.close()
    return nzm.build_sheet(d, frag)

@app.route('/api/nezam/render', methods=['POST'])
def nezam_render():
    try: svg, info = nezam_svg(request.json or {})
    except (ValueError, RuntimeError) as e: return jsonify(ok=False, msg=str(e))
    return jsonify(ok=True, svg=svg, areas=info['areas'])

@app.route('/api/nezam/pdf', methods=['POST'])
def nezam_pdf():
    try: svg, info = nezam_svg(request.json or {})
    except (ValueError, RuntimeError) as e: return jsonify(ok=False, msg=str(e))
    pw, ph = ('420mm', '297mm') if info['paper'] == 'A3' else ('297mm', '210mm')
    html = f'<html><head><meta charset="utf-8"><style>@page{{size:{pw} {ph};margin:0}}html,body{{margin:0;padding:0}}svg{{display:block}}</style></head><body>{svg}</body></html>'
    try: pdf = html_to_pdf(html)
    except RuntimeError as e: return jsonify(ok=False, msg=str(e))
    return send_file(io.BytesIO(pdf), mimetype='application/pdf', download_name='nezam-krooki.pdf')

# ---------------------------------------------------------------- reference (overlap-resolution) maps
import refmap as rfm
REF_GEOM = {}

def ref_geom(rid, d):
    p = os.path.join(FILES, os.path.basename(d.get('stored', '')))
    if not os.path.isfile(p): raise ValueError('فایل نقشه‌ی مادر پیدا نشد.')
    mt = os.path.getmtime(p)
    if rid not in REF_GEOM or REF_GEOM[rid][0] != mt:
        with open(p, 'rb') as f: REF_GEOM[rid] = (mt, rfm.load_geometry(f.read()))
    return REF_GEOM[rid][1]

def dxf_from_upload(raw, st):
    """a DWG upload is converted to DXF (ODA File Converter / LibreDWG when installed)"""
    if raw[:2] == b'AC' and raw[2:4] in (b'10', b'12', b'14', b'15', b'18', b'21', b'24', b'27', b'32'):
        return rfm.convert(raw, 'dwg', 'dxf', st.get('oda_path', ''))
    return raw

@app.route('/api/refmap/upload', methods=['POST'])
def refmap_upload():
    f = request.files.get('file')
    if not f: return jsonify(ok=False, msg='فایلی انتخاب نشده.')
    c = db(); st = settings(c)
    try:
        raw = dxf_from_upload(f.read(), st)
        geom = rfm.load_geometry(raw)
    except (ValueError, RuntimeError) as e:
        c.close(); return jsonify(ok=False, msg=str(e))
    stored = 'ref-' + uuid.uuid4().hex + '.dxf'
    with open(os.path.join(FILES, stored), 'wb') as fh: fh.write(raw)
    name = (request.form.get('name') or rfm.clean_name(f.filename)).strip()
    same = sum(1 for r in c.execute('SELECT data FROM refmaps') if (json.loads(r['data'] or '{}').get('name') or '').split(' (')[0] == name)
    if same: name = f'{name} ({same + 1})'
    cat = (request.form.get('category') or '').strip() or rfm.guess_category(os.path.splitext(os.path.basename(f.filename))[0]) or rfm.guess_category(name)
    d = {'name': name, 'category': cat, 'stored': stored, 'orig': f.filename, 'layers': [dict(x, label='') for x in rfm.layer_summary(geom)], 'bbox': list(geom['bbox']), 'added': today_j()}
    cur = c.execute('INSERT INTO refmaps(parent,data) VALUES(NULL,?)', (json.dumps(d, ensure_ascii=False),)); c.commit()
    audit(c, 'create', 'refmaps', cur.lastrowid, None, f'بارگذاری نقشه‌ی رفع تداخل «{name}»'); c.close(); schedule_backup()
    return jsonify(ok=True, id=cur.lastrowid, name=name, category=cat)

def _ring(b):
    try: r = [(float(x), float(y)) for x, y in (b.get('ring') or [])]
    except (TypeError, ValueError): r = []
    if len(r) < 3: raise ValueError('مختصات UTM قطعه لازم است (در نقشه‌برداری جدول مختصات را وارد کنید).')
    return r

def _ref(c, rid):
    r = c.execute('SELECT * FROM refmaps WHERE id=?', (int(rid or 0),)).fetchone()
    if not r: raise ValueError('نقشه‌ی رفع تداخل را انتخاب کنید.')
    return r['id'], json.loads(r['data'] or '{}')

def ref_sync_layers(c, rid, d, geom):
    """keep the stored layer list (names the person typed) in step with what the reader finds now (e.g. hatch colours added later)"""
    have = {l['name']: l for l in d.get('layers', [])}; fresh = []
    for x in rfm.layer_summary(geom):
        fresh.append(dict(x, label=(have.get(x['name']) or {}).get('label', '')))
    if [(l['name'], l.get('fills'), l.get('color')) for l in fresh] != [(l['name'], l.get('fills'), l.get('color')) for l in d.get('layers', [])]:
        d['layers'] = fresh
        c.execute('UPDATE refmaps SET data=? WHERE id=?', (json.dumps(d, ensure_ascii=False), rid)); c.commit()
    return d

@app.route('/api/oda/test', methods=['POST'])
def oda_test():
    b = request.json or {}; c = db(); st = settings(c); c.close()
    return jsonify(ok=True, **rfm.diagnose_converter((b.get('path') or st.get('oda_path') or '').strip()))

@app.route('/api/refmap/find', methods=['POST'])
def refmap_find():
    try: ring = _ring(request.json or {})
    except ValueError as e: return jsonify(ok=False, msg=str(e))
    x0, y0, x1, y1 = rfm._bbox(ring); c = db(); out = []
    for r in c.execute('SELECT * FROM refmaps'):
        d = json.loads(r['data'] or '{}'); bx0, by0, bx1, by1 = d.get('bbox', [0, 0, 0, 0])
        if not (x1 < bx0 or x0 > bx1 or y1 < by0 or y0 > by1): out.append({'id': r['id'], 'name': d.get('name', '')})
    c.close()
    return jsonify(ok=True, maps=out)

@app.route('/api/refmap/preview', methods=['POST'])
def refmap_preview():
    b = request.json or {}
    try:
        ring = _ring(b); c = db(); rid, d = _ref(c, b.get('id'))
        geom = ref_geom(rid, d); d = ref_sync_layers(c, rid, d, geom); c.close()
        labels = {l['name']: l.get('label') or '' for l in d.get('layers', [])}
        ov = rfm.overlap(ring, geom)
        for z in ov['zones']: z['label'] = labels.get(z['layer']) or z['layer']
        pv = rfm.preview_data(ring, geom, ov, labels)
        return jsonify(ok=True, svg=pv['svg'], layers=pv['layers'], diag=pv['diag'], plot_area=round(ov['plot_area'], 2), zones=ov['zones'], map_name=d.get('name', ''))
    except ValueError as e:
        return jsonify(ok=False, msg=str(e))

@app.route('/api/refmap/export', methods=['POST'])
def refmap_export():
    """a COPY of the mother map with the plot added (the stored mother file is never changed)"""
    b = request.json or {}; fmt = b.get('fmt', 'dxf')
    try:
        ring = _ring(b); c = db(); st = settings(c); rid, d = _ref(c, b.get('id')); c.close()
        with open(os.path.join(FILES, os.path.basename(d['stored'])), 'rb') as f: mother = f.read()
        nm = (b.get('label') or 'plot').strip(); ar = sv.fmt_area(sv.area(ring)); base = f"{d.get('name', 'map')}-{ar}"
        geom = ref_geom(rid, d); oda = st.get('oda_path', ''); note = ''
        if fmt == 'dxf-simple':
            out = rfm.simple_dxf(geom, ring, nm)
        else:
            out = rfm.append_plot(mother, ring, nm, extent=geom['bbox'])
            if rfm.find_converter(oda):                         # ODA re-reads the file like AutoCAD would: proof that our plot is really in it
                try:
                    chk = rfm.convert(out, 'dxf', 'dxf', oda)
                    if any(e['layer'] == 'PLOT_OVERLAY' for e in sv.parse_dxf(chk)): out = chk
                    else: out = rfm.simple_dxf(geom, ring, nm); note = 'کپی مستقیم فایل مادر در بازخوانی معتبر نبود؛ به‌جایش «DXF ساده» (همه‌ی خطوط + قطعه‌ی ما) ساخته شد.'
                except (RuntimeError, ValueError): pass
        ext = 'dxf'
        if fmt == 'dwg': out, ext = rfm.convert(out, 'dxf', 'dwg', oda), 'dwg'
        resp = send_file(io.BytesIO(out), as_attachment=True, download_name=f'{base}.{ext}', mimetype='application/octet-stream')
        if note: resp.headers['X-Note'] = urllib.parse.quote(note)
        return resp
    except (ValueError, RuntimeError) as e:
        return jsonify(ok=False, msg=str(e))

@app.route('/api/refmap/<int:rid>/file')
def refmap_file(rid):
    c = db(); r = c.execute('SELECT * FROM refmaps WHERE id=?', (rid,)).fetchone(); c.close()
    if not r: abort(404)
    d = json.loads(r['data'] or '{}')
    return send_file(os.path.join(FILES, os.path.basename(d['stored'])), as_attachment=True, download_name=(d.get('name') or 'map') + '.dxf')

# ---------------------------------------------------------------- vakalat (powers of attorney from «اسناد رسمی من»)
import vakalat as vkmod

def vk_clients(c):
    out = {}
    for r in c.execute('SELECT * FROM clients'):
        d = json.loads(r['data'] or '{}'); nid = re.sub(r'\D', '', vkmod.norm_fa(d.get('national_id', '')))
        if nid and not d.get('temp'): out.setdefault(nid, []).append((r['id'], d))
    return out

def vk_attach(c, rid, client_id, case_id=None, uname='ربات وکالتنامه'):
    """copy the PDF into the documents of the client's (latest) case; returns the link dict or None"""
    rr = c.execute('SELECT * FROM vakalat WHERE id=?', (rid,)).fetchone()
    if not rr: return None
    d = json.loads(rr['data'] or '{}')
    if not case_id:
        cs = c.execute('SELECT id FROM cases WHERE parent=? ORDER BY id DESC LIMIT 1', (client_id,)).fetchone()
        if not cs: return None
        case_id = cs['id']
    if any(x.get('case_id') == case_id for x in d.get('links', [])): return None
    src = os.path.join(FILES, d.get('stored', ''))
    if not os.path.isfile(src): return None
    title = 'وکالتنامه — ' + (d.get('names') or d.get('list_no', ''))
    did = doc_add(c, case_id, title, '.pdf', open(src, 'rb').read(), {'kind': 'other', 'vk': rid}, uname=uname)
    cl = get_row(c, 'clients', client_id) or {}
    link = {'client_id': client_id, 'case_id': case_id, 'doc_id': did, 'name': (cl.get('first', '') + ' ' + cl.get('last', '')).strip()}
    rr = c.execute('SELECT * FROM vakalat WHERE id=?', (rid,)).fetchone(); d = json.loads(rr['data'] or '{}')
    d.setdefault('links', []).append(link); d['status'] = 'attached'
    c.execute('UPDATE vakalat SET data=? WHERE id=?', (json.dumps(d, ensure_ascii=False), rid)); c.commit()
    return link

def vk_try_match(c, rid):
    """auto-match one record with our clients: national code first, the name must be similar too. Returns the status."""
    rr = c.execute('SELECT * FROM vakalat WHERE id=?', (rid,)).fetchone()
    d = json.loads(rr['data'] or '{}'); idx = vk_clients(c); status = d.get('status', 'box'); review = False
    for p in d.get('principals', []):
        for cid, cd in idx.get(re.sub(r'\D', '', p.get('national_id', '')), []):
            if vkmod.similar(p.get('name', ''), (cd.get('first', '') + ' ' + cd.get('last', ''))) >= 0.7:
                if vk_attach(c, rid, cid): status = 'attached'
                else: status = d.get('status', 'box') if status != 'attached' else status
            else: review = True
    rr = c.execute('SELECT * FROM vakalat WHERE id=?', (rid,)).fetchone(); d = json.loads(rr['data'] or '{}')
    if d.get('status') != 'attached': d['status'] = 'review' if review else 'box'
    c.execute('UPDATE vakalat SET data=? WHERE id=?', (json.dumps(d, ensure_ascii=False), rid)); c.commit()
    return d['status']

def save_vk_record(profile, rec):
    """called by the robot for every PDF it downloaded: save the file, the names, and (default profile only) attach to matching clients"""
    c = db(); info = rec.get('info'); raw = rec['pdf']
    stored = uuid.uuid4().hex + '.pdf'
    with open(os.path.join(FILES, stored), 'wb') as f: f.write(raw)
    names = vkmod.title_of(info['principals']) if info else 'نامشخص (نیاز به بررسی)'
    d = {'profile': profile, 'list_no': rec['list_no'], 'type': rec.get('type', ''), 'date': rec.get('date', ''), 'stored': stored, 'names': names,
         'doc_id': (info or {}).get('doc_id', ''), 'principals': (info or {}).get('principals', []), 'agents': (info or {}).get('agents', []),
         'found': today_j(), 'status': 'box' if info else 'unreadable', 'err': rec.get('err', ''), 'links': []}
    cur = c.execute('INSERT INTO vakalat(parent,data) VALUES(NULL,?)', (json.dumps(d, ensure_ascii=False),)); c.commit(); rid = cur.lastrowid
    audit(c, 'create', 'vakalat', rid, None, f'دریافت وکالتنامه «{names}» ({profile})', user={}, uname='ربات وکالتنامه')
    if info and profile == 'default': vk_try_match(c, rid)
    c.close(); schedule_backup()

bot.on_vk = save_vk_record

@app.route('/api/bot/vk', methods=['POST'])
def bot_vk():
    b = request.json or {}
    c = db(); st = settings(c); botmod.PREFER = st.get('browser', 'chrome')
    url = (st.get('url_vk') or '').strip()
    if not url: c.close(); return jsonify(ok=False, msg='آدرس سامانه‌ی وکالتنامه را در تنظیمات وارد کنید.')
    profile = 'colleague' if b.get('profile') == 'colleague' else 'default'
    start = b.get('start', 'login')
    if start not in botmod.VK_PHASES: c.close(); return jsonify(ok=False, msg='مرحله‌ی شروع نامعتبر است.')
    seen = [d.get('list_no') for d in (json.loads(r['data'] or '{}') for r in c.execute('SELECT data FROM vakalat')) if d.get('profile', 'default') == profile and d.get('list_no')]
    audit(c, 'bot', 'vakalat', None, None, f'ربات وکالتنامه‌ها ({st.get("vk_name_" + profile) or profile}) — شروع از «{botmod.VK_PHASE_FA.get(start, start)}»'); c.close()
    return jsonify(bot.start_vk({'url': url, 'start': start, 'profile': profile, 'type_text': (st.get('vk_type') or 'وکالتنامه').strip(), 'seen': seen}))

@app.route('/api/vakalat/file/<int:rid>')
def vk_file(rid):
    c = db(); r = c.execute('SELECT * FROM vakalat WHERE id=?', (rid,)).fetchone(); c.close()
    if not r: abort(404)
    d = json.loads(r['data'] or '{}'); p = os.path.join(FILES, os.path.basename(d.get('stored', '')))
    if not os.path.isfile(p): abort(404)
    return send_file(p, as_attachment=request.args.get('dl') == '1', download_name=(d.get('names') or d.get('list_no') or 'vakalat') + '.pdf', mimetype='application/pdf')

@app.route('/api/vakalat/attach', methods=['POST'])
def vk_attach_api():
    b = request.json or {}
    c = db(); rid = int(b.get('id') or 0); cl = int(b.get('client_id') or 0)
    cs = int(b.get('case_id') or 0) or None
    if not c.execute('SELECT 1 FROM clients WHERE id=?', (cl,)).fetchone(): c.close(); return jsonify(ok=False, msg='مشتری را انتخاب کنید.')
    u = cur_user()
    link = vk_attach(c, rid, cl, cs, uname=((u or {}).get('first', '') + ' ' + (u or {}).get('last', '')).strip() or 'کاربر')
    c.close()
    return jsonify(ok=bool(link), link=link, msg='' if link else 'ضمیمه نشد (پرونده‌ای برای این مشتری نیست، یا قبلاً ضمیمه شده).')

@app.route('/api/vakalat/rematch', methods=['POST'])
def vk_rematch():
    c = db(); n = 0
    for r in c.execute('SELECT * FROM vakalat').fetchall():
        d = json.loads(r['data'] or '{}')
        if d.get('profile', 'default') == 'default' and d.get('status') in ('box', 'review') and d.get('principals'):
            if vk_try_match(c, r['id']) == 'attached': n += 1
    c.close()
    return jsonify(ok=True, attached=n)

# ---------------------------------------------------------------- answered natural-resources inquiries («نرم‌افزار منابع طبیعی»: answers -> match by area -> the plot's documents)
import nrinq

def ni_candidates(c, d, tol):
    """properties of real (non-temporary) customers whose area equals an area found in the answer; the plate number breaks a tie.
    Returns (exact, by_area): exact = the one property to attach to (or None)"""
    areas = d.get('areas') or []; plates = set(d.get('plates') or [])
    cands = []
    for pr in c.execute('SELECT * FROM properties').fetchall():
        p = json.loads(pr['data'] or '{}')
        cs = get_row(c, 'cases', pr['parent'])
        if not cs or cs.get('temp'): continue
        cl = get_row(c, 'clients', cs['parent'])
        if not cl or cl.get('temp'): continue
        pa = nrinq.to_float(toen(p.get('area') or ''))
        if pa is None or not any(nrinq.same_area(pa, a, tol) for a in areas): continue
        pl = {x.lstrip('0') for x in (toen(p.get('main_plate') or ''), toen(p.get('sub_plate') or '')) if x and x.strip()}
        cands.append({'prop_id': pr['id'], 'case_id': pr['parent'], 'client_id': cl['id'], 'plate_hit': bool(pl & plates),
                      'name': (cl.get('first', '') + ' ' + cl.get('last', '')).strip(), 'title': p.get('title', ''), 'area': pa})
    if len(cands) == 1: return cands[0], cands
    hit = [x for x in cands if x['plate_hit']]
    if len(hit) == 1: return hit[0], cands
    return None, cands

def ni_attach(c, rid, prop_id, uname='ربات منابع طبیعی'):
    """copy the answer PDF into the documents of the property's case; returns the link dict or None"""
    rr = c.execute('SELECT * FROM nrans WHERE id=?', (rid,)).fetchone(); pr = c.execute('SELECT * FROM properties WHERE id=?', (int(prop_id),)).fetchone()
    if not rr or not pr: return None
    d = json.loads(rr['data'] or '{}'); p = json.loads(pr['data'] or '{}'); case_id = pr['parent']
    if any(x.get('prop_id') == pr['id'] for x in d.get('links', [])): return None
    src = os.path.join(FILES, d.get('stored', ''))
    if not os.path.isfile(src): return None
    title = 'پاسخ استعلام منابع طبیعی — ' + (p.get('title') or 'ملک')
    did = doc_add(c, case_id, title, '.pdf', open(src, 'rb').read(), {'kind': 'other', 'prop': str(pr['id']), 'ni': rid}, uname=uname)
    cs = get_row(c, 'cases', case_id) or {}; cl = get_row(c, 'clients', cs.get('parent')) or {}
    link = {'prop_id': pr['id'], 'case_id': case_id, 'doc_id': did, 'name': (cl.get('first', '') + ' ' + cl.get('last', '')).strip()}
    d.setdefault('links', []).append(link); d['status'] = 'attached'; d['label'] = d.get('label') or title
    c.execute('UPDATE nrans SET data=? WHERE id=?', (json.dumps(d, ensure_ascii=False), rid)); c.commit()
    return link

def ni_try_match(c, rid):
    """auto-match one answer with our plots. attached = exactly one plot fits; review = several fit; box = none fits (stays in the box)"""
    rr = c.execute('SELECT * FROM nrans WHERE id=?', (rid,)).fetchone()
    d = json.loads(rr['data'] or '{}')
    if d.get('status') == 'attached' or not d.get('areas'): return d.get('status', 'box')
    best, cands = ni_candidates(c, d, float(settings(c).get('ni_tol') or 0.5))
    if best and ni_attach(c, rid, best['prop_id']): return 'attached'
    rr = c.execute('SELECT * FROM nrans WHERE id=?', (rid,)).fetchone(); d = json.loads(rr['data'] or '{}')
    d['status'] = 'review' if cands else 'box'; d['cands'] = cands
    c.execute('UPDATE nrans SET data=? WHERE id=?', (json.dumps(d, ensure_ascii=False), rid)); c.commit()
    return d['status']

def save_ni_record(rec):
    """called by the robot for every answer PDF it downloaded: save the file, read the areas, try to match"""
    c = db(); raw = rec['pdf']; stored = uuid.uuid4().hex + '.pdf'
    with open(os.path.join(FILES, stored), 'wb') as f: f.write(raw)
    info = nrinq.analyze(nrinq.pdf_text(raw), rec.get('cells') or [], rec.get('heads') or [])
    label = ' — '.join(x for x in (rec.get('cells') or []) if x)[:120] or 'پاسخ استعلام'
    d = {'key': rec['key'], 'cells': rec.get('cells') or [], 'heads': rec.get('heads') or [], 'stored': stored, 'label': label, 'found': today_j(),
         'areas': info['areas'], 'plates': info['plates'], 'runs': info['runs'], 'status': 'box', 'links': [], 'cands': [],
         'note': '' if info['areas'] else 'مساحتی در متن پاسخ پیدا نشد (شاید PDF اسکن است): دستی بررسی شود.'}
    cur = c.execute('INSERT INTO nrans(parent,data) VALUES(NULL,?)', (json.dumps(d, ensure_ascii=False),)); c.commit(); rid = cur.lastrowid
    audit(c, 'create', 'nrans', rid, None, f'دریافت پاسخ استعلام منابع طبیعی «{label}»', user={}, uname='ربات منابع طبیعی')
    ni_try_match(c, rid)
    c.close(); schedule_backup()

bot.on_ni = save_ni_record

@app.route('/api/bot/ni', methods=['POST'])
def bot_ni():
    b = request.json or {}
    c = db(); st = settings(c); botmod.PREFER = st.get('browser', 'chrome')
    url = (st.get('url_nr') or '').strip()
    if not url: c.close(); return jsonify(ok=False, msg='آدرس سامانه‌ی استعلام منابع طبیعی را در تنظیمات وارد کنید.')
    start = b.get('start', 'login')
    if start not in botmod.NI_PHASES: c.close(); return jsonify(ok=False, msg='مرحله‌ی شروع نامعتبر است.')
    seen = [json.loads(r['data'] or '{}').get('key') for r in c.execute('SELECT data FROM nrans')]
    audit(c, 'bot', 'nrans', None, None, f'ربات دریافت پاسخ استعلام‌های منابع طبیعی — شروع از «{botmod.NI_PHASE_FA.get(start, start)}»'); c.close()
    return jsonify(bot.start_ni({'url': url, 'start': start, 'seen': [x for x in seen if x], 'nav_text': (st.get('ni_nav') or '').strip()}))

@app.route('/api/nrans/file/<int:rid>')
def ni_file(rid):
    c = db(); r = c.execute('SELECT * FROM nrans WHERE id=?', (rid,)).fetchone(); c.close()
    if not r: abort(404)
    d = json.loads(r['data'] or '{}'); p = os.path.join(FILES, os.path.basename(d.get('stored', '')))
    if not os.path.isfile(p): abort(404)
    return send_file(p, as_attachment=request.args.get('dl') == '1', download_name='nr-answer-%d.pdf' % rid, mimetype='application/pdf')

@app.route('/api/nrans/match', methods=['POST'])
def ni_match():
    """the «تطبیق» button: try again every answer that is still in the box / waiting for review (e.g. after adding a customer)"""
    c = db(); n = 0; left = 0
    for r in c.execute('SELECT id,data FROM nrans').fetchall():
        d = json.loads(r['data'] or '{}')
        if d.get('status') in ('box', 'review') and d.get('areas'):
            if ni_try_match(c, r['id']) == 'attached': n += 1
            else: left += 1
    c.close()
    if n: schedule_backup()
    return jsonify(ok=True, attached=n, left=left)

@app.route('/api/nrans/attach', methods=['POST'])
def ni_attach_api():
    b = request.json or {}; c = db()
    u = cur_user()
    link = ni_attach(c, int(b.get('id') or 0), int(b.get('property_id') or 0), uname=((u or {}).get('first', '') + ' ' + (u or {}).get('last', '')).strip() or 'کاربر')
    c.close()
    if link: schedule_backup()
    return jsonify(ok=bool(link), link=link, msg='' if link else 'ضمیمه نشد (قطعه پیدا نشد یا قبلاً ضمیمه شده).')

# ---------------------------------------------------------------- identity inquiry (configurable API; manual entry always stays possible)
def _inq_sub(tpl, vals):
    for k, v in vals.items(): tpl = tpl.replace('{' + k + '}', json.dumps(str(v), ensure_ascii=False)[1:-1])
    return tpl

def _dig(o, path):
    for k in [x for x in path.split('.') if x]:
        if isinstance(o, list):
            try: o = o[int(k)]
            except (ValueError, IndexError): return None
        elif isinstance(o, dict): o = o.get(k)
        else: return None
    return o

_INQ_KEYS = {'first': ('firstname', 'first', 'name', 'givenname', 'fname'), 'last': ('lastname', 'family', 'familyname', 'surname', 'lname'),
             'father': ('fathername', 'father', 'fathersname'), 'national_id': ('nationalcode', 'nationalid', 'codemeli', 'nationalno', 'idcode'),
             'birth_date': ('birthdate', 'birthday', 'dateofbirth', 'birth', 'tavallod')}

def _fa(s):
    """Arabic letters -> Persian, digits -> Latin, no stray spaces"""
    return re.sub(r'\s+', ' ', toen(str(s or '').replace('ي', 'ی').replace('ك', 'ک').replace('ى', 'ی').replace('\u200c', '\u200c'))).strip()

def _inq_person(data):
    """pull name / father / national code / birth date / alive out of whatever JSON the service answers with"""
    flat = {}
    def walk(o):
        if isinstance(o, dict):
            for k, v in o.items():
                if isinstance(v, (dict, list)): walk(v)
                else: flat.setdefault(re.sub(r'[^a-z]', '', str(k).lower()), v)
        elif isinstance(o, list):
            for x in o: walk(x)
    walk(data)
    p = {}
    for field, keys in _INQ_KEYS.items():
        for k in keys:
            if k in flat and str(flat[k]).strip(): p[field] = _fa(flat[k]); break
    for k in ('alive', 'isalive'):
        if k in flat and isinstance(flat[k], (bool, int)): p['alive'] = bool(flat[k]); break
    if 'isdead' in flat and isinstance(flat['isdead'], (bool, int)): p['alive'] = not bool(flat['isdead'])
    if 'gender' in flat: p['gender'] = {1: 'مرد', 0: 'زن', '1': 'مرد', '0': 'زن'}.get(flat['gender'], '')
    return p

@app.route('/api/inquiry', methods=['POST'])
def identity_inquiry():
    import urllib.request, urllib.error, urllib.parse
    b = request.json or {}
    c = db(); st = settings(c); c.close()
    url = (st.get('inq_url') or '').strip()
    if not url: return jsonify(ok=False, msg='آدرس API استعلام در تنظیمات وارد نشده؛ مشخصات را دستی وارد کنید.')
    bd = (b.get('birth_date') or '')
    vals = {'first_name': (b.get('first') or '').strip(), 'last_name': (b.get('last') or '').strip(), 'father_name': (b.get('father') or '').strip(),
            'national_id': toen(b.get('national_id') or '').strip(), 'birth_date': toen(bd).strip(), 'birth_date_compact': re.sub(r'\D', '', toen(bd))}
    vals['full_name'] = (vals['first_name'] + ' ' + vals['last_name']).strip()
    if not vals['national_id']: return jsonify(ok=False, msg='کد ملی را وارد کنید.')
    try:
        hd = json.loads(st.get('inq_headers') or '{}') if (st.get('inq_headers') or '').strip() else {}
        if not isinstance(hd, dict): raise ValueError
    except ValueError: return jsonify(ok=False, msg='متن «هدرها» در تنظیمات استعلام JSON معتبر نیست.')
    tpl = (st.get('inq_body') or '').strip() or '{"first_name":"{first_name}","last_name":"{last_name}","father_name":"{father_name}","national_id":"{national_id}","birth_date":"{birth_date}"}'
    method = (st.get('inq_method') or 'POST').upper()
    try:
        body = _inq_sub(tpl, vals)
        if method == 'GET':
            q = urllib.parse.urlencode(json.loads(body)) if body.strip().startswith('{') else body
            req = urllib.request.Request(url + ('&' if '?' in url else '?') + q, headers=hd, method='GET')
        else:
            hd.setdefault('Content-Type', 'application/json')
            req = urllib.request.Request(url, data=body.encode('utf-8'), headers=hd, method=method)
        try:
            with urllib.request.urlopen(req, timeout=25) as r: code, raw = r.status, r.read().decode('utf-8', 'replace')
        except urllib.error.HTTPError as e:
            return jsonify(ok=False, msg='سرویس استعلام خطا داد (%s). مشخصات را دستی وارد کنید.' % e.code, raw=e.read().decode('utf-8', 'replace')[:1500])
    except (urllib.error.URLError, OSError, ValueError) as e:
        return jsonify(ok=False, msg='اتصال به سرویس استعلام برقرار نشد (%s). مشخصات را دستی وارد کنید.' % str(e)[:80])
    matched, data = None, None
    try:
        data = json.loads(raw)
        path = (st.get('inq_ok_path') or '').strip()
        if path:
            v = _dig(data, path); matched = (None if v is None else (False if str(v).strip().lower() in ('false', '0', 'no', '') else True))
    except ValueError: pass
    person = _inq_person(data) if data is not None else {}
    success = data.get('success') if isinstance(data, dict) else None
    status = 'dead' if person.get('alive') is False else ('bad' if success is False else ('ok' if (person.get('first') or person.get('last')) and success is not False else 'unknown'))
    return jsonify(ok=True, status=code, matched=matched, person=person, verdict=status, raw=(json.dumps(data, ensure_ascii=False, indent=1) if data is not None else raw)[:2500])

# ---------------------------------------------------------------- Tapin (postal shipments)
def tapin_headers(st):
    t = (st.get('tapin_token') or '').strip()
    return {'Authorization': t if t.lower().startswith('jwt ') else 'jwt ' + t, 'Content-Type': 'application/json', 'Accept': 'application/json'}

def tapin_url(st, key):
    p = st.get(key) or ''
    return p if p.startswith('http') else (st['tapin_base'].rstrip('/') + '/' + p.lstrip('/'))

def tapin_post(st, key, body, need_shop=True):
    if not st.get('tapin_token') or (need_shop and not st.get('tapin_shop_id')):
        return {'ok': False, 'msg': 'توکن و شناسه فروشگاه تاپین را در تنظیمات وارد کنید.'}
    req = urllib.request.Request(tapin_url(st, key), data=json.dumps(body, ensure_ascii=False).encode('utf-8'), headers=tapin_headers(st), method='POST')
    try:
        with urllib.request.urlopen(req, timeout=40) as r:
            txt = r.read().decode('utf-8', 'replace'); status = r.status
    except urllib.error.HTTPError as e:
        txt = e.read().decode('utf-8', 'replace'); status = e.code
    except Exception as e:
        return {'ok': False, 'msg': 'اتصال به تاپین برقرار نشد: ' + str(e)[:120]}
    try: j = json.loads(txt)
    except ValueError: j = None
    return {'ok': 200 <= status < 300, 'status': status, 'json': j, 'raw': txt[:1500]}

def find_key(o, keys):
    if isinstance(o, dict):
        for k in keys:
            if k in o and o[k] not in (None, '', []): return o[k]
        for v in o.values():
            r = find_key(v, keys)
            if r not in (None, ''): return r
    elif isinstance(o, list):
        for v in o:
            r = find_key(v, keys)
            if r not in (None, ''): return r
    return None

_TP_MAP = str.maketrans({'—': '-', '–': '-', 'ـ': '', '،': ',', '؛': ';', '\u200c': ' ', '\u200f': '', '\u200e': '', '«': '', '»': '', '"': "'", '؟': '', '?': '', '*': '', '[': '(', ']': ')', '{': '(', '}': ')', '|': '-', '<': '', '>': '', '~': '-', '^': '', '`': "'"})

def tapin_clean(t):
    """Tapin accepts only Persian/English letters and digits and  . _ ( ) ' \\ / : ; , ! @ # $ % & + = -  in free-text fields"""
    t = str(t or '').translate(_TP_MAP)
    t = re.sub(r"[^A-Za-z0-9\u0621-\u063A\u0641-\u064A\u067E\u0686\u0698\u06A9\u06AF\u06CC\u06F0-\u06F9\u0660-\u0669 ._()'\\\\/:;,!@#$%&+=-]", '', t)
    return re.sub(r'\s+', ' ', t).strip()

def tapin_payload(st, b):
    rc = b.get('receiver') or {}
    w = int(float(b.get('weight') or st.get('tapin_weight') or 100))
    prod = {'count': 1, 'discount': 0, 'price': int(float(b.get('price') or 0)), 'title': tapin_clean(b.get('title') or 'مدارک ثبتی')[:100], 'weight': w, 'product_id': None}
    body = {'shop_id': st['tapin_shop_id'], 'register_type': int(b.get('register_type', st.get('tapin_register_type', 1))),
            'address': tapin_clean(rc.get('address', '')), 'city_code': str(rc.get('city_code', '')), 'province_code': str(rc.get('province_code', '')),
            'description': tapin_clean(b.get('description')) or None, 'email': None, 'employee_code': '-1',
            'first_name': tapin_clean(rc.get('first_name', '')), 'last_name': tapin_clean(rc.get('last_name', '')), 'mobile': toen(rc.get('mobile', '')), 'phone': toen(rc.get('phone', '')) or None,
            'postal_code': toen(rc.get('postal_code', '')), 'pay_type': str(b.get('pay_type', st.get('tapin_pay_type', 1))), 'order_type': int(b.get('order_type', st.get('tapin_order_type', 1))),
            'package_weight': w, 'manual_id': str(b.get('manual_id') or uuid.uuid4().hex[:12]), 'content_type': int(b.get('content_type', st.get('tapin_content_type', 1))), 'products': [prod]}
    bid = b.get('box_id')
    if bid in (None, ''):
        bx = st.get('tapin_boxes') or []
        bid = bx[0].get('id') if bx else None          # no box chosen: first box from the settings
    if bid not in (None, ''): body['box_id'] = int(bid)
    if st.get('tapin_presenter'): body['presenter_code'] = int(toen(st['tapin_presenter'])) if toen(st['tapin_presenter']).isdigit() else st['tapin_presenter']
    return body

def tapin_check(body):
    miss = [k for k in ('first_name', 'last_name', 'mobile', 'address', 'postal_code', 'city_code', 'province_code') if not str(body.get(k) or '').strip()]
    if miss: return 'این موارد گیرنده خالی است: ' + '، '.join(miss)
    if not body.get('box_id'): return 'پاکت (box_id) انتخاب نشده. در تنظیمات تاپین، بخش «انواع پاکت»، هر خط را به شکل «A4 = 3» بنویسید (عدد = شناسه‌ی پاکت در پنل تاپین) و موقع ارسال پاکت را انتخاب کنید.'
    return None

def _fa(t):
    return re.sub(r'[\s\u200c]+', '', str(t or '').translate(str.maketrans({'ي': 'ی', 'ك': 'ک'})))

@app.route('/api/tapin/lookup', methods=['POST'])
def tapin_lookup():
    """find Tapin's own province / city codes by name (the codes are not the postal or national ones)"""
    b = request.json or {}; c = db(); st = settings(c); c.close()
    kind = 'tapin_ep_states' if b.get('kind') == 'states' else 'tapin_ep_cities'
    q = _fa(b.get('q'))
    out, raw = [], ''
    for page in range(1, 13):
        body = {'count': 100, 'page': page}
        if kind == 'tapin_ep_cities':
            if not str(b.get('state_code') or '').strip().isdigit(): return jsonify(ok=False, msg='اول کد استان را وارد کنید (یا با «یافتن کد استان» پیدا کنید).')
            body['state_code'] = int(b['state_code'])
        r = tapin_post(st, kind, body, need_shop=False)
        if not r.get('ok') and not r.get('json'): return jsonify(ok=False, msg=r.get('msg') or 'پاسخی از تاپین نیامد.', raw=r.get('raw', ''))
        j = r.get('json') or {}; raw = r.get('raw', '')
        ent = (j.get('entries') or {}) if isinstance(j, dict) else {}
        lst = ent.get('list') if isinstance(ent, dict) else None
        if not isinstance(lst, list):
            return jsonify(ok=False, msg='پاسخ تاپین فهرست نداشت: ' + str((j.get('returns') or {}).get('message', ''))[:150], raw=raw)
        out += [{'code': x.get('code'), 'title': x.get('title')} for x in lst if isinstance(x, dict)]
        tot = ent.get('total_count') or 0
        if not lst or len(out) >= tot: break
    res = [x for x in out if not q or q in _fa(x['title'])]
    return jsonify(ok=True, items=res[:40], total=len(out))

@app.route('/api/tapin/test', methods=['POST'])
def tapin_test():
    if not role_ok(): return forbid()
    c = db(); st = settings(c); c.close()
    r = tapin_post(st, 'tapin_ep_credit', {'shop_id': st.get('tapin_shop_id', '')})
    return jsonify(r)

@app.route('/api/tapin/price', methods=['POST'])
def tapin_price():
    b = request.json or {}; c = db(); st = settings(c); c.close()
    body = tapin_payload(st, b); err = tapin_check(body)
    if err: return jsonify(ok=False, msg=err)
    r = tapin_post(st, 'tapin_ep_price', body)
    if r.get('json') is not None: r['price'] = find_key(r['json'], ['price', 'total_price', 'post_price', 'total', 'cost', 'amount'])
    return jsonify(r)

@app.route('/api/tapin/register', methods=['POST'])
def tapin_register():
    b = request.json or {}; c = db(); st = settings(c); c.close()
    body = tapin_payload(st, b); err = tapin_check(body)
    if err: return jsonify(ok=False, msg=err)
    r = tapin_post(st, 'tapin_ep_register', body)
    if r.get('json') is not None:
        r['barcode'] = find_key(r['json'], ['barcode', 'post_barcode', 'tracking_code', 'tracking', 'bar_code', 'barcode_number', 'post_tracking_code'])
        r['order_id'] = find_key(r['json'], ['order_id', 'id'])
        j = r['json']
        if isinstance(j, dict) and j.get('returns', {}).get('status') is False: r['ok'] = False
    r['manual_id'] = body['manual_id']
    return jsonify(r)

# ---- Tapin bulk-import Excel: one row per piece, receiver + sender filled in, ready to upload in the Tapin panel
XL_DIR = os.path.join(DATA, 'exports')

def _xl_code(v):
    v = toen(v).strip()
    return int(v) if v.isdigit() else v

@app.route('/api/tapin/excel', methods=['POST'])
def tapin_excel():
    try:
        from openpyxl import load_workbook
    except ImportError:
        return jsonify(ok=False, msg='بسته‌ی openpyxl نصب نیست. یک‌بار start.bat را (با اینترنت) اجرا کنید.')
    tpl = os.path.join(BASE, 'tapin_template.xlsx')
    if not os.path.isfile(tpl):
        return jsonify(ok=False, msg='فایل tapin_template.xlsx کنار app.py پیدا نشد.')
    b = request.json or {}
    items = b.get('items') or []
    rc = b.get('receiver') or {}; sd = b.get('sender') or {}
    if not items: return jsonify(ok=False, msg='هیچ قطعه‌ای تیک نخورده است.')
    L = {'first_name': 'نام', 'last_name': 'نام خانوادگی', 'mobile': 'موبایل', 'postal_code': 'کدپستی', 'address': 'آدرس',
         'province_code': 'کد استان', 'city_code': 'کد شهر'}
    miss = [L[k] for k in ('first_name', 'last_name', 'mobile', 'postal_code', 'address', 'province_code', 'city_code') if not str(rc.get(k) or '').strip()]
    if miss: return jsonify(ok=False, msg='این موارد گیرنده خالی است: ' + '، '.join(miss))
    miss = [L[k] for k in ('first_name', 'last_name', 'mobile', 'postal_code', 'address') if not str(sd.get(k) or '').strip()]
    if miss: return jsonify(ok=False, msg='این موارد فرستنده خالی است: ' + '، '.join(miss))
    w = int(float(b.get('weight') or 100))
    wb = load_workbook(tpl)
    ws = wb.worksheets[0]
    hdr = {str(ws.cell(1, c).value or '').strip(): c for c in range(1, ws.max_column + 1)}
    def put(r, title, val, text=False):
        c = hdr.get(title)
        if not c or val in (None, ''): return
        cell = ws.cell(r, c); cell.value = val
        if text: cell.number_format = '@'
    for r in range(2, ws.max_row + 1):                        # make sure the sample rows are gone
        for c in range(1, ws.max_column + 1): ws.cell(r, c).value = None
    row = 2
    for it in items:
        put(row, 'کد سفارش', int(it.get('property_id') or row - 1))
        put(row, 'نام', tapin_clean(rc.get('first_name')))
        put(row, 'نام خانوادگی', tapin_clean(rc.get('last_name')))
        put(row, 'شماره موبایل', toen(rc.get('mobile')), True)
        put(row, 'شماره ثابت', toen(rc.get('phone')), True)
        put(row, 'استان گیرنده', _xl_code(rc.get('province_code')))
        put(row, 'شهرستان گیرنده', _xl_code(rc.get('city_code')))
        put(row, 'کد پستی گیرنده', toen(rc.get('postal_code')), True)
        put(row, 'آدرس گیرنده', tapin_clean(rc.get('address')))
        put(row, 'توضیحات/پیام خریدار', tapin_clean(it.get('description') or b.get('description')))
        put(row, 'نوع ارسال', 3)                                   # always «ویژه» (3)
        put(row, 'نوع پرداخت', int(b.get('pay_type', 1)))
        put(row, 'وزن بسته بندی', w)
        put(row, 'نام محصول', tapin_clean(it.get('title') or 'مدارک ثبتی')[:100])
        put(row, 'وزن محصول(گرم)', w)
        put(row, 'مبلغ محصول(ریال)', int(float(b.get('price') or 0)))
        put(row, 'تخفیف محصول(گرم)', 0)
        put(row, 'تعداد محصول(گرم)', 1)
        put(row, 'نوع محتوا', int(b.get('content_type', 1)))
        put(row, 'باکس', int(b.get('box_id') or 12))
        put(row, 'نوع بسته بندی', int(b.get('pack_type', 1)))
        put(row, 'نام ارسال کننده', tapin_clean(sd.get('first_name')))
        put(row, 'نام خانوادگی ارسال کننده', tapin_clean(sd.get('last_name')))
        put(row, 'شماره موبایل ارسال کننده', toen(sd.get('mobile')), True)
        put(row, 'کد پستی ارسال کننده', toen(sd.get('postal_code')), True)
        put(row, 'ادرس ارسال کننده', tapin_clean(sd.get('address')))
        put(row, 'توضیحات ارسال کننده', tapin_clean(sd.get('description')))
        put(row, 'NonStandardPackage', 0)
        row += 1
    if ws.max_row >= row: ws.delete_rows(row, ws.max_row - row + 1)   # drop the empty rows left under the last piece
    os.makedirs(XL_DIR, exist_ok=True)
    fn = 'tapin-%s-%s.xlsx' % (b.get('case_id') or 'x', dt.datetime.now().strftime('%Y%m%d-%H%M%S'))
    wb.save(os.path.join(XL_DIR, fn))
    return jsonify(ok=True, file=fn, count=len(items), url='/api/tapin/excel/' + fn)

@app.route('/api/tapin/excel/<fn>')
def tapin_excel_get(fn):
    fn = os.path.basename(fn)
    p = os.path.join(XL_DIR, fn)
    if not fn.startswith('tapin-') or not os.path.isfile(p): abort(404)
    return send_file(p, as_attachment=True, download_name=fn, mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')

@app.route('/api/version')
def api_version():
    return jsonify(version=VERSION)

@app.route('/api/shutdown', methods=['POST'])
def api_shutdown():
    if request.headers.get('X-Key') != hashlib.sha256(app.secret_key.encode()).hexdigest(): return jsonify(ok=False), 403
    threading.Timer(0.6, lambda: os._exit(0)).start()
    return jsonify(ok=True)

@app.after_request
def no_cache(resp):
    if request.path == '/' or request.path.startswith('/static/'): resp.headers['Cache-Control'] = 'no-store'
    return resp

def running_version():
    try:
        with urllib.request.urlopen('http://127.0.0.1:5050/api/version', timeout=2) as r: return json.loads(r.read())['version']
    except Exception: return 0

def notify(msg):
    try:
        import ctypes; ctypes.windll.user32.MessageBoxW(0, msg, 'SilverMap', 0x40 | 0x10000)
    except Exception: print(msg)

def port_busy(p=5050):
    s = socket.socket(); s.settimeout(0.5)
    try: return s.connect_ex(('127.0.0.1', p)) == 0
    finally: s.close()

FONT_URLS = ['https://cdn.jsdelivr.net/gh/rastikerdar/vazirmatn@v33.003/fonts/webfonts/Vazirmatn%5Bwght%5D.woff2',
             'https://raw.githubusercontent.com/rastikerdar/vazirmatn/v33.003/fonts/webfonts/Vazirmatn%5Bwght%5D.woff2']

def fetch_font():
    """One-time background download of Vazirmatn (OFL) next to the UI; never blocks start-up."""
    dst = os.path.join(BASE, 'static', 'Vazirmatn.woff2')
    if os.path.isfile(dst) and os.path.getsize(dst) > 20000: return
    for u in FONT_URLS:
        try:
            b = urllib.request.urlopen(u, timeout=20).read()
            if b[:4] == b'wOF2' and len(b) > 20000:
                open(dst, 'wb').write(b); return
        except Exception: pass

if __name__ == '__main__':
    init()
    threading.Thread(target=fetch_font, daemon=True).start()
    if port_busy():                       # an instance is already running (e.g. started with Windows)
        v = running_version()
        if v >= VERSION:
            webbrowser.open('http://127.0.0.1:5050'); sys.exit(0)
        try:                              # ask the older instance to quit, then take over
            urllib.request.urlopen(urllib.request.Request('http://127.0.0.1:5050/api/shutdown', data=b'{}', method='POST',
                                   headers={'X-Key': hashlib.sha256(app.secret_key.encode()).hexdigest(), 'Content-Type': 'application/json'}), timeout=3)
        except Exception: pass
        for _ in range(10):
            time.sleep(0.5)
            if not port_busy(): break
        if port_busy():
            notify('یک نسخه قدیمی برنامه هنوز در پس‌زمینه اجراست و نسخه جدید را مسدود کرده است.\nفایل stop.bat را اجرا کنید (یا در Task Manager پروسه python را ببندید) و دوباره start.bat را بزنید.')
            sys.exit(1)
    c = db(); ob = settings(c)['open_browser']; c.close()
    threading.Thread(target=scheduler, daemon=True).start()
    if ob and '--no-browser' not in sys.argv:
        threading.Timer(1.2, lambda: webbrowser.open('http://127.0.0.1:5050')).start()
    app.run(host='0.0.0.0', port=5050, debug=False)
