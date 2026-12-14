"""AI Notes Generator (Part 3 / Phase 4) on top of the existing six-source research pipeline.

Database first, AI last:
* `notes_library` holds one shared copy of the notes for each (subject, unit or topic, level, with/without questions, syllabus version).
  The second student who asks for the same notes gets them instantly; no AI call, no search.
* The key contains the subject's syllabus version, so when the units change the next request builds fresh notes, and the old copy
  is marked 'outdated' (students who saved it see a notice).
* A refresh first checks the sources again: if the six sources and the syllabus are unchanged, the notes are kept (no re-verification).
* Only shareable input goes in: subject, unit, topics, level. No personal concern, mood or weak-topic data, so the library holds no private data.
* `bookmarks` is the per-user "My notes" list (kind='notes'); it is generic so later features can bookmark other things."""
import hashlib, json, re, threading, time
from concurrent.futures import ThreadPoolExecutor

_q = None
_find = _make = _aj = None
def configure(q, find_notes, make_notes, aj):
    global _q, _find, _make, _aj
    _q, _find, _make, _aj = q, find_notes, make_notes, aj

SCHEMA = [
    """create table if not exists notes_library(id bigserial primary key, lib_key text not null unique, subject_id integer references subjects(id) on delete set null,
       unit_no integer, subject text not null, course_name text default '', topic text default '', level text default 'detailed', with_q boolean default true,
       syllabus_version integer default 0, notes text not null, meta text default '{}', questions text default '[]', source_hash text default '',
       status text default 'ready', hits integer default 0, created_by integer, created timestamp default current_timestamp,
       updated timestamp default current_timestamp, last_used timestamp default current_timestamp)""",
    "create index if not exists i_lib_subject on notes_library(subject_id, unit_no)",
    "create index if not exists i_lib_used on notes_library(last_used)",
    """create table if not exists bookmarks(user_id integer not null references users(id) on delete cascade, kind text not null, ref_id bigint not null,
       created timestamp default current_timestamp, primary key(user_id, kind, ref_id))""",
    "alter table jobs add column if not exists ref_id bigint",
    "alter table jobs add column if not exists beat timestamp",
    # full-syllabus notes: which class syllabus they follow, and the topics already written (so an interrupted run continues instead of starting again)
    "alter table notes_library add column if not exists syllabus_id bigint",
    "alter table notes_library add column if not exists is_full boolean default false",
    "create index if not exists i_lib_syl on notes_library(syllabus_id)",
    """create table if not exists notes_parts(lib_key text not null, n integer not null, notes text not null, created timestamp default current_timestamp, primary key(lib_key, n))""",
]
LEVELS = ("simple", "detailed")
EXAM = "Semester Exam"

def norm(s): return re.sub(r"[^a-z0-9]+", " ", (s or "").lower()).strip() or re.sub(r"\s+", " ", s or "").strip().lower()      # Telugu or Hindi text has no a-z: keep it as it is

def topic_list(text):
    """Free-typed topics: one per line or comma separated, at most 12."""
    out = []
    for t in re.split(r"[\n,;]+", text or ""):
        t = re.sub(r"\s+", " ", t).strip(" .-")[:120]
        if len(t) >= 2 and t.lower() not in [x.lower() for x in out]: out.append(t)
    return out[:12]

def request_for(subject=None, unit=None, free_subject="", free_topics="", course_name="", level="detailed", with_q=True):
    """Turn what the user picked into a generation request (dict) with a stable library key. Returns (req, error)."""
    level = level if level in LEVELS else "detailed"
    if subject:
        if unit:
            u = next((x for x in subject["units"] if x["no"] == unit), None)
            if not u: return None, "That unit does not exist."
            names = topic_list(u["topics"]) or [u["title"]]
            label = "Unit %d: %s" % (u["no"], u["title"])
        elif free_topics.strip():
            names = topic_list(free_topics); label = ", ".join(names)[:200]; unit = None
        else:
            names = [x["title"] for x in subject["units"]][:12] or [subject["name"]]; label = "Whole subject"
        key_parts = ["s", subject["id"], unit or "", [norm(n) for n in names] if (free_topics.strip() and not unit) else "", level, bool(with_q), subject["syllabus_version"]]
        req = dict(subject_id=subject["id"], unit_no=unit, subject=subject["name"], course_name=subject.get("program") or course_name, topic=label,
                   names=names, level=level, with_q=bool(with_q), syllabus_version=subject["syllabus_version"])
    else:
        sub = re.sub(r"\s+", " ", free_subject or "").strip()[:100]
        if len(sub) < 2: return None, "Type the subject name."
        names = topic_list(free_topics) or [sub]
        key_parts = ["f", norm(sub), norm(course_name), sorted(norm(n) for n in names), level, bool(with_q)]
        req = dict(subject_id=None, unit_no=None, subject=sub, course_name=course_name or "", topic=", ".join(names)[:200] if free_topics.strip() else "Whole subject",
                   names=names, level=level, with_q=bool(with_q), syllabus_version=0)
    req["lib_key"] = hashlib.sha1(json.dumps(key_parts, default=str).encode()).hexdigest()
    return req, None

def lookup(lib_key):
    return _q("select * from notes_library where lib_key=? and status='ready'", (lib_key,), one=True)

def get(lid):
    return _q("select *, (updated < localtimestamp - interval '7 days') as old from notes_library where id=?", (lid,), one=True)

def used(lid):
    _q("update notes_library set hits=hits+1, last_used=localtimestamp where id=?", (lid,))

def parsed(row):
    def j(s, d):
        try: return json.loads(s or "") or d
        except Exception: return d
    return dict(row, topics=[i for i in j(row["notes"], []) if isinstance(i, dict)], meta=j(row["meta"], {}), qs=[x for x in j(row["questions"], []) if isinstance(x, dict)])

# one generation per library key at a time (the app runs in one process): a second student asking for the same notes
# waits for the first and then gets the finished copy instead of paying for a second AI run
_locks = {}; _locks_guard = threading.Lock()
def _lock(key):
    with _locks_guard:
        if len(_locks) > 500: _locks.clear()
        return _locks.setdefault(key, threading.Lock())

def important_questions(subject, course_name, items, level):
    text = "\n\n".join("[%s]\n%s" % (i["name"], i["notes"]) for i in items)[:9000]
    data = _aj(f"""You are a college examiner for '{subject}' ({course_name or 'degree college'}).
Using ONLY these verified notes, write the most important exam questions a student should practise.
NOTES:
{text}
Write {8 if level == 'simple' else 12} questions: a mix of 2-mark (short answer), 5-mark and 10-mark (long answer). For each give a one-line hint of what the answer must contain.
Never ask about anything that is not in the notes. These are practice questions, not real previous-year questions, so never claim a year.
Return JSON only: [{{"q":"question","marks":2,"topic":"topic name","hint":"what a full answer must include"}}]""", 3500, task="notes")
    if isinstance(data, dict): data = next((v for v in data.values() if isinstance(v, list)), [])
    out = []
    for x in data or []:
        if isinstance(x, dict) and len(str(x.get("q", "")).strip()) > 10:
            m = str(x.get("marks", "")).strip()
            out.append(dict(q=str(x["q"]).strip()[:400], marks=int(m) if m.isdigit() and int(m) in (2, 5, 10) else 5,
                            topic=str(x.get("topic") or "").strip()[:80], hint=str(x.get("hint") or "").strip()[:300]))
    return out[:14]

def generate(req, uid, step=lambda t: None, refresh=False):
    """Library first; otherwise six-source search -> compare and verify -> (questions) -> save to the library. Returns the library id."""
    with _lock(req["lib_key"]):
        old = _q("select * from notes_library where lib_key=?", (req["lib_key"],), one=True)
        if old and old["status"] == "ready" and not refresh:
            return old["id"]
        step("Searching for professor and university notes …")
        sources, raw = _find(req["subject"], req["course_name"], EXAM, req["names"], use_cache=not refresh)
        shash = hashlib.sha1((raw or "").encode()).hexdigest()
        if old and refresh and old["status"] == "ready" and old["source_hash"] == shash:
            _q("update notes_library set updated=localtimestamp where id=?", (old["id"],))      # nothing changed: keep the verified notes
            return old["id"]
        step("Verifying a few resources and checking every definition and formula…" if sources else "No professor page could be fetched; writing and checking the notes from expert knowledge…")
        topics = [dict(name=n, importance=3) for n in req["names"]]
        notes, meta, _raw = _make(req["subject"], req["course_name"], EXAM, topics, found=(sources, raw), level=req["level"])
        qs = []
        if req["with_q"]:
            step("Writing important exam questions from the verified notes…")
            try: qs = important_questions(req["subject"], req["course_name"], json.loads(notes), req["level"])
            except Exception as e: print("important questions", str(e)[:150])
        r = _q("""insert into notes_library(lib_key, subject_id, unit_no, subject, course_name, topic, level, with_q, syllabus_version, notes, meta, questions, source_hash, created_by)
                  values(?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                  on conflict(lib_key) do update set notes=excluded.notes, meta=excluded.meta, questions=excluded.questions, source_hash=excluded.source_hash,
                  status='ready', updated=localtimestamp returning id""",
               (req["lib_key"], req["subject_id"], req["unit_no"], req["subject"], req["course_name"], req["topic"], req["level"], req["with_q"],
                req["syllabus_version"], notes, meta, json.dumps(qs), shash, uid), one=True)
        return r["id"]

# ---------------- complete-syllabus notes ----------------
class Partial(RuntimeError):
    """Some topics are still missing. What is written so far is kept; the next try continues from there."""

WORDS_TOTAL = 10_500      # about 25 to 30 printed pages of notes
WAIT = 20                 # seconds before asking again when the AI service is busy
def words(t): return len((t or "").split())

def full_request(s, unit=None, level="detailed", with_q=True, course_name=""):
    """Notes for EVERY topic of a syllabus (or of one unit). `s` is a syllabus row from syllabus.py. Returns (req, error)."""
    level = level if level in LEVELS else "detailed"; units = s["units"]
    if unit:
        units = [u for u in units if u["no"] == unit]
        if not units: return None, "That unit does not exist."
    def key(us): return hashlib.sha1(json.dumps(["full", norm(s["subject_name"]), [[norm(u["title"]), [norm(t) for t in u["topics"]]] for u in us], level, bool(with_q)]).encode()).hexdigest()
    topics = []
    for u in units: topics += [dict(n=len(topics) + i, unit=u["no"], unit_title=u["title"], name=t) for i, t in enumerate(u["topics"])]
    return dict(full=True, lib_key=key(units), whole_key=key(s["units"]), subject_id=s.get("subject_id"), syllabus_id=s.get("id"), unit_no=unit, subject=s["subject_name"], course_name=course_name or "",
                topic="Unit %d: %s" % (unit, units[0]["title"]) if unit else "Complete syllabus", names=[u["title"] for u in units][:12], topics=topics, level=level, with_q=bool(with_q),
                syllabus_version=s.get("version") or 0), None

def per_topic(n, level):
    """Words for each topic: the whole comes to 25-30 pages for a normal syllabus, less for a small one, and no topic is ever left out of a big one."""
    return 90 if level == "simple" else max(170, min(450, WORDS_TOTAL // max(1, n)))

def write_topics(req, unit_title, todo, n_words, ref):
    """One AI call for a few topics of one unit. Returns {n: notes}."""
    from ai_content import NOTE_STYLE, STYLE, MATH_STYLE, clean
    d = _aj(f"""You are a senior professor writing complete semester-exam notes for '{req['subject']}' ({req['course_name'] or 'degree college'}).
UNIT: {unit_title}
TOPICS TO WRITE, all of them, in this order: {json.dumps([dict(n=t['n'], topic=t['name']) for t in todo], ensure_ascii=False)}
{'REFERENCE (from professor pages; may contain errors, use only what is correct and on the topic):' + chr(10) + ref[:5000] if ref else ''}
For EVERY topic write about {n_words} words that a student can study alone and write in the exam. Give each part its own line starting with its label:
Definition: the exact exam definition
Explanation: what it means, how it works, its types, parts, steps or rules, in order (this is the longest part)
Example: one clear worked or real example
Applications: where it is used
Important: the concepts and formulas that must not be forgotten
Exam points: what examiners ask and what earns full marks
Leave out a label only when it does not fit the topic. Stay inside this syllabus. No filler, no repetition, no introduction about the notes, no diagrams and no mention of diagrams.
Never invent facts, figures or names.
{NOTE_STYLE}
{STYLE}
{MATH_STYLE}
Return JSON only: {{"topics":[{{"n":number from the list,"notes":"lines separated by newline characters"}}]}}""", min(7500, 900 + int(len(todo) * n_words * 2.1)), task="notes")
    got = {}
    for t in (d.get("topics") if isinstance(d, dict) else d if isinstance(d, list) else []) or []:
        if isinstance(t, dict) and str(t.get("n", "")).isdigit() and str(t.get("notes") or "").strip(): got[int(t["n"])] = clean(str(t["notes"])).strip()
    return {t["n"]: got[t["n"]] for t in todo if t["n"] in got}

def generate_full(req, uid, step=lambda t: None, redo_unit=None):
    """Write notes for every topic, a few at a time. Each finished topic is stored at once. The library row is made only when NO topic is missing."""
    with _lock(req["lib_key"]):
        key = req["lib_key"]; topics = req["topics"]; old = _q("select * from notes_library where lib_key=?", (key,), one=True)
        if old and old["status"] == "ready" and not redo_unit: return old["id"]
        if not topics: raise RuntimeError("no topics")
        have = {r["n"]: r["notes"] for r in _q("select n, notes from notes_parts where lib_key=? and created > localtimestamp - interval '14 days'", (key,))}
        def keep(n, notes): _q("insert into notes_parts(lib_key, n, notes) values(?,?,?) on conflict(lib_key, n) do update set notes=excluded.notes, created=localtimestamp", (key, n, notes)); have[n] = notes
        if old and redo_unit:      # "write this unit again": every other topic stays as it is
            for i, t in enumerate(parsed(old)["topics"]):
                if i < len(topics) and t.get("unit") != redo_unit and i not in have: keep(i, t["notes"])
        elif req["unit_no"] and not have:      # the complete syllabus was already written: take this unit from it
            whole = lookup(req["whole_key"])
            if whole:
                mine = [t for t in parsed(whole)["topics"] if t.get("unit") == req["unit_no"]]
                if [norm(t["name"]) for t in mine] == [norm(t["name"]) for t in topics]:
                    for t, m in zip(topics, mine): keep(t["n"], m["notes"])
        nw = per_topic(len(topics), req["level"]); size = max(1, min(8, 1500 // nw)); total = len(topics)
        sources, ref = [], ""
        if len(have) < total:
            step("Looking for professor notes on this syllabus…")
            try: sources, ref = _find(req["subject"], req["course_name"], EXAM, req["names"], use_cache=True)
            except Exception as e: print("full notes sources", str(e)[:120])
        groups = []
        for u in dict.fromkeys(t["unit"] for t in topics):
            left = [t for t in topics if t["unit"] == u and t["n"] not in have]
            groups += [left[i:i + size] for i in range(0, len(left), size)]
        def show(): step("Writing the notes: %d of %d topics done…" % (len(have), total))
        def run(group):
            for attempt in range(4):
                todo = [t for t in group if t["n"] not in have]
                if not todo: return
                try:
                    for n, notes in write_topics(req, todo[0]["unit_title"], todo, nw, ref or "").items():
                        if words(notes) >= (nw * 0.4 if attempt < 2 else 35): keep(n, notes)      # too short = not covered, ask again
                    show()
                except Exception as e:
                    print("full notes part", str(e)[:150])
                    if attempt < 3: step("The AI service is busy. Waiting, then continuing: %d of %d topics done…" % (len(have), total)); time.sleep(WAIT)
        show()
        with ThreadPoolExecutor(2) as ex: list(ex.map(run, groups))
        if len(have) < total:
            if not have: raise RuntimeError("AI returned no notes")
            raise Partial("%d of %d topics are written and saved. The AI service stopped before the rest. Ask for the same notes again and it continues from here." % (len(have), total))
        items = [dict(name=t["name"], notes=have[t["n"]], unit=t["unit"], unit_title=t["unit_title"], confidence="medium", links=[]) for t in topics]
        qs = []
        if req["with_q"]:
            step("Writing important exam questions from the notes…"); cutn = max(150, 9000 // total)
            try: qs = important_questions(req["subject"], req["course_name"], [dict(name=i["name"], notes=i["notes"][:cutn]) for i in items], req["level"])
            except Exception as e: print("important questions", str(e)[:150])
        nword = sum(words(i["notes"]) for i in items)
        meta = json.dumps(dict(status="full", sources=sources, compared=len(sources), corrections=[], unsure=[], words=nword, pages=max(1, round(nword / 380)), topics=total, units=len({i["unit"] for i in items})))
        lid = _q("""insert into notes_library(lib_key, subject_id, syllabus_id, is_full, unit_no, subject, course_name, topic, level, with_q, syllabus_version, notes, meta, questions, created_by)
                    values(?,?,?,true,?,?,?,?,?,?,?,?,?,?,?) on conflict(lib_key) do update set notes=excluded.notes, meta=excluded.meta, questions=excluded.questions, syllabus_id=excluded.syllabus_id,
                    syllabus_version=excluded.syllabus_version, status='ready', updated=localtimestamp returning id""",
                 (key, req["subject_id"], req["syllabus_id"], req["unit_no"], req["subject"], req["course_name"], req["topic"], req["level"], req["with_q"], req["syllabus_version"], json.dumps(items), meta, json.dumps(qs), uid), one=True)["id"]
        _q("delete from notes_parts where lib_key=?", (key,)); return lid

def outdate_subject(subject_id):
    """Called when a subject's units change: its library copies are no longer served (students who saved them see a notice)."""
    _q("update notes_library set status='outdated', updated=localtimestamp where subject_id=? and status='ready'", (subject_id,))

# ---------------- bookmarks ----------------
def save(uid, lid): _q("insert into bookmarks(user_id, kind, ref_id) values(?,'notes',?) on conflict do nothing", (uid, lid))
def unsave(uid, lid): _q("delete from bookmarks where user_id=? and kind='notes' and ref_id=?", (uid, lid))
def is_saved(uid, lid): return bool(_q("select 1 from bookmarks where user_id=? and kind='notes' and ref_id=?", (uid, lid), one=True))
def saved(uid):
    return _q("""select l.id, l.subject, l.topic, l.level, l.status, l.updated, b.created as saved_at from bookmarks b join notes_library l on l.id=b.ref_id
                 where b.user_id=? and b.kind='notes' order by b.created desc limit 100""", (uid,))

def popular(subject_ids, syllabus_ids=(), limit=8):
    if not subject_ids and not syllabus_ids: return []
    return _q("""select id, subject, topic, level, hits, updated from notes_library where status='ready' and (subject_id = any(?::int[]) or syllabus_id = any(?::bigint[]))
                 order by hits desc, updated desc limit ?""", (list(subject_ids), list(syllabus_ids), limit))

def generated_today(uid):
    return _q("select count(*) n from jobs where user_id=? and kind='notes' and status<>'error' and created >= current_date", (uid,), one=True)["n"]

def cleanup(days=180):
    """Shared copies nobody saved and nobody opened for `days` days are removed; saved notes are never deleted."""
    try:
        _q("delete from notes_parts where created < localtimestamp - interval '14 days'")
        _q("""delete from notes_library l where l.last_used < localtimestamp - (? * interval '1 day')
              and not exists (select 1 from bookmarks b where b.kind='notes' and b.ref_id=l.id)""", (days,))
        _q("delete from bookmarks b where b.kind='notes' and not exists (select 1 from notes_library l where l.id=b.ref_id)")
    except Exception as e: print("notes library cleanup", str(e)[:150])
