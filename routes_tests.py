"""Tests (MCQ and descriptive), previous-year papers, analysis, retraining and doubts.
Split out of app.py (Phase 9); URLs and endpoint names are unchanged."""
import ai_gateway as gw
import json
import security as sec
from concurrent.futures import ThreadPoolExecutor
from flask import flash, redirect, render_template, request, session, url_for
from core import app, class_of, me, paid, q, text_from
from ai_content import DEPTH_STYLE, MATH_STYLE, NOTE_STYLE, STYLE, ai, aj, build_pyq, cached_tutor, focus_ctx, images_from, mind, notes_rule, pyq_links, pyq_list, pyq_meta, pyq_pick, pyq_prompt, pyq_tag, qctx, qplan, src_footer, stats, touch, tutor
from routes_study import get_course

@app.route("/test/<int:cid>")
@paid
def test(cid):
    c = get_course(cid); touch(c)
    return render_template("test_choose.html", c=c, pcount=len(pyq_list(c)), pmeta=pyq_meta(c))

@app.route("/course/<int:cid>/pyq")
@paid
def pyq_page(cid):
    c = get_course(cid); touch(c); items = pyq_list(c)
    for i in items: i["links"] = pyq_links(c, i)
    years = sorted({i["year"] for i in items if i.get("year")}, reverse=True)
    return render_template("pyq.html", c=c, items=items, meta=pyq_meta(c), years=years)

@app.route("/course/<int:cid>/pyq/refresh", methods=["POST"])
@paid
def pyq_refresh(cid):
    """Search the websites again for previous-year papers (also for plans built before this feature existed)."""
    c = get_course(cid); u = me(); cls = class_of(u)
    pq, pm = build_pyq(c["track"], c["title"], cls["course"] if cls else "", c["exam"], json.loads(c["topics"] or "[]"), "")
    if not pm: flash("Could not search for previous-year papers right now. Please try again in a minute.", "err")
    else:
        q("update courses set pyq=?, pyq_meta=? where id=?", (pq, pm, cid))
        flash(f"📜 {len(json.loads(pq)) if pq else 0} previous-year questions found." if pq else "No previous-year papers could be found online for this subject.", "ok" if pq else "err")
    return redirect(url_for("pyq_page", cid=cid))

@app.route("/test/<int:cid>/mcq")
@paid
def test_mcq(cid):
    c = get_course(cid); picked = pyq_pick(c, 6)
    try:
        t = aj(f"""Write 10 multiple-choice questions for '{c['title']}' ({c['exam']}). Topics: {c['topics'][:5000]}.
{pyq_prompt(picked)}
{'Use ALL of the real previous-year questions above as MCQs (keep their meaning, write 4 good options) and set "pyq_id" to the id of each one. Write the remaining questions yourself with "pyq_id": null.' if picked else ''}
Questions that are frequently asked in real exams (found online, use these as a guide for style and difficulty): {(c['research'] or '')[:2500] or 'none'}
{qctx(c)}
{notes_rule(c, [t.get('name', '') for t in json.loads(c['topics'] or '[]')][:8], 3000)}
{mind(session['uid'], cid)} Ask more questions on weak topics and on high-importance topics.
{STYLE}
Return JSON list: [{{"topic":"","q":"","options":["","","",""],"answer":0-3,"why":"short, simple explanation; for maths show the working line by line","pyq_id":null}}]""")
        t = pyq_tag(c, t, picked)
    except Exception as e:
        flash(f"Could not generate the test ({e}).", "err"); return redirect(url_for("course", cid=cid))
    q("update courses set test=? where id=?", (json.dumps(t), cid))
    return render_template("test.html", c=c, qs=t)

@app.route("/test/<int:cid>/descriptive")
@paid
def test_desc(cid):
    c = get_course(cid); qs = json.loads(c["dtest"] or "[]")
    if request.args.get("fresh") or not qs:
        picked = pyq_pick(c, 5)
        try:
            qs = aj(f"""Write 5 descriptive (written-answer) questions for '{c['title']}' ({c['exam']}). Topics: {c['topics'][:5000]}.
{pyq_prompt(picked)}
{'Use the real previous-year questions above as the questions (keep the wording and meaning exactly) and set "pyq_id" to the id of each. Only if fewer than 5 are given, write the rest yourself with "pyq_id": null.' if picked else ''}
Questions that are frequently asked in real exams (found online, use these as a guide for style and difficulty): {(c['research'] or '')[:2500] or 'none'}
{qctx(c)}
If important questions are given above, use five of them (weak topics first) as the questions.
{mind(session['uid'], cid)} Ask more on weak and high-importance topics.
If the subject is mathematical or numerical, write problems to solve step by step and set "kind":"math"; otherwise "kind":"theory".
Return JSON list: [{{"topic":"","kind":"math or theory","q":"","key_points":["",""],"model_answer":"","pyq_id":null}}] (key_points and model_answer are for grading only)""", 5000)
            qs = pyq_tag(c, qs, picked)
        except Exception as e:
            flash(f"Could not generate the test ({e}).", "err"); return redirect(url_for("test", cid=cid))
        q("update courses set dtest=? where id=?", (json.dumps(qs), cid))
    return render_template("desc.html", c=c, qs=qs)

def grade(x, typed, imgs):
    math = x.get("kind") == "math"
    p = f"""You are a strict but fair examiner. Question (10 marks): {x['q']}
Hidden marking guide - key points: {x.get('key_points')}. Model answer: {x.get('model_answer')}
Student's typed answer: {typed or '(none)'}
{'The student also attached photo(s) of their handwritten answer. Read them carefully.' if imgs else ''}
{'This is a maths problem: check every step and the final answer. Mark it "correct" only if both method and final answer are right.' if math else ''}
If the handwriting is too unclear to read reliably, set "readable":false and do not grade.
{STYLE}
{MATH_STYLE if math else ''}
Return JSON only: {{"readable":true,"verdict":"correct or partially correct or incorrect","score":0-10,"feedback":"2-4 simple sentences to the student: what is right and what is wrong","fix":"{'start with [MATHS] on the first line, then the correct solution in notebook style' if math else 'the correct approach or answer in brief'}"}}"""
    try: d = aj(p, 900, imgs or None)
    except Exception as e:
        return dict(status="error", score=0, verdict="", feedback=f"Could not check this answer right now ({str(e)[:100]}). Please try again.", fix="")
    if d.get("readable") is False:
        return dict(status="unreadable", score=0, verdict="", feedback="I could not read this clearly. Please write clearly in dark ink on plain paper, good light, whole page in the photo, and upload again.", fix="")
    try: sc = max(0, min(10, int(float(d.get("score", 0)))))
    except Exception: sc = 0
    return dict(status="graded", score=sc, verdict=str(d.get("verdict", "")), feedback=d.get("feedback", ""), fix=d.get("fix", ""))

@app.route("/test/<int:cid>/descriptive/submit", methods=["POST"])
@paid
def submit_desc(cid):
    c = get_course(cid); qs = json.loads(c["dtest"] or "[]")
    if not qs: return redirect(url_for("test", cid=cid))
    jobs = []
    for i, x in enumerate(qs):
        imgs, err = images_from(request.files.getlist(f"f{i}"))
        jobs.append((x, request.form.get(f"t{i}", "").strip(), imgs, err))
    def run(j):
        x, typed, imgs, err = j
        if err: return dict(status="error", score=0, verdict="", feedback=err, fix="")
        if not typed and not imgs: return dict(status="skipped", score=0, verdict="", feedback="Not attempted.", fix="")
        return grade(x, typed, imgs)
    with ThreadPoolExecutor(3) as ex: res = list(ex.map(run, jobs))
    agg = {}; review = []
    for (x, *_), r in zip(jobs, res):
        review.append(dict(q=x["q"], topic=x["topic"], kind=x.get("kind"), **r))
        if r["status"] in ("graded", "skipped"):
            t = agg.setdefault(x["topic"], [0, 0]); t[0] += r["score"]; t[1] += 10
    for t, (sc, n) in agg.items(): q("insert into results(course_id,topic,correct,total) values(?,?,?,?)", (cid, t, sc, n))
    score = sum(v[0] for v in agg.values()); out_of = sum(v[1] for v in agg.values())
    coach = ""
    if agg:
        try: coach = ai(f"""Student scored {score}/{out_of} on a written test for '{c['title']}'. Per topic (marks, out of): {agg}. Examiner feedback: {[r['feedback'][:120] for r in review]}.
{mind(session['uid'], cid)} Give a short analysis: strengths, weaknesses, and a clear what-to-do-next list. Plain text, max 150 words.""", 800, task="summary")
        except Exception: coach = "Review the feedback below and practise your weakest topics again."
        q("update courses set coach=? where id=?", (coach, cid))
    return render_template("desc_result.html", c=c, review=review, score=score, out_of=out_of, coach=coach)

@app.route("/test/<int:cid>/submit", methods=["POST"])
@paid
def submit(cid):
    c = get_course(cid); qs = json.loads(c["test"] or "[]"); agg = {}; review = []
    for i, x in enumerate(qs):
        a = request.form.get(f"a{i}"); ok = a is not None and int(a) == int(x["answer"])
        t = agg.setdefault(x["topic"], [0, 0]); t[0] += ok; t[1] += 1
        review.append(dict(x, picked=a, ok=ok))
    for t, (ok, n) in agg.items(): q("insert into results(course_id,topic,correct,total) values(?,?,?,?)", (cid, t, ok, n))
    score = sum(v[0] for v in agg.values())
    try:
        coach = ai(f"""Student scored {score}/{len(qs)} on '{c['title']}'. Per topic (correct,total): {agg}. Overall weak areas: {stats(cid)[:5]}.
{mind(session['uid'])} Give a short analysis: strengths, weaknesses, mind-set advice, and a clear what-to-do-next list. Plain text, max 180 words.""", 800, task="summary")
    except Exception: coach = "Review the wrong answers below and retrain on your weakest topics."
    q("update courses set coach=? where id=?", (coach, cid))
    flash(f"Test submitted. You scored {score}/{len(qs)}.", "ok")
    return render_template("analysis.html", c=c, st=stats(cid), review=review, score=score, n=len(qs), coach=coach)

@app.route("/analysis/<int:cid>")
@paid
def analysis(cid):
    c = get_course(cid); touch(c)
    return render_template("analysis.html", c=c, st=stats(cid), review=[], score=None, n=0, coach=c["coach"])

@app.route("/retrain/<int:cid>", methods=["POST"])
@paid
def retrain(cid):
    c = get_course(cid)
    if (c.get("qmode") or "syllabus") == "questions":
        weak = [t for t, p in stats(cid) if p < 70]
        rows = sorted(q("select n,topic from iq where course_id=? order by n", (cid,)), key=lambda r: (r["topic"] not in weak, r["n"]))
        plan = qplan(rows, c["days"])
        q("update courses set plan=?, days=? where id=?", (json.dumps(plan), len(plan), cid))
        flash("Questions re-ordered: your weak topics now come first.", "ok"); return redirect(url_for("course", cid=cid))
    try:
        d = aj(f"""Re-plan the remaining study for '{c['title']}' over {c['days']} days. Topics: {c['topics'][:4000]}.
{mind(session['uid'], cid)} Give weak topics more days and revision. Return JSON: {{"plan":[{{"day":1,"focus":["topic"],"tip":""}}]}}""")
        q("update courses set plan=? where id=?", (json.dumps(d["plan"]), cid)); q("delete from lessons where course_id=?", (cid,)); flash("Plan retrained around your weak topics.", "ok")
    except Exception as e: flash(f"Retraining failed ({e}).", "err")
    return redirect(url_for("course", cid=cid))

@app.route("/doubt", methods=["GET", "POST"])
@paid
def doubt():
    u = me(); question = ""
    if request.method == "POST":
        doc = text_from(request.files.get("file"))
        imgs, err = images_from(request.files.getlist("note"))
        question = request.form.get("question", "").strip()
        if err: flash(err, "err")
        elif not question and not imgs: flash("Type your doubt or upload a photo of your handwritten note.", "err")
        else:
            try:
                if imgs or doc or len(question) < 6:      # photos / files can hold personal work: never shared, answered personally
                    ans = tutor(question, doc=doc, imgs=imgs, focus=focus_ctx(u)) + src_footer(u)
                else:
                    base, hit = cached_tutor(u, question); ans = base + src_footer(u)
                    if hit: flash("⚡ Answered instantly from the shared answer library (no AI wait).", "ok")
                q("insert into doubts(user_id,question,answer) values(?,?,?)",
                  (u["id"], (question or "Handwritten note") + (" 📎" if imgs else ""), ans))
                return redirect(url_for("doubt") + "#answers")
            except Exception as e: flash(f"AI error ({str(e)[:150]}).", "err")
    hist = q("""select question,answer,created,greatest(0, extract(epoch from (created + interval '24 hours' - localtimestamp)))::int as left_s
                from doubts where user_id=? and created > localtimestamp - interval '24 hours' order by id desc limit 15""", (u["id"],))
    return render_template("doubt.html", hist=hist, question=question)

@app.route("/ask-ai", methods=["POST"])
@paid
def ask_ai():
    """'Ask AI' button under any explanation, question or test result."""
    u = me(); ctx = request.form.get("context", "").strip()[:1500]; question = request.form.get("question", "").strip()
    back = sec.safe_back(url_for("doubt"))
    imgs, err = images_from(request.files.getlist("note"))
    if err: flash(err, "err"); return redirect(back)
    if not question and not imgs:
        flash("Type your question or upload a photo of your handwritten note.", "err"); return redirect(back)
    try:
        if imgs or not question: ans = tutor(question, ctx=ctx, imgs=imgs, focus=focus_ctx(u)) + src_footer(u)
        else:
            base, hit = cached_tutor(u, question, ctx); ans = base + src_footer(u)
            if hit: flash("⚡ Answered instantly from the shared answer library.", "ok")
    except Exception as e:
        flash(f"AI error ({str(e)[:150]}).", "err"); return redirect(back)
    tag = ("📌 " + ctx[:90].replace("\n", " ") + "… → ") if ctx else ""
    q("insert into doubts(user_id,question,answer) values(?,?,?)", (u["id"], tag + (question or "Handwritten note") + (" 📎" if imgs else ""), ans))
    flash("Your answer is ready. It is saved here in Doubts.", "ok")
    return redirect(url_for("doubt") + "#answers")

@app.route("/course/<int:cid>/explain")
@paid
def explain(cid):
    """Explain any specific topic or question in handwritten notes (cached)."""
    c = get_course(cid); t = request.args.get("t", "").strip()[:300]
    if not t: return redirect(url_for("course", cid=cid))
    touch(c)
    key = t.lower(); row = q("select body from topicx where course_id=? and key=?", (cid, key), one=True)
    fresh = bool(request.args.get("fresh"))
    shareable = not (c.get("concern") or "").strip()      # a personal concern makes the explanation personal: keep it out of the shared library
    cls = class_of(me()); subj = gw.norm_subject(c["title"], cls["course"] if cls else "", c["exam"])
    shared = gw.cache_get("explain", subj, t) if (shareable and not row and not fresh) else None
    if row and not fresh: body = row["body"]
    elif shared:
        body = shared; q("insert into topicx(course_id,key,body) values(?,?,?) on conflict(course_id,key) do update set body=excluded.body", (cid, key, body))
    else:
        try:
            body = ai(f"""Teach this to a student preparing for '{c['title']}' ({c['exam']}): "{t}".
Source material from the student (may be empty): {(c['src'] or '')[:5000]}
{notes_rule(c, [t], 4000)}
{'' if shareable else mind(c['user_id'], cid)}
If it is a question, write the complete model answer the student can learn and write in the exam. If it is a topic, teach it from zero to full depth.
{DEPTH_STYLE}
{NOTE_STYLE}
{STYLE}
{MATH_STYLE}""", 5500)
        except Exception as e:
            flash(f"Could not explain this right now ({str(e)[:120]}). Please try again.", "err"); return redirect(url_for("course", cid=cid))
        q("insert into topicx(course_id,key,body) values(?,?,?) on conflict(course_id,key) do update set body=excluded.body", (cid, key, body))
        if shareable: gw.cache_put("explain", subj, t, body)
    return render_template("explain.html", c=c, t=t, body=body)
