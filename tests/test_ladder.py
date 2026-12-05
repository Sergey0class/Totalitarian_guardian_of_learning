#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Лестница доработки (К-2, v1.5.0) — решение владельца:

«если поработал всего 1,2,3,4, 5 часов, то штраф полный;
6 часов успел поработать, осталось 2, потом доработал сколько успел,
наказывает на 80 %; 7 часов — на 60 %».

Проценты применяются к СПИСКАНИЮ XP (xp_fail). Звук и штрафной день
остаются полными — это каркас следующего дня, а не сумма штрафа.
Аномальные провалы (перевод часов, auditd) лестницей НЕ смягчаются.

Проверяется чистая математика лестницы и полная интеграция через
apply_verdict (как её вызывает вечерний судья).

Запуск:  python3 tests/test_ladder.py
"""
import json
import os
import shutil
import sys
import tempfile
from datetime import datetime, timedelta, timezone

TMP = tempfile.mkdtemp(prefix="hranitel-ladder-")
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, ".."))
CORE = os.path.join(REPO, "core")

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
})
os.makedirs(os.path.join(TMP, "home"), exist_ok=True)
os.makedirs(os.path.join(TMP, "journal"), exist_ok=True)
with open(os.environ["HRANITEL_CONF"], "w", encoding="utf-8") as f:
    f.write("")
sys.path.insert(0, CORE)

import rules                                     # noqa: E402
import punish                                    # noqa: E402
from common import STATE_PATH, JOURNAL_DIR, save_json  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, extra=""):
    if cond:
        PASSED.append(name)
        print(f"  ОК    {name}")
    else:
        FAILED.append(name)
        print(f"  ПАДА  {name}  {extra}")


D0 = datetime(2026, 3, 2, tzinfo=timezone.utc).date()


def fresh_state(xp_norm=4.0, strict=0):
    st = {
        "year_start": str(D0), "cycle_anchor": str(D0),
        "schedule": {"work_days": 7, "rest_days": 0},   # все дни рабочие
        "loss_budget_minutes": 30,
        "xp_norm": xp_norm, "xp_skip": 4.0,
        "skips_year": 0, "fails_year": 0,
        "worked_days_total": 0, "work_days_on_schedule": 0,
        "vacation_balance": 0, "vacation_days_taken": 0,
        "strict_work_days_left": strict,
        "penalty_work_days_left": 0, "penalty_active_date": None,
        "appeals_used": 2, "appeals_log": [],   # квота исчерпана: без
        #                                       # отложенного финала
    }
    save_json(STATE_PATH, st)
    return st


def write_report(date_s, work_s, loss_s=0, budget_min=30):
    """Отчёт дня, как его собирает вечер (нужен лестнице для часов)."""
    with open(os.path.join(JOURNAL_DIR, f"{date_s}.json"), "w",
              encoding="utf-8") as f:
        json.dump({"metrics": {
            "date": date_s, "day_kind": "normal", "state": "closed",
            "norm_s": 28800, "work_s": work_s, "break_s": 0,
            "loss_s": loss_s, "loss_reasons": {"afk": 0, "captcha": 0},
            "loss_budget_s": budget_min * 60,
        }, "pages": []}, f, ensure_ascii=False)


print("[1] Математика лестницы (заводские 6:80, 7:60)")
ru = rules.rules()
for hours, pct in [(0, 100), (1, 100), (5, 100), (5.98, 100),
                   (6, 80), (6.5, 80), (6.99, 80), (7, 60), (7.5, 60),
                   (7.99, 60)]:
    check(f"{hours:g} ч → {pct} % штрафа",
          rules.ladder_percent(hours * 3600, ru) == pct)

print("\n[2] Интеграция: apply_verdict списывает по лестнице")
cases = [
    (5 * 3600 + 59 * 60, 100, 3.5),     # 5:59 — полный
    (6 * 3600, 80, 3.6),                # 6:00 — 80 %
    (6 * 3600 + 59 * 60, 80, 3.6),
    (7 * 3600, 60, 3.7),                # 7:00 — 60 %
    (2 * 3600, 100, 3.5),               # краткий день — полный
]
for i, (work_s, pct, xp_after) in enumerate(cases):
    date_s = str(D0 + timedelta(days=i))
    fresh_state()
    write_report(date_s, work_s)
    res = punish.apply_verdict(date_s, "FAIL", work_s=work_s)
    st = json.load(open(STATE_PATH, encoding="utf-8"))
    check(f"день {i + 1}: {work_s / 3600:.2f} ч → −{round(0.5 * pct / 100, 2)} "
          f"XP (лестница {pct} %)",
          abs(st["xp_norm"] - xp_after) < 0.011
          and res.get("wiped") is not None or (st["xp_norm"] == xp_after),
          (st["xp_norm"], res))
    det = (st.get("punish_detail") or {}).get(date_s) or {}
    check(f"день {i + 1}: детали для апелляции записаны "
          f"(ladder_pct={pct})",
          det.get("ladder_pct") == pct and det.get("xp_delta")
          == -round(0.5 * pct / 100, 2), det)

print("\n[3] Звуку и штрафному дню лестница проценты НЕ режет")
fresh_state()
date_s = str(D0)
write_report(date_s, 7.5 * 3600)                 # 60 %
punish.apply_verdict(date_s, "FAIL", work_s=7.5 * 3600)
st = json.load(open(STATE_PATH, encoding="utf-8"))
check("XP списан на 60 % (3.7)", abs(st["xp_norm"] - 3.7) < 0.011,
      st["xp_norm"])
check("звук выключен ПОЛНОСТЬЮ на 24 ч",
      st.get("sound_off_until") is not None)
check("штрафной день назначен (полный)",
      st.get("penalty_work_days_left") == 1)

print("\n[4] Провал по ПОТЕРЯМ при закрытой норме — лучшая ступень")
fresh_state()
date_s = str(D0)
write_report(date_s, 8.5 * 3600, loss_s=45 * 60)   # работа есть, потери выше
punish.apply_verdict(date_s, "FAIL", work_s=8.5 * 3600, ladder_ok=True)
st = json.load(open(STATE_PATH, encoding="utf-8"))
check("8.5 ч работы, провал по потерям → 60 % (−0.3)",
      abs(st["xp_norm"] - 3.7) < 0.011, st["xp_norm"])

print("\n[5] Аномальный провал (перевод часов) — лестница выключена")
fresh_state()
date_s = str(D0)
write_report(date_s, 7.5 * 3600)
punish.apply_verdict(date_s, "FAIL", work_s=7.5 * 3600, ladder_ok=False)
st = json.load(open(STATE_PATH, encoding="utf-8"))
check("ladder_ok=False → полный штраф −0.5",
      abs(st["xp_norm"] - 3.5) < 0.011, st["xp_norm"])

print("\n[6] Кастомный xp_fail и кастомная лестница из правил")
with open(os.environ["HRANITEL_CONF"], "w", encoding="utf-8") as f:
    f.write("xp_fail = 1.0\npenalty_ladder = 5:50\n")
fresh_state()
date_s = str(D0)
write_report(date_s, 5 * 3600)
punish.apply_verdict(date_s, "FAIL", work_s=5 * 3600)
st = json.load(open(STATE_PATH, encoding="utf-8"))
check("xp_fail=1.0, от 5 ч — 50 % → −0.5",
      abs(st["xp_norm"] - 3.5) < 0.011, st["xp_norm"])

print("\n[7] Часы берутся из отчёта дня, если напрямую не переданы")
with open(os.environ["HRANITEL_CONF"], "w", encoding="utf-8") as f:
    f.write("")
fresh_state()
date_s = str(D0)
write_report(date_s, 6.5 * 3600)                  # 80 %
punish.apply_verdict(date_s, "FAIL")              # work_s не передан
st = json.load(open(STATE_PATH, encoding="utf-8"))
check("без work_s лестница взяла 6.5 ч из отчёта → −0.4",
      abs(st["xp_norm"] - 3.6) < 0.011, st["xp_norm"])

print("\n[8] Лестница на ШТРАФНОМ дне тоже работает")
fresh_state()
date_s = str(D0)
write_report(date_s, 6.2 * 3600, budget_min=0)    # штрафной день: люфт 0
punish.apply_verdict(date_s, "FAIL", work_s=6.2 * 3600)
st = json.load(open(STATE_PATH, encoding="utf-8"))
check("провал штрафного дня с 6.2 ч → 80 % (−0.4)",
      abs(st["xp_norm"] - 3.6) < 0.011, st["xp_norm"])

shutil.rmtree(TMP, ignore_errors=True)
print("\n" + "=" * 60)
print(f"ИТОГО: {len(PASSED)} ОК, {len(FAILED)} ПАДА")
if FAILED:
    print("ПРОВАЛЕНЫ:")
    for f in FAILED:
        print(f"  - {f}")
    sys.exit(1)
print("ВСЕ ТЕСТЫ ПРОЙДЕНЫ")
