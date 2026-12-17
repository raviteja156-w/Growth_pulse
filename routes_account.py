"""Public pages, register/login/logout, password, devices, payment, profile and the notification centre.
Split out of app.py (Phase 9); URLs and endpoint names are unchanged."""
import hashlib, hmac, os
import security as sec
import i18n
import io
import notifications as nt
import identity
import psycopg2, psycopg2.extras, psycopg2.pool
import re
import time
from flask import Response, abort, flash, jsonify, redirect, render_template, request, session, url_for
from core import LIMIT_MSG, MAX_DEVICES, PRICE, _fails, app, chk_pw, client_ip, home_for, is_faculty, login_user, make_pw, me, note_fail, notif_changed, q, send_mail, temp_password, throttled
from ai_content import ai, focus_ctx

@app.route("/welcome")
def welcome():
    return render_template("welcome.html", seen=bool(request.cookies.get("gp_demo")))

@app.route("/demo-done", methods=["POST"])
def demo_done():
    r = jsonify(ok=True); r.set_cookie("gp_demo", "1", max_age=31536000, httponly=True, samesite="Lax", secure=request.is_secure); return r


BOT_SYS = """You are the GrowthPulse assistant inside a study app for students in India. GrowthPulse: upload a syllabus or important questions, pick days, get a day-by-day plan with handwritten-style lessons, ask doubts (type or handwritten photo), take MCQ or descriptive tests, see mind-set analysis and retrain weak topics. Features unlock with a monthly plan (Rs 79 per month) approved by the admin after the student uploads the payment screenshot. Answer ONLY what the student asked, plain text, no markdown, no tables. If the question is about using the app, answer in a few short lines (max 120 words). If the question is about a STUDY concept, teach it fully: start with a short big-picture of the whole concept from the beginning (what it is, why it matters), then go deep into the exact part asked (step by step, with worked examples and a common mistake), then a short summary. Use simple words, one idea per line, and never stop at a thin answer. Use the page content given to be specific. If you are not sure, say so and suggest the Doubts page. Never invent features, prices or links. If a CURRENT STUDY CONTEXT is given and the question is about a study concept, answer it fully, then end with one line starting 'Link to your topic:' that ties it to what the student is studying now or to a weak topic in their analysis (only if it truly relates; never invent scores)."""
_bot_hits = {}
@app.route("/bot", methods=["POST"])
def bot():
    j = request.get_json(silent=True) or {}
    qn = str(j.get("q", "")).strip()[:500]
    if not qn: return jsonify(answer="Please type a question."), 400
    key = session.get("uid") or request.remote_addr; now = time.time()
    for k in [k for k, v in list(_bot_hits.items()) if not v or now - v[-1] > 60]: _bot_hits.pop(k, None)
    if not session.get("uid"):      # visitors without an account share an hourly allowance per network, so nobody can use up the students' AI limit
        gk = "botguest|" + client_ip()
        if throttled(gk, 60, 3600): return jsonify(answer="Please log in to keep chatting."), 429
        note_fail(gk)
    hits = [t for t in _bot_hits.get(key, []) if now - t < 60]
    if len(hits) >= 12: return jsonify(answer=i18n.tm("You are asking very fast. Please wait a minute and try again.")), 429
    hits.append(now); _bot_hits[key] = hits
    hist = "\n".join(f"{'Student' if h.get('r') == 'user' else 'Assistant'}: {str(h.get('m', ''))[:400]}" for h in (j.get("hist") or [])[-6:] if isinstance(h, dict))
    u = me()
    ok = bool(u) and bool(q("select 1 from devices where user_id=? and device_id=? and sess_token=?", (u["id"], request.cookies.get("gp_dev", ""), session.get("tok", "")), one=True))
    focus = focus_ctx(u) if ok else ""
    if u and is_faculty(u):      # a teacher is asking: explain the faculty pages, in the language chosen there
        focus = ("The person asking is a TEACHER using the faculty pages, not a student. Explain the buttons and steps of the current page in very simple words, for someone who rarely uses apps."
                 + {"te": " Answer in simple Telugu script.", "hi": " Answer in simple Hindi.", "tg": " Answer in Tenglish: natural spoken Telugu mixed with English words, written in English letters."}.get(j.get("lang"), ""))
    prompt = f"""{BOT_SYS}
Student is {'logged in (' + ('fees paid' if u['pay_status'] == 'approved' else 'features locked until payment') + ')' if u else 'not logged in'}.
{focus}
Current page: {str(j.get('title', ''))[:100]} ({str(j.get('path', ''))[:100]})
Page content (may be partial): {str(j.get('page', ''))[:2500]}
Chat so far:
{hist or '(none)'}
Student: {qn}
Assistant:"""
    try: a = ai(prompt, 2800, task="chat")      # quick help: a mid-size model is enough
    except Exception as e:
        print("bot error", str(e)[:150])
        a = i18n.tm("Sorry, I could not reach the AI just now. Please try again in a moment.") + ("" if i18n.is_fac_ui() else " For study doubts you can also use the Doubts page.")
    return jsonify(answer=a[:7000])

@app.route("/")
def home(): return render_template("home.html")

EMAIL_RE = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]{2,}$")

@app.route("/register", methods=["GET", "POST"])
def register():
    """Student sign-up: name, email, contact, class code, password + confirm. The class is fixed for good once registered."""
    f = request.form
    if request.method == "POST":
        name = f.get("name", "").strip()[:80]; email = f.get("email", "").strip().lower(); phone = re.sub(r"[\s\-()+]", "", f.get("phone", ""))
        code = re.sub(r"\s", "", f.get("class_code", "")).upper(); pw = f.get("password", ""); pw2 = f.get("confirm", "")
        cls = q("select c.* from classes c join users f on f.id=c.faculty_id where c.code=? and f.role='faculty' and f.verified is not false", (code,), one=True) if code else None
        key = "reg|" + client_ip()
        err = ("Please fill in every field." if not (name and email and phone and code and pw) else
               "Too many attempts from this network. Please wait and try again." if throttled(key, 10, 3600) else
               "Please enter a valid email." if not EMAIL_RE.match(email) else
               "Please enter a valid contact number (digits only)." if not re.fullmatch(r"\d{7,15}", phone) else
               "That class code was not found. Ask your faculty for the correct class code." if not cls else
               "This class code is closed for new students. Ask your faculty." if cls.get("active") is False else
               # one student = one account = one class: the same phone number cannot open a second account in another class
               "This contact number already has a student account. Log in to it instead; a student can belong to one class only." if q("select 1 from users where phone=? and coalesce(role,'student')='student'", (phone,), one=True) else
               "Password must be at least 6 characters." if len(pw) < 6 else
               "The two passwords do not match." if pw != pw2 else None)
        card, read = None, {}
        if not err: card, read, err = identity.signup_card(request.files)
        if err and "class code" in err: note_fail(key)      # slows down guessing of class codes
        if not err:
            try:
                uid = q("insert into users(name,email,phone,pw,role,class_id) values(?,?,?,?,'student',?)", (name, email, phone, make_pw(pw), cls["id"]), rid=True)
            except psycopg2.IntegrityError:
                flash("This email is already registered. Please log in.", "err"); return redirect(url_for("login"))
            bad = identity.save_signup(uid, "student", card, read, dict(name=name, phone=phone, email=email, course=cls["course"], id_number=f.get("id_number", ""), dept_name=f.get("dept_name", "")))
            try:
                nt.notify(f"{name} joined {cls['course']}", f"{name} signed up with your class code {cls['code']}." + (" Please check their identity card." if card else ""), kind="joins", user_id=cls["faculty_id"],
                          link="/faculty/verify" if card else "/faculty", dedupe_key=f"join:{uid}")
                nt.notify("Welcome to GrowthPulse", f"You are in {cls['course']}. Announcements from your college and your faculty will appear here.",
                          kind="account", user_id=uid, link="/dashboard", dedupe_key=f"welcome:{uid}")
            except Exception as e: print("notify join", str(e)[:120])
            resp = login_user(q("select * from users where id=?", (uid,), one=True), url_for("dashboard"))
            if bad: flash(bad + " You can upload it on this page.", "err")
            flash(f"Account created. You are now in {cls['course']}. " + ("Your identity card is being checked." if card else "Welcome aboard!"), "ok")
            return resp or redirect(url_for("login"))
        flash(err, "err")
    if request.method == "GET" and not request.args.get("code") and request.args.get("from") != "gdc":      # first question: GDC Khairatabad or outside?
        return render_template("auth.html", mode="choose", target="register")
    return render_template("auth.html", mode="register", f=f, code=request.args.get("code", ""))

# ---------- students from outside GDC Khairatabad ----------
_VD = [[0,1,2,3,4,5,6,7,8,9],[1,2,3,4,0,6,7,8,9,5],[2,3,4,0,1,7,8,9,5,6],[3,4,0,1,2,8,9,5,6,7],[4,0,1,2,3,9,5,6,7,8],
       [5,9,8,7,6,0,4,3,2,1],[6,5,9,8,7,1,0,4,3,2],[7,6,5,9,8,2,1,0,4,3],[8,7,6,5,9,3,2,1,0,4],[9,8,7,6,5,4,3,2,1,0]]
_VP = [[0,1,2,3,4,5,6,7,8,9],[1,5,7,6,2,8,3,0,9,4],[5,8,0,3,7,9,6,1,4,2],[8,9,1,6,0,4,3,5,2,7],[9,4,5,3,1,2,6,8,7,0],
       [4,2,8,6,5,7,3,9,0,1],[2,7,9,3,8,0,6,4,1,5],[7,0,4,6,9,1,3,2,5,8]]
def aadhaar_ok(n):
    """12 digits, not starting with 0 or 1, and the Verhoeff check digit that every real Aadhaar number has."""
    if not re.fullmatch(r"[2-9]\d{11}", n): return False
    c = 0
    for i, d in enumerate(reversed(n)): c = _VD[c][_VP[i % 8][int(d)]]
    return c == 0
def aadhaar_hash(n):
    """The number itself is never stored: a keyed hash only, to stop one person opening several accounts."""
    key = (os.getenv("AADHAAR_KEY") or app.secret_key).encode()
    return hmac.new(key, b"aadhaar|" + n.encode(), hashlib.sha256).hexdigest()

@app.route("/register/outside", methods=["GET", "POST"])
def register_outside():
    """Sign-up for students who do not study at GDC Khairatabad: no class code and no college card. They get personal growth only."""
    f = request.form
    if request.method == "POST":
        name = re.sub(r"\s+", " ", f.get("name", "")).strip()[:80]; email = f.get("email", "").strip().lower(); phone = re.sub(r"[\s\-()]", "", f.get("phone", "")).removeprefix("+91")
        login = f.get("login_name", "").strip().lower(); aad = re.sub(r"[\s-]", "", f.get("aadhaar", "")); pw = f.get("password", ""); pw2 = f.get("confirm", "")
        key = "oreg|" + client_ip()
        err = ("Please fill in every field." if not (name and email and phone and login and aad and pw) else
               "Too many sign-ups from this network. Please try again later." if throttled(key, 30, 3600) else
               "Please enter a valid email." if not EMAIL_RE.match(email) else
               "Please enter a valid 10-digit mobile number." if not re.fullmatch(r"[6-9]\d{9}", phone) else
               "Login name: 4 to 30 letters, numbers, dots or underscores, starting with a letter." if not re.fullmatch(r"[a-z][a-z0-9._]{3,29}", login) else
               "That is not a valid Aadhaar number. Check the 12 digits on your card." if not aadhaar_ok(aad) else
               "Please tick the box to agree to the Aadhaar check." if not f.get("consent") else
               "Password must be at least 8 characters." if len(pw) < 8 else
               "The two passwords do not match." if pw != pw2 else
               "That login name is taken. Please choose another." if q("select 1 from users where lower(login_name)=?", (login,), one=True) else
               "This mobile number already has a student account. Please log in." if q("select 1 from users where phone=? and coalesce(role,'student')='student'", (phone,), one=True) else
               "An account with this Aadhaar number already exists. Please log in to it." if q("select 1 from users where aadhaar_hash=?", (aadhaar_hash(aad),), one=True) else None)
        if not err:
            note_fail(key)
            try:
                uid = q("insert into users(name,email,phone,pw,role,origin,login_name,aadhaar_last4,aadhaar_hash) values(?,?,?,?,'student','outside',?,?,?)",
                        (name, email, phone, make_pw(pw), login, aad[-4:], aadhaar_hash(aad)), rid=True)
            except psycopg2.IntegrityError:
                flash("This email, login name or Aadhaar number is already registered. Please log in.", "err"); return redirect(url_for("login", **{"from": "outside"}))
            sec.audit("outside_signup", "user #%d" % uid, actor=name, role="student")
            try: nt.notify("Welcome to GrowthPulse", "Build a personal growth plan, ask the study assistant anything, and use exam mode before your exams.", kind="account", user_id=uid, link="/dashboard", dedupe_key=f"welcome:{uid}")
            except Exception as e: print("notify welcome", str(e)[:120])
            resp = login_user(q("select * from users where id=?", (uid,), one=True), url_for("dashboard"))
            flash("Account created. Next, set up Google Authenticator: you will need its code at every login.", "ok")
            return resp or redirect(url_for("login", **{"from": "outside"}))
        flash(err, "err")
    return render_template("auth.html", mode="oregister", f=f)

def do_login(kind):
    mode = "flogin" if kind == "faculty" else "ologin" if request.args.get("from") == "outside" else "login"
    if request.method == "POST":
        ident = request.form.get("email", "").strip(); pw = request.form.get("password", "")
        key = client_ip() + "|" + ident.lower(); nk = "net|" + client_ip()
        if throttled(key) or throttled(nk, 150, 600):      # the second limit stops one network from trying one password on many accounts
            flash("Too many wrong attempts. Please wait 10 minutes and try again.", "err"); return render_template("auth.html", mode=mode)
        if "@" in ident: row = q("select * from users where email=?", (ident.lower(),), one=True); cands = [row] if row else []
        elif kind == "faculty" and ident: cands = q("select * from users where role='faculty' and lower(name)=?", (ident.lower(),))
        elif ident: cands = q("select * from users where coalesce(role,'student')='student' and (lower(login_name)=? or (origin='outside' and phone=?))", (ident.lower(), re.sub(r"\D", "", ident)[-10:]))      # outside students: login name or mobile
        else: cands = []
        u = next((x for x in cands if chk_pw(x["pw"], pw)), None)
        if not u:
            note_fail(key); note_fail(nk); flash("Wrong " + ("name/email" if kind == "faculty" else "email") + " or password.", "err"); return render_template("auth.html", mode=mode)
        if u.get("suspended"):
            flash("Your account is suspended. Please contact the admin.", "err"); return render_template("auth.html", mode=mode)
        if kind == "faculty" and not is_faculty(u):
            flash("That is a student account. Please use Student login.", "err"); return redirect(url_for("login"))
        if kind == "student" and is_faculty(u):
            flash("That is a faculty account. Please use Faculty login.", "err"); return redirect(url_for("flogin"))
        if kind == "student" and u.get("class_id"):      # a student can only sign in with the class code of their own class
            mine = q("select code from classes where id=?", (u["class_id"],), one=True)
            given = re.sub(r"\s", "", request.form.get("class_code", "")).upper()
            if mine and given != mine["code"]:
                note_fail(key)
                flash("That class code does not match your account. Use the code of the class you registered in.", "err"); return render_template("auth.html", mode=mode)
        if u.get("totp_on"): _fails.pop(key, None); return identity.begin(u)      # every login, on every device: the authenticator code comes next
        resp = login_user(u, home_for(u))
        if not resp:
            flash(LIMIT_MSG, "err"); return render_template("auth.html", mode=mode)
        _fails.pop(key, None); flash("Logged in successfully.", "ok")
        return resp
    if kind == "student" and request.args.get("from") not in ("gdc", "outside"): return render_template("auth.html", mode="choose", target="login")
    return render_template("auth.html", mode=mode)

@app.route("/login", methods=["GET", "POST"])
def login(): return do_login("student")

@app.route("/faculty/login", methods=["GET", "POST"])
def flogin(): return do_login("faculty")

@app.route("/faculty/register", methods=["GET", "POST"])
def fregister():
    """Faculty give name, email, contact and a password. The account stays 'awaiting verification' until the admin approves it."""
    f = request.form
    if request.method == "POST":
        name = f.get("name", "").strip()[:80]; email = f.get("email", "").strip().lower(); phone = re.sub(r"[\s\-()+]", "", f.get("phone", "")); pw = f.get("password", ""); pw2 = f.get("confirm", "")
        key = "freg|" + client_ip()
        err = ("Please fill in every field." if not (name and email and phone and pw) else
               "Please enter a valid email." if not EMAIL_RE.match(email) else
               "Please enter a valid contact number (digits only)." if not re.fullmatch(r"\d{7,15}", phone) else
               "Password must be at least 6 characters." if len(pw) < 6 else
               "The two passwords do not match." if pw != pw2 else
               "Too many sign-ups from this network. Please try again later." if throttled(key, 30, 3600) else None)      # a whole staff room shares one address
        card, read = None, {}
        if not err: card, read, err = identity.signup_card(request.files)
        if not err:
            note_fail(key)
            try:
                uid = q("insert into users(name,email,phone,pw,role,pay_status,access,verified,id_status) values(?,?,?,?,'faculty','approved','staff',false,'pending')", (name, email, phone, make_pw(pw)), rid=True)
                bad = identity.save_signup(uid, "faculty", card, read, dict(name=name, phone=phone, email=email, id_number=f.get("id_number", ""), dept_name=f.get("dept_name", ""), designation=f.get("designation", "")))
                if bad: flash(bad + " Log in to upload it.", "err")
            except psycopg2.IntegrityError:
                flash("This email is already registered. Please use Faculty login (if it still says awaiting verification, ask the admin).", "err"); return redirect(url_for("flogin"))
            return render_template("fpending.html", name=name, email=email)
        flash(err, "err")
    return render_template("auth.html", mode="fregister", f=f)

@app.route("/forgot", methods=["GET", "POST"])
def forgot():
    """Emails a fresh password to the registered email (nothing is shown on screen)."""
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower(); key = "forgot|" + client_ip(); ek = "forgot@" + email[:100]
        if throttled(key, 30, 3600) or throttled(ek, 3, 3600): flash("Too many requests. Please try again later.", "err"); return render_template("auth.html", mode="forgot")      # per network and per account
        note_fail(key); note_fail(ek)
        u = q("select * from users where email=?", (email,), one=True) if EMAIL_RE.match(email) else None
        if u and not u.get("suspended"):
            pw = temp_password()
            try:
                send_mail(email, "Your new GrowthPulse password", f"Hello {u['name']},\n\nYour new GrowthPulse password is: {pw}\n\nLog in with it and change it in your profile/dashboard. If you did not ask for this, please tell the admin.\n\n- GrowthPulse")
                q("update users set pw=? where id=?", (make_pw(pw), u["id"])); q("update devices set sess_token='' where user_id=?", (u["id"],))
            except Exception as e: print("mail error", str(e)[:200])
        flash("If that email is registered, a new password has been sent to it.", "ok"); return redirect(url_for("login"))
    return render_template("auth.html", mode="forgot")

@app.route("/account/password", methods=["POST"])
def change_password():
    u = me()
    if not u: return redirect(url_for("login"))
    f = request.form; back = url_for("faculty_account") + "#password" if is_faculty(u) else url_for("profile") + "#password"; key = "pw|%s" % u["id"]
    if throttled(key): flash("Too many wrong attempts. Please wait 10 minutes.", "err"); return redirect(back)
    if not chk_pw(u["pw"], f.get("current", "")): note_fail(key); flash("Your current password is wrong.", "err"); return redirect(back)
    new = f.get("new", "")
    if len(new) < 6: flash("New password must be at least 6 characters.", "err"); return redirect(back)
    if new != f.get("confirm", ""): flash("The two new passwords do not match.", "err"); return redirect(back)
    q("update users set pw=? where id=?", (make_pw(new), u["id"]))
    q("update devices set sess_token='' where user_id=? and device_id<>?", (u["id"], request.cookies.get("gp_dev", "")))   # other devices must log in again
    flash("Password changed. Other devices were logged out.", "ok"); return redirect(back)

@app.route("/device/<int:did>/remove", methods=["POST"])
def device_remove(did):
    u = me()
    if not u: return redirect(url_for("login"))
    row = q("select device_id from devices where id=? and user_id=?", (did, u["id"]), one=True)
    if row and row["device_id"] == request.cookies.get("gp_dev"): flash("That is the device you are using now. Use Logout instead.", "err")
    elif row: q("delete from devices where id=?", (did,)); flash("Device removed. You can now log in on a new device.", "ok")
    return redirect(url_for("faculty_account") + "#devices" if is_faculty(u) else url_for("profile") + "#devices")

@app.route("/join-class", methods=["POST"])
def join_class():
    """For students who registered before classes existed: choose the class ONCE. It can never be changed afterwards."""
    u = me()
    if not u or is_faculty(u): return redirect(url_for("login"))
    if u.get("class_id"): flash("Your class is already set and cannot be changed.", "err"); return redirect(url_for("profile"))
    cls = q("select * from classes where code=?", (re.sub(r"\s", "", request.form.get("class_code", "")).upper(),), one=True)
    if not cls: flash("That class code was not found. Ask your faculty.", "err"); return redirect(url_for("profile"))
    if cls.get("active") is False: flash("This class code is closed for new students. Ask your faculty.", "err"); return redirect(url_for("profile"))
    q("update users set class_id=? where id=? and class_id is null", (cls["id"], u["id"])); flash(f"You joined {cls['course']}. This cannot be changed later.", "ok")
    return redirect(url_for("dashboard"))

@app.route("/logout")
def logout():
    if session.get("imp"): return redirect(url_for("admin_viewas_stop"))
    if session.get("uid") and session.get("tok"):
        q("update devices set sess_token='' where user_id=? and device_id=? and sess_token=?", (session["uid"], request.cookies.get("gp_dev", ""), session["tok"]))
    to = url_for("flogin") if session.get("uid") and (me() or {}).get("role") == "faculty" else url_for("home")
    session.clear(); flash("You have been logged out.", "ok"); return redirect(to)

def shot_bytes(raw):
    """Payment screenshot -> compressed JPEG bytes (kept inside Supabase, so nothing is lost on Render restarts)."""
    try:
        from PIL import Image, ImageOps
        im = ImageOps.exif_transpose(Image.open(io.BytesIO(raw))).convert("RGB"); im.thumbnail((1600, 1600))
        b = io.BytesIO(); im.save(b, "JPEG", quality=80); return b.getvalue(), "image/jpeg"
    except Exception:
        return None, None      # not a real image: never stored or shown to the admin

def pay_cfg():
    """Payment details the admin typed in (QR image, PhonePe/UPI number, account name)."""
    try:
        rows = q("select key,val,(img is not null) as has_img from settings")
        d = {r["key"]: r["val"] or "" for r in rows}
        return {"name": d.get("pay_name", ""), "phone": d.get("pay_phone", ""), "upi": d.get("pay_upi", ""),
                "has_qr": any(r["key"] == "qr" and r["has_img"] for r in rows)}
    except Exception: return {"name": "", "phone": "", "upi": "", "has_qr": False}

@app.route("/pay-qr")
def pay_qr():
    r = q("select img,mime from settings where key='qr'", one=True)
    if not r or r["img"] is None: abort(404)
    return Response(bytes(r["img"]), mimetype=r["mime"] or "image/png", headers={"Cache-Control": "no-cache"})

@app.route("/pay", methods=["GET", "POST"])
def pay():
    u = me()
    if not u: return redirect(url_for("login"))
    if is_faculty(u): return redirect(url_for("faculty_home"))
    if request.method == "POST":
        fs = request.files.get("shot")
        if not fs or not fs.filename.lower().endswith((".png", ".jpg", ".jpeg", ".webp")):
            flash("Please upload a payment screenshot (PNG/JPG).", "err"); return redirect(url_for("pay"))
        if q("select 1 from payments where user_id=? and status='pending'", (u["id"],), one=True):
            flash("Your last screenshot is still waiting for approval. Please wait for the admin.", "err"); return redirect(url_for("pay"))
        utr = re.sub(r"[\s-]", "", request.form.get("utr", ""))
        if not re.fullmatch(r"[0-9]{12}", utr): flash("Please type the 12-digit UTR number of your payment. You find it in your UPI app under this payment.", "err"); return redirect(url_for("pay"))
        if q("select 1 from payments where utr=? and status='approved'", (utr,), one=True):
            flash("This UTR number was already used for an approved payment. Check the number; if it is right, contact the admin.", "err"); return redirect(url_for("pay"))
        raw = fs.read(); fp = hashlib.sha256(raw).hexdigest()
        if q("select 1 from payments where img_hash=? and status='approved'", (fp,), one=True):
            flash("This screenshot was already used for an approved payment. Please upload the one of your new payment.", "err"); return redirect(url_for("pay"))
        data, mime = shot_bytes(raw)
        if not data: flash("That file is not a readable image. Please upload the screenshot as PNG or JPG.", "err"); return redirect(url_for("pay"))
        try: q("insert into payments(user_id,img,mime,amount,months,utr,img_hash) values(?,?,?,?,1,?,?)", (u["id"], psycopg2.Binary(data), mime, PRICE, utr, fp))
        except psycopg2.IntegrityError:      # two quick taps on the button: the first one is already saved
            flash("Your payment is already waiting for approval.", "ok"); return redirect(url_for("pay"))
        if u["pay_status"] != "approved":      # renewing early keeps the current month running; only locked accounts show 'pending'
            q("update users set pay_status='pending' where id=?", (u["id"],))
        flash("Screenshot received! The admin will verify it and add one month to your plan.", "ok"); return redirect(url_for("pay"))
    pending = bool(q("select 1 from payments where user_id=? and status='pending'", (u["id"],), one=True))
    return render_template("pay.html", cfg=pay_cfg(), price=PRICE, pending=pending)

@app.route("/profile", methods=["GET", "POST"])
def profile():
    u = me()
    if not u: return redirect(url_for("login"))
    if is_faculty(u): return redirect(url_for("faculty_home"))
    if request.method == "POST":
        f = request.form      # the class is deliberately NOT editable here: a student stays in the class they registered with
        name = f.get("name", "").strip()[:80]; phone = re.sub(r"[\s\-()+]", "", f.get("phone", ""))
        if not name or not re.fullmatch(r"\d{7,15}", phone):
            flash("Please enter your name and a valid contact number (digits only).", "err"); return redirect(url_for("profile"))
        if q("select 1 from users where phone=? and id<>? and coalesce(role,'student')='student'", (phone, u["id"]), one=True):
            flash("That contact number is already used by another student account.", "err"); return redirect(url_for("profile"))
        q("update users set name=?,phone=?,profession=?,goal=? where id=?", (name, phone, f.get("profession", "")[:80], f.get("goal", "")[:300], u["id"]))
        flash("Profile saved.", "ok"); return redirect(url_for("dashboard"))
    devs = q("select id,label,last_seen,device_id from devices where user_id=? order by id", (u["id"],))
    return render_template("profile.html", id_status=identity.status_of(u), codes_left=identity.codes_left(u["id"]), devs=devs, cur=request.cookies.get("gp_dev"), maxdev=MAX_DEVICES)

# ---------------- notifications (centre, preferences, announcements) ----------------
@app.route("/notifications")
def notifications():
    u = me()
    if not u: return redirect(url_for("login"))
    f = request.args.get("f", "all")
    rows = nt.visible(u, only_unread=(f == "unread"), kind=f if f in nt.KINDS else None)
    off = set((u.get("notif_off") or "").split(","))
    kinds = [(k, lbl, k in off) for k, (lbl, can) in nt.KINDS.items() if can and (k != "joins" or is_faculty(u)) and (k not in ("plan", "class") or not is_faculty(u))]
    return render_template("notifications.html", rows=rows, f=f, kinds=kinds, filters=[("all", "All"), ("unread", "Unread")] +
                           [(k, NOTIF_LABEL[k]) for k in (["announcement", "joins", "account"] if is_faculty(u) else ["announcement", "class", "opportunity", "plan", "payment"])])
NOTIF_LABEL = {"opportunity": "Opportunities", "announcement": "College", "class": "Faculty", "plan": "Plan", "payment": "Payments", "joins": "New students", "account": "Account"}

@app.route("/notifications/<int:nid>/open", methods=["POST"])
def notification_open(nid):
    u = me()
    if not u: return redirect(url_for("login"))
    r = nt.mark_read(u, nid); notif_changed()
    if r is None: abort(404)
    return redirect(r["link"] or url_for("notifications"))

@app.route("/notifications/read-all", methods=["POST"])
def notifications_read_all():
    u = me()
    if not u: return redirect(url_for("login"))
    nt.mark_all(u); notif_changed(); flash("All notifications marked as read.", "ok"); return redirect(url_for("notifications"))

@app.route("/notifications/prefs", methods=["POST"])
def notifications_prefs():
    u = me()
    if not u: return redirect(url_for("login"))
    on = set(request.form.getlist("on"))
    nt.save_prefs(u, [k for k, (lbl, can) in nt.KINDS.items() if can and k not in on]); notif_changed()
    flash("Notification settings saved. Important notices always reach you.", "ok"); return redirect(url_for("notifications") + "#prefs")
