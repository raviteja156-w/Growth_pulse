"""My unit notes: red syllabus alert, one PDF for every unit in the background, waiting and continuing, shared copies, videos, outside students. AI and web are faked."""
import io, json, os, re, sys
os.environ["DATABASE_URL"] = os.environ.get("TEST_DATABASE_URL", "postgresql://postgres@localhost:55432/gp?sslmode=disable")
if not re.search(r"@(localhost|127\.0\.0\.1)(:\d+)?/", os.environ["DATABASE_URL"]):
    sys.exit("Refusing to run: these tests DELETE data. TEST_DATABASE_URL must be a local test database (localhost).")
os.environ.update(SECRET_KEY="x" * 40, ADMIN_USER="adm", ADMIN_PASS="a-long-admin-pass"); os.environ.pop("GROQ_API_KEY", None); os.environ.pop("YOUTUBE_API_KEY", None)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import app as A, notes_generator as NG, unit_notes as UN, unit_set as US, syllabus as SY
from pypdf import PdfReader
A.app.config.update(TESTING=True, CSRF_OFF=True); passed = 0
def check(name, cond):
    global passed
    print(("PASS " if cond else "FAIL ") + name); assert cond, name; passed += 1
def one(s, a=()): return A.q(s, a, one=True)
from werkzeug.security import generate_password_hash as gph
def student(nm, origin="gdc", pay="approved"):
    uid = A.q("insert into users(name,email,phone,pw,role,pay_status,access,origin,class_id) values(?,?,?,?,'student',?,'free',?,null)", (nm, nm.lower() + "@x.in", "9%09d" % abs(hash(nm) % 10 ** 9), gph("secret11"), pay, origin), rid=True)
    A._fails.clear(); c = A.app.test_client(); c.set_cookie("gp_demo", "1"); c.post("/login", data=dict(email=nm.lower() + "@x.in", password="secret11", **{"from": "outside" if origin == "outside" else "gdc"})); c.uid = uid; return c
text = lambda r: r.get_data(as_text=True)

# ---- fakes: the line is worked off by hand, one step at a time ----
line, timers, calls, fail = [], [], [], [False]
class Line:
    def submit(self, f, *a): line.append((f, a))
US.POOL = Line(); US.later = lambda f, sec, *a: timers.append((sec, f, a)); UN.WAIT = 0
def step():
    f, a = line.pop(0); f(*a)
def drain():
    while line: step()
def fake_ai(prompt, tokens=0, **k):
    if fail[0]: raise RuntimeError("busy")
    calls.append(prompt); return "Definition: " + "The idea is explained with care in this line of the notes. " * (int(re.search(r"about (\d+) words", prompt).group(1)) // 11)
UN.H.ai = fake_ai; UN.H.find = lambda *a: ([], ""); UN.open_article = lambda t, s: None; UN.fetch_page = lambda u: ""
NG.important_questions = lambda *a, **k: [dict(q="Explain the idea.", marks=5, topic="x", hint="meaning")]
REAL = {"aaaaaaaaaa1": "Demand and supply explained", "aaaaaaaaaa2": "Money and banking lecture", "bbbbbbbbbb1": "Funny cats"}; searches = []
US.video_info = lambda v: dict(id=v, title=REAL[v], by="Teacher channel") if v in REAL else None
def fake_search(prompt, *a, **k): searches.append(prompt); return dict(content="https://www.youtube.com/watch?v=aaaaaaaaaa1 and https://youtu.be/aaaaaaaaaa2 https://youtube.com/watch?v=madeupvid00 https://www.youtube.com/watch?v=bbbbbbbbbb1 https://evil.example/watch?v=aaaaaaaaaa9")
US.H.search_ai = fake_search; US.H.search_hits = lambda m: []
SYL = "\n".join("Unit %d: %s\n%s" % (i, t, ", ".join("%s topic %s" % (t, x) for x in ("meaning", "types", "importance"))) for i, t in enumerate(["Demand", "Supply", "Money", "Banking", "Trade"], 1))

anil, bala, dev, uma, omar = student("Anil"), student("Bala"), student("Dev"), student("Uma", pay="none"), student("Omar", origin="outside")
# ---- red alert ----
t = text(anil.get("/dashboard")); check("after login a red alert asks for the syllabus copy", 'class="warnred' in t and "Upload your syllabus copy" in t and 'name="file"' in t and t.index("sylalert") < t.index("hero-st"))
check("an outside student sees it too", "sylalert" in text(omar.get("/dashboard")))
check("without a plan the payment card comes first", "sylalert" not in text(uma.get("/dashboard")) and uma.post("/notes/syllabus", data=dict(subject="Eco", text=SYL)).headers["Location"].endswith("/pay"))

# ---- upload: five units, five PDFs, in turn with other students ----
r = anil.post("/notes/syllabus", data=dict(subject="Economics", file=(io.BytesIO(SYL.encode()), "s.txt")), content_type="multipart/form-data"); sid = one("select id from my_syllabi")["id"]; url = "/notes/syllabus/%d" % sid
check("the upload starts the notes by itself", r.headers["Location"].endswith(url) and len(line) == 1 and one("select want from my_syllabi")["want"])
check("the alert is gone, the progress is shown", "sylalert" not in text(anil.get("/dashboard")) and "0 of 5 unit PDFs ready" in text(anil.get("/dashboard")))
anil.get(url); anil.post(url + "/make"); check("opening the page or pressing twice never writes twice", len(line) == 1)
omar.post("/notes/syllabus", data=dict(subject="History", text=SYL.replace("Demand", "Ashoka"))); step()
check("students take turns: the next in line is somebody else", line[0][1] != (sid,) and line[1][1] == (sid,))
check("one unit is ready after one step", anil.get(url + "/status").get_json()["ready"] == 1)
drain(); libs = A.q("select * from notes_library where created_by=? order by unit_no", (anil.uid,))
check("five units give five different PDFs", [l["unit_no"] for l in libs] == [1, 2, 3, 4, 5] and len({anil.get("/notes/%d/pdf" % l["id"]).data for l in libs}) == 5)
for l in libs: assert l["subject"] == "Economics" and "Unit %d" % l["unit_no"] in PdfReader(io.BytesIO(anil.get("/notes/%d/pdf" % l["id"]).data)).pages[0].extract_text()
t = text(anil.get("/notes")); check("the page lists the five PDFs and no generator form", all("/notes/%d" % l["id"] in t for l in libs) and "5 of 5" in t and "Get notes" not in t and "Notes generator" not in t)
check("finished: one notification, nothing left running", one("select count(*) n from notifications where title='Your unit notes are ready' and user_id=?", (anil.uid,))["n"] == 1 and not one("select want from my_syllabi where id=?", (sid,))["want"] and sid not in US.ACTIVE)
check("home is quiet when all is ready", "unit PDFs ready" not in text(anil.get("/dashboard")))

# ---- sharing ----
n = len(calls); bala.post("/notes/syllabus", data=dict(subject="economics", text=SYL)); drain(); bs = one("select id from my_syllabi where user_id=?", (bala.uid,))["id"]
check("a classmate with the same syllabus gets all five without AI", len(calls) == n and bala.get("/notes/syllabus/%d/status" % bs).get_json()["ready"] == 5)
check("others can't open a copy, its status or its notes", all(dev.get(p).status_code == 404 for p in (url, url + "/status", "/notes/%d" % libs[0]["id"], "/notes/%d/pdf" % libs[0]["id"])) and dev.post(url + "/make").status_code == 404 and dev.post("/notes/%d/videos" % libs[0]["id"]).status_code == 404)

# ---- the AI is busy, limits, restart ----
dev.post("/notes/syllabus", data=dict(subject="Physics", text=SYL.replace("Demand", "Motion").replace("Supply", "Heat"))); ds = one("select id from my_syllabi where user_id=?", (dev.uid,))["id"]
fail[0] = True; drain(); s = one("select * from my_syllabi where id=?", (ds,)); check("a busy AI service: it waits and tries again by itself", s["want"] and "continue by themselves" in s["step"] and len(timers) == 1 and timers[0][0] == 600)
for _ in range(20):
    if not timers: break
    _, f, a = timers.pop(); f(*a)
s = one("select * from my_syllabi where id=?", (ds,)); check("it gives up after many tries and offers Continue", not s["want"] and "Press Continue" in s["step"] and ">Continue" in re.sub(r"\s*<svg.*?</svg>\s*", "", text(dev.get("/notes/syllabus/%d" % ds)), flags=re.S) or "Make my unit PDFs" in text(dev.get("/notes/syllabus/%d" % ds)))
fail[0] = False; room = US.H.room; US.H.room = lambda: False; n = len(calls); dev.post("/notes/syllabus/%d/make" % ds); drain()
check("the day's AI share for notes is respected", len(calls) == n and "tomorrow" in one("select step from my_syllabi where id=?", (ds,))["step"] and timers.pop()[0] == 3600)
US.H.room = room; US.ACTIVE.clear(); US.resume(); check("after a restart unfinished sets continue", line and line[0][1] == (ds,))
US.UNITS_PER_DAY = 2; drain(); check("a student's daily limit stops new units", one("select count(*) n from notes_library where created_by=?", (dev.uid,))["n"] == 2 and "tomorrow" in one("select step from my_syllabi where id=?", (ds,))["step"]); US.UNITS_PER_DAY = 10; timers.clear()
dev.post("/notes/syllabus/%d/edit" % ds, data=dict(act="delete")); US.work(ds); check("removing the copy stops the work", ds not in US.ACTIVE and not line)

# ---- syllabus shapes ----
long = [dict(no=1, title="Botany", topics=["T%d" % i for i in range(12)])]; f5 = US.five(long, "Botany")
check("a syllabus without units is divided into five parts, nothing lost", len(f5) == 5 and [t for u in f5 for t in u["topics"]] == long[0]["topics"])
check("real units are never changed", US.five([dict(no=1, title="Plant cells", topics=long[0]["topics"])], "Botany")[0]["title"] == "Plant cells" and len(US.five(f5[:3], "Botany")) == 3)
near = US.same_as_ready([dict(no=1, title="Demands", topics=["Demand topic meaning", "Demand topic types", "Demand topic importance"]), dict(no=2, title="Volcano", topics=["Lava"])], "Economics")
check("a unit read with one letter wrong uses the finished notes, another unit does not", near[0]["title"] == "Demand" and near[1]["title"] == "Volcano")

# ---- videos ----
v = US.videos(libs[0]["lib_key"]); check("only videos YouTube confirms and that fit the subject are kept", [x["id"] for x in v] == ["aaaaaaaaaa1"])
t = text(anil.get("/notes/%d" % libs[0]["id"])); check("they are shown on the unit page with a player and a search link", 'data-v="aaaaaaaaaa1"' in t and "Demand and supply explained" in t and "youtube-nocookie.com" in t and "results?search_query=Economics" in t)
csp = anil.get("/dashboard").headers["Content-Security-Policy"]; check("only the YouTube player may be framed", "frame-src 'self' blob: https://www.youtube-nocookie.com;" in csp and "script-src 'self' 'unsafe-inline';" in csp)
A.q("delete from unit_videos"); n = len(searches); r = anil.post("/notes/%d/videos" % libs[0]["id"]); check("the button searches when none were found", len(searches) == n + 1 and r.headers["Location"].endswith("#videos") and len(US.videos(libs[0]["lib_key"])) == 1)
check("no student data goes into the search", "Anil" not in searches[-1] and "anil" not in searches[-1])
REAL["aaaaaaaaaa1"] = "Demand <script>x</script>"; A.q("delete from unit_videos"); anil.post("/notes/%d/videos" % libs[0]["id"]); check("a video title can't break the page", "<script>x</script>" not in text(anil.get("/notes/%d" % libs[0]["id"])))
os.environ["YOUTUBE_API_KEY"] = "k"; US.by_api = lambda w, k: ["aaaaaaaaaa1"]; A.q("delete from unit_videos"); n = len(searches); anil.post("/notes/%d/videos" % libs[0]["id"]); check("with a YouTube key no AI search is used", len(searches) == n and US.videos(libs[0]["lib_key"])); os.environ.pop("YOUTUBE_API_KEY")

# ---- outside students ----
hl = one("select id from notes_library where created_by=? limit 1", (omar.uid,))["id"]
check("an outside student has the unit notes, PDFs and the menu entry", omar.get("/notes").status_code == 200 and omar.get("/notes/%d/pdf" % hl).mimetype == "application/pdf" and "My unit notes" in text(omar.get("/dashboard")))
shared = A.q("insert into notes_library(lib_key, subject, topic, level, notes, meta, questions, status) values('k1','Law','Unit 1','detailed','[]','{}','[]','ready')", rid=True)
check("but not the college's shared notes", omar.get("/notes/%d" % shared).status_code == 404 and omar.get("/notes/%d/pdf" % shared).status_code == 404)
print("ALL %d CHECKS PASSED" % passed)
