"""Languages of the faculty pages: English, Telugu, Hindi and Tenglish (Telugu and English mixed, in English letters).

One system for everything: the English sentence is the key, lang_faculty.txt holds the three translations, one sentence per line:
    English || Telugu || Hindi || Tenglish
{n}-style words in curly brackets are filled in by the page. To correct a translation, edit that file and restart the app.

    t("Save")                      text in a template or in Python
    tr("Save")                     the same, for base.html and _bot.html: some pages have their own variable called t
    tn(5, "student", "students")   "5 students"
    tm(message)                    a finished message (flash or notification): also finds sentences with {..} parts
    tdate(date, "%d %b")           date with the month name in the chosen language

Only the faculty side is translated (is_fac_ui). Students and the admin always get the English text unchanged. The choice is kept in a cookie for a year,
so it stays when the teacher moves to another page, logs out or comes back tomorrow. What people typed themselves is never translated."""
import os, re
from urllib.parse import urlparse
from flask import g, redirect, request, session, url_for

LANGS = [("en", "English", "EN"), ("te", "తెలుగు", "తె"), ("hi", "हिन्दी", "हि"), ("tg", "Tenglish", "TG")]
CODES = tuple(c for c, _, _ in LANGS)
HTML_LANG = {"en": "en", "te": "te", "hi": "hi", "tg": "te-Latn"}
COOKIE = "gp_lang"
T, _PAT, missing = {}, [], set()      # missing: sentences asked for without a translation (the tests read it)
MONTHS = dict(Jan=("జన", "जन"), Feb=("ఫిబ్ర", "फ़र"), Mar=("మార్చి", "मार्च"), Apr=("ఏప్రి", "अप्रैल"), May=("మే", "मई"), Jun=("జూన్", "जून"), Jul=("జూలై", "जुल"),
              Aug=("ఆగ", "अग"), Sep=("సెప్టెం", "सित"), Oct=("అక్టో", "अक्टू"), Nov=("నవం", "नव"), Dec=("డిసెం", "दिस"))
_PH = re.compile(r"\{(\w+)\}")

def load(path=None):
    T.clear(); _PAT.clear()
    with open(path or os.path.join(os.path.dirname(os.path.abspath(__file__)), "lang_faculty.txt"), encoding="utf-8") as f:
        for line in f:
            p = [x.strip() for x in line.rstrip("\n").split("||")]
            if len(p) == 4 and p[0] and not p[0].startswith("#"): T[p[0]] = dict(te=p[1], hi=p[2], tg=p[3])
    for k in T:
        if _PH.search(k):
            rx = "".join("(?P<%s>.+?)" % x if i % 2 else re.escape(x) for i, x in enumerate(_PH.split(k)))
            _PAT.append((re.compile(rx, re.S), k))
    _PAT.sort(key=lambda x: -len(_PH.sub("", x[1])))      # the most exact sentence wins

H = None
def is_fac_ui():
    """True on every page a faculty member sees, also before login and while the authenticator code is asked."""
    if "fac_ui" not in g:
        u = H.me(); ep = request.endpoint or ""
        if u: g.fac_ui = H.is_faculty(u)
        elif ep in ("flogin", "fregister"): g.fac_ui = True
        elif ep == "login_code": p = H.pre(); g.fac_ui = bool(p and p.get("role") == "faculty")
        else: g.fac_ui = False
    return g.fac_ui

def lang():
    if not is_fac_ui(): return "en"
    c = request.cookies.get(COOKIE, "en"); return c if c in CODES else "en"

def _fill(s, kw): return _PH.sub(lambda m: str(kw.get(m.group(1), m.group(0))), s) if kw else s
def t(s, **kw):
    s = str(s); l = lang()
    if l != "en":
        r = T.get(s)
        if r: s = r[l]
        elif re.search(r"[A-Za-z]{2}", s): missing.add(s)
    return _fill(s, kw)
def tn(n, one, many): return t("{n} " + (one if n == 1 else many), n=n)

def tm(msg):
    msg = str(msg); l = lang()
    if l == "en" or not msg: return msg
    if msg in T: return T[msg][l]
    for rx, k in _PAT:
        m = rx.fullmatch(msg)
        if m: return _fill(T[k][l], m.groupdict())
    parts = re.split(r"(?<=[.!])\s+", msg)      # two sentences put together by the app
    if len(parts) > 1 and all(x in T or any(rx.fullmatch(x) for rx, _ in _PAT) for x in parts): return " ".join(tm(x) for x in parts)
    missing.add(msg); return msg

def tdate(d, fmt):
    s = d.strftime(fmt); l = lang()
    return re.sub(r"\b(%s)\b" % "|".join(MONTHS), lambda m: MONTHS[m.group(1)][0 if l == "te" else 1], s) if l in ("te", "hi") else s

def _local(p):
    p = p or ""; u = urlparse(p)
    return p if p.startswith("/") and not p.startswith("//") and "\\" not in p and not u.scheme and not u.netloc else "/"

def _here():
    """Where the language buttons come back to. A page that was the answer to a sent form cannot be opened again by its address, so its parent is used."""
    if request.method == "GET": return request.full_path.rstrip("?")
    ep = request.endpoint or ""
    if ep.startswith("faculty_syllabus"): return url_for("faculty_syllabus")
    if ep == "faculty_practice_edit": return url_for("faculty_practice_set", **(request.view_args or {}))
    return request.full_path.rstrip("?") if ep in ("flogin", "fregister", "login_code") else url_for("faculty_home")

# ---------------- wording for the scripts in static/ (they read window.L10N) ----------------
JS = ["Uploading", "Uploaded. Please wait…", "The upload was interrupted. Check your connection and try again.", "The file is too large.", "Too many requests. Wait a minute and try again.",
      "Something went wrong. Please try again.", "Choose a smaller file. The limit is", "Listen", "Stop", "Opening the file…", "The file could not be opened. It may have been deleted already.", "Page", "Copied",
      "Only the text of this file is shown here. Pictures and layout are in the original file.", "This type of file cannot be shown here. You can download it.", "Reading your card…", "We could not read this card automatically. Please type your details; your card will still be checked.",
      "Filled in from your card. Check every field and correct anything that is wrong.", "Many cards were read from this network. Please fill in the form yourself; you can still submit it.",
      "That image could not be opened. Please upload a clear JPG or PNG photo.",
      "The card could not be read right now. Please type your details; you can still submit."]

def register(app, helpers):
    global H; H = helpers; load()
    app.jinja_env.globals.update(t=t, tr=t, tn=tn, tm=tm, tdate=tdate)

    @app.context_processor
    def _ctx():
        fac = is_fac_ui()
        return dict(fac_ui=fac, lang=lang(), LANGS=LANGS, html_lang=HTML_LANG[lang()], lang_back=_here() if fac else "/", js_words={s: t(s) for s in JS} if fac else {})

    @app.route("/lang/<code>")
    def set_lang(code):
        r = redirect(_local(request.args.get("next")))
        if code in CODES: r.set_cookie(COOKIE, code, max_age=365 * 86400, samesite="Lax", path="/", secure=bool(app.config.get("SESSION_COOKIE_SECURE")))
        return r
