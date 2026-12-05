#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Тесты меток сайтов и битов неполезного времени (core/receiver.py).

v1.8.0, замена test_video.py (П2 «видео = присутствие» удалён):
  - таблица site_marks в базе страниц ученика;
  - GET /site_mark: белый список useful_domains отвечает «полезный»
    без вопроса; метка КОРНЯ покрывает весь сайт; метка раздела —
    только раздел; гранулярность host + первый уровень пути;
  - POST /site_mark: постановка/обновление, ответ на корне затирает
    метки разделов, метку корня не перетирает ответ раздела;
  - POST /unuseful_beat: приёмник сам проверяет метку — бит за
    неразмеченный/полезный сайт НЕ уходит Пульсу; за неполезный —
    уходит с потолком с;
  - Origin-защита распространена и на новые маршруты.

Запуск:  python3 tests/test_site_marks.py — автономный офлайн-суит
(свой приёмник на 127.0.0.1 во временном каталоге; итог —
в последней строке вывода).
"""
import json
import os
import socket
import sqlite3
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

ROOT = tempfile.mkdtemp(prefix="hranitel-marks-")
os.environ["HRANITEL_STATE_DIR"] = os.path.join(ROOT, "state")
os.environ["HRANITEL_JOURNAL_DIR"] = os.path.join(ROOT, "journal")
os.environ["HRANITEL_CONF"] = os.path.join(ROOT, "hranitel.conf")
os.environ["HRANITEL_PAGES_DB"] = os.path.join(ROOT, "pages.db")
os.environ["HRANITEL_SOCKET"] = os.path.join(ROOT, "pulse.sock")
os.environ["HRANITEL_HOME"] = ROOT
os.environ["HRANITEL_EMULATION"] = "1"
# белый список для теста
os.environ["HRANITEL_RULE_USEFUL_DOMAINS"] = "stepik.org,coursera.org"

CORE_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "core"))
sys.path.insert(0, CORE_DIR)

import receiver   # noqa: E402

PASSED, FAILED = [], []
pulse_got = []          # что приёмник переслал «Пульсу»
EXT_ORIGIN = {"Origin": "chrome-extension://test"}


def check(name, cond, extra=""):
    if cond:
        PASSED.append(name)
        print(f"  ОК    {name}")
    else:
        FAILED.append(name)
        print(f"  ПАДА  {name}  {extra}")


class FakePulse(threading.Thread):
    """Мок демона: принимает одно соединение за раз, пишет ok."""

    def __init__(self, path):
        super().__init__(daemon=True)
        self.path = path
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.bind(path)
        self.sock.listen(8)
        self.running = True

    def run(self):
        while self.running:
            try:
                self.sock.settimeout(0.5)
                conn, _ = self.sock.accept()
            except (socket.timeout, OSError):
                continue
            try:
                buf = b""
                while not buf.endswith(b"\n"):
                    chunk = conn.recv(65536)
                    if not chunk:
                        break
                    buf += chunk
                if buf:
                    pulse_got.append(json.loads(buf.decode()))
                conn.sendall(b'{"ok": true}\n')
            except OSError:
                pass
            finally:
                conn.close()

    def stop(self):
        self.running = False
        try:
            self.sock.close()
        except OSError:
            pass


def req(method, path, payload=None, headers=None):
    base = "http://127.0.0.1:8790"
    data = json.dumps(payload).encode() if payload is not None else None
    hdrs = {"Content-Type": "application/json"} if data else {}
    if headers:
        hdrs.update(headers)
    r = urllib.request.Request(base + path, data=data, method=method,
                               headers=hdrs)
    try:
        with urllib.request.urlopen(r, timeout=10) as resp:
            body = resp.read().decode()
            try:
                return resp.status, json.loads(body)
            except ValueError:
                return resp.status, {"raw": body}
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read().decode())
        except ValueError:
            return e.code, {}


def main():
    print("=" * 72)
    print("ТЕСТ МЕТОК САЙТОВ И БИТОВ (receiver.py) — v1.8.0")
    print("=" * 72)

    fake = FakePulse(os.environ["HRANITEL_SOCKET"])
    fake.start()
    srv = ThreadingHTTPServer(("127.0.0.1", 8790), receiver.Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    time.sleep(0.2)

    try:
        # --------------------------------------------- гранулярность
        st = receiver.mark_status("https://www.YouTube.com/watch?v=1")
        check("host_section: www отбрасывается, регистр не важен",
              st["host"] == "youtube.com" and st["section"] == "watch")
        st2 = receiver.mark_status("https://youtube.com/watch?v=999")
        check("query не входит в раздел (?v=1 и ?v=999 — один раздел)",
              st2["section"] == "watch")
        st3 = receiver.mark_status("https://youtube.com/")
        check("корень сайта — пустой раздел", st3["section"] == "")

        # --------------------------------------------- белый список
        st = receiver.mark_status("https://stepik.org/course/123")
        check("белый список useful_domains: известен и полезен, без вопроса",
              st["known"] is True and st["useful"] is True
              and st["source"] == "whitelist")

        # --------------------------------------------- неизвестный сайт
        st = receiver.mark_status("https://vk.com/feed")
        check("неразмеченный сайт: known=False (капча спросит)",
              st["known"] is False and st["useful"] is None)

        # --------------------------------------------- постановка меток
        c, r = req("POST", "/site_mark",
                   {"url": "https://vk.com/feed", "useful": False},
                   headers=EXT_ORIGIN)
        check("POST /site_mark ставит метку раздела", c == 200 and r["ok"])
        st = receiver.mark_status("https://vk.com/feed?w=wall1")
        check("метка раздела отвечает known+useful=False",
              st["known"] is True and st["useful"] is False)
        st = receiver.mark_status("https://vk.com/im")
        check("другой раздел того же сайта всё ещё неизвестен",
              st["known"] is False)

        # ответ на КОРНЕ покрывает весь сайт
        c, r = req("POST", "/site_mark",
                   {"url": "https://ok.ru/", "useful": True}, headers=EXT_ORIGIN)
        check("POST /site_mark на корне ставит метку сайта", c == 200 and r["ok"])
        st = receiver.mark_status("https://ok.ru/any/deep/section")
        check("метка корня покрывает ЛЮБОЙ раздел сайта",
              st["known"] is True and st["useful"] is True)

        # метку корня не перетирает ответ раздела
        c, r = req("POST", "/site_mark",
                   {"url": "https://ok.ru/games", "useful": False},
                   headers=EXT_ORIGIN)
        check("ответ раздела НЕ перетирает метку корня",
              c == 200 and r.get("covered_by_root") is True
              and r.get("useful") is True)

        # повторная постановка обновляет метку
        c, r = req("POST", "/site_mark",
                   {"url": "https://vk.com/feed", "useful": True},
                   headers=EXT_ORIGIN)
        st = receiver.mark_status("https://vk.com/feed")
        check("повторная постановка обновляет метку раздела",
              st["known"] is True and st["useful"] is True)

        # --------------------------------------------- биты неполезности
        pulse_got.clear()
        c, r = req("POST", "/unuseful_beat",
                   {"url": "https://vk.com/feed", "s": 60}, headers=EXT_ORIGIN)
        check("бит за «полезный» (после смены метки) НЕ уходит Пульсу",
              c == 200 and r.get("ignored"))
        time.sleep(0.1)
        check("Пульс не получил ни одного бита", len(pulse_got) == 0)

        c, r = req("POST", "/unuseful_beat",
                   {"url": "https://vk.com/feed", "s": 60}, headers=EXT_ORIGIN)
        req("POST", "/site_mark",
            {"url": "https://vk.com/feed", "useful": False}, headers=EXT_ORIGIN)
        pulse_got.clear()
        c, r = req("POST", "/unuseful_beat",
                   {"url": "https://vk.com/feed", "s": 60}, headers=EXT_ORIGIN)
        check("бит за «неполезный» раздел уходит Пульсу",
              c == 200 and r.get("ok") and not r.get("ignored"))
        time.sleep(0.15)
        check("Пульс получил бит unuseful_beat с host и section",
              len(pulse_got) == 1 and pulse_got[0].get("cmd") == "unuseful_beat"
              and pulse_got[0].get("host") == "vk.com"
              and pulse_got[0].get("section") == "feed")

        pulse_got.clear()
        c, r = req("POST", "/unuseful_beat",
                   {"url": "https://unknown-site.io/page", "s": 60},
                   headers=EXT_ORIGIN)
        check("бит за неразмеченный сайт отклонён приёмником",
              c == 200 and r.get("ignored"))
        time.sleep(0.1)
        check("Пульс снова пуст", len(pulse_got) == 0)

        pulse_got.clear()
        c, r = req("POST", "/unuseful_beat",
                   {"url": "https://vk.com/feed", "s": 999999},
                   headers=EXT_ORIGIN)
        time.sleep(0.15)
        check("потолок с на один бит (999999 → 300)",
              len(pulse_got) == 1 and pulse_got[0].get("s") == 300)

        # --------------------------------------------- белый список битов
        pulse_got.clear()
        c, r = req("POST", "/unuseful_beat",
                   {"url": "https://stepik.org/course/1", "s": 60},
                   headers=EXT_ORIGIN)
        check("бит за сайт из белого списка НЕ уходит",
              c == 200 and r.get("ignored"))

        # --------------------------------------------- Origin-защита
        c, _ = req("POST", "/site_mark", {"url": "https://x.ru/", "useful": True},
                   headers={"Origin": "https://evil.example"})
        check("чужой Origin не может ставить метки (403)", c == 403)
        c, _ = req("POST", "/unuseful_beat", {"url": "https://vk.com/feed"},
                   headers={"Origin": "null"})
        check("Origin: null не может слать биты (403)", c == 403)
        c, stt = req("GET", "/site_mark?url=https://vk.com/feed",
                     headers={"Origin": "https://evil.example"})
        check("чужой Origin не может и читать метки (403)", c == 403)

        # --------------------------------------------- список меток
        c, lst = req("GET", "/site_marks", headers=EXT_ORIGIN)
        hosts = {m["host"] for m in lst.get("marks", [])}
        check("GET /site_marks отдаёт все метки",
              c == 200 and {"vk.com", "ok.ru"} <= hosts)

        # --------------------------------------------- журнал страниц жив
        c, _ = req("POST", "/log",
                   {"url": "https://vk.com/feed", "title": "t", "text": "x"},
                   headers=EXT_ORIGIN)
        check("POST /log по-прежнему пишет страницы (200)", c == 200)

        # --- Р2: отрицательный Content-Length и защита Host
        import http.client as _hc
        _conn = _hc.HTTPConnection("127.0.0.1", 8790, timeout=5)
        _conn.request("POST", "/log", body=b"",
                      headers={"Content-Length": "-1", **EXT_ORIGIN})
        _r_neg = _conn.getresponse()
        _r_neg.read(); _conn.close()
        check("Р2 POST /log с Content-Length: -1 отклонён (400)",
              _r_neg.status == 400, _r_neg.status)

        c_host, _ = req("GET", "/site_marks",
                        headers={"Host": "evil.example", **EXT_ORIGIN})
        check("Р2 GET /site_marks с чужим Host отклонён (403)",
              c_host == 403, c_host)

        # --------------------------------------------- конкурентный доступ
        errs = []

        def hammer():
            try:
                for i in range(20):
                    req("POST", "/site_mark",
                        {"url": f"https://site{i % 5}.io/sec{i % 3}",
                         "useful": bool(i % 2)}, headers=EXT_ORIGIN)
            except Exception as e:      # noqa: BLE001
                errs.append(str(e))

        threads = [threading.Thread(target=hammer) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        check("конкурентная постановка 80 меток из 4 потоков без ошибок",
              not errs, "; ".join(errs[:2]))
        con = sqlite3.connect(os.environ["HRANITEL_PAGES_DB"])
        n = con.execute("SELECT COUNT(*) FROM site_marks").fetchone()[0]
        con.close()
        check("все метки в базе (15 новых + vk.com/feed + ok.ru = 17)",
              n == 17, f"в базе {n}")

    finally:
        srv.shutdown()
        fake.stop()
        import shutil
        shutil.rmtree(ROOT, ignore_errors=True)

    print(f"\nИТОГ: {len(PASSED)} ок, {len(FAILED)} падений")
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
