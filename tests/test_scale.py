"""Phase 9 at college size: 4,500 students in 75 classes. Admin user search + paging, prebuilt CSS, indexes, and page timings."""
import os, sys, time, statistics
os.environ["DATABASE_URL"] = os.environ.get("TEST_DATABASE_URL", "postgresql://postgres@localhost:55432/gp?sslmode=disable")
if not __import__("re").search(r"@(localhost|127\.0\.0\.1)(:\d+)?/", os.environ["DATABASE_URL"]):
    sys.exit("Refusing to run: these tests DELETE data. TEST_DATABASE_URL must be a local test database (localhost).")
os.environ.update(SECRET_KEY="x" * 40, ADMIN_USER="adm", ADMIN_PASS="a-long-admin-pass")
from gptest import SECRET, admin_in
os.environ.update(ADMIN_PATH="adminlogin", ADMIN_TOTP_SECRET=SECRET); os.environ.pop("GROQ_API_KEY", None)
sys.path.insert(0, sys.argv[1] if len(sys.argv) > 1 else os.path.dirname(os.path.dirname(os.path.abspath(__file__))))      # project folder
import app as A, core, re
A.app.config.update(TESTING=True, CSRF_OFF=True)
passed = 0
def check(name, cond):
    global passed
    print(("PASS " if cond else "FAIL ") + name); assert cond, name; passed += 1; A._fails.clear()
def client():
    A._fails.clear(); c = A.app.test_client(); c.set_cookie("gp_demo", "1"); return c
def one(sql, a=()): return A.q(sql, a, one=True)
def txt(r): return r.get_data(as_text=True)
def timed(c, url, n=5):
    ts = []
    for _ in range(n):
        t0 = time.perf_counter(); r = c.get(url); ts.append((time.perf_counter() - t0) * 1000)
    return r, statistics.median(ts)

# ---------- seed: 75 faculty, 75 classes, 4,500 students (60 per class) ----------
t0 = time.time()
A.q("""insert into users(name,email,pw,role,verified) select 'Teacher '||g, 'fac'||g||'@gdc.in', 'x', 'faculty', true from generate_series(1,75) g""")
A.q("""insert into classes(course,code,faculty_id,subjects) select 'B.Com Sec '||g, 'C'||lpad(g::text,5,'0'), u.id, '["Accounts"]'
       from generate_series(1,75) g join users u on u.email='fac'||g||'@gdc.in'""")
A.q("""insert into users(name,email,pw,role,class_id,last_seen,phone)
       select 'Student '||g, 'stu'||g||'@gdc.in', 'x', 'student', c.id, localtimestamp - (g||' minutes')::interval, '9'||lpad(g::text,9,'0')
       from generate_series(1,4500) g join classes c on c.code='C'||lpad((1+(g-1)/60)::text,5,'0')""")
A.q("insert into users(name,email,pw,role) values (?, 'odd@gdc.in', 'x', 'student')", ("Odd_Name 100%",))
n = one("select count(*) n from users where role='student'")["n"]
check(f"seeded {n} students in 75 classes ({time.time()-t0:.1f}s)", n == 4501)

# ---------- prebuilt CSS replaces the Tailwind CDN ----------
anon = client(); home = txt(anon.get("/login"))
check("pages no longer load the Tailwind CDN script", "cdn.tailwindcss.com" not in home and "tailwind.config" not in home)
check("pages load the prebuilt stylesheet after app.css", home.find("app.css") < home.find("tw.css") and "/static/tw.css" in home)
css = anon.get("/static/tw.css")
check("tw.css is served, small, and has the custom palette", css.status_code == 200 and len(css.data) < 60000 and b"rgb(57 255 20" in css.data)
check("tw.css keeps colours exact (16 16 16 at 50%, not rounded)", b"rgb(16 16 16 / 0.5)" in css.data)

# ---------- admin user list: server search + 50 per page ----------
ad = client(); admin_in(ad, "a-long-admin-pass")
r, ms = timed(ad, "/admin")
t = txt(r)
check("admin dashboard opens with 4,500+ users", r.status_code == 200)
check("heading shows the total of all users (4,501 students + 75 faculty)", "(4576)" in t)
def urows(h): i = h.index('id="ut"'); return h[i:h.index("</table>", i)].count("<tr class=")
check(f"page 1 lists exactly 50 users ({urows(t)})", urows(t) == 50)
check("pager says Page 1 of 92", "Page 1 of 92" in t and "Older →" in t and "← Newer" not in t)
t2 = txt(ad.get("/admin?up=2"))
check("page 2 has Newer and Older links", "Page 2 of 92" in t2 and "← Newer" in t2 and "Older →" in t2)
t_last = txt(ad.get("/admin?up=999"))
check("a page number past the end shows the last page", "Page 92 of 92" in t_last and "Older →" not in t_last)
check("a junk page number falls back to page 1", "Page 1 of 92" in txt(ad.get("/admin?up=abc")))
ts = txt(ad.get("/admin?uq=stu4321@"))
check("search by email finds the one student", "(1 found)" in ts and "Student 4321" in ts and "Page 1 of" not in ts)
ts = txt(ad.get("/admin?uq=9000004321"))
check("search by phone works", "Student 4321" in ts)
ts = txt(ad.get("/admin?uq=student 12"))
check("search by name pages within the results", "found)" in ts and "Student 12" in ts)
ts = txt(ad.get("/admin?uq=%25"))
check("a typed % matches literally, not everything", "(1 found)" in ts and "Odd_Name 100%" in ts)
ts = txt(ad.get("/admin?uq=_"))
check("a typed _ matches literally", "(1 found)" in ts)
ts = txt(ad.get("/admin?uq=nobody-here"))
check("no match says so", "No user matches" in ts)
ts = txt(ad.get("/admin?uq=student&up=3"))
check("pager links keep the search", "uq=student" in ts and "Page 3 of" in ts)
check("student cannot reach the paged list", client().get("/admin?up=2").status_code == 404)
check(f"admin dashboard renders in {ms:.0f} ms (median of 5, under 1,500 ms)", ms < 1500)
_, ms_s = timed(ad, "/admin?uq=student 4")
check(f"admin search renders in {ms_s:.0f} ms (under 1,500 ms)", ms_s < 1500)

# ---------- indexes ----------
idx = {r["indexname"] for r in A.q("select indexname from pg_indexes where schemaname='public'")}
need = {"i_users_seen", "i_pay_user", "i_pay_pending", "i_att_user", "i_sub_user", "i_marks_user", "i_cdoubt_class", "i_nread_notif", "i_files_owner", "i_checkins_user"}
check("all new indexes exist", need <= idx)
A.q("analyze users")
plan = "\n".join(r["QUERY PLAN"] for r in A.q("explain select id from users order by last_seen desc nulls last, id desc limit 50 offset 100"))
check("the user page query uses the new index (no full sort)", "i_users_seen" in plan and "Sort" not in plan.split("\n")[1])

# ---------- database connections: kept for the next query, and replaced when the database drops them ----------
import psycopg2, threading
made = []; real = psycopg2.connect
psycopg2.connect = lambda *a, **k: (made.append(1), real(*a, **k))[1]
def burst(n=300):
    ts = [threading.Thread(target=lambda: [A.q("select 1") for _ in range(n // 20)]) for _ in range(20)]; [t.start() for t in ts]; [t.join() for t in ts]
burst(); check(f"300 queries from 20 threads open at most {core.DB_POOL} connections ({len(made)})", len(made) <= core.DB_POOL)
made.clear(); burst(); check(f"the next 300 queries reuse them ({len(made)} new)", len(made) <= core.DB_POOL - 1)
c = real(user="postgres", host=re.search(r"@([^:/]+)", os.environ["DATABASE_URL"]).group(1), dsn=os.environ["DATABASE_URL"]); c.autocommit = True
c.cursor().execute("select pg_terminate_backend(pid) from pg_stat_activity where datname=current_database() and pid<>pg_backend_pid()"); c.close(); time.sleep(.2)
check("after the database dropped every connection the next page still works", one("select 1 as x")["x"] == 1)
before = one("select count(*) n from users")["n"]
try: A.q("insert into users(name,email) values('a','dup@x.in'),('b','dup@x.in')")
except psycopg2.IntegrityError: pass
check("a failed statement saves nothing and the connection stays usable", one("select count(*) n from users")["n"] == before)
psycopg2.connect = real

# ---------- faculty and student pages at this size ----------
fid = one("select id from users where email='fac1@gdc.in'")["id"]
A.q("update users set pw=? where id=?", (A.make_pw("secret1"), fid))
fc = client(); fc.post("/faculty/login", data=dict(email="fac1@gdc.in", password="secret1"))
r, ms_f = timed(fc, "/faculty/classes")
check(f"faculty dashboard with 60 students renders in {ms_f:.0f} ms (under 1,000 ms)", r.status_code == 200 and "Student 1" in txt(r) and ms_f < 1000)
sid = one("select id from users where email='stu100@gdc.in'")["id"]
A.q("update users set access='free', pay_status='approved' where id=?", (sid,))
A.q("update users set pw=? where id=?", (A.make_pw("secret1"), sid))
sc = client(); sc.post("/login", data=dict(email="stu100@gdc.in", password="secret1", class_code="C00002"))
for url in ("/dashboard", "/opportunities", "/notifications"):
    r, ms_p = timed(sc, url)
    check(f"student {url} renders in {ms_p:.0f} ms (under 800 ms)", r.status_code == 200 and ms_p < 800)

print(f"\nALL {passed} CHECKS PASSED")
