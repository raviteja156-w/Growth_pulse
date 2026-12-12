"""Identity card at sign-up, verification by admin / own teacher, and the mandatory authenticator on every login (students and faculty)."""
import os, sys, io, re, json, time
os.environ["DATABASE_URL"] = os.environ.get("TEST_DATABASE_URL", "postgresql://postgres@localhost:55432/gp?sslmode=disable")
if not re.search(r"@(localhost|127\.0\.0\.1)(:\d+)?/", os.environ["DATABASE_URL"]):
    sys.exit("Refusing to run: these tests DELETE data. TEST_DATABASE_URL must be a local test database (localhost).")
os.environ.update(SECRET_KEY="t", ADMIN_USER="adm", ADMIN_PASS="pw", CLEANUP_SECONDS="0"); os.environ.pop("GROQ_API_KEY", None)
os.environ.update(ADMIN_PATH="adminlogin", ADMIN_TOTP_SECRET="JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP"); sys.path.insert(0, os.path.dirname(os.path.abspath(__file__))); from gptest import admin_in
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import app as A, identity, twofa, file_vault as fv
A.app.config.update(TESTING=True, CSRF_OFF=True, STRICT_LOGIN=True)
passed = 0
def check(name, cond):
    global passed
    print(("PASS " if cond else "FAIL ") + name); assert cond, name; passed += 1
def client():
    A._fails.clear(); c = A.app.test_client(); c.set_cookie("gp_demo", "1"); return c
def txt(r): return r.get_data(as_text=True)
def one(s, *a): return A.q(s, a, one=True)
def img(fmt="PNG", color="white"):
    from PIL import Image
    b = io.BytesIO(); Image.new("RGB", (60, 40), color).save(b, fmt); return b.getvalue()
def f(data, name): return (io.BytesIO(data), name)
loc = lambda r: r.headers.get("Location", "")

# ---- AI card reader is faked: this machine has no AI key ----
CARD = dict(is_id_card=True, name="ANIL KUMAR", id_number="GDC2301", department="Commerce", course="B.Com II year", designation="", phone="+91 91111 11111", email="bad-email")
seen = []
def fake(prompt, tokens=6000, images=None, effort="low", task=None):
    seen.append((prompt, images)); return dict(CARD)
identity.H.aj = fake

# ---- reading the card pre-fills, stores nothing ----
c = client()
r = c.post("/signup/scan", data={"id_card": f(img(), "card.png")})
d = r.get_json()
check("card scan returns the fields that were read", d["fields"]["name"] == "ANIL KUMAR" and d["fields"]["phone"] == "9111111111" and "email" not in d["fields"])
check("card photo is sent as an image and nothing is stored by the scan", seen[-1][1] and one("select count(*) n from identity_docs")["n"] == 0)
for fmt, nm in [("JPEG", "c.jpg"), ("JPEG", "c.jpeg"), ("WEBP", "c.webp"), ("BMP", "c.bmp"), ("TIFF", "c.tif")]:
    check("card format accepted: " + nm, "fields" in c.post("/signup/scan", data={"id_card": f(img(fmt), nm)}).get_json())
from PIL import Image
b = io.BytesIO(); Image.new("RGB", (300, 200), "gray").save(b, "PDF"); seen.clear()
check("scanned PDF card is read through its page picture", c.post("/signup/scan", data={"id_card": f(b.getvalue(), "card.pdf")}).get_json()["fields"] and seen[-1][1])
check("other files are refused", c.post("/signup/scan", data={"id_card": f(b"MZ\x00\x01exe", "card.png")}).status_code == 400)
def broken(*a, **k): raise RuntimeError("no AI")
identity.H.aj = broken
check("AI failure lets the person type the details", c.post("/signup/scan", data={"id_card": f(img(), "c.png")}).get_json()["fields"] == {})
identity.H.aj = fake

# ---- faculty sign-up ----
F = dict(name="Prof Rao", email="rao@gdc.in", phone="9000000001", password="secret1", confirm="secret1", id_number="EMP7", dept_name="Commerce", designation="Lecturer")
fc = client()
r = fc.post("/faculty/register", data=dict(F)); check("faculty sign-up without a card is refused", "identity card" in txt(r) and not one("select 1 from users where email='rao@gdc.in'"))
fc.post("/faculty/register", data=dict(F, id_card=f(img("JPEG"), "emp.jpg")))
fu = one("select * from users where email='rao@gdc.in'"); fid = fu["id"]
check("faculty account waits for verification with the card on file", fu["id_status"] == "pending" and fu["verified"] is False and fu["designation"] == "Lecturer" and fv.identity(fid)["filename"] == "emp.jpg")
r = fc.post("/faculty/login", data=dict(email="rao@gdc.in", password="secret1"), follow_redirects=True)
check("pending faculty sees the status page", "Pending Verification" in txt(r))
for p in ["/faculty", "/faculty/class/new", "/faculty/papers", "/manage/opportunities", "/faculty/verify"]:
    check("pending faculty is kept out of " + p, loc(fc.get(p)).endswith("/verify"))
check("own card opens for its owner", fc.get("/verify/card").status_code == 200)

# ---- admin checks the card ----
adm = client(); admin_in(adm, "pw")
check("admin dashboard announces waiting checks", "identity check" in txt(adm.get("/admin")))
check("admin sees typed and scanned details", "EMP7" in txt(adm.get("/admin/identity")) and "Prof Rao" in txt(adm.get("/admin/identity")))
r = adm.get(f"/admin/identity/{fid}/card"); check("admin opens the card; it is never cached", r.status_code == 200 and "no-store" in r.headers["Cache-Control"])
check("opening a card is written to the audit log", one("select 1 from audit_log where action='identity_card_viewed' and target=?", f"user #{fid}"))
for who in (client(), fc):
    check("others can't reach the admin card page", who.get(f"/admin/identity/{fid}/card").status_code in (302, 404) and who.get("/admin/identity").status_code in (302, 404))
adm.post(f"/admin/identity/{fid}/reject", data=dict(reason="Photo is blurred"))
check("rejected faculty sees the reason", "Photo is blurred" in txt(fc.get("/verify")) and "Rejected" in txt(fc.get("/verify")) and loc(fc.get("/faculty")).endswith("/verify"))
fc.post("/verify", data=dict(name="Prof Rao", id_number="EMP7", dept_name="Commerce", designation="Lecturer", id_card=f(img("PNG", "blue"), "new.png")))
check("a new card puts the account back to pending", fv.identity(fid)["status"] == "pending" and one("select id_status from users where id=?", fid)["id_status"] == "pending" and one("select count(*) n from identity_docs where user_id=?", fid)["n"] == 1)
adm.post(f"/admin/identity/{fid}/verify")
check("verified by the admin", one("select id_status, verified from users where id=?", fid) == {"id_status": "verified", "verified": True} and one("select 1 from notifications where user_id=? and title like ?", fid, "Your identity is verified%"))

# ---- authenticator set-up can't be skipped ----
for p in ["/faculty", "/faculty/class/new", "/verify", "/notifications"]:
    check("set-up is forced before " + p, loc(fc.get(p)).endswith("/2fa/setup"))
r = fc.get("/2fa/setup"); sec = one("select secret from user_totp where user_id=?", fid)["secret"]
check("set-up page shows a QR code and the key", "<img src=\"data:image" in txt(r) and sec in txt(r) and "skip" not in txt(r).lower())
check("the secret stays the same on reload", fc.get("/2fa/setup") and one("select secret from user_totp where user_id=?", fid)["secret"] == sec)
fc.post("/2fa/setup", data=dict(code="000000")); check("a wrong first code does not turn it on", not one("select totp_on from users where id=?", fid)["totp_on"])
r = fc.post("/2fa/setup", data=dict(code=twofa.now(sec)))
codes = re.findall(r"select-all\">([A-Z0-9]{4}-[A-Z0-9]{4}-[A-Z0-9]{4})<", txt(r))
check("the right code turns it on and shows 8 recovery codes once", len(set(codes)) == 8 and one("select totp_on from users where id=?", fid)["totp_on"])
check("recovery codes are stored only as hashes", not any(x["code_hash"] in codes for x in A.q("select code_hash from recovery_codes where user_id=?", (fid,))))
r = fc.get("/faculty", follow_redirects=True); check("the faculty dashboard opens now", r.status_code == 200 and "/2fa" not in r.request.path)
fc.post("/faculty/class/new", data={"course_0": "B.Com 2nd year", "subjects_0": ["Accounting"]}); cls = one("select * from classes where faculty_id=?", fid)
check("verified faculty can create a class", cls)

# ---- every login asks for the code, also on a known device ----
def fresh(): A.q("update user_totp set last_step=0")
def plogin(cl, email, path="/login", **k): A._fails.clear(); return cl.post(path, data=dict(email=email, password="secret1", **k))
fc.get("/logout"); r = plogin(fc, "rao@gdc.in", "/faculty/login")
check("known device: password alone is not enough", loc(r).endswith("/login/code") and loc(fc.get("/faculty")).find("login") > 0)
with fc.session_transaction() as s: check("no session exists before the code", "uid" not in s)
fc.post("/login/code", data=dict(code="111111")); check("wrong code refused and logged", "login" in loc(fc.get("/faculty")) and one("select 1 from audit_log where action='totp_failed'"))
fresh(); now = twofa.now(sec); r = fc.post("/login/code", data=dict(code=now)); check("right code logs in", loc(r).endswith("/faculty") and fc.get("/faculty").status_code == 200)
fc.get("/logout"); plogin(fc, "rao@gdc.in", "/faculty/login"); fc.post("/login/code", data=dict(code=now))
check("the same code can't be used twice", "login" in loc(fc.get("/faculty")))
r = fc.post("/login/code", data=dict(code=codes[0].lower())); check("a recovery code logs in", loc(r).endswith("/faculty"))
fc.get("/logout"); plogin(fc, "rao@gdc.in", "/faculty/login"); fc.post("/login/code", data=dict(code=codes[0])); check("a used recovery code is dead", "login" in loc(fc.get("/faculty")))
A._fails.clear()
for _ in range(8): fc.post("/login/code", data=dict(code="222222"))
fresh(); fc.post("/login/code", data=dict(code=twofa.now(sec))); check("guessing codes is blocked", "login" in loc(fc.get("/faculty")))
A._fails.clear(); fresh(); fc.post("/login/code", data=dict(code=twofa.now(sec))); check("logged in again", fc.get("/faculty").status_code == 200)

# ---- student sign-up ----
S = dict(name="Anil Kumar", email="anil@x.in", phone="9111111111", class_code=cls["code"], password="secret1", confirm="secret1", id_number="GDC2301", dept_name="Commerce")
sc = client(); r = sc.post("/register", data=dict(S)); check("student sign-up without a card is refused", not one("select 1 from users where email='anil@x.in'"))
card = img("PNG", "red"); sc.post("/signup/scan", data={"id_card": f(card, "a.png")})
r = sc.post("/register", data=dict(S, id_card=f(card, "a.png")), follow_redirects=True); sid = one("select id from users where email='anil@x.in'")["id"]
check("student account is pending and sees it", "Pending Verification" in txt(r) or loc(sc.get("/dashboard")).endswith("/verify"))
check("what the AI read is kept next to what the student typed", fv.identity(sid)["extracted"]["name"] == "ANIL KUMAR" and fv.identity(sid)["details"]["name"] == "Anil Kumar")
for p in ["/dashboard", "/study", "/notes", "/doubt", "/practice"]: check("pending student is kept out of " + p, loc(sc.get(p)).endswith("/verify"))
check("pending student can still open the profile", sc.get("/profile").status_code == 200)

# ---- the student's own teacher may check; another teacher may not ----
A.q("insert into users(name,email,phone,pw,role,pay_status,access,verified,totp_on) values('Prof Other','o@gdc.in','9000000002',?,'faculty','approved','staff',true,true)", (A.make_pw("secret1"),))
oid = one("select id from users where email='o@gdc.in'")["id"]; A.q("insert into user_totp(user_id,secret,enabled_at) values(?,?,localtimestamp)", (oid, sec)); A.q("insert into classes(faculty_id,course,subjects,code) values(?,'BA','[]','ZZZZ99')", (oid,))
oc = client(); plogin(oc, "o@gdc.in", "/faculty/login"); oc.post("/login/code", data=dict(code=twofa.now(sec)))
check("another teacher can't open the card or decide", oc.get("/faculty").status_code == 200 and oc.get(f"/faculty/verify/{sid}/card").status_code == 404 and oc.post(f"/faculty/verify/{sid}/verify").status_code == 404 and "Anil" not in txt(oc.get("/faculty/verify")))
check("own teacher sees and opens the card", "Anil Kumar" in txt(fc.get("/faculty/verify")) and fc.get(f"/faculty/verify/{sid}/card").status_code == 200)
check("a teacher can't verify another teacher", fc.post(f"/faculty/verify/{oid}/reject").status_code == 404)
fc.post(f"/faculty/verify/{sid}/verify"); check("verified by the own teacher", one("select id_status from users where id=?", sid)["id_status"] == "verified" and "class teacher" in fv.identity(sid)["decided_by"])
check("student must set up the authenticator next", loc(sc.get("/dashboard")).endswith("/2fa/setup"))
sc.get("/2fa/setup"); ssec = one("select secret from user_totp where user_id=?", sid)["secret"]; check("every account has its own secret", ssec != sec)
sc.post("/2fa/setup", data=dict(code=twofa.now(ssec)))
check("student continues into the app", "/verify" not in loc(sc.get("/dashboard")) and "/2fa" not in loc(sc.get("/dashboard")))

# ---- an account from before this feature ----
A.q("insert into users(name,email,phone,pw,pay_status,access,class_id) values('Old Student','old@x.in','9333333333',?,'approved','free',?)", (A.make_pw("secret1"), cls["id"]))
old = client(); r = plogin(old, "old@x.in", class_code=cls["code"])
check("older account is not locked out, but must set up the authenticator", one("select id_status from users where email='old@x.in'")["id_status"] == "verified" and loc(old.get("/dashboard")).endswith("/2fa/setup"))

# ---- new phone, new codes, lost phone ----
fresh(); r = sc.post("/account/2fa", data=dict(password="wrong", code=twofa.now(ssec), act="codes")); check("new codes need the password", r.status_code == 302)
r = sc.post("/account/2fa", data=dict(password="secret1", code=twofa.now(ssec), act="codes")); check("new recovery codes replace the old ones", len(re.findall(r"select-all\">[A-Z0-9-]{14}<", txt(r))) == 8 and identity.codes_left(sid) == 8)
fresh(); sc.post("/account/2fa", data=dict(password="secret1", code=twofa.now(ssec), act="move"))
check("moving to a new phone forces a new set-up", loc(sc.get("/dashboard")).endswith("/2fa/setup") and sc.get("/2fa/setup").status_code == 200 and one("select secret from user_totp where user_id=?", sid)["secret"] != ssec)
ssec = one("select secret from user_totp where user_id=?", sid)["secret"]; sc.post("/2fa/setup", data=dict(code=twofa.now(ssec)))
lost = client(); check("reset request needs the password step first", loc(lost.post("/login/code/help")).endswith("/login"))
sc.get("/logout"); plogin(sc, "anil@x.in", class_code=cls["code"]); sc.post("/login/code/help", data=dict(note="Phone stolen"))
check("the request reaches the admin; nothing is reset by itself", "Phone stolen" in txt(adm.get("/admin/identity")) and one("select totp_on from users where id=?", sid)["totp_on"])
adm.post(f"/admin/identity/{sid}/reset2fa"); check("admin reset removes secret and codes and is logged", not one("select 1 from user_totp where user_id=?", sid) and identity.codes_left(sid) == 0 and one("select 1 from audit_log where action='totp_reset' and target=?", f"user #{sid}"))
r = plogin(sc, "anil@x.in", class_code=cls["code"]); check("after a reset the next login must set it up again", loc(sc.get("/dashboard")).endswith("/2fa/setup"))

# ---- admin view-as still works without passwords or codes ----
r = adm.post(f"/admin/viewas/{fid}", follow_redirects=True); check("admin view-as needs no second code", r.status_code == 200 and "/2fa" not in r.request.path and "/verify" not in r.request.path)
adm.post("/admin/viewas/stop"); r = adm.post("/admin/viewas/test/student", follow_redirects=True) if any(x.rule == "/admin/viewas/test/<kind>" for x in A.app.url_map.iter_rules()) else adm.get("/admin")
check("test accounts still open", r.status_code == 200)

# ---- identity cards are not temporary files ----
A.q("update identity_docs set created = localtimestamp - interval '400 days'"); n = one("select count(*) n from identity_docs")["n"]; fv.sweep(); A.purge()
check("24-hour clean-up never touches identity cards", one("select count(*) n from identity_docs")["n"] == n == 2 and fv.identity_bytes(sid))
adm = client(); admin_in(adm, "pw"); adm.post(f"/admin/user/{sid}/delete"); check("deleting the account removes the card", one("select count(*) n from identity_docs where user_id=?", sid)["n"] == 0)
print(f"\nALL {passed} CHECKS PASSED")
