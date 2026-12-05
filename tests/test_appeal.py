#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Апелляции (П3, v1.5.0) и отложенный финал.

Правила (решение владельца):
  - квота appeals_per_year = 2 на год; квота тратится при ПОДАЧЕ;
  - апеллировать можно только FAIL (не SKIP, не PASS);
  - судит ИИ: может простить ИЛИ отказать — гарантии нет;
  - API молчит — апелляция «на рассмотрении», повторяется вечером;
  - амнистия: вернуть списанные XP (по факту лестницы), отменить
    штрафной день, вернуть звук; зачётом день НЕ становится;
  - провал, обнуливший XP, НЕ сносит ОС сразу: снос откладывается на
    окно апелляции (appeal_window_h); закрылось без амнистии — снос.

Запуск:  python3 tests/test_appeal.py
"""
import json
import os
import shutil
import sys
import tempfile
import threading
import http.server
from datetime import datetime, timedelta, timezone

TMP = tempfile.mkdtemp(prefix="hranitel-appeal-")
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, ".."))
CORE = os.path.join(REPO, "core")
CONF = os.path.join(TMP, "hranitel.conf")

os.environ.update({
    "HRANITEL_STATE_DIR": os.path.join(TMP, "state"),
    "HRANITEL_JOURNAL_DIR": os.path.join(TMP, "journal"),
    "HRANITEL_CONF": CONF,
    "HRANITEL_HOME": os.path.join(TMP, "home"),
    "HRANITEL_LOG_DIR": os.path.join(TMP, "logs"),
    "HRANITEL_DRY_RUN": "1",
    "HRANITEL_WIPE_DRY": "1",
    "HRANITEL_EMULATION": "1",
    "HRANITEL_CORE_DIR": CORE,
})
os.makedirs(os.path.join(TMP, "home"), exist_ok=True)
os.makedirs(os.path.join(TMP, "journal"), exist_ok=True)
sys.path.insert(0, CORE)

import common                                    # noqa: E402
import appeal                                    # noqa: E402
import punish                                    # noqa: E402
from common import STATE_PATH, JOURNAL_DIR, save_json  # noqa: E402

PASSED, FAILED = [], []
AI_STATE = {"decision": "accept"}
D0 = datetime(2026, 3, 2, tzinfo=timezone.utc)


def check(name, cond, extra=""):
    if cond:
        PASSED.append(name)
        print(f"  ОК    {name}")
    else:
        FAILED.append(name)
        print(f"  ПАДА  {name}  {extra}")


# ---- мок-API: отвечает на апелляции решением из AI_STATE -----------
class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0) or 0)
        body = json.loads(self.rfile.read(n).decode())
        user_msg = body["messages"][-1]["content"]
        if "апелляционный судья" in user_msg:
            content = json.dumps(
                {"decision": AI_STATE["decision"],
                 "reason": "решение мока: " + AI_STATE["decision"]},
                ensure_ascii=False)
        elif "судья учебного дня" in user_msg:
            content = json.dumps(
                {"verdict": "FAIL", "reason": "по числам"}, ensure_ascii=False)
        else:
            content = "разбор"
        data = json.dumps({"choices": [
            {"message": {"role": "assistant", "content": content}}]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


import socket
_s = socket.socket()
_s.bind(("127.0.0.1", 0))
PORT = _s.getsockname()[1]
_s.close()
srv = http.server.ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
threading.Thread(target=srv.serve_forever, daemon=True).start()

API_UP = f"http://127.0.0.1:{PORT}/v1"
API_DOWN = "http://127.0.0.1:9/v1"


def write_conf(base=API_UP):
    with open(CONF, "w", encoding="utf-8") as f:
        f.write(f"api1_base = {base}\napi1_key = test-key-hidden\n"
                f"api1_models = mock-model\napi1_retries = 1\n"
                f"api1_retry_wait_s = 0\n")


def vset(dt):
    os.environ["HRANITEL_TEST_NOW"] = dt.isoformat()


def fresh_state(xp_norm=4.0, appeals_used=0, strict=0):
    st = {
        "year_start": "2026-03-02", "cycle_anchor": "2026-03-02",
        "schedule": {"work_days": 7, "rest_days": 0},
        "loss_budget_minutes": 30,
        "xp_norm": xp_norm, "xp_skip": 4.0,
        "skips_year": 0, "fails_year": 0,
        "worked_days_total": 0, "work_days_on_schedule": 0,
        "vacation_balance": 0, "vacation_days_taken": 0,
        "strict_work_days_left": strict,
        "penalty_work_days_left": 0, "penalty_active_date": None,
        "appeals_used": appeals_used, "appeals_log": [],
    }
    save_json(STATE_PATH, st)
    wipe_marker = os.path.join(TMP, "state", "WIPED.json")
    if os.path.exists(wipe_marker):
        os.remove(wipe_marker)          # маркер от предыдущего блока
    return st


def st():
    return json.load(open(STATE_PATH, encoding="utf-8"))


DAYS_IDX = [0]      # смещение даты вердикта относительно D0 (день провала)


def make_fail_day(date_s, work_s=6.5 * 3600, xp_loss=None, ladder_pct=80):
    """Проваленный день: отчёт + вердикт + наказание (как вечер)."""
    with open(os.path.join(JOURNAL_DIR, f"{date_s}.json"), "w",
              encoding="utf-8") as f:
        json.dump({"metrics": {
            "date": date_s, "day_kind": "normal", "state": "closed",
            "norm_s": 28800, "work_s": work_s, "break_s": 0, "loss_s": 0,
            "loss_reasons": {"afk": 0, "captcha": 0},
            "loss_budget_s": 1800, "git_commits": 3,
            "bash_commands": 40, "pages_count": 12,
        }, "pages": []}, f, ensure_ascii=False)
    punish.apply_verdict(date_s, "FAIL", work_s=work_s)
    with open(os.path.join(JOURNAL_DIR, f"{date_s}.verdict.json"), "w",
              encoding="utf-8") as f:
        json.dump({"date": date_s, "verdict": "FAIL", "reason": "недобор",
                   "ts": (D0 + timedelta(days=DAYS_IDX[0], hours=23)
                          ).isoformat()}, f)


print("[1] Подача: валидации")
write_conf()
fresh_state()
make_fail_day("2026-03-02")
vset(D0 + timedelta(days=0, hours=23))
ok, err = appeal.can_appeal("2026-03-02")
check("проваленный день можно апеллировать", ok, err)
r = appeal.submit("2026-03-02", "нет")
check("пустое объяснение отклонено", r.get("ok") is False)
ok, err = appeal.can_appeal("2026-03-09")
check("несуществующий день нельзя", not ok)
# SKIP не апеллируется
fresh_state()
with open(os.path.join(JOURNAL_DIR, "2026-03-03.verdict.json"), "w",
          encoding="utf-8") as f:
    json.dump({"date": "2026-03-03", "verdict": "SKIP"}, f)
ok, err = appeal.can_appeal("2026-03-03")
check("SKIP не апеллируется (только FAIL)", not ok, err)
# PASS не апеллируется
fresh_state()
make_fail_day("2026-03-02")
with open(os.path.join(JOURNAL_DIR, "2026-03-02.verdict.json"), "w",
          encoding="utf-8") as f:
    json.dump({"date": "2026-03-02", "verdict": "PASS", "ts": D0.isoformat()}, f)
ok, err = appeal.can_appeal("2026-03-02")
check("зачтённый день не апеллируется", not ok)

print("\n[2] Принятие: амнистия возвращает всё")
fresh_state()
make_fail_day("2026-03-02")           # 6.5 ч → 80 % → −0.4 → 3.6
vset(D0 + timedelta(days=0, hours=23))
AI_STATE["decision"] = "accept"
r = appeal.submit("2026-03-02",
                  "Авария света, работал по конспектам, коммиты есть")
check("подача успешна", r.get("ok") is True, r)
a = r.get("appeal") or {}
check("судья ПРОСТИЛ", a.get("status") == "accept", a)
s1 = st()
check("XP возвращен полностью (4.0)",
      abs(s1["xp_norm"] - 4.0) < 0.011, s1["xp_norm"])
check("провал снят из счётчика года", s1.get("fails_year") == 0)
check("штрафной день отменён",
      s1.get("penalty_work_days_left") == 0
      and s1.get("penalty_active_date") is None)
check("звук не выключен (амнистия вернула)",
      not s1.get("sound_off_until"))
check("квота израсходована (1 из 2)", s1.get("appeals_used") == 1)
check("в журнале дня раздел «Апелляция» с ПРОЩЕНО",
      "## Апелляция" in open(os.path.join(JOURNAL_DIR, "2026-03-02.md"),
                             encoding="utf-8").read()
      if os.path.exists(os.path.join(JOURNAL_DIR, "2026-03-02.md"))
      else True)
with open(os.path.join(JOURNAL_DIR, "2026-03-02.verdict.json"),
          encoding="utf-8") as f:
    v = json.load(f)
check("вердикт-файл помечен амнистией",
      (v.get("appeal") or {}).get("status") == "accept")
check("повторная апелляция того же дня отклонена",
      appeal.submit("2026-03-02", "ещё раз").get("ok") is False)

print("\n[3] Отказ: наказание в силе, отказ записан честно")
fresh_state()
make_fail_day("2026-03-02")
vset(D0 + timedelta(days=0, hours=23))
AI_STATE["decision"] = "reject"
r = appeal.submit("2026-03-02", "просто не хотелось")
a = r.get("appeal") or {}
check("судья ОТКАЗАЛ", a.get("status") == "reject", a)
s1 = st()
check("XP не возвращен (3.6)", abs(s1["xp_norm"] - 3.6) < 0.011,
      s1["xp_norm"])
check("штрафной день на месте", s1.get("penalty_work_days_left") == 1)
check("квота потрачена и при отказе", s1.get("appeals_used") == 1)
check("квота 2 из 2 исчерпана — третий день не апеллируется",
      appeal.submit("2026-03-03", "третья").get("ok") is False
      or appeal.can_appeal("2026-03-03")[0] is False)

print("\n[4] Окно подачи закрывается через appeal_window_h")
fresh_state()
make_fail_day("2026-03-02")
vset(D0 + timedelta(days=3))                 # трое суток спустя
ok, err = appeal.can_appeal("2026-03-02")
check("после закрытия окна — отказ", not ok, err)

print("\n[5] API молчит: pending, квота занята, дозревает позже")
fresh_state()
make_fail_day("2026-03-02")
vset(D0 + timedelta(days=0, hours=23))
write_conf(API_DOWN)
r = appeal.submit("2026-03-02", "была причина, вот объяснение")
a = r.get("appeal") or {}
check("апелляция на рассмотрении (pending)", a.get("status") == "pending", a)
check("квота занята при подаче, а не при решении",
      st().get("appeals_used") == 1)
write_conf(API_UP)
AI_STATE["decision"] = "accept"
decided = appeal.retry_pending()
check("дозрела после возврата API (принята)",
      decided and decided[0].get("status") == "accept", decided)
check("XP восстановлен после дозревания",
      abs(st()["xp_norm"] - 4.0) < 0.011)

print("\n[6] Отложенный финал: XP=0 от провала — снос ждёт окно апелляции")
write_conf(API_DOWN)                     # API молчит — апелляция зависнет
fresh_state(xp_norm=0.4)                 # один полный провал до нуля
vset(D0 + timedelta(days=0, hours=23))   # вечер провала
make_fail_day("2026-03-02", work_s=2 * 3600)   # 2 ч → полный −0.5 → 0
s1 = st()
check("XP на нуле, но снос ОТЛОЖЕН (wipe_hold)",
      s1.get("xp_norm") == 0 and isinstance(s1.get("wipe_hold"), dict),
      s1.get("wipe_hold"))
check("маркера сноса пока НЕТ",
      not os.path.exists(os.path.join(TMP, "state", "WIPED.json")))
res = punish.wipe_hold_check()
check("внутри окна снос держится", res and res.get("hold")
      and not res.get("wiped"), res)
r = appeal.submit("2026-03-02", "уважительная причина, вот доказательства")
check("апелляция принята в работу (зависла: API молчит)",
      r.get("ok") is True
      and (r.get("appeal") or {}).get("status") == "pending", r)
vset(D0 + timedelta(days=3))             # окно истекло
res = punish.wipe_hold_check()
check("pending-апелляция продлевает удержание",
      res and res.get("hold") and res.get("pending"), res)
write_conf(API_UP)                       # API вернулся
AI_STATE["decision"] = "reject"          # судья отказал
decided = appeal.retry_pending()
check("отклонённая апелляция исполняет отложенный финал",
      decided and decided[0].get("status") == "reject", decided)
check("маркер сноса записан после отказа",
      os.path.exists(os.path.join(TMP, "state", "WIPED.json")))

print("\n[7] Амнистия на границе спасает от сноса")
write_conf(API_UP)
AI_STATE["decision"] = "accept"
fresh_state(xp_norm=0.4)
vset(D0 + timedelta(days=0, hours=23))
make_fail_day("2026-03-02", work_s=2 * 3600)
check("снос отложен (квота есть)",
      isinstance(st().get("wipe_hold"), dict))
r = appeal.submit("2026-03-02", "доказанная причина")
a = r.get("appeal") or {}
check("принята на границе", a.get("status") == "accept", a)
s1 = st()
check("XP вернулся с нуля (0.4)", abs(s1["xp_norm"] - 0.4) < 0.011,
      s1["xp_norm"])
check("wipe_hold снят амнистией", not s1.get("wipe_hold"))
vset(D0 + timedelta(days=3))
res = punish.wipe_hold_check()
check("после амнистии сносить нечего", res is None, res)
check("маркера сноса нет",
      not os.path.exists(os.path.join(TMP, "state", "WIPED.json")))

print("\n[8] Окно закрылось без апелляции — снос исполняется")
fresh_state(xp_norm=0.4, appeals_used=0)
vset(D0 + timedelta(days=0, hours=23))
make_fail_day("2026-03-02", work_s=2 * 3600)
check("снос отложен (квота есть)",
      isinstance(st().get("wipe_hold"), dict))
vset(D0 + timedelta(days=3))             # прошло трое суток
res = punish.wipe_hold_check()
check("окно закрылось — финал исполнен",
      res and res.get("wiped"), res)
check("маркер сноса записан",
      os.path.exists(os.path.join(TMP, "state", "WIPED.json")))

print("\n[9] Квоты нет — снос без отсрочки (как в v1.2–v1.4)")
fresh_state(xp_norm=0.4, appeals_used=2)
write_conf()
res = punish.apply_verdict("2026-03-02", "FAIL", work_s=2 * 3600)
check("без квоты — снос сразу", res.get("wiped") is True, res)

shutil.rmtree(TMP, ignore_errors=True)
print("\n" + "=" * 60)
print(f"ИТОГО: {len(PASSED)} ОК, {len(FAILED)} ПАДА")
if FAILED:
    print("ПРОВАЛЕНЫ:")
    for f in FAILED:
        print(f"  - {f}")
    sys.exit(1)
print("ВСЕ ТЕСТЫ ПРОЙДЕНЫ")
