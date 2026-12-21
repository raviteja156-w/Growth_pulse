"""Run every GrowthPulse test suite against a LOCAL throw-away Postgres database.

    python tests/run_all.py                 # all suites
    python tests/run_all.py flows security  # only test_flows.py and test_security.py

Each suite starts from an empty database: this script drops and re-creates it before every suite,
so it refuses to touch anything that is not on localhost. Set TEST_DATABASE_URL to change the address
(default postgresql://postgres@localhost:55432/gp). See tests/README.md.
"""
import os, re, subprocess, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
PROJECT = os.path.dirname(HERE)
URL = os.environ.get("TEST_DATABASE_URL", "postgresql://postgres@localhost:55432/gp?sslmode=disable")
ORDER = ["unitset", "outside", "identity", "files", "syllabus", "practice", "semester", "viewas", "part14", "analytics", "scale", "jobs_admin", "opps", "faculty", "notesgen", "unitnotes", "academics", "notifications", "security", "flows", "gateway", "facultyui", "paysec", "api"]

m = re.match(r"postgres(?:ql)?://([^:@/]+)(?::([^@/]*))?@(localhost|127\.0\.0\.1)(?::(\d+))?/([A-Za-z0-9_]+)", URL)
if not m:
    sys.exit("Refusing to run: the tests DELETE all data. TEST_DATABASE_URL must be a local database, e.g. postgresql://postgres@localhost:55432/gp")
user, pw, host, port, db = m.group(1), m.group(2) or "", m.group(3), m.group(4) or "5432", m.group(5)

import psycopg2
def reset():
    c = psycopg2.connect(user=user, password=pw, host=host, port=port, dbname="postgres"); c.autocommit = True
    with c.cursor() as cur:
        cur.execute("select pg_terminate_backend(pid) from pg_stat_activity where datname=%s and pid<>pg_backend_pid()", (db,))
        cur.execute(f'drop database if exists "{db}"'); cur.execute(f'create database "{db}"')
    c.close()

wanted = [a.replace("test_", "").replace(".py", "") for a in sys.argv[1:]] or ORDER
env = dict(os.environ, TEST_DATABASE_URL=URL, PYTHONIOENCODING="utf-8", EXAM_FEATURES="1")      # the switched-off exam screens stay tested; test_facultyui turns them off
total, failed = 0, []
for name in wanted:
    path = os.path.join(HERE, f"test_{name}.py")
    if not os.path.exists(path): print(f"?? no such suite: test_{name}.py"); failed.append(name); continue
    reset(); t0 = time.time()
    p = subprocess.run([sys.executable, path, PROJECT], cwd=HERE, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600)
    out = p.stdout + p.stderr
    ok = re.search(r"ALL (\d+) CHECKS PASSED", out)
    if ok and p.returncode == 0:
        total += int(ok.group(1)); print(f"PASS  test_{name:<14} {ok.group(1):>3} checks  {time.time()-t0:5.1f}s")
    else:
        failed.append(name); print(f"FAIL  test_{name}")
        lines = [l for l in out.splitlines() if l.startswith("FAIL") or "Error" in l or "Traceback" in l]
        print("      " + "\n      ".join(lines[-8:] or out.splitlines()[-8:]))
print(f"\n{total} checks passed in {len(wanted) - len(failed)} suite(s)" + (f"; FAILED: {', '.join(failed)}" if failed else ""))
sys.exit(1 if failed else 0)
