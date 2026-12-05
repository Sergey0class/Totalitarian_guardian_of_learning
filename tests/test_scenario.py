#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Полный тестовый сценарий Хранителя v1.2 (без root, на временных каталогах).

Проверяет:
  1. Календарь W+R, отпуск, отложенный старт, строгий режим.
  2. Логику дня: работа, перерывы, AFK-потеря, капча, закрытие.
  3. Демон Пульса: команды, выходной, бюджет (потолок 60), статус XP.
  4. Отчёт дня на фикстурах (фальшивый ActivityWatch, история, git).
  5. Судью: мок-API (FAIL -> XP/звук/штрафной день), SKIP-день,
     локальный вердикт при недоступном API, повторный вечер.
  6. Год: архив, снос ОС как наказание (маркер WIPED.json).

Запуск:  python3 tests/test_scenario.py
"""
import http.server
import json
import os
import shutil
import socketserver
import sqlite3
import subprocess
import sys
import tempfile
import threading
from datetime import datetime, timedelta, timezone

TMP = tempfile.mkdtemp(prefix="hranitel-test-")
os.environ.update({
    "HRANITEL_STATE_DIR": os.path.join(TMP, "state"),
    "HRANITEL_JOURNAL_DIR": os.path.join(TMP, "journal"),
    "HRANITEL_PAGES_DB": os.path.join(TMP, "pages.db"),
    "HRANITEL_CONF": os.path.join(TMP, "hranitel.conf"),
    "HRANITEL_WIPE_DRY": "1",
    "HRANITEL_DRY_RUN": "1",
    "HOME": os.path.join(TMP, "home"),
    # v1.2.2: архив в тесте пишется в обычную папку TMP — реальная
    # проверка монтирования раздела обходится тестовым флагом
    "HRANITEL_ARCHIVE_ANY_DIR": "1",
})
os.makedirs(os.environ["HOME"], exist_ok=True)
# v1.2.1: пути — от этого дома независимо от user= в тестовом конфиге
os.environ["HRANITEL_HOME"] = os.environ["HOME"]

CORE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "core")
CORE = os.path.abspath(CORE)
sys.path.insert(0, CORE)

TODAY = datetime.now(timezone.utc).strftime("%Y-%m-%d")
PASSED, FAILED = [], []


def check(name, cond, extra=""):
    if cond:
        PASSED.append(name)
        print(f"  ОК    {name}")
    else:
        FAILED.append(name)
        print(f"  ПАДА  {name} {extra}")


def vset(dt):
    os.environ["HRANITEL_TEST_NOW"] = dt.isoformat()
    os.environ["HRANITEL_TEST_TODAY"] = dt.date().isoformat()


# фальшивый pactl для проверки фактов выключения/включения звука
PACTL_LOG = os.path.join(TMP, "pactl.log")
PACTL_BIN = os.path.join(TMP, "pactl")
with open(PACTL_BIN, "w", encoding="utf-8") as f:
    f.write("#!/bin/bash\n"
            f"echo \"$*\" >> {PACTL_LOG}\n"
            "echo 'alsa_test_output'\n")
os.chmod(PACTL_BIN, 0o755)
os.environ["HRANITEL_PACTL"] = PACTL_BIN


def mutes():
    try:
        with open(PACTL_LOG, encoding="utf-8") as f:
            return sum(1 for l in f if l.strip().endswith("1"))
    except OSError:
        return 0


def unmutes():
    try:
        with open(PACTL_LOG, encoding="utf-8") as f:
            return sum(1 for l in f if l.strip().endswith("0"))
    except OSError:
        return 0


# конфиг для тестов
with open(os.environ["HRANITEL_CONF"], "w", encoding="utf-8") as f:
    f.write(f"loss_budget_minutes = 30\n"
            f"projects_dir = {TMP}/home/проекты\n"
            f"windows_archive_dir = {TMP}/winarch\n"
            f"user = testuser\n")


def fresh_state(w=4, r=1, strict=None):
    from common import STATE_PATH, save_json
    save_json(STATE_PATH, {
        "year_start": TODAY, "cycle_anchor": TODAY,
        "schedule": {"work_days": w, "rest_days": r},
        "loss_budget_minutes": 30,
        "xp_norm": 4.0, "xp_skip": 4.0,
        "skips_year": 0, "fails_year": 0,
        "worked_days_total": 0, "work_days_on_schedule": 0,
        "vacation_balance": 0, "vacation_days_taken": 0,
        "strict_work_days_left": w if strict is None else strict,
        "penalty_work_days_left": 0, "penalty_active_date": None,
    })


# ===================================================================== 1
print("\n[1] Календарь v1.2")
import cycle as cal
from datetime import date
fresh_state(w=4, r=1)
st = json.load(open(os.path.join(TMP, "state", "state.json")))
anchor = date(2026, 11, 2)     # понедельник
st["cycle_anchor"] = "2026-11-02"
st["year_start"] = "2026-11-02"
check("рабочий день 1", cal.day_type(st, date(2026, 11, 2)) == cal.WORK)
check("рабочий день 4", cal.day_type(st, date(2026, 11, 5)) == cal.WORK)
check("выходной день 5", cal.day_type(st, date(2026, 11, 6)) == cal.REST)
check("новый цикл: день 1", cal.day_type(st, date(2026, 11, 7)) == cal.WORK)
st5 = dict(st)
st5["schedule"] = {"work_days": 5, "rest_days": 2}
check("график 5+2: шестой и седьмой дни — выходные",
      cal.day_type(st5, date(2026, 11, 7)) == cal.REST
      and cal.day_type(st5, date(2026, 11, 8)) == cal.REST
      and cal.day_type(st5, date(2026, 11, 9)) == cal.WORK)
stv = dict(st)
stv["vacation_from"] = "2026-11-06"
stv["vacation_until"] = "2026-11-07"
check("отпуск перекрывает график (тип дня vacation)",
      cal.day_type(stv, date(2026, 11, 6)) == cal.VACATION
      and cal.day_type(stv, date(2026, 11, 7)) == cal.VACATION)
stb = dict(st)
stb["year_start"] = "2026-11-10"
check("до отложенного старта дни не рабочие",
      cal.day_type(stb, date(2026, 11, 9)) == cal.BEFORE)
check("строгий режим: осталось 4 рабочих дня",
      cal.strict_left(st) == 4)

# ===================================================================== 2
print("\n[2] Логика дня (daylog)")
from daylog import new_day, apply_event, replay_day
from common import PULSE_LOG, append_event

def iso(dt):
    return dt.astimezone(timezone.utc).isoformat()

day = new_day(TODAY)
t0 = datetime.now(timezone.utc).replace(hour=9, minute=0, second=0, microsecond=0)
apply_event(day, {"type": "day_start", "wall": iso(t0)})
apply_event(day, {"type": "break_start", "wall": iso(t0 + timedelta(hours=1))})
apply_event(day, {"type": "break_end", "wall": iso(t0 + timedelta(hours=1, minutes=10))})
apply_event(day, {"type": "captcha_shown", "wall": iso(t0 + timedelta(hours=2))})
apply_event(day, {"type": "captcha_ok", "wall": iso(t0 + timedelta(hours=2, minutes=1))})
# AFK-потеря 20 минут
apply_event(day, {"type": "afk_loss_start", "wall": iso(t0 + timedelta(hours=3))})
apply_event(day, {"type": "afk_loss_end", "wall": iso(t0 + timedelta(hours=3, minutes=20))})
apply_event(day, {"type": "day_close", "wall": iso(t0 + timedelta(hours=9))})
check("перерыв 10 минут", abs(day["break_s"] - 600) < 1, day["break_s"])
check("работа 8ч30м", abs(day["work_s"] - 30600) < 5,
      day["work_s"])
check("afk-потеря 1200 с", abs(day["loss_reasons"]["afk"] - 1200) < 1,
      day["loss_reasons"])
check("капча без потерь", abs(day["loss_reasons"]["captcha"]) < 1)

# проверка с опозданием = потеря (legacy-семантика без kind;
# окно задаём явно — как старые журналы v1.5 с window_s=300)
day2 = new_day(TODAY)
apply_event(day2, {"type": "day_start", "wall": iso(t0)})
apply_event(day2, {"type": "captcha_shown", "wall": iso(t0 + timedelta(minutes=30)),
                   "window_s": 300})
apply_event(day2, {"type": "captcha_ok", "wall": iso(t0 + timedelta(minutes=38))})
check("опоздавшая проверка = 8 минут потерь",
      abs(day2["loss_reasons"]["captcha"] - 480) < 1,
      day2["loss_reasons"]["captcha"])

# штрафная проверка: окно 90 с; подтверждение через 2 минуты — ПОТЕРЯ целиком
day3 = new_day(TODAY)
apply_event(day3, {"type": "day_start", "wall": iso(t0)})
apply_event(day3, {"type": "captcha_shown", "wall": iso(t0 + timedelta(minutes=30)),
                   "window_s": 90})
apply_event(day3, {"type": "captcha_ok", "wall": iso(t0 + timedelta(minutes=32))})
check("штрафная проверка (окно 1:30): 2 минуты = 2 минуты потерь",
      abs(day3["loss_reasons"]["captcha"] - 120) < 1,
      day3["loss_reasons"]["captcha"])

# replay из журнала
os.makedirs(os.path.dirname(PULSE_LOG), exist_ok=True)
with open(PULSE_LOG, "w", encoding="utf-8") as f:
    f.write(json.dumps({"type": "day_start", "wall": iso(t0)}) + "\n")
    f.write(json.dumps({"type": "break_start",
                        "wall": iso(t0 + timedelta(hours=1))}) + "\n")
    f.write(json.dumps({"type": "break_end",
                        "wall": iso(t0 + timedelta(hours=1, minutes=5))}) + "\n")
r = replay_day(TODAY)
check("replay: состояние работа (после возврата из перерыва)",
      r["state"] == "work")
check("replay: работа 1 час", abs(r["work_s"] - 3600) < 1, r["work_s"])


def reset_pulse_log():
    os.makedirs(os.path.dirname(PULSE_LOG), exist_ok=True)
    with open(PULSE_LOG, "w", encoding="utf-8"):
        pass


# ===================================================================== 3
print("\n[3] Демон Пульса")
from common import save_json, STATE_PATH
reset_pulse_log()
fresh_state()
# сегодня рабочий (anchor = сегодня)
import importlib.util as _ilu
_spec = _ilu.spec_from_file_location("pulse_core", os.path.join(CORE, "pulse-core.py"))
pulse_core = _ilu.module_from_spec(_spec)
_spec.loader.exec_module(pulse_core)
vset(datetime.now(timezone.utc))
pulse_core.TEST_NOW = iso(datetime.now(timezone.utc))
pulse_core.TEST_MONO = datetime.now(timezone.utc).timestamp()
p = pulse_core.Pulse()
check("start_day работает", p.cmd_start_day().get("ok") is True)
check("повторный start_day отклонён", p.cmd_start_day().get("ok") is False)
check("break работает", p.cmd_break().get("ok") is True)
check("повторный break отклонён", p.cmd_break().get("ok") is False)
check("back работает", p.cmd_back().get("ok") is True)
st = p.status()
check("статус: состояние work", st["state"] == "work")
check("статус: год день 1", st["year_day"] == 1)
check("статус: XP обеих полосок", st["xp_norm"] == 4.0 and st["xp_skip"] == 4.0)
check("статус: строгий режим 4 дня", st["strict_left"] == 4)
check("статус: окно проверки присутствия 10:00 (П1)",
      st["captcha"]["window_s"] == 600, st["captcha"])
check("idle: порог не достигнут", p.cmd_idle(60_000).get("ok") is True)
p.cmd_idle(200_000)  # 200 секунд < порога тишины 900 (П1)
st = p.status()
check("П1: тишина 3 мин 20 с — ещё работа, потерь нет",
      st["loss_s"] == 0, st["loss_s"])
p.cmd_idle(10_000)
check("закрытие дня", p.cmd_close_day().get("ok") is True)

# выходной: anchor на 4 дня раньше -> сегодня 5-й день
reset_pulse_log()
fresh_state()
save_json(STATE_PATH, dict(
    json.load(open(STATE_PATH)),
    cycle_anchor=(datetime.now(timezone.utc) -
                  timedelta(days=4)).strftime("%Y-%m-%d")))
p2 = pulse_core.Pulse()
r = p2.cmd_start_day()
check("выходной: день добровольный", r.get("kind") == "voluntary", r)

# бюджет: смена с задержкой 24 ч и потолком 60
p4 = pulse_core.Pulse()
check("бюджет 70 отклонён", p4.cmd_set_budget(70).get("ok") is False)
check("бюджет 60 принят (новый потолок)",
      p4.cmd_set_budget(60).get("effective_in_hours") == 24)
check("бюджет 40 принят (свободный ввод в рамках 60)",
      p4.cmd_set_budget(40).get("ok") is True)

# штрафной день через демон: после провала бюджет дня = 0 и капча 1:30
reset_pulse_log()
fresh_state()
p5 = pulse_core.Pulse()
import punish
punish.apply_verdict("2000-01-01", "FAIL")       # история: было нарушение
st_state = json.load(open(STATE_PATH))
st_state["penalty_work_days_left"] = 1
st_state["penalty_active_date"] = None
save_json(STATE_PATH, st_state)
pulse_core.TEST_NOW = iso(datetime.now(timezone.utc))
p5 = pulse_core.Pulse()
p5.tick()     # демон привязывает штрафной день к сегодняшнему рабочему дню
st = p5.status()
check("штрафной день: действующий люфт 0 минут", st["loss_budget_s"] == 0,
      st["loss_budget_s"])
check("штрафной день: окно капчи 1:30 (90 с)",
      st["captcha"]["window_s"] == 90, st["captcha"])
check("штрафной день виден в статусе", st["penalty_day"] is True)

# ===================================================================== 4
print("\n[4] Отчёт дня на фикстурах")
AW_BUCKET = {"aw-watcher-window_test": {"type": "currentwindow"},
             "aw-watcher-afk_test": {"type": "afkstatus"},
             "aw-watcher-web-yandex_test": {"type": "web.tab.current"}}
AW_EVENTS = {
    "aw-watcher-window_test": [
        {"timestamp": f"{TODAY}T10:00:00+00:00", "duration": 3600,
         "data": {"app": "yandex-browser", "title": "LeetCode"}},
        {"timestamp": f"{TODAY}T11:00:00+00:00", "duration": 1800,
         "data": {"app": "code", "title": "main.py"}},
    ],
    "aw-watcher-afk_test": [
        {"timestamp": f"{TODAY}T10:00:00+00:00", "duration": 5400,
         "data": {"status": "not-afk"}},
    ],
    "aw-watcher-web-yandex_test": [
        {"timestamp": f"{TODAY}T10:00:00+00:00", "duration": 2400,
         "data": {"url": "https://leetcode.com/problems/two-sum/",
                  "title": "Two Sum — LeetCode"}},
        {"timestamp": f"{TODAY}T10:40:00+00:00", "duration": 1200,
         "data": {"url": "https://docs.python.org/3/tutorial/",
                  "title": "Python 3 tutorial"}},
    ],
}


class AWHandler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass
    def do_GET(self):
        if self.path.startswith("/api/0/buckets/"):
            bid = self.path[len("/api/0/buckets/"):].split("?")[0].rstrip("/")
            bid = bid[:-len("/events")] if bid.endswith("/events") else bid
            if not bid:
                body = AW_BUCKET
            elif bid in AW_EVENTS:
                body = AW_EVENTS[bid]
            else:
                self.send_response(404); self.end_headers(); return
        else:
            self.send_response(404); self.end_headers(); return
        data = json.dumps(body).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


aw_srv = socketserver.TCPServer(("127.0.0.1", 0), AWHandler)
aw_port = aw_srv.server_address[1]
threading.Thread(target=aw_srv.serve_forever, daemon=True).start()
import common as _common
_common.AW_URL = f"http://127.0.0.1:{aw_port}"

# фикстуры: история bash, git-репозиторий, pages.db
hist = os.environ["HOME"] + "/.bash_history"
with open(hist, "w", encoding="utf-8") as f:
    # v1.2.1: метки — сегодня в полдень минус минута. Раньше писалось
    # «сейчас минус час»: при запуске теста около полуночи обе команды
    # попадали на вчерашнюю дату и проверка падала (73/74 у Критика).
    noon = datetime.now().replace(hour=12, minute=0, second=0,
                                  microsecond=0)
    base = noon.timestamp() - 60
    f.write(f"#{int(base)}\ngit status\n#{int(base+60)}\npython3 solve.py\n")
proj = os.environ["HOME"] + "/проекты/задачи"
os.makedirs(proj, exist_ok=True)
subprocess.run(["git", "init", "-q"], cwd=proj, check=True)
subprocess.run(["git", "config", "user.email", "t@t"], cwd=proj, check=True)
subprocess.run(["git", "config", "user.name", "t"], cwd=proj, check=True)
with open(proj + "/solve.py", "w") as f:
    f.write("print(1)\n")
subprocess.run(["git", "add", "."], cwd=proj, check=True)
subprocess.run(["git", "commit", "-qm", "первое решение"], cwd=proj,
               check=True)
con = sqlite3.connect(os.environ["HRANITEL_PAGES_DB"])
con.execute("CREATE TABLE pages(id INTEGER PRIMARY KEY, ts TEXT, url TEXT,"
            " title TEXT, text TEXT, incognito INTEGER DEFAULT 0)")
con.execute("INSERT INTO pages(ts,url,title,text) VALUES (?,?,?,?)",
            (f"{TODAY}T10:05:00", "https://leetcode.com/problems/two-sum/",
             "Two Sum", "class Solution: def twoSum..."))
con.commit(); con.close()

import report
res = report.build(TODAY)
m = res["metrics"]
check("отчёт: top_apps из AW",
      any(a["app"] == "yandex-browser" for a in m["top_apps"]), m["top_apps"])
check("отчёт: домен leetcode.com",
      any(d["domain"] == "leetcode.com" for d in m["top_domains"]))
check("отчёт: 2 команды bash", m["bash_commands"] == 2, m["bash_commands"])
check("отчёт: 1 коммит", m["git_commits"] == 1, m["git_commits"])
check("отчёт: 1 страница", m["pages_count"] == 1, m["pages_count"])
check("отчёт: файлы менялись", m["files_changed"] >= 1, m["files_changed"])
check("отчёт: md-файл создан", os.path.exists(res["md"]))
aw_srv.shutdown()

# ===================================================================== 5
print("\n[5] Судья: мок-API, XP, звук, штрафной день, локальный вердикт")
import judge


def make_metrics(work_s, loss_s, kind="normal"):
    return {"date": TODAY, "cycle": "рабочий", "day_kind": kind,
            "state": "closed", "norm_s": 28800, "work_s": work_s,
            "break_s": 600, "loss_s": loss_s,
            "loss_reasons": {"afk": loss_s, "captcha": 0},
            "loss_budget_s": 1800, "breaks_count": 1,
            "captcha": {"shown": 8, "ok": 7, "fail": 1},
            "clock_jumps": [], "top_apps": [], "top_domains": [],
            "pages_count": 3, "bash_commands": 40, "ipython_commands": 0,
            "git_commits": 2, "files_changed": 5,
            "system": {}, "time_integrity": {}}


jp = os.path.join(os.environ["HRANITEL_JOURNAL_DIR"], f"{TODAY}.json")
with open(jp, "w", encoding="utf-8") as f:
    json.dump({"metrics": make_metrics(28800, 900), "pages": []}, f)


class AIHandler(http.server.BaseHTTPRequestHandler):
    mode = "PASS"
    def log_message(self, *a):
        pass
    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0))
        body = json.loads(self.rfile.read(n).decode())
        user_msg = body["messages"][-1]["content"]
        if "судья учебного дня" in user_msg:
            content = (f'{{"verdict": "{AIHandler.mode}", '
                       f'"reason": "тестовая причина"}}')
        else:
            content = "Тестовый разбор дня. Совет: продолжай."
        data = json.dumps({"choices": [
            {"message": {"role": "assistant", "content": content}}]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


ai_srv = socketserver.TCPServer(("127.0.0.1", 0), AIHandler)
ai_port = ai_srv.server_address[1]
threading.Thread(target=ai_srv.serve_forever, daemon=True).start()

with open(os.environ["HRANITEL_CONF"], "a", encoding="utf-8") as f:
    f.write(f"api_base = http://127.0.0.1:{ai_port}/v1\n"
            f"api_key = test-key\nmodel = test-model\n")

fresh_state()
r = judge.judge(TODAY, analysis=True)
check("PASS при 8 часах", r["verdict"] == "PASS", r)
check("зачёт рабочего дня двигает счётчик отработанных",
      json.load(open(STATE_PATH))["worked_days_total"] == 1)
_v = os.path.join(os.environ["HRANITEL_JOURNAL_DIR"], f"{TODAY}.verdict.json")

# повторный вечер не пересматривает вердикт (идемпотентность)
r = judge.judge(TODAY, analysis=False)
check("повторный вечер возвращает тот же вердикт",
      r["verdict"] == "PASS", r)
os.remove(_v) if os.path.exists(_v) else None

# FAIL: 6 часов работы -> XP -0.5, звук на 24 ч, штрафной день завтра
fresh_state()
with open(jp, "w", encoding="utf-8") as f:
    json.dump({"metrics": make_metrics(21600, 2400), "pages": []}, f)
AIHandler.mode = "FAIL"
r = judge.judge(TODAY, analysis=False)
check("FAIL при 6 часах", r["verdict"] == "FAIL", r)
st = json.load(open(STATE_PATH))
# v1.5.0: лестница доработки — 6 ч чистой работы = 80 % штрафа (-0.4)
check("провал нормы: -0.4 XP (лестница: 6 ч — 80 %)",
      st["xp_norm"] == 3.6, st)
check("провал нормы: полоска пропусков не тронута", st["xp_skip"] == 4.0)
check("провал нормы: беззвучный режим назначен на 24 ч",
      st.get("sound_off_until") is not None)
check("провал нормы: штрафной день назначен на завтра",
      st.get("penalty_work_days_left") == 1)
check("провал нормы: НЕТ больше банов (файла бана не существует)",
      not os.path.exists(os.path.join(TMP, "state", "ban.json")))
check("наказания в вердикте перечислены",
      bool(r.get("punishment", {}).get("actions")), r.get("punishment"))
os.remove(_v) if os.path.exists(_v) else None

# SKIP: день не начинался на рабочем дне -> -1.0 XP пропусков + звук
fresh_state(strict=0)
with open(jp, "w", encoding="utf-8") as f:
    json.dump({"metrics": make_metrics(0, 0, kind="normal") |
               {"state": "none"}, "pages": []}, f)
r = judge.judge(TODAY, analysis=False)
check("SKIP при не начатом рабочем дне", r["verdict"] == "SKIP", r)
st = json.load(open(STATE_PATH))
check("пропуск: -1.0 XP пропусков", st["xp_skip"] == 3.0, st)
check("пропуск №1: звук на 24 ч", st.get("sound_off_until") is not None)
check("пропуск №1: штрафной день на завтра",
      st.get("penalty_work_days_left") == 1)
check("пропуск в обход строгого цикла не снёс ОС (строгий снят)",
      not os.path.exists(os.path.join(TMP, "state", "WIPED.json")))
os.remove(_v) if os.path.exists(_v) else None

# API недоступен -> локальный вердикт по числам
with open(jp, "w", encoding="utf-8") as f:
    json.dump({"metrics": make_metrics(20000, 600), "pages": []}, f)
with open(os.environ["HRANITEL_CONF"], "a", encoding="utf-8") as f:
    f.write("api_base = http://127.0.0.1:1/v1\n")   # последняя строка важнее
lines = open(os.environ["HRANITEL_CONF"]).read().splitlines()
conf_lines = [l for l in lines if not l.startswith("api_base = http://127.0.0.1:" + str(ai_port))]
open(os.environ["HRANITEL_CONF"], "w").write("\n".join(conf_lines) + "\n")
r = judge.judge(TODAY, analysis=False)
check("локальный FAIL при 5,5 ч", r["verdict"] == "FAIL", r)
check("причина помечена как локальная", "локально" in r["reason"], r["reason"])
os.remove(_v) if os.path.exists(_v) else None

# добровольный выходной -> NONE
with open(jp, "w", encoding="utf-8") as f:
    json.dump({"metrics": make_metrics(0, 0, kind="voluntary"),
               "pages": []}, f)
r = judge.judge(TODAY, analysis=False)
check("выходной без вердикта (NONE)", r["verdict"] == "NONE", r)
ai_srv.shutdown()

# снос ОС как наказание: 4-й пропуск
os.remove(_v) if os.path.exists(_v) else None
fresh_state(strict=0)
st = json.load(open(STATE_PATH))
st["skips_year"] = 3
st["xp_skip"] = 1.0
save_json(STATE_PATH, st)
with open(jp, "w", encoding="utf-8") as f:
    json.dump({"metrics": make_metrics(0, 0, kind="normal") |
               {"state": "none"}, "pages": []}, f)
r = judge.judge(TODAY, analysis=False)
check("4-й пропуск: вердикт влечёт снос ОС",
      r.get("punishment", {}).get("wiped") is True, r.get("punishment"))
check("4-й пропуск: маркер сноса записан",
      os.path.exists(os.path.join(TMP, "state", "WIPED.json")))
st = json.load(open(STATE_PATH))
check("финал v1.2.3 — автоматический снос (маркер mode=«wipe»)",
      json.load(open(os.path.join(TMP, "state", "WIPED.json")))["mode"]
      == "wipe" and st.get("os_lockdown") is None,
      st.get("os_lockdown"))
check("4-й пропуск: звука нет — только снос (беззвучие не ставится)",
      st.get("sound_off_until") is None,
      (st.get("sound_off_until"), st.get("sound_off_reason")))
os.remove(_v) if os.path.exists(_v) else None

# ===================================================================== 6
print("\n[6] Год: архив и снос-как-наказание")
import year
fresh_state()
state = json.load(open(STATE_PATH))
state["year_start"] = (datetime.now().date() -
                       timedelta(days=365)).strftime("%Y-%m-%d")
save_json(STATE_PATH, state)
lines = open(os.environ["HRANITEL_CONF"]).read().splitlines()
lines = [l for l in lines if not l.startswith("windows_archive_dir")]
lines.append(f"windows_archive_dir = {TMP}/winarch")
open(os.environ["HRANITEL_CONF"], "w").write("\n".join(lines) + "\n")
import importlib
importlib.reload(year)
info, msg = year.make_archive(year.load_conf(), f"{TMP}/winarch")
check("архив создан", info is not None, msg)
check("архив проверен (sha256)",
      info and len(info["sha256"]) == 64 and info["files"] >= 1, info)
check("файл контрольной суммы записан",
      os.path.exists(info["path"] + ".sha256"))
info2, msg2 = year.make_archive(year.load_conf(), "/proc/запрещено")
check("битое место назначения -> архив не создан (снос бы отменился)",
      info2 is None, msg2)

# наказательный снос: маркер + бест-эффорт архив
wipe_info = year.wipe_now("полоска XP нормы упала до 0")
check("наказательный снос: маркер WIPED.json записан",
      os.path.exists(os.path.join(TMP, "state", "WIPED.json")))
check("наказательный снос: бест-эффорт архив сделан",
      wipe_info.get("archive") is not None, wipe_info)

# ===================================================================== 7
print("\n[7] Расширение браузера: синтаксис")
r = subprocess.run(["node", "--check", os.path.join(
    CORE, "..", "extension", "background.js")], capture_output=True)
check("background.js синтаксис", r.returncode == 0, r.stderr.decode()[:100])
r = subprocess.run(["node", "--check", os.path.join(
    CORE, "..", "extension", "content.js")], capture_output=True)
check("content.js синтаксис", r.returncode == 0, r.stderr.decode()[:100])
mf = json.load(open(os.path.join(CORE, "..", "extension", "manifest.json")))
check("manifest: MV3", mf["manifest_version"] == 3)
check("manifest: приватный режим разрешён", mf["incognito"] == "spanning")

# ===================================================================== итог
print("\n" + "=" * 50)
print(f"Пройдено: {len(PASSED)}   Падений: {len(FAILED)}")
if FAILED:
    print("ПАДЕНИЯ:", ", ".join(FAILED))
    sys.exit(1)
print("ВСЕ ТЕСТЫ ПРОЙДЕНЫ")
shutil.rmtree(TMP, ignore_errors=True)
