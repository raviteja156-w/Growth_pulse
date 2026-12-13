"""Faculty module (Part 5): study materials with versions, AI drafts (summary / MCQs / important questions), assignments + submissions + marks,
upcoming exams, internal marks, a doubts inbox (with 24-hour files), class insights and a question-paper generator. Plus the student study centre.

Rules kept here:
* A faculty member only ever sees and changes their OWN classes; a student only sees their OWN class, and only PUBLISHED material.
* Nothing AI-made reaches students until the faculty member approves it; question papers are never shown to students.
* Uploading a new version never overwrites the old file; materials are deleted only when their owner deletes them.
* Mark changes are written to the audit log."""
import json, os, re, datetime as dt
from flask import request, redirect, url_for, flash, render_template, abort, Response, session

import file_vault as fv
import storage_manager as sm

H = None      # helpers from app.py (q, me, decorators, notify, audit, AI ...)

SCHEMA = [
    """create table if not exists materials(id bigserial primary key, class_id integer references classes(id) on delete set null, faculty_id integer not null,
       subject_id integer references subjects(id) on delete set null, subject_name text default '', unit_no integer, title text not null, description text default '',
       kind text default 'notes', status text default 'draft', version integer default 0, downloads integer default 0,
       created timestamp default current_timestamp, updated timestamp default current_timestamp)""",
    "create index if not exists i_mat_class on materials(class_id, status)",
    """create table if not exists material_versions(id bigserial primary key, material_id bigint not null references materials(id) on delete cascade,
       version integer not null, file_id bigint not null references files(id), filename text not null, size integer default 0, note text default '',
       created timestamp default current_timestamp, unique(material_id, version))""",
    """create table if not exists ai_drafts(id bigserial primary key, material_id bigint not null references materials(id) on delete cascade, kind text not null,
       content text not null, status text default 'draft', material_version integer default 0, created_by integer,
       created timestamp default current_timestamp, updated timestamp default current_timestamp)""",
    """create table if not exists assignments(id bigserial primary key, class_id integer not null references classes(id) on delete cascade, faculty_id integer not null,
       title text not null, instructions text default '', subject_name text default '', due timestamp not null, max_marks integer default 10,
       allow_late boolean default false, file_id bigint references files(id), status text default 'open', created timestamp default current_timestamp)""",
    "create index if not exists i_asg_class on assignments(class_id, due)",
    """create table if not exists submissions(id bigserial primary key, assignment_id bigint not null references assignments(id) on delete cascade,
       user_id integer not null references users(id) on delete cascade, file_id bigint references files(id), filename text default '', text text default '',
       submitted timestamp default current_timestamp, late boolean default false, marks numeric(6,2), feedback text default '', graded_at timestamp,
       unique(assignment_id, user_id))""",
    """create table if not exists class_exams(id bigserial primary key, class_id integer not null references classes(id) on delete cascade, title text not null,
       subject_name text default '', on_date date not null, note text default '', created_by integer, created timestamp default current_timestamp)""",
    """create table if not exists attendance_sessions(id bigserial primary key, class_id integer not null references classes(id) on delete cascade, day date not null,
       subject_name text not null default '', created_by integer, created timestamp default current_timestamp, unique(class_id, day, subject_name))""",
    """create table if not exists attendance(session_id bigint not null references attendance_sessions(id) on delete cascade,
       user_id integer not null references users(id) on delete cascade, present boolean not null, primary key(session_id, user_id))""",
    """create table if not exists internal_marks(id bigserial primary key, class_id integer not null references classes(id) on delete cascade,
       subject_name text not null, exam_name text not null, max_marks numeric(6,2) not null, user_id integer not null references users(id) on delete cascade,
       marks numeric(6,2), updated_by integer, updated timestamp default current_timestamp, unique(class_id, subject_name, exam_name, user_id))""",
    """create table if not exists class_doubts(id bigserial primary key, class_id integer not null references classes(id) on delete cascade,
       user_id integer not null references users(id) on delete cascade, subject_name text default '', question text not null, answer text default '',
       status text default 'open', created timestamp default current_timestamp, answered_at timestamp)""",
    """create table if not exists question_papers(id bigserial primary key, faculty_id integer not null, class_id integer references classes(id) on delete set null,
       subject_name text not null, title text not null, total_marks integer default 0, duration text default '', content text not null,
       status text default 'draft', created timestamp default current_timestamp, updated timestamp default current_timestamp)""",
    # doubts with files: how many were attached (the files themselves are 24-hour files in temp_files) and the extra statuses
    "alter table class_doubts add column if not exists n_files integer default 0",
    "alter table class_doubts add column if not exists n_afiles integer default 0",
    "alter table class_doubts add column if not exists review_at timestamp",
    "alter table class_doubts add column if not exists closed_at timestamp",
]
DSTAT = {"open": "Submitted", "review": "Under Review", "answered": "Answered", "closed": "Closed"}
DOUBT_FILES = 3
KINDS = {"notes": "Notes", "slides": "Slides", "lab": "Lab manual", "syllabus": "Syllabus", "question_paper": "Old question paper", "other": "Other"}
DRAFTS = {"summary": "Summary", "mcq": "MCQs", "questions": "Important questions"}
# The college holds only instant tests. Internal exams, internal marks and exam papers are switched off for teachers: nothing new can be made, every old record stays in the database.
# EXAM_FEATURES=1 on the server brings the old screens back.
EXAMS = os.getenv("EXAM_FEATURES", "0") == "1"
TABS = ("materials", "assignments") + (("exams", "marks") if EXAMS else ()) + ("insights",)
FSTAT = {"open": "New", "review": "Waiting for answer", "answered": "Answered", "closed": "Closed"}      # the teacher's words for DSTAT

import doc_viewer
def q(*a, **k): return H.q(*a, **k)
def clean(s, n): return re.sub(r"[ \t]+", " ", (s or "").replace("\r", "")).strip()[:n]

# ---------------- ownership ----------------
def own_class(cid):
    c = q("select * from classes where id=? and faculty_id=?", (cid, H.me()["id"]), one=True)
    if not c: abort(404)
    return c
def own_material(mid):
    m = q("select * from materials where id=? and faculty_id=?", (mid, H.me()["id"]), one=True)
    if not m: abort(404)
    return m
def own_assignment(aid):
    a = q("select * from assignments where id=? and faculty_id=?", (aid, H.me()["id"]), one=True)
    if not a: abort(404)
    return a
def students_of(cid):
    return q("select id, name, email from users where role='student' and class_id=? order by name", (cid,))
def subject_names(c):
    names = [s["name"] for s in H.ac.class_subjects(c)] or H.subjects_of(c)
    return list(dict.fromkeys(names))
def faculty_tag(): return "faculty #%s" % H.me()["id"]

def ai_left():
    n = q("""select (select count(*) from ai_drafts where created_by=? and created >= current_date)
              + (select count(*) from question_papers where faculty_id=? and created >= current_date)
              + (select count(*) from faculty_ai_log where faculty_id=? and created >= current_date) as n""", (H.me()["id"],) * 3, one=True)["n"]
    return max(0, H.FACULTY_AI_PER_DAY - n)

# ---------------- AI drafts (text formats faculty can edit easily) ----------------
def parse_mcq(text):
    out = []
    for blk in re.split(r"\n\s*\n", (text or "").strip()):
        qm = re.search(r"^Q[:.]\s*(.+)", blk, re.M); ans = re.search(r"^Answer[:.]\s*([A-D])", blk, re.M | re.I)
        opts = re.findall(r"^([A-D])[).]\s*(.+)", blk, re.M)
        if qm and ans and len(opts) == 4:
            why = re.search(r"^Why[:.]\s*(.+)", blk, re.M)
            out.append(dict(q=qm.group(1).strip(), options=[o[1].strip() for o in opts], answer="ABCD".index(ans.group(1).upper()), why=why.group(1).strip() if why else ""))
    return out
def parse_questions(text):
    out = []
    for line in (text or "").splitlines():
        m = re.match(r"\s*\[(\d+)\]\s*(.+)", line)
        if m: out.append(dict(marks=int(m.group(1)), q=m.group(2).strip()))
        elif line.strip(): out.append(dict(marks=None, q=line.strip()))
    return out

def make_draft(kind, m, text):
    head = f"Material: '{m['title']}' (subject: {m['subject_name'] or 'not given'}).\nUse ONLY this material. Never add facts that are not in it.\nMATERIAL:\n{text[:24000]}\n\n"
    if kind == "summary":
        return H.ai(head + "Write a clear study summary for degree college students: the key ideas, definitions and formulas in short points, "
                    "grouped under small headings. 25 to 45 lines. Plain text only.", 3500, task="summary")
    if kind == "mcq":
        return H.ai(head + "Write 10 multiple-choice questions that test understanding of this material. Exactly this format, one blank line between questions:\n"
                    "Q: question\nA) option\nB) option\nC) option\nD) option\nAnswer: B\nWhy: one short line\n\nOnly one option may be correct. Plain text only.", 3500, task="general")
    return H.ai(head + "Write the 12 most important practice questions from this material: a mix of short (2 marks), medium (5 marks) and long (10 marks) questions. "
                "One per line, exactly like: [5] question text\nPlain text only.", 2500, task="general")

# =============== routes ===============
def register(app, helpers):
    global H; H = helpers
    fo, paid_or_student = H.faculty_only, H.student_only
    def rule(path, ep, fn, methods=("GET",)): app.add_url_rule(path, ep, fn, methods=list(methods))

    # ---------- faculty: class workspace ----------
    @fo
    def faculty_work(cid):
        c = own_class(cid); tab = request.args.get("tab", "materials")
        if tab == "doubts": return redirect(url_for("faculty_doubts", cid=cid))      # one page for all doubts
        if tab not in TABS: tab = "materials"
        studs = students_of(cid); subs = subject_names(c); ctx = dict(c=c, tab=tab, studs=studs, subs=subs, kinds=KINDS, accept=sm.ACCEPT, max_mb=sm.max_mb(), exams_on=EXAMS,
                                                                               mine=q("select id, course from classes where faculty_id=? order by id", (H.me()["id"],)))
        if tab == "materials":
            ctx["mats"] = q("""select m.*, (select count(*) from ai_drafts d where d.material_id=m.id and d.status='approved') as n_ai
                               from materials m where m.class_id=? and m.status<>'archived' order by m.subject_name, m.unit_no nulls last, m.id desc""", (cid,))
            ctx["archived"] = q("select id, title, subject_name, updated from materials where class_id=? and status='archived' order by updated desc", (cid,))
            ctx["units"] = {s["name"]: [dict(no=u["no"], title=u["title"]) for u in (H.ac.subject(s["id"]) or {}).get("units", [])] for s in H.ac.class_subjects(c)}
        elif tab == "assignments":
            ctx["asgs"] = q("""select a.*, (select count(*) from submissions s where s.assignment_id=a.id) as n_sub,
                               (select count(*) from submissions s where s.assignment_id=a.id and s.marks is not null) as n_graded
                               from assignments a where a.class_id=? order by a.due desc""", (cid,))
            ctx["now"] = dt.datetime.now()
        elif tab == "exams":
            ctx["exams"] = q("select * from class_exams where class_id=? order by on_date desc limit 50", (cid,))
        elif tab == "marks":
            subj = request.args.get("subject", subs[0] if subs else ""); exam = request.args.get("exam", "")
            ctx["exams_done"] = q("""select subject_name, exam_name, max(max_marks) as max_marks, count(marks) as n, round(avg(marks),1) as avg
                                     from internal_marks where class_id=? group by subject_name, exam_name order by subject_name, exam_name""", (cid,))
            ctx.update(subject=subj, exam=exam, cur={r["user_id"]: r for r in q("select * from internal_marks where class_id=? and subject_name=? and exam_name=?", (cid, subj, exam))} if exam else {})
        else:
            ctx["ins"] = insights(cid, len(studs)); ctx["show_names"] = request.args.get("names") == "1"
        return render_template("faculty_work.html", **ctx)
    rule("/faculty/class/<int:cid>/work", "faculty_work", faculty_work)

    # ---------- materials ----------
    @fo
    def faculty_material_new(cid):
        c = own_class(cid); f = request.form
        title = clean(f.get("title"), 140)
        if len(title) < 3: flash("Type a title.", "err"); return redirect(url_for("faculty_work", cid=cid))
        row, err = sm.put(request.files.get("file"), H.me()["id"])
        if err: flash(err, "err"); return redirect(url_for("faculty_work", cid=cid))
        subj = clean(f.get("subject_name"), 100); s = next((x for x in H.ac.class_subjects(c) if x["name"] == subj), None)
        mid = q("""insert into materials(class_id, faculty_id, subject_id, subject_name, unit_no, title, description, kind, status, version)
                   values(?,?,?,?,?,?,?,?,?,1) returning id""", (cid, H.me()["id"], s["id"] if s else None, subj, f.get("unit_no", type=int), title,
                   clean(f.get("description"), 1000), f.get("kind") if f.get("kind") in KINDS else "notes", "published" if f.get("publish") else "draft"), one=True)["id"]
        q("insert into material_versions(material_id, version, file_id, filename, size) values(?,1,?,?,?)", (mid, row["id"], sm.safe_name(request.files["file"].filename), row["size"]))
        if f.get("publish"): announce_material(c, mid, title, 1)
        flash("Uploaded. Your students can see it now." if f.get("publish") else 'Uploaded. Only you can see it. Press "Show to students" when it is ready.', "ok")
        return redirect(url_for("faculty_material", mid=mid))
    rule("/faculty/class/<int:cid>/materials", "faculty_material_new", faculty_material_new, ["POST"])

    def announce_material(c, mid, title, ver):
        H.nt.notify(("Updated material: " if ver > 1 else "New study material: ") + title, "Your teacher shared it in the study centre.", kind="class",
                    audience="class", class_id=c["id"], link="/study/material/%d" % mid, dedupe_key="mat:%d:%d" % (mid, ver), days=30, created_by=faculty_tag())

    @fo
    def faculty_material(mid):
        m = own_material(mid)
        if request.method == "POST":
            f = request.form
            if request.files.get("file") and request.files["file"].filename:      # new version: the old file is kept
                row, err = sm.put(request.files["file"], H.me()["id"])
                if err: flash(err, "err"); return redirect(url_for("faculty_material", mid=mid))
                last = q("select file_id from material_versions where material_id=? order by version desc limit 1", (mid,), one=True)
                if last and last["file_id"] == row["id"]: flash("That is the same file as the current version, so nothing changed.", "ok"); return redirect(url_for("faculty_material", mid=mid))
                v = m["version"] + 1
                q("insert into material_versions(material_id, version, file_id, filename, size, note) values(?,?,?,?,?,?)", (mid, v, row["id"], sm.safe_name(request.files["file"].filename), row["size"], clean(f.get("note"), 300)))
                q("update materials set version=?, updated=localtimestamp where id=?", (v, mid))
                n = q("update ai_drafts set status='outdated', updated=localtimestamp where material_id=? and status<>'outdated' returning id", (mid,))
                if m["status"] == "published" and m["class_id"]: announce_material(dict(id=m["class_id"]), mid, m["title"], v)
                flash("New file uploaded. The old file is kept." + (" AI drafts made from the old file are marked: make them again." if n else ""), "ok")
            else:
                q("update materials set title=?, description=?, kind=?, unit_no=?, updated=localtimestamp where id=?",
                  (clean(f.get("title"), 140) or m["title"], clean(f.get("description"), 1000), f.get("kind") if f.get("kind") in KINDS else m["kind"], f.get("unit_no", type=int), mid))
                flash("Saved.", "ok")
            return redirect(url_for("faculty_material", mid=mid))
        vers = q("select * from material_versions where material_id=? order by version desc", (mid,))
        drafts = q("select * from ai_drafts where material_id=? order by kind, id desc", (mid,))
        return render_template("faculty_material.html", m=m, vers=vers, drafts=drafts, kinds=KINDS, dkinds=DRAFTS, accept=sm.ACCEPT, max_mb=sm.max_mb(), left=ai_left(),
                               c=q("select * from classes where id=?", (m["class_id"],), one=True))
    rule("/faculty/material/<int:mid>", "faculty_material", faculty_material, ["GET", "POST"])

    @fo
    def faculty_material_status(mid):
        m = own_material(mid); st = request.form.get("status")
        if st not in ("draft", "published", "archived"): abort(400)
        q("update materials set status=?, updated=localtimestamp where id=?", (st, mid))
        if st == "published" and m["class_id"]: announce_material(dict(id=m["class_id"]), mid, m["title"], m["version"])
        flash({"draft": "Hidden: students no longer see it.", "published": "Your students can see it now.", "archived": "Put away: hidden from students, kept for you."}[st], "ok")
        return redirect(request.form.get("back") or url_for("faculty_material", mid=mid))
    rule("/faculty/material/<int:mid>/status", "faculty_material_status", faculty_material_status, ["POST"])

    @fo
    def faculty_material_delete(mid):
        m = own_material(mid)
        if request.form.get("confirm") != m["title"]:
            flash("To delete, type the exact title. Put it away instead if you may need it later.", "err"); return redirect(url_for("faculty_material", mid=mid))
        q("delete from materials where id=?", (mid,)); H.audit("material_deleted", "material #%d" % mid, m["title"])
        flash("File deleted.", "ok"); return redirect(url_for("faculty_work", cid=m["class_id"]) if m["class_id"] else url_for("faculty_home"))
    rule("/faculty/material/<int:mid>/delete", "faculty_material_delete", faculty_material_delete, ["POST"])

    @fo
    def faculty_material_ai(mid, kind):
        m = own_material(mid)
        if kind not in DRAFTS: abort(404)
        if ai_left() <= 0: flash("You have used today's AI drafts. Try again tomorrow.", "err"); return redirect(url_for("faculty_material", mid=mid))
        v = q("select file_id from material_versions where material_id=? order by version desc limit 1", (mid,), one=True)
        text = sm.text_of(v["file_id"]) if v else ""
        if len(text.strip()) < 200: flash("No readable text was found in this file (scanned images and spreadsheets can't be read). Upload a PDF, Word or PowerPoint file with text.", "err"); return redirect(url_for("faculty_material", mid=mid))
        try: out = (make_draft(kind, m, text) or "").strip()
        except Exception as e: print("faculty ai", str(e)[:200]); out = ""
        if kind == "mcq" and not parse_mcq(out): out = ""
        if len(out) < 40: flash("The AI service is busy right now. Please try again in a few minutes.", "err"); return redirect(url_for("faculty_material", mid=mid))
        q("insert into ai_drafts(material_id, kind, content, material_version, created_by) values(?,?,?,?,?)", (mid, kind, out[:30000], m["version"], H.me()["id"]))
        flash("Draft ready. Check and edit it, then approve it to show it to students.", "ok"); return redirect(url_for("faculty_material", mid=mid) + "#drafts")
    rule("/faculty/material/<int:mid>/ai/<kind>", "faculty_material_ai", faculty_material_ai, ["POST"])

    @fo
    def faculty_draft(did):
        d = q("select d.*, m.faculty_id, m.version from ai_drafts d join materials m on m.id=d.material_id where d.id=?", (did,), one=True)
        if not d or d["faculty_id"] != H.me()["id"]: abort(404)
        act = request.form.get("act")
        if act == "delete": q("delete from ai_drafts where id=?", (did,)); flash("Draft deleted.", "ok")
        else:
            text = (request.form.get("content") or d["content"]).strip()[:30000]
            if d["kind"] == "mcq" and act == "approve" and not parse_mcq(text):
                flash("The questions are not in the right format (Q:, A) to D), Answer:), so they can't be approved yet.", "err")
            elif act == "approve" and d["material_version"] != d["version"]:
                flash("This draft was made from an old file. Make a new one first.", "err")
            else:
                st = {"approve": "approved", "unapprove": "draft"}.get(act, d["status"] if d["status"] != "outdated" else "outdated")
                q("update ai_drafts set content=?, status=?, updated=localtimestamp where id=?", (text, st, did))
                flash({"approved": "Approved. Students can see it now.", "draft": "Saved as a draft."}.get(st, "Saved."), "ok")
        return redirect(url_for("faculty_material", mid=d["material_id"]) + "#drafts")
    rule("/faculty/draft/<int:did>", "faculty_draft", faculty_draft, ["POST"])

    # ---------- files (always through the app, never a public link) ----------
    def send(fid, name, inline=False):
        got = sm.read(fid)
        if not got: flash("The file could not be loaded right now. Please try again.", "err"); return redirect(request.referrer or url_for("home"))
        data, mime, ext = got
        if not name.lower().endswith("." + ext): name += "." + ext
        disp = "inline" if inline and ext in ("pdf", "png", "jpg") else "attachment"
        r = Response(data, mimetype=mime.split(";")[0]); r.headers["Content-Disposition"] = '%s; filename="%s"' % (disp, name.replace('"', ""))
        r.headers["Cache-Control"] = "private, no-store"; return r

    def file_material(vid):
        u = H.me()
        if not u: return redirect(url_for("login"))
        v = q("select v.*, m.faculty_id, m.class_id, m.status, m.version as cur, m.id as mid from material_versions v join materials m on m.id=v.material_id where v.id=?", (vid,), one=True)
        if not v: abort(404)
        if v["faculty_id"] != u["id"]:      # students: only the current version of published material of their own class
            if H.is_faculty(u) or v["status"] != "published" or v["class_id"] != u.get("class_id") or v["version"] != v["cur"]: abort(404)
            q("update materials set downloads=downloads+1 where id=?", (v["mid"],))
        return send(v["file_id"], v["filename"], inline=request.args.get("view") == "1")
    rule("/file/m/<int:vid>", "file_material", file_material)

    def file_submission(sid):
        u = H.me()
        if not u: return redirect(url_for("login"))
        s = q("select s.*, a.faculty_id from submissions s join assignments a on a.id=s.assignment_id where s.id=?", (sid,), one=True)
        if not s or not s["file_id"] or u["id"] not in (s["user_id"], s["faculty_id"]): abort(404)
        return send(s["file_id"], s["filename"] or "submission", inline=request.args.get("view") == "1")
    rule("/file/s/<int:sid>", "file_submission", file_submission)

    def file_assignment(aid):
        u = H.me()
        if not u: return redirect(url_for("login"))
        a = q("select * from assignments where id=?", (aid,), one=True)
        if not a or not a["file_id"] or not (a["faculty_id"] == u["id"] or (not H.is_faculty(u) and a["class_id"] == u.get("class_id"))): abort(404)
        return send(a["file_id"], "assignment-" + re.sub(r"\W+", "-", a["title"])[:40], inline=request.args.get("view") == "1")
    rule("/file/a/<int:aid>", "file_assignment", file_assignment)

    # ---------- assignments ----------
    def parse_due(s):
        try: return dt.datetime.strptime((s or "").strip(), "%Y-%m-%dT%H:%M")
        except ValueError: return None

    @fo
    def faculty_assignment_new(cid):
        c = own_class(cid); f = request.form; due = parse_due(f.get("due")); title = clean(f.get("title"), 140)
        if len(title) < 3 or not due: flash("Type a title and the last date and time.", "err"); return redirect(url_for("faculty_work", cid=cid, tab="assignments"))
        if due < dt.datetime.now(): flash("The last date is already over.", "err"); return redirect(url_for("faculty_work", cid=cid, tab="assignments"))
        fid = None
        if request.files.get("file") and request.files["file"].filename:
            row, err = sm.put(request.files["file"], H.me()["id"])
            if err: flash(err, "err"); return redirect(url_for("faculty_work", cid=cid, tab="assignments"))
            fid = row["id"]
        aid = q("""insert into assignments(class_id, faculty_id, title, instructions, subject_name, due, max_marks, allow_late, file_id) values(?,?,?,?,?,?,?,?,?) returning id""",
                (cid, H.me()["id"], title, clean(f.get("instructions"), 4000), clean(f.get("subject_name"), 100), due, max(1, min(f.get("max_marks", type=int) or 10, 1000)),
                 bool(f.get("allow_late")), fid), one=True)["id"]
        H.nt.notify("New assignment: " + title, "Due " + due.strftime("%d %b, %I:%M %p"), kind="class", audience="class", class_id=cid, link="/study/assignment/%d" % aid,
                    dedupe_key="asg:%d" % aid, days=max(3, (due - dt.datetime.now()).days + 2), created_by=faculty_tag())
        flash("Homework sent. Students got a notification.", "ok"); return redirect(url_for("faculty_assignment", aid=aid))
    rule("/faculty/class/<int:cid>/assignments", "faculty_assignment_new", faculty_assignment_new, ["POST"])

    @fo
    def faculty_assignment(aid):
        a = own_assignment(aid)
        if request.method == "POST":
            f = request.form
            if f.get("act") == "close": q("update assignments set status='closed' where id=?", (aid,)); flash("Closed. Students can't send answers any more.", "ok")
            elif f.get("act") == "open": q("update assignments set status='open' where id=?", (aid,)); flash("Open again. Students can send answers.", "ok")
            elif f.get("act") == "delete":
                if f.get("confirm") != a["title"]: flash("To delete, type the exact title of the homework.", "err")
                else:
                    q("delete from assignments where id=?", (aid,)); H.audit("assignment_deleted", "assignment #%d" % aid, a["title"])
                    flash("Homework and its answers deleted.", "ok"); return redirect(url_for("faculty_work", cid=a["class_id"], tab="assignments"))
            else:
                due = parse_due(f.get("due")) or a["due"]
                q("update assignments set title=?, instructions=?, due=?, max_marks=?, allow_late=? where id=?", (clean(f.get("title"), 140) or a["title"],
                  clean(f.get("instructions"), 4000), due, max(1, min(f.get("max_marks", type=int) or a["max_marks"], 1000)), bool(f.get("allow_late")), aid))
                flash("Saved.", "ok")
            return redirect(url_for("faculty_assignment", aid=aid))
        studs = students_of(a["class_id"]); subs = {s["user_id"]: s for s in q("select * from submissions where assignment_id=?", (aid,))}
        return render_template("faculty_assignment.html", a=a, rows=[dict(s, sub=subs.get(s["id"])) for s in studs], n_sub=len(subs))
    rule("/faculty/assignment/<int:aid>", "faculty_assignment", faculty_assignment, ["GET", "POST"])

    @fo
    def faculty_grade(sid):
        s = q("select s.*, a.faculty_id, a.max_marks, a.title, a.id as aid from submissions s join assignments a on a.id=s.assignment_id where s.id=?", (sid,), one=True)
        if not s or s["faculty_id"] != H.me()["id"]: abort(404)
        lst = request.form.get("back") == "list"; bad = redirect(url_for("faculty_submissions") if lst else url_for("faculty_assignment", aid=s["aid"]))
        try: mk = float(request.form.get("marks", ""))
        except ValueError: flash("Enter the marks as a number.", "err"); return bad
        if not 0 <= mk <= s["max_marks"]: flash("Marks must be between 0 and %d." % s["max_marks"], "err"); return bad
        q("update submissions set marks=?, feedback=?, graded_at=localtimestamp where id=?", (mk, clean(request.form.get("feedback"), 2000), sid))
        H.audit("assignment_graded", "submission #%d" % sid, "%s -> %g/%d (was %s)" % (s["title"][:60], mk, s["max_marks"], s["marks"] if s["marks"] is not None else "not graded"))
        H.nt.notify("Marks given: " + s["title"], "You got %g out of %d." % (mk, s["max_marks"]), kind="class", user_id=s["user_id"], link="/study/assignment/%d" % s["aid"],
                    dedupe_key="grade:%d:%g" % (sid, mk), days=30)
        flash("Marks saved and the student was told.", "ok"); return redirect(url_for("faculty_submissions") if lst else url_for("faculty_assignment", aid=s["aid"]) + "#s%d" % sid)
    rule("/faculty/submission/<int:sid>/grade", "faculty_grade", faculty_grade, ["POST"])

    @fo
    def faculty_submissions():
        """Every homework answer of the teacher's classes in one list: first the ones without marks."""
        st = "done" if request.args.get("st") == "done" else "todo"; u = H.me()["id"]
        rows = q("""select s.*, a.title, a.max_marks, a.subject_name, a.id as aid, c.course, u.name, f.ext from submissions s join assignments a on a.id=s.assignment_id join classes c on c.id=a.class_id
                    join users u on u.id=s.user_id left join files f on f.id=s.file_id where c.faculty_id=? and (s.marks is null)=? order by """ + ("s.submitted" if st == "todo" else "s.graded_at desc nulls last") + " limit 60", (u, st == "todo"))
        n = q("select count(*) filter (where s.marks is null) todo, count(s.marks) done from submissions s join assignments a on a.id=s.assignment_id join classes c on c.id=a.class_id where c.faculty_id=?", (u,), one=True)
        return render_template("faculty_submissions.html", rows=rows, n=n, st=st, cls=q("select id, course from classes where faculty_id=? order by id", (u,)))
    rule("/faculty/submissions", "faculty_submissions", faculty_submissions)

    def exams_off():
        flash("This college uses only instant tests. Make an instant test instead.", "err"); return redirect(url_for("faculty_tests"))

    # ---------- exams (switched off unless EXAM_FEATURES=1) ----------
    @fo
    def faculty_exam_new(cid):
        own_class(cid); f = request.form
        if not EXAMS: return exams_off()
        try: day = dt.date.fromisoformat(f.get("on_date", ""))
        except ValueError: day = None
        title = clean(f.get("title"), 120)
        if not day or len(title) < 3: flash("Give the exam a name and a date.", "err")
        else:
            eid = q("insert into class_exams(class_id, title, subject_name, on_date, note, created_by) values(?,?,?,?,?,?) returning id",
                    (cid, title, clean(f.get("subject_name"), 100), day, clean(f.get("note"), 300), H.me()["id"]), one=True)["id"]
            H.nt.notify("Exam on %s: %s" % (day.strftime("%d %b"), title), clean(f.get("note"), 300), kind="class", audience="class", class_id=cid, link="/study",
                        dedupe_key="exam:%d" % eid, days=max(2, (day - dt.date.today()).days + 1), created_by=faculty_tag())
            flash("Exam added. Students see it on their home page.", "ok")
        return redirect(url_for("faculty_work", cid=cid, tab="exams"))
    rule("/faculty/class/<int:cid>/exams", "faculty_exam_new", faculty_exam_new, ["POST"])

    @fo
    def faculty_exam_delete(eid):
        e = q("select e.* from class_exams e join classes c on c.id=e.class_id where e.id=? and c.faculty_id=?", (eid, H.me()["id"]), one=True)
        if not e: abort(404)
        q("delete from class_exams where id=?", (eid,)); flash("Exam removed.", "ok")
        return redirect(url_for("faculty_work", cid=e["class_id"], tab="exams"))
    rule("/faculty/exam/<int:eid>/delete", "faculty_exam_delete", faculty_exam_delete, ["POST"])

    # ---------- internal marks ----------
    @fo
    def faculty_marks(cid):
        own_class(cid)
        if not EXAMS: return exams_off()
        f = request.form; subj = clean(f.get("subject"), 100); exam = clean(f.get("exam"), 60)
        try: mx = float(f.get("max_marks", ""))
        except ValueError: mx = 0
        if not subj or not exam or not 0 < mx <= 1000: flash("Fill in the subject, the exam name and the maximum marks.", "err"); return redirect(url_for("faculty_work", cid=cid, tab="marks"))
        old = {r["user_id"]: r["marks"] for r in q("select user_id, marks from internal_marks where class_id=? and subject_name=? and exam_name=?", (cid, subj, exam))}
        changes = []; bad = 0
        for s in students_of(cid):
            v = (f.get("m_%d" % s["id"]) or "").strip()
            if v == "": mk = None
            else:
                try: mk = float(v)
                except ValueError: bad += 1; continue
                if not 0 <= mk <= mx: bad += 1; continue
            q("""insert into internal_marks(class_id, subject_name, exam_name, max_marks, user_id, marks, updated_by) values(?,?,?,?,?,?,?)
                 on conflict(class_id, subject_name, exam_name, user_id) do update set marks=excluded.marks, max_marks=excluded.max_marks, updated_by=excluded.updated_by, updated=localtimestamp""",
              (cid, subj, exam, mx, s["id"], mk, H.me()["id"]))
            o = old.get(s["id"])
            if s["id"] in old and (float(o) if o is not None else None) != mk: changes.append("%s: %s -> %s" % (s["name"][:30], o, mk))
        H.audit("internal_marks_saved", "class #%d" % cid, ("%s / %s (max %g). " % (subj, exam, mx)) + ("Changed: " + "; ".join(changes) if changes else "First entry")[:1500])
        flash("Marks saved." + (" %d value(s) were not numbers between 0 and %g and were skipped." % (bad, mx) if bad else ""), "err" if bad else "ok")
        return redirect(url_for("faculty_work", cid=cid, tab="marks", subject=subj, exam=exam))
    rule("/faculty/class/<int:cid>/marks", "faculty_marks", faculty_marks, ["POST"])

    # ---------- doubts inbox ----------
    def own_doubt(did):
        d = q("""select d.*, c.course, c.faculty_id, u.name, u.email, u.phone, u.id_number, u.dept_name, u.id_status from class_doubts d join classes c on c.id=d.class_id
                 join users u on u.id=d.user_id where d.id=? and c.faculty_id=?""", (did, H.me()["id"]), one=True)
        if not d: abort(404)
        return d

    def keep_files(kind, ref, owner):
        """Save up to DOUBT_FILES checked uploads for 24 hours. Returns (how many were saved, error text)."""
        n, errs = 0, []
        fs = [x for x in request.files.getlist("files") if x and x.filename]
        if len(fs) > DOUBT_FILES: errs.append("Only the first %d files were kept." % DOUBT_FILES)
        for x in fs[:DOUBT_FILES]:
            up, err = fv.check(x, "doc")
            if not err: _, err = fv.temp_put(up, kind, owner, ref)
            if err: errs.append("%s: %s" % (sm.safe_name(x.filename), err))
            else: n += 1
        return n, " ".join(errs)

    @fo
    def faculty_doubts():
        """All doubts of the teacher's classes: waiting, answered, closed; one class or all."""
        u = H.me()["id"]; st = request.args.get("st", "wait"); st = st if st in ("wait", "answered", "closed", "all") else "wait"; cid = request.args.get("cid", type=int)
        cls = q("select id, course from classes where faculty_id=? order by id", (u,))
        if cid and cid not in [c["id"] for c in cls]: abort(404)
        want = dict(wait=["open", "review"], answered=["answered"], closed=["closed"]).get(st, list(DSTAT)); cids = [cid] if cid else [c["id"] for c in cls]
        rows = q("""select d.*, u.name, c.course from class_doubts d join classes c on c.id=d.class_id join users u on u.id=d.user_id where d.class_id = any(?) and d.status = any(?)
                    order by (d.status in ('open','review')) desc, d.created desc limit 100""", (cids, want))
        n = q("select count(*) filter (where status in ('open','review')) wait, count(*) filter (where status='answered') answered, count(*) filter (where status='closed') closed, count(*) total from class_doubts where class_id = any(?)", (cids,), one=True)
        return render_template("faculty_doubts.html", rows=rows, n=n, st=st, cid=cid, cls=cls, dstat=FSTAT, qfiles=fv.temp_for("doubt", [d["id"] for d in rows]))
    rule("/faculty/doubts", "faculty_doubts", faculty_doubts)

    @fo
    def faculty_doubt(did):
        """One doubt with the student's files, identity and contact details. Only the teacher of that student's class can open it, and it is recorded."""
        d = own_doubt(did)
        if d["status"] == "open": q("update class_doubts set status='review', review_at=localtimestamp where id=? and status='open'", (did,)); d["status"] = "review"
        H.audit("doubt_contact_viewed", "user #%d" % d["user_id"], "doubt #%d: name, ID number and contact details" % did)
        return render_template("faculty_doubt.html", d=d, dstat=FSTAT, doc=fv.identity(d["user_id"]), qfiles=fv.temp_for("doubt", [did]).get(did, []), afiles=fv.temp_for("doubt_ans", [did]).get(did, []),
                               accept=fv.DOC_ACCEPT, max_mb=fv.max_mb())
    rule("/faculty/doubt/<int:did>", "faculty_doubt", faculty_doubt)

    @fo
    def faculty_doubt_card(did):
        d = own_doubt(did); doc = fv.identity(d["user_id"])
        if d["status"] == "closed" or not doc or doc["status"] != "verified": abort(404)      # only a verified card, and only while the doubt is being handled
        got = fv.identity_bytes(d["user_id"])
        if not got: abort(404)
        H.audit("identity_card_viewed", "user #%d" % d["user_id"], "class teacher, doubt #%d" % did)
        return fv.respond(got, inline=True)
    rule("/faculty/doubt/<int:did>/card", "faculty_doubt_card", faculty_doubt_card)

    @fo
    def faculty_doubt_answer(did):
        d = own_doubt(did); back = url_for("faculty_doubts")
        if request.form.get("act") == "close":
            q("update class_doubts set status='closed', closed_at=localtimestamp where id=?", (did,)); flash("Doubt closed.", "ok"); return redirect(back)
        ans = clean(request.form.get("answer"), 4000); has = any(x and x.filename for x in request.files.getlist("files")); again = redirect(url_for("faculty_doubt", did=did))
        if len(ans) < 2 and not has: flash("Write an answer or attach a solution file.", "err"); return again
        n, err = keep_files("doubt_ans", did, H.me()["id"])
        if err: flash(err, "err")
        if len(ans) < 2 and not n: flash("Write an answer or attach a solution file.", "err"); return again
        try: saved = q("update class_doubts set answer=?, status='answered', answered_at=localtimestamp, n_afiles=coalesce(n_afiles,0)+? where id=? returning id", (ans or d["answer"] or "See the attached solution.", n, did), one=True)
        except Exception as e: print("doubt answer", str(e)[:200]); saved = None
        if not saved: flash("The answer could not be saved, so nothing was sent. The student's file is still here. Please try again.", "err"); return again
        # only now, with the answer safely stored, the student's attachment of THIS doubt goes. The doubt, the answer and the teacher's solution file stay.
        try: left = drop_question_files(did)
        except Exception as e: print("doubt files", str(e)[:200]); left = -1
        try:
            H.nt.notify("Your teacher answered your doubt", d["question"][:120] + (" (solution file attached: download it within 24 hours)" if n else ""), kind="class", user_id=d["user_id"], link="/study#doubts",
                        dedupe_key="dans:%d:%d:%d" % (did, len(ans), int(dt.datetime.now().timestamp()) if n else 0), days=30)
        except Exception as e: print("doubt notify", str(e)[:200])
        flash("Answer sent to the student.", "ok")
        if left is True: flash("The student's attached file was deleted from storage.", "ok")
        elif left: flash("The student's attached file could not be deleted right now. Nobody can open it any more and the app will try again by itself in a few minutes.", "err")
        return redirect(back)

    def drop_question_files(did):
        """Delete the files the student attached to this one doubt. Returns None: there were none, True: all gone, a number: how many are left.
        A file whose deletion failed is closed at once (its time is set to now); the clean-up that runs every few minutes deletes it later."""
        ids = [r["id"] for r in q("select id from temp_files where kind='doubt' and ref_id=?", (did,))]
        if not ids: return None
        fv.temp_drop("kind='doubt' and ref_id=?", (did,)); doc_viewer.forget("t", ids)
        n = len(q("update temp_files set expires=least(expires, localtimestamp) where kind='doubt' and ref_id=? returning id", (did,)))
        return n or True
    rule("/faculty/doubt/<int:did>/answer", "faculty_doubt_answer", faculty_doubt_answer, ["POST"])

    # ---------- 24-hour files: one private download address for all of them ----------
    def may_open(f, u):
        if f["owner_id"] == u["id"]: return True
        if f["kind"] in ("doubt", "doubt_ans"):      # the student who asked and the teacher of that class, nobody else
            return bool(q("select 1 from class_doubts d join classes c on c.id=d.class_id where d.id=? and (d.user_id=? or c.faculty_id=?)", (f["ref_id"], u["id"], u["id"]), one=True))
        return False

    H.may_open = may_open
    def temp_file(fid):
        u = H.me()
        if not u: return redirect(url_for("login"))
        f = fv.temp_get(fid)
        if not f or not may_open(f, u): abort(404)      # expired and forbidden look the same from outside
        got = fv.temp_bytes(fid)
        if not got: abort(404)
        return fv.respond(got, inline=request.args.get("view") == "1")
    rule("/file/<int:fid>", "temp_file", temp_file)

    # ---------- question papers (never shown to students) ----------
    @fo
    def faculty_papers():
        cls = q("select * from classes where faculty_id=? order by id", (H.me()["id"],))
        papers = q("select id, title, subject_name, status, total_marks, updated from question_papers where faculty_id=? order by updated desc limit 50", (H.me()["id"],))
        subs = {c["id"]: subject_names(c) for c in cls}
        return render_template("faculty_papers.html", cls=cls, papers=papers, subs=subs, left=ai_left(), exams_on=EXAMS)
    rule("/faculty/papers", "faculty_papers", faculty_papers)

    @fo
    def faculty_paper_new():
        f = request.form; c = own_class(f.get("class_id", type=int)); subj = clean(f.get("subject_name"), 100)
        if not EXAMS: return exams_off()
        if not subj: flash("Pick a subject.", "err"); return redirect(url_for("faculty_papers"))
        if ai_left() <= 0: flash("You have used today's AI drafts. Try again tomorrow.", "err"); return redirect(url_for("faculty_papers"))
        n2, n5, n10 = [max(0, min(f.get(k, type=int) or 0, 20)) for k in ("n2", "n5", "n10")]
        if n2 + n5 + n10 == 0: flash("Choose how many questions of each kind.", "err"); return redirect(url_for("faculty_papers"))
        s = next((x for x in H.ac.class_subjects(c) if x["name"] == subj), None)
        units = (H.ac.subject(s["id"]) or {}).get("units", []) if s else []
        syl = "\n".join("Unit %d: %s - %s" % (u["no"], u["title"], u["topics"]) for u in units) or clean(f.get("topics"), 3000)
        mats = q("select v.file_id from materials m join material_versions v on v.material_id=m.id and v.version=m.version where m.class_id=? and m.subject_name=? and m.status<>'archived' order by m.id desc limit 3", (c["id"], subj))
        mtext = "\n\n".join(sm.text_of(m_["file_id"], 8000) for m_ in mats)[:20000]
        if not syl.strip() and not mtext.strip(): flash("Add the units of this subject (or type the topics) so the paper covers the right syllabus.", "err"); return redirect(url_for("faculty_papers"))
        total = n2 * 2 + n5 * 5 + n10 * 10
        prompt = f"""You are setting a college semester question paper for '{subj}' ({c['course']}).
SYLLABUS:
{syl or '(see material)'}
{('TEACHING MATERIAL (use it for what was actually taught):' + chr(10) + mtext) if mtext else ''}
{('Teacher instructions: ' + clean(f.get('instructions'), 500)) if f.get('instructions') else ''}
Write exactly: Section A - {n2} short questions of 2 marks; Section B - {n5} questions of 5 marks; Section C - {n10} questions of 10 marks. Total {total} marks.
Spread the questions across all units, mix easy, medium and hard, and never repeat a question. Only ask about the syllabus above.
Format exactly (plain text, no markdown):
SECTION A (2 marks each)
1. question
...
SECTION B (5 marks each)
...
SECTION C (10 marks each)
..."""
        try: out = (H.ai(prompt, 4000, task="general") or "").strip()
        except Exception as e: print("paper ai", str(e)[:200]); out = ""
        if len(out) < 60: flash("The AI service is busy right now. Please try again in a few minutes.", "err"); return redirect(url_for("faculty_papers"))
        pid = q("""insert into question_papers(faculty_id, class_id, subject_name, title, total_marks, duration, content) values(?,?,?,?,?,?,?) returning id""",
                (H.me()["id"], c["id"], subj, clean(f.get("title"), 140) or ("%s - model paper" % subj), total, clean(f.get("duration"), 30) or "3 hours", out[:30000]), one=True)["id"]
        flash("Draft paper ready. Check every question and edit it before approving.", "ok"); return redirect(url_for("faculty_paper", pid=pid))
    rule("/faculty/papers/new", "faculty_paper_new", faculty_paper_new, ["POST"])

    def own_paper(pid):
        p = q("select * from question_papers where id=? and faculty_id=?", (pid, H.me()["id"]), one=True)
        if not p: abort(404)
        return p

    @fo
    def faculty_paper(pid):
        p = own_paper(pid)
        if request.method == "POST":
            f = request.form; act = f.get("act")
            if act == "delete": q("delete from question_papers where id=?", (pid,)); flash("Paper deleted.", "ok"); return redirect(url_for("faculty_papers"))
            q("update question_papers set title=?, duration=?, total_marks=?, content=?, status=?, updated=localtimestamp where id=?",
              (clean(f.get("title"), 140) or p["title"], clean(f.get("duration"), 30), max(0, min(f.get("total_marks", type=int) or p["total_marks"], 1000)),
               (f.get("content") or p["content"]).strip()[:30000], "approved" if act == "approve" else "draft", pid))
            flash("Approved. You can now print it or save it as PDF." if act == "approve" else "Saved as a draft.", "ok")
            return redirect(url_for("faculty_paper", pid=pid))
        return render_template("faculty_paper.html", p=p)
    rule("/faculty/paper/<int:pid>", "faculty_paper", faculty_paper, ["GET", "POST"])

    @fo
    def faculty_paper_print(pid):
        p = own_paper(pid)
        if p["status"] != "approved": flash("Approve the paper first.", "err"); return redirect(url_for("faculty_paper", pid=pid))
        return render_template("paper_print.html", p=p, c=q("select * from classes where id=?", (p["class_id"],), one=True))
    rule("/faculty/paper/<int:pid>/print", "faculty_paper_print", faculty_paper_print)

    # ================= students: study centre =================
    def my_class_or_redirect():
        u = H.me(); c = H.class_of(u)
        return u, c

    @paid_or_student
    def study():
        u, c = my_class_or_redirect()
        if not c: flash("Join your class with its class code to see your study centre.", "err"); return redirect(url_for("dashboard"))
        mats = q("""select m.id, m.title, m.subject_name, m.unit_no, m.kind, m.version, m.updated, v.id as vid, v.filename, v.size,
                    (select count(*) from ai_drafts d where d.material_id=m.id and d.status='approved') as n_ai
                    from materials m join material_versions v on v.material_id=m.id and v.version=m.version
                    where m.class_id=? and m.status='published' order by m.subject_name, m.unit_no nulls last, m.updated desc""", (c["id"],))
        by_sub = {}
        for m in mats: by_sub.setdefault(m["subject_name"] or "General", []).append(m)
        ds = q("select * from class_doubts where user_id=? order by created desc limit 50", (u["id"],)); ids = [d["id"] for d in ds]
        return render_template("study.html", c=c, by_sub=by_sub, asgs=my_assignments(u, c), exams=upcoming_exams(c["id"], 60),
                               marks=q("select subject_name, exam_name, max_marks, marks from internal_marks where user_id=? and class_id=? and marks is not null order by subject_name, exam_name", (u["id"], c["id"])),
                               doubts=ds, dstat=DSTAT, qfiles=fv.temp_for("doubt", ids), afiles=fv.temp_for("doubt_ans", ids), accept=fv.DOC_ACCEPT, max_mb=fv.max_mb(),
                               subs=subject_names(c), kinds=KINDS)
    rule("/study", "study", study)

    @paid_or_student
    def study_material(mid):
        u, c = my_class_or_redirect()
        m = q("""select m.*, v.id as vid, v.filename, v.size from materials m join material_versions v on v.material_id=m.id and v.version=m.version
                 where m.id=? and m.status='published' and m.class_id=?""", (mid, c["id"] if c else -1), one=True)
        if not m: abort(404)
        ds = {d["kind"]: d for d in q("select * from ai_drafts where material_id=? and status='approved' and material_version=? order by id", (mid, m["version"]))}
        return render_template("study_material.html", m=m, summary=ds.get("summary"), mcq=parse_mcq(ds["mcq"]["content"]) if "mcq" in ds else [],
                               questions=parse_questions(ds["questions"]["content"]) if "questions" in ds else [], kinds=KINDS)
    rule("/study/material/<int:mid>", "study_material", study_material)

    @paid_or_student
    def study_assignment(aid):
        u, c = my_class_or_redirect()
        a = q("select * from assignments where id=? and class_id=?", (aid, c["id"] if c else -1), one=True)
        if not a: abort(404)
        sub = q("select * from submissions where assignment_id=? and user_id=?", (aid, u["id"]), one=True)
        now = dt.datetime.now(); late = now > a["due"]
        can = a["status"] == "open" and (not late or a["allow_late"]) and not (sub and sub["marks"] is not None)
        if request.method == "POST":
            if not can: flash("Submissions are closed for this assignment." if not (sub and sub["marks"] is not None) else "This was already graded, so it can't be changed.", "err"); return redirect(url_for("study_assignment", aid=aid))
            text = clean(request.form.get("text"), 8000); fid = sub["file_id"] if sub else None; fname = sub["filename"] if sub else ""
            if request.files.get("file") and request.files["file"].filename:
                row, err = sm.put(request.files["file"], u["id"], max_bytes=min(sm.max_mb(), 10) * 1024 * 1024)
                if err: flash(err, "err"); return redirect(url_for("study_assignment", aid=aid))
                fid, fname = row["id"], sm.safe_name(request.files["file"].filename)
            if not fid and len(text) < 2: flash("Attach your file or type your answer.", "err"); return redirect(url_for("study_assignment", aid=aid))
            q("""insert into submissions(assignment_id, user_id, file_id, filename, text, late) values(?,?,?,?,?,?)
                 on conflict(assignment_id, user_id) do update set file_id=excluded.file_id, filename=excluded.filename, text=excluded.text, late=excluded.late, submitted=localtimestamp""",
              (aid, u["id"], fid, fname, text, late))
            flash("Submitted%s. You can change it until the due date." % (" late" if late else ""), "ok"); return redirect(url_for("study_assignment", aid=aid))
        return render_template("study_assignment.html", a=a, sub=sub, can=can, late=late)
    rule("/study/assignment/<int:aid>", "study_assignment", study_assignment, ["GET", "POST"])

    @paid_or_student
    def study_ask():
        u, c = my_class_or_redirect()
        if not c: abort(404)
        qn = clean(request.form.get("question"), 2000)
        has = any(x and x.filename for x in request.files.getlist("files"))
        if len(qn) < 5 and not has: flash("Type your question or attach a photo of it.", "err"); return redirect(url_for("study") + "#doubts")
        if q("select count(*) n from class_doubts where user_id=? and created > localtimestamp - interval '1 day'", (u["id"],), one=True)["n"] >= 5:
            flash("You can send 5 questions to your teacher per day. Use the AI doubt solver for more.", "err"); return redirect(url_for("study") + "#doubts")
        did = q("insert into class_doubts(class_id, user_id, subject_name, question) values(?,?,?,?)", (c["id"], u["id"], clean(request.form.get("subject_name"), 100), qn or "Please see the attached file."), rid=True)
        n, err = keep_files("doubt", did, u["id"]) if has else (0, "")
        if err: flash(err, "err")
        if has and not n and len(qn) < 5: q("delete from class_doubts where id=?", (did,)); return redirect(url_for("study") + "#doubts")
        if n: q("update class_doubts set n_files=? where id=?", (n, did))
        H.nt.notify("New doubt from %s" % u["name"], (qn or "File attached")[:120], kind="class", user_id=c["faculty_id"], link="/faculty/doubt/%d" % did, dedupe_key="dnew:%d" % did, days=7)
        flash("Sent to your teacher. You'll get a notification when they answer.", "ok"); return redirect(url_for("study") + "#doubts")
    rule("/study/ask", "study_ask", study_ask, ["POST"])

    @paid_or_student
    def study_doubt_close(did):
        if not q("update class_doubts set status='closed', closed_at=localtimestamp where id=? and user_id=? returning id", (did, H.me()["id"]), one=True): abort(404)
        flash("Doubt closed.", "ok"); return redirect(url_for("study") + "#doubts")
    rule("/study/doubt/<int:did>/close", "study_doubt_close", study_doubt_close, ["POST"])

# ---------------- shared queries (also used by the home page) ----------------
def my_assignments(u, c):
    return q("""select a.id, a.title, a.subject_name, a.due, a.max_marks, a.status, a.allow_late, s.id as sub_id, s.marks, s.submitted, s.late
                from assignments a left join submissions s on s.assignment_id=a.id and s.user_id=? where a.class_id=? order by a.due desc limit 50""", (u["id"], c["id"]))
def due_soon(u, c, days=7):
    if not c: return []
    return q("""select a.id, a.title, a.subject_name, a.due from assignments a where a.class_id=? and a.status='open' and a.due > localtimestamp
                and a.due < localtimestamp + (? * interval '1 day') and not exists (select 1 from submissions s where s.assignment_id=a.id and s.user_id=?) order by a.due""",
             (c["id"], days, u["id"]))
def upcoming_exams(cid, days=30):
    return q("select * from class_exams where class_id=? and on_date >= current_date and on_date <= current_date + ? order by on_date limit 10", (cid, days))
def insights(cid, n_students):
    """Class-level numbers. Names of students who need help are shown only when the teacher asks."""
    a = q("""select count(*) as n, coalesce(avg(sub_rate),0) as sub_rate, avg(avg_pct) as avg_pct from (
               select a.id, (select count(*) from submissions s where s.assignment_id=a.id)::float / greatest(?,1) as sub_rate,
               (select avg(s.marks * 100.0 / a.max_marks) from submissions s where s.assignment_id=a.id and s.marks is not null) as avg_pct
               from assignments a where a.class_id=? and a.due < localtimestamp) t""", (n_students, cid), one=True)
    missing = q("""select u.name, count(*) as n from assignments a cross join users u where a.class_id=? and u.class_id=? and u.role='student' and a.due < localtimestamp
                   and not exists (select 1 from submissions s where s.assignment_id=a.id and s.user_id=u.id) group by u.name having count(*) >= 2 order by n desc""", (cid, cid))
    m = q("select count(*) as n, count(*) filter (where status='published') as pub, coalesce(sum(downloads),0) as dl from materials where class_id=?", (cid,), one=True)
    d = q("select count(*) filter (where status in ('open','review')) as open, count(*) as n from class_doubts where class_id=?", (cid,), one=True)
    by_sub = q("select coalesce(nullif(subject_name,''),'General') as s, count(*) n from class_doubts where class_id=? group by 1 order by 2 desc limit 5", (cid,))
    return dict(asg=a, missing=missing, mat=m, doubts=d, doubt_subjects=by_sub)
