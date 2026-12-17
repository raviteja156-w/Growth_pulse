"""Shared test helper: the admin login is now password + authenticator code (2FA)."""
import sys
SECRET = "JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP"
def admin_in(c, pw, poster=None):
    A = sys.modules["app"]; import twofa
    p = poster or (lambda cl, url, data, **k: cl.post(url, data=data, **k))
    p(c, "/adminlogin", {"u": "adm", "p": pw})
    A.q("delete from settings where key='admin_totp_step'")          # each code works once; tests log in many times in 30 s
    return p(c, "/adminlogin", {"code": twofa.now(SECRET)})

_n = [400000000000]
def pay_form(**extra):
    """A valid payment form: a new 12-digit UTR and a screenshot that differs from every earlier one."""
    import io, os
    from PIL import Image
    b = io.BytesIO(); Image.frombytes("RGB", (20, 20), os.urandom(1200)).save(b, "PNG"); b.seek(0); _n[0] += 1
    return dict({"shot": (b, "s.png"), "utr": str(_n[0])}, **extra)
