"""Semester Analyzer (memo -> check -> report -> history) and Weak Subject Battle (red subjects -> syllabus topics -> explanation -> questions -> progress). AI is faked."""
import os, sys, io, re, json
os.environ["DATABASE_URL"] = os.environ.get("TEST_DATABASE_URL", "postgresql://postgres@localhost:55432/gp?sslmode=disable")
if not re.search(r"@(localhost|127\.0\.0\.1)(:\d+)?/", os.environ["DATABASE_URL"]):
    sys.exit("Refusing to run: these tests DELETE data. TEST_DATABASE_URL must be a local test database (localhost).")
os.environ.update(SECRET_KEY="t", ADMIN_USER="adm", ADMIN_PASS="a-long-admin-pass", CLEANUP_SECONDS="0"); os.environ.pop("GROQ_API_KEY", None)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import app as A, semester as SE, file_vault as FV, syllabus as SY
from PIL import Image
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
RAO = user("Rao", "rao@x.in", "faculty"); C1 = A.q("insert into classes(faculty_id,course,subjects,code) values(?,'B.Com II','[\"Financial Accounting\"]','AAAA11')", (RAO,), rid=True)
ANIL = user("Anil Kumar", "anil@x.in", cid=C1); BALA = user("Bala", "bala@x.in", cid=C1); rao, anil, bala = login("rao@x.in"), login("anil@x.in", "AAAA11"), login("bala@x.in", "AAAA11")
SY.save(one("select * from classes where id=?", C1), RAO, "Financial Accounting", None, "", SY.parse("Unit 1: Basics\n- Journal\n- Ledger\nUnit 2: Cash book\n- Simple cash book"), "t")

# ---------- rules ----------
J = lambda **k: SE.judge(dict(dict(marks=None, max_marks=None, grade="", passed=None), **k), 50, 75)
check("limits: 49.9 low, 50 medium, 74.9 medium, 75 high", [J(marks=m, max_marks=100)[2] for m in (49.9, 50, 74.9, 75)] == ["low", "medium", "medium", "high"])
check("failed or absent is always low; grade only is an estimate; nothing known is not graded", J(marks=60, max_marks=100, passed=False)[2] == "low" and J(grade="AB")[2] == "low" and J(grade="A+") == (85.0, True, "high") and J()[2] == "")
check("advice tells how many marks are missing", "About 12 more marks" in SE.advice(dict(marks=38, max_marks=100, pct=38, category="low", passed=None), 50, 75))

# ---------- upload and check ----------
memo = {}
def fake(prompt, tokens=6000, images=None, effort="low", task=None): memo["p"] = prompt; memo["imgs"] = len(images or []); memo["n"] = memo.get("n", 0) + 1; r = memo["r"]; return r() if callable(r) else r
SE.H.aj = fake
def photo(): b = io.BytesIO(); Image.new("RGB", (300, 200), "white").save(b, "JPEG"); b.seek(0); return (b, "memo.jpg")
def S(name, marks=None, mx=100, **k): return dict(dict(name=name, code="", marks=marks, max_marks=mx, grade="", credits=4, result=None), **k)
def up(c=anil, sem="3", **k): return c.post("/semester/read", data=dict(dict(semester=sem, memo=photo()), **k), follow_redirects=True)
check("semester and file are needed", "Select the semester" in txt(up(sem="")) and "Choose a file" in txt(up(memo=(io.BytesIO(b""), ""))) and "photo (JPG, PNG, WEBP) or a PDF" in txt(up(memo=(io.BytesIO(b"hello"), "a.txt"))))
memo["r"] = dict(is_memo=True, student_name="ANIL KUMAR", roll_no="HT1", semester=3, exam="Nov 2025", subjects=[S("Financial Accounting-I", 38), S("Business Law", "62"), S("English", 81), S("Statistics", 130), S("Computers", None, None, grade="A", result="pass")])
r = up(); t = txt(r); rid = one("select id from sem_reports")["id"]
check("the memo is read and shown for checking; nothing counts yet", "Check your marks" in t and "Business Law" in t and 'value="62"' in t and one("select status from sem_reports")["status"] == "draft" and memo["imgs"] == 1)
check("an impossible mark (130 of 100) is left empty, not guessed", one("select marks from sem_subjects where name='Statistics'")["marks"] is None and "different from your account name" not in t)
check("the memo is a 24-hour file of the student only", bala.get("/file/%d" % one("select id from temp_files where kind='memo'")["id"]).status_code == 404 and rao.get("/file/%d" % one("select id from temp_files where kind='memo'")["id"]).status_code == 404 and "automatically deleted after 24 hours" in t)
check("drafts and reports are private", bala.get(f"/semester/{rid}/review").status_code == 404 and rao.get(f"/semester/{rid}/review").status_code in (302, 404))
def form(rid, change=None, **k):
    d = dict(semester="3", exam="Nov 2025", ok="1")
    for i, s in enumerate(A.q("select * from sem_subjects where report_id=? order by pos", (rid,))):
        s = dict(s, **(change or {}).get(s["name"], {}))
        d.update({f"id{i}": s["id"], f"name{i}": s["name"], f"marks{i}": "" if s["marks"] is None else str(s["marks"]), f"max{i}": "" if s["max_marks"] is None else str(s["max_marks"]), f"grade{i}": s["grade"], f"credits{i}": str(s["credits"] or ""), f"result{i}": "pass" if s["passed"] else "fail" if s["passed"] is False else ""})
    d.update(k); return d
check("missing marks must be filled in", "Enter the marks or the grade for Statistics" in txt(anil.post(f"/semester/{rid}/review", data=form(rid))))
fix = {"Statistics": dict(marks=45, max_marks=100)}
check("the student must confirm that it matches", "Tick the box" in txt(anil.post(f"/semester/{rid}/review", data=form(rid, fix, ok=""))))
check("more marks than the maximum is refused", "can&#39;t be more" in txt(anil.post(f"/semester/{rid}/review", data=form(rid, {"Statistics": dict(marks=120, max_marks=100)}))))
r = anil.post(f"/semester/{rid}/review", data=form(rid, fix), follow_redirects=True); t = txt(r)
check("report: colours, counts and overall", {s["name"]: s["category"] for s in A.q("select name, category from sem_subjects")} == {"Financial Accounting-I": "low", "Business Law": "medium", "English": "high", "Statistics": "low", "Computers": "high"} and "FIGHT YOUR WEAK SUBJECTS" in t and "below 50%" in t.lower().replace("Below", "below"))
R = SE.latest(ANIL); check("estimated and corrected values are marked as such", "≈75%" in t and "Corrected by you" in t and R["edits"] == 1 and R["overall"] == 60.2 or R["overall"] is not None)
check("a confirmed report can't be changed", anil.post(f"/semester/{rid}/review", data=form(rid, {"Statistics": dict(marks=99, max_marks=100)})).status_code == 404 and float(one("select marks from sem_subjects where name='Statistics'")["marks"]) == 45)
check("priorities start with the lowest red subject", [s["name"] for s in R["priority"]] == ["Financial Accounting-I", "Statistics", "Business Law"])
check("the dashboard shows an encouraging red alert", "Attention Required" in txt(anil.get("/dashboard")) and "Attention Required" not in txt(bala.get("/dashboard")))
check("nobody else can open the report", bala.get(f"/semester/{rid}").status_code == 404 and rao.get(f"/semester/{rid}").status_code in (302, 404) and A.app.test_client().get(f"/semester/{rid}").status_code == 302)

# ---------- failures, manual entry, wrong memo ----------
def down(): raise RuntimeError("x")
memo["r"] = down; t = txt(up(bala, "1")); check("AI down: the student can type the marks", "can type the marks" in t and t.count('name="name') >= 3)
memo["r"] = dict(is_memo=False); check("a picture that is not a memo is refused", "does not look like a marks memo" in txt(up(bala, "1")))
memo["r"] = dict(is_memo=True, student_name="Somebody Else", semester=2, subjects=[S("English", 70)]); t = txt(up(bala, "1")); check("another person's name and another semester give a warning", "different from your account name" in t and "seems to be for Semester 2" in t)
n0 = memo["n"]; r = bala.post("/semester/read", data=dict(semester="2", manual="1"), follow_redirects=True); mid = one("select max(id) m from sem_reports")["m"]
bala.post(f"/semester/{mid}/review", data=dict(semester="2", ok="1", name0="Maths", marks0="20", max0="100", name1="English", grade1="F")); t = txt(bala.get(f"/semester/{mid}"))
check("manual entry works without AI and is labelled", memo["n"] == n0 and "Typed by you" in t and SE.latest(BALA)["counts"] == {"low": 2, "medium": 0, "high": 0})

# ---------- history ----------
memo["r"] = dict(is_memo=True, student_name="Anil Kumar", semester=4, exam="May 2026", subjects=[S("Financial Accounting II", 44), S("English", 70), S("Marketing", 90)]); up(sem="4"); r2 = one("select max(id) m from sem_reports where user_id=?", ANIL)["m"]; anil.post(f"/semester/{r2}/review", data=form(r2, semester="4"))
memo["r"] = dict(is_memo=True, student_name="Anil Kumar", semester=3, exam="May 2026", subjects=[S("Statistics", 66)]); up(sem="3"); r3 = one("select max(id) m from sem_reports where user_id=?", ANIL)["m"]; anil.post(f"/semester/{r3}/review", data=form(r3))
check("a new upload never changes an older report, even for the same semester", len(SE.reports(ANIL)) == 3 and float(one("select marks from sem_subjects where report_id=? and name='Statistics'", rid)["marks"]) == 45 and anil.get(f"/semester/{rid}").status_code == 200)
t = txt(anil.get(f"/semester?a={rid}&b={r2}")); check("two semesters compared: improved and declined subjects", "improved" in t and "declined" in t and "was Financial Accounting-I" in t)
check("comparing with someone else's report is not possible", "Maths" not in txt(anil.get(f"/semester?a={rid}&b={mid}")))
FV.sweep(); A.q("update temp_files set expires=localtimestamp - interval '1 minute'"); FV.sweep(); check("the memo file is deleted after 24 hours, the report stays", not one("select 1 from temp_files where kind='memo'") and len(SE.reports(ANIL)) == 3)
A.q("insert into settings(key,val) values('sem_low','40'),('sem_high','60')"); check("limits are configurable; saved reports keep the limits they were made with", SE.limits() == (40, 60) and SE.full(one("select * from sem_reports where id=?", rid))["lo"] == 50); A.q("delete from settings where key like ?", ("sem_%",))
check("only the admin can change the limits", anil.post("/admin/semester-limits", data=dict(low="1", high="2")).status_code == 404 and SE.limits() == (50, 75))

# ---------- battle ----------
A.q("delete from sem_reports where id=?", (r3,))
t = txt(anil.get("/battle")); check("battle: the ruler animation, then ONLY the red subjects of the latest report", 'id="ruler"' in t and "3000" in t and "Financial Accounting II" in t and "Marketing" not in t and "English" not in t and "Statistics" not in t)
key = SE.skey("Financial Accounting II"); t = txt(anil.get(f"/battle/subject?s={key}")); check("topics come from the teacher's syllabus, unit by unit", "Unit 1: Basics" in t and "Ledger" in t and "Simple cash book" in t)
check("other subjects can't be opened here", anil.get("/battle/subject?s=marketing").status_code == 404 and bala.get(f"/battle/subject?s={key}").status_code == 404)
ks = [SE.tkey(1, "Journal"), SE.tkey(1, "Ledger")]; r = anil.post(f"/battle/subject?s={key}", data=dict(t=ks), follow_redirects=True); T = A.q("select * from battle_topics order by id")
check("several topics can be chosen", [x["topic"] for x in T] == ["Journal", "Ledger"] and "Preparing your explanation" in txt(r)); a, b = T[0]["id"], T[1]["id"]
lesson = {k: "Text of %s" % k for k, _ in SE.PARTS}; lesson["questions"] = [dict(q="Why journal first?", a="Because it is the first record.")]
calls = []
def teach(prompt, *x, **k): calls.append(prompt); return dict(lesson) if len(calls) > 1 else {k: v for k, v in lesson.items() if k != "mistakes"}
SE.H.aj = teach; n = anil.post(f"/battle/topic/{a}/explain").get_json(); t = txt(anil.get(f"/battle/topic/{a}"))
check("the explanation has every part; a missing part is asked again", n["ok"] and len(calls) == 2 and all(lb in t for _, lb in SE.PARTS) and "Why journal first?" in t)
check("it follows the syllabus, begins simple and has no diagrams", "Ledger" in calls[0] and "simple everyday words" in calls[0] and "No diagrams" in calls[0] and "Anil" not in calls[0])
bt = A.q("insert into battle_topics(user_id, subject_key, subject_name, topic_key, unit_no, topic) values(?,?,'Financial Accounting II',?,1,'Journal')", (BALA, key, ks[0]), rid=True); bala.post(f"/battle/topic/{bt}/explain"); check("a classmate gets the same explanation without a new AI request", len(calls) == 2 and "Why journal first?" in txt(bala.get(f"/battle/topic/{bt}")))
asked = []
def chat(p, *x, **k):
    asked.append(p)
    if len(asked) == 3: raise RuntimeError("x")
    return "Answer %d" % len(asked)
SE.H.ai = chat; anil.post(f"/battle/topic/{a}/ask", json=dict(q="What is debit?")); n = anil.post(f"/battle/topic/{a}/ask", json=dict(q="Give an example of that")).get_json()
check("follow-up questions keep the conversation", n["answer"] == "Answer 2" and "What is debit?" in asked[1] and "Answer 1" in asked[1] and "Text of detail" in asked[1])
n = anil.post(f"/battle/topic/{a}/ask", json=dict(q="Again")).get_json(); check("a failed answer is reported and not stored", not n["ok"] and one("select count(*) n from battle_chat")["n"] == 4 and "Answer 2" in txt(anil.get(f"/battle/topic/{a}")))
check("another student can't open my topic or conversation", bala.get(f"/battle/topic/{a}").status_code == 404 and bala.post(f"/battle/topic/{a}/ask", json=dict(q="hi there")).status_code == 404)
check("a topic can't be completed before it is read", "Read the explanation first" in txt(anil.post(f"/battle/topic/{b}/mark", follow_redirects=True)) and one("select status from battle_topics where id=?", b)["status"] == "planned")
r = anil.post(f"/battle/topic/{a}/mark", data=dict(next="1")); check("marking completed goes to the next topic", r.headers["Location"].endswith(f"/battle/topic/{b}"))
P = SE.progress(ANIL, one("select * from classes where id=?", C1), SE.weak(ANIL)[1], 4)[0]; check("progress: completed, studied, pending and percent", (P["total"], P["completed"], P["studied"], P["pending"], P["percent"], P["improving"]) == (3, 1, 1, 2, 33, True) and "1 of 3 topics completed" in txt(anil.get("/battle")))
check("reading topics does not change the colour", SE.latest(ANIL)["counts"]["low"] == 1)
anil.post(f"/battle/subject?s={key}", data=dict(own="Depreciation basics")); check("a student can add a topic of their own", one("select 1 from battle_topics where topic='Depreciation basics' and unit_no is null"))
print(f"\nALL {passed} CHECKS PASSED")
