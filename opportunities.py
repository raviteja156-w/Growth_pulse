"""Phase 6: opportunities and preparation.

* One `opportunities` table for jobs, internships, apprenticeships, walk-ins, scholarships, government schemes, government exam notifications,
  workshops and hackathons. Every entry has an official link, a deadline and a "last verified" date. Admin and faculty post directly;
  students can suggest, and suggestions wait for approval. Students can report a wrong or fake entry.
* Scholarship eligibility checker: fixed rules typed by the admin, checked in the request. The student's answers are never stored.
* A reusable question bank (added by faculty/admin) that teachers pick questions from for their practice sets (practice_sets.py).
* Hubs (government exams, skills, placement): curated links + matching opportunities.
* Internal marks: the student's own private entries, always shown apart from the official marks entered by teachers.
Nothing here is invented: the college enters the real opportunities, rules, questions and links."""
import json, re, datetime as dt
import jobs
from urllib.parse import urlparse
from flask import request, redirect, url_for, flash, render_template, abort, session

H = None
def q(*a, **k): return H.q(*a, **k)
def clean(s, n): return re.sub(r"[ \t]+", " ", (s or "").replace("\r", "")).strip()[:n]

SCHEMA = [
    """create table if not exists opportunities(id bigserial primary key, kind text not null, title text not null, org text default '', location text default '',
       mode text default '', description text default '', eligibility text default '', link text not null, deadline date, starts date,
       rules text default '{}', department_id integer references departments(id) on delete set null, status text default 'pending',
       reports integer default 0, report_notes text default '', last_verified date, created_by integer, created_role text default 'admin',
       created timestamp default current_timestamp, updated timestamp default current_timestamp)""",
    "create index if not exists i_opp_list on opportunities(status, kind, deadline)",
    """create table if not exists opportunity_reports(opportunity_id bigint not null references opportunities(id) on delete cascade,
       user_id integer not null references users(id) on delete cascade, reason text default '', created timestamp default current_timestamp, primary key(opportunity_id, user_id))""",
    """create table if not exists question_bank(id bigserial primary key, category text not null, topic text default '', q text not null, options text not null,
       answer integer not null, why text default '', created_by text default '', active boolean default true, created timestamp default current_timestamp)""",
    "create unique index if not exists u_qbank on question_bank(category, lower(q))",
    """create table if not exists quiz_attempts(user_id integer not null references users(id) on delete cascade, day date not null, kind text not null default 'daily',
       score integer not null, total integer not null, created timestamp default current_timestamp, primary key(user_id, day, kind))""",
    "alter table users add column if not exists lb_hidden boolean default false",
    """create table if not exists resources(id bigserial primary key, area text not null, title text not null, url text not null, description text default '',
       created_by text default '', active boolean default true, created timestamp default current_timestamp)""",
    """create table if not exists my_records(id bigserial primary key, user_id integer not null references users(id) on delete cascade, kind text not null,
       subject text not null, label text default '', got numeric(7,2) not null, total numeric(7,2) not null, created timestamp default current_timestamp)""",
]
SCHEMA += jobs.SCHEMA      # job finder cache + daily API call counter
KINDS = {"job": "Job", "internship": "Internship", "apprenticeship": "Apprenticeship", "walkin": "Walk-in", "scholarship": "Scholarship",
         "scheme": "Government scheme", "govt_exam": "Government exam", "workshop": "Workshop", "hackathon": "Hackathon"}
CATEGORIES = ["SC", "ST", "BC-A", "BC-B", "BC-C", "BC-D", "BC-E", "EWS", "Minority", "OC"]
QCATS = {"aptitude": "Quantitative aptitude", "reasoning": "Logical reasoning", "english": "English", "gk": "General knowledge",
         "computers": "Computer basics", "tech": "Programming", "accounts": "Accounting & commerce"}
AREAS = {"govt": dict(name="Government exams", kinds=["govt_exam", "scheme"], cats=["aptitude", "reasoning", "english", "gk", "computers"],
                      blurb="Exam notifications, official syllabus links for TSPSC, SSC, banking, railways and other exams."),
         "placement": dict(name="Placement preparation", kinds=["job", "internship", "apprenticeship", "walkin"], cats=["aptitude", "reasoning", "english", "tech"],
                           blurb="Openings for students and freshers, and interview preparation links."),
         "skills": dict(name="Skills centre", kinds=["workshop", "hackathon"], cats=["computers", "tech", "accounts"],
                        blurb="Free courses, certifications, workshops and hackathons to build job skills.")}

def safe_url(u):
    u = (u or "").strip()
    p = urlparse(u)
    return u[:500] if p.scheme in ("http", "https") and p.netloc and " " not in u else ""
def host(u): return (urlparse(u).hostname or "").removeprefix("www.")
def as_date(s):
    try: return dt.date.fromisoformat((s or "").strip())
    except ValueError: return None
def num(s):
    try: return float(s)
    except (TypeError, ValueError): return None

# ---------------- scholarship rules (deterministic) ----------------
def rules_from_form(f):
    r = {}
    if num(f.get("r_income")): r["max_income"] = int(num(f.get("r_income")))
    cats = [c for c in f.getlist("r_cat") if c in CATEGORIES]
    if cats: r["categories"] = cats
    if f.get("r_gender") in ("female", "male"): r["gender"] = f.get("r_gender")
    if num(f.get("r_marks")): r["min_marks"] = max(0, min(100, num(f.get("r_marks"))))
    yrs = sorted({int(y) for y in f.getlist("r_year") if y.isdigit() and 1 <= int(y) <= 5})
    if yrs: r["years"] = yrs
    if f.get("r_domicile"): r["domicile"] = clean(f.get("r_domicile"), 40)
    if f.get("r_disability"): r["disability"] = True
    return r

def check_rules(rules, a):
    """a = the student's answers (never stored). Returns (verdict, reasons): eligible / maybe / no."""
    no, unknown, ok = [], [], []
    def test(key, have, passes, label_ok, label_no):
        if key not in rules: return
        if have is None or have == "": unknown.append(label_ok)
        elif passes: ok.append(label_ok)
        else: no.append(label_no)
    inc = num(a.get("income"))
    test("max_income", inc, inc is not None and inc <= rules.get("max_income", 0), "Family income up to ₹{:,}".format(rules.get("max_income", 0)), "Family income must be up to ₹{:,}".format(rules.get("max_income", 0)))
    test("categories", a.get("category"), a.get("category") in rules.get("categories", []), "Category: " + ", ".join(rules.get("categories", [])), "Only for: " + ", ".join(rules.get("categories", [])))
    test("gender", a.get("gender"), a.get("gender") == rules.get("gender"), "For " + str(rules.get("gender")) + " students", "Only for " + str(rules.get("gender")) + " students")
    mk = num(a.get("marks"))
    test("min_marks", mk, mk is not None and mk >= rules.get("min_marks", 0), "At least %g%% marks" % rules.get("min_marks", 0), "Needs at least %g%% marks" % rules.get("min_marks", 0))
    yr = int(a["year"]) if str(a.get("year", "")).isdigit() else None
    test("years", yr, yr in rules.get("years", []), "Year " + ", ".join(map(str, rules.get("years", []))), "Only for year " + ", ".join(map(str, rules.get("years", []))))
    dom = (a.get("domicile") or "").strip().lower()
    test("domicile", dom or None, dom == str(rules.get("domicile", "")).lower(), "Domicile: " + str(rules.get("domicile")), "Only for students from " + str(rules.get("domicile")))
    if rules.get("disability"): test("disability", a.get("disability") or None, a.get("disability") == "yes", "Students with a disability", "Only for students with a disability")
    verdict = "no" if no else ("maybe" if unknown or not rules else "eligible")
    return verdict, dict(no=no, unknown=unknown, ok=ok)

# ---------------- question bank ----------------
def parse_bank(text):
    """Same easy format as faculty MCQs: Q:, A) to D), Answer:, optional Why: and Topic:, blank line between questions."""
    out, bad = [], 0
    for blk in re.split(r"\n\s*\n", (text or "").strip()):
        qm = re.search(r"^Q[:.]\s*(.+)", blk, re.M); ans = re.search(r"^Answer[:.]\s*([A-D])", blk, re.M | re.I); opts = re.findall(r"^([A-D])[).]\s*(.+)", blk, re.M)
        if not (qm and ans and len(opts) == 4): bad += 1 if blk.strip() else 0; continue
        why = re.search(r"^Why[:.]\s*(.+)", blk, re.M); tp = re.search(r"^Topic[:.]\s*(.+)", blk, re.M)
        out.append(dict(q=qm.group(1).strip()[:600], options=[o[1].strip()[:200] for o in opts], answer="ABCD".index(ans.group(1).upper()),
                        why=why.group(1).strip()[:400] if why else "", topic=tp.group(1).strip()[:60] if tp else ""))
    return out, bad

def add_questions(cat, items, by):
    made = 0
    for x in items:
        r = q("""insert into question_bank(category, topic, q, options, answer, why, created_by) values(?,?,?,?,?,?,?)
                 on conflict (category, lower(q)) do nothing returning id""", (cat, x["topic"], x["q"], json.dumps(x["options"]), x["answer"], x["why"], by), one=True)
        made += 1 if r else 0
    return made

# ---------------- reminders ----------------
def deadline_reminders(u):
    """Bookmarked opportunities closing within 3 days -> one reminder each (deduped). Called at most hourly per session."""
    rows = q("""select o.id, o.title, o.deadline from bookmarks b join opportunities o on o.id=b.ref_id where b.user_id=? and b.kind='opp'
                and o.status='approved' and o.deadline between current_date and current_date + 3""", (u["id"],))
    for o in rows:
        H.nt.notify("Deadline soon: " + o["title"], "Closes on %s. Apply on the official website." % o["deadline"].strftime("%d %b"), kind="opportunity",
                    user_id=u["id"], link="/opportunities/%d" % o["id"], dedupe_key="oppdl:%d:%d" % (o["id"], u["id"]), days=4)
    return len(rows)

# =============== routes ===============
def register(app, helpers):
    global H; H = helpers; jobs.configure(H.q)
    so, fo = H.student_only, H.faculty_only
    def rule(path, ep, fn, methods=("GET",)): app.add_url_rule(path, ep, fn, methods=list(methods))
    def who():
        if H.is_admin(): return "admin", None
        u = H.me(); return ("faculty" if H.is_faculty(u) else "student"), u

    # ---------- students: browse ----------
    def visible_sql():
        return "o.status='approved' and (o.deadline is null or o.deadline >= current_date)"

    @so
    def opportunities():
        u = H.me(); kind = request.args.get("kind", ""); s = clean(request.args.get("s"), 60); saved = request.args.get("saved") == "1"
        where = [visible_sql()]; args = []
        if kind in KINDS: where.append("o.kind=?"); args.append(kind)
        if s: where.append("(o.title ilike ? or o.org ilike ? or o.location ilike ?)"); args += ["%" + s.replace("%", "") + "%"] * 3
        if saved: where.append("exists (select 1 from bookmarks b where b.kind='opp' and b.ref_id=o.id and b.user_id=?)"); args.append(u["id"])
        rows = q(f"""select o.*, exists (select 1 from bookmarks b where b.kind='opp' and b.ref_id=o.id and b.user_id=?) as saved from opportunities o
                     where {' and '.join(where)} order by o.deadline nulls last, o.id desc limit 100""", [u["id"]] + args)
        # live jobs matching the student's course (role + city are the only search terms; nothing about the student is sent)
        c = H.class_of(u) or {}
        roles = jobs.roles_for(" ".join([c.get("course") or "", u.get("goal") or "", u.get("profession") or ""]))
        role = jobs.clean_role(request.args.get("role")) or roles[0]
        city = request.args.get("city") if request.args.get("city") in jobs.CITIES else "Hyderabad"
        intern = request.args.get("type") == "intern"
        try: found, jstatus = jobs.find(role, city, intern, u["id"])
        except Exception as e: print("jobs error", str(e)[:150]); found, jstatus = [], "error"
        return render_template("opportunities.html", rows=rows, kinds=KINDS, kind=kind, s=s, saved=saved, today=dt.date.today(), host=host,
                               roles=roles, role=role, city=city, cities=jobs.CITIES, intern=intern, found=found, jstatus=jstatus,
                               links=jobs.search_links(role, city, intern), jhost=jobs.host)
    rule("/opportunities", "opportunities", opportunities)

    @so
    def opportunity(oid):
        u = H.me(); o = q(f"select o.* from opportunities o where o.id=? and {visible_sql()}", (oid,), one=True)
        if not o: abort(404)
        rules = json.loads(o["rules"] or "{}")
        return render_template("opportunity.html", o=o, kinds=KINDS, rules=rules, saved=bool(q("select 1 from bookmarks where user_id=? and kind='opp' and ref_id=?", (u["id"], oid), one=True)),
                               reported=bool(q("select 1 from opportunity_reports where opportunity_id=? and user_id=?", (oid, u["id"]), one=True)), host=host, today=dt.date.today())
    rule("/opportunities/<int:oid>", "opportunity", opportunity)

    @so
    def opportunity_save(oid):
        u = H.me()
        if not q(f"select 1 from opportunities o where o.id=? and {visible_sql()}", (oid,), one=True): abort(404)
        if request.form.get("off"): q("delete from bookmarks where user_id=? and kind='opp' and ref_id=?", (u["id"], oid)); flash("Removed from saved.", "ok")
        else: q("insert into bookmarks(user_id, kind, ref_id) values(?,'opp',?) on conflict do nothing", (u["id"], oid)); flash("Saved. You'll get a reminder 3 days before the deadline.", "ok")
        return redirect(request.form.get("back") or url_for("opportunity", oid=oid))
    rule("/opportunities/<int:oid>/save", "opportunity_save", opportunity_save, ["POST"])

    @so
    def opportunity_report(oid):
        u = H.me()
        if not q(f"select 1 from opportunities o where o.id=? and {visible_sql()}", (oid,), one=True): abort(404)
        r = q("insert into opportunity_reports(opportunity_id, user_id, reason) values(?,?,?) on conflict do nothing returning opportunity_id",
              (oid, u["id"], clean(request.form.get("reason"), 300)), one=True)
        if r: q("update opportunities set reports=reports+1 where id=?", (oid,))
        flash("Thanks. The college will check this entry.", "ok"); return redirect(url_for("opportunity", oid=oid))
    rule("/opportunities/<int:oid>/report", "opportunity_report", opportunity_report, ["POST"])

    def save_opp(f, oid=None, status=None, role="admin", by=None):
        """Create or update from a form. Returns (id, error)."""
        kind = f.get("kind"); title = clean(f.get("title"), 160); link = safe_url(f.get("link"))
        if kind not in KINDS or len(title) < 4: return None, "Choose the type and give a title."
        if not link: return None, "Give the official link (starting with https://)."
        dl = as_date(f.get("deadline"))
        if f.get("deadline") and not dl: return None, "The deadline is not a valid date."
        vals = (kind, title, clean(f.get("org"), 120), clean(f.get("location"), 120), f.get("mode") if f.get("mode") in ("online", "offline", "hybrid") else "",
                clean(f.get("description"), 3000), clean(f.get("eligibility"), 1500), link, dl, as_date(f.get("starts")),
                json.dumps(rules_from_form(f) if kind == "scholarship" else {}), f.get("department_id", type=int))
        if oid:
            q("""update opportunities set kind=?, title=?, org=?, location=?, mode=?, description=?, eligibility=?, link=?, deadline=?, starts=?, rules=?, department_id=?,
                 updated=localtimestamp where id=?""", vals + (oid,)); return oid, None
        return q("""insert into opportunities(kind, title, org, location, mode, description, eligibility, link, deadline, starts, rules, department_id, status,
                    last_verified, created_by, created_role) values(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) returning id""",
                 vals + (status, dt.date.today() if status == "approved" else None, by, role), one=True)["id"], None

    def announce(oid):
        o = q("select * from opportunities where id=?", (oid,), one=True)
        H.nt.notify("New %s: %s" % (KINDS[o["kind"]].lower(), o["title"]), (o["org"] + (" · apply by " + o["deadline"].strftime("%d %b") if o["deadline"] else ""))[:200],
                    kind="opportunity", audience="students", link="/opportunities/%d" % oid, dedupe_key="opp:%d" % oid,
                    days=max(3, min(60, (o["deadline"] - dt.date.today()).days + 1)) if o["deadline"] else 30, created_by="admin" if H.is_admin() else "faculty #%s" % H.me()["id"])

    @so
    def opportunity_suggest():
        u = H.me()
        if q("select count(*) n from opportunities where created_by=? and created_role='student' and created > localtimestamp - interval '1 day'", (u["id"],), one=True)["n"] >= 3:
            flash("You can suggest 3 opportunities per day.", "err"); return redirect(url_for("opportunities"))
        oid, err = save_opp(request.form, status="pending", role="student", by=u["id"])
        flash(err or "Thanks! Your suggestion will appear after the college checks it.", "err" if err else "ok"); return redirect(url_for("opportunities"))
    rule("/opportunities/suggest", "opportunity_suggest", opportunity_suggest, ["POST"])

    # ---------- scholarship checker (answers never stored) ----------
    @so
    def scholarship_check():
        rows = q(f"select * from opportunities o where o.kind='scholarship' and {visible_sql()} order by o.deadline nulls last")
        results = None; a = {}
        if request.method == "POST":
            a = {k: (request.form.get(k) or "").strip()[:40] for k in ("income", "category", "gender", "marks", "year", "domicile", "disability")}
            results = []
            for o in rows:
                v, why = check_rules(json.loads(o["rules"] or "{}"), a); results.append(dict(o=o, v=v, why=why))
            results.sort(key=lambda r: {"eligible": 0, "maybe": 1, "no": 2}[r["v"]])
        u = H.me(); c = H.class_of(u); info = H.ac.class_info(c) if c else None
        return render_template("scholarships.html", rows=rows, results=results, a=a, cats=CATEGORIES, year=info["year"] if info else "")
    rule("/scholarships", "scholarship_check", scholarship_check, ["GET", "POST"])

    # ---------- hubs ----------
    @so
    def hub(area):
        if area not in AREAS: abort(404)
        A_ = AREAS[area]
        opps = q(f"select o.* from opportunities o where o.kind = any(?) and {visible_sql()} order by o.deadline nulls last, o.id desc limit 12", (A_["kinds"],))
        res = q("select * from resources where area=? and active order by id desc", (area,))
        return render_template("hub.html", area=area, A=A_, opps=opps, res=res, kinds=KINDS, host=host, today=dt.date.today())
    rule("/hub/<area>", "hub", hub)

    # ---------- internal marks (official ones from teachers, and the student's own private entries) ----------
    @so
    def tracker():
        u = H.me(); c = H.class_of(u)
        if request.method == "POST":
            f = request.form
            if f.get("delete"): q("delete from my_records where id=? and user_id=?", (f.get("delete", type=int), u["id"])); flash("Removed.", "ok"); return redirect(url_for("tracker"))
            subj, got, tot = clean(f.get("subject"), 100), num(f.get("got")), num(f.get("total"))
            if not subj or got is None or not tot or tot <= 0 or not 0 <= got <= tot or tot > 10000:
                flash("Fill in the subject and two numbers (the first can't be more than the second).", "err"); return redirect(url_for("tracker"))
            if q("select count(*) n from my_records where user_id=?", (u["id"],), one=True)["n"] >= 200: flash("You have 200 entries; remove some first.", "err"); return redirect(url_for("tracker"))
            q("insert into my_records(user_id, kind, subject, label, got, total) values(?,'marks',?,?,?,?)", (u["id"], subj, clean(f.get("label"), 60), got, tot))
            flash("Saved.", "ok"); return redirect(url_for("tracker"))
        marks = q("select * from my_records where user_id=? and kind='marks' order by subject, id", (u["id"],))
        omarks = q("select subject_name, exam_name, max_marks, marks from internal_marks where user_id=? and marks is not null order by subject_name, exam_name", (u["id"],))
        return render_template("tracker.html", marks=marks, omarks=omarks, subs=H.fm.subject_names(c) if c else [])
    rule("/marks", "tracker", tracker, ["GET", "POST"])
    app.add_url_rule("/tracker", "tracker_old", lambda: redirect(url_for("tracker")))      # old bookmarks

    # ================= management (admin + faculty) =================
    def can_manage(o):
        role, u = who()
        return role == "admin" or (role == "faculty" and o["created_role"] == "faculty" and o["created_by"] == u["id"]) or (role == "faculty" and o["status"] == "pending" and o["created_role"] == "student")

    def manage_page(role):
        st = request.args.get("st", "pending" if role == "admin" else "mine")
        u = H.me() if role == "faculty" else None
        if st == "mine" and u: rows = q("select * from opportunities where created_role='faculty' and created_by=? order by id desc limit 100", (u["id"],))
        elif st == "reported": rows = q("select * from opportunities where reports > 0 and status='approved' order by reports desc limit 100")
        elif st == "pending": rows = q("select * from opportunities where status='pending' order by id limit 100")
        else: rows = q("select * from opportunities where status=? order by id desc limit 100", (st,)) if st in ("approved", "rejected") else []
        counts = {r["status"]: r["n"] for r in q("select status, count(*) n from opportunities group by status")}
        counts["reported"] = q("select count(*) n from opportunities where reports>0 and status='approved'", one=True)["n"]
        stale = q("select count(*) n from opportunities where status='approved' and (last_verified is null or last_verified < current_date - 30) and (deadline is null or deadline >= current_date)", one=True)["n"]
        edit = q("select * from opportunities where id=?", (request.args.get("edit", type=int),), one=True) if request.args.get("edit") else None
        if edit and not can_manage(edit): edit = None
        return render_template("manage_opps.html", role=role, rows=rows, st=st, counts=counts, stale=stale, kinds=KINDS, cats=CATEGORIES, edit=edit,
                               erules=json.loads(edit["rules"] or "{}") if edit else {}, depts=H.ac.departments(active_only=True), host=host, today=dt.date.today(),
                               qcats=QCATS, areas=AREAS, qcounts=q("select category, count(*) n, count(*) filter (where active) a from question_bank group by category"),
                               res=q("select * from resources order by area, id desc limit 200"), base=("admin_opps" if role == "admin" else "faculty_opps"))

    def manage_post(role):
        f = request.form; act = f.get("act"); _, u = who(); by = u["id"] if u else None; back = ("admin_opps" if role == "admin" else "faculty_opps")
        if act == "save":
            oid = f.get("oid", type=int)
            if oid:
                o = q("select * from opportunities where id=?", (oid,), one=True)
                if not o or not can_manage(o): abort(404)
            oid, err = save_opp(f, oid=oid, status="approved", role=role, by=by)
            if err: flash(err, "err"); return redirect(url_for(back))
            if f.get("notify") and q("select status from opportunities where id=?", (oid,), one=True)["status"] == "approved": announce(oid)
            flash("Saved and live for students.", "ok"); return redirect(url_for(back, st="approved" if role == "admin" else "mine"))
        if act in ("approve", "reject", "verify", "delete", "clear_reports"):
            o = q("select * from opportunities where id=?", (f.get("oid", type=int),), one=True)
            if not o or not can_manage(o) or (act in ("verify", "clear_reports") and role != "admin" and o["created_role"] != "faculty"): abort(404)
            if act == "approve":
                q("update opportunities set status='approved', last_verified=current_date, updated=localtimestamp where id=?", (o["id"],))
                if f.get("notify"): announce(o["id"])
                if o["created_role"] == "student": H.nt.notify("Your suggestion was published", o["title"], kind="opportunity", user_id=o["created_by"], link="/opportunities/%d" % o["id"], dedupe_key="oppok:%d" % o["id"])
            elif act == "reject": q("update opportunities set status='rejected', updated=localtimestamp where id=?", (o["id"],))
            elif act == "verify": q("update opportunities set last_verified=current_date, reports=0 where id=?", (o["id"],)); q("delete from opportunity_reports where opportunity_id=?", (o["id"],))
            elif act == "clear_reports": q("update opportunities set reports=0 where id=?", (o["id"],)); q("delete from opportunity_reports where opportunity_id=?", (o["id"],))
            elif act == "delete": q("delete from opportunities where id=?", (o["id"],)); q("delete from bookmarks where kind='opp' and ref_id=?", (o["id"],))
            H.audit("opportunity_" + act, "opportunity #%d" % o["id"], o["title"][:100], **({"actor": "admin", "role": "admin"} if role == "admin" else {}))
            flash({"approve": "Published.", "reject": "Rejected.", "verify": "Marked as checked today.", "delete": "Deleted.", "clear_reports": "Reports cleared."}[act], "ok")
            return redirect(url_for(back, st=f.get("st") or None))
        if act == "questions":
            cat = f.get("category")
            if cat not in QCATS: flash("Choose a section.", "err"); return redirect(url_for(back, st="questions"))
            items, bad = parse_bank(f.get("text", "")[:200_000])
            made = add_questions(cat, items[:500], "admin" if role == "admin" else "faculty #%s" % by)
            flash("%d questions added." % made + (" %d were already in the bank." % (len(items) - made) if len(items) > made else "") + (" %d parts were not in the right format." % bad if bad else ""), "ok" if made else "err")
            return redirect(url_for(back, st="questions"))
        if act == "q_toggle" and role == "admin":
            q("update question_bank set active = not active where category=? and lower(q)=lower(?)", (f.get("category"), f.get("q"))); return redirect(url_for(back, st="questions"))
        if act == "resource":
            url = safe_url(f.get("url")); title = clean(f.get("title"), 140)
            if f.get("area") not in AREAS or not url or len(title) < 3: flash("Give the section, a title and a full link.", "err")
            else: q("insert into resources(area, title, url, description, created_by) values(?,?,?,?,?)", (f.get("area"), title, url, clean(f.get("description"), 300), "admin" if role == "admin" else "faculty #%s" % by)); flash("Link added.", "ok")
            return redirect(url_for(back, st="resources"))
        if act == "resource_delete":
            r = q("select * from resources where id=?", (f.get("rid", type=int),), one=True)
            if r and (role == "admin" or r["created_by"] == "faculty #%s" % by): q("delete from resources where id=?", (r["id"],)); flash("Link removed.", "ok")
            return redirect(url_for(back, st="resources"))
        abort(400)

    def admin_opps():
        if not H.is_admin(): abort(404)
        return manage_post("admin") if request.method == "POST" else manage_page("admin")
    rule("/admin/opportunities", "admin_opps", admin_opps, ["GET", "POST"])

    @fo
    def faculty_opps():
        return manage_post("faculty") if request.method == "POST" else manage_page("faculty")
    rule("/faculty/opportunities", "faculty_opps", faculty_opps, ["GET", "POST"])
