"""Admin analytics (Phase 10): college-wide numbers, moderation queue, storage, system health and outside-service failures.

Privacy: everything here is a count or a total. No student name, email, phone or record leaves this module.
Outside services (job APIs, email, file storage) report each call through record(); AI calls are already counted by ai_gateway.
"""
import os, re, threading, time

SCHEMA = [
    """create table if not exists api_events(day date not null default current_date, service text not null, ok integer default 0, fail integer default 0,
       last_error text default '', last_fail timestamp, primary key(day, service))""",
    # sign-up date for the "new users" chart; existing accounts keep an empty date (we do not know when they joined)
    "alter table users add column if not exists created timestamp",
    "alter table users alter column created set default current_timestamp",
]
STARTED = time.time()
_q = None
def configure(q):
    global _q; _q = q

_SECRET_ENV = re.compile(r"KEY|SECRET|TOKEN|PASS|DATABASE_URL|APP_ID")
def _secret_values():
    """Current values of every secret setting, longest first, so they can be blanked out of any message."""
    return sorted({v for k, v in os.environ.items() if _SECRET_ENV.search(k) and len(v or "") >= 6}, key=len, reverse=True)
_SECRETISH = [(re.compile(r"(/api/)[^\s/?\"')]+"), r"\1***"),          # Jooble puts its key in the URL path
              (re.compile(r"(?i)((?:app_key|app_id|api[-_]?key|key|token|secret|password|authorization)[\"']?\s*[:=]\s*[\"']?(?:bearer\s+)?)[^\s&\"',}]+"), r"\1***"),
              (re.compile(r"(?i)bearer\s+[A-Za-z0-9._\-]+"), "Bearer ***"),
              (re.compile(r"\b[A-Za-z0-9_\-]{32,}\b"), "***"),
              (re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+"), "<email>")]
def clean_error(err):
    """Error text that is safe to show on the admin page: keys, tokens and email addresses are masked."""
    s = " ".join(str(err or "").split())
    for v in _secret_values(): s = s.replace(v, "***")
    for rx, rep in _SECRETISH: s = rx.sub(rep, s)
    return s[:200]

def record(service, ok, err=""):
    """Count one call to an outside service. Never raises: analytics must not break the feature it watches."""
    if _q is None: return
    try:
        if ok: _q("insert into api_events(day, service, ok) values(current_date, ?, 1) on conflict(day, service) do update set ok=api_events.ok+1", (service,))
        else:
            _q("""insert into api_events(day, service, fail, last_error, last_fail) values(current_date, ?, 1, ?, localtimestamp)
                  on conflict(day, service) do update set fail=api_events.fail+1, last_error=excluded.last_error, last_fail=excluded.last_fail""",
               (service, clean_error(err)))
    except Exception as e: print("analytics record error", str(e)[:120])

def cleanup(days=90):
    _q("delete from api_events where day < current_date - ?", (days,))

_size_cache = {"at": 0.0, "v": None}
def _sizes():
    """Database and biggest-table sizes. Postgres reads every data file to answer this, so it is cached for 10 minutes."""
    if _size_cache["v"] is None or time.time() - _size_cache["at"] > 600:
        db = _one("select pg_database_size(current_database()) b")["b"]
        tables = _q("""select c.relname as name, pg_total_relation_size(c.oid) as bytes
                       from pg_class c join pg_namespace n on n.oid=c.relnamespace where n.nspname='public' and c.relkind='r'
                       order by pg_total_relation_size(c.oid) desc limit 8""")
        _size_cache.update(at=time.time(), v=(db, tables))
    return _size_cache["v"]

def _one(sql, a=()):
    r = _q(sql, a, one=True); return r or {}

def overview(extra=None):
    """Everything the analytics page shows, as plain numbers. extra = values only the app knows (pool size, last clean-up...)."""
    extra = extra or {}
    t0 = time.perf_counter(); _q("select 1", one=True); db_ms = round((time.perf_counter() - t0) * 1000, 1)
    users = _one("""select count(*) filter (where coalesce(role,'student')='student') students, count(*) filter (where role='faculty') faculty,
                   count(*) filter (where role='faculty' and verified=false) faculty_waiting,
                   count(*) filter (where coalesce(role,'student')='student' and access='paid' and paid_until > localtimestamp) paid,
                   count(*) filter (where coalesce(role,'student')='student' and access='free') free,
                   count(*) filter (where suspended) suspended,
                   count(*) filter (where last_seen > localtimestamp - interval '10 minutes') online,
                   count(*) filter (where last_seen >= current_date) td,
                   count(*) filter (where last_seen > localtimestamp - interval '7 days') wk,
                   count(*) filter (where last_seen > localtimestamp - interval '30 days') mon,
                   count(*) filter (where coalesce(role,'student')='student' and class_id is null) no_class from users""")
    signups = _q("""select d::date as day, coalesce(c.n, 0) n
                    from generate_series(current_date - 13, current_date, interval '1 day') d
                    left join (select created::date as day, count(*) n from users where created >= current_date - 13 group by 1) c on c.day = d::date
                    order by 1""")
    depts = _q("""select d.id, d.name, d.active,
                    (select count(*) from programs p where p.department_id=d.id) programs,
                    (select count(*) from classes c join programs p on p.id=c.program_id where p.department_id=d.id) classes,
                    (select count(*) from users u join classes c on c.id=u.class_id join programs p on p.id=c.program_id
                       where p.department_id=d.id and coalesce(u.role,'student')='student') students
                  from departments d order by d.name""")
    sems = _q("""select p.name as program, c.semester, count(distinct c.id) classes, count(u.id) students
                 from classes c join programs p on p.id=c.program_id
                 left join users u on u.class_id=c.id and coalesce(u.role,'student')='student'
                 group by p.name, c.semester order by p.name, c.semester""")
    courses = _q("""select c.course, count(distinct c.id) classes, count(u.id) students,
                      count(u.id) filter (where u.last_seen > localtimestamp - interval '7 days') active_week
                    from classes c left join users u on u.class_id=c.id and coalesce(u.role,'student')='student'
                    group by c.course order by count(u.id) desc, c.course limit 40""")
    unlinked = _one("select count(*) n from classes where program_id is null")["n"]
    mod = _one("""select (select count(*) from users where role='faculty' and verified=false) faculty,
                    (select count(*) from payments where status='pending') payments,
                    (select count(*) from opportunities where status='pending') opps,
                    (select count(*) from opportunities where status='approved' and coalesce(reports,0) > 0) reported,
                    (select count(*) from class_doubts where status in ('open','review')) doubts,
                    (select coalesce(max(extract(epoch from localtimestamp - created))/3600, 0)::int from class_doubts where status in ('open','review')) doubt_oldest_h,
                    (select count(*) from jobs where status='error' and created > localtimestamp - interval '1 day') builds_failed,
                    (select count(*) from jobs where status in ('queued','running')) builds_running""")
    content = _one("""select (select count(*) from materials) materials, (select coalesce(sum(downloads),0) from materials) downloads,
                        (select count(*) from assignments) assignments, (select count(*) from notes_library where status='ready') notes,
                        (select coalesce(sum(hits),0) from notes_library) note_reuses, (select count(*) from question_papers) papers,
                        (select count(*) from notifications) notices""")
    db_size, tables = _sizes()
    files = _one("select count(*) n, coalesce(sum(size),0) bytes, coalesce(sum(size) filter (where backend='db'),0) db_bytes from files")
    ai_days = _q("""select provider, sum(ok) ok, sum(fail) fail, sum(fallback) fb from ai_usage where day > current_date - 7
                    group by provider order by sum(fail) desc, provider""")
    ai_models = _one("""select count(*) filter (where enabled) enabled, count(*) filter (where enabled and available) available,
                          count(*) filter (where enabled and cooldown_until > localtimestamp) cooling from ai_models""")
    ai_errors = [dict(r, last_error=clean_error(r["last_error"])) for r in
                 _q("""select provider, model, last_fail, last_error from ai_models where last_fail > localtimestamp - interval '7 days'
                       order by last_fail desc limit 8""")]
    api = [dict(r, last_error=clean_error(r["last_error"])) for r in
           _q("""select service, sum(ok) ok, sum(fail) fail, max(last_fail) last_fail,
                   (array_agg(last_error order by last_fail desc nulls last))[1] last_error
                 from api_events where day > current_date - 7 group by service order by sum(fail) desc, service""")]
    api_today = _one("select coalesce(sum(ok),0) ok, coalesce(sum(fail),0) fail from api_events where day=current_date")
    health = dict(db_ms=db_ms, uptime_h=round((time.time() - STARTED) / 3600, 1), threads=threading.active_count(), **extra)
    return dict(users=users, signups=signups, depts=depts, sems=sems, courses=courses, unlinked=unlinked, mod=mod, content=content,
                db_size=db_size, tables=tables, files=files, ai_days=ai_days, ai_models=ai_models, ai_errors=ai_errors,
                api=api, api_today=api_today, health=health)
