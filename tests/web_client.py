"""Web panel client for tests/web_tests.sh: log in and send one API request, print "code body".

  web_client.py BASE USER PASSWORD PATH [JSON]    USER "-" skips login (GET only)
The service for service ops comes from SVC (awg|wg) and goes out as the X-Service header.
Code 000: the connection was reset or never established.
"""
import contextlib
import http.cookiejar
import json
import os
import ssl
import sys
import urllib.error
import urllib.request
from http import HTTPStatus

base, user, password, path = sys.argv[1:5]
body = sys.argv[5] if len(sys.argv) > 5 and sys.argv[5] else None
host = base.split("/")[2]
tls = ssl.create_default_context()
tls.check_hostname, tls.verify_mode = False, ssl.CERT_NONE       # the bed's self-signed certificate
opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()),
                                     urllib.request.HTTPSHandler(context=tls))


def call(p, data=None, csrf=""):
    req = urllib.request.Request(base + "api/" + p, data=None if data is None else data.encode(),
                                 headers={"Content-Type": "application/json", "X-CSRF-Token": csrf,
                                          "Origin": "https://" + host, "X-Service": os.environ.get("SVC", "")})
    try:
        with opener.open(req, timeout=60) as r:
            return r.status, r.read().decode(errors="replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode(errors="replace")
    except OSError:
        return 0, ""


csrf = ""
if user != "-":
    call("session")
    code, _ = call("login", json.dumps({"user": user, "password": password}))
    if code != HTTPStatus.OK:
        print(f"{code:03d} login failed")
        sys.exit(0)
    csrf = json.loads(call("session")[1])["csrf"]
code, text = call(path, body, csrf)
with contextlib.suppress(ValueError):
    text = json.dumps(json.loads(text), ensure_ascii=False)
print(f"{code:03d} {text}")
