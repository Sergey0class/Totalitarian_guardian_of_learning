#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Тест «работа не у компьютера» Хранителя (v1.11.0).

Задание владельца (2026-12-02): тумблер в расширении, на время которого
капчи АФК НЕ приходят — ни в режиме норма, ни в режиме штраф; ученик
при этом считается работающим (тишина — не потеря); всё остальное
(метки сайтов, биты списания, нотации, вердикт) — как обычно. Вводится
для работы рядом с компьютером (доска, бумаги), когда трудно отвлекаться
на капчи.

Что проверяет суит:

  1. DAYLOG: событие away_work_on ставит флаг, закрывает открытый
     простой БЕЗ списания, гасит висящую проверку любого рода
     подтверждением (у idle — с возвратом уже списанного);
     away_work_off снимает флаг и переарм внезапных с грейсом;
     новый день — всегда Выкл; replay восстанавливает флаг.
  2. ЖИВОЙ ДЕМОН: тишина 30 минут в режиме — НИ потерь, НИ капч
     (обычный день и ШТРАФНОЙ день); внезапная проверка в прошлом —
     не стреляет, момент уезжает в будущее; ручной trigger_check
     закрыт; статус отдаёт away_work; вне смены тумблер не включить;
     после выключения обычные правила возвращаются (тишина снова
     открывает потерю и вооружает проверку).
  3. UI-ПОВЕРХНОСТЬ: /api/pulse/action знает команды, ext-состояние
     отдаёт флаг, в пульте расширения есть тумблер и он шлёт
     правильные команды.

Запуск:  python3 tests/test_away_work.py
"""
import importlib.util
import json
import os
import re
import shutil
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone

TMP = tempfile.mkdtemp(prefix="hranitel-away-")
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
    "HRANITEL_DRY_RUN": "1",
    "HRANITEL_WIPE_DRY": "1",
    "HRANITEL_EMULATION": "1",
    "HRANITEL_CORE_DIR": CORE,
    "HRANITEL_TEST_TODAY": TODAY,
    "HRANITEL_EVENING_BIN": "/bin/true",
    "HRANITEL_SOCKET": os.path.join(TMP, "pulse.sock"),
})
for d in ("state", "journal", "home", "logs"):
    os.makedirs(os.path.join(TMP, d), exist_ok=True)
sys.path.insert(0, CORE)

with open(os.environ["HRANITEL_CONF"], "w", encoding="utf-8") as f:
    f.write("loss_budget_minutes = 30\nuser = testuser\n")

import daylog                                       # noqa: E402
from common import STATE_PATH, PULSE_LOG, save_json  # noqa: E402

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


# ============================================== 1. daylog: события
print("\n[1] daylog: события away_work_on / away_work_off")

d = daylog.new_day(TODAY)
check("новый день: away_work по умолчанию Выкл",
      d.get("away_work") is False)

W0 = datetime(2026, 3, 2, 10, 0, tzinfo=timezone.utc)


def ev(etype, at, **kw):
    e = {"type": etype, "wall": at.isoformat()}
    e.update(kw)
    return e


d1 = daylog.new_day(TODAY)
daylog.apply_event(d1, ev("day_start", W0, ver=2, day_type=1))
# тишина открыла простой (порог обычного дня 900 с)
daylog.apply_event(d1, ev("afk_loss_start", W0 + timedelta(minutes=16)))
check("сцена: простой открыт", d1["afk_loss_start_wall"] is not None)
work_before = d1["work_s"]
loss_before = d1["loss_s"]
daylog.apply_event(d1, ev("away_work_on", W0 + timedelta(minutes=20)))
check("away_work_on: флаг поднят", d1.get("away_work") is True)
check("away_work_on: открытый простой закрыт БЕЗ списания",
      d1["afk_loss_start_wall"] is None
      and d1["loss_s"] == loss_before
      and d1["work_s"] == work_before,
      f"loss {loss_before}→{d1['loss_s']}, work {work_before}→{d1['work_s']}")
# интервал записан (для честного пересечения) и НЕ списан
check("away_work_on: прощённый интервал записан без списания",
      any(ent.get("charged") == 0 and not ent.get("refunded")
          for ent in d1.get("afk_refundable", [])),
      d1.get("afk_refundable", [])[-1:])
# событие — доказательство присутствия (НЕ ambient)
check("away_work_on: событие доказывает присутствие",
      d1.get("last_active_wall") == (W0 + timedelta(minutes=20)).isoformat())

# висящая idle-проверка гасится с возвратом списания
d2 = daylog.new_day(TODAY)
daylog.apply_event(d2, ev("day_start", W0, ver=2, day_type=1))
daylog.apply_event(d2, ev("afk_loss_start", W0 + timedelta(minutes=5)))
daylog.apply_event(d2, ev("captcha_shown", W0 + timedelta(minutes=7),
                          kind="idle", window_s=90,
                          afk_start=(W0 + timedelta(minutes=5)).isoformat()))
# опоздание списало кусок (моделируем напрямую: 300 с)
d2["loss_s"] += 300
d2["loss_reasons"]["captcha"] += 300
d2["captcha_intervals"].append(
    ((W0 + timedelta(minutes=5)).isoformat(),
     (W0 + timedelta(minutes=10)).isoformat()))
d2.setdefault("afk_refundable", []).append(
    {"start": (W0 + timedelta(minutes=5)).isoformat(),
     "end": (W0 + timedelta(minutes=10)).isoformat(),
     "charged": 300, "refunded": False})
loss_b = d2["loss_s"]
daylog.apply_event(d2, ev("away_work_on", W0 + timedelta(minutes=12)))
check("away_work_on: висящая idle-капча погашена",
      d2["captcha"]["shown_wall"] is None
      and d2["captcha"]["kind"] is None
      and d2["captcha"]["check_afk_start"] is None)
check("away_work_on: списанное за idle-проверку ВОЗВРАЩЕНО",
      d2["loss_s"] == loss_b - 300,
      f"{loss_b}→{d2['loss_s']}")

# висящая SUDDEN-проверка тоже гасится (без возврата — нечего)
d3 = daylog.new_day(TODAY)
daylog.apply_event(d3, ev("day_start", W0, ver=2, day_type=1))
daylog.apply_event(d3, ev("captcha_shown", W0 + timedelta(minutes=3),
                          kind="sudden", window_s=60))
daylog.apply_event(d3, ev("away_work_on", W0 + timedelta(minutes=4)))
check("away_work_on: висящая sudden-капча погашена",
      d3["captcha"]["shown_wall"] is None)

# off: флаг снят, следующая внезапная — с грейсом
d4 = daylog.new_day(TODAY)
daylog.apply_event(d4, ev("day_start", W0, ver=2, day_type=1))
daylog.apply_event(d4, ev("away_work_on", W0 + timedelta(minutes=10)))
daylog.apply_event(d4, ev("away_work_off", W0 + timedelta(minutes=30)))
check("away_work_off: флаг снят", d4.get("away_work") is False)
nw = d4["captcha"].get("next_wall")
import rules as rules_mod                                    # noqa: E402
grace = int(rules_mod.rules()["check_grace_break_s"])
from daylog import _parse_wall                               # noqa: E402
nw_dt = nw if isinstance(nw, datetime) else _parse_wall(nw)
min_next = W0 + timedelta(minutes=30) + timedelta(seconds=grace)
check(f"away_work_off: внезапная переарм с грейсом (≥ {grace} с)",
      nw_dt is not None and nw_dt >= min_next, f"next={nw}, минимум={min_next}")

# replay восстанавливает флаг
d5 = daylog.new_day(TODAY)
daylog.apply_event(d5, ev("day_start", W0, ver=2, day_type=1))
daylog.apply_event(d5, ev("away_work_on", W0 + timedelta(minutes=2)))
daylog.apply_event(d5, ev("agent_seen", W0 + timedelta(minutes=3)))
daylog.apply_event(d5, ev("away_work_off", W0 + timedelta(minutes=40)))
daylog.apply_event(d5, ev("away_work_on", W0 + timedelta(minutes=50)))
check("replay-совместимость: события применяются без ошибок",
      d5.get("away_work") is True)

# ============================================== 2. живой демон
print("\n[2] Живой демон: тишина без потерь и капч, в любом режиме")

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


def at(h, m=0):
    return D0 + timedelta(hours=h, minutes=m)


def open_logs():
    try:
        os.remove(PULSE_LOG)
    except OSError:
        pass


# --- вне смены тумблер не включается
vset(at(8))
p1 = pulse_core.Pulse()
p1.tick()
r = p1.handle({"cmd": "away_work_on"})
check("вне смены: тумблер НЕ включается (ошибка)",
      r.get("ok") is False, str(r))

# --- обычный день: старт, тумблер, тишина 30 минут
open_logs()
vset(at(9))
p1.handle({"cmd": "start_day"})
r = p1.handle({"cmd": "away_work_on"})
check("в работу: тумблер включается", r.get("ok") is True, str(r))
vset(at(9, 30))
p1.tick()
work_mid = p1.status()["work_s"]
check("статус: away_work виден клиенту",
      p1.status().get("away_work") is True)
# тишина 30 минут (порог обычного дня — 15 мин)
p1.handle({"cmd": "idle", "idle_ms": 30 * 60 * 1000})
vset(at(10))
p1.tick()
st = p1.status()
types = [e.get("type") for e in pulse_events(TODAY)]
check("тишина 30 мин в режиме: потери НЕ открылись",
      "afk_loss_start" not in types and not st["afk_active"], types)
check("тишина 30 мин в режиме: капча НЕ показана",
      "captcha_shown" not in types and not st["captcha"]["pending"],
      types)
check("тишина 30 мин в режиме: работа продолжает течь",
      st["work_s"] > work_mid, f"{work_mid} → {st['work_s']}")

# --- повторное включение — «уже включён», не падает
r = p1.handle({"cmd": "away_work_on"})
check("повторное away_work_on: уже включён (ok)", r.get("ok") is True)

# --- внезапная проверка: момент в прошлом — не стреляет
cap = p1.day["captcha"]
cap["next_wall"] = at(9, 40)
vset(at(10, 5))
p1.tick()
types = [e.get("type") for e in pulse_events(TODAY)]
check("внезапная (момент прошёл): НЕ стреляет в режиме",
      "captcha_shown" not in types, types)
nw = p1.day["captcha"].get("next_wall")
check("внезапная: момент уехал в будущее (не мгновенный выстрел)",
      nw is not None and nw > at(10, 5), str(nw))

# --- ручной запуск проверки закрыт
r = p1.handle({"cmd": "trigger_check", "kind": "sudden"})
check("trigger_check в режиме: закрыт с внятной ошибкой",
      r.get("ok") is False and "не у компьютера" in r.get("error", ""),
      str(r))

# --- всё остальное идёт как обычно: бит неполезного времени считается
r = p1.handle({"cmd": "unuseful_beat", "host": "youtube.com",
               "section": "", "s": 60})
check("в режиме: биты неполезного времени считаются как обычно",
      r.get("ok") is True and r.get("counted") is True, str(r))
check("в режиме: unuseful_s растёт",
      p1.day.get("unuseful_s", 0) >= 60, p1.day.get("unuseful_s"))

# --- выключение: обычные правила возвращаются
vset(at(10, 10))
r = p1.handle({"cmd": "away_work_off"})
check("тумблер выключается", r.get("ok") is True
      and p1.status().get("away_work") is False, str(r))
# тишина снова открывает потерю (порог обычного дня)
p1.handle({"cmd": "idle", "idle_ms": 16 * 60 * 1000})
vset(at(10, 12))
p1.tick()
types = [e.get("type") for e in pulse_events(TODAY)]
check("после выключения: тишина снова открывает потерю",
      "afk_loss_start" in types, types)
check("после выключения: idle-капча вооружается",
      "captcha_shown" in types
      and any(e.get("kind") == "idle" for e in pulse_events(TODAY)
              if e.get("type") == "captcha_shown"), types)

# --- ШТРАФНОЙ день: в режиме тишина 10 минут — без потерь и капч
open_logs()
TODAY2 = "2026-03-03"
save_json(STATE_PATH, dict(json.load(open(STATE_PATH, encoding="utf-8")),
                           penalty_active_date=TODAY2))
D1 = datetime(2026, 3, 3, tzinfo=timezone.utc)


def at2(h, m=0):
    return D1 + timedelta(hours=h, minutes=m)


vset(at2(9))
p2 = pulse_core.Pulse()
p2.tick()
check("сцена 2: день ШТРАФНОЙ", p2.penalty_today() is True)
p2.handle({"cmd": "start_day"})
p2.handle({"cmd": "away_work_on"})
vset(at2(9, 30))
p2.tick()
# порог штрафного дня — 180 с: 10 минут тишины без режима = потеря+капча
p2.handle({"cmd": "idle", "idle_ms": 10 * 60 * 1000})
vset(at2(9, 35))
p2.tick()
st2 = p2.status()
types2 = [e.get("type") for e in pulse_events(TODAY2)]
check("ШТРАФНОЙ день, режим: тишина 10 мин — БЕЗ потерь",
      "afk_loss_start" not in types2 and not st2["afk_active"], types2)
check("ШТРАФНОЙ день, режим: капча НЕ приходит",
      "captcha_shown" not in types2 and not st2["captcha"]["pending"],
      types2)

# рестарт демона в середине режима — флаг переживает
vset(at2(9, 40))
p3 = pulse_core.Pulse()
p3.tick()
check("рестарт демона: режим «работа не у компьютера» переживает",
      p3.status().get("away_work") is True)

# --- включение гасит висящую проверку и открытый простой (демон)
open_logs()
vset(at2(11))
p4 = pulse_core.Pulse()
p4.tick()
p4.handle({"cmd": "start_day"})
p4.handle({"cmd": "away_work_off"})
vset(at2(11, 2))
p4.tick()
# тишина открыла простой и вооружила idle-капчу
p4.handle({"cmd": "idle", "idle_ms": 10 * 60 * 1000})
vset(at2(11, 5))
p4.tick()
types4 = [e.get("type") for e in pulse_events(TODAY2)]
check("сцена 3: idle-капча висит",
      "captcha_shown" in types4 and p4.status()["captcha"]["pending"])
# тумблер: капча гасится, простой прощён
p4.handle({"cmd": "away_work_on"})
st4 = p4.status()
loss4 = st4["loss_s"]
check("тумблер при висящей капче: проверка погашена",
      not st4["captcha"]["pending"])
check("тумблер при открытом простое: прощён без списания",
      not st4["afk_active"] and loss4 == 0,
      f"afk={st4['afk_active']}, loss={loss4}")

# ============================================== 3. UI-поверхность
print("\n[3] UI и расширение: команда, состояние, тумблер")

ui_src = open(os.path.join(CORE, "ui_server.py"),
              encoding="utf-8").read()
check("ui_server: /api/pulse/action знает away_work_on/off",
      '"away_work_on": {"cmd": "away_work_on"}' in ui_src
      and '"away_work_off": {"cmd": "away_work_off"}' in ui_src)
check("ui_server: ext-состояние отдаёт флаг away_work",
      '"away_work": bool(st.get("away_work"))' in ui_src)

pop_html = open(os.path.join(REPO, "extension", "popup.html"),
                encoding="utf-8").read()
check("пульт: тумблер «Работа не у компьютера» есть",
      "Работа не у компьютера" in pop_html and "away-toggle" in pop_html)
pop_js = open(os.path.join(REPO, "extension", "popup.js"),
              encoding="utf-8").read()
check("пульт: шлёт away_work_on при включении",
      '"away_work_on"' in pop_js)
check("пульт: шлёт away_work_off при выключении",
      '"away_work_off"' in pop_js)
check("пульт: читает флаг из ext-состояния",
      "st.away_work" in pop_js)
check("пульт: тумблер не перерисовывают во время запроса (анти-дребезг)",
      "awayPending" in pop_js)

man = json.load(open(os.path.join(REPO, "extension", "manifest.json"),
                     encoding="utf-8"))
check("манифест расширения — 1.14.8", man.get("version") == "1.14.8")

# --- v1.11.0-ревью (P2): поведенческий прогон HTTP-пути (fallback —
# демон на сокете не отвечает): ручная проверка из диагностики НЕ
# обходит режим «работа не у компьютера»; тумблер при лежащем демоне
# отказывает честно (не «Неизвестная команда»)
import ui_server                                    # noqa: E402
from common import append_event                     # noqa: E402
vset(at2(12))
check("fallback _fallback_status: отдаёт away_work=True",
      ui_server._fallback_status().get("away_work") is True,
      str(ui_server._fallback_status().get("away_work")))
check("fallback get_ext_state: отдаёт away_work=True",
      ui_server.get_ext_state().get("away_work") is True,
      str(ui_server.get_ext_state().get("away_work")))
r1 = ui_server.dispatch_pulse_action("trigger_check", {})
check("fallback: ручная проверка в away-режиме отклонена",
      r1.get("ok") is False
      and "работа не у компьютера" in r1.get("error", ""), str(r1))
append_event(PULSE_LOG, {"type": "away_work_off",
                         "wall": at2(12, 1).isoformat(),
                         "mono": round(time.monotonic(), 3)})
check("fallback: после away_work_off статус away_work=False",
      ui_server._fallback_status().get("away_work") is False)
r2 = ui_server.dispatch_pulse_action("trigger_check", {})
check("fallback: после выключения тумблера проверка снова доступна",
      r2.get("ok") is True, str(r2))
_asked = []
_orig_ask = ui_server._pulse_ask
ui_server._pulse_ask = lambda msg: (_asked.append(msg) or {"ok": True, "via": "socket"})
try:
    r_live = ui_server.dispatch_pulse_action("trigger_check", {"kind": "sudden"})
finally:
    ui_server._pulse_ask = _orig_ask
check("живой демон: trigger_check уходит в сокет демона (не мимо self.day)",
      r_live.get("via") == "socket"
      and _asked == [{"cmd": "trigger_check", "kind": "sudden"}],
      str((r_live, _asked)))
r3 = ui_server.dispatch_pulse_action("away_work_on", {})
check("fallback: тумблер при лежащем демоне — честный отказ",
      r3.get("ok") is False
      and "Демон Пульса недоступен" in r3.get("error", ""), str(r3))

# ============================================== итог
print("\n" + "=" * 60)
print(f"ИТОГО: {len(PASSED)} ОК, {len(FAILED)} ПАДА")
if FAILED:
    print("ПРОВАЛЕНЫ:")
    for name in FAILED:
        print(f"  - {name}")
    sys.exit(1)
# v1.12.0 (P3 ревью Р2): автономный прогон оставлял временный каталог
# (сотни прогонов в песочнице ревью = мусор) — убираем за собой
shutil.rmtree(TMP, ignore_errors=True)
print("ВСЕ ТЕСТЫ ПРОЙДЕНЫ")
