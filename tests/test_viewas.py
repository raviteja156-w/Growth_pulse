"""Admin "view as": the admin opens any student's or faculty member's dashboard without their password.
Only an admin can do it, it never touches the user's own devices or sessions, it is in the audit log, and it ends with the admin session."""
import os, sys, time
os.environ["DATABASE_URL"] = os.environ.get("TEST_DATABASE_URL", "postgresql://postgres@localhost:55432/gp?sslmode=disable")
if not __import__("re").search(r"@(localhost|127\.0\.0\.1)(:\d+)?/", os.environ["DATABASE_URL"]):
    sys.exit("Refusing to run: these tests DELETE data. TEST_DATABASE_URL must be a local test database (localhost).")
os.environ.update(SECRET_KEY="x" * 40, ADMIN_USER="adm", ADMIN_PASS="a-long-admin-pass"); os.environ.pop("GROQ_API_KEY", None)
os.environ.update(ADMIN_PATH="adminlogin", ADMIN_TOTP_SECRET="JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP"); sys.path.insert(0, os.path.dirname(os.path.abspath(__file__))); from gptest import admin_in
sys.path.insert(0, sys.argv[1] if len(sys.argv) > 1 else os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import app as A
A.app.config.update(TESTING=True, CSRF_OFF=True)
passed = 0
def check(name, cond):
    global passed
    print(("PASS " if cond else "FAIL ") + name); assert cond, name; passed += 1; A._fails.clear()
def client():
    A._fails.clear(); c = A.app.test_client(); c.set_cookie("gp_demo", "1"); return c
def one(sql, a=()): return A.q(sql, a, one=True)
def txt(r): return r.get_data(as_text=True)

pw = A.make_pw("Student@2026")
A.q("insert into users(name,email,pw,role,pay_status,access) values('Priya Sharma','priya@x.in',?,'student','approved','free')", (pw,))
A.q("insert into users(name,email,pw,role,verified) values('Srinivas Rao','sri@x.in',?,'faculty',true)", (pw,))
st = one("select id from users where email='priya@x.in'")["id"]; fa = one("select id from users where email='sri@x.in'")["id"]

# the student's own login on her phone keeps working while the admin looks
ph = client(); r = ph.post("/login", data=dict(email="priya@x.in", password="Student@2026"))
own_ok = ph.get("/dashboard").status_code == 200

# ---- only an admin ----
g = client()
check("a visitor cannot use view-as (404)", g.post(f"/admin/viewas/{st}").status_code == 404 and g.get("/dashboard").status_code != 200)
check("a logged-in student cannot use view-as on the faculty (404)", ph.post(f"/admin/viewas/{fa}").status_code == 404 and "Srinivas" not in txt(ph.get("/dashboard")))

adm = client(); admin_in(adm, "a-long-admin-pass")
check("admin user list has an 'Open dashboard' button for each user", "Open student dashboard" in txt(adm.get("/admin")) and "Open faculty dashboard" in txt(adm.get("/admin")))
check("unknown user id gives 404", adm.post("/admin/viewas/999999").status_code == 404)

# ---- student ----
dev_before = A.q("select device_id,sess_token from devices where user_id=? order by id", (st,))
r = adm.post(f"/admin/viewas/{st}")
check("view-as a student opens the student dashboard", r.status_code == 302 and r.headers["Location"].endswith("/dashboard"))
t = txt(adm.get("/dashboard"))
check("the dashboard is Priya's, with the 'viewing as' banner and a way back", adm.get("/dashboard").status_code == 200 and "Priya" in t and "Admin viewing as" in t and "Back to admin" in t)
check("no password was needed and no device was added or changed for her", A.q("select device_id,sess_token from devices where user_id=? order by id", (st,)) == dev_before)
check("her own phone is still logged in", own_ok and ph.get("/dashboard").status_code == 200)
check("the admin pages still work at the same time", adm.get("/admin").status_code == 200)
check("view-as is in the audit log", one("select 1 from audit_log where action='admin_view_as' and detail like ?", ("Priya Sharma%",)) is not None)

# ---- logout while viewing goes back to admin, never logs her out ----
r = adm.get("/logout")
check("'Log out' while viewing just returns to the admin dashboard", "/admin/viewas/stop" in r.headers.get("Location", ""))
adm.get(r.headers["Location"])
check("after leaving, the admin is no longer Priya but is still admin", adm.get("/dashboard").status_code != 200 and adm.get("/admin").status_code == 200)
check("leaving is in the audit log, and her phone is still logged in", one("select 1 from audit_log where action='admin_view_as_end'") is not None and ph.get("/dashboard").status_code == 200)

# ---- faculty ----
r = adm.post(f"/admin/viewas/{fa}")
check("view-as a faculty member opens the faculty dashboard", r.status_code == 302 and "/faculty" in r.headers["Location"])
fr = adm.get(r.headers["Location"], follow_redirects=True)      # a teacher with no class yet lands on "add your class"
check("the faculty pages load as Srinivas, with the banner", fr.status_code == 200 and "Srinivas Rao (faculty)" in txt(fr))
check("'Back to admin' ends it", adm.get("/admin/viewas/stop").status_code == 302 and adm.get(r.headers["Location"]).status_code != 200)

# ---- it ends with the admin session ----
adm.post(f"/admin/viewas/{st}")
with adm.session_transaction() as s: s["admin_at"] = time.time() - 9 * 3600
check("when the admin session expires, the view-as ends too", adm.get("/dashboard").status_code != 200 and adm.get("/admin").status_code == 404)
admin_in(adm, "a-long-admin-pass"); adm.post(f"/admin/viewas/{st}"); adm.get("/adminlogout")
check("'Log out admin' also ends the view-as", adm.get("/dashboard").status_code != 200)
# ---- one-click test accounts (never a real person) ----
admin_in(adm, "a-long-admin-pass"); t = txt(adm.get("/admin"))
check("admin dashboard has 'View as student' and 'View as faculty' test buttons", "View as student" in t and "View as faculty" in t)
check("visitors and students cannot use the test buttons (404)", g.post("/admin/viewas/test/student").status_code == 404 and ph.post("/admin/viewas/test/faculty").status_code == 404)
check("unknown kind gives 404", adm.post("/admin/viewas/test/principal").status_code == 404)
r = adm.post("/admin/viewas/test/student"); d = adm.get("/dashboard", follow_redirects=True)
check("'View as student' opens the Test Student dashboard", r.status_code == 302 and d.status_code == 200 and "Test Student (student)" in txt(d))
ts = one("select * from users where email='test.student@growthpulse.test'"); tf = one("select * from users where email='test.faculty@growthpulse.test'")
check("test student is in a test class taught by the test faculty, with access unlocked",
      ts["class_id"] and one("select faculty_id from classes where id=?", (ts["class_id"],))["faculty_id"] == tf["id"] and ts["pay_status"] == "approved")
x = client(); x.post("/login", data=dict(email="test.student@growthpulse.test", password="Student@2026"))
check("test accounts cannot be opened from the normal login page with a guessed password", x.get("/dashboard").status_code != 200)
adm.get("/admin/viewas/stop")
r = adm.post("/admin/viewas/test/faculty"); f = adm.get(r.headers["Location"], follow_redirects=True)
check("'View as faculty' opens the Test Faculty dashboard with the test class", f.status_code == 200 and "Test Faculty (faculty)" in txt(f) and "Test class" in txt(f))
adm.get("/admin/viewas/stop"); adm.post("/admin/viewas/test/student"); adm.get("/admin/viewas/stop")
check("clicking again re-uses the same test accounts (no duplicates)", one("select count(*) n from users where email like ?", ("%@growthpulse.test",))["n"] == 2 and one("select count(*) n from classes where faculty_id=?", (tf["id"],))["n"] == 1)
check("test accounts are marked in the user list", "🧪 test account" in txt(adm.get("/admin")))
check("each test view is in the audit log under the test account's name", one("select count(*) n from audit_log where action='admin_view_as' and detail like ?", ("Test%",))["n"] >= 3)
print(f"\nALL {passed} CHECKS PASSED")
