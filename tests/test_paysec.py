"""Payment and admin protection: UTR and screenshot checks, double clicks, forged requests, admin sign-ins kept on the server, changed payment details."""
import html, io, os, re, sys, threading, time
os.environ["DATABASE_URL"] = os.environ.get("TEST_DATABASE_URL", "postgresql://postgres@localhost:55432/gp?sslmode=disable")
if not re.search(r"@(localhost|127\.0\.0\.1)(:\d+)?/", os.environ["DATABASE_URL"]):
    sys.exit("Refusing to run: these tests DELETE data. TEST_DATABASE_URL must be a local test database (localhost).")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__))); from gptest import SECRET, admin_in, pay_form
os.environ.update(SECRET_KEY="x" * 40, ADMIN_USER="adm", ADMIN_PASS="a-long-admin-pass", ADMIN_PATH="adminlogin", ADMIN_TOTP_SECRET=SECRET, ADMIN_ALERT_EMAIL="owner@x.in")
for k in ("GROQ_API_KEY", "BREVO_API_KEY", "SMTP_HOST"): os.environ.pop(k, None)
sys.path.insert(0, sys.argv[1] if len(sys.argv) > 1 else os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import app as A, core, twofa
A.app.config.update(TESTING=True, CSRF_OFF=True)
mails = []; core.send_mail = lambda to, s, b: mails.append((to, s, b))
passed = 0
def check(name, cond, info=""):
    global passed
    print(("PASS " if cond else "FAIL ") + name + (" -> %s" % (info,) if not cond else "")); assert cond, name; passed += 1; A._fails.clear()
def client():
    c = A.app.test_client(); c.set_cookie("gp_demo", "1"); return c
def one(s, a=()): return A.q(s, a, one=True)
def txt(r): return html.unescape(r.get_data(as_text=True))
fac = A.q("insert into users(name,email,phone,pw,role,pay_status,access,verified) values('F','f@x.in','9000000001','x','faculty','approved','staff',true)", rid=True)
cls = A.q("insert into classes(faculty_id,course,subjects,code) values(?,'BCom','[\"Accounts\"]','AAAAAA')", (fac,), rid=True)
pw = A.make_pw("secret1")
def student(name, n):
    uid = A.q("insert into users(name,email,phone,pw,role,class_id) values(?,?,?,?,'student',?)", (name, "s%d@x.in" % n, "910000000%d" % n, pw, cls), rid=True)
    c = client(); c.post("/login", data=dict(email="s%d@x.in" % n, password="secret1", class_code="AAAAAA")); return uid, c
EVIL = "Eve');alert(document.domain);//"
a, ca = student("Anu", 1); b, cb = student("Bala", 2); e, ce = student(EVIL, 3)
def pay(c, **k): A._fails.clear(); return txt(c.post("/pay", data=pay_form(**k), content_type="multipart/form-data", follow_redirects=True))
def pays(uid, st=None): return one("select count(*) n from payments where user_id=?" + (" and status='%s'" % st if st else ""), (uid,))["n"]
def pid(uid): return one("select id from payments where user_id=? order by id desc limit 1", (uid,))["id"]
def days(uid): return float(one("select coalesce(extract(epoch from (paid_until-localtimestamp))/86400,0) d from users where id=?", (uid,))["d"])

# ---------- 1. the student's side ----------
for bad in ("", "12345", "abcdefghijkl", "1234567890123", "１２３４５６７８９０１２"):
    check("payment without a correct UTR is refused: %r" % bad, "12-digit UTR" in pay(ca, utr=bad) and pays(a) == 0)
pay(ca, utr="4000 1111 2222", amount="1", months="12", status="approved", user_id=str(b))      # forged extra fields
row = one("select * from payments where user_id=?", (a,))
check("forged amount, months, status and user are ignored: own price, one month, waiting", (row["amount"], row["months"], row["status"], row["utr"]) == (A.PRICE, 1, "pending", "400011112222") and pays(b) == 0, dict(row, img=0))
check("a waiting payment opens nothing", ca.get("/doubt").status_code == 302)
check("a second payment while one is waiting is refused", "waiting for" in pay(ca) and pays(a) == 1)
def together(fn, n=8):
    gate = threading.Barrier(n); out = []
    def run(): gate.wait(); out.append(fn())
    ts = [threading.Thread(target=run) for _ in range(n)]; [t.start() for t in ts]; [t.join() for t in ts]; return out
def same_user(c):
    """Several browsers tabs of the same signed-in person."""
    x = A.app.test_client()
    for k in ("session", "gp_dev", "gp_demo"):
        if c.get_cookie(k): x.set_cookie(k, c.get_cookie(k).value)
    return x
cb.get("/dashboard"); together(lambda: same_user(cb).post("/pay", data=pay_form(), content_type="multipart/form-data").status_code)
check("8 payments sent in the same moment save only one", pays(b) == 1, pays(b))

# ---------- 2. the admin's side ----------
ad = client(); admin_in(ad, "a-long-admin-pass")
check("the owner gets an email about the admin sign-in", any(m[0] == "owner@x.in" and "signed in" in m[1] for m in (time.sleep(.3) or mails)))
t = txt(ad.get("/admin"))
check("admin sees the amount and the UTR", "400011112222" in t and "Approve only after you see" in t)
ad.get("/admin"); together(lambda: same_user(ad).post("/admin/%d/approve" % pid(a)).status_code)
check("8 approvals in the same moment add 30 days once", 29.9 < days(a) < 30.1, days(a))
check("the approval is in the audit log once, with amount and UTR", one("select count(*) n from audit_log where action='payment_approved' and detail like ?", ("%400011112222%",))["n"] == 1)
check("approving again says it was already decided", "already decided" in txt(ad.post("/admin/%d/approve" % pid(a), follow_redirects=True)) and days(a) < 30.1)
check("rejecting an approved payment changes nothing", "already decided" in txt(ad.post("/admin/%d/reject" % pid(a), follow_redirects=True)) and pays(a, "approved") == 1)
check("the paid pages are open now", ca.get("/doubt").status_code == 200)
check("an approved UTR cannot be used by anyone again", "already used" in pay(ce, utr="400011112222") and pays(e) == 0)
shot = pay_form()["shot"][0].getvalue()
pay(ca, utr="400011113333", shot=(io.BytesIO(shot), "s.png"))
check("the same screenshot and UTR from a second student is accepted but marked", pay(ce, utr="400011113333", shot=(io.BytesIO(shot), "s.png")) and pays(e, "pending") == 1)
t = txt(ad.get("/admin"))
check("admin is warned about the copied UTR and screenshot", "This UTR was also sent by Anu (pending)" in t and "The same screenshot file was also sent by Anu (pending)" in t)
ad.post("/admin/%d/approve" % pid(a)); r = txt(ad.post("/admin/%d/approve" % pid(e), follow_redirects=True))
check("the second payment with that UTR cannot be approved, even by mistake", "another payment with this UTR" in r and pays(e, "approved") == 0 and days(e) == 0)
check("renewing early added the month to the end", 59.8 < days(a) < 60.1, days(a))
ad.post("/admin/%d/reject" % pid(e)); check("a rejected student can send a new payment", pays(e, "rejected") == 1 and pay(ce) and pays(e, "pending") == 1)
check("a copied approved screenshot is refused", "already used" in pay(cb, shot=(io.BytesIO(shot), "s.png")) or pays(b, "pending") == 1)
ad.post("/admin/user/%d/revoke" % a); check("'Remove access' also ends the paid time", days(a) == 0 and ca.get("/doubt").status_code == 302)
check("screenshots are never kept by the browser", "no-store" in ad.get("/admin/file/%d" % pid(b)).headers["Cache-Control"])
check("a student cannot open a payment screenshot, not even the own one", cb.get("/admin/file/%d" % pid(b)).status_code == 404)
for url in ("/admin/%d/approve" % pid(b), "/admin/user/%d/grant" % b, "/admin/settings", "/admin/sessions/end", "/admin/reset", "/admin/viewas/%d" % a):
    check("a student cannot call " + url, cb.post(url, data={"upi": "thief@ybl", "code": twofa.now(SECRET)}).status_code == 404)

# ---------- 3. names cannot run code in the admin's browser ----------
raw = ad.get("/admin").get_data(as_text=True)
attrs = [html.unescape(x) for x in re.findall(r'onsubmit="([^"]*)"', raw) if "Eve" in x]
check("a student name with code in it stays plain text inside the admin buttons", len(attrs) >= 2 and all("Eve\\u0027);alert" in x for x in attrs), attrs)
src = "".join(open(os.path.join(A.app.root_path, "templates", f), encoding="utf-8").read() for f in os.listdir(os.path.join(A.app.root_path, "templates")))
left = [m for m in re.findall(r'on\w+="[^"]*\{\{([^}]*)\}\}[^"]*"', src) if "tojson" not in m and "url_for" not in m and "loop.index" not in m and "csrf_token()" not in m and not m.strip().startswith("[")]
check("no page puts unprotected text into a button script", not left, left)

# ---------- 4. payment details: only with a fresh authenticator code ----------
def upi(): return (one("select val from settings where key='pay_upi'") or {"val": None})["val"]
def save(c=None, **d): A._fails.clear(); return txt((c or ad).post("/admin/settings", data=dict({"name": "College", "phone": "9876543210", "upi": "college@ybl"}, **d), follow_redirects=True))
check("payment details without a code are not saved", "wrong or already-used" in save() and not upi())
check("a wrong code is not accepted", "wrong or already-used" in save(code="000000") and not upi())
A.q("delete from settings where key='admin_totp_step'"); code = twofa.now(SECRET)
check("with the right code they are saved", "settings saved" in save(code=code) and upi() == "college@ybl")
check("the same code does not work twice", "wrong or already-used" in save(upi="thief@ybl", code=code) and upi() == "college@ybl")
check("an impossible UPI ID is refused", "UPI ID does not look right" in save(upi="<b>x</b>", code="1"))
lg = one("select detail from audit_log where action='payment_settings_changed' order by id desc limit 1")["detail"]
check("old and new values are in the audit log, the code is not", "'' -> 'college@ybl'" in lg and code not in lg, lg)
check("no authenticator code is ever written to the audit log", one("select count(*) n from audit_log where detail like ?", ("%" + code + "%",))["n"] == 0)
time.sleep(.3); check("the owner gets an email about changed payment details", any("payment details changed" in m[1] and "college@ybl" in m[2] for m in mails))

# ---------- 5. admin sign-ins are kept on the server ----------
thief = same_user(ad)
check("a copied admin cookie works only while the sign-in is open", thief.get("/admin").status_code == 200)
ad.get("/adminlogout"); check("after log out the copied cookie is dead", thief.get("/admin").status_code == 404)
ad, ad2 = client(), client(); admin_in(ad, "a-long-admin-pass"); admin_in(ad2, "a-long-admin-pass")
t = txt(ad.get("/admin/security")); check("the security page lists both sign-ins", t.count("last used") == 2 and "this device" in t)
ad.post("/admin/sessions/end"); check("'Log out all others' ends the other one only", ad2.get("/admin").status_code == 404 and ad.get("/admin").status_code == 200)
A.q("update admin_sessions set last_seen = last_seen - interval '61 minutes'"); check("an admin page left alone for an hour is closed", ad.get("/admin").status_code == 404)
A._fails.clear(); admin_in(ad, "a-long-admin-pass"); os.environ["ADMIN_PASS"] = "another-long-pass"
check("a changed admin password ends every sign-in", ad.get("/admin").status_code == 404); os.environ["ADMIN_PASS"] = "a-long-admin-pass"
fake = client()
with fake.session_transaction() as s: s.update(admin=True, admin_at=time.time(), admin_tok="guess")
check("even a correctly signed cookie with an unknown key is refused", fake.get("/admin").status_code == 404)
c = client(); A._fails.clear()
for i in range(10):      # ten different networks, each with the right password, guess codes
    x = A.app.test_client(); x.set_cookie("gp_demo", "1"); h = {"X-Forwarded-For": "10.0.0.%d" % i}
    x.post("/adminlogin", data={"u": "adm", "p": "a-long-admin-pass"}, headers=h); x.post("/adminlogin", data={"code": "000000"}, headers=h)
x = A.app.test_client(); h = {"X-Forwarded-For": "10.0.1.1"}; x.post("/adminlogin", data={"u": "adm", "p": "a-long-admin-pass"}, headers=h)
A.q("delete from settings where key='admin_totp_step'"); x.post("/adminlogin", data={"code": twofa.now(SECRET)}, headers=h)
check("guessing admin codes from many networks is stopped after 10 tries", x.get("/admin", headers=h).status_code == 404)

# ---------- 6. shared college network ----------
bad = 0
for i in range(120): bad += client().post("/login", data=dict(email="nobody%d@x.in" % i, password="x")).status_code == 429
check("120 students logging in from one college address in a minute are not blocked", bad == 0, bad)
A._fails["net|127.0.0.1"] = [time.time()] * 150
check("but one address cannot try passwords without end", "Too many wrong attempts" in txt(client().post("/login", data=dict(email="s1@x.in", password="secret1", class_code="AAAAAA"))))
for i in range(60): r = client().post("/bot", json={"q": ""})
import routes_account as RA; RA.ai = lambda *a, **k: "ok"; A._fails.clear()
codes = [client().post("/bot", json={"q": "hi"}).status_code for _ in range(14)]
check("a visitor without an account cannot use up the AI", codes[0] == 200 and codes[-1] == 429)
csp = client().get("/welcome").headers["Content-Security-Policy"]
check("pages may not load scripts from or send data to other sites", "default-src 'self'" in csp and "connect-src 'self'" in csp and "script-src 'self' 'unsafe-inline';" in csp)
print(f"\nALL {passed} CHECKS PASSED")
