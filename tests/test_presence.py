#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""П1 «Одна проверка присутствия» (v1.6.0) — боевые тесты.

Решение владельца (Журнал_будущего_патча.md, П1; команда «П1 вводи,
пороги настраиваются также перед годом»): АФК-детект и капча по
таймеру объединяются в ОДНУ проверку:
  - окно «Ты здесь?» показывается ПО СОБЫТИЮ бездействия, не по
    расписанию (обычный день: тишина ~15 мин, окно ~10 мин;
    штрафной: ~3 мин, 90 с — заводские, всё в «Правилах года»);
  - кнопка «Я здесь» ПРОЩАЕТ тишину: чтение и размышление — работа;
  - ввод (печать/мышь) проверку снимает, но тишину НЕ прощает;
  - РЕДКИЕ внезапные проверки при активности (анти-джигглер):
    живому человеку почти бесплатны, снимаются только кнопкой;
  - случайность (джиттер порога + пуассон внезапных) — слой защиты
    от подстроенного «графика тишины».

Проверяется на НАСТОЯЩИХ core/daylog, core/pulse-core, core/punish,
core/rules. Запуск:  python3 tests/test_presence.py
"""
import json
import os
import shutil
import sys
import tempfile
from datetime import datetime, timedelta, timezone

TMP = tempfile.mkdtemp(prefix="hranitel-presence-")
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, ".."))
CORE = os.path.join(REPO, "core")
TODAY = "2026-11-30"

os.environ.update({
    "HRANITEL_STATE_DIR": os.path.join(TMP, "state"),
    "HRANITEL_JOURNAL_DIR": os.path.join(TMP, "journal"),
    "HRANITEL_CONF": os.path.join(TMP, "hranitel.conf"),
    "HRANITEL_HOME": os.path.join(TMP, "home"),
    "HRANITEL_TEST_TODAY": TODAY,
    "HRANITEL_DRY_RUN": "1",
    "HRANITEL_WIPE_DRY": "1",
    "HRANITEL_CORE_DIR": CORE,
    # П1 по умолчанию: тишина 900, окно 600, джиттер выкл (точность
    # проверок), внезапные выкл (включаются адресно ниже)
    "HRANITEL_RULE_PRESENCE_IDLE_S": "900",
    "HRANITEL_RULE_PRESENCE_WINDOW_S": "600",
    "HRANITEL_RULE_PRESENCE_IDLE_JITTER_PCT": "0",
    "HRANITEL_RULE_SUDDEN_CHECK_MEAN_S": "0",
})
sys.path.insert(0, CORE)

import common                                    # noqa: E402
import daylog                                    # noqa: E402
from daylog import apply_event, new_day, next_sudden   # noqa: E402
import punish                                    # noqa: E402

# pulse-core.py (дефис в имени) — как в эмуляторе года
import importlib.util                            # noqa: E402
_spec = importlib.util.spec_from_file_location(
    "pulse_core", os.path.join(CORE, "pulse-core.py"))
pulse_core = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(pulse_core)

PASSED, FAILED = [], []


def check(name, cond, extra=""):
    if cond:
        PASSED.append(name)
        print(f"  ОК    {name}")
    else:
        FAILED.append(name)
        print(f"  ПАДА  {name}  {extra}")


def ev(t_s, typ, **kw):
    w = (datetime.strptime(TODAY, "%Y-%m-%d")
         + timedelta(seconds=t_s)).replace(tzinfo=timezone.utc).isoformat()
    d = {"type": typ, "wall": w, "mono": float(t_s)}
    d.update(kw)
    return d


def play(events):
    day = new_day(TODAY)
    for e in events:
        apply_event(day, e)
    return day


# ============================================== ЧАСТЬ 1. daylog: прощение
print("\n[1] Кнопка «Я здесь» прощает тишину (ядро П1)")
# тишина с 10:00; порог 900 с -> проверка в 10:15; кнопка в 10:20;
# окно 600 с: 5 мин ожидания внутри окна
day = play([ev(0, "day_start"),
            ev(36000, "afk_loss_start", at="2026-11-30T10:00:00+00:00"),
            ev(36900, "captcha_shown", kind="idle", window_s=600,
               afk_start="2026-11-30T10:00:00+00:00"),
            ev(37200, "captcha_ok"),
            ev(40800, "day_close", by="user")])
check("тишина 20 мин, кнопка в окне: потерь НЕТ",
      day["loss_s"] == 0, day["loss_s"])
check("тишина осталась работой (зачтена целиком)",
      day["work_s"] > 7.5 * 3600, round(day["work_s"]))
check("возврат помечен (повторно не вернётся)",
      all(e.get("refunded") for e in day["afk_refundable"]))

print("\n[2] Ввод раньше кнопки: списание возвращается")
# шевеление в 10:19 (простой закрыт и СПИСАН), кнопка в 10:20
day = play([ev(0, "day_start"),
            ev(36000, "afk_loss_start", at="2026-11-30T10:00:00+00:00"),
            ev(36900, "captcha_shown", kind="idle", window_s=600,
               afk_start="2026-11-30T10:00:00+00:00"),
            ev(37140, "afk_loss_end"),
            ev(37200, "captcha_ok"),
            ev(40800, "day_close", by="user")])
check("списанные 19 мин тишины ВОЗВРАЩЕНЫ кнопкой",
      day["loss_s"] == 0, day["loss_s"])
check("работа восстановлена", day["work_s"] > 7.5 * 3600, round(day["work_s"]))

print("\n[3] Ввод без кнопки: тишина НЕ прощается (как в v1.4)")
day = play([ev(0, "day_start"),
            ev(36000, "afk_loss_start", at="2026-11-30T10:00:00+00:00"),
            ev(36900, "captcha_shown", kind="idle", window_s=600,
               afk_start="2026-11-30T10:00:00+00:00"),
            ev(37140, "afk_loss_end"),
            # проверку сняла активность — auto
            ev(37141, "captcha_ok", auto=True),
            ev(40800, "day_close", by="user")])
check("19 мин тишины остались потерей (auto не прощает)",
      abs(day["loss_s"] - 1140) < 1, day["loss_s"])
check("возврата нет", not any(e.get("refunded")
                              for e in day["afk_refundable"]))

print("\n[4] Ушёл на 40 мин, окна не заметил: провал + честный счёт")
# порог 900 -> окно 10:15..10:25 провалено; вернулся в 10:40
day = play([ev(0, "day_start"),
            ev(36000, "afk_loss_start", at="2026-11-30T10:00:00+00:00"),
            ev(36900, "captcha_shown", kind="idle", window_s=600,
               afk_start="2026-11-30T10:00:00+00:00"),
            ev(37500, "captcha_fail"),
            ev(38400, "afk_loss_end"),
            ev(43200, "day_close", by="user")])
total = day["loss_s"]
check("40 мин отсутствия = 40 мин потерь, без двойного счёта",
      abs(total - 2400) < 1, total)
check("разбивка: окно 600 в captcha, остаток в afk",
      abs(day["loss_reasons"]["captcha"] - 600) < 1
      and abs(day["loss_reasons"]["afk"] - 1800) < 1,
      day["loss_reasons"])

print("\n[5] Внезапная проверка: кнопка — ок, провал — окно в потери")
day = play([ev(0, "day_start"),
            ev(36000, "captcha_shown", kind="sudden", window_s=120),
            ev(36030, "captcha_ok"),
            ev(43200, "day_close", by="user")])
check("внезапная подтверждена за 30 с: потерь нет",
      day["loss_s"] == 0, day["loss_s"])
day = play([ev(0, "day_start"),
            ev(36000, "captcha_shown", kind="sudden", window_s=120),
            ev(36120, "captcha_fail"),
            ev(43200, "day_close", by="user")])
check("внезапная провалена: 120 с (окно) в потери",
      abs(day["loss_s"] - 120) < 1, day["loss_s"])

print("\n[6] Старые журналы (до v1.6.0, без kind) работают как раньше")
day = play([ev(0, "day_start"),
            ev(36000, "captcha_shown", window_s=300),
            ev(36480, "captcha_ok"),
            ev(43200, "day_close", by="user")])
check("v1.5: ответ через 8 мин при окне 5 — 480 с потерь",
      abs(day["loss_reasons"]["captcha"] - 480) < 1,
      day["loss_reasons"])
day = play([ev(0, "day_start"),
            ev(36000, "afk_loss_start", at="2026-11-30T10:00:00+00:00"),
            ev(36900, "captcha_shown", kind="idle", window_s=600,
               afk_start="2026-11-30T10:00:00+00:00"),
            ev(37140, "afk_loss_end"),
            ev(37200, "captcha_ok"),
            # повторный клик по зависшему окну — уже не действует
            ev(37260, "captcha_ok"),
            ev(43200, "day_close", by="user")])
check("повторная кнопка не списывает и не возвращает дважды",
      day["loss_s"] == 0, day["loss_s"])

print("\n[7] Возврат привязан к СВОЕМУ интервалу тишины")
# две тишины; кнопка подтверждает только вторую
a1 = "2026-11-30T10:00:00+00:00"
a2 = "2026-11-30T12:00:00+00:00"
day = play([ev(0, "day_start"),
            ev(36000, "afk_loss_start", at=a1),
            ev(36900, "captcha_shown", kind="idle", window_s=600,
               afk_start=a1),
            ev(37500, "captcha_fail"),          # первую не нажал
            ev(38400, "afk_loss_end"),
            ev(43200, "afk_loss_start", at=a2),
            ev(44100, "captcha_shown", kind="idle", window_s=600,
               afk_start=a2),
            ev(44160, "afk_loss_end"),       # 16 мин тишины
            ev(44400, "captcha_ok"),        # кнопку нажал потом
            ev(50400, "day_close", by="user")])
check("первая тишина (40 мин) — в потерях",
      day["loss_reasons"]["afk"] + day["loss_reasons"]["captcha"] > 2000,
      day["loss_reasons"])
check("вторая тишина (16 мин) прощена кнопкой",
      abs(day["loss_s"] - 2400) < 1, day["loss_s"])

print("\n[8] next_sudden: случайность с клампами, 0 = никогда")
w0 = datetime(2026, 11, 30, 9, 0, tzinfo=timezone.utc)
os.environ["HRANITEL_RULE_CHECK_MIN_GAP_S"] = "900"
nxt = next_sudden(w0, w0, avg_interval_s=600)
check("кламп снизу: не чаще 900 с",
      900 <= (nxt - w0).total_seconds() <= 1800, nxt)
os.environ["HRANITEL_RULE_SUDDEN_CHECK_MEAN_S"] = "0"
check("средний 0 = внезапных нет", next_sudden(w0, w0) is None)
os.environ["HRANITEL_RULE_SUDDEN_CHECK_MEAN_S"] = "7200"
deltas = [(next_sudden(w0, w0) - w0).total_seconds() for _ in range(200)]
check("клампы соблюдаются (900..21600 с) и есть разброс",
      all(900 <= d <= 21600 for d in deltas) and len(set(deltas)) > 100,
      (min(deltas), max(deltas)))
os.environ["HRANITEL_RULE_SUDDEN_CHECK_MEAN_S"] = "0"   # вернуть как было
del os.environ["HRANITEL_RULE_CHECK_MIN_GAP_S"]


# ============================================ ЧАСТЬ 2. демон: события
def write_state(penalty=False):
    os.makedirs(common.STATE_DIR, exist_ok=True)
    st = {
        "year_start": TODAY, "cycle_anchor": TODAY,
        "schedule": {"work_days": 4, "rest_days": 1},
        "loss_budget_minutes": 30, "xp_norm": 4.0, "xp_skip": 4.0,
        "skips_year": 0, "fails_year": 0, "worked_days_total": 0,
        "work_days_on_schedule": 0, "vacation_balance": 0,
        "strict_work_days_left": 0,
        "penalty_work_days_left": 0, "penalty_active_date":
            TODAY if penalty else None,
    }
    with open(common.STATE_PATH, "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False)


def fresh(penalty=False):
    """Новый демон: чистый журнал, состояние, время 09:00."""
    for d in (common.STATE_DIR, os.path.dirname(common.PULSE_LOG)):
        os.makedirs(d, exist_ok=True)
    if os.path.exists(common.PULSE_LOG):
        os.unlink(common.PULSE_LOG)
    write_state(penalty)
    p = pulse_core.Pulse()
    return p


_last_agent_beat = {"t": None}


def at(p, t_s):
    """Перевести время демона на t_s секунд суток и тикнуть.

    v1.7.0 (баг №13): заодно — сердцебиение агента раз в 60 с
    моделируемого времени (настоящий агент шлёт agent_seen именно так;
    без него работа дня «не подтверждена наблюдением» и не зачитывается).
    """
    dt = (datetime.strptime(TODAY, "%Y-%m-%d")
          + timedelta(seconds=t_s)).replace(tzinfo=timezone.utc)
    pulse_core.TEST_NOW = dt.isoformat()
    pulse_core.TEST_MONO = str(dt.timestamp())
    if _last_agent_beat["t"] is None or t_s - _last_agent_beat["t"] >= 60:
        _last_agent_beat["t"] = t_s
        p.handle({"cmd": "agent_seen"})
    p.tick()


print("\n[9] Проверка возникает ПО СОБЫТИЮ тишины (не по расписанию)")
p = fresh()
at(p, 9 * 3600)
assert p.handle({"cmd": "start_day"})["ok"]
# агент жив, ввод активен; тишина растёт от 10:00
for s in range(10 * 3600, 10 * 3600 + 901, 60):
    at(p, s)
    p.handle({"cmd": "idle", "idle_ms": (s - 10 * 3600) * 1000})
st = p.status()
cap = st["captcha"]
check("проверка вооружена на 15-й минуте тишины",
      cap["pending"] and cap["kind"] == "idle", cap)
check("окно обычного дня 600 с (10 мин)", cap["window_s"] == 600,
      cap["window_s"])
check("статус без next_in/эскалаций (момент — секрет)",
      "next_in" not in cap and "escalate2_s" not in cap, cap)
check("дедлайн ~600 с", 540 <= (cap["deadline_in"] or 0) <= 600,
      cap["deadline_in"])
check("порог тишины в потерях уже открыт",
      p.day["afk_loss_start_wall"] is not None)

print("\n[10] Кнопка в окне: тишина прощена целиком")
assert p.handle({"cmd": "captcha_ok"})["ok"]
st = p.status()
check("потерь ноль (тишина 15+ мин прощена)",
      st["loss_s"] == 0, st["loss_s"])
check("работа тикает дальше", st["work_s"] > 0)

print("\n[11] Вернулся и застукал окно до дедлайна: тоже прощено")
p = fresh()
at(p, 9 * 3600)
p.handle({"cmd": "start_day"})
# тишина с 10:00, порог 900; вернулся в 10:19 (1140 с) — начал печатать
for s in range(10 * 3600, 10 * 3600 + 1141, 60):
    at(p, s)
    p.handle({"cmd": "idle", "idle_ms": (s - 10 * 3600) * 1000})
p.handle({"cmd": "idle", "idle_ms": 5000})   # ввод: проверка снята auto
st = p.status()
check("проверка снята активностью (auto)",
      not st["captcha"]["pending"])
check("тишина до ввода осталась потерей (19 мин)",
      abs(st["loss_s"] - 1140) < 90, st["loss_s"])

print("\n[12] Не ответил за окно: провал, затем честное закрытие")
p = fresh()
at(p, 9 * 3600)
p.handle({"cmd": "start_day"})
for s in range(10 * 3600, 10 * 3600 + 901, 60):
    at(p, s)
    p.handle({"cmd": "idle", "idle_ms": (s - 10 * 3600) * 1000})
# агент молчит, но проверку он ВИДЕЛ (agent_seen) — держим время
for s in range(10 * 3600 + 960, 10 * 3600 + 2401, 60):
    at(p, s)      # тишина продолжается, отчётов нет — агент «умер»
at(p, 10 * 3600 + 2400)
# агент ожил и сообщил ввод
p.handle({"cmd": "idle", "idle_ms": 3000})
day = p.day
check("провал зафиксирован, окно списано",
      day["loss_reasons"]["captcha"] >= 500,
      day["loss_reasons"])
check("простой закрыт вводом, всего ~40 мин без двойного счёта",
      abs(day["loss_s"] - 2400) < 120, round(day["loss_s"]))

print("\n[13] Агент мёртв весь час: дедлайн откладывается, казни нет")
p = fresh()
at(p, 9 * 3600)
p.handle({"cmd": "start_day"})
for s in range(10 * 3600, 10 * 3600 + 901, 60):
    at(p, s)
    p.handle({"cmd": "idle", "idle_ms": (s - 10 * 3600) * 1000})
holds_before = p.day["captcha"].get("agent_holds", 0)
# агент умер СРАЗУ после вооружения; дедлайн прошёл дважды
at(p, 10 * 3600 + 900 + 700)
at(p, 10 * 3600 + 900 + 1300)
check("дедлайн отложен (окно никто не мог увидеть)",
      p.day["captcha"].get("agent_holds", 0) > holds_before
      and p.day["captcha"]["shown_wall"] is not None,
      p.day["captcha"].get("agent_holds"))
fails = [e for e in daylog.read_events(common.PULSE_LOG,
                                       day_prefix=TODAY)
         if e["type"] == "captcha_fail"]
check("captcha_fail ещё не было", not fails, len(fails))

print("\n[14] Внезапные проверки: только при активности, только кнопка")
os.environ["HRANITEL_RULE_SUDDEN_CHECK_MEAN_S"] = "600"
os.environ["HRANITEL_RULE_CHECK_MIN_GAP_S"] = "900"
p = fresh()
at(p, 9 * 3600)
p.handle({"cmd": "start_day"})
shown = 0
for s in range(9 * 3600 + 610, 9 * 3600 + 3600, 30):
    at(p, s)
    p.handle({"cmd": "idle", "idle_ms": 1000})   # жив и активен
    if p.status()["captcha"]["pending"]:
        shown += 1
        assert p.handle({"cmd": "captcha_ok"})["ok"]
check("внезапные проверки приходят (kind=sudden)", shown >= 1, shown)
kinds = {e.get("kind") for e in daylog.read_events(common.PULSE_LOG,
                                                   day_prefix=TODAY)
         if e["type"] == "captcha_shown"}
check("все внезапные — kind=sudden, ввод их НЕ снимал",
      kinds == {"sudden"}, kinds)
check("внезапные при ответе — без потерь", p.status()["loss_s"] == 0)
# при ОТКРЫТОМ простое внезапная не стреляет: тишину ловит
# проверка «по тишины» (мин-gap 4500: внезапная физически не успевает
# выстрелить до порога тишины — проверяем именно период простоя)
p2 = fresh()
at(p2, 9 * 3600)
p2.handle({"cmd": "start_day"})
os.environ["HRANITEL_RULE_SUDDEN_CHECK_MEAN_S"] = "600"
os.environ["HRANITEL_RULE_CHECK_MIN_GAP_S"] = "4500"
for s in range(10 * 3600, 10 * 3600 + 1801, 60):
    at(p2, s)
    p2.handle({"cmd": "idle", "idle_ms": (s - 10 * 3600) * 1000})
events2 = daylog.read_events(common.PULSE_LOG, day_prefix=TODAY)
idle_shown = [e for e in events2
              if e["type"] == "captcha_shown" and e.get("kind") == "idle"]
sudden_shown = [e for e in events2
                if e["type"] == "captcha_shown" and e.get("kind") == "sudden"]
check("проверка «по тишины» пришла, внезапных в простое НЕТ",
      idle_shown and not sudden_shown,
      (len(idle_shown), len(sudden_shown)))
os.environ["HRANITEL_RULE_SUDDEN_CHECK_MEAN_S"] = "0"   # вернуть как было
del os.environ["HRANITEL_RULE_CHECK_MIN_GAP_S"]

print("\n[15] Штрафной день: тишина 180 с, окно 90 с")
os.environ["HRANITEL_RULE_PRESENCE_IDLE_PENALTY_S"] = "180"
os.environ["HRANITEL_RULE_PRESENCE_WINDOW_PENALTY_S"] = "90"
p = fresh(penalty=True)
at(p, 9 * 3600)
p.handle({"cmd": "start_day"})
for s in range(10 * 3600, 10 * 3600 + 241, 30):
    at(p, s)
    p.handle({"cmd": "idle", "idle_ms": (s - 10 * 3600) * 1000})
cap = p.status()["captcha"]
check("в штрафной день проверка на 3-й минуте тишины",
      cap["pending"] and cap["kind"] == "idle", cap)
check("окно 90 с", cap["window_s"] == 90, cap["window_s"])
check("бюджет потерь 0 (как раньше)",
      p.status()["loss_budget_s"] == 0)
del os.environ["HRANITEL_RULE_PRESENCE_IDLE_PENALTY_S"]
del os.environ["HRANITEL_RULE_PRESENCE_WINDOW_PENALTY_S"]

print("\n[16] Дневной лимит проверок: после N — тишина просто в потери")
os.environ["HRANITEL_RULE_CHECK_MAX_PER_DAY"] = "2"
p = fresh()
at(p, 9 * 3600)
p.handle({"cmd": "start_day"})
armed = 0
for episode in range(4):
    # тишина 20 мин -> проверка (или нет) -> ввод
    for s in range(10 * 3600 + episode * 1800,
                   10 * 3600 + episode * 1800 + 1201, 60):
        at(p, s)
        p.handle({"cmd": "idle",
                  "idle_ms": (s - (10 * 3600 + episode * 1800)) * 1000})
    if p.day["captcha"]["shown_wall"]:
        armed += 1
        p.handle({"cmd": "captcha_ok"})
    p.handle({"cmd": "idle", "idle_ms": 0})
check("вооружено ровно 2 проверки (лимит дня)", armed == 2, armed)
check("третья-четвёртая тишина копится в потери без проверки",
      p.status()["loss_s"] > 0, round(p.status()["loss_s"]))
del os.environ["HRANITEL_RULE_CHECK_MAX_PER_DAY"]

print("\n[17] Джиттер порога: скачет между эпизодами, в границах")
os.environ["HRANITEL_RULE_PRESENCE_IDLE_JITTER_PCT"] = "20"
os.environ["HRANITEL_RULE_PRESENCE_IDLE_S"] = "600"
p = fresh()
at(p, 9 * 3600)
p.handle({"cmd": "start_day"})
thresholds = []
for episode in range(25):
    p._reroll_idle_jitter()
    thresholds.append(p._jittered_threshold())
    # закрыть эпизод, чтобы множитель переразыгрался
    p.handle({"cmd": "idle", "idle_ms": 0})
check("все пороги в границах 480..720 (600 ± 20 %)",
      all(480 <= t <= 720 for t in thresholds),
      (min(thresholds), max(thresholds)))
check("пороги различаются (случайность жива)",
      len(set(thresholds)) > 10, len(set(thresholds)))
# вернуть заводские для следующих секций
os.environ["HRANITEL_RULE_PRESENCE_IDLE_JITTER_PCT"] = "0"
os.environ["HRANITEL_RULE_PRESENCE_IDLE_S"] = "900"

print("\n[18] Кнопки дня гасят проверку (и прощают тишину)")
p = fresh()
at(p, 9 * 3600)
p.handle({"cmd": "start_day"})
for s in range(10 * 3600, 10 * 3600 + 901, 60):
    at(p, s)
    p.handle({"cmd": "idle", "idle_ms": (s - 10 * 3600) * 1000})
assert p.status()["captcha"]["pending"]
r = p.handle({"cmd": "break"})     # кнопка «Перерыв» = присутствие
check("перерыв закрыл проверку", r["ok"] and
      not p.status()["captcha"]["pending"])
check("тишина прощена (потерь нет)", p.status()["loss_s"] == 0,
      p.status()["loss_s"])
p.handle({"cmd": "back"})
# и закрытие дня
for s in range(11 * 3600, 11 * 3600 + 901, 60):
    at(p, s)
    p.handle({"cmd": "idle", "idle_ms": (s - 11 * 3600) * 1000})
assert p.status()["captcha"]["pending"]
p.handle({"cmd": "close_day"})
fails = [e for e in daylog.read_events(common.PULSE_LOG,
                                       day_prefix=TODAY)
         if e["type"] == "captcha_fail"]
check("закрытие дня погасило проверку без провала", not fails, len(fails))

print("\n[19] Параметры из правил года: всё настраивается перед годом")
os.environ["HRANITEL_RULE_PRESENCE_IDLE_S"] = "1200"
os.environ["HRANITEL_RULE_PRESENCE_WINDOW_S"] = "300"
params = punish.check_params_for({}, TODAY)
check("presence_idle_s=1200 применился", params["idle_s"] == 1200, params)
check("presence_window_s=300 применился", params["window_s"] == 300, params)
check("внезапное окно 120 с из правил",
      params["sudden_window_s"] == 120, params)
os.environ["HRANITEL_RULE_PRESENCE_IDLE_S"] = "900"
os.environ["HRANITEL_RULE_PRESENCE_WINDOW_S"] = "600"
# старые ключи v1.5 читаются как синонимы (чужой конфиг не теряется).
# env ГЛАВНЕЕ конфига — поэтому на время проверки env снимаем
del os.environ["HRANITEL_RULE_PRESENCE_IDLE_S"]
del os.environ["HRANITEL_RULE_PRESENCE_WINDOW_S"]
with open(common.CONF_PATH, "w", encoding="utf-8") as f:
    f.write("idle_loss_threshold_s = 240\ncaptcha_window_s = 270\n")
p = fresh()
check("старый idle_loss_threshold_s=240 действует",
      p._base_idle_threshold() == 240, p._base_idle_threshold())
check("старый captcha_window_s=270 действует",
      p.captcha_params()["window_s"] == 270, p.captcha_params())
os.environ["HRANITEL_RULE_PRESENCE_IDLE_S"] = "900"
os.environ["HRANITEL_RULE_PRESENCE_WINDOW_S"] = "600"
with open(common.CONF_PATH, "w", encoding="utf-8") as f:
    f.write("")

print("\n[20] Полночь: висящая проверка не ломает новый день")
p = fresh()
at(p, 9 * 3600)
p.handle({"cmd": "start_day"})
for s in range(10 * 3600, 10 * 3600 + 901, 60):
    at(p, s)
    p.handle({"cmd": "idle", "idle_ms": (s - 10 * 3600) * 1000})
assert p.status()["captcha"]["pending"]
# полночь следующего дня (тестовый день сменяется принудительно)
pulse_core.TEST_NOW = (datetime.strptime(TODAY, "%Y-%m-%d")
                       + timedelta(days=1, hours=9)).replace(
    tzinfo=timezone.utc).isoformat()
os.environ["HRANITEL_TEST_TODAY"] = \
    (datetime.strptime(TODAY, "%Y-%m-%d")
     + timedelta(days=1)).date().isoformat()
p.tick()
new_day = p.day
check("новый день без висящей проверки",
      new_day["date"] != TODAY and not new_day["captcha"]["shown_wall"],
      new_day["captcha"])

# ---------------------------------------------------------------- итог
print("\n" + "=" * 62)
print(f"ПРОЙДЕНО {len(PASSED)}   ПАЛО {len(FAILED)}")
if FAILED:
    print("ПАДЕНИЯ:")
    for f in FAILED:
        print("  -", f)
shutil.rmtree(TMP, ignore_errors=True)
sys.exit(1 if FAILED else 0)
