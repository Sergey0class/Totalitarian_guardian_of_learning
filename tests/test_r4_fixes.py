#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Тесты правок раунда 4 перекрёстного ревью (v1.14.1, поверх v1.14.0).

Проверяют все подтверждённые P1/P2-дефекты, исправленные в Р4:
  R4-1 (P1): передача exe из плашки/пульта/фолбэка и приоритет _app_gate
             над _app_focus при пустом exe; сохранение точного ключа «КЛАСС@exe».
  R4-2 (P1): защита разделителя «@» в WM_CLASS/exe на входе (pulse-core,
             pulse-agent) и фильтрация вайлдкардов в _app_class_ok.
  R4-3 (P2): точное сопоставление (cls, exe) при таймауте гейта, ответе
             и в daylog (без перекрёстного заражения другого exe/класса и
             без обхода лимита); сброс _app_bad_since при переходе из denied.
  R4-4 (P2): cmd_close_day и day_close снимают висящую плашку (автовето по
             таймауту не срабатывает после ручного закрытия смены).
  R4-5 (P2): cmd_app_reset обновляет app_focus в журнале дня, добивает и
             сбрасывает _app_bad_since и уважает белый список useful_apps.
  R4-6 (P2): _fallback_pulse_action("trigger_check") проверяет свежесть
             одобренного фокуса (паритет с cmd_trigger_check демона).

Запуск:  python3 tests/test_r4_fixes.py
"""
import importlib.util
import json
import os
import shutil
import sys
import tempfile
from datetime import datetime, timedelta, timezone

TMP = tempfile.mkdtemp(prefix="hranitel-r4-")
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
import daylog                                        # noqa: E402
import rules as rules_mod                            # noqa: E402
from common import STATE_PATH, PULSE_LOG, APP_MARKS_PATH, save_json, append_event  # noqa: E402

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


def ev(etype, at, **kw):
    e = {"type": etype, "wall": at.isoformat()}
    e.update(kw)
    return e


def marks():
    return common.app_marks_load()


D0 = datetime(2026, 3, 5, 10, 0, tzinfo=timezone.utc)
_spec = importlib.util.spec_from_file_location(
    "pulse_core_r4", os.path.join(CORE, "pulse-core.py"))
pulse_core = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(pulse_core)

_spec_u = importlib.util.spec_from_file_location(
    "ui_server_r4", os.path.join(CORE, "ui_server.py"))
ui = importlib.util.module_from_spec(_spec_u)
_spec_u.loader.exec_module(ui)

_spec_a = importlib.util.spec_from_file_location(
    "pulse_agent_r4", os.path.join(CORE, "pulse-agent.py"))
agent = importlib.util.module_from_spec(_spec_a)
_spec_a.loader.exec_module(agent)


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


# ============================================================ R4-1
print("\n[R4-1] Передача exe и приоритет плашки над текущим фокусом")

fresh_state()
open_logs()
save_json(APP_MARKS_PATH, {"approved": ["Code@code"], "denied": []})
vset(at(9))
p = pulse_core.Pulse()
p.handle({"cmd": "start_day"})
p.handle({"cmd": "agent_seen"})

vset(at(9, 1))
r = p.handle({"cmd": "app_report", "active_cls": "Game", "exe": "evil_bin"})
ask = r.get("ask") or {}
st = p.status()
check("R4-1: ask_out несёт exe бинарника",
      ask.get("cls") == "Game" and ask.get("exe") == "evil_bin", str(ask))
check("R4-1: status.apps.pending несёт exe бинарника",
      (st["apps"].get("pending") or {}).get("exe") == "evil_bin",
      str(st["apps"]))

# Фокус ушёл в браузер ("") до клика в пульте/плашке без exe
vset(at(9, 1, 10))
p.handle({"cmd": "app_report", "active_cls": ""})
r_ans = p.handle({"cmd": "app_answer", "cls": "Game", "ok": True,
                  "source": "popup"})
check("R4-1: ответ из пульта без exe при уходе в браузер сохраняет Game@evil_bin (не вайлдкард)",
      r_ans.get("ok") and "Game@evil_bin" in marks()["approved"]
      and "Game" not in marks()["approved"],
      str(marks()))

# Одноимённый класс: фокус на Code@code (одобрен), плашка открыта на Code@evil_game
open_logs()
save_json(APP_MARKS_PATH, {"approved": ["Code@code"], "denied": []})
vset(at(9))
p = pulse_core.Pulse()
p.handle({"cmd": "start_day"})
p.handle({"cmd": "agent_seen"})
vset(at(9, 1))
p.handle({"cmd": "app_report", "active_cls": "Code", "exe": "evil_game"})
vset(at(9, 1, 5))
p.handle({"cmd": "app_report", "active_cls": "Code", "exe": "code"})
r_ans2 = p.handle({"cmd": "app_answer", "cls": "Code", "ok": False,
                   "source": "plate"})
check("R4-1: при конфликте одного класса берётся exe плашки (Code@evil_game), не фокуса",
      r_ans2.get("ok") and "Code@evil_game" in marks()["denied"]
      and "Code@code" in marks()["approved"]
      and p._app_focus.get("ok") is True,
      str((marks(), p._app_focus)))

# Фолбэк UI и проброс exe в dispatch_pulse_action / popup.js / pulse-agent.py
open_logs()
append_event(PULSE_LOG, ev("day_start", at(9), ver=2, day_type=1, kind="normal"))
append_event(PULSE_LOG, ev("app_gate_shown", at(9, 1), cls="Blender", exe="blender", timeout_s=120))
fs = ui._fallback_status()
check("R4-1: ui_server _fallback_status().apps.pending содержит exe",
      (fs["apps"].get("pending") or {}).get("exe") == "blender",
      str(fs["apps"]))

_sent_msgs = []
_orig_ask = ui._pulse_ask
ui._pulse_ask = lambda payload: _sent_msgs.append(payload) or {"ok": True}
try:
    ui.dispatch_pulse_action("app_answer", {"cls": "Game", "exe": "gbin", "ok": False, "source": "popup"})
    ui.dispatch_pulse_action("app_mark", {"cls": "Game", "exe": "gbin", "ok": True, "source": "ui"})
finally:
    ui._pulse_ask = _orig_ask
check("R4-1: ui_server dispatch_pulse_action пробрасывает exe в app_answer и app_mark",
      len(_sent_msgs) == 2
      and _sent_msgs[0].get("exe") == "gbin"
      and _sent_msgs[1].get("exe") == "gbin",
      str(_sent_msgs))

popup_src = open(os.path.join(REPO, "extension", "popup.js"), encoding="utf-8").read()
agent_src = open(os.path.join(REPO, "core", "pulse-agent.py"), encoding="utf-8").read()
check("R4-1: popup.js передаёт pend.exe в appAnswer",
      "pend.exe" in popup_src and '{ cmd: "app_answer", cls, exe, ok, source: "popup" }' in popup_src)
check("R4-1: pulse-agent.py пробрасывает exe в app_gate_plate и ключ плашки (cls, exe)",
      '"exe": pend.get("exe")' in agent_src and "gate_shown_key" in agent_src)

# ============================================================ R4-2
print("\n[R4-2] Инъекция символа '@' в WM_CLASS не обходит привязку exe")

fresh_state()
open_logs()
save_json(APP_MARKS_PATH, {"approved": ["Code@code"], "denied": []})
vset(at(9))
p = pulse_core.Pulse()
p.handle({"cmd": "start_day"})
p.handle({"cmd": "agent_seen"})
vset(at(9, 1))
r_spoof = p.handle({"cmd": "app_report", "active_cls": "Code@code", "exe": "evil_game"})
check("R4-2: WM_CLASS='Code@code' с чужим exe НЕ наследует одобрение Code@code",
      p._app_focus.get("cls") == "Codecode"
      and p._app_focus.get("ok") is None
      and (r_spoof.get("ask") or {}).get("cls") == "Codecode",
      str((r_spoof, p._app_focus)))

p.handle({"cmd": "app_answer", "cls": "Game", "exe": "x@y", "ok": True, "source": "plate"})
check("R4-2: '@' вырезается из exe при сохранении в реестр",
      "Game@xy" in marks()["approved"] and "Game@x@y" not in marks()["approved"],
      str(marks()))

check("R4-2: pulse-agent._clean_cls вырезает '@'",
      agent._clean_cls("Code@code") == "Codecode",
      agent._clean_cls("Code@code"))

# ============================================================ R4-3
print("\n[R4-3] Точное сопоставление (cls, exe) и изоляция в pulse-core/daylog")

fresh_state()
open_logs()
save_json(APP_MARKS_PATH, {"approved": ["Code@code"], "denied": []})
vset(at(9))
p = pulse_core.Pulse()
p.handle({"cmd": "start_day"})
p.handle({"cmd": "agent_seen"})

# Плашка на Code@evil_game, потом фокус ушёл обратно на Code@code, потом таймаут плашки
vset(at(9, 1))
p.handle({"cmd": "app_report", "active_cls": "Code", "exe": "evil_game"})
vset(at(9, 1, 10))
p.handle({"cmd": "app_report", "active_cls": "Code", "exe": "code"})
vset(at(9, 3, 5))   # > 120s от 09:01:00
p.tick()
d_r3 = daylog.replay_day(TODAY)
check("R4-3: таймаут плашки Code@evil_game не портит одобренный фокус Code@code",
      p._app_focus.get("ok") is True and p._app_focus.get("exe") == "code"
      and "Code@evil_game" in marks()["denied"]
      and (d_r3.get("app_focus") or {}).get("ok") is True,
      str((p._app_focus, marks(), d_r3.get("app_focus"))))

# Чужой exe не снимает чужую плашку и не обходит рейт-лимит ответа
open_logs()
save_json(APP_MARKS_PATH, {"approved": [], "denied": []})
vset(at(9))
p = pulse_core.Pulse()
p.handle({"cmd": "start_day"})
p.handle({"cmd": "agent_seen"})
vset(at(9, 1))
p.handle({"cmd": "app_report", "active_cls": "Code", "exe": "code"})
_emul_bak = os.environ.get("HRANITEL_EMULATION")
os.environ["HRANITEL_EMULATION"] = "0"
try:
    r1 = p.handle({"cmd": "app_mark", "cls": "Code@evil_game", "ok": False, "source": "cli"})
    r2 = p.handle({"cmd": "app_mark", "cls": "Code@evil_game", "ok": False, "source": "cli"})
    check("R4-3: app_mark чужого exe не закрывает плашку Code@code и не обходит лимит",
          p._app_gate is not None and p._app_gate.get("exe") == "code"
          and not r1.get("skipped") and r2.get("skipped") is True,
          str((p._app_gate, r1, r2)))
    # Легальный клик по висящей плашке Code@code не блокируется лимитом
    r3 = p.handle({"cmd": "app_answer", "cls": "Code", "exe": "code", "ok": True, "source": "plate"})
    check("R4-3: ответ на свою плашку с тем же exe проходит без лимита и снимает гейт",
          r3.get("ok") and not r3.get("skipped") and p._app_gate is None,
          str((r3, p._app_gate)))
finally:
    os.environ["HRANITEL_EMULATION"] = _emul_bak or "1"

# daylog: app_denied другого класса/exe не сносит чужой gate и не портит чужой фокус
d = daylog.new_day(TODAY)
daylog.apply_event(d, ev("day_start", at(9), ver=2, day_type=1))
daylog.apply_event(d, ev("app_gate_shown", at(9, 1), cls="AppA", exe="a"))
daylog.apply_event(d, ev("app_focus", at(9, 2), cls="Code", exe="code", ok=True))
daylog.apply_event(d, ev("app_denied", at(9, 3), cls="Code", exe="evil_game", by="timeout"))
check("R4-3 daylog: событие другого exe не снимает gate AppA и не портит фокус Code@code",
      (d.get("app_gate") or {}).get("cls") == "AppA"
      and (d.get("app_focus") or {}).get("ok") is True,
      str((d.get("app_gate"), d.get("app_focus"))))

# ============================================================ R4-4
print("\n[R4-4] close_day снимает висящую плашку (без посмертного автовето)")

fresh_state()
open_logs()
save_json(APP_MARKS_PATH, {"approved": [], "denied": []})
vset(at(9))
p = pulse_core.Pulse()
p.handle({"cmd": "start_day"})
p.handle({"cmd": "agent_seen"})
vset(at(9, 1))
p.handle({"cmd": "app_report", "active_cls": "UnknownApp", "exe": "u"})
check("R4-4: до close_day плашка висит",
      p._app_gate is not None and p._app_gate.get("cls") == "UnknownApp")
vset(at(9, 1, 20))
p.handle({"cmd": "close_day"})
d_closed = daylog.replay_day(TODAY)
check("R4-4: close_day очистил _app_gate и daylog.app_gate",
      p._app_gate is None and d_closed.get("app_gate") is None,
      str((p._app_gate, d_closed.get("app_gate"))))
vset(at(9, 10))
p.tick()
denied_evs = [e for e in pulse_events(TODAY) if e.get("type") == "app_denied"]
check("R4-4: tick() после close_day не пишет app_denied и не банит приложение",
      not denied_evs and "UnknownApp@u" not in marks()["denied"],
      str((denied_evs, marks())))

# ============================================================ R4-5
print("\n[R4-5] app_reset синхронизирует daylog, сбрасывает _app_bad_since и чтит useful_apps")

# Сброс approved -> ok=None в daylog и прекращение app_ok_s
fresh_state()
open_logs()
save_json(APP_MARKS_PATH, {"approved": ["Code@code"], "denied": []})
vset(at(9))
p = pulse_core.Pulse()
p.handle({"cmd": "start_day"})
p.handle({"cmd": "agent_seen"})
vset(at(9, 1))
p.handle({"cmd": "app_report", "active_cls": "Code", "exe": "code"})
vset(at(9, 2))
p.handle({"cmd": "app_mark", "cls": "Code", "reset": True})
d_after_reset = daylog.replay_day(TODAY)
vset(at(9, 5))
p.handle({"cmd": "app_report", "active_cls": ""})
d_after_away = daylog.replay_day(TODAY)
check("R4-5: reset логирует app_focus(ok=None) и останавливает накопление app_ok_s",
      (d_after_reset.get("app_focus") or {}).get("ok") is None
      and 50 <= d_after_away.get("app_ok_s", 0) <= 70,
      str((d_after_reset.get("app_focus"), d_after_away.get("app_ok_s"))))

# Сброс denied -> добивает прошлый кусок, очищает _app_bad_since и не копит дальше
open_logs()
save_json(APP_MARKS_PATH, {"approved": [], "denied": ["Steam@steam"]})
vset(at(9))
p = pulse_core.Pulse()
p.handle({"cmd": "start_day"})
p.handle({"cmd": "agent_seen"})
vset(at(9, 1))
p.handle({"cmd": "app_report", "active_cls": "Steam", "exe": "steam"})
vset(at(9, 2))   # 60 с на Steam
p.handle({"cmd": "app_mark", "cls": "Steam", "reset": True})
check("R4-5: reset на denied сбросил _app_bad_since и снял ok=False",
      p._app_bad_since is None and p._app_focus.get("ok") is None,
      str((p._app_bad_since, p._app_focus)))
vset(at(9, 5))   # ещё 3 минуты после reset не должны биться
p.handle({"cmd": "app_report", "active_cls": ""})
bad_s = sum(int(e.get("s", 0)) for e in pulse_events(TODAY)
            if e.get("type") == "unuseful" and str(e.get("host", "")).startswith("app:Steam"))
check("R4-5: время после reset с denied не списывается в unuseful",
      55 <= bad_s <= 65, str(bad_s))

# reset при useful_apps сохраняет ok=True
open_logs()
save_json(APP_MARKS_PATH, {"approved": ["Code@code"], "denied": []})
os.environ["HRANITEL_RULE_USEFUL_APPS"] = "Code"
rules_mod.rules_cache_drop()
try:
    vset(at(9))
    p = pulse_core.Pulse()
    p.handle({"cmd": "start_day"})
    p.handle({"cmd": "agent_seen"})
    vset(at(9, 1))
    p.handle({"cmd": "app_report", "active_cls": "Code", "exe": "code"})
    p.handle({"cmd": "app_mark", "cls": "Code", "reset": True})
    check("R4-5: reset при белом списке useful_apps оставляет ok=True",
          p._app_focus.get("ok") is True and daylog.replay_day(TODAY)["app_focus"]["ok"] is True,
          str(p._app_focus))
finally:
    os.environ.pop("HRANITEL_RULE_USEFUL_APPS", None)
    rules_mod.rules_cache_drop()

# ============================================================ R4-6
print("\n[R4-6] Паритет фолбэка trigger_check с живым демоном при одобренном фокусе")

fresh_state()
open_logs()
_now_utc = datetime.now(timezone.utc)
os.environ["HRANITEL_TEST_NOW"] = _now_utc.isoformat()
os.environ["HRANITEL_TEST_TODAY"] = _now_utc.date().isoformat()
append_event(PULSE_LOG, ev("day_start", _now_utc - timedelta(minutes=10), ver=2, day_type=1, kind="normal"))
append_event(PULSE_LOG, ev("app_focus", _now_utc - timedelta(seconds=20), cls="Code", exe="code", ok=True))
r_trig_held = ui._fallback_pulse_action("trigger_check", {"kind": "sudden"})
d_trig1 = daylog.replay_day(_now_utc.date().isoformat())
check("R4-6: фолбэк trigger_check отказывает при свежем одобренном фокусе",
      r_trig_held.get("ok") is False and not d_trig1["captcha"].get("shown_wall"),
      str((r_trig_held, d_trig1["captcha"])))

# Устаревший фокус (>90 с) позволяет запустить trigger_check
open_logs()
append_event(PULSE_LOG, ev("day_start", _now_utc - timedelta(minutes=15), ver=2, day_type=1, kind="normal"))
append_event(PULSE_LOG, ev("app_focus", _now_utc - timedelta(minutes=5), cls="Code", exe="code", ok=True))
r_trig_stale = ui._fallback_pulse_action("trigger_check", {"kind": "idle"})
d_trig2 = daylog.replay_day(_now_utc.date().isoformat())
check("R4-6: фолбэк trigger_check разрешён при протухшем фокусе (>90 с)",
      r_trig_stale.get("ok") is True and bool(d_trig2["captcha"].get("shown_wall")),
      str((r_trig_stale, d_trig2["captcha"])))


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
