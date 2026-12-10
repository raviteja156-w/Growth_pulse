"""Time-based one-time codes (RFC 6238, the 6-digit codes of Google / Microsoft Authenticator) for the admin login.
No outside service: the code is computed from a shared secret and the current time."""
import base64, hashlib, hmac, secrets, struct, time
from urllib.parse import quote

STEP = 30

def new_secret(): return base64.b32encode(secrets.token_bytes(20)).decode().rstrip("=")

def _key(secret):
    s = (secret or "").replace(" ", "").upper()
    return base64.b32decode(s + "=" * (-len(s) % 8))

def code_at(secret, step):
    h = hmac.new(_key(secret), struct.pack(">Q", step), hashlib.sha1).digest()
    o = h[-1] & 15
    return "%06d" % ((struct.unpack(">I", h[o:o + 4])[0] & 0x7FFFFFFF) % 1_000_000)

def now(secret): return code_at(secret, int(time.time()) // STEP)

def verify(secret, code, last_step=0, window=1):
    """Returns the matching time step (to block reuse of the same code), or None. Allows +/- 30 seconds of clock drift."""
    code = "".join(c for c in (code or "") if c.isdigit())
    if len(code) != 6 or not secret: return None
    t = int(time.time()) // STEP
    for st in range(t - window, t + window + 1):
        if st > (last_step or 0) and hmac.compare_digest(code_at(secret, st), code): return st
    return None

def uri(secret, account, issuer="GrowthPulse"):
    return f"otpauth://totp/{quote(issuer)}:{quote(account)}?secret={secret}&issuer={quote(issuer)}&digits=6&period={STEP}"

def qr_svg(text):
    """Inline SVG data URI of a QR code (segno is pure Python). Returns '' if the library is missing."""
    try:
        import segno
        return segno.make(text, error="m").svg_data_uri(scale=5, dark="#000", light="#fff", border=2)
    except Exception: return ""
