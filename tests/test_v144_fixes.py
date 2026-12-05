#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Тесты правок v1.14.4 (баг-лист №2 от 2026-12-04).

Что проверяет:
  1. ПАРОВОЗИК: judge делает паузу между запросом «Вердикт» и запросом
     «Разбор» (HRANITEL_TRAIN_GAP_S; в эмуляции — 0).
  2. ПЕРЕСУД «Год не начат»: NONE-вердикт, записанный до init года,
     не финален — judge пересуждает день (и has_verdict его не
     считает), отчёт пересобирается.
  3. НЕПОЛЕЗНОЕ = ПОТЕРИ: бит unuseful копит и loss_s, и
     loss_reasons['unuseful'] (люфт съедается).
  4. ВЕЧЕР В ФОНЕ: close_day (фолбэк) возвращает мгновенно с
     queued=True, а суд с analysis=True уходит фоном; /api/evening
     отказывается судить ОТКРЫТУЮ смену (409).
  5. ТЕСТ-ЗВУК: /api/notifications/test играет сигнал через демона
     (sound_test) и честно пишет в уведомление, что звук не
     прозвучал и почему; тест-сигнал test_signal.wav существует.
  6. ЛОГИ КНОПКОЙ: /api/logs/export отдаёт zip с замазанными
     ключами API; медленные запросы пишутся телеметрией (ui_slow).
  7. РАСШИРЕНИЕ: метка активной вкладки освежается без навигации
     (mark_refresh в content/background, refreshActiveMark).
  8. СТЕНДЫ: все 4 стенда запускаются в песочнице и доходят до конца
     (боевой код, фальшивые paplay/конфиг без ключей).
  9. UI: статика — кнопка «Скачать логи», неполезное в потерях,
     импакт-анимации кнопок, ozone-флаг браузера.

Запуск:  python3 tests/test_v144_fixes.py
"""
import importlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from datetime import datetime, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, ".."))
CORE = os.path.join(REPO, "core")
SOUNDS = os.path.join(REPO, "sounds")
STANDS = os.path.join(REPO, "stands")
TODAY = "2026-03-02"

TMP = tempfile.mkdtemp(prefix="hranitel-v144-")
os.environ.update({
    "HRANITEL_STATE_DIR": os.path.join(TMP, "state"),
    "HRANITEL_JOURNAL_DIR": os.path.join(TMP, "journal"),
    "HRANITEL_CONF": os.path.join(TMP, "hranitel.conf"),
    "HRANITEL_HOME": os.path.join(TMP, "home"),
    "HRANITEL_LOG_DIR": os.path.join(TMP, "logs"),
    "HRANITEL_AGENT_LOG_DIR": os.path.join(TMP, "logs"),
    "HRANITEL_PAGES_DB": os.path.join(TMP, "pages", "pages.db"),
    "HRANITEL_SOCKET": os.path.join(TMP, "pulse.sock"),
    "HRANITEL_SOUNDS_DIR": SOUNDS,
    "HRANITEL_EMULATION": "1",
    "HRANITEL_DRY_RUN": "1",
    "HRANITEL_WIPE_DRY": "1",
    "HRANITEL_TEST_TODAY": TODAY,
    "HRANITEL_EVENING_BIN": "/bin/true",
    "HRANITEL_STANDS_ROOT": os.path.join(TMP, "stands"),
    "HRANITEL_STAND_YES": "1",
    # звуки — фальшивые
    "HRANITEL_PAPLAY": os.path.join(TMP, "paplay"),
    "HRANITEL_PACTL": os.path.join(TMP, "pactl"),
})
for d in ("state", "state/shared", "journal", "home", "logs",
          "pages", "stands", "capture"):
    os.makedirs(os.path.join(TMP, d), exist_ok=True)
sys.path.insert(0, CORE)

CALL_LOG = os.path.join(TMP, "calls.log")
with open(os.path.join(TMP, "paplay"), "w", encoding="utf-8") as f:
    f.write("#!/bin/bash\n"
            f"echo \"PAPLAY $*\" >> {CALL_LOG}\n"
            "exit 0\n")
with open(os.path.join(TMP, "pactl"), "w", encoding="utf-8") as f:
    f.write("#!/bin/bash\n"
            "exit 0\n")
os.chmod(os.path.join(TMP, "paplay"), 0o755)
os.chmod(os.path.join(TMP, "pactl"), 0o755)

with open(os.environ["HRANITEL_CONF"], "w", encoding="utf-8") as f:
    f.write("user = testuser\nloss_budget_minutes = 45\n")

passed = 0


def check(name, cond, extra=""):
    global passed
    if cond:
        print(f"  ok: {name}")
        passed += 1
    else:
        print(f"  FAIL: {name} {extra}")
        globals()["FAILED"] = True


FAILED = False
import common                                                    # noqa: E402
importlib.reload(common)


def day_event(date, sec, etype, **pl):
    t = datetime.strptime(date, "%Y-%m-%d") + timedelta(seconds=sec)
    ev = {"type": etype, "wall": t.isoformat(),
          "mono": sec + 555000.0}
    ev.update(pl)
    return json.dumps(ev, ensure_ascii=False)


def seed_pulse(events):
    with open(common.PULSE_LOG, "w", encoding="utf-8") as f:
        f.write("\n".join(events) + "\n")


print("=" * 70)
print("1) ПАРОВОЗИК: пауза между «Вердиктом» и «Разбором»")
import judge                                                    # noqa: E402
import sound                                                    # noqa: E402

gap_calls = []
_orig_gap = judge._train_gap_s
print("   (gap-функция; в эмуляции должен быть 0 — проверяем env-путь)")
os.environ["HRANITEL_EMULATION"] = "0"
check("функция паузы существует и читаема",
      callable(judge._train_gap_s))
os.environ["HRANITEL_EMULATION"] = "1"
check("в эмуляции пауза выключена",
      judge._train_gap_s() == 0.0)
os.environ["HRANITEL_EMULATION"] = "0"
os.environ["HRANITEL_TRAIN_GAP_S"] = "7"
check("HRANITEL_TRAIN_GAP_S переопределяет паузу",
      judge._train_gap_s() == 7.0)
del os.environ["HRANITEL_TRAIN_GAP_S"]
os.environ["HRANITEL_EMULATION"] = "1"
judge._train_gap_s = lambda: 0.4

# пауза реально выдерживается: подменяем api_chat и меряем время
stamps = []


def fake_api_chat(conf, messages, max_tokens=0, **kw):
    stamps.append(time.monotonic())
    return "разбор: тестовый текст" if "наставник" in \
        messages[0]["content"] else '{"verdict": "PASS", "reason": "ok"}'


judge.api_chat = fake_api_chat


def fake_cascade(conf, messages, max_tokens=0, **kw):
    stamps.append(time.monotonic())
    return '{"verdict": "PASS", "reason": "ок"}', {"ok": True}


judge.api_chat_cascade = fake_cascade

seed_pulse([
    day_event(TODAY, 8 * 3600, "day_start", kind="normal", ver=2,
              day_type="work"),
    day_event(TODAY, 16 * 3600, "day_close", by="user"),
])
state = {"year_start": (datetime.strptime(TODAY, "%Y-%m-%d")
                        - timedelta(days=9)).strftime("%Y-%m-%d"),
         "cycle_anchor": None, "work_days": 4, "rest_days": 1,
         "loss_budget_minutes": 45, "xp": 2000, "appeals_used": 0}
with open(common.STATE_PATH, "w", encoding="utf-8") as f:
    json.dump(state, f)
import report                                                  # noqa: E402
report.build(TODAY)

os.environ["HRANITEL_EMULATION"] = "0"
os.environ["HRANITEL_TRAIN_GAP_S"] = "0.5"
judge._train_gap_s = lambda: 0.5
t0 = time.monotonic()
v = judge.judge(TODAY, analysis=True)
elapsed = time.monotonic() - t0
check("суд с разбором выполнился", v is not None)
check("пауза «паровозика» выдержана (>= 0.45 c)",
      elapsed >= 0.45, f"elapsed={elapsed:.2f}")
check("два запроса к ИИ ушли", len(stamps) >= 2)
if len(stamps) >= 2:
    check("разбор пришёл ПОСЛЕ вердикта (паровозик)",
          stamps[1] - stamps[0] >= 0.45)
del os.environ["HRANITEL_TRAIN_GAP_S"]
os.environ["HRANITEL_EMULATION"] = "1"
judge._train_gap_s = _orig_gap

print("=" * 70)
print("2) ПЕРЕСУД «Год не начат» (баги 8-10)")

# вчерашний день с закэшированным NONE «Год не начат» — до init
YDAY = (datetime.strptime(TODAY, "%Y-%m-%d")
        - timedelta(days=1)).strftime("%Y-%m-%d")
seed_pulse([
    day_event(YDAY, 10 * 3600, "day_start", kind="normal", ver=2,
              day_type="work"),
    day_event(YDAY, 12 * 3600, "day_close", by="user"),
])
report.build(YDAY)
vpath = os.path.join(common.JOURNAL_DIR, f"{YDAY}.verdict.json")
stale = {"date": YDAY, "verdict": "NONE",
         "reason": "Год не начат — вердикт не выносится.",
         "ts": f"{YDAY}T03:21:00", "punishment": {}, "api": {}}
with open(vpath, "w", encoding="utf-8") as f:
    json.dump(stale, f, ensure_ascii=False, indent=1)
import daylog                                                  # noqa: E402

check("_stale_none_verdict видит устаревший NONE",
      judge._stale_none_verdict(YDAY) is True)
check("has_verdict не считает устаревший NONE вердиктом",
      judge.has_verdict(YDAY) is False)
# год СЕЙЧАС начат (state выше, старт 9 дней назад) — пересуд:
stamps.clear()
v2 = judge.judge(YDAY, analysis=False)
check("пересуд вернул НЕ NONE", (v2 or {}).get("verdict") != "NONE",
      str((v2 or {}).get("verdict")))
check("пересуд сходил к ИИ (вердикт по каскаду)",
      len(stamps) >= 1)
# свежий NONE «Выходной/отпуск» — финален
v2_path = os.path.join(common.JOURNAL_DIR, f"{YDAY}.verdict.json")
volunt = {"date": YDAY, "verdict": "NONE",
          "reason": "Выходной/отпуск: вердикт не выносится.",
          "ts": f"{YDAY}T23:31:00", "punishment": {}, "api": {}}
with open(v2_path, "w", encoding="utf-8") as f:
    json.dump(volunt, f, ensure_ascii=False, indent=1)
check("NONE «Выходной/отпуск» — не устаревший",
      judge._stale_none_verdict(YDAY) is False)
check("NONE «Выходной/отпуск» считается вердиктом",
      judge.has_verdict(YDAY) is True)

print("=" * 70)
print("3) НЕПОЛЕЗНОЕ = ПОТЕРИ (баг 5)")

_agent = [day_event(TODAY, 8 * 3600 + 60 + i * 240,
                     "agent_seen") for i in range(15)]
seed_pulse([
    day_event(TODAY, 8 * 3600, "day_start", kind="normal", ver=2,
              day_type="work"),
    # 6 битов по 300 с (потолок бита) = 30 минут неполезного
] + [day_event(TODAY, 9 * 3600 + i * 300, "unuseful",
               host="vk.com", section="", s=300, counted=True)
     for i in range(6)] + _agent + [
    day_event(TODAY, 10 * 3600, "day_close", by="user"),
])
day = daylog.replay_day(TODAY)
check("unuseful_s скопился (1800 c)",
      day["unuseful_s"] == 1800.0, str(day["unuseful_s"]))
check("loss_s вырос на неполезное",
      day["loss_s"] == 1800.0, str(day["loss_s"]))
check("loss_reasons['unuseful'] ведётся",
      day["loss_reasons"].get("unuseful") == 1800.0)
# вердикт: неполезного больше люфта — FAIL по потерям
_agent = [day_event(TODAY, 8 * 3600 + 60 + i * 240,
                     "agent_seen") for i in range(180)]
seed_pulse([
    day_event(TODAY, 8 * 3600, "day_start", kind="normal", ver=2,
              day_type="work"),
    # 12 битов по 300 с = 1 час неполезного > 45 м люфта; смена
    # 8:00–20:00 (12 ч) — нормы хватает, провал должен случиться
    # ПО ПОТЕРЯМ, а не по норме
] + [day_event(TODAY, 9 * 3600 + i * 300, "unuseful",
               host="vk.com", section="", s=300, counted=True)
     for i in range(12)] + _agent + [
    day_event(TODAY, 20 * 3600, "day_close", by="user"),
])
rep = report.build(TODAY)
m = rep["metrics"]
check("отчёт: loss_reasons содержит unuseful",
      "unuseful" in (m["loss_reasons"] or {}))
verdict, reason = judge.local_verdict(m)
check("превышение люфта неполезным — FAIL",
      verdict == "FAIL" and "превысили бюджет" in reason, reason)
check("в причине — сумма потерь",
      "1 ч 00 мин" in reason or "1ч 00м" in reason, reason)

print("=" * 70)
print("4) ВЕЧЕР В ФОНЕ / открытая смена (баги 0, 8)")

import ui_server                                                # noqa: E402

seed_pulse([
    day_event(TODAY, 8 * 3600, "day_start", kind="normal", ver=2,
              day_type="work"),
])
resp = ui_server._fallback_pulse_action("close_day", {})
check("close_day (фолбэк) вернулся сразу",
      resp.get("ok") is True and resp.get("queued") is True, str(resp))
# фон дособерёт вечер — ждём вердикт-файл
deadline = time.monotonic() + 25
vfile = os.path.join(common.JOURNAL_DIR, f"{TODAY}.verdict.json")
while time.monotonic() < deadline and not os.path.exists(vfile):
    time.sleep(0.3)
check("фоновый вечер записал вердикт после close_day",
      os.path.exists(vfile))
if os.path.exists(vfile):
    with open(vfile, encoding="utf-8") as f:
        vj = json.load(f)
    check("фоновый вечер судил тот же день",
          vj.get("date") == TODAY)
# открытая смена + /api/evening → отказ
live = daylog.replay_day(TODAY)
# (смена уже закрыта фоном выше — сеем открытую заново)
seed_pulse([
    day_event(TODAY, 8 * 3600, "day_start", kind="normal", ver=2,
              day_type="work"),
])
import urllib.request                                          # noqa: E402
from http.server import ThreadingHTTPServer                    # noqa: E402

server = ThreadingHTTPServer(("127.0.0.1", 0), ui_server.UIHandler)
port = server.server_address[1]
import threading                                                # noqa: E402
threading.Thread(target=server.serve_forever, daemon=True).start()


def post(path, body):
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}{path}",
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json",
                 "Origin": "chrome-extension://test"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read().decode())
        except ValueError:
            return e.code, {}


code, out = post("/api/evening", {"date": TODAY})
check("вечер при ОТКРЫТОЙ смене отказан (409)",
      code == 409 and "открой" in (out.get("error") or "").lower() or
      "закрой" in (out.get("error") or "").lower(), f"{code} {out}")

print("=" * 70)
print("5) ТЕСТ-ЗВУК (баги 7, 11)")

check("test_signal.wav в сборке",
      os.path.isfile(os.path.join(SOUNDS, "test_signal.wav")))
check("ONESHOTS содержит test",
      "test" in sound.ONESHOTS)
check("sound.play_test_signal возвращает честный результат",
      set(sound.play_test_signal()) >= {"ok", "error"})
# через демона (сокет-фальшивку не поднимаем — демон-сокета нет,
# ui_server должен сыграть сам)
code, out = post("/api/notifications/test", {})
check("тест-уведомление отвечает ok", out.get("ok") is True)
snd = out.get("sound") or {}
check("результат звука в ответе", isinstance(snd, dict)
      and "ok" in snd, str(snd))
check("звук с фальшивым paplay прозвучал",
      snd.get("ok") is True, str(snd))
note = (out.get("notification") or {}).get("message", "")
check("уведомление подтверждает звук",
      "прозвучал" in note.lower(), note)

print("=" * 70)
print("6) ЛОГИ КНОПКОЙ + пролаги (баг 12)")

# конфиг с ключом — должен уйти в архив замазанным
os.makedirs("/tmp/hranitel-v144-etc", exist_ok=True)
with open(os.environ["HRANITEL_CONF"], "a", encoding="utf-8") as f:
    f.write("\napi1_base = https://example.test/v1\n"
            "api1_key = SUPER-SECRET-123\n"
            "api1_models = test-model\n")
req = urllib.request.Request(
    f"http://127.0.0.1:{port}/api/logs/export",
    data=b"{}",
    headers={"Content-Type": "application/json",
             "Origin": "chrome-extension://test"})
with urllib.request.urlopen(req, timeout=60) as r:
    zdata = r.read()
    ctype = r.headers.get("Content-Type", "")
check("экспорт отдал zip", ctype == "application/zip" and zdata[:2] == b"PK")
zf = zipfile.ZipFile(_io := __import__("io").BytesIO(zdata))
names = zf.namelist()
check("в архиве конфиг", "конфиг/hranitel.conf" in names, str(names[:6]))
check("в архиве телеметрия", any("events.jsonl" in n for n in names))
conf_txt = zf.read("конфиг/hranitel.conf").decode("utf-8", "replace")
check("ключ API замазан", "SUPER-SECRET-123" not in conf_txt
      and "api1_key = ***" in conf_txt, conf_txt[:400])
check("README в архиве", "README.txt" in names)

print("=" * 70)
print("7) РАСШИРЕНИЕ: метка без перезагрузки (баги 1, 5)")

bg = open(os.path.join(REPO, "extension", "background.js"),
          encoding="utf-8").read()
ct = open(os.path.join(REPO, "extension", "content.js"),
          encoding="utf-8").read()
check("background: refreshActiveMark на будильнике",
      "refreshActiveMark" in bg and "beatTick" in bg)
check("background: команда mark_refresh",
      'case "mark_refresh"' in bg)
check("content: смена состояния просит перечитать метку",
      "mark_refresh" in ct and "lastState" in ct)

print("=" * 70)
print("8) СТЕНДЫ: запуск в песочнице (фальшивый paplay, API нет)")

env = dict(os.environ)
env["HRANITEL_STANDS_ROOT"] = os.path.join(TMP, "stands")
env["HRANITEL_STAND_YES"] = "1"
env["HRANITEL_TRAIN_GAP_S"] = "0"
env["HRANITEL_EMULATION"] = "1"
os.makedirs(env["HRANITEL_STANDS_ROOT"], exist_ok=True)
with open(os.path.join(env["HRANITEL_STANDS_ROOT"], "hranitel.conf"),
          "w", encoding="utf-8") as f:
    f.write("user = testuser\nloss_budget_minutes = 45\n")
for name, script in (("звуки", "stand_sounds.py"),
                     ("нотации", "stand_notation.py"),
                     ("вердикт", "stand_verdict.py"),
                     ("апелляция", "stand_appeal.py")):
    r = subprocess.run(
        [sys.executable, os.path.join(STANDS, script)],
        capture_output=True, text=True, env=env, timeout=180,
        cwd=STANDS)
    tail = (r.stdout or "")[-300:].replace("\n", " ")
    check(f"стенд «{name}» дошёл до конца (rc=0)",
          r.returncode == 0, f"rc={r.returncode} {tail}")
    if name == "звуки":
        check("стенд «звуки» играет сигналы",
              "PAPLAY" in open(CALL_LOG).read()
              if os.path.exists(CALL_LOG) else False)
        check("стенд «звуки» отчитался итогом",
              "Итог" in r.stdout, tail)

print("=" * 70)
print("9) UI: статика (баги 5, 11, 12, 3)")

dv = open(os.path.join(REPO, "ui-src", "src", "components",
                       "DiagnosticsView.tsx"), encoding="utf-8").read()
check("Диагностика: кнопка «Скачать логи»",
      "exportLogs" in dv and "Скачать логи" in dv)
dash = open(os.path.join(REPO, "ui-src", "src", "components",
                         "DashboardView.tsx"), encoding="utf-8").read()
check("Панель: неполезное в разбивке потерь",
      "unusefulLossS" in dash and "Неполезное:" in dash)
css = open(os.path.join(REPO, "ui-src", "src", "index.css"),
           encoding="utf-8").read()
check("CSS: импакт нажатия кнопок",
      ":active" in css and "scale" in css)
check("CSS: prefers-reduced-motion уважается",
      "prefers-reduced-motion" in css)
cl = open(os.path.join(REPO, "ui-src", "src", "api", "client.ts"),
          encoding="utf-8").read()
check("API-клиент: exportLogs", "exportLogs" in cl)
uis = open(os.path.join(REPO, "core", "ui_server.py"),
           encoding="utf-8").read()
check("Браузер: ozone-platform-hint (скролл WSLg)",
      "ozone-platform-hint" in uis)
check("Браузер: сокет WSLg передаётся", "WAYLAND_DISPLAY" in uis)
check("Конфиг: ключ browser_ozone в примере",
      "browser_ozone" in open(os.path.join(
          REPO, "config", "hranitel.conf.example"), encoding="utf-8").read())
check("Вечер в фоне: нить hranitel-evening-btn",
      "hranitel-evening-btn" in uis)
check("Пролаги: телеметрия ui_slow",
      "ui_slow" in uis and "_note_lag" in uis)

server.shutdown()
print("=" * 70)
if FAILED:
    print(f"ИТОГ: провалы есть (пройдено {passed})")
    sys.exit(1)
print(f"ИТОГ v1.14.4: {passed} проверок, 0 провалов")
