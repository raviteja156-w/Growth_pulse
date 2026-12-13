"""Notification system checks (Part 11): targeting, privacy, read state, preferences, dedupe, reminders, expiry, safety."""
import os, sys, re
os.environ["DATABASE_URL"] = os.environ.get("TEST_DATABASE_URL", "postgresql://postgres@localhost:55432/gp?sslmode=disable")
if not __import__("re").search(r"@(localhost|127\.0\.0\.1)(:\d+)?/", os.environ["DATABASE_URL"]):
    sys.exit("Refusing to run: these tests DELETE data. TEST_DATABASE_URL must be a local test database (localhost).")
os.environ.update(SECRET_KEY="x" * 40, ADMIN_USER="adm", ADMIN_PASS="a-long-admin-pass"); os.environ.pop("GROQ_API_KEY", None)
os.environ.update(ADMIN_PATH="adminlogin", ADMIN_TOTP_SECRET="JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP"); sys.path.insert(0, os.path.dirname(os.path.abspath(__file__))); from gptest import admin_in
sys.path.insert(0, sys.argv[1] if len(sys.argv) > 1 else os.path.dirname(os.path.dirname(os.path.abspath(__file__))))      # project folder
import app as A, notifications as N
A.app.config.update(TESTING=True, CSRF_OFF=True)
passed = 0
def check(name, cond):
    global passed
    print(("PASS " if cond else "FAIL ") + name); assert cond, name; passed += 1
def client():
    A._fails.clear(); c = A.app.test_client(); c.set_cookie("gp_demo", "1"); return c
def user(email): return A.q("select * from users where email=?", (email,), one=True)
def fresh(c):
    with c.session_transaction() as s: s.pop("nc", None)
def titles(email): return [n["title"] for n in N.visible(A.me.__globals__["q"]("select * from users where email=?", (email,), one=True))]

# ---- setup: 2 faculty, 3 classes, students ----
adm = client(); admin_in(adm, "a-long-admin-pass")
fac = {}
for nm, em in (("Prof Rao", "rao@gdc.in"), ("Prof Devi", "devi@gdc.in")):
    c = client(); c.post("/faculty/register", data=dict(name=nm, email=em, phone="90000000%02d" % len(fac), password="secret1", confirm="secret1"))
    adm.post(f"/admin/user/{user(em)['id']}/approvefac")
    c.post("/faculty/login", data=dict(email=em, password="secret1")); fac[em] = c
check("approved faculty gets an 'account approved' notification", "Your faculty account is approved" in [n["title"] for n in N.visible(user("rao@gdc.in"))])
fac["rao@gdc.in"].post("/faculty/class/new", data={"course_0": "B.Com 2nd year", "subjects_0": ["Accounting"]})
fac["rao@gdc.in"].post("/faculty/class/new", data={"course_0": "B.Com 3rd year", "subjects_0": ["Tax"]})
fac["devi@gdc.in"].post("/faculty/class/new", data={"course_0": "B.Sc 1st year", "subjects_0": ["Physics"]})
cls = {r["course"]: r for r in A.q("select * from classes")}
stu = {}
for i, (nm, course) in enumerate((("Anil", "B.Com 2nd year"), ("Bala", "B.Com 2nd year"), ("Chitra", "B.Com 3rd year"), ("Deepa", "B.Sc 1st year"))):
    c = client(); em = nm.lower() + "@x.in"
    c.post("/register", data=dict(name=nm, email=em, phone="91111111%02d" % i, class_code=cls[course]["code"], password="secret1", confirm="secret1")); stu[nm] = c
    A.q("update users set pay_status='approved', access='free' where email=?", (em,))
rao_t = [n["title"] for n in N.visible(user("rao@gdc.in"))]
check("faculty is told when a student joins their class", "Anil joined B.Com 2nd year" in rao_t and "Chitra joined B.Com 3rd year" in rao_t)
check("other faculty are not told about those students", not any("joined" in t for t in [n["title"] for n in N.visible(user("devi@gdc.in"))] if "Deepa" not in t))
check("new student gets a welcome notification", "Welcome to GrowthPulse" in [n["title"] for n in N.visible(user("anil@x.in"))])

# ---- admin targeting ----
before = A.q("select count(*) n from notifications", one=True)["n"]
adm.post("/admin/notify", data=dict(title="Exam timetable out", body="See the notice board.", audience="students", days="30"))
check("an announcement to all students is ONE row (not one per student)", A.q("select count(*) n from notifications", one=True)["n"] == before + 1)
check("all students see a 'students' announcement", all("Exam timetable out" in [n["title"] for n in N.visible(user(e))] for e in ("anil@x.in", "chitra@x.in", "deepa@x.in")))
check("faculty do not see a 'students' announcement", "Exam timetable out" not in [n["title"] for n in N.visible(user("rao@gdc.in"))])
adm.post("/admin/notify", data=dict(title="Staff meeting", audience="faculty"))
check("'faculty' announcement reaches faculty only", "Staff meeting" in [n["title"] for n in N.visible(user("devi@gdc.in"))] and "Staff meeting" not in [n["title"] for n in N.visible(user("anil@x.in"))])
adm.post("/admin/notify", data=dict(title="B.Com fee notice", audience="course", course="B.Com 2nd year"))
check("course announcement reaches only that course", "B.Com fee notice" in [n["title"] for n in N.visible(user("bala@x.in"))] and "B.Com fee notice" not in [n["title"] for n in N.visible(user("chitra@x.in"))] and "B.Com fee notice" not in [n["title"] for n in N.visible(user("deepa@x.in"))])
adm.post("/admin/notify", data=dict(title="Lab moved", audience="class", class_id=str(cls["B.Sc 1st year"]["id"])))
check("class announcement reaches only that class", "Lab moved" in [n["title"] for n in N.visible(user("deepa@x.in"))] and "Lab moved" not in [n["title"] for n in N.visible(user("anil@x.in"))])
adm.post("/admin/notify", data=dict(title="Everyone: holiday", audience="all"))
check("'everyone' reaches students and faculty", "Everyone: holiday" in [n["title"] for n in N.visible(user("anil@x.in"))] and "Everyone: holiday" in [n["title"] for n in N.visible(user("rao@gdc.in"))])
adm.post("/admin/notify", data=dict(title="Bad link", audience="all", link="javascript:alert(1)"))
adm.post("/admin/notify", data=dict(title="Bad link 2", audience="all", link="//evil.example.com/x"))
check("outside / javascript links are dropped", A.q("select count(*) n from notifications where title like ? and link=''", ("Bad link%",), one=True)["n"] == 2)
adm.post("/admin/notify", data=dict(title="<script>alert(1)</script>", audience="students"))
r = stu["Anil"].get("/notifications"); t = r.get_data(as_text=True)
check("notification text is escaped (no script injection)", "<script>alert(1)</script>" not in t and "&lt;script&gt;" in t)
check("admin announcements page renders", adm.get("/admin/notify").status_code == 200)

# ---- faculty class announcements ----
rao = fac["rao@gdc.in"]
rao.post(f"/faculty/class/{cls['B.Com 2nd year']['id']}/announce", data=dict(title="Internal test Monday", body="Unit 2", days="7"))
check("faculty announcement reaches students of that class", "Internal test Monday" in [n["title"] for n in N.visible(user("bala@x.in"))])
check("...and not other classes of the same faculty", "Internal test Monday" not in [n["title"] for n in N.visible(user("chitra@x.in"))])
r = fac["devi@gdc.in"].post(f"/faculty/class/{cls['B.Com 2nd year']['id']}/announce", data=dict(title="Hijack"))
check("faculty cannot announce to another faculty's class", r.status_code == 404 and A.q("select 1 from notifications where title='Hijack'", one=True) is None)
r = stu["Anil"].post(f"/faculty/class/{cls['B.Com 2nd year']['id']}/announce", data=dict(title="Student spam"))
check("students cannot send class announcements", A.q("select 1 from notifications where title='Student spam'", one=True) is None)
check("students cannot open the admin announcements page", stu["Anil"].get("/admin/notify").status_code == 404 and stu["Anil"].post("/admin/notify", data=dict(title="x", audience="all")).status_code == 404)
rao.post(f"/faculty/class/{cls['B.Com 2nd year']['id']}/announce", data=dict(title="Internal test Monday", body="Unit 2", days="7"))
check("the same announcement sent twice is stored once", A.q("select count(*) n from notifications where title='Internal test Monday'", one=True)["n"] == 1)
check("faculty dashboard shows sent announcements", b"Internal test Monday" in rao.get("/faculty/classes").data)
check("faculty announcement is in the audit log", A.q("select 1 from audit_log where action='faculty_announce'", one=True) is not None)

# ---- read state, bell, privacy ----
anil = stu["Anil"]; fresh(anil)
n0 = N.unread_count(user("anil@x.in"))
r = anil.get("/dashboard"); t = r.get_data(as_text=True)
check("bell shows the unread count (%d)" % n0, n0 > 0 and 'class="nbadge"' in t)
check("home page shows unread notices", "Internal test Monday" in t or "Everyone: holiday" in t)
nid = A.q("select id from notifications where title='B.Com fee notice'", one=True)["id"]
r = anil.post(f"/notifications/{nid}/open")
check("opening marks one notification read", N.unread_count(user("anil@x.in")) == n0 - 1 and r.status_code == 302)
welcome_bala = A.q("select id from notifications where dedupe_key=?", ("welcome:%d" % user("bala@x.in")["id"],), one=True)["id"]
check("a student cannot open another student's personal notification", anil.post(f"/notifications/{welcome_bala}/open").status_code == 404)
lab = A.q("select id from notifications where title='Lab moved'", one=True)["id"]
check("a student cannot open another class's notification", anil.post(f"/notifications/{lab}/open").status_code == 404)
anil.post("/notifications/read-all")
check("mark all read sets unread to 0 without creating rows", N.unread_count(user("anil@x.in")) == 0)
fresh(anil); check("bell disappears after mark all read", 'class="nbadge"' not in anil.get("/dashboard").get_data(as_text=True))
nts = A.q("select id from notifications where title='Internal test Monday'", one=True)["id"]
seen = A.q("select n.id, (select count(*) from users s where s.class_id=n.class_id and (s.notif_read_before >= n.created or exists (select 1 from notification_reads r where r.notification_id=n.id and r.user_id=s.id))) c from notifications n where n.id=?", (nts,), one=True)["c"]
check("faculty 'seen by' counts students who used mark all read", seen == 1)
check("unread filter + page render", anil.get("/notifications?f=unread").status_code == 200 and anil.get("/notifications?f=class").status_code == 200)

# ---- preferences ----
bala = stu["Bala"]
bala.post("/notifications/prefs", data={"on": ["announcement", "plan"]})      # turns 'class' off
check("muting faculty messages hides them", "Internal test Monday" not in [n["title"] for n in N.visible(user("bala@x.in"))])
rao.post(f"/faculty/class/{cls['B.Com 2nd year']['id']}/announce", data=dict(title="URGENT: exam room changed", important="1"))
check("important messages still reach students who muted them", "URGENT: exam room changed" in [n["title"] for n in N.visible(user("bala@x.in"))])
bala.post("/notifications/prefs", data={"on": []})
check("payment and account notices cannot be muted", user("bala@x.in")["notif_off"] == "announcement,class,plan,opportunity,joins")

# ---- payments + plan reminders + dedupe ----
import io
from PIL import Image
def png():
    b = io.BytesIO(); Image.new("RGB", (20, 20), "white").save(b, "PNG"); b.seek(0); return b
A.q("update users set pay_status='none', access='' where email='chitra@x.in'")
chitra = stu["Chitra"]; chitra.post("/pay", data={"shot": (png(), "s.png")}, content_type="multipart/form-data")
pid = A.q("select id from payments where user_id=?", (user("chitra@x.in")["id"],), one=True)["id"]
adm.post(f"/admin/{pid}/approve"); adm.post(f"/admin/{pid}/approve")
check("approved payment notifies the student once", A.q("select count(*) n from notifications where user_id=? and kind='payment'", (user("chitra@x.in")["id"],), one=True)["n"] == 1)
A.q("update users set paid_until = localtimestamp + interval '2 days' where email='chitra@x.in'")
for _ in range(3):
    with chitra.session_transaction() as s: s["nr"] = 0
    chitra.get("/dashboard")
check("plan ending in 2 days -> one reminder, not repeated", A.q("select count(*) n from notifications where user_id=? and kind='plan'", (user("chitra@x.in")["id"],), one=True)["n"] == 1)
A.q("update users set paid_until = localtimestamp - interval '1 day' where email='chitra@x.in'")
with chitra.session_transaction() as s: s["nr"] = 0
chitra.get("/dashboard")
check("ended plan -> important 'plan has ended' notice", A.q("select important from notifications where user_id=? and title='Your monthly plan has ended'", (user("chitra@x.in")["id"],), one=True)["important"] is True)

# ---- expiry clean-up ----
A.q("update notifications set expires = localtimestamp - interval '3 days' where title='B.Com fee notice'")
check("expired notifications are hidden at once", "B.Com fee notice" not in [n["title"] for n in N.visible(user("bala@x.in"))])
N.cleanup()
check("clean-up deletes expired notifications and their read rows", A.q("select count(*) n from notifications where title='B.Com fee notice'", one=True)["n"] == 0 and A.q("select count(*) n from notification_reads where notification_id=?", (nid,), one=True)["n"] == 0)
adm.post("/admin/notify/%d/delete" % A.q("select id from notifications where title='Staff meeting'", one=True)["id"])
check("admin can remove an announcement", A.q("select 1 from notifications where title='Staff meeting'", one=True) is None)
check("RLS is on for the new tables", all(r["relrowsecurity"] for r in A.q("select relrowsecurity from pg_class where relname in ('notifications','notification_reads')")))
print(f"\nALL {passed} CHECKS PASSED")
