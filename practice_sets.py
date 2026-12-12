"""Practice, controlled by teachers. A practice set belongs to one class and is filed under subject, unit and topic of the syllabus.

* Only the class's own teacher writes, edits and publishes sets; students see published sets of their own class only. Nothing is random or automatic.
* Questions can be typed, pasted in the usual Q: / A) / Answer: format, taken from the college question bank, or drafted by AI. An AI draft is
  just text in the editor: the teacher reads it and publishes.
* Marks are worked out on the server from the stored answers; the answers are not in the page before a student submits."""
import json, re
from flask import abort, flash, redirect, render_template, request, url_for

H = None
def q(*a, **k): return H.q(*a, **k)

SCHEMA = [
    """create table if not exists practice_sets(id bigserial primary key, class_id integer not null references classes(id) on delete cascade, faculty_id integer not null,
       subject_name text not null, unit_no integer, unit_title text default '', topic text default '', title text not null, status text default 'draft',
       created timestamp default current_timestamp, published timestamp)""",
    "create index if not exists i_pset_class on practice_sets(class_id, status)",
    """create table if not exists practice_questions(id bigserial primary key, set_id bigint not null references practice_sets(id) on delete cascade, pos integer not null default 0,
       q text not null, options text not null, answer integer not null, why text default '')""",
    "create index if not exists i_pq_set on practice_questions(set_id, pos)",
    """create table if not exists practice_attempts(id bigserial primary key, set_id bigint not null references practice_sets(id) on delete cascade,
       user_id integer not null references users(id) on delete cascade, score integer not null, total integer not null, picks text default '{}', created timestamp default current_timestamp)""",
    "create index if not exists i_patt_user on practice_attempts(user_id, created)",
    "create index if not exists i_patt_set on practice_attempts(set_id, user_id)",
    "create table if not exists faculty_ai_log(id bigserial primary key, faculty_id integer not null, kind text default 'practice', created timestamp default current_timestamp)",      # counts towards the teacher's daily AI limit
]
MAX_Q = 100

def clean(s, n): return re.sub(r"[ \t]+", " ", (s or "").replace("\r", "")).strip()[:n]

def questions(sid): return [dict(r, options=json.loads(r["options"])) for r in q("select * from practice_questions where set_id=? order by pos, id", (sid,))]

def grade(qs, form):
    """(score, rows with pick/right, {question id: pick}). Only the stored answers count."""
    res, picks, score = [], {}, 0
    for x in qs:
        p = form.get("q%d" % x["id"]); p = int(p) if p and p.isdigit() and int(p) < len(x["options"]) else None
        right = p == x["answer"]; score += right; picks[str(x["id"])] = p; res.append(dict(x, pick=p, right=right))
    return score, res, picks

def for_class(cid, uid):
    """Published sets of a class with this student's best and last score."""
    return q("""select s.*, (select count(*) from practice_questions x where x.set_id=s.id) as n, a.tries, a.best, a.last_at
                from practice_sets s left join lateral (select count(*) tries, max(score) best, max(created) last_at from practice_attempts p where p.set_id=s.id and p.user_id=?) a on true
                where s.class_id=? and s.status='published' order by lower(s.subject_name), s.unit_no nulls last, lower(s.topic), s.id""", (uid, cid))

def tree(rows):
    """subject -> unit -> sets, in syllabus order."""
    out = {}
    for r in rows: out.setdefault(r["subject_name"], {}).setdefault((r["unit_no"] or 0, r["unit_title"] or ""), []).append(r)
    return out

def by_subject(uid):
    """Average percentage per subject from practice (best score of each set)."""
    return q("""select s.subject_name as subject, count(*) as sets, round(avg(b.pct)) as pct from (select set_id, max(score*100.0/nullif(total,0)) pct from practice_attempts where user_id=? group by set_id) b
                join practice_sets s on s.id=b.set_id group by s.subject_name order by pct""", (uid,))

def register(app, helpers):
    global H; H = helpers
    so, fo, fm = H.student_only, H.faculty_only, H.fm
    def rule(path, ep, fn, methods=("GET",)): app.add_url_rule(path, ep, fn, methods=list(methods))

    # ---------- teacher ----------
    def own_set(sid):
        s = q("select s.*, c.course from practice_sets s join classes c on c.id=s.class_id where s.id=? and c.faculty_id=?", (sid, H.me()["id"]), one=True)
        if not s: abort(404)
        return s

    @fo
    def faculty_practice():
        cls = q("select * from classes where faculty_id=? order by id", (H.me()["id"],))
        rows = q("""select s.*, c.course, (select count(*) from practice_questions x where x.set_id=s.id) as n, (select count(distinct user_id) from practice_attempts a where a.set_id=s.id) as played
                    from practice_sets s join classes c on c.id=s.class_id where c.faculty_id=? order by s.id desc limit 200""", (H.me()["id"],))
        syl = {c["id"]: [dict(name=x["subject_name"], units=x["units"]) for x in H.sy.all_for(c)] for c in cls}
        for c in cls: syl[c["id"]] += [dict(name=n, units=[]) for n in fm.subject_names(c) if n.lower() not in [x["name"].lower() for x in syl[c["id"]]]]
        return render_template("faculty_practice.html", cls=cls, rows=rows, syl=syl)
    rule("/faculty/practice", "faculty_practice", faculty_practice)

    @fo
    def faculty_practice_new():
        f = request.form; c = fm.own_class(f.get("class_id", type=int)); subj = clean(f.get("subject_name"), 100); topic = clean(f.get("topic") or f.get("topic_other"), 160)
        if len(subj) < 2: flash("Choose the subject.", "err"); return redirect(url_for("faculty_practice"))
        s = H.sy.find_for(c, subj); un = f.get("unit_no", type=int); u = next((x for x in s["units"] if x["no"] == un), None) if s else None
        title = clean(f.get("title"), 140) or topic or (u and u["title"]) or subj
        sid = q("insert into practice_sets(class_id, faculty_id, subject_name, unit_no, unit_title, topic, title) values(?,?,?,?,?,?,?)", (c["id"], H.me()["id"], subj, u["no"] if u else None, u["title"] if u else "", topic, title), rid=True)
        return redirect(url_for("faculty_practice_set", sid=sid))
    rule("/faculty/practice/new", "faculty_practice_new", faculty_practice_new, ["POST"])

    @fo
    def faculty_practice_set(sid):
        s = own_set(sid); qs = questions(sid); bank = []; cat = request.args.get("bank", "")
        if cat in H.op.QCATS: bank = [dict(r, options=json.loads(r["options"])) for r in q("select id, topic, q, options, answer from question_bank where active and category=? order by lower(topic), id limit 200", (cat,))]
        res = q("""select u.name, count(*) tries, max(a.score) best, max(a.total) total, max(a.created) last_at from practice_attempts a join users u on u.id=a.user_id
                   where a.set_id=? group by u.id, u.name order by best desc, last_at""", (sid,))
        return render_template("faculty_practice_set.html", s=s, qs=qs, res=res, bank=bank, cat=cat, qcats=H.op.QCATS, left=fm.ai_left(), draft="")
    rule("/faculty/practice/<int:sid>", "faculty_practice_set", faculty_practice_set)

    def add_items(sid, items):
        have = {x["q"].lower() for x in questions(sid)}; pos = len(have); n = 0
        for x in items:
            if x["q"].lower() in have or pos >= MAX_Q: continue
            q("insert into practice_questions(set_id, pos, q, options, answer, why) values(?,?,?,?,?,?)", (sid, pos, x["q"], json.dumps(x["options"]), x["answer"], x.get("why", ""))); have.add(x["q"].lower()); pos += 1; n += 1
        return n

    @fo
    def faculty_practice_edit(sid):
        s = own_set(sid); f = request.form; act = f.get("act"); back = redirect(url_for("faculty_practice_set", sid=sid))
        if act == "add":
            opts = [clean(x, 200) for x in f.getlist("opt")][:4]; a = f.get("answer", type=int); qt = clean(f.get("q"), 600)
            if len(qt) < 4 or len(opts) != 4 or not all(opts) or a not in range(4) or len({o.lower() for o in opts}) < 4: flash("Write the question, four different options, and mark the right one.", "err")
            else: flash("Question added." if add_items(sid, [dict(q=qt, options=opts, answer=a, why=clean(f.get("why"), 400))]) else "That question is already in this set.", "ok")
        elif act == "paste":
            items, bad = H.op.parse_bank(f.get("text", "")[:200_000]); n = add_items(sid, items)
            flash("%d question%s added%s." % (n, "" if n == 1 else "s", ", %d block%s not in the right format" % (bad, "" if bad == 1 else "s") if bad else ""), "ok" if n else "err")
        elif act == "bank":
            ids = [int(x) for x in f.getlist("ids") if x.isdigit()][:MAX_Q]
            rows = q("select q, options, answer, why from question_bank where active and id = any(?) order by id", (ids,)) if ids else []
            n = add_items(sid, [dict(r, options=json.loads(r["options"])) for r in rows]); flash("%d question%s added from the college bank." % (n, "" if n == 1 else "s"), "ok" if n else "err")
        elif act == "save":
            opts = [clean(x, 200) for x in f.getlist("opt")][:4]; a = f.get("answer", type=int); qt = clean(f.get("q"), 600)
            if len(qt) < 4 or len(opts) != 4 or not all(opts) or a not in range(4): flash("Write the question, four options, and mark the right one.", "err")
            else: q("update practice_questions set q=?, options=?, answer=?, why=? where id=? and set_id=?", (qt, json.dumps(opts), a, clean(f.get("why"), 400), f.get("qid", type=int), sid)); flash("Saved.", "ok")
        elif act == "remove": q("delete from practice_questions where id=? and set_id=?", (f.get("qid", type=int), sid)); flash("Question removed.", "ok")
        elif act == "publish":
            if not q("select 1 from practice_questions where set_id=? limit 1", (sid,), one=True): flash("Add at least one question first.", "err"); return back
            q("update practice_sets set status='published', published=coalesce(published, localtimestamp) where id=?", (sid,))
            H.nt.notify("New practice: " + s["title"], s["subject_name"], kind="class", audience="class", class_id=s["class_id"], link="/practice/%d" % sid, dedupe_key="pset:%d" % sid, days=14)
            flash("Published. Your students can practise it now.", "ok")
        elif act == "hide": q("update practice_sets set status='draft' where id=?", (sid,)); flash("Hidden from students. Their past scores are kept.", "ok")
        elif act == "delete": q("delete from practice_sets where id=?", (sid,)); flash("Practice set deleted.", "ok"); return redirect(url_for("faculty_practice"))
        elif act == "draft":      # AI writes a draft into the text box; nothing is added until the teacher presses Add
            if fm.ai_left() <= 0: flash("You have used today's AI drafts. Try again tomorrow.", "err"); return back
            n = max(3, min(15, f.get("n", type=int) or 10))
            try:
                d = H.ai(f"""Write {n} multiple-choice practice questions for degree college students.
Subject: {s['subject_name']}. {('Unit: ' + s['unit_title'] + '.') if s['unit_title'] else ''} Topic: {s['topic'] or s['title']}.
Mix easy recall, understanding and application. One option only may be correct; the other three must be believable but clearly wrong. No repeated ideas, no "all of the above", no diagrams.
Exactly this format, one blank line between questions:
Q: question
A) option
B) option
C) option
D) option
Answer: B
Why: one short line
Plain text only.""", 3500, task="general")
                H.audit("ai_practice_draft", "practice set #%d" % sid); q("insert into faculty_ai_log(faculty_id) values(?)", (H.me()["id"],))
            except Exception as e: flash("AI draft failed: %s" % str(e)[:140], "err"); return back
            flash("Draft ready. Read every question, correct it if needed, then press Add.", "ok")
            return render_template("faculty_practice_set.html", s=s, qs=questions(sid), res=[], bank=[], cat="", qcats=H.op.QCATS, left=fm.ai_left(), draft=d)
        else: abort(400)
        return back
    rule("/faculty/practice/<int:sid>/edit", "faculty_practice_edit", faculty_practice_edit, ["POST"])

    # ---------- student ----------
    def my_set(sid):
        u = H.me(); c = H.class_of(u); s = q("select * from practice_sets where id=? and class_id=? and status='published'", (sid, c["id"] if c else -1), one=True)
        if not s: abort(404)
        return u, s

    @so
    def practice():
        u = H.me(); c = H.class_of(u); rows = for_class(c["id"], u["id"]) if c else []
        hist = q("""select a.id, a.score, a.total, a.created, s.title, s.subject_name from practice_attempts a join practice_sets s on s.id=a.set_id where a.user_id=? order by a.id desc limit 15""", (u["id"],))
        return render_template("practice.html", tree=tree(rows), n=len(rows), done=sum(1 for r in rows if r["tries"]), subs=by_subject(u["id"]), hist=hist, c=c)
    rule("/practice", "practice", practice)

    @so
    def practice_set(sid):
        u, s = my_set(sid); qs = questions(sid)
        if request.method == "POST":
            score, res, picks = grade(qs, request.form)
            aid = q("insert into practice_attempts(set_id, user_id, score, total, picks) values(?,?,?,?,?)", (sid, u["id"], score, len(qs), json.dumps(picks)), rid=True)
            return redirect(url_for("practice_result", aid=aid))
        for x in qs: x.pop("answer"); x.pop("why")      # never in the page before submitting
        return render_template("quiz.html", title=s["title"], sub=" · ".join(x for x in (s["subject_name"], s["unit_title"], s["topic"]) if x), rows=qs)
    rule("/practice/<int:sid>", "practice_set", practice_set, ["GET", "POST"])

    @so
    def practice_result(aid):
        a = q("select a.*, s.title, s.subject_name, s.status from practice_attempts a join practice_sets s on s.id=a.set_id where a.id=? and a.user_id=?", (aid, H.me()["id"]), one=True)
        if not a: abort(404)
        picks = json.loads(a["picks"] or "{}"); res = [dict(x, pick=picks.get(str(x["id"])), right=picks.get(str(x["id"])) == x["answer"]) for x in questions(a["set_id"]) if str(x["id"]) in picks]
        return render_template("quiz.html", title=a["title"], sub=a["subject_name"], res=res, score=a["score"], total=a["total"], again=url_for("practice_set", sid=a["set_id"]) if a["status"] == "published" else None)
    rule("/practice/result/<int:aid>", "practice_result", practice_result)
