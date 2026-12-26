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
    "cloudflare": ("https://api.cloudflare.com/client/v4/accounts/{account}/ai/v1", "CLOUDFLARE_API_TOKEN"),
    "zai":        ("https://api.z.ai/api/paas/v4", "ZAI_API_KEY"),
    "openrouter": ("https://openrouter.ai/api/v1", "OPENROUTER_API_KEY"),
    "gemini":     ("https://generativelanguage.googleapis.com/v1beta/openai", "GEMINI_API_KEY"),
    "cerebras":   ("https://api.cerebras.ai/v1", "CEREBRAS_API_KEY"),      # no permanent free tier any more: its models stay switched off
}
# What the admin sees on /admin/ai: where the free key comes from, and the rule that matters.
PROVIDER_INFO = {
    "groq":       ("Groq", "https://console.groq.com/keys", "Free: about 100 requests and 200,000 tokens a day for each model. Fastest."),
    "cloudflare": ("Cloudflare Workers AI", "https://dash.cloudflare.com/profile/api-tokens", "Free: 10,000 units a day, new every day at 5:30 AM India time. Also needs CLOUDFLARE_ACCOUNT_ID. Does not train on what you send."),
    "zai":        ("Z.ai (GLM)", "https://z.ai/manage-apikey/apikey-list", "The three Flash models here are free. Few requests at the same time."),
    "openrouter": ("OpenRouter", "https://openrouter.ai/settings/keys", "Free: 50 requests a day over all its free models. Used only for shared unit notes, never for a student's own questions or photos."),
    "gemini":     ("Google Gemini", "https://aistudio.google.com/apikey", "Free, but Google does not allow it in apps that people under 18 are likely to use, and may read what is sent. Switched off; switch its models on only if every user is 18 or older."),
    "cerebras":   ("Cerebras", "https://cloud.cerebras.ai", "No free plan any more (only a 30-day trial). Leave it off."),
}
# Free tiers whose hosts may keep prompts or learn from them: they get only shared study content (task in PUBLIC_TASKS), never a student's own text or photos.
SHARED_ONLY = {"openrouter", "gemini"}
PUBLIC_TASKS = {"unit"}
# Identity cards are read by the same provider as always. New providers never receive them.
ID_PROVIDERS = {"groq"}
ZAI_FREE = {"glm-4.7-flash", "glm-4.5-flash", "glm-4.6v-flash"}

# provider, model, tier, priority, enabled, ctx tokens. Tiers: large, medium, small, search, vision.
DEFAULT_MODELS = [
    ("groq", "openai/gpt-oss-120b", "large", 10, True, 131072),
    ("groq", "openai/gpt-oss-20b", "medium", 20, True, 131072),
    ("groq", "llama-3.3-70b-versatile", "medium", 30, True, 131072),      # retired by Groq in 2026: the start-up check marks retired models as not offered
    ("groq", "llama-3.1-8b-instant", "small", 40, True, 131072),
    ("groq", "groq/compound", "search", 10, True, 131072),
    ("groq", "groq/compound-mini", "search", 20, True, 131072),
    ("groq", "qwen/qwen3.8-27b", "vision", 10, True, 131072),
    ("groq", "qwen/qwen3.6-27b", "vision", 20, True, 131072),
    ("groq", "meta-llama/llama-4-maverick-17b-128e-instruct", "vision", 30, True, 131072),
    # Backup providers. Switched on, but called only when their key is set.
    ("cloudflare", "@cf/openai/gpt-oss-120b", "large", 60, True, 128000),
    ("cloudflare", "@cf/openai/gpt-oss-20b", "medium", 60, True, 128000),
    ("cloudflare", "@cf/ibm-granite/granite-4.0-h-micro", "small", 60, True, 131000),
    ("cloudflare", "@cf/google/gemma-4-26b-a4b-it", "vision", 60, True, 256000),
    ("zai", "glm-4.7-flash", "large", 70, True, 200000),
    ("zai", "glm-4.5-flash", "medium", 70, True, 128000),
    ("zai", "glm-4.6v-flash", "vision", 70, True, 128000),
    ("openrouter", "z-ai/glm-5.3:free", "large", 80, True, 1048576),
    ("openrouter", "nvidia/nemotron-3-ultra-550b-a55b:free", "large", 90, True, 1000000),
    ("openrouter", "google/gemma-4-31b-it:free", "medium", 80, True, 262144),
    ("openrouter", "openrouter/free", "medium", 90, True, 200000),          # OpenRouter picks any free model that is up
    ("gemini", "gemini-3.8-flash", "large", 95, False, 1000000),
    ("gemini", "gemini-3.5-flash-lite", "medium", 95, False, 1000000),
    # Older rows, kept switched off.
    ("openrouter", "openai/gpt-oss-120b:free", "large", 50, False, 131072),
    ("openrouter", "openai/gpt-oss-20b:free", "medium", 60, False, 131072),
    ("cerebras", "gpt-oss-120b", "large", 40, False, 65536),
    ("gemini", "gemini-2.5-flash", "medium", 70, False, 1000000),
]

# Which tiers a task tries, in order. Inside a tier the admin's priority decides.
ROUTES = {
    # The photo models also write text, so they are the last backup for text: each has its own free daily limit.
    "simple":    ["small", "medium", "large", "vision"],
    "chat":      ["medium", "large", "small", "vision"],
    "summary":   ["medium", "small", "large", "vision"],
    "general":   ["large", "medium", "small", "vision"],
    "notes":     ["large", "medium", "vision"],
    "unit":      ["large", "medium", "vision"],      # shared unit notes, written in the background: Groq is kept for live students, see candidates()
    "reasoning": ["large", "medium", "vision"],
    "search":    ["search"],
    "vision":    ["vision"],
    "id":        ["vision"],                         # photo of an identity card
    "id_text":   ["large", "medium", "small", "vision"],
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
_provider_off = {}     # provider -> (ts, reason): the free quota shared by all its models is used up
_tpm = {}              # model id -> tokens a minute the provider allows (learned from its replies)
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
    if not p or (provider == "cloudflare" and not _account()): return ""
    return (os.getenv(p[1]) or "").strip()

def _account():
    a = (os.getenv("CLOUDFLARE_ACCOUNT_ID") or "").strip()
    return a if re.fullmatch(r"[0-9a-fA-F]{32}", a) else ""

def base_url(provider): return PROVIDERS[provider][0].replace("{account}", _account())

def is_free(provider, model):
    """Guard against bills: these two providers also sell models, so only their free ones are ever called."""
    if provider == "openrouter": return model.endswith(":free") or model == "openrouter/free"
    if provider == "zai": return model.lower() in ZAI_FREE
    return True

def _allowed(provider, task):
    if task in ("id", "id_text"): return provider in ID_PROVIDERS
    return provider not in SHARED_ONLY or task in PUBLIC_TASKS

def candidates(task):
    rows = [r for r in registry() if r["enabled"] and r["available"] and key_for(r["provider"]) and is_free(r["provider"], r["model"]) and _allowed(r["provider"], task)]
    out = []
    for tier in ROUTES.get(task, ROUTES["general"]):
        out += sorted([r for r in rows if r["tier"] == tier], key=lambda r: (r["priority"], r["id"]))
    if task == "unit": out.sort(key=lambda r: r["provider"] == "groq")      # stable: the other providers first, Groq last
    return out

def _off(provider): return _provider_off.get(provider, (0, ""))[0] > time.time()

def _to_utc_midnight():
    n = datetime.datetime.now(datetime.timezone.utc)
    return ((n + datetime.timedelta(days=1)).replace(hour=0, minute=5, second=0, microsecond=0) - n).total_seconds()

def _shared_quota(m, txt):
    """Seconds to rest the WHOLE provider when this refusal is about a quota all its models share, else 0."""
    if m["provider"] == "openrouter":
        if re.search(r"free-models-per-day", txt, re.I): return _to_utc_midnight()
        if re.search(r"free-models-per-min", txt, re.I): return 60
    if m["provider"] == "cloudflare" and re.search(r"neurons|daily free", txt, re.I): return _to_utc_midnight()
    return 0

def _size(messages):
    """Rough prompt tokens. A photo counts as about 1,500."""
    n = 0
    for x in messages:
        c = x.get("content")
        for part in (c if isinstance(c, list) else [{"text": c}]): n += 1500 if part.get("image_url") else len(part.get("text") or "") / 3.6
    return int(n) + 50

def _learn_tpm(m, r, txt=""):
    """Groq refuses a request bigger than its tokens-a-minute limit. Remember the limit so later requests are cut to fit first time."""
    if m["provider"] != "groq": return
    x = re.search(r"tokens per minute.*?Limit:? (\d+)", txt, re.S)
    try: n = int(x.group(1) if x else r.headers.get("x-ratelimit-limit-tokens") or 0)
    except Exception: n = 0
    if n: _tpm[m["id"]] = n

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
    base = base_url(m["provider"])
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
    errors = []; tried = 0; soft = None; psize = _size(messages)
    todo = [(m, tl, False) for m, tl in cands]      # (model, tools, last_chance): a model that is not ready goes to the back of the line once
    try:
        while todo:
            m, tl, last = todo.pop(0); prov = m["provider"]
            if _open(m): errors.append(f"{m['model']}: cooling down"); continue
            if _off(prov): errors.append(f"{m['model']}: {prov} quota used up"); continue
            room = _tpm.get(m["id"], 0) - psize - 100; out_tokens = max_tokens
            if _tpm.get(m["id"]) and room < max_tokens:      # too big for this model's minute limit: let others try first, then ask for a shorter answer
                if room < 700: errors.append(f"{m['model']}: request too large"); continue
                if not last: todo.append((m, tl, True)); continue
                out_tokens = room
            pw = _provider_wait.get(prov, 0) - time.time()
            if pw > 0:
                if not last and any(x[0]["provider"] != prov for x in todo): todo.append((m, tl, True)); continue      # another provider is free now
                time.sleep(min(pw, 5))
            body = {"model": m["model"], "messages": messages, "temperature": temperature, "max_tokens": out_tokens}
            if "gpt-oss" in m["model"] and prov in ("groq", "cerebras"): body["reasoning_effort"] = effort
            if prov == "zai": body["thinking"] = {"type": "disabled"}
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
                    _trip(m, _backoff(m), "connection: " + type(e).__name__); _record(m, task, False, tried > 1)
                    errors.append(f"{m['model']}: connection error"); break
                if r.status_code == 200:
                    try:
                        j = r.json(); ch = j["choices"][0]; msg = ch["message"]
                    except Exception:
                        _record(m, task, False, tried > 1); errors.append(f"{m['model']}: bad response"); break
                    u = j.get("usage") or {}
                    _ok(m, r.headers); _learn_tpm(m, r); _record(m, task, True, tried > 1, u.get("prompt_tokens") or 0, u.get("completion_tokens") or 0)
                    text = re.sub(r"<think>.*?</think>", "", msg.get("content") or "", flags=re.S).strip()
                    res = dict(text=text, message=msg, model=m["model"], provider=prov, usage=u)
                    if not text and not accept: errors.append(f"{m['model']}: empty answer"); break
                    if out_tokens < max_tokens and ch.get("finish_reason") == "length": errors.append(f"{m['model']}: answer cut short"); break
                    if accept and not accept(msg):
                        soft = soft or res; errors.append(f"{m['model']}: answer not usable"); break
                    return res
                txt = (r.text or "")[:600]
                _record(m, task, False, tried > 1)
                if r.status_code == 413 or (r.status_code == 429 and "Request too large" in txt):
                    _learn_tpm(m, r, txt)      # goes back in line only if we now know a limit it can fit in
                    if _tpm.get(m["id"], 0) - psize - 100 >= 700 and not last: todo.append((m, tl, True))
                    errors.append(f"{m['model']}: request too large"); break
                rest = _shared_quota(m, txt) if r.status_code in (429, 402, 403) else 0
                if rest:
                    _provider_off[prov] = (time.time() + rest, "free quota for all its models is used up" if rest > 60 else "busy")
                    _trip(m, min(rest, 3600), f"{r.status_code} {txt}"); errors.append(f"{m['model']}: {prov} quota used up"); break
                if r.status_code == 429:
                    try: ra = float(r.headers.get("retry-after", "") or 0)
                    except Exception: ra = 0
                    _provider_wait[prov] = time.time() + 3      # shared organisation limits: ease off the whole provider
                    if attempt == 1 and 0 < ra <= 8 and not any(x[0]["provider"] != prov for x in todo):      # nobody else to ask: wait for this one
                        time.sleep(ra); continue
                    daily = re.search(r"per[ -]day|\bTPD\b|\bRPD\b|daily|quota|insufficient balance", txt, re.I)
                    _trip(m, max(ra, 3600 if daily else 60 if not 0 < ra <= 8 else ra), f"429 {txt}")
                    errors.append(f"{m['model']}: rate limited"); break
                if r.status_code in (404,) or (r.status_code == 400 and re.search(r"model.*(not found|decommission|does not exist|not supported)", txt, re.I)):
                    _trip(m, 6 * 3600, f"{r.status_code} {txt}")      # retired model: skip it for 6 hours, the admin sees why
                    errors.append(f"{m['model']}: model unavailable"); break
                if r.status_code in (401, 402, 403):
                    _trip(m, 3600, f"{r.status_code} {txt}"); errors.append(f"{m['model']}: key rejected"); break
                if r.status_code == 400:
                    errors.append(f"{m['model']}: {r.status_code} {txt[:120]}"); break      # request problem: a different model may accept it
                _trip(m, _backoff(m), f"{r.status_code} {txt}")      # 5xx and anything else
                errors.append(f"{m['model']}: HTTP {r.status_code}"); break
    finally:
        _sem.release()
    if soft: return soft      # every model answered but none passed `accept`: the best we have is better than nothing
    print("AI gateway: all models failed:", "; ".join(errors)[:600])
    raise AIUnavailable(UNAVAILABLE_MSG)


def probe(provider):
    """Admin check of one provider: one tiny question ("Reply OK") to each switched-on model until one answers. Returns (works, text)."""
    if not key_for(provider): return False, "no key"
    rows = [r for r in registry(fresh=True) if r["provider"] == provider and r["enabled"] and r["tier"] != "search" and is_free(provider, r["model"])]
    if not rows: return False, "all its models are switched off"
    why = ""
    for m in sorted(rows, key=lambda r: (not r["available"], r["priority"]))[:3]:
        body = {"model": m["model"], "messages": [{"role": "user", "content": "Reply with the single word OK."}], "max_tokens": 300}
        if provider == "zai": body["thinking"] = {"type": "disabled"}
        try: r = _post(m, body, 25)
        except requests.exceptions.RequestException as e: why = type(e).__name__; continue
        good = r.status_code == 200 and '"choices"' in r.text
        _record(m, "check", good, False)
        if good:
            _ok(m, r.headers); _learn_tpm(m, r); _provider_off.pop(provider, None); _reg["t"] = 0
            return True, m["model"]
        why = f"{m['model']}: {r.status_code} " + re.sub(r"\s+", " ", r.text or "")[:120]
        if r.status_code in (401, 403): break
    return False, why


def sync_models(provider="groq"):
    """Ask the provider which models exist now (a free metadata call, not an AI request) and mark missing ones unavailable."""
    k = key_for(provider)
    if not k or provider in ("cloudflare", "zai"): return None      # no complete list there: a model that is gone is noticed on its first call
    r = requests.get(base_url(provider) + "/models", headers={"Authorization": "Bearer " + k}, timeout=15)
    if not r.ok: return None
    live = {x["id"].removeprefix("models/") for x in r.json().get("data", [])}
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
        m["cooling"] = _open(m); m["paid"] = not is_free(m["provider"], m["model"])
    used = {r["provider"]: r for r in _q("select provider,sum(ok) ok,sum(fail) fail,sum(tokens_in+tokens_out) tok from ai_usage where day=current_date group by provider")}
    plist = []
    for p, (label, url, note) in PROVIDER_INFO.items():
        mine = [m for m in models if m["provider"] == p]; on = [m for m in mine if m["enabled"] and m["available"] and not m["paid"]]
        ready = [m for m in on if not m["cooling"]]; k = bool(key_for(p))
        state = "nokey" if not k else "off" if not on else "resting" if _off(p) or not ready else "ready"
        u = used.get(p) or {}
        plist.append(dict(id=p, label=label, url=url, note=note, env=PROVIDERS[p][1], state=state, on=len(on), ready=0 if _off(p) or not k else len(ready), ok=u.get("ok") or 0, fail=u.get("fail") or 0, tok=u.get("tok") or 0))
    today = _q("""select provider,model,sum(ok) ok,sum(fail) fail,sum(fallback) fb,sum(tokens_in) tin,sum(tokens_out) tout
                  from ai_usage where day=current_date group by provider,model order by sum(ok) desc""")
    tasks = _q("select task,sum(ok) ok,sum(fail) fail,sum(tokens_in+tokens_out) tok from ai_usage where day=current_date group by task order by tok desc")
    days = _q("""select day,sum(ok) ok,sum(fail) fail,sum(fallback) fb,sum(tokens_in+tokens_out) tok from ai_usage
                 where day > current_date - 14 group by day order by day""")
    cache = _q("select scope,sum(hits) hits,sum(misses) misses from ai_cache_stats where day > current_date - 7 group by scope order by scope")
    size = _q("select status,count(*) n,coalesce(sum(length(answer)),0) bytes from ai_answers group by status", ())
    return dict(models=models, today=today, tasks=tasks, days=days, cache=cache, size=size, used=tokens_today(),
                cap=setting_int("ai_daily_tokens"), per_user=setting_int("ai_user_daily"), cache_days=setting_int("ai_cache_days"),
                fuzzy=setting("ai_cache_fuzzy") == "1", providers={p: bool(key_for(p)) for p in PROVIDERS}, plist=plist)
