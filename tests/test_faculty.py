"""Faculty module checks: materials + versions + storage, AI drafts, assignments, exams, attendance, internal marks, doubts, insights,
question papers, the student study centre, permissions and privacy. AI and Supabase Storage are faked (no external calls)."""
import os, sys, io, json, zipfile
os.environ["DATABASE_URL"] = os.environ.get("TEST_DATABASE_URL", "postgresql://postgres@localhost:55432/gp?sslmode=disable")
if not __import__("re").search(r"@(localhost|127\.0\.0\.1)(:\d+)?/", os.environ["DATABASE_URL"]):
    sys.exit("Refusing to run: these tests DELETE data. TEST_DATABASE_URL must be a local test database (localhost).")
os.environ.update(SECRET_KEY="x" * 40, ADMIN_USER="adm", ADMIN_PASS="a-long-admin-pass"); os.environ.pop("GROQ_API_KEY", None)
os.environ.update(ADMIN_PATH="adminlogin", ADMIN_TOTP_SECRET="JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP"); sys.path.insert(0, os.path.dirname(os.path.abspath(__file__))); from gptest import admin_in
for k in ("SUPABASE_URL", "SUPABASE_SERVICE_KEY", "FILE_MAX_MB", "STUDY_PAID"): os.environ.pop(k, None)
sys.path.insert(0, sys.argv[1] if len(sys.argv) > 1 else os.path.dirname(os.path.dirname(os.path.abspath(__file__))))      # project folder
import app as A, faculty_module as FM, storage_manager as SM, notifications as N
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
def up(data, name): return (io.BytesIO(data), name)
def flashes(r): return r.get_data(as_text=True)

AI = {"out": "", "n": 0}
def fake_ai(prompt, tokens=6000, images=None, clean_out=True, effort="low", task=None):
    AI["n"] += 1; AI["last"] = prompt; return AI["out"]
FM.H.ai = fake_ai
TEXT = ("Lists in Python are ordered, mutable collections. A list is written with square brackets. Slicing returns a part of a list. "
        "Tuples are like lists but immutable. Use append to add items and pop to remove them. ") * 6
MCQ = "Q: Which brackets make a list?\nA) ()\nB) []\nC) {}\nD) <>\nAnswer: B\nWhy: Lists use square brackets.\n\nQ: Are tuples mutable?\nA) Yes\nB) Sometimes\nC) No\nD) Only in loops\nAnswer: C\nWhy: Tuples cannot change."

# ---------- setup ----------
adm = client(); admin_in(adm, "a-long-admin-pass")
adm.post("/admin/academics/add/dept", data=dict(name="Commerce")); com = one("select id from departments")["id"]
adm.post("/admin/academics/add/program", data=dict(department_id=com, name="B.Com (Computer Applications)", short="B.Com CA", years="3")); bca = one("select id from programs")["id"]
for nm in ("Python Programming", "Corporate Accounting"): adm.post("/admin/academics/add/subject", data=dict(program_id=bca, semester="3", name=nm))
py = one("select id from subjects where name='Python Programming'")["id"]
adm.post(f"/admin/academics/subject/{py}", data=dict(name="Python Programming", semester="3", units="Basics: variables\nLists and tuples: lists, slicing"))
def faculty(nm, em, ph):
    c = client(); c.post("/faculty/register", data=dict(name=nm, email=em, phone=ph, password="secret1", confirm="secret1"))
    adm.post(f"/admin/user/{user(em)['id']}/approvefac"); c.post("/faculty/login", data=dict(email=em, password="secret1")); return c
rao = faculty("Prof Rao", "rao@gdc.in", "9000000001"); devi = faculty("Prof Devi", "devi@gdc.in", "9000000002")
rao.post("/faculty/class/new", data={"course_0": "", "program_0": str(bca), "sem_0": "3"}); c1 = one("select * from classes where faculty_id=?", (user("rao@gdc.in")["id"],))
devi.post("/faculty/class/new", data={"course_0": "Other class", "subjects_0": ["English"]}); c2 = one("select * from classes where faculty_id=?", (user("devi@gdc.in")["id"],))
def student(nm, em, ph, code, paid=True):
    c = client(); c.post("/register", data=dict(name=nm, email=em, phone=ph, class_code=code, password="secret1", confirm="secret1"))
    if paid: A.q("update users set pay_status='approved', access='free' where email=?", (em,))
    return c
anil = student("Anil", "anil@x.in", "9111111101", c1["code"]); bala = student("Bala", "bala@x.in", "9111111102", c1["code"], paid=False)
deepa = student("Deepa", "deepa@x.in", "9111111103", c2["code"])
ANIL, BALA, DEEPA = user("anil@x.in")["id"], user("bala@x.in")["id"], user("deepa@x.in")["id"]

# ---------- materials ----------
r = rao.get(f"/faculty/class/{c1['id']}/work"); check("class workspace opens with the upload form", r.status_code == 200 and "Upload study material" in flashes(r))
r = rao.post(f"/faculty/class/{c1['id']}/materials", data=dict(title="Unit 2 notes", subject_name="Python Programming", unit_no="2", kind="notes", file=up(TEXT.encode(), "unit2.txt")), content_type="multipart/form-data", follow_redirects=True)
m1 = one("select * from materials"); v1 = one("select * from material_versions where material_id=?", (m1["id"],))
check("upload saved as a draft (not published) with version 1", m1["status"] == "draft" and m1["version"] == 1 and m1["subject_id"] == py and v1["filename"] == "unit2.txt")
check("draft material is invisible to students", "Unit 2 notes" not in flashes(anil.get("/study")) and anil.get(f"/file/m/{v1['id']}").status_code == 404 and anil.get(f"/study/material/{m1['id']}").status_code == 404)
rao.post(f"/faculty/material/{m1['id']}/status", data=dict(status="published"))
check("publishing notifies the class", "New study material: Unit 2 notes" in titles("anil@x.in") and "New study material: Unit 2 notes" not in titles("deepa@x.in"))
r = anil.get(f"/file/m/{v1['id']}")
check("student downloads the exact original file", r.status_code == 200 and r.data == TEXT.encode() and "attachment" in r.headers["Content-Disposition"] and "no-store" in r.headers["Cache-Control"])
check("downloads are counted", one("select downloads from materials where id=?", (m1["id"],))["downloads"] == 1)
check("unpaid student of the class still gets class material (study centre is free)", bala.get("/study").status_code == 200 and bala.get(f"/file/m/{v1['id']}").status_code == 200)
check("student of another class cannot open it", deepa.get(f"/file/m/{v1['id']}").status_code == 404 and deepa.get(f"/study/material/{m1['id']}").status_code == 404)
check("another faculty cannot open or change it", devi.get(f"/faculty/material/{m1['id']}").status_code == 404 and devi.get(f"/file/m/{v1['id']}").status_code == 404
      and devi.post(f"/faculty/material/{m1['id']}/status", data=dict(status="archived")).status_code == 404)
check("faculty cannot open another faculty's class workspace", devi.get(f"/faculty/class/{c1['id']}/work").status_code == 404)
check("students cannot open faculty pages", anil.get(f"/faculty/class/{c1['id']}/work").status_code == 302 and anil.post(f"/faculty/class/{c1['id']}/materials", data=dict(title="x")).status_code == 302)
r = rao.post(f"/faculty/class/{c1['id']}/materials", data=dict(title="Evil", file=up(b"MZ\x90\x00binary", "notes.pdf")), content_type="multipart/form-data", follow_redirects=True)
check("a program disguised as a PDF is refused", "Only PDF, Word" in flashes(r) and one("select count(*) n from materials")["n"] == 1)
os.environ["FILE_MAX_MB"] = "1"
r = rao.post(f"/faculty/class/{c1['id']}/materials", data=dict(title="Huge", file=up(b"%PDF-1.4" + b"0" * (1024 * 1024 + 10), "big.pdf")), content_type="multipart/form-data", follow_redirects=True)
check("files over the size limit are refused", "larger than 1 MB" in flashes(r)); os.environ.pop("FILE_MAX_MB")
nf = one("select count(*) n from files")["n"]
rao.post(f"/faculty/class/{c1['id']}/materials", data=dict(title="Same notes again", file=up(TEXT.encode(), "copy.txt")), content_type="multipart/form-data")
check("the same file uploaded twice is stored once", one("select count(*) n from files")["n"] == nf and one("select count(*) n from materials")["n"] == 2)

# ---------- AI drafts ----------
AI["out"] = "Key ideas\n- Lists are ordered and mutable\n- Tuples are immutable\n- Slicing returns part of a list"
rao.post(f"/faculty/material/{m1['id']}/ai/summary")
d1 = one("select * from ai_drafts where kind='summary'")
check("AI summary made from the file's text, saved as a draft", d1 and d1["status"] == "draft" and "Slicing returns" in AI["last"] and AI["n"] == 1)
check("draft summary is not shown to students", "Lists are ordered and mutable" not in flashes(anil.get(f"/study/material/{m1['id']}")))
rao.post(f"/faculty/draft/{d1['id']}", data=dict(act="approve", content=d1["content"] + "\n- Edited by teacher"))
t = flashes(anil.get(f"/study/material/{m1['id']}"))
check("approved (and edited) summary is shown to students", "Lists are ordered and mutable" in t and "Edited by teacher" in t)
AI["out"] = "not in mcq format at all, just words words words words words"
r = rao.post(f"/faculty/material/{m1['id']}/ai/mcq", follow_redirects=True)
check("badly formatted MCQs from the AI are not saved", one("select count(*) n from ai_drafts where kind='mcq'")["n"] == 0)
AI["out"] = MCQ; rao.post(f"/faculty/material/{m1['id']}/ai/mcq"); dm = one("select * from ai_drafts where kind='mcq'")
r = rao.post(f"/faculty/draft/{dm['id']}", data=dict(act="approve", content="Q: broken"), follow_redirects=True)
check("MCQs edited into a broken format cannot be approved", "expected format" in flashes(r) and one("select status from ai_drafts where id=?", (dm["id"],))["status"] == "draft")
rao.post(f"/faculty/draft/{dm['id']}", data=dict(act="approve", content=MCQ))
t = flashes(anil.get(f"/study/material/{m1['id']}"))
check("approved MCQs become a practice quiz for students", "Practice quiz" in t and "Which brackets make a list?" in t and 'data-a="1"' in t)
TEXT2 = TEXT + " Version two adds dictionaries."
r = rao.post(f"/faculty/material/{m1['id']}", data=dict(file=up(TEXT2.encode(), "unit2-v2.txt"), note="added dictionaries"), content_type="multipart/form-data", follow_redirects=True)
v2 = one("select * from material_versions where material_id=? and version=2", (m1["id"],))
check("new version uploaded, old version kept", v2 and one("select count(*) n from material_versions where material_id=?", (m1["id"],))["n"] == 2 and one("select version from materials where id=?", (m1["id"],))["version"] == 2)
check("old original file is still intact", rao.get(f"/file/m/{v1['id']}").data == TEXT.encode())
check("students get only the newest version", anil.get(f"/file/m/{v2['id']}").data == TEXT2.encode() and anil.get(f"/file/m/{v1['id']}").status_code == 404)
check("AI drafts of the old version are marked outdated and hidden", one("select count(*) n from ai_drafts where status='outdated'")["n"] == 2 and "Practice quiz" not in flashes(anil.get(f"/study/material/{m1['id']}")))
check("students are told about the updated material", "Updated material: Unit 2 notes" in titles("anil@x.in"))
r = rao.post(f"/faculty/draft/{d1['id']}", data=dict(act="approve"), follow_redirects=True)
check("an outdated draft cannot be approved", "older version" in flashes(r) and one("select status from ai_drafts where id=?", (d1["id"],))["status"] == "outdated")
r = rao.post(f"/faculty/material/{m1['id']}", data=dict(file=up(TEXT2.encode(), "again.txt")), content_type="multipart/form-data", follow_redirects=True)
check("re-uploading the current file adds no version", "nothing changed" in flashes(r) and one("select version from materials where id=?", (m1["id"],))["version"] == 2)
rao.post(f"/faculty/class/{c1['id']}/materials", data=dict(title="Scanned PDF", publish="1", file=up(b"%PDF-1.4\n%%EOF", "scan.pdf")), content_type="multipart/form-data")
scan = one("select id from materials where title='Scanned PDF'")["id"]; n0 = AI["n"]
r = rao.post(f"/faculty/material/{scan}/ai/summary", follow_redirects=True)
check("no AI call for a file without readable text", "No readable text" in flashes(r) and AI["n"] == n0)
buf = io.BytesIO(); z = zipfile.ZipFile(buf, "w"); z.writestr("[Content_Types].xml", "<x/>"); z.writestr("word/document.xml", "<w:document><w:body><w:p><w:r><w:t>Hello docx world</w:t></w:r></w:p></w:body></w:document>"); z.close()
rao.post(f"/faculty/class/{c1['id']}/materials", data=dict(title="Word file", file=up(buf.getvalue(), "w.docx")), content_type="multipart/form-data")
wf = one("select v.file_id from material_versions v join materials m on m.id=v.material_id where m.title='Word file'")["file_id"]
check("Word files are accepted and their text can be read", "Hello docx world" in SM.text_of(wf))
FM.H.FACULTY_AI_PER_DAY = 2; n0 = AI["n"]
r = rao.post(f"/faculty/material/{m1['id']}/ai/questions", follow_redirects=True)
check("faculty daily AI limit is enforced", "AI drafts (2)" in flashes(r) and AI["n"] == n0); FM.H.FACULTY_AI_PER_DAY = 20

# ---------- assignments ----------
import datetime as dt
fut = (dt.datetime.now() + dt.timedelta(days=3)).strftime("%Y-%m-%dT%H:%M"); past = (dt.datetime.now() - dt.timedelta(days=1)).strftime("%Y-%m-%dT%H:%M")
r = rao.post(f"/faculty/class/{c1['id']}/assignments", data=dict(title="Reverse a list", due=past), follow_redirects=True)
check("assignment with a past due date is refused", "in the past" in flashes(r))
rao.post(f"/faculty/class/{c1['id']}/assignments", data=dict(title="Reverse a list", instructions="Write the program", subject_name="Python Programming", due=fut, max_marks="10"))
a1 = one("select * from assignments")
check("assignment published and students notified", "New assignment: Reverse a list" in titles("anil@x.in"))
t = flashes(bala.get("/dashboard")) if bala.get("/dashboard").status_code == 200 else ""
t = flashes(anil.get("/dashboard"))
check("student home shows the assignment under Coming up", "Coming up" in t and "Reverse a list" in t)
anil.post(f"/study/assignment/{a1['id']}", data=dict(text="my answer v1", file=up(b"\x89PNG\r\n\x1a\nfakeimage", "photo.png")), content_type="multipart/form-data")
s1 = one("select * from submissions"); anil.post(f"/study/assignment/{a1['id']}", data=dict(text="my answer v2"))
s1b = one("select * from submissions")
check("student submits and can change it before the deadline (file kept)", s1b["text"] == "my answer v2" and s1b["file_id"] == s1["file_id"] and not s1b["late"])
check("submitted assignment leaves Coming up", "Reverse a list" not in flashes(anil.get("/dashboard")).split("Coming up")[-1][:600] if "Coming up" in flashes(anil.get("/dashboard")) else True)
check("student of another class cannot see or submit", deepa.get(f"/study/assignment/{a1['id']}").status_code == 404 and deepa.post(f"/study/assignment/{a1['id']}", data=dict(text="x")).status_code == 404)
check("submission file: only the student and their teacher", anil.get(f"/file/s/{s1['id']}").status_code == 200 and rao.get(f"/file/s/{s1['id']}").status_code == 200
      and bala.get(f"/file/s/{s1['id']}").status_code == 404 and devi.get(f"/file/s/{s1['id']}").status_code == 404)
r = rao.post(f"/faculty/submission/{s1['id']}/grade", data=dict(marks="12"), follow_redirects=True)
check("marks above the maximum are refused", "between 0 and 10" in flashes(r) and one("select marks from submissions")["marks"] is None)
check("another faculty cannot grade", devi.post(f"/faculty/submission/{s1['id']}/grade", data=dict(marks="1")).status_code == 404)
rao.post(f"/faculty/submission/{s1['id']}/grade", data=dict(marks="8.5", feedback="Good, handle empty lists"))
check("grading saves marks, tells the student and is audited", float(one("select marks from submissions")["marks"]) == 8.5 and "Marks given: Reverse a list" in titles("anil@x.in")
      and one("select 1 from audit_log where action='assignment_graded'") is not None)
r = anil.post(f"/study/assignment/{a1['id']}", data=dict(text="change after grading"), follow_redirects=True)
check("a graded submission cannot be changed", "already graded" in flashes(r) and one("select text from submissions")["text"] == "my answer v2")
check("student sees marks and feedback", "8.5 / 10" in flashes(anil.get(f"/study/assignment/{a1['id']}")) and "handle empty lists" in flashes(anil.get(f"/study/assignment/{a1['id']}")))
A.q("update assignments set due=localtimestamp - interval '1 hour' where id=?", (a1["id"],))
r = bala.post(f"/study/assignment/{a1['id']}", data=dict(text="late work"), follow_redirects=True)
check("after the deadline, submissions are closed by default", "closed" in flashes(r) and one("select count(*) n from submissions")["n"] == 1)
A.q("update assignments set allow_late=true where id=?", (a1["id"],)); bala.post(f"/study/assignment/{a1['id']}", data=dict(text="late work"))
check("if the teacher accepts late work it is marked late", one("select late from submissions where user_id=?", (BALA,))["late"] is True)

# ---------- exams ----------
rao.post(f"/faculty/class/{c1['id']}/exams", data=dict(title="Internal test 1", subject_name="Python Programming", on_date=(dt.date.today() + dt.timedelta(days=5)).isoformat()))
check("exam added: on student home and notified", "Internal test 1" in flashes(anil.get("/dashboard")) and any(x.startswith("Exam on") for x in titles("anil@x.in")) and "Internal test 1" not in flashes(deepa.get("/dashboard")))

# ---------- attendance ----------
today = dt.date.today().isoformat()
r = rao.post(f"/faculty/class/{c1['id']}/attendance", data=dict(day=(dt.date.today() + dt.timedelta(days=1)).isoformat(), subject="Python Programming", present=[str(ANIL)]), follow_redirects=True)
check("attendance for a future date is refused", "future date" in flashes(r))
rao.post(f"/faculty/class/{c1['id']}/attendance", data=dict(day=today, subject="Python Programming", present=[str(ANIL), str(DEEPA)]))
check("attendance saved; a student from another class is ignored", one("select count(*) n from attendance")["n"] == 2 and one("select count(*) n from attendance where user_id=?", (DEEPA,))["n"] == 0
      and one("select present from attendance where user_id=?", (BALA,))["present"] is False)
rao.post(f"/faculty/class/{c1['id']}/attendance", data=dict(day=today, subject="Python Programming", present=[str(ANIL), str(BALA)]))
check("re-marking the same day updates it (no duplicate) and is audited", one("select count(*) n from attendance_sessions")["n"] == 1 and one("select present from attendance where user_id=?", (BALA,))["present"] is True
      and "1 changed" in one("select detail from audit_log where action='attendance_saved' order by id desc limit 1")["detail"])
check("student sees their attendance", "100%" in flashes(anil.get("/study")))
check("another faculty cannot mark this class", devi.post(f"/faculty/class/{c1['id']}/attendance", data=dict(day=today)).status_code == 404)

# ---------- internal marks ----------
r = rao.post(f"/faculty/class/{c1['id']}/marks", data={"subject": "Python Programming", "exam": "Internal 1", "max_marks": "25", f"m_{ANIL}": "21", f"m_{BALA}": "abc"}, follow_redirects=True)
check("marks saved; non-numbers skipped with a warning", "skipped" in flashes(r) and float(one("select marks from internal_marks where user_id=?", (ANIL,))["marks"]) == 21)
rao.post(f"/faculty/class/{c1['id']}/marks", data={"subject": "Python Programming", "exam": "Internal 1", "max_marks": "25", f"m_{ANIL}": "30", f"m_{BALA}": "18"})
check("marks above the maximum are skipped", float(one("select marks from internal_marks where user_id=?", (ANIL,))["marks"]) == 21 and float(one("select marks from internal_marks where user_id=?", (BALA,))["marks"]) == 18)
rao.post(f"/faculty/class/{c1['id']}/marks", data={"subject": "Python Programming", "exam": "Internal 1", "max_marks": "25", f"m_{ANIL}": "22", f"m_{BALA}": "18"})
check("changing marks records old -> new in the audit log", "Anil: 21.00 -> 22.0" in one("select detail from audit_log where action='internal_marks_saved' order by id desc limit 1")["detail"])
t = flashes(anil.get("/study"))
check("student sees only their own marks", "22/25" in t and "18/25" not in t)

# ---------- doubts ----------
anil.post("/study/ask", data=dict(subject_name="Python Programming", question="What is slicing exactly?"))
dd = one("select * from class_doubts")
check("doubt reaches the teacher's inbox", "What is slicing exactly?" in flashes(rao.get(f"/faculty/class/{c1['id']}/work?tab=doubts")))
check("another faculty cannot answer it", devi.post(f"/faculty/doubt/{dd['id']}/answer", data=dict(answer="x")).status_code == 404)
rao.post(f"/faculty/doubt/{dd['id']}/answer", data=dict(answer="Slicing takes a part: a[1:3]."))
check("answer reaches the student with a notification", "a[1:3]" in flashes(anil.get("/study")) and "Your teacher answered your doubt" in titles("anil@x.in"))
for i in range(5): anil.post("/study/ask", data=dict(question="Question number %d please" % i))
check("students can send at most 5 doubts a day", one("select count(*) n from class_doubts where user_id=?", (ANIL,))["n"] == 5)

# ---------- insights ----------
t = flashes(rao.get(f"/faculty/class/{c1['id']}/work?tab=insights"))
check("insights show class numbers without names by default", "Average attendance" in t and "Anil" not in t)
check("insights open for the teacher only", devi.get(f"/faculty/class/{c1['id']}/work?tab=insights").status_code == 404)

# ---------- question papers ----------
AI["out"] = "SECTION A (2 marks each)\n1. Define a list.\n2. What is a tuple?\nSECTION B (5 marks each)\n1. Explain slicing with examples."
rao.post("/faculty/papers/new", data=dict(class_id=c1["id"], subject_name="Python Programming", n2="2", n5="1", n10="0", duration="1 hour"))
p1 = one("select * from question_papers")
check("draft paper uses the subject's units and marks add up", p1 and p1["status"] == "draft" and p1["total_marks"] == 9 and "Lists and tuples" in AI["last"])
check("paper can't be printed before approval", "/faculty/paper/" in rao.get(f"/faculty/paper/{p1['id']}/print").headers.get("Location", ""))
rao.post(f"/faculty/paper/{p1['id']}", data=dict(act="approve", title="Internal 1 model paper", duration="1 hour", total_marks="9", content=p1["content"] + "\n2. Teacher's own question."))
r = rao.get(f"/faculty/paper/{p1['id']}/print")
check("approved paper prints with the college header and edits", r.status_code == 200 and "Government Degree College, Khairatabad" in flashes(r) and "Teacher&#39;s own question" in flashes(r))
check("papers are never visible to students or other faculty", anil.get(f"/faculty/paper/{p1['id']}").status_code == 302 and devi.get(f"/faculty/paper/{p1['id']}").status_code == 404
      and devi.get(f"/faculty/paper/{p1['id']}/print").status_code == 404)
check("paper generation for another faculty's class is refused", devi.post("/faculty/papers/new", data=dict(class_id=c1["id"], subject_name="Python Programming", n2="1")).status_code == 404)

# ---------- delete + storage cleanup ----------
r = rao.post(f"/faculty/material/{scan}/delete", data=dict(confirm="wrong"), follow_redirects=True)
check("delete needs the exact title typed", "exact title" in flashes(r) and one("select 1 from materials where id=?", (scan,)) is not None)
sf = one("select file_id from material_versions where material_id=?", (scan,))["file_id"]
rao.post(f"/faculty/material/{scan}/delete", data=dict(confirm="Scanned PDF"))
check("material deleted by its owner (audited)", one("select 1 from materials where id=?", (scan,)) is None and one("select 1 from audit_log where action='material_deleted'") is not None)
SM.gc(); check("cleanup waits a day before removing an orphan file", one("select 1 from files where id=?", (sf,)) is not None)
A.q("update files set created=localtimestamp - interval '2 days'"); SM.gc()
check("orphan file removed; files still in use are kept", one("select 1 from files where id=?", (sf,)) is None and one("select 1 from files where id=?", (v1["file_id"],)) is not None
      and one("select 1 from files where id=?", (s1["file_id"],)) is not None)

# ---------- Supabase Storage backend (faked HTTP) ----------
calls = []
class R:
    def __init__(s, code, content=b""): s.status_code, s.content, s.text = code, content, ""
store = {}
def fake_sb(method, path, **kw):
    calls.append((method, path))
    if method == "POST": store[path.split("/", 2)[2]] = kw["data"]; return R(200)
    if method == "GET": return R(200, store.get(path.split("/", 3)[3], b""))
    return R(200)
SM._sb = fake_sb; os.environ.update(SUPABASE_URL="https://x.supabase.co", SUPABASE_SERVICE_KEY="k")
rao.post(f"/faculty/class/{c1['id']}/materials", data=dict(title="Cloud file", publish="1", file=up(b"%PDF-1.4 cloud bytes", "c.pdf")), content_type="multipart/form-data")
cf = one("select f.* from files f join material_versions v on v.file_id=f.id join materials m on m.id=v.material_id where m.title='Cloud file'")
check("with Supabase keys set, files go to Supabase Storage (not the database)", cf["backend"] == "supabase" and cf["data"] is None and cf["path"] and calls[0][0] == "POST")
vid = one("select v.id from material_versions v join materials m on m.id=v.material_id where m.title='Cloud file'")["id"]
check("downloads from Supabase Storage go through the app's permission check", anil.get(f"/file/m/{vid}").data == b"%PDF-1.4 cloud bytes" and deepa.get(f"/file/m/{vid}").status_code == 404)
for k in ("SUPABASE_URL", "SUPABASE_SERVICE_KEY"): os.environ.pop(k)

check("RLS on all new tables", all(r["relrowsecurity"] for r in A.q("""select relrowsecurity from pg_class where relname in ('files','materials','material_versions','ai_drafts',
      'assignments','submissions','class_exams','attendance_sessions','attendance','internal_marks','class_doubts','question_papers')""")))
print(f"\nALL {passed} CHECKS PASSED")
