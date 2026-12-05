#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""v1.14.8 — регрессии баг-репорта №3 от 2026-12-05.

Сюжет: доктор через минуту после загрузки WSL кричал «нотации:
сервер Pocket TTS не отвечает», хотя служба жива и грузит модель
(порт привязывается ПОСЛЕ загрузки модели — до ~10 мин).

Проверяется: различение состояний доктором (CLI-код и панель),
tts-test с ожиданием, _spawn не дублирует процесс при живой службе,
CLI «год не начат» — не ПАДА, штампы v1.14.8.
"""
import json
import os
import subprocess
import sys
import tempfile
import time

TMP = tempfile.mkdtemp(prefix="hranitel-v148-")
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, ".."))
CORE = os.path.join(REPO, "core")

os.environ.update({
    "HRANITEL_STATE_DIR": os.path.join(TMP, "state"),
    "HRANITEL_JOURNAL_DIR": os.path.join(TMP, "journal"),
    "HRANITEL_CONF": os.path.join(TMP, "hranitel.conf"),
    "HRANITEL_HOME": os.path.join(TMP, "home"),
    "HRANITEL_PAGES_DB": os.path.join(TMP, "pages.db"),
    "HRANITEL_LOG_DIR": os.path.join(TMP, "logs"),
    "HRANITEL_AGENT_LOG_DIR": os.path.join(TMP, "logs"),
    "HRANITEL_SOUNDS_DIR": os.path.join(REPO, "sounds"),
    "HRANITEL_EMULATION": "1",
    "HRANITEL_LOCAL_JUDGE": "1",
    "HRANITEL_DRY_RUN": "1",
    "HRANITEL_WIPE_DRY": "1",
    "HRANITEL_CORE_DIR": CORE,
})
sys.path.insert(0, CORE)

import tts_pocket                               # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, extra=""):
    if cond:
        PASSED.append(name)
        print(f"  ОК    {name}")
    else:
        FAILED.append(name)
        print(f"  ПАДА  {name}  {extra}")


print("=" * 72)
print("БАГ-РЕПОРТ №3 2026-12-05 — v1.14.8 (ЧЕСТНЫЙ ДОКТОР ПОДНИМАЮЩЕГОСЯ TTS)")
print("=" * 72)

# ------------------------------------------- [1] tts_pocket: состояния
print("\n[1] tts_pocket.service_state / journal_tail — контракты")

st = tts_pocket.service_state()
check("service_state() возвращает строку-состояние",
      st in ("active", "activating", "failed", "inactive", "unknown"), st)
check("в песочнице без systemd — 'unknown'", st == "unknown", st)
check("journal_tail() — строка (best-effort), не роняет",
      isinstance(tts_pocket.journal_tail(3), str))

# _spawn: при живой systemd-службе НЕ поднимает второй процесс —
# подменяем service_state на 'active' и health на None: _spawn
# должен УЙТИ В ОЖИДАНИЕ, а не Popen. Рвём ожидание коротким таймаутом.
_real_state = tts_pocket.service_state
_real_health = tts_pocket._health
t_call = {"n": 0}


def fake_state():
    t_call["n"] += 1
    return "active"


tts_pocket.service_state = fake_state
tts_pocket._health = lambda timeout=1.5: None
_spawned = {"yes": False}
_real_popen = subprocess.Popen


def guard_popen(*a, **kw):
    _spawned["yes"] = True
    raise OSError("Popen не должен вызываться при живой службе")


subprocess.Popen = guard_popen
try:
    # укорачиваем окно ожидания: подменяем time.time/sleep
    _real_time, _real_sleep = tts_pocket.time.time, tts_pocket.time.sleep
    clock = {"t": 0.0}
    tts_pocket.time.time = lambda: clock["t"]
    tts_pocket.time.sleep = lambda s: clock.__setitem__("t", clock["t"] + s + 60)
    ok_spawn = tts_pocket._spawn()
    check("_spawn при active-службе: ждёт, не плодит процесс",
          ok_spawn is False and not _spawned["yes"],
          f"ok={ok_spawn} popen={_spawned['yes']}")
    tts_pocket.time.time, tts_pocket.time.sleep = _real_time, _real_sleep
finally:
    subprocess.Popen = _real_popen
    tts_pocket.service_state = _real_state
    tts_pocket._health = _real_health

# проверка вызвалась именно service_state (а не слепой Popen)
check("_spawn спросил состояние службы (service_state)", t_call["n"] >= 1)

# --------------------------------- [2] панель: состояния строки TTS
print("\n[2] Панель диагностики: состояния проверки «Нотации (Pocket TTS)»")

import ui_server                              # noqa: E402


def tts_check_with(state, health_ok, tail=""):
    """Собрать payload с подменённым tts_pocket → строка TTS."""
    tts_pocket.service_state = lambda: state
    tts_pocket.journal_tail = lambda lines=4: tail
    if health_ok:
        tts_pocket._health = lambda timeout=1.5: {"ok": True}
    else:
        tts_pocket._health = lambda timeout=1.5: None
    try:
        d = ui_server._build_doctor_payload().get("checks") or []
        return next((c for c in d if "Pocket TTS" in c.get("name", "")), None)
    finally:
        tts_pocket.service_state = _real_state
        tts_pocket.journal_tail = lambda lines=4: tts_pocket._journal_tail_real(lines)
        tts_pocket._health = _real_health


tts_pocket._journal_tail_real = tts_pocket.journal_tail

c = tts_check_with("active", health_ok=True)
check("готовый сервер — ok=True", c and c["ok"] is True, c)
c = tts_check_with("active", health_ok=False)
check("active + нет health → ЗЕЛЁНАЯ «грузит модель»",
      c is not None and c["ok"] is True and "грузит модель" in c["detail"], c)
check("...и подсказка про повтор/журнал",
      c is not None and "Повторите" in (c.get("hint") or ""), c)
c = tts_check_with("activating", health_ok=False, tail="Errno 28 No space left")
check("activating → ПАДА «перезапускается/падает»",
      c is not None and c["ok"] is False and "перезапускается" in c["detail"], c)
check("...хвост журнала в подсказке",
      c is not None and "No space left" in (c.get("hint") or ""), c)
c = tts_check_with("failed", health_ok=False)
check("failed → ПАДА", c is not None and c["ok"] is False, c)
c = tts_check_with("inactive", health_ok=False)
check("inactive → ПАДА «выключена» + enable",
      c is not None and c["ok"] is False and "enable --now" in (c.get("hint") or ""), c)
c = tts_check_with("unknown", health_ok=False)
check("unknown → прежняя формулировка «не отвечает»",
      c is not None and c["ok"] is False and "не отвечает" in c["detail"], c)

# ----------------------- [3] CLI: код доктора и tts-test (статический паритет)
print("\n[3] CLI-доктор и tts-test — паритет логики (исходник)")

cli = open(os.path.join(REPO, "bin", "hranitel"), encoding="utf-8").read()
check("CLI-доктор: различает «грузит модель» (не ПАДА)",
      "грузит модель" in cli and 'state == "active"' in cli)
check("CLI-доктор: хвост журнала при падении",
      "journal_tail" in cli and "перезапускается/падает" in cli)
check("CLI-доктор: «год не начат» — не ПАДА (паритет с панелью)",
      "год не начат (до hranitel init — это нормально)" in cli
      and 'bad("Пульс: год не начат"' not in cli)
check("CLI-доктор: AW-подсказка различает состояния",
      "WSL только " in cli and "hranitel-aw падает/перезапускается" in cli)
check("tts-test: ждёт модель до 10 мин",
      "жду до 10 мин" in cli and "journal_tail(15)" in cli)
check("tts_pocket: systemd-aware _spawn (не дублирует процесс)",
      'state in ("active", "activating", "failed")' in open(
          os.path.join(CORE, "tts_pocket.py"), encoding="utf-8").read())

# -------------------------------------------- [4] штампы версии v1.14.8
print("\n[4] Штампы версии v1.14.8")
tel_src = open(os.path.join(CORE, "telemetry.py"), encoding="utf-8").read()
check("telemetry BUILD = v1.14.8", 'BUILD = "v1.14.8"' in tel_src)
man = json.load(open(os.path.join(REPO, "extension", "manifest.json"),
                     encoding="utf-8"))
check("манифест расширения — 1.14.8", man.get("version") == "1.14.8",
      man.get("version"))
inst = open(os.path.join(REPO, "install.sh"), encoding="utf-8").read()
check("install.sh — v1.14.8", "v1.14.8" in inst)
check("docs/ПРАВКИ_v1.14.8.txt существует",
      os.path.isfile(os.path.join(REPO, "docs", "ПРАВКИ_v1.14.8.txt")))
check("Краткое_описание_v1.14.8.txt существует",
      os.path.isfile(os.path.join(
          REPO, "Краткое_описание_Хранитель_WSL_v1.14.8.txt")))
instr = open(os.path.join(REPO, "docs", "ИНСТРУКЦИЯ.md"),
             encoding="utf-8").read()
check("ИНСТРУКЦИЯ: памятка «после загрузки WSL модель грузится до ~10 минут»",
      "После каждой загрузки WSL модель грузится" in instr)

# ---------------------------------------------------------------- итог
print("=" * 72)
print(f"ИТОГ: {len(PASSED)} OK, {len(FAILED)} ПАДА")
if FAILED:
    print("ПАДА:")
    for n in FAILED:
        print("  -", n)
print("=" * 72)
sys.exit(1 if FAILED else 0)
