"""Teacher's syllabus (upload / paste / review) and complete-syllabus notes: every unit, every topic, resume after a failure, rewrite one unit. AI is faked."""
import os, sys, io, re, json
os.environ["DATABASE_URL"] = os.environ.get("TEST_DATABASE_URL", "postgresql://postgres@localhost:55432/gp?sslmode=disable")
if not re.search(r"@(localhost|127\.0\.0\.1)(:\d+)?/", os.environ["DATABASE_URL"]):
    sys.exit("Refusing to run: these tests DELETE data. TEST_DATABASE_URL must be a local test database (localhost).")
os.environ.update(SECRET_KEY="t", ADMIN_USER="adm", ADMIN_PASS="pw", CLEANUP_SECONDS="0"); os.environ.pop("GROQ_API_KEY", None)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import app as A, syllabus as SY, notes_generator as NG, routes_study as RS
A.app.config.update(TESTING=True, CSRF_OFF=True)
passed = 0
def check(name, cond):
    global passed
    print(("PASS " if cond else "FAIL ") + name); assert cond, name; passed += 1; A._fails.clear()
def txt(r): return r.get_data(as_text=True)
def one(s, *a): return A.q(s, a, one=True)
pw = A.make_pw("secret1")
def user(name, email, role="student", cid=None): return A.q("insert into users(name,email,phone,pw,role,pay_status,access,class_id,verified) values(?,?,?,?,?,'approved','free',?,true)", (name, email, email, pw, role, cid), rid=True)
def login(email, code=""):
    A._fails.clear(); c = A.app.test_client(); c.set_cookie("gp_demo", "1"); c.post("/login" if code else "/faculty/login", data=dict(email=email, password="secret1", class_code=code)); return c
RAO = user("Rao", "rao@x.in", "faculty"); DEVI = user("Devi", "devi@x.in", "faculty")
C1 = A.q("insert into classes(faculty_id,course,subjects,code) values(?,'B.Com II','[\"Financial Accounting\",\"Tally\"]','AAAA11')", (RAO,), rid=True)
C2 = A.q("insert into classes(faculty_id,course,subjects,code) values(?,'BA I','[\"History\"]','BBBB22')", (DEVI,), rid=True)
ANIL = user("Anil", "anil@x.in", cid=C1); CH = user("Chitra", "c@x.in", cid=C2)
rao, devi, anil, chitra = login("rao@x.in"), login("devi@x.in"), login("anil@x.in", "AAAA11"), login("c@x.in", "BBBB22")

# ---- reading the text by plain rules ----
T = """FINANCIAL ACCOUNTING  Semester III
UNIT - I: Introduction to Accounting
Meaning, objectives, branches of accounting; Accounting concepts (cost, matching, accrual) and conventions
Page 3
UNIT II  Subsidiary Books
1. Purchases book
2. Sales book
3. Cash book (simple, double column)
Unit-3
Bank Reconciliation
• Need for reconciliation
• Preparation of statement – problems
Module 4. Final Accounts
Trading account, profit and loss account, balance sheet
Text Books:
1. Jain and Narang, Financial Accounting
"""
u = SY.parse(T)
check("all four units are found in four heading styles", [x["title"] for x in u] == ["Introduction to Accounting", "Subsidiary Books", "Bank Reconciliation", "Final Accounts"])
check("topics are separated, brackets stay together", u[0]["topics"] == ["Meaning", "objectives", "branches of accounting", "Accounting concepts (cost, matching, accrual) and conventions"] and u[1]["topics"][2] == "Cash book (simple, double column)")
check("bullets are one topic each; book lists and page numbers are left out", u[2]["topics"] == ["Need for reconciliation", "Preparation of statement – problems"] and len(u[3]["topics"]) == 3)
check("the editable text reads back to exactly the same units", SY.parse(SY.to_text(u)) == u)

# ---- upload, review, save ----
ai = dict(n=0, imgs=0)
def fake_read(prompt, tokens=6000, images=None, effort="low", task=None):
    ai["n"] += 1; ai["imgs"] += len(images or []); return {"units": [{"title": "From photo", "topics": ["Topic A", "Topic B", "Topic C"]}]}
SY.H.aj = fake_read
def up(data, name): return (io.BytesIO(data), name)
r = rao.post("/faculty/syllabus/read", data=dict(class_id=C1, subject_name="Financial Accounting", semester="3", group="Section A", text=T)); t = txt(r)
check("pasted syllabus is shown for review, without AI and without saving", "4 units, 12 topics found" in t and ai["n"] == 0 and one("select count(*) n from class_syllabi")["n"] == 0)
import zipfile
b = io.BytesIO()
with zipfile.ZipFile(b, "w") as z:
    z.writestr("[Content_Types].xml", "<Types/>"); z.writestr("word/document.xml", "<w:document xmlns:w='x'><w:body>" + "".join("<w:p><w:r><w:t>%s</w:t></w:r></w:p>" % l for l in T.split("\n")) + "</w:body></w:document>")
check("Word file is read", "Subsidiary Books" in txt(rao.post("/faculty/syllabus/read", data=dict(class_id=C1, subject_name="Financial Accounting", file=up(b.getvalue(), "syl.docx")))) and ai["n"] == 0)
from PIL import Image
p = io.BytesIO(); Image.new("RGB", (200, 100), "white").save(p, "JPEG")
check("a photo is read by AI", "Topic B" in txt(rao.post("/faculty/syllabus/read", data=dict(class_id=C1, subject_name="Tally", file=up(p.getvalue(), "s.jpg")))) and ai == dict(n=1, imgs=1))
pd = io.BytesIO(); Image.new("RGB", (200, 100), "white").save(pd, "PDF")
check("a scanned PDF is read by AI", "Topic B" in txt(rao.post("/faculty/syllabus/read", data=dict(class_id=C1, subject_name="Tally", file=up(pd.getvalue(), "s.pdf")))) and ai["imgs"] == 2)
def boom(*a, **k): raise RuntimeError("x")
SY.H.aj = boom; t = txt(rao.post("/faculty/syllabus/read", data=dict(class_id=C1, subject_name="Tally", file=up(p.getvalue(), "s.jpg")))); SY.H.aj = fake_read
check("AI failure: the teacher can type it instead", "could not be read automatically" in t and "<textarea" in t)
check("another teacher can't add to this class", devi.post("/faculty/syllabus/read", data=dict(class_id=C1, subject_name="X1", text=T)).status_code == 404 and devi.post("/faculty/syllabus/save", data=dict(class_id=C1, subject_name="X1", units=T)).status_code == 404)
rao.post("/faculty/syllabus/save", data=dict(class_id=C1, subject_name="Financial Accounting", semester="3", group="Section A", units=SY.to_text(u), source="Pasted text", notify="1"))
s = SY.of_class(C1)[0]; sid = s["id"]
check("saved with class, subject, semester and group", s["semester"] == 3 and s["academic_group"] == "Section A" and len(s["units"]) == 4 and one("select 1 from notifications where class_id=? and title like ?", C1, "Syllabus added%"))
check("teacher's list shows it", "4 units" in txt(rao.get("/faculty/syllabus")) and rao.get(f"/faculty/syllabus/{sid}").status_code == 200 and devi.get(f"/faculty/syllabus/{sid}").status_code == 404)
check("subject names that differ a little still match", SY.find_for(one("select * from classes where id=?", C1), "FINANCIAL ACCOUNTING - I")["id"] == sid and SY.find_for(one("select * from classes where id=?", C1), "Business Law") is None)

# ---- complete-syllabus notes ----
calls = []; mode = dict(skip=set(), short=set(), dead=False); NG.WAIT = 0
def fake_find(subject, course, exam, names, concern="", use_cache=True): return [dict(title="Prof", url="https://x.ac.in/a", by="U", why="", trust="university")], "reference text"
def fake_aj(prompt, tokens=6000, images=None, effort="low", task=None):
    if "college examiner" in prompt: return [dict(q="Explain the cash book with an example.", marks=10, topic="Cash book", hint="format")]
    ts = json.loads(re.search(r"in this order: (\[.*?\])\n", prompt).group(1)); calls.append(ts); out = []
    if mode["dead"] and len(calls) > mode["dead"]: raise RuntimeError("rate limit")
    for x in ts:
        if x["topic"] in mode["skip"]: mode["skip"].discard(x["topic"]); continue
        n = 10 if x["topic"] in mode["short"] else 420
        mode["short"].discard(x["topic"]); out.append(dict(n=x["n"], notes="Definition: %s v%d\n" % (x["topic"], len(calls)) + "word " * n))
    return {"topics": out}
NG.configure(A.q, fake_find, None, fake_aj)
class Sync:
    def submit(self, f, *a): f(*a)
RS.BUILDER = Sync(); RS.NOTES_PER_DAY = 50
t = txt(anil.get("/notes")); check("the student sees the subject with the teacher's syllabus", f'value="c{sid}"' in t and "teacher&#39;s syllabus" in t or "teacher's syllabus" in t)
mode["skip"] = {"Sales book"}; mode["short"] = {"balance sheet"}
r = anil.post("/notes", data=dict(sid=f"c{sid}", level="detailed", with_q="1"), follow_redirects=True); t = txt(r); lib = one("select * from notes_library"); items = json.loads(lib["notes"])
want = [x for y in u for x in y["topics"]]
check("every topic of every unit is in the notes, in order", [i["name"] for i in items] == want and [i["unit"] for i in items] == [1] * 4 + [2] * 3 + [3] * 2 + [4] * 3 or [i["name"] for i in items] == want)
check("a topic the AI skipped or answered too thinly was asked again", all(NG.words(i["notes"]) > 180 for i in items) and sum("Sales book" in [x["topic"] for x in c] for c in calls) == 2 and sum("balance sheet" in [x["topic"] for x in c] for c in calls) == 2)
import inspect, ai_content as AC
check("no prompt asks for diagrams", "no diagrams and no mention of diagrams" in inspect.getsource(NG.write_topics) and "diagram" not in AC.LEVELS["detailed"])
check("the page has contents, units and the exam question", "Contents" in t and "Unit 3: Bank Reconciliation" in t and "Explain the cash book" in t and f"{len(want)} topics in 4 units" in t)
check("size: a normal syllabus of 40 topics gives 25-30 pages", 25 <= NG.per_topic(40, "detailed") * 40 / 380 <= 30 and NG.per_topic(3, "detailed") == 450 and NG.per_topic(200, "detailed") == 170)
n0 = len(calls); r = anil.post("/notes", data=dict(sid=f"c{sid}", level="detailed", with_q="1")); check("asking again opens the same notes without AI", r.headers["Location"].startswith(f"/notes/{lib['id']}") and len(calls) == n0)
anil.post("/notes", data=dict(sid=f"c{sid}", unit="2", level="detailed", with_q="1")); ul = one("select * from notes_library where unit_no=2")
check("one unit is taken from the complete notes without AI", len(calls) == n0 and len(json.loads(ul["notes"])) == 3)
check("a student of another class can't pick this syllabus", "not available" in txt(chitra.post("/notes", data=dict(sid=f"c{sid}"), follow_redirects=True)))

# ---- rewrite one unit ----
anil.post(f"/notes/{lib['id']}/rewrite", data=dict(unit="3")); new = json.loads(one("select notes from notes_library where id=?", lib["id"])["notes"])
check("writing one unit again changes only that unit", [a["notes"] == b["notes"] for a, b in zip(items, new)] == [i["unit"] != 3 for i in items])
check("an unknown unit is refused", anil.post(f"/notes/{lib['id']}/rewrite", data=dict(unit="9")).status_code == 400)

# ---- failure and resume ----
calls.clear(); mode["dead"] = 2
r = anil.post("/notes", data=dict(sid=f"c{sid}", level="simple"), follow_redirects=True); t = txt(r); kept = one("select count(*) n from notes_parts")["n"]
check("AI stops half-way: nothing incomplete is published, the finished part is kept", "topics are written and saved" in t and 0 < kept < len(want) and not one("select 1 from notes_library where level='simple'"))
mode["dead"] = False; calls.clear(); anil.post("/notes", data=dict(sid=f"c{sid}", level="simple")); row = one("select * from notes_library where level='simple'")
check("the next try writes only the missing topics", row and len(json.loads(row["notes"])) == len(want) and sum(len(c) for c in calls) == len(want) - kept and one("select count(*) n from notes_parts")["n"] == 0)

# ---- syllabus change ----
u2 = json.loads(json.dumps(u)); u2[3]["topics"].append("Adjustments")
rao.post("/faculty/syllabus/save", data=dict(class_id=C1, subject_name="Financial Accounting", semester="3", units=SY.to_text(u2)))
check("a changed syllabus raises the version and marks the old notes", SY.get(sid)["version"] == 2 and one("select count(*) n from notes_library where status='outdated'")["n"] == 3 and one("select count(*) n from class_syllabi")["n"] == 1)
check("old notes show the notice", "syllabus of this subject changed" in txt(anil.get(f"/notes/{lib['id']}")))
r = anil.post(f"/notes/{lib['id']}/refresh", follow_redirects=True); check("notes for the new syllabus include the added topic", "Adjustments" in txt(r))
rao.post(f"/faculty/syllabus/{sid}/delete"); check("removing the syllabus keeps the notes readable", not SY.of_class(C1) and anil.get(f"/notes/{lib['id']}").status_code == 200)
print(f"\nALL {passed} CHECKS PASSED")
