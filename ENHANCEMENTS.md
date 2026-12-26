# GrowthPulse enhancement: delivery notes (12 December 2026)

## What changed for users

| Area | Students | Teachers |
|---|---|---|
| Sign-up | Upload the college identity card; AI fills the form; status is Pending, Verified or Rejected | Same, approved by the admin |
| Login | Google Authenticator code at every login, 8 recovery codes | Same |
| Notes | Notes for the complete syllabus, unit by unit, every topic | Upload the syllabus of each subject |
| Practice | Sets published by their own teachers | Write, paste, pick from the bank, or draft with AI; then publish |
| Class test | 10 questions, instant score, answers after closing | Photo of the notes to a test; check it; start it |
| Winners | | Top 3 with scores on the dashboard |
| Results | Semester Analyzer, red / orange / green subjects, comparison of semesters | Not visible (private to the student) |
| Weak subjects | Weak Subject Battle: topic explanation, follow-up questions, progress | |
| Doubts | Attach files, see the status and the teacher's solution | See the student's ID, attach a solution file |
| Dashboard | New design with pictures, insights and badges | A separate design: work desk |

Removed from the screens: Daily Challenge, random practice, leaderboard and the Attendance Tracker. Their old records are still in the database.

## First login after the update

Every existing teacher and student keeps the same account and password. At the next login they must set up Google Authenticator once, then type a code at every login. Existing accounts stay "verified"; the identity card is asked only from new sign-ups. Tell the college before deploying, because everyone needs the Google Authenticator app.

Lost phone: use a recovery code, or ask for a reset. A teacher resets their own students; the admin resets teachers.

## Database

No manual migration. At start-up the app runs `create table if not exists` and `add column if not exists`; nothing is dropped or emptied.

Checked by creating a database with the live version, adding records, then starting the new version on it: 52 old tables, all columns, all row counts and all users unchanged.

New tables (20): `identity_docs`, `user_totp`, `recovery_codes`, `totp_resets`, `temp_files`, `class_syllabi`, `notes_parts`, `practice_sets`, `practice_questions`, `practice_attempts`, `faculty_ai_log`, `class_tests`, `class_test_questions`, `class_test_subs`, `class_test_winners`, `sem_reports`, `sem_subjects`, `battle_topics`, `battle_chat`, `topic_lessons`.

## Environment variables

Nothing new is required. One optional variable: `CLEANUP_SECONDS` (default 300) is how often expired files and tests are cleaned. `SECRET_KEY`, `DATABASE_URL`, `GROQ_API_KEY`, `ADMIN_*` and `SUPABASE_*` are used as before. There are no new Python packages.

Red and green limits for the Semester Analyzer (50% and 75%) are changed in Admin, under "Semester result colours".

## Automatic deletion

| What | When |
|---|---|
| Files a student attached to a doubt | As soon as the teacher's answer is saved, or 24 hours after upload, whichever comes first |
| Solution files, marks memos, notes photos, syllabus uploads | 24 hours after upload |
| Class test questions, answers and scores | 8 hours after the test closes; Top 3 names and scores stay |
| Identity cards | Never by the clean-up; only when replaced or the account is deleted |

Times are stored in the database, so a restart does not matter. An expired file cannot be opened even if the clean-up has not run yet.

## Run locally

```powershell
pip install -r requirements.txt
```
```powershell
copy .env.example .env
```
```powershell
python app.py
```

Open http://127.0.0.1:5000.

Tests need a LOCAL PostgreSQL database because they delete data:

```powershell
$env:TEST_DATABASE_URL = "postgresql://postgres@localhost:55432/gp?sslmode=disable"; python tests/run_all.py
```

After changing templates, rebuild the styles with `npm run build` inside `tailwind/`.

## Deploy

1. Take a Supabase backup.
2. Merge the branch `app-enhancements` into `main`. Render deploys by itself with the same start command.
3. Open the admin page and check that users and classes are there.
4. Log in as one teacher and one student and set up the authenticator.

To go back, redeploy the previous commit on Render. The new tables do no harm to the old version.

## What was tested

Run `python tests/run_all.py`: 18 suites against a local PostgreSQL database with the AI replies faked.

- Identity and login: sign-up, approval, rejection, authenticator, recovery codes, reset, who may open a card
- Syllabus to complete notes, including stopping halfway and continuing
- Practice: make, publish, answer, result, privacy
- Class test: photo, 10 questions, timer, score, Top 3 with ties, deletion after 8 hours
- Semester Analyzer: memo, correction, report, history, comparison, privacy
- Weak Subject Battle: topics, explanation, follow-up, progress
- Doubts with files in both directions; 24-hour deletion; identity cards left alone
- All earlier features: notifications, jobs, admin, analytics, 4,000-student queries, security

Also opened in a browser at phone and desktop size with a sample class of 30 students.

## Honest limitations

- **AI reading of real cards, memos and handwriting was not tried**, because this computer has no AI key. Try one real card, one memo and one notes photo after deploying. If AI fails, the person can type the details.
- **AI does not prove that a card is genuine.** A teacher or the admin must look at it and press Verify.
- **AI questions can be wrong.** A class test cannot start until the teacher confirms checking it.
- **Free AI limits are shared.** Complete notes for a long syllabus use many requests. Finished notes are shared with the class, so this is paid only once, but many teachers starting together will have to wait.
- **Sleeping server.** On Render's free plan the clean-up stops while the app sleeps and catches up when it wakes.
- **Storage.** Identity photos are reduced to roughly 100 to 200 KB, so 4,000 cards need about 0.4 to 0.8 GB. Use the private Supabase bucket (`SUPABASE_URL`, `SUPABASE_SERVICE_KEY`); the 500 MB free database is too small for them. PDF cards are not reduced.
- **Authenticator secrets** are in the database, readable by anyone with the database password or the Supabase service key. Keep those private.
- **Pictures are original drawings**, not photographs, so there is no copyright question and they load fast. To use your own, replace the files in `static/img/`.
- Semester reports are never shown to teachers; their performance table uses practice and internal marks.

## Files

**New modules:** `file_vault.py`, `identity.py`, `syllabus.py`, `practice_sets.py`, `class_tests.py`, `semester.py`, `dash.py`

**New templates:** `_upload`, `_win`, `verify`, `totp`, `identity_check`, `faculty_doubt`, `faculty_syllabus`, `faculty_syllabus_edit`, `faculty_practice`, `faculty_practice_set`, `faculty_tests`, `faculty_test`, `class_test`, `class_test_list`, `semester`, `semester_review`, `semester_view`, `battle`, `battle_subject`, `battle_topic`

**New static files:** `static/upload.js`, `static/scan.js`, `static/img/` (student, faculty, jobs, notes, practice, semester)

**New tests:** `test_identity`, `test_files`, `test_syllabus`, `test_practice`, `test_semester`

**Changed Python:** `app.py`, `core.py`, `routes_account.py`, `routes_admin.py`, `routes_faculty.py`, `routes_study.py`, `faculty_module.py`, `notes_generator.py`, `ai_content.py`, `opportunities.py`, `analytics.py`, `storage_manager.py`

**Changed templates:** `_acct`, `admin`, `auth`, `base`, `dashboard`, `faculty`, `faculty_class`, `faculty_work`, `fpending`, `hub`, `manage_opps`, `notes_gen`, `notes_lib`, `opportunities`, `practice`, `profile`, `quiz`, `study`, `tracker`

**Changed styles and tests:** `static/app.css`, `static/tw.css`, `tests/run_all.py`, `test_faculty`, `test_jobs_admin`, `test_opps`, `test_part14`

# Faculty pages: simpler, blue and black, four languages (13 December 2026)

## What changed for teachers
- **Look:** every page a teacher sees is blue and black. The rules are in `static/app.css` under `.fac`; that class is put on the page only for teachers, so student pages keep their design.
- **Navigation:** fixed menu on computers, drawer and bottom menu on phones, a Back button and a path to the dashboard on every inner page. "Student doubts" opens its own page, `/faculty/doubts`, for all classes together. Classes moved to `/faculty/classes`, password and devices to `/faculty/account`.
- **Check homework** (`/faculty/submissions`, earlier "Submissions to mark"): a submission is the homework answer a student sent; marks are the score the teacher gives for that homework. Both are explained on the page.
- **Only instant tests:** question papers, exam dates and internal marks are switched off on the faculty side. No record was deleted; papers saved earlier can still be read. `EXAM_FEATURES=1` in the environment brings the screens back.
- **Languages:** English, Telugu, Hindi and Tenglish on every faculty page, kept in a cookie for a year. All wording is in `lang_faculty.txt`, one sentence per line; correct a translation there and restart.
- **Files open inside the app:** photos, PDF (page by page), text, and the words of Word / PowerPoint / Excel files. Zoom, pinch, close; download is optional.
- **A student's doubt attachment is deleted when the answer is saved.** If saving fails, nothing is deleted. If deleting fails, the answer is kept, the file is closed at once and the regular clean-up tries again. Question, answer, solution file and all other files stay.

## Database
No table was added, changed or emptied.

## New dependency
`pypdfium2` (free, no service): shows PDF pages as pictures. Without it, the browser's own PDF viewer is used.

## Limits
- Word, PowerPoint and Excel files show their text only, not the layout.
- What people typed (names, subjects, questions, messages) is not translated. Students and the admin see English.
- The translations were written by AI. A Telugu and a Hindi speaker should read them once.

# Notes from the student's own syllabus copy (14 December 2026)

## What changed for students

On the Notes generator page a student uploads the syllabus copy once (PDF, Word, text, a clear photo, or pasted text). The units are listed and the student makes notes for **one unit at a time**. A second unit cannot start while the first is being written.

* The page shows what is happening ("Verifying a few resources…", "3 of 8 topics done").
* The result is a PDF on ruled pages that can be read on the page and downloaded: contents, every topic, important exam questions, sources.
* The length follows the syllabus. A unit with 8 topics aims at about 8,000 words, roughly 20 to 28 pages. A unit with few topics is shorter.
* Only sources whose text was really read and used are listed. If none could be read, the notes say so.
* If the AI service stops, the finished parts are kept for 14 days and the same unit continues from there. A stopped run does not use up the daily limit.
* The finished notes go to My notes, with a notification.

The older choices on the page (the teacher's syllabus, a typed subject) work as before. Their Download button now also gives a real PDF.

## Privacy

Only the units and topics are kept, never the uploaded file. Another student cannot open the syllabus copy. Another student can open the notes only by asking for the same unit of the same syllabus; then the finished copy is reused without AI.

## Database and dependency

New table `my_syllabi`. The notes use the existing `notes_library` and `notes_parts`. New free library: `reportlab` (makes the PDF).

## Limits

* One unit of 8 topics needs about 17 AI requests. On free AI plans only a limited number of units can be written each day for the whole college. `NOTES_PER_DAY` (default 4 for each student) and the admin's token limit still apply.
* Notes in Telugu, Hindi or Urdu script are shown as text with "Save this page"; the PDF supports English and maths only.
* Tests use a faked AI and web search. The quality and length of real notes depend on the AI model.

Code: `unit_notes.py`. Tests: `tests/test_unitnotes.py`.

---

# Production check: payments, admin access, speed (16 December 2026)

## Payments

* The student types the 12-digit UTR of the payment next to the screenshot. One UTR can be approved only once, enforced by the database.
* The admin sees amount and UTR, and a warning when the same UTR or the same screenshot was sent before.
* Approving is one database step: several clicks at once add one month, not several. One waiting payment per student.
* Payment name, number, UPI ID and QR change only with a fresh authenticator code. Old and new values go to the audit log.
* "Remove access" also ends the paid time.

A screenshot proves nothing by itself. The admin must still look for the amount and UTR in the bank or UPI app before approving.

## Admin access

* Admin sign-ins are stored on the server: log out really ends them, they end after 60 minutes without use (`ADMIN_IDLE_MIN`), after 8 hours (`ADMIN_HOURS`), and when `ADMIN_PASS` changes. Admin > Security lists them and can log out all others.
* Wrong admin codes are counted over all networks together (10 an hour).
* Optional: `ADMIN_ALERT_EMAIL` gets an email for each admin sign-in, changed payment details and Fresh start.
* Fixed: a name with code in it could run in the admin's browser through the Suspend / Delete buttons.

## Speed

* Fixed: only one database connection was kept, so a busy site reconnected for almost every query. 200 people signing in within 30 seconds: before, 182 of 200 sign-ins failed; now 0 errors.
* Each query needs one trip to the database instead of two.

## Also

Friendly pages for errors, `/healthz` for uptime checkers, crashes on odd input fixed, stricter browser rules (no scripts or data transfer to other sites), limits that fit a whole college on one Wi-Fi address, exact package versions.

New columns `payments.utr`, `payments.img_hash`; new table `admin_sessions`. Nothing was removed from the database.

# Students from outside the college, study assistant, exam tools (17 December 2026)

## Sign-in
- Student login and sign-up first ask: GDC Khairatabad or outside. GDC students continue exactly as before (class code, college card).
- Outside students sign up with name, mobile, email, Aadhaar, login name, password and confirm password. No class code, no card.
- Aadhaar: the 12 digits and the check digit are verified. The number is never stored: only the last 4 digits and a keyed hash (to stop one person opening several accounts). The student ticks a consent box.
- Google Authenticator is set up right after sign-up and its code is needed at every login. Login with login name, email or mobile.

## What outside students can open
- Only personal growth: a plan from a syllabus copy and/or important questions over a chosen number of days (with notes found online and previous-year questions), the study assistant, repeated questions, exam mode, doubts, payment and profile.
- Every other page (class tests, practice, semester analyser, study centre, notes generator, opportunities, marks and anything added later) is closed to them by a list of allowed pages in `core.py` (`OUTSIDE_OK`).

## Study assistant (`assistant.py`, all students)
- Each question: a web search over several good websites, then the answer written the way the student asked. The websites read are listed under the answer, one per site.
- "Ask AI" under every answer: the student says how to improve it; the new answer uses the earlier answer and its question.
- Notes upload (PDF or text) inside a chat: questions are answered from the notes; the notes can be recreated as new notes. Uploaded notes are deleted after 24 hours and the 24-hour notice is shown.
- A page count in the question ("25 pages on GST") makes a PDF of exactly that many pages (up to 40): sections are written, the PDF is measured, more sections are added if short, and lines are cut at the end if long.
- Limits per student per day: 60 questions, 3 long documents, 10 uploads.

## Repeated questions and exam mode
- `/repeated`: previous main (semester) exam papers searched on several websites, plus the student's own old papers; repeated questions in their own block, most repeated first, with years, marks and links. 5 searches a day.
- `/exam`: exam countdown with the pace needed to finish each plan, a focus timer (25+5, 50+10, 15+3), and AI flashcards with spaced repetition (1, 3, 7, 14 days).

## Tests
- New suite `tests/test_outside.py` (105 checks): sign-up rules, Aadhaar never stored, authenticator at login, closed pages, assistant sources and Ask AI, notes and their 24-hour deletion, exact page counts, privacy between students, repeated questions, flashcards, GDC students unchanged.

# My unit notes with videos (21 December 2026)

- After login a red alert asks for the syllabus copy until the student has uploaded one (students with an active plan).
- After the upload `unit_set.py` writes one PDF for every unit in the background, one unit at a time, and students take turns. It continues by itself after a server restart or a busy AI service. A copy without unit headings is divided into five parts.
- Classmates with the same syllabus get the finished PDFs without AI. Limits: 10 new units a student a day, and unit notes use at most 60% of the day's AI tokens so that doubts and tests keep working.
- The notes generator form is gone from the page. Notes saved earlier still open under My notes.
- Videos: up to six per unit, searched on YouTube, each one confirmed by YouTube and played inside the page. The app does not make videos.
- New suite `tests/test_unitset.py` (32 checks).

# More AI providers (21 December 2026)

- Five providers, each with backup models: Groq, Cloudflare Workers AI, Z.ai, OpenRouter, and Google Gemini (switched off, see README). A provider is called only when its key is set.
- Students' live questions go to Groq first. Shared unit notes go to the other providers first and Groq last.
- When a provider refuses, is down, answers nothing or has used its free limit, the next one is asked at once. A limit shared by all models of a provider rests the whole provider.
- A request bigger than Groq's tokens-a-minute limit is offered to the others first, then sent to Groq with an answer size that fits.
- Privacy: OpenRouter and Gemini get only shared unit notes. Identity cards are read by Groq only.
- Cost guard: on OpenRouter and Z.ai only the free models can be added or called. Keep the Cloudflare account on its free plan.
- Admin > AI gateway: a card for each provider and a "Test every provider now" button.
- Checked and left out (December 2026): Cerebras (30-day trial only), Mistral (no API in the free plan), GitHub Models (closed), Cohere, NVIDIA and SambaNova (free use is for testing only), OVHcloud (one request a year without a paid account).
