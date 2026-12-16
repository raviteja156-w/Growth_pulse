# Running GrowthPulse for 4,000 students

This is the setup guide for the whole college (about 4,000 students, ~75 classes) on free or near-free hosting.
Every setting below is an environment variable on Render (Dashboard → your service → Environment). After a change, Render restarts the app.

## 1. What a college of 4,000 actually needs

| | Rough size | Free tier | OK? |
|---|---|---|---|
| Users table | 4,000 rows ≈ 4 MB | Supabase database 500 MB | Yes |
| Study plans, notes, marks, attendance for a year | tens of MB | 500 MB | Yes, the hourly clean-up keeps it small |
| Faculty uploads (PDFs, notes) | depends on faculty | Supabase Storage 1 GB | Watch it in the Supabase dashboard → Storage |
| Students online at the same time | 100–400 in exam weeks | 1 Render instance | Yes for normal pages; AI requests queue (see 4) |

Measured locally with 4,500 students in 75 classes (`test_scale.py`): admin dashboard 37–45 ms, admin user search 42–81 ms,
faculty dashboard 17 ms, student pages 11–24 ms. On Render + Supabase add the network time to the database (usually 50–300 ms per page).

## 2. Hosting

* **Render free plan** works, but it **sleeps after 15 minutes without visitors**, so the first student in the morning waits ~1 minute.
  If that is a problem in exam weeks, the Starter plan (about US $7 / month) keeps it awake. This is optional; nothing in the app needs it.
* Start command (already in `render.yaml`): `gunicorn app:app --timeout 300 --workers 1 --threads 32`.
  Keep **one worker**: the rate limits and AI queue live in that one process. 32 threads handle a few hundred students at once.
* **Supabase**: `DATABASE_URL` must be the **Session pooler** string (see README, step "Database"). Direct connections do not work on Render.

## 3. Settings for 4,000 students

| Setting | Default | For 4,000 students | What it does |
|---|---|---|---|
| `DB_POOL` | 10 | 10–15 | Database connections the app keeps open. Must stay below your Supabase pooler limit. Pages wait in line when all are busy. |
| `AI_CONCURRENCY` | 6 | 6 | AI calls running at the same time for the whole site. Raising it mostly hits the AI provider's free rate limits sooner. |
| `AI_WAIT` | 100 | 100 | Seconds a student's AI request waits in line before "busy, try again". |
| `AI_PER_MIN` | 6 | 6 | AI actions per student per minute. |
| `NOTES_PER_DAY` | 4 | 3–4 | New AI notes a student can generate per day. Shared notes in the library are reused for free. |
| `FACULTY_AI_PER_DAY` | 20 | 20 | AI actions per faculty member per day. |
| `BUILD_WORKERS` | 3 | 3 | Study plans built at the same time. |
| `DB_IDLE_SECONDS` | 60 | 60 | Connections nobody needed for this long are closed. |
| `GUEST_POSTS_PER_MIN` | 1200 | 1200 | Sign-in and sign-up requests per minute from one network address (the whole college Wi-Fi is one address). |
| `HASH_CONCURRENCY` | 2 | 2 | Password checks at the same time (they are slow on purpose; this stops a login rush using all the CPU). |
| `MAX_DEVICES` | 2 | 2 | Devices per account. |
| `FILE_MAX_MB` | 15 | 10–15 | Largest upload. Lower it if Storage is filling up. |
| `JOBS_CACHE_HOURS` | 6 | 6–12 | How long job search results are shared by all students. Longer = fewer API calls. |
| `JOBS_API_PER_DAY` | 200 | 200 | Hard cap of job API calls per provider per day. |

## 4. The free AI limits are the real bottleneck

Normal pages are cheap. AI (notes, doubts, study plans) is what runs out first, because the free AI providers limit requests per minute and per day.
The app already protects you:
* one shared library of notes per subject and unit, so 60 students in a class share one generated set;
* per-student and per-faculty daily caps (table above), and a site-wide queue (`AI_CONCURRENCY`);
* several AI models in Admin → AI models: when one provider is busy or out of free quota, the next one is used.
Add a second free provider key in Admin → AI models before the first exam week.

## 5. Keeping the database small (automatic, every hour)

| What | Kept for | Setting |
|---|---|---|
| Doubts asked to the AI | 24 hours | — |
| Payment screenshots | 24 h after you approve/reject (7 days if never decided) | — |
| Unused generated notes | 180 days since last used | `NOTES_KEEP_DAYS` |
| Security / audit log | 365 days | `AUDIT_DAYS` |
| Job search cache | 3 days (results are refreshed after `JOBS_CACHE_HOURS`) | — |
| Expired notifications, AI cache, orphaned uploaded files | cleaned automatically | — |

Student records (accounts, marks, attendance, plans) are **never** deleted automatically.
To remove test or unpaid accounts use Admin → "Remove unpaid students and unverified faculty" (shows the list first, 500 at a time).

## 6. Admin pages at this size

* **All users** is searched on the server (name, email or phone) and shown **50 per page**, newest activity first.
* Database indexes for every per-student and per-class lookup are created automatically at start-up (no manual SQL).

## 7. Styles (CSS)

Pages use one prebuilt stylesheet, `static/tw.css` (~22 KB, ~5 KB compressed), instead of the Tailwind CDN script, so pages show correctly at once
even on slow phones and no longer depend on an outside site. If you change design classes in `templates/`, rebuild it once:

```
cd tailwind
npm install
npm run build
```

Commit the new `static/tw.css`. Render needs no Node.js.

## 8. Before term starts: checklist

1. `DATABASE_URL` is the Supabase Session pooler string.
2. `ADMIN_PATH` set, admin 2FA set up (see README).
3. At least two AI providers in Admin → AI models.
4. Load test on your own computer (`pip install waitress aiohttp`, local Postgres): `python loadtest.py --users 200`, then 400.
   `--db-ms 20` adds 20 ms to every database call, like a database in another region. It never touches the live site.
5. Render and Supabase are in the SAME region. This matters more than anything else on this list: every page asks the database 3 to 22 times.
6. After the first busy day, check Admin → Security (failed logins, errors) and Supabase → Storage (space used).
