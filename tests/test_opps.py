"""Phase 6 checks: opportunities (posting, moderation, expiry, bookmarks, reminders, reports), scholarship checker (nothing stored),
question bank + daily challenge + leaderboard, hubs, personal tracker, permissions."""
import os, sys, json, datetime as dt
os.environ["DATABASE_URL"] = os.environ.get("TEST_DATABASE_URL", "postgresql://postgres@localhost:55432/gp?sslmode=disable")
if not __import__("re").search(r"@(localhost|127\.0\.0\.1)(:\d+)?/", os.environ["DATABASE_URL"]):
    sys.exit("Refusing to run: these tests DELETE data. TEST_DATABASE_URL must be a local test database (localhost).")
os.environ.update(SECRET_KEY="x" * 40, ADMIN_USER="adm", ADMIN_PASS="a-long-admin-pass"); os.environ.pop("GROQ_API_KEY", None)
os.environ.update(ADMIN_PATH="adminlogin", ADMIN_TOTP_SECRET="JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP"); sys.path.insert(0, os.path.dirname(os.path.abspath(__file__))); from gptest import admin_in
sys.path.insert(0, sys.argv[1] if len(sys.argv) > 1 else os.path.dirname(os.path.dirname(os.path.abspath(__file__))))      # project folder
import app as A, opportunities as OP, notifications as N
A.app.config.update(TESTING=True, CSRF_OFF=True)
passed = 0
def check(name, cond):
    global passed
    print(("PASS " if cond else "FAIL ") + name); assert cond, name; passed += 1; A._fails.clear()
def client():
    A._fails.clear(); c = A.app.test_client(); c.set_cookie("gp_demo", "1"); return c
def user(e): return A.q("select * from users where email=?", (e,), one=True)
def one(sql, a=()): return A.q(sql, a, one=True)
def titles(e): return [n["title"] for n in N.visible(user(e))]
def txt(r): return r.get_data(as_text=True)
D = lambda n: (dt.date.today() + dt.timedelta(days=n)).isoformat()

adm = client(); admin_in(adm, "a-long-admin-pass")
fac = client(); fac.post("/faculty/register", data=dict(name="Prof Rao", email="rao@gdc.in", phone="9000000001", password="secret1", confirm="secret1"))
adm.post(f"/admin/user/{user('rao@gdc.in')['id']}/approvefac"); fac.post("/faculty/login", data=dict(email="rao@gdc.in", password="secret1"))
fac.post("/faculty/class/new", data={"course_0": "B.Com CA 2nd year", "subjects_0": ["Python Programming"]}); cls = one("select * from classes")
def student(nm, em, ph):
    c = client(); c.post("/register", data=dict(name=nm, email=em, phone=ph, class_code=cls["code"], password="secret1", confirm="secret1"))
    A.q("update users set pay_status='approved', access='free' where email=?", (em,)); return c
anil = student("Anil Kumar", "anil@x.in", "9111111101"); bala = student("Bala Reddy", "bala@x.in", "9111111102")
ANIL = user("anil@x.in")["id"]

# ---------- opportunities ----------
r = adm.post("/admin/opportunities", data=dict(act="save", kind="job", title="Bad link job", link="javascript:alert(1)"), follow_redirects=True)
check("links that are not http(s) are refused", "official link" in txt(r) and one("select count(*) n from opportunities")["n"] == 0)
adm.post("/admin/opportunities", data=dict(act="save", kind="internship", title="Data entry internship <script>x</script>", org="TS Govt", link="https://example.gov.in/intern", deadline=D(20), notify="1"))
o1 = one("select * from opportunities")
check("admin post goes live, checked today, students notified", o1["status"] == "approved" and o1["last_verified"] == dt.date.today() and any(t.startswith("New internship") for t in titles("anil@x.in"))
      and not any(t.startswith("New internship") for t in titles("rao@gdc.in")))
t = txt(anil.get("/opportunities"))
check("students see it; HTML in titles is escaped", "Data entry internship" in t and "<script>x</script>" not in t and "example.gov.in" in t)
adm.post("/admin/opportunities", data=dict(act="save", kind="job", title="Old walk-in", link="https://ex.com/a", deadline=D(-1)))
old = one("select id from opportunities where title='Old walk-in'")["id"]
check("opportunities past their deadline are hidden", "Old walk-in" not in txt(anil.get("/opportunities")) and anil.get(f"/opportunities/{old}").status_code == 404)
check("filter by type and search work", "Data entry" not in txt(anil.get("/opportunities?kind=job")) and "Data entry" in txt(anil.get("/opportunities?s=TS+Govt")))
r = anil.get(f"/opportunities/{o1['id']}")
check("detail page links only to the official site with a safety note", 'href="https://example.gov.in/intern"' in txt(r) and "Never pay money" in txt(r))

anil.post("/opportunities/suggest", data=dict(kind="hackathon", title="Smart city hackathon", link="https://hack.example.org", deadline=D(10)))
sg = one("select * from opportunities where title='Smart city hackathon'")
check("student suggestion waits for approval", sg["status"] == "pending" and "Smart city" not in txt(bala.get("/opportunities")) and bala.get(f"/opportunities/{sg['id']}").status_code == 404)
for i in range(3): anil.post("/opportunities/suggest", data=dict(kind="job", title="Spam suggestion %d" % i, link="https://ex.com/%d" % i))
check("students can suggest at most 3 per day", one("select count(*) n from opportunities where created_role='student'")["n"] == 3)
check("faculty can review student suggestions", "Smart city hackathon" in txt(fac.get("/faculty/opportunities?st=pending")))
fac.post("/faculty/opportunities", data=dict(act="approve", oid=sg["id"]))
check("approved suggestion goes live and the student is told", one("select status from opportunities where id=?", (sg["id"],))["status"] == "approved" and "Your suggestion was published" in titles("anil@x.in"))
spam = one("select id from opportunities where title='Spam suggestion 0'")["id"]; adm.post("/admin/opportunities", data=dict(act="reject", oid=spam))
check("rejected suggestions never show", one("select status from opportunities where id=?", (spam,))["status"] == "rejected")
fac.post("/faculty/opportunities", data=dict(act="save", kind="workshop", title="Tally workshop", link="https://tally.example.com", deadline=D(5)))
fw = one("select * from opportunities where title='Tally workshop'")
check("faculty posts go live", fw["status"] == "approved" and fw["created_role"] == "faculty")
check("faculty cannot edit or delete the admin's entries", fac.post("/faculty/opportunities", data=dict(act="delete", oid=o1["id"])).status_code == 404
      and fac.post("/faculty/opportunities", data=dict(act="save", oid=o1["id"], kind="job", title="Hacked", link="https://x.com")).status_code == 404 and one("select title from opportunities where id=?", (o1["id"],))["title"].startswith("Data entry"))
check("students cannot open the management pages", anil.get("/admin/opportunities").status_code == 404 and anil.get("/faculty/opportunities").status_code == 302
      and anil.post("/admin/opportunities", data=dict(act="approve", oid=spam)).status_code == 404 and one("select status from opportunities where id=?", (spam,))["status"] == "rejected")

anil.post(f"/opportunities/{fw['id']}/save")
check("saved opportunities are listed under Saved", "Tally workshop" in txt(anil.get("/opportunities?saved=1")) and "Tally workshop" not in txt(bala.get("/opportunities?saved=1")))
A.q("update opportunities set deadline=current_date + 2 where id=?", (fw["id"],))
OP.deadline_reminders(user("anil@x.in")); OP.deadline_reminders(user("anil@x.in"))
check("saved + closing within 3 days: one reminder (no duplicates)", titles("anil@x.in").count("Deadline soon: Tally workshop") == 1 and "Deadline soon: Tally workshop" not in titles("bala@x.in"))
anil.post(f"/opportunities/{o1['id']}/report", data=dict(reason="Link broken")); anil.post(f"/opportunities/{o1['id']}/report", data=dict(reason="again")); bala.post(f"/opportunities/{o1['id']}/report")
check("each student can report an entry once", one("select reports from opportunities where id=?", (o1["id"],))["reports"] == 2)
check("admin sees reported entries", "Data entry internship" in txt(adm.get("/admin/opportunities?st=reported")))
adm.post("/admin/opportunities", data=dict(act="verify", oid=o1["id"]))
check("'Checked today' clears reports and is audited", one("select reports from opportunities where id=?", (o1["id"],))["reports"] == 0 and one("select 1 from audit_log where action='opportunity_verify'") is not None)
adm.post("/admin/opportunities", data=dict(act="delete", oid=fw["id"]))
check("deleting an entry also removes it from students' saved lists", one("select count(*) n from bookmarks where kind='opp' and ref_id=?", (fw["id"],))["n"] == 0)
check("opportunity notifications can be muted", N.KINDS["opportunity"][1] is True)

# ---------- scholarship checker ----------
adm.post("/admin/opportunities", data={"act": "save", "kind": "scholarship", "title": "Merit scholarship for women", "org": "Example Trust", "link": "https://trust.example.org", "deadline": D(30),
          "r_income": "200000", "r_cat": ["SC", "ST", "BC-A"], "r_gender": "female", "r_marks": "60", "r_year": ["1", "2"], "r_domicile": "Telangana"})
adm.post("/admin/opportunities", data={"act": "save", "kind": "scholarship", "title": "Open scholarship", "link": "https://open.example.org"})
sc = one("select * from opportunities where title='Merit scholarship for women'")
check("scholarship rules are stored with the entry", json.loads(sc["rules"]) == dict(max_income=200000, categories=["SC", "ST", "BC-A"], gender="female", min_marks=60.0, years=[1, 2], domicile="Telangana"))
TABLES = ["audit_log", "my_records", "quiz_attempts", "bookmarks", "notifications", "opportunities", "opportunity_reports"]
before = {t: one(f"select count(*) n from {t}")["n"] for t in TABLES}
r = anil.post("/scholarships", data=dict(income="150000", category="SC", gender="female", marks="72", year="2", domicile="Telangana"))
t = txt(r)
check("matching answers: 'Looks eligible'", t.index("Merit scholarship for women") < t.index("Open scholarship") and "Looks eligible" in t)
after = {t_: one(f"select count(*) n from {t_}")["n"] for t_ in TABLES}
check("the student's answers are not stored anywhere", before == after and one("select count(*) n from audit_log where detail like ?", ("%150000%",))["n"] == 0)
t = txt(anil.post("/scholarships", data=dict(income="350000", category="SC", gender="female", marks="72", year="2", domicile="Telangana")))
check("income too high: not eligible, with the reason", "Not eligible" in t and "Family income must be up to ₹200,000" in t)
t = txt(anil.post("/scholarships", data=dict(category="ST")))
check("missing answers: 'Maybe' and what was not answered", "Maybe: check details" in t and "Not answered" in t)
v, why = OP.check_rules({"years": [1]}, {"year": "3"}); v2, _ = OP.check_rules({}, {})
check("rule engine: wrong year is no; no rules is maybe", v == "no" and v2 == "maybe")

# ---------- question bank (teachers pick from it); the daily challenge and leaderboard are gone ----------
bank = "\n\n".join("Q: What is %d + %d?\nA) %d\nB) %d\nC) %d\nD) %d\nAnswer: B\nWhy: Add them.\nTopic: Addition" % (i, i, i, 2 * i, 3 * i, 4 * i) for i in range(1, 13))
r = fac.post("/faculty/opportunities", data=dict(act="questions", category="aptitude", text=bank + "\n\nQ: broken block without options\n\n" + bank.split("\n\n")[0]), follow_redirects=True)
check("bulk add: 12 added, the duplicate and the broken block are skipped", one("select count(*) n from question_bank")["n"] == 12 and "12 question(s) added" in txt(r) and "1 block(s) not in the right format" in txt(r))
check("no daily challenge, random section or leaderboard is left", all(anil.get(p).status_code == 404 for p in ("/practice/daily", "/practice/aptitude")) and "aily challenge" not in txt(anil.get("/practice")) + txt(anil.get("/dashboard")) + txt(anil.get("/hub/govt")))

# ---------- hubs ----------
r = adm.post("/admin/opportunities", data=dict(act="resource", area="govt", title="Evil", url="javascript:alert(1)"), follow_redirects=True)
check("hub links must be http(s)", one("select count(*) n from resources")["n"] == 0)
adm.post("/admin/opportunities", data=dict(act="resource", area="govt", title="TSPSC official website", url="https://www.tspsc.gov.in", description="Notifications and syllabus"))
adm.post("/admin/opportunities", data=dict(act="save", kind="govt_exam", title="Group 4 notification", link="https://www.tspsc.gov.in/g4", deadline=D(15)))
t = txt(anil.get("/hub/govt"))
check("government exam hub shows exam notifications, links and practice", "Group 4 notification" in t and "TSPSC official website" in t and "published by your teachers" in t)
check("placement hub shows the internship, not the exam", "Data entry internship" in txt(anil.get("/hub/placement")) and "Group 4" not in txt(anil.get("/hub/placement")))
check("unknown hub is 404", anil.get("/hub/nope").status_code == 404)

# ---------- internal marks ----------
r = anil.post("/marks", data=dict(subject="Python Programming", label="Slip test", got="30", total="25"), follow_redirects=True)
check("got more than total is refused", "can&#39;t be more" in txt(r) and one("select count(*) n from my_records where kind='marks'")["n"] == 0)
anil.post("/marks", data=dict(subject="Python Programming", label="Slip test", got="18", total="25"))
rid = one("select id from my_records where kind='marks'")["id"]
bala.post("/marks", data=dict(delete=str(rid)))
check("another student cannot delete my entry; it is private to me", one("select 1 from my_records where id=?", (rid,)) is not None and "18/25" not in txt(bala.get("/marks")) and "18/25" in txt(anil.get("/marks")))
t = txt(anil.get("/tracker", follow_redirects=True)); check("the old address opens the marks page, without attendance", "Internal marks" in t and "ttendance" not in t)
check("faculty and logged-out users cannot open student pages", fac.get("/marks").status_code == 302 and client().get("/opportunities").status_code == 302)
check("RLS on the new tables", all(r["relrowsecurity"] for r in A.q("select relrowsecurity from pg_class where relname in ('opportunities','opportunity_reports','question_bank','quiz_attempts','resources','my_records')")))
print(f"\nALL {passed} CHECKS PASSED")
