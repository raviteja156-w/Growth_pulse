"""App object, database, schema, accounts, sessions, access decorators and the request gate.
Split out of app.py (Phase 9); URLs and endpoint names are unchanged."""
import academics as ac
import analytics as an
import faculty_module as fm
import file_vault as fv
import syllabus as sy
import unit_notes as un
import unit_set
import practice_sets as ps
import class_tests as ct
import semester as se
import dash
import functools, hashlib, hmac, re
import identity
import ai_gateway as gw
import json
import notes_generator as ng
import notifications as nt
import opportunities as op
import jobs
import assistant as asst
import os
import psycopg2, psycopg2.extensions, psycopg2.extras, psycopg2.pool
import requests
import security as sec
import secrets
import storage_manager as sm
import smtplib
import threading
import time
from email.message import EmailMessage
from flask import Flask, abort, flash, g, jsonify, redirect, render_template, request, session, url_for
from pypdf import PdfReader
from werkzeug.middleware.proxy_fix import ProxyFix
from werkzeug.security import check_password_hash, generate_password_hash
from dotenv import load_dotenv
load_dotenv()      # before any os.getenv below

app = Flask(__name__)
_sk = os.getenv("SECRET_KEY", "").strip()
if len(_sk) < 16 or _sk == "change-me":      # a known or short key lets anyone forge a login cookie
    print("WARNING: SECRET_KEY is missing or too short. Using a random key, so everyone is logged out when the server restarts. Set a long random SECRET_KEY.")
    _sk = secrets.token_hex(32)
app.secret_key = _sk
TRUST_PROXY = int(os.getenv("TRUST_PROXY", "1"))      # Render puts one proxy in front of the app: trust only that one for the client IP and https
if TRUST_PROXY: app.wsgi_app = ProxyFix(app.wsgi_app, x_for=TRUST_PROXY, x_proto=TRUST_PROXY)
try:
    from PIL import Image as _PILImage; _PILImage.MAX_IMAGE_PIXELS = 40_000_000     # refuse "decompression bomb" images
except Exception: pass
app.config["MAX_CONTENT_LENGTH"] = 16 * 1024 * 1024
app.config["SEND_FILE_MAX_AGE_DEFAULT"] = 86400      # browsers keep css/js/video for a day: far fewer requests when many students are online
_asset_v = {}
@app.url_defaults
def _static_version(endpoint, values):
    """static files get ?v=<last change time>, so after a deploy every browser loads the new css/js at once despite the 1-day cache."""
    if endpoint == "static" and "filename" in values and "v" not in values:
        fn = values["filename"]
        if fn not in _asset_v:
            try: _asset_v[fn] = int(os.path.getmtime(os.path.join(app.static_folder, fn)))
            except OSError: _asset_v[fn] = 0
        values["v"] = _asset_v[fn]

# ---------------- Supabase (Postgres) ----------------
DBURL = os.getenv("DATABASE_URL", "").strip()
if DBURL.startswith("postgres://"): DBURL = "postgresql://" + DBURL[len("postgres://"):]
if DBURL.startswith("postgresql://") and "sslmode=" not in DBURL: DBURL += ("&" if "?" in DBURL else "?") + "sslmode=require"
DB_POOL = int(os.getenv("DB_POOL", "10"))      # keep this <= your Supabase pooler connection limit
_dbsem = threading.BoundedSemaphore(DB_POOL)
DB_IDLE = int(os.getenv("DB_IDLE_SECONDS", "60"))
class Pool:
    """Keeps open connections for the next query. (psycopg2's own pool kept only ONE and closed the rest after every query, so a busy site spent
    its time reconnecting.) The number in use is limited by _dbsem; connections nobody needed for DB_IDLE seconds are closed again."""
    def __init__(self, dsn): self.dsn = dsn; self.idle = []; self.lock = threading.Lock()      # idle: (connection, time it was put back), oldest first
    def getconn(self):
        while True:
            with self.lock: c, t = self.idle.pop() if self.idle else (None, 0)
            if c is None: return psycopg2.connect(self.dsn, connect_timeout=15, keepalives=1, keepalives_idle=30, keepalives_interval=10, keepalives_count=3)
            if not c.closed and time.time() - t < DB_IDLE: c.autocommit = False; return c
            self._shut(c)
    def putconn(self, c, close=False):
        now = time.time(); old = []
        if not close and not c.closed:
            if c.status != psycopg2.extensions.STATUS_READY: c.rollback()
            with self.lock:
                self.idle.append((c, now))
                while self.idle and now - self.idle[0][1] >= DB_IDLE: old.append(self.idle.pop(0)[0])
        else: old.append(c)
        for x in old: self._shut(x)
    def drop_idle(self):
        """The database dropped a connection: the resting ones are probably dead too."""
        with self.lock: old, self.idle = self.idle, []
        for c, _ in old: self._shut(c)
    @staticmethod
    def _shut(c):
        try: c.close()
        except Exception: pass
_pool = None
def pool():
    global _pool
    if _pool is None:
        if not DBURL: raise RuntimeError("DATABASE_URL is not set (add your Supabase connection string)")
        if not DBURL.startswith("postgresql://"):
            raise RuntimeError("DATABASE_URL must be the Supabase POSTGRES connection string (starts with postgresql://), not the https://...supabase.co project URL. Supabase > Connect > Session pooler.")
        _pool = Pool(DBURL)
    return _pool

def q(*a, **k):
    """Run SQL on Supabase (waits for a free connection when many users are online)."""
    with _dbsem: return _q(*a, **k)

def _q(sql, a=(), one=False, rid=False):
    """Run SQL on Supabase. Use ? placeholders. rid=True -> returns the new row id (inserts)."""
    sql = sql.replace("?", "%s") + (" returning id" if rid else "")
    if isinstance(a, (list, tuple)): a = tuple(x.replace("\x00", "") if isinstance(x, str) else x for x in a)      # Postgres text cannot hold a NUL character
    for attempt in (1, 2):
        p = pool(); c = p.getconn()
        try:
            c.autocommit = True      # one call = one statement = one transaction; this saves a second trip to the database for the COMMIT
            with c.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                cur.execute(sql, a)
                if rid: r = cur.fetchone()["id"]
                elif cur.description is not None: r = cur.fetchone() if one else cur.fetchall()
                else: r = None
            p.putconn(c); return r
        except (psycopg2.OperationalError, psycopg2.InterfaceError):   # dropped connection -> retry once
            p.putconn(c, close=True); p.drop_idle()
            if attempt == 2: raise
        except Exception:
            try: c.rollback()
            except Exception: pass
            p.putconn(c); raise

SCHEMA = [
 "create table if not exists users(id serial primary key,name text,email text unique,phone text,pw text,profession text default '',goal text default '',pay_status text default 'none')",
 "create table if not exists payments(id serial primary key,user_id integer,img bytea,mime text default 'image/jpeg',status text default 'pending',created timestamp default current_timestamp)",
 "create table if not exists courses(id serial primary key,user_id integer,track text,title text,exam text,days integer,plan text,cards text,topics text,test text,coach text default '',created timestamp default current_timestamp,src text default '',dtest text default '')",
 "create table if not exists results(id serial primary key,course_id integer,topic text,correct integer,total integer)",
 "create table if not exists checkins(id serial primary key,user_id integer,mood text)",
 "create table if not exists lessons(id serial primary key,course_id integer,day integer,body text,unique(course_id,day))",
 "create table if not exists chats(id serial primary key,course_id integer,day integer,role text,msg text,created timestamp default current_timestamp)",
 "create table if not exists progress(course_id integer,day integer,primary key(course_id,day))",
 "create table if not exists doubts(id serial primary key,user_id integer,question text,answer text,created timestamp default current_timestamp)",
 "alter table courses add column if not exists research text default ''",
 "alter table courses add column if not exists qmode text default 'syllabus'",
 "create table if not exists iq(id serial primary key,course_id integer,n integer,topic text,q text,ans text default '',unique(course_id,n))",
 "alter table users add column if not exists suspended boolean default false",
 "alter table users add column if not exists access text default ''",
 "alter table users add column if not exists last_seen timestamp",
 "alter table users add column if not exists sess_token text default ''",
 "alter table users add column if not exists device_id text default ''",
 "alter table payments add column if not exists decided timestamp",
 "update payments set decided=created where decided is null and status<>'pending'",
 "update users set access='paid' where pay_status='approved' and (access is null or access='')",
 "create table if not exists settings(key text primary key,val text default '',img bytea,mime text default 'image/png')",
 "create table if not exists topicx(course_id integer,key text,body text,primary key(course_id,key))",
 "create index if not exists i_courses_user on courses(user_id)",
 "create index if not exists i_chats_cd on chats(course_id,day)",
 "create index if not exists i_results_c on results(course_id)",
 "create index if not exists i_doubts_u on doubts(user_id)",
 # ---- faculty / student roles, classes, 2-device limit ----
 "alter table users add column if not exists role text default 'student'",
 "alter table users add column if not exists class_id integer",
 "alter table users add column if not exists cur_cid integer",
 "alter table users add column if not exists cur_day integer",
 "create table if not exists classes(id serial primary key,faculty_id integer,course text,subjects text default '[]',code text unique,created timestamp default current_timestamp)",
 "create table if not exists devices(id serial primary key,user_id integer,device_id text,sess_token text default '',label text default '',created timestamp default current_timestamp,last_seen timestamp default current_timestamp,unique(user_id,device_id))",
 # old one-device accounts keep their device: move it into the new devices table once, then clear the old columns
 "insert into devices(user_id,device_id,sess_token,label) select id,device_id,coalesce(sess_token,''),'Earlier device' from users u where coalesce(device_id,'')<>'' and not exists(select 1 from devices d where d.user_id=u.id)",
 "update users set device_id='', sess_token='' where coalesce(device_id,'')<>''",
 "create index if not exists i_users_class on users(class_id)",
 "create index if not exists i_devices_user on devices(user_id)",
 "create index if not exists i_classes_fac on classes(faculty_id)",
 "alter table users add column if not exists verified boolean default true",
 "create table if not exists notes_cache(key text primary key,sources text default '[]',raw text default '',created timestamp default current_timestamp)",
 "create table if not exists jobs(id serial primary key,user_id integer,kind text default 'build',track text default 'college',status text default 'queued',step text default '',msg text default '',warn text default '',first text default '',course_id integer,created timestamp default current_timestamp)",
 "create index if not exists i_jobs_user on jobs(user_id)",
 "update jobs set status='error', msg='The server restarted while building. Please try again.' where status in ('queued','running')",
 # ---- verified professor notes + the student's concern ----
 "alter table courses add column if not exists notes text default ''",
 "alter table courses add column if not exists notes_src text default ''",
 "alter table courses add column if not exists notes_meta text default ''",
 "alter table courses add column if not exists concern text default ''",
 "alter table courses add column if not exists pyq text default ''",
 "alter table courses add column if not exists pyq_meta text default ''",
 # ---- verified class codes: faculty can close a code; one person = one account = one class ----
 "alter table classes add column if not exists active boolean default true",
 "create index if not exists i_users_phone on users(phone)",
 # ---- ₹79 monthly plan: access runs until paid_until; each approved payment adds a month ----
 "alter table users add column if not exists paid_until timestamp",
 "alter table payments add column if not exists amount integer default 50",
 "alter table payments add column if not exists months integer default 1",
 # students who paid the old one-time fee get one month from the switch-over, then renew monthly
 "update users set paid_until = localtimestamp + interval '30 days' where access='paid' and pay_status='approved' and paid_until is null",
 # ---- study activity heatmap on the dashboard (older rows stay without a date) ----
 "alter table progress add column if not exists created timestamp",
 "alter table progress alter column created set default current_timestamp",
 # ---- payment safety: UTR (UPI reference) of each payment, fingerprint of the screenshot, one waiting request per student ----
 "alter table payments add column if not exists utr text default ''",
 "alter table payments add column if not exists img_hash text default ''",
 "create unique index if not exists u_pay_utr on payments(utr) where status='approved' and utr<>''",      # one bank payment can never be approved twice
 "create index if not exists i_pay_hash on payments(img_hash) where img_hash<>''",
 "do $$ begin create unique index if not exists u_pay_pending on payments(user_id) where status='pending'; exception when unique_violation then raise notice 'payments: a student has two waiting requests'; end $$",
 # ---- admin sign-ins are kept on the server, so they can be ended at any time (only a hash of the key is stored) ----
 """create table if not exists admin_sessions(token_hash text primary key, cred text not null, ip text default '', device text default '',
    created timestamp default current_timestamp, last_seen timestamp default current_timestamp)""",
]
def init_db():
    p = pool(); c = p.getconn()
    try:
        with c.cursor() as cur:
            cur.execute("select pg_advisory_xact_lock(727272)")   # safe when several workers start together
            for s in SCHEMA: cur.execute(s)
        c.commit()
    except Exception:
        c.rollback(); raise
    finally: p.putconn(c)
SCHEMA.extend(ac.SCHEMA)      # departments, programmes, subjects, units + class links
SCHEMA.extend(nt.SCHEMA)      # notification tables (one row per announcement, not per student)
SCHEMA.extend(ng.SCHEMA)      # shared notes library + bookmarks (after subjects: it references them)
SCHEMA.extend(sm.SCHEMA); SCHEMA.extend(fm.SCHEMA); SCHEMA.extend(op.SCHEMA)      # files, then faculty materials / assignments / attendance / marks
SCHEMA.extend(fv.SCHEMA); SCHEMA.extend(identity.SCHEMA); SCHEMA.extend(sy.SCHEMA); SCHEMA.extend(un.SCHEMA); SCHEMA.extend(unit_set.SCHEMA); SCHEMA.extend(ps.SCHEMA); SCHEMA.extend(ct.SCHEMA); SCHEMA.extend(se.SCHEMA)      # identity cards (permanent) + 24-hour files, identity status + authenticator
SCHEMA.extend(an.SCHEMA)      # Phase 10: outside-service failure counts + sign-up date
# ---- Phase 9: indexes for the per-student / per-class lookups that grow with 4,000 students (after every table exists) ----
SCHEMA.extend([
    "create index if not exists i_users_seen on users(last_seen desc nulls last, id desc)",      # admin user list order + online count
    "create index if not exists i_pay_user on payments(user_id)",
    "create index if not exists i_pay_pending on payments(id) where status='pending'",
    "create index if not exists i_att_user on attendance(user_id)",
    "create index if not exists i_sub_user on submissions(user_id)",
    "create index if not exists i_marks_user on internal_marks(user_id)",
    "create index if not exists i_rec_user on my_records(user_id)",
    "create index if not exists i_cdoubt_class on class_doubts(class_id, status)",
    "create index if not exists i_cdoubt_user on class_doubts(user_id)",
    "create index if not exists i_cexam_class on class_exams(class_id)",
    "create index if not exists i_nread_notif on notification_reads(notification_id)",
    "create index if not exists i_notif_class on notifications(class_id) where class_id is not null",
    "create index if not exists i_checkins_user on checkins(user_id)",
    "create index if not exists i_oreport_user on opportunity_reports(user_id)",
    "create index if not exists i_qp_class on question_papers(class_id)",
    "create index if not exists i_mat_fac on materials(faculty_id)",
    "create index if not exists i_asg_fac on assignments(faculty_id)",
    "create index if not exists i_files_owner on files(owner_id)",
    # students from outside GDC Khairatabad: no class, sign in with a login name; Aadhaar is never stored, only its last 4 digits and a keyed hash
    "alter table users add column if not exists origin text default 'gdc'",
    "alter table users add column if not exists login_name text",
    "alter table users add column if not exists aadhaar_last4 text",
    "alter table users add column if not exists aadhaar_hash text",
    "create unique index if not exists u_users_login on users(lower(login_name)) where login_name is not null",
    "create unique index if not exists u_users_aadhaar on users(aadhaar_hash) where aadhaar_hash is not null",
])
SCHEMA.extend(asst.SCHEMA)      # study assistant, repeated questions, flashcards, exam date
nt.configure(q); ac.configure(q, gw); sm.configure(q); an.configure(q); fv.configure(q); dash.configure(q)
try: init_db()
except Exception as _e: print("DB INIT ERROR:", _e)

# ---------------- central AI gateway (model registry, fallback, limits, shared answer cache) ----------------
gw.configure(q)
try: gw.init()
except Exception as _e: print("AI GATEWAY INIT ERROR:", _e)
def _sync_models():
    """Once at start-up: ask each configured provider which models exist (free metadata call, not an AI request)."""
    for p_ in gw.PROVIDERS:
        try: gw.sync_models(p_)
        except Exception as e: print("model sync", p_, str(e)[:100])
threading.Thread(target=_sync_models, daemon=True).start()

# ---------------- security: RLS lock-down of the database, CSRF, headers, audit log ----------------
sec.lock_down(pool)
sec.install(app, q)

# ---------------- accounts: student / faculty, 2-device limit ----------------
MAX_DEVICES = int(os.getenv("MAX_DEVICES", "2"))
CODE_CHARS = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"      # no 0/O/1/I/L so codes are easy to read out loud

_HASH_SEM = threading.BoundedSemaphore(int(os.getenv("HASH_CONCURRENCY", "2")))
def chk_pw(h, p):
    with _HASH_SEM: return check_password_hash(h, p)
def make_pw(p):
    with _HASH_SEM: return generate_password_hash(p)

def is_faculty(u): return bool(u) and (u.get("role") == "faculty")

def device_label():
    ua = request.headers.get("User-Agent", "")
    os_ = ("iPhone" if "iPhone" in ua else "iPad" if "iPad" in ua else "Android phone" if "Android" in ua else "Windows PC" if "Windows" in ua
           else "Mac" if "Macintosh" in ua else "Linux PC" if "Linux" in ua else "Device")
    br = "Edge" if "Edg/" in ua else "Chrome" if ("Chrome" in ua or "CriOS" in ua) else "Firefox" if "Firefox" in ua else "Safari" if "Safari" in ua else "browser"
    return f"{os_} · {br}"

def client_ip():
    return request.remote_addr or "?"      # ProxyFix already took the real client IP from the trusted proxy; a forged X-Forwarded-For is ignored

_fails = {}
def throttled(key, n=8, win=600):
    """Stop password guessing and mail spam: n attempts per window (default 8 per 10 minutes) for the same key."""
    now = time.time(); _fails[key] = [t for t in _fails.get(key, []) if now - t < win]
    return len(_fails[key]) >= n
def note_fail(key): _fails.setdefault(key, []).append(time.time())

def login_user(u, dest):
    """Log `u` in on THIS device. An account may use at most MAX_DEVICES devices (2). Returns a response, or None if the limit is reached.
    A device is a browser holding the long-life 'gp_dev' cookie; each device has its own session token, so both stay logged in."""
    did = request.cookies.get("gp_dev") or secrets.token_hex(24)
    tok = secrets.token_hex(24); lbl = device_label()
    if q("select 1 from devices where user_id=? and device_id=?", (u["id"], did), one=True):
        q("update devices set sess_token=?, label=?, last_seen=localtimestamp where user_id=? and device_id=?", (tok, lbl, u["id"], did))
    else:      # one atomic insert that only succeeds while the account has fewer than MAX_DEVICES devices
        r = q("insert into devices(user_id,device_id,sess_token,label) select ?,?,?,? where (select count(*) from devices where user_id=?) < ? on conflict do nothing returning id",
              (u["id"], did, tok, lbl, u["id"], MAX_DEVICES), one=True)
        if not r: return None
    q("update users set last_seen=localtimestamp where id=?", (u["id"],))
    session.clear(); session["uid"] = u["id"]; session["tok"] = tok; session["seen"] = time.time()
    resp = redirect(dest)
    resp.set_cookie("gp_dev", did, max_age=10*365*24*3600, httponly=True, samesite="Lax", secure=request.is_secure)
    return resp

LIMIT_MSG = ("This account is already used on %d devices, which is the maximum. Log in on one of those devices and remove the device you no longer use "
             "(Profile → My devices), or ask the admin to reset your devices.") % MAX_DEVICES

def is_outside(u): return bool(u) and u.get("origin") == "outside" and not is_faculty(u)
# every page a student from outside the college may open; anything else (class, faculty, college pages, added later or not) stays closed to them
OUTSIDE_OK = {"home", "totp_setup", "totp_manage", "change_password", "analysis", "ask_ai", "bot", "build_wait", "build_status", "checkin", "course", "day", "ask", "day_done",
              "day_refresh", "explain", "notes_page", "notes_refresh", "pyq_page", "pyq_refresh", "dashboard", "demo_done", "device_remove", "doubt", "login", "login_code",
              "login_code_help", "logout", "new", "notifications", "notification_open", "notifications_prefs", "notifications_read_all", "pay", "pay_qr", "profile", "retrain",
              "set_lang", "test", "test_desc", "submit_desc", "test_mcq", "submit", "welcome", "verify_status", "register", "register_outside", "forgot", "healthz", "static",
              "assistant", "assistant_thread", "assistant_ask", "assistant_status", "assistant_pdf", "assistant_upload", "assistant_delete", "assistant_doc_delete",
              "repeated", "repeated_view", "repeated_status", "exam_mode", "exam_date", "exam_cards_make", "exam_cards", "exam_card_mark", "exam_deck_delete",
              "notes_gen", "notes_view", "notes_save", "notes_wait", "notes_status", "notes_pdf", "notes_pdf_page", "notes_videos", "my_syllabus_new", "my_syllabus", "my_syllabus_edit",
              "my_syllabus_unit", "my_syllabus_make", "my_syllabus_status", "my_syllabus_class"}

def home_for(u): return url_for("faculty_home") if is_faculty(u) else url_for("dashboard")

def me():
    if "uid" not in session: return None
    if "u" not in g:      # plan validity is worked out in the database, so server and database clocks never disagree
        g.u = q("""select *, coalesce(paid_until > localtimestamp, false) as sub_ok,
                   greatest(0, ceil(extract(epoch from (paid_until - localtimestamp)) / 86400))::int as days_left,
                   (select d.sess_token from devices d where d.user_id=users.id and d.device_id=?) as dev_tok from users where id=?""", (request.cookies.get("gp_dev", ""), session["uid"]), one=True)      # dev_tok: for the device check in gate()
    return g.u
@app.context_processor
def inj():
    u = me(); cls = None
    if u and not is_faculty(u) and u.get("class_id"): cls = class_of(u)
    return dict(me=u, my_class=cls, faculty=is_faculty(u), outside=is_outside(u), price=PRICE, notif_n=notif_count(u), viewing_as=session.get("imp_name") if session.get("imp") else None, fac_counts=lambda: dash.counts(u["id"]))

def notif_count(u):
    """Unread notifications for the bell. Cached for a minute in the session so each page view costs no extra query."""
    if not u: return 0
    c = session.get("nc")
    if c and c[0] == u["id"] and time.time() - c[1] < 60: return c[2]
    try: n = nt.unread_count(u)
    except Exception as e: print("notif count", str(e)[:120]); n = 0
    session["nc"] = [u["id"], time.time(), n]; return n
def notif_changed(): session.pop("nc", None)

def class_of(u):
    if not u or not u.get("class_id"): return None
    if "cls" not in g: g.cls = q("select c.*, f.name as faculty_name from classes c left join users f on f.id=c.faculty_id where c.id=?", (u["class_id"],), one=True)
    return g.cls
def subjects_of(c):
    try: return [str(s) for s in json.loads(c["subjects"] or "[]")]
    except Exception: return []

def new_class_code():
    for _ in range(20):
        code = "".join(secrets.choice(CODE_CHARS) for _ in range(6))
        if not q("select 1 from classes where code=?", (code,), one=True): return code
    raise RuntimeError("could not make a class code")

def send_mail(to, subject, body):
    """Send an email and count the result for Admin > Analytics (the address itself is never stored)."""
    try: r = _send_mail(to, subject, body)
    except Exception as e: an.record("email", False, e); raise
    an.record("email", True); return r

def _send_mail(to, subject, body):
    """Email through Brevo's HTTPS API (works on Render's free plan) or plain SMTP. Raises if neither is configured."""
    frm = os.getenv("MAIL_FROM", "").strip(); name = os.getenv("MAIL_NAME", "GrowthPulse")
    key = os.getenv("BREVO_API_KEY", "").strip(); host = os.getenv("SMTP_HOST", "").strip()
    if key and frm:
        r = requests.post("https://api.brevo.com/v3/smtp/email", headers={"api-key": key, "accept": "application/json", "content-type": "application/json"},
                          json={"sender": {"name": name, "email": frm}, "to": [{"email": to}], "subject": subject, "textContent": body}, timeout=20)
        print("mail: brevo", r.status_code, r.text[:200])
        if not r.ok: raise RuntimeError(f"email service said {r.status_code}: {r.text[:200]}")
        return r.text[:120]
    if host:
        msg = EmailMessage(); msg["From"] = f"{name} <{frm or os.getenv('SMTP_USER', '')}>"; msg["To"] = to; msg["Subject"] = subject; msg.set_content(body)
        port = int(os.getenv("SMTP_PORT", "587"))
        s = smtplib.SMTP_SSL(host, port, timeout=20) if port == 465 else smtplib.SMTP(host, port, timeout=20)
        try:
            if port != 465: s.starttls()
            if os.getenv("SMTP_USER"): s.login(os.getenv("SMTP_USER"), os.getenv("SMTP_PASS", ""))
            s.send_message(msg); print("mail: smtp sent to", to)
        finally:
            try: s.quit()
            except Exception: pass
        return
    raise RuntimeError("email is not set up on the server (add BREVO_API_KEY + MAIL_FROM, or SMTP_HOST/SMTP_USER/SMTP_PASS)")

def temp_password(): return "".join(secrets.choice("abcdefghjkmnpqrstuvwxyzABCDEFGHJKMNPQRSTUVWXYZ23456789") for _ in range(10))

def paid(f):
    @functools.wraps(f)
    def w(*a, **k):
        u = me()
        if not u: return redirect(url_for("login"))
        if is_faculty(u):
            flash("Faculty accounts use the faculty dashboard.", "err"); return redirect(url_for("faculty_home"))
        if u["pay_status"] != "approved":
            flash(("Your monthly plan has ended. Renew for ₹%d to continue." if u["pay_status"] == "expired" else "Unlock all features for ₹%d a month.") % PRICE, "err")
            return redirect(url_for("pay"))
        return f(*a, **k)
    return w

def faculty_only(f):
    @functools.wraps(f)
    def w(*a, **k):
        u = me()
        if not u: return redirect(url_for("flogin"))
        if not is_faculty(u): flash("That page is for faculty only.", "err"); return redirect(url_for("dashboard"))
        return f(*a, **k)
    return w

def text_from(fs):
    if not fs or not fs.filename: return ""
    n = fs.filename.lower()
    try:
        if n.endswith(".pdf"): return "\n".join((p.extract_text() or "") for p in PdfReader(fs.stream).pages[:80])[:400_000]      # page cap: a huge PDF cannot tie up the server
        if n.endswith((".txt", ".md", ".csv")): return fs.read().decode("utf-8", "ignore")
    except Exception: pass
    return ""


PRICE = int(os.getenv("PRICE", "79"))      # rupees per month for students
PLAN_DAYS = 30
OPEN_EP = {"admin_reset", "admin_sessions_end", "static", "welcome", "demo_done", "adminlogin", "adminlogout", "admin", "admin_act", "admin_user", "admin_settings", "admin_sem_limits", "admin_testmail", "admin_testnotes", "admin_testpyq", "admin_purge", "shot", "bot",
           "admin_ai", "admin_audit", "admin_notify", "admin_notify_delete", "admin_academics", "admin_academics_add", "admin_academics_delete", "admin_academics_toggle", "admin_academics_edit", "admin_subject", "admin_class_link", "admin_ai_model", "admin_ai_add", "admin_ai_settings", "admin_ai_sync", "admin_ai_check", "admin_ai_cache", "admin_opps", "admin_viewas", "admin_viewas_stop", "admin_viewas_test",
           "admin_identity", "admin_identity_card", "admin_identity_act"}
_last_purge = [0.0, 0.0]

def purge():
    """Keep the database small: doubts live 24h; payment screenshots are deleted 24h after the admin decides (7 days max if never decided)."""
    try:
        q("delete from doubts where created < localtimestamp - interval '24 hours'")
        q("""update payments set img=null where img is not null and
             ((status<>'pending' and decided < localtimestamp - interval '24 hours') or created < localtimestamp - interval '7 days')""")
        if time.time() - _last_purge[1] > 3600:      # AI cache / usage retention: once an hour is plenty
            _last_purge[1] = time.time(); gw.cleanup(); nt.cleanup(); ng.cleanup(int(os.getenv("NOTES_KEEP_DAYS", "180"))); sm.gc(); jobs.cleanup(); asst.cleanup(); an.cleanup(); sec.cleanup(int(os.getenv("AUDIT_DAYS", "365")))
            for k in [k for k, v in list(_fails.items()) if not v or time.time() - v[-1] > 3600]: _fails.pop(k, None)     # keep the rate-limit memory small
    except Exception as e: print("purge error", str(e)[:150])

# AI-heavy actions: at most AI_PER_MIN per user per minute (the gateway also enforces the daily per-user limit)
AI_EP = {"faculty_syllabus_read", "faculty_test_make", "semester_read", "battle_explain", "battle_ask", "new", "notes_refresh", "day_refresh", "ask", "pyq_refresh", "submit_desc", "retrain", "doubt", "ask_ai", "explain",
         "admin_testnotes", "admin_testpyq", "notes_gen", "notes_refresh_lib", "faculty_material_ai", "faculty_paper_new",
         "assistant_ask", "repeated", "exam_cards_make", "notes_videos"}
AI_PER_MIN = int(os.getenv("AI_PER_MIN", "6"))
UPLOAD_EP = {"pay", "assistant_upload"}      # identity cards, doubts, memos and test photos have their own limits

GUEST_POSTS = int(os.getenv("GUEST_POSTS_PER_MIN", "1200"))      # before login all students on the college Wi-Fi share ONE address; password and code guessing have their own, stricter limits

@app.route("/healthz")
def healthz():
    """For uptime checkers and Render's health check: is the app up and can it reach the database? Shows nothing else."""
    try: q("select 1"); return jsonify(ok=True)
    except Exception as e: print("healthz", str(e)[:150]); return jsonify(ok=False), 503

def _error_page(code, title, text):
    if request.is_json or "application/json" in request.headers.get("Accept", ""): return jsonify(error=text), code
    return render_template("error.html", title=title, text=text), code      # a page of its own: needs no login and no database
@app.errorhandler(404)
def _e404(e): return _error_page(404, "Page not found", "This page does not exist, or you are not signed in to an account that can open it.")
@app.errorhandler(405)
def _e405(e): return _error_page(405, "That did not work", "Please go back and use the button on the page.")
@app.errorhandler(413)
def _e413(e): return _error_page(413, "File too large", "The file is larger than 16 MB. Please choose a smaller file.")
@app.errorhandler(psycopg2.errors.ForeignKeyViolation)
@app.errorhandler(psycopg2.DataError)
def _ebad(e):      # the item was removed in the meantime, or a value does not fit: not a crash
    print("bad data", request.endpoint, str(e)[:150]); return _error_page(400, "That did not work", "Something on that page was removed or changed in the meantime. Please go back, reload the page and try again.")
@app.errorhandler(500)
def _e500(e):
    o = getattr(e, "original_exception", None)
    if isinstance(o, (psycopg2.OperationalError, psycopg2.InterfaceError, psycopg2.pool.PoolError)):
        return _error_page(503, "Please try again in a minute", "GrowthPulse cannot reach its database right now. Nothing you saved earlier is lost.")
    return _error_page(500, "Something went wrong", "The problem was noted. Please go back and try again.")

@app.before_request
def gate():
    ep = request.endpoint or ""
    if ep in ("static", "healthz"): return
    if request.method == "POST":
        if not app.config.get("CSRF_OFF") and not sec.csrf_ok(): return sec.csrf_fail()
        who = str(session.get("uid") or client_ip())
        if throttled("post|" + who, 40 if session.get("uid") else GUEST_POSTS, 60):
            return (jsonify(answer="You are going very fast. Please wait a minute."), 429) if ep == "bot" else ("Too many requests. Please wait a minute and try again.", 429)
        note_fail("post|" + who)
        if ep in UPLOAD_EP:
            if throttled("up|" + who, 6, 600): flash("Too many uploads. Please wait 10 minutes.", "err"); return redirect(sec.safe_back(url_for("home")))
            note_fail("up|" + who)
    if ep in AI_EP and (request.method == "POST" or ep == "explain"):
        key = "ai|" + str(session.get("uid") or client_ip())
        if throttled(key, AI_PER_MIN, 60):
            flash("You are asking the AI very fast. Please wait a minute and try again.", "err"); return redirect(sec.safe_back(url_for("home")))
        note_fail(key)
    now = time.time()
    if now - _last_purge[0] > 600: _last_purge[0] = now; purge(); fv.sweep()
    if session.get("imp") and not is_admin():          # admin session ended: the "view as" ends with it
        for k in ("uid", "imp", "imp_name", "nc"): session.pop(k, None)
        g.pop("u", None)
    if ep in OPEN_EP: return
    if session.get("imp"): return                      # admin viewing as a user: no device check, no last-seen / reminder changes
    if not request.cookies.get("gp_demo"): return redirect(url_for("welcome"))   # watch the demo video first
    u = me()
    if u:
        if u.get("suspended"):
            session.clear(); flash("Your account is suspended. Please contact the admin.", "err"); return redirect(url_for("login"))
        if not is_faculty(u) and u.get("pay_status") == "approved" and u.get("access") == "paid" and not u.get("sub_ok"):
            q("update users set pay_status='expired' where id=? and access='paid' and paid_until <= localtimestamp", (u["id"],))   # month is over: lock until renewed
            g.u = dict(u, pay_status="expired")
        dv = u["dev_tok"]
        if dv is None:
            session.clear(); flash("This device is not registered for your account. Please log in again.", "err"); return redirect(url_for("login"))
        if not dv or session.get("tok") != dv:
            session.clear(); flash("You were logged out here (you logged out, or changed your password on another device). Please log in again.", "err"); return redirect(url_for("login"))
        r_ = identity.gate(u, ep)                      # identity check first, then the authenticator: neither can be skipped
        if r_ is not None: return r_
        if is_outside(u) and ep not in OUTSIDE_OK:      # students from outside the college get personal growth only, never class or college pages
            if request.method == "POST" or request.is_json: return ("That is for GDC Khairatabad students only.", 403)
            flash("That part is for GDC Khairatabad students. Your account has personal growth, the study assistant and the exam tools.", "err"); return redirect(url_for("dashboard"))
        if not is_faculty(u) and now - session.get("nr", 0) > 3600:
            session["nr"] = now
            try:
                if nt.plan_reminder(g.u if "u" in g else u) is None: notif_changed()
                if op.deadline_reminders(u): notif_changed()
            except Exception as e: print("plan reminder", str(e)[:120])
        if now - session.get("seen", 0) > 240:
            session["seen"] = now; q("update users set last_seen=localtimestamp where id=?", (u["id"],)); q("update devices set last_seen=localtimestamp where user_id=? and device_id=?", (u["id"], request.cookies.get("gp_dev", "")))

ADMIN_HOURS = float(os.getenv("ADMIN_HOURS", "8"))
# the admin login lives at a secret link: /<ADMIN_PATH>. Without ADMIN_PATH it is derived from SECRET_KEY (stable, unguessable).
_ap = re.sub(r"[^A-Za-z0-9_-]", "", os.getenv("ADMIN_PATH", "").strip("/"))
ADMIN_PATH = _ap or "admin-" + hmac.new(app.secret_key.encode(), b"growthpulse-admin-login", hashlib.sha256).hexdigest()[:20]
if not _ap: print(f"Admin login link: /{ADMIN_PATH}   (set ADMIN_PATH on Render to choose your own)", flush=True)
ADMIN_IDLE_MIN = int(os.getenv("ADMIN_IDLE_MIN", "60"))
def _admin_cred():
    """Changes when the admin user name or password changes on the server, which ends every older admin sign-in."""
    return hmac.new(app.secret_key.encode(), ("%s|%s" % (os.getenv("ADMIN_USER", ""), os.getenv("ADMIN_PASS", ""))).encode(), hashlib.sha256).hexdigest()
def admin_hash(): return hashlib.sha256(str(session.get("admin_tok", "")).encode()).hexdigest()
def admin_open():
    """Password and authenticator code were right: start an admin sign-in. The cookie alone is not enough, the server keeps the list of open sign-ins."""
    session["admin"] = True; session["admin_at"] = time.time(); session["admin_tok"] = secrets.token_urlsafe(32); g.pop("adm", None)
    q("delete from admin_sessions where created < localtimestamp - (? * interval '1 hour') or last_seen < localtimestamp - (? * interval '1 minute')", (ADMIN_HOURS, ADMIN_IDLE_MIN))
    q("insert into admin_sessions(token_hash,cred,ip,device) values(?,?,?,?)", (admin_hash(), _admin_cred(), client_ip()[:64], device_label()[:80]))
def admin_close():
    if session.get("admin_tok"): q("delete from admin_sessions where token_hash=?", (admin_hash(),))
    for k in ("admin", "admin_at", "admin_tok"): session.pop(k, None)
    g.pop("adm", None)
def is_admin():
    """Admin sign-in: at most ADMIN_HOURS long (8), ended after ADMIN_IDLE_MIN minutes without use (60), and it must still be open on the server."""
    if not session.get("admin"): return False
    if "adm" not in g:
        g.adm = False
        if time.time() - session.get("admin_at", 0) <= ADMIN_HOURS * 3600:
            g.adm = bool(q("""update admin_sessions set last_seen=localtimestamp where token_hash=? and cred=? and last_seen > localtimestamp - (? * interval '1 minute')
                              and created > localtimestamp - (? * interval '1 hour') returning 1""", (admin_hash(), _admin_cred(), ADMIN_IDLE_MIN, ADMIN_HOURS), one=True))
        if not g.adm:
            for k in ("admin", "admin_at", "admin_tok"): session.pop(k, None)
    return g.adm
def admin_alert(subject, body):
    """Optional email to the owner (ADMIN_ALERT_EMAIL) about admin sign-ins and changed payment details. Sent in the background; never stops the page."""
    to = os.getenv("ADMIN_ALERT_EMAIL", "").strip()
    if not to: return
    def run():
        try: send_mail(to, subject, body)
        except Exception as e: print("admin alert", str(e)[:150])
    threading.Thread(target=run, daemon=True).start()
def admin_required():
    if not is_admin(): abort(404)      # 404, not 403: do not reveal that an admin area exists

# ---------------- faculty module + student study centre (faculty_module.py) ----------------
STUDY_PAID = os.getenv("STUDY_PAID", "0") == "1"      # class materials/assignments from the student's own teacher are free unless this is 1
def student_only(f):
    @functools.wraps(f)
    def w(*a, **k):
        u = me()
        if not u: return redirect(url_for("login"))
        if is_faculty(u): flash("That page is for students.", "err"); return redirect(url_for("faculty_home"))
        if STUDY_PAID and u["pay_status"] != "approved": return paid(f)(*a, **k)
        return f(*a, **k)
    return w
