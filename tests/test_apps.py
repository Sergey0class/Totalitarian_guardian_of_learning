#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Тест «Приложения» Хранителя (v1.12.0) — плашка «Это полезное приложение?».

Задание владельца (2026-12-02): на открываемое в Линуксе приложение
вешается плашка-капча «Это полезное приложение?» (аналог «Это полезный
сайт»). «Да» → пока фокус на окнах этого класса, действует семантика
«работа не у компьютера» (тишина — работа, проверки не приходят);
фокус ушёл (например, в браузер) — обычные правила всех капч. «Нет»
или молчание до таймаута → время под фокусом списывается как
неполезное + неприятный фон (как у «неполезных» сайтов). Контракт:
все нужные приложения запускаются из-под Линукса с Хранителем.

Заодно проверяются решения владельца по открытым вопросам ревью Р2:
  №1 — «unuseful» стал AMBIENT-событием (бит с неполезного сайта/приложения
        не отодвигает порог простоя);
  №2 — автозакрытие смены в полночь озвучивается (smena_pass/fail);
и P3-фиксы Р2: IPv6 Host в ui_server, 413, save_json 664 в shared,
clean_text с финальным знаком.

Что проверяет суит:

  1. DAYLOG: события app_gate_shown/app_approved/app_denied/app_focus;
     счётчик app_ok_s копится только под одобренным фокусом в работе;
     unuseful НЕ двигает last_active_wall; app_focus — ambient.
  2. ЖИВОЙ ДЕМОН: гейт спрашивает только новый АКТИВНЫЙ неизвестный
     класс в смену (браузер/терминал/диалог/белый список — не спрашивает);
     «Да» → тишина без потерь и капч + trigger_check закрыт; фокус ушёл —
     обычные правила; «Нет» → биты списания host="app:КЛАСС" + луп
     site_loop; таймаут плашки → автовето; рестарт демона восстанавливает
     фокус и висящую плашку; статус отдаёт apps; app_mark/app_reset/app_list.
  3. UI-ПОВЕРХНОСТЬ: dispatch маршрутизирует app_answer/app_mark,
     фолбэк честно отказывает, _fallback_status отдаёт apps,
     /api/app-marks (get_app_marks_payload), пульт расширения содержит
     баннер и кнопки.
  4. АГЕНТ: разбор wmctrl/xdotool/xprop, запасные пути, плашка
     отправляет ответ, при недоступности yad — громкое уведомление.
  5. РЕШЕНИЯ ВЛАДЕЛЬЦА: полночный звук при автозакрытии; unuseful
     не продлевает окно до АФК-капчи.
  6. ДАННЫЕ ВЕРДИКТА: collect_pulse/_verdict_payload/notation видят
     app_ok_s/app_gates — «те же данные, что для вердиктов».

Запуск:  python3 tests/test_apps.py
"""
import importlib.util
import json
import os
import shutil
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone

TMP = tempfile.mkdtemp(prefix="hranitel-apps-")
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
    # короткие правила для быстрых проверок
    "HRANITEL_RULE_PRESENCE_IDLE_S": "300",
    "HRANITEL_RULE_APP_GATE_TIMEOUT_S": "120",
    "HRANITEL_RULE_APP_FOCUS_GAP_S": "90",
})
for d in ("state", "journal", "home", "logs"):
    os.makedirs(os.path.join(TMP, d), exist_ok=True)
# звуки: фейковый paplay (/bin/true) играет «файлы» — достаточно существования
os.makedirs(os.environ["HRANITEL_SOUNDS_DIR"], exist_ok=True)
for _w in ("smena_pass.wav", "smena_fail.wav", "site_loop.wav",
           "captcha_loop.wav"):
    open(os.path.join(os.environ["HRANITEL_SOUNDS_DIR"], _w),
         "wb").close()
sys.path.insert(0, CORE)

with open(os.environ["HRANITEL_CONF"], "w", encoding="utf-8") as f:
    f.write("loss_budget_minutes = 30\nuser = testuser\n")

import daylog                                        # noqa: E402
import rules as rules_mod                            # noqa: E402
import common                                        # noqa: E402
from common import (STATE_PATH, PULSE_LOG, SHARED_DIR,  # noqa: E402
                    save_json, append_event)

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


W0 = datetime(2026, 3, 2, 10, 0, tzinfo=timezone.utc)

# ============================================== 1. daylog: события
print("\n[1] daylog: события приложений и счётчики")

d = daylog.new_day(TODAY)
check("новый день: app_focus/ok_s/gate пусты",
      d.get("app_focus") is None and d.get("app_ok_s") == 0.0
      and d.get("app_gate") is None)

d1 = daylog.new_day(TODAY)
daylog.apply_event(d1, ev("day_start", W0, ver=2, day_type=1))
daylog.apply_event(d1, ev("agent_seen", W0 + timedelta(seconds=30)))
daylog.apply_event(d1, ev("app_focus", W0 + timedelta(minutes=1),
                          cls="Code", ok=True))
daylog.apply_event(d1, ev("agent_seen", W0 + timedelta(minutes=3)))
daylog.apply_event(d1, ev("app_focus", W0 + timedelta(minutes=5),
                          cls="", ok=None))
check("app_ok_s: 4 минуты одобренного фокуса скопились",
      abs(d1["app_ok_s"] - 240) < 1, d1["app_ok_s"])
check("app_ok_hosts: разбивка по классу Code",
      abs(d1["app_ok_hosts"].get("Code", 0) - 240) < 1,
      d1["app_ok_hosts"])
# v1.13.0 (P3 могильщика Р3): между проверками — событие, иначе
# вторая была тавтологией первой (+1 к счётчику без информации)
daylog.apply_event(d1, ev("agent_seen", W0 + timedelta(minutes=6)))
check("app_ok_s не течёт после ухода с фокуса",
      abs(d1["app_ok_s"] - 240) < 1, d1["app_ok_s"])

# gate → approved гасит плашку, фокус сразу одобрен
d2 = daylog.new_day(TODAY)
daylog.apply_event(d2, ev("day_start", W0, ver=2, day_type=1))
daylog.apply_event(d2, ev("app_focus", W0 + timedelta(minutes=1),
                          cls="Blender", ok=None))
daylog.apply_event(d2, ev("app_gate_shown", W0 + timedelta(minutes=1),
                          cls="Blender"))
check("app_gate_shown: плашка висит",
      (d2.get("app_gate") or {}).get("cls") == "Blender")
daylog.apply_event(d2, ev("app_approved", W0 + timedelta(minutes=2),
                          cls="Blender"))
check("app_approved: плашка снята",
      d2.get("app_gate") is None)
check("app_approved: фокус класса сразу одобрен",
      (d2.get("app_focus") or {}).get("ok") is True)
daylog.apply_event(d2, ev("app_denied", W0 + timedelta(minutes=3),
                          cls="Blender"))
check("app_denied: фокус класса стал неполезным",
      (d2.get("app_focus") or {}).get("ok") is False)

# unuseful для приложений копится как у сайтов
d3 = daylog.new_day(TODAY)
daylog.apply_event(d3, ev("day_start", W0, ver=2, day_type=1))
daylog.apply_event(d3, ev("unuseful", W0 + timedelta(minutes=1),
                          host="app:Steam", section="фокус", s=60))
check("unuseful app:КЛАСС копится в неполезное время",
      abs(d3["unuseful_s"] - 60) < 0.1
      and abs(d3["unuseful_hosts"].get("app:Steam/фокус", 0) - 60) < 0.1,
      d3["unuseful_hosts"])

# РЕШЕНИЕ ВЛАДЕЛЬЦА №1: unuseful — ambient, last_active_wall не двигает
d4 = daylog.new_day(TODAY)
daylog.apply_event(d4, ev("day_start", W0, ver=2, day_type=1))
daylog.apply_event(d4, ev("app_focus", W0 + timedelta(minutes=1),
                          cls="Code", ok=True))
daylog.apply_event(d4, ev("agent_seen", W0 + timedelta(minutes=2)))
la_after_input = d4.get("last_active_wall")
daylog.apply_event(d4, ev("unuseful", W0 + timedelta(minutes=30),
                          host="vk.com", section="", s=60))
check("РЕШЕНИЕ №1: бит unuseful НЕ двигает last_active_wall",
      d4.get("last_active_wall") == la_after_input,
      f"{la_after_input} → {d4.get('last_active_wall')}")
daylog.apply_event(d4, ev("app_focus", W0 + timedelta(minutes=31),
                          cls="", ok=None))
check("app_focus — ambient (не доказательство присутствия)",
      d4.get("last_active_wall") == la_after_input)

# v1.13.0 (P2 могильщика Р3): прежняя проверка была вакуумной —
# журнал ещё не написан, replay не выполнялся вовсе. Теперь:
# синтетический журнал с app-событиями + честный assert счётчиков
try:
    os.remove(PULSE_LOG)
except OSError:
    pass
append_event(PULSE_LOG, ev("day_start", W0, kind="normal", ver=2,
                           day_type=1))
append_event(PULSE_LOG, ev("agent_seen", W0 + timedelta(seconds=30)))
append_event(PULSE_LOG, ev("app_focus", W0 + timedelta(minutes=1),
                           cls="Code", ok=True))
append_event(PULSE_LOG, ev("agent_seen", W0 + timedelta(minutes=3)))
append_event(PULSE_LOG, ev("app_focus", W0 + timedelta(minutes=5),
                           cls="", ok=None))
d5 = daylog.replay_day(TODAY)
check("replay: события приложений восстанавливают счётчики дня",
      isinstance(d5.get("app_ok_s"), float)
      and abs(d5["app_ok_s"] - 240) < 1, str(d5.get("app_ok_s")))
os.remove(PULSE_LOG)

# ============================================== 2. живой демон
print("\n[2] Живой демон: плашка, фокус, списание, таймаут")

_spec = importlib.util.spec_from_file_location(
    "pulse_core", os.path.join(CORE, "pulse-core.py"))
pulse_core = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(pulse_core)
pulse_core.TEST_MONO = None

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

D0 = datetime(2026, 3, 2, tzinfo=timezone.utc)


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


def marks():
    return common.app_marks_load()


# --- вне смены неизвестный класс не спрашивается
open_logs()
vset(at(8))
p = pulse_core.Pulse()
p.tick()
r = p.handle({"cmd": "app_report", "active_cls": "Blender"})
check("вне смены: плашка НЕ спрашивается",
      r.get("ok") is True and not r.get("ask"), str(r))

# --- старт смены; браузер/терминал/диалог не спрашиваются
vset(at(9))
p.handle({"cmd": "start_day"})
# v1.13.0: гейт одобренного фокуса требует живого агента —
# сердце стучит на протяжении потока (каденция 60 с)
p.handle({"cmd": "agent_seen"})
for cls in ("Yandex-browser-beta", "xfce4-terminal",
            "GtkFileChooserDialog", "yad"):
    r = p.handle({"cmd": "app_report", "active_cls": cls})
    check(f"системный класс {cls}: не спрашивается, фокус нейтральный",
          not r.get("ask") and p._app_focus.get("cls") == "",
          str(r))

# --- неизвестный АКТИВНЫЙ класс — спрашивается
vset(at(9, 5))
r = p.handle({"cmd": "app_report", "active_cls": "Code"})
ask = r.get("ask") or {}
check("неизвестный класс в смену: плашка спрашивается",
      ask.get("cls") == "Code" and ask.get("timeout_s") == 120, str(r))
types = [e.get("type") for e in pulse_events(TODAY)]
check("журнал: app_gate_shown записан",
      "app_gate_shown" in types, types)
st = p.status()
check("статус: apps.pending виден клиенту",
      (st.get("apps") or {}).get("pending", {}).get("cls") == "Code",
      st.get("apps"))

# --- второй неизвестный класс, пока плашка висит — очередь не растёт
r = p.handle({"cmd": "app_report", "active_cls": "Blender"})
check("вторая плашка не выстреливает, пока висит первая",
      not r.get("ask"), str(r))

# --- вернулись на Code и ответили «Да» с плашки
vset(at(9, 6))
p.handle({"cmd": "app_report", "active_cls": "Code"})
r = p.handle({"cmd": "app_answer", "cls": "Code", "ok": True})
check("app_answer Да: принят",
      r.get("ok") is True and r.get("useful") is True, str(r))
check("app_answer Да: класс в реестре одобренных",
      "Code" in marks()["approved"], marks())
types = [e.get("type") for e in pulse_events(TODAY)]
check("журнал: app_approved записан", "app_approved" in types, types)
check("app_answer Да: фокус сразу одобрен",
      p._app_focus.get("ok") is True, str(p._app_focus))

# --- фокус на одобренном: тишина без потерь и капч (агент шлёт отчёты)
vset(at(9, 10))
p.handle({"cmd": "agent_seen"})
p.handle({"cmd": "app_report", "active_cls": "Code"})   # свежий отчёт
p.handle({"cmd": "idle", "idle_ms": 30 * 60 * 1000})   # тишина 30 мин
vset(at(9, 39))
p.handle({"cmd": "agent_seen"})
vset(at(9, 40))
p.handle({"cmd": "app_report", "active_cls": "Code"})   # фокус свеж
p.tick()
st = p.status()
types = [e.get("type") for e in pulse_events(TODAY)]
check("одобренный фокус: тишина 30 мин — потери НЕ открылись",
      "afk_loss_start" not in types and not st["afk_active"], types)
check("одобренный фокус: капча НЕ показана",
      "captcha_shown" not in types, types)
check("одобренный фокус: статус держит focus_held",
      (st.get("apps") or {}).get("focus_held") is True, st.get("apps"))

# --- ручная проверка закрыта, как в режиме «не у компьютера»
r = p.handle({"cmd": "trigger_check", "kind": "sudden"})
check("trigger_check при одобренном фокусе: закрыт с внятной ошибкой",
      r.get("ok") is False and "одобренном приложении" in r.get("error", ""),
      str(r))

# --- фокус ушёл в браузер: обычные правила вернулись мгновенно
vset(at(9, 41))
p.handle({"cmd": "app_report", "active_cls": "Yandex-browser-beta"})
check("фокус ушёл: focus_held погашен",
      p._approved_focus_active() is False)
st = p.status()
check("одобренный фокус: app_ok_s накопился (минута работы в IDE)",
      (st.get("apps") or {}).get("ok_s", 0) >= 60, st.get("apps"))
vset(at(9, 46))
p.handle({"cmd": "idle", "idle_ms": 6 * 60 * 1000})    # тишина 6 мин > 300 с
vset(at(9, 47))
p.tick()
types = [e.get("type") for e in pulse_events(TODAY)]
check("обычные правила: тишина открыла потерю",
      "afk_loss_start" in types and "captcha_shown" in types, types)

# --- закрыли капчу, ответ «Нет» другому классу → списание + луп
p.handle({"cmd": "captcha_ok"})
vset(at(9, 50))
r = p.handle({"cmd": "app_report", "active_cls": "Steam"})
ask = r.get("ask") or {}
check("новый класс Steam: плашка спрашивается",
      ask.get("cls") == "Steam", str(r))
vset(at(9, 51))
r = p.handle({"cmd": "app_answer", "cls": "Steam", "ok": False})
check("app_answer Нет: принят, класс в реестре неполезных",
      r.get("ok") is True and "Steam" in marks()["denied"], str(r))
# 12+ минут под фокусом Steam, отчёты агента каждые 60 с
# (v1.13.0: пауза в отчётах > app_focus_gap_s не билится —
# каденция обязательна; суммарно ≈ времени фокуса)
_t = at(9, 52)
while _t <= at(10, 3):
    vset(_t)
    p.handle({"cmd": "app_report", "active_cls": "Steam"})
    _t += timedelta(seconds=60)
app_beats = [e for e in pulse_events(TODAY)
             if e.get("type") == "unuseful"
             and str(e.get("host", "")).startswith("app:Steam")]
check("Неодобренный фокус: биты unuseful app:Steam пишутся",
      len(app_beats) >= 1, str(len(app_beats)))
check("Неодобренный фокус: луп site_loop запрошен",
      "site_loop" in p.sound.loops_active(), str(p.sound.loops_active()))
# ушли с неодобренного: остаток интервала добивается, луп гаснет
vset(at(10, 4))
p.handle({"cmd": "app_report", "active_cls": ""})
vset(at(10, 6))
p.tick()
total = sum(int(e.get("s", 0)) for e in pulse_events(TODAY)
            if e.get("type") == "unuseful"
            and str(e.get("host", "")).startswith("app:Steam"))
check("Неодобренный фокус: суммарное списание ≈ времени фокуса",
      660 <= total <= 780, str(total))
check("Ушли с неодобренного: луп site_loop погашен",
      "site_loop" not in p.sound.loops_active(),
      str(p.sound.loops_active()))

# --- белый список useful_apps: не спрашивает, сразу работа
os.environ["HRANITEL_RULE_USEFUL_APPS"] = "jetbrains-idea"
rules_mod.rules_cache_drop()
vset(at(10, 10))
r = p.handle({"cmd": "app_report", "active_cls": "jetbrains-idea"})
check("белый список useful_apps: плашка НЕ спрашивается",
      not r.get("ask"), str(r))
check("белый список useful_apps: фокус сразу работа",
      p._app_focus.get("ok") is True, str(p._app_focus))
del os.environ["HRANITEL_RULE_USEFUL_APPS"]
rules_mod.rules_cache_drop()

# --- таймаут плашки → автовето (неполезное)
vset(at(10, 15))
r = p.handle({"cmd": "app_report", "active_cls": "Telegram"})
check("Telegram: плашка спрашивается", (r.get("ask") or {}).get("cls") == "Telegram")
vset(at(10, 18))      # 3 минуты > таймаута 120 с
p.tick()
types = [e.get("type") for e in pulse_events(TODAY)]
deny_ev = [e for e in pulse_events(TODAY)
           if e.get("type") == "app_denied" and e.get("cls") == "Telegram"]
check("таймаут плашки: автовето записано (by=timeout)",
      len(deny_ev) == 1 and deny_ev[0].get("by") == "timeout", str(deny_ev))
check("таймаут плашки: класс в реестре неполезных",
      "Telegram" in marks()["denied"], marks())
check("таймаут плашки: вопроса больше нет",
      p._app_gate is None and p.status()["apps"]["pending"] is None)

# --- app_mark (CLI/UI) и app_reset
vset(at(10, 20))
r = p.handle({"cmd": "app_mark", "cls": "Telegram", "ok": True,
              "source": "cli"})
check("app_mark CLI: переометка работает",
      r.get("ok") is True and "Telegram" in marks()["approved"], str(r))
r = p.handle({"cmd": "app_mark", "cls": "Telegram", "reset": True})
check("app_reset: метка снята",
      r.get("ok") is True and "Telegram" not in marks()["approved"]
      and "Telegram" not in marks()["denied"], str(r))
r = p.handle({"cmd": "app_mark", "cls": "yad", "ok": True})
check("системный класс через app_mark: отказ",
      r.get("ok") is False, str(r))

# --- app_list
r = p.handle({"cmd": "app_list"})
check("app_list: реестр и фокус",
      r.get("ok") is True and "Code" in r.get("approved", [])
      and "Steam" in r.get("denied", []), str(r))

# --- рестарт демона: фокус и висящая плашка восстанавливаются
vset(at(10, 24))
p.handle({"cmd": "agent_seen"})
vset(at(10, 25))
p.handle({"cmd": "app_report", "active_cls": "Gimp"})          # плашка висит
gate_before = p._app_gate
p2 = pulse_core.Pulse()
check("рестарт: висящая плашка восстановлена из журнала",
      p2._app_gate is not None
      and p2._app_gate.get("cls") == gate_before.get("cls"),
      str(p2._app_gate))
check("рестарт: реестр меток прочитан (Code одобрен)",
      p2._app_class_ok("Code") is True)
# v1.13.0: фокус восстанавливается С меткой времени (событие app_focus
# хранит wall) — сразу после рестарта гейт честно жив, пока свежи
# отчёт и сердцебиения (проверено ниже); здесь фокус — Gimp (не
# одобрен), гейта нет
check("рестарт: неодобренный фокус гейта не держит",
      p2._approved_focus_active() is False)

# --- фокус протух: обычные правила возвращаются сами
vset(at(12, 0))
p2.handle({"cmd": "agent_seen"})
p2.handle({"cmd": "app_report", "active_cls": "Code"})
check("фокус свежий (только что был отчёт и сердцебиение): держится",
      p2._approved_focus_active() is True)
vset(at(12, 3))       # 3 мин > app_focus_gap_s 90 с
check("фокус протух (отчёты прекратились): правила вернулись",
      p2._approved_focus_active() is False)
vset(at(12, 4))
# v1.13.0 (P1 взломщика Р3): отчёт свежий, но СЕРДЦЕБИЕНИЙ нет —
# гейт гаснет и так (фокус держится только под живым агентом)
p2.handle({"cmd": "app_report", "active_cls": "Code"})
check("фокус свеж, но агент молчит: правила вернулись (гейт под живым агентом)",
      p2._approved_focus_active() is False,
      str(p2.last_agent_seen_wall))

# ============================================== 3. UI-поверхность
print("\n[3] UI: маршруты, фолбэк, /api/app-marks, пульт расширения")

_spec_u = importlib.util.spec_from_file_location(
    "ui_server", os.path.join(CORE, "ui_server.py"))
ui = importlib.util.module_from_spec(_spec_u)
_spec_u.loader.exec_module(ui)

# dispatch: маршрутизация в живой демон невозможна (сокета нет) — фолбэк
r = ui.dispatch_pulse_action("app_answer", {"cls": "Code", "ok": True})
check("фолбэк app_answer (демон лежит): честный отказ",
      r.get("ok") is False and "недоступен" in r.get("error", ""), str(r))
r = ui.dispatch_pulse_action("app_mark", {"cls": "Code", "ok": True})
check("фолбэк app_mark (демон лежит): честный отказ",
      r.get("ok") is False, str(r))

# _fallback_status отдаёт apps
fs = ui._fallback_status()
check("_fallback_status: блок apps присутствует",
      isinstance(fs.get("apps"), dict) and "focus" in fs["apps"]
      and "pending" in fs["apps"], str(fs.get("apps")))

# get_app_marks_payload
payload = ui.get_app_marks_payload()
check("/api/app-marks (payload): реестр и статистика дня",
      payload.get("ok") is True and "approved" in payload
      and "denied" in payload and "ok_hosts" in payload, str(payload))

# ext-состояние: пульт читает apps (баннер плашки + строка фокуса)
ext = ui.get_ext_state()
check("ext-состояние: блок apps присутствует (focus + pending)",
      isinstance(ext.get("apps"), dict) and "focus" in ext["apps"]
      and "pending" in ext["apps"], str(ext.get("apps")))

# пульт расширения: баннер и кнопки
with open(os.path.join(REPO, "extension", "popup.js"),
          encoding="utf-8") as f:
    popup_js = f.read()
with open(os.path.join(REPO, "extension", "popup.html"),
          encoding="utf-8") as f:
    popup_html = f.read()
check("пульт: баннер гейта и кнопки Да/Нет есть",
      "app_answer" in popup_js and "app-yes" in popup_js
      and "Это полезное приложение?" in popup_js)
check("пульт: контейнер баннера в разметке",
      'id="appgate"' in popup_html)

# P3 ревью Р2: IPv6 Host и 413
h = object.__new__(ui.UIHandler)
h.headers = {"Host": "[::1]"}
check("P3: Host [::1] без порта разрешён",
      h._host_ok() is True)
h.headers = {"Host": "[::1]:8788"}
check("P3: Host [::1]:8788 разрешён", h._host_ok() is True)
h.headers = {"Host": "evil.example"}
check("P3: Host evil.example запрещён", h._host_ok() is False)


class _FakeRfile:
    def read(self, n):
        return b""


h.headers = {"Content-Length": str(2 * 1024 * 1024)}
h.rfile = _FakeRfile()
try:
    h._read_json()
    check("P3: тело > 1 МБ → исключение 413", False, "не упало")
except ui._BodyTooLarge:
    check("P3: тело > 1 МБ → исключение 413", True)
except Exception as e:                                   # noqa: BLE001
    check("P3: тело > 1 МБ → исключение 413", False, str(e))

# P3 ревью Р2: save_json в shared даёт 664
os.makedirs(SHARED_DIR, exist_ok=True)
probe = os.path.join(SHARED_DIR, "probe.json")
save_json(probe, {"a": 1})
mode = os.stat(probe).st_mode & 0o777
check("P3: save_json в shared — права 664", mode == 0o664, oct(mode))

# ============================================== 4. агент
print("\n[4] Агент: разбор X11 и плашка")

_spec_a = importlib.util.spec_from_file_location(
    "pulse_agent", os.path.join(CORE, "pulse-agent.py"))
agent = importlib.util.module_from_spec(_spec_a)
_spec_a.loader.exec_module(agent)


class _FakeProc:
    def __init__(self, rc=0, out=""):
        self.returncode = rc
        self.stdout = out
        self.stderr = ""


def fake_run_map(cmd_map, default_rc=0):
    def _run(cmd, **kw):
        key = tuple(cmd[:2])
        if key in cmd_map:
            return _FakeProc(0, cmd_map[key])
        return _FakeProc(default_rc, "")
    return _run


WMCTRL_OUT = (
    "0x03a00007  0 hostname Code  main.py - project - VS Code\n"
    "0x03a0000b  0 hostname code.Code  main.py - project\n"
    "0x03a0000c  0 hostname xfce4-terminal  bash\n"
)
orig_run = agent.subprocess.run
agent.subprocess.run = fake_run_map({
    ("wmctrl", "-lx"): WMCTRL_OUT,
    ("xdotool", "getactivewindow"): "60817419\n",   # 0x03a0000b
})
wins = agent.x_windows()
check("агент: wmctrl разобран (3 окна)",
      len(wins) == 3, str(wins))
act = agent.x_active_window_id()
check("агент: xdotool вернул id активного",
      act == 0x03a0000b, str(act))
cls, exe, dialog = agent.x_app_report_payload()
check("агент: активный класс = Code (экземпляр.класс → класс)",
      cls == "Code", str(cls))
check("агент: exe пуст без /proc-владельца (фейковый pid)",
      exe == "", str(exe))
check("агент: не-диалог по умолчанию",
      dialog is False, str(dialog))

# запасной путь: xdotool нет → xprop
agent.subprocess.run = fake_run_map({
    ("wmctrl", "-lx"): WMCTRL_OUT,
    ("xprop", "-root"): "_NET_ACTIVE_WINDOW(WINDOW): window id # 0x3a00007\n",
})
act = agent.x_active_window_id()
check("агент: xprop-запас активного окна",
      act == 0x03a00007, str(act))

# нет X вообще — тихо пусто (как xprintidle)
agent.subprocess.run = fake_run_map({}, default_rc=1)
cls, exe, dialog = agent.x_app_report_payload()
check("агент: без X — пустой отчёт, не падает",
      cls == "" and exe == "" and dialog is False,
      str((cls, exe, dialog)))
agent.subprocess.run = orig_run

# v1.13.0: диалог по _NET_WM_WINDOW_TYPE (замена эвристики имени)
agent.subprocess.run = fake_run_map({
    ("xprop", "-id"): "_NET_WM_WINDOW_TYPE(WINDOW): dialog, normal\n",
})
check("агент: окно типа dialog распознано (по типу, не по имени)",
      agent.x_window_is_dialog(0x3a00007) is True)
agent.subprocess.run = fake_run_map({
    ("xprop", "-id"): "_NET_WM_WINDOW_TYPE(WINDOW): normal\n"
                      "WM_TRANSIENT_FOR(WINDOW): window id # 0x3a00001\n",
})
check("агент: transient-окно (модальное) распознано",
      agent.x_window_is_dialog(0x3a00007) is True)
agent.subprocess.run = fake_run_map({
    ("xprop", "-id"): "_NET_WM_WINDOW_TYPE(WINDOW): normal\n",
})
check("агент: обычное окно — не диалог",
      agent.x_window_is_dialog(0x3a00007) is False)
_orig_x = agent._x
def _x_none(cmd, timeout=4):
    return None            # xprop недоступен — не диалог (fail-open
agent._x = _x_none         # к обычным правилам, НЕ к невидимости)
check("агент: xprop недоступен — не диалог (fail-open)",
      agent.x_window_is_dialog(0x3a00007) is False)
agent._x = _orig_x
agent.subprocess.run = orig_run
_spec_a2 = importlib.util.spec_from_file_location(
    "pulse_agent2", os.path.join(CORE, "pulse-agent.py"))
agent2 = importlib.util.module_from_spec(_spec_a2)
_spec_a2.loader.exec_module(agent2)
# v1.13.0: exe окна — basename /proc/<pid>/exe (подмена readlink)
agent2.subprocess.run = fake_run_map({
    ("xdotool", "getwindowpid"): "42\n",
})
_orig_readlink = agent2.os.readlink
agent2.os.readlink = lambda path: "/usr/bin/code"
check("агент: exe окна = базовое имя бинарника владельца",
      agent2.x_window_exe(0x3a0000b) == "code",
      str(agent2.x_window_exe(0x3a0000b)))
agent2.os.readlink = _orig_readlink
# класс с XSS-полезной нагрузкой вычищается (charset)
agent2.subprocess.run = fake_run_map({
    ("wmctrl", "-lx"):
        "0x03a0000d  0 hostname <img/src=x/onerror=alert(1)>  Game\n",
    ("xdotool", "getactivewindow"): str(0x03a0000d) + "\n",  # десятичный,
})                                                              # как xdotool
cls, exe, dialog = agent2.x_app_report_payload()
check("агент: XSS-класс вычищен charset-фильтром",
      cls == "imgsrcxonerroralert1", str(cls))

# плашка: кнопка «Да» отправляет ответ; yad нет — громкое уведомление
answers = []
agent.ask = lambda msg: answers.append(msg) or {"ok": True}
notified = []
agent.notify = lambda text, **kw: notified.append(text)


class _FakePopen:
    def __init__(self, rc):
        self.rc = rc

    def wait(self):
        return self.rc

    def terminate(self):     # v1.13.0: плашка терминирует старый процесс
        pass


holder = {}
orig_popen = agent.subprocess.Popen
agent.subprocess.Popen = lambda *a, **kw: _FakePopen(0)
agent.app_gate_plate({"cls": "Code", "timeout_s": 120}, holder)
holder["thread"].join(timeout=5)
check("плашка: кнопка «Да» → app_answer ok=True",
      answers and answers[-1].get("cmd") == "app_answer"
      and answers[-1].get("ok") is True, str(answers))
agent.subprocess.Popen = lambda *a, **kw: _FakePopen(1)
agent.app_gate_plate({"cls": "Code", "timeout_s": 120}, holder)
holder["thread"].join(timeout=5)
check("плашка: кнопка «Нет» → app_answer ok=False",
      answers and answers[-1].get("ok") is False, str(answers))
agent.subprocess.Popen = lambda *a, **kw: _FakePopen(70)
_n_before = len(answers)
agent.app_gate_plate({"cls": "Code", "timeout_s": 120}, holder)
holder["thread"].join(timeout=5)
# v1.13.0 (P2 могильщика Р3): прежняя проверка была ослаблена —
# в answers уже лежали ответы, и «ошибочный ok=False» её ПРОХОДИЛ.
# Честно: ответов стало ровно столько же (демону не отвечаем)
check("плашка: таймаут yad → демону НЕ отвечаем (автовето его дело)",
      len(answers) == _n_before, str(answers))


def _no_yad(*a, **kw):
    raise FileNotFoundError("yad")


agent.subprocess.Popen = _no_yad
agent.app_gate_plate({"cls": "Code", "timeout_s": 120}, holder)
holder["thread"].join(timeout=5)
check("плашка: yad нет — критическое уведомление с подсказкой CLI",
      notified and "hranitel app approve" in notified[-1], str(notified))
agent.subprocess.Popen = orig_popen

# ============================================== 5. решения владельца
print("\n[5] Решения владельца: полночный звук, ambient unuseful")

open_logs()
vset(at(11))
p3 = pulse_core.Pulse()
p3.handle({"cmd": "start_day"})
vset(at(11, 30))
p3.handle({"cmd": "app_report", "active_cls": ""})
# автозакрытие в полночь: следующий день
vset(datetime(2026, 3, 3, 0, 1, tzinfo=timezone.utc))
p3.tick()
deadline = time.time() + 10
smena = []
while time.time() < deadline:
    all_ev = pulse_events("2026-03-02") + pulse_events("2026-03-03")
    smena = [e for e in all_ev
             if e.get("type") == "sound_played"
             and str(e.get("name", "")).startswith("smena_")]
    if smena:
        break
    time.sleep(0.2)
check("РЕШЕНИЕ №2: автозакрытие в полночь озвучено (smena_*)",
      bool(smena), str([e.get("type") for e in pulse_events("2026-03-03")]))

# ambient unuseful: тишина на неполезном сайте не продлевает окно
open_logs()
vset(at(9))
p4 = pulse_core.Pulse()
p4.handle({"cmd": "start_day"})
# бит с «неполезного» сайта в 9:15: в СТАРОМ коде двигал
# last_active_wall и прощал 4 минуты последующей тишины
vset(at(9, 15))
p4.handle({"cmd": "unuseful_beat", "host": "vk.com", "section": "",
           "s": 60})
vset(at(9, 16))
p4.handle({"cmd": "idle", "idle_ms": int(6.5 * 60) * 1000})  # тишина 6.5 мин
vset(at(9, 17))
p4.tick()
afk = [e for e in pulse_events(TODAY) if e.get("type") == "afk_loss_start"]
check("ambient unuseful: бит не отодвинул старт простоя (тишина > порога)",
      bool(afk), str(afk))
if afk:
    start = datetime.fromisoformat(afk[0].get("at", ""))
    # новый код: старт = момент тишины ≈ 9:11 (порог 300 с ± джиттер 15%);
    # старый код зажимал бы старт до 9:15 (время бита)
    check("ambient unuseful: простой начался по факту тишины, а не по биту",
          abs((start - at(9, 11)).total_seconds()) <= 90, str(start))

# ============================================== 6. данные вердикта
print("\n[6] Вердикт и нотация видят приложения")

import report as report_mod                              # noqa: E402
import judge as judge_mod                               # noqa: E402

# собственный журнал дня: детерминированный, без зависимости от секций выше
open_logs()
from common import append_event                          # noqa: E402
append_event(PULSE_LOG, ev("day_start", W0, kind="normal", ver=2,
                           day_type=1))
append_event(PULSE_LOG, ev("agent_seen", W0 + timedelta(seconds=30)))
append_event(PULSE_LOG, ev("app_focus", W0 + timedelta(minutes=1),
                           cls="Code", ok=True))
append_event(PULSE_LOG, ev("app_gate_shown", W0 + timedelta(minutes=1),
                           cls="Code", timeout_s=120))
append_event(PULSE_LOG, ev("app_approved", W0 + timedelta(minutes=2),
                           cls="Code", by="plate"))
append_event(PULSE_LOG, ev("agent_seen", W0 + timedelta(minutes=5)))
append_event(PULSE_LOG, ev("app_focus", W0 + timedelta(minutes=5),
                           cls="", ok=None))
append_event(PULSE_LOG, ev("app_denied", W0 + timedelta(minutes=6),
                           cls="Steam", by="timeout"))

pulse = report_mod.collect_pulse(TODAY)
check("collect_pulse: app_ok_s/app_ok_hosts/app_gates",
      "app_ok_s" in pulse and "app_ok_hosts" in pulse
      and "app_gates" in pulse, str(list(pulse.keys())))
check("collect_pulse: 4 минуты одобренного фокуса",
      abs(pulse["app_ok_s"] - 240) < 1, str(pulse["app_ok_s"]))
check("collect_pulse: плашки дня посчитаны",
      pulse["app_gates"].get("shown", 0) == 1
      and pulse["app_gates"].get("approved", 0) == 1
      and pulse["app_gates"].get("denied", 0) == 1,
      str(pulse["app_gates"]))

m = {
    "date": TODAY, "cycle": "", "work_s": 6 * 3600, "norm_s": 8 * 3600,
    "break_s": 0, "loss_s": 0, "loss_reasons": {},
    "loss_budget_s": 1800, "captcha": {}, "predicts": [],
    "clock_jumps": [], "unuseful_s": 0, "unuseful_hosts": {},
    "app_ok_s": pulse["app_ok_s"], "app_ok_hosts": pulse["app_ok_hosts"],
    "app_gates": pulse["app_gates"], "unverified_s": 0,
}
payload = judge_mod._verdict_payload(m)
check("_verdict_payload: app_focus_min/app_focus_hosts/app_gates",
      "app_focus_min" in payload and "app_focus_hosts" in payload
      and "app_gates" in payload, str(list(payload.keys())))
check("_verdict_payload: минуты фокуса совпадают с секундами дня",
      payload["app_focus_min"] == round(pulse["app_ok_s"] / 60),
      str(payload.get("app_focus_min")))

# нотация: те же данные (п.1 задания «нотации»)
_spec_n = importlib.util.spec_from_file_location(
    "notation", os.path.join(CORE, "notation.py"))
notation = importlib.util.module_from_spec(_spec_n)
_spec_n.loader.exec_module(notation)
data_json, _now_block = notation.build_payload(
    date_s=TODAY, level="risk", message="рискуешь провалить норму",
    live={"date": TODAY, "state": "work", "kind": "normal",
          "work_s_live": 6 * 3600, "unuseful_s": 0,
          "penalty": False, "remaining_s": 3600},
    conf={"notation_enabled": "on"})
data = json.loads(data_json)
check("нотация build_payload: приложения в данных критика",
      "app_focus_min" in data and "app_gates" in data,
      str(sorted(data.keys())))

# P3: clean_text сохраняет финальный знак
ct = notation.clean_text("Ну ты и разгильдяй! Целый день коту под хвост!")
check("P3: clean_text сохраняет финальный «!»",
      ct.endswith("!"), str(ct))
ct2 = notation.clean_text("Тишина. Полная.")
check("P3: clean_text сохраняет финальную точку",
      ct2.endswith("."), str(ct2))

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
