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

### Phase 3: Student dashboard + academic module
* Tables `departments`, `programs`, `subjects`, `units` linked to the existing `classes`: Course → Department → Year → Semester → Subject → Unit.
* Home dashboard additions: announcements, upcoming exams, assignment deadlines, new notes, opportunities, daily recommendation.
* Study centre: faculty materials, previous papers, filters and search.

### Phase 4: Six-source notes generator
* Standalone page (subject / unit / topic, simple or detailed, important questions) on the existing `find_notes` + `verify_group` pipeline (6 sources).
* Shared `notes_library` with `source_hash` and `syllabus_version`; reuse before generating, regenerate only on change. Save, bookmark, download as PDF.

### Phase 5: Faculty module
* `materials` + `material_versions` (SHA-256 dedupe, size/type limits, Supabase Storage instead of `bytea`), publish / unpublish / archive / delete own.
* AI faculty assistant (summary, MCQs, important questions) saved as **drafts** for review; marked outdated when the material changes.
* Assignments + submissions + marks/feedback, targeted announcements, question-paper generator (draft → edit → approve → PDF, never auto-published), doubts inbox, insights (aggregated by default), attendance and internal marks with `audit_log`.

### Phase 6: Opportunities and preparation
* One `opportunities` table (jobs, internships, apprenticeships, walk-ins, scholarships, schemes, workshops, hackathons) with `kind`, deadline, official link and `last_verified`; admin/faculty moderation; bookmarks.
* Scholarship eligibility checker: deterministic rules, answers not stored.
* Government exam hub, skills centre, placement prep, daily challenge and leaderboards on a reusable `question_bank` (no AI per quiz).
* Attendance/marks tracker: student-entered and official records kept apart.

### Phase 7: Notifications (Part 11)
* `notifications` (one row per announcement, with target: department / course / year / semester / class) + `notification_reads` (user, notification). One row per event instead of one per student keeps storage small for 4,000 students.
* De-duplication key per event, daily cap per user, per-user preferences (categories on/off), mark as read, expiry + scheduled clean-up.

### Phase 8: Security and permissions (Part 12)
* **Enable Row Level Security on every table** with no public policies. The Flask server connects as the table owner, so the app keeps working, while Supabase's public REST API can no longer read the tables. Highest priority.
* CSRF tokens on all forms (none today), secure session cookies, rate limits on every AI and upload endpoint, upload type/size validation, `audit_log` for admin and faculty actions on marks, attendance, materials and users.
* Role checks stay server-side (`@faculty_only`, `@paid`, admin session). SQL already uses parameters everywhere; Jinja auto-escapes HTML.
* Note: the app has its own login (hashed passwords in the `users` table), not Supabase Auth. Moving 4,000 accounts to Supabase Auth would force every user to reset their password, so the plan keeps the existing login and hardens it.

### Phase 9: Architecture, performance, storage (Part 13)
* Split `app.py` into Flask blueprints: `auth`, `student`, `faculty`, `admin`, `academics`, `notes_generator`, `opportunities`, `scholarships`, `assignments`, `notifications`, plus `ai_gateway` (router, cache and usage monitor are already inside it) and `storage_manager`.
* Replace the Tailwind CDN with one prebuilt CSS file (Node is available for the build). Pagination, indexes, retention settings.
* For 4,000 students: Supabase transaction pooler, Render plan with enough memory, background jobs kept in one worker.

### Phase 10: Admin analytics, then full testing (Part 14)
* Departments, courses, semesters, users, moderation, storage use, system health, API failures.
* Test list from Part 14 (registration, logins, roles, uploads, notes, six sources, cache, fallback, quota exhaustion, storage, assignments, notifications, mobile, database security, performance). A feature is marked done only after it is tested.
