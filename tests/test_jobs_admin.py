"""Job finder (matching roles, direct links, cache, caps, filters, privacy) + secret admin link with authenticator 2FA + fresh-start reset."""
import os, sys, json, time
os.environ["DATABASE_URL"] = os.environ.get("TEST_DATABASE_URL", "postgresql://postgres@localhost:55432/gp?sslmode=disable")
if not __import__("re").search(r"@(localhost|127\.0\.0\.1)(:\d+)?/", os.environ["DATABASE_URL"]):
    sys.exit("Refusing to run: these tests DELETE data. TEST_DATABASE_URL must be a local test database (localhost).")
os.environ.update(SECRET_KEY="x" * 40, ADMIN_USER="adm", ADMIN_PASS="a-long-admin-pass", ADMIN_PATH="gp-secret-door-123"); os.environ.pop("GROQ_API_KEY", None)
for k in ("ADMIN_TOTP_SECRET", "ADMIN_2FA_RESET", "ADZUNA_APP_ID", "ADZUNA_APP_KEY", "JOOBLE_API_KEY"): os.environ.pop(k, None)
sys.path.insert(0, sys.argv[1] if len(sys.argv) > 1 else os.path.dirname(os.path.dirname(os.path.abspath(__file__))))      # project folder
import app as A, jobs as J, twofa
A.app.config.update(TESTING=True, CSRF_OFF=True)
passed = 0
def check(name, cond):
    global passed
    print(("PASS " if cond else "FAIL ") + name); assert cond, name; passed += 1; A._fails.clear()
def client():
    A._fails.clear(); c = A.app.test_client(); c.set_cookie("gp_demo", "1"); return c
def one(sql, a=()): return A.q(sql, a, one=True)
def txt(r): return r.get_data(as_text=True)
LOGIN = "/gp-secret-door-123"

# ================= admin: secret link + 2FA enrolment =================
anon = client()
check("the old /adminlogin address no longer exists", anon.get("/adminlogin").status_code == 404)
r = anon.get("/admin")
check("admin pages look non-existent to visitors and never reveal the login link", r.status_code == 404 and LOGIN not in (r.headers.get("Location") or "") and LOGIN not in txt(r))
check("the secret link shows the sign-in form", anon.get(LOGIN).status_code == 200 and 'name="p"' in txt(anon.get(LOGIN)))
adm = client(); adm.post(LOGIN, data={"u": "adm", "p": "a-long-admin-pass"})
check("password alone does not open the admin area", adm.get("/admin").status_code == 404)
t = txt(adm.get(LOGIN))
check("first sign-in: set-up page with a QR code and a typed key", "Set up two-factor" in t and "data:image/svg+xml" in t and "otpauth://totp/" in t)
with adm.session_transaction() as s_: enrol = s_["admin_enrol"]
r = adm.post(LOGIN, data={"code": "000000" if twofa.now(enrol) != "000000" else "111111"})
check("a wrong code does not finish set-up", adm.get("/admin").status_code == 404 and one("select 1 from settings where key='admin_totp'") is None)
A._fails.clear(); adm.post(LOGIN, data={"code": twofa.now(enrol)})
check("the right code turns 2FA on and signs in", adm.get("/admin").status_code == 200 and one("select val from settings where key='admin_totp'")["val"] == enrol)
check("set-up and sign-in are in the audit log", one("select 1 from audit_log where action='admin_2fa_enrolled'") is not None)
adm.get("/adminlogout"); check("logging out ends the admin session", adm.get("/admin").status_code == 404)
b = client(); b.post(LOGIN, data={"u": "adm", "p": "a-long-admin-pass"}); t = txt(b.get(LOGIN))
check("later sign-ins ask for the code (no QR shown again)", "Authenticator code" in t and "data:image/svg" not in t)
b.post(LOGIN, data={"code": twofa.now(enrol)})
check("a code can be used only once (replay blocked)", b.get("/admin").status_code == 404 and one("select 1 from audit_log where action='admin_2fa_failed'") is not None)
c2 = client(); c2.post(LOGIN, data={"u": "adm", "p": "a-long-admin-pass"})
with c2.session_transaction() as s_: s_["admin_pw"] = time.time() - 400
A.q("delete from settings where key='admin_totp_step'"); c2.post(LOGIN, data={"code": twofa.now(enrol)})
check("the code step expires 5 minutes after the password", c2.get("/admin").status_code == 404)
d = client(); d.post(LOGIN, data={"code": twofa.now(enrol)})
check("a code without the password first does nothing", d.get("/admin").status_code == 404)
e = client()
for i in range(5): e.post(LOGIN, data={"u": "adm", "p": "a-long-admin-pass"}); e.post(LOGIN, data={"code": "123456"})
r = e.post(LOGIN, data={"u": "adm", "p": "a-long-admin-pass"}, follow_redirects=True)
check("5 wrong codes lock the sign-in for 15 minutes", "Too many wrong attempts" in txt(r))
os.environ["ADMIN_2FA_RESET"] = "1"; A._fails.clear()
f = client(); f.post(LOGIN, data={"u": "adm", "p": "a-long-admin-pass"})
check("ADMIN_2FA_RESET=1 clears the old authenticator so a new phone can be set up", one("select 1 from settings where key='admin_totp'") is None and "Set up two-factor" in txt(f.get(LOGIN)))
os.environ.pop("ADMIN_2FA_RESET")
with f.session_transaction() as s_: enrol = s_["admin_enrol"]
A.q("delete from settings where key='admin_totp_step'"); f.post(LOGIN, data={"code": twofa.now(enrol)})
check("new phone set up and signed in", f.get("/admin").status_code == 200)
ADM = f

# ================= jobs: matching roles + links =================
fac = client(); fac.post("/faculty/register", data=dict(name="Prof Rao", email="rao@gdc.in", phone="9000000001", password="secret1", confirm="secret1"))
A.q("update users set verified=true, id_status='verified' where email='rao@gdc.in'"); fac.post("/faculty/login", data=dict(email="rao@gdc.in", password="secret1"))
fac.post("/faculty/class/new", data={"course_0": "B.Com Computer Applications 2nd year", "subjects_0": ["Python Programming"]}); cls = one("select * from classes")
def student(nm, em, ph):
    c = client(); c.post("/register", data=dict(name=nm, email=em, phone=ph, class_code=cls["code"], password="secret1", confirm="secret1"))
    A.q("update users set pay_status='approved', access='free' where email=?", (em,)); return c
anil = student("Anil Kumar", "anil@x.in", "9111111101"); bala = student("Bala Reddy", "bala@x.in", "9111111102")
roles = J.roles_for("B.Com Computer Applications 2nd year")
check("roles match the course (commerce + computers)", "Python Developer" in roles and "Accounts Executive" in roles and len(roles) <= 8)
check("unknown course still gets sensible fresher roles", J.roles_for("") == J.DEFAULT_ROLES[:8])
calls = []
real_get, real_post = J.requests.get, J.requests.post
def boom(*a, **k): calls.append(a); raise AssertionError("no API call expected")
J.requests.get = J.requests.post = boom
t = txt(anil.get("/opportunities"))
check("no API keys: no API calls, page still shows role chips and site links", not calls and "Python Developer" in t and "naukri.com/python-developer-jobs-in-hyderabad" in t and "linkedin.com/jobs/search/?keywords=Python%20Developer" in t)
check("site links open in a new tab safely", 'rel="noopener noreferrer nofollow"' in t and 'target="_blank"' in t)
t = txt(anil.get("/opportunities?role=Tally+Operator&city=Pune&type=intern"))
check("chosen role, city and internships change every site link", "internshala.com/internships/keywords-tally-operator/" in t and "tally-operator-internship-jobs-in-pune" in t and 'f_E=1"' in t)
t = txt(anil.get('/opportunities?role=<script>alert(1)</script>&city=Mars'))
check("typed role is cleaned; unknown city falls back to Hyderabad", "<script>alert" not in t and "Hyderabad" in t)

class R:
    def __init__(s, data): s.data = data
    def raise_for_status(s): pass
    def json(s): return s.data
ADZ = {"results": [
    {"title": "<strong>Python</strong> Developer", "company": {"display_name": "Acme Soft"}, "location": {"display_name": "Hyderabad, Telangana"},
     "redirect_url": "https://www.adzuna.in/land/ad/111", "created": "2026-12-08T10:00:00Z", "salary_min": 300000, "salary_is_predicted": "0"},
    {"title": "Senior Python Developer", "company": {"display_name": "Big Co"}, "location": {"display_name": "Hyderabad"}, "redirect_url": "https://www.adzuna.in/land/ad/222", "created": "2026-12-08"},
    {"title": "Python Developer 5+ years", "company": {"display_name": "Big Co"}, "location": {"display_name": "Hyderabad"}, "redirect_url": "https://www.adzuna.in/land/ad/333", "created": "2026-12-08"},
    {"title": "Python Intern hack", "company": {"display_name": "Evil"}, "location": {"display_name": "x"}, "redirect_url": "javascript:alert(1)", "created": "2026-12-08"}]}
JOO = {"jobs": [{"title": "Python Developer", "company": "Acme Soft", "location": "Hyderabad", "link": "https://jooble.org/desc/1", "updated": "2026-12-07T00:00:00", "source": "naukri.com"},
                {"title": "Junior Python Developer", "company": "Small Co", "location": "Hyderabad", "link": "https://jooble.org/desc/2", "updated": "2026-12-09T00:00:00", "source": "naukri.com"}]}
sent = []
def fake_get(url, params=None, **k): sent.append(("get", url, dict(params or {}))); return R(ADZ)
def fake_post(url, json=None, **k): sent.append(("post", url, dict(json or {}))); return R(JOO)
J.requests.get, J.requests.post = fake_get, fake_post
os.environ.update(ADZUNA_APP_ID="id1", ADZUNA_APP_KEY="key1", JOOBLE_API_KEY="jk1")
t = txt(anil.get("/opportunities?role=Python+Developer&city=Hyderabad"))
check("with keys: live postings with direct apply links", 'href="https://www.adzuna.in/land/ad/111"' in t and 'href="https://jooble.org/desc/2"' in t and "Apply" in t)
check("senior / experienced roles are filtered out for freshers", "Senior Python Developer" not in t and "5+ years" not in t)
check("unsafe links are dropped", "javascript:alert" not in t and "Python Intern hack" not in t)
check("HTML in titles is removed; same job from two sites shown once", "<strong>" not in t and t.count("Acme Soft") == 1)
check("salary shown only when real (not estimated); source shown", "₹300,000+" in t and "via naukri.com" in t)
check("only the role and city are sent to the job APIs (nothing about the student)",
      all(set(p) <= {"app_id", "app_key", "results_per_page", "what", "max_days_old", "sort_by", "content-type", "where", "keywords", "location", "page"} for _, _, p in sent)
      and not any("anil" in json.dumps(p).lower() or "9111111101" in json.dumps(p) for _, _, p in sent))
n0 = len(sent); bala.get("/opportunities?role=Python+Developer&city=Hyderabad")
check("results are shared: a second student gets the cache, no new API calls", len(sent) == n0)
check("API calls are counted per provider per day", one("select n from job_api_usage where provider='adzuna'")["n"] == 1)
A.q("update job_cache set fetched = localtimestamp - interval '7 hours'"); bala.get("/opportunities?role=Python+Developer&city=Hyderabad")
check("cache refreshes after JOBS_CACHE_HOURS (6 h)", len(sent) == n0 + 2)
os.environ["JOBS_API_PER_DAY"] = "2"; n1 = len(sent)
t = txt(bala.get("/opportunities?role=Accounts+Executive&city=Hyderabad"))
check("daily cap reached: no more API calls, page still works with site links", len(sent) == n1 and "naukri.com/accounts-executive-jobs-in-hyderabad" in t)
os.environ.pop("JOBS_API_PER_DAY")
def fail(*a, **k): raise ConnectionError("down")
J.requests.get = J.requests.post = fail
t = txt(bala.get("/opportunities?role=Web+Developer&city=Chennai"))
check("job sites down: friendly note, site links still shown", "could not be loaded" in t and "naukri.com/web-developer-jobs-in-chennai" in t)
J.requests.get, J.requests.post = fake_get, fake_post
J._user_hits.clear()
for i in range(15): bala.get(f"/opportunities?role=Role{i}&city=Hyderabad")
n2 = len(sent); t = txt(bala.get("/opportunities?role=Role99&city=Hyderabad"))
check("fair use: 15 new role searches per student per hour", len(sent) == n2 and "searched many new roles" in t)
check("job tables are locked down (RLS)", all(r["relrowsecurity"] for r in A.q("select relrowsecurity from pg_class where relname in ('job_cache','job_api_usage')")))
J.requests.get, J.requests.post = real_get, real_post

# ================= fresh start =================
check("students cannot open the reset page", anil.get("/admin/reset").status_code == 404 and anil.post("/admin/reset", data={"phrase": "DELETE EVERYTHING"}).status_code == 404)
A.q("insert into settings(key,val) values('upi','gdc@upi') on conflict(key) do update set val=excluded.val")
t = txt(ADM.get("/admin/reset"))
check("reset page lists what will be deleted and what is kept", "users" in t and "settings, ai_models, audit_log" not in t or "ai_models" in t)
users0 = one("select count(*) n from users")["n"]
A.q("delete from settings where key='admin_totp_step'")
ADM.post("/admin/reset", data={"phrase": "delete everything", "code": twofa.now(enrol)})
check("wrong confirmation phrase: nothing deleted", one("select count(*) n from users")["n"] == users0 > 0)
ADM.post("/admin/reset", data={"phrase": "DELETE EVERYTHING", "code": "000000" if twofa.now(enrol) != "000000" else "111111"})
check("wrong authenticator code: nothing deleted", one("select count(*) n from users")["n"] == users0)
A.q("delete from settings where key='admin_totp_step'")
r = ADM.post("/admin/reset", data={"phrase": "DELETE EVERYTHING", "code": twofa.now(enrol)}, follow_redirects=True)
empty = [t_ for t_ in ("users", "classes", "devices", "notifications", "job_cache", "opportunities", "jobs", "payments", "files") if one(f"select count(*) n from {t_}")["n"]]
check("fresh start: all data tables are empty", not empty and "Fresh start done" in txt(r))
check("kept: settings (payment + 2FA), AI model list, audit log with the reset recorded",
      one("select val from settings where key='upi'")["val"] == "gdc@upi" and one("select 1 from settings where key='admin_totp'") is not None
      and one("select count(*) n from ai_models")["n"] > 0 and one("select 1 from audit_log where action='data_reset'") is not None)
check("admin stays signed in; old student sessions no longer work", ADM.get("/admin").status_code == 200 and anil.get("/dashboard").status_code == 302)
n = client(); n.post("/faculty/register", data=dict(name="New Prof", email="newprof@gdc.in", phone="9333333301", password="secret1", confirm="secret1"))
check("the app works after the reset: faculty can sign up first (ids start again at 1)", (one("select id from users where email='newprof@gdc.in'") or {}).get("id") == 1)
print(f"\nALL {passed} CHECKS PASSED")
