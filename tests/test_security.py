"""Security checks: RLS lock-down, CSRF, headers, admin login, role separation, uploads, rate limits, audit log."""
import os, sys, io, re, time
os.environ["DATABASE_URL"] = os.environ.get("TEST_DATABASE_URL", "postgresql://postgres@localhost:55432/gp?sslmode=disable")
if not __import__("re").search(r"@(localhost|127\.0\.0\.1)(:\d+)?/", os.environ["DATABASE_URL"]):
    sys.exit("Refusing to run: these tests DELETE data. TEST_DATABASE_URL must be a local test database (localhost).")
os.environ.update(SECRET_KEY="x" * 40, ADMIN_USER="adm", ADMIN_PASS="a-long-admin-pass")
os.environ.update(ADMIN_PATH="adminlogin", ADMIN_TOTP_SECRET="JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP"); sys.path.insert(0, os.path.dirname(os.path.abspath(__file__))); from gptest import admin_in
os.environ.pop("GROQ_API_KEY", None)
sys.path.insert(0, sys.argv[1] if len(sys.argv) > 1 else os.path.dirname(os.path.dirname(os.path.abspath(__file__))))      # project folder
import app as A, security as S
A.app.config["TESTING"] = True
@A.app.route("/_ip_probe")
def _ip_probe(): return A.client_ip()
A.OPEN_EP.add("_ip_probe")
passed = 0
def check(name, cond):
    global passed
    print(("PASS " if cond else "FAIL ") + name); assert cond, name; passed += 1
def client():
    c = A.app.test_client(); c.set_cookie("gp_demo", "1"); return c
def tok(c):
    return re.search(r'name="csrf-token" content="([^"]+)"', c.get("/welcome").get_data(as_text=True)).group(1)
def post(c, url, data=None, **kw):
    d = dict(data or {}); d["_csrf"] = tok(c); return c.post(url, data=d, **kw)
def png():
    from PIL import Image
    b = io.BytesIO(); Image.new("RGB", (20, 20), "white").save(b, "PNG"); b.seek(0); return b

# ---------- 1. database lock-down ----------
A.q("do $$ begin if not exists (select 1 from pg_roles where rolname='anon') then create role anon; end if; end $$")
A.q("grant usage on schema public to anon"); A.q("grant select on all tables in schema public to anon")
S.lock_down(A.pool)
st = S.rls_status()
check("RLS is on for every table (%d tables)" % st["total"], st["total"] >= 15 and not st["off"])
try:
    A.q("set role anon; select count(*) from users"); leaked = True
except Exception: leaked = False
finally:
    try: A.q("reset role")
    except Exception: pass
check("public 'anon' role can no longer read users", not leaked)
check("app (table owner) still reads users", A.q("select count(*) n from users", one=True) is not None)

# ---------- 2. CSRF ----------
c = client()
r = c.get("/login?from=gdc"); t = r.get_data(as_text=True)
check("every POST form gets a hidden CSRF token", 'name="_csrf"' in t)
A.q("insert into users(name,email,phone,pw,role) values('Vic','vic@x.in','9444444444',?,'student')", (A.make_pw("secret1"),))
r = c.post("/login", data=dict(email="vic@x.in", password="secret1"))
check("login POST without token is refused", "uid" not in (c.get_cookie and {}) and A.q("select count(*) n from devices d join users u on u.id=d.user_id where u.email='vic@x.in'", one=True)["n"] == 0)
r = c.post("/login", data=dict(email="vic@x.in", password="secret1", _csrf="forged"))
check("login POST with a wrong token is refused", A.q("select count(*) n from devices d join users u on u.id=d.user_id where u.email='vic@x.in'", one=True)["n"] == 0)
r = post(c, "/login", dict(email="vic@x.in", password="secret1"))
check("login POST with the real token works", r.status_code == 302 and "/dashboard" in r.headers["Location"])
r = c.post("/bot", json={"q": "hi"})
check("chat bot JSON without token header gets 400", r.status_code == 400)
r = c.post("/bot", json={"q": "hi"}, headers={"X-CSRF-Token": tok(c)})
check("chat bot with token header is accepted", r.status_code == 200)
r = c.post("/demo-done", headers={"X-CSRF-Token": tok(c)}); check("demo-done fetch works with header", r.status_code == 200)
other = client()
check("a token from another browser session does not work", other.post("/login", data=dict(email="vic@x.in", password="secret1", _csrf=tok(c))).headers.get("Location", "").find("dashboard") < 0)

# ---------- 3. headers / cookies ----------
r = c.get("/dashboard"); h = r.headers
check("security headers set", h.get("X-Content-Type-Options") == "nosniff" and h.get("X-Frame-Options") == "SAMEORIGIN" and "frame-ancestors" in h.get("Content-Security-Policy", ""))
check("private pages are not cached", "no-store" in h.get("Cache-Control", ""))
check("session cookie is HttpOnly + SameSite=Lax", A.app.config["SESSION_COOKIE_HTTPONLY"] and A.app.config["SESSION_COOKIE_SAMESITE"] == "Lax")
r = client().get("/", headers={"X-Forwarded-Proto": "https"}, base_url="http://localhost")
check("HSTS sent when served over https behind the proxy", "max-age" in r.headers.get("Strict-Transport-Security", ""))

# ---------- 4. client IP cannot be forged ----------
ip = client().get("/_ip_probe", headers={"X-Forwarded-For": "6.6.6.6, 9.9.9.9"}).get_data(as_text=True)
check("forged first X-Forwarded-For value is ignored (uses proxy's entry)", ip == "9.9.9.9")

# ---------- 5. admin login ----------
A._fails.clear()
ad = client()
for i in range(5): post(ad, "/adminlogin", {"u": "adm", "p": "wrong"})
r = post(ad, "/adminlogin", {"u": "adm", "p": "a-long-admin-pass"}, follow_redirects=True)
check("admin login locked after 5 wrong tries (even with right password)", b"Too many wrong attempts" in r.data)
check("failed admin logins are in the audit log", A.q("select count(*) n from audit_log where action='admin_login_failed'", one=True)["n"] >= 5)
A._fails.clear()
r = admin_in(ad, "a-long-admin-pass", post)
check("admin login works after the wait (password + authenticator code)", r.status_code == 302 and ad.get("/admin").status_code == 200)
with ad.session_transaction() as s_: s_["admin_at"] = time.time() - 9 * 3600
check("admin session expires after 8 hours", ad.get("/admin").status_code == 404)
A._fails.clear(); admin_in(ad, "a-long-admin-pass", post)
r = ad.get("/admin/security"); t = r.get_data(as_text=True)
check("admin security page shows lock-down + audit log", r.status_code == 200 and "Locked" in t and "admin_login" in t)

# ---------- 6. role separation ----------
stu = c      # logged-in student 'Vic'
check("student cannot open admin dashboard (looks like it does not exist)", stu.get("/admin").status_code == 404)
check("student cannot approve payments (404)", post(stu, "/admin/1/approve").status_code == 404)
check("student cannot change users (404)", post(stu, "/admin/user/1/grant").status_code == 404)
check("student cannot see payment screenshots (404)", stu.get("/admin/file/1").status_code == 404)
check("student cannot open admin security page", stu.get("/admin/security").status_code == 404)
check("student cannot open faculty dashboard", "/dashboard" in stu.get("/faculty").headers.get("Location", ""))
check("student cannot toggle a class code", post(stu, "/faculty/class/1/joining").status_code == 302 and True)
vic = A.q("select id from users where email='vic@x.in'", one=True)["id"]
A.q("update users set pay_status='approved', access='free' where id=?", (vic,))
A.q("insert into users(name,email,phone,pw,role,pay_status,access) values('Owner','own@x.in','9555555555','x','student','approved','free')")
own = A.q("select id from users where email='own@x.in'", one=True)["id"]
cid = A.q("insert into courses(user_id,track,title,exam,days,plan,cards,topics) values(?,?,?,?,?,?,?,?)", (own, "college", "Private plan", "Sem", 1, '[{"day":1}]', "[]", "[]"), rid=True)
r = stu.get(f"/course/{cid}")
check("student cannot open another student's course", r.status_code in (302, 404) and b"Private plan" not in r.data)
check("student cannot read another student's analysis", b"Private plan" not in stu.get(f"/analysis/{cid}").data)

# ---------- 7. profile + uploads ----------
A._fails.clear()
r = post(stu, "/profile", dict(name="Vic", phone="9555555555", profession="", goal=""), follow_redirects=True)
check("profile cannot take another student's phone number", A.q("select phone from users where id=?", (vic,), one=True)["phone"] == "9444444444")
A.q("update users set pay_status='none', access='' where id=?", (vic,))
fake = io.BytesIO(b"<script>alert(1)</script>")
post(stu, "/pay", {"shot": (fake, "evil.png"), "utr": "400000000001"}, content_type="multipart/form-data")
check("a non-image renamed to .png is not stored", A.q("select count(*) n from payments where user_id=?", (vic,), one=True)["n"] == 0)
post(stu, "/pay", {"shot": (png(), "ok.png"), "utr": "400000000002"}, content_type="multipart/form-data")
check("a real screenshot is stored", A.q("select count(*) n from payments where user_id=?", (vic,), one=True)["n"] == 1)

# ---------- 8. rate limits ----------
A._fails.clear(); A.q("update users set pay_status='approved', access='free' where id=?", (vic,))
codes = [post(stu, "/doubt", {"question": "what is ledger %d" % i}, follow_redirects=True) for i in range(8)]
check("AI actions limited to 6 per minute per student", b"asking the AI very fast" in codes[-1].data and b"asking the AI very fast" not in codes[0].data)
A._fails.clear()
for i in range(41): stu.get("/welcome") and stu.post("/checkin", data={"mood": "Good", "_csrf": tok(stu)})
check("general POST flood is cut off at 40 per minute", stu.post("/checkin", data={"mood": "Good", "_csrf": tok(stu)}).status_code == 429)
A._fails.clear()

# ---------- 9. audit log content ----------
check("admin approvals and student plan actions are audited", A.q("select count(*) n from audit_log where action in ('pay','profile')", one=True)["n"] >= 2)
leak = A.q("select count(*) n from audit_log where detail ilike ? or detail ilike ? or detail ilike ?", ("%secret1%", "%a-long-admin-pass%", "%\_csrf%"), one=True)["n"]
check("no passwords or tokens in the audit log", leak == 0)
print(f"\nALL {passed} CHECKS PASSED")
