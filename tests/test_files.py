"""Class doubts with files, who may open them and the student's card, and the 24-hour deletion (also after a restart, identity cards excluded)."""
import os, sys, io, re, json
os.environ["DATABASE_URL"] = os.environ.get("TEST_DATABASE_URL", "postgresql://postgres@localhost:55432/gp?sslmode=disable")
if not re.search(r"@(localhost|127\.0\.0\.1)(:\d+)?/", os.environ["DATABASE_URL"]):
    sys.exit("Refusing to run: these tests DELETE data. TEST_DATABASE_URL must be a local test database (localhost).")
os.environ.update(SECRET_KEY="t", ADMIN_USER="adm", ADMIN_PASS="pw", CLEANUP_SECONDS="0"); os.environ.pop("GROQ_API_KEY", None)
os.environ.update(ADMIN_PATH="adminlogin", ADMIN_TOTP_SECRET="JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import app as A, file_vault as fv, storage_manager as sm
A.app.config.update(TESTING=True, CSRF_OFF=True)
passed = 0
def check(name, cond):
    global passed
    print(("PASS " if cond else "FAIL ") + name); assert cond, name; passed += 1
def txt(r): return r.get_data(as_text=True)
def one(s, *a): return A.q(s, a, one=True)
def img(fmt="PNG", color="white"):
    from PIL import Image
    b = io.BytesIO(); Image.new("RGB", (80, 50), color).save(b, fmt); return b.getvalue()
def f(data, name): return (io.BytesIO(data), name)
pw = A.make_pw("secret1")
def user(name, email, role="student", cid=None, phone=""):
    return A.q("insert into users(name,email,phone,pw,role,pay_status,access,class_id,verified,id_number) values(?,?,?,?,?,'approved','free',?,true,'ID-'||?)", (name, email, phone, pw, role, cid, name), rid=True)
def login(email, fac=False, code=""):
    A._fails.clear(); c = A.app.test_client(); c.set_cookie("gp_demo", "1")
    c.post("/faculty/login" if fac else "/login", data=dict(email=email, password="secret1", class_code=code)); return c

RAO = user("Rao", "rao@x.in", "faculty"); DEVI = user("Devi", "devi@x.in", "faculty")
C1 = A.q("insert into classes(faculty_id,course,subjects,code) values(?,'B.Com II','[\"Accounting\"]','AAAA11')", (RAO,), rid=True)
C2 = A.q("insert into classes(faculty_id,course,subjects,code) values(?,'BA I','[\"History\"]','BBBB22')", (DEVI,), rid=True)
ANIL = user("Anil", "anil@x.in", cid=C1, phone="9111111111"); BALA = user("Bala", "bala@x.in", cid=C1); CHITRA = user("Chitra", "c@x.in", cid=C2)
rao, devi = login("rao@x.in", True), login("devi@x.in", True); anil, bala, chitra = login("anil@x.in", code="AAAA11"), login("bala@x.in", code="AAAA11"), login("c@x.in", code="BBBB22")
fv.identity_put(ANIL, "student", fv.check(type("F", (), dict(filename="id.png", read=lambda s, n=-1: img()))(), "id")[0], {}, dict(name="Anil"), "verified")

# ---- asking with files ----
t = txt(anil.get("/study"))
check("the 24-hour warning is shown next to the upload box", "Your uploaded file will be automatically deleted after 24 hours. Please download and save a copy before the deletion deadline." in t)
pdf = io.BytesIO(); from PIL import Image; Image.new("RGB", (60, 60), "gray").save(pdf, "PDF")
anil.post("/study/ask", data=dict(subject_name="Accounting", question="How is this ledger balanced?", files=[f(img("JPEG"), "photo.jpg"), f(pdf.getvalue(), "sheet.pdf"), f(img("WEBP"), "shot.webp")]))
d = one("select * from class_doubts"); did = d["id"]; files = A.q("select id, filename, kind, expires-created as life from temp_files order by id")
check("doubt keeps photo, PDF and screenshot", d["n_files"] == 3 and [x["filename"] for x in files] == ["photo.jpg", "sheet.pdf", "shot.webp"])
check("every file gets a 24-hour deadline", all(x["life"].total_seconds() == 86400 for x in files))
check("temporary uploads stay out of the permanent files table", one("select count(*) n from files")["n"] == 0)
check("student sees the status and the time left", "Submitted" in txt(anil.get("/study")) and re.search(r"2[34]h \d\dm left", txt(anil.get("/study"))))
check("teacher is notified", one("select 1 from notifications where user_id=? and title='New doubt from Anil'", RAO))
anil.post("/study/ask", data=dict(question="", files=[f(b"MZ\x90\x00evil", "x.exe")])); check("a program file is refused and leaves no empty doubt", one("select count(*) n from class_doubts")["n"] == 1)
anil.post("/study/ask", data=dict(question="", files=[f(img(), "only.png")])); check("a photo alone is enough", one("select count(*) n from class_doubts")["n"] == 2)

# ---- who can open what ----
fid = files[0]["id"]
check("student and own teacher can open the file", anil.get(f"/file/{fid}").data[:2] == b"\xff\xd8" and rao.get(f"/file/{fid}").status_code == 200)
check("downloads are private and not cached", "no-store" in anil.get(f"/file/{fid}").headers["Cache-Control"] and "attachment" in anil.get(f"/file/{fid}").headers["Content-Disposition"])
check("classmate, other teacher, other student and visitors can't", [x.get(f"/file/{fid}").status_code for x in (bala, devi, chitra)] == [404] * 3 and A.app.test_client().get(f"/file/{fid}").status_code == 302)
check("another teacher can't open the doubt, the card or the contact details", [devi.get(f"/faculty/doubt/{did}").status_code, devi.get(f"/faculty/doubt/{did}/card").status_code] == [404, 404])
check("students can't open the faculty page", anil.get(f"/faculty/doubt/{did}").status_code in (302, 403, 404))
t = txt(rao.get(f"/faculty/doubt/{did}"))
check("own teacher sees the student's details", "9111111111" in t and "ID-Anil" in t and "Open verified ID card" in t)
check("opening it sets Under Review and records the access", one("select status from class_doubts where id=?", did)["status"] == "review" and one("select 1 from audit_log where action='doubt_contact_viewed'") and "Under Review" in txt(anil.get("/study")))
check("own teacher opens the verified card; it is recorded", rao.get(f"/faculty/doubt/{did}/card").status_code == 200 and one("select 1 from audit_log where action='identity_card_viewed' and actor=?", "Rao #%d" % RAO))
A.q("update identity_docs set status='pending'"); check("a card that is not verified stays closed here", rao.get(f"/faculty/doubt/{did}/card").status_code == 404); A.q("update identity_docs set status='verified'")

# ---- answering with a file ----
check("another teacher can't answer", devi.post(f"/faculty/doubt/{did}/answer", data=dict(answer="xx")).status_code == 404)
rao.post(f"/faculty/doubt/{did}/answer", data=dict(answer="Total both sides first.", files=[f(pdf.getvalue(), "solution.pdf")]))
sol = one("select id from temp_files where kind='doubt_ans'")["id"]
check("answered with a solution file", one("select status, n_afiles from class_doubts where id=?", did) == {"status": "answered", "n_afiles": 1})
check("student is notified and downloads the solution", one("select 1 from notifications where user_id=? and title='Your teacher answered your doubt'", ANIL) and "solution.pdf" in txt(anil.get("/study")) and anil.get(f"/file/{sol}").data[:4] == b"%PDF")
check("the classmate can't download it", bala.get(f"/file/{sol}").status_code == 404 and bala.post(f"/study/doubt/{did}/close").status_code == 404)
anil.post(f"/study/doubt/{did}/close"); check("student closes the doubt; the card is no longer open to the teacher", "Closed" in txt(anil.get("/study")) and rao.get(f"/faculty/doubt/{did}/card").status_code == 404)

# ---- the deadline ----
A.q("update temp_files set expires=localtimestamp - interval '1 second' where kind='doubt'")
check("expired file can't be opened by its old link, even before the clean-up", anil.get(f"/file/{fid}").status_code == 404 and rao.get(f"/file/{fid}").status_code == 404)
check("pages say it was deleted", "deleted after 24 hours" in txt(anil.get("/study")))
sm_row = A.q("insert into files(sha256,size,mime,ext,backend,data) values('x',1,'text/plain','txt','db','a')", (), rid=True) if one("select 1 from information_schema.columns where table_name='files' and column_name='sha256'") else None
import importlib, subprocess      # a second process stands in for the server after a restart
out = subprocess.run([sys.executable, "-c", "import app,time;app.fv.sweep();time.sleep(.2);print(app.q('select count(*) n from temp_files',(),one=True)['n'])"], capture_output=True, text=True,
                     cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))), env=dict(os.environ))
check("after a restart the overdue files are removed, others stay", out.stdout.strip().endswith("1") and [x["kind"] for x in A.q("select kind from temp_files")] == ["doubt_ans"])
check("identity card and the doubt text are kept", fv.identity_bytes(ANIL) and one("select count(*) n from class_doubts")["n"] == 2)

# ---- stored in Supabase: the stored object is deleted too, and a failed delete is tried again ----
calls = []; ok = [False]
class R:
    def __init__(s, c, b=b""): s.status_code, s.content, s.text = c, b, ""
def fake(method, path, **k):
    calls.append((method, path, k.get("json"))); return R(200 if method != "DELETE" or ok[0] else 500)
old_sb, old_be = sm._sb, sm.backend; sm._sb = fake; sm.backend = lambda: "supabase"
up = fv.check(type("F", (), dict(filename="n.png", read=lambda s, n=-1: img()))(), "image")[0]
row, err = fv.temp_put(up, "memo", ANIL, 0); fv.identity_put(BALA, "student", up, {}, {}, "verified")
paths = [c[1] for c in calls if c[0] == "POST"]
check("temporary files and identity cards use separate private folders", "/temp/" in paths[0] and "/identity/" in paths[1])
A.q("update temp_files set expires=localtimestamp - interval '1 minute' where id=?", (row["id"],)); fv.sweep()
check("if storage refuses the delete, the row is kept for the next round", one("select 1 from temp_files where id=?", row["id"]))
ok[0] = True; fv.sweep(); dels = [c[2]["prefixes"][0] for c in calls if c[0] == "DELETE"]
check("then the stored file and the row both go; no identity path is ever deleted", not one("select 1 from temp_files where id=?", row["id"]) and dels and all(p.startswith("temp/") for p in dels))
sm._sb, sm.backend = old_sb, old_be
check("a page view also triggers the clean-up", (A.q("update temp_files set expires=localtimestamp - interval '1 minute'"), A.core._last_purge.__setitem__(0, 0), anil.get("/study"), one("select count(*) n from temp_files")["n"] == 0)[-1])
_b = io.BytesIO(); _im = Image.effect_noise((4000, 3000), 60).convert("RGB"); _ex = Image.Exif(); _ex[0x010F] = "PhoneMaker"; _im.save(_b, "JPEG", quality=92, exif=_ex); _raw = _b.getvalue()
_c = fv._small_card(dict(data=_raw, ext="jpg", mime="image/jpeg", name="card.png", size=len(_raw))); _o = Image.open(io.BytesIO(_c["data"]))
check("a big identity photo is stored small and without camera data", max(_o.size) == 1200 and _c["size"] == len(_c["data"]) < len(_raw) / 5 and not dict(_o.getexif()) and _c["name"] == "card.jpg")
print(f"\nALL {passed} CHECKS PASSED")
