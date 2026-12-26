"""Phase 1 checks: AI gateway fallback, limits, shared cache, admin page. Runs against a throwaway local Postgres; no real AI calls."""
import os, sys, json, types
os.environ["DATABASE_URL"] = os.environ.get("TEST_DATABASE_URL", "postgresql://postgres@localhost:55432/gp?sslmode=disable")
if not __import__("re").search(r"@(localhost|127\.0\.0\.1)(:\d+)?/", os.environ["DATABASE_URL"]):
    sys.exit("Refusing to run: these tests DELETE data. TEST_DATABASE_URL must be a local test database (localhost).")
os.environ["SECRET_KEY"] = "test"; os.environ["ADMIN_USER"] = "adm"; os.environ["ADMIN_PASS"] = "pw"
os.environ.update(ADMIN_PATH="adminlogin", ADMIN_TOTP_SECRET="JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP"); sys.path.insert(0, os.path.dirname(os.path.abspath(__file__))); from gptest import admin_in
os.environ.pop("GROQ_API_KEY", None)
sys.path.insert(0, sys.argv[1] if len(sys.argv) > 1 else os.path.dirname(os.path.dirname(os.path.abspath(__file__))))      # project folder
import requests
import app as A
A.app.config["CSRF_OFF"] = True     # CSRF is tested in test_security.py
import ai_gateway as gw
os.environ["GROQ_API_KEY"] = "fake-key-for-tests"

calls = []
class R:
    def __init__(s, code, body=None, headers=None, text=""):
        s.status_code = code; s._b = body; s.headers = headers or {}; s.text = text or json.dumps(body or {}); s.ok = code < 400
    def json(s): return s._b
def ok(text, model):
    return R(200, {"choices": [{"message": {"content": text}}], "usage": {"prompt_tokens": 10, "completion_tokens": 5}}, {"x-ratelimit-remaining-requests": "99"})
script = {}
def fake_post(url, headers=None, json=None, timeout=None):
    m = json["model"]; calls.append(m)
    f = script.get(m)
    if f is None: return ok(f"answer from {m}. " + "A full explanation with examples. " * 3, m)
    return f(m)
gw.requests.post = fake_post

def reset():
    calls.clear(); script.clear(); gw._state.clear(); gw._provider_wait.clear(); gw._provider_off.clear(); gw._tpm.clear()
    A.q("update ai_models set cooldown_until=null, last_error='', available=true, enabled=(provider='groq')"); gw.registry(fresh=True)

passed = 0
def check(name, cond):
    global passed
    print(("PASS " if cond else "FAIL ") + name); assert cond, name; passed += 1

# 1. normal call uses the large model first for general tasks
reset(); r = gw.chat([{"role": "user", "content": "hi"}])
check("general -> gpt-oss-120b first", r["model"] == "openai/gpt-oss-120b" and calls == ["openai/gpt-oss-120b"])
# 2. simple task uses the small model
reset(); r = gw.chat([{"role": "user", "content": "hi"}], task="simple")
check("simple -> llama-3.1-8b-instant", r["model"] == "llama-3.1-8b-instant")
# 3. daily-quota 429 -> fallback to 20b, 120b cooled down for an hour
reset(); script["openai/gpt-oss-120b"] = lambda m: R(429, {}, {"retry-after": "120"}, "Rate limit reached: tokens per day (TPD)")
r = gw.chat([{"role": "user", "content": "hi"}])
row = A.q("select cooldown_until > localtimestamp + interval '50 minutes' as long_cd from ai_models where model='openai/gpt-oss-120b'", one=True)
check("429 daily -> falls back to gpt-oss-20b", r["model"] == "openai/gpt-oss-20b")
check("429 daily -> 120b cooled ~1h", row["long_cd"])
calls.clear(); gw.registry(fresh=True); r = gw.chat([{"role": "user", "content": "hi"}])
check("cooled model is skipped next time (no wasted request)", calls == ["openai/gpt-oss-20b"])
# 4. read timeout: never re-sent anywhere
reset()
def to(m): raise requests.exceptions.ReadTimeout("slow")
script["openai/gpt-oss-120b"] = to
try: gw.chat([{"role": "user", "content": "hi"}]); check("read timeout raises", False)
except gw.AIUnavailable: check("read timeout -> no retry, no fallback", calls == ["openai/gpt-oss-120b"])
# 5. connection error -> next model
reset()
def ce(m): raise requests.exceptions.ConnectionError("dns")
script["openai/gpt-oss-120b"] = ce
check("connection error -> fallback", gw.chat([{"role": "user", "content": "hi"}])["model"] == "openai/gpt-oss-20b")
# 6. 5xx on everything -> friendly AIUnavailable, bounded number of requests
reset()
for m in ["openai/gpt-oss-120b", "openai/gpt-oss-20b", "llama-3.3-70b-versatile", "llama-3.1-8b-instant", "qwen/qwen3.8-27b", "qwen/qwen3.6-27b", "meta-llama/llama-4-maverick-17b-128e-instruct"]: script[m] = lambda m: R(503, {}, {}, "down")
try: gw.chat([{"role": "user", "content": "hi"}]); check("all down raises", False)
except gw.AIUnavailable as e: check("all down -> friendly message, one try per model", len(calls) == 7 == len(set(calls)) and "still work" in str(e))
# 7. retired model (404) -> skipped for 6 h
reset(); script["openai/gpt-oss-120b"] = lambda m: R(404, {}, {}, "model not found")
gw.chat([{"role": "user", "content": "hi"}])
check("404 model -> fallback + long cooldown", A.q("select cooldown_until > localtimestamp + interval '5 hours' x from ai_models where model='openai/gpt-oss-120b'", one=True)["x"])
# 8. disabled models / providers without keys are never called
reset(); A.q("update ai_models set enabled=false where model='openai/gpt-oss-120b'"); gw.registry(fresh=True)
gw.chat([{"role": "user", "content": "hi"}])
check("disabled model not called", "openai/gpt-oss-120b" not in calls)
reset(); A.q("update ai_models set enabled=true"); gw.registry(fresh=True)
gw.chat([{"role": "user", "content": "hi"}], task="reasoning")
check("provider without key (openrouter/cerebras) never called", all(not c.endswith(":free") and c != "gpt-oss-120b" for c in calls))
# 9. search: accept() rejects -> next model, keeps best answer if none accepted
reset(); r = gw.chat([{"role": "user", "content": "q"}], task="search", search_fallback=True, accept=lambda m: False)
check("search tries compound, compound-mini, then gpt-oss with browser tool and returns best", calls[:2] == ["groq/compound", "groq/compound-mini"] and "openai/gpt-oss-120b" in calls and r["model"] == "groq/compound")
# 10. per-user daily limit
reset(); gw.save_setting("ai_user_daily", "2"); A.q("delete from ai_user_day")
gw.chat([{"role": "user", "content": "a"}], user_id=999); gw.chat([{"role": "user", "content": "b"}], user_id=999)
try: gw.chat([{"role": "user", "content": "c"}], user_id=999); check("user limit", False)
except gw.AILimit: check("per-user daily limit enforced", True)
gw.save_setting("ai_user_daily", "40")
# 11. global token budget
reset(); gw.save_setting("ai_daily_tokens", "1"); gw._tokens["t"] = 0
try: gw.chat([{"role": "user", "content": "c"}]); check("budget", False)
except gw.AILimit: check("daily token budget enforced, no request sent", calls == [])
gw.save_setting("ai_daily_tokens", "2000000")
# 12. usage recorded
u = A.q("select sum(ok) ok, sum(fail) fail, sum(fallback) fb, sum(tokens_in+tokens_out) t from ai_usage where day=current_date", one=True)
check("usage aggregated (ok/fail/fallback/tokens)", u["ok"] > 0 and u["fail"] > 0 and u["fb"] > 0 and u["t"] > 0)

# 13. shared cache matching
A.q("delete from ai_answers")
gw.cache_put("doubt", "dbms", "Explain DBMS normalization", "Normalization organises tables to reduce redundancy ... (long answer)")
check("reworded question hits", gw.cache_get("doubt", "dbms", "What is normalization in DBMS?") is not None)
check("same words other order hits", gw.cache_get("doubt", "dbms", "dbms normalization explain please") is not None)
check("different topic misses", gw.cache_get("doubt", "dbms", "Explain DBMS indexing") is None)
check("different subject never matches", gw.cache_get("doubt", "statistics", "What is normalization in DBMS?") is None)
check("advantages-of question does not reuse the general answer", gw.cache_get("doubt", "dbms", "advantages of normalization in DBMS") is None)
check("normal forms question misses", gw.cache_get("doubt", "dbms", "Explain 3NF and BCNF") is None)
gw.cache_outdate("doubt", "dbms")
check("outdated answers are not served", gw.cache_get("doubt", "dbms", "Explain DBMS normalization") is None)
st = A.q("select sum(hits) h, sum(misses) m from ai_cache_stats where scope='doubt'", one=True)
check("cache hit/miss stats recorded", st["h"] >= 2 and st["m"] >= 4)
gw.cleanup()

# 14. app-level: ai() goes through gateway, cached_tutor reuses answers
reset(); A.q("delete from ai_answers")
with A.app.test_request_context("/"):
    check("ai() wrapper works via gateway", A.ai("hello", 100, task="simple").startswith("answer from"))
    u = {"id": 1, "cur_cid": None, "class_id": None, "role": "student"}
    a1, h1 = A.cached_tutor(u, "Explain DBMS normalization"); n1 = len(calls)
    a2, h2 = A.cached_tutor(u, "What is normalization in DBMS?")
    check("cached_tutor: 1st asks AI, 2nd served from library with no AI call", not h1 and h2 and a1 == a2 and len(calls) == n1)

# 14b. several providers
KEYS = dict(CLOUDFLARE_API_TOKEN="cf-fake", CLOUDFLARE_ACCOUNT_ID="a" * 32, ZAI_API_KEY="zai-fake", OPENROUTER_API_KEY="or-fake")
urls = []; bodies = []
def fake_post2(url, headers=None, json=None, timeout=None):
    urls.append(url); bodies.append(json); return fake_post(url, headers, json, timeout)
gw.requests.post = fake_post2
SEEDED = {(p, m): en for p, m, t, pr, en, cx in gw.DEFAULT_MODELS}
def many():
    reset(); urls.clear(); bodies.clear(); os.environ.update(KEYS)
    for (p, m), en in SEEDED.items(): A.q("update ai_models set enabled=? where provider=? and model=?", (en, p, m))
    A.q("update ai_models set enabled=false where model='test/model:free'"); gw.registry(fresh=True)
MSG = [{"role": "user", "content": "hi"}]
def groq_down(code=503, text="down"):
    for (p, m) in SEEDED:
        if p == "groq": script[m] = lambda m: R(code, {}, {}, text)
provs = lambda task: list(dict.fromkeys(m["provider"] for m in gw.candidates(task)))

many(); check("live students are answered by Groq first", gw.chat(MSG, task="chat")["provider"] == "groq")
many(); groq_down(); r = gw.chat(MSG, task="chat")
check("Groq down -> another provider answers", r["provider"] in ("cloudflare", "zai") and r["text"])
many(); groq_down(429, "Rate limit reached: tokens per day (TPD)"); import time as _t; t0 = _t.time(); r = gw.chat(MSG)
check("Groq out of quota -> another provider answers at once", r["provider"] == "cloudflare" and _t.time() - t0 < 3)
check("Cloudflare address holds the account id", "accounts/" + "a" * 32 + "/ai/v1/chat/completions" in urls[-1])
many(); script["@cf/openai/gpt-oss-120b"] = lambda m: R(429, {}, {}, "you have used up your daily free allocation of 10,000 neurons"); groq_down(); r = gw.chat(MSG)
check("Cloudflare's shared daily limit rests all its models", r["provider"] == "zai" and [c for c in calls if c.startswith("@cf/")] == ["@cf/openai/gpt-oss-120b"])
check("Z.ai is asked without the slow thinking step", bodies[-1].get("thinking") == {"type": "disabled"})
check("a provider rests at most one day", 0 < gw._provider_off["cloudflare"][0] - _t.time() <= 86400 + 300)
many(); check("shared unit notes keep Groq for students: other providers first, Groq last", provs("unit")[-1] == "groq" and set(provs("unit")) == {"cloudflare", "zai", "openrouter", "groq"})
check("OpenRouter never gets a student's own text or photo", all("openrouter" not in provs(t) for t in gw.ROUTES if t != "unit"))
check("identity cards still go to Groq only", provs("id") == ["groq"] and provs("id_text") == ["groq"])
groq_down(); seen = len(calls)
try: A.aj("read this card", 100, ["data:image/png;base64,AAAA"], task="id"); check("id card", False)
except gw.AIUnavailable: check("Groq down -> an identity card is not sent to anybody else", all(u.startswith("https://api.groq.com/") for u in urls) and len(urls) > 0)
many(); gw.chat([{"role": "user", "content": [{"type": "text", "text": "q"}, {"type": "image_url", "image_url": {"url": "data:"}}]}], task="vision"); check("answer photos: Groq first, others behind it", provs("vision") == ["groq", "cloudflare", "zai"] and calls == ["qwen/qwen3.8-27b"])
many(); A.q("insert into ai_models(provider,model,tier,priority,enabled) values('openrouter','openai/gpt-6','large',1,true),('zai','glm-5.4','large',1,true) on conflict do nothing"); gw.registry(fresh=True)
check("a model that costs money is never used, even when it is in the list", all(m["model"] not in ("openai/gpt-6", "glm-5.4") for t in gw.ROUTES for m in gw.candidates(t)))
A.q("delete from ai_models where model in ('openai/gpt-6','glm-5.4')")
many(); check("Gemini stays off until the admin switches it on, even with a key", (os.environ.update(GEMINI_API_KEY="g"), all("gemini" not in provs(t) for t in gw.ROUTES))[1]); os.environ.pop("GEMINI_API_KEY")
many(); os.environ["CLOUDFLARE_ACCOUNT_ID"] = "../../evil"; check("a wrong Cloudflare account id switches Cloudflare off", "cloudflare" not in provs("chat")); os.environ["CLOUDFLARE_ACCOUNT_ID"] = "a" * 32
many(); script["openai/gpt-oss-120b"] = lambda m: R(200, {"choices": [{"message": {"content": ""}}]}); check("an empty answer moves on to the next model", gw.chat(MSG)["model"] != "openai/gpt-oss-120b")

# 14c. Groq's tokens-a-minute limit with a big request, only Groq available
for k in KEYS: os.environ.pop(k)
BIG = lambda m: R(413, {}, {}, "Request too large for model in organization on tokens per minute (TPM): Limit 8000, Requested 11070") if bodies[-1]["max_tokens"] > 7900 else ok("a full answer. " * 5, m)
reset(); bodies.clear(); script.update({m: BIG for (p, m) in SEEDED if p == "groq"}); r = gw.chat(MSG, max_tokens=11000)
check("too big for Groq -> asked again with an answer size that fits", r["provider"] == "groq" and bodies[-1]["max_tokens"] < 8000)
n = len(bodies); m1 = r["model"]; gw.chat(MSG, max_tokens=11000)
check("the limit is remembered: next time no request is wasted", len(bodies) == n + 1 and bodies[-1]["max_tokens"] < 8000)
reset(); bodies.clear(); script.update({m: (lambda m: R(200, {"choices": [{"finish_reason": "length", "message": {"content": "half an ans"}}]})) for (p, m) in SEEDED if p == "groq"})
for m in gw.registry(): gw._tpm[m["id"]] = 8000
try: gw.chat(MSG, max_tokens=11000); check("cut answer", False)
except gw.AIUnavailable: check("an answer cut short by the limit is never passed on", True)
reset()

# 15. admin page renders, actions work; existing pages still render
c = A.app.test_client()
admin_in(c, "pw")
r = c.get("/admin/ai"); check("/admin/ai renders", r.status_code == 200 and b"AI gateway" in r.data and b"gpt-oss-120b" in r.data)
m70 = A.q("select id from ai_models where model='llama-3.3-70b-versatile'", one=True)["id"]
c.post(f"/admin/ai/model/{m70}/up"); gw.registry(fresh=True)
order = [m["model"] for m in gw.candidates("chat")]
check("reorder within tier: 70b moved above 20b", order.index("llama-3.3-70b-versatile") < order.index("openai/gpt-oss-20b"))
mid = A.q("select id from ai_models where model='openai/gpt-oss-20b'", one=True)["id"]
c.post(f"/admin/ai/model/{mid}/tier", data={"tier": "large"}); gw.registry(fresh=True)
check("change tier: 20b now used for notes", "openai/gpt-oss-20b" in [m["model"] for m in gw.candidates("notes")[:2]])
c.post(f"/admin/ai/model/{mid}/toggle"); check("toggle off", not A.q("select enabled from ai_models where id=?", (mid,), one=True)["enabled"])
r = c.post("/admin/ai/settings", data={"ai_daily_tokens": "500000", "ai_user_daily": "30", "ai_cache_days": "60"}); check("settings saved", gw.setting_int("ai_user_daily") == 30)
r = c.post("/admin/ai/add", data={"provider": "openrouter", "model": "test/model:free", "tier": "small"}); check("add model", A.q("select 1 from ai_models where model='test/model:free'", one=True) is not None)
r = c.post("/admin/ai/add", data={"provider": "openrouter", "model": "openai/gpt-6", "tier": "large"}); check("a paid model cannot be added", A.q("select 1 from ai_models where model='openai/gpt-6'", one=True) is None)
t = c.get("/admin/ai").get_data(as_text=True); check("providers panel shows every provider, and never a key", all(x in t for x in ("Cloudflare Workers AI", "Z.ai (GLM)", "OpenRouter", "Google Gemini", "ZAI_API_KEY")) and "fake-key" not in t)
os.environ.update(KEYS); reset(); script["openai/gpt-oss-120b"] = lambda m: ok("OK", m)
for (p, m) in SEEDED:
    if p == "zai": script[m] = lambda m: R(401, {}, {}, "token expired or incorrect")
A.q("update ai_models set enabled=true where provider in ('cloudflare','zai','openrouter')"); gw.registry(fresh=True)
c.post("/admin/ai/check"); t = c.get("/admin/ai").get_data(as_text=True)
check("test button: says which provider works and which key is wrong", "Groq: working" in t and "Cloudflare Workers AI: working" in t and "Z.ai (GLM): not working" in t and "zai-fake" not in t)
check("test button is for the admin only", A.app.test_client().post("/admin/ai/check").status_code in (302, 401, 403, 404) and True)
for k in KEYS: os.environ.pop(k)
r = c.get("/admin"); check("/admin still renders", r.status_code == 200 and b"AI models" in r.data)
check("/welcome renders", A.app.test_client().get("/welcome").status_code == 200)
print(f"\nALL {passed} CHECKS PASSED")
