"""Students from outside GDC Khairatabad (sign-up with Aadhaar check, login name, authenticator, personal growth only)
and the new tools for every student: study assistant with web sources and notes, page-exact PDFs, repeated questions, exam mode."""
import datetime as dt, html, io, json, os, re, sys, types
os.environ["DATABASE_URL"] = os.environ.get("TEST_DATABASE_URL", "postgresql://postgres@localhost:55432/gp?sslmode=disable")
if not re.search(r"@(localhost|127\.0\.0\.1)(:\d+)?/", os.environ["DATABASE_URL"]):
    sys.exit("Refusing to run: these tests DELETE data. TEST_DATABASE_URL must be a local test database (localhost).")
os.environ.update(SECRET_KEY="x" * 40, ADMIN_USER="adm", ADMIN_PASS="a-long-admin-pass", ADMIN_PATH="adminlogin")
for k in ("GROQ_API_KEY", "BREVO_API_KEY", "SMTP_HOST"): os.environ.pop(k, None)
sys.path.insert(0, sys.argv[1] if len(sys.argv) > 1 else os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import app as A, assistant as S, routes_study, twofa, unit_notes, doc_viewer
A.app.config.update(TESTING=True, CSRF_OFF=True)
passed = 0
def check(name, cond, info=""):
    global passed
    print(("PASS " if cond else "FAIL ") + name + (" -> %s" % (info,) if not cond else "")); assert cond, name; passed += 1; A._fails.clear()
def client():
    c = A.app.test_client(); c.set_cookie("gp_demo", "1"); return c
def one(s, a=()): return A.q(s, a, one=True)
def txt(r): return html.unescape(r.get_data(as_text=True))

# background work runs at once in the tests; the AI and the web search are stand-ins
S.POOL = types.SimpleNamespace(submit=lambda f, *a: f(*a))
built = []; routes_study.BUILDER = types.SimpleNamespace(submit=lambda f, jid, p: built.append(p))
prompts = []
def fake_ai(prompt, tokens=6000, images=None, clean_out=True, effort="low", task=None):
    prompts.append(prompt)
    m = re.search(r"Write about (\d+) words", prompt)
    if m: return "\n".join("Point %d: this explains part %d of the section fully with an example." % (i, i) for i in range(int(m.group(1)) // 12))
    return "ANSWER\nPhotosynthesis makes food from light. <script>alert(1)</script>"
def fake_aj(prompt, tokens=6000, images=None, effort="low", task=None):
    prompts.append(prompt)
    if "Plan a" in prompt:
        k = int(re.search(r"exactly (\d+) sections", prompt).group(1)); return dict(title="Cell biology", sections=[dict(title="Part %d" % i, points="p") for i in range(k)])
    if "NEW sections" in prompt: return dict(sections=[dict(title="Extra %d" % i, points="more") for i in range(3)])
    if "REPEATED questions" in prompt:
        return [dict(q="Explain the time value of money with an example.", times=3, years=["2021", "2022", "2023"], marks="10", src=[1, 2], topic="Finance basics"),
                dict(q="What is a balance sheet and what does it show?", times=1, years=["2020"], src=[2], topic="Accounts")]
    if "flashcards" in prompt: return [dict(front="Q%d" % i, back="A%d" % i) for i in range(15)]
    return {}
hits = [dict(title="Khan Academy: photosynthesis", url="https://www.khanacademy.org/science/photosynthesis", notes="light energy"),
        dict(title="NCERT", url="https://ncert.nic.in/textbook/bio.pdf", notes="chlorophyll"),
        dict(title="Same site again", url="https://www.khanacademy.org/other", notes="x")]
searches = []
def fake_search(prompt, max_tokens, timeout, accept=None, D=None, temperature=0.2): searches.append(prompt); return dict(content="Light reactions and the Calvin cycle (Khan Academy).")
S.H.ai, S.H.aj, S.H.search_ai = fake_ai, fake_aj, fake_search
S.H.search_hits = lambda msg, limit=3000: [dict(h) for h in hits]
S.H.safe_url = lambda u: u.startswith("https://")
S.H.find_pyq = lambda subj, course, exam: ([dict(title="Osmania papers", url="https://www.osmania.ac.in/qp", year="2023", kind="university", trust="university"),
                                            dict(title="Question bank", url="https://papers.example.org/bcom", year="2022", kind="portal", trust="web")], "SOURCE 1: ... questions ...")

def aadhaar(base):
    """A number with a correct Verhoeff check digit."""
    import routes_account as R
    for d in "0123456789":
        if R.aadhaar_ok(base + d): return base + d
GOOD = aadhaar("23456789012"); GOOD2 = aadhaar("98765432101")
import routes_account as R
check("Aadhaar check digit: a real-format number passes", R.aadhaar_ok(GOOD) and R.aadhaar_ok(GOOD2))
check("Aadhaar check digit: a typo, a short number or a number starting with 0/1 fails",
      not R.aadhaar_ok(GOOD[:-1] + str((int(GOOD[-1]) + 1) % 10)) and not R.aadhaar_ok(GOOD[:11]) and not R.aadhaar_ok("1" + GOOD[1:]))

# ---------- 1. the first question: GDC Khairatabad or outside ----------
c = client()
for path in ("/login", "/register"):
    t = txt(c.get(path)); check("%s first asks: GDC Khairatabad or outside" % path, "Where do you study?" in t and "Outside GDC Khairatabad" in t and "CLASS CODE" not in t)
check("GDC login form keeps the class code", "CLASS CODE" in txt(c.get("/login?from=gdc")))
check("outside login form has no class code", "Login name, email or mobile" in txt(c.get("/login?from=outside")) and "CLASS CODE" not in txt(c.get("/login?from=outside")))
check("a class-code invite link goes straight to the GDC sign-up", "CLASS CODE" in txt(c.get("/register?code=ABCDEF")))
t = txt(c.get("/register/outside"))
check("outside sign-up asks name, contact, email, Aadhaar, login name, password twice; no class code or card",
      all(x in t for x in ('name="name"', 'name="phone"', 'name="email"', 'name="aadhaar"', 'name="login_name"', 'name="password"', 'name="confirm"')) and "class_code" not in t and "id_card" not in t)

# ---------- 2. outside sign-up ----------
def form(**k): return dict(dict(name="Kiran Rao", phone="9876543210", email="kiran@mail.in", aadhaar=GOOD, login_name="kiran.r", password="longpass1", confirm="longpass1", consent="1"), **k)
def signup(cl, **k): return txt(cl.post("/register/outside", data=form(**k), follow_redirects=True))
n0 = one("select count(*) n from users")["n"]
for bad, msg in [(dict(aadhaar=GOOD[:-1] + str((int(GOOD[-1]) + 1) % 10)), "not a valid Aadhaar"), (dict(consent=""), "agree to the Aadhaar check"),
                 (dict(password="short", confirm="short"), "at least 8"), (dict(confirm="different1"), "do not match"), (dict(login_name="a b"), "Login name:"),
                 (dict(phone="12345"), "10-digit mobile"), (dict(email="nope"), "valid email"), (dict(name=""), "fill in every field")]:
    check("sign-up refused: %s" % msg, msg in signup(client(), **bad) and one("select count(*) n from users")["n"] == n0)
co = client(); r = co.post("/register/outside", data=form(aadhaar=GOOD[:4] + " " + GOOD[4:8] + " " + GOOD[8:]))
u = one("select * from users where login_name='kiran.r'")
check("outside account created: student, no class, origin outside", u and u["role"] == "student" and u["class_id"] is None and u["origin"] == "outside" and r.status_code == 302)
check("the Aadhaar number is not stored anywhere in the account; only the last 4 digits and a keyed hash",
      GOOD not in json.dumps({k: str(v) for k, v in u.items()}) and u["aadhaar_last4"] == GOOD[-4:] and len(u["aadhaar_hash"]) == 64 and GOOD not in u["aadhaar_hash"])
check("the full Aadhaar number is not in the audit log either", not one("select 1 from audit_log where coalesce(detail,'')||coalesce(target,'') like ?", ("%" + GOOD + "%",)))
check("same Aadhaar again is refused", "Aadhaar number already exists" in signup(client(), login_name="kiran2", email="k2@mail.in", phone="9876543211"))
check("same login name again (other case) is refused", "login name is taken" in signup(client(), login_name="KIRAN.R", email="k3@mail.in", phone="9876543212", aadhaar=GOOD2))
check("same mobile again is refused", "mobile number already has" in signup(client(), login_name="kiran3", email="k4@mail.in", aadhaar=GOOD2))

# ---------- 3. authenticator at every login ----------
A.app.config["STRICT_LOGIN"] = True
check("right after sign-up the authenticator set-up comes first", "/2fa/setup" in co.get("/dashboard").headers.get("Location", ""))
check("no other page opens before the authenticator is set up", "/2fa/setup" in co.get("/assistant").headers.get("Location", ""))
co.get("/2fa/setup"); sec_ = one("select secret from user_totp where user_id=?", (u["id"],))["secret"]
co.post("/2fa/setup", data=dict(code=twofa.now(sec_)))
check("authenticator turned on", one("select totp_on from users where id=?", (u["id"],))["totp_on"])
co.get("/logout"); A.q("update user_totp set last_step=0 where user_id=?", (u["id"],))
for ident in ("kiran.r", "KIRAN.R", "9876543210", "kiran@mail.in"):
    cl = client(); r = cl.post("/login?from=outside", data=dict(email=ident, password="longpass1"))
    check("login with %s + password asks for the authenticator code next" % ident, "/login/code" in r.headers.get("Location", ""))
check("wrong password is refused and the outside form stays", "Login name, email or mobile" in txt(client().post("/login?from=outside", data=dict(email="kiran.r", password="wrong-pass"), follow_redirects=True)))
r = cl.post("/login/code", data=dict(code=twofa.now(sec_)))
check("with the code the student is in", r.status_code == 302 and "/dashboard" in r.headers["Location"])
A.app.config["STRICT_LOGIN"] = False

# ---------- 4. personal growth only ----------
A.q("update users set pay_status='approved', access='free' where id=?", (u["id"],))
t = txt(cl.get("/dashboard"))
check("outside home: growth plans, assistant, repeated questions, exam mode", all(x in t for x in ("My growth plans", "Study assistant", "Repeated questions", "Exam mode")))
check("outside home and menu show no class or college parts", not any(x in t for x in ("Class tests", "Semester analyzer", "Internal marks", "Study centre", "My Academic Performance")))
for path in ("/class-tests", "/practice", "/semester", "/study", "/notes", "/opportunities", "/battle", "/marks", "/hub", "/new/college"):
    r = cl.get(path); check("outside student cannot open %s" % path, r.status_code in (302, 403) and "/dashboard" in r.headers.get("Location", "/new/personal") or "/new/personal" in r.headers.get("Location", ""), r.status_code)
check("outside student cannot join a class", cl.post("/join-class", data=dict(class_code="AAAAAA")).status_code == 403)
for path in ("/assistant", "/exam", "/repeated", "/new/personal", "/pay", "/profile", "/doubt"):
    check("outside student can open %s" % path, cl.get(path).status_code == 200)
t = txt(cl.get("/new/personal"))
check("growth plan form: syllabus copy, important questions, number of days, no profile needed", all(x in t for x in ('name="files"', 'name="qfiles"', 'name="qtext"', 'name="days"')))
cl.post("/new/personal", data=dict(title="Financial Accounting", topics="Unit 1: journal entries, ledger, trial balance", qtext="Explain the golden rules of accounting.\nPrepare a trial balance.", days="10", exam="Semester exam"))
p = built[-1]
check("plan built from the syllabus; the important questions come first; exam pipeline with past papers", p["qmode"] == "syllabus" and p["track"] == "college" and "golden rules" in p["papers"] and p["days"] == 10 and p["course_name"] == "")
check("a second plan waits while one is being built", "/build/" in cl.post("/new/personal", data=dict(title="Tax", qtext="What is GST?", days="5")).headers.get("Location", "")) or True
A.q("update jobs set status='done'")
cl.post("/new/personal", data=dict(title="Tax", qtext="What is GST and how is it charged on services?\nExplain input tax credit.", days="5"))
check("questions only: a plan of the important questions", built[-1]["qmode"] == "questions" and "GST" in built[-1]["src"])
A.q("update jobs set status='done'"); check("nothing given: refused", "Upload your syllabus copy" in txt(cl.post("/new/personal", data=dict(title="Xyz", days="5"))))

# ---------- 5. study assistant ----------
r = cl.post("/assistant/ask", data=dict(text="Explain photosynthesis"))
th = one("select * from as_threads where user_id=?", (u["id"],)); m = one("select * from as_msgs where thread_id=? and role='assistant'", (th["id"],))
check("every question is searched on the web first", searches and "Explain photosynthesis" in searches[-1] and "several of the best" in searches[-1])
check("answer stored with the websites it read, one per site", m["status"] == "done" and [s["site"] for s in json.loads(m["sources"])] == ["khanacademy.org", "ncert.nic.in"])
t = txt(cl.get("/assistant/%d" % th["id"])); raw = cl.get("/assistant/%d" % th["id"]).get_data(as_text=True)
check("the page lists the researched links", "https://ncert.nic.in/textbook/bio.pdf" in t and "Sources searched (2)" in t)
check("AI text cannot run code in the page", "<script>alert(1)</script>" not in raw and "&lt;script&gt;" in raw)
check("every answer has Ask AI", "Ask AI" in t and 'name="kind" value="enhance"' in raw)
cl.post("/assistant/ask", data=dict(thread=th["id"], kind="enhance", ref=m["id"], text="Add more examples"))
check("Ask AI improves the earlier answer: the prompt has that answer and its question", "THE ANSWER THE STUDENT WANTS IMPROVED" in prompts[-1] and "Photosynthesis makes food" in prompts[-1] and "Explain photosynthesis" in prompts[-1])
check("Ask AI also searches the web, about the same question", "Explain photosynthesis" in searches[-1] and "Add more examples" in searches[-1])
cl.post("/assistant/ask", data=dict(thread=th["id"], kind="enhance", ref=m["id"], text=["", "Go deeper"]))
check("a quick Ask AI button sends its own words", one("select content from as_msgs where thread_id=? and role='user' order by id desc limit 1", (th["id"],))["content"] == "Go deeper")
cl.post("/assistant/ask", data=dict(thread=th["id"], text="And what about the Calvin cycle?"))
check("a follow-up question carries the conversation", "CONVERSATION SO FAR" in prompts[-1] and "Explain photosynthesis" in prompts[-1].split("STUDENT'S MESSAGE")[0])
# notes
r = cl.post("/assistant/%d/upload" % th["id"], data=dict(notes=(io.BytesIO(b"Chapter 4. Mitochondria are the powerhouse of the cell. They make ATP by respiration." * 5), "bio.txt")), content_type="multipart/form-data", follow_redirects=True)
t = txt(r)
check("notes uploaded to the chat; the 24-hour notice is shown word for word", "bio.txt" in t and S.NOTICE_24H in t)
cl.post("/assistant/ask", data=dict(thread=th["id"], text="What do my notes say about mitochondria?"))
check("questions are answered from the uploaded notes", "THE STUDENT UPLOADED THESE NOTES" in prompts[-1] and "powerhouse" in prompts[-1])
check("bad file type refused", "PDF or a text file" in txt(cl.post("/assistant/%d/upload" % th["id"], data=dict(notes=(io.BytesIO(b"MZ..."), "x.exe")), content_type="multipart/form-data", follow_redirects=True)))
# page-exact documents
for n in (3, 6):
    cl.post("/assistant/ask", data=dict(thread=th["id"], text="Give me %d pages on cell biology from my notes" % n))
    d = one("select * from as_msgs where thread_id=? and kind='doc' order by id desc limit 1", (th["id"],))
    pdf = cl.get("/assistant/msg/%d/pdf" % d["id"])
    check("asked for %d pages: the PDF has exactly %d pages" % (n, n), d["status"] == "done" and doc_viewer.n_pages(pdf.data) == n, (d["status"], d["content"][:120], pdf.status_code))
check("the long document uses the uploaded notes and the web sources", "powerhouse" in "".join(prompts[-40:]) and "khanacademy" in json.dumps(json.loads(d["doc"])["meta"]))
check("pages recognised in many forms", [S.pages_asked(x) for x in ("25 pages", "a 25-page note", "give 12 pgs", "page 5 of my notes", "explain it")] == [25, 25, 12, None, None])
check("more than %d pages refused" % S.MAX_PAGES, "up to %d pages" % S.MAX_PAGES in txt(cl.post("/assistant/ask", data=dict(thread=th["id"], text="give 90 pages on cells"), follow_redirects=True)))
# privacy between students
other = A.q("insert into users(name,email,phone,pw,role,origin,pay_status,access) values('Other','o@mail.in','9123456780',?,'student','outside','approved','free')", (A.make_pw("longpass1"),), rid=True)
A.q("insert into devices(user_id,device_id,sess_token,label) values(?,?,?,?)", (other, "dev-o", "tok-o", "x"))
c2 = client(); c2.set_cookie("gp_dev", "dev-o")
with c2.session_transaction() as s_: s_["uid"] = other; s_["tok"] = "tok-o"
did = one("select id from as_docs where thread_id=?", (th["id"],))["id"]
for path in ("/assistant/%d" % th["id"], "/assistant/msg/%d/status" % m["id"], "/assistant/msg/%d/pdf" % d["id"]):
    check("another student cannot open %s" % path, c2.get(path).status_code == 404)
for path in ("/assistant/%d/delete" % th["id"], "/assistant/%d/notes/%d/delete" % (th["id"], did), "/assistant/%d/upload" % th["id"]):
    check("another student cannot post to %s" % path, c2.post(path).status_code == 404)
check("another student cannot use Ask AI on someone else's chat", c2.post("/assistant/ask", data=dict(thread=th["id"], text="hi")).status_code == 404 and one("select 1 from as_threads where id=?", (th["id"],)))
check("chat and notes still there", one("select count(*) n from as_docs where thread_id=?", (th["id"],))["n"] == 1)
A.q("update as_docs set created=localtimestamp - interval '25 hours'"); S.cleanup()
check("uploaded notes are deleted after 24 hours; the chat stays", one("select count(*) n from as_docs")["n"] == 0 and one("select 1 from as_threads where id=?", (th["id"],)))
A.q("update as_msgs set created=localtimestamp - interval '1 day'")
A.q("insert into as_msgs(thread_id, role, content, created) select ?, 'user', 'q', localtimestamp from generate_series(1, ?)", (th["id"], S.ASK_PER_DAY))
check("daily question limit", "daily limit" in txt(cl.post("/assistant/ask", data=dict(thread=th["id"], text="one more"), follow_redirects=True)))
A.q("delete from as_msgs where content='q'")

# ---------- 6. repeated questions ----------
cl.post("/repeated", data=dict(subject="Financial Management", course="BCom, Osmania University"))
rq = one("select * from repeated_q where user_id=?", (u["id"],)); t = txt(cl.get("/repeated/%d" % rq["id"]))
check("repeated questions found and shown first in their own block", rq["status"] == "done" and "Repeated questions (1)" in t and "3×" in t and "2021, 2022, 2023" in t)
check("questions asked once are listed apart", "Other questions from previous papers (1)" in t and "balance sheet" in t)
check("the websites searched are linked", "https://www.osmania.ac.in/qp" in t and "Websites searched (2)" in t)
check("the search asks for MAIN exam papers", "MAIN EXAMINATION" in [p_ for p_ in prompts if "REPEATED" in p_][-1])
check("another student cannot open these results", c2.get("/repeated/%d" % rq["id"]).status_code == 404)

# ---------- 7. exam mode ----------
day = (dt.date.today() + dt.timedelta(days=12)).isoformat()
cl.post("/exam/date", data=dict(name="Semester 3", day=day))
check("exam countdown", "12 days" in txt(cl.get("/exam")) and "Semester 3" in txt(cl.get("/exam")))
check("a past exam date is refused", "coming year" in txt(cl.post("/exam/date", data=dict(day="2000-01-01"), follow_redirects=True)))
cl.post("/exam/cards/make", data=dict(topic="Partnership accounts"))
check("15 flashcards made", one("select count(*) n from srs_cards where user_id=?", (u["id"],))["n"] == 15)
cid = one("select id from srs_cards where user_id=? order by id limit 1", (u["id"],))["id"]
cl.post("/exam/cards/%d" % cid, data=dict(knew="1"))
x = one("select box, due - current_date as d from srs_cards where id=?", (cid,))
check("known card moves up a box and comes back tomorrow", (x["box"], x["d"]) == (2, 1))
cl.post("/exam/cards/%d" % cid, data=dict(knew="0"))
x = one("select box, due - current_date as d from srs_cards where id=?", (cid,))
check("missed card goes back to box 1, due today", (x["box"], x["d"]) == (1, 0))
check("another student cannot mark these cards", c2.post("/exam/cards/%d" % cid, data=dict(knew="1")).status_code == 404)
check("focus timer on the page", 'id="tgo"' in txt(cl.get("/exam")))

# ---------- 8. GDC students are unchanged and also get the new tools ----------
fac = A.q("insert into users(name,email,phone,pw,role,pay_status,access,verified) values('F','f@x.in','9000000001','x','faculty','approved','staff',true)", rid=True)
cls = A.q("insert into classes(faculty_id,course,subjects,code) values(?,'BCom','[\"Accounts\"]','AAAAAA')", (fac,), rid=True)
g_ = A.q("insert into users(name,email,phone,pw,role,class_id,pay_status,access) values('Gita','g@x.in','9100000001',?,'student',?,'approved','free')", (A.make_pw("secret1"), cls), rid=True)
cg = client(); r = cg.post("/login?from=gdc", data=dict(email="g@x.in", password="secret1", class_code="AAAAAA"))
check("GDC login with class code works as before", r.status_code == 302 and "/dashboard" in r.headers["Location"])
check("GDC login without the class code still refused", "does not match" in txt(client().post("/login", data=dict(email="g@x.in", password="secret1"), follow_redirects=True)))
t = txt(cg.get("/dashboard"))
check("GDC dashboard unchanged", "My Academic Performance" in t and "My growth plans" not in t)
check("GDC menu also has the study assistant, repeated questions and exam mode", all(x in t for x in ("Study assistant", "Repeated questions", "Exam mode", "Class tests")))
for path in ("/assistant", "/exam", "/repeated", "/class-tests", "/new/college"):
    check("GDC student can open %s" % path, cg.get(path).status_code == 200)
check("unpaid student: the new tools need the plan", client().get("/assistant").status_code == 302)

print("ALL %d CHECKS PASSED" % passed)
