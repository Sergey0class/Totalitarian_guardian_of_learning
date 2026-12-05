#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""v1.14.7 — регрессии двух баг-репортов владельца от 2026-12-05.

  Баг №1: строка диагностики ActivityWatch «все вотчеры на месте
  (корзин: 4)» не объясняла, ОТКУДА корзина «сайты» при отсутствии
  расширения в WSL-Яндексе, и не показывала возраст последнего
  бита данных. Теперь: клиент корзины «сайты» + «бит N назад»
  по каждому вотчеру + подсказка про mirrored-сеть и curl-проверку.

  Баг №2: ложное ПАДА «звуковые сигналы: нет файлов test» — сигнал
  «test» лежит в файле test_signal.wav, а сверка шла по базам имён
  файлов. Теперь сверка по карте имён core/sound.py (file_path).

Запуск:  python3 tests/test_v147_fixes.py — автономный офлайн-суит
(порт 5600 занят мок-сервером ActivityWatch на время секции [1]).
"""
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

TMP = tempfile.mkdtemp(prefix="hranitel-v147-")
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, ".."))
CORE = os.path.join(REPO, "core")

os.environ.update({
    "HRANITEL_STATE_DIR": os.path.join(TMP, "state"),
    "HRANITEL_JOURNAL_DIR": os.path.join(TMP, "journal"),
    "HRANITEL_CONF": os.path.join(TMP, "hranitel.conf"),
    "HRANITEL_HOME": os.path.join(TMP, "home"),
    "HRANITEL_PAGES_DB": os.path.join(TMP, "pages.db"),
    "HRANITEL_LOG_DIR": os.path.join(TMP, "logs"),
    "HRANITEL_AGENT_LOG_DIR": os.path.join(TMP, "logs"),
    "HRANITEL_SOUNDS_DIR": os.path.join(REPO, "sounds"),
    "HRANITEL_AW_URL": "http://127.0.0.1:5600",
    "HRANITEL_EMULATION": "1",
    "HRANITEL_LOCAL_JUDGE": "1",
    "HRANITEL_DRY_RUN": "1",
    "HRANITEL_WIPE_DRY": "1",
    "HRANITEL_CORE_DIR": CORE,
})
sys.path.insert(0, CORE)

import common                                    # noqa: E402
import sound as snd                              # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, extra=""):
    if cond:
        PASSED.append(name)
        print(f"  ОК    {name}")
    else:
        FAILED.append(name)
        print(f"  ПАДА  {name}  {extra}")


print("=" * 72)
print("БАГ-РЕПОРТЫ 2026-12-05 — v1.14.7 (ДИАГНОСТИКА ЧЕСТНЕЕ)")
print("=" * 72)

# ---------------------------------------------------------------- мок AW
HOST = "TESTHOST"


def aw_server(buckets):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            if self.path.startswith("/api/0/buckets"):
                body = json.dumps(buckets).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            else:
                self.send_response(404)
                self.end_headers()
    return ThreadingHTTPServer(("127.0.0.1", 5600), H)


def iso(delta_s):
    return (datetime.now(timezone.utc)
            - timedelta(seconds=delta_s)).isoformat()


# ---------------------------------------- [1] доктор: корзина «сайты»
print("\n[1] Строка ActivityWatch в панели — клиент и возраст битов")

# Сценарий пользователя: 4 корзины, web.tab.current от aw-client-web,
# биты: окна/AFK свежие, web — 12 минут назад (как на боевой машине)
BUCKETS_LIVE = {
    f"aw-watcher-window_{HOST}": {"id": f"aw-watcher-window_{HOST}",
                                  "type": "currentwindow",
                                  "client": "aw-watcher-window",
                                  "last_updated": iso(3)},
    f"aw-watcher-afk_{HOST}": {"id": f"aw-watcher-afk_{HOST}",
                               "type": "afkstatus",
                               "client": "aw-watcher-afk",
                               "last_updated": iso(7)},
    f"hranitel-pulse_{HOST}": {"id": f"hranitel-pulse_{HOST}",
                               "type": "hranitel.pulse",
                               "client": "hranitel-pulse",
                               "last_updated": iso(120)},
    f"aw-watcher-web-chrome_{HOST}": {
        "id": f"aw-watcher-web-chrome_{HOST}",
        "type": "web.tab.current",
        "client": "aw-client-web",
        "last_updated": iso(720)},
}
srv = aw_server(BUCKETS_LIVE)
th = threading.Thread(target=srv.serve_forever, daemon=True)
th.start()
time.sleep(0.1)

import ui_server                                # noqa: E402
try:
    d = ui_server._build_doctor_payload().get("checks") or []
    aw = next((c for c in d if c.get("name") == "ActivityWatch (5600)"), None)
    check("строка найдена в.payload", aw is not None)
    if aw:
        check("ok=True при всех трёх корзинах", aw.get("ok") is True)
        det = aw.get("detail") or ""
        check("detail: все корзины названы",
              "Все вотчеры на месте (корзин: 4)" in det, det)
        check("detail: окна с возрастом бита", "окна: бит" in det, det)
        check("detail: AFK с возрастом бита", "AFK: бит" in det, det)
        check("detail: клиент корзины «сайты» показан (aw-client-web)",
              "сайты: aw-client-web" in det, det)
        check("detail: возраст «сайты» в минутах",
              "12 мин назад" in det, det)
        hint = aw.get("hint") or ""
        check("hint: браузерное расширение и mirrored-сеть",
              "mirrored-сеть" in hint and "aw-client-web" in hint, hint)
        check("hint: curl-проверка «кто пишет»",
              "aw-watcher-web-*/events" in hint, hint)
finally:
    srv.shutdown()
    srv.server_close()

# Сценарий без web-корзины: старое поведение (ПАДА + §4.5) сохранено
BUCKETS_NOWEB = {k: dict(v) for k, v in BUCKETS_LIVE.items()
                 if not k.startswith("aw-watcher-web")}
srv = aw_server(BUCKETS_NOWEB)
th = threading.Thread(target=srv.serve_forever, daemon=True)
th.start()
time.sleep(0.1)
try:
    d = ui_server._build_doctor_payload().get("checks") or []
    aw = next((c for c in d if c.get("name") == "ActivityWatch (5600)"), None)
    check("без web-корзины — ok=False (как раньше)",
          aw is not None and aw.get("ok") is False)
    check("без web-корзины — «нет вотчеров: сайты»",
          aw is not None and "нет вотчеров: сайты" in (aw.get("detail") or ""),
          (aw or {}).get("detail"))
    check("без web-корзины — hint ведёт в §4.5",
          aw is not None and "4.5" in (aw.get("hint") or ""))
finally:
    srv.shutdown()
    srv.server_close()

# Часы разошлись: last_updated «из будущего» не роняет строку
B = {k: dict(v) for k, v in BUCKETS_LIVE.items()}
B[f"aw-watcher-afk_{HOST}"]["last_updated"] = iso(-3600)
srv = aw_server(B)
th = threading.Thread(target=srv.serve_forever, daemon=True)
th.start()
time.sleep(0.1)
try:
    d = ui_server._build_doctor_payload().get("checks") or []
    aw = next((c for c in d if c.get("name") == "ActivityWatch (5600)"), None)
    det = (aw or {}).get("detail") or ""
    check("«бит из будущего» помечается, строка не падает",
          aw is not None and aw.get("ok") is True
          and "часы разошлись (бит из будущего)" in det, det)
finally:
    srv.shutdown()
    srv.server_close()

# --------------------------------- [2] звуковая сверка по карте имён
print("\n[2] Звуковая сверка: сигнал «test» = файл test_signal.wav")

need = set(snd.ONESHOTS) | set(snd.LOOPS)
missing = sorted(n for n in need
                 if not snd.file_path(n)
                 or not os.path.isfile(snd.file_path(n)))
check("все сигналы резолвятся в файлы каталога sounds/",
      not missing, f"нет: {missing}")
check("сигнал «test» живёт в test_signal.wav",
      snd.file_path("test").endswith("test_signal.wav")
      and os.path.isfile(snd.file_path("test")))
check("старый баг не воспроизводится: базы имён ≠ имена сигналов",
      "test" not in {os.path.basename(p)[:-4] for p in
                     (snd.file_path(n) for n in need)})

# отрицательная проверка: в пустом каталоге сверка ЧЕСТНО находит дыру
empty = os.path.join(TMP, "sounds-empty")
os.makedirs(empty, exist_ok=True)
saved = snd.SOUNDS_DIR          # sound.py держит свою ссылку
snd.SOUNDS_DIR = empty
try:
    miss2 = sorted(n for n in need
                   if not snd.file_path(n)
                   or not os.path.isfile(snd.file_path(n)))
    check("пустой каталог звуков — все сигналы «нет файлов»",
          set(miss2) == need, str(miss2[:3]))
finally:
    snd.SOUNDS_DIR = saved

# CLI-доктор: сверка и строка AW обновлены в bin/hranitel (паритет)
cli = open(os.path.join(REPO, "bin", "hranitel"),
           encoding="utf-8").read()
check("CLI: звуковая сверка через file_path (карта имён)",
      "_snd.file_path(n)" in cli and "_have = {n[:-4]" not in cli)
check("CLI: строка AW называет клиента «сайты» и возраст битов",
      "aw-client-web" in cli and "_last_bit_ru" in cli)
check("CLI: подсказка про mirrored-сеть и curl «кто пишет»",
      "mirrored-сеть" in cli and "events?limit=3" in cli)

# -------------------------------------------- [3] штампы версии v1.14.7
print("\n[3] Штампы версии v1.14.8 (текущая)")
tel_src = open(os.path.join(CORE, "telemetry.py"), encoding="utf-8").read()
check("telemetry BUILD = v1.14.8", 'BUILD = "v1.14.8"' in tel_src)
man = json.load(open(os.path.join(REPO, "extension", "manifest.json"),
                     encoding="utf-8"))
check("манифест расширения — 1.14.8", man.get("version") == "1.14.8",
      man.get("version"))
inst = open(os.path.join(REPO, "install.sh"), encoding="utf-8").read()
check("install.sh — v1.14.8", "v1.14.8" in inst)
check("docs/ПРАВКИ_v1.14.8.txt существует",
      os.path.isfile(os.path.join(REPO, "docs", "ПРАВКИ_v1.14.8.txt")))
check("Краткое_описание_v1.14.8.txt существует",
      os.path.isfile(os.path.join(
          REPO, "Краткое_описание_Хранитель_WSL_v1.14.8.txt")))
instr = open(os.path.join(REPO, "docs", "ИНСТРУКЦИЯ.md"),
             encoding="utf-8").read()
check("ИНСТРУКЦИЯ: §4.5 объясняет корзину «сайты» без расширения",
      "networkingMode=mirrored" in instr and "aw-watcher-web-*/events" in instr)

# ---------------------------------------------------------------- итог
print("=" * 72)
print(f"ИТОГ: {len(PASSED)} OK, {len(FAILED)} ПАДА")
if FAILED:
    print("ПАДА:")
    for n in FAILED:
        print("  -", n)
print("=" * 72)
sys.exit(1 if FAILED else 0)
