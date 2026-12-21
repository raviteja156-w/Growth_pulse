"""Notes generator checks: library reuse, levels, questions, bookmarks, limits, syllabus versioning, refresh, privacy, access. AI is faked (no API calls)."""
import os, sys, json
os.environ["DATABASE_URL"] = os.environ.get("TEST_DATABASE_URL", "postgresql://postgres@localhost:55432/gp?sslmode=disable")
if not __import__("re").search(r"@(localhost|127\.0\.0\.1)(:\d+)?/", os.environ["DATABASE_URL"]):
    sys.exit("Refusing to run: these tests DELETE data. TEST_DATABASE_URL must be a local test database (localhost).")
os.environ.update(SECRET_KEY="x" * 40, ADMIN_USER="adm", ADMIN_PASS="a-long-admin-pass"); os.environ.pop("GROQ_API_KEY", None)
os.environ.update(ADMIN_PATH="adminlogin", ADMIN_TOTP_SECRET="JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP"); sys.path.insert(0, os.path.dirname(os.path.abspath(__file__))); from gptest import admin_in
sys.path.insert(0, sys.argv[1] if len(sys.argv) > 1 else os.path.dirname(os.path.dirname(os.path.abspath(__file__))))      # project folder
import app as A, notes_generator as NG
A.app.config.update(TESTING=True, CSRF_OFF=True)
passed = 0
def check(name, cond):
    global passed
    print(("PASS " if cond else "FAIL ") + name); assert cond, name; passed += 1
def client():
    A._fails.clear(); c = A.app.test_client(); c.set_cookie("gp_demo", "1"); return c
def user(e): return A.q("select * from users where email=?", (e,), one=True)
def one(sql, a=()): return A.q(sql, a, one=True)

# ---- fake AI: counts calls, records what was sent ----
calls = dict(find=0, make=0, aj=0); seen = []; RAW = {"text": "SOURCE 1 notes about lists"}; BOOM = {"on": False}
def fake_find(subject, course_name, exam, names, concern="", use_cache=True):
    calls["find"] += 1; seen.append(dict(subject=subject, names=names, concern=concern))
    return [dict(title="Prof notes", url="https://cs.example.ac.in/n.pdf", by="Univ", why="", trust="university")], RAW["text"]
def fake_make(title, course_name, exam, topics, concern="", state="", found=None, level=None):
    calls["make"] += 1
    if BOOM["on"]: raise RuntimeError("AI returned no notes")
    seen[-1].update(level=level, concern2=concern, state=state)
    items = [dict(name=t["name"], notes="Definition of %s.\nKey idea line two.\nExample line three for %s." % (t["name"], level), confidence="high", links=[]) for t in topics]
    return json.dumps(items), json.dumps(dict(status="verified", sources=found[0], compared=1, corrections=["Fixed a formula"], unsure=[])), found[1]
def fake_aj(prompt, tokens=6000, images=None, effort="low", task=None):
    calls["aj"] += 1; return [dict(q="Explain lists with an example program.", marks=5, topic="Lists", hint="definition, syntax, example")]
NG.configure(A.q, fake_find, fake_make, fake_aj)
class Sync:
    def submit(self, f, *a): f(*a)
import routes_study as RS; RS.BUILDER = Sync()

adm = client(); admin_in(adm, "a-long-admin-pass")
adm.post("/admin/academics/add/dept", data=dict(name="Commerce"))
com = one("select id from departments")["id"]
adm.post("/admin/academics/add/program", data=dict(department_id=com, name="B.Com (Computer Applications)", short="B.Com CA", years="3"))
bca = one("select id from programs")["id"]
adm.post("/admin/academics/add/subject", data=dict(program_id=bca, semester="3", name="Python Programming"))
py = one("select id from subjects")["id"]
units = "Basics: variables, data types\nLists and tuples: lists, slicing, tuples"
adm.post(f"/admin/academics/subject/{py}", data=dict(name="Python Programming", semester="3", units=units))
fac = client(); fac.post("/faculty/register", data=dict(name="Prof Rao", email="rao@gdc.in", phone="9000000001", password="secret1", confirm="secret1"))
adm.post(f"/admin/user/{user('rao@gdc.in')['id']}/approvefac"); fac.post("/faculty/login", data=dict(email="rao@gdc.in", password="secret1"))
fac.post("/faculty/class/new", data={"course_0": "", "program_0": str(bca), "sem_0": "3"})
code = one("select code from classes")["code"]
def student(nm, em, ph, paid=True):
    c = client(); c.post("/register", data=dict(name=nm, email=em, phone=ph, class_code=code, password="secret1", confirm="secret1"))
    if paid: A.q("update users set pay_status='approved', access='free' where email=?", (em,))
    return c
anil = student("Anil", "anil@x.in", "9111111101"); bala = student("Bala", "bala@x.in", "9111111102"); unpaid = student("Unpaid", "un@x.in", "9111111103", paid=False)

# ---- page + first generation ----
r = anil.get(f"/notes?sid={py}&unit=2"); t = r.get_data(as_text=True)
check("the notes page offers the class subjects without an upload", r.status_code == 200 and "Python Programming" in t and "Make PDFs" in t and "Upload your syllabus copy" in t)
r = anil.post("/notes", data=dict(sid=py, unit="2", level="detailed", with_q="1"), follow_redirects=True); t = r.get_data(as_text=True)
check("new notes: search, verify and questions run once each", calls == dict(find=1, make=1, aj=1))
check("unit topics are what gets researched", seen[0]["names"] == ["lists", "slicing", "tuples"] and seen[0]["level"] == "detailed")
check("finished notes open with sources, corrections and questions", r.request.path.startswith("/notes/") and "Definition of lists" in t and "Prof notes" in t and "Fixed a formula" in t and "Explain lists with an example program" in t and "5 marks" in t)
lib = one("select * from notes_library");
check("one shared library row with the syllabus version", lib["subject_id"] == py and lib["unit_no"] == 2 and lib["syllabus_version"] == 2 and lib["status"] == "ready")
check("nothing personal is sent or stored (no concern, no mood)", seen[0]["concern"] == "" and seen[0]["concern2"] == "" and seen[0]["state"] == ""
      and "Anil" not in json.dumps(dict(lib), default=str))

# ---- library reuse ----
r = bala.post("/notes", data=dict(sid=py, unit="2", level="detailed", with_q="1"))
check("second student gets the same notes instantly, no AI call", calls == dict(find=1, make=1, aj=1) and r.headers["Location"].startswith(f"/notes/{lib['id']}"))
check("library counts how often notes are opened", one("select hits from notes_library")["hits"] == 1)
check("reuse does not count against the daily limit", NG.generated_today(user("bala@x.in")["id"]) == 0)
anil.post("/notes", data=dict(sid=py, unit="2", level="simple"))
check("a different level is a separate set (and no questions if unticked)", calls == dict(find=2, make=2, aj=1) and seen[-1]["level"] == "simple" and one("select count(*) n from notes_library")["n"] == 2)
anil.post("/notes", data=dict(sid="", subject="Financial Accounting", topics="Journal entries\nLedger", level="detailed", with_q="1"))
fa = one("select * from notes_library where subject='Financial Accounting'")
check("a typed subject without the structure also works", fa and fa["subject_id"] is None and seen[-1]["names"] == ["Journal entries", "Ledger"])
r = anil.post("/notes", data=dict(sid=py, unit="9"), follow_redirects=True)
check("a unit that does not exist is refused", "That unit does not exist" in r.get_data(as_text=True) and calls["make"] == 3)

# ---- bookmarks ----
anil.post(f"/notes/{lib['id']}/save")
t = anil.get("/notes").get_data(as_text=True)
check("saved notes appear under My notes", "My notes" in t and NG.is_saved(user("anil@x.in")["id"], lib["id"]))
check("another student's My notes is separate", "My notes" not in bala.get("/notes").get_data(as_text=True))
check("the old generator form is gone from the page", "Get notes" not in t and "My unit notes" in t)
bala.post(f"/notes/{lib['id']}/save"); bala.post(f"/notes/{lib['id']}/save", data=dict(off="1"))
check("unsave works", not NG.is_saved(user("bala@x.in")["id"], lib["id"]))

# ---- daily limit ----
RS.NOTES_PER_DAY = 3
r = anil.post("/notes", data=dict(sid=py, unit="1", level="detailed"), follow_redirects=True)
check("new generations stop at the daily limit", "daily limit" in r.get_data(as_text=True) and calls["make"] == 3)
r = anil.post("/notes", data=dict(sid=py, unit="2", level="detailed", with_q="1"))
check("notes already in the library still open after the limit", r.headers["Location"].startswith(f"/notes/{lib['id']}"))
RS.NOTES_PER_DAY = 20

# ---- failure ----
BOOM["on"] = True
r = bala.post("/notes", data=dict(sid=py, unit="1", level="simple"), follow_redirects=True)
check("AI failure: friendly error, nothing stored", "could not be written" in r.get_data(as_text=True) and one("select count(*) n from notes_library where unit_no=1")["n"] == 0)
check("failed attempts do not use up the daily limit", NG.generated_today(user("bala@x.in")["id"]) == 0)
BOOM["on"] = False

# ---- refresh ----
A._fails.clear(); r = anil.post(f"/notes/{lib['id']}/refresh", follow_redirects=True)
check("recent notes are not re-checked", "still up to date" in r.get_data(as_text=True) and calls["find"] == 4)
A.q("update notes_library set updated=localtimestamp - interval '10 days' where id=?", (lib["id"],))
check("old notes offer 'Check sources again'", "Check sources again" in anil.get(f"/notes/{lib['id']}").get_data(as_text=True))
m0 = calls["make"]; anil.post(f"/notes/{lib['id']}/refresh")
check("sources unchanged: notes kept, no re-verification", calls["make"] == m0 and calls["find"] == 5 and one("select (updated > localtimestamp - interval '1 minute') ok from notes_library where id=?", (lib["id"],))["ok"])
A.q("update notes_library set updated=localtimestamp - interval '10 days' where id=?", (lib["id"],)); RAW["text"] = "SOURCE 1 new better notes"
anil.post(f"/notes/{lib['id']}/refresh")
check("sources changed: notes verified again in place", calls["make"] == m0 + 1 and one("select count(*) n from notes_library where unit_no=2 and level='detailed'")["n"] == 1)

# ---- syllabus change ----
A._fails.clear()
adm.post(f"/admin/academics/subject/{py}", data=dict(name="Python Programming", semester="3", units=units + ", sets"))
check("changing the units marks the subject's notes outdated", one("select status from notes_library where id=?", (lib["id"],))["status"] == "outdated" and one("select status from notes_library where id=?", (fa["id"],))["status"] == "ready")
t = anil.get(f"/notes/{lib['id']}").get_data(as_text=True)
check("saved outdated notes stay readable with a notice", "syllabus of this subject changed" in t and "Definition of lists" in t)
m0 = calls["make"]; r = anil.post(f"/notes/{lib['id']}/refresh", follow_redirects=True)
new = one("select * from notes_library where unit_no=2 and level='detailed' and status='ready'")
check("new syllabus: a new version is made, the old copy is kept", calls["make"] == m0 + 1 and new["syllabus_version"] == 3 and new["id"] != lib["id"] and "sets" in seen[-1]["names"])
check("the outdated page then links to the new version", f"/notes/{new['id']}" in anil.get(f"/notes/{lib['id']}").get_data(as_text=True))
m0 = calls["make"]; bala.post("/notes", data=dict(sid=py, unit="2", level="detailed", with_q="1"))
check("the next student gets the new version from the library", calls["make"] == m0)

# ---- cleanup ----
A.q("update notes_library set last_used=localtimestamp - interval '400 days'")
NG.cleanup(180)
check("cleanup keeps saved notes, removes unused unsaved ones", one("select 1 from notes_library where id=?", (lib["id"],)) is not None and one("select 1 from notes_library where id=?", (fa["id"],)) is None)

# ---- access ----
check("faculty are sent to their dashboard", fac.get("/notes").status_code == 302)
check("unpaid students are sent to the payment page", "/pay" in unpaid.get("/notes").headers["Location"] and unpaid.post("/notes", data=dict(sid=py)).status_code == 302)
check("not logged in: redirected to login", "/login" in client().get(f"/notes/{lib['id']}").headers["Location"])
check("someone else's job is not visible", bala.get("/notes/job/%d" % one("select id from jobs where kind='notes' and user_id=? limit 1", (user("anil@x.in")["id"],))["id"]).status_code == 404)
check("subject page links to unit notes", 'href="/notes"' in anil.get(f"/subject/{py}").get_data(as_text=True))
check("RLS on the new tables", all(r["relrowsecurity"] for r in A.q("select relrowsecurity from pg_class where relname in ('notes_library','bookmarks')")))
print(f"\nALL {passed} CHECKS PASSED")
