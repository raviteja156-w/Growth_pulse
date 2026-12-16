# GrowthPulse tests

22 suites, more than 900 checks. They run the real app against a **local, throw-away** Postgres database.
AI providers, email, job APIs and Supabase Storage are replaced by stand-ins, so the tests cost nothing and never call outside services.

> **The tests delete all data in their database.** They refuse to run unless the database is on `localhost`.
> Never point them at Supabase.

## One-time set-up (Windows)

1. Install PostgreSQL (any recent version) from postgresql.org. Note the password you choose for the `postgres` user.
2. Install the app's packages: `pip install -r requirements.txt` (from the project folder).
3. Tell the tests where the database is. With the default installer (port 5432):

```powershell
$env:TEST_DATABASE_URL = "postgresql://postgres:YOUR_PASSWORD@localhost:5432/gp_test"
```

The database `gp_test` is created and wiped automatically. Without this setting the tests use `postgresql://postgres@localhost:55432/gp`.

## Run

```powershell
python tests/run_all.py
```

Run some suites only: `python tests/run_all.py flows security`. Each prints `PASS` or the failing checks; the last line gives the total.

## What each suite covers

| Suite | Covers |
|---|---|
| `test_flows` | registration with class code, login, plans, payments, locked/free access |
| `test_security` | CSRF, rate limits, admin session expiry, row-level security, audit log, headers |
| `test_part14` | every route as visitor / student / faculty, SQL injection, sign-up and login edge cases, device limit, viewport + headers on every page |
| `test_gateway` | AI model order, fallback to the next model, quotas, answer cache |
| `test_notesgen` | six-source notes, shared library, daily limits, outdated notes |
| `test_academics` | departments, programmes, subjects, units, syllabus versions |
| `test_faculty` | materials, uploads (type, size, duplicates), assignments, attendance, marks |
| `test_notifications` | announcements, targeting, read status, clean-up |
| `test_opps` | opportunities, scholarships, practice, tracker |
| `test_jobs_admin` | job finder, admin secret link + two-factor, fresh-start reset |
| `test_scale` | 4,500 students: admin search and paging, indexes, page speed, prebuilt CSS |
| `test_paysec` | payments (UTR, copied screenshots, double clicks), payment details, admin sign-ins, code guessing, scripts hidden in names |
| `test_api` | every address with every role, hostile input, other people's records, broken files, error pages, /healthz |
| `test_analytics` | admin analytics, outside-service failure counts, secrets masked, privacy |

`gptest.py` is a shared helper (admin sign-in with a fixed test authenticator secret).
For a load test on your own computer use `loadtest.py` in the project folder (see SCALING.md).
