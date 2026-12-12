"""File storage for faculty materials and student submissions.

* Backend: Supabase Storage (free tier, private bucket) when SUPABASE_URL + SUPABASE_SERVICE_KEY are set; otherwise the file bytes are
  kept in the database (works with nothing extra, but with a smaller size limit so the free database does not fill up).
* Files are never served from a public link: the app checks who is asking and streams the file itself.
* SHA-256 dedupe: the same file uploaded twice is stored once.
* The real type is checked from the file's first bytes, not from its name. Only documents and images are accepted.
* Originals are stored exactly as uploaded (never recompressed or "optimized").
* A blob is removed only when nothing refers to it any more (after its owner deleted it); nothing official is deleted automatically."""
import hashlib, os, re, uuid
import analytics
import requests

_q = None
def configure(q):
    global _q; _q = q

SCHEMA = [
    """create table if not exists files(id bigserial primary key, sha256 text not null unique, size integer not null, mime text not null, ext text not null,
       backend text not null, path text default '', data bytea, owner_id integer, created timestamp default current_timestamp)""",
]
BUCKET = os.getenv("SUPABASE_BUCKET", "growthpulse")
TYPES = {"pdf": "application/pdf", "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
         "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
         "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
         "txt": "text/plain; charset=utf-8", "png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg"}
ACCEPT = ",".join("." + k for k in TYPES)

def backend():
    return "supabase" if os.getenv("SUPABASE_URL") and os.getenv("SUPABASE_SERVICE_KEY") else "db"

def max_mb():
    """Supabase Storage free tier allows 50 MB per file; the database fallback is kept small."""
    return int(os.getenv("FILE_MAX_MB", "15" if backend() == "supabase" else "5"))

def sniff(data, name):
    """Real file type from the first bytes (and the name only to tell Office formats apart). None = not allowed."""
    ext = (name.rsplit(".", 1)[-1] if "." in name else "").lower()
    if data[:5] == b"%PDF-": return "pdf"
    if data[:8] == b"\x89PNG\r\n\x1a\n": return "png"
    if data[:3] == b"\xff\xd8\xff": return "jpg"
    if data[:4] == b"PK\x03\x04" and ext in ("docx", "pptx", "xlsx"):
        marker = {"docx": b"word/", "pptx": b"ppt/", "xlsx": b"xl/"}[ext]
        return ext if marker in data[:200_000] or marker in data[-200_000:] else None
    if ext in ("txt", "md", "csv"):
        try: data[:200_000].decode("utf-8"); return "txt"
        except UnicodeDecodeError: return None
    return None

def safe_name(name):
    n = re.sub(r"[^\w.\- ()]+", "_", os.path.basename(name or "file"))[:120].strip() or "file"
    return n

def _sb(method, path, **kw):
    url = os.getenv("SUPABASE_URL").rstrip("/") + "/storage/v1/" + path
    h = {"Authorization": "Bearer " + os.getenv("SUPABASE_SERVICE_KEY"), "apikey": os.getenv("SUPABASE_SERVICE_KEY")}
    h.update(kw.pop("headers", {}))
    try: r = requests.request(method, url, headers=h, timeout=60, **kw)
    except Exception as e: analytics.record("storage", False, e); raise
    analytics.record("storage", r.status_code < 400 or (method == "GET" and r.status_code == 404), "" if r.ok else f"{method} {r.status_code}: {r.text[:150]}")
    return r

def put(fs, owner_id=None, max_bytes=None):
    """Save an uploaded file. Returns (file_row, error). Same bytes uploaded before -> the existing row (stored once)."""
    if not fs or not fs.filename: return None, "Choose a file."
    limit = max_bytes or max_mb() * 1024 * 1024
    data = fs.read(limit + 1)
    if len(data) > limit: return None, "The file is larger than %d MB." % (limit // (1024 * 1024))
    if not data: return None, "The file is empty."
    ext = sniff(data, fs.filename)
    if not ext: return None, "Only PDF, Word, PowerPoint, Excel, text and image (PNG/JPG) files are allowed."
    sha = hashlib.sha256(data).hexdigest()
    old = _q("select id, sha256, size, mime, ext, backend, path, owner_id, created from files where sha256=?", (sha,), one=True)
    if old: return old, None
    be = backend(); path = ""; blob = None
    if be == "supabase":
        path = "%s/%s.%s" % (sha[:2], uuid.uuid4().hex, ext)
        try:
            r = _sb("POST", "object/%s/%s" % (BUCKET, path), data=data, headers={"Content-Type": TYPES[ext], "x-upsert": "false"})
            if r.status_code >= 300: raise RuntimeError("storage %s %s" % (r.status_code, r.text[:200]))
        except Exception as e:
            print("storage upload failed", str(e)[:200]); return None, "The file could not be uploaded right now. Please try again."
    else:
        import psycopg2
        blob = psycopg2.Binary(data)
    row = _q("""insert into files(sha256, size, mime, ext, backend, path, data, owner_id) values(?,?,?,?,?,?,?,?)
                on conflict(sha256) do update set sha256=excluded.sha256 returning id, sha256, size, mime, ext, backend, path, owner_id, created""",
             (sha, len(data), TYPES[ext], ext, be, path, blob, owner_id), one=True)
    return row, None

def read(fid):
    """(bytes, mime, ext) or None."""
    f = _q("select * from files where id=?", (fid,), one=True)
    if not f: return None
    if f["backend"] == "db": return bytes(f["data"] or b""), f["mime"], f["ext"]
    try:
        r = _sb("GET", "object/authenticated/%s/%s" % (BUCKET, f["path"]))
        if r.status_code == 200: return r.content, f["mime"], f["ext"]
        print("storage read", r.status_code, r.text[:150])
    except Exception as e: print("storage read failed", str(e)[:150])
    return None

def text_of(fid, limit=60_000):
    """Plain text of a stored PDF / Word / text file (for the AI assistant). '' if none."""
    got = read(fid)
    return text_of_bytes(got[0], got[2], limit) if got else ""

def text_of_bytes(data, ext, limit=60_000):
    try:
        import io
        if ext == "pdf":
            from pypdf import PdfReader
            return "\n".join((p.extract_text() or "") for p in PdfReader(io.BytesIO(data)).pages[:60])[:limit]
        if ext == "txt": return data.decode("utf-8", "ignore")[:limit]
        if ext in ("docx", "pptx"):
            import html, zipfile
            z = zipfile.ZipFile(io.BytesIO(data)); out = []
            names = ["word/document.xml"] if ext == "docx" else sorted(n for n in z.namelist() if re.match(r"ppt/slides/slide\d+\.xml$", n))
            for n in names[:80]:
                xml = z.read(n).decode("utf-8", "ignore")
                txt = re.sub(r"<[^>]+>", "", re.sub(r"<(w:tab|w:br|a:br)\b[^>]*>", " ", re.sub(r"</(w:p|a:p)>", "\n", xml)))      # one line per paragraph
                out.append(re.sub(r"\n\s*\n+", "\n", re.sub(r"[ \t\r]+", " ", html.unescape(txt))).strip())
            return "\n".join(out)[:limit]
    except Exception as e: print("text extract", str(e)[:150])
    return ""

REFS = ["select file_id as id from material_versions", "select file_id from submissions where file_id is not null",
        "select file_id from assignments where file_id is not null"]

def gc():
    """Remove blobs nothing refers to any more (only after their owner deleted the material/submission)."""
    try:
        refs = " union ".join(REFS)
        rows = _q(f"select id, backend, path from files where created < localtimestamp - interval '1 day' and id not in ({refs})")
        for f in rows:
            if f["backend"] == "supabase":
                try: _sb("DELETE", "object/%s" % BUCKET, json={"prefixes": [f["path"]]})
                except Exception as e: print("storage delete", str(e)[:120]); continue
            _q("delete from files where id=?", (f["id"],))
    except Exception as e: print("files gc", str(e)[:150])

def delete_all():
    """Fresh start: remove every stored blob from Supabase Storage (database copies go with the table). Returns how many were removed."""
    rows = _q("select path from files where backend='supabase'")
    n = 0
    for i in range(0, len(rows), 100):
        part = [r["path"] for r in rows[i:i + 100]]
        try: _sb("DELETE", "object/%s" % BUCKET, json={"prefixes": part}); n += len(part)
        except Exception as e: print("storage delete", str(e)[:120])
    return n

def usage():
    r = _q("select count(*) n, coalesce(sum(size),0) bytes, coalesce(sum(size) filter (where backend='db'),0) db_bytes from files", one=True)
    return dict(r, backend=backend(), max_mb=max_mb())
