# GDC Khairatabad Platform: implementation plan

This plan upgrades the existing GrowthPulse app in place. Nothing that works today is removed.

## 1. What exists today (inspection summary)

| Area | Current state |
|---|---|
| Stack | One Flask file (`app.py`, ~1,800 lines), Jinja templates, Tailwind via CDN, Gunicorn on Render (1 worker, 32 threads) |
| Database | Supabase Postgres through `psycopg2` (`DATABASE_URL`). Schema is created and migrated by the `SCHEMA` list at start-up (idempotent `create … if not exists` / `alter … add column if not exists`). No ORM, no Supabase Auth |
| Tables | `users`, `payments`, `courses`, `results`, `checkins`, `lessons`, `chats`, `progress`, `doubts`, `iq`, `settings`, `topicx`, `classes`, `devices`, `notes_cache`, `jobs` |
| Auth | Own email + password (werkzeug hashes), Flask session + per-device token (`devices` table, max 2 devices), roles `student` / `faculty`, faculty need admin approval, hidden admin at `/adminlogin` (env credentials) |
| Access | Students need a ₹50 payment approved by the admin (`@paid`) before any feature works |
| AI | Groq only. `groq_post()` (global semaphore + 429 retry), `ai()` (gpt-oss-120b → gpt-oss-20b), vision models for photos, `groq/compound` for web search |
| Notes generator | Part of "Build my plan": web search for professor notes (`find_notes`: search model → parse sources + pages the search tool opened → dead links dropped → university pages first → **top 5 kept**) → `verify_group` compares the sources, corrects them, writes handwritten notes with source links. Cached 14 days per subject+course in `notes_cache` |
| Other AI | Day lessons (cached per course/day), topic explain (cached per course), doubts, Ask-AI, bot, MCQ/descriptive tests, grading, coach analysis, previous-year-question search |
| Faculty | Create classes with a class code + subjects, see their students. Nothing else yet |

Notes:
* The notes search kept **at most 5** sources (`cand[:5]`). Phase 1 raised this to 6 without changing the rest of the workflow.
* There is no standalone "type a topic → get notes" screen. Notes only come out of building a plan. Phase 2 adds the standalone generator, built on the same `find_notes` + `verify_group` pipeline.

## 2. Guiding rules

* Backward-compatible: only `create table if not exists` / `add column if not exists`. No table is dropped or renamed. Existing rows stay valid.
* Every AI call goes through one gateway (`ai_gateway.py`).
* Database first, AI last: cached answers, saved notes, question banks and faculty material are always checked before a model is called.
* Deterministic code for scoring, attendance and calculators.
* Only free-tier providers are enabled by default. A provider without an API key is never called.

## 3. Phases

### Phase 1: AI gateway, answer cache, usage limits (done)
* `ai_gateway.py`: a model registry stored in a new `ai_models` table and seeded from defaults (Groq gpt-oss-120b, gpt-oss-20b, llama-3.3-70b, llama-3.1-8b, plus search and vision models). Any OpenAI-compatible provider (OpenRouter, Cerebras, Gemini's OpenAI endpoint, …) can be added through env and is used only when its key is set.
* Task routing: `simple`, `chat`, `notes`, `reasoning`, `summary`, `search`, `vision` each prefer a different model tier.
* Fallback on 429, quota, 5xx, 404/400 "model not found", and connection failures. Per-model circuit breaker with exponential cool-down. Short provider-wide back-off after a 429, because models of one provider share organisation limits. A **read timeout is never re-sent** (the first request may still finish and use tokens).
* Limits: global daily token budget, per-user daily AI requests, global concurrency. When the budget is used up or every model is down, users get a clear message and every non-AI feature keeps working.
* Shared answer cache (`ai_answers`): exact → normalised → fuzzy match inside the same scope and subject, with version checks, expiry and quality status. Only answers without private context (no photos, no uploaded files, no weak-topic analysis) go into the shared cache.
* Usage statistics aggregated per day/model/task (`ai_usage`): small, no per-request log rows.
* Notes reuse: when a classmate already has verified notes for the same subject + class (and no personal concern), they are reused instead of verified again.
* Notes search now asks for and keeps 6 sources.
* Admin page `/admin/ai`: models (enable/disable, reorder, cool-down state, last success/failure), today's requests, tokens, fallbacks, cache hit rate, budget settings.

### Phase 2: Decisions applied + visual redesign (done)
* **Class code**: checked at sign-up (must belong to an approved faculty member and be open for joining). One contact number = one student account = one class. Students log in with email + password + the code of their own class. Faculty can close or reopen a code for new students.
* **₹79 per month** (env `PRICE`): each approved screenshot adds 30 days after the current end date. Access locks automatically when the month ends (`pay_status='expired'`) and unlocks on renewal. Students can renew early. Students who paid the old one-time ₹50 get 30 days from the switch-over. Admin-given free access is not affected.
* **Design** (from the reference image): pure black, `#39FF14` accents, Poppins, rounded dark + neon stat tiles, pill chips, study heatmap, top bar + slide-out menu, bottom navigation on phones. Old colour classes are remapped in one Tailwind config, so every page uses the new palette. The handwritten-notes paper look is kept on purpose.

### Phase 3: Student dashboard + academic module (structure done)
* Done and tested (45 checks): `academics.py`. Tables `departments`, `programs`, `subjects` (per semester, with syllabus version), `units`, `class_subjects`; classes get `program_id` + `semester` (year = semester / 2). Old free-text classes keep working.
* Admin page `/admin/academics`: departments, programmes, subjects per semester, units editor, bulk CSV import, link class codes, turn on/off, safe delete (refused while in use).
* Faculty pick programme + semester when creating/editing a class (subjects filled in for them) and can move the whole class to the next semester in one click (students are notified).
* Students: semester subjects on the home page, a page per subject with its units, "Plan this unit / whole subject" pre-fills the study plan.
* Changing a subject's units bumps its syllabus version, marks cached AI answers for it outdated and notifies linked classes.
* Announcements can target department / programme / year / semester.
* Upcoming exams, assignment deadlines and the study centre were added with the faculty module (Phase 5).
* Original plan:
* Tables `departments`, `programs`, `subjects`, `units` linked to the existing `classes`: Course → Department → Year → Semester → Subject → Unit.
* Home dashboard additions: announcements, upcoming exams, assignment deadlines, new notes, opportunities, daily recommendation.
* Study centre: faculty materials, previous papers, filters and search.

### Phase 4: Six-source notes generator (notes generator done)
* Done and tested (36 checks): `notes_generator.py` + page `/notes`. Pick a subject and unit from the class (or type any subject/topics), Simple or Detailed, optional important questions (2/5/10 marks).
* Uses the existing six-source research and verification. Database first: one shared copy per subject + unit + level + syllabus version in `notes_library`; the next student gets it instantly with no AI call.
* Only shareable input goes into the shared copy (no concern, mood or weak topics). Daily limit on NEW generations (`NOTES_PER_DAY`, default 4); opening existing notes is unlimited; failed attempts don't count.
* My notes (bookmarks), popular notes of the semester, PDF download, "Check sources again" after 7 days (kept as-is if the sources did not change).
* Changing a subject's units marks its notes outdated: saved copies stay readable with a notice and a button for the new version. Unsaved copies nobody opened for 180 days are cleaned up; saved notes are never deleted.
* Standalone page (subject / unit / topic, simple or detailed, important questions) on the existing `find_notes` + `verify_group` pipeline (6 sources).
* Shared `notes_library` with `source_hash` and `syllabus_version`; reuse before generating, regenerate only on change. Save, bookmark, download as PDF.

### Phase 5: Faculty module (done)
* Done and tested (72 checks): `faculty_module.py` + `storage_manager.py`. Class workspace per class: materials, assignments, exams, attendance, internal marks, doubts, insights.
* Materials: upload (type checked from the file bytes, size limit, SHA-256 dedupe), draft/publish/unpublish/archive, new versions keep old files, delete only by the owner after typing the title. Files served only through the app's permission check (Supabase Storage private bucket when keys are set, else database).
* AI assistant: summary / MCQs / important questions as drafts; faculty edit + approve; outdated when a new version is uploaded; no AI call for files without text; daily limit per teacher.
* Assignments with submissions (file or text), deadlines, late rules, marks + feedback (audited, student notified). Exams on student home. Attendance and internal marks with old -> new values in the audit log.
* Doubts inbox (5 per student per day), class insights (names only on request), question-paper generator (draft -> edit -> approve -> print/PDF, never shown to students).
* Students: study centre (materials, summaries, practice quiz, assignments, exams, attendance, marks, ask teacher) and a "Coming up" card on home. Free by default (`STUDY_PAID=1` to require the plan).
* Original plan:
* `materials` + `material_versions` (SHA-256 dedupe, size/type limits, Supabase Storage instead of `bytea`), publish / unpublish / archive / delete own.
* AI faculty assistant (summary, MCQs, important questions) saved as **drafts** for review; marked outdated when the material changes.
* Assignments + submissions + marks/feedback, targeted announcements, question-paper generator (draft → edit → approve → PDF, never auto-published), doubts inbox, insights (aggregated by default), attendance and internal marks with `audit_log`.

### Phase 6: Opportunities and preparation (done)
* Done and tested (51 checks): `opportunities.py`. One `opportunities` table (job, internship, apprenticeship, walk-in, scholarship, scheme, govt exam, workshop, hackathon) with official link (http/https only), deadline, last-verified date; expired entries hide themselves.
* Admin and faculty post directly; student suggestions (3/day) wait for approval; students report wrong/fake entries once each; "Checked today" clears reports. Saved entries get one reminder 3 days before the deadline. New "Opportunities" notification type (can be muted).
* Scholarship checker: rules typed by the admin (income, category, gender, marks, year, domicile, disability), checked in the request; answers never stored. Shows eligible / maybe / not eligible with reasons.
* Question bank (bulk paste, duplicates skipped), section practice graded on the server (not stored), daily challenge (same 10 for everyone, one try, server-checked), streaks and a 7-day leaderboard (first name + initial, can hide).
* Hubs: government exams, placement, skills = matching opportunities + curated links + practice.
* Personal tracker: own attendance/marks kept apart from official records, with the "attend N more / can miss N" 75% calculator.
* The college must enter the real opportunities, scholarship rules, questions and links; nothing is pre-filled.
* Original plan:
* One `opportunities` table (jobs, internships, apprenticeships, walk-ins, scholarships, schemes, workshops, hackathons) with `kind`, deadline, official link and `last_verified`; admin/faculty moderation; bookmarks.
* Scholarship eligibility checker: deterministic rules, answers not stored.
* Government exam hub, skills centre, placement prep, daily challenge and leaderboards on a reusable `question_bank` (no AI per quiz).
* Attendance/marks tracker: student-entered and official records kept apart.

### Phase 7: Notifications (Part 11) (done)
* Done and tested (41 checks): `notifications.py`. Bell with unread count, notification centre with filters, mark one / mark all read, per-user settings (important, payment and account notices cannot be muted), unread notices on the student home page.
* Admin announcements to everyone / all students / all faculty / one course / one class; faculty announcements to their own classes, with "seen by" counts. Automatic notices: payment approved/rejected, plan ending in 3 days, plan ended, faculty approved, new student joined, welcome.
* One row per announcement (not per student), "mark all read" is one timestamp, duplicates are blocked by a dedupe key, expired notices are deleted hourly. Links are limited to pages inside the app; text is escaped.
* Department / year / semester targeting: columns exist, matching switches on with the academic structure (Phase 3).
* Original plan:
* `notifications` (one row per announcement, with target: department / course / year / semester / class) + `notification_reads` (user, notification). One row per event instead of one per student keeps storage small for 4,000 students.
* De-duplication key per event, daily cap per user, per-user preferences (categories on/off), mark as read, expiry + scheduled clean-up.

### Phase 8: Security and permissions (Part 12) (done)
* Done and tested (37 security checks): RLS on every table + public API roles revoked (`security.py`, runs on every start), CSRF tokens on every form and fetch, security headers, no caching of private pages, HttpOnly/SameSite/Secure cookies, real client IP behind Render's proxy (forged headers ignored), admin login lock-out (5 tries / 15 min) and 8-hour admin sessions, AI limit 6/min per student, POST flood limit, upload checks (real images only, PDF page cap, image-bomb limit), profile phone uniqueness, safe redirects, `audit_log` (admin + faculty + account actions, no passwords) with the admin page /admin/security.
* Original plan:
* **Enable Row Level Security on every table** with no public policies. The Flask server connects as the table owner, so the app keeps working, while Supabase's public REST API can no longer read the tables. Highest priority.
* CSRF tokens on all forms (none today), secure session cookies, rate limits on every AI and upload endpoint, upload type/size validation, `audit_log` for admin and faculty actions on marks, attendance, materials and users.
* Role checks stay server-side (`@faculty_only`, `@paid`, admin session). SQL already uses parameters everywhere; Jinja auto-escapes HTML.
* Note: the app has its own login (hashed passwords in the `users` table), not Supabase Auth. Moving 4,000 accounts to Supabase Auth would force every user to reset their password, so the plan keeps the existing login and hardens it.

### Phase 9: Architecture, performance, storage (Part 13) (done)
* Done and tested: `app.py` split into `core.py`, `ai_content.py`, `routes_account.py`, `routes_study.py`, `routes_tests.py`, `routes_faculty.py`, `routes_admin.py`
  (imports generated from the code and checked with pyflakes). Every URL and endpoint name is unchanged; `app.py` is the entry point (`gunicorn app:app`).
* Done and tested (43 checks, `test_jobs_admin`): Jobs for you on the Opportunities page (`jobs.py`): roles matched to the student's course, live postings with
  direct apply links from Adzuna/Jooble (free keys, shared 6 h cache, daily call cap, fresher filter, only role + city sent), and one-tap searches on Naukri,
  LinkedIn, Indeed, Foundit, Shine, Internshala, Apna and Google Jobs. LinkedIn/Naukri are not scraped (their terms forbid it).
* Done and tested: admin login moved to a secret link (`ADMIN_PATH`) with authenticator-app 2FA (`twofa.py`, codes usable once, 5-minute code step,
  lockout after 5 wrong tries, `ADMIN_2FA_RESET` for a lost phone). Admin pages answer 404 to everyone else.
* Done and tested: Admin > Fresh start: deletes all data after the typed phrase + a fresh authenticator code; keeps settings, AI models and the audit log.
* Done: responsive check of every student, faculty and admin page at 320/360/768/1024/1366 px (no sideways scrolling); cards and inputs may shrink site-wide.
* Done and tested: prebuilt CSS (`static/tw.css`, built from `tailwind/`, Tailwind 3.4.17) replaces the CDN script. Compared element by element
  against the CDN version on 70 page views (public, student, faculty, admin; phone and laptop widths): same layout; one minifier colour rounding found and fixed (student pages re-checked: identical).
* Done and tested (28 checks, `test_scale`, 4,500 students in 75 classes): admin "All users" searched on the server and paged 50 at a time;
  "Remove unpaid" list capped at 500 per visit; 18 new indexes for per-student / per-class lookups (created at start-up).
* Retention: already automatic (doubts 24 h, payment screenshots, notes 180 days, audit 365 days, job cache 3 days); student records are never auto-deleted.
* Done: `SCALING.md`, the guide for running it for 4,000 students (settings, free-tier limits, clean-up, CSS rebuild, pre-term checklist).
* Phase 9 complete.
* Original plan:
* Split `app.py` into Flask blueprints: `auth`, `student`, `faculty`, `admin`, `academics`, `notes_generator`, `opportunities`, `scholarships`, `assignments`, `notifications`, plus `ai_gateway` (router, cache and usage monitor are already inside it) and `storage_manager`.
* Replace the Tailwind CDN with one prebuilt CSS file (Node is available for the build). Pagination, indexes, retention settings.
* For 4,000 students: Supabase transaction pooler, Render plan with enough memory, background jobs kept in one worker.

### Phase 10: Admin analytics, then full testing (Part 14) (done)
* Done and tested (34 checks, `test_analytics`): Admin > Analytics (`analytics.py`, `/admin/analytics`): students / faculty / paid / free / active
  today-week-month / online; 14-day sign-up chart; departments, programmes, semesters and courses with class and student counts; needs-attention
  queue (faculty approvals, payments, opportunities to review or reported, open class doubts, failed plan builds); content totals; database and
  file storage against the free-tier limits; system health (database reply time, connections in use, uptime, last clean-up, 2FA, keys present);
  outside-service results for 7 days (AI per provider, email, file storage, Adzuna, Jooble) with the last error.
  Counts only: no student details. Error text has every secret setting value, keys, tokens and emails masked. 19 ms with 4,468 users.
* New: email, storage and job API calls are counted in `api_events` (kept 90 days). Recording can never break the feature it watches.
* New: `users.created` (sign-up date). Accounts created before this have no date and are left out of the sign-up chart.
* Part 14 test list, where each item is covered (12 suites, run against a local Postgres):
  registration and logins: `test_part14`, `test_flows`, `test_security` | roles: `test_part14` sweeps all 126 routes as visitor, student and faculty
  | uploads and storage: `test_faculty`, `test_analytics` | notes, six sources, cache: `test_notesgen`, `test_gateway` | fallback and quota
  exhaustion: `test_gateway`, `test_notesgen` | assignments: `test_faculty` | notifications: `test_notifications` | database security (RLS,
  injection, CSRF, headers, cookies): `test_security`, `test_part14` | mobile: overflow scans at 320-1366 px in a browser, viewport tag on every
  page (`test_part14`) | performance: `test_scale`, `test_analytics`, `loadtest.py` (150 students at once: 0 errors).
* Not testable here: the live Supabase project, real AI providers, real Brevo email and real job APIs (all mocked in tests).
