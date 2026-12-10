"""Job finder for the Opportunities page: roles that match the student's course, with direct job links.

Two sources, both within the sites' rules (no scraping):
1. Live postings from free job-search APIs that collect listings from many job sites (Naukri, company career pages and others):
   Adzuna (ADZUNA_APP_ID + ADZUNA_APP_KEY) and Jooble (JOOBLE_API_KEY). Each posting has its own direct apply link.
   Results are cached and shared by all students (JOBS_CACHE_HOURS, default 6), and each provider has a daily call cap
   (JOBS_API_PER_DAY, default 200) so the free tiers are never exceeded. With no keys set, this part is simply hidden.
2. One-tap links that open the same role + city already searched on Naukri, LinkedIn, Indeed, Foundit, Shine, Internshala,
   Apna and Google Jobs. These always work, need no key and cost nothing.
Only job titles/links are cached; nothing about the student is stored or sent (the role and city are the only search terms)."""
import os, re, json, time, threading, datetime as dt
import analytics
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import quote, quote_plus, urlparse
import requests

_q = None
def configure(q): global _q; _q = q

SCHEMA = [
    "create table if not exists job_cache(key text primary key, results text not null default '[]', fetched timestamp default localtimestamp)",
    "create table if not exists job_api_usage(day date not null, provider text not null, n integer default 0, primary key(day, provider))",
]
CITIES = ["Hyderabad", "Bengaluru", "Chennai", "Pune", "Mumbai", "Delhi NCR", "Vijayawada", "Visakhapatnam", "Remote", "Anywhere in India"]

# course words -> fresher roles (a course can match several groups, e.g. "B.Com Computer Applications")
ROLE_MAP = [
    (r"computer|\bbca\b|\bca\b|\bcs\b|mpcs|mscs|\bit\b|data science|\bai\b|software", ["Python Developer", "Software Developer", "Web Developer", "Data Analyst", "Software Tester", "IT Support"]),
    (r"b\.? ?com|commerce|account|finance|tax|bank", ["Accounts Executive", "Tally Operator", "GST Assistant", "Banking Associate", "Data Entry Operator", "Customer Support Executive"]),
    (r"\bbba\b|business|management|\bmba\b|marketing", ["Sales Executive", "HR Recruiter", "Business Development Executive", "Marketing Executive", "Operations Executive"]),
    (r"b\.? ?sc|science|math|statistic|physics|chemistry|botany|zoology|biotech|micro", ["Data Analyst", "Lab Technician", "Quality Control Chemist", "Research Assistant", "Teaching Assistant"]),
    (r"\bb\.? ?a\b|arts|english|history|politic|economics|journalism|telugu|hindi|urdu|psycholog", ["Content Writer", "HR Recruiter", "Customer Support Executive", "Social Media Executive", "Teaching Assistant"]),
]
DEFAULT_ROLES = ["Data Entry Operator", "Customer Support Executive", "Sales Executive", "Accounts Executive", "Office Assistant"]
SENIOR = re.compile(r"\b(senior|sr\.?|lead|manager|head|principal|architect|director|vp|avp)\b|\b([3-9]|1\d)\s*\+?\s*(-\s*\d+\s*)?(yrs|years)", re.I)

def roles_for(text):
    out = []
    for pat, roles in ROLE_MAP:
        if re.search(pat, text or "", re.I): out += [r for r in roles if r not in out]
    return (out or DEFAULT_ROLES)[:8]

def clean_role(s):
    s = re.sub(r"[^A-Za-z0-9 .+#&/-]", " ", s or "")
    return re.sub(r"\s+", " ", s).strip()[:60]

def slug(s): return re.sub(r"[^a-z0-9]+", "-", (s or "").lower()).strip("-")

def search_links(role, city, intern=False):
    """Open the role already searched on each site (the site's own public search page)."""
    r, c = role, ("" if city in ("Anywhere in India", "Remote") else city)
    word = (r + (" internship" if intern else "")).strip()
    rem = " remote" if city == "Remote" else ""
    loc_slug = "-in-" + slug(c) if c else ""
    links = [
        ("Naukri", f"https://www.naukri.com/{slug(word + rem)}-jobs{loc_slug}" + ("" if intern else "?experience=0")),
        ("LinkedIn", f"https://www.linkedin.com/jobs/search/?keywords={quote(r + rem)}&location={quote((c or 'India') + (', India' if c else ''))}&f_E={'1' if intern else '1%2C2'}"),
        ("Indeed", f"https://in.indeed.com/jobs?q={quote_plus(word + rem)}&l={quote_plus(c)}"),
        ("Foundit", f"https://www.foundit.in/srp/results?query={quote(word + rem)}&locations={quote(c)}&experienceRanges=0~1"),
        ("Shine", f"https://www.shine.com/job-search/{slug(word + rem)}-jobs{loc_slug}"),
        ("Internshala", f"https://internshala.com/{'internships' if intern else 'jobs'}/keywords-{slug(r)}/"),
        ("Apna", f"https://apna.co/jobs?text={quote(word + rem)}"),
        ("Google Jobs", f"https://www.google.com/search?q={quote_plus(word + rem + ' jobs' + (' in ' + c if c else ' in India'))}&udm=8"),
    ]
    return links

def safe_url(u):
    u = (u or "").strip(); p = urlparse(u)
    return u[:1000] if p.scheme in ("http", "https") and p.netloc and " " not in u else ""
def host(u): return (urlparse(u).hostname or "").removeprefix("www.")
def strip_tags(s): return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", s or "")).strip()

def _when(s):
    try: return dt.datetime.fromisoformat((s or "").replace("Z", "+00:00")[:25]).date()
    except ValueError: return None

def _use(provider):
    """Count one API call against today's cap. Returns False when the cap is reached (the call is then skipped)."""
    cap = int(os.getenv("JOBS_API_PER_DAY", "200"))
    r = _q("""insert into job_api_usage(day, provider, n) values(current_date, ?, 1)
              on conflict(day, provider) do update set n = job_api_usage.n + 1 returning n""", (provider,), one=True)
    return r["n"] <= cap

def providers():
    out = []
    if os.getenv("ADZUNA_APP_ID") and os.getenv("ADZUNA_APP_KEY"): out.append("adzuna")
    if os.getenv("JOOBLE_API_KEY"): out.append("jooble")
    return out

def adzuna(role, city, intern):
    what = role + (" internship" if intern else "") + (" remote" if city == "Remote" else "")
    params = {"app_id": os.getenv("ADZUNA_APP_ID"), "app_key": os.getenv("ADZUNA_APP_KEY"), "results_per_page": 20, "what": what,
              "max_days_old": 30, "sort_by": "date", "content-type": "application/json"}
    if city not in ("Anywhere in India", "Remote"): params["where"] = city
    r = requests.get("https://api.adzuna.com/v1/api/jobs/in/search/1", params=params, timeout=8); r.raise_for_status()
    out = []
    for j in r.json().get("results", []):
        out.append({"title": strip_tags(j.get("title")), "company": strip_tags((j.get("company") or {}).get("display_name")),
                    "location": strip_tags((j.get("location") or {}).get("display_name")), "url": j.get("redirect_url"),
                    "posted": j.get("created"), "via": "Adzuna",
                    "salary": int(j["salary_min"]) if j.get("salary_min") and j.get("salary_is_predicted") in ("0", 0, None) else None})
    return out

def jooble(role, city, intern):
    body = {"keywords": role + (" internship" if intern else "") + (" remote" if city == "Remote" else ""), "page": "1"}
    if city not in ("Anywhere in India", "Remote"): body["location"] = city + ", India"
    else: body["location"] = "India"
    r = requests.post("https://jooble.org/api/" + os.getenv("JOOBLE_API_KEY", ""), json=body, timeout=8); r.raise_for_status()
    out = []
    for j in r.json().get("jobs", [])[:20]:
        out.append({"title": strip_tags(j.get("title")), "company": strip_tags(j.get("company")), "location": strip_tags(j.get("location")),
                    "url": j.get("link"), "posted": j.get("updated"), "via": strip_tags(j.get("source")) or "Jooble", "salary": None})
    return out

FETCH = {"adzuna": adzuna, "jooble": jooble}
_locks, _lk = {}, threading.Lock()
_user_hits = {}

def _tidy(rows, intern):
    seen, out = set(), []
    for j in rows:
        url = safe_url(j.get("url")); title = (j.get("title") or "")[:140]
        if not url or not title: continue
        if not intern and SENIOR.search(title): continue                # students are freshers
        k = (title.lower(), (j.get("company") or "").lower())
        if k in seen: continue
        seen.add(k); d = _when(j.get("posted"))
        out.append(dict(title=title, company=(j.get("company") or "")[:100], location=(j.get("location") or "")[:100], url=url,
                        posted=d.isoformat() if d else "", via=(j.get("via") or "")[:40], salary=j.get("salary")))
    out.sort(key=lambda j: j["posted"], reverse=True)
    return out[:30]

def find(role, city, intern=False, uid=None):
    """Live postings for role + city. Cached for everyone; returns (jobs, status) where status is
    'off' (no API keys), 'ok', 'busy' (this student searched too many new roles this hour) or 'error'."""
    prov = providers()
    if not prov or not role: return [], "off"
    key = f"{role.lower()}|{city.lower()}|{int(bool(intern))}"
    ttl = float(os.getenv("JOBS_CACHE_HOURS", "6"))
    fresh_sql = "select results, fetched > localtimestamp - ? * interval '1 hour' as fresh from job_cache where key=?"
    row = _q(fresh_sql, (ttl, key), one=True)
    if row and row["fresh"]: return json.loads(row["results"]), "ok"
    if uid is not None:                                                  # fair use: 15 new searches per student per hour
        now = time.time(); h = [t for t in _user_hits.get(uid, []) if now - t < 3600]
        if len(h) >= 15:
            _user_hits[uid] = h
            return (json.loads(row["results"]) if row else []), "busy"
        _user_hits[uid] = h + [now]
    with _lk: lock = _locks.setdefault(key, threading.Lock())
    with lock:                                                           # one fetch per role at a time; others wait for the cache
        row2 = _q(fresh_sql, (ttl, key), one=True)
        if row2 and row2["fresh"]: return json.loads(row2["results"]), "ok"
        calls = [p for p in prov if _use(p)]
        if not calls: return (json.loads(row["results"]) if row else []), "error"
        got, failed = [], 0
        with ThreadPoolExecutor(len(calls)) as ex:
            for p, fut in [(p, ex.submit(FETCH[p], role, city, intern)) for p in calls]:
                try: got += fut.result(); analytics.record("jobs:" + p, True)
                except Exception as e: failed += 1; print("jobs", p, analytics.clean_error(e)[:150]); analytics.record("jobs:" + p, False, e)
        if failed == len(calls): return (json.loads(row["results"]) if row else []), "error"
        jobs = _tidy(got, intern)
        _q("""insert into job_cache(key, results, fetched) values(?,?,localtimestamp)
              on conflict(key) do update set results=excluded.results, fetched=excluded.fetched""", (key, json.dumps(jobs)))
        return jobs, "ok"

def cleanup():
    _q("delete from job_cache where fetched < localtimestamp - interval '3 days'")
    _q("delete from job_api_usage where day < current_date - 60")
    for k in [k for k, v in list(_user_hits.items()) if not v or time.time() - v[-1] > 3600]: _user_hits.pop(k, None)
