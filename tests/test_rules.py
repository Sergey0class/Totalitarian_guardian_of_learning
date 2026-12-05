#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Модульные тесты правил v1.2 (без root, на временных каталогах).

Проверяет по требованию владельца:
  1. Люфт: свободный ввод, максимум 60 минут (смена с задержкой 24 ч).
  2. Кулдаун смены графика: 7 отработанных рабочих дней по текущему.
  3. Отпуск: каждые 32 отработанных дня +2 дня; заморозка состояний
     и сдвиг календарных дат вперёд на срок отпуска; строгий цикл
     после выхода.
  4. Штрафной день: люфт принудительно 0, капча 1:30 и чаще — ровно
     на 1 рабочий день, затем возврат в норму.
  5. Две полоски XP по 4.0: раздельное списание (провал -0.5 нормы,
     пропуск -1.0 пропусков), удаление ОС при 0 XP; снос при 1
     пропуске в первом цикле года и после отпуска (строгий режим).
  6. Звук: факт выключения в ОС на 24 ч при провале нормы; выключение
     ровно на первых 3 пропусках за год; автоматическое включение
     обратно; отсутствие выключения на 4-й пропуск (сразу снос ОС).

Запуск:  python3 tests/test_rules.py
"""
import json
import os
import shutil
import sys
import tempfile
from datetime import datetime, timedelta, timezone

TMP = tempfile.mkdtemp(prefix="hranitel-rules-")
os.environ.update({
    "HRANITEL_STATE_DIR": os.path.join(TMP, "state"),
    "HRANITEL_JOURNAL_DIR": os.path.join(TMP, "journal"),
    "HRANITEL_PAGES_DB": os.path.join(TMP, "pages.db"),
    "HRANITEL_CONF": os.path.join(TMP, "hranitel.conf"),
    "HRANITEL_DRY_RUN": "1",
    "HRANITEL_WIPE_DRY": "1",
    "HOME": os.path.join(TMP, "home"),
    "HRANITEL_EMULATION": "1",
})
os.makedirs(os.environ["HOME"], exist_ok=True)
# v1.2.1: пути — от этого дома независимо от user= в тестовом конфиге
os.environ["HRANITEL_HOME"] = os.environ["HOME"]

CORE = os.path.abspath(os.path.join(os.path.dirname(
    os.path.abspath(__file__)), "..", "core"))
sys.path.insert(0, CORE)

# фальшивый pactl: пишет все вызовы в журнал — по нему проверяем
# факт реального выключения/включения звука в ОС
PACTL_LOG = os.path.join(TMP, "pactl.log")
PACTL_BIN = os.path.join(TMP, "pactl")
with open(PACTL_BIN, "w", encoding="utf-8") as f:
    f.write("#!/bin/bash\n"
            f"echo \"$*\" >> {PACTL_LOG}\n"
            "echo 'alsa_output.pci-0000_00_1f.3.analog-stereo'\n")
os.chmod(PACTL_BIN, 0o755)
os.environ["HRANITEL_PACTL"] = PACTL_BIN

T0 = datetime(2026, 1, 5, 12, 0, 0, tzinfo=timezone.utc)   # условное «сейчас»

PASSED, FAILED = [], []


def check(name, cond, extra=""):
    if cond:
        PASSED.append(name)
        print(f"  ОК    {name}")
    else:
        FAILED.append(name)
        print(f"  ПАДА  {name}  {extra}")


def vset(dt):
    os.environ["HRANITEL_TEST_NOW"] = dt.isoformat()
    os.environ["HRANITEL_TEST_TODAY"] = dt.date().isoformat()


def state():
    from common import STATE_PATH, load_json
    return load_json(STATE_PATH)


def savestate(st):
    from common import STATE_PATH, save_json
    save_json(STATE_PATH, st)


def fresh_state(w=4, r=1, budget=30, start=T0.date(), strict=None):
    shutil.rmtree(os.path.join(TMP, "state"), ignore_errors=True)
    os.makedirs(os.path.join(TMP, "state"), exist_ok=True)
    st = {
        "year_start": str(start),
        "cycle_anchor": str(start),
        "schedule": {"work_days": w, "rest_days": r},
        "loss_budget_minutes": budget,
        "xp_norm": 4.0, "xp_skip": 4.0,
        "skips_year": 0, "fails_year": 0,
        "worked_days_total": 0,
        "work_days_on_schedule": 0,
        "vacation_balance": 0, "vacation_days_taken": 0,
        "strict_work_days_left": w if strict is None else strict,
        "penalty_work_days_left": 0, "penalty_active_date": None,
        # v1.5.0: квота апелляций исчерпана — финал не откладывается
        "appeals_used": 2, "appeals_log": [],
    }
    savestate(st)
    return st


def pactl_calls():
    try:
        with open(PACTL_LOG, encoding="utf-8") as f:
            return [l.strip() for l in f.read().splitlines() if l.strip()]
    except OSError:
        return []


def pactl_mutes():
    return [c for c in pactl_calls()
            if c.startswith("set-sink-mute") and c.endswith("1")]


def pactl_unmutes():
    return [c for c in pactl_calls()
            if c.startswith("set-sink-mute") and c.endswith("0")]


# ==================================================================== 1
print("\n[1] Люфт: свободный ввод, максимум 60 минут")
import punish
fresh_state()
r = punish.set_budget(60)
check("люфт 60 принят (потолок)", r.get("ok") is True, r)
r = punish.set_budget(61)
check("люфт 61 отклонён", r.get("ok") is False, r)
r = punish.set_budget(0)
check("люфт 0 отклонён", r.get("ok") is False, r)
r = punish.set_budget(-5)
check("отрицательный люфт отклонён", r.get("ok") is False, r)
r = punish.set_budget(45)
check("люфт 45 принят (свободный ввод)", r.get("ok") is True, r)
check("смена люфта с задержкой 24 ч", r.get("effective_in_hours") == 24)
pend = (state().get("loss_budget_pending") or {})
check("отложенный люфт хранится до применения", pend.get("value") == 45, pend)

# ==================================================================== 2
print("\n[2] Кулдаун смены графика: 7 рабочих дней по текущему")
fresh_state()
r = punish.change_schedule(5, 2, T0)
check("смена в первый день отклонена (кулдаун)", r.get("ok") is False, r)
st = state()
st["work_days_on_schedule"] = 6
savestate(st)
r = punish.change_schedule(5, 2, T0)
check("смена после 6 рабочих дней отклонена", r.get("ok") is False, r)
st["work_days_on_schedule"] = 7
savestate(st)
r = punish.change_schedule(5, 2, T0)
check("смена после 7 рабочих дней разрешена", r.get("ok") is True, r)
st = state()
check("новый график 5+2 в состоянии",
      st["schedule"] == {"work_days": 5, "rest_days": 2}, st["schedule"])
check("кулдаун обнулён после смены", st["work_days_on_schedule"] == 0)
check("якорь цикла = завтра (новый цикл с рабочего №1)",
      st["cycle_anchor"] == str(T0.date() + timedelta(days=1)))
r = punish.change_schedule(4, 1, T0)
check("повторная смена сразу после смены отклонена", r.get("ok") is False, r)
r = punish.change_schedule(0, 2, T0)
check("график 0+2 отклонён (рабочих дней ≥1)", r.get("ok") is False, r)

import cycle as cal
fresh_state(w=5, r=2)
st = state()
d0 = T0.date()
check("день 1 — рабочий", cal.day_type(st, d0) == cal.WORK)
check("день 5 — рабочий", cal.day_type(st, d0 + timedelta(days=4)) == cal.WORK)
check("день 6 — выходной", cal.day_type(st, d0 + timedelta(days=5)) == cal.REST)
check("день 8 — новый цикл, рабочий №1",
      cal.day_type(st, d0 + timedelta(days=7)) == cal.WORK)

# ==================================================================== 3
print("\n[3] Отпуск: каждые 32 отработанных дня +2 дня, сдвиг календаря")
# график 7+0: все дни рабочие — чистый счёт для начисления
fresh_state(w=7, r=0)
r = punish.take_vacation(1)
check("отпуск без начисления отклонён", r.get("ok") is False, r)
for i in range(1, 32):
    punish.apply_verdict(str(d0 + timedelta(days=i)), "PASS")
st = state()
check("31 зачёт: отпуск не начислен", st["vacation_balance"] == 0,
      st.get("vacation_balance"))
punish.apply_verdict(str(d0 + timedelta(days=32)), "PASS")
st = state()
check("32-й зачёт: начислено 2 дня отпуска",
      st["vacation_balance"] == 2, st.get("vacation_balance"))
check("отработано дней: 32", st["worked_days_total"] == 32)

anchor_before = st["cycle_anchor"]
year_before = st["year_start"]
vset(datetime(2026, 2, 6, 12, 0, tzinfo=timezone.utc))   # 33-й день
r = punish.take_vacation(2)
check("отпуск на 2 дня взят", r.get("ok") is True, r)
st = state()
check("баланс списан", st["vacation_balance"] == 0)
check("окно отпуска: завтра и послезавтра",
      st["vacation_from"] == "2026-02-07" and st["vacation_until"] == "2026-02-08")
check("якорь цикла сдвинут вперёд на срок отпуска",
      st["cycle_anchor"] == str(datetime.strptime(
          anchor_before, "%Y-%m-%d").date() + timedelta(days=2)))
check("начало года сдвинуто вперёд на срок отпуска",
      st["year_start"] == str(datetime.strptime(
          year_before, "%Y-%m-%d").date() + timedelta(days=2)))
check("выход из отпуска: строгий цикл = все рабочие дни цикла",
      st["strict_work_days_left"] == 7)
check("дни отпуска имеют тип vacation",
      cal.day_type(st, datetime(2026, 2, 7).date()) == cal.VACATION
      and cal.day_type(st, datetime(2026, 2, 8).date()) == cal.VACATION)
# в отпуске XP не списывается, счётчики не двигаются
worked_before = st["worked_days_total"]
punish.apply_verdict("2026-02-07", "PASS")
st = state()
check("в отпуске зачёт не начисляет отработанные дни",
      st["worked_days_total"] == worked_before)
check("в отпуске XP не списывается", st["xp_norm"] == 4.0)
# после отпуска цикл продолжается с того же места:
# позиция 9-го февраля (первый день после отпуска) == позиция,
# которую 7-го февраля занимал бы без отпуска
pos_before = cal.cycle_pos({"year_start": year_before,
                            "cycle_anchor": anchor_before,
                            "schedule": st["schedule"]},
                           datetime(2026, 2, 7).date())
pos_after = cal.cycle_pos(st, datetime(2026, 2, 9).date())
check("цикл продолжился с той же позиции",
      pos_before == pos_after, (pos_before, pos_after))
r = punish.take_vacation(1)
check("повторный отпуск во время отпуска отклонён", r.get("ok") is False, r)

# ==================================================================== 4
print("\n[4] Штрафной день: люфт 0, проверка жёстче — ровно на 1 день")
fresh_state()
vset(T0)
pr = punish.check_params_for(state(), str(T0.date()))
check("обычный день (П1): тишина 15 мин, окно 10 мин",
      pr["idle_s"] == 900 and pr["window_s"] == 600, pr)
# провал нормы в понедельник 5 января
vset(datetime(2026, 1, 5, 23, 30, tzinfo=timezone.utc))
res = punish.apply_verdict("2026-01-05", "FAIL")
check("после провала нормы: штрафной день назначен (1 рабочий день)",
      state().get("penalty_work_days_left") == 1, state())
# демон привязывает штрафной день к следующему рабочему дню (6 янв)
punish.bind_penalty_day(state(), "2026-01-06")
check("штрафной день привязан к следующему рабочему дню",
      state().get("penalty_active_date") == "2026-01-06")
pr = punish.check_params_for(state(), "2026-01-06")
check("штрафной день: тишина 3 мин (180 с)", pr["idle_s"] == 180, pr)
check("штрафной день: окно проверки 1:30 (90 с)", pr["window_s"] == 90, pr)
pr = punish.check_params_for(state(), "2026-01-07")
check("после штрафного дня тишина снова 15 мин", pr["idle_s"] == 900)
check("после штрафного дня окно снова 10 мин", pr["window_s"] == 600)
punish.apply_verdict("2026-01-06", "PASS")
st = state()
check("штрафной день израсходован (люфт вернулся к исходному)",
      st.get("penalty_active_date") is None
      and st.get("penalty_work_days_left") == 0, st)

# ==================================================================== 5
print("\n[5] Полоски XP: раздельное списание и удаление ОС при 0 XP")
# 7+0, строгий режим снят: чистый счёт списаний
fresh_state(w=7, r=0, strict=0)
for i in range(7):
    res = punish.apply_verdict(str(d0 + timedelta(days=i)), "FAIL")
st = state()
check("7 провалов нормы: XP нормы = 0.5, полоска пропусков не тронута",
      st["xp_norm"] == 0.5 and st["xp_skip"] == 4.0,
      (st["xp_norm"], st["xp_skip"]))
check("провалы не считаются пропусками", st["skips_year"] == 0)
res = punish.apply_verdict(str(d0 + timedelta(days=7)), "FAIL")
check("8-й провал нормы: XP упал до 0 — ОС удаляется",
      res.get("wiped") is True and res.get("reason") == "xp_norm", res)
info = punish.wipe_now("xp_norm")
check("маркер сноса ОС записан (WIPED.json)",
      os.path.exists(os.path.join(TMP, "state", "WIPED.json"))
      and info.get("reason") == "xp_norm", info)

fresh_state(w=7, r=0, strict=0)
for i in range(3):
    res = punish.apply_verdict(str(d0 + timedelta(days=i)), "SKIP")
st = state()
check("3 пропуска: XP пропусков = 1.0, полоска нормы не тронута",
      st["xp_skip"] == 1.0 and st["xp_norm"] == 4.0,
      (st["xp_skip"], st["xp_norm"]))
res = punish.apply_verdict(str(d0 + timedelta(days=3)), "SKIP")
check("4-й пропуск за год: XP пропусков 0 — безусловное удаление ОС",
      res.get("wiped") is True and res.get("reason") == "xp_skip", res)
check("счётчик пропусков за год = 4", state()["skips_year"] == 4)

# пропуск в первом (строгом) цикле года — снос сразу
fresh_state(w=4, r=1)          # строгий цикл: 4 рабочих дня
res = punish.apply_verdict(str(d0), "SKIP")
check("пропуск в строгом первом цикле года — немедленный снос ОС",
      res.get("wiped") is True and res.get("reason") == "strict_skip", res)

# провал нормы в строгом цикле НЕ сносит ОС (только -0.5 XP)
fresh_state(w=4, r=1)
res = punish.apply_verdict(str(d0), "FAIL")
check("провал нормы в строгом цикле: ОС жива (-0.5 XP, звук, штрафной день)",
      not res.get("wiped") and state()["xp_norm"] == 3.5, res)

# снос при пропуске в строгом цикле ПОСЛЕ ОТПУСКА
fresh_state(w=4, r=1, strict=0)
st = state()
st["worked_days_total"] = 31
savestate(st)
punish.apply_verdict(str(d0), "PASS")            # 32-й зачёт: +2 дня
check("32-й зачёт снова начислил отпуск",
      state()["vacation_balance"] == 2, state().get("vacation_balance"))
vset(datetime(2026, 1, 6, 12, 0, tzinfo=timezone.utc))
r = punish.take_vacation(2)                      # отпуск 7-8 января
check("отпуск после 32 отработанных дней взят", r.get("ok") is True, r)
st = state()
check("после отпуска строгий цикл снова активен (4 дня)",
      st["strict_work_days_left"] == 4, st.get("strict_work_days_left"))
# первый рабочий день после отпуска — 9 января: цикл вернулся на позицию 3
check("9 января — рабочий день (цикл продолжился с той же позиции)",
      cal.day_type(st, datetime(2026, 1, 9).date()) == cal.WORK)
check("11 января — выходной (позиция 5: календарь сдвинут на 2 дня)",
      cal.day_type(st, datetime(2026, 1, 11).date()) == cal.REST)
res = punish.apply_verdict("2026-01-09", "SKIP")
check("пропуск в первом цикле после отпуска — снос ОС",
      res.get("wiped") is True and res.get("reason") == "strict_skip", res)
# успешное прохождение строгого цикла снимает строгий режим
fresh_state(w=4, r=1)
for i in range(4):        # 4 рабочих дня первого цикла — зачёты
    punish.apply_verdict(str(d0 + timedelta(days=i)), "PASS")
st = state()
check("строгий цикл пройден: стандартные правила включились",
      st["strict_work_days_left"] == 0, st)
res = punish.apply_verdict("2026-01-10", "SKIP")   # 10 янв: рабочий №1 нового
                                                  # цикла, строгий режим снят
check("пропуск после строгого цикла: обычное наказание, не снос",
      not res.get("wiped") and state()["xp_skip"] == 3.0, res)
# но SKIP на нерабочем дне ничего не списывает
fresh_state(w=4, r=1, strict=0)
punish.apply_verdict("2026-01-09", "SKIP")    # 5-й день цикла — выходной
check("пропуск выходного дня не наказывается",
      state()["xp_skip"] == 4.0, state().get("xp_skip"))

# ==================================================================== 6
print("\n[6] Звук: выключение на 24 ч, возврат, лимит 3 пропусков")
open(PACTL_LOG, "w").close()
fresh_state(w=7, r=0, strict=0)
# демон применяет и снимает беззвучный режим (настоящий pulse-core)
import importlib.util as _ilu
_spec = _ilu.spec_from_file_location("pulse_core",
                                      os.path.join(CORE, "pulse-core.py"))
pulse_core = _ilu.module_from_spec(_spec)
_spec.loader.exec_module(pulse_core)


def drive_pulse(now):
    pulse_core.TEST_NOW = now.isoformat()
    pulse_core.TEST_MONO = now.timestamp()
    p = pulse_core.Pulse()
    p.tick()
    return p


# провал нормы 5 янв 23:30 -> беззвучный режим на 24 часа
vset(datetime(2026, 1, 5, 23, 30, tzinfo=timezone.utc))
punish.apply_verdict("2026-01-05", "FAIL")
check("провал нормы: беззвучный режим назначен на 24 ч",
      state().get("sound_off_until") is not None)
drive_pulse(datetime(2026, 1, 5, 23, 35, tzinfo=timezone.utc))
check("факт: звук в ОС реально выключен (pactl mute)",
      len(pactl_mutes()) >= 1, pactl_calls()[:3])
drive_pulse(datetime(2026, 1, 6, 12, 0, tzinfo=timezone.utc))
check("через 12 ч звук всё ещё выключен",
      punish.sound_active(state()))
check("всего подтверждений mute несколько (демон держит)",
      len(pactl_mutes()) >= 2, pactl_mutes())
drive_pulse(datetime(2026, 1, 6, 23, 40, tzinfo=timezone.utc))
check("факт: звук автоматически включён обратно после штрафных суток",
      len(pactl_unmutes()) >= 1, pactl_calls()[-3:])
st = state()
check("беззвучный режим снят из состояния",
      not st.get("sound_off_until") and not st.get("sound_asserted"))

# пропуски №1..3: звук гасится на 1 день; №4 — сразу снос без звука
open(PACTL_LOG, "w").close()
fresh_state(w=7, r=0, strict=0)
for i in range(3):
    vset(datetime(2026, 1, 5 + i, 23, 30, tzinfo=timezone.utc))
    punish.apply_verdict(str(d0 + timedelta(days=i)), "SKIP")
    drive_pulse(datetime(2026, 1, 6 + i, 12, 0, tzinfo=timezone.utc))
st = state()
check("3 пропуска: XP пропусков 1.0", st["xp_skip"] == 1.0)
check("3 пропуска: звук был реально выключен (первые 3 раза)",
      len(pactl_mutes()) >= 3, pactl_mutes())
mutes_before = len(pactl_mutes())
# догоняем окно звука 3-го пропуска: 4-й пропуск гасится уже после него
vset(datetime(2026, 1, 8, 23, 35, tzinfo=timezone.utc))
drive_pulse(datetime(2026, 1, 8, 23, 35, tzinfo=timezone.utc))
check("окно звука 3-го пропуска закрылось (unmute)",
      len(pactl_unmutes()) >= 1)
vset(datetime(2026, 1, 8, 23, 36, tzinfo=timezone.utc))
res = punish.apply_verdict("2026-01-08", "SKIP")
check("4-й пропуск: безусловный снос ОС",
      res.get("wiped") is True, res)
check("4-й пропуск: звук НЕ отключался (для 4-го пропуска окна нет)",
      state().get("sound_off_until") is None
      and len(pactl_mutes()) == mutes_before,
      (mutes_before, len(pactl_mutes())))

# заморозка звука на время отпуска
open(PACTL_LOG, "w").close()
fresh_state(w=7, r=0, strict=0)
st = state()
st["vacation_balance"] = 3                 # отпуск уже начислен
savestate(st)
vset(datetime(2026, 1, 5, 23, 30, tzinfo=timezone.utc))
punish.apply_verdict("2026-01-05", "FAIL")
vset(datetime(2026, 1, 6, 12, 0, tzinfo=timezone.utc))
r = punish.take_vacation(3)      # отпуск 7-9 января, звук заморожен
st = state()
check("отпуск взял звук на заморозку", st.get("sound_off_left_s", 0) > 0)
check("отпуск снял активный таймер звука", not st.get("sound_off_until"))
drive_pulse(datetime(2026, 1, 8, 12, 0, tzinfo=timezone.utc))
check("в отпуске звук не включается (заморожен)",
      len(pactl_unmutes()) == 0, pactl_calls()[-2:])
drive_pulse(datetime(2026, 1, 10, 12, 0, tzinfo=timezone.utc))
st = state()
check("после отпуска таймер звука разморожен и доигрывает остаток",
      st.get("sound_off_until") is not None, st.get("sound_off_until"))
check("после разморозки звук снова реально выключен",
      len(pactl_mutes()) >= 1, pactl_mutes())

# ==================================================================== 7
print("\n[7] Отложенный старт и типы дней")
fresh_state(start=T0.date() + timedelta(days=5))
st = state()
check("до старта года дни не рабочие",
      cal.day_type(st, T0.date()) == cal.BEFORE)
check("день старта — рабочий №1 (строгий цикл)",
      cal.day_type(st, T0.date() + timedelta(days=5)) == cal.WORK)
res = punish.apply_verdict(str(T0.date()), "PASS")
check("зачёт до начала года не начисляет отпуск",
      state().get("worked_days_total") == 0)
check("NONE-вердикт ничего не списывает",
      state()["xp_norm"] == 4.0 and state()["xp_skip"] == 4.0)

# ==================================================================== итог
print("\n" + "=" * 50)
print(f"Пройдено: {len(PASSED)}   Падений: {len(FAILED)}")
if FAILED:
    print("ПАДЕНИЯ:", ", ".join(FAILED))
    shutil.rmtree(TMP, ignore_errors=True)
    sys.exit(1)
print("ВСЕ ТЕСТЫ ПРОЙДЕНЫ")
shutil.rmtree(TMP, ignore_errors=True)
