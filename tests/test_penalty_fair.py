#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Штрафной день и «справедливость учёта» (v1.4.0) — разбор опасения
владельца: «в штрафной день ИИ будет штрафовать за любую секунду, хотя
я могу работая гуглить/переключать вкладки».

Факты из кода (проверяются тестами на НАСТОЯЩЕМ core/daylog, core/judge,
core/pulse-core, core/punish):
  - работа считается ПО ТАЙМЕРУ: гугление, поиск курса, переключение
    вкладок и чтение с активностью ввода — РАБОТА, не потери; день с
    такой активностью проходит ШТРАФНОЙ день с люфтом 0 без единой
    секунды потерь;
  - потери — только ПОЛНОЕ отсутствие ввода дольше порога (180 c;
    порог каждой паузе прощается) и просроченные капчи;
  - ручки штрафного дня (v1.4.0): penalty_idle_threshold_s и
    penalty_captcha_window_s — по умолчанию равны задумке v1.2
    (180 c / 90 c), т.е. поведение по умолчанию НЕ изменилось.

Запуск:  python3 tests/test_penalty_fair.py
"""
import json
import os
import sys
import tempfile
import shutil
from datetime import datetime, timedelta, timezone

TMP = tempfile.mkdtemp(prefix="hranitel-penalty-")
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, ".."))
CORE = os.path.join(REPO, "core")
TODAY = "2026-11-30"

os.environ.update({
    "HRANITEL_STATE_DIR": os.path.join(TMP, "state"),
    "HRANITEL_JOURNAL_DIR": os.path.join(TMP, "journal"),
    "HRANITEL_CONF": os.path.join(TMP, "hranitel.conf"),
    "HRANITEL_HOME": os.path.join(TMP, "home"),
    "HRANITEL_TEST_TODAY": TODAY,
    "HRANITEL_DRY_RUN": "1",
    "HRANITEL_WIPE_DRY": "1",
    "HRANITEL_CORE_DIR": CORE,
})
sys.path.insert(0, CORE)

import common                                    # noqa: E402
from daylog import apply_event, new_day          # noqa: E402
import judge                                     # noqa: E402
import punish                                    # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, extra=""):
    if cond:
        PASSED.append(name)
        print(f"  ОК    {name}")
    else:
        FAILED.append(name)
        print(f"  ПАДА  {name}  {extra}")


def ev(t, typ, **kw):
    w = f"{TODAY}T{t}+00:00"
    d = {"type": typ, "wall": w, "mono": 0.0}
    d.update(kw)
    return d


def play(events):
    day = new_day(TODAY)
    for e in events:
        apply_event(day, e)
    return day


def metrics(day, budget_s):
    return {"date": TODAY, "cycle": "Рабочий день", "state": "closed",
            "work_s": day["work_s"], "break_s": day["break_s"],
            "loss_s": day["loss_s"], "loss_reasons":
            {k: v for k, v in day["loss_reasons"].items()},
            "loss_budget_s": budget_s, "norm_s": 8 * 3600,
            "captcha": {"shown": 1, "ok": 1, "fail": 0},
            "clock_jumps": day["clock_jumps"]}


# ------------------------- 1) гугление = работа (и в штрафной день)
print("\n[1] День с гуглением/переключением вкладок: потерь нет")
# ввод активен весь день (поиск, вкладки, чтение с прокруткой) —
# событий afk_loss нет вообще: всё время — работа по таймеру
day = play([ev("09:00:00", "day_start"),
            ev("17:30:00", "day_close", by="user")])
check("гугление/переключение весь день: 8.5 ч РАБОТЫ",
      abs(day["work_s"] - 8.5 * 3600) < 1, day["work_s"])
check("потерь нет (0 секунд)",
      day["loss_s"] == 0, day["loss_s"])
v, why = judge.local_verdict(metrics(day, 0))
check("ШТРАФНОЙ день (люфт 0) с такой активностью = PASS",
      v == "PASS", f"{v}: {why}")

# ------------------------- 2) паузы чтения без ввода
print("\n[2] Пауза чтения БЕЗ ввода: порог 180 с — предел детекции")
# пауза МЕНЬШЕ порога не детектируется вовсе (ввод вернулся раньше,
# чем агент зарегистрировал потерю): события afk нет — потерь нет
day = play([ev("09:00:00", "day_start"),
            ev("17:30:00", "day_close", by="user")])
check("чтение 2:50 (ниже порога) — потерь нет, работа не прерывалась",
      day["loss_s"] == 0, day["loss_s"])
v, why = judge.local_verdict(metrics(day, 0))
check("штрафной день: чтение ниже порога — PASS", v == "PASS",
      f"{v}: {why}")

# пауза ОТ порога и длиннее — вся пауза идёт в потери (порог — порог
# ДЕТЕКЦИИ: агент логирует старт с запаздыванием на порог и
# компенсирует его; <3 мин прощается ЦЕЛИКОМ, ≥3 мин — вся пауза)
day = play([ev("09:00:00", "day_start"),
            ev("12:05:00", "afk_loss_start",
               at=f"{TODAY}T12:00:00+00:00"),
            ev("12:05:00", "afk_loss_end"),
            ev("17:30:00", "day_close", by="user")])
check("отсутствие 5 мин — потеря 5 мин (детекция с компенсацией порога)",
      abs(day["loss_s"] - 300) < 1, day["loss_s"])
v, why = judge.local_verdict(metrics(day, 0))
check("штрафной день: отлучка 5 мин при люфте 0 — FAIL (ставка владельца)",
      v == "FAIL", f"{v}: {why}")
v2, _ = judge.local_verdict(metrics(day, 1800))
check("обычный день: те же 5 мин — в бюджете 30 = PASS", v2 == "PASS")

day = play([ev("09:00:00", "day_start"),
            ev("12:06:30", "afk_loss_start",
               at=f"{TODAY}T12:00:00+00:00"),
            ev("12:06:30", "afk_loss_end"),
            ev("17:30:00", "day_close", by="user")])
check("отлучка 6,5 мин — потерей идёт вся пауза (390 с)",
      abs(day["loss_s"] - 390) < 1, day["loss_s"])

# ------------------------- 3) капчи: окно штрафного дня
print("\n[3] Капчи в штрафной день: окно 90 с")
day = play([ev("09:00:00", "day_start"),
            ev("12:00:00", "captcha_shown", window_s=90),
            ev("12:01:30", "captcha_ok"),
            ev("17:30:00", "day_close", by="user")])
check("ответ на 90-й секунде (ровно в окно) — потери нет",
      day["loss_s"] == 0, day["loss_s"])
day = play([ev("09:00:00", "day_start"),
            ev("12:00:00", "captcha_shown", window_s=90),
            ev("12:01:31", "captcha_ok"),
            ev("17:30:00", "day_close", by="user")])
check("ответ на 91-й секунде — потеря 91 с (окно есть окно)",
      abs(day["loss_s"] - 91) < 1, day["loss_s"])

# ------------------------- 4) ручки штрафного дня (конфиг)
print("\n[4] Ручки штрафного дня: presence_idle/window (П1, v1.6.0)")
state = {"penalty_active_date": TODAY, "year_start": TODAY,
         "schedule": {"work_days": 4, "rest_days": 1}}
pr = punish.check_params_for(state, TODAY)
check("штрафной день: тишина 180 с, окно 90 с",
      pr["idle_s"] == 180 and pr["window_s"] == 90, pr)
pr = punish.check_params_for({}, TODAY)
check("обычный день: тишина 900 с, окно 600 с (П1)",
      pr["idle_s"] == 900 and pr["window_s"] == 600, pr)
with open(os.environ["HRANITEL_CONF"], "w", encoding="utf-8") as f:
    f.write("penalty_captcha_window_s = 180\n")
pr = punish.check_params_for(state, TODAY)
check("конфиг penalty_captcha_window_s=180 применяется (синоним)",
      pr["window_s"] == 180, pr)
pr = punish.check_params_for({}, TODAY)
check("обычный день конфигом не меняется",
      pr["idle_s"] == 900, pr)

# порог чтения штрафного дня — через настоящего демона Пульса
os.environ["HRANITEL_TEST_NOW"] = f"{TODAY}T09:00:00+00:00"
os.environ["HRANITEL_TEST_MONO"] = "100.0"
os.makedirs(os.path.join(TMP, "state"), exist_ok=True)
with open(os.path.join(TMP, "state", "state.json"), "w",
          encoding="utf-8") as f:
    json.dump({"year_start": TODAY, "penalty_active_date": TODAY,
               "schedule": {"work_days": 4, "rest_days": 1}}, f)
import importlib.util
spec = importlib.util.spec_from_file_location(
    "pulse_core", os.path.join(CORE, "pulse-core.py"))
pulse_core = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pulse_core)
p = pulse_core.Pulse()
p.log("day_start", kind="normal")
check("демон: штрафной порог чтения по умолчанию 180 (как в v1.2)",
      p.penalty_threshold_s() == 180, p.penalty_threshold_s())
p.cmd_idle(170_000)
check("чтение 2:50 в штрафной день — потери НЕ начаты (ввод ниже порога)",
      p.day["afk_loss_start_wall"] is None)
p.cmd_idle(400_000)
check("уход 6:40 — потеря начата (полное отсутствие ввода)",
      p.day["afk_loss_start_wall"] is not None)

with open(os.environ["HRANITEL_CONF"], "w", encoding="utf-8") as f:
    f.write("penalty_idle_threshold_s = 600\n")
p2 = pulse_core.Pulse()
check("демон: конфиг penalty_idle_threshold_s=600 принят",
      p2.penalty_threshold_s() == 600, p2.penalty_threshold_s())
p2.cmd_idle(400_000)
check("чтение 6:40 при пороге 600 — потери НЕ начаты (мягче, по конфигу)",
      p2.day["afk_loss_start_wall"] is None)
os.environ.pop("HRANITEL_TEST_NOW", None)

# ------------------------- 5) промпт судьи не «штрафует за секунды»
print("\n[5] Промпт судьи: работа = таймер, гугление — работа")
check("VERDICT_PROMPT объясняет учёт (гугление = работа)",
      "гугление" in judge.VERDICT_PROMPT
      and "РАБОТА, не потери" in judge.VERDICT_PROMPT)

# ------------------------------------------------------- итог
print()
print("=" * 70)
print(f"ИТОГО: {len(PASSED)} ОК, {len(FAILED)} ПАДА")
if FAILED:
    print("ПРОВАЛЕНЫ:")
    for n in FAILED:
        print("  -", n)
print("=" * 70)
shutil.rmtree(TMP, ignore_errors=True)
sys.exit(1 if FAILED else 0)
