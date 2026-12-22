"""Клиент веб-панели для tests/web_tests.sh: вход и один запрос к API, вывод «код тело».

  web_client.py BASE ЛОГИН ПАРОЛЬ ПУТЬ [JSON]    ЛОГИН «-» — без входа (только GET)
Сервис для его операций — переменная SVC (awg|wg), уходит заголовком X-Service.
Код 000 — соединение сброшено или не установлено.
"""
import http.cookiejar
import json
import os
import ssl
import sys
import urllib.error
import urllib.request

base, user, password, path = sys.argv[1:5]
body = sys.argv[5] if len(sys.argv) > 5 and sys.argv[5] else None
host = base.split("/")[2]
tls = ssl.create_default_context()
tls.check_hostname, tls.verify_mode = False, ssl.CERT_NONE       # самоподписанный сертификат стенда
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
    if code != 200:
        print(f"{code:03d} login failed")
        sys.exit(0)
    csrf = json.loads(call("session")[1])["csrf"]
code, text = call(path, body, csrf)
try:
    text = json.dumps(json.loads(text), ensure_ascii=False)
except ValueError:
    pass
print(f"{code:03d} {text}")
