"""Part 14 acceptance checks that the feature suites do not already cover:
every route swept for role leaks (visitor / student / faculty), SQL injection, registration and login edge cases, device limit,
viewport + security headers on every page, and no error details leaking."""
import os, sys, re
os.environ["DATABASE_URL"] = os.environ.get("TEST_DATABASE_URL", "postgresql://postgres@localhost:55432/gp?sslmode=disable")
if not __import__("re").search(r"@(localhost|127\.0\.0\.1)(:\d+)?/", os.environ["DATABASE_URL"]):
    sys.exit("Refusing to run: these tests DELETE data. TEST_DATABASE_URL must be a local test database (localhost).")
os.environ.update(SECRET_KEY="x" * 40, ADMIN_USER="adm", ADMIN_PASS="a-long-admin-pass", MAX_DEVICES="2")
from gptest import SECRET, admin_in
os.environ.update(ADMIN_PATH="adminlogin", ADMIN_TOTP_SECRET=SECRET)
for k in ("GROQ_API_KEY", "BREVO_API_KEY", "SMTP_HOST", "SUPABASE_URL", "SUPABASE_SERVICE_KEY", "ADZUNA_APP_ID", "ADZUNA_APP_KEY", "JOOBLE_API_KEY"): os.environ.pop(k, None)
sys.path.insert(0, sys.argv[1] if len(sys.argv) > 1 else os.path.dirname(os.path.dirname(os.path.abspath(__file__))))      # project folder
import app as A
A.app.config.update(TESTING=True, CSRF_OFF=True)
passed = 0
def check(name, cond):
    global passed
    print(("PASS " if cond else "FAIL ") + name); assert cond, name; passed += 1; A._fails.clear()
def client():
    A._fails.clear(); c = A.app.test_client(); c.set_cookie("gp_demo", "1"); return c
def one(sql, a=()): return A.q(sql, a, one=True)
def txt(r): return r.get_data(as_text=True)

# ---------- set-up: a verified teacher with a class, plus a teacher of another class ----------
for n, e in (("Rao", "rao@gdc.in"), ("Devi", "devi@gdc.in")):
    A.q("insert into users(name,email,pw,role,verified) values (?,?,?,'faculty',true)", (n, e, A.make_pw("secret1")))
A.q("insert into classes(course, code, faculty_id) values ('B.Com Sem 1', 'ABC123', (select id from users where email='rao@gdc.in'))")
A.q("insert into classes(course, code, faculty_id) values ('B.Sc Sem 1', 'XYZ789', (select id from users where email='devi@gdc.in'))")
def reg(c, **k):
    d = dict(name="Anil Kumar", email="anil@x.in", phone="9876543210", class_code="abc 123", password="secret1", confirm="secret1"); d.update(k)
    return c.post("/register", data=d, follow_redirects=True)

# ================= registration =================
s1 = client(); r = reg(s1)
check("student registers with the class code (spaces / lower case allowed) and lands on home", r.status_code == 200 and one("select 1 from users where email='anil@x.in'"))
check("registration with a missing field is refused", "fill in every field" in txt(reg(client(), email="b@x.in", phone="9876500000", name="")))
check("invalid email is refused", "valid email" in txt(reg(client(), email="not-an-email", phone="9876500001")))
check("letters in the phone number are refused", "valid contact number" in txt(reg(client(), email="c@x.in", phone="98765abcde")))
check("password shorter than 6 is refused", "at least 6" in txt(reg(client(), email="d@x.in", phone="9876500002", password="abc", confirm="abc")))
check("passwords that do not match are refused", "do not match" in txt(reg(client(), email="e@x.in", phone="9876500003", confirm="other1")))
check("the same email cannot register twice (any case)", "already registered" in txt(reg(client(), email="ANIL@X.IN", phone="9876500004")) and one("select count(*) n from users where email='anil@x.in'")["n"] == 1)
check("the same phone cannot open a second account in another class", "already has a student account" in txt(reg(client(), email="f@x.in", class_code="XYZ789")))
A.q("insert into users(name,email,pw,role,verified) values ('New Prof','np@gdc.in',?, 'faculty', false)", (A.make_pw("secret1"),))
A.q("insert into classes(course, code, faculty_id) values ('Pending', 'PEN111', (select id from users where email='np@gdc.in'))")
check("an unapproved teacher's class code cannot be used yet", "was not found" in txt(reg(client(), email="g@x.in", phone="9876500005", class_code="PEN111")))
check("password is stored hashed, never as typed", not one("select 1 from users where pw='secret1'") and one("select pw from users where email='anil@x.in'")["pw"].startswith(("scrypt:", "pbkdf2:")))

# ================= logins =================
def slogin(c, email="anil@x.in", pw="secret1", code="ABC123"): return c.post("/login", data=dict(email=email, password=pw, class_code=code), follow_redirects=True)
check("student logs in with email in capitals", "Hello Anil" in txt(slogin(client(), email="Anil@X.in")))
check("wrong class code at login is refused", "does not match" in txt(slogin(client(), code="XYZ789")))
check("faculty account is sent to faculty login", "faculty account" in txt(client().post("/login", data=dict(email="rao@gdc.in", password="secret1", class_code="ABC123"), follow_redirects=True)))
_np = client(); _np.post("/faculty/login", data=dict(email="np@gdc.in", password="secret1"))
check("unapproved faculty only reach the verification page", "Pending Verification" in txt(_np.get("/faculty", follow_redirects=True)) and _np.get("/faculty/class/new").status_code == 302 and _np.get("/faculty/papers").headers["Location"].endswith("/verify"))
lk = client()
for _ in range(9): r = slogin(lk, pw="wrong-pass")
check("8 wrong passwords lock that email for 10 minutes", "Too many wrong attempts" in txt(r))
A._fails.clear(); A.q("delete from devices where user_id=(select id from users where email='anil@x.in')")
check("the lock does not stop the right person later (after the wait)", "Hello Anil" in txt(slogin(client())))
A.q("delete from devices where user_id=(select id from users where email='anil@x.in')")
d1, d2, d3 = client(), client(), client()
slogin(d1); slogin(d2); r = slogin(d3)
check("a third device is refused (2 devices per account)", "Hello Anil" not in txt(r) and one("select count(*) n from devices where user_id=(select id from users where email='anil@x.in')")["n"] == 2)
check("the first two devices stay signed in", d1.get("/dashboard").status_code == 200 and d2.get("/dashboard").status_code == 200)
A.q("update users set suspended=true where email='anil@x.in'")
check("a suspended student is signed out on the next page", d1.get("/dashboard").status_code in (302, 401, 403))
A.q("update users set suspended=false where email='anil@x.in'")

# ================= SQL injection =================
inj = ["' or '1'='1", "x' or 1=1 --", "'; drop table users; --", "\" or \"\"=\"", "%' --"]
for s in inj:
    r = client().post("/login", data=dict(email=s, password=s, class_code=s))
    check(f"login with {s!r} fails safely", r.status_code == 200 and "Hello" not in txt(r))
ad = client(); admin_in(ad, "a-long-admin-pass")
for s in inj:
    r = ad.get("/admin", query_string={"uq": s})
    check(f"admin search with {s!r} finds nothing and does not crash", r.status_code == 200 and "No user matches" in txt(r))
A.q("delete from devices where user_id=(select id from users where email='anil@x.in')"); st = client(); slogin(st)
check("student signed in for the next checks", st.get("/dashboard").status_code == 200)
for path in ("/opportunities", "/scholarships"):
    for s in inj:
        r = st.get(path, query_string={"q": s, "role": s, "city": s})
        check(f"{path} with {s!r} still works", r.status_code == 200 and "Traceback" not in txt(r))
check("the users table is still there after all of that", one("select count(*) n from users")["n"] >= 4)

# ================= every route, every role =================
def url_for_rule(rule):
    url = rule.rule
    for conv, arg in re.findall(r"<(?:(\w+):)?(\w+)>", url):
        val = "1" if conv in ("int",) else "x"
        url = re.sub(r"<(?:\w+:)?%s>" % arg, val, url)
    return url
rules = [r for r in A.app.url_map.iter_rules() if r.endpoint != "static"]
OPEN = A.OPEN_EP | {"login", "register", "register_outside", "flogin", "fregister", "faculty_register", "forgot", "home", "logout", "welcome", "privacy", "terms", "sw", "manifest", "healthz"}
anon_leaks, stud_leaks, fac_leaks, server_errors, no_viewport, no_headers = [], [], [], [], [], []
fc = client(); fc.post("/faculty/login", data=dict(email="rao@gdc.in", password="secret1"))
for rule in rules:
    url = url_for_rule(rule)
    priv_admin = url.startswith("/admin") or rule.endpoint.startswith("admin")
    priv_fac = url.startswith("/faculty/") and url not in ("/faculty/login", "/faculty/register")      # the two public faculty pages
    for who, c in (("visitor", client()), ("student", st), ("faculty", fc)):
        if "GET" in rule.methods:
            r = c.get(url)
            if r.status_code >= 500: server_errors.append(f"{who} GET {url} {r.status_code}")
            if r.status_code == 200 and r.mimetype == "text/html":
                body = txt(r)
                if 'name="viewport"' not in body and "<html" in body: no_viewport.append(url)
                if not (r.headers.get("X-Frame-Options") and r.headers.get("Content-Security-Policy") and r.headers.get("X-Content-Type-Options")): no_headers.append(url)
            if r.status_code == 200:
                if who != "admin" and priv_admin and rule.endpoint not in ("adminlogin", "adminlogout"): {"visitor": anon_leaks, "student": stud_leaks, "faculty": fac_leaks}[who].append("GET " + url)
                if who in ("visitor", "student") and priv_fac: {"visitor": anon_leaks, "student": stud_leaks}[who].append("GET " + url)
                if who == "visitor" and rule.endpoint not in OPEN and not priv_admin and not priv_fac and not url.startswith(("/static", "/file/")):
                    anon_leaks.append("GET " + url + " (" + rule.endpoint + ")")
        if "POST" in rule.methods and (priv_admin or priv_fac) and rule.endpoint not in ("adminlogin",):
            if who == "faculty" and priv_fac: continue
            before = one("select (select count(*) from users) u, (select count(*) from classes) c, (select count(*) from notifications) n, (select count(*) from opportunities) o")
            r = c.post(url, data={"x": "1", "title": "hack", "name": "hack", "subject": "hack"})
            after = one("select (select count(*) from users) u, (select count(*) from classes) c, (select count(*) from notifications) n, (select count(*) from opportunities) o")
            if r.status_code >= 500: server_errors.append(f"{who} POST {url} {r.status_code}")
            if r.status_code == 200 or before != after: {"visitor": anon_leaks, "student": stud_leaks, "faculty": fac_leaks}[who].append(f"POST {url} -> {r.status_code}")
print("routes swept:", len(rules))
check(f"visitors reach no private page or action ({len(rules)} routes)", not anon_leaks or print(anon_leaks))
check("students reach no faculty or admin page or action", not stud_leaks or print(stud_leaks))
check("faculty reach no admin page or action", not fac_leaks or print(fac_leaks))
check("no route crashes (500) for any role", not server_errors or print(server_errors))
check("every page has the phone viewport tag", not no_viewport or print(no_viewport))
check("every page sends the security headers", not no_headers or print(no_headers))

# ================= errors do not leak details =================
r = client().get("/this-does-not-exist")
check("unknown page is a plain 404", r.status_code == 404 and "Traceback" not in txt(r) and "werkzeug" not in txt(r).lower())
check("debug mode is off", not A.app.debug)
A.q("delete from devices where user_id=(select id from users where email='anil@x.in')"); st2 = client(); slogin(st2)      # the sweep above visited /logout
r = st2.get("/dashboard")
check("private pages are not cached on shared computers", r.status_code == 200 and "no-store" in (r.headers.get("Cache-Control") or ""))
A.q("delete from devices where user_id=(select id from users where email='anil@x.in')")
ck = client().post("/login", data=dict(email="anil@x.in", password="secret1", class_code="ABC123")).headers.getlist("Set-Cookie")
sess = [x for x in ck if x.startswith("session=")]
check("session cookie is HttpOnly and SameSite", sess and "HttpOnly" in sess[0] and "SameSite" in sess[0])

print(f"\nALL {passed} CHECKS PASSED", flush=True); os._exit(0)
