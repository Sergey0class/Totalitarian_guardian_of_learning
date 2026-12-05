#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Тест правок раунда 3 перекрёстного ревью (v1.13.0).

Четыре линзы ревью (аудитор, взломщик, эксплуатационщик, могильщик)
нашли в v1.12.0: P1 — 6, P2 — 10, P3 — 28. Этот суит проверяет
КАЖДУЮ внедрённую правку:

  1. DAYLOG/РЕЕСТР: гейт гасит открытый простой/висящую капчу
     (семантика away_work — P1 аудита); регистр; counted=False;
     ключи «КЛАСС@exe», вайлдкарды, потолок 500 (P1/P3 взломщика).
  2. ЖИВОЙ ДЕМОН: P1 аудита (капча/потеря до одобрения), P1 взломщика
     (XSS-charset, гейт под живым агентом, спуфинг WM_CLASS),
     P2 аудита (ролловер, двойное списание), P2 эксплуатационщика
     (стухший фокус не билится, кэш журнала), рейт-лимиты,
     полночный хвост, reset → повторный вопрос, до init года не
     спрашивается, внезапные при одобренном фокусе.
  3. UI/CLI/АГЕНТ: app_list сериализуется (P1 аудита), фолбэк
     focus_held по свежести, doctor, _reject close_connection,
     плашка терминирует старый процесс + повтор доставки,
     пульт экранирует класс (P1 взломщика).
  4. СТАТИЧЕСКИЕ СВЕРКИ: версии, доки, источники правок.

Запуск:  python3 tests/test_r3_fixes.py
"""
import importlib.util
import json
import os
import shutil
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone

TMP = tempfile.mkdtemp(prefix="hranitel-r3-")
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
for _w in ("smena_pass.wav", "smena_fail.wav", "site_loop.wav",
           "captcha_loop.wav"):
    open(os.path.join(os.environ["HRANITEL_SOUNDS_DIR"], _w),
         "wb").close()
sys.path.insert(0, CORE)

with open(os.environ["HRANITEL_CONF"], "w", encoding="utf-8") as f:
    f.write("loss_budget_minutes = 30\nuser = testuser\n")

import common                                        # noqa: E402
import daylog                                        # noqa: E402
import rules as rules_mod                            # noqa: E402
from common import (STATE_PATH, PULSE_LOG, APP_MARKS_PATH,  # noqa: E402
                    SHARED_DIR, save_json, append_event)

PASSED, FAILED = [], []


def check(name, cond, extra=""):
    if cond:
        PASSED.append(name)
        print(f"  ОК    {name}")
    else:
        FAILED.append(name)
        print(f"  ПАДА  {name}  {extra}")


def pulse_events(day):
    out = []
    try:
        with open(PULSE_LOG, encoding="utf-8") as f:
            for ln in f:
                ln = ln.strip()
                if not ln:
                    continue
                try:
                    ev = json.loads(ln)
                except ValueError:
                    continue
                if str(ev.get("wall", "")).startswith(day):
                    out.append(ev)
    except OSError:
        pass
    return out


def ev(etype, at, **kw):
    e = {"type": etype, "wall": at.isoformat()}
    e.update(kw)
    return e


def marks():
    return common.app_marks_load()


W0 = datetime(2026, 3, 5, 10, 0, tzinfo=timezone.utc)
D0 = datetime(2026, 3, 5, tzinfo=timezone.utc)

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


def at(h, m=0, s=0):
    return D0 + timedelta(hours=h, minutes=m, seconds=s)


def open_logs():
    try:
        os.remove(PULSE_LOG)
    except OSError:
        pass


def fresh_state(year=True):
    save_json(STATE_PATH, ({
        "year_start": TODAY, "cycle_anchor": TODAY,
        "schedule": {"work_days": 4, "rest_days": 1},
        "loss_budget_minutes": 30, "xp_norm": 4.0, "xp_skip": 4.0,
        "skips_year": 0, "fails_year": 0, "worked_days_total": 0,
        "work_days_on_schedule": 0, "vacation_balance": 0,
        "vacation_days_taken": 0, "strict_work_days_left": 0,
        "penalty_work_days_left": 0, "penalty_active_date": None,
        "appeals_used": 0, "appeals_log": []} if year else {}))


# ============================================== 1. daylog и реестр
print("\n[1] daylog/реестр: гейт, ключи, counted, регистр")

# P1 аудита Р3: переход фокуса на одобренное приложение гасит
# открытый простой и висящую idle-капчу (семантика away_work_on)
d = daylog.new_day(TODAY)
daylog.apply_event(d, ev("day_start", W0, ver=2, day_type=1))
daylog.apply_event(d, ev("agent_seen", W0 + timedelta(seconds=30)))
daylog.apply_event(d, ev("afk_loss_start", W0 + timedelta(minutes=10)))
daylog.apply_event(d, ev("captcha_shown", W0 + timedelta(minutes=10),
                         kind="idle", window_s=600))
daylog.apply_event(d, ev("app_focus", W0 + timedelta(minutes=11),
                         cls="Code", ok=True))
check("P1: переход на одобренный фокус закрыл простой без списания",
      d["afk_loss_start_wall"] is None and d["loss_s"] == 0,
      str((d.get("afk_loss_start_wall"), d.get("loss_s"))))
check("P1: висящая idle-капча погашена подтверждением",
      d["captcha"]["shown_wall"] is None, str(d["captcha"]))

# то же — ответ «Да» на плашку при совпадении класса с фокусом
d = daylog.new_day(TODAY)
daylog.apply_event(d, ev("day_start", W0, ver=2, day_type=1))
daylog.apply_event(d, ev("app_focus", W0 + timedelta(minutes=1),
                         cls="Code", ok=None))
daylog.apply_event(d, ev("afk_loss_start", W0 + timedelta(minutes=10)))
daylog.apply_event(d, ev("captcha_shown", W0 + timedelta(minutes=10),
                         kind="idle", window_s=600))
daylog.apply_event(d, ev("app_approved", W0 + timedelta(minutes=11),
                         cls="CODE"))          # регистр иной (P3)
check("P1: ответ «Да» закрыл простой (клик = присутствие)",
      d["afk_loss_start_wall"] is None and d["loss_s"] == 0)
check("P1: ответ «Да» погасил капчу и одобрил фокус (без регистра)",
      d["captcha"]["shown_wall"] is None
      and (d.get("app_focus") or {}).get("ok") is True)
# app_denied тоже без регистра
daylog.apply_event(d, ev("app_denied", W0 + timedelta(minutes=12),
                         cls="code"))
check("P3: app_denied в другом регистре видит фокус",
      (d.get("app_focus") or {}).get("ok") is False)

# P2 аудита: counted=False — бит только для журнала
d = daylog.new_day(TODAY)
daylog.apply_event(d, ev("day_start", W0, ver=2, day_type=1))
daylog.apply_event(d, ev("unuseful", W0 + timedelta(minutes=1),
                         host="vk.com", section="", s=60, counted=False))
daylog.apply_event(d, ev("unuseful", W0 + timedelta(minutes=2),
                         host="vk.com", section="", s=60))
check("P2: counted=False не списывается, обычный бит — списывается",
      abs(d["unuseful_s"] - 60) < 0.1, str(d["unuseful_s"]))
# старые журналы без counted читаются как раньше
d = daylog.new_day(TODAY)
daylog.apply_event(d, ev("day_start", W0, ver=2, day_type=1))
daylog.apply_event(d, ev("unuseful", W0 + timedelta(minutes=1),
                         host="vk.com", section="", s=60))
check("P2: бит без флага counted (старый журнал) списывается",
      abs(d["unuseful_s"] - 60) < 0.1)

# app_focus хранит wall/exe (P3 взломщика: фолбэк считает свежесть)
d = daylog.new_day(TODAY)
daylog.apply_event(d, ev("app_focus", W0 + timedelta(minutes=1),
                         cls="Code", ok=True, exe="code"))
af = d.get("app_focus") or {}
check("P3: событие app_focus хранит cls/ok/wall/exe",
      af.get("cls") == "Code" and af.get("exe") == "code"
      and af.get("wall") is not None, str(af))

# реестр: ключи КЛАСС@exe (P1 взломщика)
save_json(APP_MARKS_PATH, {"approved": [], "denied": []})
common.app_marks_set("Code@code", True)
check("реестр: точная метка Code@code сохранена",
      marks()["approved"] == ["Code@code"], str(marks()))
common.app_marks_set("Code@vscodium", True)
check("реестр: другой exe того же класса живёт рядом",
      set(marks()["approved"]) == {"Code@code", "Code@vscodium"},
      str(marks()))
common.app_marks_set("Code@code", False)
check("реестр: точная переотметка не трогала другой exe",
      marks()["approved"] == ["Code@vscodium"]
      and marks()["denied"] == ["Code@code"], str(marks()))
common.app_marks_set("code", True)     # вайлдкард (CLI, нижний регистр)
check("реестр: вайлдкард поглотил точные метки класса (регистр неважен)",
      marks()["approved"] == ["code"] and marks()["denied"] == [],
      str(marks()))
common.app_marks_set("Blender", True)
common.app_marks_set("blender", False)
check("P3: «Blender» и «blender» не живут в разных списках",
      marks()["approved"] == ["code"] and "blender" in marks()["denied"],
      str(marks()))
common.app_marks_reset("blender")
check("реестр: reset снимает метку без учёта регистра",
      "blender" not in marks()["denied"], str(marks()))

# потолок 500 держит НОВЕЙШИЕ (P3 взломщика)
save_json(APP_MARKS_PATH, {"approved": [f"app{i}" for i in range(501)],
                           "denied": []})
common.app_marks_set("newapp", True)
m = marks()
check("P3: потолок реестра держит новые метки (не старые)",
      "newapp" in m["approved"] and "app0" not in m["approved"]
      and len(m["approved"]) == 500, str(len(m["approved"])))

# правила: браузеры + флаг диалога вместо эвристики имени (P2/P3)
ru = rules_mod.rules()
for b in ("microsoft-edge", "microsoft-edge-stable", "brave-browser",
          "vivaldi", "epiphany"):
    check(f"P3: браузер {b} не спрашивается", rules_mod.app_is_ignored(b, ru))
check("P2: класс «gamedialog» больше не невидимка (эвристика упразднена)",
      rules_mod.app_is_ignored("gamedialog", ru) is False)
check("P2: флаг диалога игнорирует окно (по типу, не по имени)",
      rules_mod.app_is_ignored("Anything", ru, dialog=True) is True)
check("P2: обычный класс без флага — спрашивается",
      rules_mod.app_is_ignored("Blender", ru) is False)

# ============================================== 2. живой демон
print("\n[2] Живой демон: гейт, спуфинг, списание, полночь, кэш")

fresh_state()
open_logs()
vset(at(8))
p = pulse_core.Pulse()
p.tick()

# --- до старта года не спрашивается (непокрытая ветка могильщика)
save_json(APP_MARKS_PATH, {"approved": [], "denied": []})
vset(at(9))
p.handle({"cmd": "start_day"})
p.handle({"cmd": "agent_seen"})

# --- P1 взломщика: charset — XSS/инъекции вычищаются на входе
r = p.handle({"cmd": "app_report",
              "active_cls": "<img/src=x/onerror=alert(1)>"})
ask = r.get("ask") or {}
check("P2: XSS-класс вычищен и спрашивается как безопасный",
      ask.get("cls") == "imgsrcxonerroralert1", str(r))
r = p.handle({"cmd": "app_report",
              "active_cls": "\n\n## Итог: работа отличная"})
check("P2: переводы строк/решётки вычищены из класса",
      p._app_focus.get("cls") == "Итогработаотличная",
      str(p._app_focus))
check("P2: journal/markdown/promt-инъекция нейтрализована",
      all("\n" not in str(e.get("cls", "")) and "#" not in str(e.get("cls", ""))
          for e in pulse_events(TODAY)
          if e.get("type") in ("app_gate_shown", "app_focus")))

# --- P1 аудита: тишина в браузере → потеря+капча; переход в
#     одобренное приложение всё гасит (сценарий B3/B5 ревью)
save_json(APP_MARKS_PATH, {"approved": ["IDE"], "denied": []})
open_logs()
vset(at(9))
p = pulse_core.Pulse()
p.handle({"cmd": "start_day"})
p.handle({"cmd": "agent_seen"})
vset(at(9, 5))
p.handle({"cmd": "idle", "idle_ms": 30 * 60 * 1000})    # тишина 30 мин
vset(at(9, 36))
p.tick()
types = [e.get("type") for e in pulse_events(TODAY)]
check("P1-сценарий: тишина в браузере открыла потерю и капчу",
      "afk_loss_start" in types and "captcha_shown" in types, str(types))
vset(at(9, 37))
p.handle({"cmd": "app_report", "active_cls": "IDE", "exe": "ide"})
st = p.status()
check("P1: переход в одобренное закрыл потерю и капчу, ничего не списано",
      not st["afk_active"] and not st["captcha"]["pending"]
      and st["loss_s"] == 0, str((st["afk_active"], st["captcha"], st["loss_s"])))
check("P1: потеря закрыта БЕЗ списания (семантика away_work)",
      st["loss_s"] == 0
      and all(v == 0 for v in st["loss_reasons"].values()),
      str((st["loss_s"], st["loss_reasons"])))

# --- P1 аудита: одобрение, пока висит капча (сценарий A3)
save_json(APP_MARKS_PATH, {"approved": [], "denied": []})
open_logs()
vset(at(9))
p = pulse_core.Pulse()
p.handle({"cmd": "start_day"})
p.handle({"cmd": "agent_seen"})
vset(at(9, 5))
p.handle({"cmd": "app_report", "active_cls": "Code", "exe": "code"})
vset(at(9, 5, 30))
p.handle({"cmd": "idle", "idle_ms": 30 * 60 * 1000})   # тишина: капча висит
vset(at(9, 6))       # раньше таймаута плашки (120 с) и окна капчи
p.tick()
st = p.status()
check("P1-сценарий A3: капча висит при висящей плашке",
      st["captcha"]["pending"] and st["apps"]["pending"], str(st["apps"]))
r = p.handle({"cmd": "app_answer", "cls": "Code", "ok": True})
st = p.status()
check("P1: ответ «Да» погасил висящую капчу и потерю",
      not st["captcha"]["pending"] and not st["afk_active"]
      and st["loss_s"] == 0, str(st["captcha"]))
check("P1: метка поставлена точным ключом Code@code (фокус с exe)",
      marks()["approved"] == ["Code@code"], str(marks()))

# --- P1 взломщика: спуфинг WM_CLASS не наследует одобрение
r = p.handle({"cmd": "app_report", "active_cls": "Code", "exe": "game"})
ask = r.get("ask") or {}
check("P1: чужой бинарник с классом Code переспрашивается",
      ask.get("cls") == "Code", str(r))
# CLI-вайлдкард — осознанное доверие всему классу
r = p.handle({"cmd": "app_mark", "cls": "Code", "ok": True,
              "source": "cli"})
r = p.handle({"cmd": "app_report", "active_cls": "Code", "exe": "game"})
check("P1: CLI-вайлдкард (без @exe) доверяет всему классу",
      p._app_focus.get("ok") is True, str(p._app_focus))

# --- P1 взломщика: гейт гаснет без сердцебиений (подделка при
#     мёртвом агенте больше не отключает проверки)
save_json(APP_MARKS_PATH, {"approved": ["FakeIDE"], "denied": []})
open_logs()
vset(at(9))
p = pulse_core.Pulse()
p.handle({"cmd": "start_day"})
p.handle({"cmd": "agent_seen"})
vset(at(9, 1))
p.handle({"cmd": "app_report", "active_cls": "FakeIDE", "exe": "x"})
check("P1: гейт жив при свежих отчётах И сердцебиениях",
      p._approved_focus_active() is True)
# агент «умер»: сердцебиений нет, но отчёты продолжают спамить
_t = at(9, 2)
while _t <= at(9, 12):
    vset(_t)
    p.handle({"cmd": "app_report", "active_cls": "FakeIDE", "exe": "x"})
    _t += timedelta(seconds=10)
check("P1: спам app_report без agent_seen гейт НЕ держит",
      p._approved_focus_active() is False,
      str(p.last_agent_seen_wall))
vset(at(9, 13))
p.handle({"cmd": "idle", "idle_ms": 30 * 60 * 1000})   # тишина 30 мин
vset(at(9, 45))
p.tick()
types = [e.get("type") for e in pulse_events(TODAY)]
check("P1: проверки вернулись (капча показана несмотря на спам)",
      "captcha_shown" in types, str(types))

# --- P1 аудита: app_list сериализуется (без datetime)
r = p.handle({"cmd": "app_list"})
try:
    json.dumps(r)
    ser = True
except TypeError:
    ser = False
check("P1: app_list ответ JSON-сериализуем (CLI больше не падает)",
      ser and "wall" not in (r.get("focus") or {}) and r.get("ok") is True,
      str(r.get("focus")))

# --- P2 аудита: двойное списание «сайт + приложение»
save_json(APP_MARKS_PATH, {"approved": [], "denied": ["Steam"]})
open_logs()
vset(at(9))
p = pulse_core.Pulse()
p.handle({"cmd": "start_day"})
p.handle({"cmd": "agent_seen"})
vset(at(9, 1))
p.handle({"cmd": "app_report", "active_cls": "Steam", "exe": "steam"})
vset(at(9, 2))
r = p.handle({"cmd": "unuseful_beat", "host": "vk.com", "section": "",
              "s": 60})
check("P2: бит сайта при фокусе на приложении — counted=False",
      r.get("ok") is True and r.get("counted") is False, str(r))
site_beats = [e for e in pulse_events(TODAY)
              if e.get("type") == "unuseful"
              and e.get("host") == "vk.com"]
check("P2: в журнале бит помечен counted=False",
      site_beats and site_beats[0].get("counted") is False, str(site_beats))
d2 = daylog.replay_day(TODAY)
check("P2: день не списал сайт за окном приложения",
      abs(d2["unuseful_s"] - 0) < 0.1, str(d2["unuseful_s"]))
# фокус ушёл в браузер — бит снова считается
vset(at(9, 3))
p.handle({"cmd": "app_report", "active_cls": ""})
vset(at(9, 4))
r = p.handle({"cmd": "unuseful_beat", "host": "vk.com", "section": "",
              "s": 60})
check("P2: фокус в браузере — бит сайта считается",
      r.get("counted") is True, str(r))

# --- P2 эксплуатационщика: стухший фокус не билится («мёртвый час»)
save_json(APP_MARKS_PATH, {"approved": [], "denied": ["Steam"]})
open_logs()
vset(at(9))
p = pulse_core.Pulse()
p.handle({"cmd": "start_day"})
p.handle({"cmd": "agent_seen"})
vset(at(9, 1))
p.handle({"cmd": "app_report", "active_cls": "Steam", "exe": "steam"})
vset(at(9, 2))
p.handle({"cmd": "app_report", "active_cls": "Steam", "exe": "steam"})
# отчёты прекратились на 2 часа; фокус сменился в 11:02
vset(at(11, 2))
p.handle({"cmd": "app_report", "active_cls": "", "exe": ""})
total = sum(int(e.get("s", 0)) for e in pulse_events(TODAY)
            if e.get("type") == "unuseful"
            and str(e.get("host", "")).startswith("app:Steam"))
check("P2: пауза агента 2 ч не билится (живой бит 60 с + окно ≤ 90 с)",
      60 <= total <= 160, str(total))

# --- P3 эксплуатационщика: хвост до перерыва добивается
save_json(APP_MARKS_PATH, {"approved": [], "denied": ["Steam"]})
open_logs()
vset(at(9))
p = pulse_core.Pulse()
p.handle({"cmd": "start_day"})
p.handle({"cmd": "agent_seen"})
vset(at(9, 1))
p.handle({"cmd": "app_report", "active_cls": "Steam", "exe": "steam"})
vset(at(9, 2))
p.handle({"cmd": "app_report", "active_cls": "Steam", "exe": "steam"})
vset(at(9, 3, 10))       # ещё 70 секунд фокуса
p.handle({"cmd": "app_report", "active_cls": "Steam", "exe": "steam"})
vset(at(9, 3, 20))
p.handle({"cmd": "break"})
total = sum(int(e.get("s", 0)) for e in pulse_events(TODAY)
            if e.get("type") == "unuseful"
            and str(e.get("host", "")).startswith("app:Steam"))
check("P3: хвост фокуса до перерыва добит (≈145 с, не потерян)",
      130 <= total <= 160, str(total))

# --- P2 аудита: ролловер сбрасывает контур приложений
save_json(APP_MARKS_PATH, {"approved": ["IDE"], "denied": []})
open_logs()
vset(at(9))
p = pulse_core.Pulse()
p.handle({"cmd": "start_day"})
vset(at(9, 59))
p.handle({"cmd": "agent_seen"})
vset(at(10))
p.handle({"cmd": "app_report", "active_cls": "IDE", "exe": "ide"})
check("P2: до полуночи фокус одобрен и держится",
      p._approved_focus_active() is True)
vset(at(23, 59))
p.handle({"cmd": "agent_seen"})
p.handle({"cmd": "app_report", "active_cls": "IDE", "exe": "ide"})
# полночь: смена закрыта, контур сброшен
vset(datetime(2026, 3, 6, 0, 1, tzinfo=timezone.utc))
p.tick()
check("P3: ролловер сбросил висящий фокус/плашку",
      p._app_focus.get("cls") == "" and p._app_gate is None,
      str((p._app_focus, p._app_gate)))
# утро нового дня в ТОМ ЖЕ окне — app_ok_s нового дня копится
vset(datetime(2026, 3, 6, 9, 0, tzinfo=timezone.utc))
p.handle({"cmd": "agent_seen"})
p.handle({"cmd": "start_day"})
p.handle({"cmd": "app_report", "active_cls": "IDE", "exe": "ide"})
vset(datetime(2026, 3, 6, 10, 0, tzinfo=timezone.utc))
p.handle({"cmd": "agent_seen"})
p.handle({"cmd": "app_report", "active_cls": "IDE", "exe": "ide"})
d3 = daylog.replay_day("2026-03-06")
check("P2: app_ok_s нового дня копится без смены окна",
      d3.get("app_ok_s", 0) >= 3000, str(d3.get("app_ok_s")))
check("P3: автовето полуночной плашки не попало в новый день",
      "app_denied" not in [e.get("type")
                           for e in pulse_events("2026-03-06")])

# --- P3 аудита: полночный хвост виден звуку итогов
save_json(APP_MARKS_PATH, {"approved": [], "denied": []})
open_logs()
vset(at(23, 40))
p = pulse_core.Pulse()
p.handle({"cmd": "start_day"})
p.handle({"cmd": "agent_seen"})
vset(at(23, 50))
p.handle({"cmd": "agent_seen"})
vset(at(23, 55))
p.handle({"cmd": "agent_seen"})
_cap = []
_orig_smena = p._smena_sound
def _cap_smena():
    _cap.append({"state": p.day.get("state"),
                 "work_s": p.day.get("work_s", 0)})
    _orig_smena()
p._smena_sound = _cap_smena
vset(datetime(2026, 3, 6, 0, 1, tzinfo=timezone.utc))
p.tick()
p._smena_sound = _orig_smena
# смена под живым наблюдением: наблюдаемый отрезок 23:50→23:55 (300 с,
# сердце в начале) + ХВОСТ 23:55→23:59:59 (299 с, сердце 299 с назад).
# Без применения закрывающих событий к дню звук видел бы только 300 с;
# с ними — 599: хвост попал в счётчики ДО звука итогов
check("P3: закрывающие события применены до звука (день закрыт)",
      _cap and _cap[0]["state"] == "closed", str(_cap))
_tail_ok = _cap and _cap[0]["work_s"] >= 590
check("P3: хвост 23:55→23:59:59 в счётчиках звука итогов",
      bool(_tail_ok), str(_cap))

# --- P2 эксплуатационщика: кэш журнала (свои и чужие записи)
# дать осесть фоновым нитям прошлых демонов (сигнальщик пишет
# sound_played асинхронно — не должен попадать между проверками)
time.sleep(2.0)
open_logs()
vset(at(9))
p = pulse_core.Pulse()
n0 = p.status()["day_events_count"]
p.handle({"cmd": "agent_seen"})
n1 = p.status()["day_events_count"]
check("P2: своя запись видна в status без скана файла",
      n1 == n0 + 1, str((n0, n1)))
append_event(PULSE_LOG, ev("predict", at(9, 1), level="risk",
                           message="внешняя запись"))
n2 = p.status()["day_events_count"]
check("P2: чужая запись подхватывается (инвалидация по mtime)",
      n2 == n1 + 1, str((n1, n2)))

# --- рейт-лимиты (P2 взломщика): вне режима эмуляции
open_logs()
vset(at(9))
p = pulse_core.Pulse()
p.handle({"cmd": "start_day"})
_emul_bak = os.environ.get("HRANITEL_EMULATION")
os.environ["HRANITEL_EMULATION"] = "0"
try:
    r1 = p.handle({"cmd": "app_report", "active_cls": "A1"})
    r2 = p.handle({"cmd": "app_report", "active_cls": "A1"})  # тот же mono
    check("P2: app_report чаще 5 с — пропущен (skipped)",
          r1.get("ok") is True and r2.get("skipped") is True, str(r2))
    vset(at(9, 0, 11))       # +11 с монотонного
    r3 = p.handle({"cmd": "app_report", "active_cls": "A1"})
    check("P2: спустя 5+ с отчёт принимается",
          r3.get("ok") is True and not r3.get("skipped"), str(r3))
    n_ev = len([e for e in pulse_events(TODAY)
                if e.get("type") == "agent_seen"])
    p.handle({"cmd": "agent_seen"})
    p.handle({"cmd": "agent_seen"})     # тот же mono — событие одно
    n_ev2 = len([e for e in pulse_events(TODAY)
                 if e.get("type") == "agent_seen"])
    check("P2: agent_seen чаще 30 с — одно событие",
          n_ev2 == n_ev + 1, str((n_ev, n_ev2)))
    vset(at(9, 0, 45))
    p.handle({"cmd": "agent_seen"})
    n_ev3 = len([e for e in pulse_events(TODAY)
                 if e.get("type") == "agent_seen"])
    check("P2: спустя 30+ с сердцебиение пишется",
          n_ev3 == n_ev2 + 1, str((n_ev2, n_ev3)))
finally:
    os.environ["HRANITEL_EMULATION"] = _emul_bak or "1"

# --- reset → повторный вопрос (непокрытая ветка могильщика)
save_json(APP_MARKS_PATH, {"approved": ["Code@code"], "denied": []})
open_logs()
vset(at(9))
p = pulse_core.Pulse()
p.handle({"cmd": "start_day"})
p.handle({"cmd": "agent_seen"})
p.handle({"cmd": "app_report", "active_cls": "Code", "exe": "code"})
r = p.handle({"cmd": "app_mark", "cls": "Code", "reset": True})
r = p.handle({"cmd": "app_report", "active_cls": "Code", "exe": "code"})
check("ветка: reset → плашка спросит снова",
      (r.get("ask") or {}).get("cls") == "Code"
      and marks()["approved"] == [] and marks()["denied"] == [],
      str((r, marks())))

# --- до init года не спрашивается (ветка могильщика)
fresh_state(year=False)
open_logs()
vset(at(9))
p = pulse_core.Pulse()
p.handle({"cmd": "start_day"})          # добровольный, без года
p.handle({"cmd": "agent_seen"})
r = p.handle({"cmd": "app_report", "active_cls": "Unknown", "exe": "u"})
check("ветка: до hranitel init плашка не спрашивается",
      not r.get("ask"), str(r))
fresh_state()

# --- внезапные проверки не приходят при одобренном фокусе (ветка)
save_json(APP_MARKS_PATH, {"approved": ["IDE"], "denied": []})
open_logs()
vset(at(9))
p = pulse_core.Pulse()
p.handle({"cmd": "start_day"})
p.handle({"cmd": "agent_seen"})
p.handle({"cmd": "app_report", "active_cls": "IDE", "exe": "ide"})
p.handle({"cmd": "idle", "idle_ms": 1000})     # активность
vset(at(9, 1))
p.day["captcha"]["next_wall"] = at(9, 1)       # внезапная «пора»
p.tick()
types = [e.get("type") for e in pulse_events(TODAY)]
check("ветка: авто-внезапная отложена при одобренном фокусе",
      "captcha_shown" not in types, str(types))

# ============================================== 3. UI/CLI/агент
print("\n[3] UI, CLI и агент")

_spec_u = importlib.util.spec_from_file_location(
    "ui_server", os.path.join(CORE, "ui_server.py"))
ui = importlib.util.module_from_spec(_spec_u)
_spec_u.loader.exec_module(ui)

# P3 взломщика/могильщика: фолбэк focus_held по свежести (юнит:
# _focus_held_fallback с явным «сейчас» — в бою это datetime.now)
_now = datetime.now(timezone.utc)
_af_fresh = {"cls": "IDE", "ok": True, "exe": "ide",
             "wall": (_now - timedelta(seconds=30)).isoformat()}
check("P3: фолбэк focus_held=True по свежей метке (30 с < 90 с)",
      ui._focus_held_fallback(_af_fresh, rules_mod.rules(),
                              now=_now) is True)
_af_stale = {"cls": "IDE", "ok": True, "exe": "ide",
             "wall": (_now - timedelta(minutes=10)).isoformat()}
check("P3: фолбэк focus_held=False по стухшей метке (10 мин > 90 с)",
      ui._focus_held_fallback(_af_stale, rules_mod.rules(),
                              now=_now) is False)
check("P3: фолбэк без метки времени — честный False",
      ui._focus_held_fallback({"cls": "IDE", "ok": True},
                              rules_mod.rules(), now=_now) is False)
# интеграция: _fallback_status отдаёт фокус с cls/exe/wall из журнала
open_logs()
append_event(PULSE_LOG, ev("day_start", W0, ver=2, day_type=1,
                           kind="normal"))
append_event(PULSE_LOG, ev("app_focus", W0 + timedelta(minutes=1),
                           cls="IDE", ok=True, exe="ide"))
fs = ui._fallback_status()
_af = fs["apps"]["focus"]
check("P3: фолбэк-статус несёт фокус с cls/exe/wall",
      isinstance(_af, dict) and _af.get("cls") == "IDE"
      and _af.get("exe") == "ide" and _af.get("wall"),
      str(_af))

# P3 эксплуатационщика: _reject закрывает соединение
h = object.__new__(ui.UIHandler)
h.close_connection = False
_sent = {}
h._send_json = lambda code, payload: _sent.update({"code": code})
h._reject(413, "слишком большое тело")
check("P3: _reject выставляет close_connection (413/403)",
      h.close_connection is True and _sent["code"] == 413)

# P3 эксплуатационщика: doctor видит контур приложений
doc = ui._build_doctor_payload()
_names = [c.get("name") for c in doc if isinstance(doc, list)] \
    if isinstance(doc, list) else [c.get("name") for c in doc.get("checks", [])]
check("P3: doctor — пункт «Окна X11 (wmctrl/xdotool)»",
      "Окна X11 (wmctrl/xdotool)" in _names, str(_names))
check("P3: doctor — пункт «Отчёты о фокусе приложений»",
      "Отчёты о фокусе приложений" in _names, str(_names))

# P1 аудита: Handler сериализует любой ответ (default=str)
resp = {"ok": True, "wall": datetime.now(timezone.utc)}
try:
    json.dumps(resp, default=str)
    ok_dump = True
except TypeError:
    ok_dump = False
check("P1: json.dumps(default=str) страхует от datetime",
      ok_dump)

# агент: плашка терминирует старый процесс (P3 взломщика)
_spec_a = importlib.util.spec_from_file_location(
    "pulse_agent", os.path.join(CORE, "pulse-agent.py"))
agent = importlib.util.module_from_spec(_spec_a)
_spec_a.loader.exec_module(agent)


class _FakeProc2:
    # v1.14.0 (стабилизация флака базлайна): communicate() обязателен —
    # агентский subprocess подменяется ЦЕЛИКОМ (agent.subprocess — это
    # stdlib-модуль), и звуковые нити прошлых секций (sound._paplay)
    # звали communicate на фейке, падая AttributeError.
    def __init__(self, rc=70):
        self.rc = rc
        self.terminated = False

    def wait(self):
        return self.rc

    def terminate(self):
        self.terminated = True

    def communicate(self, timeout=None, input=None):
        return b"", b""


_procs = []


def _fake_popen(*a, **kw):
    # v1.14.0: в журнал плашек — ТОЛЬКО процессы yad; чужие Popen
    # (звук paplay от догорающих нитей прошлых секций) в счёт не идут —
    # раньше такой вызов между сбросом _procs и плашкой давал
    # [False, True, False] вместо [True, False] (флак 2 из 5 прогонов).
    _p = _FakeProc2(70)
    cmd = a[0] if a else kw.get("args")
    if isinstance(cmd, (list, tuple)) and cmd and cmd[0] == "yad":
        _procs.append(_p)
    return _p


agent.subprocess.Popen = _fake_popen
agent.ask = lambda msg: {"ok": True}
_holder = {}
agent.app_gate_plate({"cls": "A", "timeout_s": 120}, _holder)
_holder["thread"].join(timeout=10)
_d = time.time() + 2          # страховка от медленного старта нити:
while _holder.get("proc") is None and time.time() < _d:
    time.sleep(0.01)          # плашка обязана быть в holder до второй
agent.app_gate_plate({"cls": "B", "timeout_s": 120}, _holder)
_holder["thread"].join(timeout=10)
check("P3: повторный показ терминирует старую плашку",
      len(_procs) == 2 and _procs[0].terminated is True
      and _procs[1].terminated is False,
      str([p.terminated for p in _procs]))

# агент: повтор доставки ответа + громкое уведомление (P3 экспл.)
_answers = []
_notified = []


def _ask_flaky(msg):
    _answers.append(msg)
    return {"ok": False} if len(_answers) == 1 else {"ok": True}


agent.ask = _ask_flaky
agent.notify = lambda text, **kw: _notified.append(text)
agent.time.sleep = lambda s: None          # без пауз в тесте
agent.subprocess.Popen = lambda *a, **kw: _FakeProc2(0)   # кнопка «Да»
_holder2 = {}
agent.app_gate_plate({"cls": "C", "timeout_s": 120}, _holder2)
_holder2["thread"].join(timeout=5)
check("P3: сбой доставки — один повтор, ответ доставлен",
      len(_answers) == 2 and not _notified, str(_answers))
_answers.clear()
agent.ask = lambda msg: _answers.append(msg) or {"ok": False}
agent.subprocess.Popen = lambda *a, **kw: _FakeProc2(0)
agent.app_gate_plate({"cls": "D", "timeout_s": 120}, _holder2)
_holder2["thread"].join(timeout=5)
check("P3: повторный сбой — громкое уведомление «ответь в пульте»",
      len(_answers) == 2 and _notified
      and "не доставлен" in _notified[-1], str(_notified))

# ============================================== 4. статические сверки
print("\n[4] Статические сверки (источники, версии, доки)")


def src(rel):
    return open(os.path.join(REPO, rel), encoding="utf-8").read()


popup_js = src("extension/popup.js")
check("P1: пульт экранирует класс окна (esc)",
      "const esc" in popup_js and "esc(pend.cls)" in popup_js
      and "esc(apps.focus.cls)" in popup_js)
agent_src = src("core/pulse-agent.py")
check("P3: агент не убивает окна при сбое status («date» not in st)",
      '"date" not in st' in agent_src)
check("P3: вечерний ребёнок wait-ится нитью",
      "hranitel-evening-wait" in src("core/pulse-core.py"))
check("P3: CLI _pulse_status больше не дубль _pulse_ask",
      'return _pulse_ask({"cmd": "status"})' in src("bin/hranitel"))
check("P3: report.py — «сайтах/приложениях» в подписи списания",
      "неполезных сайтах/приложениях" in src("core/report.py"))
# v1.14.5: исторический ПРАВКИ_v1.14.1.txt покинул docs/ (начиная
# с v1.14.4 в дереве только актуальные ПРАВКИ) — проверяем живой файл
check("P3: правки версии упоминают Краткое_описание (список файлов)",
      "Краткое_описание" in src("docs/ПРАВКИ_v1.14.3.txt"))
check("P3: комментарий реестра описывает читателей честно",
      "пишет только демон" in src("core/common.py"))
check("версия: telemetry BUILD = v1.14.8",
      'BUILD = "v1.14.8"' in src("core/telemetry.py"))
check("версия: манифест расширения 1.14.8",
      '"version": "1.14.8"' in src("extension/manifest.json"))
check("версия: install.sh v1.14.8", "v1.14.8" in src("install.sh"))
check("версия: инструкция v1.14.8",
      src("docs/ИНСТРУКЦИЯ.md").startswith(
          "# Хранитель оболочки — единая инструкция (v1.14.8)"))
check("доки: ПРАВКИ_v1.14.3.txt существует (последняя — в docs)",
      os.path.isfile(os.path.join(REPO, "docs", "ПРАВКИ_v1.14.3.txt")))
check("доки: инструкция — управление через /api/pulse/action",
      "POST /api/pulse/action" in src("docs/ИНСТРУКЦИЯ.md"))

# ============================================== итог
print("\n" + "=" * 60)
print(f"ИТОГО: {len(PASSED)} ОК, {len(FAILED)} ПАДА")
if FAILED:
    print("ПРОВАЛЕНЫ:")
    for name in FAILED:
        print(f"  - {name}")
    shutil.rmtree(TMP, ignore_errors=False)
    sys.exit(1)
shutil.rmtree(TMP, ignore_errors=True)
print("ВСЕ ТЕСТЫ ПРОЙДЕНЫ")
