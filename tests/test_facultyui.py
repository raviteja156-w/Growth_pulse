"""Faculty pages: every link works, four languages on every page, blue theme only, files open inside the app, the student's attachment is deleted only after
the answer is saved, homework answers page, and only instant tests (no exam screens)."""
import os, sys, io, re, json
from html import unescape
os.environ["DATABASE_URL"] = os.environ.get("TEST_DATABASE_URL", "postgresql://postgres@localhost:55432/gp?sslmode=disable")
if not re.search(r"@(localhost|127\.0\.0\.1)(:\d+)?/", os.environ["DATABASE_URL"]):
    sys.exit("Refusing to run: these tests DELETE data. TEST_DATABASE_URL must be a local test database (localhost).")
os.environ.update(SECRET_KEY="t", ADMIN_USER="adm", ADMIN_PASS="pw", CLEANUP_SECONDS="0", EXAM_FEATURES="0"); os.environ.pop("GROQ_API_KEY", None)
os.environ.update(ADMIN_PATH="adminlogin", ADMIN_TOTP_SECRET="JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); sys.path.insert(0, ROOT)
import app as A, file_vault as fv, faculty_module as FM, i18n, doc_viewer as DV
from PIL import Image
A.app.config.update(TESTING=True, CSRF_OFF=True)
passed = 0
def check(name, cond, info=""):
    global passed
    print(("PASS " if cond else "FAIL ") + name, "" if cond else info); assert cond, name; passed += 1
def txt(r): return unescape(r.get_data(as_text=True))
def one(s, *a): return A.q(s, a, one=True)
def img(fmt="PNG", color="white"):
    b = io.BytesIO(); Image.new("RGB", (80, 50), color).save(b, fmt); return b.getvalue()
def pdf(n=3):
    b = io.BytesIO(); p = [Image.new("RGB", (60, 60), "gray") for _ in range(n)]; p[0].save(b, "PDF", save_all=True, append_images=p[1:]); return b.getvalue()
def f(data, name): return (io.BytesIO(data), name)
pw = A.make_pw("secret1")
def user(name, email, role="student", cid=None, st="verified"):
    return A.q("insert into users(name,email,phone,pw,role,pay_status,access,class_id,verified,id_number,id_status) values(?,?,'9111111111',?,?,'approved','free',?,true,'ID-'||?,?)", (name, email, pw, role, cid, name, st), rid=True)
def login(email, fac=False, code=""):
    A._fails.clear(); c = A.app.test_client(); c.set_cookie("gp_demo", "1")
    c.post("/faculty/login" if fac else "/login", data=dict(email=email, password="secret1", class_code=code)); return c

RAO, DEVI = user("Rao", "rao@x.in", "faculty"), user("Devi", "devi@x.in", "faculty")
def cls(fid, course, code, subj): return A.q("insert into classes(faculty_id,course,subjects,code) values(?,?,?,?)", (fid, course, json.dumps([subj]), code), rid=True)
C1, C3, C2 = cls(RAO, "B.Com II", "AAAA11", "Accounting"), cls(RAO, "B.Com III", "AAAA33", "Audit"), cls(DEVI, "BA I", "BBBB22", "History")
ANIL, BALA, CHITRA = user("Anil", "anil@x.in", cid=C1), user("Bala", "bala@x.in", cid=C1), user("Chitra", "c@x.in", cid=C2)
rao, devi, anil, bala = login("rao@x.in", True), login("devi@x.in", True), login("anil@x.in", code="AAAA11"), login("bala@x.in", code="AAAA11")
fv.identity_put(ANIL, "student", fv.check(type("F", (), dict(filename="id.png", read=lambda s, n=-1: img()))(), "id")[0], {}, dict(name="Anil"), "verified")

# ---------- fill every page with something ----------
anil.post("/study/ask", data=dict(subject_name="Accounting", question="How is this ledger balanced?", files=[f(img("JPEG"), "photo.jpg"), f(pdf(), "sheet.pdf"), f(b"plain words here", "note.txt")]))
bala.post("/study/ask", data=dict(subject_name="Accounting", question="What is a trial balance?", files=[f(img("WEBP"), "bala.webp")]))
D1, D2 = [x["id"] for x in A.q("select id from class_doubts order by id")]
rao.post(f"/faculty/class/{C1}/materials", data=dict(title="Unit 1 notes", kind="notes", subject_name="Accounting", publish="1", file=f(pdf(), "u1.pdf")), follow_redirects=True)
mat = one("select id from materials") or {}
A.q("insert into assignments(class_id,faculty_id,subject_name,title,instructions,due,max_marks) values(?,?,'Accounting','Book keeping steps','Write 5 steps',localtimestamp + interval '2 days',10)", (C1, RAO))
AID = one("select id from assignments")["id"]
anil.post(f"/study/assignment/{AID}", data=dict(text="my five steps", file=f(pdf(1), "answer.pdf")))
SID = one("select id from submissions")["id"]
rao.post("/faculty/practice/new", data=dict(class_id=C1, subject_name="Accounting", topic="Ledger", title="Ledger"))
PS = one("select id from practice_sets")["id"]
rao.post("/faculty/opportunities", data=dict(act="save", kind="job", title="Clerk", org="Bank", link="https://example.org/a", mode="Online"))
user("Newbie", "new@x.in", cid=C1, st="pending"); nid = one("select id from users where email='new@x.in'")["id"]
fv.identity_put(nid, "student", fv.check(type("F", (), dict(filename="id.png", read=lambda s, n=-1: img()))(), "id")[0], {}, dict(name="Newbie"), "pending")
rao.post(f"/faculty/class/{C1}/announce", data=dict(title="Bring record books", body="On Monday", days="7"))
A.q("insert into question_papers(faculty_id,class_id,subject_name,title,content,total_marks,status) values(?,?,'Accounting','Old paper','1. Define a ledger',20,'draft')", (RAO, C1))
QP = one("select id from question_papers")["id"]
for st in ("draft", "open", "closed"):
    tid = A.q("insert into class_tests(class_id,faculty_id,subject_name,topic,status,opened,closes_at,closed_at) values(?,?,'Accounting',?,?,localtimestamp,localtimestamp + interval '15 minutes',?)", (C1, RAO, "Topic " + st, st, None if st != "closed" else __import__("datetime").datetime.now()), rid=True)
    for p in range(10): A.q("insert into class_test_questions(test_id,pos,q,options,answer,why) values(?,?,?,?,1,'because')", (tid, p, f"Question text {p}?", json.dumps(["a1", "b1", "c1", "d1"])))
TESTS = [x["id"] for x in A.q("select id from class_tests order by id")]

PAGES = ["/faculty", "/faculty/classes", f"/faculty/class/{C1}", "/faculty/account", "/faculty/doubts", "/faculty/doubts?st=all", "/faculty/doubts?st=closed", f"/faculty/doubt/{D1}", "/faculty/submissions", "/faculty/submissions?st=done",
         f"/faculty/class/{C1}/work", f"/faculty/class/{C1}/work?tab=assignments", f"/faculty/class/{C1}/work?tab=insights", f"/faculty/class/{C1}/work?tab=insights&names=1", f"/faculty/class/{C3}/work",
         f"/faculty/assignment/{AID}", f"/faculty/material/{mat.get('id')}", "/faculty/class-tests", "/faculty/practice", f"/faculty/practice/{PS}", "/faculty/syllabus", "/faculty/papers", f"/faculty/paper/{QP}", "/faculty/verify",
         "/faculty/opportunities", "/faculty/opportunities?st=pending", "/faculty/opportunities?st=questions", "/faculty/opportunities?st=resources", "/faculty/class/new", "/notifications"] + [f"/faculty/class-tests/{x}" for x in TESTS]

# ---------- every page opens, every link on it works ----------
links, bad = {}, []
for p in PAGES:
    r = rao.get(p); h = r.get_data(as_text=True)
    if r.status_code != 200: bad.append((p, r.status_code)); continue
    for u in re.findall(r'(?:href|data-view|src)="(/[^"]*)"', h): links.setdefault(unescape(u).split("#")[0], p)
check("every faculty page opens", not bad, bad)
for u, p in links.items():
    if u.startswith(("/logout", "/static")) or "/lang/" in u: continue
    r = rao.get(u); loc = r.headers.get("Location", "")
    if r.status_code not in (200, 302) or (r.status_code == 302 and "/faculty" not in loc): bad.append((p, u, r.status_code, loc))
check(f"all {len(links)} links, buttons and pictures on the faculty pages lead somewhere", not bad, bad)
act = set()
for p in PAGES: act |= {unescape(x) for x in re.findall(r'<form[^>]*action="([^"]*)"', rao.get(p).get_data(as_text=True))}
ad = A.app.url_map.bind("localhost"); lost = []
for a in act - {"", "#bank"}:      # "#bank" is the search box of the page itself
    try: ad.match(a.split("?")[0], method="POST")
    except Exception:
        try: ad.match(a.split("?")[0], method="GET")
        except Exception as e: lost.append((a, e))
check(f"all {len(act)} form buttons send to an existing address", not lost, lost)
for p in PAGES[1:]:
    h = txt(rao.get(p))
    if 'class="fac-nav"' not in h or ('class="back"' not in h): bad.append(p)
check("every faculty page has the menu, and every inner page a back button", not bad, bad)
h = txt(rao.get("/faculty")); check("the student-doubts box leads to the doubts page", re.search(r'<a href="/faculty/doubts" class="fac-wait hot">.*?Student doubts', h, re.S) and "How is this ledger balanced?" in txt(rao.get("/faculty/doubts")))
check("the old doubts address leads to the new page", rao.get(f"/faculty/class/{C1}/work?tab=doubts").headers["Location"].endswith(f"/faculty/doubts?cid={C1}"))
check("another teacher sees neither these doubts nor the answers", "ledger" not in txt(devi.get("/faculty/doubts?st=all")) and "Anil" not in txt(devi.get("/faculty/submissions")) and devi.get(f"/faculty/doubts?cid={C1}").status_code == 404)
check("students can't open the faculty pages", all(anil.get(p).status_code in (302, 403, 404) for p in ("/faculty/doubts", "/faculty/submissions", "/faculty/classes", f"/faculty/class/{C1}", "/faculty/account", f"/faculty/view/t/1")))

# ---------- theme ----------
css = open(os.path.join(ROOT, "static", "app.css"), encoding="utf-8").read(); GREEN = re.compile(r"#39FF14|#20E83A|57,\s*255,\s*20|#34d399|#1F5E4B", re.I)
for p in PAGES:
    h = rao.get(p).get_data(as_text=True)
    if GREEN.search(h) or not re.search(r'<body class="[^"]*\bfac\b', h): bad.append((p, GREEN.findall(h)[:3]))
check("no green is left on any faculty page and all use the blue theme", not bad, bad)
check("the faculty picture has no green board any more", not GREEN.search(open(os.path.join(ROOT, "static", "img", "faculty.svg"), encoding="utf-8").read()))
v = A.app.test_client(); v.set_cookie("gp_demo", "1"); check("faculty login and registration are blue too", all(re.search(r'<body class="[^"]*\bfac\b', txt(v.get(p))) for p in ("/faculty/login", "/faculty/register")))
h = anil.get("/dashboard").get_data(as_text=True); anil.set_cookie("gp_lang", "te"); h2 = anil.get("/dashboard").get_data(as_text=True)
check("the student dashboard keeps its own look and stays in English", not re.search(r'<body class="[^"]*\bfac\b', h) and 'class="lang"' not in h and "L10N=" not in h and not re.search("[ఀ-౿]", h2) and 'lang="en"' in h2)

# ---------- languages ----------
r = rao.get("/lang/te?next=/faculty/doubts"); check("choosing a language returns to the same page", r.status_code == 302 and r.headers["Location"].endswith("/faculty/doubts"))
check("the choice stays on every page", all("సందేహాలు" in txt(rao.get(p)) for p in ("/faculty", "/faculty/syllabus", "/notifications")))
check("a foreign address is never followed", rao.get("/lang/hi?next=https://evil.example/x").headers["Location"] in ("/", "http://localhost/") and rao.get("/lang/hi?next=//evil.example").headers["Location"] in ("/", "http://localhost/"))
for code, rx in (("te", "[ఀ-౿]"), ("hi", "[ऀ-ॿ]"), ("tg", "cheyandi|chudandi|ivvandi|undi|untayi")):
    rao.get(f"/lang/{code}"); i18n.missing.clear(); few = []
    for p in PAGES:
        h = rao.get(p).get_data(as_text=True)
        if len(re.findall(rx, re.sub(r"(?s)<aside.*?</aside>|<script.*?</script>|<details class=\"lang\".*?</details>", "", h))) < (30 if code != "tg" else 1): few.append(p)
        if 'class="lang"' not in h: few.append((p, "no switcher"))
    check(f"{code}: no sentence is missing a translation on {len(PAGES)} pages", not i18n.missing, sorted(i18n.missing)); check(f"{code}: every page is really translated and has the switcher", not few, few)
rao.get("/lang/te"); i18n.missing.clear()
r = rao.post(f"/faculty/submission/{SID}/grade", data=dict(marks="99", back="list"), follow_redirects=True); check("messages are translated too", "మార్కులు 0 నుంచి 10 మధ్య ఉండాలి" in txt(r) and not i18n.missing, i18n.missing)
check("typed text of people is never translated", "my five steps" in txt(r) and "Book keeping steps" in txt(r))
for p in ("/faculty/login", "/faculty/register"):
    v.set_cookie("gp_lang", "hi");
    if not re.search("[ऀ-ॿ]{4}", txt(v.get(p))): bad.append(p)
check("login and registration are translated", not bad and not i18n.missing, (bad, i18n.missing))
rao.get("/lang/en"); check("back to English", "What would you like to do today?" in txt(rao.get("/faculty")))
src = " ".join(open(os.path.join(ROOT, n + ".py"), encoding="utf-8").read() for n in ("faculty_module", "routes_faculty", "class_tests", "practice_sets", "syllabus"))
check("the dictionary is complete: four texts in every line", len(i18n.T) > 800 and all(all(x.values()) for x in i18n.T.values()))

# ---------- opening files inside the app ----------
F = {x["filename"]: x["id"] for x in A.q("select id, filename from temp_files")}
j = rao.get(f"/faculty/view/t/{F['photo.jpg']}").get_json(); check("a photo opens as a picture", j["type"] == "image" and rao.get(j["src"]).data[:2] == b"\xff\xd8" and "attachment" not in rao.get(j["src"]).headers.get("Content-Disposition", ""))
j = rao.get(f"/faculty/view/t/{F['sheet.pdf']}").get_json(); r = rao.get(j["page"] + "1"); check("a PDF opens page by page", j["type"] == "pages" and j["total"] == 3 and r.status_code == 200 and r.mimetype == "image/jpeg" and "no-store" in r.headers["Cache-Control"])
check("a page that does not exist is refused", rao.get(j["page"] + "7").status_code == 404)
j = rao.get(f"/faculty/view/t/{F['note.txt']}").get_json(); check("a text file shows its words", j["type"] == "text" and "plain words here" in j["text"])
check("WEBP opens as a picture", rao.get(f"/faculty/view/t/{F['bala.webp']}").get_json()["type"] == "image")
check("homework answers and notes open the same way", rao.get(f"/faculty/view/s/{SID}").get_json()["type"] == "pages" and rao.get(f"/faculty/view/m/{one('select id from material_versions')['id']}").get_json()["type"] == "pages")
for u in (f"/faculty/view/t/{F['photo.jpg']}", f"/faculty/view/t/{F['sheet.pdf']}", f"/faculty/view/t/{F['sheet.pdf']}/page/0", f"/faculty/view/s/{SID}", f"/faculty/view/c/{D1}", f"/faculty/view/v/{nid}"):
    if devi.get(u).status_code != 404 or anil.get(u).status_code not in (302, 403, 404) or A.app.test_client().get(u).status_code not in (302, 401, 404): bad.append(u)
check("another teacher, students and visitors can't view any of them", not bad, bad)

# ---------- delete after the answer, and only then ----------
def files(d): return [x["filename"] for x in A.q("select filename from temp_files where kind='doubt' and ref_id=? order by id", (d,))]
rao.post(f"/faculty/doubt/{D1}/answer", data=dict(answer="")); check("no answer, nothing deleted", len(files(D1)) == 3)
real = FM.H.q
def broken(sql, *a, **k):
    if sql.startswith("update class_doubts set answer"): raise RuntimeError("database is away")
    return real(sql, *a, **k)
FM.H.q = broken; r = rao.post(f"/faculty/doubt/{D1}/answer", data=dict(answer="Total both sides."), follow_redirects=True); FM.H.q = real
check("saving fails: the file stays, the teacher is told, nothing is marked answered", len(files(D1)) == 3 and "could not be saved" in txt(r) and one("select status from class_doubts where id=?", D1)["status"] != "answered")
r = rao.post(f"/faculty/doubt/{D1}/answer", data=dict(answer="Total both sides.", files=[f(pdf(1), "solution.pdf")]), follow_redirects=True)
check("answer saved: the student's files are gone from storage", files(D1) == [] and "was deleted from storage" in txt(r) and one("select status, answer from class_doubts where id=?", D1) == {"status": "answered", "answer": "Total both sides."})
check("the teacher comes back to the doubts page", 'class="chips mt-4"' in txt(r) and "Student doubts" in txt(r))
check("the solution, the question and other students' files stay", one("select count(*) n from temp_files where kind='doubt_ans'")["n"] == 1 and files(D2) == ["bala.webp"] and one("select question from class_doubts where id=?", D1)["question"] == "How is this ledger balanced?" and fv.identity_bytes(ANIL))
check("a deleted file can't be opened any more, also not from memory", rao.get(f"/faculty/view/t/{F['sheet.pdf']}/page/0").status_code == 404 and rao.get(f"/faculty/view/t/{F['photo.jpg']}").status_code == 404 and anil.get(f"/file/{F['photo.jpg']}").status_code in (302, 404, 410))
check("the student still sees the question and the answer", "Total both sides." in txt(anil.get("/study")) and "How is this ledger balanced?" in txt(anil.get("/study")))
drop = fv.temp_drop; fv.temp_drop = lambda *a, **k: 0
r = rao.post(f"/faculty/doubt/{D2}/answer", data=dict(answer="A list of balances."), follow_redirects=True); fv.temp_drop = drop
check("deleting fails: the answer is kept, the teacher is told, the file is closed at once", "could not be deleted right now" in txt(r) and one("select status from class_doubts where id=?", D2)["status"] == "answered" and files(D2) == ["bala.webp"] and rao.get(f"/faculty/view/t/{F['bala.webp']}").status_code == 404)
fv.sweep(); check("the regular clean-up removes it afterwards", files(D2) == [])

# ---------- homework answers: explained and simple ----------
h = txt(rao.get("/faculty/submissions")); check("the page explains submissions and marks", "What is a submission?" in h and "What are marks?" in h and "not exam marks" in h and "Anil" in h)
r = rao.post(f"/faculty/submission/{SID}/grade", data=dict(marks="8", feedback="Good", back="list"), follow_redirects=True)
check("marks can be given from the list", "Marks saved" in txt(r) and "Nothing to check" in txt(r) and float(one("select marks from submissions")["marks"]) == 8 and "Good" in txt(rao.get("/faculty/submissions?st=done")))

# ---------- only instant tests ----------
WORDS = re.compile(r"internal (exam|mark|test)|semester exam|university exam|upcoming exam|Create a paper|Draft paper", re.I); rao.get("/lang/en")
for p in PAGES:
    m = WORDS.search(txt(rao.get(p)))
    if m: bad.append((p, m[0]))
check("no internal or semester exam wording on any faculty page", not bad, bad)
A.q("insert into class_exams(class_id,subject_name,title,on_date) values(?,'Accounting','Old exam',current_date + 5)", (C1,))
n = {t: one(f"select count(*) n from {t}")["n"] for t in ("internal_marks", "question_papers", "class_exams")}
for u, d in ((f"/faculty/class/{C1}/marks", dict(subject="Accounting", exam="Internal 1", max_marks="25")), ("/faculty/papers/new", dict(class_id=C1, subject_name="Accounting", n2="5"))):
    r = rao.post(u, data=d)
    if r.status_code == 404: bad.append(u)
    elif not r.headers["Location"].endswith("/faculty/class-tests"): bad.append((u, r.headers["Location"]))
check("exam marks and papers can't be made; nothing old is deleted", not bad and all(one(f"select count(*) n from {t}")["n"] == k for t, k in n.items()), bad)
check("old exam tabs open the notes instead of an error", all(rao.get(f"/faculty/class/{C1}/work?tab={x}").status_code in (200, 302) for x in ("exams", "marks")))
check("papers saved earlier can still be read", "Old paper" in txt(rao.get("/faculty/papers")) and "saved earlier" in txt(rao.get("/faculty/class-tests")))
print("ALL %d CHECKS PASSED" % passed)
