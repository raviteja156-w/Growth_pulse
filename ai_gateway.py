"""Central AI gateway: every AI call in the app goes through `chat()`.

What it does
- Model registry kept in the `ai_models` table (seeded with defaults, editable by the admin: enable/disable, reorder, add models).
- Task routing: small models for simple work, large models only where they are needed.
- Automatic fallback on 429 / quota / 5xx / unknown model / connection failure, with a per-model circuit breaker
  and a short provider-wide back-off after a 429 (models of one provider usually share organisation limits).
- A READ TIMEOUT IS NEVER RE-SENT: the provider may still finish the first request and use tokens.
- Global daily token budget, per-user daily request limit, global concurrency limit.
- Usage aggregated per day / model / task in `ai_usage` (one small row per combination, no per-request log).
- Shared answer cache (`ai_answers`): exact -> normalised -> fuzzy match within one scope + subject.

Only providers whose API key is set are ever called, so nothing paid is used by accident.
The module has no Flask dependency: the app passes its SQL helper to `configure()`.
"""
import os, re, time, json, random, hashlib, threading, datetime
import requests

PROVIDERS = {   # OpenAI-compatible chat endpoints. A provider is used only when its key env var is set.
    "groq":       ("https://api.groq.com/openai/v1", "GROQ_API_KEY"),
    "openrouter": ("https://openrouter.ai/api/v1", "OPENROUTER_API_KEY"),
    "cerebras":   ("https://api.cerebras.ai/v1", "CEREBRAS_API_KEY"),
    "gemini":     ("https://generativelanguage.googleapis.com/v1beta/openai", "GEMINI_API_KEY"),
}

# provider, model, tier, priority, enabled, ctx tokens. Tiers: large, medium, small, search, vision.
DEFAULT_MODELS = [
    ("groq", "openai/gpt-oss-120b", "large", 10, True, 131072),
    ("groq", "openai/gpt-oss-20b", "medium", 20, True, 131072),
    ("groq", "llama-3.3-70b-versatile", "medium", 30, True, 131072),
    ("groq", "llama-3.1-8b-instant", "small", 40, True, 131072),
    ("groq", "groq/compound", "search", 10, True, 131072),
    ("groq", "groq/compound-mini", "search", 20, True, 131072),
    ("groq", "qwen/qwen3.8-27b", "vision", 10, True, 131072),
    ("groq", "qwen/qwen3.6-27b", "vision", 20, True, 131072),
    ("groq", "meta-llama/llama-4-maverick-17b-128e-instruct", "vision", 30, True, 131072),
    # Other free tiers: added switched OFF. The admin turns them on after setting the key (and checking the model id is current).
    ("openrouter", "openai/gpt-oss-120b:free", "large", 50, False, 131072),
    ("openrouter", "openai/gpt-oss-20b:free", "medium", 60, False, 131072),
    ("cerebras", "gpt-oss-120b", "large", 40, False, 65536),
    ("gemini", "gemini-2.5-flash", "medium", 70, False, 1000000),
]

# Which tiers a task tries, in order. Inside a tier the admin's priority decides.
ROUTES = {
    "simple":    ["small", "medium", "large"],
    "chat":      ["medium", "large", "small"],
    "summary":   ["medium", "small", "large"],
    "general":   ["large", "medium", "small"],
    "notes":     ["large", "medium"],
    "reasoning": ["large", "medium"],
    "search":    ["search"],
    "vision":    ["vision"],
}

SCHEMA = [
    """create table if not exists ai_models(id serial primary key, provider text not null, model text not null, tier text not null default 'medium',
       priority integer default 50, enabled boolean default true, available boolean default true, ctx integer default 0,
       rpm integer default 0, tpm integer default 0, quota text default '', last_ok timestamp, last_fail timestamp, last_error text default '',
       cooldown_until timestamp, unique(provider, model))""",
    """create table if not exists ai_usage(day date not null default current_date, provider text not null, model text not null, task text not null,
       ok integer default 0, fail integer default 0, fallback integer default 0, tokens_in bigint default 0, tokens_out bigint default 0,
       primary key(day, provider, model, task))""",
    "create table if not exists ai_cache_stats(day date not null default current_date, scope text not null, hits integer default 0, misses integer default 0, primary key(day, scope))",
    "create table if not exists ai_user_day(user_id integer not null, day date not null default current_date, n integer default 0, primary key(user_id, day))",
    """create table if not exists ai_answers(id serial primary key, scope text not null, subject text not null default '', qkey text not null,
       ver text not null default '', question text not null, answer text not null, model text default '', status text default 'auto',
       hits integer default 0, created timestamp default current_timestamp, expires timestamp, unique(scope, subject, qkey, ver))""",
    "create index if not exists i_ai_answers_ss on ai_answers(scope, subject)",
]


class AIError(RuntimeError):
    """Base class. `str(e)` is always safe to show to a student."""
class AIBusy(AIError): pass
class AILimit(AIError): pass
class AIUnavailable(AIError): pass

UNAVAILABLE_MSG = ("The AI assistant is resting right now (free daily limits reached or the AI services are down). "
                   "Your saved notes, faculty materials, quizzes and every other feature still work. Please try the AI again later.")

_q = None
_lock = threading.Lock()
_sem = threading.BoundedSemaphore(int(os.getenv("AI_CONCURRENCY", "6")))
_state = {}            # model id -> {"fails": n, "open_until": ts}
_provider_wait = {}    # provider -> ts until which we hold back after a 429
_reg = {"t": 0, "rows": []}
_cfg = {"t": 0, "v": {}}
_tokens = {"day": None, "used": 0, "t": 0}
_lastok_write = {}


def configure(q):
    """Give the gateway the app's SQL helper (`q(sql, args, one=False)` with ? placeholders)."""
    global _q
    _q = q


def init():
    for s in SCHEMA: _q(s)
    for prov, model, tier, prio, en, ctx in DEFAULT_MODELS:
        _q("insert into ai_models(provider,model,tier,priority,enabled,ctx) values(?,?,?,?,?,?) on conflict(provider,model) do nothing", (prov, model, tier, prio, en, ctx))
    for env, tier in (("AI_MODEL", "large"), ("SEARCH_MODEL", "search"), ("VISION_MODEL", "vision")):   # old env settings stay honoured
        m = (os.getenv(env) or "").strip()
        if m: _q("insert into ai_models(provider,model,tier,priority,enabled) values('groq',?,?,5,true) on conflict(provider,model) do update set priority=least(ai_models.priority,5)", (m, tier))


# ---------------- settings (admin-editable, kept in the app's `settings` table) ----------------
DEFAULT_SETTINGS = {"ai_daily_tokens": "2000000", "ai_user_daily": "40", "ai_cache_days": "90", "ai_cache_fuzzy": "1"}

def setting(key):
    now = time.time()
    if now - _cfg["t"] > 60:
        try: _cfg["v"] = {r["key"]: r["val"] for r in _q("select key,val from settings where left(key,3)='ai_'")}
        except Exception: pass
        _cfg["t"] = now
    return _cfg["v"].get(key) or os.getenv(key.upper()) or DEFAULT_SETTINGS.get(key, "")

def setting_int(key):
    try: return int(float(setting(key)))
    except Exception: return int(DEFAULT_SETTINGS.get(key, "0") or 0)

def save_setting(key, val):
    _q("insert into settings(key,val) values(?,?) on conflict(key) do update set val=excluded.val", (key, str(val)))
    _cfg["t"] = 0


# ---------------- registry ----------------
def registry(fresh=False):
    now = time.time()
    if fresh or now - _reg["t"] > 30:
        try: _reg["rows"] = [dict(r) for r in _q("select *, coalesce(cooldown_until > localtimestamp, false) as db_cooling from ai_models order by tier, priority, id")]
        except Exception as e: print("ai registry read failed", str(e)[:120])
        _reg["t"] = now
    return _reg["rows"]

def key_for(provider):
    p = PROVIDERS.get(provider)
    return (os.getenv(p[1]) or "").strip() if p else ""

def candidates(task):
    rows = [r for r in registry() if r["enabled"] and r["available"] and key_for(r["provider"])]
    out = []
    for tier in ROUTES.get(task, ROUTES["general"]):
        out += sorted([r for r in rows if r["tier"] == tier], key=lambda r: (r["priority"], r["id"]))
    return out

def _open(m):
    s = _state.get(m["id"])
    if s and s["open_until"] > time.time(): return True
    return bool(m.get("db_cooling")) and m["id"] not in _state      # cooldown set before a restart (database time, so no clock mix-ups)

def _trip(m, seconds, err):
    s = _state.setdefault(m["id"], {"fails": 0, "open_until": 0})
    s["fails"] += 1; s["open_until"] = time.time() + seconds
    try:
        _q("update ai_models set last_fail=localtimestamp, last_error=?, cooldown_until=localtimestamp + (? * interval '1 second') where id=?", (err[:300], int(seconds), m["id"]))
    except Exception: pass
    _reg["t"] = 0

def _ok(m, headers):
    _state.pop(m["id"], None)
    quota = ", ".join(f"{k.replace('x-ratelimit-', '')}={v}" for k, v in headers.items() if k.lower().startswith("x-ratelimit-remaining"))[:200]
    now = time.time()
    if now - _lastok_write.get(m["id"], 0) > 60 or m.get("cooldown_until"):     # at most one write a minute per model
        _lastok_write[m["id"]] = now
        try: _q("update ai_models set last_ok=localtimestamp, cooldown_until=null, quota=? where id=?", (quota, m["id"]))
        except Exception: pass

def _backoff(m):
    """Exponential cool-down for repeated failures: 30s, 60s, 120s ... capped at 15 minutes, with jitter."""
    n = _state.get(m["id"], {}).get("fails", 0)
    return min(900, 30 * (2 ** n)) * random.uniform(0.9, 1.2)


# ---------------- usage + limits ----------------
def _record(m, task, ok, fallback, tin=0, tout=0):
    try:
        _q("""insert into ai_usage(day,provider,model,task,ok,fail,fallback,tokens_in,tokens_out) values(current_date,?,?,?,?,?,?,?,?)
              on conflict(day,provider,model,task) do update set ok=ai_usage.ok+excluded.ok, fail=ai_usage.fail+excluded.fail,
              fallback=ai_usage.fallback+excluded.fallback, tokens_in=ai_usage.tokens_in+excluded.tokens_in, tokens_out=ai_usage.tokens_out+excluded.tokens_out""",
           (m["provider"], m["model"], task, int(ok), int(not ok), int(fallback), int(tin), int(tout)))
    except Exception as e: print("ai usage write failed", str(e)[:100])
    if ok:
        with _lock: _tokens["used"] += int(tin) + int(tout)

def tokens_today():
    today = datetime.date.today(); now = time.time()
    if _tokens["day"] != today or now - _tokens["t"] > 120:
        try:
            r = _q("select coalesce(sum(tokens_in+tokens_out),0) n from ai_usage where day=current_date", one=True)
            _tokens.update(day=today, used=int(r["n"]), t=now)
        except Exception: pass
    return _tokens["used"]

def _check_limits(user_id):
    cap = setting_int("ai_daily_tokens")
    if cap and tokens_today() >= cap: raise AILimit(UNAVAILABLE_MSG)
    if user_id:
        per = setting_int("ai_user_daily")
        if per:
            r = _q("""insert into ai_user_day(user_id,day,n) values(?,current_date,1) on conflict(user_id,day) do update set n=ai_user_day.n+1 returning n""", (user_id,), one=True)
            if r and r["n"] > per:
                raise AILimit(f"You have used your {per} AI requests for today. Saved answers, notes and quizzes still work. The limit resets at midnight.")


# ---------------- the call ----------------
def _post(m, body, timeout):
    base = PROVIDERS[m["provider"]][0]
    h = {"Authorization": "Bearer " + key_for(m["provider"]), "Content-Type": "application/json"}
    if m["provider"] == "openrouter": h.update({"HTTP-Referer": os.getenv("SITE_URL", "https://example.org"), "X-Title": "College study app"})
    return requests.post(base + "/chat/completions", headers=h, json=body, timeout=(10, timeout))

def chat(messages, task="general", max_tokens=4000, temperature=0.4, effort="low", timeout=140, user_id=None,
         tools=None, search_fallback=False, accept=None):
    """Send one chat request, falling back across eligible models. Returns dict(text, message, model, provider, usage).
    - accept(message) -> bool: a 200 answer that fails this check moves on to the next model (used by web search).
    - search_fallback: for task='search', after the search models, try large models with Groq's browser_search tool.
    Raises AIBusy / AILimit / AIUnavailable (messages are safe to show)."""
    if _q is None: raise AIUnavailable("AI gateway is not configured")
    _check_limits(user_id)
    cands = [(m, tools) for m in candidates(task)]
    if task == "search" and search_fallback:
        cands += [(m, [{"type": "browser_search"}]) for m in candidates("reasoning") if m["provider"] == "groq" and "gpt-oss" in m["model"]]
    if not cands: raise AIUnavailable(UNAVAILABLE_MSG)
    if not _sem.acquire(timeout=int(os.getenv("AI_WAIT", "100"))):
        raise AIBusy("Many students are using the AI right now. Please try again in a minute.")
    errors = []; tried = 0; soft = None
    try:
        for m, tl in cands:
            if _open(m): errors.append(f"{m['model']}: cooling down"); continue
            pw = _provider_wait.get(m["provider"], 0) - time.time()
            if pw > 0: time.sleep(min(pw, 5))
            body = {"model": m["model"], "messages": messages, "temperature": temperature, "max_tokens": max_tokens}
            if "gpt-oss" in m["model"] and m["provider"] in ("groq", "cerebras"): body["reasoning_effort"] = effort
            if tl: body.update(tools=tl, tool_choice="required")
            for attempt in (1, 2):       # second attempt only after a short 429 on the same model
                tried += 1
                try:
                    r = _post(m, body, timeout)
                except requests.exceptions.ReadTimeout:
                    # The request reached the provider and may still complete: do NOT send it again anywhere.
                    _trip(m, 60, "read timeout"); _record(m, task, False, tried > 1)
                    raise AIUnavailable("The AI took too long to answer. Please try again in a minute.")
                except requests.exceptions.RequestException as e:      # connection never established: safe to try the next model
                    _trip(m, _backoff(m), "connection: " + str(e)[:150]); _record(m, task, False, tried > 1)
                    errors.append(f"{m['model']}: connection error"); break
                if r.status_code == 200:
                    try:
                        j = r.json(); msg = j["choices"][0]["message"]
                    except Exception:
                        _record(m, task, False, tried > 1); errors.append(f"{m['model']}: bad response"); break
                    u = j.get("usage") or {}
                    _ok(m, r.headers); _record(m, task, True, tried > 1, u.get("prompt_tokens", 0), u.get("completion_tokens", 0))
                    text = re.sub(r"<think>.*?</think>", "", msg.get("content") or "", flags=re.S).strip()
                    res = dict(text=text, message=msg, model=m["model"], provider=m["provider"], usage=u)
                    if accept and not accept(msg):
                        soft = soft or res; errors.append(f"{m['model']}: answer not usable"); break
                    return res
                txt = r.text[:300]
                _record(m, task, False, tried > 1)
                if r.status_code == 429:
                    try: ra = float(r.headers.get("retry-after", "") or 0)
                    except Exception: ra = 0
                    _provider_wait[m["provider"]] = time.time() + 3      # shared organisation limits: ease off the whole provider
                    if attempt == 1 and 0 < ra <= 8:
                        time.sleep(ra); continue
                    daily = re.search(r"per day|\bTPD\b|\bRPD\b|daily|quota", txt, re.I)
                    _trip(m, max(ra, 3600 if daily else 60), f"429 {txt}")
                    errors.append(f"{m['model']}: rate limited"); break
                if r.status_code in (404,) or (r.status_code == 400 and re.search(r"model.*(not found|decommission|does not exist|not supported)", txt, re.I)):
                    _trip(m, 6 * 3600, f"{r.status_code} {txt}")      # retired model: skip it for 6 hours, the admin sees why
                    errors.append(f"{m['model']}: model unavailable"); break
                if r.status_code in (401, 403):
                    _trip(m, 3600, f"{r.status_code} {txt}"); errors.append(f"{m['model']}: key rejected"); break
                if r.status_code == 413 or r.status_code == 400:
                    errors.append(f"{m['model']}: {r.status_code} {txt[:120]}"); break      # request problem: a different model may accept it
                _trip(m, _backoff(m), f"{r.status_code} {txt}")      # 5xx and anything else
                errors.append(f"{m['model']}: HTTP {r.status_code}"); break
    finally:
        _sem.release()
    if soft: return soft      # every model answered but none passed `accept`: the best we have is better than nothing
    print("AI gateway: all models failed:", "; ".join(errors)[:600])
    raise AIUnavailable(UNAVAILABLE_MSG)


def sync_models(provider="groq"):
    """Ask the provider which models exist now (a free metadata call, not an AI request) and mark missing ones unavailable."""
    k = key_for(provider)
    if not k: return None
    r = requests.get(PROVIDERS[provider][0] + "/models", headers={"Authorization": "Bearer " + k}, timeout=15)
    if not r.ok: return None
    live = {x["id"] for x in r.json().get("data", [])}
    if not live: return None
    for m in registry(fresh=True):
        if m["provider"] == provider:
            _q("update ai_models set available=? where id=?", (m["model"] in live, m["id"]))
    _reg["t"] = 0
    return sorted(live)


# ---------------- shared answer cache ----------------
FILLER = re.compile(r"^(please |kindly |can you |could you |pls )*(explain( me)?|define|describe|what (is|are|do you mean by)|whats|tell me about|write (a )?(short )?note on|give (me )?(an? )?(overview|explanation) of|meaning of|elaborate( on)?|discuss)\b\s*", re.I)
STOP = set("a an the of in on for to and or is are was were be by with about from as at it this that these those me my i you your please explain define describe what whats tell give write note notes short brief briefly detail detailed simple simply terms concept".split())
SOFT = {"definition", "meaning", "basics", "basic", "introduction", "intro", "overview", "example", "examples", "full", "complete", "topic", "concept", "concepts", "easy", "way", "language"}

def _stem(w):
    for suf in ("ies", "es", "s"):
        if len(w) > 4 and w.endswith(suf): return w[: -len(suf)] + ("y" if suf == "ies" else "")
    return w

def tokens(text):
    t = (text or "").lower().replace("&", " and ")
    t = FILLER.sub("", t.strip())
    return {_stem(w) for w in re.findall(r"[a-z0-9+#]+", t) if w not in STOP and len(w) > 1}

def qkey(text):
    tk = tokens(text)
    return " ".join(sorted(tk)) if tk else re.sub(r"\s+", " ", (text or "").lower().strip())[:300]

def norm_subject(*parts):
    return "|".join(re.sub(r"[^a-z0-9]+", " ", (p or "").lower()).strip() for p in parts)[:200]

def _stat(scope, hit):
    try:
        _q("insert into ai_cache_stats(day,scope,hits,misses) values(current_date,?,?,?) on conflict(day,scope) do update set hits=ai_cache_stats.hits+excluded.hits, misses=ai_cache_stats.misses+excluded.misses",
           (scope, int(hit), int(not hit)))
    except Exception: pass

def cache_get(scope, subject, question, ver=""):
    """Return a stored answer for the same (or nearly the same) question in the same scope + subject, or None.
    Never matches across subjects, and only serves answers that are not outdated, rejected or expired."""
    k = qkey(question)
    live = "status in ('auto','approved') and (expires is null or expires > localtimestamp)"
    row = _q(f"select id,answer from ai_answers where scope=? and subject=? and qkey=? and ver=? and {live}", (scope, subject, k, ver), one=True)
    if not row and setting("ai_cache_fuzzy") == "1":
        want = tokens(question)
        if len(want) >= 1:
            best = None
            for r in _q(f"select id,answer,qkey from ai_answers where scope=? and subject=? and ver=? and {live} order by hits desc, id desc limit 400", (scope, subject, ver)):
                have = set(r["qkey"].split())
                if not have: continue
                inter = want & have; diff = want ^ have
                if not inter: continue
                jac = len(inter) / len(want | have)
                # accept only near-identical questions: every differing word must be a "soft" word that does not change the meaning
                if (jac >= 0.85 or diff <= SOFT) and (inter - SOFT):
                    if not best or jac > best[0]: best = (jac, r)
            row = best[1] if best else None
    _stat(scope, bool(row))
    if row:
        try: _q("update ai_answers set hits=hits+1 where id=?", (row["id"],))
        except Exception: pass
        return row["answer"]
    return None

def cache_put(scope, subject, question, answer, ver="", model="", days=None):
    """Store one shared answer. Only call this with answers that contain NO private student information."""
    if not answer or len(answer) < 40: return
    days = setting_int("ai_cache_days") if days is None else days
    try:
        _q("""insert into ai_answers(scope,subject,qkey,ver,question,answer,model,expires) values(?,?,?,?,?,?,?, case when ?>0 then localtimestamp + (? * interval '1 day') end)
              on conflict(scope,subject,qkey,ver) do update set answer=excluded.answer, model=excluded.model, status='auto', expires=excluded.expires, created=localtimestamp""",
           (scope, subject, qkey(question), ver, question[:500], answer, model, days, days))
    except Exception as e: print("cache write failed", str(e)[:120])

def cache_outdate(scope=None, subject=None):
    """Mark answers as outdated (e.g. after the material they were based on changed). They are no longer served."""
    sql = "update ai_answers set status='outdated' where status in ('auto','approved')"; a = []
    if scope: sql += " and scope=?"; a.append(scope)
    if subject: sql += " and subject=?"; a.append(subject)
    _q(sql, tuple(a))

def cleanup(log_days=60):
    """Retention: expired/outdated cache entries, old usage rows and per-user counters. Never touches notes or faculty material."""
    _q("delete from ai_answers where (expires is not null and expires < localtimestamp) or (status in ('outdated','rejected') and created < localtimestamp - interval '30 days')")
    _q("delete from ai_user_day where day < current_date - 7")
    _q("delete from ai_usage where day < current_date - (? * interval '1 day')", (log_days,))
    _q("delete from ai_cache_stats where day < current_date - (? * interval '1 day')", (log_days,))


# ---------------- admin overview ----------------
def overview():
    models = registry(fresh=True)
    for m in models:
        m["has_key"] = bool(key_for(m["provider"]))
        m["cooling"] = _open(m)
    today = _q("""select provider,model,sum(ok) ok,sum(fail) fail,sum(fallback) fb,sum(tokens_in) tin,sum(tokens_out) tout
                  from ai_usage where day=current_date group by provider,model order by sum(ok) desc""")
    tasks = _q("select task,sum(ok) ok,sum(fail) fail,sum(tokens_in+tokens_out) tok from ai_usage where day=current_date group by task order by tok desc")
    days = _q("""select day,sum(ok) ok,sum(fail) fail,sum(fallback) fb,sum(tokens_in+tokens_out) tok from ai_usage
                 where day > current_date - 14 group by day order by day""")
    cache = _q("select scope,sum(hits) hits,sum(misses) misses from ai_cache_stats where day > current_date - 7 group by scope order by scope")
    size = _q("select status,count(*) n,coalesce(sum(length(answer)),0) bytes from ai_answers group by status", ())
    return dict(models=models, today=today, tasks=tasks, days=days, cache=cache, size=size, used=tokens_today(),
                cap=setting_int("ai_daily_tokens"), per_user=setting_int("ai_user_daily"), cache_days=setting_int("ai_cache_days"),
                fuzzy=setting("ai_cache_fuzzy") == "1", providers={p: bool(key_for(p)) for p in PROVIDERS})
