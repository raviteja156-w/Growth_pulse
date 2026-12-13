"""Opens a student's or teacher's file INSIDE the app, for faculty only. Nothing is downloaded and there is never a public link.

/faculty/view/<kind>/<id>            what the file is: {type: image | pages | frame | text | none, ...}
/faculty/view/<kind>/<id>/page/<n>   one PDF page as a picture. Phones cannot show a PDF inside a web page, so the server draws the pages; zoom then works the same everywhere.

Every request checks again who is asking. kinds: t = 24-hour file (doubts, test photos), s = homework answer, a = homework question sheet, m = study material,
v = identity card waiting for a check, c = verified identity card opened from a doubt."""
import io, threading, time
from flask import Response, abort, jsonify, request, url_for
import file_vault as fv
import storage_manager as sm

try: import pypdfium2 as pdfium
except Exception as e: pdfium = None; print("pdf pages: pypdfium2 is not installed, the browser's own PDF view is used:", str(e)[:100])

H = None
MAX_PAGES = 60; WIDTH = 1500
_lock = threading.Lock()      # the PDF library is not safe in several threads at once
_keep = {}                    # the last few files for two minutes, so that reading 10 pages does not fetch the file 10 times from storage

def _bytes(key, load):
    now = time.time()
    for k in [k for k, v in list(_keep.items()) if now - v[0] > 120]: _keep.pop(k, None)
    got = _keep.get(key)
    if got: return got[1]
    data = load()
    if data:
        for k in sorted(list(_keep), key=lambda k: _keep.get(k, (0,))[0])[:max(0, len(_keep) - 3)]: _keep.pop(k, None)
        _keep[key] = (now, data)
    return data
def forget(kind, ids):
    """Called when files are deleted: their copy in memory goes at once."""
    for i in ids: _keep.pop((kind, i), None)

def n_pages(data):
    try:
        with _lock:
            d = pdfium.PdfDocument(data)
            try: return len(d)
            finally: d.close()
    except Exception as e: print("pdf open", str(e)[:120]); return 0
def page_jpeg(data, n):
    with _lock:
        d = pdfium.PdfDocument(data)
        try:
            if not 0 <= n < len(d): return None
            p = d[n]; w, h = p.get_size(); im = p.render(scale=min(WIDTH / max(w, 1), 2400 / max(h, 1), 4)).to_pil().convert("RGB")
        finally: d.close()
    b = io.BytesIO(); im.save(b, "JPEG", quality=82); return b.getvalue()

def register(app, helpers):
    global H; H = helpers; q = H.q

    def find(kind, i):
        """(name, ext, size, how to load it, address of the original) when this teacher may open it; otherwise 404."""
        uid = H.me()["id"]
        if kind == "t":
            f = fv.temp_get(i)
            if not f or not H.may_open(f, H.me()): abort(404)
            return f["filename"], f["ext"], lambda: (fv.temp_bytes(i) or [None])[0], url_for("temp_file", fid=i, view=1)
        if kind in ("s", "a", "m"):
            r = q({"s": "select s.file_id, s.filename from submissions s join assignments a on a.id=s.assignment_id where s.id=? and a.faculty_id=?",
                   "a": "select file_id, title as filename from assignments where id=? and faculty_id=?",
                   "m": "select v.file_id, v.filename from material_versions v join materials m on m.id=v.material_id where v.id=? and m.faculty_id=?"}[kind], (i, uid), one=True)
            f = q("select ext from files where id=?", (r["file_id"],), one=True) if r and r["file_id"] else None
            if not f: abort(404)
            return r["filename"] or "file", f["ext"], lambda: (sm.read(r["file_id"]) or [None])[0], url_for({"s": "file_submission", "a": "file_assignment", "m": "file_material"}[kind], view=1, **{{"s": "sid", "a": "aid", "m": "vid"}[kind]: i})
        if kind in ("v", "c"):      # v: student id, c: doubt id. Same rules as the pages that open the card directly
            if kind == "v": s = q("select u.id from users u join classes c on c.id=u.class_id where u.id=? and coalesce(u.role,'student')='student' and c.faculty_id=?", (i, uid), one=True)
            else: s = q("select d.user_id as id from class_doubts d join classes c on c.id=d.class_id where d.id=? and c.faculty_id=? and d.status<>'closed'", (i, uid), one=True)
            doc = fv.identity(s["id"]) if s else None
            if not doc or (doc["status"] == "verified") != (kind == "c"): abort(404)
            return doc["filename"], doc["ext"], lambda: (fv.identity_bytes(s["id"]) or [None])[0], url_for("faculty_verify_card", uid=i) if kind == "v" else url_for("faculty_doubt_card", did=i)
        abort(404)

    @H.faculty_only
    def faculty_view(kind, i):
        name, ext, load, src = find(kind, i); out = dict(name=name, ext=ext, src=src, down=src.replace("view=1", "") if "view=1" in src else "")
        if ext in ("png", "jpg", "webp"): return jsonify(**out, type="image")
        data = _bytes((kind, i), load)
        if not data: abort(404)
        if ext == "pdf":
            if kind in ("v", "c"): H.audit("identity_card_viewed", "%s #%d" % ("user" if kind == "v" else "doubt", i), "class teacher, opened in the app")
            n = n_pages(data) if pdfium else 0
            return jsonify(**out, type="pages", n=min(n, MAX_PAGES), total=n, page=url_for("faculty_view_page", kind=kind, i=i, n=0)[:-1]) if n else jsonify(**out, type="frame")
        text = sm.text_of_bytes(data, ext, 60_000).strip()
        return jsonify(**out, type="text" if text else "none", text=text)

    @H.faculty_only
    def faculty_view_page(kind, i, n):
        _, ext, load, _ = find(kind, i); data = _bytes((kind, i), load) if ext == "pdf" and pdfium and n < MAX_PAGES else None
        if not data: abort(404)
        try: jpg = page_jpeg(data, n)
        except Exception as e: print("pdf page", str(e)[:120]); jpg = None
        if not jpg: abort(404)
        r = Response(jpg, mimetype="image/jpeg"); r.headers["Cache-Control"] = "private, no-store"; return r

    app.add_url_rule("/faculty/view/<kind>/<int:i>", "faculty_view", faculty_view)
    app.add_url_rule("/faculty/view/<kind>/<int:i>/page/<int:n>", "faculty_view_page", faculty_view_page)
