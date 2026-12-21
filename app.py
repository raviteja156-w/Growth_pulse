"""GrowthPulse entry point (Render runs `gunicorn app:app`).

The code is split by area; every URL and endpoint name is unchanged:
  core.py            app object, database + schema, accounts, sessions, decorators, the request gate
  ai_content.py      AI helpers: tutor, cleanup, research, professor notes, previous-year questions
  routes_account.py  public pages, register/login, password, devices, payment, profile, notification centre
  routes_study.py    dashboard, study plans, shared notes generator, course days, AI questions
  routes_tests.py    tests, previous-year papers, analysis, retraining, doubts
  routes_faculty.py  faculty classes, class codes, announcements
  routes_admin.py    hidden admin area
  plus the feature modules: ai_gateway, security, notifications, academics, notes_generator,
  unit_notes (long PDF notes for one unit of the student's own syllabus copy), storage_manager, faculty_module, opportunities,
  i18n (languages of the faculty pages, texts in lang_faculty.txt), doc_viewer (opens files inside the app).
"""
import os, types
import file_vault as fv, identity, syllabus as sy, practice_sets as ps, class_tests as ct, semester as se
import doc_viewer, i18n, unit_notes, unit_set
import core, ai_content, routes_account, routes_study, routes_tests, routes_faculty, routes_admin
from core import app, q, me, faculty_only, student_only, class_of, subjects_of, is_faculty, is_admin, ac, nt, fm, op, sec
from ai_content import ai, aj

# backward compatibility: anything that used to be app.<name> (scripts, tests, shell) still works
for _m in (core, ai_content, routes_account, routes_study, routes_tests, routes_faculty, routes_admin):
    globals().update({k: v for k, v in vars(_m).items() if not k.startswith("__")})

identity.register(app, types.SimpleNamespace(q=q, me=me, aj=aj, nt=nt, audit=sec.audit, is_faculty=is_faculty, is_admin=is_admin, faculty_only=faculty_only, throttled=core.throttled,
                                             note_fail=core.note_fail, client_ip=core.client_ip, login_user=core.login_user, home_for=core.home_for, LIMIT_MSG=core.LIMIT_MSG,
                                             fails=core._fails, chk_pw=core.chk_pw))
fm.register(app, types.SimpleNamespace(q=q, me=me, faculty_only=faculty_only, student_only=student_only, class_of=class_of, subjects_of=subjects_of,
                                       is_faculty=is_faculty, ac=ac, nt=nt, ai=ai, audit=sec.audit, FACULTY_AI_PER_DAY=int(os.getenv("FACULTY_AI_PER_DAY", "20"))))
op.register(app, types.SimpleNamespace(q=q, me=me, faculty_only=faculty_only, student_only=student_only, class_of=class_of, is_faculty=is_faculty,
                                       is_admin=is_admin, ac=ac, nt=nt, fm=fm, audit=sec.audit))

sy.register(app, types.SimpleNamespace(q=q, me=me, aj=aj, nt=nt, ac=ac, fm=fm, audit=sec.audit, faculty_only=faculty_only))
ps.register(app, types.SimpleNamespace(q=q, me=me, ai=ai, nt=nt, fm=fm, op=op, sy=sy, audit=sec.audit, faculty_only=faculty_only, student_only=student_only, class_of=class_of))
ct.register(app, types.SimpleNamespace(q=q, me=me, aj=aj, nt=nt, fm=fm, sy=sy, audit=sec.audit, faculty_only=faculty_only, student_only=student_only, class_of=class_of))
se.register(app, types.SimpleNamespace(q=q, me=me, ai=ai, aj=aj, ac=ac, sy=sy, sm=core.sm, student_only=student_only, class_of=class_of, STYLE=ai_content.STYLE, MATH_STYLE=ai_content.MATH_STYLE))

i18n.register(app, types.SimpleNamespace(me=me, is_faculty=is_faculty, pre=identity._pre))
doc_viewer.register(app, types.SimpleNamespace(q=q, me=me, faculty_only=faculty_only, may_open=fm.H.may_open, audit=sec.audit))
unit_notes.register(app, types.SimpleNamespace(q=q, me=me, paid=core.paid, class_of=class_of, ai=ai, find=lambda *a: routes_study.ng._find(*a), safe_url=ai_content.safe_url, throttled=core.throttled, note_fail=core.note_fail,
                                               set=unit_set, outside=core.is_outside, start=routes_study.notes_start, per_day=lambda: routes_study.NOTES_PER_DAY, left=routes_study.notes_left))
def _room():
    cap = core.gw.setting_int("ai_daily_tokens"); return not cap or core.gw.tokens_today() < cap * unit_set.AI_SHARE
unit_set.register(app, types.SimpleNamespace(q=q, me=me, paid=core.paid, class_of=class_of, nt=nt, room=_room, throttled=core.throttled, note_fail=core.note_fail,
                                             search_ai=ai_content.search_ai, search_hits=ai_content.search_hits))
app.jinja_env.globals.update(UPLOAD_WARNING=fv.WARNING)
fv.start_worker()      # deletes 24-hour files and finished class tests, also right after a restart


import assistant as _asst
_asst.register(app, types.SimpleNamespace(q=q, me=me, paid=core.paid, ai=ai, aj=aj, class_of=class_of, text_from=core.text_from, un=unit_notes, doc_viewer=doc_viewer,
                                          search_ai=ai_content.search_ai, search_hits=ai_content.search_hits, clean=ai_content.clean, safe_url=ai_content.safe_url, find_pyq=ai_content.find_pyq))

if __name__ == "__main__": app.run(debug=True)
