"""Private uploads that are NOT official study material. Two storage categories that never mix:

* identity_docs : students' and faculty members' identity cards. Own table, own storage folder ("identity/"). They are NEVER touched by the
  24-hour clean-up; they go only when the account is deleted or the person uploads a replacement.
* temp_files    : doubt attachments, the teacher's solution files, marks memos, photos of notes for a class test, syllabus uploads.
  Every row has an expiry time (24 hours). After it the file can no longer be opened (checked on every read, so old links die on time even if the
  clean-up has not run yet), and the clean-up removes both the stored file and the database row. Because the expiry is in the database, a server
  restart does not matter: overdue files are removed at the next start.

Files are never public: each module checks who is asking and then streams the bytes through the app. The stored file lives in the private Supabase
bucket when that is configured, otherwise in the database, exactly like storage_manager."""
import base64, io, json, os, re, threading, time, uuid

import storage_manager as sm

_q = None
def configure(q):
    global _q; _q = q

HOURS = 24
WARNING = "Your uploaded file will be automatically deleted after 24 hours. Please download and save a copy before the deletion deadline."

SCHEMA = [
    """create table if not exists identity_docs(id bigserial primary key, user_id integer not null unique references users(id) on delete cascade, role text default 'student',
       filename text default '', size integer default 0, mime text not null, ext text not null, backend text not null, path text default '', data bytea,
       extracted text default '{}', details text default '{}', status text default 'pending', reason text default '', decided_by text default '', decided_at timestamp,
       created timestamp default current_timestamp)""",
    "create index if not exists i_iddoc_status on identity_docs(status)",
    """create table if not exists temp_files(id bigserial primary key, kind text not null, ref_id bigint, owner_id integer not null references users(id) on delete cascade,
       filename text default '', size integer default 0, mime text not null, ext text not null, backend text not null, path text default '', data bytea,
       created timestamp default current_timestamp, expires timestamp not null)""",
    "create index if not exists i_temp_ref on temp_files(kind, ref_id)",
    "create index if not exists i_temp_exp on temp_files(expires)",
    "create index if not exists i_temp_owner on temp_files(owner_id)",
]
MIME = dict(sm.TYPES, webp="image/webp")
IMAGES = ("png", "jpg", "webp")
ID_ACCEPT = "image/png,image/jpeg,image/webp,image/bmp,image/tiff,.pdf"
DOC_ACCEPT = ".pdf,.docx,.pptx,.xlsx,.txt,image/png,image/jpeg,image/webp"

def max_mb(): return min(sm.max_mb(), 10)

# ---------------- checking an upload ----------------
def check(fs, allow="doc"):
    """Read an uploaded file and find its real type from its first bytes. allow: 'id' / 'memo' = images + PDF; 'image' = images only; 'doc' = documents + images.
    Returns (dict(data, ext, mime, name, size), error)."""
    if not fs or not fs.filename: return None, "Choose a file."
    limit = max_mb() * 1024 * 1024
    data = fs.read(limit + 1)
    if len(data) > limit: return None, "%s is larger than %d MB. Please upload a smaller file." % (sm.safe_name(fs.filename), max_mb())
    if not data: return None, "The file is empty."
    name = sm.safe_name(fs.filename)
    ext = "webp" if data[:4] == b"RIFF" and data[8:12] == b"WEBP" else sm.sniff(data, fs.filename)
    if not ext and (data[:2] == b"BM" or data[:4] in (b"II*\x00", b"MM\x00*") or data[:6] in (b"GIF87a", b"GIF89a")):
        try:      # other common picture formats: kept as JPEG so every browser and the text reader can open them
            from PIL import Image
            b = io.BytesIO(); Image.open(io.BytesIO(data)).convert("RGB").save(b, "JPEG", quality=90)
            data, ext, name = b.getvalue(), "jpg", name.rsplit(".", 1)[0] + ".jpg"
        except Exception: ext = None
    ok = {"image": IMAGES, "id": IMAGES + ("pdf",), "memo": IMAGES + ("pdf",)}.get(allow, tuple(MIME))
    if not ext or ext not in ok:
        return None, {"image": "Please upload a photo (JPG, PNG or WEBP).", "id": "Please upload a photo (JPG, PNG, WEBP) or a PDF.", "memo": "Please upload a photo (JPG, PNG, WEBP) or a PDF."}.get(
            allow, "Only PDF, Word, PowerPoint, Excel, text and image files are allowed.")
    if ext in IMAGES:
        try:
            from PIL import Image
            Image.open(io.BytesIO(data)).verify()
        except Exception: return None, "That image could not be opened. Please upload a clear JPG or PNG photo."
    return dict(data=data, ext=ext, mime=MIME[ext], name=name, size=len(data)), None

# ---------------- what the AI reads ----------------
def _jpeg_url(raw):
    from PIL import Image, ImageOps
    im = ImageOps.exif_transpose(Image.open(io.BytesIO(raw))).convert("RGB"); im.thumbnail((1800, 1800))
    b = io.BytesIO(); im.save(b, "JPEG", quality=85)
    return "data:image/jpeg;base64," + base64.b64encode(b.getvalue()).decode()

def for_ai(up, pages=4, limit=60_000):
    """(text, [image data-URLs]) of an upload. Photos give an image; a PDF gives its text, or its page pictures when it is a scan."""
    data, ext = up["data"], up["ext"]
    if ext in IMAGES:
        try: return "", [_jpeg_url(data)]
        except Exception: return "", []
    if ext == "pdf":
        text, imgs = "", []
        try:
            from pypdf import PdfReader
            pgs = PdfReader(io.BytesIO(data)).pages
            text = "\n".join((p.extract_text() or "") for p in pgs[:60])[:limit]
            if len(re.sub(r"\s", "", text)) < 60:      # scanned: use the picture on each page
                for p in pgs[:pages]:
                    best = max(list(p.images), key=lambda i: len(i.data), default=None)
                    if best is not None:
                        try: imgs.append(_jpeg_url(best.data))
                        except Exception: pass
        except Exception as e: print("pdf read", str(e)[:120])
        return text, imgs
    return sm.text_of_bytes(data, ext, limit), []

# ---------------- blobs ----------------
def _save(folder, up):
    """Returns (backend, path, db_blob) or raises."""
    if sm.backend() == "supabase":
        path = "%s/%s.%s" % (folder, uuid.uuid4().hex, up["ext"])
        r = sm._sb("POST", "object/%s/%s" % (sm.BUCKET, path), data=up["data"], headers={"Content-Type": up["mime"], "x-upsert": "false"})
        if r.status_code >= 300: raise RuntimeError("storage %s %s" % (r.status_code, r.text[:150]))
        return "supabase", path, None
    import psycopg2
    return "db", "", psycopg2.Binary(up["data"])

def _load(row):
    if row["backend"] == "db": return bytes(row["data"] or b"")
    try:
        r = sm._sb("GET", "object/authenticated/%s/%s" % (sm.BUCKET, row["path"]))
        if r.status_code == 200: return r.content
    except Exception as e: print("vault read", str(e)[:120])
    return None

def _drop(rows):
    """Delete stored files. Returns the ids whose stored file is really gone (a failed delete keeps its row, so it is tried again)."""
    ok = []
    for r in rows:
        if r["backend"] == "supabase" and r["path"]:
            try:
                x = sm._sb("DELETE", "object/%s" % sm.BUCKET, json={"prefixes": [r["path"]]})
                if x.status_code >= 400 and x.status_code != 404: continue
            except Exception as e: print("vault delete", str(e)[:120]); continue
        ok.append(r["id"])
    return ok

# ---------------- identity cards (permanent category) ----------------
def _small_card(up):
    """Identity photos are kept for years, for thousands of people: store a readable 1200-pixel copy (about 100-200 KB). This also drops the phone's location data."""
    if up["ext"] not in IMAGES: return up
    try:
        from PIL import Image, ImageOps
        im = ImageOps.exif_transpose(Image.open(io.BytesIO(up["data"]))).convert("RGB"); im.thumbnail((1200, 1200))
        b = io.BytesIO(); im.save(b, "JPEG", quality=72, optimize=True); data = b.getvalue()
    except Exception as e: print("identity photo kept as it is", str(e)[:100]); return up
    return dict(up, data=data, ext="jpg", mime="image/jpeg", size=len(data), name=up["name"].rsplit(".", 1)[0] + ".jpg")

def identity_put(uid, role, up, extracted=None, details=None, status="pending"):
    """Store (or replace) a person's identity card. Returns an error text, or None."""
    up = _small_card(up)
    try: be, path, blob = _save("identity", up)
    except Exception as e: print("identity upload failed", str(e)[:200]); return "The identity card could not be saved right now. Please try again."
    old = _q("select id, backend, path from identity_docs where user_id=?", (uid,), one=True)
    _q("""insert into identity_docs(user_id, role, filename, size, mime, ext, backend, path, data, extracted, details, status) values(?,?,?,?,?,?,?,?,?,?,?,?)
          on conflict(user_id) do update set role=excluded.role, filename=excluded.filename, size=excluded.size, mime=excluded.mime, ext=excluded.ext, backend=excluded.backend,
          path=excluded.path, data=excluded.data, extracted=excluded.extracted, details=excluded.details, status=excluded.status, reason='', decided_by='', decided_at=null, created=localtimestamp""",
       (uid, role, up["name"], up["size"], up["mime"], up["ext"], be, path, blob, json.dumps(extracted or {}), json.dumps(details or {}), status))
    if old: _drop([old])
    return None

def identity(uid):
    """The card's details without the picture itself, or None."""
    r = _q("select id, user_id, role, filename, size, mime, ext, extracted, details, status, reason, decided_by, decided_at, created from identity_docs where user_id=?", (uid,), one=True)
    if not r: return None
    def j(s):
        try: return json.loads(s or "{}") or {}
        except Exception: return {}
    return dict(r, extracted=j(r["extracted"]), details=j(r["details"]))

def identity_bytes(uid):
    r = _q("select * from identity_docs where user_id=?", (uid,), one=True)
    if not r: return None
    data = _load(r)
    return (data, r["mime"], r["ext"], r["filename"]) if data else None

# ---------------- 24-hour files ----------------
COLS = "id, kind, ref_id, owner_id, filename, size, mime, ext, backend, path, created, expires, greatest(0, extract(epoch from (expires - localtimestamp)))::int as left_s"

def temp_put(up, kind, owner_id, ref_id=None, hours=HOURS):
    """Keep a checked upload for `hours`. Returns (row, error)."""
    try: be, path, blob = _save("temp", up)
    except Exception as e: print("temp upload failed", str(e)[:200]); return None, "The file could not be uploaded right now. Please try again."
    return _q("""insert into temp_files(kind, ref_id, owner_id, filename, size, mime, ext, backend, path, data, expires)
                 values(?,?,?,?,?,?,?,?,?,?, localtimestamp + (? * interval '1 hour')) returning """ + COLS,
              (kind, ref_id, owner_id, up["name"], up["size"], up["mime"], up["ext"], be, path, blob, hours), one=True), None

def temp_for(kind, ref_ids):
    """Files that can still be opened: {ref_id: [rows]}."""
    out = {}
    if ref_ids:
        for r in _q("select " + COLS + " from temp_files where kind=? and ref_id = any(?) and expires > localtimestamp order by id", (kind, list(ref_ids))): out.setdefault(r["ref_id"], []).append(r)
    return out

def temp_get(fid):
    """Row of a file that has not expired, or None."""
    return _q("select " + COLS + " from temp_files where id=? and expires > localtimestamp", (fid,), one=True)

def temp_bytes(fid):
    r = _q("select * from temp_files where id=? and expires > localtimestamp", (fid,), one=True)
    data = _load(r) if r else None
    return (data, r["mime"], r["ext"], r["filename"]) if data else None

def temp_drop(where, args):
    rows = _q("select id, backend, path from temp_files where " + where, args)
    ok = _drop(rows)
    if ok: _q("delete from temp_files where id = any(?)", (ok,))
    return len(ok)

def purge_temp():
    """Delete every file whose 24 hours are over. Looks ONLY at temp_files: identity cards are in another table and are never considered here."""
    return temp_drop("expires <= localtimestamp", ())

def respond(got, inline=False):
    """Stream private bytes: never cached, never shown as a web page."""
    from flask import Response
    data, mime, ext, name = got
    if not name.lower().endswith("." + ext) and not (ext == "jpg" and name.lower().endswith(".jpeg")): name += "." + ext
    r = Response(data, mimetype=mime.split(";")[0])
    r.headers["Content-Disposition"] = '%s; filename="%s"' % ("inline" if inline and ext in IMAGES + ("pdf",) else "attachment", name.replace('"', ""))
    r.headers["Cache-Control"] = "private, no-store"; return r

# ---------------- leaving / fresh start ----------------
def forget_user(uid):
    """Called before an account is deleted: removes the stored files too (the rows go with the account)."""
    _drop(_q("select id, backend, path from identity_docs where user_id=? union all select id, backend, path from temp_files where owner_id=?", (uid, uid)))

def delete_all():
    return len(_drop(_q("select id, backend, path from identity_docs union all select id, backend, path from temp_files")))

# ---------------- the clean-up worker ----------------
CLEANERS = [purge_temp]      # other modules add their own (class tests: close on time, delete 8 hours later)
_run = threading.Lock()
def sweep():
    """One clean-up round. Safe to call from several places at once; also called from normal page views, so it works even if the thread is asleep."""
    if not _run.acquire(blocking=False): return
    try:
        for f in CLEANERS:
            try: f()
            except Exception as e: print("cleanup", getattr(f, "__name__", "?"), str(e)[:150])
    finally: _run.release()

def start_worker(every=None):
    """Background clean-up every few minutes, starting right after the server starts (this is what clears files that expired while it was off)."""
    every = int(every or os.getenv("CLEANUP_SECONDS", "300"))
    if every <= 0: return
    def loop():
        time.sleep(5)
        while True: sweep(); time.sleep(every)
    threading.Thread(target=loop, daemon=True, name="cleanup").start()
