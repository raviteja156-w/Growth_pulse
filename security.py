"""Security layer for GrowthPulse: database lock-down (Row Level Security), CSRF protection, security headers and the audit log.

Wired into app.py with `security.install(app, q, pool, ...)`. Nothing here calls a paid service."""
import os, re, json, hmac, secrets, time
from flask import request, session, g, flash, redirect, url_for, jsonify, abort
from markupsafe import Markup

_q = None

AUDIT_SCHEMA = [
    """create table if not exists audit_log(id bigserial primary key, at timestamp default current_timestamp, actor text, role text,
       action text, target text, detail text, ip text)""",
    "create index if not exists i_audit_at on audit_log(at desc)",
]

# ---------------- 1. database lock-down ----------------
LOCKDOWN_SQL = """
do $$
declare t record; me text := current_user; can_bypass boolean;
begin
  select rolbypassrls or rolsuper into can_bypass from pg_roles where rolname = me;
  for t in select tablename, tableowner from pg_tables where schemaname = 'public' loop
    -- RLS with no policies = nobody but the table owner (or a bypassrls role) can read or write.
    -- The Flask server connects as the owner, so the app keeps working, while Supabase's public REST API (anon / authenticated keys) is shut out.
    if t.tableowner = me or can_bypass then
      execute format('alter table public.%I enable row level security', t.tablename);
    else
      raise notice 'RLS not enabled on % (owned by %, app connects as %)', t.tablename, t.tableowner, me;
    end if;
  end loop;
  if exists (select 1 from pg_roles where rolname = 'anon') then
    execute 'revoke all on all tables in schema public from anon';
    execute 'revoke all on all sequences in schema public from anon';
    execute 'revoke all on all functions in schema public from anon';
    execute 'alter default privileges in schema public revoke all on tables from anon';
    execute 'alter default privileges in schema public revoke all on sequences from anon';
  end if;
  if exists (select 1 from pg_roles where rolname = 'authenticated') then
    execute 'revoke all on all tables in schema public from authenticated';
    execute 'revoke all on all sequences in schema public from authenticated';
    execute 'revoke all on all functions in schema public from authenticated';
    execute 'alter default privileges in schema public revoke all on tables from authenticated';
    execute 'alter default privileges in schema public revoke all on sequences from authenticated';
  end if;
end $$;"""

def lock_down(pool):
    """Turn on Row Level Security for every app table and remove the public API roles' access. Safe to run on every start."""
    p = pool(); c = p.getconn()
    try:
        with c.cursor() as cur:
            cur.execute("select pg_advisory_xact_lock(727273)")
            for s in AUDIT_SCHEMA: cur.execute(s)
            cur.execute(LOCKDOWN_SQL)
            for n in (c.notices or [])[-20:]: print("DB LOCKDOWN:", n.strip())
        c.commit()
    except Exception as e:
        c.rollback(); print("DB LOCKDOWN ERROR:", str(e)[:300])
    finally: p.putconn(c)

def rls_status():
    """For the admin page: which public tables still have RLS off (should be none)."""
    try:
        rows = _q("select c.relname as name, c.relrowsecurity as rls from pg_class c join pg_namespace n on n.oid=c.relnamespace where n.nspname='public' and c.relkind='r' order by 1")
        return dict(total=len(rows), off=[r["name"] for r in rows if not r["rls"]])
    except Exception as e: return dict(total=0, off=[], error=str(e)[:200])

# ---------------- 2. CSRF ----------------
CSRF_FIELD = "_csrf"
_FORM_RE = re.compile(r"(<form\b[^>]*\bmethod\s*=\s*[\"']?post[\"']?[^>]*>)", re.I)

def csrf_token():
    t = session.get("csrf")
    if not t: t = session["csrf"] = secrets.token_urlsafe(32)
    return t

def csrf_ok():
    sent = request.form.get(CSRF_FIELD) or request.headers.get("X-CSRF-Token") or ""
    real = session.get("csrf") or ""
    return bool(sent and real) and hmac.compare_digest(sent, real)

def csrf_fail():
    if request.is_json or request.headers.get("X-CSRF-Token") is not None or request.path in ("/bot", "/demo-done"):
        return jsonify(error="Your page has expired. Please refresh the page and try again.", answer="Your page has expired. Please refresh the page and try again."), 400
    flash("That page was open too long, so it was not sent. Please try again.", "err")
    return redirect(safe_back(url_for("home")))

def safe_back(default):
    """The page the user came from, but only if it is on this site (no open redirects)."""
    r = request.referrer or ""
    m = re.match(r"^https?://([^/]+)(/[^\s]*)?$", r)
    if m and m.group(1) == request.host: return m.group(2) or "/"
    return default

# ---------------- 3. audit log ----------------
SECRET_KEYS = re.compile(r"^(p|pw|new|current|confirm|code|_csrf)$|pass|secret|api_?key", re.I)

def audit(action, target="", detail="", actor=None, role=None):
    """One row per important admin / faculty / account action. Never stores passwords or file contents."""
    try:
        if actor is None:
            if session.get("admin") and (request.endpoint or "").startswith("admin"): actor, role = "admin", "admin"
            else:
                u = getattr(g, "u", None)
                actor = ("%s #%s" % (u.get("name", ""), u.get("id"))) if u else "guest"
                if u and session.get("imp"): actor = "admin as " + actor     # actions done while the admin views as this user
                role = role or ((u.get("role") or "student") if u else "guest")
        if isinstance(detail, dict): detail = json.dumps(detail, ensure_ascii=False)[:1000]
        _q("insert into audit_log(actor,role,action,target,detail,ip) values(?,?,?,?,?,?)",
           (str(actor)[:120], str(role or "")[:20], str(action)[:80], str(target)[:200], str(detail or "")[:1000], (request.remote_addr or "")[:64]))
    except Exception as e: print("audit error", str(e)[:150])

AUDIT_EP_PREFIX = ("admin", "faculty_")
AUDIT_EP_SKIP = {"adminlogin", "admin_act", "admin_settings"}      # these write their own, more exact line
AUDIT_EP = {"change_password", "device_remove", "join_class", "pay", "profile", "adminlogout"}

def _auto_audit(resp):
    """Every successful POST by admin or faculty (and a few account actions) is written to the audit log automatically."""
    ep = request.endpoint or ""
    if request.method != "POST" or resp.status_code >= 400: return
    if not (ep.startswith(AUDIT_EP_PREFIX) or ep in AUDIT_EP) or ep in AUDIT_EP_SKIP: return
    form = {k: (v[:80] if isinstance(v, str) else "") for k, v in request.form.items() if not SECRET_KEYS.search(k)}
    target = ",".join("%s=%s" % kv for kv in (request.view_args or {}).items())
    audit(ep, target, form or "")

def cleanup(days=365):
    try: _q("delete from audit_log where at < localtimestamp - (? * interval '1 day')", (days,))
    except Exception as e: print("audit cleanup", str(e)[:120])

# ---------------- 4. headers + install ----------------
def install(app, q):
    global _q
    _q = q
    app.jinja_env.globals["csrf_token"] = csrf_token
    app.jinja_env.globals["csrf_field"] = lambda: Markup('<input type="hidden" name="%s" value="%s">' % (CSRF_FIELD, csrf_token()))
    on_render = bool(os.getenv("RENDER"))
    app.config.update(SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax",
                      SESSION_COOKIE_SECURE=os.getenv("COOKIE_SECURE", "1" if on_render else "0") == "1")

    @app.after_request
    def _headers(resp):
        h = resp.headers
        h.setdefault("X-Content-Type-Options", "nosniff")
        h.setdefault("X-Frame-Options", "SAMEORIGIN")
        h.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        h.setdefault("Permissions-Policy", "geolocation=(), microphone=(), camera=(), payment=()")
        # the pages' own inline scripts still run; scripts, frames and data transfers from or to any other site are blocked (only Google Fonts and the YouTube player are allowed)
        h.setdefault("Content-Security-Policy", "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
                     "font-src 'self' data: https://fonts.gstatic.com; img-src 'self' data: blob: https://i.ytimg.com; media-src 'self' data: blob:; connect-src 'self'; frame-src 'self' blob: https://www.youtube-nocookie.com; "
                     "object-src 'none'; base-uri 'self'; form-action 'self'; frame-ancestors 'self'")
        if request.is_secure: h.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
        ctype = resp.mimetype or ""
        if ctype == "text/html" and (session.get("uid") or session.get("admin")):
            h["Cache-Control"] = "private, no-store"     # private pages are not kept on shared college computers
        if ctype == "text/html" and not resp.direct_passthrough and resp.status_code == 200:
            body = resp.get_data(as_text=True)
            if _FORM_RE.search(body):      # every POST form gets the CSRF token, without touching each template
                tok = csrf_token()
                body = _FORM_RE.sub(lambda m: m.group(1) + '<input type="hidden" name="%s" value="%s">' % (CSRF_FIELD, tok), body)
                resp.set_data(body)
        try: _auto_audit(resp)
        except Exception as e: print("auto audit", str(e)[:120])
        return resp
