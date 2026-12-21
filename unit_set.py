"""My unit notes: a student uploads the syllabus copy once and gets one PDF for every unit (5 units, 5 PDFs) plus explanation videos.

- The red alert on the home page asks for the syllabus copy until the student has one.
- Units are written one after another in the background by unit_notes.generate(). After each unit the student goes to the back of the line, so
  everybody gets a first PDF soon. What is left to do is stored in my_syllabi.want, so it continues after a server restart or a busy AI service.
- Classmates with the same syllabus get the finished PDFs without any AI work (same key in notes_library).
- Videos are found on YouTube, never made. Only videos that YouTube itself confirms are kept, with YouTube's own title and channel."""
import difflib, json, os, re, threading
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import quote_plus

import requests
from flask import abort, flash, jsonify, redirect, render_template, request, url_for

import notes_generator as ng, syllabus as sy, unit_notes as un

H = None
def q(*a, **k): return H.q(*a, **k)

SCHEMA = [
    "alter table my_syllabi add column if not exists want boolean default false",
    "alter table my_syllabi add column if not exists step text default ''",
    "create table if not exists unit_videos(lib_key text primary key, vids text not null default '[]', created timestamp default current_timestamp)",
]
PDFS = 5                                                   # a syllabus without unit headings is divided into this many parts
UNITS_PER_DAY = int(os.getenv("UNITS_PER_DAY", "10"))      # NEW unit PDFs written for one student in a day; finished ones of classmates are free
AI_SHARE = 0.6                                             # unit notes stop at this part of the day's AI tokens; the rest stays for doubts, plans and tests
FULL = "You can keep %d syllabus copies. Remove one first." % un.MAX_SYLLABI
BUSY = "The AI service is busy. Your notes continue by themselves in some minutes."
TOMORROW = "Today's limit for new notes is reached. The other units continue by themselves tomorrow."
WAITS = (600, 1200, 2400, 3600, 3600, 3600, 3600, 3600)    # seconds before trying again
POOL = ThreadPoolExecutor(int(os.getenv("UNIT_WORKERS", "2")))
ACTIVE, _lock = {}, threading.Lock()                       # {syllabus id: failed tries}, only sets that are in the line right now

def later(f, sec, *a):
    t = threading.Timer(sec, lambda: POOL.submit(f, *a)); t.daemon = True; t.start()

# ---------------- the units ----------------
def five(units, subject):
    """A copy without unit headings is read as one long unit: divide its topics, in order, into five parts. Real units are never changed."""
    if len(units) != 1 or len(units[0]["topics"]) < 2 * PDFS: return units
    t = units[0]["title"].lower()
    if ng.norm(t) != ng.norm(subject) and not re.match(r"(unit 1$|syllabus|topics|course content|contents)", t): return units
    ts = units[0]["topics"]; n = len(ts); cuts = [i * n // PDFS for i in range(PDFS + 1)]
    return [dict(no=i + 1, title=("%s to %s" % (ts[a], ts[b - 1]))[:150], topics=ts[a:b]) for i, (a, b) in enumerate(zip(cuts, cuts[1:]))]

def same_as_ready(units, subject):
    """Two photos of one syllabus differ by a letter or two. A unit that is the same as one with finished notes takes its exact words, so the notes are shared."""
    rows = q("""select unit_no, topic, notes from notes_library where lower(subject)=lower(?) and status='ready' and meta like '%%"kind": "unit"%%' order by updated desc limit 60""", (subject,))
    line = lambda title, topics: ng.norm(title + " " + " ".join(topics))
    ready = []
    for r in rows:
        ts = [i["name"] for i in json.loads(r["notes"])]; title = r["topic"].split(": ", 1)[-1]; ready.append((title, ts, line(title, ts)))
    out = []
    for u in units:
        b = line(u["title"], u["topics"])
        hit = next((x for x in ready if len(x[1]) == len(u["topics"]) and re.findall(r"\d+", b) == re.findall(r"\d+", x[2]) and abs(len(b) - len(x[2])) < 9 and difflib.SequenceMatcher(None, b, x[2]).ratio() >= 0.95), None)
        out.append(dict(u, title=hit[0], topics=hit[1]) if hit else u)
    return out

def rows_of(s):
    out = []
    for x in s["units"]:
        k = un.unit_key(s["subject_name"], x); hit = ng.lookup(k); seen = bool(hit and un.may_see(hit, s["user_id"]))
        part = 0 if hit else q("select count(*) n from notes_parts where lib_key=? and created > localtimestamp - interval '14 days'", (k,), one=True)["n"]
        out.append(dict(x, key=k, lid=hit["id"] if seen else None, pages=ng.parsed(hit)["meta"].get("pages") if seen else None, started=part > 0, vids=len(videos(k)) if seen else 0))
    return out

def other_saved(uid):
    """Notes saved from the old notes generator: they stay in the list."""
    return q("""select l.id, l.subject, l.topic, l.level, l.status from bookmarks b join notes_library l on l.id=b.ref_id
                where b.user_id=? and b.kind='notes' and coalesce(l.meta,'') not like '%%"kind": "unit"%%' order by b.created desc limit 100""", (uid,))

def state(uid):
    """For the home page: None when no syllabus copy was uploaded yet, else the newest set and how far it is."""
    ss = un.mine(uid)
    if not ss: return None
    s = next((x for x in ss if x["want"]), ss[0]); keys = [un.unit_key(s["subject_name"], x) for x in s["units"]]
    n = q("select count(*) n from notes_library l join bookmarks b on b.kind='notes' and b.ref_id=l.id and b.user_id=? where l.lib_key = any(?) and l.status='ready'", (uid, keys), one=True)["n"]
    return dict(id=s["id"], subject=s["subject_name"], ready=n, total=len(keys), want=s["want"])

# ---------------- writing, one unit at a time ----------------
def made_today(uid): return q("""select count(*) n from notes_library where created_by=? and created >= current_date and meta like '%%"kind": "unit"%%'""", (uid,), one=True)["n"]

def start(sid):
    with _lock:
        if sid in ACTIVE: return
        ACTIVE[sid] = 0
    POOL.submit(work, sid)

def say(sid, t):
    try: q("update my_syllabi set step=? where id=?", (t[:200], sid))
    except Exception: pass

def stop(sid, step=""):
    ACTIVE.pop(sid, None); q("update my_syllabi set want=false, step=? where id=?", (step, sid))

def work(sid):
    """Write the next missing unit, then join the back of the line for the one after it."""
    try:
        s = q("select * from my_syllabi where id=? and want", (sid,), one=True)
        if not s: ACTIVE.pop(sid, None); return
        s = un._row(s); uid = s["user_id"]; todo = None
        for x in s["units"]:
            hit = ng.lookup(un.unit_key(s["subject_name"], x))
            if hit: ng.save(uid, hit["id"])
            elif not todo: todo = x
        if not todo:
            stop(sid); n = len(s["units"])
            H.nt.notify("Your unit notes are ready", "%s: %d PDF%s, one for each unit." % (s["subject_name"], n, "" if n == 1 else "s"), kind="account", user_id=uid, link="/notes/syllabus/%d" % sid,
                        dedupe_key="unitset:%d:%s" % (sid, sy.digest(s["units"])))
            return
        if not H.room() or made_today(uid) >= UNITS_PER_DAY: say(sid, TOMORROW); later(work, 3600, sid); return
        cls = q("select c.course from users u left join classes c on c.id=u.class_id where u.id=?", (uid,), one=True)
        req = un.unit_request(s, todo["no"], (cls or {}).get("course") or "")
        lid = un.generate(req, uid, lambda t: say(sid, "Unit %d: %s" % (todo["no"], t))); ng.save(uid, lid)
        try: find_videos(req)
        except Exception as e: print("unit videos", str(e)[:120])
        ACTIVE[sid] = 0; POOL.submit(work, sid)
    except Exception as e:
        print("unit set", repr(e)[:200]); n = ACTIVE.get(sid, 0) + 1
        try:
            if n > len(WAITS): stop(sid, "The AI service was busy for too long. What is written is saved. Press Continue."); return
            ACTIVE[sid] = n; say(sid, BUSY); later(work, WAITS[n - 1], sid)
        except Exception as e2: ACTIVE.pop(sid, None); print("unit set", repr(e2)[:200])      # the database is away; the next page view starts it again

def resume():
    """After a restart: continue every set that was not finished."""
    try:
        for r in q("select id from my_syllabi where want order by updated"): start(r["id"])
    except Exception as e: print("unit set resume", str(e)[:150])

# ---------------- explanation videos ----------------
VID = re.compile(r"(?:youtube(?:-nocookie)?\.com/(?:watch\?(?:[^\s\"'<>)]*&)?v=|embed/|shorts/|live/)|youtu\.be/)([A-Za-z0-9_-]{11})(?![A-Za-z0-9_-])")
MAX_VIDS = 6
def videos(key):
    r = q("select vids from unit_videos where lib_key=? and created > localtimestamp - interval '30 days'", (key,), one=True)
    return json.loads(r["vids"]) if r else []

def video_info(vid):
    """YouTube's own title and channel for a video, or None when it does not exist or may not be played on other sites."""
    try:
        r = requests.get("https://www.youtube.com/oembed", params=dict(url="https://www.youtube.com/watch?v=" + vid, format="json"), timeout=10)
        if r.status_code != 200: return None
        d = r.json(); return dict(id=vid, title=sy.clean(d.get("title"), 150), by=sy.clean(d.get("author_name"), 80))
    except Exception: return None

def by_api(words, key):
    """YouTube's official search (free key, 100 searches a day)."""
    r = requests.get("https://www.googleapis.com/youtube/v3/search", timeout=12, headers={"X-Goog-Api-Key": key},
                     params=dict(part="snippet", type="video", q=words, maxResults=12, videoEmbeddable="true", safeSearch="strict"))
    r.raise_for_status(); return [x["id"]["videoId"] for x in r.json().get("items", []) if x.get("id", {}).get("videoId")]

def by_web(req):
    names = "; ".join(t["name"] for t in req["topics"])[:500]
    m = H.search_ai("""Search YouTube (site:youtube.com) for lecture videos that explain this unit of a college syllabus to students in India.
Subject: %s. Unit: %s. Topics: %s
Prefer clear teaching videos by teachers, universities, NPTEL, SWAYAM or known education channels, covering different topics of the unit.
List up to 10 real videos you found, one per line, with the full address (https://www.youtube.com/watch?v=...). Never make up an address.""" % (req["subject"], req["unit_title"], names), 1500, 60)
    return VID.findall("\n".join(h["url"] for h in H.search_hits(m)) + "\n" + str((m or {}).get("content") or ""))

def find_videos(req):
    """Up to six real videos for a unit, stored for everybody with the same unit."""
    old = videos(req["lib_key"])
    if old: return old
    ids, key = [], os.getenv("YOUTUBE_API_KEY", "").strip()
    if key:
        try: ids = by_api("%s %s explained lecture" % (req["subject"], req["unit_title"]), key)
        except Exception as e: print("youtube search", type(e).__name__)      # never print the request: it is made with the key
    if not ids: ids = by_web(req)
    ids = list(dict.fromkeys(ids))[:12]; want = un.keys(" ".join([req["subject"], req["unit_title"]] + [t["name"] for t in req["topics"]]))
    with ThreadPoolExecutor(4) as ex: got = [v for v in ex.map(video_info, ids) if v]
    good = [v for v in got if un.other_script(v["title"]) or want & un.keys(v["title"])][:MAX_VIDS]      # a made-up or unrelated address drops out here
    if good: q("insert into unit_videos(lib_key, vids) values(?,?) on conflict(lib_key) do update set vids=excluded.vids, created=localtimestamp", (req["lib_key"], json.dumps(good, ensure_ascii=False)))
    return good

def search_link(n): return "https://www.youtube.com/results?search_query=" + quote_plus(("%s %s explained" % (n["subject"], re.sub(r"^Unit \d+: ", "", n["topic"])))[:150])

# ---------------- pages ----------------
def register(app, helpers):
    global H; H = helpers
    def rule(path, ep, fn, methods=("GET",)): app.add_url_rule(path, ep, H.paid(fn), methods=list(methods))
    app.jinja_env.globals.update(syl_state=state, syl_accept=un.fv.DOC_ACCEPT.replace(".xlsx,", ""), syl_max=un.fv.max_mb())

    def go(sid, msg):
        q("update my_syllabi set want=true, step='Waiting in line…', updated=localtimestamp where id=?", (sid,)); start(sid); flash(msg, "ok"); return redirect(url_for("my_syllabus", sid=sid))

    def uploaded(uid, subject, units, source):
        sid = put(uid, subject, five(units, subject), source); n = len(five(units, subject))
        if not sid: flash(FULL, "err"); return redirect(url_for("notes_gen"))
        return go(sid, "Syllabus read: %d unit%s. Writing one PDF for each unit now. You can leave this page." % (n, "" if n == 1 else "s"))
    H.uploaded = uploaded

    def make(sid):
        s = un.get(sid, H.me()["id"]); return go(s["id"], "Writing your unit notes. You can leave this page.")
    rule("/notes/syllabus/<int:sid>/make", "my_syllabus_make", make, ["POST"])

    def status(sid):
        u = H.me(); s = un.get(sid, u["id"])
        return jsonify(ready=sum(bool(r["lid"]) for r in rows_of(s)), want=bool(s["want"]), step=s["step"] or "")
    rule("/notes/syllabus/<int:sid>/status", "my_syllabus_status", status)

    def from_class():
        """The syllabus the teacher or the college already has: no upload needed."""
        u = H.me(); y = next((x for x in sy.all_for(H.class_of(u)) if x["key"] == request.form.get("key")), None)
        if not y: flash("That subject is not available.", "err"); return redirect(url_for("notes_gen"))
        sid = put(u["id"], y["subject_name"], y["units"], "Your college syllabus")
        if not sid: flash(FULL, "err"); return redirect(url_for("notes_gen"))
        return go(sid, "Writing one PDF for every unit. You can leave this page.")
    rule("/notes/syllabus/class", "my_syllabus_class", from_class, ["POST"])

    def find(lid):
        u = H.me(); r = ng.get(lid)
        if not r or not un.is_own(r) or not un.may_see(r, u["id"]): abort(404)
        n = ng.parsed(r); key = "vid|%d" % u["id"]
        if H.throttled(key, 10, 86400): flash("You searched for videos 10 times today. Please try again tomorrow.", "err")
        else:
            H.note_fail(key)
            try: got = find_videos(dict(lib_key=r["lib_key"], subject=n["subject"], unit_title=re.sub(r"^Unit \d+: ", "", n["topic"]), topics=n["topics"]))
            except Exception as e: print("unit videos", str(e)[:120]); got = []
            if not got: flash("No checked video was found right now. Use the YouTube search link instead.", "err")
        return redirect(url_for("notes_view", lid=lid) + "#videos")
    rule("/notes/<int:lid>/videos", "notes_videos", find, ["POST"])

    t = threading.Timer(20, resume); t.daemon = True; t.start()

def put(uid, subject, units, source):
    """Save a syllabus copy (one per subject) and return its number, or None when the student has too many."""
    units = same_as_ready(units, subject); blob = json.dumps(units, ensure_ascii=False)
    old = q("select id from my_syllabi where user_id=? and lower(subject_name)=lower(?)", (uid, subject), one=True)
    if old: q("update my_syllabi set units=?, source=?, updated=localtimestamp where id=?", (blob, source, old["id"])); return old["id"]
    if len(un.mine(uid)) >= un.MAX_SYLLABI: return None
    return q("insert into my_syllabi(user_id, subject_name, units, source) values(?,?,?,?)", (uid, subject, blob, source), rid=True)
