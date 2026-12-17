"""Every address of the app, called by every kind of visitor, with normal and hostile input.
Checks: no server errors (500), nothing private opens for the wrong role, other people's records stay closed, /healthz and the error pages work."""
import io, os, re, sys, logging
os.environ["DATABASE_URL"] = os.environ.get("TEST_DATABASE_URL", "postgresql://postgres@localhost:55432/gp?sslmode=disable")
if not re.search(r"@(localhost|127\.0\.0\.1)(:\d+)?/", os.environ["DATABASE_URL"]):
    sys.exit("Refusing to run: these tests DELETE data. TEST_DATABASE_URL must be a local test database (localhost).")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__))); from gptest import SECRET, admin_in
os.environ.update(SECRET_KEY="x" * 40, ADMIN_USER="adm", ADMIN_PASS="a-long-admin-pass", ADMIN_PATH="adminlogin", ADMIN_TOTP_SECRET=SECRET, EXAM_FEATURES="1")
for k in ("GROQ_API_KEY", "BREVO_API_KEY", "SMTP_HOST"): os.environ.pop(k, None)
sys.path.insert(0, sys.argv[1] if len(sys.argv) > 1 else os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import requests
def _offline(*a, **k): raise requests.ConnectionError("tests run offline")
requests.sessions.Session.request = _offline
import app as A
A.app.config.update(TESTING=True, CSRF_OFF=True, PROPAGATE_EXCEPTIONS=False)
A.app.logger.setLevel(logging.CRITICAL)
from flask import got_request_exception
crash = []
got_request_exception.connect(lambda s, exception, **k: crash.append(repr(exception)[:160]), A.app, weak=False)
passed = 0
def check(name, cond, info=""):
    global passed
    print(("PASS " if cond else "FAIL ") + name + ((" -> " + str(info)[:1800]) if not cond else "")); assert cond, name; passed += 1; A._fails.clear()
def client():
    c = A.app.test_client(); c.set_cookie("gp_demo", "1"); return c

# ---------- people and one record of most kinds ----------
pw = A.make_pw("secret1")
def person(name, role, cls=None, access="free"):
    return A.q("insert into users(name,email,phone,pw,role,class_id,pay_status,access,verified) values(?,?,?,?,?,?,?,?,true)",
               (name, name + "@x.in", "9%09d" % (abs(hash(name)) % 10**9), pw, role, cls, "approved" if access else "none", access), rid=True)
f1, f2 = person("fac1", "faculty"), person("fac2", "faculty")
c1 = A.q("insert into classes(faculty_id,course,subjects,code) values(?,'BCom','[\"Accounts\"]','AAAAAA')", (f1,), rid=True)
c2 = A.q("insert into classes(faculty_id,course,subjects,code) values(?,'BSc','[\"Maths\"]','BBBBBB')", (f2,), rid=True)
s1, s2, s3 = person("stu1", "student", c1), person("stu2", "student", c2), person("locked", "student", c1, "")
def login(name, code=None):
    c = client(); r = c.post("/login" if code else "/faculty/login", data=dict(email=name + "@x.in", password="secret1", class_code=code or ""))
    assert r.status_code == 302 and "login" not in r.headers["Location"], (name, r.status_code); return c
who = {"guest": client(), "student": login("stu1", "AAAAAA"), "locked": login("locked", "AAAAAA"), "faculty": login("fac1")}
ad = client(); admin_in(ad, "a-long-admin-pass"); who["admin"] = ad
check("everyone is signed in", ad.get("/admin").status_code == 200 and who["student"].get("/dashboard").status_code == 200 and who["faculty"].get("/faculty").status_code == 200)

BIG = 99999999999999999999
DANGER = {"admin_reset", "logout", "adminlogout", "admin_viewas", "admin_viewas_test", "admin_viewas_stop", "static", "adminlogin"}      # end the session of the visitor itself
def urls(rule, n):
    vals = {}
    for a in rule.arguments:
        conv = type(rule._converters[a]).__name__
        vals[a] = n if conv == "IntegerConverter" else {"track": "college", "act": "toggle", "what": "subject", "kind": "student", "code": "en"}.get(a, "x'\"<b>")
    with A.app.test_request_context(): return A.url_for(rule.endpoint, **vals)
RULES = [r for r in A.app.url_map.iter_rules() if r.endpoint not in DANGER]
print("addresses:", len(RULES))

# ---------- 1. every page, every visitor ----------
def opened(role, prefix_ok):
    bad = []
    for r in RULES:
        if "GET" not in r.methods: continue
        A._fails.clear(); u = urls(r, 1); res = who[role].get(u)
        if res.status_code == 200 and not prefix_ok(r): bad.append(u)
    return bad
PUBLIC = {"home", "welcome", "login", "flogin", "register", "register_outside", "fregister", "forgot", "pay_qr", "healthz", "totp_reset_request"}
adm = lambda r: r.rule.startswith("/admin")
check("a guest can open only the public pages", not (b := opened("guest", lambda r: r.endpoint in PUBLIC)), b)
check("a student can open no admin or teacher page", not (b := opened("student", lambda r: not adm(r) and (r.endpoint in PUBLIC or not r.rule.startswith("/faculty")))), b)
check("a teacher can open no admin page", not (b := opened("faculty", lambda r: not adm(r))), b)
LOCKED_OUT = {"doubt", "notes_gen", "new"}
b = [r.endpoint for r in RULES if r.endpoint in LOCKED_OUT and "GET" in r.methods and who["locked"].get(urls(r, 1)).status_code == 200]
check("an unpaid student cannot open the paid pages", not b, b)

# ---------- 2. admin actions by anyone else ----------
bad = []
for role in ("guest", "student", "locked", "faculty"):
    for r in RULES:
        if adm(r) and "POST" in r.methods:
            A._fails.clear(); res = who[role].post(urls(r, 1), data={})
            if res.status_code != 404: bad.append((role, r.rule, res.status_code))
check("every admin action answers 404 to guests, students and teachers", not bad, bad)

# ---------- 3. hostile input: nothing may crash ----------
EVIL = ["", "0", "-1", "'; drop table users;--", "<script>alert(1)</script>", "\x00", "9" * 30, "‮😀".encode("utf-16", "surrogatepass").decode("utf-16"), "A" * 20000, "NaN", "[]", "{{7*7}}"]
FIELDS = sorted(set(re.findall(r"""(?:form|args|values|f)\.(?:get|getlist)\(\s*["'](\w+)["']""", "".join(open(os.path.join(A.app.root_path, n), encoding="utf-8").read() for n in os.listdir(A.app.root_path) if n.endswith(".py")))))
print("form fields:", len(FIELDS))
def sweep(role, method, n, value):
    bad = []
    for r in RULES:
        if method not in r.methods: continue
        if role != "admin" and adm(r): continue
        if r.endpoint in ("admin_purge", "device_remove") : continue
        A._fails.clear(); crash.clear(); u = urls(r, n)
        data = {k: value for k in FIELDS if k not in ("phrase",)}
        res = who[role].get(u, query_string=data if len(value) < 100 else {}) if method == "GET" else who[role].post(u, data=data)
        if res.status_code >= 500: bad.append((method, r.endpoint, n, value[:12], (crash or [""])[-1]))
    return bad
all_bad = []
for role in ("guest", "student", "faculty", "admin"):
    for n in (1, 0, BIG):
        all_bad += sweep(role, "GET", n, "")
    for v in EVIL[1:]: all_bad += sweep(role, "GET", 1, v)
    for v in EVIL: all_bad += sweep(role, "POST", 1, v)
    all_bad += sweep(role, "POST", BIG, "1")
seen = {(m, e, c[:60]): (m, e, n, v, c) for m, e, n, v, c in all_bad}
check("hostile input never causes a server error (%d kinds)" % len(EVIL), not seen, "\n   " + "\n   ".join(map(str, seen.values())))
check("users table survived the injection attempts", A.q("select count(*) n from users", one=True)["n"] >= 5)
bad = []
for r in RULES:      # files with the wrong content in every upload field
    if "POST" in r.methods and not adm(r):
        for role in ("student", "faculty"):
            A._fails.clear(); crash.clear()
            res = who[role].post(urls(r, 1), data={k: (io.BytesIO(b"\x00\xffnot a file"), "x.pdf") for k in ("shot", "file", "files", "id_card", "img", "photo", "syllabus", "qr")}, content_type="multipart/form-data")
            if res.status_code >= 500: bad.append((role, r.endpoint, crash[-1:]))
check("broken files never cause a server error", not bad, bad)

# ---------- 4. other people's records ----------
A.q("update users set pay_status='approved', access='free', suspended=false, class_id=? where id=?", (c1, s1)); A.q("update users set class_id=? where id=?", (c2, s2)); A.q("update classes set faculty_id=? where id=?", (f2, c2))
co = A.q("insert into courses(user_id,track,title,exam,days,plan,cards,topics,test) values(?,'college','SECRET-PLAN','Sem',1,'[{\"day\":1,\"title\":\"t\",\"topics\":[\"t\"]}]','[]','[]','[]')", (s2,), rid=True)
me1 = login("stu1", "AAAAAA") if who["student"].get("/dashboard").status_code != 200 else who["student"]
bad = []
for r in RULES:
    if "/course/<int:cid>" in r.rule or "<int:cid>" in r.rule and r.rule.startswith(("/test", "/analysis", "/retrain")):
        for m in r.methods & {"GET", "POST"}:
            A._fails.clear(); res = me1.open(urls(r, co).replace("/day/%d" % co, "/day/1"), method=m)
            if res.status_code == 200 or b"SECRET-PLAN" in res.data: bad.append((m, r.rule, res.status_code))
check("a student cannot open or change another student's plan, tests or analysis", not bad, bad)
fac1 = who["faculty"]; bad = []
before = A.q("select course, active, code from classes where id=?", (c2,), one=True)
for r in RULES:
    if r.rule.startswith("/faculty/class/<int:cid>"):
        for m in r.methods & {"GET", "POST"}:
            A._fails.clear(); res = fac1.open(urls(r, c2), method=m, data={"course": "HACKED", "title": "HACKED"} if m == "POST" else None)
            if res.status_code == 200: bad.append((m, r.rule))
check("a teacher cannot open or change another teacher's class", not bad and A.q("select course, active, code from classes where id=?", (c2,), one=True) == before, bad)

# ---------- 5. service pages ----------
g = client()
r = g.get("/healthz"); check("/healthz answers 200 with the database state", r.status_code == 200 and r.get_json() == {"ok": True}, r.data[:200])
r = A.app.test_client().get("/healthz"); check("/healthz works without any cookie (for uptime checkers)", r.status_code == 200)
r = g.get("/no-such-page"); check("an unknown page shows a friendly 404 page", r.status_code == 404 and b"GrowthPulse" in r.data and b"Traceback" not in r.data)
r = g.post("/login", data=b"x" * (17 * 1024 * 1024), content_type="application/octet-stream"); check("a too large upload is refused, not crashed", r.status_code in (302, 400, 413), r.status_code)
for url in ("/.env", "/app.py", "/static/../app.py", "/static/%2e%2e/core.py", "/data/", "/.git/config", "/render.yaml"):
    r = g.get(url); check("server file is not reachable: " + url, r.status_code in (302, 308, 400, 404) and b"DATABASE_URL" not in r.data)
print(f"\nALL {passed} CHECKS PASSED")
