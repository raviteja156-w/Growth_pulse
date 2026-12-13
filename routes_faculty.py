"""Faculty: classes, class codes, subjects, semester and class announcements.
Split out of app.py (Phase 9); URLs and endpoint names are unchanged."""
import academics as ac
import dash
import hashlib
import identity
import json
import notifications as nt
import re
from flask import abort, flash, redirect, render_template, request, url_for
from core import MAX_DEVICES, app, faculty_only, me, new_class_code, note_fail, q, subjects_of, throttled

# ---------------- faculty: courses, subjects, class codes ----------------
def class_blocks(f):
    out = []
    for i in sorted({int(m.group(1)) for k in f.keys() for m in [re.fullmatch(r"course_(\d+)", k)] if m}):
        course = f.get(f"course_{i}", "").strip()[:100]; subs = []
        pid = f.get(f"program_{i}", type=int); sem = f.get(f"sem_{i}", type=int)
        p = ac.program(pid) if pid else None
        if not p or not p["active"]: pid = sem = None
        elif not sem or not 1 <= sem <= (p["years"] or 3) * 2: sem = 1
        for sname in f.getlist(f"subjects_{i}"):
            sname = sname.strip()[:100]
            if sname and sname.lower() not in [x.lower() for x in subs]: subs.append(sname)
        if pid and not subs: subs = [s["name"] for s in ac.subjects(pid, sem, active_only=True)]      # programme picked: default to its semester subjects
        if pid and not course: course = "%s · Semester %d" % (p["short"] or p["name"], sem)
        if course or subs: out.append(dict(course=course, subjects=subs[:30], program_id=pid, semester=sem))
    return out

def class_form_data():
    return dict(progs=[dict(id=p["id"], name=p["name"], years=p["years"]) for p in ac.programs(active_only=True)], cat=ac.catalog())

def my_classes(u, full=True):
    """The teacher's classes with subjects and programme; full adds the students."""
    cls = q("select c.*, (select count(*) from users s where s.class_id=c.id and s.role='student') as n from classes c where c.faculty_id=? order by c.id", (u["id"],))
    studs = q("select class_id,name,email,phone,last_seen from users where role='student' and class_id in (select id from classes where faculty_id=?) order by name", (u["id"],)) if full and cls else []
    return [dict(c, subs=subjects_of(c), info=ac.class_info(c), students=[s for s in studs if s["class_id"] == c["id"]]) for c in cls]

@app.route("/faculty")
@faculty_only
def faculty_home():
    u = me(); cls = my_classes(u, full=False)
    if not cls:
        flash("Welcome! First add the class you teach and your subjects. You will get a class code for your students.", "ok"); return redirect(url_for("faculty_class_new"))
    hr = q("select extract(hour from localtimestamp)::int h", one=True)["h"]
    return render_template("faculty.html", d=dash.faculty(u, cls), daypart="morning" if hr < 12 else "afternoon" if hr < 17 else "evening", classes=cls)

@app.route("/faculty/classes")
@faculty_only
def faculty_classes():
    u = me()
    notes = q("""select n.id,n.class_id,n.title,n.created,n.important,
                 (select count(*) from users s where s.class_id=n.class_id and (s.notif_read_before >= n.created
                    or exists (select 1 from notification_reads r where r.notification_id=n.id and r.user_id=s.id))) as reads
                 from notifications n where n.created_by=? and (n.expires is null or n.expires > localtimestamp) order by n.id desc limit 30""", ("faculty #%s" % u["id"],))
    return render_template("faculty_classes.html", classes=my_classes(u), notes=notes)

@app.route("/faculty/account")
@faculty_only
def faculty_account():
    u = me(); devs = q("select id,label,last_seen,device_id from devices where user_id=? order by id", (u["id"],))
    return render_template("faculty_account.html", devs=devs, cur=request.cookies.get("gp_dev"), maxdev=MAX_DEVICES, codes_left=identity.codes_left(u["id"]))

@app.route("/faculty/class/new", methods=["GET", "POST"])
@faculty_only
def faculty_class_new():
    u = me(); blocks = [dict(course="", subjects=[""])]
    if request.method == "POST":
        blocks = class_blocks(request.form); bad = next((b for b in blocks if not b["course"] or not b["subjects"]), None)
        if not blocks or bad: flash("For every class, type the class name and at least one subject.", "err")
        else:
            codes = []
            for b in blocks:
                code = new_class_code(); ncid = q("insert into classes(faculty_id,course,subjects,code) values(?,?,?,?)", (u["id"], b["course"], json.dumps(b["subjects"]), code), rid=True)
                if b.get("program_id"): ac.link_class(ncid, b["program_id"], b["semester"], b["subjects"])
                codes.append(f"{b['course']}: {code}")
            flash("Class code created: " + "; ".join(codes) + ". Share it with your students.", "ok"); return redirect(url_for("faculty_classes"))
    return render_template("faculty_class.html", blocks=blocks, edit=None, **class_form_data())

@app.route("/faculty/class/<int:cid>/joining", methods=["POST"])
@faculty_only
def faculty_class_joining(cid):
    """Open or close the class code for NEW students (students already in the class are not affected)."""
    u = me(); c = q("select * from classes where id=? and faculty_id=?", (cid, u["id"]), one=True)
    if not c: abort(404)
    q("update classes set active=not coalesce(active,true) where id=?", (cid,))
    flash("Class code closed: no new students can join." if c.get("active") is not False else "Class code open again for new students.", "ok")
    return redirect(url_for("faculty_classes"))

@app.route("/faculty/class/<int:cid>", methods=["GET", "POST"])
@faculty_only
def faculty_class_edit(cid):
    u = me(); c = q("select * from classes where id=? and faculty_id=?", (cid, u["id"]), one=True)
    if not c: abort(404)
    blocks = [dict(course=c["course"], subjects=subjects_of(c) or [""], program_id=c.get("program_id"), semester=c.get("semester"))]
    if request.method == "POST":
        blocks = class_blocks(request.form)[:1]
        if not blocks or not blocks[0]["course"] or not blocks[0]["subjects"]: flash("Type the class name and at least one subject.", "err")
        else:
            q("update classes set course=?, subjects=? where id=?", (blocks[0]["course"], json.dumps(blocks[0]["subjects"]), cid))
            ac.link_class(cid, blocks[0].get("program_id"), blocks[0].get("semester"), blocks[0]["subjects"])
            flash("Class updated. The class code stays the same.", "ok")
            return redirect(url_for("faculty_classes"))
    return render_template("faculty_class.html", blocks=blocks, edit=c, **class_form_data())

@app.route("/faculty/class/<int:cid>/semester", methods=["POST"])
@faculty_only
def faculty_class_semester(cid):
    """Move the whole class to the next semester: one update, every student follows."""
    u = me(); c = q("select * from classes where id=? and faculty_id=?", (cid, u["id"]), one=True)
    if not c: abort(404)
    new = ac.next_semester(cid)
    if not new: flash("This class is already in its last semester, or has no course chosen.", "err"); return redirect(url_for("faculty_classes"))
    info = ac.class_info(dict(c, semester=new))
    nt.notify("Your class moved to Semester %d" % new, "Your subjects for Semester %d are now on your home page." % new, kind="class", audience="class",
              class_id=cid, link="/dashboard", dedupe_key="sem:%d:%d" % (cid, new), days=14)
    flash("%s moved to Semester %d, Year %d. Check the subjects you teach this semester, then save." % (c["course"], new, info["year"] if info else (new + 1) // 2), "ok")
    return redirect(url_for("faculty_class_edit", cid=cid))

@app.route("/faculty/class/<int:cid>/announce", methods=["POST"])
@faculty_only
def faculty_announce(cid):
    u = me(); c = q("select * from classes where id=? and faculty_id=?", (cid, u["id"]), one=True)
    if not c: abort(404)
    f = request.form; title = f.get("title", "").strip()
    if not title: flash("Type a title for the message.", "err"); return redirect(url_for("faculty_classes"))
    key = "ann|%s" % u["id"]
    if throttled(key, 10, 3600): flash("You can send 10 messages in one hour. Please wait a little.", "err"); return redirect(url_for("faculty_classes"))
    note_fail(key)
    nid = nt.notify(title, f.get("body", ""), kind="class", audience="class", class_id=cid, important=bool(f.get("important")),
                    days=int(f.get("days") or 14) if (f.get("days") or "14").isdigit() else 14, created_by="faculty #%s" % u["id"],
                    dedupe_key="fac:%s:%s" % (cid, hashlib.sha1((title + f.get("body", "")).encode()).hexdigest()[:16]))
    flash("Message sent to %s." % c["course"] if nid else "This message was already sent.", "ok" if nid else "err")
    return redirect(url_for("faculty_classes") + "#c%d" % cid)

@app.route("/faculty/notice/<int:nid>/delete", methods=["POST"])
@faculty_only
def faculty_notice_delete(nid):
    u = me(); q("delete from notifications where id=? and created_by=?", (nid, "faculty #%s" % u["id"]))
    flash("Message removed.", "ok"); return redirect(url_for("faculty_classes"))
