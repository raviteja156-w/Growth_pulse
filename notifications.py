"""In-app notifications for GrowthPulse (Part 11).

Storage stays small for ~4,000 students:
* An announcement is ONE row, with its audience (everyone / students / faculty / one course / one class). It is never copied per student.
* Personal events (payment approved, plan ending, ...) are one row for that one user.
* "Read" is one small row per (user, notification), plus users.notif_read_before for "mark all as read" (no rows at all).
* dedupe_key makes repeated events (the same payment, the same day's reminder) a no-op.
* Expired notifications are deleted automatically, and their read rows go with them (on delete cascade).

Audience 'segment' targets students by any mix of department, programme, year and semester (taken from their class's
programme and semester in the academic structure). Empty filters mean "any"."""
import re, time

_q = None
def configure(q):
    global _q; _q = q

SCHEMA = [
    """create table if not exists notifications(id bigserial primary key, kind text not null default 'announcement', title text not null, body text default '',
       link text default '', audience text not null default 'user', user_id integer references users(id) on delete cascade, class_id integer references classes(id) on delete cascade,
       course text, department_id integer, program_id integer, year integer, semester integer, important boolean default false, dedupe_key text, created_by text default 'system',
       created timestamp default current_timestamp, expires timestamp)""",
    "create unique index if not exists u_notif_dedupe on notifications(dedupe_key) where dedupe_key is not null",
    "create index if not exists i_notif_user on notifications(user_id, id desc) where user_id is not null",
    "create index if not exists i_notif_aud on notifications(audience, id desc) where user_id is null",
    "create index if not exists i_notif_exp on notifications(expires)",
    """create table if not exists notification_reads(user_id integer not null references users(id) on delete cascade,
       notification_id bigint not null references notifications(id) on delete cascade, read_at timestamp default current_timestamp, primary key(user_id, notification_id))""",
    "alter table users add column if not exists notif_read_before timestamp",
    "alter table users add column if not exists notif_off text default ''",
]

# kind -> (label, can the user turn it off?)
KINDS = {
    "announcement": ("College announcements", True),
    "class": ("Messages from my faculty", True),
    "plan": ("Plan reminders", True),
    "opportunity": ("Opportunities and deadlines", True),
    "joins": ("New students in my class", True),
    "payment": ("Payments", False),
    "account": ("Account", False),
}
AUDIENCES = ("all", "students", "faculty", "course", "class", "segment", "user")
DEFAULT_DAYS = {"opportunity": 30, "announcement": 30, "class": 30, "plan": 10, "joins": 14, "payment": 60, "account": 60}
MAX_SHOWN = 60

def safe_link(link):
    """Only links inside this site (e.g. /pay). Blocks javascript: and outside links."""
    link = (link or "").strip()
    return link if re.fullmatch(r"/[A-Za-z0-9/_\-#?=&.%]{0,200}", link) and not link.startswith("//") else ""

def notify(title, body="", kind="account", user_id=None, audience=None, class_id=None, course=None, link="", important=False,
           dedupe_key=None, created_by="system", days=None, department_id=None, program_id=None, year=None, semester=None):
    """Create one notification. Returns its id, or None if it was a duplicate or invalid."""
    audience = audience or ("user" if user_id else "all")
    if audience not in AUDIENCES or kind not in KINDS: return None
    if audience == "user" and not user_id: return None
    if audience == "class" and not class_id: return None
    if audience == "course" and not (course or "").strip(): return None
    if audience != "segment": department_id = program_id = year = semester = None
    title = (title or "").strip()[:140]; body = (body or "").strip()[:2000]
    if not title: return None
    days = int(days if days is not None else DEFAULT_DAYS.get(kind, 30)); days = max(1, min(days, 365))
    r = _q("""insert into notifications(kind,title,body,link,audience,user_id,class_id,course,department_id,program_id,year,semester,important,dedupe_key,created_by,expires)
              values(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?, localtimestamp + (? * interval '1 day'))
              on conflict (dedupe_key) where dedupe_key is not null do nothing returning id""",
           (kind, title, body, safe_link(link), audience, user_id if audience == "user" else None, class_id if audience == "class" else None,
            (course or "").strip()[:120] or None, department_id or None, program_id or None, year or None, semester or None, bool(important), dedupe_key, str(created_by)[:80], days), one=True)
    return r["id"] if r else None

def _muted(u):
    return [k for k in (u.get("notif_off") or "").split(",") if k in KINDS and KINDS[k][1]]

def _where(u):
    """SQL filter + args: every notification this user may see. Built only from the user's own row (server side)."""
    role = "faculty" if (u.get("role") == "faculty") else "student"
    course = c = None
    if role == "student" and u.get("class_id"):
        c = _q("""select c.course, c.semester, c.program_id, p.department_id from classes c left join programs p on p.id=c.program_id
                  where c.id=?""", (u["class_id"],), one=True); course = c["course"] if c else None
    parts = ["n.user_id = ?", "n.audience = 'all'", "n.audience = %s" % ("'students'" if role == "student" else "'faculty'")]
    args = [u["id"]]
    if role == "student" and u.get("class_id"):
        parts.append("(n.audience = 'class' and n.class_id = ?)"); args.append(u["class_id"])
    if course:
        parts.append("(n.audience = 'course' and lower(n.course) = lower(?))"); args.append(course)
    if role == "student":
        sem = c["semester"] if c else None
        parts.append("""(n.audience = 'segment' and (n.department_id is null or n.department_id = ?) and (n.program_id is null or n.program_id = ?)
                         and (n.year is null or n.year = ?) and (n.semester is null or n.semester = ?))""")
        args += [c["department_id"] if c else None, c["program_id"] if c else None, (sem + 1) // 2 if sem else None, sem]
    sql = "(n.expires is null or n.expires > localtimestamp) and (" + " or ".join(parts) + ")"
    muted = _muted(u)
    if muted:
        sql += " and (n.important or n.kind not in (%s))" % ",".join("?" * len(muted)); args += muted
    return sql, args

def visible(u, only_unread=False, kind=None, limit=MAX_SHOWN):
    w, a = _where(u)
    rows = _q(f"""select n.*, (r.user_id is not null or n.created <= coalesce(?::timestamp, '-infinity'::timestamp)) as is_read
                  from notifications n left join notification_reads r on r.notification_id = n.id and r.user_id = ?
                  where {w} order by n.important desc, n.id desc limit ?""", [u.get("notif_read_before"), u["id"]] + a + [limit])
    if kind: rows = [r for r in rows if r["kind"] == kind]
    if only_unread: rows = [r for r in rows if not r["is_read"]]
    return rows

def unread_count(u):
    w, a = _where(u)
    r = _q(f"""select count(*) n from notifications n where {w} and n.created > coalesce(?::timestamp, '-infinity'::timestamp)
               and not exists (select 1 from notification_reads r where r.notification_id = n.id and r.user_id = ?)""",
           a + [u.get("notif_read_before"), u["id"]], one=True)
    return min(int(r["n"]), 99)

def can_see(u, nid):
    w, a = _where(u)
    return bool(_q(f"select 1 from notifications n where n.id = ? and {w}", [nid] + a, one=True))

def mark_read(u, nid):
    if not can_see(u, nid): return None
    _q("insert into notification_reads(user_id, notification_id) values(?,?) on conflict do nothing", (u["id"], nid))
    return _q("select link from notifications where id=?", (nid,), one=True)

def mark_all(u):
    _q("update users set notif_read_before = localtimestamp where id=?", (u["id"],))      # one timestamp, no rows: everything older counts as read

def save_prefs(u, off_kinds):
    off = [k for k in off_kinds if k in KINDS and KINDS[k][1]]
    _q("update users set notif_off=? where id=?", (",".join(off), u["id"]))

# ---------------- automatic events ----------------
def plan_reminder(u):
    """Called at most once per page view for students on a paid plan; dedupe keeps it to one reminder per plan end date."""
    if u.get("role") == "faculty" or u.get("access") != "paid" or not u.get("paid_until"): return
    d = u.get("days_left")
    if d is None: return
    end = u["paid_until"].strftime("%Y-%m-%d")
    if u.get("pay_status") == "expired":
        notify("Your monthly plan has ended", "Renew to unlock study plans, notes, tests and doubts again.", kind="plan", user_id=u["id"],
               link="/pay", important=True, dedupe_key=f"plan-end:{u['id']}:{end}", days=30)
    elif d <= 3:
        notify("Your plan ends in %d day%s" % (d, "" if d == 1 else "s"), "Renew now. The new month starts after the current one ends, so you lose nothing.",
               kind="plan", user_id=u["id"], link="/pay", dedupe_key=f"plan-3d:{u['id']}:{end}", days=5)

def cleanup():
    """Delete expired notifications (their read rows go with them)."""
    try:
        _q("delete from notifications where expires < localtimestamp - interval '1 day'")
        _q("delete from notifications where expires is null and created < localtimestamp - interval '180 days'")
    except Exception as e: print("notif cleanup", str(e)[:150])
