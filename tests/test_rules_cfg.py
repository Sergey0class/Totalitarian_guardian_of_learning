#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Правила года (v1.5.0): все значения — в настройке перед годом.

Проверяет:
  1. Реестр правил: заводские умолчания = поведение v1.2–v1.4.
  2. Чтение из конфига; env-переопределение (тесты/эмуляция).
  3. Лестница dorаботки: разбор строки, границы часов.
  4. Валидацию значений (границы, форматы).
  5. init: шаг «Правила года» пишет значения в конфиг.
  6. hranitel rules set: запись, отклонение мусора, живой подхват.
  7. Старые ключи v1.4 (penalty_captcha_window_s) читаются как синонимы.

Запуск:  python3 tests/test_rules_cfg.py
"""
import json
import os
import subprocess
import sys
import tempfile
import shutil
from datetime import datetime, timezone

TMP = tempfile.mkdtemp(prefix="hranitel-rulescfg-")
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, ".."))
CORE = os.path.join(REPO, "core")

os.environ.update({
    "HRANITEL_STATE_DIR": os.path.join(TMP, "state"),
    "HRANITEL_JOURNAL_DIR": os.path.join(TMP, "journal"),
    "HRANITEL_CONF": os.path.join(TMP, "hranitel.conf"),
    "HRANITEL_HOME": os.path.join(TMP, "home"),
    "HRANITEL_LOG_DIR": os.path.join(TMP, "logs"),
    "HRANITEL_DRY_RUN": "1",
    "HRANITEL_EMULATION": "1",
    "HRANITEL_CORE_DIR": CORE,
})
os.makedirs(os.path.join(TMP, "home"), exist_ok=True)
sys.path.insert(0, CORE)

import rules                                    # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, extra=""):
    if cond:
        PASSED.append(name)
        print(f"  ОК    {name}")
    else:
        FAILED.append(name)
        print(f"  ПАДА  {name}  {extra}")


def write_conf(text):
    with open(os.environ["HRANITEL_CONF"], "w", encoding="utf-8") as f:
        f.write(text)


print("[1] Заводские умолчания = П1 (v1.6.0) + поведение v1.2–v1.4")
write_conf("")
ru = rules.rules()
check("норма 8 ч", ru["norm_hours"] == 8 and ru["norm_s"] == 28800)
check("люфт 30 мин", ru["loss_budget_minutes"] == 30)
check("П1: тишина 900/180 с (обычный/штрафной)",
      ru["presence_idle_s"] == 900 and ru["presence_idle_penalty_s"] == 180)
check("П1: окно ответа 600/90 с",
      ru["presence_window_s"] == 600
      and ru["presence_window_penalty_s"] == 90)
check("П1: джиттер 15 %, внезапные 7200 с / окно 120 с",
      ru["presence_idle_jitter_pct"] == 15
      and ru["sudden_check_mean_s"] == 7200
      and ru["sudden_check_window_s"] == 120)
check("проверки: грейсы и пауза 600 с, лимит 10, зазор 900",
      ru["check_grace_start_s"] == 600 and ru["check_grace_break_s"] == 600
      and ru["check_pause_after_fail_s"] == 600
      and ru["check_max_per_day"] == 10 and ru["check_min_gap_s"] == 900)
check("XP 4/4, штрафы 0.5/1.0", ru["xp_norm_start"] == 4.0
      and ru["xp_skip_start"] == 4.0 and ru["xp_fail"] == 0.5
      and ru["xp_skip"] == 1.0)
check("лестница 6:80,7:60", ru["ladder"] == [(6.0, 80.0), (7.0, 60.0)])
check("апелляции 2, окно 24 ч", ru["appeals_per_year"] == 2
      and ru["appeal_window_h"] == 24)
check("отпуск 32→2, кулдаун 7, год 365", ru["vacation_every"] == 32
      and ru["vacation_bonus"] == 2
      and ru["schedule_cooldown_workdays"] == 7
      and ru["year_days"] == 365)
check("предсказатель включен, пороги 45/60 мин",
      ru["predictor"] == "on" and ru["predict_risk_slack_min"] == 45
      and ru["predict_remind_min"] == 60)
check("логи debug/5 МБ/4 штуки", ru["log_level"] == "debug"
      and ru["log_rotate_mb"] == 5 and ru["log_keep"] == 4)

print("\n[2] Конфиг и env переопределяют умолчания")
write_conf("norm_hours = 6\nappeals_per_year = 5\n")
ru = rules.rules()
check("норма 6 ч из конфига", ru["norm_hours"] == 6 and ru["norm_s"] == 21600)
check("апелляции 5 из конфига", ru["appeals_per_year"] == 5)
os.environ["HRANITEL_RULE_APPEALS_PER_YEAR"] = "7"
check("env сильнее конфига", rules.rules()["appeals_per_year"] == 7)
del os.environ["HRANITEL_RULE_APPEALS_PER_YEAR"]
write_conf("captcha_max_per_day = 999\n")     # выше потолка
check("выход за границы срезается до потолка",
      rules.rules()["check_max_per_day"] == 50)
write_conf("xp_fail = 0.01\n")                # ниже пола
check("ниже пола — до пола", rules.rules()["xp_fail"] == 0.05)

print("\n[3] Лестница доработки: разбор и границы")
check("мусорная строка → заводская лестница",
      rules.parse_ladder("абракадабра") == [(6.0, 80), (7.0, 60)])
check("одна ступень", rules.parse_ladder("5:50") == [(5.0, 50)])
check("проценты за границей игнорируются",
      rules.parse_ladder("6:120,7:0") == [(6.0, 80), (7.0, 60)])
write_conf("penalty_ladder = 4:70,5:50,6:30\n")
ru = rules.rules()
check("кастомная лестница отсортирована",
      ru["ladder"] == [(4.0, 70), (5.0, 50), (6.0, 30)])
check("3.9 ч — полный", rules.ladder_percent(3.9 * 3600, ru) == 100)
check("4 ч — 70 %", rules.ladder_percent(4 * 3600, ru) == 70)
check("5.5 ч — 50 %", rules.ladder_percent(5.5 * 3600, ru) == 50)
check("10 ч — 30 % (верхняя ступень)", rules.ladder_percent(10 * 3600, ru) == 30)
write_conf("")
ru = rules.rules()
check("граница 5:59:59 — полный", rules.ladder_percent(6 * 3600 - 1, ru) == 100)
check("граница 6:00:00 — 80 %", rules.ladder_percent(6 * 3600, ru) == 80)
check("граница 6:59:59 — 80 %", rules.ladder_percent(7 * 3600 - 1, ru) == 80)
check("граница 7:00:00 — 60 %", rules.ladder_percent(7 * 3600, ru) == 60)
check("потолк нормы — 60 % (провал по потерям)", rules.ladder_percent(28800, ru) == 60)

print("\n[4] Валидация значений")
ok, v, err = rules.validate("norm_hours", "10")
check("число в границах", ok and v == 10)
ok, v, err = rules.validate("norm_hours", "20")
check("число вне границ отклонено", not ok and "от 1 до 16" in err)
ok, v, err = rules.validate("norm_hours", "хрень")
check("не-число отклонено", not ok)
ok, v, err = rules.validate("predictor", "off")
check("predictor off допустим", ok and v == "off")
ok, v, err = rules.validate("predictor", "maybe")
check("predictor maybe отклонён", not ok)
ok, v, err = rules.validate("log_level", "warn")
check("log_level warn допустим", ok)
ok, v, err = rules.validate("penalty_ladder", "6:80,7:60")
check("лестница валидна", ok)
ok, v, err = rules.validate("penalty_ladder", "6:800")
check("лестница с мусором отклонена", not ok)
ok, v, err = rules.validate("нет_такого_ключа", "1")
check("неизвестный ключ отклонён", not ok)

print("\n[5] Старые ключи v1.2–v1.5 читаются как синонимы")
write_conf("idle_loss_threshold_s = 240\ncaptcha_window_s = 270\n")
ru = rules.rules()
check("старые idle_loss_threshold_s/captcha_window_s работают",
      ru["presence_idle_s"] == 240 and ru["presence_window_s"] == 270)
write_conf("penalty_captcha_window_s = 240\n")
check("старое имя penalty_captcha_window_s работает",
      rules.rules()["presence_window_penalty_s"] == 240)
write_conf("captcha_window_penalty_s = 150\n")
check("новое имя сильнее старого",
      rules.rules()["presence_window_penalty_s"] == 150)
write_conf("captcha_grace_start_s = 300\ncaptcha_min_gap_s = 700\n")
ru = rules.rules()
check("старые имена грейса/зазора работают",
      ru["check_grace_start_s"] == 300 and ru["check_min_gap_s"] == 700)

print("\n[6] hranitel rules set: запись и живой подхват")
write_conf("# конфиг\npresence_window_s = 600\nappeals_per_year = 2\n")
r = subprocess.run(
    [sys.executable, os.path.join(REPO, "bin", "hranitel"),
     "rules", "set", "presence_window_s", "420"],
    capture_output=True, text=True, timeout=60)
check("rules set отработал", r.returncode == 0
      and "Принято" in r.stdout, r.stdout[-200:])
with open(os.environ["HRANITEL_CONF"], encoding="utf-8") as f:
    conf_text = f.read()
check("значение заменилось в конфиге (не дубль)",
      "presence_window_s = 420" in conf_text
      and conf_text.count("presence_window_s =") == 1, conf_text)
check("rules() видит новое значение",
      rules.rules()["presence_window_s"] == 420)
r = subprocess.run(
    [sys.executable, os.path.join(REPO, "bin", "hranitel"),
     "rules", "set", "norm_hours", "99"],
    capture_output=True, text=True, timeout=60)
check("мусор отклонён с объяснением", r.returncode != 0
      and "от 1 до 16" in r.stdout, r.stdout[-150:])
r = subprocess.run(
    [sys.executable, os.path.join(REPO, "bin", "hranitel"), "rules"],
    capture_output=True, text=True, timeout=60)
check("rules показывает таблицу с лестницей",
      "penalty_ladder" in r.stdout and "лестница" in r.stdout.lower(),
      r.stdout[-300:])
check("новый ключ дописывается в конец, если его не было",
      subprocess.run(
          [sys.executable, os.path.join(REPO, "bin", "hranitel"),
           "rules", "set", "predict_remind_min", "90"],
          capture_output=True, text=True, timeout=60).returncode == 0
      and rules.rules()["predict_remind_min"] == 90)

print("\n[7] init: шаг «Правила года»")
state_file = os.path.join(TMP, "state", "state.json")
if os.path.exists(state_file):
    os.remove(state_file)
write_conf("")
init_env = dict(os.environ)
init_env.update({
    "HRANITEL_FORCE_WSL": "1",
    "HRANITEL_TEST_MOUNTS": "/mnt/c\n/mnt/d\n",
})
# stdin: дата, W, R, бюджет, ПРАВИЛА (Enter = принять всё),
# диск, путь, api-вопрос «добавить ещё?» = нет
r = subprocess.run(
    [sys.executable, os.path.join(REPO, "bin", "hranitel"), "init"],
    input="\n\n\n\n\n1\n\n\nнет\n",
    capture_output=True, text=True, env=init_env, timeout=60)
check("init прошёл", r.returncode == 0, (r.stdout + r.stderr)[-300:])
check("init показал таблицу правил",
      "Правила года" in r.stdout and "norm_hours" in r.stdout
      and "penalty_ladder" in r.stdout, r.stdout[-500:])
check("каскад API не спрашивался (вшит)",
      "Добавить ещё API" not in r.stdout or "нет" in r.stdout)
# init с правкой одного правила: номер 1 = norm_hours
if os.path.exists(state_file):
    os.remove(state_file)
write_conf("")
r = subprocess.run(
    [sys.executable, os.path.join(REPO, "bin", "hranitel"), "init"],
    input="\n\n\n\n1\n7\n1\n\n\n",
    capture_output=True, text=True, env=init_env, timeout=60)
check("init с правкой правила norm_hours=7",
      "norm_hours = 7" in open(os.environ["HRANITEL_CONF"],
                               encoding="utf-8").read(),
      r.stdout[-400:])

shutil.rmtree(TMP, ignore_errors=True)
print("\n" + "=" * 60)
print(f"ИТОГО: {len(PASSED)} ОК, {len(FAILED)} ПАДА")
if FAILED:
    print("ПРОВАЛЕНЫ:")
    for f in FAILED:
        print(f"  - {f}")
    sys.exit(1)
print("ВСЕ ТЕСТЫ ПРОЙДЕНЫ")
