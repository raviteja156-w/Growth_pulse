"""AI text helpers: tutor, human-style cleanup, web research, professor notes, previous-year questions, study context.
Split out of app.py (Phase 9); URLs and endpoint names are unchanged."""
import base64
import difflib
import ai_gateway as gw
import hashlib
import io
import json
import notifications as nt
import os
import re
import requests
import time
from markupsafe import Markup, escape
from concurrent.futures import ThreadPoolExecutor
from flask import g, has_request_context, session
from urllib.parse import urlparse
from core import app, class_of, is_admin, is_faculty, me, q

# ---------------- make AI text look human-written ----------------
SUP = str.maketrans("0123456789+-=()n", "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁼⁽⁾ⁿ")
SUB = str.maketrans("0123456789", "₀₁₂₃₄₅₆₇₈₉")
SYM = {"times": "×", "div": "÷", "cdot": "·", "pm": "±", "mp": "∓", "leq": "≤", "le": "≤", "geq": "≥", "ge": "≥", "neq": "≠", "ne": "≠",
       "approx": "≈", "infty": "∞", "to": "→", "rightarrow": "→", "Rightarrow": "⇒", "implies": "⇒", "therefore": "∴", "because": "∵",
       "circ": "°", "degree": "°", "int": "∫", "sum": "Σ", "prod": "∏", "partial": "∂", "Delta": "Δ", "delta": "δ", "pi": "π",
       "theta": "θ", "alpha": "α", "beta": "β", "gamma": "γ", "lambda": "λ", "mu": "μ", "sigma": "σ", "omega": "ω", "phi": "φ",
       "epsilon": "ε", "rho": "ρ", "tau": "τ", "log": "log", "ln": "ln", "sin": "sin", "cos": "cos", "tan": "tan", "lim": "lim",
       "quad": " ", "qquad": "  ", "left": "", "right": "", "ldots": "...", "dots": "...", "cdots": "...", "displaystyle": ""}
def _frac(a, b):
    f = lambda s: s.strip() if re.fullmatch(r"[\w.]+", s.strip()) else "(" + s.strip() + ")"
    return f(a) + "/" + f(b)
def clean(t):
    """Turn markdown / LaTeX leftovers into plain, teacher-style writing."""
    if not isinstance(t, str): return t
    for bad, good in (("\x0crac", "\\frac"), ("\timesx", "\\timesx"), ("\times", "\\times"), ("\text{", "\\text{"), ("\theta", "\\theta"), ("\right", "\\right")):
        t = t.replace(bad, good)
    t = re.sub(r"```[a-zA-Z]*\n?", "", t)
    t = t.replace("$$", "").replace("\\(", "").replace("\\)", "").replace("\\[", "").replace("\\]", "")
    t = re.sub(r"\$([^$\n]{1,200})\$", lambda m: m.group(1) if re.search(r"[\\^_{}=]", m.group(1)) else m.group(0), t)
    for _ in range(4):
        t = re.sub(r"\\sqrt\s*\{([^{}]*)\}", lambda m: "√" + (m.group(1) if re.fullmatch(r"\w+", m.group(1)) else "(" + m.group(1) + ")"), t)
        t = re.sub(r"\\(?:text|mathrm|mathbf|textbf|operatorname|mathit)\s*\{([^{}]*)\}", r"\1", t)
        t = re.sub(r"\\[dt]?frac\s*\{([^{}]*)\}\s*\{([^{}]*)\}", lambda m: _frac(m.group(1), m.group(2)), t)
    t = re.sub(r"\\(?:text|mathrm|mathbf|textbf|operatorname|mathit)\s*\{([^{}]*)\}", r"\1", t)
    t = re.sub(r"\\([a-zA-Z]+)", lambda m: SYM.get(m.group(1), m.group(0)), t)
    t = t.replace("\\%", "%"); t = re.sub(r"\\[,;:! ]", " ", t)
    t = re.sub(r"\^\{?(-?[0-9n]+)\}?", lambda m: m.group(1).translate(SUP), t)
    t = re.sub(r"\^\{([^{}]*)\}", r"^(\1)", t)
    t = re.sub(r"(?<=[A-Za-z])_\{?(\d+)\}?", lambda m: m.group(1).translate(SUB), t)
    t = re.sub(r"\bsqrt\s*\(", "√(", t)
    t = t.replace("**", "").replace("__", "").replace("`", "")
    t = re.sub(r"(?m)^\s*#{1,6}\s*", "", t)
    t = re.sub(r"(?<=[\d\)])\s*\*\s*(?=[\d\(a-zA-Z])", " × ", t)
    t = re.sub(r"(?m)^(\s*)[-*]\s+(?=[A-Za-z])", r"\1• ", t).replace("*", "")
    return re.sub(r"\n{3,}", "\n\n", t).strip()
def deep_clean(x):
    if isinstance(x, str): return clean(x)
    if isinstance(x, list): return [deep_clean(i) for i in x]
    if isinstance(x, dict): return {k: deep_clean(v) for k, v in x.items()}
    return x

STYLE = """WRITING STYLE (very important): write like a kind human teacher writing on paper, not like software. Plain text only: no markdown, no asterisks, no # headings, no tables, no LaTeX, no $ signs. Write maths with ordinary symbols: × ÷ √ ² ³ ± ≤ ≥ ≈ π ° and fractions like 3/4. Short, simple sentences."""
MATH_STYLE = """For any maths or numerical problem write the solution exactly like a teacher writes it in a notebook, every line on its own line:
Given: (what we know)
To find: (what is asked)
Formula: (the rule we will use)
Step 1: (a few words on WHAT we do and WHY)
= (the working)
Step 2: (same way)
= (the working)
Answer: (final answer with units)
Check: (a quick check that the answer makes sense)
Never skip arithmetic: one operation per line. Put a short reason beside every step."""

def ink(text):
    """Notebook-style rendering for maths solutions (handwriting font on ruled paper)."""
    out = []
    for l in clean(text or "").split("\n"):
        s = l.strip()
        if not s: out.append('<div class="ln">&nbsp;</div>'); continue
        cls = "ln"
        if re.match(r"(?i)^(final\s+)?ans(wer)?\s*[:=]", s): cls += " ans"
        elif re.match(r"(?i)^step\s*\d+", s): cls += " stp"
        elif re.match(r"(?i)^link to your topic\s*:", s): cls += " lk"
        elif re.match(r"(?i)^(given|to find|find|formula|solution|check|verify|proof|aim|note|definition|explanation|example|applications?|important|exam points?|common mistakes?|remember|real life|key points|why)\s*:", s): cls += " hd"
        elif s[0] in "=≈": cls += " eq"
        if re.match(r"(?i)^sources used\s*:", s): cls += " hd"
        h = str(escape(l.rstrip()))
        h = re.sub(r"(https?://[^\s<]+?)([.,;)]*)(?=\s|$)", r'<a href="\1" target="_blank" rel="noopener noreferrer" class="lnk">\1</a>\2', h)
        out.append('<div class="%s">%s</div>' % (cls, h))
    return Markup("".join(out))
def ans_html(msg):
    """Every tutor answer is shown as handwritten notes on ruled paper."""
    m = clean(msg or "")
    t = re.match(r"^\[(MATHS?|THEORY)\]\s*", m, re.I)
    if t: m = m[t.end():]
    return Markup('<div class="paper">%s</div>' % ink(m))
def pp(text):
    return Markup('<div class="paper">%s</div>' % ink(text))
app.add_template_filter(ink, "ink"); app.add_template_filter(ans_html, "ans"); app.add_template_filter(pp, "pp")

NOTE_STYLE = """HANDWRITTEN NOTES STYLE (very important): write exactly like a good teacher writing neat class notes by hand for a student. One short idea per line, every line separated by a newline. Begin with the direct answer or definition in one line. Then explain step by step in very simple words. Always include one small everyday EXAMPLE (start that line with 'Example:'). You cannot draw pictures, so never mention or describe diagrams. Finish with one line starting 'Remember:' that holds the key points to memorise. Never write long paragraphs."""


DEPTH_STYLE = """DEPTH RULE (very important): the student must understand the WHOLE concept from the very beginning to full depth, never a thin or partial answer.
- If the student names a whole topic/concept: teach it completely from zero. What it is, why it exists, where it is used, the basic words, how it works step by step, the main parts/types/formulas/rules, several worked examples (easy to hard), common mistakes, exam points, and a short summary.
- If the student asks about ONE specific part, question or doubt: first give a short big-picture of the whole concept it belongs to (what the full concept is and where this part fits), then answer that specific thing in high-level depth (full reasoning, every step, why it is true, a worked example, and a second example from a different angle), then connect it back to the whole concept.
- Never skip the basics, never stop at the definition, never say 'and so on'. Cover every important point; length should match the depth needed."""

def tutor(question, ctx="", doc="", imgs=None, focus="", link=True):
    """link=False writes a general answer with no personal 'Link to your topic' line, so it can go into the shared answer cache."""
    return ai(f"""A student has a doubt. {('The doubt is about this part of their study material: ' + ctx) if ctx else ''}
{focus}
Student's doubt: {question or 'Please read my handwritten note and clarify my doubt.'}
{'A photo of the handwritten note is attached; say what you understood, and if anything is unclear ask the student to write it more clearly.' if imgs else ''}
Reference material (may be empty):
{doc[:12000]}
Explain like a patient teacher to a beginner, with everyday examples.
{DEPTH_STYLE}
{NOTE_STYLE}
{STYLE}
{MATH_STYLE}
{LINK_RULE if (focus and link) else ''}
{SHORT_RULE}""", 5500, imgs or None)

def shared_ctx(u):
    """(subject key, public study context) for the shared answer cache. Contains NO personal data: no mood, scores, weak topics or concern,
    only the subject, the class course and the subject's verified notes (which come from public web pages)."""
    cls = class_of(u); course = cls["course"] if cls else ""
    cid = u.get("cur_cid") if u else None
    c = q("select id,title,exam,topics,notes,notes_meta from courses where id=? and user_id=?", (cid, u["id"]), one=True) if cid else None
    if not c: return gw.norm_subject(course or "general"), ""
    try: names = [t.get("name", "") for t in json.loads(c["topics"] or "[]")][:6]
    except Exception: names = []
    ctx = f"CURRENT STUDY CONTEXT: the student studies '{c['title']}' ({c['exam']})" + (f" in {course}" if course else "") + ".\n" + notes_rule(c, names, 2500)
    return gw.norm_subject(c["title"], course), ctx

def cached_tutor(u, question, ctx=""):
    """Typed doubts (no photo, no file): answer from the shared library when a classmate already asked the same thing,
    otherwise ask the AI once and store the general answer for everyone. Returns (answer, served_from_cache)."""
    subj, pctx = shared_ctx(u)
    if ctx: subj += "|" + hashlib.sha1(ctx.encode()).hexdigest()[:16]      # 'Ask AI' under a specific passage: only the same passage matches
    hit = gw.cache_get("doubt", subj, question)
    if hit: return hit, True
    a = tutor(question, ctx=ctx, focus=pctx, link=False)
    gw.cache_put("doubt", subj, question, a)
    return a, False

def qctx(c):
    if (c.get("qmode") or "syllabus") != "questions": return ""
    rows = q("select q from iq where course_id=? order by n", (c["id"],))
    return "IMPORTANT QUESTIONS given by the student's teacher (base the test on these, they are likely to come in the exam): " + " | ".join(r["q"] for r in rows)[:5000]

def qplan(items, days):
    """Spread the important questions over the days (max 8 per day)."""
    nd = max(1, min(days, len(items))); nd = max(nd, -(-len(items) // 8)); size = -(-len(items) // nd)
    plan = []
    for i in range(0, len(items), size):
        part = items[i:i + size]
        plan.append({"day": len(plan) + 1, "focus": list(dict.fromkeys(x["topic"] for x in part)), "qs": [x["n"] for x in part],
                     "tip": "Read the model answer, close the book, then write it in your own words."})
    return plan

def _ai_uid():
    """The logged-in student, for the per-user daily AI limit (background jobs and the admin are not counted)."""
    try: return session.get("uid") if has_request_context() and not is_admin() else None
    except Exception: return None

def ai(prompt, tokens=6000, images=None, clean_out=True, effort="low", task=None):
    """Every text/vision AI call goes through the gateway: model choice by task, automatic fallback, limits and usage tracking.
    task: simple | chat | summary | general (default) | notes | reasoning. Photos always use the vision models."""
    content = prompt
    if images: content = [{"type": "text", "text": prompt}] + [{"type": "image_url", "image_url": {"url": u}} for u in images]
    r = gw.chat([{"role": "system", "content": "You are a warm, expert tutor and coach. When JSON is requested reply with valid JSON only, no markdown fences."},
                 {"role": "user", "content": content}],
                task=("id" if images else "id_text") if task == "id" else "vision" if images else (task or "general"), max_tokens=tokens + 4000, temperature=0.3 if images else 0.4,
                effort=effort, timeout=140, user_id=_ai_uid())
    return clean(r["text"]) if clean_out else r["text"]
def aj(prompt, tokens=6000, images=None, effort="low", task=None):
    return deep_clean(json.loads(re.search(r"[\[{].*[\]}]", ai(prompt, tokens, images, clean_out=False, effort=effort, task=task), re.S).group(0), strict=False))

def search_ai(prompt, max_tokens, timeout, accept=None, D=None, temperature=0.2):
    """Web search through the gateway: search models first, then gpt-oss with Groq's browser tool. Returns the raw message or None."""
    try:
        r = gw.chat([{"role": "user", "content": prompt}], task="search", temperature=temperature, max_tokens=max_tokens, timeout=timeout,
                    search_fallback=True, accept=accept)
        if D is not None: D.append(f"{r['provider']}/{r['model']}: HTTP 200")
        return r["message"]
    except Exception as e:
        if D is not None: D.append("search failed: " + str(e)[:160])
        print("search error", str(e)[:120]); return None

def search_hits(msg, limit=3000):
    """Pages the search tool really opened (Groq returns them in `executed_tools`)."""
    out = []
    for ex_ in ((msg or {}).get("executed_tools") or []):
        for x in ((ex_.get("search_results") or {}).get("results") or []):
            if isinstance(x, dict) and x.get("url"):
                out.append(dict(title=clean(str(x.get("title") or x["url"]))[:140], url=x["url"], notes=clean(str(x.get("content") or ""))[:limit]))
    return out

def research(subject, exam="", note=""):
    """Search the web (Groq built-in search, same API key) for important topics + frequently asked questions.
    Returns a short plain-text brief. Never raises: if search fails the app simply continues without it."""
    k = os.getenv("GROQ_API_KEY")
    if not k: return ""
    prompt = f"""Use web search. Subject / goal: '{subject}' ({exam or 'general learning'}), for a student in India. {('Syllabus notes: ' + note[:1200]) if note else ''}
Find and write, from what you find online:
1) IMPORTANT TOPICS: the topics that matter most, each with a short reason (how often asked, real use).
2) FREQUENTLY ASKED QUESTIONS: 8 to 12 real questions or problem types that commonly appear in university exams, competitive exams or job interviews on this subject.
3) REAL-WORLD USE: 2 or 3 real examples of how this is used in industry or daily life today.
Plain text only, short lines, no tables, no markdown, under 450 words. End with one line 'Sources:' followed by up to 5 website names."""
    msg = search_ai(prompt, 3000, 55, accept=lambda m_: len(clean(m_.get("content") or "")) > 80, temperature=0.3)
    t = clean((msg or {}).get("content") or "")
    return t[:5000] if len(t) > 80 else ""

# ---------------- professor notes: search the web -> verify with Groq -> final handwritten notes ----------------
import ipaddress, socket
def safe_url(u):
    """Only plain public http(s) pages: the model's links are checked before our server touches them."""
    try:
        p = urlparse(u)
        if p.scheme not in ("http", "https") or not p.hostname or "." not in p.hostname or p.hostname.lower() == "localhost": return False
        for ai_ in socket.getaddrinfo(p.hostname, None):
            ip = ipaddress.ip_address(ai_[4][0])
            if ip.version == 6 and ip in ipaddress.ip_network("64:ff9b::/96"): ip = ipaddress.ip_address(int(ip) & 0xFFFFFFFF)      # NAT64 networks wrap the IPv4 address: judge the real one
            if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast: return False
        return True
    except Exception: return False

def link_alive(url):
    """Drop links the AI made up: a real page answers (403/429 still means the site exists; 404 or no answer means it does not)."""
    if not safe_url(url): return False
    h = {"User-Agent": "Mozilla/5.0 (GrowthPulse notes checker)"}
    try:
        r = requests.head(url, headers=h, timeout=6, allow_redirects=True)
        if r.status_code in (403, 405, 429, 501) or r.status_code >= 500:
            r = requests.get(url, headers=h, timeout=8, stream=True, allow_redirects=True); r.close()
        return r.status_code < 400 or r.status_code in (401, 403, 429)
    except Exception: return False

def trust_of(url):
    h = (urlparse(url).hostname or "").lower()
    if re.search(r"\.(edu|ac\.[a-z]{2}|edu\.[a-z]{2})$", h): return "university"
    if re.search(r"nptel|swayam|ocw\.|opencourseware|openstax|khanacademy", h): return "open course"
    return "web"

def parse_sources(text):
    out = []
    for blk in re.split(r"\n\s*-{3,}\s*(?:\n|$)", text or ""):
        t = re.search(r"SOURCE:\s*(.+)", blk); u = re.search(r"URL:\s*<?(https?://[^\s>]+)", blk)
        if not (t and u): continue
        by = re.search(r"POSTED BY:\s*(.+)", blk); why = re.search(r"WHY TRUSTED:\s*(.+)", blk); n = re.search(r"NOTES:\s*(.*)", blk, re.S)
        out.append(dict(title=clean(t.group(1))[:140], url=u.group(1).rstrip(").,;"), by=clean(by.group(1))[:100] if by else "",
                        why=clean(why.group(1))[:160] if why else "", notes=clean(n.group(1))[:2600] if n else ""))
    return out[:6]

def find_notes(subject, course_name, exam, topic_names, concern="", dbg=None, use_cache=True):
    """Step 1: web search for well-regarded lecture notes that professors / universities posted. Returns (sources, raw_text). Never raises.
    Results are cached 14 days per subject+course, so 100 students of one class cost ONE search. `dbg` (a list) collects what happened."""
    D = dbg if dbg is not None else []
    k = os.getenv("GROQ_API_KEY")
    if not k: D.append("GROQ_API_KEY is not set"); return [], ""
    ckey = hashlib.sha1(f"{subject.lower().strip()}|{(course_name or '').lower().strip()}|{exam}".encode()).hexdigest()
    if use_cache:
        try:
            row = q("select sources,raw from notes_cache where key=? and created > localtimestamp - interval '14 days'", (ckey,), one=True)
            if row: D.append("served from cache (searched earlier for this subject)"); return json.loads(row["sources"]), row["raw"]
        except Exception as e: D.append("cache read failed: " + str(e)[:100])
    prompt = f"""Use web search. Find the best and most trusted LECTURE NOTES / STUDY NOTES for the subject '{subject}' ({course_name or 'college course'}, {exam}) that were written or posted by PROFESSORS or lecturers: university course pages and PDFs (.edu, .ac.in, .ac.uk), NPTEL, MIT OpenCourseWare, IIT / NIT / university departments and similar. Prefer notes that are highly rated, widely recommended or widely used by students and teachers.
Topics the student needs: {', '.join(topic_names)[:1200] or subject}.
{('The student says: ' + concern[:300]) if concern else ''}
Give 6 different sources (at least 3 if they exist), from different universities or professors so they can be compared. Each exactly in this format:
SOURCE: title of the notes
URL: the full real web address you found
POSTED BY: professor or university
WHY TRUSTED: one short line (official course page, widely recommended, ...)
NOTES: the important definitions, formulas, steps and examples from that source, 10 to 25 short lines
---
Only list pages you really found; never guess a link. If you found no professor notes write only NONE. Plain text, no markdown."""
    msg = search_ai(prompt, 4000, 60, accept=lambda m_: bool(parse_sources(m_.get("content") or "") or search_hits(m_)), D=D)
    srcs = parse_sources((msg or {}).get("content") or "")
    hits = [dict(h, by="", why="found by web search", notes=h["notes"][:2200]) for h in search_hits(msg)]     # pages the search tool really opened
    D.append(f"{len(srcs)} sources in the answer, {len(hits)} pages opened by the search tool")
    known = {s["url"] for s in srcs}
    cand = srcs + [h for h in hits if h["url"] not in known][:4 if srcs else 6]
    if not cand: D.append("no candidate pages at all"); return [], ""
    with ThreadPoolExecutor(6) as ex: alive = list(ex.map(lambda s: link_alive(s["url"]), cand))
    for s_, ok_ in zip(cand, alive): D.append(("LIVE  " if ok_ else "DEAD  (dropped) ") + s_["url"])
    cand = [dict(s, trust=trust_of(s["url"])) for s, ok in zip(cand, alive) if ok]
    order = {"university": 0, "open course": 1, "web": 2}
    cand = sorted(cand, key=lambda s: order[s["trust"]])[:6]     # six sources at most, professor / university pages first
    raw = "\n---\n".join(f"SOURCE {i}: {s['title']} ({s['by'] or s['trust']}) {s['url']}\n{s['notes']}" for i, s in enumerate(cand, 1) if s["notes"])[:11000]
    out = [{k_: s[k_] for k_ in ("title", "url", "by", "why", "trust")} for s in cand]
    if out and use_cache:
        try: q("insert into notes_cache(key,sources,raw) values(?,?,?) on conflict(key) do update set sources=excluded.sources, raw=excluded.raw, created=localtimestamp", (ckey, json.dumps(out), raw))
        except Exception as e: D.append("cache write failed: " + str(e)[:100])
    return out, raw

# ---------------- previous-year questions: search 4+ different websites -> merge -> use in tests ----------------
def parse_pyq_sources(text):
    out = []
    for blk in re.split(r"\n\s*-{3,}\s*(?:\n|$)", text or ""):
        t = re.search(r"SOURCE:\s*(.+)", blk); u = re.search(r"URL:\s*<?(https?://[^\s>]+)", blk)
        if not (t and u): continue
        y = re.search(r"YEAR:\s*(.+)", blk); ty = re.search(r"TYPE:\s*(.+)", blk); qs = re.search(r"QUESTIONS:\s*(.*)", blk, re.S)
        out.append(dict(title=clean(t.group(1))[:140], url=u.group(1).rstrip(").,;"), year=clean(y.group(1))[:40] if y else "", kind=clean(ty.group(1))[:30] if ty else "", notes=clean(qs.group(1))[:3500] if qs else ""))
    return out[:8]

def find_pyq(subject, course_name, exam, dbg=None, use_cache=True):
    """Web search for real previous-year question papers on several DIFFERENT websites. Returns (sources, raw_text). Never raises."""
    D = dbg if dbg is not None else []
    k = os.getenv("GROQ_API_KEY")
    if not k: D.append("GROQ_API_KEY is not set"); return [], ""
    ckey = "pyq|" + hashlib.sha1(f"{subject.lower().strip()}|{(course_name or '').lower().strip()}".encode()).hexdigest()
    if use_cache:
        try:
            row = q("select sources,raw from notes_cache where key=? and created > localtimestamp - interval '14 days'", (ckey,), one=True)
            if row: D.append("served from cache (searched earlier for this subject)"); return json.loads(row["sources"]), row["raw"]
        except Exception as e: D.append("cache read failed: " + str(e)[:100])
    prompt = f"""Use web search. Find PREVIOUS YEAR QUESTION PAPERS (past exam papers) for the subject '{subject}' ({course_name or 'college course'}, {exam}), from the last 10 years.
Search at least 4 DIFFERENT websites of different kinds: the university or college exam page, university or board question-paper archives, question-paper portals that collect old papers, and student study sites. Use a different website for each source.
For each website write exactly:
SOURCE: title of the page
URL: the full real web address you found
YEAR: exam year(s) shown on the page, or unknown
TYPE: university or portal or study site or other
QUESTIONS: the real questions copied from that page, one per line, up to 20
---
Only pages you really opened; never invent a question, year or link. If you found nothing write only NONE. Plain text, no markdown."""
    # a model that names fewer than 3 websites is not good enough: the gateway tries the next one and keeps the best answer if none is
    msg = search_ai(prompt, 4500, 60, accept=lambda m_: len(parse_pyq_sources(m_.get("content") or "")) >= 3, D=D)
    srcs = parse_pyq_sources((msg or {}).get("content") or "")
    hits = [dict(h, year="", kind="") for h in search_hits(msg)]
    D.append(f"{len(srcs)} websites in the answer, {len(hits)} pages opened by the search tool")
    known = {x["url"] for x in srcs}
    cand = srcs + [h for h in hits if h["url"] not in known][:6]
    if not cand: D.append("no candidate pages at all"); return [], ""
    with ThreadPoolExecutor(6) as ex: alive = list(ex.map(lambda x: link_alive(x["url"]), cand))
    for x, ok_ in zip(cand, alive): D.append(("LIVE  " if ok_ else "DEAD  (dropped) ") + x["url"])
    cand = [dict(x, trust=trust_of(x["url"])) for x, ok in zip(cand, alive) if ok]
    seen = set(); uniq = []
    for x in sorted(cand, key=lambda x: {"university": 0, "open course": 1, "web": 2}[x["trust"]]):     # one page per website, so the sources are really different sites
        h = (urlparse(x["url"]).hostname or "").lower().removeprefix("www.")
        if h not in seen: seen.add(h); uniq.append(x)
    cand = uniq[:6]
    raw = "\n---\n".join(f"SOURCE {i}: {x['title']} ({x['kind'] or x['trust']}, {x['year'] or 'year unknown'}) {x['url']}\n{x['notes']}" for i, x in enumerate(cand, 1) if x["notes"])[:14000]
    out = [{k_: x.get(k_, "") for k_ in ("title", "url", "year", "kind", "trust")} for x in cand]
    D.append(f"{len(out)} different websites kept")
    if out and use_cache:
        try: q("insert into notes_cache(key,sources,raw) values(?,?,?) on conflict(key) do update set sources=excluded.sources, raw=excluded.raw, created=localtimestamp", (ckey, json.dumps(out), raw))
        except Exception as e: D.append("cache write failed: " + str(e)[:100])
    return out, raw

def build_pyq(track, title, course_name, exam, topics, papers="", found=None):
    """Search (unless `found`) -> Groq merges the pages into one list of REAL distinct questions, with year and the sites each came from. Returns (pyq_json, meta_json); ('','') on failure."""
    if track != "college": return "", ""
    try:
        sources, raw = found if found is not None else find_pyq(title, course_name, exam)
        up = (papers or "").strip()
        if not raw and not up: return "", json.dumps(dict(status="none", sources=[], count=0, date=time.strftime("%d %b %Y")))
        names = [str(t.get("name", "")) for t in topics if isinstance(t, dict)][:25]
        data = aj(f"""You are collecting PREVIOUS YEAR EXAM QUESTIONS for '{title}' ({course_name or 'college course'}, {exam}).
Below are texts copied from {len(sources)} different web pages (numbered SOURCE 1, 2, ...){' and papers uploaded by the student (call them source 0)' if up else ''}.
TEXT FROM THE PAGES:
{raw[:11000] or '(none)'}
{('UPLOADED PAPERS (source 0):' + chr(10) + up[:5000]) if up else ''}
TASK: list every distinct real exam question that appears in this text. Merge duplicates and near-duplicates into one (keep the clearest wording, fix only typos, never change the meaning). For each give "q", "year" (only if the text states it, else ""), "topic" (the closest of these syllabus topics: {json.dumps(names)}), "marks" (only if stated, else ""), "src" (numbers of the sources it appears in).
NEVER invent a question, year or source that is not in the text. Skip headings, instructions and anything that is not a question.
Return JSON list only, at most 60 items, questions found in more sources first: [{{"q":"","year":"","topic":"","marks":"","src":[1]}}]""", 6500, effort="medium")
        if isinstance(data, dict): data = next((v for v in data.values() if isinstance(v, list)), [])
        items = []
        for x in data:
            if not isinstance(x, dict) or len(str(x.get("q", "")).strip()) < 12: continue
            nums = sorted({int(n) for n in (x.get("src") or []) if str(n).isdigit() and 0 <= int(n) <= len(sources)})
            items.append(dict(id=len(items) + 1, q=str(x["q"]).strip()[:600], year=str(x.get("year") or "").strip()[:12], topic=str(x.get("topic") or "General").strip()[:60] or "General",
                              marks=str(x.get("marks") or "").strip()[:10], src=nums, freq=max(1, len(nums))))
        items = items[:60]
        meta = dict(status="found" if items else "none", sources=sources, count=len(items), date=time.strftime("%d %b %Y"), uploaded=bool(up))
        return (json.dumps(items) if items else ""), json.dumps(meta)
    except Exception as e:
        print("pyq error", repr(e)[:200]); return "", ""

def pyq_list(c):
    try: return [i for i in json.loads(c.get("pyq") or "[]") if isinstance(i, dict)]
    except Exception: return []
def pyq_meta(c):
    try: return json.loads(c.get("pyq_meta") or "{}") or {}
    except Exception: return {}
def pyq_links(c, it):
    srcs = pyq_meta(c).get("sources") or []
    return [{"title": srcs[n - 1]["title"], "url": srcs[n - 1]["url"]} for n in it.get("src", []) if 1 <= n <= len(srcs)]
def pyq_pick(c, n):
    """Real previous-year questions for a test: weak topics first, then the ones asked on most websites, then the newest."""
    items = pyq_list(c); weak = {t for t, p in stats(c["id"]) if p < 70}
    return sorted(items, key=lambda i: (i["topic"] not in weak, -i.get("freq", 1), -(int(i["year"]) if str(i.get("year", "")).isdigit() else 0)))[:n]
def pyq_prompt(items):
    if not items: return "No previous-year questions could be found online, so write the questions yourself in the style of real exams."
    return "REAL PREVIOUS YEAR QUESTIONS found online (id | year | topic | question):\n" + "\n".join(f"{i['id']} | {i.get('year') or '?'} | {i['topic']} | {i['q']}" for i in items)
def pyq_tag(c, qs, items):
    """Attach year + source links to every test question that came from a previous paper."""
    byid = {i["id"]: i for i in items}
    for x in qs if isinstance(qs, list) else []:
        if not isinstance(x, dict): continue
        try: it = byid.get(int(x.get("pyq_id")))
        except (TypeError, ValueError): it = None
        if it: x["pyq"] = True; x["year"] = it.get("year", ""); x["links"] = pyq_links(c, it); x["freq"] = it.get("freq", 1)
    return qs

def verify_group(title, course_name, exam, names, raw, concern, state, level=None):
    """Step 2: Groq checks the collected notes, corrects them, adapts them to the student and writes the final handwritten notes."""
    web = raw or "(no professor notes could be fetched from the web this time: write them from your own expert knowledge and say so in 'unsure' where you are not certain)"
    return aj(f"""You are a senior professor checking study notes before they reach a student.
Subject: {title} ({exam}). Student's class/course: {course_name or 'not given'}.
STUDENT'S CONCERN AND STATE: {concern or 'none given'}. {state}
TOPICS TO WRITE (use these exact names): {json.dumps(names)}
NOTES COLLECTED FROM PROFESSORS' WEB PAGES (they can contain errors, typos or off-topic parts):
{web[:9000]}

YOUR JOB
0. COMPARE the numbered sources with each other. Trust what two or more sources agree on. Where sources disagree, decide the correct version with your own expert knowledge and report it in "corrections" (for example: "Source 2 said X, sources 1 and 3 say Y, Y is correct"). For each topic list in "sources" the numbers of the sources you really used.
1. Check every definition, formula, step and example against your own expert knowledge. Fix every mistake. Throw away anything wrong, unclear or not about the topics.
2. If the web notes miss something needed to understand the topic fully and correctly, add it. Never invent facts, numbers, names or links. If you are not sure about a line, leave it out and list it in "unsure".
3. Adapt to this student: beginner-friendly words, and extra care and examples where their concern or weak topics need it.
4. Write the final notes for every topic as neat HUMAN HANDWRITTEN class notes, complete from the basics to exam level.
{NOTE_STYLE}
{STYLE}
{MATH_STYLE}
{LEVELS.get(level, "")}
Return JSON only: {{"topics":[{{"name":"exact topic name","notes":"lines separated by newline characters ({LINES.get(level, '14 to 30')} lines)","confidence":"high or medium or low","sources":[1,2]}}],"corrections":["short sentence: what was wrong or missing in the web notes and how you fixed it"],"unsure":["point the student should confirm with their teacher"]}}""", 6500, effort="medium")

LEVELS = {"simple": "LEVEL: SIMPLE. Only the must-know points in the easiest words: definition, the key idea, one small example, one exam tip. No long derivations.",
          "detailed": "LEVEL: DETAILED. Exam-ready depth: full definitions, every formula with its meaning, step-by-step working, a solved example, applications, common mistakes and a short summary."}
LINES = {"simple": "8 to 14", "detailed": "20 to 34"}

def make_notes(title, course_name, exam, topics, concern="", state="", found=None, level=None):
    """Whole pipeline for a plan: web search (unless `found` is given) -> Groq verification. Returns (notes_json, meta_json, raw_text). Raises if nothing usable came back."""
    ts = sorted([t for t in topics if t.get("name")], key=lambda t: -int(t.get("importance", 3) or 3))[:12]
    names = [str(t["name"]) for t in ts]
    if not names: raise ValueError("no topics")
    sources, raw = found if found is not None else find_notes(title, course_name, exam, names, concern)
    groups = [names[i:i + 6] for i in range(0, len(names), 6)]
    def one(gn):
        try: return verify_group(title, course_name, exam, gn, raw, concern, state, level)
        except Exception as e: print("verify error", str(e)[:150]); return None
    with ThreadPoolExecutor(2) as ex: outs = list(ex.map(one, groups))
    items = []; corr = []; unsure = []
    for o in outs:
        if not isinstance(o, dict): continue
        for t in (o.get("topics") or []):
            if isinstance(t, dict) and str(t.get("notes", "")).strip() and len(str(t["notes"])) > 40:
                nums = [int(x) for x in (t.get("sources") or []) if str(x).isdigit() and 1 <= int(x) <= len(sources)]
                items.append(dict(name=str(t.get("name") or "").strip()[:120], notes=str(t["notes"]).strip(), confidence=str(t.get("confidence") or "medium").lower()[:8],
                                  links=[{"title": sources[n - 1]["title"], "url": sources[n - 1]["url"]} for n in sorted(set(nums))]))
        corr += [str(x) for x in (o.get("corrections") or []) if str(x).strip()]; unsure += [str(x) for x in (o.get("unsure") or []) if str(x).strip()]
    if not items: raise RuntimeError("AI returned no notes")
    meta = dict(status="verified" if sources else "ai_checked", sources=sources, compared=len(sources), corrections=corr[:12], unsure=unsure[:10], date=time.strftime("%d %b %Y"))
    return json.dumps(items), json.dumps(meta), raw

def notes_list(c):
    try: return [i for i in json.loads(c.get("notes") or "[]") if isinstance(i, dict)]
    except Exception: return []
def notes_meta(c):
    try: return json.loads(c.get("notes_meta") or "{}") or {}
    except Exception: return {}
def notes_for(c, names, limit=4500):
    """Verified notes for the given topic names (exact, contained or close matches)."""
    items = notes_list(c)
    if not items or not names: return ""
    keys = {i["name"].lower(): i for i in items}; out = []
    for n in names:
        key = str(n).lower().strip()
        it = keys.get(key) or next((v for k_, v in keys.items() if k_ and (k_ in key or key in k_)), None)
        if not it:
            m = difflib.get_close_matches(key, list(keys), n=1, cutoff=0.55); it = keys[m[0]] if m else None
        if it and it not in out: out.append(it)
    return "\n\n".join(f"[{i['name']}]\n{i['notes']}" for i in out)[:limit]
def notes_rule(c, names, limit=4500):
    t = notes_for(c, names, limit)
    return ("VERIFIED NOTES (professor notes from the web, checked and corrected; treat them as the correct facts, formulas and definitions and build on them):\n" + t) if t else ""

# ---------------- link every AI answer to what the student is studying right now ----------------
SHORT_RULE = """OVERRIDING RULE (read last, beats every rule above): first look at what the student actually asked. If they want something short (one line, only the name, only the answer, yes/no, one fact), reply with ONLY that, in one single line. In that case write NO definition, NO steps, NO example, NO diagram, NO 'Remember:' line and NO 'Link to your topic:' line. Otherwise answer fully as described above. Never invent websites, URLs, book names, authors or facts. If asked for the source or website, give only what is listed under SOURCES in the study context; if nothing is listed say: No website. These notes were written and checked by AI."""

LINK_RULE = """LINK TO THE STUDENT'S CURRENT TOPIC (very important): use the CURRENT STUDY CONTEXT above. Answer the doubt fully first. Then make it relatable to their own study: show where this doubt fits in the topic they are on now, use an example taken from that current topic, and if it touches one of their weak topics in the test analysis say so and how to improve it. After the 'Remember:' line add one last line that starts with 'Link to your topic:' and ties the answer to their current topic or weak area in one or two sentences. If the doubt is really unrelated to the current topic, answer it completely and say so honestly on that line; never force a false connection and never invent scores."""

def src_footer(u, cid=None):
    """Exact links the answer's study material came from (taken from the saved notes, never written by the AI)."""
    if not u or is_faculty(u): return ""
    cid = cid or u.get("cur_cid")
    c = q("select notes_meta from courses where id=? and user_id=?", (cid, u["id"]), one=True) if cid else None
    if not c: return ""
    srcs = notes_meta(c).get("sources") or []
    if not srcs: return "\n\nSources used: none. These notes were written and checked by AI, no website."
    return "\n\nSources used:\n" + "\n".join(f"{i}. {x.get('title', '')[:80]} - {x.get('url', '')}" for i, x in enumerate(srcs[:5], 1))

def touch(c, n=None):
    """Remember which course/day the student is on, so doubts asked anywhere in the app can be linked to it."""
    u = me()
    if not u or is_faculty(u): return
    day = n if n is not None else (u.get("cur_day") if u.get("cur_cid") == c["id"] else None)
    if u.get("cur_cid") != c["id"] or u.get("cur_day") != day:
        q("update users set cur_cid=?, cur_day=? where id=?", (c["id"], day, u["id"])); g.u = dict(u, cur_cid=c["id"], cur_day=day)

def focus_ctx(u, cid=None, day=None):
    if not u or is_faculty(u): return ""
    cid = cid or u.get("cur_cid")
    if not cid: return ""
    c = q("select * from courses where id=? and user_id=?", (cid, u["id"]), one=True)
    if not c: return ""
    try: plan = json.loads(c["plan"] or "[]")
    except Exception: plan = []
    done = {r["day"] for r in q("select day from progress where course_id=?", (cid,))}
    day = day or (u.get("cur_day") if u.get("cur_cid") == cid else None) or next((int(d["day"]) for d in plan if int(d["day"]) not in done), None)
    d = next((x for x in plan if int(x.get("day", 0)) == day), None) if day else None
    focus = [str(x) for x in (d or {}).get("focus", [])]
    st = stats(cid); weak = [f"{t} ({p}%)" for t, p in st if p < 70][:5]; strong = [f"{t} ({p}%)" for t, p in st[::-1] if p >= 70][:3]
    cls = class_of(u)
    p = [f"CURRENT STUDY CONTEXT: the student is studying '{c['title']}' ({c['exam']})" + (f" in {cls['course']}" if cls else "")
         + (f", now on Day {day} of {len(plan)}, today's topics: {', '.join(focus)}" if focus else "") + f". Days completed: {len(done)} of {len(plan)}."]
    p.append(("Test analysis, topic-wise: weak topics: " + (", ".join(weak) or "none") + ". Strong topics: " + (", ".join(strong) or "none") + ".") if st else "No test taken yet, so there is no test analysis.")
    if (c.get("coach") or "").strip(): p.append("Latest coach analysis of this student: " + c["coach"][:700])
    names = focus or [t.get("name", "") for t in json.loads(c["topics"] or "[]")[:3]]
    nt = notes_rule(c, names, 2500)
    if nt: p.append(nt)
    srcs = notes_meta(c).get("sources") or []
    p.append("SOURCES of the verified notes (the only real ones): " + ("; ".join(f"{x.get('title','')} - {x.get('url','')}" for x in srcs[:5]) if srcs else "none (the notes were written and checked by AI, no website)"))
    return "\n".join(p)

def images_from(files):
    """Handwritten photos -> (list of data-URLs, error). Resized so phone photos stay small."""
    out = []
    for fs in files:
        if not fs or not fs.filename: continue
        if not fs.filename.lower().endswith((".png", ".jpg", ".jpeg", ".webp")):
            return [], "Please upload handwritten work as an image (PNG, JPG or WEBP)."
        raw = fs.read(); mime = "image/jpeg"
        try:
            from PIL import Image, ImageOps
            im = ImageOps.exif_transpose(Image.open(io.BytesIO(raw))).convert("RGB"); im.thumbnail((1800, 1800))
            b = io.BytesIO(); im.save(b, "JPEG", quality=85); raw = b.getvalue()
        except Exception:
            return [], "That file is not a readable image. Please upload a PNG, JPG or WEBP photo."
        if len(raw) > 3_500_000: return [], "That photo is too large. Please upload a smaller image."
        out.append(f"data:{mime};base64," + base64.b64encode(raw).decode())
    return out[:3], None

def stats(cid):
    rows = q("select topic,sum(correct) c,sum(total) t from results where course_id=? group by topic", (cid,))
    return sorted([(r["topic"], int(round(100 * float(r["c"]) / float(r["t"])))) for r in rows if r["t"]], key=lambda x: x[1])
def mind(uid, cid=None):
    c = q("select mood from checkins where user_id=? order by id desc limit 1", (uid,), one=True)
    s = "Student's latest mood: %s." % (c["mood"] if c else "unknown")
    if cid:
        w = stats(cid)[:4]
        if w: s += " Weak topics: " + ", ".join(f"{t} ({p}%)" for t, p in w) + "."
    return s
