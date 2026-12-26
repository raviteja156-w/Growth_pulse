# 💗 GrowthPulse

AI study and growth coach. Upload a syllabus (or tell it your career goal), choose how many days you have, and GrowthPulse builds a day-by-day plan with a beginner-friendly lesson for every day, answers your doubts (even from handwritten photos), and tests you with MCQ or written questions.

Works on mobile and laptop.

---

## ✨ Features

| Feature | What it does |
|---|---|
| 🎓 Exam plans | Internal, lab and semester exams built from your syllabus, notes and previous papers |
| 🚀 Personal growth | Skill roadmap from beginner to job-ready, based on your profession and goal |
| 🌐 Web research | Before building a course, the AI searches the web for important topics and frequently asked questions, then uses them in the plan, lessons and tests |
| 📖 Day-wise lessons | Starts from zero: simple words, everyday analogies, worked examples, common mistakes, recap and practice questions with solutions |
| ✍️ Human-style maths | Maths is solved like a teacher writes in a notebook (Given, To find, Formula, Step 1, Step 2, Answer, Check) on ruled paper in a handwriting font |
| 🤔 Doubts | Ask by typing or by uploading a photo of handwritten notes. Answers are saved |
| 📝 Tests | 10-question MCQ test and 5-question written test. Handwritten answers can be uploaded and are checked by AI |
| 📊 Analysis | Topic-wise strengths and weaknesses, mind-set advice, and "retrain plan" around weak topics |
| 💳 Monthly plan | ₹79 per month (env `PRICE`). Student uploads a screenshot, admin approves it and 30 days are added. Access locks when the month ends until renewed |
| 🛠 Admin | Hidden page at `/adminlogin` to approve or reject payments |
| 🌍 Students from outside | Sign-in first asks "GDC Khairatabad or outside?". Outside students sign up with name, mobile, email, Aadhaar (checked, never stored), login name and password, then set up Google Authenticator. They get personal growth only |
| 📚 My unit notes | A red alert after login asks for the syllabus copy. One PDF of full notes is then written for every unit in the background (5 units, 5 PDFs), with explanation videos from YouTube. Replaces the notes generator page |
| 💬 Study assistant | `/assistant`: every question is searched on several websites first and the pages are listed under the answer. "Ask AI" under each answer improves it. Upload notes to ask about them or rewrite them. "25 pages on …" gives a PDF of exactly 25 pages (up to 40) |
| 🔁 Repeated questions | `/repeated`: previous main-exam papers of a subject searched on several websites; questions asked more than once come first, with years and links |
| ⏳ Exam mode | `/exam`: exam countdown, focus timer, flashcards that come back after 1, 3, 7 and 14 days |

---

## 🧱 Tech stack

- **Backend:** Python, Flask, Gunicorn
- **Database:** Supabase (PostgreSQL)
- **AI:** Groq API (`openai/gpt-oss-120b` for text, `llama-4-scout` for handwriting, `groq/compound` for web search)
- **Frontend:** Jinja templates, Tailwind CSS (CDN), custom CSS
- **Hosting:** Render

---

## 📁 Project structure

```
growthpulse/
├── app.py                 # All routes, database layer, AI calls
├── requirements.txt       # Python packages
├── render.yaml            # Render deployment settings
├── .env.example           # Environment variables template
├── static/
│   ├── app.css            # Styles (mobile + laptop, notebook paper)
│   └── qr.svg / qr.png    # Payment QR code (qr.png is used if present)
└── templates/
    ├── base.html          # Layout and navigation
    ├── home.html, auth.html, dashboard.html, profile.html
    ├── new.html           # Create a plan
    ├── course.html        # Day-by-day plan + web research
    ├── day.html           # Lesson + day doubts
    ├── doubt.html         # Doubts page
    ├── test_choose.html, test.html, desc.html     # Tests
    ├── analysis.html, desc_result.html            # Results
    ├── pay.html           # Payment page
    └── admin.html, adminlogin.html                # Admin
```

---

## 🔑 Environment variables

Copy `.env.example` to `.env` for local use. On Render add the same names under **Environment**.

| Variable | Required | Description |
|---|---|---|
| `DATABASE_URL` | ✅ | Supabase **Postgres** connection string (see below) |
| `SECRET_KEY` | ✅ | Any long random text. Render can generate it |
| `GROQ_API_KEY` | ✅ | Your Groq API key |
| `CLOUDFLARE_ACCOUNT_ID`, `CLOUDFLARE_API_TOKEN` | recommended | Backup AI: Cloudflare Workers AI. Use a token with the "Workers AI" permission only |
| `ZAI_API_KEY` | recommended | Backup AI: Z.ai. Only its three free Flash models are called |
| `OPENROUTER_API_KEY` | recommended | Backup AI for shared unit notes only. Only `:free` models are called |
| `GEMINI_API_KEY` | optional | Google Gemini. Its models stay switched off until the admin turns them on: Google does not allow its API in apps that people under 18 are likely to use |
| `ADMIN_USER` | ✅ | Admin username |
| `ADMIN_PASS` | ✅ | Admin password |
| `AI_MODEL` | optional | Default `openai/gpt-oss-120b` |
| `VISION_MODEL` | optional | Model that reads handwritten photos |
| `SEARCH_MODEL` | optional | Default `groq/compound` (web search) |
| `YOUTUBE_API_KEY` | optional | Free key of the YouTube Data API: better video search (100 searches a day). Without it videos are found with the AI web search |
| `UNITS_PER_DAY` | optional | New unit PDFs written for one student in a day (default 10) |
| `AADHAAR_KEY` | optional | Key for the scrambled Aadhaar code (default: `SECRET_KEY`). Set it once and never change it, or the duplicate-account check stops matching old accounts |

### Getting `DATABASE_URL` from Supabase

1. Open your project in Supabase and click the **Connect** button at the top.
2. Choose **Session pooler** (not "Direct connection", which does not work on Render).
3. Copy the string. It looks like:
   ```
   postgresql://postgres.YOUR_PROJECT_REF:YOUR_DB_PASSWORD@aws-0-REGION.pooler.supabase.com:5432/postgres
   ```
4. Replace `YOUR_DB_PASSWORD` with your **database password** (set when you created the project; reset it under *Project Settings → Database* if forgotten).
5. If the password has special characters, URL-encode them: `@` → `%40`, `#` → `%23`, `/` → `%2F`.

> ⚠️ Use the `postgresql://...` string. The `https://xxxx.supabase.co` project URL will not work here.

Tables are created automatically on first start. Nothing to set up manually.

---

## 💻 Run locally

```bash
pip install -r requirements.txt
cp .env.example .env        # on Windows: copy .env.example .env
# fill in the values in .env
python app.py
```

Open http://127.0.0.1:5000

---

## 🚀 Deploy on Render

1. Push the project to GitHub.
2. On Render choose **New → Web Service** (or **Blueprint** to use `render.yaml`) and connect the repo.
3. Build command: `pip install -r requirements.txt`
4. Start command: `gunicorn app:app --timeout 240 --workers 2 --threads 4`
5. Add the environment variables from the table above.
6. Deploy. Check the logs: if you see `DB INIT ERROR`, the `DATABASE_URL` is wrong.

No disk is needed. All data, including payment screenshots, is stored in Supabase.

---

## 🛠 Admin

- Open `/adminlogin` directly (there is no link to it in the app).
- Log in with `ADMIN_USER` and `ADMIN_PASS`.
- Approve or reject payment screenshots. Approved users get all features unlocked.
- To show your own payment QR, add `static/qr.png` (or replace `static/qr.svg`).

---

## 🗄 What is stored in the database

- **Users:** name, email, phone, profession, goal, payment status. Passwords are stored hashed, never as plain text
- **Payments:** screenshots and their status
- **Courses:** plans, topics and the web research
- **Lessons** generated for each day
- **Progress:** completed days
- **Tests:** questions, scores, topic-wise results and coach analysis
- **Doubts and lesson chats**
- **Mood check-ins**

Not stored: the original uploaded syllabus files (only their text is kept) and handwritten photos (sent to the AI to be read, then discarded).

---

## 🩺 Troubleshooting

| Problem | Fix |
|---|---|
| `invalid dsn` / `DATABASE_URL must be the Supabase POSTGRES connection string` | You pasted the `https://...supabase.co` URL. Use the Session pooler `postgresql://...` string |
| `password authentication failed` | Wrong database password, or special characters not URL-encoded |
| Cannot connect from Render | Use the **Session pooler** string, not Direct connection |
| `AI could not build the plan` | Check `GROQ_API_KEY` and your Groq usage limits |
| Plan takes long to build | Normal. It searches the web first, which can take up to about 2 minutes. Keep the page open |
| Old courses have no web research | Research is added only to courses created after the update. Create a new course |
| Lesson not clear | Open the lesson and tap "Explain this lesson again" |

---

## 👩‍🏫 Faculty, classes and devices (new)

- **Faculty sign-up** (`/faculty/register`): name + email. A password is generated and **emailed**; log in with name or email. Change it on the faculty dashboard. `Forgot password` emails a new one.
- After the first login faculty add the **courses** they teach and the **subjects** (with an add button). Each course gets a **class code**; the dashboard shows the code, a sign-up link and the students.
- **Student sign-up** (`/register`): name, email, contact, class code, password + confirm. The class is fixed at registration and cannot be changed. Students who registered earlier can enter a code once from Profile.
- **Two devices per account** (students and faculty). A device is a browser with the `gp_dev` cookie. Users can remove an old device under Profile / Dashboard → My devices; the admin can reset all devices.
- **Build plan**: finds well-rated notes posted by professors/universities (Groq web search, dead links dropped), then Groq checks and corrects them, adapts them to the student's concern, and writes handwritten-style notes (`/course/<id>/notes`). Lessons, tests and doubts use these notes as the correct facts.
- **Doubts** (everywhere) get the student's current course, day, weak topics and notes, and end with a `Link to your topic:` line.

### New environment variables
`BREVO_API_KEY` + `MAIL_FROM` (or `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASS`), `MAX_DEVICES` (default 2), optional `SEARCH_MODEL`.

---

## 🚦 Faculty approval, clean-up and running 100 students

- **Faculty sign-up** asks name, email, contact, password + confirm. The account shows *Awaiting verification by admin* until the admin approves it (Admin → Faculty waiting for verification). No email is needed.
- **Admin → Tools → Remove unpaid students**: lists students who never paid / have no free access, and faculty never approved, with checkboxes. A payment screenshot that is still waiting for approval is never removed. Each user also has a Delete button.
- **Admin → Tools → Test professor-notes search** runs the notes search live and shows every step, so you can see if it works.
- **Built for many users at once:**
  - *Build my plan* runs in the background with a progress page (users wait in line if many build at once).
  - All AI calls share one limiter and wait/retry when Groq says "too many requests"; if it is very busy users see a friendly message.
  - Professor-notes searches are cached 14 days per subject, so a whole class costs one search.
  - Database connections wait for a free slot, password hashing is limited so memory does not run out, static files are cached by browsers.
  - Run `python loadtest.py --users 200` to test. It uses a throw-away database on your own computer, never the live site (see SCALING.md).
- **Render settings** (Start Command): `gunicorn app:app --timeout 300 --workers 1 --threads 32`. Use ONE worker (background jobs live in it). Use Supabase's **transaction pooler** connection string (port 6543) for `DATABASE_URL` when you expect many users.


## Previous-year questions
When a plan is built the app searches at least 4 different kinds of websites (university exam pages, paper archives, question-paper portals, study sites), drops dead links, keeps one page per website, and Groq merges them into one list of real questions (never invented; year and sources kept). MCQ and written tests use these questions first (weak topics first) and show a "Previous year" tag with year and source links. Page: Plan -> Previous year questions. Check live in Admin -> Tools -> "Test previous-year papers search".

## Running it for the whole college

See [SCALING.md](SCALING.md): settings for 4,000 students, free-tier limits, automatic clean-up, rebuilding the CSS, and a pre-term checklist.
