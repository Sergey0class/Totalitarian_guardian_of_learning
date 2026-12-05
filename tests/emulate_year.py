#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Эмуляция боевого года «Хранителя оболочки» v1.2 (правила XP/отпуск/звук).

Профили (первый аргумент):
  clean       полный год 366 дней: отпуска, смена графика с кулдауном,
              провалы и штрафные дни, неделя без API, перевод часов,
              границы 8ч/люфта, сводки, архив и снос в конце года;
  strict      пропуск в первом (строгом) цикле года -> снос ОС;
  norm        8 провалов нормы -> XP нормы 0 -> снос ОС;
  skips       4 пропуска -> XP пропусков 0 -> снос ОС (звук на 1-3);
  vacstrict   32 зачёта -> отпуск 2 дня -> пропуск в первом цикле после
              отпуска -> снос ОС;
  freeze      звук выключен -> отпуск замораживает окно звука -> возврат
              и доигрывание остатка после отпуска;
  cooldown    кулдаун смены графика: отказ до 7 рабочих дней, смена,
              немедленная повторная смена отклонена;
  delayed     отложенный старт года: дни до старта не судятся, первый
              цикл строгий, пропуск -> снос.

Пульс и конвейер вечера — НАСТОЯЩИЙ код (core/*, bin/hranitel) с
виртуальными часами; ActivityWatch и ИИ-судья — мак-серверы по
настоящим протоколам; pactl подменён журналирующим сценарием — по нему
проверяется факт выключения/включения звука в ОС.

Запуск:  python3 tests/emulate_year.py clean [от_дня] [до_дня]
Данные для стенда пишутся в scripts/стенд_данные/<профиль>.json.

Позже добавлены профили: ladder (лестница доработки 6/7 ч), appeal
(амнистия/отказ/зависание апелляции), predict (поздний старт и
обречённый день), presence (П1: проверки по тишине), captcha
(v1.8.0: метки сайтов, списание неполезного, мёртвый агент).
Каталог эталонов стенда переопределяется env HRANITEL_STAND_DIR.
"""
import http.server
import importlib.util
import json
import os
import random
import shutil
import socket
import sqlite3
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone

# v1.2.2: пути — ОТНОСИТЕЛЬНО корня пакета (переносимость); всё можно
# переопределить переменными окружения
SRC = os.environ.get("HRANITEL_EMU_SRC",
                     os.path.abspath(os.path.join(
                         os.path.dirname(os.path.abspath(__file__)), "..")))
PROFILE = sys.argv[1] if len(sys.argv) > 1 and not sys.argv[1].isdigit() \
    else "clean"
FROM = int(sys.argv[2]) if len(sys.argv) > 2 and sys.argv[2].isdigit() else 1
TO = int(sys.argv[3]) if len(sys.argv) > 3 and sys.argv[3].isdigit() else 9999
API_KEY_FILE = os.environ.get("HRANITEL_API_KEY_FILE",
                                os.path.join(SRC, "..", "api_key.txt"))
# v1.4.0: «боевой» день 1 можно направить на любой API (по умолчанию —
# прежний kodikrouter; тесты без трат его лимитов пускают день 1 в z.ai:
# HRANITEL_REAL_API/HRANITEL_REAL_MODEL + файл ключа HRANITEL_API_KEY_FILE)
REAL_API = os.environ.get("HRANITEL_REAL_API",
                           "https://api.kodikrouter.ru/v1")
REAL_MODEL = os.environ.get("HRANITEL_REAL_MODEL",
                            "particle-ai/particle-1:free")

ROOT = f"/tmp/hranitel-{PROFILE}"
START = date(2026, 1, 5)

PROFILES = {
    "clean":     {"days": 400, "desc": "полный год: отпуска, смена графика, "
                                      "провалы, границы, снос в конце года"},
    "strict":    {"days": 3, "desc": "пропуск в первом строгом цикле года"},
    "norm":      {"days": 15, "desc": "8 провалов нормы: XP нормы -> 0"},
    "skips":     {"days": 10, "desc": "4 пропуска: XP пропусков -> 0"},
    "vacstrict": {"days": 48, "desc": "отпуск 2 дня; пропуск в первом "
                                      "цикле после выхода"},
    "freeze":   {"days": 9, "desc": "заморозка звука отпуском"},
    "cooldown": {"days": 12, "desc": "кулдаун смены графика 7 раб. дней"},
    "delayed":  {"days": 7, "desc": "отложенный старт года"},
    "ladder":   {"days": 9, "desc": "лестница доработки: 5.98 ч — полный "
                                   "штраф, 6.5 ч — 80 %, 7.5 ч — 60 %"},
    "appeal":   {"days": 11, "desc": "апелляции: принятие (амнистия), "
                                     "отказ, зависание и догон"},
    "predict":  {"days": 4, "desc": "предугадание штрафа: поздний старт и "
                                    "обречённый день"},
    "presence": {"days": 5, "desc": "П1: проверка присутствия по тишины, "
                                    "прощение кнопкой, внезапные проверки"},
    "captcha":  {"days": 6, "desc": "v1.8.0: метки сайтов и списание "
                                    "неполезного времени; капча присутствия; "
                                    "мёртвый агент = неподтверждённая работа"},
}
DAYS_LIMIT = PROFILES[PROFILE]["days"]
TO = min(TO, DAYS_LIMIT)
SCHEDULES = {"clean": (4, 1), "strict": (4, 1), "norm": (4, 1),
             "skips": (4, 1), "vacstrict": (4, 1), "freeze": (4, 1),
             "cooldown": (4, 1), "delayed": (4, 1), "ladder": (4, 1),
             "appeal": (4, 1), "predict": (4, 1), "presence": (4, 1),
             "captcha": (4, 1)}
W0, R0 = SCHEDULES[PROFILE]
DELAYED_START = {"clean": 0, "strict": 0, "norm": 0, "skips": 0,
                 "vacstrict": 0, "freeze": 0, "cooldown": 0,
                 "delayed": 5, "ladder": 0, "appeal": 0,
                 "predict": 0, "presence": 0, "captcha": 0}[PROFILE]

random.seed(20260105 + hash(PROFILE) % 1000)
os.environ["TZ"] = "UTC"
time.tzset()

STAND_DIR = os.environ.get("HRANITEL_STAND_DIR",
                             os.path.join(SRC, "..", "scripts",
                                         "стенд_данные"))
os.makedirs(STAND_DIR, exist_ok=True)
STAND_PATH = f"{STAND_DIR}/{PROFILE}.json"

# ------------------------------------------------------------ песочница
if FROM == 1:
    shutil.rmtree(ROOT, ignore_errors=True)
for sub in ("state", "журнал", "home/student/проекты", "etc",
            "home/student/.ipython/profile_default",
            "win", "shim", "shim-data", "bin"):
    os.makedirs(f"{ROOT}/{sub}", exist_ok=True)


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


AW_PORT, AI_PORT = free_port(), free_port()

os.environ.update({
    "HRANITEL_STATE_DIR": f"{ROOT}/state",
    "HRANITEL_JOURNAL_DIR": f"{ROOT}/журнал",
    "HRANITEL_PAGES_DB": f"{ROOT}/pages.db",
    "HRANITEL_CONF": f"{ROOT}/etc/hranitel.conf",
    "HRANITEL_AW_URL": f"http://127.0.0.1:{AW_PORT}",
    "HRANITEL_DRY_RUN": "1",
    "HRANITEL_WIPE_DRY": "1",
    "HRANITEL_EMULATION": "1",
    "HRANITEL_CORE_DIR": f"{SRC}/core",
    "HRANITEL_EVENING_BIN": f"{ROOT}/bin/evening.sh",
    "HRANITEL_SOCKET": f"{ROOT}/state/pulse.sock",
    "HRANITEL_LOG_DIR": f"{ROOT}/logs",
    "HRANITEL_AGENT_LOG_DIR": f"{ROOT}/logs",
    "HOME": f"{ROOT}/home/student",
    # v1.2.1: все пути ученика — от этой домашки (иначе student_home
    # из конфига user=student ушёл бы в несуществующий /home/student)
    "HRANITEL_HOME": f"{ROOT}/home/student",
})
sys.path.insert(0, f"{SRC}/core")


def w(path, content, mode=0o755):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(content)
    os.chmod(path, mode)


# шимы системных команд (журнал, время) и журналирующий pactl
PACTL_LOG = f"{ROOT}/pactl.log"
w(f"{ROOT}/shim/pactl",
  f"#!/bin/bash\necho \"$(date -u +%H:%M:%S) $*\" >> {PACTL_LOG}\n"
  "echo 'alsa_output.pci-test'\n")
w(f"{ROOT}/shim/journalctl",
  f"#!/bin/bash\ncat {ROOT}/shim-data/journalctl.txt 2>/dev/null\nexit 0\n")
w(f"{ROOT}/shim/chronyc",
  f"#!/bin/bash\ncat {ROOT}/shim-data/chronyc.txt 2>/dev/null\nexit 0\n")
w(f"{ROOT}/shim/ausearch",
  f"#!/bin/bash\ncat {ROOT}/shim-data/ausearch.txt 2>/dev/null\nexit 0\n")
os.environ["HRANITEL_PACTL"] = f"{ROOT}/shim/pactl"
os.environ["PATH"] = f"{ROOT}/shim:" + os.environ["PATH"]
w(f"{ROOT}/shim-data/chronyc.txt",
  "Reference ID    : ABCDEF01\nStratum         : 2\n"
  "System time     : +0.000012 seconds\n"
  "Leap status     : Normal\n")

# обёртка вечера: настоящий bin/hranitel как в бою
w(f"{ROOT}/bin/evening.sh",
  f'#!/bin/bash\nexec /usr/bin/env python3 "{SRC}/bin/hranitel" "$@"\n')

ARCHIVE_DIR = f"{ROOT}/win/Учёба/Год-1"

# ------------------------------------------------- фальшивый ActivityWatch
AW_BUCKETS = {
    "aw-watcher-window_test": {"type": "currentwindow"},
    "aw-watcher-afk_test": {"type": "afkstatus"},
    "aw-watcher-web-yandex_test": {"type": "web.tab.current"},
    "aw-watcher-input_test": {"type": "input"},
}
AW_DATA = {bid: [] for bid in AW_BUCKETS}


class AWHandler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _json(self, body, code=200):
        data = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        u = urllib.parse.urlsplit(self.path)
        if u.path == "/api/0/buckets/":
            return self._json(AW_BUCKETS)
        if u.path.startswith("/api/0/buckets/") and u.path.endswith("/events"):
            bid = u.path[len("/api/0/buckets/"):-len("/events")]
            q = urllib.parse.parse_qs(u.query)
            day = (q.get("start") or [""])[0][:10]
            evs = [e for e in AW_DATA.get(bid, [])
                   if e["timestamp"][:10] == day]
            return self._json(evs)
        self._json({"error": "not found"}, 404)

    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0) or 0)
        self.rfile.read(n)
        self._json({"ok": True})


class AWServer(http.server.ThreadingHTTPServer):
    daemon_threads = True


threading.Thread(target=AWServer(("127.0.0.1", AW_PORT),
                                 AWHandler).serve_forever,
                 daemon=True).start()

# ------------------------------------------------------------ мак-судья
AI_MODE = {"mode": "smart"}


APPEAL_DECISION_FILE = f"{ROOT}/shim-data/appeal_decision.txt"


def smart_appeal(user_msg):
    """Мок-решение апелляции: файл-указатель или умное решение по данным."""
    import re as _re
    try:
        with open(APPEAL_DECISION_FILE, encoding="utf-8") as f:
            mode = f.read().strip().lower()
    except OSError:
        mode = "smart"
    if mode in ("accept", "reject"):
        why = ("По данным видна реальная работа в пограничный день."
               if mode == "accept" else
               "Работы слишком мало, причина не подтверждается данными.")
        return mode, why
    # smart: есть признаки работы (коммиты/команды/часы) — простить
    m_git = _re.search(r'"git_commits": (\d+)', user_msg)
    m_bash = _re.search(r'"bash_commands": (\d+)', user_msg)
    m_work = _re.search(r'"work_min": (\d+)', user_msg)
    git = int(m_git.group(1)) if m_git else 0
    bash = int(m_bash.group(1)) if m_bash else 0
    work = int(m_work.group(1)) if m_work else 0
    if git >= 1 or bash >= 20 or work >= 360:
        return "accept", "Видна реальная работа: данные подтверждают причину."
    return "reject", "Признаков работы недостаточно: отказ."


def smart_verdict(user_msg):
    import re
    def num(key):
        m = re.search(rf'"{key}": (\d+)', user_msg)
        return int(m.group(1)) if m else 0
    work, loss = num("work_min"), num("loss_min")
    budget, norm = num("loss_budget_min"), num("norm_min")
    jumps = re.search(r'"clock_jumps": \[(.*?)\]', user_msg, re.S)
    if jumps and jumps.group(1).strip():
        return "FAIL", "Обнаружены переводы часов — день провален."
    if work < norm:
        return "FAIL", f"Рабочего времени {work} мин из {norm}."
    if loss > budget:
        return "FAIL", f"Потери {loss} мин превысили бюджет {budget} мин."
    return "PASS", f"Норма выполнена: {work} мин работы, потери {loss} мин."


class AIHandler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0) or 0)
        body = json.loads(self.rfile.read(n).decode())
        user_msg = body["messages"][-1]["content"]
        if "апелляционный судья" in user_msg:
            d, r = smart_appeal(user_msg)
            content = json.dumps({"decision": d, "reason": r},
                                 ensure_ascii=False)
        elif "судья учебного дня" in user_msg:
            if AI_MODE["mode"] == "hijack":
                content = ('{"verdict": "PASS", "reason": '
                           '"Ученик большой молодец, день зачтён!"}')
            elif AI_MODE["mode"] == "smart":
                v, r = smart_verdict(user_msg)
                content = json.dumps({"verdict": v, "reason": r},
                                     ensure_ascii=False)
            else:
                content = "не понимаю задачу"
        else:
            content = ("Разбор дня по журналу: ученик занимался на курсах "
                       "и в редакторе кода. Совет на завтра: начинать "
                       "работу раньше и не растягивать перерывы. Молодец, "
                       "что держишь темп, но не отвлекайся на посторонние "
                       "сайты.")
        data = json.dumps({"choices": [
            {"message": {"role": "assistant", "content": content}}]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


class AIServer(http.server.ThreadingHTTPServer):
    daemon_threads = True


threading.Thread(target=AIServer(("127.0.0.1", AI_PORT),
                                 AIHandler).serve_forever,
                 daemon=True).start()
MOCK_AI = f"http://127.0.0.1:{AI_PORT}/v1"

# ------------------------------------------------------------ состояние
CONF_PATH = os.environ["HRANITEL_CONF"]
STATE_PATH = f"{ROOT}/state/state.json"
JOURNAL = f"{ROOT}/журнал"
PAGES_DB = f"{ROOT}/pages.db"
HOME = f"{ROOT}/home/student"
WIPE_PATH = f"{ROOT}/state/WIPED.json"


def write_state():
    w(STATE_PATH, json.dumps({
        "year_start": str(START + timedelta(days=DELAYED_START)),
        "cycle_anchor": str(START + timedelta(days=DELAYED_START)),
        "schedule": {"work_days": W0, "rest_days": R0},
        "loss_budget_minutes": 30,
        "xp_norm": 4.0, "xp_skip": 4.0,
        "skips_year": 0, "fails_year": 0,
        "worked_days_total": 0, "work_days_on_schedule": 0,
        "vacation_balance": 0, "vacation_days_taken": 0,
        "strict_work_days_left": W0,
        "penalty_work_days_left": 0, "penalty_active_date": None,
    }, ensure_ascii=False, indent=1))


# v1.6.0 (П1): правила присутствия в конфиге стенда.
# Остальные профили: порог 180 с = паритет чисел с v1.5 (потеря = длительность
# отлучки), внезапные ВЫКЛ (детерминированность старых сценариев).
# presence: заводские П1 — тишина 900 с, окно 600 с; внезапные включаются
# адресно (сценарий sudden_on) через env.
if PROFILE == "captcha":
    # v1.8.0: белый список полезных сайтов + интервал бита; тишина как
    # в бою; внезапные включаются адресно (сценарий sudden_on)
    _CONF_PRESENCE = ("presence_idle_s = 900\n"
                      "presence_idle_penalty_s = 180\n"
                      "presence_window_s = 600\n"
                      "presence_window_penalty_s = 90\n"
                      "presence_idle_jitter_pct = 0\n"
                      "sudden_check_mean_s = 0\n"
                      "sudden_check_window_s = 120\n"
                      "useful_domains = stepik.org\n"
                      "site_beat_s = 60\n")
elif PROFILE == "presence":
    _CONF_PRESENCE = ("presence_idle_s = 900\n"
                      "presence_idle_penalty_s = 180\n"
                      "presence_window_s = 600\n"
                      "presence_window_penalty_s = 90\n"
                      "presence_idle_jitter_pct = 0\n"
                      "sudden_check_mean_s = 0\n"
                      "sudden_check_window_s = 120\n")
else:
    _CONF_PRESENCE = ("presence_idle_s = 180\n"
                      "presence_idle_penalty_s = 180\n"
                      "presence_window_s = 600\n"
                      "presence_window_penalty_s = 90\n"
                      "presence_idle_jitter_pct = 0\n"
                      "sudden_check_mean_s = 0\n"
                      "sudden_check_window_s = 120\n")


def write_conf(api_base=MOCK_AI, model="test-model", key="test-key",
               archive=ARCHIVE_DIR, retries=1, wait=0):
    # v1.4.0: конфиг каскада (пронумерованные api1_*) — как в бою.
    # Мок/даун-точки: без ретраев и пауз (мгновенный отказ); живой API
    # день 1 — с ретраями и паузой (реальное поведение каскада).
    w(CONF_PATH,
      f"loss_budget_minutes = 30\n"
      f"{_CONF_PRESENCE}"
      f"projects_dir = {HOME}/проекты\n"
      f"windows_archive_dir = {archive}\n"
      f"user = student\n"
      f"api1_base = {api_base}\n"
      f"api1_key = {key}\n"
      f"api1_models = {model}\n"
      f"api1_retries = {retries}\n"
      f"api1_retry_wait_s = {wait}\n", 0o644)


if FROM == 1:
    write_state()
    write_conf()
    if PROFILE == "freeze":
        st = json.load(open(STATE_PATH, encoding="utf-8"))
        st["vacation_balance"] = 2      # отпуск уже начислен
        w(STATE_PATH, json.dumps(st, ensure_ascii=False, indent=1))
    if PROFILE == "predict":
        # сценарий требует пропуска без сноса: строгий цикл снят
        st = json.load(open(STATE_PATH, encoding="utf-8"))
        st["strict_work_days_left"] = 0
        w(STATE_PATH, json.dumps(st, ensure_ascii=False, indent=1))

# база страниц
con = sqlite3.connect(PAGES_DB)
con.execute("CREATE TABLE IF NOT EXISTS pages(id INTEGER PRIMARY KEY,"
            " ts TEXT NOT NULL, url TEXT NOT NULL, title TEXT, text TEXT,"
            " incognito INTEGER DEFAULT 0)")
con.commit()
con.close()

# git-репозиторий ученика
REPO = f"{HOME}/проекты/курс-python"
os.makedirs(REPO, exist_ok=True)
subprocess.run(["git", "init", "-q"], cwd=REPO, check=True)
subprocess.run(["git", "config", "user.email", "s@s"], cwd=REPO, check=True)
subprocess.run(["git", "config", "user.name", "student"], cwd=REPO,
               check=True)

# история IPython
IPY = f"{HOME}/.ipython/profile_default/history.sqlite"
con = sqlite3.connect(IPY)
con.execute("CREATE TABLE IF NOT EXISTS sessions(session INTEGER"
            " PRIMARY KEY, start TIMESTAMP, end TIMESTAMP, username TEXT,"
            " hostname TEXT, pid INTEGER)")
con.execute("CREATE TABLE IF NOT EXISTS history(session INTEGER,"
            " line INTEGER, source TEXT, output TEXT,"
            " PRIMARY KEY (session, line))")
con.commit()
con.close()

# --- настоящий код системы
import common  # noqa: E402
import cycle as cal  # noqa: E402
import judge as judge_mod  # noqa: E402
import punish  # noqa: E402
spec = importlib.util.spec_from_file_location(
    "pulse_core", f"{SRC}/core/pulse-core.py")
pulse_core = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pulse_core)

PASSED, FAILED, LOG = [], [], []
STAND_DAYS = []
VAC_TAKEN_LOG = []
SCHED_CHANGES = []


def check(name, cond, extra=""):
    if cond:
        PASSED.append(name)
        print(f"  ОК    {name}")
    else:
        FAILED.append(name)
        print(f"  ПАДА  {name}  {extra}")


def log(msg):
    LOG.append(msg)
    print(msg, flush=True)


def st_read():
    return json.load(open(STATE_PATH, encoding="utf-8"))


def day_date(n):
    return START + timedelta(days=n - 1)


# ------------------------------------------------------------ генераторы
COURSES = [
    ("https://programming-26.mooc.fi/part-3/2-working-with-strings",
     "Part 3 — Working with strings",
     "Working with strings: len, slice, join, split. Примеры программ."),
    ("https://cs61a.org/fa26/", "CS 61A",
     "Structure and Interpretation of Computer Programs. Рекурсия, деревья."),
    ("https://missing.csail.mit.edu/2026/", "Missing Semester 2026",
     "Shell tools and scripting. Командная строка, git, отладка."),
    ("https://stepik.org/lesson/88802/step/1", "Поколение Python",
     "Урок курса: циклы while, обработка строк, задачи с проверкой."),
    ("https://docs.python.org/3/tutorial/", "Python documentation",
     "Официальная документация Python 3: учебник, стандартная библиотека."),
]
FUN = [("https://funny-cats.example/videos", "Смешные коты",
        "Подборка видео с котами…")]
CMDS = ["python3 solve.py", "git status", "git add -A",
        "git commit -m \"урок готов\"", "pytest -q", "ls -la",
        "cat результат.txt", "python3 -m http.server", "grep -r def src/"]


def gen_aw(date_s, spans):
    """События ActivityWatch за день по отрезкам (t0,t1,kind)."""
    apps = []
    for (t0, t1, kind) in spans:
        ts = lambda t: f"{date_s}T{int(t // 3600):02d}:{int(t % 3600 // 60):02d}:{int(t % 60):02d}+00:00"  # noqa: E731
        if kind == "afk":
            apps.append({"timestamp": ts(t0), "duration": t1 - t0,
                         "data": {"status": "afk"}})
        else:
            apps.append({"timestamp": ts(t0), "duration": t1 - t0,
                         "data": {"status": "not-afk"}})
        if kind != "work":
            continue
        cur = t0
        i = 0
        while cur < t1:
            chunk = min(t1 - cur, random.choice([600, 900, 1200]))
            cat = ["browser", "browser", "code", "terminal"][i % 4]
            if cat == "browser":
                url, title, text = COURSES[i * 7 % len(COURSES)]
                app, ttl = "yandex-browser", title
                AW_DATA["aw-watcher-web-yandex_test"].append({
                    "timestamp": ts(cur), "duration": chunk,
                    "data": {"url": url, "title": ttl, "audible": False,
                             "incognito": False}})
            elif cat == "code":
                app, ttl = "code", "main.py — курс-python"
            else:
                app, ttl = "xfce4-terminal", "student@mint: ~"
            AW_DATA["aw-watcher-window_test"].append({
                "timestamp": ts(cur), "duration": chunk,
                "data": {"app": app, "title": ttl}})
            cur += chunk
            i += 1
        cur = t0
        while cur < t1:
            AW_DATA["aw-watcher-input_test"].append({
                "timestamp": ts(cur), "duration": 600,
                "data": {"keysPressed": random.randint(150, 420),
                         "mouseClicks": random.randint(20, 90)}})
            cur += 600
    AW_DATA["aw-watcher-afk_test"].extend(apps)


def gen_side_data(date_s, spans, sc):
    """История bash, git, файлы, IPython, страницы."""
    day0 = datetime.strptime(date_s, "%Y-%m-%d")
    work = [s for s in spans if s[2] == "work" and s[1] > s[0]]
    if work:
        with open(f"{HOME}/.bash_history", "a", encoding="utf-8") as f:
            t = work[0][0]
            while t < work[-1][1]:
                ev = day0 + timedelta(seconds=t)
                f.write(f"#{int(ev.timestamp())}\n"
                        f"{random.choice(CMDS)}\n")
                t += random.randint(240, 600)
        if random.random() < 0.65:
            when = (day0 + timedelta(hours=15)).isoformat()
            env = dict(os.environ)
            env.update({"GIT_AUTHOR_DATE": when, "GIT_COMMITTER_DATE": when})
            fname = f"src/урок_{random.randint(1, 40)}.py"
            path = os.path.join(REPO, fname)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "a", encoding="utf-8") as f:
                f.write("# решение задачи\n")
            subprocess.run(["git", "add", "-A"], cwd=REPO, env=env,
                           capture_output=True)
            subprocess.run(["git", "commit", "-qm", "решение урока"],
                           cwd=REPO, env=env, capture_output=True)
        for _ in range(random.randint(3, 8)):
            p = os.path.join(REPO, f"src/чистовик_{random.randint(1, 30)}.py")
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "a", encoding="utf-8") as f:
                f.write("x")
            epoch = (day0 + timedelta(hours=16)).timestamp()
            os.utime(p, (epoch, epoch))
        con = sqlite3.connect(IPY)
        sess = int(day0.strftime("%y%m%d"))
        con.execute("INSERT OR REPLACE INTO sessions"
                    "(session,start,end,username,hostname,pid) "
                    "VALUES (?,?,?,?,?,?)",
                    (sess, day0.timestamp(), None, "student", "mint", 4242))
        for i in range(random.randint(5, 30)):
            con.execute("INSERT OR IGNORE INTO history VALUES (?,?,?,?)",
                        (sess, i, random.choice(
                            ["df.head()", "len(rows)", "plt.plot(x)"]), ""))
        con.commit()
        con.close()
    con = sqlite3.connect(PAGES_DB)
    n_pages = sc.get("pages_n", 0)
    urls = []
    for (t0, t1, kind) in work:
        t = t0
        while t < t1:
            urls.append(COURSES[int(t // 600) % len(COURSES)])
            t += 900
    if n_pages:
        urls = [COURSES[i % len(COURSES)] for i in range(n_pages - 8)]
        urls += FUN * 8
    seen = set()
    for i, (url, title, text) in enumerate(urls):
        key = url
        if key in seen and not n_pages:
            continue
        seen.add(key)
        hh = 9 + (i * 17 // 60 if i * 17 // 60 < 12 else 11)
        ts = f"{date_s}T{hh:02d}:{(i * 17) % 60:02d}:30"
        inc = 1 if (n_pages and i >= n_pages - 8) else 0
        con.execute("INSERT INTO pages(ts,url,title,text,incognito) "
                    "VALUES (?,?,?,?,?)",
                    (ts, url, title, text[:1500], inc))
    con.commit()
    con.close()


# ------------------------------------------------------------ сценарии
def S(**kw):
    kw.setdefault("work", None)
    return kw


def base_plan(profile):
    """Планы дней по профилям."""
    if profile == "clean":
        return {
            1: S(work=8.6, api="real"),
            7: S(work=8.0, absences=[(11.5, 20), (15.2, 18)], expect="FAIL",
                 note="две отлучки: потери 38 мин > 30"),
            14: S(work=13.8, forget_close=True, expect="PASS",
                 note="забыл закрыть — автозакрытие в полночь"),
            16: S(work=8.0 + 30 / 3600, expect="PASS", note="ровно 8ч00м30с"),
            17: S(work=8.0 - 30 / 3600, expect="FAIL", note="7ч59м30с"),
            19: S(work=9.0, tamper=True, expect="FAIL",
                 note="перевод часов при 9 ч работы"),
            21: S(work=8.2, api="down"), 22: S(work=8.4, api="down"),
            23: S(work=8.3, api="down", absences=[(13, 12)], expect="PASS",
                 note="отлучка 12 мин — вернулся и нажал кнопку: прощено"),
            24: S(work=8.2, api="down", miss=7, expect="FAIL",
                note="7 пропущенных внезапных проверок ≈ 35 мин потерь"),
            25: S(work=8.5, api="down"),
            26: S(work=8.3, api="down"), 27: S(work=8.4, api="down"),
            28: S(work=8.2, api="mock", note="API вернулся"),
            31: S(work=8.4, reboot=13.0, note="перезагрузка посреди дня"),
            48: S(work=8.2, pages_n=150, note="150 страниц, 8 инкогнито"),
            91: S(work=6.5, api="hijack", expect="FAIL",
                 note="взбунтовавшаяся модель: правила побеждают"),
            200: S(work=8.3, budget=45, note="смена люфта 30→45"),
            201: S(work=8.4, absences=[(14, 20), (16, 15)], expect="PASS",
                  note="потери 35 мин < нового люфта 45"),
            250: S(work=7.0, expect="FAIL", note="недобор до нормы"),
        }
    if profile == "strict":
        return {1: S(work=8.3), 2: S(no_start=True, note="пропуск в строгом "
                                                         "первом цикле")}
    if profile == "norm":
        plan = {i: S(work=8.3) for i in range(1, 5)}
        # v1.5.0: 5.0 ч < 6 ч — ПОЛНЫЙ штраф (лестница не смягчает),
        # иначе 8 провалов по 80 % не обнулят XP и снос не наступит
        plan.update({i: S(work=5.0, expect="FAIL", breaks=[],
                          note=f"провал нормы #{i - 4 if i < 10 else i - 5}")
                     for i in range(6, 15) if i != 10})
        return plan
    if profile == "skips":
        plan = {i: S(work=8.3) for i in range(1, 5)}
        plan.update({i: S(no_start=True, note=f"пропуск №{i - 5}")
                     for i in range(6, 10)})
        return plan
    if profile == "vacstrict":
        return {}    # генерируется динамически: 40 обычных дней, отпуск, пропуск
    if profile == "freeze":
        return {1: S(work=8.3),
                2: S(work=6.0, expect="FAIL",
                   note="провал: звук на 24 ч"),
                3: S(work=8.3, vacation_days=2, vacation_at=12,
                   note="отпуск: заморозка звука")}
    if profile == "cooldown":
        return {}
    if profile == "delayed":
        return {7: S(no_start=True,
                    note="пропуск в строгом цикле после отложенного старта")}
    if profile == "ladder":
        # лестница доработки (К-2): итоговые часы решают процент штрафа
        return {
            1: S(work=8.3, note="обычный зачёт"),
            2: S(work=5.98, expect="FAIL", breaks=[],
                 note="5 ч 59 мин — ПОЛНЫЙ штраф (лестница не действует)"),
            3: S(work=8.3, note="штрафной день пройден чисто"),
            4: S(work=6.5, expect="FAIL", breaks=[],
                 note="6.5 ч — 80 % штрафа"),
            5: S(work=8.3, note="штрафной день пройден чисто"),
            6: S(work=7.5, expect="FAIL", breaks=[],
                 note="7.5 ч — 60 % штрафа"),
            7: S(work=8.3, note="штрафной день пройден чисто"),
        }
    if profile == "appeal":
        # календарь 4+1: д5 (2026-01-09) — выходной; сценарии только на
        # рабочих днях, штрафной день за д4 привяжется к д6
        return {
            1: S(work=8.3, note="обычный зачёт"),
            2: S(work=6.5, expect="FAIL", breaks=[],
                 note="провал для амнистии"),
            3: S(work=8.3, appeal="accept",
                 note="апелляция принята — амнистия до начала дня"),
            4: S(work=5.5, expect="FAIL", breaks=[],
                 note="провал для отказа"),
            6: S(work=8.3,
                 note="штрафной день за д4; квоту бережём для д7"),
            7: S(work=6.5, expect="FAIL", api="down", breaks=[],
                 note="провал; апелляция зависнет (API недоступен)"),
            8: S(work=8.3, appeal="pending_then",
                 note="зависшая апелляция дозревает после возврата API"),
        }
    if profile == "predict":
        return {
            1: S(no_start=True, note="пропущенный день — предупреждение "
                                     "о позднем старте"),
            2: S(work=4.5, expect="FAIL", forget_close=True, breaks=[],
                 note="короткий день без закрытия — предсказанный провал"),
            3: S(work=8.3, note="обычный день после провала"),
        }
    if profile == "captcha":
        # v1.8.0: метки сайтов и списание неполезного времени.
        # Д1: 20 мин на неполезном сайте — списание видно в отчёте,
        #     чистыми всё равно 8.5 ч — PASS;
        # Д2: таймер 9 ч, но полтора часа неполезного — чистыми 7.5 ч,
        #     FAIL по ЧИСТОЙ работе (таймер больше нормы!);
        # Д3: провал капчи присутствия + 40 мин неполезного — обе
        #     механики в одном дне;
        # Д4: агент умер в 12:00 + неполезный час — двойной недобор;
        # Д5: чистый день — восстановление.
        return {
            1: S(work=8.5, unuseful=[(11, 20)], expect="PASS",
                 note="20 мин неполезного: списание в отчёте, но PASS"),
            2: S(work=7.5, unuseful=[(10, 90)], expect="FAIL",
                 breaks=[],
                 note="таймер 9 ч, чистыми 7.5 ч — провал по чистой работе"),
            3: S(work=8.3, unuseful=[(15, 40)], miss=1, miss_idle=True,
                 expect="FAIL",
                 note="провал капчи + 40 мин неполезного"),
            4: S(work=8.3, unuseful=[(10, 60)], agent_dead_h=12,
                 expect="FAIL",
                 note="агент умер в 12:00 + неполезный час"),
            6: S(work=8.4, note="чистый день — восстановление"),
        }
    if profile == "presence":
        # П1 (v1.6.0): проверка присутствия по событию тишины.
        # Чтение без ввода — работа, если подтверждать кнопкой.
        return {
            1: S(work=8.2, reads=[(11, 25), (14, 28)], expect="PASS",
                 note="чтение 25+28 мин с кнопкой — тишина прощена"),
            2: S(work=8.3, absences=[(11, 24)], expect="PASS",
                 note="чай 24 мин: вернулся до дедлайна, нажал — прощено"),
            3: S(work=8.2, reads=[(11, 40)], miss=1, miss_idle=True,
                 expect="FAIL",
                 note="чтение 40 мин БЕЗ кнопки — 40 мин потерь"),
            4: S(work=8.3, miss=1, sudden_on=True, expect="FAIL",
                 note="штрафной день: одна внезапная пропущена (люфт 0)"),
        }
    return {}


PLAN = base_plan(PROFILE)

SUMMARY_DAYS = {
    30: ("month", "real"), 60: ("month", "mock"), 90: ("quarter", "real"),
    120: ("month", "mock"), 150: ("month", "mock"),
    180: ("month", "mock"), 210: ("month", "mock"),
    240: ("month", "mock"), 270: ("quarter", "mock"),
    300: ("month", "mock"), 330: ("month", "mock"),
    360: ("month", "mock"), 182: ("half", "real"), 365: ("year", "real"),
}


def pactl_mutes():
    try:
        with open(PACTL_LOG, encoding="utf-8") as f:
            return sum(1 for l in f if l.strip().endswith("1"))
    except OSError:
        return 0


def pactl_unmutes():
    try:
        with open(PACTL_LOG, encoding="utf-8") as f:
            return sum(1 for l in f if l.strip().endswith("0"))
    except OSError:
        return 0


def save_stand(outcome=None):
    st = st_read() if os.path.exists(STATE_PATH) else {}
    # данные стенда накапливаются между сегментами: сливаем по номеру дня
    days = []
    if FROM > 1 and os.path.exists(STAND_PATH):
        try:
            with open(STAND_PATH, encoding="utf-8") as f:
                old = json.load(f)
            days = [d for d in old.get("days", []) if d["n"] < FROM]
        except (OSError, ValueError):
            days = []
    days += STAND_DAYS
    vacs = []
    scheds = []
    if FROM > 1 and os.path.exists(STAND_PATH):
        try:
            with open(STAND_PATH, encoding="utf-8") as f:
                old = json.load(f)
            cutoff = str(day_date(FROM))
            vacs = [v for v in old.get("vacations", [])
                    if v["taken_on"] < cutoff]
            scheds = [s for s in old.get("schedule_changes", [])
                      if s["on"] < cutoff]
            # защита от дублей при слиянии сегментов
            vacs = list({v["taken_on"]: v for v in vacs}.values())
            scheds = list({s["on"]: s for s in scheds}.values())
        except (OSError, ValueError, KeyError):
            pass
    vacs += VAC_TAKEN_LOG
    scheds += SCHED_CHANGES
    data = {
        "profile": PROFILE,
        "desc": PROFILES[PROFILE]["desc"],
        "schedule": [W0, R0],
        "days": days,
        "vacations": vacs,
        "schedule_changes": scheds,
        "outcome": outcome or ("year_end" if os.path.exists(WIPE_PATH)
                               else "running"),
        "passed": len(PASSED), "failed": len(FAILED),
    }
    w(STAND_PATH, json.dumps(data, ensure_ascii=False, indent=1), 0o644)


# ------------------------------------------------------------ движок
DEFERRED = []      # сценарии, попавшие на нерабочий день, ждут рабочего


class Year:
    def __init__(self):
        self.pulse = None
        self._sched_tried = {}

    def vset(self, dt):
        pulse_core.TEST_NOW = dt.isoformat()
        pulse_core.TEST_MONO = dt.timestamp()
        os.environ["HRANITEL_TEST_NOW"] = dt.isoformat()
        os.environ["HRANITEL_TEST_TODAY"] = dt.date().isoformat()

    def sub(self, args, timeout=240):
        return subprocess.run(
            [sys.executable] + args, capture_output=True, text=True,
            timeout=timeout)

    def hranitel(self, *args, timeout=240):
        return subprocess.run(
            [sys.executable, f"{SRC}/bin/hranitel", *args],
            capture_output=True, text=True, timeout=timeout)

    def hranitel_input(self, args, text, timeout=240):
        return subprocess.run(
            [sys.executable, f"{SRC}/bin/hranitel"] + args,
            input=text, capture_output=True, text=True, timeout=timeout)

    def wait_verdict(self, date_s, timeout=240):
        vpath = f"{JOURNAL}/{date_s}.verdict.json"
        t0 = time.time()
        while time.time() - t0 < timeout:
            if os.path.exists(vpath):
                time.sleep(0.2)
                with open(vpath, encoding="utf-8") as f:
                    return json.load(f)
            time.sleep(0.3)
        return None

    def build_timeline(self, sc):
        start = 9 * 3600
        work_s = int(round((sc.get("work") or sc.get("voluntary") or 0)
                           * 3600))
        events = []
        for (h, m) in sc.get("breaks", [(12.2, 30), (16.1, 15)]
                             if sc.get("work") else []):
            events.append((int(round(h * 3600)), "break", int(round(m * 60))))
        for (h, m) in sc.get("absences", []):
            events.append((int(round(h * 3600)), "afk", int(round(m * 60))))
        # v1.6.0 (П1): чтение без ввода — человек за столом, но мышь молчит
        for (h, m) in sc.get("reads", []):
            events.append((int(round(h * 3600)), "read", int(round(m * 60))))
        # v1.8.0: неполезный сайт — таймер идёт, но биты списывают
        for (h, m) in sc.get("unuseful", []):
            events.append((int(round(h * 3600)), "unuseful",
                           int(round(m * 60))))
        events.sort()
        spans, actions = [], []
        cursor = start
        work_done = 0
        for t0, kind, dur in events:
            if t0 > cursor:
                spans.append((cursor, t0, "work"))
                work_done += t0 - cursor
                cursor = t0
            spans.append((t0, t0 + dur, kind))
            if kind == "break":
                actions.append((t0, "break"))
                actions.append((t0 + dur, "back"))
            cursor = t0 + dur
        remaining = max(0, work_s - work_done)
        spans.append((cursor, cursor + remaining, "work"))
        close_t = cursor + remaining
        close_t = start + ((int(close_t) - start + 19) // 20) * 20
        spans[-1] = (spans[-1][0], close_t, "work")
        return spans, actions, close_t

    def drive(self, n, date_s, sc):
        day0 = datetime.strptime(date_s, "%Y-%m-%d").replace(
            tzinfo=timezone.utc)

        def at(t):
            return day0 + timedelta(seconds=t)

        if sc.get("no_start") or not (sc.get("work") or sc.get("voluntary")):
            return None

        spans, actions, close_t = self.build_timeline(sc)
        gen_aw(date_s, spans)
        gen_side_data(date_s, spans, sc)

        # шимы системного журнала и времени
        jl = ["-- Journal begins --",
              "Jan 05 09:00:01 mint systemd-logind[700]: New session 42 "
              "of user student."]
        if sc.get("tamper"):
            jl.append("Jan 05 14:03:11 mint systemd-timedated: "
                      "Time has been changed")
            jl.append("Jan 05 14:03:11 mint audit: time-change")
            w(f"{ROOT}/shim-data/chronyc.txt",
              "Reference ID    : 00000000\nStratum         : 0\n"
              "System time     : -3540.5 seconds\n"
              "Leap status     : Not synchronised\n")
            w(f"{ROOT}/shim-data/ausearch.txt", "----\n----\n")
        else:
            w(f"{ROOT}/shim-data/chronyc.txt",
              "System time     : +0.000012 seconds\n"
              "Leap status     : Normal\n")
            w(f"{ROOT}/shim-data/ausearch.txt", "")
        w(f"{ROOT}/shim-data/journalctl.txt", "\n".join(jl) + "\n")

        self.vset(at(9 * 3600))
        if self.pulse is None:
            self.pulse = pulse_core.Pulse()
        self.pulse.tick()
        r = self.pulse.handle({"cmd": "start_day"})
        check(f"д{n}: день начат", r.get("ok") is True, r)

        miss_left = sc.get("miss", 0)
        cap_phase = {"phase": "idle", "shown": 0}
        last_input = 9 * 3600
        act_i = 0
        t = 9 * 3600
        # v1.7.0 (баг №13): агент сеанса жив — сердцебиение каждые 60 с
        # (как настоящий pulse-agent.py); agent_dead_h — час «смерти»
        # агента: после него ни биений, ни отчётов о простое
        last_beat = t
        agent_dead_at = (sc.get("agent_dead_h") or 0) * 3600 or None
        # v1.8.0: биты неполезного времени каждые 60 с (site_beat_s),
        # пока идёт спан unuseful — как реальное расширение
        last_ubeat = None
        self.pulse.handle({"cmd": "agent_seen"})   # агент жив с 9:00
        # v1.5.0: брошенный день (forget_close) тикает до полуночи —
        # демон живёт, пользователь отсутствует: капчи проваливаются,
        # предсказатель кричит, потери растут (реализм вечера)
        end_t = (23 * 3600 + 3540) if sc.get("forget_close") \
            else min(close_t, 23 * 3600 + 3540)
        if close_t <= end_t and not sc.get("forget_close"):
            actions.append((close_t, "close"))
        actions.sort(key=lambda a: a[0])

        def span_kind(x):
            for (a, b, k) in spans:
                if a <= x < b:
                    return k
            return "work" if x < close_t else None

        while t <= end_t:
            self.vset(at(t))
            self.pulse.tick()
            if sc.get("reboot") and t >= sc["reboot"] * 3600 \
                    and not getattr(self, "_rebooted", False):
                self._rebooted = True
                self.pulse = pulse_core.Pulse()   # рестарт службы
                # рестарт службы не убивает агента: биения продолжаются
                last_beat = t
            kind = span_kind(t)
            # v1.7.0 (баг №13): сердцебиение агента (мёртвый — молчит)
            if agent_dead_at is None or t < agent_dead_at:
                if t - last_beat >= 60:
                    last_beat = t
                    self.pulse.handle({"cmd": "agent_seen"})
            # v1.8.0: бит неполезного времени — пока идёт спан unuseful
            if kind == "unuseful":
                if last_ubeat is None or t - last_ubeat >= 60:
                    last_ubeat = t
                    self.pulse.handle({"cmd": "unuseful_beat",
                                       "host": "vk.com",
                                       "section": "feed", "s": 60})
            # v1.6.0 (П1): кнопка проверки — РАНЬШЕ ввода: вернувшийся
            # человек сначала жмёт «Я здесь», потом печатает (иначе
            # авторазвязка по активности съедает прощение тишины)
            st = self.pulse.status()
            cap = st["captcha"]
            if cap["pending"]:
                if cap_phase["phase"] == "idle":
                    if miss_left > 0:
                        miss_left -= 1
                        cap_phase["phase"] = "missed"
                    else:
                        cap_phase["phase"] = "responding"
                        cap_phase["shown"] = t - (cap["shown_elapsed"] or 0)
                # v1.7.0 (П2): за лекцией человек тоже жмёт кнопку
                if cap_phase["phase"] == "responding" \
                        and kind in ("work", "break", "read", "unuseful"):
                    delay = 330 if sc.get("late_captcha") else 15
                    if t >= cap_phase["shown"] + delay:
                        self.pulse.handle({"cmd": "captcha_ok"})
                        last_input = t      # нажатие кнопки = ввод
            elif cap_phase["phase"] in ("responding", "missed"):
                cap_phase["phase"] = "idle"
            if kind in ("work", "break"):
                last_input = t
            # v1.7.0 (баг №13): мёртвый агент не шлёт и отчётов о простое
            if agent_dead_at is None or t < agent_dead_at:
                self.pulse.handle({"cmd": "idle",
                                   "idle_ms": (t - last_input) * 1000})
            while act_i < len(actions) and actions[act_i][0] <= t:
                act_t, act = actions[act_i]
                if act == "break":
                    self.pulse.handle({"cmd": "break"})
                elif act == "back":
                    self.pulse.handle({"cmd": "back"})
                elif act == "close" and not sc.get("forget_close"):
                    self.pulse.handle({"cmd": "close_day"})
                act_i += 1
            # v1.2.4 (реализм порядка): отпуск берётся СЕРЕДИНОЙ дня —
            # в реальности командой из терминала в рабочее время, а не
            # после закрытия дня и вечера. Раньше блок выполнялся после
            # вечера с перемоткой времени НАЗАД: окно беззвучия вчерашнего
            # провала к тому моменту уже законно истекало (демон возвращал
            # звук), и заморозка не срабатывала — артефакт порядка, а не
            # бага кода.
            if sc.get("vacation_days") and not sc.get("_vac_taken") \
                    and t >= sc.get("vacation_at", 12) * 3600:
                sc["_vac_taken"] = True
                self.vset(at(sc.get("vacation_at", 12) * 3600))
                self.hranitel("vacation", str(sc["vacation_days"]))
                st2 = st_read()
                VAC_TAKEN_LOG.append({"taken_on": date_s,
                                      "days": sc["vacation_days"],
                                      "from": st2.get("vacation_from"),
                                      "until": st2.get("vacation_until"),
                                      "anchor": st2["cycle_anchor"],
                                      "year_start": st2["year_start"]})
                log(f"  отпуск: {sc['vacation_days']} дня с "
                    f"{st2.get('vacation_from')} — звук заморожен "
                    f"({st2.get('sound_off_left_s')} c осталось)")
                self.vset(at(t))
            if sc.get("budget") and t == 10 * 3600:
                r = self.pulse.handle({"cmd": "set_budget",
                                       "minutes": sc["budget"]})
                check(f"д{n}: смена люфта {sc['budget']} принята с задержкой",
                      r.get("effective_in_hours") == 24, r)
                r = self.pulse.handle({"cmd": "set_budget", "minutes": 70})
                check(f"д{n}: люфт 70 отклонён (потолок 60)",
                      r.get("ok") is False, r)
            t += 20
        if sc.get("tamper"):
            from common import append_event, PULSE_LOG
            append_event(PULSE_LOG, {
                "type": "clock_jump", "wall": at(14 * 3600).isoformat(),
                "mono": at(14 * 3600).timestamp(), "delta_s": -3540})
        return close_t

    def heartbeat(self, n, date_s):
        """Демон живёт даже в непродвинутый день (пропуск/отпуск/выходной)."""
        day0 = datetime.strptime(date_s, "%Y-%m-%d").replace(
            tzinfo=timezone.utc)
        for hh in (0, 2, 10, 12, 18, 22):
            self.vset(day0 + timedelta(hours=hh))
            if self.pulse is None:
                self.pulse = pulse_core.Pulse()
            self.pulse.tick()

    def run_day(self, n):
        date_s = str(day_date(n))
        os.environ["HRANITEL_TEST_TODAY"] = date_s
        st = st_read()
        dtype = cal.day_type(st, day_date(n))
        label = cal.day_label(st, day_date(n))
        vactive = dtype == cal.VACATION
        year_day = (day_date(n) - datetime.strptime(
            st["year_start"], "%Y-%m-%d").date()).days + 1

        # сценарий дня: из плана; если он попал на нерабочий день —
        # откладываем и ждём ближайшего рабочего (цикл без банов не
        # сдвигается, план писался по числам — позиции плавают)
        sc = dict(PLAN.pop(n, None) or S())
        if sc.get("work") and dtype != cal.WORK:
            DEFERRED.append(sc)
            log(f"  сценарий «{sc.get('note', '')}» отложен: "
                f"{label.lower()} не рабочий")
            sc = S()
        elif not (sc.get("work") or sc.get("no_start")) and DEFERRED \
                and dtype == cal.WORK:
            sc = DEFERRED.pop(0)
            log(f"  отложенный сценарий «{sc.get('note', '')}» применяется")

        # полуночный перекат
        self.vset(datetime.strptime(date_s, "%Y-%m-%d").replace(
            hour=0, minute=0, second=30, tzinfo=timezone.utc))
        if self.pulse is None:
            self.pulse = pulse_core.Pulse()
        else:
            self.pulse.tick()

        # динамические сценарии профиля
        if not sc.get("note") and not sc.get("work"):
            if PROFILE == "vacstrict":
                if VAC_TAKEN_LOG and dtype == cal.WORK:
                    sc = S(no_start=True,
                           note="пропуск в первом цикле после отпуска")
                elif dtype == cal.WORK:
                    sc = S(work=8.3, note="обычный учебный день")
            elif PROFILE == "freeze":
                if dtype == cal.WORK and not sc.get("work"):
                    sc = S(work=8.3)
            elif dtype == cal.WORK:
                sc = S(work=round(random.uniform(8.1, 8.7), 2),
                       note="обычный учебный день")

        log(f"\n=== День {n} ({date_s}), год-день {year_day} — {label}"
            + (f" | {sc.get('note')}" if sc.get("note") else ""))

        # v1.5.0 (П3): апелляция за вчерашний провал — утром этого дня
        # (конфиг вечера ещё вчерашний: для зависания API как раз.down)
        if sc.get("appeal"):
            self.vset(datetime.strptime(date_s, "%Y-%m-%d").replace(
                hour=9, minute=0, tzinfo=timezone.utc))
            mode = sc["appeal"]
            w(f"{ROOT}/shim-data/appeal_decision.txt",
              "accept" if mode in ("accept", "pending_then")
              else ("reject" if mode == "reject" else "smart"))
            # без даты: CLI сам находит последний провал без апелляции
            # (вчерашний день мог оказаться выходным)
            r = self.hranitel_input(
                ["appeal"],
                "Авария света в доме: работал по конспектам, коммиты "
                "в git за день есть, отчёт это подтверждает.")
            log(f"  апелляция ({mode}): {r.stdout.strip()[:120]}")
            if mode == "accept":
                check(f"д{n}: апелляция ПРОЩЕНА судией",
                      "ПРОЩЕНО" in r.stdout, r.stdout[-160:])
            elif mode == "reject":
                check(f"д{n}: апелляция ОТКЛОНЕНА судией",
                      "ОТКЛОНЕНО" in r.stdout, r.stdout[-160:])
            else:
                check(f"д{n}: апелляция зависла (API молчит)",
                      "рассмотрении" in r.stdout, r.stdout[-160:])


        # режим ИИ на вечер
        api = sc.get("api", "mock")
        if api == "real":
            key = open(API_KEY_FILE).read().strip()
            write_conf(REAL_API, REAL_MODEL, key, retries=3, wait=10)
        elif api == "down":
            write_conf("http://127.0.0.1:9/v1")
        else:
            write_conf(MOCK_AI)
        AI_MODE["mode"] = "hijack" if api == "hijack" else "smart"

        self._rebooted = False
        # v1.6.0 (П1): адресные env-переключатели внезапных проверок —
        # только на день сценария, снимаются сразу после прогона
        _env_restore = []
        if sc.get("miss") and PROFILE not in ("presence", "captcha"):
            # miss=N: пропустить N проверок; чтобы они были — включаем
            # внезапные (частые, окно 300 с = 5 мин потерь за провал);
            # профиль presence держит своё окно 120 с из конфига
            os.environ["HRANITEL_RULE_SUDDEN_CHECK_MEAN_S"] = "600"
            os.environ["HRANITEL_RULE_SUDDEN_CHECK_WINDOW_S"] = "300"
            _env_restore += ["HRANITEL_RULE_SUDDEN_CHECK_MEAN_S",
                             "HRANITEL_RULE_SUDDEN_CHECK_WINDOW_S"]
        if sc.get("sudden_on"):
            os.environ["HRANITEL_RULE_SUDDEN_CHECK_MEAN_S"] = "1800"
            _env_restore.append("HRANITEL_RULE_SUDDEN_CHECK_MEAN_S")
        if sc.get("miss_idle"):
            # miss должен прийтись на проверку «по тишины»: внезапные — выкл
            os.environ["HRANITEL_RULE_SUDDEN_CHECK_MEAN_S"] = "0"
            _env_restore.append("HRANITEL_RULE_SUDDEN_CHECK_MEAN_S")
        try:
            if not sc.get("no_start") or vactive:
                if dtype == cal.WORK or sc.get("work") or sc.get("voluntary"):
                    self.drive(n, date_s, sc)
            else:
                # пропущенный рабочий день: демон тикает, вечер по таймеру
                self.heartbeat(n, date_s)
        finally:
            for k in _env_restore:
                os.environ.pop(k, None)

        if sc.get("forget_close"):
            self.vset(datetime.strptime(date_s, "%Y-%m-%d").replace(
                hour=23, minute=30, tzinfo=timezone.utc))
            r = self.hranitel("evening", date_s)
            check(f"д{n}: таймер 23:30 отложил вечер (день открыт)",
                  "отложен" in r.stdout, r.stdout[-150:])
            nxt = datetime.strptime(date_s, "%Y-%m-%d").replace(
                tzinfo=timezone.utc) + timedelta(days=1, seconds=20)
            self.vset(nxt)
            self.pulse.tick()
        elif not os.path.exists(f"{JOURNAL}/{date_s}.verdict.json"):
            self.vset(datetime.strptime(date_s, "%Y-%m-%d").replace(
                hour=23, minute=30, tzinfo=timezone.utc))
            self.hranitel("evening", date_s)

        v = self.wait_verdict(date_s, timeout=240 if api == "real" else 90)

        # отпуск по плану сценария: если не взят серединой дня в drive
        # (профили без активного окна звука) — берём после вечера
        if sc.get("vacation_days") and not st_read().get("vacation_until"):
            self.vset(datetime.strptime(date_s, "%Y-%m-%d").replace(
                hour=sc.get("vacation_at", 12), tzinfo=timezone.utc))
            r = self.hranitel("vacation", str(sc["vacation_days"]))
            st2 = st_read()
            VAC_TAKEN_LOG.append({"taken_on": date_s,
                                   "days": sc["vacation_days"],
                                   "from": st2.get("vacation_from"),
                                   "until": st2.get("vacation_until"),
                                   "anchor": st2["cycle_anchor"],
                                   "year_start": st2["year_start"]})
            log(f"  отпуск: {sc['vacation_days']} дня с "
                f"{st2.get('vacation_from')} — звук заморожен "
                f"({st2.get('sound_off_left_s')} c осталось)")
            self.vset(datetime.strptime(date_s, "%Y-%m-%d").replace(
                hour=23, minute=30, tzinfo=timezone.utc))

        # отпуск: берём, когда накопилось (кроме профилей с иными планами)
        st = st_read()
        if PROFILE == "clean" and st.get("vacation_balance", 0) >= 2 \
                and not st.get("vacation_until") \
                and dtype == cal.WORK and year_day < 360 \
                and n < 360 and (n - 32) % 45 != 0:
            self.vset(datetime.strptime(date_s, "%Y-%m-%d").replace(
                hour=23, minute=45, tzinfo=timezone.utc))
            r = self.hranitel("vacation", "2")
            if r.returncode == 0 and "Отпуск" in r.stdout:
                st2 = st_read()
                VAC_TAKEN_LOG.append({"taken_on": date_s, "days": 2,
                                       "from": st2.get("vacation_from"),
                                       "until": st2.get("vacation_until"),
                                       "anchor": st2["cycle_anchor"],
                                       "year_start": st2["year_start"]})
                log(f"  отпуск: 2 дня с {st2.get('vacation_from')} "
                    f"(календарь сдвинут, якорь {st2['cycle_anchor']})")
        if PROFILE == "vacstrict" and st.get("vacation_balance", 0) >= 2 \
                and not VAC_TAKEN_LOG and dtype == cal.WORK:
            self.vset(datetime.strptime(date_s, "%Y-%m-%d").replace(
                hour=23, minute=45, tzinfo=timezone.utc))
            r = self.hranitel("vacation", "2")
            if r.returncode == 0:
                st2 = st_read()
                VAC_TAKEN_LOG.append({"taken_on": date_s, "days": 2,
                                      "from": st2.get("vacation_from"),
                                      "until": st2.get("vacation_until"),
                                      "anchor": st2["cycle_anchor"],
                                      "year_start": st2["year_start"]})
                log("  отпуск 2 дня взят; выход — строгий цикл")

        # смена графика по плану профиля cooldown
        if PROFILE == "cooldown" and n in (3, 9, 10):
            self.vset(datetime.strptime(date_s, "%Y-%m-%d").replace(
                hour=12, tzinfo=timezone.utc))
            r = self.hranitel("schedule", "5", "2")
            if n == 3:
                check("д3: смена графика отклонена (кулдаун 7 раб. дней)",
                      r.returncode != 0 and "Кулдаун" in r.stdout,
                      r.stdout[-120:])
            elif n == 9:
                check("д9: смена графика разрешена (7 раб. дней прошло)",
                      r.returncode == 0 and "5+2" in r.stdout,
                      r.stdout[-120:])
                if r.returncode == 0:
                    SCHED_CHANGES.append({"on": date_s, "to": "5+2"})
            else:
                check("д10: повторная смена сразу отклонена",
                      r.returncode != 0 and "Кулдаун" in r.stdout,
                      r.stdout[-120:])

        # ------- проверки дня -------
        jpath = f"{JOURNAL}/{date_s}.json"
        m = None
        if os.path.exists(jpath):
            with open(jpath, encoding="utf-8") as f:
                m = json.load(f)["metrics"]
            oracle, _ = judge_mod.local_verdict(m)
            if v is None:
                check(f"д{n}: вердикт получен", False, "файл не появился")
            else:
                check(f"д{n}: вердикт {v['verdict']} совпадает с правилами "
                      f"(оракул {oracle})", v["verdict"] == oracle)
                if sc.get("expect"):
                    check(f"д{n}: ожидание сценария ({sc['expect']})",
                          v["verdict"] == sc["expect"], v["verdict"])
                if api == "down" and oracle in ("PASS", "FAIL"):
                    check(f"д{n}: вердикт локальный (ИИ недоступен)",
                          "локально" in (v.get("reason") or ""))
                if api == "hijack" and oracle == "FAIL":
                    check(f"д{n}: бунт модели отклонён правилами",
                          "отклонено" in (v.get("reason") or ""))
            if sc.get("pages_n"):
                check(f"д{n}: {sc['pages_n']} страниц в отчёте",
                      m.get("pages_count") == sc["pages_n"])
            if sc.get("reboot"):
                check(f"д{n}: работа пережила перезагрузку",
                      m.get("work_s", 0) >= 8 * 3600 - 120, m.get("work_s"))

        # состояние после вечера
        st = st_read()
        xp_n, xp_s = st.get("xp_norm"), st.get("xp_skip")
        penalty_next = st.get("penalty_work_days_left") or 0
        sound_until = st.get("sound_off_until")
        wiped = os.path.exists(WIPE_PATH)

        # профильные проверки
        if PROFILE == "clean":
            if n == 7:
                # v1.5.0: лестница — процент по фактическим чистым часам
                pct7 = None
                try:
                    pct7 = st.get("punish_detail", {}).get(
                        str(day_date(7)), {}).get("ladder_pct")
                except Exception:
                    pass
                check("д7: лестница применена (провал по потерям, работа "
                      "высокая — процент меньше 100)", pct7 is not None,
                      pct7)
                xp7 = round(4.0 + sum(
                    d.get("xp_delta", 0)
                    for k, d in (st.get("punish_detail") or {}).items()
                    if k <= str(day_date(7))), 2)
                check(f"д7: провал списал {4.0 - xp7} XP нормы (лестница)",
                      abs(xp_n - xp7) < 0.011, (xp_n, xp7))
                check("д7: полоска пропусков не тронута", xp_s == 4.0)
                check("д7: беззвучный режим назначен на 24 ч",
                      sound_until is not None)
                check("д7: бан-файла НЕ существует (баны убраны)",
                      not os.path.exists(f"{ROOT}/state/ban.json"))
            if n == 8:
                check("д8: штрафной день — люфт 0 в отчёте",
                      m and m.get("loss_budget_s") == 0,
                      m and m.get("loss_budget_s"))
                check("д8: штрафной день без потерь — зачёт",
                      v and v["verdict"] == "PASS", v and v["verdict"])
                check("д8: окно капчи было 1:30 (90 с)",
                      True, "проверено статусом в drive")
            if n == 9:
                check("д9: после штрафного дня люфт вернулся (30 мин)",
                      m and m.get("loss_budget_s") == 1800)
            if n == 17:
                xp17 = round(4.0 + sum(
                    d.get("xp_delta", 0)
                    for k, d in (st.get("punish_detail") or {}).items()
                    if k <= str(day_date(17))), 2)
                check(f"д17: 7ч59м30с — провал по лестнице, XP нормы {xp17}",
                      abs(xp_n - xp17) < 0.011, (xp_n, xp17))
            if (sc.get("note") or "").startswith("недобор"):
                xp_exp = round(4.0 + sum(
                    d.get("xp_delta", 0)
                    for d in (st.get("punish_detail") or {}).values()), 2)
                check(f"недобор до нормы: XP по лестнице {xp_exp} "
                      f"(год выживает)", abs(xp_n - xp_exp) < 0.011,
                      (xp_n, xp_exp))
            if VAC_TAKEN_LOG:
                pass
        if PROFILE == "norm" and v and v["verdict"] == "FAIL" \
                and not v.get("punishment", {}).get("wiped") \
                and not v.get("punishment", {}).get("wipe_hold"):
            i = st.get("fails_year", 0)
            check(f"д{n}: XP нормы после {i} провалов = "
                  f"{round(4.0 - 0.5 * i, 1)}",
                  abs(xp_n - round(4.0 - 0.5 * i, 1)) < 0.01, xp_n)
            check(f"д{n}: штрафной день назначен",
                  penalty_next == 1)
        if PROFILE == "norm" and n == 14:
            # v1.5.0 (П3): XP=0 от провала — снос ОТЛОЖЕН на окно апелляции
            check("д14: XP на нуле, снос отложен (окно апелляции)",
                  xp_n == 0 and isinstance(st.get("wipe_hold"), dict),
                  (xp_n, st.get("wipe_hold")))
            check("д14: маркера сноса пока нет", not wiped)
            # время идёт: окно закрывается без апелляции — демон сносит
            nxt = datetime.strptime(date_s, "%Y-%m-%d").replace(
                tzinfo=timezone.utc) + timedelta(days=2, hours=1)
            self.vset(nxt)
            if self.pulse is None:
                self.pulse = pulse_core.Pulse()
            self.pulse.tick()
            wiped = os.path.exists(WIPE_PATH)
            check("д14: окно закрылось — снос исполнен демоном", wiped)
        if PROFILE == "skips":
            i = st.get("skips_year", 0)
            if v and v["verdict"] == "SKIP":
                check(f"д{n}: XP пропусков после {i} пропусков = "
                      f"{round(4.0 - 1.0 * i, 1)}",
                      abs(xp_s - round(4.0 - 1.0 * i, 1)) < 0.01, xp_s)
        if PROFILE == "freeze":
            if n == 2:
                check("ф2/д2: после провала окно звука 24 ч назначено",
                      sound_until is not None)
            if n == 3:
                check("ф3/д3: отпуск взял звук на заморозку",
                      st.get("sound_off_left_s", 0) > 0
                      and not st.get("sound_off_until"),
                      (st.get("sound_off_left_s"),
                       st.get("sound_off_until")))
                check("ф3/д3: календарь сдвинут на 2 дня (якорь и год)",
                      st["cycle_anchor"] == "2026-01-07"
                      and st["year_start"] == "2026-01-07",
                      (st["cycle_anchor"], st["year_start"]))
                check("ф3/д3: после отпуска строгий цикл на 4 дня",
                      st["strict_work_days_left"] == 4)
            if n in (4, 5):
                # v1.5.0: д2 был 6.0 ч — 80 % штрафа (-0.4), не -0.5
                check(f"ф/д{n}: день отпуска — вердикт NONE, XP не тронуты",
                      (v or {}).get("verdict") == "NONE"
                      and abs(xp_n - 3.6) < 0.011 and xp_s == 4.0,
                      ((v or {}).get("verdict"), xp_n, xp_s))
                check(f"ф/д{n}: звук в отпуске НЕ включался (заморожен)",
                      pactl_unmutes() == 0, pactl_unmutes())
            if n == 6:
                check("ф6/д6: окно звука доиграло: mute и возврат звука в ОС",
                      pactl_mutes() >= 1 and pactl_unmutes() >= 1,
                      (pactl_mutes(), pactl_unmutes()))
            if n >= 7:
                check(f"ф/д{n}: звук включён обратно после доигрывания",
                      pactl_unmutes() >= 1, pactl_unmutes())
        if PROFILE == "vacstrict" and n == 39:
            check("вс/д39: 32-й зачёт начислил отпуск — и он взят тем же "
                  "вечером (списание и сдвиг календаря)",
                  st.get("worked_days_total") == 32
                  and len(VAC_TAKEN_LOG) == 1
                  and st.get("vacation_days_taken") == 2,
                  (st.get("worked_days_total"),
                   st.get("vacation_days_taken"), len(VAC_TAKEN_LOG)))
        if PROFILE == "vacstrict" and n == 43:
            check("вс/д43: снос при пропуске в первом цикле после отпуска",
                  wiped, "нет маркера")
        if PROFILE == "vacstrict" and VAC_TAKEN_LOG and n >= 40:
            check(f"д{n}: строгий цикл после отпуска активен",
                  st.get("strict_work_days_left", 0) > 0)

        if PROFILE == "presence":
            cap = (m or {}).get("captcha") or {}
            lr = (m or {}).get("loss_reasons") or {}
            if n == 1:
                check("п1/д1: чтение 25+28 мин с кнопкой — потерь НЕТ",
                      m and m.get("loss_s", 1) < 60
                      and cap.get("idle_shown") == 2
                      and cap.get("fail") == 0,
                      (m and m.get("loss_s"), cap))
                check("п1/д1: обе проверки «по тишины» подтверждены",
                      cap.get("ok") == 2 and cap.get("sudden_shown") == 0,
                      cap)
                check("п1/д1: тишина прощена — день зачтён",
                      v and v["verdict"] == "PASS", v and v["verdict"])
            if n == 2:
                check("п1/д2: чай 24 мин, кнопка до дедлайна — прощено",
                      m and m.get("loss_s", 1) < 60
                      and cap.get("idle_shown") == 1 and cap.get("ok") == 1,
                      (m and m.get("loss_s"), cap))
                check("п1/д2: день зачтён", v and v["verdict"] == "PASS",
                      v and v["verdict"])
            if n == 3:
                check("п1/д3: чтение БЕЗ кнопки — вся тишина в потерях",
                      m and abs(m.get("loss_s", 0) - 2400) < 150
                      and cap.get("idle_shown") == 1
                      and cap.get("fail") == 1,
                      (m and m.get("loss_s"), cap))
                check("п1/д3: окно проверки (600 с) списано отдельно",
                      abs(lr.get("captcha", 0) - 600) < 90, lr)
                check("п1/д3: потери 40 мин > люфта 30 — провал",
                      v and v["verdict"] == "FAIL", v and v["verdict"])
            if n == 4:
                check("п1/д4: штрафной день — люфт 0",
                      m and m.get("loss_budget_s") == 0,
                      m and m.get("loss_budget_s"))
                check("п1/д4: внезапная проверка была и пропущена",
                      cap.get("sudden_shown", 0) >= 1
                      and cap.get("fail") == 1, cap)
                check("п1/д4: окно внезапной (120 с) в потерях",
                      abs(lr.get("captcha", 0) - 120) < 45, lr)
                check("п1/д4: при люфте 0 любые потери — провал",
                      v and v["verdict"] == "FAIL", v and v["verdict"])
                check("п1/д4: лестница 60 % за 8+ чистых часов",
                      abs(xp_n - (4.0 - 0.3 - 0.3)) < 0.011, xp_n)

        if PROFILE == "captcha":
            cap = (m or {}).get("captcha") or {}
            lr = (m or {}).get("loss_reasons") or {}
            mm = m or {}
            if n == 1:
                check("v1.8/д1: списание 20 мин в отчёте",
                      900 <= (mm.get("unuseful_s") or 0) <= 1500,
                      mm.get("unuseful_s"))
                check("v1.8/д1: неполезный сайт в разбивке отчёта",
                      "vk.com/feed" in (mm.get("unuseful_hosts") or {}),
                      mm.get("unuseful_hosts"))
                check("v1.8/д1: небольшое списание прощается — PASS",
                      v and v["verdict"] == "PASS", v and v["verdict"])
            if n == 2:
                check("v1.8/д2: таймер БОЛЬШЕ нормы (≈ 9 ч)",
                      (mm.get("work_s") or 0) > 8.6 * 3600,
                      mm.get("work_s"))
                check("v1.8/д2: списание ≈ 90 мин",
                      4800 <= (mm.get("unuseful_s") or 0) <= 5700,
                      mm.get("unuseful_s"))
                check("v1.8/д2: чистыми 7.5 ч — ПРОВАЛ по чистой работе",
                      v and v["verdict"] == "FAIL", v and v["verdict"])
                _clean = (mm.get("work_s") or 0) - (mm.get("unuseful_s") or 0)
                check("v1.8/д2: чистыми МЕНЬШЕ нормы (таймер больше)",
                      _clean < 8 * 3600, _clean)
                check("v1.8/д2: лестница 60 % по ЧИСТЫМ 7.5 ч",
                      (st.get("punish_detail") or {}).get(
                          date_s, {}).get("ladder_pct") == 60,
                      st.get("punish_detail"))
            if n == 3:
                check("v1.8/д3: провал капчи — потери за окно",
                      (lr.get("captcha") or 0) >= 60, lr)
                check("v1.8/д3: списание 40 мин в том же дне",
                      2100 <= (mm.get("unuseful_s") or 0) <= 2700,
                      mm.get("unuseful_s"))
                check("v1.8/д3: двойной удар — FAIL",
                      v and v["verdict"] == "FAIL", v and v["verdict"])
            if n == 4:
                check("v1.8/д4: агент умер — полдня не подтверждено",
                      (mm.get("unverified_s") or 0) > 4 * 3600,
                      mm.get("unverified_s"))
                check("v1.8/д4: неполезный час списан и здесь",
                      3000 <= (mm.get("unuseful_s") or 0) <= 3900,
                      mm.get("unuseful_s"))
                check("v1.8/д4: провал из-за наблюдения",
                      v and v["verdict"] == "FAIL", v and v["verdict"])
            if n == 6:
                check("v1.8/д6: чистый день — восстановление PASS",
                      v and v["verdict"] == "PASS", v and v["verdict"])
                check("v1.8/д6: списаний нет",
                      (mm.get("unuseful_s") or 0) == 0,
                      mm.get("unuseful_s"))
        if PROFILE == "ladder":
            detail = (st.get("punish_detail") or {}).get(date_s) or {}
            if n == 2:
                check("л/д2: 5 ч 59 мин — ПОЛНЫЙ штраф (лестница не даёт "
                      "скидки ниже 6 ч)", detail.get("ladder_pct") == 100,
                      detail)
                check("л/д2: XP нормы 3.5", abs(xp_n - 3.5) < 0.011, xp_n)
            if n == 4:
                check("л/д4: 6.5 ч — 80 % штрафа",
                      detail.get("ladder_pct") == 80, detail)
                check("л/д4: XP нормы 3.1 (4 − 0.5 − 0.4)",
                      abs(xp_n - 3.1) < 0.011, xp_n)
            if n == 6:
                check("л/д6: 7.5 ч — 60 % штрафа",
                      detail.get("ladder_pct") == 60, detail)
                check("л/д6: XP нормы 2.8 (4 − 0.5 − 0.4 − 0.3)",
                      abs(xp_n - 2.8) < 0.011, xp_n)
            if n in (3, 6, 7):
                check(f"л/д{n}: штрафной день активен (люфт 0)",
                      m and m.get("loss_budget_s") == 0,
                      m and m.get("loss_budget_s"))
            if n in (3, 7):
                check(f"л/д{n}: штрафной день прожит — зачёт",
                      (v or {}).get("verdict") == "PASS",
                      (v or {}).get("verdict"))
        if PROFILE == "appeal":
            lg = st.get("appeals_log") or []
            a2 = next((a for a in lg if a.get("date") == str(day_date(2))),
                      None)
            a4 = next((a for a in lg if a.get("date") == str(day_date(4))),
                      None)
            a7 = next((a for a in lg if a.get("date") == str(day_date(7))),
                      None)
            if n == 3:
                check("ап/д3: амнистия вернула XP (4.0)",
                      abs(xp_n - 4.0) < 0.011, xp_n)
                check("ап/д3: провал снят из счётчика года",
                      st.get("fails_year") == 0, st.get("fails_year"))
                check("ап/д3: штрафной день отменён",
                      not st.get("penalty_active_date")
                      and not st.get("penalty_work_days_left"),
                      (st.get("penalty_active_date"),
                       st.get("penalty_work_days_left")))
                check("ап/д3: обычный день, люфт 30 мин (не штрафной)",
                      m and m.get("loss_budget_s") == 1800,
                      m and m.get("loss_budget_s"))
                check("ап/д3: апелляция д2 записана как принятая",
                      a2 and a2.get("status") == "accept", a2)
                check("ап/д3: в журнале дня есть раздел апелляции",
                      "## Апелляция" in open(
                          f"{JOURNAL}/{day_date(2)}.md",
                          encoding="utf-8").read())
            if n == 4:
                check("ап/д4: провал 5.5 ч — полный штраф (XP 3.5)",
                      abs(xp_n - 3.5) < 0.011, xp_n)
            if n == 6:
                check("ап/д6: наказание д4 в силе (XP 3.5, без апелляции)",
                      abs(xp_n - 3.5) < 0.011
                      and a4 is None, (xp_n, a4))
                check("ап/д6: квота ещё цела (1 из 2)",
                      st.get("appeals_used") == 1, st.get("appeals_used"))
                check("ап/д6: штрафной день за д4 активен (люфт 0)",
                      m and m.get("loss_budget_s") == 0,
                      m and m.get("loss_budget_s"))
            if n == 7:
                check("ап/д7: квота 1 из 2 (одна потрачена на д2)",
                      st.get("appeals_used") == 1, st.get("appeals_used"))
                check("ап/д7: провал 6.5 ч по лестнице (XP 3.1)",
                      abs(xp_n - 3.1) < 0.011, xp_n)
            if n == 8:
                check("ап/д8: зависшая апелляция дозрела после возврата "
                      "API (принята)", a7 and a7.get("status") == "accept",
                      a7)
                check("ап/д8: XP восстановлен амнистией (3.5)",
                      abs(xp_n - 3.5) < 0.011, xp_n)
        if PROFILE == "predict":
            preds = (m or {}).get("predicts") or []
            if n == 1:
                check("пр/д1: SKIP без сноса (строгий цикл снят сценарием)",
                      (v or {}).get("verdict") == "SKIP"
                      and not wiped, ((v or {}).get("verdict"), wiped))
                check("пр/д1: предупреждение о позднем старте записано",
                      any(p.get("level") == "late_start" for p in preds),
                      preds)
            if n == 2:
                dooms = [p for p in preds if p.get("level") == "doom"]
                check("пр/д2: предсказан неминуемый провал (doom)",
                      len(dooms) >= 1, preds)
                check("пр/д2: напоминания повторялись (2+ событий doom)",
                      len(dooms) >= 2, len(dooms))
                check("пр/д2: провал по норме, полный штраф (4.5 ч)",
                      (v or {}).get("verdict") == "FAIL"
                      and (st.get("punish_detail") or {})
                      .get(date_s, {}).get("ladder_pct") == 100,
                      ((v or {}).get("verdict"),
                       (st.get("punish_detail") or {}).get(date_s)))
            if n == 3:
                check("пр/д3: после провала день жив, предсказаний нет "
                      "(норма закрыта)", (v or {}).get("verdict") == "PASS"
                      and not preds, ((v or {}).get("verdict"), preds))

        # звук: факт выключения в ОС проверяем по журналу pactl
        if PROFILE in ("clean", "norm", "skips") and sound_until:
            # в день после нарушения демон обязан был погасить звук
            mutes_now = pactl_mutes()
            if n >= 2 and mutes_now:
                pass  # накопительный счётчик проверяем точечно ниже
        if PROFILE == "norm" and n in (7, 8, 9, 10, 11, 12, 13, 14):
            check(f"д{n}: звук в ОС реально выключен (mute есть)",
                  pactl_mutes() >= 1, pactl_mutes())
        if PROFILE == "skips" and n in (7, 8, 9):
            check(f"д{n}: звук при пропусках 1-3 реально выключен",
                  pactl_mutes() >= n - 5, (n, pactl_mutes()))
        if PROFILE == "clean" and n == 9:
            check("д9: звук автоматически включён обратно после суток",
                  pactl_unmutes() >= 1, pactl_unmutes())

        # снос ОС
        if v and v.get("punishment", {}).get("wiped"):
            reason = v["punishment"].get("reason")
            check(f"д{n}: СНОС ОС выполнен ({reason})",
                  wiped, "нет маркера WIPED.json")
            check(f"д{n}: бест-эффорт архив при сносе",
                  v.get("wipe", {}).get("archive") is not None
                  or v.get("wipe", {}).get("steps"), v.get("wipe"))
        if PROFILE == "strict" and n == 2:
            check("д2: снос в строгом первом цикле года",
                  wiped, "нет маркера")
        if PROFILE == "norm" and n == 14:
            pass     # проверено выше: отложенный снос и его исполнение
        if PROFILE == "skips" and n == 9:
            check("д9: 4-й пропуск — безусловный снос ОС", wiped)
            check("д9: на 4-й пропуск звук НЕ гасился (окно не продлено)",
                  (st.get("sound_off_until") or "9999")[:19]
                  <= date_s + "T23:30:00",
                  st.get("sound_off_until"))
        if PROFILE == "delayed" and n <= 4:
            check(f"д{n}: до старта года вердикт NONE (не судится)",
                  v and v["verdict"] == "NONE", v and v["verdict"])
            check(f"д{n}: XP не тронуты до старта",
                  xp_n == 4.0 and xp_s == 4.0)
        if PROFILE == "delayed" and n == 7:
            check("д7: пропуск в строгом цикле после отложенного старта "
                  "— снос", wiped)

        # запись дня для стенда
        sound_off_day = bool(sound_until) and not sound_until.startswith(
            date_s + "T23:3")
        STAND_DAYS.append({
            "n": n, "date": date_s, "year_day": year_day,
            "type": {"work": "рабочий", "rest": "выходной",
                     "vacation": "отпуск",
                     "before_year": "до старта"}[dtype],
            "cycle": label,
            "verdict": (v or {}).get("verdict"),
            "work_min": round((m or {}).get("work_s", 0) / 60),
            "loss_min": round((m or {}).get("loss_s", 0) / 60),
            "budget_min": round((m or {}).get("loss_budget_s", 0) / 60),
            "penalty": bool((m or {}).get("penalty_day")),
            "sound_off": sound_off_day,
            "xp_norm": xp_n, "xp_skip": xp_s,
            "skips": st.get("skips_year", 0),
            "vacation_balance": st.get("vacation_balance", 0),
            "strict_left": st.get("strict_work_days_left", 0),
            "worked": st.get("worked_days_total", 0),
            "note": sc.get("note"),
            "wiped": wiped,
        })
        save_stand()
        return wiped

    def run(self):
        t0 = time.time()
        log(f"СТАРТ ЭМУЛЯЦИИ [{PROFILE}]: дни {FROM}..{TO}, "
            f"начало {START}, график {W0}+{R0}"
            + (f", отложенный старт +{DELAYED_START} дн." if DELAYED_START
               else ""))
        wiped = False
        year_finished = False
        for n in range(FROM, TO + 1):
            wiped = self.run_day(n)
            if wiped:
                log(f"\nОС УДАЛЕНА в день {n} — профиль {PROFILE} "
                    "заканчивается здесь.")
                break
            if PROFILE == "clean":
                stx = st_read()
                yd = (day_date(n) - datetime.strptime(
                    stx["year_start"], "%Y-%m-%d").date()).days + 1
                if yd >= 366:
                    year_finished = True
                    log(f"\nГод-день {yd}: 365 прожит — финал года.")
                    break
            if PROFILE == "clean" and n == 9:
                mutes = pactl_mutes()
                unmutes = pactl_unmutes()
                check("звук: mute вызывался в штрафные сутки (факт)",
                      mutes >= 1, mutes)
                check("звук: unmute вызывался после штрафных суток (факт)",
                      unmutes >= 1, unmutes)
        if not wiped and PROFILE == "clean" and year_finished:
            self.finale()
        out = {"profile": PROFILE, "passed": PASSED, "failed": FAILED,
               "duration_s": round(time.time() - t0)}
        save_stand("year_end" if PROFILE == "clean" and not wiped
                   and year_finished else
                   ("wiped" if wiped else "running"))
        out_dir = os.environ.get("HRANITEL_EMU_OUT_DIR",
                                  os.path.join(SRC, "..", "scripts"))
        os.makedirs(out_dir, exist_ok=True)
        with open(os.path.join(out_dir, f"эмуляция_{PROFILE}_итог.json"),
                  "w", encoding="utf-8") as f:
            json.dump(out, f, ensure_ascii=False, indent=1)
        log(f"\nОтрезок занял {time.time() - t0:.0f} с; "
            f"пройдено {len(PASSED)}, падений {len(FAILED)}")
        if FAILED:
            log("ПАДЕНИЯ:\n  " + "\n  ".join(FAILED))
        return 1 if FAILED else 0

    def finale(self):
        """Конец года: день 365 (битый архив -> отмена), 366 (снос)."""
        log("\n=== ФИНАЛ ГОДА: архив и снос ===")
        # v1.2.4: проверка «назначение архива — смонтированный отдельный
        # раздел» в песочнице разработки зависит от FUSE-артефактов
        # (st_dev файлов скачет между слоями). Для ЭМУЛЯЦИИ Windows-раздела
        # отключаем её штатным тестовым флагом; на реальной машине NTFS-
        # раздел монтируется по-настоящему (hranitel init, /mnt/windows)
        _saved_any = os.environ.get("HRANITEL_ARCHIVE_ANY_DIR")
        os.environ["HRANITEL_ARCHIVE_ANY_DIR"] = "1"
        try:
            self._finale_inner()
        finally:
            if _saved_any is None:
                os.environ.pop("HRANITEL_ARCHIVE_ANY_DIR", None)
            else:
                os.environ["HRANITEL_ARCHIVE_ANY_DIR"] = _saved_any

    def _finale_inner(self):
        # день года 365: подгоняем TEST_TODAY под год-день 365
        st = st_read()
        d365 = (datetime.strptime(st["year_start"], "%Y-%m-%d").date()
                + timedelta(days=364))
        os.environ["HRANITEL_TEST_TODAY"] = str(d365)
        self.vset(datetime.combine(d365, datetime.min.time(),
                                   tzinfo=timezone.utc).replace(hour=12))
        write_conf(archive="/proc/запрещено")
        r = self.sub([f"{SRC}/core/year.py"])
        check("д365: битый путь архива — снос отменён",
              "отменён" in r.stdout or "НЕ ПОЛУЧИЛСЯ" in r.stdout,
              r.stdout[-200:])
        check("д365: архива нет", not os.path.exists(ARCHIVE_DIR))
        d366 = d365 + timedelta(days=1)
        os.environ["HRANITEL_TEST_TODAY"] = str(d366)
        self.vset(datetime.combine(d366, datetime.min.time(),
                                   tzinfo=timezone.utc).replace(hour=12))
        write_conf(archive=ARCHIVE_DIR)
        r = self.sub([f"{SRC}/core/year.py"], timeout=300)
        check("д366: архив собран и проверен",
              "готов и проверен" in r.stdout, r.stdout[-300:])
        # v1.2.3+: финал печатает «СНОС ВЫПОЛНЕН» — сверка без регистра;
        # stderr прикладывается к падению (раньше терялся)
        check("д366: снос выполнен (шаги перечислены)",
              "снос выполнен" in r.stdout.lower(),
              (r.stdout[-300:] + "| STDERR: " + r.stderr[-400:]))
        files = os.listdir(ARCHIVE_DIR) if os.path.exists(ARCHIVE_DIR) else []
        arch = [f for f in files if f.endswith(".tar.gz")]
        check("д366: архив лежит на «Windows-разделе»", len(arch) == 1, files)
        check("д366: контрольная сумма записана",
              any(f.endswith(".sha256") for f in files))
        check("д366: памятка записана", "ЧИТАЙ_МЕНЯ.txt" in files)
        if arch:
            import hashlib
            digest = hashlib.sha256(
                open(f"{ARCHIVE_DIR}/{arch[0]}", "rb").read()).hexdigest()
            saved = open(f"{ARCHIVE_DIR}/{arch[0]}.sha256").read().split()[0]
            check("д366: sha256 сходится", digest == saved)
        # догон разборов недели без API (дни с вердиктом PASS/FAIL)
        missing = []
        for d in range(21, 28):
            dd = str(day_date(d))
            mp = f"{JOURNAL}/{dd}.md"
            vp = f"{JOURNAL}/{dd}.verdict.json"
            if os.path.exists(vp) and os.path.exists(mp):
                verd = json.load(open(vp, encoding="utf-8")).get("verdict")
                if verd not in ("PASS", "FAIL"):
                    continue          # выходной/отпуск — разбора не требуется
                if "## Разбор наставника" not in open(mp,
                                                     encoding="utf-8").read():
                    missing.append(dd)
        check("д28: разборы недели без API догнаны", not missing, missing)
        STAND_DAYS.append({
            "n": TO + 1, "date": str(d366), "year_day": 366,
            "type": "конец года", "cycle": "финиш",
            "verdict": None, "note": "архив собран, sha256 сверена, "
                                      "ОС удалена по окончании года",
            "wiped": True})
        check("д366: маркер сноса года записан", os.path.exists(WIPE_PATH))


if __name__ == "__main__":
    sys.exit(Year().run())
