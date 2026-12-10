"""Shared test helper: the admin login is now password + authenticator code (2FA)."""
import sys
SECRET = "JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP"
def admin_in(c, pw, poster=None):
    A = sys.modules["app"]; import twofa
    p = poster or (lambda cl, url, data, **k: cl.post(url, data=data, **k))
    p(c, "/adminlogin", {"u": "adm", "p": pw})
    A.q("delete from settings where key='admin_totp_step'")          # each code works once; tests log in many times in 30 s
    return p(c, "/adminlogin", {"code": twofa.now(SECRET)})
