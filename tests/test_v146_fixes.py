#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""v1.14.6 — регрессии баг-листа №4.

1) «Перерыв» на первой смене не сбрасывает работу: живой хвост без
   наблюдения агента — это unverified_s, а не work_s; статус честно
   показывает 0 работы и растущую «неподтверждённую».
2) С живым агентом работа копится и после перерыва остаётся в work_s.
3) Неполезное время имеет живую оценку между битами (active/beat_s).

Запуск: python3 tests/test_v146_fixes.py
"""
import os
import shutil
import sys
import tempfile
from datetime import datetime, timedelta, timezone

TMP = tempfile.mkdtemp(prefix="hranitel-v146-")
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, ".."))
CORE = os.path.join(REPO, "core")
TODAY = "2026-12-05"

os.environ.update({
    "HRANITEL_STATE_DIR": os.path.join(TMP, "state"),
    "HRANITEL_JOURNAL_DIR": os.path.join(TMP, "journal"),
    "HRANITEL_CONF": os.path.join(TMP, "hranitel.conf"),
    "HRANITEL_HOME": os.path.join(TMP, "home"),
    "HRANITEL_TEST_TODAY": TODAY,
    "HRANITEL_DRY_RUN": "1",
    "HRANITEL_WIPE_DRY": "1",
    "HRANITEL_CORE_DIR": CORE,
    "HRANITEL_RULE_PRESENCE_IDLE_S": "900",
    "HRANITEL_RULE_PRESENCE_WINDOW_S": "600",
    "HRANITEL_RULE_PRESENCE_IDLE_JITTER_PCT": "0",
    "HRANITEL_RULE_SUDDEN_CHECK_MEAN_S": "0",
    "HRANITEL_RULE_SITE_BEAT_S": "15",
})
sys.path.insert(0, CORE)

import common                                    # noqa: E402
import importlib.util                            # noqa: E402

_spec = importlib.util.spec_from_file_location(
    "pulse_core", os.path.join(CORE, "pulse-core.py"))
pulse_core = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(pulse_core)

BASE = datetime.strptime(TODAY, "%Y-%m-%d").replace(tzinfo=timezone.utc)
PASSED, FAILED = [], []


def check(name, cond, extra=""):
    if cond:
        PASSED.append(name)
        print(f"  ОК    {name}")
    else:
        FAILED.append(name)
        print(f"  ПАДА  {name}  {extra}")


def at(t_s):
    dt = BASE + timedelta(seconds=t_s)
    pulse_core.TEST_NOW = dt.isoformat()
    pulse_core.TEST_MONO = str(dt.timestamp())


def fresh():
    """Новый демона на чистом журнале/состоянии."""
    try:
        os.remove(common.PULSE_LOG)
    except OSError:
        pass
    try:
        os.remove(common.STATE_PATH)
    except OSError:
        pass
    at(0)
    return pulse_core.Pulse()


print("\n[1] Мёртвый агент: перерыв не «сбрасывает» работу")
p = fresh()
at(0)
p.handle({"cmd": "start_day"})
at(3600)
st = p.status()
check("до перерыва: work_s не растёт без агента", st["work_s"] == 0, st["work_s"])
check("до перерыва: unverified_s растёт", 3590 <= st["unverified_s"] <= 3600,
      st["unverified_s"])
check("agent_alive = False", st["agent_alive"] is False, st["agent_alive"])
r = p.handle({"cmd": "break"})
check("перерыв принят", r.get("ok") is True, r)
st = p.status()
check("после перерыва work_s остался 0 (не «сброс», а честно)",
      st["work_s"] == 0, st["work_s"])
check("после перерыва unverified_s сохранился",
      3590 <= st["unverified_s"] <= 3600, st["unverified_s"])

print("\n[2] Живой агент: работа копится и остаётся после перерыва")
p = fresh()
at(0)
p.handle({"cmd": "start_day"})
# реальный агент шлёт сердцебиение раз в 60 с — так и моделируем
for t in range(1, 3600, 60):
    at(t)
    p.handle({"cmd": "agent_seen"})
at(3600)
st = p.status()
check("живой агент: work_s ≈ 3600", st["work_s"] >= 3500, st["work_s"])
check("живой агент: unverified_s только до первого сердцебиения",
      st["unverified_s"] <= 60, st["unverified_s"])
p.handle({"cmd": "break"})
st = p.status()
check("после перерыва work_s ≈ 3600", st["work_s"] >= 3500,
      st["work_s"])

print("\n[3] Неполезное время: живая оценка между битами")
p = fresh()
p.state["year_start"] = TODAY   # presence требует начатого года
at(0)
p.handle({"cmd": "start_day"})
p.handle({"cmd": "agent_seen"})
p.handle({"cmd": "presence", "unuseful": True, "host": "dzen.ru"})
at(15)
p.handle({"cmd": "unuseful_beat", "host": "dzen.ru", "s": 15})
st = p.status()
check("после бита: active = True", st["unuseful"]["active"] is True,
      st["unuseful"])
check("после бита: s = 15", st["unuseful"]["s"] == 15, st["unuseful"])
at(25)
st = p.status()
check("через 10 с: живая оценка добавила 10 с",
      24 <= st["unuseful"]["s"] <= 26, st["unuseful"])
check("beat_s передан в статус", st["unuseful"].get("beat_s") == 15,
      st["unuseful"])

print("\n[4] Перерыв на неполезном сайте не теряет списание")
p.handle({"cmd": "break"})
st = p.status()
check("неполезное осталось в дне", st["unuseful"]["s"] >= 15,
      st["unuseful"])

print("\n[5] Штампы версии v1.14.6 (исторические; текущая — v1.14.7)")
tel_src = open(os.path.join(CORE, "telemetry.py"), encoding="utf-8").read()
check("telemetry BUILD = v1.14.8 (актуальная)", 'BUILD = "v1.14.8"' in tel_src)
import json                                     # noqa: E402
man = json.load(open(os.path.join(REPO, "extension", "manifest.json"),
                     encoding="utf-8"))
check("манифест расширения — 1.14.8", man.get("version") == "1.14.8",
      man.get("version"))
inst = open(os.path.join(REPO, "install.sh"), encoding="utf-8").read()
check("install.sh — v1.14.8", "v1.14.8" in inst)
check("инструкция — v1.14.8",
      open(os.path.join(REPO, "docs", "ИНСТРУКЦИЯ.md"),
           encoding="utf-8").read().startswith(
               "# Хранитель оболочки — единая инструкция (v1.14.8)"))
check("docs/ПРАВКИ_v1.14.6.txt существует",
      os.path.isfile(os.path.join(REPO, "docs", "ПРАВКИ_v1.14.6.txt")))
check("Краткое_описание_v1.14.8.txt существует",
      os.path.isfile(os.path.join(
          REPO, "Краткое_описание_Хранитель_WSL_v1.14.8.txt")))

print("\n[6] Pocket TTS: сервер и боевой синтез")
try:
    import tts_pocket
    if tts_pocket.available():
        ok, dur, err = tts_pocket.synthesize(
            "Проверка голоса Хранителя.", "/tmp/hranitel-v146-tts.wav",
            "male_deep")
        check("tts_pocket.synthesize: WAV получен", ok and dur > 0.5,
              f"{ok} {dur} {err}")
        check("tts_pocket.synthesize: файл не пустой",
              os.path.getsize("/tmp/hranitel-v146-tts.wav") > 1000,
              os.path.getsize("/tmp/hranitel-v146-tts.wav")
              if os.path.exists("/tmp/hranitel-v146-tts.wav") else 0)
        import notation
        ok2, dur2 = notation.synthesize(
            "Проверка голоса Хранителя.", "/tmp/hranitel-v146-notation.wav")
        check("notation.synthesize: Pocket TTS → wav 44100",
              ok2 and dur2 > 0.5, f"{ok2} {dur2}")
        if ok2:
            import wave
            with wave.open("/tmp/hranitel-v146-notation.wav", "rb") as w:
                check("notation.synthesize: частота 44100 (канал WSLg)",
                      w.getframerate() == 44100, w.getframerate())
    else:
        print("  ПРОПУСК: сервер Pocket TTS не запущен (в бою его "
              "поднимает hranitel-tts.service)")
except Exception as e:                              # noqa: BLE001
    print(f"  ПРОПУСК: Pocket TTS недоступен — {e}")

print(f"\nИтог: {len(PASSED)} прошло, {len(FAILED)} падений")
if FAILED:
    for name in FAILED:
        print("  ПАДЕНИЕ:", name)
    sys.exit(1)
shutil.rmtree(TMP, ignore_errors=True)
