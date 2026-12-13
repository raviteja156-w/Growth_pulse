"""Academic structure checks: departments, programmes, semesters, subjects, units, class links, semester moves, targeting, versioning."""
import os, sys, json
os.environ["DATABASE_URL"] = os.environ.get("TEST_DATABASE_URL", "postgresql://postgres@localhost:55432/gp?sslmode=disable")
if not __import__("re").search(r"@(localhost|127\.0\.0\.1)(:\d+)?/", os.environ["DATABASE_URL"]):
    sys.exit("Refusing to run: these tests DELETE data. TEST_DATABASE_URL must be a local test database (localhost).")
os.environ.update(SECRET_KEY="x" * 40, ADMIN_USER="adm", ADMIN_PASS="a-long-admin-pass"); os.environ.pop("GROQ_API_KEY", None)
os.environ.update(ADMIN_PATH="adminlogin", ADMIN_TOTP_SECRET="JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP"); sys.path.insert(0, os.path.dirname(os.path.abspath(__file__))); from gptest import admin_in
sys.path.insert(0, sys.argv[1] if len(sys.argv) > 1 else os.path.dirname(os.path.dirname(os.path.abspath(__file__))))      # project folder
import app as A, notifications as N, academics as AC, ai_gateway as GW
A.app.config.update(TESTING=True, CSRF_OFF=True)
passed = 0
def check(name, cond):
    global passed
    print(("PASS " if cond else "FAIL ") + name); assert cond, name; passed += 1
def client():
    A._fails.clear(); c = A.app.test_client(); c.set_cookie("gp_demo", "1"); return c
def user(e): return A.q("select * from users where email=?", (e,), one=True)
def one(sql, a=()): return A.q(sql, a, one=True)
def titles(e): return [n["title"] for n in N.visible(user(e))]

adm = client(); admin_in(adm, "a-long-admin-pass")
# ---- structure via admin ----
adm.post("/admin/academics/add/dept", data=dict(name="Commerce", code="COM"))
adm.post("/admin/academics/add/dept", data=dict(name="commerce"))
check("departments are unique (case-insensitive)", one("select count(*) n from departments")["n"] == 1)
com = one("select id from departments where name='Commerce'")["id"]
adm.post("/admin/academics/add/program", data=dict(department_id=com, name="B.Com (Computer Applications)", short="B.Com CA", years="3"))
bca = one("select id from programs")["id"]
for sem, nm in ((3, "Corporate Accounting"), (3, "Python Programming"), (3, "Business Statistics"), (4, "Cost Accounting"), (4, "Web Technologies")):
    adm.post("/admin/academics/add/subject", data=dict(program_id=bca, semester=str(sem), name=nm, kind="core"))
check("subjects added per semester", one("select count(*) n from subjects where program_id=? and semester=3", (bca,))["n"] == 3)
r = adm.post("/admin/academics/add/import", data=dict(csv="Department, Programme, Semester, Subject\nScience, B.Sc (MPCs), 1, Mechanics, PH101, core\nScience, B.Sc (MPCs), 1, Calculus\nScience, B.Sc (MPCs), 0, Bad semester\njust one field\nCommerce, B.Com (Computer Applications), 3, Corporate Accounting"), follow_redirects=True)
check("bulk import creates departments, programmes and subjects", one("select count(*) n from subjects s join programs p on p.id=s.program_id where p.name='B.Sc (MPCs)'")["n"] == 2 and one("select 1 from departments where name='Science'") is not None)
check("bulk import reports bad lines and skips existing subjects", b"Skipped" in r.data and one("select count(*) n from subjects where lower(name)='corporate accounting'")["n"] == 1)
adm.post("/admin/academics/add/import", data=dict(csv="Science, B.Sc (MPCs), 1, Mechanics"))
check("re-importing the same list adds nothing", one("select count(*) n from subjects")["n"] == 7)
check("admin academics page renders", adm.get(f"/admin/academics?p={bca}").status_code == 200)

# ---- units + versioning ----
py = one("select id from subjects where name='Python Programming'")["id"]
A.q("insert into ai_answers(scope,subject,qkey,question,answer,status) values('doubt',?,'k1','what is a list','A list is ...','auto')", (GW.norm_subject("Python Programming"),))
units = "Unit 1 - Basics: variables, data types, operators\nUnit II: Control flow | if, loops, break\nFunctions and modules"
adm.post(f"/admin/academics/subject/{py}", data=dict(name="Python Programming", code="BC303", kind="core", semester="3", units=units))
s = AC.subject(py)
check("units parsed (prefix 'Unit 1 -' removed, ':' and '|' both work)", [u["title"] for u in s["units"]] == ["Basics", "Control flow", "Functions and modules"] and s["units"][1]["topics"] == "if, loops, break")
check("syllabus version goes up when units change", s["syllabus_version"] == 2)
check("cached AI answers for that subject are marked outdated", one("select status from ai_answers where qkey='k1'")["status"] == "outdated")
adm.post(f"/admin/academics/subject/{py}", data=dict(name="Python Programming", code="BC303", kind="core", semester="3", units=units))
check("saving the same units again does not bump the version", AC.subject(py)["syllabus_version"] == 2)
r = adm.post(f"/admin/academics/subject/{py}", data=dict(name="Corporate Accounting", semester="3", units=units), follow_redirects=True)
check("renaming into a duplicate subject is refused cleanly", r.status_code == 200 and AC.subject(py)["name"] == "Python Programming")

# ---- faculty classes linked to programme + semester ----
def faculty(nm, em, ph):
    c = client(); c.post("/faculty/register", data=dict(name=nm, email=em, phone=ph, password="secret1", confirm="secret1"))
    adm.post(f"/admin/user/{user(em)['id']}/approvefac"); c.post("/faculty/login", data=dict(email=em, password="secret1")); return c
rao = faculty("Prof Rao", "rao@gdc.in", "9000000001"); devi = faculty("Prof Devi", "devi@gdc.in", "9000000002")
r = rao.get("/faculty/class/new"); check("class form offers the programmes", b"B.Com (Computer Applications)" in r.data)
rao.post("/faculty/class/new", data={"course_0": "", "program_0": str(bca), "sem_0": "3"})
c1 = one("select * from classes where faculty_id=?", (user("rao@gdc.in")["id"],))
check("picking a programme fills the course name and the semester's subjects", c1["course"] == "B.Com CA · Semester 3" and c1["program_id"] == bca and c1["semester"] == 3 and len(json.loads(c1["subjects"])) == 3)
check("all 3 subjects linked to the class", one("select count(*) n from class_subjects where class_id=?", (c1["id"],))["n"] == 3)
rao.post(f"/faculty/class/{c1['id']}", data={"course_0": "B.Com CA 2nd year", "program_0": str(bca), "sem_0": "3", "subjects_0": ["Python Programming", "My own extra subject"]})
check("faculty can keep only the subjects they teach (+ free-text extras)", one("select count(*) n from class_subjects where class_id=?", (c1["id"],))["n"] == 1 and "My own extra subject" in one("select subjects from classes where id=?", (c1["id"],))["subjects"])
devi.post("/faculty/class/new", data={"course_0": "Old style class", "subjects_0": ["English"]})
legacy = one("select * from classes where course='Old style class'")
check("classes without a programme still work (old style)", legacy and legacy["program_id"] is None)
r = rao.get("/faculty/classes"); check("faculty card shows programme, year and semester", b"Year 2 \xc2\xb7 Semester 3" in r.data and b"Move to next semester" in r.data)

# ---- students ----
def student(nm, em, ph, code):
    c = client(); c.post("/register", data=dict(name=nm, email=em, phone=ph, class_code=code, password="secret1", confirm="secret1"))
    A.q("update users set pay_status='approved', access='free' where email=?", (em,)); return c
anil = student("Anil", "anil@x.in", "9111111101", c1["code"]); old = student("Olga", "olga@x.in", "9111111102", legacy["code"])
r = anil.get("/dashboard"); t = r.get_data(as_text=True)
check("student home shows department, year and semester", "Commerce · Year 2 · Semester 3" in t)
check("student home lists the class's subjects with unit counts", "Python Programming" in t and "3 units" in t and f"/subject/{py}" in t)
r = anil.get(f"/subject/{py}"); t = r.get_data(as_text=True)
check("subject page shows the units and topics", r.status_code == 200 and "Control flow" in t and "if" in t and "Plan this unit" in t)
r = anil.get(f"/new/college?sid={py}&unit=2"); t = r.get_data(as_text=True)
check("'Plan this unit' pre-fills the subject and that unit's topics", 'value="Python Programming"' in t and "Unit 2: Control flow - if, loops, break" in t and "Unit 1" not in t)
r = anil.get(f"/new/college?sid={py}"); check("'whole subject' pre-fills every unit", "Unit 1: Basics" in r.get_data(as_text=True) and "Unit 3: Functions" in r.get_data(as_text=True))
t = old.get("/dashboard").get_data(as_text=True)
check("student in an old-style class still sees the old subject chips", "English" in t and "Semester" not in t.split("My class")[1][:400])
A.q("update subjects set active=false where name='Business Statistics'")
check("turned-off subjects are hidden from students", anil.get("/subject/%d" % one("select id from subjects where name='Business Statistics'")["id"]).status_code == 404)

# ---- notifications by department / programme / year / semester ----
sci = one("select id from departments where name='Science'")["id"]; bsc = one("select id from programs where name='B.Sc (MPCs)'")["id"]
devi.post("/faculty/class/new", data={"course_0": "", "program_0": str(bsc), "sem_0": "1"})
bsc_cls = one("select * from classes where program_id=?", (bsc,)); deepa = student("Deepa", "deepa@x.in", "9111111103", bsc_cls["code"])
for title, seg in (("Commerce dept notice", dict(department_id=com)), ("Science dept notice", dict(department_id=sci)), ("Year 2 notice", dict(year="2")),
                   ("Semester 1 notice", dict(semester="1")), ("B.Com CA only", dict(program_id=bca)), ("Any segment", {})):
    adm.post("/admin/notify", data=dict(title=title, audience="segment", **{k: str(v) for k, v in seg.items()}))
ta, td, to = titles("anil@x.in"), titles("deepa@x.in"), titles("olga@x.in")
check("department notice reaches only that department", "Commerce dept notice" in ta and "Commerce dept notice" not in td and "Science dept notice" in td and "Science dept notice" not in ta)
check("year notice reaches Year 2 (Semester 3) only", "Year 2 notice" in ta and "Year 2 notice" not in td)
check("semester notice reaches Semester 1 only", "Semester 1 notice" in td and "Semester 1 notice" not in ta)
check("programme notice reaches that programme only", "B.Com CA only" in ta and "B.Com CA only" not in td)
check("unlinked classes are not matched by department/year filters", not any(x in to for x in ("Commerce dept notice", "Year 2 notice", "Semester 1 notice")) and "Any segment" in to)
check("faculty are not matched by student segments", "Commerce dept notice" not in titles("rao@gdc.in"))
adm.post("/admin/notify", data=dict(title="Prog + wrong dept", audience="segment", program_id=str(bca), department_id=str(sci)))
check("a programme always uses its own department", "Prog + wrong dept" in titles("anil@x.in"))

# ---- syllabus change notifies linked classes ----
adm.post(f"/admin/academics/subject/{py}", data=dict(name="Python Programming", semester="3", units=units + "\nFile handling: open, read, write"))
check("students of linked classes are told the syllabus changed", "Syllabus updated: Python Programming" in titles("anil@x.in") and "Syllabus updated: Python Programming" not in titles("deepa@x.in"))

# ---- moving to the next semester ----
check("another faculty cannot move this class", devi.post(f"/faculty/class/{c1['id']}/semester").status_code == 404)
check("students cannot move a class", anil.post(f"/faculty/class/{c1['id']}/semester").status_code == 302 and one("select semester from classes where id=?", (c1["id"],))["semester"] == 3)
r = rao.post(f"/faculty/class/{c1['id']}/semester")
c1b = one("select * from classes where id=?", (c1["id"],))
check("next semester: class moves to Semester 4 with its subjects", c1b["semester"] == 4 and "Cost Accounting" in c1b["subjects"] and "/faculty/class/" in r.headers["Location"])
t = anil.get("/dashboard").get_data(as_text=True)
check("students follow automatically (Semester 4 subjects shown)", "Semester 4" in t and "Web Technologies" in t and "Python Programming" not in t.split("My class")[1][:2000])
check("students are notified of the move", "Your class moved to Semester 4" in titles("anil@x.in"))
A.q("update classes set semester=6 where id=?", (c1["id"],))
rao.post(f"/faculty/class/{c1['id']}/semester")
check("cannot move past the last semester", one("select semester from classes where id=?", (c1["id"],))["semester"] == 6)

# ---- admin linking + delete protection + access ----
adm.post(f"/admin/academics/class/{legacy['id']}", data=dict(program_id=str(bca), semester="4"))
check("admin can link an old-style class", one("select program_id, semester from classes where id=?", (legacy["id"],))["semester"] == 4)
adm.post(f"/admin/academics/dept/{com}/delete")
check("a department with programmes cannot be deleted", one("select 1 from departments where id=?", (com,)) is not None)
adm.post(f"/admin/academics/program/{bca}/delete")
check("a programme with classes cannot be deleted", one("select 1 from programs where id=?", (bca,)) is not None)
used = one("select subject_id from class_subjects limit 1")["subject_id"]
adm.post(f"/admin/academics/subject/{used}/delete")
check("a subject used by a class is turned off, not deleted", one("select active from subjects where id=?", (used,))["active"] is False)
check("students cannot open the structure admin", anil.get("/admin/academics").status_code == 404 and anil.post("/admin/academics/add/dept", data=dict(name="Hack")).status_code == 404)
check("faculty cannot open the structure admin", rao.get("/admin/academics").status_code == 404 and one("select 1 from departments where name='Hack'") is None)
# ---------- editing departments and programmes ----------
def flashes(r):
    with r_client.session_transaction() as ss: return " ".join(m for _, m in ss.get("_flashes", []))
d0 = one("select * from departments order by id limit 1"); d1 = A.q("insert into departments(name) values ('Science Dept') returning id", one=True)["id"]
pg = one("select p.*, (select max(semester) from subjects s where s.program_id=p.id) maxsem from programs p where exists (select 1 from subjects s where s.program_id=p.id) order by id limit 1")
before_subj = one("select count(*) n from subjects where program_id=?", (pg["id"],))["n"]
r_client = adm
r = adm.post(f"/admin/academics/dept/{d0['id']}/edit", data=dict(name="  Commerce   & Management ", code="CM"))
check("admin renames a department (spaces tidied) and changes its code", one("select name, code from departments where id=?", (d0["id"],)) == {"name": "Commerce & Management", "code": "CM"})
r = adm.post(f"/admin/academics/dept/{d0['id']}/edit", data=dict(name="science dept"))
check("renaming to another department's name (any case) is refused", "already exists" in flashes(r) and one("select name from departments where id=?", (d0["id"],))["name"] == "Commerce & Management")
r = adm.post(f"/admin/academics/dept/{d0['id']}/edit", data=dict(name="   "))
check("an empty department name is refused", "Fill in" in flashes(r) and one("select name from departments where id=?", (d0["id"],))["name"] == "Commerce & Management")
r = adm.post(f"/admin/academics/program/{pg['id']}/edit", data=dict(name="B.Com (Computer Applications) Hons", short="B.Com CA H", years=str(pg["years"]), department_id=str(d1)))
np_ = one("select * from programs where id=?", (pg["id"],))
check("admin renames a programme, its short name, and moves it to another department", np_["name"] == "B.Com (Computer Applications) Hons" and np_["short"] == "B.Com CA H" and np_["department_id"] == d1)
check("subjects and units stay with the renamed programme", one("select count(*) n from subjects where program_id=?", (pg["id"],))["n"] == before_subj)
too_short = max(1, (pg["maxsem"] + 1) // 2 - 1)
if (pg["maxsem"] or 0) > 2:
    r = adm.post(f"/admin/academics/program/{pg['id']}/edit", data=dict(name=np_["name"], years=str(too_short), department_id=str(d1)))
    check(f"cannot shorten a programme below the semesters it uses (sem {pg['maxsem']})", "needs at least" in flashes(r) and one("select years from programs where id=?", (pg["id"],))["years"] == np_["years"])
r = adm.post(f"/admin/academics/program/{pg['id']}/edit", data=dict(name=np_["name"], years="4", department_id="999999"))
check("a programme cannot be moved to a department that does not exist", "Pick the department" in flashes(r) and one("select department_id from programs where id=?", (pg["id"],))["department_id"] == d1)
other = A.q("insert into programs(department_id, name) values (?, 'B.Sc MPCs') returning id", (d1,), one=True)["id"]
r = adm.post(f"/admin/academics/program/{other}/edit", data=dict(name="b.com (computer applications) hons", years="3", department_id=str(d1)))
check("renaming to another programme's name is refused", "already exists" in flashes(r) and one("select name from programs where id=?", (other,))["name"] == "B.Sc MPCs")
t = adm.get(f"/admin/academics?p={pg['id']}").get_data(as_text=True)
check("the page shows Edit buttons and the edit form with current values", 'id="editprog"' in t and 'value="B.Com (Computer Applications) Hons"' in t and "/edit" in t)
check("an unknown department or programme id is a 404", adm.post("/admin/academics/dept/999999/edit", data=dict(name="X")).status_code == 404
      and adm.post("/admin/academics/subject/1/edit", data=dict(name="X")).status_code == 404)
check("students and faculty cannot edit (404) and nothing changes",
      anil.post(f"/admin/academics/dept/{d0['id']}/edit", data=dict(name="Hacked")).status_code == 404
      and rao.post(f"/admin/academics/program/{pg['id']}/edit", data=dict(name="Hacked", department_id=str(d1))).status_code == 404
      and one("select 1 from departments where name='Hacked'") is None and one("select 1 from programs where name='Hacked'") is None)
check("edits are in the audit log", one("select 1 from audit_log where action like ? limit 1", ("%academics_edit%",)) is not None)
check("RLS on the new tables", all(r["relrowsecurity"] for r in A.q("select relrowsecurity from pg_class where relname in ('departments','programs','subjects','units','class_subjects')")))
print(f"\nALL {passed} CHECKS PASSED")
