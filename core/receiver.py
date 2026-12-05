#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Приёмник страниц — локальный HTTP-сервер на 127.0.0.1:8787.

Принимает от расширения браузера POST /log с текстом посещённых
страниц и пишет в SQLite. Дедуп: один и тот же URL не чаще раза
в 10 минут. Пользовательская служба systemd --user.

v1.8.0 — П2 «видео = присутствие» упразднён (решение владельца,
вопрос 2); вместо него — МЕТКИ САЙТОВ и списание неполезного времени:
  - таблица site_marks (host, section, useful, источник, времена):
    ответы контекстной капчи «Это полезный сайт?» хранятся ЗДЕСЬ,
    в базе ученика, — сервер UI (root) их только читает;
  - GET /site_mark?url=… — есть ли метка для (хост, раздел)?
    Белый список useful_domains (Правила года) отвечает «полезный»
    без вопроса. Ответ на корне сайта (section="") покрывает хост
    целиком — новые разделы уже не спрашивают;
  - POST /site_mark {url, useful} — поставить/обновить метку
    (расширение — из капчи, UI — из журнала меток);
  - POST /unuseful_beat {url, s} — бит неполезного времени с видимой
    вкладки: приёмник ПРОВЕРЯЕТ метку (шлём только за размеченный
    «не полезным» сайт) и пересылает Пульсу; тот копит unuseful_s,
    вердикт сравнивает с нормой чистую работу;
  - гранулярность: хост + первый уровень пути (вопрос 3, вариант А),
    лимита вопросов в день НЕТ (решение владельца).

v1.7.0 (унаследовано, ревью 3):
  - Origin: null ОТКЛОНЁН: его подделывают песочницы iframe и data:-
    страницы. Легитимные локальные клиенты (curl, urllib) Origin не
    шлют ВООБЩЕ, расширение шлёт chrome-extension://…;
  - соединение SQLite — ОДНО на процесс под блокировкой: wal,
    читатели вечера не блокируются.

Состав модуля (v1.14.0):
  - db()/init_db — схема SQLite: pages (url, заголовок, текст до
    1500 символов, инкогнито) и site_marks (host+section, useful,
    источник, первое/последнее время; уникальный индекс host+section);
  - дедуп _seen_recently/_remember: один URL не чаще раза в 10 минут,
    журнал адресов ограничен (MAX_DEDUP_ENTRIES);
  - метки сайтов: mark_status / mark_set / marks_list; гранулярность —
    хост + первый уровень пути; лимита вопросов в день НЕТ (решение
    владельца); белый список useful_domains сильнее любых меток;
  - _forward_to_pulse — пересылка битов неполезного времени и
    присутствия в Пульс по unix-сокету (таймаут 3 с).
Инварианты:
  - слушает только 127.0.0.1; пишут лишь расширения браузера и
    локальные клиенты (проверка Host + Origin, Origin: null — отказ);
  - база открывается один раз на процесс, доступ под _con_lock (WAL);
  - приёмник не судит и не наказывает — только принимает, хранит
    и пересылает; судьба дня решается в судье по числам отчёта.
Взаимодействует: common (PAGES_DB, SOCKET_PATH, touch_ext_seen),
rules (host_section, полезные домены), logs; базу вечером читает
report.collect_pages, события забирает Пульс.
"""
import json
import os
import socket
import sqlite3
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys_path = os.path.join(os.path.dirname(os.path.abspath(__file__)))
import sys
sys.path.insert(0, sys_path)
from common import PAGES_DB, SOCKET_PATH, touch_ext_seen  # noqa: E402
import logs                 # noqa: E402
import rules as rules_mod  # noqa: E402

# окно дедупа: один и тот же URL пишется не чаще раза в 10 минут
DEDUP_S = 600
# потолок журнала дедупа; самые старые записи вырезаются (_remember)
MAX_DEDUP_ENTRIES = 2000
last_seen = {}   # url -> epoch
_dedup_lock = threading.Lock()   # v1.2.2 (баг №9): потоки делят словарь

# одно соединение на процесс + блокировка (ревью 3)
_con = None
_con_lock = threading.Lock()


def db():
    """Соединение с базой страниц (лениво, одно на процесс)."""
    global _con
    with _con_lock:
        if _con is None:
            os.makedirs(os.path.dirname(PAGES_DB), exist_ok=True)
            _con = sqlite3.connect(PAGES_DB, check_same_thread=False)
            _con.execute("PRAGMA journal_mode=WAL")
            # страницы расширения: текст хранится обрезанным (до 1500)
            _con.execute("""CREATE TABLE IF NOT EXISTS pages(
                id INTEGER PRIMARY KEY,
                ts TEXT NOT NULL,
                url TEXT NOT NULL,
                title TEXT,
                text TEXT,
                incognito INTEGER DEFAULT 0)""")
            _con.execute("CREATE INDEX IF NOT EXISTS idx_pages_ts ON pages(ts)")
            # v1.8.0: метки полезности сайтов (контекстная капча)
            _con.execute("""CREATE TABLE IF NOT EXISTS site_marks(
                id INTEGER PRIMARY KEY,
                host TEXT NOT NULL,
                section TEXT NOT NULL DEFAULT '',
                useful INTEGER NOT NULL,
                source TEXT NOT NULL DEFAULT 'captcha',
                first_ts TEXT NOT NULL,
                last_ts TEXT NOT NULL)""")
            _con.execute("""CREATE UNIQUE INDEX IF NOT EXISTS
                idx_site_marks ON site_marks(host, section)""")
            _con.commit()
        return _con


def init_db():
    """Совместимость: подготовить базу и вернуть соединение."""
    # схема создаётся в db(): таблицы pages и site_marks (+индексы);
    # отдельная точка входа оставлена для совместимости вызовов
    return db()


def _forward_to_pulse(msg, timeout=3):
    """Переслать команду Пульсу через его unix-сокет. (ok, ответ|ошибка)."""
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    # таймаут на connect/recv (по умолчанию 3 с): лежачий Пульс не
    # подвешивает поток приёмника в ожидании ответа
    s.settimeout(timeout)
    try:
        s.connect(SOCKET_PATH)
        s.sendall((json.dumps(msg) + "\n").encode())
        buf = b""
        while not buf.endswith(b"\n"):
            chunk = s.recv(65536)
            if not chunk:
                break
            buf += chunk
        return True, buf.decode("utf-8", errors="replace")
    # Пульс недоступен/сокета нет: (False, причина) — вызывающий код
    # ответит клиенту 502, работа приёмника не прерывается
    except (OSError, ValueError) as e:
        return False, str(e)[:160]
    finally:
        s.close()


def _remember(url, now):
    """Запомнить URL для дедупликации — с ограничением размера журнала.

    v1.2.1: без ограничителя словарь рос весь год (десятки тысяч URL).
    v1.2.2: вызывается только под _dedup_lock.
    """
    # режем 1000 самых старых записей — журнал не растёт весь год
    if len(last_seen) >= MAX_DEDUP_ENTRIES:
        for old_url in sorted(last_seen, key=last_seen.get)[:1000]:
            del last_seen[old_url]
    last_seen[url] = now


def _seen_recently(url, now):
    """Дедуп-проверка (под _dedup_lock, v1.2.2: атомарно с записью)."""
    with _dedup_lock:
        if now - last_seen.get(url, 0) < DEDUP_S:
            return True          # недавно писали — не трогаем словарь
        _remember(url, now)
        return False


# ------------------------------------------------------------- метки сайтов

def _ts():
    """Локальная метка времени ГГГГ-ММ-ДДTЧЧ:ММ:СС (для site_marks)."""
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime())


def _mark_lookup(host, section):
    """Метка для (хост, раздел): None | (useful: bool, source).

    Порядок: метка КОРНЯ сайта покрывает весь хост (ответ на корне
    помечает сайт целиком), затем метка конкретного раздела.
    v1.8.0-ревью: и чтение — под _con_lock: соединение одно на процесс
    и делится между потоками; чтение без замка во время чужой
    транзакции полагается на удачный режим сборки sqlite.
    """
    con = db()
    for sec in ("", section):
        with _con_lock:
            row = con.execute(
                "SELECT useful, source FROM site_marks "
                "WHERE host = ? AND section = ?", (host, sec)).fetchone()
        if row is not None:
            return bool(row[0]), str(row[1] or "captcha")
    return None


def mark_status(url):
    """Полный статус метки для URL: dict для расширения/UI.

    Белый список useful_domains сильнее меток: он приходит из «Правил
    года» (решение владельца) и капчи не спрашивает.
    """
    host, section = rules_mod.host_section(url)
    if not host:
        return {"ok": False, "error": "не разобрать URL"}
    ru = rules_mod.rules()
    if rules_mod.url_is_useful(url, ru):
        return {"ok": True, "host": host, "section": section,
                "known": True, "useful": True, "source": "whitelist"}
    found = _mark_lookup(host, section)
    if found is None:
        return {"ok": True, "host": host, "section": section,
                "known": False, "useful": None, "source": None}
    useful, source = found
    return {"ok": True, "host": host, "section": section,
            "known": True, "useful": useful, "source": source}


def mark_set(url, useful, source="captcha"):
    """Поставить/обновить метку. Ответ на корне покрывает весь хост."""
    # гранулярность метки — хост + первый уровень пути (вопрос 3,
    # вариант А); лимита вопросов в день НЕТ (решение владельца)
    host, section = rules_mod.host_section(url)
    if not host:
        return {"ok": False, "error": "не разобрать URL"}
    useful_b = bool(useful)
    now = _ts()
    con = db()
    with _con_lock:
        if section == "":
            # корень сайта: прежние метки разделов больше не нужны
            con.execute("DELETE FROM site_marks WHERE host = ?", (host,))
        else:
            # метка на корне сильнее — её не перетираем ответом раздела
            root = con.execute(
                "SELECT useful FROM site_marks "
                "WHERE host = ? AND section = ''", (host,)).fetchone()
            if root is not None:
                return {"ok": True, "host": host, "section": "",
                        "covered_by_root": True,
                        "useful": bool(root[0]), "source": source}
        con.execute(
            "INSERT INTO site_marks(host, section, useful, source,"
            " first_ts, last_ts) VALUES (?,?,?,?,?,?) "
            "ON CONFLICT(host, section) DO UPDATE SET "
            "useful=excluded.useful, source=excluded.source,"
            " last_ts=excluded.last_ts",
            (host, section, 1 if useful_b else 0, str(source)[:20], now, now))
        con.commit()
    logs.info("receiver", "site_mark_set",
              host=host, section=section, useful=useful_b, source=source)
    return {"ok": True, "host": host, "section": section,
            "useful": useful_b, "source": source}


def marks_list(limit=500):
    """Все метки (экран UI «Журнал → Страницы и метки», тесты)."""
    con = db()
    with _con_lock:
        rows = con.execute(
            "SELECT host, section, useful, source, first_ts, last_ts "
            "FROM site_marks ORDER BY last_ts DESC LIMIT ?",
            (int(limit),)).fetchall()
    return [{"host": r[0], "section": r[1], "useful": bool(r[2]),
             "source": r[3], "first_ts": r[4], "last_ts": r[5]}
            for r in rows]


class Handler(BaseHTTPRequestHandler):
    """Маршруты приёмника: /ping, /site_mark, /site_marks, /log,
    /unuseful_beat, /presence. Запись — только от расширений браузера
    и локальных клиентов (анти-CSRF: проверка Host и Origin)."""
    def log_message(self, *a):    # тишина в журнале
        """Подавить стандартный access-лог BaseHTTPRequestHandler."""
        pass

    # v1.8.0-ревью: «молчащий» клиент не висит в потоке вечно
    # (у сервера UI уже есть timeout=30, у приёмника не было).
    timeout = 30

    # v1.2.2 (баг №10): допускаем только Origin расширений браузера.
    # «null» НЕ проходит — его подделывают песочницы iframe/data:-страницы;
    # честные локальные клиенты (curl, urllib) Origin не шлют вовсе.
    _ALLOWED_ORIGINS = ("chrome-extension://", "moz-extension://",
                        "safari-extension://")

    def _host_ok(self):
        """Host-заголовок указывает на этот компьютер (анти-DNS-rebinding)."""
        host = (self.headers.get("Host") or "").strip().lower()
        if host.startswith("["):
            name = host.split("]", 1)[0] + "]" if "]" in host else host
        else:
            name = host.rsplit(":", 1)[0] if ":" in host else host
        return name in ("127.0.0.1", "localhost", "[::1]", "::1", "")

    def _origin_ok(self):
        """Origin отсутствует (не браузерный клиент) или расширение;
        «null» (песочница iframe/data:) не допускается."""
        origin = (self.headers.get("Origin") or "").strip()
        if not origin:
            return True     # не браузерный клиент / без preflight
        if origin == "null":
            return False    # песочница iframe / data:-страница
        return origin.startswith(self._ALLOWED_ORIGINS)

    def _origin_is_extension(self):
        """Клиент — именно расширение браузера (Origin …-extension://…)."""
        # v1.8.1-r8: именно РАСШИРЕНИЕ (Origin chrome-extension://…),
        # а не локальный curl/urllib доктора — только такой визит
        # отмечается как «контакт расширения».
        origin = (self.headers.get("Origin") or "").strip()
        return origin.startswith(self._ALLOWED_ORIGINS)

    def _note_ext_contact(self):
        """Отметить контакт расширения (живость — по факту визита)."""
        # v1.8.1-r8: «живо ли расширение» — по факту визита, а не по
        # догадкам «есть страницы или нет» (жалоба 2026-12-02).
        if self._origin_is_extension():
            touch_ext_seen()

    def _cors(self):
        """CORS-заголовки; Origin отражается только для расширений."""
        # v1.2.2: отражаем только Origin расширений (не «*» всему свету)
        origin = (self.headers.get("Origin") or "").strip()
        if origin.startswith(self._ALLOWED_ORIGINS):
            self.send_header("Access-Control-Allow-Origin", origin)
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Access-Control-Allow-Methods", "POST, GET, OPTIONS")

    def _reject(self, code, why):
        """Отказ: осушить тело (до 64 КБ), ответить текстом и закрыть."""
        try:
            cl = int(self.headers.get("Content-Length") or 0)
            if 0 < cl <= 65536:
                self.rfile.read(cl)
        except (ValueError, OSError):
            pass
        self.close_connection = True
        self.send_response(code)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(why.encode())))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(why.encode())

    def _send_json(self, payload, code=200):
        """JSON-ответ с CORS-заголовками (ensure_ascii=False)."""
        body = json.dumps(payload, ensure_ascii=False)
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body.encode())))
        self._cors()
        self.end_headers()
        self.wfile.write(body.encode())

    def do_OPTIONS(self):
        """Preflight CORS — разрешаем только «своим» (Host + Origin)."""
        if not self._host_ok() or not self._origin_ok():
            self._reject(403, "Origin/Host запрещён")
            return
        self.send_response(204)
        self._cors()
        self.end_headers()

    def _read_json(self):
        """Тело запроса как JSON; None — пусто, больше 1 МБ или битое."""
        try:
            length = int(self.headers.get("Content-Length", "0") or 0)
        except ValueError:
            return None
        if length <= 0 or length > (1 << 20):
            return None
        try:
            return json.loads(self.rfile.read(length).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return None

    def _unuseful_beat(self, body):
        """Бит неполезного времени: проверить метку и переслать Пульсу."""
        url = str(body.get("url") or "")[:2000]
        try:
            s = max(5, min(300, int(float(body.get("s") or 60))))
        except (TypeError, ValueError):
            s = 60
        st = mark_status(url)
        if not st.get("ok"):
            self._send_json(st, 400)
            return
        if not st.get("known"):
            self._send_json({"ok": True, "ignored": "сайт не размечен",
                             **{k: st[k] for k in ("host", "section")}})
            return
        if st.get("useful"):
            self._send_json({"ok": True, "ignored": "сайт размечен полезным",
                             **{k: st[k] for k in ("host", "section")}})
            return
        ok, resp = _forward_to_pulse(
            {"cmd": "unuseful_beat", "host": st["host"],
             "section": st["section"], "s": s})
        if not ok:
            logs.warn("receiver", "unuseful_forward_failed", error=resp)
            self._send_json({"ok": False,
                             "error": "Пульс недоступен: " + resp}, 502)
            return
        logs.dbg("receiver", "unuseful_forwarded",
                 host=st["host"], section=st["section"], s=s)
        self._send_json({"ok": True, "host": st["host"],
                         "section": st["section"], "s": s})

    def _presence(self, body):
        """v1.9.0: присутствие активной вкладки (фон расширения → Пульс).

        Пустой/неразборчивый URL = «ушёл с сайта» (вкладка chrome://,
        браузер без страниц) — это тоже сигнал: луп «неполезного
        сайта» гасим. Год не начат — Пульс сам не включит луп
        (как у капч/апелляций, жалоба №3 из v1.8.2).
        """
        url = str(body.get("url") or "")[:2000]
        st = mark_status(url) if url else None
        unuseful = bool(st and st.get("ok") and st.get("known")
                        and st.get("useful") is False)
        host = (st or {}).get("host") or ""
        section = (st or {}).get("section") or ""
        ok, resp = _forward_to_pulse(
            {"cmd": "presence", "unuseful": unuseful,
             "host": host, "section": section})
        if not ok:
            # Пульс недоступен — не беда: луп не включится, а при
            # восстановлении связи очередной отчёт всё выровняет
            logs.dbg("receiver", "presence_forward_failed", error=resp)
            self._send_json({"ok": False,
                             "error": "Пульс недоступен: " + resp}, 502)
            return
        self._send_json({"ok": True, "unuseful": unuseful,
                         "host": host, "section": section})

    def do_GET(self):
        """Чтение: /ping (живость), /site_mark?url=… (статус метки),
        /site_marks?limit=… (журнал меток для UI/тестов)."""
        if not self._host_ok() or not self._origin_ok():
            self._reject(403, "Origin/Host запрещён")
            return
        parsed = urllib.parse.urlsplit(self.path)
        # v1.8.1-r8: пульс расширения (фен стучит раз в 30 с) — живость
        # видна даже когда страницы не открывали
        if parsed.path == "/ping":
            self._note_ext_contact()
            self._send_json({"ok": True, "ts": int(time.time())})
            return
        if parsed.path == "/site_mark":
            self._note_ext_contact()
            qs = urllib.parse.parse_qs(parsed.query)
            url = (qs.get("url") or [""])[0]
            if not url:
                self._send_json({"ok": False, "error": "нужен параметр url"}, 400)
                return
            self._send_json(mark_status(url))
            return
        if parsed.path == "/site_marks":
            qs = urllib.parse.parse_qs(parsed.query)
            try:
                lim = max(1, min(2000, int((qs.get("limit") or ["500"])[0])))
            except ValueError:
                lim = 500
            self._send_json({"ok": True, "marks": marks_list(lim)})
            return
        self.send_response(404)
        self._cors()
        self.end_headers()

    def do_POST(self):
        """Запись: /site_mark (метка), /unuseful_beat, /presence,
        /log (страница от расширения)."""
        # v1.2.2 (баг №10): анти-CSRF — чужой Origin (обычный сайт)
        # не пишет в базу страниц фейковые записи и не правит метки
        if not self._host_ok() or not self._origin_ok():
            self._reject(403, "Origin/Host запрещён: пишут только расширения "
                             "браузера и локальные клиенты")
            return
        self._note_ext_contact()
        parsed = urllib.parse.urlsplit(self.path)
        if parsed.path == "/site_mark":
            body = self._read_json()
            if not body or "url" not in body:
                self._send_json({"ok": False, "error": "нужны url и useful"}, 400)
                return
            self._send_json(mark_set(body["url"], body.get("useful"),
                                     source=str(body.get("source")
                                                or "captcha")[:20]))
            return
        if parsed.path == "/unuseful_beat":
            body = self._read_json()
            if not body or "url" not in body:
                self._send_json({"ok": False, "error": "нужны url и s"}, 400)
                return
            self._unuseful_beat(body)
            return
        if parsed.path == "/presence":
            body = self._read_json()
            if not body:
                self._send_json({"ok": False, "error": "нужно тело"}, 400)
                return
            self._presence(body)
            return
        if parsed.path != "/log":
            self.send_response(404)
            self._cors()
            self.end_headers()
            return
        try:
            length = int(self.headers.get("Content-Length", "0") or 0)
        except ValueError:
            length = 0
        if length <= 0:
            self.send_response(400)
            self._cors()
            self.end_headers()
            return
        if length > (3 << 20):
            # гигантское тело: осушаем соединение, чтобы клиент не словил
            # обрыв, и вежливо отказываем
            logs.warn("receiver", "page_too_big", size=length)
            left = length
            while left > 0:
                chunk = self.rfile.read(min(65536, left))
                if not chunk:
                    break
                left -= len(chunk)
            self.send_response(413)
            self._cors()
            self.end_headers()
            return
        try:
            body = json.loads(self.rfile.read(length).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            body = None
        if not body or "url" not in body:
            self.send_response(400)
            self._cors()
            self.end_headers()
            return
        url = str(body["url"])[:2000]
        now = time.time()
        # v1.2.2 (баг №9): дедуп атомарно под блокировкой
        if _seen_recently(url, now):
            logs.dbg("receiver", "page_dedup",
                     host=url.split("/", 3)[2] if url.count("/") > 2 else "")
            self.send_response(208)      # уже записали недавно
            self._cors()
            self.end_headers()
            return
        con = db()
        with _con_lock:
            con.execute(
                "INSERT INTO pages(ts, url, title, text, incognito) "
                "VALUES (?,?,?,?,?)",
                (time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime()),
                 url, str(body.get("title", ""))[:300],
                 str(body.get("text", ""))[:1500],
                 1 if body.get("incognito") else 0))
            con.commit()
        logs.dbg("receiver", "page_stored",
                 host=(url.split("/", 3)[2] if url.count("/") > 2 else url),
                 incognito=bool(body.get("incognito")),
                 size=length)
        self.send_response(200)
        self._cors()
        self.end_headers()
        self.wfile.write(b"ok")


def main():
    """Запуск службы: подготовить базу и крутить потокобезопасный
    HTTP-сервер (127.0.0.1:8787)."""
    db()
    # v1.2.1: потокобезопасный сервер
    ThreadingHTTPServer(("127.0.0.1", 8787), Handler).serve_forever()


if __name__ == "__main__":
    main()
