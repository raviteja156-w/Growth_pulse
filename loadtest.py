"""Load test on YOUR OWN computer: a college of 4,500 students in a throw-away local database, many of them online at once.

    pip install waitress aiohttp
    python loadtest.py --users 200 --seconds 60            # a normal busy hour
    python loadtest.py --users 400 --seconds 60 --db-ms 20  # also adds 20 ms to every database call, like a database in another building

It never touches the live site or the live database: the address must be a local Postgres (TEST_DATABASE_URL, default
postgresql://postgres@localhost:55432/gpload) and that database is deleted and filled again each time. AI is not called.
Every virtual student really signs in (password, then authenticator code) and then opens pages with a pause of 2 to 6 seconds.
"""
import argparse, asyncio, os, random, re, statistics, subprocess, sys, time

ap = argparse.ArgumentParser()
ap.add_argument("--users", type=int, default=200); ap.add_argument("--seconds", type=int, default=60); ap.add_argument("--ramp", type=int, default=30, help="seconds in which everybody signs in")
ap.add_argument("--db-ms", type=float, default=0); ap.add_argument("--threads", type=int, default=32); ap.add_argument("--port", type=int, default=5099); ap.add_argument("--serve", action="store_true")
a = ap.parse_args()
URL = os.environ.get("TEST_DATABASE_URL", "postgresql://postgres@localhost:55432/gpload?sslmode=disable")
m = re.match(r"postgres(?:ql)?://([^:@/]+)(?::([^@/]*))?@(localhost|127\.0\.0\.1)(?::(\d+))?/([A-Za-z0-9_]+)", URL)
if not m: sys.exit("Refusing to run: this test deletes the database it uses. TEST_DATABASE_URL must be on localhost.")
HERE = os.path.dirname(os.path.abspath(__file__)); SECRET = "JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP"

def serve():
    os.environ.update(DATABASE_URL=URL, SECRET_KEY="load-" + "k" * 40, ADMIN_USER="adm", ADMIN_PASS="load-admin-pass-123", ADMIN_PATH="adminlogin", ADMIN_TOTP_SECRET=SECRET, COOKIE_SECURE="0")
    for k in ("GROQ_API_KEY", "SUPABASE_URL", "SUPABASE_SERVICE_KEY", "BREVO_API_KEY", "SMTP_HOST", "ADZUNA_APP_ID", "JOOBLE_API_KEY"): os.environ[k] = ""
    sys.path.insert(0, HERE); import app as A, core
    A.q("insert into users(name,email,pw,role,verified,totp_on) select 'Teacher '||g,'fac'||g||'@l.in',?,'faculty',true,true from generate_series(1,75) g", (A.make_pw("secret1"),))
    A.q("insert into classes(course,code,faculty_id,subjects) select 'B.Com Sec '||g,'C'||lpad(g::text,5,'0'),u.id,'[\"Accounts\"]' from generate_series(1,75) g join users u on u.email='fac'||g||'@l.in'")
    A.q("""insert into users(name,email,pw,role,class_id,phone,pay_status,access,paid_until,totp_on) select 'Student '||g,'stu'||g||'@l.in',?,'student',c.id,'9'||lpad(g::text,9,'0'),'approved','paid',localtimestamp+interval '20 days',true
           from generate_series(1,4500) g join classes c on c.code='C'||lpad((1+(g-1)/60)::text,5,'0')""", (A.make_pw("secret1"),))
    A.q("insert into user_totp(user_id,secret,enabled_at) select id,?,localtimestamp from users", (SECRET,))
    A.q("insert into notifications(title,body,kind,audience) select 'Notice '||g,'Text','announcement','all' from generate_series(1,30) g"); A.q("analyze")
    if a.db_ms:
        real = core._q
        def slow(*x, **k): time.sleep(a.db_ms / 1000); return real(*x, **k)
        core._q = slow
    from waitress import serve as run
    print("READY", flush=True); run(A.app, host="127.0.0.1", port=a.port, threads=a.threads, connection_limit=2000, clear_untrusted_proxy_headers=False, _quiet=True)

async def main():
    import aiohttp, twofa
    base = f"http://127.0.0.1:{a.port}"; T, bad = {}, {}; signed = [0]; t0 = time.time(); stop = t0 + a.ramp + a.seconds
    async def hit(s, method, path, name=None, **kw):
        t = time.perf_counter(); name = name or path
        try:
            async with s.request(method, base + path, **kw) as r: body = await r.text(); st = r.status; end = str(r.url)
        except Exception as e: st, body, end = type(e).__name__, "", ""
        T.setdefault(name, []).append(time.perf_counter() - t)
        if st != 200 or ("/login" in end and "login" not in name): k = f"{name} -> {st} {end[-40:]}"; bad[k] = bad.get(k, 0) + 1
        return body
    tok = lambda h: (re.search(r'name="csrf-token" content="([^"]+)"', h) or [0, ""])[1]
    async def student(i):
        await asyncio.sleep(random.uniform(0, a.ramp)); fac = i % 40 == 39; n = i // 40 + 1 if fac else i + 1
        ip = "10.9.9.9" if i % 2 else f"10.1.{i // 250}.{i % 250}"      # half of them share the one address of the college Wi-Fi
        async with aiohttp.ClientSession(cookies={"gp_demo": "1"}, headers={"X-Forwarded-For": ip}, timeout=aiohttp.ClientTimeout(total=60), cookie_jar=aiohttp.CookieJar(unsafe=True)) as s:
            url = "/faculty/login" if fac else "/login"; h = await hit(s, "GET", url, "login page")
            h = await hit(s, "POST", url, "login: password", data=dict(email=f"{'fac' if fac else 'stu'}{n}@l.in", password="secret1", class_code="" if fac else "C%05d" % (1 + (n - 1) // 60), _csrf=tok(h)))
            h = await hit(s, "POST", "/login/code", "login: code", data=dict(code=twofa.now(SECRET), _csrf=tok(h)))
            if "Log out" not in h and "Logout" not in h and "/logout" not in h: bad["sign-in failed"] = bad.get("sign-in failed", 0) + 1; return
            signed[0] += 1
            while time.time() < stop:
                await hit(s, "GET", random.choice(["/faculty", "/faculty/classes", "/faculty/doubts"] if fac else ["/dashboard", "/dashboard", "/notifications", "/opportunities", "/notes", "/doubt", "/marks", "/profile", "/study"]))
                await asyncio.sleep(random.uniform(2, 6))
    await asyncio.gather(*(student(i) for i in range(a.users)))
    d = time.time() - t0; pct = lambda v, p: sorted(v)[min(len(v) - 1, int(len(v) * p))] * 1000
    print(f"\n{a.users} people online, {a.threads} server threads, database delay {a.db_ms:g} ms, {d:.0f} s\n{'page':<22}{'requests':>9}{'median ms':>11}{'95% ms':>9}{'slowest':>9}")
    for k, v in sorted(T.items()): print(f"{k:<22}{len(v):>9}{statistics.median(v) * 1000:>11.0f}{pct(v, .95):>9.0f}{max(v) * 1000:>9.0f}")
    al = [x for v in T.values() for x in v]; pages = [x for k, v in T.items() if "login" not in k for x in v]; nb = sum(bad.values())
    print(f"{'all':<22}{len(al):>9}{statistics.median(al) * 1000:>11.0f}{pct(al, .95):>9.0f}{max(al) * 1000:>9.0f}\n{len(al) / d:.1f} requests per second, {signed[0]}/{a.users} signed in, {nb} errors")
    for k, n in sorted(bad.items(), key=lambda x: -x[1])[:10]: print("  error:", k, "x", n)
    ok = pages and nb < len(al) * .01 and pct(pages, .95) < 2000
    print("PASS: under 1% errors and 95% of pages under 2 s" if ok else "NEEDS WORK"); return 0 if ok else 1

if a.serve: serve(); sys.exit()
import psycopg2
c = psycopg2.connect(user=m[1], password=m[2] or "", host=m[3], port=m[4] or 5432, dbname="postgres"); c.autocommit = True
with c.cursor() as cur:
    cur.execute("select pg_terminate_backend(pid) from pg_stat_activity where datname=%s and pid<>pg_backend_pid()", (m[5],)); cur.execute(f'drop database if exists "{m[5]}"'); cur.execute(f'create database "{m[5]}"')
log = open(os.path.join(os.environ.get("TEMP", "/tmp"), "gp_loadtest.log"), "w+", encoding="utf-8")
p = subprocess.Popen([sys.executable, os.path.abspath(__file__), "--serve", "--port", str(a.port), "--threads", str(a.threads), "--db-ms", str(a.db_ms)], stdout=log, stderr=subprocess.STDOUT, env=dict(os.environ, PYTHONIOENCODING="utf-8"))
try:
    for _ in range(240):
        time.sleep(.5); s_ = open(log.name, encoding="utf-8").read()
        if "READY" in s_: break
        if p.poll() is not None: sys.exit("server did not start:\n" + s_[-1500:])
    time.sleep(1); sys.path.insert(0, HERE); code = asyncio.run(main())
    tb = open(log.name, encoding="utf-8").read().count("Traceback"); print("server errors in the log:", tb)
finally: p.terminate()
sys.exit(code)
