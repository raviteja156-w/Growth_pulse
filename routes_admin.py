"""Hidden admin: payments, users, purge, settings, AI gateway, notifications, academics and audit log.
Split out of app.py (Phase 9); URLs and endpoint names are unchanged."""
import semester as se
import academics as ac
import analytics as an
import core
import file_vault as fv
import jobs
import ai_gateway as gw
import hmac
import twofa
import storage_manager as sm
import io
import notes_generator as ng
import notifications as nt
import os
import psycopg2, psycopg2.extras, psycopg2.pool
import re
import security as sec
import time
from flask import Response, abort, flash, redirect, render_template, request, session, url_for
from core import ADMIN_HOURS, ADMIN_IDLE_MIN, ADMIN_PATH, PLAN_DAYS, PRICE, admin_alert, admin_close, admin_hash, admin_open, admin_required, app, client_ip, is_admin, make_pw, note_fail, q, send_mail, subjects_of, temp_password, throttled
from ai_content import ai, find_notes, find_pyq
from routes_account import EMAIL_RE, pay_cfg

# ---- hidden admin: secret login link (ADMIN_PATH) -> password -> authenticator-app code (2FA) ----
def _totp_secret():
    env = os.getenv("ADMIN_TOTP_SECRET", "").replace(" ", "")
    if env: return env
    r = q("select val from settings where key='admin_totp'", one=True)
    return (r["val"] or "") if r else ""
def _last_step():
    r = q("select val from settings where key='admin_totp_step'", one=True)
    return int(r["val"]) if r and (r["val"] or "").isdigit() else 0
def _setting(key, val): q("insert into settings(key,val) values(?,?) on conflict(key) do update set val=excluded.val", (key, str(val)))
def admin_code_ok(code):
    """Check a fresh authenticator code (also used to confirm dangerous actions). Each code works once."""
    st = twofa.verify(_totp_secret(), code, _last_step())
    if st: _setting("admin_totp_step", st)
    return bool(st)

def adminlogin():
    key = "admin|" + client_ip(); ckey = "admin2fa"      # wrong codes are counted for all addresses together: only someone who has the password gets that far
    pw_ok = time.time() - session.get("admin_pw", 0) < 300            # 5 minutes to enter the code after the password
    if request.method == "POST":
        if throttled(key, 5, 900) or ("code" in request.form and throttled(ckey, 10, 3600)):
            flash("Too many wrong attempts. Please wait 15 minutes.", "err"); return redirect(url_for("adminlogin"))
        if "code" in request.form:
            if not pw_ok: flash("Please enter your username and password again.", "err"); return redirect(url_for("adminlogin"))
            secret = _totp_secret(); enrolling = not secret
            st = twofa.verify(secret or session.get("admin_enrol", ""), request.form.get("code"), _last_step())
            if st:
                if enrolling: _setting("admin_totp", session["admin_enrol"]); sec.audit("admin_2fa_enrolled", actor="admin", role="admin")
                _setting("admin_totp_step", st)
                for k in ("admin_pw", "admin_enrol", "csrf"): session.pop(k, None)
                admin_open()
                sec.audit("admin_login", detail="ok (2FA)", actor="admin", role="admin")
                admin_alert("GrowthPulse: admin signed in", "The admin account was opened just now from %s (%s).\n\nIf this was not you, change ADMIN_PASS on Render at once. That logs out every admin." % (client_ip(), core.device_label()))
                if len(os.getenv("ADMIN_PASS", "")) < 12: flash("Your admin password is short. Set a longer ADMIN_PASS (12+ characters) on Render.", "err")
                return redirect(url_for("admin"))
            note_fail(key); note_fail(ckey); sec.audit("admin_2fa_failed", actor="unknown", role="guest")
            flash("Wrong or already-used code. Enter the current 6-digit code from your authenticator app.", "err"); return redirect(url_for("adminlogin"))
        user, pw = request.form.get("u", ""), request.form.get("p", "")
        ok = hmac.compare_digest(user.encode(), os.getenv("ADMIN_USER", "").encode()) and hmac.compare_digest(pw.encode(), os.getenv("ADMIN_PASS", "").encode())
        if ok and os.getenv("ADMIN_USER") and os.getenv("ADMIN_PASS"):
            session["admin_pw"] = time.time()
            if os.getenv("ADMIN_2FA_RESET") == "1" and not os.getenv("ADMIN_TOTP_SECRET") and q("select 1 from settings where key='admin_totp'", one=True):
                q("delete from settings where key in ('admin_totp','admin_totp_step')"); session.pop("admin_enrol", None)
                sec.audit("admin_2fa_reset", actor="admin", role="admin")
                flash("Two-factor was reset (ADMIN_2FA_RESET=1). Scan the new code now, then REMOVE ADMIN_2FA_RESET on Render.", "err")
            return redirect(url_for("adminlogin"))
        note_fail(key); sec.audit("admin_login_failed", detail="user=" + user[:40], actor="unknown", role="guest")
        flash("Invalid admin credentials.", "err"); return redirect(url_for("adminlogin"))
    if pw_ok:
        if _totp_secret(): return render_template("adminlogin.html", stage="code")
        s_ = session.get("admin_enrol") or twofa.new_secret(); session["admin_enrol"] = s_
        uri = twofa.uri(s_, os.getenv("ADMIN_USER", "admin"))
        return render_template("adminlogin.html", stage="enrol", secret=s_, qr=twofa.qr_svg(uri), uri=uri)
    return render_template("adminlogin.html", stage="password")
app.add_url_rule("/" + ADMIN_PATH, "adminlogin", adminlogin, methods=["GET", "POST"])

# ---- fresh start: wipe all data (kept: settings incl. payment QR + 2FA, AI model list, the security audit log) ----
KEEP_TABLES = {"settings", "ai_models", "audit_log", "admin_sessions"}
RESET_PHRASE = "DELETE EVERYTHING"
@app.route("/admin/reset", methods=["GET", "POST"])
def admin_reset():
    if not is_admin(): abort(404)
    tables = [r["table_name"] for r in q("select table_name from information_schema.tables where table_schema='public' and table_type='BASE TABLE' order by table_name")]
    wipe = [t for t in tables if t not in KEEP_TABLES]
    if request.method == "POST":
        if request.form.get("phrase", "").strip() != RESET_PHRASE: flash(f"Type {RESET_PHRASE} exactly to confirm.", "err"); return redirect(url_for("admin_reset"))
        if not admin_code_ok(request.form.get("code")): flash("Wrong or already-used authenticator code.", "err"); return redirect(url_for("admin_reset"))
        counts = {t: q(f'select count(*) n from "{t}"', one=True)["n"] for t in wipe}
        gone = fv.delete_all() + sm.delete_all()                                            # uploaded files in Supabase Storage first (the list lives in `files`)
        if wipe: q("truncate " + ", ".join(f'"{t}"' for t in wipe) + " restart identity cascade")
        admin_alert("GrowthPulse: all data was deleted", "The admin used Fresh start from %s." % client_ip())
        sec.audit("data_reset", detail=f"rows removed: {sum(counts.values())} in {len(wipe)} tables; storage files: {gone}", actor="admin", role="admin")
        for k in list(session.keys()):
            if k not in ("admin", "admin_at", "admin_tok", "csrf"): session.pop(k, None)
        flash(f"Fresh start done: {sum(counts.values())} rows removed from {len(wipe)} tables. Settings, AI models and the audit log were kept.", "ok")
        return redirect(url_for("admin"))
    counts = {t: q(f'select count(*) n from "{t}"', one=True)["n"] for t in wipe}
    return render_template("admin_reset.html", counts=counts, keep=sorted(KEEP_TABLES), phrase=RESET_PHRASE)

USERS_PER_PAGE = 50

@app.route("/admin")
def admin():
    if not is_admin(): abort(404)
    paid_n = q("select count(*) n from payments where status='approved'", one=True)["n"]
    money = q("select coalesce(sum(amount),0) total, coalesce(sum(amount) filter (where decided >= date_trunc('month', localtimestamp)),0) this_month from payments where status='approved'", one=True)
    subs = q("select count(*) filter (where access='paid' and paid_until > localtimestamp) active, count(*) filter (where pay_status='expired') expired from users where coalesce(role,'student')='student'", one=True)
    pend_n = q("select count(*) n from payments where status='pending'", one=True)["n"]
    st = q("""select count(*) total, count(*) filter (where pay_status='approved') active, count(*) filter (where access='free') free,
              count(*) filter (where suspended) susp, count(*) filter (where last_seen > localtimestamp - interval '10 minutes') online from users""", one=True)
    pending_fac = q("select id,name,email,phone from users where role='faculty' and verified=false order by id")
    # All users: searched on the server and shown 50 at a time, so the page stays fast with thousands of students.
    uq = request.args.get("uq", "").strip()[:80]
    where, args = "", ()
    if uq:
        pat = "%" + uq.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"   # typed % and _ match literally
        where, args = "where name ilike ? or email ilike ? or coalesce(phone,'') ilike ?", (pat, pat, pat)
    u_total = q("select count(*) n from users " + where, args, one=True)["n"]
    u_pages = max(1, -(-u_total // USERS_PER_PAGE))
    try: up = min(max(1, int(request.args.get("up", 1))), u_pages)
    except ValueError: up = 1
    users = q("""select id,name,email,phone,pay_status,access,suspended,last_seen,role,verified,paid_until,id_status,totp_on,(select count(*) from devices d where d.user_id=users.id) as dev_count,
                 (select c.course||' · '||c.code from classes c where c.id=users.class_id) as class_label,
                 coalesce(last_seen > localtimestamp - interval '10 minutes', false) as online from users """ + where +
              " order by last_seen desc nulls last, id desc limit ? offset ?", args + (USERS_PER_PAGE, (up - 1) * USERS_PER_PAGE))
    # newest 100 waiting + newest 100 decided: a long history can never push a waiting payment off the page
    ps = q("""select * from (select p.id,p.user_id,p.status,p.created,p.decided,p.amount,coalesce(p.utr,'') utr,coalesce(p.img_hash,'') img_hash,(p.img is not null) as has_img,u.name,u.email,u.phone,
              row_number() over (partition by p.status='pending' order by p.id desc) as rn from payments p join users u on u.id=p.user_id) x where rn <= 100 order by id desc""")
    pay_warnings([p for p in ps if p["status"] == "pending"])
    classes = q("""select c.id,c.course,c.code,c.subjects,f.name as fname,f.email as femail,(select count(*) from users s where s.class_id=c.id) as n
                   from classes c left join users f on f.id=c.faculty_id order by c.id desc""")
    id_wait = q("select (select count(*) from identity_docs where status='pending') + (select count(*) from totp_resets) n", one=True)["n"]
    return render_template("admin.html", sem_limits=se.limits(), id_wait=id_wait, uq=uq, up=up, u_pages=u_pages, u_total=u_total, pending_fac=pending_fac, classes=classes, cfg=pay_cfg(), ps=ps, users=users, st=st, money=money["total"], money_month=money["this_month"], subs=subs, paid_n=paid_n, pend_n=pend_n, price=PRICE)

def pay_warnings(ps):
    """Adds p["warn"]: what looks wrong about a waiting payment (the same UTR or the very same screenshot was sent before). One query for the whole list."""
    us, hs = [p["utr"] for p in ps if p["utr"]], [p["img_hash"] for p in ps if p["img_hash"]]
    old = q("select p.id, p.user_id, p.status, p.utr, p.img_hash, u.name from payments p join users u on u.id=p.user_id where p.utr = any(?) or p.img_hash = any(?) order by p.id", (us, hs)) if us or hs else []
    for p in ps:
        p["warn"] = []
        for r in old:
            if r["id"] == p["id"] or (r["user_id"] == p["user_id"] and r["status"] != "approved") or len(p["warn"]) >= 4: continue
            if p["utr"] and r["utr"] == p["utr"]: p["warn"].append("This UTR was also sent by %s (%s)." % (r["name"], r["status"]))
            if p["img_hash"] and r["img_hash"] == p["img_hash"]: p["warn"].append("The same screenshot file was also sent by %s (%s)." % (r["name"], r["status"]))

@app.route("/admin/<int:pid>/<act>", methods=["POST"])
def admin_act(pid, act):
    if not is_admin(): abort(404)
    if act in ("approve", "reject"):
        if act == "approve":      # adds the paid months after the current end date (or from today if the plan had ended)
            # ONE statement: the payment is marked and the days are added together, and only while it is still waiting. Two quick clicks can never add two months.
            try:
                p = pu = q("""with p as (update payments set status='approved', decided=localtimestamp where id=? and status='pending' returning user_id, months, amount, utr)
                              update users u set pay_status='approved', access=case when u.access='free' then 'free' else 'paid' end,
                                paid_until = greatest(coalesce(u.paid_until, localtimestamp), localtimestamp) + (? * coalesce(p.months,1) * interval '1 day')
                              from p where u.id=p.user_id returning p.user_id, p.amount, p.utr, to_char(u.paid_until,'DD Mon YYYY') d""", (pid, PLAN_DAYS), one=True)
            except psycopg2.IntegrityError:
                flash("Not approved: another payment with this UTR number was already approved.", "err"); return redirect(url_for("admin"))
        else: p = q("update payments set status='rejected', decided=localtimestamp where id=? and status='pending' returning user_id, amount, utr", (pid,), one=True)
        if not p: flash("This payment was already decided.", "err"); return redirect(url_for("admin"))
        sec.audit("payment_approved" if act == "approve" else "payment_rejected", "payment #%d, user #%s" % (pid, p["user_id"]), "₹%s, UTR %s" % (p["amount"], p["utr"] or "-"), actor="admin", role="admin")
        if act == "approve":
            nt.notify("Payment approved", "Your plan is active until %s. Thank you!" % (pu["d"] if pu else ""), kind="payment",
                      user_id=p["user_id"], link="/dashboard", dedupe_key=f"pay:{pid}")
        else:
            nt.notify("Payment not approved", "We could not verify your screenshot. Please upload a clear one on the plan page.", kind="payment",
                      user_id=p["user_id"], link="/pay", important=True, dedupe_key=f"pay:{pid}")
            q("update users set pay_status=case when coalesce(paid_until > localtimestamp, false) then 'approved' when paid_until is not null then 'expired' else 'rejected' end where id=?", (p["user_id"],))
        flash(f"Payment {act}d.", "ok")
    return redirect(url_for("admin"))

@app.route("/admin/user/<int:uid>/<act>", methods=["POST"])
def admin_user(uid, act):
    if not is_admin(): abort(404)
    sql = {"suspend": "suspended=true", "unsuspend": "suspended=false",
           "grant": "pay_status='approved', access='free', suspended=false", "revoke": "pay_status='none', access='', paid_until=null",
           "resetdevice": "device_id=''"}.get(act)
    if act == "approvefac":
        q("update users set verified=true, id_status='verified' where id=? and role='faculty'", (uid,))
        q("update identity_docs set status='verified', decided_by='admin', decided_at=localtimestamp where user_id=?", (uid,))
        nt.notify("Your faculty account is approved", "Add the course you teach and share the class code with your students.", kind="account",
                  user_id=uid, link="/faculty/class/new", dedupe_key=f"facok:{uid}")
        flash("Faculty approved. They can log in now.", "ok"); return redirect(url_for("admin") + "#faculty")
    if act == "delete":
        delete_user(uid); flash("User removed with all their data.", "ok"); return redirect(url_for("admin") + "#users")
    if act == "newpass":      # works even when email is broken: the admin sees the password and passes it on
        u = q("select name,email from users where id=?", (uid,), one=True)
        if not u: abort(404)
        pw = temp_password(); q("update users set pw=? where id=?", (make_pw(pw), uid)); q("update devices set sess_token='' where user_id=?", (uid,))
        flash(f"New password for {u['name']} ({u['email']}): {pw}  (give it to them; they should change it after login)", "ok")
        return redirect(url_for("admin") + "#users")
    if sql:
        q("update users set " + sql + " where id=?", (uid,))
        if act == "resetdevice": q("delete from devices where user_id=?", (uid,))
        flash({"suspend": "User suspended.", "unsuspend": "User un-suspended.", "grant": "Free access given.", "revoke": "Access removed.", "resetdevice": "All devices removed. The user can log in again on up to 2 devices."}[act], "ok")
    return redirect(url_for("admin") + "#users")

@app.route("/admin/viewas/<int:uid>", methods=["POST"])
def admin_viewas(uid):
    """Admin opens any student's or faculty member's dashboard without their password. Recorded in the audit log."""
    if not is_admin(): abort(404)
    u = q("select id,name,email,role from users where id=?", (uid,), one=True)
    if not u: abort(404)
    return _view_as(u)

TEST_FAC, TEST_STU = "test.faculty@growthpulse.test", "test.student@growthpulse.test"     # .test never receives mail
def test_accounts():
    """Built-in test teacher + test student (in a test class), made on first use and again after a fresh start.
    Their passwords are random and never shown: they can only be opened from the admin dashboard."""
    import json, secrets
    fac = q("select id,name,email,role from users where email=?", (TEST_FAC,), one=True)
    if not fac:
        q("insert into users(name,email,phone,pw,role,pay_status,access,verified) values('Test Faculty',?,'',?,'faculty','approved','staff',true) on conflict(email) do nothing",
          (TEST_FAC, make_pw(secrets.token_urlsafe(24))))
        fac = q("select id,name,email,role from users where email=?", (TEST_FAC,), one=True)
    cls = q("select id from classes where faculty_id=? order by id limit 1", (fac["id"],), one=True)
    if not cls:
        cid = q("insert into classes(faculty_id,course,subjects,code) values(?,?,?,?)", (fac["id"], "Test class", json.dumps(["Test subject"]), core.new_class_code()), rid=True)
    else: cid = cls["id"]
    stu = q("select id,name,email,role from users where email=?", (TEST_STU,), one=True)
    if not stu:
        q("insert into users(name,email,phone,pw,role,class_id,pay_status,access) values('Test Student',?,'',?,'student',?,'approved','free') on conflict(email) do nothing",
          (TEST_STU, make_pw(secrets.token_urlsafe(24)), cid))
        stu = q("select id,name,email,role from users where email=?", (TEST_STU,), one=True)
    return fac, stu

@app.route("/admin/viewas/test/<kind>", methods=["POST"])
def admin_viewas_test(kind):
    """One click: open the test student's or test teacher's dashboard (never a real person's)."""
    if not is_admin() or kind not in ("student", "faculty"): abort(404)
    fac, stu = test_accounts()
    return _view_as(fac if kind == "faculty" else stu)

def _view_as(u):
    for k in ("uid", "tok", "nc", "nr", "cls"): session.pop(k, None)
    session["uid"] = u["id"]; session["imp"] = True; session["imp_name"] = "%s (%s)" % (u["name"], "faculty" if u["role"] == "faculty" else "student")
    sec.audit("admin_view_as", detail="%s #%s %s" % (u["name"], u["id"], u["email"]), actor="admin", role="admin")
    resp = redirect(url_for("faculty_home") if u["role"] == "faculty" else url_for("dashboard"))
    resp.set_cookie("gp_demo", "1", max_age=365*24*3600, samesite="Lax", secure=request.is_secure)
    return resp

@app.route("/admin/viewas/stop", methods=["POST", "GET"])
def admin_viewas_stop():
    if session.get("imp"):
        sec.audit("admin_view_as_end", detail=session.get("imp_name", ""), actor="admin", role="admin")
        for k in ("uid", "imp", "imp_name", "nc", "nr"): session.pop(k, None)
    if not is_admin(): return redirect("/")
    return redirect(url_for("admin") + "#users")

@app.route("/admin/testmail", methods=["POST"])
def admin_testmail():
    """Sends a test email and shows the real result, so email problems can be found."""
    if not is_admin(): abort(404)
    to = request.form.get("to", "").strip().lower()
    if not EMAIL_RE.match(to): flash("Enter a valid email address for the test.", "err")
    else:
        try:
            res = send_mail(to, "GrowthPulse test email", "This is a test email from GrowthPulse. If you can read this, email sending works.")
            flash(f"Email accepted by the mail service for {to} ({res or 'ok'}). If it does not arrive, check Spam and your Brevo sender/logs.", "ok")
        except Exception as e: flash(f"Email FAILED: {str(e)[:300]}", "err")
    return redirect(url_for("admin"))

def delete_user(uid):
    """Remove a user and everything that belongs to them."""
    fv.forget_user(uid)      # identity card + temporary files (the stored files, not only the rows)
    cids = [r["id"] for r in q("select id from courses where user_id=?", (uid,))]
    if cids:
        for t in ("lessons", "chats", "progress", "results", "iq", "topicx"): q(f"delete from {t} where course_id = any(?)", (cids,))
    for t in ("courses", "doubts", "checkins", "payments", "devices", "jobs"): q(f"delete from {t} where user_id=?", (uid,))
    cl = [r["id"] for r in q("select id from classes where faculty_id=?", (uid,))]
    if cl: q("update users set class_id=null where class_id = any(?)", (cl,)); q("delete from classes where faculty_id=?", (uid,))
    q("delete from users where id=?", (uid,))

# who can be cleaned up: students who never paid and have no free access (a screenshot waiting for approval is NOT removed) + faculty never verified
PURGE_WHERE = """((coalesce(role,'student')<>'faculty' and coalesce(pay_status,'none') in ('none','rejected','') and coalesce(access,'')='')
                 or (role='faculty' and verified=false))"""

@app.route("/admin/purge", methods=["GET", "POST"])
def admin_purge():
    if not is_admin(): abort(404)
    if request.method == "POST":
        ids = [int(x) for x in request.form.getlist("ids") if x.isdigit()]
        ok = [r["id"] for r in q(f"select id from users where id = any(?) and {PURGE_WHERE}", (ids,))] if ids else []
        for i in ok: delete_user(i)
        flash(f"Removed {len(ok)} user(s).", "ok"); return redirect(url_for("admin") + "#users")
    rows = q(f"select id,name,email,phone,role,pay_status,verified from users where {PURGE_WHERE} order by role, id limit 500")   # 500 per visit; remove, then reload for more
    return render_template("admin_purge.html", rows=rows)

@app.route("/admin/testnotes", methods=["POST"])
def admin_testnotes():
    """Live check of the professor-notes search: shows every step, so you can see whether it really works."""
    if not is_admin(): abort(404)
    subject = request.form.get("subject", "").strip()[:100] or "Data Structures"; course = request.form.get("course", "").strip()[:100]
    D = []; t0 = time.time(); srcs = []; raw = ""; groq_ok = ""
    try: ai("Reply with the single word OK.", 50, task="simple"); groq_ok = "AI text model answers: OK"
    except Exception as e: groq_ok = "Groq text model FAILED: " + str(e)[:200]
    try: srcs, raw = find_notes(subject, course, "Semester Exam", [subject], "", dbg=D, use_cache=False)
    except Exception as e: D.append("find_notes crashed: " + str(e)[:200])
    return render_template("admin_notes.html", subject=subject, D=D, srcs=srcs, raw=raw, groq_ok=groq_ok, secs=round(time.time() - t0, 1))

@app.route("/admin/testpyq", methods=["POST"])
def admin_testpyq():
    """Live check of the previous-year-papers search."""
    if not is_admin(): abort(404)
    subject = request.form.get("subject", "").strip()[:100] or "Data Structures"; course = request.form.get("course", "").strip()[:100]
    D = []; t0 = time.time(); srcs = []; raw = ""
    try: srcs, raw = find_pyq(subject, course, "Semester Exam", dbg=D, use_cache=False)
    except Exception as e: D.append("find_pyq crashed: " + str(e)[:200])
    return render_template("admin_notes.html", subject=subject, D=D, srcs=srcs, raw=raw, groq_ok="Previous-year paper search (needs 4+ different websites to be strong)", secs=round(time.time() - t0, 1), what="previous-year papers")

@app.route("/admin/semester-limits", methods=["POST"])
def admin_sem_limits():
    if not is_admin(): abort(404)
    lo, hi = request.form.get("low", type=int), request.form.get("high", type=int)
    if not lo or not hi or not 0 < lo < hi <= 100: flash("The red limit must be lower than the green limit, both between 1 and 100.", "err")
    else: _setting("sem_low", lo); _setting("sem_high", hi); flash("Saved. New reports: red below %d%%, green from %d%%." % (lo, hi), "ok")
    return redirect(url_for("admin") + "#limits")

@app.route("/admin/settings", methods=["POST"])
def admin_settings():
    if not is_admin(): abort(404)
    f = request.form; old = pay_cfg(); new = {k: f.get(k, "").strip()[:80] for k in ("name", "phone", "upi")}; back = redirect(url_for("admin") + "#settings"); png = None
    fs = request.files.get("qr")
    if new["upi"] and not re.fullmatch(r"[A-Za-z0-9._-]{2,60}@[A-Za-z][A-Za-z0-9.]{1,30}", new["upi"]): flash("That UPI ID does not look right. It should look like name@bank.", "err"); return back
    if new["phone"] and not re.fullmatch(r"[+0-9][0-9 -]{6,18}", new["phone"]): flash("That phone number does not look right.", "err"); return back
    if fs and fs.filename:
        try:
            from PIL import Image, ImageOps
            im = ImageOps.exif_transpose(Image.open(fs.stream)).convert("RGB"); im.thumbnail((900, 900))
            b = io.BytesIO(); im.save(b, "PNG", optimize=True); png = b.getvalue()
        except Exception:
            flash("Could not read that QR image. Please upload a PNG or JPG.", "err"); return redirect(url_for("admin") + "#settings")
    changed = ["%s: '%s' -> '%s'" % (k, old[k], new[k]) for k in new if new[k] != old[k]] + (["new QR image"] if png else [])
    if not changed: flash("Nothing was changed.", "ok"); return back
    # whoever changes these details receives the students' money: ask for the authenticator again, even inside an open admin page
    if throttled("admin2fa", 10, 3600): flash("Too many wrong codes. Please wait one hour.", "err"); return back
    if not admin_code_ok(f.get("code")):
        note_fail("admin2fa"); sec.audit("payment_settings_failed", detail="wrong code; " + "; ".join(changed), actor="admin", role="admin")
        flash("Not saved: wrong or already-used authenticator code. Wait for the next code and try again.", "err"); return back
    for k in new: _setting("pay_" + k, new[k])
    if png: q("insert into settings(key,img,mime) values('qr',?,'image/png') on conflict(key) do update set img=excluded.img, mime=excluded.mime", (psycopg2.Binary(png),))
    sec.audit("payment_settings_changed", detail="; ".join(changed), actor="admin", role="admin")
    admin_alert("GrowthPulse: payment details changed", "The details students pay to were changed from %s:\n\n%s\n\nIf this was not you, change ADMIN_PASS on Render at once and correct the details." % (client_ip(), "\n".join(changed)))
    flash("Payment settings saved. Users will see them on the payment page now.", "ok"); return back

@app.route("/admin/sessions/end", methods=["POST"])
def admin_sessions_end():
    """Log out the admin on every other device."""
    if not is_admin(): abort(404)
    n = len(q("delete from admin_sessions where token_hash<>? returning token_hash", (admin_hash(),)))
    flash("%d other admin sign-in%s ended." % (n, "" if n == 1 else "s"), "ok"); return redirect(url_for("admin_audit"))

# ---- admin: AI gateway monitoring and control ----
@app.route("/admin/ai")
def admin_ai():
    if not is_admin(): abort(404)
    return render_template("admin_ai.html", o=gw.overview(), tiers=["large", "medium", "small", "search", "vision"], providers=list(gw.PROVIDERS))

@app.route("/admin/notify", methods=["GET", "POST"])
def admin_notify():
    if not is_admin(): abort(404)
    if request.method == "POST":
        f = request.form; aud = f.get("audience", "all")
        cid = int(f["class_id"]) if aud == "class" and f.get("class_id", "").isdigit() else None
        days = int(f.get("days")) if (f.get("days") or "").isdigit() else 30
        seg = dict(department_id=f.get("department_id", type=int), program_id=f.get("program_id", type=int), year=f.get("year", type=int), semester=f.get("semester", type=int))
        if seg["program_id"]:      # a programme always belongs to its own department
            pr = ac.program(seg["program_id"]); seg["department_id"] = pr["department_id"] if pr else None
        if seg["semester"]: seg["year"] = ac.year_of(seg["semester"])
        nid = nt.notify(f.get("title", ""), f.get("body", ""), kind="announcement", audience=aud, class_id=cid, course=f.get("course"),
                        link=f.get("link", ""), important=bool(f.get("important")), days=days, created_by="admin", **seg)
        flash("Announcement published." if nid else "Not sent: check the title and who it is for.", "ok" if nid else "err")
        return redirect(url_for("admin_notify"))
    rows = q("""select n.*, (select count(*) from notification_reads r where r.notification_id=n.id) as reads,
                (select course||' · '||code from classes c where c.id=n.class_id) as class_label,
                (select name from departments d where d.id=n.department_id) as dept_label, (select name from programs p where p.id=n.program_id) as prog_label
                from notifications n where n.user_id is null order by n.id desc limit 100""")
    classes = q("select id, course, code from classes order by course")
    courses = sorted({c["course"] for c in classes if c["course"]})
    return render_template("admin_notify.html", rows=rows, classes=classes, courses=courses, depts=ac.departments(active_only=True), progs=ac.programs(active_only=True))

@app.route("/admin/notify/<int:nid>/delete", methods=["POST"])
def admin_notify_delete(nid):
    if not is_admin(): abort(404)
    q("delete from notifications where id=? and user_id is null", (nid,)); flash("Announcement removed.", "ok"); return redirect(url_for("admin_notify"))

# ---------------- academic structure (admin) ----------------
@app.route("/admin/academics")
def admin_academics():
    if not is_admin(): abort(404)
    progs = ac.programs(); pid = request.args.get("p", type=int) or (progs[0]["id"] if progs else None)
    p = ac.program(pid) if pid else None
    subs = ac.subjects(pid) if p else []
    classes = q("""select c.id, c.course, c.code, c.program_id, c.semester, f.name as fname, (select count(*) from users s where s.class_id=c.id) as n
                   from classes c left join users f on f.id=c.faculty_id order by c.course""")
    return render_template("admin_academics.html", depts=ac.departments(), progs=progs, p=p, subs=subs, classes=classes, kinds=ac.KINDS,
                           sems=list(range(1, (p["years"] if p else 3) * 2 + 1)))

@app.route("/admin/academics/add/<what>", methods=["POST"])
def admin_academics_add(what):
    if not is_admin(): abort(404)
    f = request.form; back = url_for("admin_academics", p=f.get("program_id") or None)
    if what == "dept": ok = ac.add_department(f.get("name"), f.get("code"))
    elif what == "program":
        ok = ac.add_program(f.get("department_id", type=int), f.get("name"), f.get("short"), f.get("years", type=int) or 3)
        back = url_for("admin_academics", p=ok) if ok else back
    elif what == "subject": ok = ac.add_subject(f.get("program_id", type=int), f.get("semester"), f.get("name"), f.get("code"), f.get("kind"))
    elif what == "import":
        made, bad = ac.import_csv(f.get("csv", "")[:200_000]); ok = True
        flash(f"Imported {made} new subject{'s' if made != 1 else ''}." + (" Skipped: " + "; ".join(bad[:8]) if bad else ""), "ok" if not bad else "err")
        return redirect(back)
    else: abort(404)
    flash("Saved." if ok else "Not saved: fill in the name (and pick where it belongs).", "ok" if ok else "err"); return redirect(back)

@app.route("/admin/academics/<what>/<int:oid>/delete", methods=["POST"])
def admin_academics_delete(what, oid):
    if not is_admin(): abort(404)
    back = sec.safe_back(url_for("admin_academics"))
    if what == "dept":
        if q("select 1 from programs where department_id=?", (oid,), one=True): flash("Remove its programmes first.", "err"); return redirect(back)
        q("delete from departments where id=?", (oid,))
    elif what == "program":
        if q("select 1 from classes where program_id=?", (oid,), one=True): flash("Classes are linked to this programme. Unlink them first, or turn the programme off instead.", "err"); return redirect(back)
        q("delete from programs where id=?", (oid,)); back = url_for("admin_academics")
    elif what == "subject":
        if q("select 1 from class_subjects where subject_id=?", (oid,), one=True):
            q("update subjects set active=false where id=?", (oid,)); flash("Classes use this subject, so it was turned off instead of deleted.", "ok"); return redirect(back)
        q("delete from subjects where id=?", (oid,))
    else: abort(404)
    flash("Removed.", "ok"); return redirect(back)

@app.route("/admin/academics/<what>/<int:oid>/edit", methods=["POST"])
def admin_academics_edit(what, oid):
    """Edit a department or programme in place. Subjects have their own page (admin_subject)."""
    if not is_admin(): abort(404)
    f = request.form
    if what == "dept":
        if not q("select 1 from departments where id=?", (oid,), one=True): abort(404)
        err = ac.edit_department(oid, f.get("name"), f.get("code")); back = url_for("admin_academics")
    elif what == "program":
        if not q("select 1 from programs where id=?", (oid,), one=True): abort(404)
        err = ac.edit_program(oid, f.get("department_id", type=int), f.get("name"), f.get("short"), f.get("years", type=int)); back = url_for("admin_academics", p=oid)
    else: abort(404)
    flash(err or "Saved.", "err" if err else "ok"); return redirect(back)

@app.route("/admin/academics/<what>/<int:oid>/toggle", methods=["POST"])
def admin_academics_toggle(what, oid):
    if not is_admin(): abort(404)
    t = {"dept": "departments", "program": "programs", "subject": "subjects"}.get(what)
    if not t: abort(404)
    q(f"update {t} set active = not active where id=?", (oid,)); return redirect(sec.safe_back(url_for("admin_academics")))

@app.route("/admin/academics/subject/<int:sid>", methods=["GET", "POST"])
def admin_subject(sid):
    if not is_admin(): abort(404)
    s = ac.subject(sid)
    if not s: abort(404)
    if request.method == "POST":
        f = request.form
        try:
            q("update subjects set name=?, code=?, kind=?, semester=? where id=?", (ac.clean(f.get("name"), 100) or s["name"], ac.clean(f.get("code"), 20),
              f.get("kind") if f.get("kind") in ac.KINDS else s["kind"], max(1, min(f.get("semester", type=int) or s["semester"], ac.MAX_SEM)), sid))
        except psycopg2.IntegrityError:
            flash("That semester already has a subject with this name.", "err"); return redirect(url_for("admin_subject", sid=sid))
        if ac.set_units(sid, f.get("units", "")[:40_000]):
            s2 = ac.subject(sid); ng.outdate_subject(sid)
            for c in q("select distinct c.id from classes c left join class_subjects cs on cs.class_id=c.id where cs.subject_id=? or (c.program_id=? and c.semester=? and not exists (select 1 from class_subjects x where x.class_id=c.id))",
                       (sid, s2["program_id"], s2["semester"])):
                nt.notify("Syllabus updated: " + s2["name"], "The units of %s were updated. Old saved AI answers for it will be refreshed." % s2["name"], kind="class",
                          audience="class", class_id=c["id"], link="/subject/%d" % sid, dedupe_key="syl:%d:%d:%d" % (sid, s2["syllabus_version"], c["id"]), days=14)
            flash("Saved. The syllabus changed, so students of linked classes were notified and old AI answers for this subject will be refreshed.", "ok")
        else: flash("Saved.", "ok")
        return redirect(url_for("admin_subject", sid=sid))
    return render_template("admin_subject.html", s=s, units=ac.units_text(s["units"]), kinds=ac.KINDS)

@app.route("/admin/academics/class/<int:cid>", methods=["POST"])
def admin_class_link(cid):
    if not is_admin(): abort(404)
    c = q("select * from classes where id=?", (cid,), one=True)
    if not c: abort(404)
    pid = request.form.get("program_id", type=int)
    if pid and not ac.program(pid): flash("That programme does not exist any more.", "err"); return redirect(url_for("admin_academics") + "#classes")
    ac.link_class(cid, pid, request.form.get("semester", type=int), subjects_of(c))
    flash("Class linked to the programme." if pid else "Class unlinked.", "ok"); return redirect(url_for("admin_academics", p=pid) + "#classes")

@app.route("/admin/analytics")
def admin_analytics():
    """College-wide numbers, moderation queue, storage, health and outside-service failures. Counts only: no student details."""
    if not is_admin(): abort(404)
    free = getattr(core._dbsem, "_value", None)
    last = core._last_purge[1]
    extra = dict(db_pool=core.DB_POOL, db_busy=(core.DB_POOL - free) if free is not None else None,
                 cleanup_min=round((time.time() - last) / 60) if last else None)
    cfg = dict(email=bool(os.getenv("BREVO_API_KEY") and os.getenv("MAIL_FROM")) or bool(os.getenv("SMTP_HOST")),
               storage=sm.backend(), job_sources=[p for p in jobs.providers()], ai_keys=sum(1 for p in gw.PROVIDERS if gw.key_for(p)),
               twofa=bool(_totp_secret()), secret_ok=len(os.getenv("SECRET_KEY", "")) >= 32, admin_path=bool(os.getenv("ADMIN_PATH")))
    return render_template("admin_analytics.html", a=an.overview(extra), cfg=cfg)

@app.route("/admin/security")
def admin_audit():
    if not is_admin(): abort(404)
    s = request.args.get("s", "").strip()[:80]
    if s:
        like = "%" + s.replace("\\", "").replace("%", "").replace("_", "") + "%"
        rows = q("select * from audit_log where actor ilike ? or action ilike ? or target ilike ? order by id desc limit 200", (like, like, like))
    else: rows = q("select * from audit_log order by id desc limit 200")
    sessions = q("""select ip, device, created, last_seen, token_hash=? as mine from admin_sessions where cred=? and last_seen > localtimestamp - (? * interval '1 minute')
                    and created > localtimestamp - (? * interval '1 hour') order by last_seen desc limit 20""", (admin_hash(), core._admin_cred(), ADMIN_IDLE_MIN, ADMIN_HOURS))
    return render_template("admin_audit.html", rows=rows, s=s, sessions=sessions, idle=ADMIN_IDLE_MIN, hours="%g" % ADMIN_HOURS, rls=sec.rls_status(), days=int(os.getenv("AUDIT_DAYS", "365")),
                           key_ok=len(os.getenv("SECRET_KEY", "")) >= 32, admin_ok=len(os.getenv("ADMIN_PASS", "")) >= 12)

@app.route("/admin/ai/model/<int:mid>/<act>", methods=["POST"])
def admin_ai_model(mid, act):
    admin_required()
    m = q("select * from ai_models where id=?", (mid,), one=True)
    if not m: abort(404)
    if act == "toggle": q("update ai_models set enabled=not enabled where id=?", (mid,))
    elif act == "reset":
        q("update ai_models set cooldown_until=null, available=true, last_error='' where id=?", (mid,)); gw._state.pop(mid, None)
    elif act in ("up", "down"):      # swap places with the neighbour in the same tier
        rows = q("select id,priority from ai_models where tier=? order by priority, id", (m["tier"],))
        ids = [r["id"] for r in rows]; i = ids.index(mid); j = i - 1 if act == "up" else i + 1
        if 0 <= j < len(ids):
            ids[i], ids[j] = ids[j], ids[i]
            for n, x in enumerate(ids): q("update ai_models set priority=? where id=?", ((n + 1) * 10, x))
    elif act == "tier" and request.form.get("tier") in gw.ROUTES["general"] + ["search", "vision"]:
        q("update ai_models set tier=? where id=?", (request.form["tier"], mid))
    elif act == "delete": q("delete from ai_models where id=?", (mid,))
    gw.registry(fresh=True); return redirect(url_for("admin_ai") + "#models")

@app.route("/admin/ai/add", methods=["POST"])
def admin_ai_add():
    admin_required(); f = request.form
    prov = f.get("provider", ""); model = f.get("model", "").strip()[:120]; tier = f.get("tier", "medium")
    if prov in gw.PROVIDERS and model and not gw.is_free(prov, model): flash("That model costs money. Only the provider's free models can be added.", "err")
    elif prov in gw.PROVIDERS and model and tier in ("large", "medium", "small", "search", "vision"):
        q("insert into ai_models(provider,model,tier,priority,enabled) values(?,?,?,?,true) on conflict(provider,model) do update set tier=excluded.tier, enabled=true",
          (prov, model, tier, int(f.get("priority") or 50)))
        gw.registry(fresh=True); flash(f"Model {model} added. It is used only if {gw.PROVIDERS[prov][1]} is set on the server.", "ok")
    else: flash("Choose a provider, a tier and type the model id.", "err")
    return redirect(url_for("admin_ai") + "#models")

@app.route("/admin/ai/settings", methods=["POST"])
def admin_ai_settings():
    admin_required(); f = request.form
    for k in ("ai_daily_tokens", "ai_user_daily", "ai_cache_days"):
        v = re.sub(r"\D", "", f.get(k, ""))
        if v: gw.save_setting(k, v)
    gw.save_setting("ai_cache_fuzzy", "1" if f.get("ai_cache_fuzzy") else "0")
    flash("AI limits saved.", "ok"); return redirect(url_for("admin_ai") + "#limits")

@app.route("/admin/ai/sync", methods=["POST"])
def admin_ai_sync():
    admin_required(); out = []
    for p_ in gw.PROVIDERS:
        if not gw.key_for(p_): continue
        try:
            if p_ in ("cloudflare", "zai"): continue      # these two have no complete list
            live = gw.sync_models(p_); out.append(f"{p_}: {len(live)} models live" if live else f"{p_}: could not read the model list")
        except Exception as e: out.append(f"{p_}: error {str(e)[:80]}")
    flash("Model check finished. " + ("; ".join(out) or "No provider key is set."), "ok"); return redirect(url_for("admin_ai") + "#models")

@app.route("/admin/ai/check", methods=["POST"])
def admin_ai_check():
    """One tiny real question to every provider that has a key, all at the same time."""
    admin_required()
    from concurrent.futures import ThreadPoolExecutor
    ps_ = [p for p in gw.PROVIDERS if gw.key_for(p)]
    if not ps_: flash("No provider key is set on the server yet.", "err"); return redirect(url_for("admin_ai") + "#providers")
    def one(p):
        try: return gw.probe(p)
        except Exception as e: return False, type(e).__name__
    with ThreadPoolExecutor(len(ps_)) as ex: res = list(ex.map(one, ps_))
    for p, (good, text) in zip(ps_, res): flash(f"{gw.PROVIDER_INFO[p][0]}: " + (f"working ({text})" if good else f"not working. {text}"), "ok" if good else "err")
    return redirect(url_for("admin_ai") + "#providers")

@app.route("/admin/ai/cache", methods=["POST"])
def admin_ai_cache():
    admin_required(); gw.cache_outdate(request.form.get("scope") or None)
    flash("Saved AI answers marked outdated. They will be written again the next time someone asks.", "ok"); return redirect(url_for("admin_ai") + "#cache")

@app.route("/adminlogout")
def adminlogout():
    if session.get("imp"):
        for k in ("uid", "imp", "imp_name", "nc", "nr"): session.pop(k, None)
    admin_close(); return redirect("/")

@app.route("/admin/file/<int:pid>")
def shot(pid):
    if not is_admin(): abort(404)
    r = q("select img,mime from payments where id=?", (pid,), one=True)
    if not r or r["img"] is None: abort(404)
    return Response(bytes(r["img"]), mimetype=r["mime"] or "image/jpeg", headers={"Cache-Control": "private, no-store"})
