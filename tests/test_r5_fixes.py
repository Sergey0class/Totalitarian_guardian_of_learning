#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Тесты финальной сборки v1.14.1 (правки раунда 5 + процессное).

Проверяет точечные P3-правки, принятые в план финальной сборки
(РОАДМАП.md §5–6, рекомендации раунда 5):
  R5-1 (P3): пиннинг source в ui_server — HTTP-канал всегда «popup»,
             тело запроса не может выдать себя за CLI; плюс запрет
             вайлдкарда из канала плашки/пульта, когда exe не разрешён
             (нет висящей плашки и совпадающего фокуса) — раньше такой
             ответ молча ставил вайлдкард «КЛАСС».
  R4-7 (P3): категории 4 app-правил (useful_apps, app_gate_timeout_s,
             app_focus_gap_s, app_ignore_classes) — вкладка «Приложения»
             вместо скрытой «other».
  R4-9 (P3): _TXN_LOCK в каталоге баз (GRUDGE_PATH), а не STATE_DIR.
  R4-10+R5-2 (P3): четыре формулировки «Неполезные сайты/приложения»
             в Web UI (3 в DashboardView + 1 в VisualSettingsView)
             и пересборка ui/ из исходников.
  R5-4 (P3): честный SKIP с rc=0 у сетевых суитов без ключа
             (test_api, test_models) — как у test_ui_e2e без Playwright.
  R5-3:      единый стамп версии v1.14.1 (глубокая сверка — test_docs).

Запуск:  python3 tests/test_r5_fixes.py
"""
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta, timezone

TMP = tempfile.mkdtemp(prefix="hranitel-r5-")
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, ".."))
CORE = os.path.join(REPO, "core")
TODAY = "2026-03-05"

os.environ.update({
    "HRANITEL_STATE_DIR": os.path.join(TMP, "state"),
    "HRANITEL_JOURNAL_DIR": os.path.join(TMP, "journal"),
    "HRANITEL_CONF": os.path.join(TMP, "hranitel.conf"),
    "HRANITEL_HOME": os.path.join(TMP, "home"),
    "HRANITEL_LOG_DIR": os.path.join(TMP, "logs"),
    "HRANITEL_AGENT_LOG_DIR": os.path.join(TMP, "logs"),
    "HRANITEL_SHARED_DIR": os.path.join(TMP, "state", "shared"),
    "HRANITEL_DRY_RUN": "1",
    "HRANITEL_WIPE_DRY": "1",
    "HRANITEL_EMULATION": "1",
    "HRANITEL_CORE_DIR": CORE,
    "HRANITEL_TEST_TODAY": TODAY,
    "HRANITEL_EVENING_BIN": "/bin/true",
    "HRANITEL_SOCKET": os.path.join(TMP, "pulse.sock"),
    "HRANITEL_PAPLAY": "/bin/true",
    "HRANITEL_SOUNDS_DIR": os.path.join(TMP, "sounds"),
    "HRANITEL_RULE_PRESENCE_IDLE_S": "300",
    "HRANITEL_RULE_APP_GATE_TIMEOUT_S": "120",
    "HRANITEL_RULE_APP_FOCUS_GAP_S": "90",
})
for d in ("state", "journal", "home", "logs"):
    os.makedirs(os.path.join(TMP, d), exist_ok=True)
os.makedirs(os.environ["HRANITEL_SOUNDS_DIR"], exist_ok=True)
for _w in ("smena_pass.wav", "smena_fail.wav", "site_loop.wav", "captcha_loop.wav"):
    open(os.path.join(os.environ["HRANITEL_SOUNDS_DIR"], _w), "wb").close()
sys.path.insert(0, CORE)

with open(os.environ["HRANITEL_CONF"], "w", encoding="utf-8") as f:
    f.write("loss_budget_minutes = 30\nuser = testuser\n")

import common                                        # noqa: E402
from common import STATE_PATH, PULSE_LOG, APP_MARKS_PATH, save_json  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, extra=""):
    if cond:
        PASSED.append(name)
        print(f"  ОК    {name}")
    else:
        FAILED.append(name)
        print(f"  ПАДА  {name}  {extra}")


def pulse_events(day=TODAY):
    return common.read_events(PULSE_LOG, day_prefix=day)


def marks():
    return common.app_marks_load()


D0 = datetime(2026, 3, 5, 10, 0, tzinfo=timezone.utc)
_spec = importlib.util.spec_from_file_location(
    "pulse_core_r5", os.path.join(CORE, "pulse-core.py"))
pulse_core = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(pulse_core)

_spec_u = importlib.util.spec_from_file_location(
    "ui_server_r5", os.path.join(CORE, "ui_server.py"))
ui = importlib.util.module_from_spec(_spec_u)
_spec_u.loader.exec_module(ui)


def at(h, m=0, s=0):
    return datetime(2026, 3, 5, h, m, s, tzinfo=timezone.utc)


def vset(dt):
    pulse_core.TEST_NOW = dt.isoformat()
    pulse_core.TEST_MONO = dt.timestamp()
    os.environ["HRANITEL_TEST_NOW"] = dt.isoformat()
    os.environ["HRANITEL_TEST_TODAY"] = dt.date().isoformat()


def open_logs():
    try:
        os.remove(PULSE_LOG)
    except OSError:
        pass


def fresh_state():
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


def src(rel):
    return open(os.path.join(REPO, rel), encoding="utf-8").read()


# ============================================================ R5-1
print("\n[R5-1] Пиннинг source: HTTP не выдаёт себя за CLI")

# --- серверно: dispatch_pulse_action не верит телу запроса
_sent = []
_orig_ask = ui._pulse_ask
ui._pulse_ask = lambda payload: _sent.append(payload) or {"ok": True}
try:
    ui.dispatch_pulse_action(
        "app_answer", {"cls": "Game", "exe": "", "ok": True, "source": "cli"})
    ui.dispatch_pulse_action(
        "app_mark", {"cls": "Game", "exe": "", "ok": True, "source": "cli"})
    ui.dispatch_pulse_action(
        "app_answer", {"cls": "Blender", "exe": "b", "ok": True})
finally:
    ui._pulse_ask = _orig_ask
check("R5-1: app_answer из HTTP идёт с source=popup (не «cli» из тела)",
      _sent[0].get("source") == "popup", str(_sent[0]))
check("R5-1: app_mark из HTTP идёт с source=popup (не «cli»/«ui» из тела)",
      _sent[1].get("source") == "popup", str(_sent[1]))
check("R5-1: exe по-прежнему пробрасывается (правка Р4-1 не тронута)",
      _sent[2].get("exe") == "b" and _sent[0].get("cls") == "Game",
      str(_sent[2]))

# --- демон: плашка/пульт БЕЗ разрешения exe не пишут вайлдкард
fresh_state()
open_logs()
save_json(APP_MARKS_PATH, {"approved": [], "denied": []})
vset(at(9))
p = pulse_core.Pulse()
p.handle({"cmd": "start_day"})
p.handle({"cmd": "agent_seen"})
# фокус специально ДРУГОЙ класс — разрешения exe для Game нет
vset(at(9, 1))
p.handle({"cmd": "app_report", "active_cls": "Code", "exe": "code"})
r_pop = p.handle({"cmd": "app_answer", "cls": "Game", "ok": True,
                  "source": "popup"})
check("R5-1: ответ «popup» без плашки/фокуса — честный отказ",
      r_pop.get("ok") is False and "CLI" in r_pop.get("error", ""),
      str(r_pop))
check("R5-1: вайлдкард «Game» в реестр НЕ записан",
      "Game" not in marks()["approved"], str(marks()))
r_plt = p.handle({"cmd": "app_answer", "cls": "Game", "ok": True,
                  "source": "plate"})
check("R5-1: ответ «plate» без плашки/фокуса — тот же отказ",
      r_plt.get("ok") is False and "Game" not in marks()["approved"],
      str(r_plt))

# --- контраст: канал CLI-сокета вайлдкард по-прежнему ставит
# (осознанное доверие владельца — регрессия недопустима)
r_cli = p.handle({"cmd": "app_mark", "cls": "Wine", "ok": True})
check("R5-1: CLI-сокет (source=cli по умолчанию) вайлдкард ставит",
      r_cli.get("ok") is True and "Wine" in marks()["approved"],
      str((r_cli, marks())))

# --- легитимные потоки плашки/пульта живы: висящая плашка
fresh_state()
open_logs()
save_json(APP_MARKS_PATH, {"approved": [], "denied": []})
vset(at(9))
p = pulse_core.Pulse()
p.handle({"cmd": "start_day"})
p.handle({"cmd": "agent_seen"})
vset(at(9, 1))
p.handle({"cmd": "app_report", "active_cls": "Game", "exe": "evil_bin"})
r_gate = p.handle({"cmd": "app_answer", "cls": "Game", "ok": True,
                   "source": "popup"})
check("R5-1: ответ пульта на висящую плашку работает (exe из гейта)",
      r_gate.get("ok") is True and "Game@evil_bin" in marks()["approved"],
      str((r_gate, marks())))
evs = [e for e in pulse_events() if e.get("type") == "app_approved"]
check("R5-1: аудит честен — by=popup, не поддельный cli",
      evs and evs[-1].get("by") == "popup", str(evs[-1] if evs else None))

# --- легитимный поток: нет плашки, но фокус совпадает — exe из фокуса
p.handle({"cmd": "app_report", "active_cls": "Code", "exe": "code"})
r_focus = p.handle({"cmd": "app_answer", "cls": "Code", "ok": True,
                    "source": "popup"})
check("R5-1: без плашки exe берётся из совпадающего фокуса (Code@code)",
      r_focus.get("ok") is True and "Code@code" in marks()["approved"],
      str((r_focus, marks())))

# ============================================================ R4-7
print("\n[R4-7] Категории app-правил — вкладка «Приложения»")

APP_RULES = ("useful_apps", "app_gate_timeout_s", "app_focus_gap_s",
             "app_ignore_classes")
for k in APP_RULES:
    check(f"R4-7: RULE_CATEGORIES[{k}] = apps",
          ui.RULE_CATEGORIES.get(k) == "apps", str(ui.RULE_CATEGORIES.get(k)))

payload = ui.get_rules_payload()
cats = {i["key"]: i["category"] for i in payload["items"]}
for k in APP_RULES:
    check(f"R4-7: /api/rules отдаёт {k} с категорией apps",
          cats.get(k) == "apps", str(cats.get(k)))
check("R4-7: ни одно правило года больше не падает в «other»",
      not [k for k, c in cats.items() if c == "other"], str(cats))

fmt = src("ui-src/src/utils/formatters.ts")
check("R4-7: UI знает категорию apps («Приложения»)",
      'apps: "Приложения"' in fmt and '"apps",' in fmt, "")
check("R4-7: types/hranitel.ts включает apps в RuleCategory",
      '  | "apps"' in src("ui-src/src/types/hranitel.ts"), "")
rsv = src("ui-src/src/components/RulesSettingsView.tsx")
check("R4-7: вкладки строятся из подписей, скрыта только «other»",
      'RULE_CATEGORY_LABELS' in rsv and '!== "other"' in rsv, "")

# ============================================================ R4-9
print("\n[R4-9] _TXN_LOCK в каталоге баз, а не STATE_DIR")

# боевой случай (без env-переопределения): замок рядом с базами STATE_DIR
_spec_n = importlib.util.spec_from_file_location(
    "notation_memory_r5", os.path.join(CORE, "notation_memory.py"))
nm = importlib.util.module_from_spec(_spec_n)
_spec_n.loader.exec_module(nm)
check("R4-9: по умолчанию замок в STATE_DIR (рядом с базами)",
      nm._TXN_LOCK == os.path.join(common.STATE_DIR,
                                   "notation_memory.lock"),
      str((nm._TXN_LOCK, common.STATE_DIR)))
# тестовый случай (env-переопределение): замок следует за базой
_alt = tempfile.mkdtemp(prefix="hranitel-r5-nm-")
os.environ["HRANITEL_NOTATION_GRUDGE"] = os.path.join(_alt, "g.json")
os.environ["HRANITEL_NOTATION_DARK"] = os.path.join(_alt, "d.json")
try:
    _spec_n2 = importlib.util.spec_from_file_location(
        "notation_memory_r5b", os.path.join(CORE, "notation_memory.py"))
    nm2 = importlib.util.module_from_spec(_spec_n2)
    _spec_n2.loader.exec_module(nm2)
    check("R4-9: env-переопределение баз уводит и замок (не STATE_DIR)",
          os.path.dirname(nm2._TXN_LOCK) == _alt
          and nm2._TXN_LOCK != os.path.join(common.STATE_DIR,
                                            "notation_memory.lock"),
          str((nm2._TXN_LOCK, _alt)))
finally:
    del os.environ["HRANITEL_NOTATION_GRUDGE"]
    del os.environ["HRANITEL_NOTATION_DARK"]
    shutil.rmtree(_alt, ignore_errors=True)

# ============================================================ R4-10 + R5-2
print("\n[R4-10+R5-2] Формулировки «Неполезные сайты/приложения» в UI")

dash = src("ui-src/src/components/DashboardView.tsx")
check("R4-10: таймер смены — «Списано на неполезных сайтах/приложениях»",
      "Списано на неполезных сайтах/приложениях" in dash, "")
check("R4-10: плитка статистики — «Неполезные сайты/приложения»",
      "Неполезные сайты/приложения\n" in dash, "")
check("R4-10: заголовок виджета — «Неполезные сайты/приложения (списание)»",
      "Неполезные сайты/приложения (списание)" in dash, "")
vis = src("ui-src/src/components/VisualSettingsView.tsx")
check("R5-2: настройки виджетов — метка и описание с приложениями",
      'label: "Неполезные сайты/приложения"' in vis
      and "по сайтам/приложениям" in vis, "")

# собранный билд обязан соответствовать исходникам (урок v1.8.0)
ui_js = ""
_ui_assets = os.path.join(REPO, "ui", "assets")
if os.path.isdir(_ui_assets):
    for f in sorted(os.listdir(_ui_assets)):
        if f.endswith(".js"):
            ui_js += open(os.path.join(_ui_assets, f),
                          encoding="utf-8").read()
check("R4-10: собранный ui/ пересобран из исходников (новая формулировка)",
      "Неполезные сайты/приложения" in ui_js
      and "по сайтам/приложениям" in ui_js,
      f"{len(ui_js)} байт JS")
check("R4-10: старого заголовка «Неполезные сайты (списание)» в билде нет",
      "Неполезные сайты (списание)" not in ui_js, "")
check("R4-7: вкладка «Приложения» присутствует в собранном билде",
      "Приложения" in ui_js, "")

# ============================================================ R5-4
print("\n[R5-4] Честный SKIP сетевых суитов — rc=0")

_env = dict(os.environ)
_env["HRANITEL_API_KEY"] = ""
_env["HRANITEL_API_KEY_FILE"] = os.path.join(TMP, "нет_такого_ключа.txt")
r_api = subprocess.run(
    [sys.executable, os.path.join(HERE, "test_api.py")],
    capture_output=True, text=True, env=_env, timeout=120, cwd=REPO)
check("R5-4: test_api без ключа — SKIP с rc=0",
      r_api.returncode == 0 and "SKIP" in r_api.stdout,
      f"rc={r_api.returncode} out={r_api.stdout[:120]!r}")

# заглушка-заметка (кириллица) — тоже честный SKIP, не «мусор в ключе»
_stub = os.path.join(TMP, "заглушка.txt")
with open(_stub, "w", encoding="utf-8") as f:
    f.write("русская заметка-заглушка, не ключ\n")
_env2 = dict(os.environ)
_env2["HRANITEL_API_KEY"] = ""
_env2["HRANITEL_API_KEY_FILE"] = _stub
r_models = subprocess.run(
    [sys.executable, os.path.join(HERE, "test_models.py")],
    capture_output=True, text=True, env=_env2, timeout=120, cwd=REPO)
check("R5-4: test_models с кириллической заглушкой — SKIP с rc=0",
      r_models.returncode == 0 and "SKIP" in r_models.stdout,
      f"rc={r_models.returncode} out={r_models.stdout[:120]!r}")

# ============================================================ R5-3
print("\n[R5-3] Единый стамп версии v1.14.8 (сводная сверка)")

check("R5-3: telemetry BUILD = v1.14.8",
      'BUILD = "v1.14.8"' in src("core/telemetry.py"), "")
check("R5-3: манифест расширения 1.14.8",
      '"version": "1.14.8"' in src("extension/manifest.json"), "")
check("R5-3: install.sh — шапка/баннер/итог v1.14.8",
      src("install.sh").count("v1.14.8") >= 3, "")
check("R5-3: bin/hranitel — первый запуск v1.14.8",
      "первый запуск (v1.14.8" in src("bin/hranitel"), "")
check("R5-3: инструкция — заголовок v1.14.6 и «Что нового»",
      src("docs/ИНСТРУКЦИЯ.md").startswith(
          "# Хранитель оболочки — единая инструкция (v1.14.8)")
      and "Что нового в v1.14.6" in src("docs/ИНСТРУКЦИЯ.md"), "")
docs_files = sorted(os.listdir(os.path.join(REPO, "docs")))
# v1.14.8: в docs/ — ПРАВКИ шести последних релизов (v1.14.3+...+8;
# исторические v1.14.1/v1.14.2 покинули дерево в v1.14.4)
check("R5-3: docs/ — 11 файлов, ПРАВКИ шести последних (v1.14.3+...+v1.14.8)",
      docs_files == ["АРХИТЕКТУРА.md", "ИНСТРУКЦИЯ.md", "ОТЧЁТ_ТЕСТОВ.md",
                     "ПРАВКИ_v1.14.2.txt", "ПРАВКИ_v1.14.3.txt",
                     "ПРАВКИ_v1.14.4.txt", "ПРАВКИ_v1.14.5.txt",
                     "ПРАВКИ_v1.14.6.txt", "ПРАВКИ_v1.14.7.txt",
                     "ПРАВКИ_v1.14.8.txt", "РАЗРАБОТКА.md"], str(docs_files))
check("R5-3: в корне — Краткое_описание v1.14.8 (прошлые убраны)",
      os.path.isfile(os.path.join(
          REPO, "Краткое_описание_Хранитель_WSL_v1.14.8.txt"))
      and not os.path.exists(os.path.join(
          REPO, "Краткое_описание_Хранитель_WSL_v1.14.1.txt")), "")

print("\n" + "=" * 60)
print(f"ИТОГ: {len(PASSED)} ОК, {len(FAILED)} ПАДА")
if FAILED:
    print("ПРОВАЛЕНЫ:")
    for name in FAILED:
        print(f"  - {name}")
    shutil.rmtree(TMP, ignore_errors=True)
    sys.exit(1)
shutil.rmtree(TMP, ignore_errors=True)
print("ВСЕ ТЕСТЫ ПРОЙДЕНЫ")
