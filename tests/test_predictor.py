#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Предугадание штрафа (К-1 переработанный, v1.5.0).

Схема владельца: вечер по-прежнему выносит приговор автоматически
(закрытие смены или полночь); предсказатель — ВТОРАЯ система, он не
наказывает, а предупреждает по статистике:
  risk       — норма достижима, но запас меньше predict_risk_slack_min;
  doom       — норму уже не закрыть: честно сказать и показать лестницу
               («доработай до 6 ч — 80 %, до 7 ч — 60 %»);
  late_start — день не начат, норма в остаток суток не влезает: сколько
               можно спасти доработкой (мягче пропуска).

Проверяется чистая функция evaluate() и живой демон Пульса: события
predict в журнале, статус для агента, попадание в вечерний отчёт и
в данные судьи, напоминания doom, выключение предсказателем.

Запуск:  python3 tests/test_predictor.py
"""
import json
import os
import shutil
import sys
import tempfile
from datetime import datetime, timedelta, timezone

TMP = tempfile.mkdtemp(prefix="hranitel-predict-")
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, ".."))
CORE = os.path.join(REPO, "core")
TODAY = "2026-03-02"

os.environ.update({
    "HRANITEL_STATE_DIR": os.path.join(TMP, "state"),
    "HRANITEL_JOURNAL_DIR": os.path.join(TMP, "journal"),
    "HRANITEL_CONF": os.path.join(TMP, "hranitel.conf"),
    "HRANITEL_HOME": os.path.join(TMP, "home"),
    "HRANITEL_LOG_DIR": os.path.join(TMP, "logs"),
    "HRANITEL_DRY_RUN": "1",
    "HRANITEL_WIPE_DRY": "1",
    "HRANITEL_EMULATION": "1",
    "HRANITEL_CORE_DIR": CORE,
    "HRANITEL_TEST_TODAY": TODAY,
})
os.makedirs(os.path.join(TMP, "home"), exist_ok=True)
os.makedirs(os.path.join(TMP, "journal"), exist_ok=True)
with open(os.environ["HRANITEL_CONF"], "w", encoding="utf-8") as f:
    f.write("")
sys.path.insert(0, CORE)

import rules                                     # noqa: E402
import predict                                   # noqa: E402
import cycle as cal                              # noqa: E402
from common import STATE_PATH, PULSE_LOG, save_json  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, extra=""):
    if cond:
        PASSED.append(name)
        print(f"  ОК    {name}")
    else:
        FAILED.append(name)
        print(f"  ПАДА  {name}  {extra}")


D0 = datetime(2026, 3, 2, tzinfo=timezone.utc)
END = datetime(2026, 3, 2, 23, 59, 59, tzinfo=timezone.utc)
RU = rules.rules()


def at(h, m=0):
    return D0 + timedelta(hours=h, minutes=m)


print("[1] Чистая функция: уровни и сообщения")
day = {"kind": "normal", "state": "none", "work_s": 0, "last_wall": None}
ev = predict.evaluate(day, at(15), END, RU, day_type="work")
check("15:00 не начат: норма ещё влезает — тихо", ev is None, ev)
ev = predict.evaluate(day, at(17), END, RU, day_type="work")
check("17:00 не начат: late_start", ev and ev["level"] == "late_start", ev)
check("late_start советует лестницу (6 ч — 80 %)",
      ev and "80" in ev["message"] and "6" in ev["message"], ev)
ev = predict.evaluate(day, at(22), END, RU, day_type="work")
check("22:00: даже 6 ч не набрать — честно про пропуск",
      ev and "пропуск" in ev["message"], ev)
ev = predict.evaluate(day, at(17), END, RU, day_type="rest")
check("выходной — предсказывать нечего", ev is None, ev)
ev = predict.evaluate({"kind": "voluntary", "state": "none", "work_s": 0,
                       "last_wall": None}, at(17), END, RU, day_type="work")
check("добровольный день (kind=voluntary) — тихо", ev is None, ev)

# работа: риск
day = {"kind": "normal", "state": "work", "work_s": 0.5 * 3600,
       "last_wall": None}
ev = predict.evaluate(day, at(15, 44), END, RU, day_type="work")
check("15:44 при 0.5 ч: запас ~46 мин — риска ещё нет",
      ev is None or ev["level"] != "risk", ev)
ev = predict.evaluate(day, at(15, 45), END, RU, day_type="work")
check("15:45: запас ~45 мин < порога — РИСК",
      ev and ev["level"] == "risk" and "запас" in ev["message"].lower(), ev)
# работа: обречённость
day = {"kind": "normal", "state": "work", "work_s": 6 * 3600,
       "last_wall": None}
ev = predict.evaluate(day, at(22, 55), END, RU, day_type="work")
check("22:55 при 6 ч: DOOM (нужно 2 ч, есть 64 мин)",
      ev and ev["level"] == "doom", ev)
check("doom ведёт к лестнице (до 7 ч — 60 %)",
      ev and "60" in ev["message"], ev)
day = {"kind": "normal", "state": "work", "work_s": 6 * 3600,
       "last_wall": None}
ev = predict.evaluate(day, at(23, 30), END, RU, day_type="work")
check("23:30 при 6 ч: даже 7 ч не выйдет — без лестницы в совете",
      ev and ev["level"] == "doom" and "60" not in ev["message"], ev)
day = {"kind": "normal", "state": "work", "work_s": 7.4 * 3600,
       "last_wall": None}
ev = predict.evaluate(day, at(23, 30), END, RU, day_type="work")
check("7.4 ч на 23:30: DOOM, подсказка «уже есть»",
      ev and ev["level"] == "doom" and "уже есть" in ev["message"], ev)
day = {"kind": "normal", "state": "work", "work_s": 8 * 3600,
       "last_wall": None}
ev = predict.evaluate(day, at(20), END, RU, day_type="work")
check("норма закрыта — тишина (ok)", ev and ev["level"] == "ok", ev)
day = {"kind": "normal", "state": "closed", "work_s": 3 * 3600,
       "last_wall": None}
ev = predict.evaluate(day, at(22), END, RU, day_type="work")
check("день закрыт — предсказаний нет", ev is None, ev)
# выключен конфигом
ru_off = dict(RU)
ru_off["predictor"] = "off"
day = {"kind": "normal", "state": "none", "work_s": 0, "last_wall": None}
check("predictor=off — полная тишина",
      predict.evaluate(day, at(22), END, ru_off, day_type="work") is None)

print("\n[2] Живой демон: события, статус, напоминания")

import importlib.util                           # noqa: E402
_spec = importlib.util.spec_from_file_location(
    "pulse_core", os.path.join(CORE, "pulse-core.py"))
pulse_core = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(pulse_core)
pulse_core.TEST_MONO = None


def vset(dt):
    pulse_core.TEST_NOW = dt.isoformat()
    pulse_core.TEST_MONO = dt.timestamp()
    os.environ["HRANITEL_TEST_NOW"] = dt.isoformat()
    os.environ["HRANITEL_TEST_TODAY"] = dt.date().isoformat()


save_json(STATE_PATH, {
    "year_start": TODAY, "cycle_anchor": TODAY,
    "schedule": {"work_days": 4, "rest_days": 1},
    "loss_budget_minutes": 30, "xp_norm": 4.0, "xp_skip": 4.0,
    "skips_year": 0, "fails_year": 0, "worked_days_total": 0,
    "work_days_on_schedule": 0, "vacation_balance": 0,
    "vacation_days_taken": 0, "strict_work_days_left": 0,
    "penalty_work_days_left": 0, "penalty_active_date": None,
    "appeals_used": 0, "appeals_log": [],
})


def predict_events():
    out = []
    try:
        with open(PULSE_LOG, encoding="utf-8") as f:
            for line in f:
                try:
                    ev = json.loads(line)
                except ValueError:
                    continue
                if ev.get("type") == "predict":
                    out.append(ev)
    except OSError:
        pass
    return out


# сценарий: 09:00 старт, 3 часа работы, в 12:00 ушёл в перерыв
# и не вернулся. Норма 8 ч, останется 5 ч — с ~19:00 день обречён.
vset(at(9))
pulse = pulse_core.Pulse()
pulse.tick()
check("день начат", pulse.handle({"cmd": "start_day"}).get("ok") is True)
vset(at(12))
pulse.tick()
pulse.handle({"cmd": "break"})          # закрыл 3 часа работы событием
for hour in range(13, 24):
    vset(at(hour))
    pulse.tick()
evs = predict_events()
check("предсказания попали в журнал Пульса", len(evs) >= 1, len(evs))
dooms = [e for e in evs if e.get("level") == "doom"]
check("уровень doom записан (день обречён с ~19:00)", len(dooms) >= 1,
      [e.get("level") for e in evs])
check("напоминания повторялись (predict_remind_min=60)",
      len(dooms) >= 3, len(dooms))
if evs:
    check("события содержат уровень и текст",
          all(e.get("level") and e.get("message") for e in evs), evs[:1])
st = pulse.status()
pr = st.get("predict") or {}
check("статус отдаёт предсказание агенту",
      pr.get("level") == "doom" and pr.get("notice_id", 0) >= 1
      and pr.get("message"), pr)
# закрытие дня гасит предсказания
vset(at(23, 30))
pulse.handle({"cmd": "close_day"})
vset(at(23, 55))
pulse.tick()
check("после закрытия дня предсказаний в статусе нет",
      not (pulse.status().get("predict") or {}).get("level"))

print("\n[3] Предсказания видны вечеру: отчёт и данные судьи")
import report                                    # noqa: E402
rep = report.build(TODAY)
m = rep["metrics"]
check("метрики отчёта содержат предсказания",
      len(m.get("predicts") or []) >= 1, m.get("predicts"))
import judge                                     # noqa: E402
payload = judge._verdict_payload(m)
check("судья видит предупреждения дня",
      len(payload.get("predict_warnings") or []) >= 1, payload)
md = open(os.path.join(TMP, "journal", f"{TODAY}.md"),
          encoding="utf-8").read()
check("журнал дня упоминает предсказания",
      "Предупреждения дня" in md or "предсказан" in md, md[-300:])

print("\n[4] Выключение предсказателем конфигом (живой демон)")
with open(os.environ["HRANITEL_CONF"], "w", encoding="utf-8") as f:
    f.write("predictor = off\n")
TODAY3 = "2026-03-04"
os.environ["HRANITEL_TEST_TODAY"] = TODAY3
vset(datetime(2026, 3, 4, 22, tzinfo=timezone.utc))
pulse3 = pulse_core.Pulse()
pulse3.tick()
before = len(predict_events())
vset(datetime(2026, 3, 4, 23, 30, tzinfo=timezone.utc))
pulse3.tick()
after = len(predict_events())
check("predictor=off — новых событий нет", before == after,
      (before, after))

shutil.rmtree(TMP, ignore_errors=True)
print("\n" + "=" * 60)
print(f"ИТОГО: {len(PASSED)} ОК, {len(FAILED)} ПАДА")
if FAILED:
    print("ПРОВАЛЕНЫ:")
    for f in FAILED:
        print(f"  - {f}")
    sys.exit(1)
print("ВСЕ ТЕСТЫ ПРОЙДЕНЫ")
