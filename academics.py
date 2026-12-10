"""Academic structure for GrowthPulse: Department -> Programme -> Semester (year = semester / 2) -> Subject -> Unit.

Classes (the faculty's class codes) are linked to a programme and a semester. Students belong to a class, so they get their
department, programme, year, semester and subjects through it. Moving a class to the next semester is one row update.
The old free-text course name and subject list on classes keep working for classes that are not linked yet."""
import csv, io, json, re

_q = None
_gw = None
def configure(q, gw=None):
    global _q, _gw; _q = q; _gw = gw

KINDS = ("core", "elective", "lab", "skill", "language")
MAX_SEM = 10

SCHEMA = [
    """create table if not exists departments(id serial primary key, name text not null, code text default '', active boolean default true,
       created timestamp default current_timestamp)""",
    "create unique index if not exists u_dept_name on departments(lower(name))",
    """create table if not exists programs(id serial primary key, department_id integer not null references departments(id) on delete restrict,
       name text not null, short text default '', years integer default 3, active boolean default true, created timestamp default current_timestamp)""",
    "create unique index if not exists u_prog_name on programs(lower(name))",
    """create table if not exists subjects(id serial primary key, program_id integer not null references programs(id) on delete cascade,
       semester integer not null check (semester between 1 and 10), name text not null, code text default '', kind text default 'core',
       syllabus_version integer default 1, active boolean default true, updated timestamp default current_timestamp)""",
    "create unique index if not exists u_subj on subjects(program_id, semester, lower(name))",
    """create table if not exists units(id serial primary key, subject_id integer not null references subjects(id) on delete cascade,
       no integer not null, title text not null, topics text default '', unique(subject_id, no))""",
    "alter table classes add column if not exists program_id integer references programs(id) on delete set null",
    "alter table classes add column if not exists semester integer",
    """create table if not exists class_subjects(class_id integer not null references classes(id) on delete cascade,
       subject_id integer not null references subjects(id) on delete cascade, primary key(class_id, subject_id))""",
    "create index if not exists i_classes_prog on classes(program_id, semester)",
]

def year_of(sem): return (int(sem) + 1) // 2 if sem else None
def clean(s, n=120): return re.sub(r"\s+", " ", (s or "")).strip()[:n]

# ---------------- reading ----------------
def departments(active_only=False):
    return _q("select * from departments" + (" where active" if active_only else "") + " order by name")

def programs(active_only=False):
    return _q("""select p.*, d.name as dept, (select count(*) from subjects s where s.program_id=p.id) as n_subj,
                 (select count(*) from classes c where c.program_id=p.id) as n_cls
                 from programs p join departments d on d.id=p.department_id""" + (" where p.active and d.active" if active_only else "") + " order by d.name, p.name")

def program(pid):
    return _q("select p.*, d.name as dept from programs p join departments d on d.id=p.department_id where p.id=?", (pid,), one=True)

def subjects(pid, sem=None, active_only=False):
    sql = "select s.*, (select count(*) from units u where u.subject_id=s.id) as n_units from subjects s where s.program_id=?"; a = [pid]
    if sem: sql += " and s.semester=?"; a.append(sem)
    if active_only: sql += " and s.active"
    return _q(sql + " order by s.semester, s.kind='lab', s.name", tuple(a))

def subject(sid):
    s = _q("""select s.*, p.name as program, p.short, d.name as dept, p.department_id from subjects s join programs p on p.id=s.program_id
              join departments d on d.id=p.department_id where s.id=?""", (sid,), one=True)
    if s: s = dict(s, units=_q("select * from units where subject_id=? order by no", (sid,)), year=year_of(s["semester"]))
    return s

def catalog():
    """Programmes with their subjects per semester, for the faculty class form (small JSON)."""
    out = {}
    for s in _q("select id, program_id, semester, name from subjects where active order by semester, name"):
        out.setdefault(str(s["program_id"]), {}).setdefault(str(s["semester"]), []).append(s["name"])
    return out

def class_info(c):
    """Department, programme, year and semester of a class (None values when the class is not linked yet)."""
    if not c or not c.get("program_id"): return None
    p = program(c["program_id"])
    if not p: return None
    sem = c.get("semester")
    return dict(program_id=p["id"], program=p["name"], short=p["short"] or p["name"], department_id=p["department_id"], dept=p["dept"],
                semester=sem, year=year_of(sem), years=p["years"])

def class_subjects(c):
    """Structured subjects of a class: the ones the faculty picked, otherwise every subject of its programme + semester."""
    if not c or not c.get("program_id") or not c.get("semester"): return []
    rows = _q("""select s.*, (select count(*) from units u where u.subject_id=s.id) as n_units from class_subjects cs join subjects s on s.id=cs.subject_id
                 where cs.class_id=? and s.active order by s.name""", (c["id"],))
    return rows or subjects(c["program_id"], c["semester"], active_only=True)

def link_class(cid, pid, sem, names):
    """Link a class to a programme + semester and match the faculty's subject names to structured subjects."""
    if not pid:
        _q("update classes set program_id=null, semester=null where id=?", (cid,)); _q("delete from class_subjects where class_id=?", (cid,)); return 0
    sem = max(1, min(int(sem or 1), MAX_SEM))
    _q("update classes set program_id=?, semester=? where id=?", (pid, sem, cid))
    _q("delete from class_subjects where class_id=?", (cid,))
    want = {n.strip().lower() for n in names if n.strip()}
    n = 0
    for s in subjects(pid, sem, active_only=True):
        if s["name"].lower() in want:
            _q("insert into class_subjects(class_id, subject_id) values(?,?) on conflict do nothing", (cid, s["id"])); n += 1
    return n

def next_semester(cid):
    """Move a class to the next semester (students follow automatically). Returns the new semester or None at the end of the course."""
    c = _q("select c.*, p.years from classes c left join programs p on p.id=c.program_id where c.id=?", (cid,), one=True)
    if not c or not c["program_id"] or not c["semester"]: return None
    if c["semester"] >= (c["years"] or 3) * 2: return None
    new = c["semester"] + 1
    names = [s["name"] for s in subjects(c["program_id"], new, active_only=True)]
    _q("update classes set semester=?, subjects=? where id=?", (new, json.dumps(names) if names else c["subjects"], cid))
    _q("delete from class_subjects where class_id=?", (cid,))
    return new

# ---------------- writing (admin) ----------------
def add_department(name, code=""):
    name = clean(name, 80)
    if not name: return None
    r = _q("insert into departments(name, code) values(?,?) on conflict do nothing returning id", (name, clean(code, 20)), one=True)
    return r["id"] if r else (_q("select id from departments where lower(name)=lower(?)", (name,), one=True) or {}).get("id")

def add_program(dept_id, name, short="", years=3):
    name = clean(name, 100)
    if not name or not dept_id: return None
    years = max(1, min(int(years or 3), 5))
    r = _q("insert into programs(department_id, name, short, years) values(?,?,?,?) on conflict do nothing returning id", (dept_id, name, clean(short, 30), years), one=True)
    return r["id"] if r else (_q("select id from programs where lower(name)=lower(?)", (name,), one=True) or {}).get("id")

def edit_department(did, name, code=""):
    """Rename a department. Returns an error message, or None when saved."""
    name = clean(name, 80)
    if not name: return "Fill in the department name."
    if _q("select 1 from departments where lower(name)=lower(?) and id<>?", (name, did), one=True): return f"A department called {name} already exists."
    _q("update departments set name=?, code=? where id=?", (name, clean(code, 20), did)); return None

def edit_program(pid, dept_id, name, short="", years=3):
    """Change a programme's name, short name, department or length. Returns an error message, or None when saved.
    It cannot be made shorter than the semesters its subjects or linked classes already use."""
    name = clean(name, 100)
    if not name: return "Fill in the programme name."
    if not _q("select 1 from departments where id=?", (dept_id,), one=True): return "Pick the department it belongs to."
    try: years = max(1, min(int(years or 3), 5))
    except (TypeError, ValueError): years = 3
    if _q("select 1 from programs where lower(name)=lower(?) and id<>?", (name, pid), one=True): return f"A programme called {name} already exists."
    used = _q("""select greatest(coalesce((select max(semester) from subjects where program_id=?),0),
                 coalesce((select max(semester) from classes where program_id=?),0)) m""", (pid, pid), one=True)["m"] or 0
    if used > years * 2: return f"It has subjects or classes up to semester {used}, so it needs at least {(used + 1) // 2} years."
    _q("update programs set department_id=?, name=?, short=?, years=? where id=?", (dept_id, name, clean(short, 30), years, pid)); return None

def add_subject(pid, sem, name, code="", kind="core"):
    name = clean(name, 100)
    try: sem = int(sem)
    except (TypeError, ValueError): return None
    if not name or not pid or not 1 <= sem <= MAX_SEM: return None
    kind = kind if kind in KINDS else "core"
    r = _q("insert into subjects(program_id, semester, name, code, kind) values(?,?,?,?,?) on conflict do nothing returning id", (pid, sem, name, clean(code, 20), kind), one=True)
    return r["id"] if r else (_q("select id from subjects where program_id=? and semester=? and lower(name)=lower(?)", (pid, sem, name), one=True) or {}).get("id")

def parse_units(text):
    """One unit per line. 'Title: topic, topic' or 'Title | topics' or just 'Title'. A leading 'Unit 1 -' is removed."""
    out = []
    for line in (text or "").splitlines():
        line = line.strip()
        if not line: continue
        line = re.sub(r"^(unit|module)\s*[-–:]?\s*[0-9ivxIVX]+\s*[-–:.)]?\s*", "", line, flags=re.I) or line
        if "|" in line: t, tp = line.split("|", 1)
        elif ":" in line: t, tp = line.split(":", 1)
        else: t, tp = line, ""
        t = clean(t, 150); tp = clean(tp, 2000)
        if t: out.append((t, tp))
    return out[:20]

def units_text(units):
    return "\n".join(u["title"] + (": " + u["topics"] if u["topics"] else "") for u in units)

def set_units(sid, text):
    """Replace a subject's units. When the syllabus really changes: version +1, cached AI answers for the subject are marked outdated.
    Returns True if something changed."""
    s = subject(sid)
    if not s: return False
    new = parse_units(text)
    old = [(u["title"], u["topics"]) for u in s["units"]]
    if new == old: return False
    _q("delete from units where subject_id=?", (sid,))
    for i, (t, tp) in enumerate(new, 1): _q("insert into units(subject_id, no, title, topics) values(?,?,?,?)", (sid, i, t, tp))
    _q("update subjects set syllabus_version=syllabus_version+1, updated=localtimestamp where id=?", (sid,))
    if _gw:
        try: _gw.cache_outdate(subject=_gw.norm_subject(s["name"]))
        except Exception as e: print("cache outdate", str(e)[:120])
    return True

def import_csv(text):
    """Bulk import: one subject per line -> Department, Programme, Semester, Subject[, Code[, Kind]].
    Missing departments and programmes are created. Returns (created_subjects, skipped_lines)."""
    made, bad = 0, []
    for i, row in enumerate(csv.reader(io.StringIO(text or "")), 1):
        row = [c.strip() for c in row]
        if not any(row) or (i == 1 and row and row[0].lower() == "department"): continue
        if len(row) < 4: bad.append(f"line {i}: needs Department, Programme, Semester, Subject"); continue
        try: sem = int(re.sub(r"\D", "", row[2]) or 0)
        except ValueError: sem = 0
        if not 1 <= sem <= MAX_SEM: bad.append(f"line {i}: semester must be 1 to {MAX_SEM}"); continue
        d = add_department(row[0]); p = add_program(d, row[1]) if d else None
        before = _q("select count(*) n from subjects", one=True)["n"]
        sid = add_subject(p, sem, row[3], row[4] if len(row) > 4 else "", (row[5].lower() if len(row) > 5 else "core")) if p else None
        if not sid: bad.append(f"line {i}: could not add"); continue
        if _q("select count(*) n from subjects", one=True)["n"] > before: made += 1
        if len(bad) > 50: break
    return made, bad
