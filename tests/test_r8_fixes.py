#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Тест сборки v1.8.1-r8 (боевые жалобы 2026-12-02, после r7).

Проверяется:
  A. Приёмник 8787: /ping + «контакт расширения» (mtime-метка):
     живость расширения теперь видна ФАКТОМ, а не догадкой «страниц нет»;
     Origin без расширения (curl/doctor) контакт НЕ отмечает.
  B. hranitel-aw.service: QT_QPA_PLATFORM=offscreen — aw-qt больше
     не валился на трей-иконке Qt («Could not load the Qt platform
     plugin "xcb"», рестарт-луп №200+ в журнале); install.sh ставит
     libxcb-cursor0 и генерирует локаль ru_RU.UTF-8.
  C. Отчёт дня: «Полнота телеметрии» объясняет ПОЧЕМУ молчит каждый
     источник + строка «Отчёт собран в HH:MM» (жалоба: «враки — браузер
     открыт и расширение включено, а панель твердит „молчит“»).
  D. Статика: сторож rc=0, флаги запуска (--lang=ru, browser_flags),
     пульс приёмника в background.js, версия манифеста.

Запуск:  python3 tests/test_r8_fixes.py — автономный офлайн-суит
(итог — в последней строке вывода).
"""
import http.client
import json
import os
import shutil
import sys
import tempfile
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
PROJ = os.path.abspath(os.path.join(HERE, ".."))
CORE = os.path.join(PROJ, "core")

TMP = tempfile.mkdtemp(prefix="hranitel-r8-")
os.environ["HRANITEL_STATE_DIR"] = os.path.join(TMP, "state")
os.environ["HRANITEL_JOURNAL_DIR"] = os.path.join(TMP, "journal")
os.environ["HRANITEL_CONF"] = os.path.join(TMP, "hranitel.conf")
os.environ["HRANITEL_PAGES_DB"] = os.path.join(TMP, "pages.db")
os.environ["HRANITEL_EXT_SEEN"] = os.path.join(TMP, "ext_seen")
os.environ["HRANITEL_SOCKET"] = os.path.join(TMP, "pulse.sock")
os.environ["HRANITEL_LOG_DIR"] = os.path.join(TMP, "logs")
os.environ["HRANITEL_AGENT_LOG_DIR"] = os.path.join(TMP, "logs")
os.environ["HRANITEL_TELEMETRY_DIR"] = os.path.join(TMP, "telemetry")
os.environ.pop("HRANITEL_EMULATION", None)

with open(os.environ["HRANITEL_CONF"], "w", encoding="utf-8") as f:
    f.write("user = student\n")

sys.path.insert(0, CORE)
import common        # noqa: E402
import receiver      # noqa: E402
import report        # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, extra=""):
    if cond:
        PASSED.append(name)
        print(f"  ОК    {name}")
    else:
        FAILED.append(name)
        print(f"  ПАДА  {name}  {extra}")


def read(path):
    try:
        with open(path, encoding="utf-8") as f:
            return f.read()
    except OSError:
        return ""


def http_req(port, method, path, body=None, origin=None):
    """Мини-клиент с управляемым Origin (urllib его не шлёт)."""
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    headers = {}
    if origin is not None:
        headers["Origin"] = origin
    if body is not None:
        headers["Content-Type"] = "application/json"
        body = json.dumps(body)
    else:
        body = ""
    conn.request(method, path, body=body if body else None,
                 headers=headers)
    r = conn.getresponse()
    data = r.read().decode("utf-8", errors="replace")
    conn.close()
    return r.status, data


def main():
    print("=" * 72)
    print("ТЕСТ СБОРКИ v1.8.1-r8 — AW-трей, rc=0, контакт расширения")
    print("=" * 72)

    # ---------------------------------------- A. приёмник: /ping + контакт
    print("\n[A] Приёмник: /ping и «контакт расширения»")
    srv = receiver.ThreadingHTTPServer(("127.0.0.1", 0), receiver.Handler)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()

    check("EXT_SEEN до визитов не существует",
          not os.path.exists(common.EXT_SEEN_PATH))

    st, body = http_req(port, "GET", "/ping")
    check("/ping без Origin (curl/doctor): 200 ok", st == 200
          and json.loads(body).get("ok") is True, f"{st} {body}")
    check("контакт БЕЗ расширения не отмечен (anti-самообман)",
          not os.path.exists(common.EXT_SEEN_PATH))

    st, body = http_req(port, "GET", "/ping",
                        origin="chrome-extension://abcdef")
    check("/ping от расширения: 200 ok", st == 200
          and json.loads(body).get("ok") is True, f"{st} {body}")
    age = common.ext_seen_age_s()
    check("контакт расширения отмечен (метка свежая)",
          age is not None and age < 5, f"age={age}")

    st, _ = http_req(port, "POST", "/log",
                     body={"url": "https://example.com/r8",
                           "title": "т", "text": "", "ts": "x"},
                     origin="chrome-extension://abcdef")
    check("POST /log от расширения: страница записана", st == 200)
    con = receiver.db()
    n = con.execute(
        "SELECT COUNT(*) FROM pages WHERE url LIKE '%/r8'").fetchone()[0]
    check("страница в pages.db", n == 1, f"n={n}")
    srv.shutdown()
    time.sleep(0.2)

    # ---------------------------------------- B. AW + статика установки
    print("\n[B] ActivityWatch offscreen + пакеты/локаль")
    aw = read(os.path.join(PROJ, "systemd", "hranitel-aw.service"))
    check("hranitel-aw.service: QT_QPA_PLATFORM=offscreen",
          "QT_QPA_PLATFORM=offscreen" in aw)
    check("hranitel-aw.service: объяснение инцидента трея",
          "трей-иконке" in aw and "offscreen" in aw)
    inst = read(os.path.join(PROJ, "install.sh"))
    check("install.sh: ставится libxcb-cursor0",
          "libxcb-cursor0" in inst)
    check("install.sh: локаль ru_RU.UTF-8 (язык браузера)",
          "ru_RU.UTF-8" in inst)
    check("install.sh: итог v1.14.8", "(v1.14.8)" in inst)

    # ---------------------------------------- C. отчёт: причины + снимок
    print("\n[C] Отчёт дня: ПОЧЕМУ молчит + время сборки")
    m = {
        "generated_at": "2026-12-02T06:05:00",
        "cycle": "Год не начат (sudo hranitel init)",
        "day_kind": "voluntary",
        "norm_s": 28800, "work_s": 0, "break_s": 0, "loss_s": 0,
        "loss_budget_s": 1800, "loss_reasons": {}, "breaks_count": 0,
        "captcha": {"idle_shown": 0, "sudden_shown": 0, "ok": 0,
                    "fail": 0},
        "unuseful_s": 0, "unuseful_hosts": {},
        "bash_commands": 0, "ipython_commands": 0, "git_commits": 0,
        "files_changed": 0, "keys_pressed": 0, "mouse_clicks": 0,
        "clock_jumps": 0, "predicts": [],
        "telemetry": {
            "sources": {
                "Пульс (таймер дня)": False,
                "ActivityWatch: окна": False,
                "ActivityWatch: AFK": False,
                "ActivityWatch: сайты": False,
                "Расширение браузера / приёмник страниц": True,
            },
            "sources_detail": {
                "Пульс (таймер дня)": {
                    "ok": False,
                    "reason": "год не начат — смена не запускалась, "
                              "это законно"},
                "ActivityWatch: окна": {
                    "ok": False,
                    "reason": "ActivityWatch не работает — служба "
                              "падает (Диагностика)"},
                "ActivityWatch: AFK": {
                    "ok": False,
                    "reason": "ActivityWatch не работает — служба "
                              "падает (Диагностика)"},
                "ActivityWatch: сайты": {
                    "ok": False,
                    "reason": "ActivityWatch не работает — служба "
                              "падает (Диагностика)"},
                "Расширение браузера / приёмник страниц": {
                    "ok": True,
                    "reason": "живо — на связи 2 мин назад"},
            },
            "warnings": ["ActivityWatch недоступен (сервер/REST не "
                          "отвечает) — служба hranitel-aw падает? "
                          "Диагностика подскажет"],
            "notes": [],
        },
        "time_integrity": {"chrony_system_time": "недоступно",
                           "chrony_leap": "",
                           "http_date_diff_s": 0,
                           "audit_time_change_lines": 0},
        "top_apps": [], "top_domains": [],
    }
    md = report.render_md("2026-12-02", m, [], {"examples": []},
                          {"list": []}, {"sample": []})
    check("отчёт: строка «Отчёт собран в 06:05»",
          "Отчёт собран в 06:05" in md)
    check("отчёт: причина для Пульса («год не начат»)",
          "Пульс (таймер дня): МОЛЧИТ — год не начат" in md)
    check("отчёт: причина для AW («служба падает»)",
          "ActivityWatch: окна: МОЛЧИТ — ActivityWatch не работает" in md)
    check("отчёт: живое расширение объяснено («на связи»)",
          "Расширение браузера / приёмник страниц: жив"
          " (живо — на связи 2 мин назад)" in md)
    check("отчёт: слепого «МОЛЧИТ — данных нет» больше нет",
          "МОЛЧИТ — данных нет" not in md)

    # ---------------------------------------- D. статика кода
    print("\n[D] Сторож rc=0, флаги запуска, пульс расширения")
    us = read(os.path.join(CORE, "ui_server.py"))
    check("ui_server: browser_launch_handoff (rc=0 — не падение)",
          "browser_launch_handoff" in us)
    check("ui_server: сторож не пугается кода 0",
          "НЕ «падение»" in us or "не падение" in us)
    check("ui_server: --lang= из конфига (язык браузера)",
          "--lang=" in us and "browser_lang" in us)
    check("ui_server: доп. флаги browser_flags",
          "browser_flags" in us)
    check("ui_server: доктор — строка «Расширение браузера»",
          "Расширение браузера" in us and "На связи" in us)
    bg = read(os.path.join(PROJ, "extension", "background.js"))
    check("extension: пульс приёмнику в badgeTick",
          '"/ping"' in bg)
    man = json.load(open(os.path.join(PROJ, "extension", "manifest.json"),
                         encoding="utf-8"))
    check("манифест расширения — 1.14.8", man.get("version") == "1.14.8")

    print()
    print("=" * 72)
    print(f"ИТОГ: {len(PASSED)} ОК, {len(FAILED)} ПАДА")
    if FAILED:
        for n in FAILED:
            print(f"  ПАДА: {n}")
    print("=" * 72)
    srv.server_close()
    shutil.rmtree(TMP, ignore_errors=True)
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
