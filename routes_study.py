"""Student study plans: dashboard, building a plan, the shared notes generator, course days and AI questions.
Split out of app.py (Phase 9); URLs and endpoint names are unchanged."""
import academics as ac
import difflib
import datetime as dt
import faculty_module as fm
import json
import notes_generator as ng
import syllabus as sy
import unit_notes as un
import dash
import notifications as nt
import os
import re
from concurrent.futures import ThreadPoolExecutor
from flask import abort, flash, jsonify, redirect, render_template, request, session, url_for
from core import app, class_of, is_faculty, is_outside, me, paid, q, subjects_of, text_from
from ai_content import DEPTH_STYLE, LINK_RULE, MATH_STYLE, NOTE_STYLE, SHORT_RULE, STYLE, ai, aj, build_pyq, find_notes, find_pyq, focus_ctx, images_from, make_notes, mind, notes_list, notes_meta, notes_rule, pyq_list, pyq_meta, qplan, research, src_footer, stats, touch

@app.route("/dashboard")
def dashboard():
    u = me()
    if not u: return redirect(url_for("login"))
    if is_faculty(u): return redirect(url_for("faculty_home"))
    cs = [dict(c) for c in q("select id,title,exam,track,days,plan from courses where user_id=? order by id desc", (u["id"],))]
    if is_outside(u): return outside_home(u, cs)
    cls = class_of(u)
    done = {r["course_id"]: r["n"] for r in q("select p.course_id, count(*) n from progress p join courses c on c.id=p.course_id where c.user_id=? group by p.course_id", (u["id"],))}
    for c in cs:
        try: total = len(json.loads(c["plan"] or "[]")) or c["days"] or 1
        except Exception: total = c["days"] or 1
        c.update(done=done.get(c["id"], 0), total=total, pct=min(100, done.get(c["id"], 0) * 100 // total)); c.pop("plan", None)
    sc = q("select coalesce(sum(r.correct),0) c, coalesce(sum(r.total),0) t from results r join courses c on c.id=r.course_id where c.user_id=?", (u["id"],), one=True)
    hm = study_heatmap(u["id"])
    try: notices = [n for n in nt.visible(u, limit=20) if not n["is_read"] and not (n["link"] or "").startswith(("/class-test/", "/practice/"))][:3]     # tests and practice have their own cards
    except Exception as e: print("notices", str(e)[:120]); notices = []
    ainfo = ac.class_info(cls) if cls else None; asubs = ac.class_subjects(cls) if ainfo else []
    due = fm.due_soon(u, cls) if cls else []; exams = fm.upcoming_exams(cls["id"], 21) if cls else []
    return render_template("dashboard.html", d=dash.student(u, cls, hm, due), cs=cs, subs=subjects_of(cls) if cls else [], ainfo=ainfo, asubs=asubs, hm=hm, notices=notices, due=due, exams=exams, days_done=sum(done.values()),
                           score=(int(round(100 * float(sc["c"]) / float(sc["t"]))) if sc["t"] else None))

def outside_home(u, cs):
    """Home of a student from outside the college: their personal growth plans and the tools they may use. No class, faculty or college parts."""
    done = {r["course_id"]: r["n"] for r in q("select p.course_id, count(*) n from progress p join courses c on c.id=p.course_id where c.user_id=? group by p.course_id", (u["id"],))}
    for c in cs:
        try: total = len(json.loads(c["plan"] or "[]")) or c["days"] or 1
        except Exception: total = c["days"] or 1
        c.update(done=done.get(c["id"], 0), total=total, pct=min(100, done.get(c["id"], 0) * 100 // total)); c.pop("plan", None)
    ts = q("select id, title from as_threads where user_id=? order by updated desc limit 4", (u["id"],))
    left = (u["exam_on"] - dt.date.today()).days if u.get("exam_on") else None
    return render_template("outside_home.html", cs=cs, ts=ts, left=left, hm=study_heatmap(u["id"]))

def study_heatmap(uid, weeks=12):
    """Study activity for the last `weeks` weeks (completed days + questions asked), as week columns of 7 levels each.
    Worked out from data that already exists: nothing extra is stored."""
    today = q("select current_date d", one=True)["d"]
    start = today - dt.timedelta(days=today.weekday() + 7 * (weeks - 1))
    rows = q("""select x.d::date as day, count(*) n from (
                  select p.created d from progress p join courses c on c.id=p.course_id where c.user_id=? and p.created >= ?
                  union all select ch.created from chats ch join courses c on c.id=ch.course_id where c.user_id=? and ch.role='user' and ch.created >= ?
               ) x group by 1""", (uid, start, uid, start))
    cnt = {r["day"]: r["n"] for r in rows}; cols = []; months = []; total = 0
    for w in range(weeks):
        col = []
        for d in range(7):
            day = start + dt.timedelta(days=7 * w + d); n = cnt.get(day, 0); total += n
            col.append(dict(day=day, n=n, lv=-1 if day > today else (0 if n == 0 else 1 if n == 1 else 2 if n <= 3 else 3)))
        cols.append(col)
        first = start + dt.timedelta(days=7 * w)
        months.append(first.strftime("%b") if (w == 0 or first.day <= 7) else "")
    streak = 0; day = today if cnt.get(today) else today - dt.timedelta(days=1)
    while cnt.get(day): streak += 1; day -= dt.timedelta(days=1)
    return dict(cols=cols, months=months, total=total, streak=streak, active=sum(1 for v in cnt.values() if v))

@app.route("/checkin", methods=["POST"])
@paid
def checkin():
    mood = request.form.get("mood", "")
    if mood not in ("Stressed", "Okay", "Good", "Motivated"): return redirect(url_for("dashboard"))
    q("insert into checkins(user_id,mood) values(?,?)", (session["uid"], mood))
    flash("Mind-set check-in saved. Your plans will adapt to it.", "ok"); return redirect(url_for("dashboard"))

def reuse_notes(title, course_name, exam, topics):
    """Verified notes are the same for every student of one class and subject: if a classmate built them in the last 30 days (with no personal
    concern) and they cover at least 70% of these topics, reuse them instead of running the AI verification again."""
    if not course_name: return None
    names = [str(t.get("name", "")).lower().strip() for t in topics if isinstance(t, dict) and t.get("name")][:12]
    if not names: return None
    rows = q("""select c.notes,c.notes_meta,c.notes_src from courses c join users u on u.id=c.user_id join classes k on k.id=u.class_id
                where lower(trim(c.title))=? and c.exam=? and lower(trim(k.course))=? and coalesce(c.notes,'')<>'' and coalesce(c.concern,'')=''
                and c.created > localtimestamp - interval '30 days' order by c.id desc limit 3""", (title.lower().strip(), exam, course_name.lower().strip()))
    for r in rows:
        have = [i["name"].lower() for i in notes_list(r)]
        got = sum(1 for n in names if n in have or any(n in h or h in n for h in have) or difflib.get_close_matches(n, have, 1, 0.6))
        if got / len(names) >= 0.7:
            meta = notes_meta(r); meta["reused"] = True
            return r["notes"], json.dumps(meta), r["notes_src"] or ""
    return None

def build_notes(track, title, course_name, exam, topics, concern, state, found=None):
    """Professor notes -> Groq check -> handwritten notes. A problem here never stops the plan from being built."""
    if track != "college": return "", "", ""
    if not concern:
        try:
            r = reuse_notes(title, course_name, exam, topics)
            if r: return r
        except Exception as e: print("notes reuse error", str(e)[:150])
    try: return make_notes(title, course_name, exam, topics, concern, state, found)
    except Exception as e:
        print("notes error", str(e)[:200]); return "", "", ""

class BuildError(Exception): pass

def run_build(p, step):
    """The slow part of 'Build my plan' (web search + several AI calls). Runs in a background thread, never inside a web request."""
    uid, track, qmode, exam, days, src, papers, title, concern, course_name = (p[k] for k in ("uid", "track", "qmode", "exam", "days", "src", "papers", "title", "concern", "course_name"))
    state = mind(uid)
    if qmode == "questions":
        step("📄 Reading your important questions…")
        try:
            items = aj(f"""Below is text from an internal-exam IMPORTANT QUESTIONS list for the subject '{title}' (it may be messy text copied from a PDF). Extract every distinct question, fix obvious typos, keep at most 60. Give each a short topic name (2 to 4 words).
Text: {src[:12000]}
Return JSON list: [{{"q":"the question","topic":"topic name"}}]""", 5000)
            if isinstance(items, dict): items = next((v for v in items.values() if isinstance(v, list)), [])
            items = [{"n": i + 1, "q": str(x.get("q", "")).strip(), "topic": (str(x.get("topic") or "General").strip()[:60] or "General")}
                     for i, x in enumerate(items[:60]) if isinstance(x, dict) and str(x.get("q", "")).strip()]
            if not items: raise ValueError("no questions found in the file")
        except Exception as e:
            raise BuildError(f"Could not read the questions ({str(e)[:150]}). Try a clearer PDF or type them one per line.")
        plan = qplan(items, days); cnt = {}
        for x in items: cnt[x["topic"]] = cnt.get(x["topic"], 0) + 1
        topics = [{"name": t, "importance": min(5, 2 + k), "summary": f"{k} important question(s)"} for t, k in cnt.items()]
        step("🔎 Finding professors' notes and previous-year papers online, then ✅ AI is verifying them…")
        with ThreadPoolExecutor(2) as ex:
            f_n = ex.submit(build_notes, track, title, course_name, exam, topics, concern, state); f_p = ex.submit(build_pyq, track, title, course_name, exam, topics, papers)
            nb, nm, nraw = f_n.result(); pq, pm = f_p.result()
        cid = q("insert into courses(user_id,track,title,exam,days,plan,cards,topics,src,research,qmode,notes,notes_meta,notes_src,concern,pyq,pyq_meta) values(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (uid, track, title, exam, len(plan), json.dumps(plan), "[]", json.dumps(topics), src[:12000], "", "questions", nb, nm, nraw[:12000], concern, pq, pm), rid=True)
        for x in items: q("insert into iq(course_id,n,topic,q) values(?,?,?,?)", (cid, x["n"], x["topic"], x["q"]))
        msg = f"{len(items)} important questions found and planned over {len(plan)} days. Open Day 1 to learn the answers."
    else:
        scope = ("Cover EVERY topic of the syllabus across the days, keeping the last day(s) for revision." if exam == "Semester Exam"
                 else "Use ONLY the topics the student listed." if track == "college" else "Build a skill roadmap from beginner to job-ready.")
        hint = [re.sub(r"\s+", ", ", src.strip()[:700])]
        step("🔎 Step 1: finding professors' notes and previous-year papers on the web…")
        with ThreadPoolExecutor(3) as ex:
            f_brief = ex.submit(research, title, exam, src)
            f_notes = ex.submit(find_notes, title, course_name, exam, hint, concern) if track == "college" else None
            f_pyq = ex.submit(find_pyq, title, course_name, exam) if track == "college" else None
            brief = f_brief.result(); found = f_notes.result() if f_notes else None; found_pyq = f_pyq.result() if f_pyq else None
        profn = "; ".join(s_["title"] + " (" + (s_["by"] or s_["trust"]) + ")" for s_ in (found[0] if found else []))
        step("🧠 Building your day-wise plan…")
        try:
            d = aj(f"""Create a study programme. Exam: {exam}. Subject/goal: {title}. Days available: {days}. {scope}
{state}
The student's own concern: {concern or 'none given'}
Topics that repeat in previous papers (give higher importance): {papers[:5000] or 'none given'}
Real-world research from the web (use it to decide which topics are really important): {brief[:3500] or 'not available'}
Professors' notes found online (what they cover is what the exam usually needs): {profn or 'none found'}
Content: {src[:12000]}
Return JSON: {{"topics":[{{"name":"","importance":1-5,"summary":""}}],"plan":[{{"day":1,"focus":["topic"],"tip":""}}] (exactly {days} days)}}""", 6000)
            d["topics"]; d["plan"]
        except Exception as e:
            raise BuildError(f"AI could not build the plan ({str(e)[:150]}). Please try again in a minute.")
        step("✅ Step 2: AI is checking and correcting the notes, then writing them by hand…")
        with ThreadPoolExecutor(2) as ex:
            f_n = ex.submit(build_notes, track, title, course_name, exam, d["topics"], concern, state, found); f_p = ex.submit(build_pyq, track, title, course_name, exam, d["topics"], papers, found_pyq)
            nb, nm, nraw = f_n.result(); pq, pm = f_p.result()
        cid = q("insert into courses(user_id,track,title,exam,days,plan,cards,topics,src,research,notes,notes_meta,notes_src,concern,pyq,pyq_meta) values(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (uid, track, title, exam, days, json.dumps(d["plan"]), "[]", json.dumps(d["topics"]), src[:12000], brief, nb, nm, nraw[:12000], concern, pq, pm), rid=True)
        msg = "Your day-wise plan is ready! Open Day 1 to start learning."
    warn = ""
    if track == "college":
        if nb: msg += " 📚 Professor notes checked and verified by AI."
        else: warn = "Plan is ready, but the professor notes could not be verified this time. Tap 'Fetch & verify notes' on the plan page."
        npq = len(json.loads(pq)) if pq else 0
        if npq: msg += f" 📜 {npq} previous-year questions collected from {len((json.loads(pm) or {}).get('sources', []))} websites."
    return cid, msg, warn

BUILDER = ThreadPoolExecutor(int(os.getenv("BUILD_WORKERS", "3")))     # plans being built at the same time; the rest wait in line

def job_runner(jid, p):
    def step(t):
        try: q("update jobs set step=? where id=?", (t, jid))
        except Exception: pass
    try:
        q("update jobs set status='running', step='Starting…' where id=?", (jid,))
        cid, msg, warn = run_build(p, step)
        q("update jobs set status='done', course_id=?, msg=?, warn=?, step='Done' where id=?", (cid, msg, warn, jid))
        q("update users set cur_cid=?, cur_day=null where id=?", (cid, p["uid"]))      # doubts asked right after building already know this course
    except BuildError as e:
        q("update jobs set status='error', msg=? where id=?", (str(e)[:400], jid))
    except Exception as e:
        print("build crashed", repr(e)[:300])
        try: q("update jobs set status='error', msg=? where id=?", ("Something went wrong while building your plan. Please try again.", jid))
        except Exception: pass

@app.route("/new/<track>", methods=["GET", "POST"])
@paid
def new(track):
    if track not in ("college", "personal"): abort(404)
    u = me(); outside = is_outside(u)
    if outside and track == "college": return redirect(url_for("new", track="personal"))      # students from outside: personal growth only
    if track == "personal" and not outside and not (u["profession"] and u["goal"]):
        flash("Please complete your profile first so AI can train you accordingly.", "err"); return redirect(url_for("profile"))
    cls = class_of(u); course_name = cls["course"] if cls else ""; subs = subjects_of(cls) if cls else []
    if request.method == "POST":
        f = request.form
        act = q("select id from jobs where user_id=? and kind='build' and status in ('queued','running') and created > localtimestamp - interval '20 minutes' order by id desc limit 1", (u["id"],), one=True)
        if act: flash("Your plan is already being built. Showing its progress.", "ok"); return redirect(url_for("build_wait", jid=act["id"]))
        if outside: return new_outside(u, f)
        qmode = "questions" if (track == "college" and f.get("qmode") == "questions") else "syllabus"
        exam = f.get("exam", "Semester Exam") if track == "college" else "Personal Growth"
        days = max(1, min(f.get("days", type=int) or 7, 120))
        src = "\n".join(text_from(x) for x in request.files.getlist("files")) + "\n" + f.get("topics", "")
        papers = "\n".join(text_from(x) for x in request.files.getlist("papers"))
        title = f.get("title") or u["goal"]
        if track == "personal": src = f"Profession: {u['profession']}. Wants to become: {u['goal']}. Notes: " + src
        if len(src.strip()) < 15:
            flash("Please upload a file or type your " + ("important questions." if qmode == "questions" else "syllabus topics."), "err"); return redirect(request.url)
        params = dict(uid=u["id"], track=track, qmode=qmode, exam=exam, days=days, src=src, papers=papers, title=title, concern=f.get("concern", "").strip()[:300], course_name=course_name)
        jid = q("insert into jobs(user_id,kind,track,status,step,first) values(?,'build',?,'queued','Waiting in line…',?)", (u["id"], track, f.get("firstq", "").strip()[:300]), rid=True)
        BUILDER.submit(job_runner, jid, params)
        return redirect(url_for("build_wait", jid=jid))
    pre = request.args.get("subject", "")[:100]; pre_topics = ""
    s = ac.subject(request.args.get("sid", type=int)) if track == "college" and request.args.get("sid") else None
    if s and s["active"]:      # "make a plan" from a subject or unit page: syllabus filled in from the academic structure
        pre = s["name"]; un = request.args.get("unit", type=int)
        us = [x for x in s["units"] if not un or x["no"] == un]
        pre_topics = chr(10).join("Unit %d: %s%s" % (x["no"], x["title"], (" - " + x["topics"]) if x["topics"] else "") for x in us)
    if outside: return render_template("new_outside.html", f={})
    return render_template("new.html", track=track, subs=subs, course_name=course_name, pre=pre, pre_topics=pre_topics)

OUT_EXAMS = ("Semester exam", "Competitive exam", "Entrance exam", "Personal growth")
def new_outside(u, f):
    """Personal growth plan of a student from outside the college: subject, syllabus copy and/or important questions, number of days.
    It is built like an exam plan (notes found online, previous-year questions), only without a class."""
    title = re.sub(r"\s+", " ", f.get("title", "")).strip()[:100]
    syl = ("\n".join(text_from(x) for x in request.files.getlist("files")) + "\n" + f.get("topics", "")).strip()
    iqs = ("\n".join(text_from(x) for x in request.files.getlist("qfiles")) + "\n" + f.get("qtext", "")).strip()
    papers = "\n".join(text_from(x) for x in request.files.getlist("papers"))
    if len(title) < 2: flash("Type the subject or goal.", "err"); return render_template("new_outside.html", f=f)
    if len(syl) < 15 and len(iqs) < 15: flash("Upload your syllabus copy or important questions (PDF or text), or type them.", "err"); return render_template("new_outside.html", f=f)
    if len(syl) >= 15:
        qmode, src = "syllabus", syl
        if len(iqs) >= 15: papers = "IMPORTANT QUESTIONS GIVEN BY THE STUDENT (they matter most):\n" + iqs[:6000] + "\n" + papers
    else: qmode, src = "questions", iqs
    exam = f.get("exam") if f.get("exam") in OUT_EXAMS else "Personal growth"
    days = max(1, min(f.get("days", type=int) or 7, 120))
    params = dict(uid=u["id"], track="college", qmode=qmode, exam=exam, days=days, src=src, papers=papers, title=title, concern=f.get("concern", "").strip()[:300], course_name="")
    jid = q("insert into jobs(user_id,kind,track,status,step,first) values(?,'build','college','queued','Waiting in line…',?)", (u["id"], f.get("firstq", "").strip()[:300]), rid=True)
    BUILDER.submit(job_runner, jid, params)
    return redirect(url_for("build_wait", jid=jid))

@app.route("/subject/<int:sid>")
def subject_page(sid):
    u = me()
    if not u: return redirect(url_for("login"))
    s = ac.subject(sid)
    if not s or not s["active"]: abort(404)
    cls = class_of(u) if not is_faculty(u) else None
    mine = bool(cls and cls.get("program_id") == s["program_id"])
    others = [x for x in ac.subjects(s["program_id"], s["semester"], active_only=True) if x["id"] != sid] if mine else []
    return render_template("subject.html", s=s, others=others, mine=mine)

# ---------------- AI notes generator (database first: one shared copy per subject/unit/level) ----------------
ng.configure(q, find_notes, make_notes, aj)
NOTES_PER_DAY = int(os.getenv("NOTES_PER_DAY", "4"))      # NEW notes a student may have generated per day; notes already in the library are unlimited
NOTE_LEVEL = {"simple": "Simple", "detailed": "Detailed"}

def notes_left(u): return max(0, NOTES_PER_DAY - ng.generated_today(u["id"]))
def lib_get(lid):
    """A library row this student may open. Notes made from somebody's own syllabus copy are private to those who asked for them."""
    r = ng.get(lid)
    if not r or not un.may_see(r, me()["id"]): abort(404)
    return r

def notes_job(jid, req, uid, refresh=False):
    def step(t):
        try: q("update jobs set step=?, beat=localtimestamp where id=?", (t, jid))
        except Exception: pass
    try:
        q("update jobs set status='running', step='Starting…', beat=localtimestamp where id=?", (jid,))
        lid = un.generate(req, uid, step) if req.get("unit_pdf") else ng.generate_full(req, uid, step, redo_unit=refresh or None) if req.get("full") else ng.generate(req, uid, step, refresh=refresh)
        if req.get("unit_pdf"): ng.save(uid, lid)
        q("update jobs set status='done', ref_id=?, step='Done' where id=?", (lid, jid))
        if req.get("unit_pdf"):
            try: nt.notify("Your notes are ready", "%s, unit %d: %s" % (req["subject"], req["unit_no"], req["unit_title"]), kind="account", user_id=uid, link="/notes/%d" % lid, dedupe_key="unitnotes:%d:%d" % (uid, lid))
            except Exception as e: print("unit notes notify", str(e)[:150])
    except Exception as e:
        print("notes job failed", repr(e)[:300])
        try: q("update jobs set status='error', msg=? where id=?", (str(e) if isinstance(e, ng.Partial) else "The notes could not be written right now (the AI service is busy or unavailable). Please try again in a few minutes.", jid))
        except Exception: pass

def notes_start(u, req, refresh=False):
    """Queue a generation unless one is already running or the daily limit is used up. Returns a redirect."""
    act = q("select id from jobs where user_id=? and kind='notes' and status in ('queued','running') and coalesce(beat, created) > localtimestamp - interval '15 minutes' limit 1", (u["id"],), one=True)
    if act: flash("Your notes are already being written. Showing their progress.", "ok"); return redirect(url_for("notes_wait", jid=act["id"]))
    if ng.generated_today(u["id"]) >= NOTES_PER_DAY:
        flash("You have generated %d new sets of notes today, the daily limit. Notes other students already generated still open instantly; try new ones tomorrow." % NOTES_PER_DAY, "err")
        return redirect(url_for("notes_gen"))
    jid = q("insert into jobs(user_id,kind,track,status,step) values(?,'notes','college','queued','Waiting in line…')", (u["id"],), rid=True)
    BUILDER.submit(notes_job, jid, req, u["id"], refresh)
    return redirect(url_for("notes_wait", jid=jid))

@app.route("/notes", methods=["GET", "POST"])
@paid
def notes_gen():
    u = me(); cls = class_of(u); syl = {x["key"]: x for x in sy.all_for(cls)}      # every subject whose units are known: the teacher's syllabus first, then the programme's
    mine = [ac.subject(x["id"]) for x in (ac.class_subjects(cls) if cls else [])]
    mine = [s for s in mine if s and s["active"]]; own = {x["subject_id"]: x for x in syl.values() if x["id"] and x["subject_id"]}
    if request.method == "POST":
        f = request.form; s = y = None; sid = f.get("sid", ""); unit = f.get("unit", type=int); topics = f.get("topics", "")[:1500]
        if sid.startswith("c"):
            y = syl.get(sid)
            if not y: flash("That subject is not available.", "err"); return redirect(url_for("notes_gen"))
        elif sid:
            s = ac.subject(f.get("sid", type=int))
            if not s or not s["active"]: flash("That subject is not available.", "err"); return redirect(url_for("notes_gen"))
            y = own.get(s["id"])
            if not y and not topics.strip():      # programme syllabus: the complete subject, or a unit with more topics than one normal run covers
                z = sy.from_academics(s); zu = next((x for x in z["units"] if x["no"] == unit), None) if z else None
                if z and ((not unit and f.get("level", "detailed") == "detailed") or (zu and len(zu["topics"]) > 12)): y = z
        if y and not topics.strip(): req, err = ng.full_request(y, unit, f.get("level", "detailed"), bool(f.get("with_q")), cls["course"] if cls else "")
        else: req, err = ng.request_for(subject=s, unit=unit if s else None, free_subject=y["subject_name"] if y else f.get("subject", ""), free_topics=topics,
                                        course_name=cls["course"] if cls else "", level=f.get("level", "detailed"), with_q=bool(f.get("with_q")))
        if err: flash(err, "err"); return redirect(url_for("notes_gen"))
        hit = ng.lookup(req["lib_key"])
        if hit:      # already in the library: no AI call at all
            ng.used(hit["id"]); return redirect(url_for("notes_view", lid=hit["id"], fresh=1))
        return notes_start(u, req)
    opts = [dict(id=x["key"], name=x["subject_name"], units=x["units"], own=True) for x in syl.values() if x["id"]] + [dict(id=s["id"], name=s["name"], units=s["units"], own=False) for s in mine if s["id"] not in own]
    units = {str(s["id"]): [dict(no=x["no"], title=x["title"]) for x in s["units"]] for s in opts}
    return render_template("notes_gen.html", mine=opts, units=units, saved=ng.saved(u["id"]), popular=ng.popular([s["id"] for s in mine], [x["id"] for x in syl.values() if x["id"]]),
                           left=notes_left(u), copies=un.mine(u["id"]), accept=un.fv.DOC_ACCEPT.replace(".xlsx,", ""), max_mb=un.fv.max_mb(), per_day=NOTES_PER_DAY, pre_sid=request.args.get("sid", ""),
                           pre_unit=request.args.get("unit", type=int), levels=NOTE_LEVEL)

@app.route("/notes/job/<int:jid>")
@paid
def notes_wait(jid):
    j = q("select *, (coalesce(beat, created) < localtimestamp - interval '15 minutes') as stale from jobs where id=? and user_id=? and kind='notes'", (jid, me()["id"]), one=True)
    if not j: abort(404)
    if j["status"] in ("queued", "running") and j["stale"]:
        q("update jobs set status='error', msg='Writing the notes took too long. Please try again.' where id=?", (jid,)); j = dict(j, status="error", msg="Writing the notes took too long. Please try again.")
    if j["status"] == "done": return redirect(url_for("notes_view", lid=j["ref_id"], fresh=1))
    if j["status"] == "error": flash(j["msg"], "err"); return redirect(url_for("notes_gen"))
    return render_template("build.html", j=j, status_url=url_for("notes_status", jid=jid), heading="Writing your notes",
                           hint="Verifying a few resources and writing every point takes some minutes, longer for a big unit. You can leave this page; the finished notes will be in My notes.")

@app.route("/notes/job/<int:jid>/status")
@paid
def notes_status(jid):
    j = q("select status,step from jobs where id=? and user_id=? and kind='notes'", (jid, me()["id"]), one=True)
    if not j: abort(404)
    ahead = q("select count(*) n from jobs where status='queued' and id<?", (jid,), one=True)["n"] if j["status"] == "queued" else 0
    return jsonify(status=j["status"], step=j["step"], ahead=ahead)

def lib_request(r):
    """Rebuild the request of a library row (used to get the new version of outdated notes)."""
    if r["is_full"]:
        y = sy.get(r["syllabus_id"]) if r["syllabus_id"] else (sy.from_academics(dict(id=r["subject_id"])) if r["subject_id"] else None)
        if not y: return None, "The syllabus of these notes was removed."
        unit = r["unit_no"] if any(x["no"] == r["unit_no"] for x in y["units"]) else None
        return ng.full_request(y, unit, r["level"], r["with_q"], r["course_name"])
    s = ac.subject(r["subject_id"]) if r["subject_id"] else None
    if r["subject_id"] and not (s and s["active"]): return None, "This subject is no longer offered."
    topics = "" if r["unit_no"] or r["topic"] == "Whole subject" else r["topic"]
    return ng.request_for(subject=s, unit=r["unit_no"], free_subject=r["subject"], free_topics=topics, course_name=r["course_name"], level=r["level"], with_q=r["with_q"])

@app.route("/notes/<int:lid>")
@paid
def notes_view(lid):
    r = lib_get(lid); u = me(); n = ng.parsed(r); newer = None
    if r["status"] == "outdated":
        req, _ = lib_request(r); hit = ng.lookup(req["lib_key"]) if req else None
        newer = hit["id"] if hit else None
    can_refresh = r["status"] == "ready" and r["old"] and not r["is_full"]
    if un.is_own(r): return render_template("notes_unit.html", n=n, saved=ng.is_saved(u["id"], lid), pages=un.page_count(r), pdf=un.pdf_ok(n))
    return render_template("notes_lib.html", pdf=un.pdf_ok(n), n=n, saved=ng.is_saved(u["id"], lid), newer=newer, can_refresh=can_refresh, fresh=request.args.get("fresh"), levels=NOTE_LEVEL)

@app.route("/notes/<int:lid>/save", methods=["POST"])
@paid
def notes_save(lid):
    lib_get(lid)
    if request.form.get("off"): ng.unsave(me()["id"], lid); flash("Removed from My notes.", "ok")
    else: ng.save(me()["id"], lid); flash("Saved to My notes.", "ok")
    return redirect(url_for("notes_view", lid=lid))

@app.route("/notes/<int:lid>/refresh", methods=["POST"])
@paid
def notes_refresh_lib(lid):
    """Outdated notes: build the version for the current syllabus. Old notes (7+ days): check the sources again (kept as they are if nothing changed)."""
    r = lib_get(lid)
    if r["status"] == "outdated":
        req, err = lib_request(r)
        if err: flash(err, "err"); return redirect(url_for("notes_view", lid=lid))
        hit = ng.lookup(req["lib_key"])
        if hit: ng.used(hit["id"]); return redirect(url_for("notes_view", lid=hit["id"], fresh=1))
        return notes_start(me(), req)
    if not r["old"] or r["is_full"]:
        flash("These notes were checked in the last 7 days, so they are still up to date.", "ok"); return redirect(url_for("notes_view", lid=lid))
    req, err = lib_request(r)
    if err: flash(err, "err"); return redirect(url_for("notes_view", lid=lid))
    return notes_start(me(), req, refresh=True)

@app.route("/notes/<int:lid>/rewrite", methods=["POST"])
@paid
def notes_rewrite(lid):
    """Complete-syllabus notes: write one unit again and keep the rest. Counts as one new set for the day."""
    r = lib_get(lid)
    if un.is_own(r) or not r["is_full"] or r["status"] != "ready": abort(404)
    unit = request.form.get("unit", type=int); req, err = lib_request(r)
    if err: flash(err, "err"); return redirect(url_for("notes_view", lid=lid))
    if req["lib_key"] != r["lib_key"] or unit not in {t["unit"] for t in req["topics"]}: abort(400)
    return notes_start(me(), req, refresh=unit)

@app.route("/build/<int:jid>")
@paid
def build_wait(jid):
    u = me(); j = q("select *, (created < localtimestamp - interval '20 minutes') as stale from jobs where id=? and user_id=?", (jid, u["id"]), one=True)
    if not j: abort(404)
    if j["status"] in ("queued", "running") and j["stale"]:
        q("update jobs set status='error', msg='Building took too long. Please try again.' where id=?", (jid,)); j = dict(j, status="error", msg="Building took too long. Please try again.")
    if j["status"] == "done":
        flash(j["msg"], "ok")
        if j["warn"]: flash(j["warn"], "err")
        if j["first"]: return redirect(url_for("explain", cid=j["course_id"], t=j["first"]))
        return redirect(url_for("course", cid=j["course_id"]))
    if j["status"] == "error":
        flash(j["msg"] or "Could not build the plan. Please try again.", "err"); return redirect(url_for("new", track=j["track"]))
    return render_template("build.html", j=j)

@app.route("/build/<int:jid>/status")
@paid
def build_status(jid):
    j = q("select id,status,step from jobs where id=? and user_id=?", (jid, me()["id"]), one=True)
    if not j: abort(404)
    ahead = q("select count(*) n from jobs where status='queued' and id<?", (jid,), one=True)["n"] if j["status"] == "queued" else 0
    return jsonify(status=j["status"], step=j["step"], ahead=ahead)

def get_course(cid):
    c = q("select * from courses where id=? and user_id=?", (cid, session.get("uid")), one=True)
    if not c: abort(404)
    return c

@app.route("/course/<int:cid>")
@paid
def course(cid):
    c = get_course(cid); plan = json.loads(c["plan"])
    done = {r["day"] for r in q("select day from progress where course_id=?", (cid,))}
    opened = {r["day"] for r in q("select day from lessons where course_id=?", (cid,))}
    nxt = next((int(d["day"]) for d in plan if int(d["day"]) not in done), None)
    qmode = c.get("qmode") or "syllabus"
    qs = q("select n,topic,q from iq where course_id=? order by n", (cid,)) if qmode == "questions" else []
    qday = {int(n): int(d["day"]) for d in plan for n in d.get("qs", [])}
    touch(c, nxt)
    return render_template("course.html", c=c, plan=plan, topics=json.loads(c["topics"]), st=stats(cid), done=done, opened=opened, nxt=nxt, qmode=qmode, qs=qs, qday=qday,
                           nmeta=notes_meta(c), ncount=len(notes_list(c)), pcount=len(pyq_list(c)), pmeta=pyq_meta(c))

@app.route("/course/<int:cid>/notes")
@paid
def notes_page(cid):
    c = get_course(cid); touch(c)
    return render_template("notes.html", c=c, items=notes_list(c), meta=notes_meta(c))

@app.route("/course/<int:cid>/notes/refresh", methods=["POST"])
@paid
def notes_refresh(cid):
    """Search the professors' notes again and re-verify them. Lessons are rewritten from the verified notes."""
    c = get_course(cid); u = me(); cls = class_of(u)
    try:
        nb, nm, nraw = make_notes(c["title"], cls["course"] if cls else "", c["exam"], json.loads(c["topics"] or "[]"), c.get("concern") or "", mind(u["id"], cid))
    except Exception as e:
        flash(f"Could not fetch and verify the notes right now ({str(e)[:120]}). Please try again.", "err"); return redirect(url_for("course", cid=cid))
    q("update courses set notes=?, notes_meta=?, notes_src=? where id=?", (nb, nm, nraw[:12000], cid))
    q("delete from lessons where course_id=?", (cid,)); q("update iq set ans='' where course_id=?", (cid,)); q("delete from topicx where course_id=?", (cid,))
    flash("Professor notes fetched and verified. Your lessons will now be written from them.", "ok"); return redirect(url_for("notes_page", cid=cid))

def qlesson(c, d, n):
    nums = [int(x) for x in d.get("qs", [])]
    rows = [dict(r) for r in q("select n,topic,q,ans from iq where course_id=? and n = any(?) order by n", (c["id"], nums))]
    miss = [r for r in rows if not (r["ans"] or "").strip()]
    if miss:
        payload = json.dumps([{"n": r["n"], "q": r["q"], "topic": r["topic"]} for r in miss])
        res = aj(f"""Subject: '{c['title']}' ({c['exam']}). These are IMPORTANT exam questions. Write the full model answer for each one so a student can learn it and write it in the exam.
Questions: {payload}
{notes_rule(c, [r["topic"] for r in miss], 4500)}
Answer length should suit the marks: a short definition question gets 8 to 12 lines, an explain/discuss question gets 20 to 30 lines, a numerical gets the full worked solution. For every answer first give a 2-line big picture of the whole concept the question belongs to, then answer the question in full depth with an example.
{NOTE_STYLE}
{STYLE}
{MATH_STYLE}
Return JSON list: [{{"n":1,"answer":"the handwritten-style notes, lines separated by newline characters"}}]""", 7000)
        if isinstance(res, dict): res = next((v for v in res.values() if isinstance(v, list)), [])
        got = {int(x["n"]): str(x["answer"]) for x in res if isinstance(x, dict) and x.get("n") is not None and x.get("answer")}
        for r in miss:
            if r["n"] in got:
                q("update iq set ans=? where course_id=? and n=?", (got[r["n"]], c["id"], r["n"])); r["ans"] = got[r["n"]]
    if any(not (r["ans"] or "").strip() for r in rows): raise RuntimeError("AI returned incomplete answers")
    return {"title": f"Important questions · Day {n}", "intro": "These questions are likely to come in your exam. Read each model answer, understand the idea, then close the book and write it in your own words. Tap Ask AI under any answer if something is not clear.", "questions": rows}

def lesson_for(c, d, n):
    if (c.get("qmode") or "syllabus") == "questions": return qlesson(c, d, n)
    row = q("select body from lessons where course_id=? and day=?", (c["id"], n), one=True)
    if row: return json.loads(row["body"])
    topics = json.loads(c["topics"]); focus = ", ".join(d.get("focus", []))
    L = aj(f"""Teach Day {n} of a {c['days']}-day programme: '{c['title']}' ({c['exam']}). Today's focus: {focus}. Study tip: {d.get('tip', '')}.
Topic notes: {json.dumps(topics)[:3000]}
{notes_rule(c, d.get('focus', []), 5000)}
The student's own concern: {c.get('concern') or 'none given'}
Source material from the student: {(c['src'] or '')[:6000] or 'none'}
Real-world facts found on the web about this subject (use real uses and examples from here where helpful): {(c['research'] or '')[:2500] or 'none'}
{mind(c['user_id'], c['id'])}

The student may be a COMPLETE BEGINNER who knows nothing about this topic and is studying alone. Teach from zero, like a patient teacher sitting next to them:
- Start with what the topic is in one simple line, why it matters, and where it is used in real life.
- Explain every new word in everyday language the first time it appears. No jargon without its meaning.
- Go from easy to hard, ONE idea at a time, in small steps.
- For every idea give a simple everyday ANALOGY an Indian student relates to (chai, cricket, bus, mobile recharge, kirana shop, cooking, etc).
- For every section give one worked EXAMPLE with small, friendly numbers or a real situation. For maths or numbers set "math":true and write the example in notebook style.
- Tell one COMMON MISTAKE beginners make in that section.
{DEPTH_STYLE}
Cover the WHOLE of today's focus from the beginning to depth: every sub-topic, rule, formula, type and step, with at least two examples per section. Do not leave any part of the focus half-explained.
{STYLE}
{NOTE_STYLE}
{MATH_STYLE}

Return JSON: {{"title":"","math":true or false (true if today's topic needs calculations),"intro":"3-5 simple sentences: what we learn today and why it matters","words":[{{"term":"","meaning":"one simple line"}}] (3 to 6 key words),"sections":[{{"h":"","body":"explanation written as handwritten class notes: one short idea per line, lines separated by newline characters","analogy":"everyday comparison","example":"worked example, one step per line","math":true or false,"mistake":"common beginner mistake and how to avoid it"}}] (4 to 6 sections),"recap":["",""] (4 to 6 simple points),"practice":[{{"q":"a question to try","answer":"full solution written step by step"}}] (3 questions, easy to medium)}}""", 9000)
    q("insert into lessons(course_id,day,body) values(?,?,?) on conflict(course_id,day) do update set body=excluded.body", (c["id"], n, json.dumps(L)))
    return L

def day_plan(c, n):
    d = next((x for x in json.loads(c["plan"]) if int(x.get("day", 0)) == n), None)
    if not d: abort(404)
    return d

@app.route("/course/<int:cid>/day/<int:n>")
@paid
def day(cid, n):
    c = get_course(cid); d = day_plan(c, n)
    try: L = lesson_for(c, d, n)
    except Exception as e:
        flash(f"Could not prepare this lesson ({str(e)[:120]}). Please try again.", "err"); return redirect(url_for("course", cid=cid))
    touch(c, n)
    chats = q("select role,msg from chats where course_id=? and day=? order by id", (cid, n))
    done = bool(q("select 1 from progress where course_id=? and day=?", (cid, n), one=True))
    return render_template("day.html", c=c, d=d, n=n, L=L, chats=chats, done=done, last=len(json.loads(c["plan"])))

@app.route("/course/<int:cid>/day/<int:n>/refresh", methods=["POST"])
@paid
def day_refresh(cid, n):
    c = get_course(cid); d = day_plan(c, n)
    if (c.get("qmode") or "syllabus") == "questions":
        q("update iq set ans='' where course_id=? and n = any(?)", (cid, [int(x) for x in d.get("qs", [])]))
    q("delete from lessons where course_id=? and day=?", (cid, n))
    flash("Writing a fresh, simpler explanation for you…", "ok"); return redirect(url_for("day", cid=cid, n=n))

@app.route("/course/<int:cid>/day/<int:n>/ask", methods=["POST"])
@paid
def ask(cid, n):
    c = get_course(cid); d = day_plan(c, n)
    question = request.form.get("question", "").strip(); ctx = request.form.get("context", "").strip()[:1500]
    back = url_for("day", cid=cid, n=n) + "#chat"
    imgs, err = images_from(request.files.getlist("note"))
    if err: flash(err, "err"); return redirect(back)
    if not question and not imgs:
        flash("Type your doubt or upload a photo of your handwritten note.", "err"); return redirect(back)
    L = lesson_for(c, d, n)
    hist = q("select role,msg from chats where course_id=? and day=? order by id desc limit 6", (cid, n))[::-1]
    convo = "\n".join(f"{'Student' if h['role'] == 'user' else 'Tutor'}: {h['msg']}" for h in hist)
    prompt = f"""You are tutoring a student on Day {n} of '{c['title']}'. Today's lesson:
{json.dumps(L)[:5000]}
Earlier chat:
{convo or '(none)'}
{focus_ctx(me(), cid, n)}
{mind(c['user_id'], cid)}
{('The student is asking about this exact part: ' + ctx) if ctx else ''}
Student's doubt: {question or 'Please read my handwritten note and clarify my doubt.'}
{'The student attached a photo of their handwritten note. Read it carefully, say what you understood, and if a word or line is unclear, ask them to write it more clearly.' if imgs else ''}
Explain like a patient teacher to a beginner: simple words, everyday examples, tied to today's topic.
{DEPTH_STYLE}
{NOTE_STYLE}
{STYLE}
{MATH_STYLE}
{LINK_RULE}
{SHORT_RULE}"""
    try: a = ai(prompt, 5500, imgs or None) + src_footer(me(), cid)
    except Exception as e:
        flash(f"AI error ({str(e)[:120]}).", "err"); return redirect(back)
    tag = ("📌 " + ctx[:70].replace("\n", " ") + "…\n") if ctx else ""
    q("insert into chats(course_id,day,role,msg) values(?,?,?,?)", (cid, n, "user", tag + (question or "Please check my handwritten note.") + (" 📎 [handwritten note attached]" if imgs else "")))
    q("insert into chats(course_id,day,role,msg) values(?,?,?,?)", (cid, n, "ai", a))
    flash("Answer added below in the Doubts section.", "ok")
    return redirect(back)

@app.route("/course/<int:cid>/day/<int:n>/done", methods=["POST"])
@paid
def day_done(cid, n):
    c = get_course(cid); day_plan(c, n)
    if request.form.get("undo"): q("delete from progress where course_id=? and day=?", (cid, n))
    else:
        q("insert into progress(course_id,day) values(?,?) on conflict do nothing", (cid, n)); flash(f"Day {n} completed. Great work!", "ok")
        if n < len(json.loads(c["plan"])): return redirect(url_for("course", cid=cid))
    return redirect(url_for("course", cid=cid))
