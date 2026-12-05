#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Тесты списания неполезного времени (daylog + судья + лестница).

v1.8.0: время на сайтах, размеченных «не полезным», вычитается из
зачёта смены. Проверяем:
  - биты видимой вкладки копятся в unuseful_s/unuseful_hosts ТОЛЬКО
    в состоянии работы;
  - вердикт FAIL-ит по ЧИСТОЙ работе (work_s − unuseful_s), а не по
    таймеру;
  - лестница доработки считает ту же чистую величину;
  - потолок на один бит;
  - биты вне смены (до старта, в перерыве) не списываются.

Запуск:  python3 tests/test_unuseful.py — автономный офлайн-суит
(итог — в последней строке вывода).
"""
import os
import sys
import tempfile
from datetime import datetime, timedelta, timezone

ROOT = tempfile.mkdtemp(prefix="hranitel-unuseful-")
os.environ["HRANITEL_STATE_DIR"] = os.path.join(ROOT, "state")
os.environ["HRANITEL_JOURNAL_DIR"] = os.path.join(ROOT, "journal")
os.environ["HRANITEL_CONF"] = os.path.join(ROOT, "hranitel.conf")
os.environ["HRANITEL_PAGES_DB"] = os.path.join(ROOT, "pages.db")
os.environ["HRANITEL_HOME"] = ROOT
os.environ["HRANITEL_EMULATION"] = "1"
os.environ["HRANITEL_LOCAL_JUDGE"] = "1"
os.environ["HRANITEL_DRY_RUN"] = "1"
os.environ["HRANITEL_ARCHIVE_ANY_DIR"] = "1"
os.environ["HRANITEL_RULE_NORM_HOURS"] = "2"      # норма 2 часа — компактно
os.environ["HRANITEL_RULE_APPEALS_PER_YEAR"] = "0"

CORE = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "core"))
sys.path.insert(0, CORE)

import common          # noqa: E402
import judge           # noqa: E402
import report          # noqa: E402
import rules           # noqa: E402
from daylog import apply_event, new_day, replay_day  # noqa: E402

PASSED, FAILED = [], []
EVENTS = []            # журнал дня: события в порядке возникновения


def check(name, cond, extra=""):
    if cond:
        PASSED.append(name)
        print(f"  ОК    {name}")
    else:
        FAILED.append(name)
        print(f"  ПАДА  {name}  {extra}")


def ev(day, etype, wall, **kw):
    e = {"type": etype, "wall": wall.isoformat(), "mono": 0.0}
    e.update(kw)
    EVENTS.append(e)
    apply_event(day, e)


def work_chunk(day, t_from, seconds):
    """Проработать seconds секунд с живыми сердцебиениями агента
    (реальный агент шлёт их каждые 60 с; grace — 300 с)."""
    step = 120
    t = t_from
    left = seconds
    while left > 0:
        seg = min(step, left)
        ev(day, "agent_seen", t)
        t = t + timedelta(seconds=seg)
        left -= seg
    ev(day, "agent_seen", t)
    return t


def reset_pulse():
    try:
        os.remove(common.PULSE_LOG)
    except OSError:
        pass
    EVENTS.clear()


def fresh_state(date_s):
    common.save_json(common.STATE_PATH, {
        "year_start": date_s, "cycle_anchor": date_s,
        "schedule": {"work_days": 4, "rest_days": 1},
        "loss_budget_minutes": 30, "xp_norm": 4.0, "xp_skip": 4.0,
        "skips_year": 0, "fails_year": 0, "worked_days_total": 0,
        "work_days_on_schedule": 0, "vacation_balance": 0,
        "vacation_days_taken": 0, "strict_work_days_left": 0,
        "penalty_work_days_left": 0, "penalty_active_date": None,
        "appeals_used": 0, "appeals_log": [],
    })


def main():
    print("=" * 72)
    print("ТЕСТ СПИСАНИЯ НЕПОЛЕЗНОГО ВРЕМЕНИ — v1.8.0")
    print("=" * 72)
    reset_pulse()
    norm_s = rules.rules()["norm_s"]
    t0 = datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc)

    # ---------------------------------------- день с неполезным временем
    day = new_day("2026-12-01")
    ev(day, "day_start", t0, kind="normal", ver=2, day_type="work")
    ev(day, "agent_seen", t0)
    # 30 минут чистой работы (сердцебиения — как реальный агент)
    t1 = work_chunk(day, t0, 1800)
    # 10 минут на «неполезном» сайте: биты по 60 с, агент жив
    for i in range(10):
        t = t1 + timedelta(seconds=i * 60)
        ev(day, "agent_seen", t)
        ev(day, "unuseful", t, host="vk.com", section="feed", s=60)
    t_break = t1 + timedelta(minutes=10)
    check("биты в работе копятся: unuseful_s = 600 с",
          abs(day["unuseful_s"] - 600) < 1e-6, day["unuseful_s"])
    check("разбивка по сайтам: vk.com/feed = 600 с",
          abs(day["unuseful_hosts"].get("vk.com/feed", 0) - 600) < 1e-6)
    check("таймер работы: 30 мин чистой + 9 промежутков битов = 2340 с",
          abs(day["work_s"] - 2340) < 1e-6, day["work_s"])

    # ---------------------------------------- биты в перерыве
    ev(day, "break_start", t_break)
    for i in range(5):
        ev(day, "unuseful", t_break + timedelta(seconds=i * 60),
           host="vk.com", section="feed", s=60)
    check("биты в ПЕРЕРЫВЕ не списываются (unuseful_s не вырос)",
          abs(day["unuseful_s"] - 600) < 1e-6, day["unuseful_s"])

    # ---------------------------------------- возврат и потолок на бит
    t_back = t_break + timedelta(minutes=5)
    ev(day, "break_end", t_back)
    ev(day, "agent_seen", t_back)
    ev(day, "unuseful", t_back + timedelta(seconds=60),
       host="x.io", section="", s=99999)
    check("потолок на один бит: 99999 с → 300 с",
          abs(day["unuseful_hosts"].get("x.io", 0) - 300) < 1e-6,
          day["unuseful_hosts"].get("x.io"))

    # ---------------------------------------- добиваем таймер за норму
    # неполезное = 900 с; буфер 600 с: таймер уйдёт за норму,
    # а ЧИСТАЯ работа (таймер − 900) — нет
    t_after = t_back + timedelta(seconds=60)
    need = norm_s + 600 - day["work_s"]
    t_close = work_chunk(day, t_after, max(60, need))
    ev(day, "day_close", t_close, by="user")
    check("таймер работы больше нормы",
          day["work_s"] >= norm_s, f"{day['work_s']} < {norm_s}")
    clean = day["work_s"] - day["unuseful_s"]
    check("чистая работа ниже нормы (неполезное съело запас)",
          clean < norm_s, f"clean={clean}")

    # ---------------------------------------- журнал → replay → судья
    fresh_state("2026-12-01")
    for e in EVENTS:
        common.append_event(common.PULSE_LOG, e)
    day2 = replay_day("2026-12-01")
    check("replay восстанавливает unuseful_s из журнала",
          abs(day2["unuseful_s"] - day["unuseful_s"]) < 1e-6,
          f"{day2['unuseful_s']} vs {day['unuseful_s']}")

    rep = report.build("2026-12-01")
    m = rep["metrics"]
    check("отчёт дня содержит unuseful_s и clean_work_s",
          m.get("unuseful_s", 0) > 0
          and 0 < m.get("clean_work_s", 0) < m["work_s"],
          f"unuseful={m.get('unuseful_s')} clean={m.get('clean_work_s')}")

    v = judge.judge("2026-12-01", analysis=False)
    check("вердикт FAIL по ЧИСТОЙ работе (таймер больше нормы)",
          v and v["verdict"] == "FAIL",
          f"{v and v['verdict']}: {v and v.get('reason', '')[:100]}")
    check("причина упоминает списание на неполезные сайты",
          v and "неполезн" in v.get("reason", "").lower(),
          v and v.get("reason", "")[:120])

    # ---------------------------------------- тот же таймер без списания
    reset_pulse()
    fresh_state("2026-12-02")
    t0b = datetime(2026, 12, 2, 9, 0, tzinfo=timezone.utc)
    dayb = new_day("2026-12-02")
    ev(dayb, "day_start", t0b, kind="normal", ver=2, day_type="work")
    ev(dayb, "agent_seen", t0b)
    # тот же таймер, всё — чистая работа с сердцебиениями
    work_chunk(dayb, t0b, int(day["work_s"]))
    ev(dayb, "day_close", datetime.fromisoformat(EVENTS[-1]["wall"]),
       by="user")
    check("таймер дня Б равен таймеру дня А",
          abs(dayb["work_s"] - day["work_s"]) < 120,
          f"{dayb['work_s']} vs {day['work_s']}")
    for e in EVENTS:
        common.append_event(common.PULSE_LOG, e)
    # сброс применённых наказаний для новой даты
    st = common.load_json(common.STATE_PATH, default={})
    st["punish_applied"] = {}
    common.save_json(common.STATE_PATH, st)
    report.build("2026-12-02")
    vb = judge.judge("2026-12-02", analysis=False)
    check("тот же таймер БЕЗ неполезного — PASS",
          vb and vb["verdict"] == "PASS",
          f"{vb and vb['verdict']}: {vb and vb.get('reason', '')[:100]}")

    # ---------------------------------------- лестница по чистой работе
    pct_clean = rules.ladder_percent(clean)
    pct_timer = rules.ladder_percent(day["work_s"])
    check("лестница считает ЧИСТУЮ работу (штраф не смягчён списанием)",
          pct_clean >= pct_timer, f"{pct_clean} < {pct_timer}")

    # ---------------------------------------- биты вне смены
    dayc = new_day("2026-12-03")
    ev(dayc, "unuseful", datetime(2026, 12, 3, 8, 0, tzinfo=timezone.utc),
       host="vk.com", section="feed", s=60)
    check("бит ДО старта смены не списывается",
          dayc["unuseful_s"] == 0, dayc["unuseful_s"])

    print(f"\nИТОГ: {len(PASSED)} ок, {len(FAILED)} падений")
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
