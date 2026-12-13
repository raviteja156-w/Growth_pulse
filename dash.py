"""What the student and the faculty dashboard show, collected from the real records of the other modules. Nothing here is stored and no AI is used."""
from flask import g
import class_tests as ct, practice_sets as ps, semester as se, syllabus as sy, notes_generator as ng

_q = None
def configure(q):
    global _q; _q = q

def safe(f, default):
    """One broken card must never take the whole dashboard down."""
    try: return f()
    except Exception as e: print("dashboard card", str(e)[:150]); return default

# ---------------- student ----------------
def badges(uid, streak, rep, reps):
    r = _q("""select (select count(distinct set_id) from practice_attempts where user_id=?) sets, (select count(*) from practice_attempts where user_id=? and score=total) perfect,
              (select count(*) from battle_topics where user_id=? and status='completed') topics, (select count(*) from submissions where user_id=? and not coalesce(late,false)) ontime,
              (select count(*) from class_doubts where user_id=?) doubts""", (uid,) * 5, one=True)
    up = len(reps) > 1 and reps[0]["overall"] is not None and reps[1]["overall"] is not None and reps[0]["overall"] > reps[1]["overall"]
    return [dict(name=n, how=h, got=bool(g)) for n, h, g in [
        ("First practice", "Finish one practice set", r["sets"]), ("Practice pro", "Finish 10 practice sets", r["sets"] >= 10), ("Full marks", "Get every question right in a set", r["perfect"]),
        ("7-day streak", "Study 7 days in a row", streak >= 7), ("Topic fighter", "Complete 5 weak-subject topics", r["topics"] >= 5), ("On time", "Submit 3 assignments on time", r["ontime"] >= 3),
        ("Curious mind", "Ask your teacher a doubt", r["doubts"]), ("Rising star", "Improve your overall result from one memo to the next", up), ("All clear", "Have no red subject in your latest report", rep and not rep["counts"]["low"])]]

def insights(rep, reps, subs, weak, streak, due, newsets):
    """Short facts with a next step, most useful first. Only what the student's own records show."""
    out = []
    if weak:
        w = min(weak, key=lambda s: s["percent"]); out.append(("%s needs you most." % w["name"], "%d of %d topics done. Take the next one today." % (w["completed"], w["total"]) if w["total"] else "Pick a topic and start today.", "battle"))
    if len(reps) > 1 and reps[0]["overall"] is not None and reps[1]["overall"] is not None:
        d = round(reps[0]["overall"] - reps[1]["overall"], 1)
        if d: out.append(("Your overall result went %s by %g points." % ("up" if d > 0 else "down", abs(d)), "See which subjects changed.", "semester_home"))
    if subs:
        if subs[0]["pct"] < 60: out.append(("Practice in %s is at %d%%." % (subs[0]["subject"], subs[0]["pct"]), "Read the answers of your last try and do the set again.", "practice"))
        if subs[-1]["pct"] >= 80: out.append(("%s is your strongest practice subject, %d%%." % (subs[-1]["subject"], subs[-1]["pct"]), "Keep it warm with one set a week.", "practice"))
    if newsets: out.append(("%d practice set%s you have not tried." % (newsets, "" if newsets == 1 else "s"), "Ten minutes is enough for one.", "practice"))
    if due: out.append(("%d assignment%s due this week." % (len(due), "" if len(due) == 1 else "s"), "The first is “%s”." % due[0]["title"], "study"))
    if streak >= 3: out.append(("%d days in a row." % streak, "Study a little today to keep your streak.", None))
    if not rep: out.append(("Your semester results are not here yet.", "Upload a marks memo to see your weak and strong subjects.", "semester_home"))
    return out[:4]

def student(u, c, hm, due):
    uid = u["id"]; cid = c["id"] if c else 0; reps = safe(lambda: se.reports(uid), []); rep = reps[0] if reps else None
    weak = safe(lambda: se.progress(uid, c, [s for s in rep["subjects"] if s["category"] == "low"], rep["semester"]), []) if rep else []
    op, closed = safe(lambda: ct.for_student(cid, uid), ([], [])) if c else ([], []); sets = safe(lambda: ps.for_class(cid, uid), []) if c else []; subs = safe(lambda: ps.by_subject(uid), []); new = [s for s in sets if not s["tries"]]
    recent = [dict(title=t["topic"], subject=t["subject_name"], score=t["score"], total=t["total"], at=t["submitted"], url=("class_test", dict(tid=t["id"]))) for t in closed if t["score"] is not None]
    recent += [dict(title=r["title"], subject=r["subject_name"], score=r["score"], total=r["total"], at=r["created"], url=("practice_result", dict(aid=r["id"]))) for r in
               safe(lambda: _q("select a.id, a.score, a.total, a.created, s.title, s.subject_name from practice_attempts a join practice_sets s on s.id=a.set_id where a.user_id=? order by a.id desc limit 5", (uid,)), [])]
    return dict(rep=rep, colours=se.COLOURS, weak=weak, tests=op, newsets=sorted(new, key=lambda s: s["published"] or s["created"], reverse=True)[:4], psubs=subs[:6], recent=sorted(recent, key=lambda r: r["at"], reverse=True)[:5],
                mats=safe(lambda: _q("select id, title, subject_name, unit_no, updated from materials where class_id=? and status='published' order by updated desc limit 4", (cid,)), []) if c else [],
                saved=safe(lambda: ng.saved(uid)[:4], []), doubts=safe(lambda: _q("select id, subject_name, question, status, created from class_doubts where user_id=? order by id desc limit 4", (uid,)), []),
                badges=safe(lambda: badges(uid, hm["streak"], rep, reps), []), tips=safe(lambda: insights(rep, reps, subs, weak, hm["streak"], due, len(new)), []),
                has_syl=safe(lambda: len(sy.all_for(c)), 0) if c else 0)

# ---------------- faculty ----------------
def counts(fid):
    """What is waiting for this teacher: shown in the menu of every faculty page. Asked once per page."""
    if "fac_n" not in g:
        g.fac_n = safe(lambda: _q("""select (select count(*) from class_doubts d join classes c on c.id=d.class_id where c.faculty_id=? and d.status in ('open','review')) doubts,
                (select count(*) from submissions s join assignments a on a.id=s.assignment_id join classes c on c.id=a.class_id where c.faculty_id=? and s.marks is null) grading,
                (select count(*) from users x join classes c on c.id=x.class_id where c.faculty_id=? and x.role='student' and x.id_status='pending') ids""", (fid,) * 3, one=True), dict(doubts=0, grading=0, ids=0))
    return g.fac_n

def faculty(u, classes):
    fid = u["id"]
    def syl():
        n = miss = 0
        for c in classes:
            have = {sy.norm(x["subject_name"]) for x in sy.all_for(c)}; n += len(have); miss += sum(1 for s in c["subs"] if sy.norm(s) not in have)
        return dict(n=n, missing=miss)
    nums = dict(counts(fid), **safe(lambda: _q("""select (select count(*) from practice_sets p join classes c on c.id=p.class_id where c.faculty_id=? and p.status='published') sets,
                (select count(*) from materials m join classes c on c.id=m.class_id where c.faculty_id=? and m.status='published') mats""", (fid, fid), one=True), dict(sets=0, mats=0)))
    perf = safe(lambda: _q("""select c.id as class_id, c.course, x.subject_name, round(avg(x.pct) filter (where x.k='p')) as practice, round(avg(x.pct) filter (where x.k='m')) as marks, count(distinct x.user_id) as n from (
                select s.class_id, s.subject_name, a.user_id, max(a.score*100.0/nullif(a.total,0)) pct, 'p' k from practice_attempts a join practice_sets s on s.id=a.set_id group by s.class_id, s.subject_name, a.user_id, s.id
                union all select a.class_id, coalesce(nullif(a.subject_name,''),'General'), s.user_id, s.marks*100.0/nullif(a.max_marks,0), 'm' from submissions s join assignments a on a.id=s.assignment_id where s.marks is not null) x
                join classes c on c.id=x.class_id where c.faculty_id=? group by c.id, c.course, x.subject_name order by c.id, x.subject_name limit 12""", (fid,)), [])
    return dict(nums=nums, syl=safe(syl, dict(n=0, missing=0)), wins=safe(lambda: ct.winners(fid, 3), []), perf=perf,
                tests=safe(lambda: _q("""select t.id, t.topic, t.status, t.closes_at, c.course, (select count(*) from class_test_subs s where s.test_id=t.id) n from class_tests t join classes c on c.id=t.class_id
                                         where c.faculty_id=? and t.status in ('draft','open') order by t.id desc limit 4""", (fid,)), []),
                doubts=safe(lambda: _q("""select d.id, d.subject_name, d.question, d.status, d.n_files, d.created, u.name, c.course from class_doubts d join classes c on c.id=d.class_id join users u on u.id=d.user_id
                                          where c.faculty_id=? and d.status in ('open','review') order by d.id desc limit 5""", (fid,)), []))
