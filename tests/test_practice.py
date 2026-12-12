"""Teacher practice sets and the instant class test: 10 questions, server scoring, Top 3, deletion after 8 hours. AI is faked."""
import os, sys, io, re, json
os.environ["DATABASE_URL"] = os.environ.get("TEST_DATABASE_URL", "postgresql://postgres@localhost:55432/gp?sslmode=disable")
if not re.search(r"@(localhost|127\.0\.0\.1)(:\d+)?/", os.environ["DATABASE_URL"]):
    sys.exit("Refusing to run: these tests DELETE data. TEST_DATABASE_URL must be a local test database (localhost).")
os.environ.update(SECRET_KEY="t", ADMIN_USER="adm", ADMIN_PASS="pw", CLEANUP_SECONDS="0"); os.environ.pop("GROQ_API_KEY", None)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import app as A, practice_sets as PS, class_tests as CT, file_vault as FV, syllabus as SY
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
RAO = user("Rao", "rao@x.in", "faculty"); DEVI = user("Devi", "devi@x.in", "faculty")
C1 = A.q("insert into classes(faculty_id,course,subjects,code) values(?,'B.Com II','[\"Accounting\"]','AAAA11')", (RAO,), rid=True)
C2 = A.q("insert into classes(faculty_id,course,subjects,code) values(?,'BA I','[\"History\"]','BBBB22')", (DEVI,), rid=True)
names = ["Anil", "Bala", "Charan", "Deepa"]; ids = {n: user(n, n.lower() + "@x.in", cid=C1) for n in names}; user("Outsider", "out@x.in", cid=C2)
rao, devi, out = login("rao@x.in"), login("devi@x.in"), login("out@x.in", "BBBB22"); S = {n: login(n.lower() + "@x.in", "AAAA11") for n in names}
anil = S["Anil"]
SY.save(one("select * from classes where id=?", C1), RAO, "Accounting", None, "", SY.parse("Unit 1: Basics\n- Journal\n- Ledger\nUnit 2: Cash book\n- Simple cash book"), "t")

# ---------- practice sets ----------
t = txt(rao.get("/faculty/practice")); check("the form offers the syllabus units and topics", "Simple cash book" in t and "Accounting" in t)
r = rao.post("/faculty/practice/new", data=dict(class_id=C1, subject_name="Accounting", unit_no="1", topic="Journal")); sid = int(r.headers["Location"].rsplit("/", 1)[1])
check("a set is filed under subject, unit and topic", dict(one("select subject_name, unit_no, unit_title, topic, title, status from practice_sets")) == dict(subject_name="Accounting", unit_no=1, unit_title="Basics", topic="Journal", title="Journal", status="draft"))
check("another teacher can't make or open sets of this class", devi.post("/faculty/practice/new", data=dict(class_id=C1, subject_name="X1")).status_code == 404 and devi.get(f"/faculty/practice/{sid}").status_code == 404 and devi.post(f"/faculty/practice/{sid}/edit", data=dict(act="publish")).status_code == 404)
def act(**d): return rao.post(f"/faculty/practice/{sid}/edit", data=d, follow_redirects=True)
check("an empty set can't be published", "Add at least one question" in txt(act(act="publish")))
act(act="add", q="What is a journal?", opt=["Book of first entry", "A ledger", "A bill", "A bank"], answer="0", why="SECRET-WHY")
check("an unfinished question is refused", "four different options" in txt(act(act="add", q="Bad one?", opt=["a", "b", "b", "c"], answer="0")))
act(act="paste", text="Q: Debit what?\nA) comes in\nB) goes out\nC) nothing\nD) profit\nAnswer: A\n\nQ: Credit what?\nA) comes in\nB) goes out\nC) nothing\nD) loss\nAnswer: B")
A.q("insert into question_bank(category,q,options,answer,why) values('accounts',?,?,2,'')", ("Bank question?", '["1","2","3","4"]')); bid = one("select id from question_bank")["id"]
check("the shared bank can be browsed", "Bank question?" in txt(rao.get(f"/faculty/practice/{sid}?bank=accounts"))); act(act="bank", ids=[str(bid)])
check("typed, pasted and bank questions are all in the set", one("select count(*) n from practice_questions")["n"] == 4)
PS.H.ai = lambda *a, **k: "Q: Drafted by AI?\nA) w\nB) x\nC) y\nD) z\nAnswer: C"
t = txt(act(act="draft", n="5")); check("an AI draft is only shown, not added", "Drafted by AI?" in t and one("select count(*) n from practice_questions")["n"] == 4 and one("select count(*) n from faculty_ai_log")["n"] == 1)
check("students don't see a draft set", "Journal" not in txt(anil.get("/practice")) and anil.get(f"/practice/{sid}").status_code == 404)
act(act="publish"); t = txt(anil.get("/practice"))
check("published: the student sees it under subject, unit and topic, and is told", "Accounting" in t and "Unit 1: Basics" in t and "Journal" in t and one("select 1 from notifications where title like ?", "New practice%"))
check("students of another teacher don't see it", "Journal" not in txt(out.get("/practice")) and out.get(f"/practice/{sid}").status_code == 404 and out.post(f"/practice/{sid}").status_code == 404)
t = txt(anil.get(f"/practice/{sid}")); qs = A.q("select * from practice_questions order by pos"); check("the question page has no answers", t.count('type="radio"') == 16 and "SECRET-WHY" not in t and "answer" not in t.split("<form method")[1].split("</form>")[0].lower().replace("submit answers", ""))
d = {f"q{x['id']}": str(x["answer"]) for x in qs[:3]}; r = anil.post(f"/practice/{sid}", data=dict(d, score="99"), follow_redirects=True); t = txt(r)
check("scored on the server, then answers and reasons are shown", "3 / 4" in t and "SECRET-WHY" in t and one("select score, total from practice_attempts")["score"] == 3)
aid = one("select id from practice_attempts")["id"]; check("a result is private", S["Bala"].get(f"/practice/result/{aid}").status_code == 404)
anil.post(f"/practice/{sid}", data={f"q{x['id']}": str(x["answer"]) for x in qs}); t = txt(anil.get("/practice")); check("past results and the subject average are shown", "best 4/4" in t and "100%" in t and "Recent results" in t)
check("the teacher sees the results", "Anil" in txt(rao.get(f"/faculty/practice/{sid}")) and "4/4" in txt(rao.get(f"/faculty/practice/{sid}")))
act(act="hide"); check("hiding a set keeps past scores", anil.get(f"/practice/{sid}").status_code == 404 and anil.get(f"/practice/result/{aid}").status_code == 200)

# ---------- class test: making it ----------
ai = dict(n=0, imgs=0)
def Q(i, **k): return dict(dict(q="Concept number %s about bank word%s item%s?" % (i, i, i), options=["right %s" % i, "wrong a%s" % i, "wrong b%s" % i, "wrong c%s" % i], answer="right %s" % i, why="Reason %s" % i), **k)
replies = []
def fake(prompt, tokens=6000, images=None, effort="low", task=None): ai["n"] += 1; ai["imgs"] += len(images or []); ai["p"] = prompt; r = replies.pop(0); return r() if callable(r) else r
CT.H.aj = fake
def photo(): b = io.BytesIO(); Image.new("RGB", (300, 200), "white").save(b, "JPEG"); b.seek(0); return (b, "notes.jpg")
def make(c=rao, **k): return c.post("/faculty/class-tests/make", data=dict(dict(class_id=C1, subject_name="Accounting", topic="Bank reconciliation", photo=photo()), **k), follow_redirects=True)
check("a subject, topic and photo are needed", "Enter the subject" in txt(make(topic="")) and "Upload a photo" in txt(make(photo=(io.BytesIO(b""), ""))) and ai["n"] == 0)
check("only the class's teacher", make(devi).status_code == 404)
replies[:] = [dict(readable=False, questions=[])]; check("an unreadable photo gives a clear message and no test", "could not be read" in txt(make()) and one("select count(*) n from class_tests")["n"] == 0)
def down(): raise RuntimeError("x")
replies[:] = [down]; check("AI down: clear message and no test", "AI service did not answer" in txt(make()) and one("select count(*) n from class_tests")["n"] == 0)
bad = [Q(1), Q(1), Q(2, options=["right 2", "x", "x", "y"]), Q(3, answer="not there"), Q(4, options=["right 4", "a", "b", "All of the above"])] + [Q(i) for i in range(5, 11)]
replies[:] = [dict(questions=bad), dict(questions=[Q(i) for i in range(20, 26)])]; ai["n"] = ai["imgs"] = 0; r = make(); t = txt(r); tid = one("select id from class_tests")["id"]
check("exactly 10 good questions; repeated or unclear ones are replaced", one("select count(*) n from class_test_questions")["n"] == 10 and one("select count(distinct q) n from class_test_questions")["n"] == 10 and ai["n"] == 2 and ai["imgs"] == 2)
check("the answers were made with the questions and are right after mixing the options", all(json.loads(x["options"])[x["answer"]].startswith("right") and len(json.loads(x["options"])) == 4 for x in A.q("select * from class_test_questions")))
check("the teacher sees the questions to check, students see nothing", "I checked every question" in t and anil.get(f"/class-test/{tid}", follow_redirects=True).request.path == "/dashboard" and "Bank reconciliation" not in txt(anil.get("/class-tests")))
check("the photo is a 24-hour file only the teacher can open", one("select 1 from temp_files where kind='testphoto' and ref_id=?", tid) and anil.get("/file/%d" % one("select id from temp_files")["id"]).status_code == 404)
rows = A.q("select * from class_test_questions order by pos")
def form(act_, **k):
    d = dict(act=act_)
    for x in rows:
        o = json.loads(x["options"]); d.update({f"{x['id']}_q": x["q"], f"{x['id']}_a": str(x["answer"]), f"{x['id']}_w": x["why"]}); d.update({f"{x['id']}_o{i}": o[i] for i in range(4)})
    d.update(k); return rao.post(f"/faculty/class-tests/{tid}/act", data=d, follow_redirects=True)
check("the teacher can correct a question", "Saved" in txt(form("save", **{f"{rows[0]['id']}_q": "Edited question text?"})) and one("select q from class_test_questions order by pos limit 1")["q"] == "Edited question text?")
check("it can't start unless the teacher confirms the check", "Tick the box" in txt(form("start")) and one("select status from class_tests")["status"] == "draft")
n0 = ai["n"]; form("start", checked="1", minutes="15"); check("started: open for 15 minutes and the class is told", one("select status, closes_at - opened = interval '15 minutes' ok from class_tests")["ok"] and one("select 1 from notifications where title like ?", "Class test started%"))

# ---------- class test: answering ----------
page = txt(anil.get(f"/class-test/{tid}")); check("the AI assistant is not offered during a class test", "gpb-open" not in page and "gpb-open" in txt(anil.get("/practice"))); check("the student page has 10 questions with 4 options and no answers", page.count('type="radio"') == 40 and "Reason " not in page)
check("another class can't open it", out.get(f"/class-test/{tid}", follow_redirects=True).request.path == "/dashboard")
rows = A.q("select * from class_test_questions order by pos")
def ans(good): return {f"q{x['id']}": str(x["answer"] if i < good else (x["answer"] + 1) % 4) for i, x in enumerate(rows)}
def send(n, good, **k): return S[n].post(f"/class-test/{tid}", data=dict(ans(good), **k), follow_redirects=True)
t = txt(send("Bala", 8, score="10")); check("score comes from the stored answers, whatever the browser sends", "8<span" in t and one("select score, total from class_test_subs")["score"] == 8)
check("no answers are shown while the test is open", "right answers appear here when the test closes" in t and "Reason " not in t)
check("scoring uses no AI", ai["n"] == n0)
check("a second submission is refused", "already submitted" in txt(send("Bala", 10)) and one("select score from class_test_subs where user_id=?", ids["Bala"])["score"] == 8)
send("Anil", 6); send("Charan", 8); send("Deepa", 3)
rao.post(f"/faculty/class-tests/{tid}/act", data=dict(act="retake", uid=ids["Anil"])); t = txt(send("Anil", 9)); check("a retake works only when the teacher allows it, and once", one("select score, tries from class_test_subs where user_id=?", ids["Anil"])["score"] == 9 and "already submitted" in txt(send("Anil", 10)))
check("live ranking: marks, then who submitted earlier", [r["name"] for r in CT.ranking(tid)] == ["Anil", "Bala", "Charan", "Deepa"])

# ---------- closing, Top 3, 8 hours ----------
A.q("update class_tests set closes_at=localtimestamp - interval '2 hours'"); t = txt(send("Deepa", 10))
check("after the time is over no answers are accepted", "already closed" in t and one("select score from class_test_subs where user_id=?", ids["Deepa"])["score"] == 3)
check("it closed at its planned time, not when the server noticed", one("select closed_at = closes_at ok, status from class_tests")["ok"])
check("now the student sees the right answers", "Reason " in txt(S["Bala"].get(f"/class-test/{tid}")))
t = txt(rao.get("/faculty")); check("the faculty dashboard shows the Top 3 with scores, in order", t.index("Anil") < t.index("Bala") < t.index("Charan") and "9/10" in t and "Top 3" in t and "Deepa" not in t.split("Top 3")[1][:2500])
check("students can't open teacher pages", anil.get(f"/faculty/class-tests/{tid}").status_code in (302, 403))
A.q("update class_tests set closed_at=localtimestamp - interval '7 hours 59 minutes'"); FV.sweep(); check("before 8 hours everything is still there", one("select count(*) n from class_test_subs")["n"] == 4)
A.q("update class_tests set closed_at=localtimestamp - interval '8 hours 1 minute'"); FV.sweep()
check("after 8 hours questions, answers, submissions and photo are gone", [one("select count(*) n from " + x)["n"] for x in ("class_tests", "class_test_questions", "class_test_subs")] == [0, 0, 0] and not one("select 1 from temp_files where kind='testphoto'"))
w = A.q("select rank, name, score from class_test_winners order by rank"); check("only the Top 3 names and scores stay", [(x["rank"], x["name"], x["score"]) for x in w] == [(1, "Anil", 9), (2, "Bala", 8), (3, "Charan", 8)] and "Anil" in txt(rao.get("/faculty")))
check("other records are untouched", one("select count(*) n from practice_attempts")["n"] == 2 and one("select count(*) n from users")["n"] == 7 and len(SY.of_class(C1)) == 1)
# server was off the whole time: one clean-up round after the restart does everything
replies[:] = [dict(questions=[Q(i) for i in range(10)])]; make(topic="Ledger"); tid = one("select id from class_tests")["id"]; rows = A.q("select * from class_test_questions order by pos"); form("start", checked="1", minutes="10"); send("Deepa", 5)
A.q("update class_tests set closes_at=localtimestamp - interval '9 hours'"); FV.sweep(); check("works after a restart: closed, ranked and deleted in one round", one("select count(*) n from class_tests")["n"] == 0 and one("select name, score from class_test_winners where topic='Ledger'")["name"] == "Deepa")
print(f"\nALL {passed} CHECKS PASSED")
