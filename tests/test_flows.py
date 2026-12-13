"""End-to-end checks for class-code verification, the ₹79 monthly plan, and that every redesigned page renders."""
import os, sys, io, re
os.environ["DATABASE_URL"] = os.environ.get("TEST_DATABASE_URL", "postgresql://postgres@localhost:55432/gp?sslmode=disable")
if not __import__("re").search(r"@(localhost|127\.0\.0\.1)(:\d+)?/", os.environ["DATABASE_URL"]):
    sys.exit("Refusing to run: these tests DELETE data. TEST_DATABASE_URL must be a local test database (localhost).")
os.environ.update(SECRET_KEY="t", ADMIN_USER="adm", ADMIN_PASS="pw"); os.environ.pop("GROQ_API_KEY", None)
os.environ.update(ADMIN_PATH="adminlogin", ADMIN_TOTP_SECRET="JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP"); sys.path.insert(0, os.path.dirname(os.path.abspath(__file__))); from gptest import admin_in
sys.path.insert(0, sys.argv[1] if len(sys.argv) > 1 else os.path.dirname(os.path.dirname(os.path.abspath(__file__))))      # project folder
import app as A
A.app.config["TESTING"] = True
A.app.config["CSRF_OFF"] = True     # CSRF has its own tests in test_security.py
passed = 0
def check(name, cond):
    global passed
    print(("PASS " if cond else "FAIL ") + name); assert cond, name; passed += 1
def client():
    A._fails.clear(); c = A.app.test_client(); c.set_cookie("gp_demo", "1"); return c
def flashes(r): return " ".join(re.findall(r"<span>([^<]*)</span></div>", r.get_data(as_text=True)))
def png():
    from PIL import Image
    b = io.BytesIO(); Image.new("RGB", (20, 20), "white").save(b, "PNG"); b.seek(0); return b

# ---- faculty: register, admin approves, creates a class ----
fc = client()
fc.post("/faculty/register", data=dict(name="Prof Rao", email="rao@gdc.in", phone="9000000001", password="secret1", confirm="secret1"))
adm = client(); admin_in(adm, "pw")
fid = A.q("select id from users where email='rao@gdc.in'", one=True)["id"]
adm.post(f"/admin/user/{fid}/approvefac")
r = fc.post("/faculty/login", data=dict(email="rao@gdc.in", password="secret1"), follow_redirects=True)
fc.post("/faculty/class/new", data={"course_0": "B.Com 2nd year", "subjects_0": ["Accounting", "Tally"]})
cls = A.q("select * from classes where faculty_id=?", (fid,), one=True); code = cls["code"]
check("faculty class created with code", bool(code))
r = fc.get("/faculty/classes"); check("faculty classes page renders", r.status_code == 200 and b"Stop new joining" in r.data and code.encode() in r.data)

# ---- student sign-up: code verification + one class per person ----
s1 = client()
r = s1.post("/register", data=dict(name="Anil Kumar", email="anil@x.in", phone="9111111111", class_code="WRONG9", password="secret1", confirm="secret1"), follow_redirects=True)
check("wrong class code rejected", A.q("select 1 from users where email='anil@x.in'", one=True) is None and b"class code was not found" in r.data)
r = s1.post("/register", data=dict(name="Anil Kumar", email="anil@x.in", phone="9111111111", class_code=code.lower(), password="secret1", confirm="secret1"), follow_redirects=True)
anil = A.q("select * from users where email='anil@x.in'", one=True)
check("valid class code (any case) creates student in that class", anil and anil["class_id"] == cls["id"])
s2 = client()
r = s2.post("/register", data=dict(name="Anil again", email="anil2@x.in", phone="9111111111", class_code=code, password="secret1", confirm="secret1"), follow_redirects=True)
check("same phone cannot open a second student account", A.q("select 1 from users where email='anil2@x.in'", one=True) is None and b"one class only" in r.data)
fc.post(f"/faculty/class/{cls['id']}/joining")
r = s2.post("/register", data=dict(name="Bala", email="bala@x.in", phone="9222222222", class_code=code, password="secret1", confirm="secret1"), follow_redirects=True)
check("closed class code rejects new students", A.q("select 1 from users where email='bala@x.in'", one=True) is None and b"closed" in r.data)
fc.post(f"/faculty/class/{cls['id']}/joining")
r = s2.post("/register", data=dict(name="Bala", email="bala@x.in", phone="9222222222", class_code=code, password="secret1", confirm="secret1"), follow_redirects=True)
check("reopened code accepts students", A.q("select 1 from users where email='bala@x.in'", one=True) is not None)

# ---- student login must use own class code ----
fc.post("/faculty/class/new", data={"course_0": "B.Sc 1st year", "subjects_0": ["Physics"]})
other = A.q("select code from classes where course='B.Sc 1st year'", one=True)["code"]
s3 = client()
r = s3.post("/login", data=dict(email="anil@x.in", password="secret1", class_code=other), follow_redirects=True)
check("login with another class's code is refused", b"does not match" in r.data)
r = s3.post("/login", data=dict(email="anil@x.in", password="secret1", class_code=""), follow_redirects=True)
check("login without code is refused for a student in a class", b"does not match" in r.data)
r = s3.post("/login", data=dict(email="anil@x.in", password="secret1", class_code=code), follow_redirects=True)
check("login with own class code works and lands on redesigned home", r.status_code == 200 and b"Hello Anil" in r.data and b"Your study activity" in r.data)

# ---- ₹79 monthly plan ----
r = s3.get("/course/1"); check("locked student is sent to the plan page", r.status_code == 302 and "/pay" in r.headers["Location"])
r = s3.get("/pay"); check("pay page shows ₹79", "₹79" in r.get_data(as_text=True))
s3.post("/pay", data={"shot": (png(), "s.png")}, content_type="multipart/form-data")
p = A.q("select * from payments where user_id=?", (anil["id"],), one=True)
check("payment stored with amount 79", p["amount"] == 79 and A.q("select pay_status from users where id=?", (anil["id"],), one=True)["pay_status"] == "pending")
r = s3.post("/pay", data={"shot": (png(), "s.png")}, content_type="multipart/form-data", follow_redirects=True)
check("second upload while one is pending is refused", A.q("select count(*) n from payments where user_id=?", (anil["id"],), one=True)["n"] == 1)
adm.post(f"/admin/{p['id']}/approve")
u = A.q("select pay_status, access, round(extract(epoch from paid_until - localtimestamp)/86400) d from users where id=?", (anil["id"],), one=True)
check("approval gives 30 days", u["pay_status"] == "approved" and u["access"] == "paid" and u["d"] == 30)
adm.post(f"/admin/{p['id']}/approve")
check("approving the same payment twice does not add more days", A.q("select round(extract(epoch from paid_until - localtimestamp)/86400) d from users where id=?", (anil["id"],), one=True)["d"] == 30)
s3.post("/pay", data={"shot": (png(), "s.png")}, content_type="multipart/form-data")
check("early renewal keeps the plan active", A.q("select pay_status from users where id=?", (anil["id"],), one=True)["pay_status"] == "approved")
p2 = A.q("select id from payments where user_id=? and status='pending'", (anil["id"],), one=True)
adm.post(f"/admin/{p2['id']}/approve")
check("renewal adds 30 days after the current end (60 total)", A.q("select round(extract(epoch from paid_until - localtimestamp)/86400) d from users where id=?", (anil["id"],), one=True)["d"] == 60)
r = s3.get("/doubt"); check("paid student can open features", r.status_code == 200)
r = s3.get("/dashboard"); check("home shows days left tile / no lock banner", b"Unlock everything" not in r.data)
A.q("update users set paid_until = localtimestamp - interval '1 day' where id=?", (anil["id"],))
r = s3.get("/doubt")
check("expired month locks features", r.status_code == 302 and "/pay" in r.headers["Location"] and A.q("select pay_status from users where id=?", (anil["id"],), one=True)["pay_status"] == "expired")
r = s3.get("/dashboard"); check("home shows 'plan has ended' banner", b"monthly plan has ended" in r.data)
s3.post("/pay", data={"shot": (png(), "s.png")}, content_type="multipart/form-data")
p3 = A.q("select id from payments where user_id=? and status='pending'", (anil["id"],), one=True)
adm.post(f"/admin/{p3['id']}/reject")
check("rejecting a renewal of an ended plan keeps it expired", A.q("select pay_status from users where id=?", (anil["id"],), one=True)["pay_status"] == "expired")
s3.post("/pay", data={"shot": (png(), "s.png")}, content_type="multipart/form-data")
p4 = A.q("select id from payments where user_id=? and status='pending'", (anil["id"],), one=True)
adm.post(f"/admin/{p4['id']}/approve")
check("renewing after expiry starts 30 days from today", A.q("select round(extract(epoch from paid_until - localtimestamp)/86400) d, pay_status from users where id=?", (anil["id"],), one=True)["d"] == 30)
# admin-given free access is never expired
bala = A.q("select id from users where email='bala@x.in'", one=True)["id"]
adm.post(f"/admin/user/{bala}/grant")
s4 = client(); s4.post("/login", data=dict(email="bala@x.in", password="secret1", class_code=code))
check("free-access student is not locked", s4.get("/doubt").status_code == 200)
# legacy one-time payers get 30 days at switch-over
A.q("insert into users(name,email,phone,pw,role,pay_status,access) values('Old','old@x.in','9333333333','x','student','approved','paid')")
A.init_db()
check("old ₹50 payers get 30 days from the switch-over", A.q("select round(extract(epoch from paid_until - localtimestamp)/86400) d from users where email='old@x.in'", one=True)["d"] == 30)
r = adm.get("/admin"); t = r.get_data(as_text=True)
check("admin shows money (79×3) and active plans", r.status_code == 200 and "₹237" in t and "Active monthly plans" in t)

# ---- heatmap + programmes on home ----
cid = A.q("insert into courses(user_id,track,title,exam,days,plan,cards,topics) values(?,?,?,?,?,?,?,?)", (anil["id"], "college", "Accounting", "Semester Exam", 3, '[{"day":1,"focus":["a"]},{"day":2,"focus":["b"]},{"day":3,"focus":["c"]}]', "[]", "[]"), rid=True)
A.q("insert into progress(course_id,day) values(?,1)", (cid,)); A.q("insert into chats(course_id,day,role,msg) values(?,1,'user','q'),(?,1,'user','q2')", (cid, cid))
r = s3.get("/dashboard"); t = r.get_data(as_text=True)
check("home: programme card with progress 1/3", "Accounting" in t and "1/3 days" in t and "Up next: Day 2" in t)
check("home: heatmap counts today's 3 actions and streak 1", "3 study actions on 1 day" in t and 'class="l2"' in t)

# ---- every main page renders with the new layout ----
for path, who in [("/", client()), ("/login", client()), ("/register", client()), ("/faculty/login", client()), ("/forgot", client()),
                  ("/pay", s3), ("/profile", s3), ("/doubt", s3), (f"/course/{cid}", s3), ("/new/college", s3), ("/admin/ai", adm), ("/welcome", client())]:
    r = who.get(path); t = r.get_data(as_text=True)
    check(f"{path} renders with new theme", r.status_code == 200 and ("#39FF14" in t or "acc" in t))
r = s3.get("/dashboard"); check("student pages have bottom navigation", b'class="bnav"' in r.data)
print(f"\nALL {passed} CHECKS PASSED")
