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
  storage_manager, faculty_module, opportunities.
"""
import os, types
import core, ai_content, routes_account, routes_study, routes_tests, routes_faculty, routes_admin
from core import app, q, me, faculty_only, student_only, class_of, subjects_of, is_faculty, is_admin, ac, nt, fm, op, sec
from ai_content import ai

# backward compatibility: anything that used to be app.<name> (scripts, tests, shell) still works
for _m in (core, ai_content, routes_account, routes_study, routes_tests, routes_faculty, routes_admin):
    globals().update({k: v for k, v in vars(_m).items() if not k.startswith("__")})

fm.register(app, types.SimpleNamespace(q=q, me=me, faculty_only=faculty_only, student_only=student_only, class_of=class_of, subjects_of=subjects_of,
                                       is_faculty=is_faculty, ac=ac, nt=nt, ai=ai, audit=sec.audit, FACULTY_AI_PER_DAY=int(os.getenv("FACULTY_AI_PER_DAY", "20"))))
op.register(app, types.SimpleNamespace(q=q, me=me, faculty_only=faculty_only, student_only=student_only, class_of=class_of, is_faculty=is_faculty,
                                       is_admin=is_admin, ac=ac, nt=nt, fm=fm, audit=sec.audit))

if __name__ == "__main__": app.run(debug=True)
