"""Phase 10: admin analytics (users, departments, programmes, semesters, courses, moderation, storage, health) and outside-service failures."""
import os, sys, time, re
os.environ["DATABASE_URL"] = os.environ.get("TEST_DATABASE_URL", "postgresql://postgres@localhost:55432/gp?sslmode=disable")
if not __import__("re").search(r"@(localhost|127\.0\.0\.1)(:\d+)?/", os.environ["DATABASE_URL"]):
    sys.exit("Refusing to run: these tests DELETE data. TEST_DATABASE_URL must be a local test database (localhost).")
os.environ.update(SECRET_KEY="x" * 40, ADMIN_USER="adm", ADMIN_PASS="a-long-admin-pass")
from gptest import SECRET, admin_in
os.environ.update(ADMIN_PATH="adminlogin", ADMIN_TOTP_SECRET=SECRET, JOOBLE_API_KEY="jooblesecretkey1234567890")
for k in ("GROQ_API_KEY", "BREVO_API_KEY", "SMTP_HOST", "SUPABASE_URL", "SUPABASE_SERVICE_KEY", "ADZUNA_APP_ID", "ADZUNA_APP_KEY"): os.environ.pop(k, None)
sys.path.insert(0, sys.argv[1] if len(sys.argv) > 1 else os.path.dirname(os.path.dirname(os.path.abspath(__file__))))      # project folder
import app as A, analytics as AN, jobs as J, storage_manager as SM
A.app.config.update(TESTING=True, CSRF_OFF=True)
passed = 0
def check(name, cond):
    global passed
    print(("PASS " if cond else "FAIL ") + name); assert cond, name; passed += 1; A._fails.clear()
def client():
    A._fails.clear(); c = A.app.test_client(); c.set_cookie("gp_demo", "1"); return c
def one(sql, a=()): return A.q(sql, a, one=True)
def txt(r): return r.get_data(as_text=True)

# ---------- an empty college: the page still works ----------
ad = client(); admin_in(ad, "a-long-admin-pass")
r = ad.get("/admin/analytics")
check("analytics opens for the admin on an empty database", r.status_code == 200 and "College analytics" in txt(r))
check("empty state explains what to do", "No departments yet" in txt(r) and "No outside calls recorded yet" in txt(r))
check("admin dashboard and menu link to analytics", "/admin/analytics" in txt(ad.get("/admin")))

# ---------- seed: 2 departments, 3 programmes, classes by semester, students ----------
A.q("insert into departments(name) values ('Commerce'), ('Science'), ('Arts')")
d = {r["name"]: r["id"] for r in A.q("select id, name from departments")}
A.q("insert into programs(department_id, name) values (?, 'B.Com'), (?, 'B.Sc MPCs'), (?, 'B.Sc MSCs')", (d["Commerce"], d["Science"], d["Science"]))
p = {r["name"]: r["id"] for r in A.q("select id, name from programs")}
A.q("""insert into users(name,email,pw,role,verified) select 'Teacher '||g, 'fac'||g||'@gdc.in', 'x', 'faculty', true from generate_series(1,6) g""")
A.q("insert into users(name,email,pw,role,verified) values ('Waiting Teacher', 'wait@gdc.in', 'x', 'faculty', false)")
plan = [("B.Com Sem 1", p["B.Com"], 1, 40), ("B.Com Sem 3", p["B.Com"], 3, 35), ("MPCs Sem 1", p["B.Sc MPCs"], 1, 30),
        ("MSCs Sem 1", p["B.Sc MSCs"], 1, 25), ("MSCs Sem 1 B", p["B.Sc MSCs"], 1, 20), ("BA Old", None, None, 10)]
for i, (course, prog, sem, n) in enumerate(plan, 1):
    cid = A.q("insert into classes(course, code, faculty_id, program_id, semester) values (?, ?, (select id from users where email=?), ?, ?)",
              (course, "K%05d" % i, "fac%d@gdc.in" % i, prog, sem), rid=True)
    A.q("""insert into users(name,email,pw,role,class_id,last_seen,phone)
           select 'Pupil'||?||'x'||g, 'p'||?||'x'||g||'@mail.in', 'x', 'student', ?, localtimestamp - (g||' hours')::interval, '98'||lpad((?*1000+g)::text,8,'0')
           from generate_series(1, ?) g""", (i, i, cid, i, n))
A.q("update users set created=null where role='student' and email like ?", ("p1x%",))          # older accounts with no sign-up date
A.q("insert into users(name,email,pw,role) values ('Lost Student', 'lost@mail.in', 'x', 'student')")
A.q("update users set access='free', pay_status='approved' where email like ?", ("p2x%",))
A.q("update users set suspended=true where email='p3x1@mail.in'")
A.q("insert into payments(user_id, status) select id, 'pending' from users where email in ('p4x1@mail.in','p4x2@mail.in')")
A.q("insert into class_doubts(class_id, user_id, question, status, created) select class_id, id, 'q', 'open', localtimestamp - interval '5 hours' from users where email='p1x1@mail.in'")
A.q("insert into opportunities(kind, title, status, link) values ('job', 'Needs review', 'pending', 'https://example.org/a'), ('job', 'Live but reported', 'approved', 'https://example.org/b')")
A.q("update opportunities set reports=2 where title='Live but reported'")

t = txt(ad.get("/admin/analytics"))
students = one("select count(*) n from users where coalesce(role,'student')='student'")["n"]
check(f"student total is right ({students})", re.search(r"Students</div><div class=\"text-3xl font-bold\">%d<" % students, t) is not None)
check("faculty total and approvals waiting", "7</div><div class=\"text-xs text-slate-400\">1 waiting for approval" in t)
check("free and paid split (class 2 = 35 free)", "0 paid · 35 free" in t)
def row(label):
    m = re.search(r"<td class=\"p-2\">%s(?:</td>| <span)(.*?)</tr>" % re.escape(label), t, re.S)
    return [int(x) for x in re.findall(r"<td class=\"p-2\">(\d+)", m.group(1))] if m else None
check("Commerce: 1 programme, 2 classes, 75 students", row("Commerce") == [1, 2, 75])
check("Science: 2 programmes, 3 classes, 75 students", row("Science") == [2, 3, 75])
check("Arts with nothing yet shows zeros", row("Arts") == [0, 0, 0])
sem_rows = re.findall(r"<td class=\"p-2\">(B\.Com|B\.Sc MPCs|B\.Sc MSCs)</td><td class=\"p-2\">(\d+)</td><td class=\"p-2\">(\d+)</td><td class=\"p-2\">(\d+)</td>", t)
check("semester table: B.Com sem 1 and sem 3 apart; MSCs sem 1 has 2 classes / 45 students",
      ("B.Com", "1", "1", "40") in sem_rows and ("B.Com", "3", "1", "35") in sem_rows and ("B.Sc MSCs", "1", "2", "45") in sem_rows)
check("unlinked legacy class is flagged", "1 class(es) are not linked to a programme" in t)
check("courses table includes the legacy class", "BA Old" in t)
check("student without a class is flagged", "1 student(s) are not in any class" in t and "1 account(s) suspended" in t)
check("moderation counts: 1 faculty, 2 payments, 1 opportunity, 1 reported, 1 doubt ~5 h old",
      ">1</div></a>" in t and ">2</div></a>" in t and "1 live post(s) reported" in t and "oldest 5 h" in t)
new_today = one("select count(*) n from users where created::date=current_date")["n"]
check(f"sign-up chart counts only accounts with a date ({new_today}, not {students + 7})", f"{new_today} total" in t)

# ---------- privacy ----------
leaks = [w for w in ("Pupil", "@mail.in", "@gdc.in", "Teacher 1", "9800", "Lost Student", "Waiting Teacher") if w in t]
check("no student or faculty names, emails or phones on the page", not leaks)
for who in ("student", "faculty"):
    uid = one("select id from users where email=?", ("p1x2@mail.in" if who == "student" else "fac1@gdc.in",))["id"]
    A.q("update users set pw=? where id=?", (A.make_pw("secret1"), uid))
    c = client()
    if who == "student": c.post("/login", data=dict(email="p1x2@mail.in", password="secret1", class_code="K00001"))
    else: c.post("/faculty/login", data=dict(email="fac1@gdc.in", password="secret1"))
    check(f"a signed-in {who} gets 'not found' (404), not the page", c.get("/admin/analytics").status_code == 404)
check("a visitor gets 404", client().get("/admin/analytics").status_code == 404)

# ---------- outside-service failures ----------
try: A.send_mail("someone@private.in", "x", "y")
except Exception: pass
e = one("select * from api_events where service='email'")
check("email failure recorded with the address hidden", e and e["fail"] == 1 and "someone@private.in" not in (e["last_error"] or ""))
import requests
class Boom(Exception): pass
orig_post = requests.post
def bad_post(url, *a, **k): raise requests.ConnectionError("HTTPSConnectionPool(host='jooble.org'): Max retries exceeded with url: /api/jooblesecretkey1234567890 (Caused by timeout)")
requests.post = bad_post; J.requests.post = bad_post
jobs_found, status = J.find("Python Developer", "Hyderabad", False, 1)
requests.post = orig_post; J.requests.post = orig_post
jr = one("select * from api_events where service='jobs:jooble'")
check("job API outage is counted and the student still gets a normal answer", jr and jr["fail"] == 1 and status == "error")
check("the API key in the error is masked", "jooblesecretkey1234567890" not in jr["last_error"] and "***" in jr["last_error"])
class OkResp:
    status_code = 200; ok = True; text = "{}"
    def raise_for_status(self): pass
    def json(self): return {"results": []}
def good_get(url, *a, **k): return OkResp()
def no_net(*a, **k): raise AssertionError("test tried a real network call")
os.environ.pop("JOOBLE_API_KEY", None); J.requests.post = no_net
os.environ.update(ADZUNA_APP_ID="id", ADZUNA_APP_KEY="k"); orig_get = J.requests.get; J.requests.get = good_get
J.find("Accounts Executive", "Pune", False, 1); J.requests.get = orig_get; J.requests.post = orig_post
check("a successful job call is counted as OK", (one("select ok from api_events where service='jobs:adzuna'") or {}).get("ok") == 1)
os.environ.update(SUPABASE_URL="https://example.supabase.co", SUPABASE_SERVICE_KEY="eyJhbGciOiJIUzI1NiJ9.service-role-secret-value-1234567890")
orig_req = SM.requests.request
def sb_fail(method, url, headers=None, **k):
    class R: status_code = 500; ok = False; text = "internal error token=abcdef0123456789abcdef0123456789"
    return R()
SM.requests.request = sb_fail
SM._sb("POST", "object/growthpulse/x.pdf", data=b"1")
def sb_down(*a, **k): raise requests.ConnectionError("connection refused Authorization: Bearer eyJhbGciOiJIUzI1NiJ9.service-role-secret-value-1234567890")
SM.requests.request = sb_down
try: SM._sb("GET", "object/authenticated/growthpulse/x.pdf")
except requests.ConnectionError: pass
SM.requests.request = orig_req
for k in ("SUPABASE_URL", "SUPABASE_SERVICE_KEY", "ADZUNA_APP_ID", "ADZUNA_APP_KEY"): os.environ.pop(k, None)
s = one("select * from api_events where service='storage'")
check("storage errors (HTTP 500 and connection down) are counted", s and s["fail"] == 2)
check("storage tokens are masked", "service-role-secret" not in s["last_error"] and "abcdef0123456789" not in s["last_error"])
A.q("insert into ai_usage(day, provider, model, task, ok, fail, fallback) values (current_date, 'groq', 'm1', 'notes', 9, 2, 1)")
A.q("""insert into ai_models(provider, model, tier, last_fail, last_error) values ('groq', 'm1', 'medium', localtimestamp,
       'HTTP 429 rate limit for key gsk_abcdefghijklmnopqrstuvwxyz0123456789')""")
t = txt(ad.get("/admin/analytics"))
check("services table lists AI, email, storage and both job sources", all(x in t for x in ("AI: groq", "Email", "File storage", "Jobs: Jooble", "Jobs: Adzuna")))
check("AI failures and backups shown", "(1 answered by a backup)" in t)
check("no secret appears anywhere on the page", not any(x in t for x in ("jooblesecretkey", "service-role-secret", "gsk_abcdefghij", "abcdef0123456789abcdef", "someone@private.in")))

# ---------- record() must never break the feature it watches ----------
AN.configure(lambda *a, **k: (_ for _ in ()).throw(RuntimeError("db down")))
try: AN.record("email", False, "x"); ok = True
except Exception: ok = False
AN.configure(A.q)
check("recording survives a database error", ok)
A.q("insert into api_events(day, service, ok) values (current_date - 100, 'old', 5)")
AN.cleanup()
check("old failure counts are removed after 90 days", one("select 1 from api_events where service='old'") is None and one("select 1 from api_events where service='email'"))

# ---------- health and storage ----------
check("health shows database reply time, pool, uptime, 2FA on", "ms</div>" in t and "/ 10</div>" in t and "Running for" in t and ">on<" in t)
check("database size and biggest tables shown", "Supabase free plan: 500 MB" in t and "users" in t)
check("missing email and AI keys are flagged", "not configured" in t and "(add a second one)" in t)

# ---------- at college size ----------
A.q("""insert into users(name,email,pw,role,class_id,last_seen) select 'Bulk '||g, 'bulk'||g||'@mail.in', 'x', 'student',
       (select id from classes order by id limit 1), localtimestamp - (g||' minutes')::interval from generate_series(1,4300) g""")
A.q("analyze")
ts = []
for _ in range(5):
    t0 = time.perf_counter(); r = ad.get("/admin/analytics"); ts.append((time.perf_counter() - t0) * 1000)
ts.sort()
check(f"analytics with {one('select count(*) n from users')['n']} users renders in {ts[2]:.0f} ms (median, under 1,500 ms)", r.status_code == 200 and ts[2] < 1500)

print(f"\nALL {passed} CHECKS PASSED", flush=True); os._exit(0)
