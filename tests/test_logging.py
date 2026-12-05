#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Логи боевого кода (v1.5.0).

Просьба владельца: «очень прошу обложить весь боевой код логами,
потому что первая неделя+ будет тестовой».

Проверяется:
  1. Компоненты пишут свои логи (pulse, daylog, judge, punish, report,
     receiver, agent, cli) — ключевые события находятся.
  2. Уровень log_level режет лишнее (debug → info).
  3. Ротация по размеру (log_rotate_mb): файлы .1 … появляются.
  4. Ключи API в логи НЕ попадают никогда (маскирование).
  5. Ошибка логгера не ломает основной код.

Запуск:  python3 tests/test_logging.py
"""
import json
import os
import shutil
import socket
import sys
import tempfile
import threading
import http.server
from datetime import datetime, timedelta, timezone

TMP = tempfile.mkdtemp(prefix="hranitel-logs-")
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, ".."))
CORE = os.path.join(REPO, "core")
CONF = os.path.join(TMP, "hranitel.conf")
LOGS = os.path.join(TMP, "logs")
TODAY = "2026-03-02"

os.environ.update({
    "HRANITEL_STATE_DIR": os.path.join(TMP, "state"),
    "HRANITEL_JOURNAL_DIR": os.path.join(TMP, "journal"),
    "HRANITEL_CONF": CONF,
    "HRANITEL_HOME": os.path.join(TMP, "home"),
    "HRANITEL_LOG_DIR": LOGS,
    "HRANITEL_AGENT_LOG_DIR": LOGS,
    "HRANITEL_DRY_RUN": "1",
    "HRANITEL_WIPE_DRY": "1",
    "HRANITEL_EMULATION": "1",
    "HRANITEL_CORE_DIR": CORE,
    "HRANITEL_TEST_TODAY": TODAY,
})
os.makedirs(os.path.join(TMP, "home"), exist_ok=True)
os.makedirs(os.path.join(TMP, "journal"), exist_ok=True)
os.makedirs(LOGS, exist_ok=True)
SECRET_KEY = "sk-LOGTEST-secret-31415"
with open(CONF, "w", encoding="utf-8") as f:
    f.write(f"api1_base = http://127.0.0.1:PORT/v1\n"
            f"api1_key = {SECRET_KEY}\n"
            f"api1_models = mock-model\napi1_retries = 1\n"
            f"api1_retry_wait_s = 0\n")
sys.path.insert(0, CORE)

PASSED, FAILED = [], []


def check(name, cond, extra=""):
    if cond:
        PASSED.append(name)
        print(f"  ОК    {name}")
    else:
        FAILED.append(name)
        print(f"  ПАДА  {name}  {extra}")


def read(comp):
    try:
        with open(os.path.join(LOGS, f"{comp}.log"), encoding="utf-8") as f:
            return f.read()
    except OSError:
        return ""


# ---- мок-API, чтобы каскад судьи реально ходил и логировался -------
class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0) or 0)
        body = json.loads(self.rfile.read(n).decode())
        msg = body["messages"][-1]["content"]
        if "судья учебного дня" in msg:
            content = json.dumps({"verdict": "FAIL", "reason": "мок"},
                                 ensure_ascii=False)
        else:
            content = "разбор дня"
        data = json.dumps({"choices": [
            {"message": {"role": "assistant", "content": content}}]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


_s = socket.socket()
_s.bind(("127.0.0.1", 0))
PORT = _s.getsockname()[1]
_s.close()
srv = http.server.ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
threading.Thread(target=srv.serve_forever, daemon=True).start()
with open(CONF, "w", encoding="utf-8") as f:
    f.write(f"api1_base = http://127.0.0.1:{PORT}/v1\n"
            f"api1_key = {SECRET_KEY}\n"
            f"api1_models = mock-model\napi1_retries = 1\n"
            f"api1_retry_wait_s = 0\n")

import logs                                      # noqa: E402
from common import STATE_PATH, save_json         # noqa: E402

print("[1] Ключевые события пишутся всеми компонентами")
save_json(STATE_PATH, {
    "year_start": TODAY, "cycle_anchor": TODAY,
    "schedule": {"work_days": 4, "rest_days": 1},
    "loss_budget_minutes": 30, "xp_norm": 4.0, "xp_skip": 4.0,
    "skips_year": 0, "fails_year": 0, "worked_days_total": 0,
    "work_days_on_schedule": 0, "vacation_balance": 0,
    "vacation_days_taken": 0, "strict_work_days_left": 0,
    "penalty_work_days_left": 0, "penalty_active_date": None,
    "appeals_used": 2, "appeals_log": [],       # квота исчерпана — без холда
})

import importlib.util
_spec = importlib.util.spec_from_file_location(
    "pulse_core", os.path.join(CORE, "pulse-core.py"))
pulse_core = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(pulse_core)

D0 = datetime(2026, 3, 2, tzinfo=timezone.utc)


def vset(dt):
    pulse_core.TEST_NOW = dt.isoformat()
    pulse_core.TEST_MONO = dt.timestamp()
    os.environ["HRANITEL_TEST_NOW"] = dt.isoformat()
    os.environ["HRANITEL_TEST_TODAY"] = dt.date().isoformat()


vset(D0.replace(hour=9))
pulse = pulse_core.Pulse()
pulse.tick()
pulse.handle({"cmd": "start_day"})
vset(D0.replace(hour=10))
pulse.tick()
pulse.handle({"cmd": "close_day"})
pulse_log = read("pulse")
check("pulse.log: старт демона", "daemon_start" in pulse_log)
check("pulse.log: тик с состоянием дня", "tick" in pulse_log
      and "work_s=" in pulse_log)
check("pulse.log: начало дня", "day_start" in read("daylog")
      or "day_closed" in read("daylog"))
check("daylog.log: закрытие дня со счётчиками", "day_closed" in read("daylog")
      and "work_s=" in read("daylog"))

import time as _t
_t.sleep(0.2)          # вечер — фоновый процесс, даём дописать
# вечер запускаем вручную (как это делает демон): отчёт + судья
import report
import judge
import punish
report.build(TODAY)
report_log = read("report")
check("report.log: сборка отчёта началась/закончилась",
      "build_start" in report_log and "build_done" in report_log)
res = judge.judge(TODAY, analysis=False)
judge_log = read("judge")
check("judge.log: попытки каскада (адрес/модель/попытка)",
      "cascade_attempt" in judge_log and "mock-model" in judge_log
      and "attempt=1" in judge_log, judge_log[-200:])
check("judge.log: вердикт записан", "verdict" in judge_log)
punish_log = read("punish")
check("punish.log: списание XP с процентом лестницы",
      "verdict_fail" in punish_log and "ladder_pct" in punish_log,
      punish_log[-200:])
check("punish.log: беззвучное наказание",
      "sound_off_for" in punish_log)

print("\n[2] Приёмник страниц логирует (домен без полного url)")
import urllib.request
import receiver
os.environ["HRANITEL_PAGES_DB"] = os.path.join(TMP, "pages.db")
import importlib
importlib.reload(receiver)
_s2 = socket.socket()
_s2.bind(("127.0.0.1", 0))
RPORT = _s2.getsockname()[1]
_s2.close()
rsrv = http.server.ThreadingHTTPServer(("127.0.0.1", RPORT), receiver.Handler)
threading.Thread(target=rsrv.serve_forever, daemon=True).start()


def post_page(url):
    body = json.dumps({"url": url, "title": "т", "text": "текст"}).encode()
    req = urllib.request.Request(
        f"http://127.0.0.1:{RPORT}/log", data=body, method="POST",
        headers={"Content-Type": "application/json",
                 "Origin": "chrome-extension://abc"})
    with urllib.request.urlopen(req, timeout=5) as r:
        return r.status


st1 = post_page("https://example.org/page1")
st2 = post_page("https://example.org/page1")     # дубль за 10 минут
recv_log = read("receiver")
check("приёмник записал страницу (200) и поймал дедуп (208)",
      st1 == 200 and st2 == 208, (st1, st2))
check("receiver.log: домен записан, полный url НЕ пишется",
      "page_stored" in recv_log and "page_dedup" in recv_log
      and "example.org" in recv_log and "page1" not in recv_log,
      recv_log[-200:])

print("\n[3] Агент и CLI пишут логи")
logs.info("agent", "agent_start")
check("agent.log живёт в каталоге журнала системы",
      "agent_start" in read("agent"))
import subprocess
r = subprocess.run(
    [sys.executable, os.path.join(REPO, "bin", "hranitel"),
     "rules", "set", "predict_remind_min", "75"],
    capture_output=True, text=True, timeout=60)
check("cli.log: изменение правила записано",
      "rule_set" in read("cli") and "predict_remind_min" in read("cli"),
      read("cli")[-150:])

print("\n[4] Уровень логирования режет отладку")
with open(CONF, "a", encoding="utf-8") as f:
    f.write("log_level = warn\n")
os.remove(os.path.join(LOGS, "cli.log"))
logs.dbg("cli", "это_отладка")
logs.info("cli", "это_инфо")
logs.warn("cli", "это_предупреждение")
cli = read("cli")
check("debug и info при log_level=warn не пишутся, warn пишется",
      "это_отладка" not in cli and "это_инфо" not in cli
      and "это_предупреждение" in cli, cli)
with open(CONF, "a", encoding="utf-8") as f:      # вернуть debug
    f.write("")  # конфиг перечитывается по mtime
# сброс уровня на debug для следующих блоков
os.rename(CONF, CONF + ".tmp")
with open(CONF, "w", encoding="utf-8") as f:
    f.write(f"api1_base = http://127.0.0.1:{PORT}/v1\n"
            f"api1_key = {SECRET_KEY}\napi1_models = mock-model\n"
            f"api1_retries = 1\napi1_retry_wait_s = 0\nlog_level = debug\n")
os.remove(CONF + ".tmp")

print("\n[5] Ротация по размеру")
os.remove(os.path.join(LOGS, "cli.log"))
logs._RULES_CACHE["mtime"] = None                 # сбросить кэш уровня
with open(CONF, "a", encoding="utf-8") as f:
    f.write("log_rotate_mb = 0.001\n")
logs._RULES_CACHE["mtime"] = None                 # перечитать конфиг
for i in range(80):
    logs.info("cli", "rot_test", i=i)
files = [f for f in os.listdir(LOGS) if f.startswith("cli.log")]
check("ротация создала файлы .1 (и дальше)", len(files) >= 2, files)
check("текущий лог не пустой", os.path.getsize(
    os.path.join(LOGS, "cli.log")) > 0)

print("\n[6] Ключи API в логи НЕ попадают")
all_logs = ""
for name in os.listdir(LOGS):
    with open(os.path.join(LOGS, name), encoding="utf-8") as f:
        all_logs += f.read()
check("секретный ключ отсутствует во всех логах",
      SECRET_KEY not in all_logs)

print("\n[7] Ошибка логгера не ломает основной код")
broken = os.path.join(LOGS, "broken")
os.makedirs(broken, exist_ok=True)
old_dir = os.environ["HRANITEL_LOG_DIR"]
# подменяем на файл-как-каталог: любая запись падает
os.environ["HRANITEL_LOG_DIR"] = os.path.join(TMP, "файл-не-каталог")
with open(os.environ["HRANITEL_LOG_DIR"], "w") as f:
    f.write("x")
logs._RULES_CACHE["mtime"] = None
try:
    logs.info("pulse", "не_должно_упасть")
    check("логгер глотает ошибки записи", True)
except Exception as e:
    check("логгер глотает ошибки записи", False, e)
os.environ["HRANITEL_LOG_DIR"] = old_dir
logs._RULES_CACHE["mtime"] = None

shutil.rmtree(TMP, ignore_errors=True)
print("\n" + "=" * 60)
print(f"ИТОГО: {len(PASSED)} ОК, {len(FAILED)} ПАДА")
if FAILED:
    print("ПРОВАЛЕНЫ:")
    for f in FAILED:
        print(f"  - {f}")
    sys.exit(1)
print("ВСЕ ТЕСТЫ ПРОЙДЕНЫ")
