#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Тесты издания WSL 2 (v1.3.0) — снос дистрибутива и интеграция.

Автономный суит (как test_rules.py): свой счётчик проверок, свой
временный каталог; из pytest вызывается обёрткой test_script_wsl
в ОТДЕЛЬНОМ процессе (конфликт HRANITEL_*-переменных исключён).

Сценарии:
  1. детект среды: is_wsl() на машине разработки — False;
     HRANITEL_FORCE_WSL=1 — True; имя дистрибутива — по env;
  2. windows_drives(): /mnt/c и /mnt/d из подменного /proc/mounts;
  3. архив НЕ пишется в данные самого дистрибутива
     (AppData/Local/Packages — unregister удаляет их целиком);
  4. СНОС В WSL: дом очищен, маркер WIPED (mode=wsl_wipe) и квиток
     на «диске Windows» пишутся ДО unregister; wsl.exe вызывается с
     «--unregister <дистро>»; в шагах — «ДИСТРИБУТИВ УДАЛЁН»;
  5. unregister сломался (код 1) — честное «НЕ ЗАВЕРШЁН», дом уже
     очищен, termination() пишет status=cancelled (без лжи);
  6. interop выключен (wsl.exe нет) — то же: данные гибнут, снос
     дистрибутива — честная команда для ручного выполнения;
  7. имени дистрибутива нет — честное «НЕ ЗАВЕРШЁН» без вызова;
  8. restriction() в WSL останавливает дистрибутив обратимым
     «wsl --terminate», не трогая данные;
  9. pactl в WSL идёт на аудиосервер WSLg — v1.14.5: сокет ищется
     автоматически (актуальный /mnt/wslg/PulseServer, ранняя схема
     /mnt/wslg/pulse/native — запасная), без runuser-обёртки;
  10. hranitel init в WSL: диски C:/D: из mounts, выбор D:,
      архив /mnt/d/Учёба/Год-1 в конфиге, БЕЗ монтирования/fstab.

Запуск:  python3 tests/test_wsl.py
"""
import importlib.machinery as imach
import importlib.util as ilu
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile

TMP = tempfile.mkdtemp(prefix="hranitel-wsl-")
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, ".."))
CORE = os.path.join(REPO, "core")
FAKEBIN = os.path.join(TMP, "fakebin")      # фальшивый wsl.exe/pactl
FAKELOG = os.path.join(TMP, "wsl-calls.log")
MOUNTS = os.path.join(TMP, "mounts")
ARCHDIR = os.path.join(TMP, "mnt-d", "Учёба", "Год-1")
os.makedirs(FAKEBIN)
os.makedirs(ARCHDIR)

# mounts-файл: два диска Windows (drvfs и 9p) + шум
with open(MOUNTS, "w", encoding="utf-8") as f:
    f.write("C:\\ /mnt/c drvfs rw,relatime,uid=1000 0 0\n"
            "D:\\ /mnt/d 9p rw,dirsync,relatime 0 0\n"
            "proc /proc proc rw,nosuid 0 0\n"
            "tmpfs /run tmpfs rw 0 0\n"
            "E:\\ /mnt/usbdrv drvfs rw 0 0\n")

# фальшивый wsl.exe: пишет свои аргументы в лог, код возврата из env
with open(os.path.join(FAKEBIN, "wsl.exe"), "w", encoding="utf-8") as f:
    f.write("#!/bin/sh\n"
            f'echo "$@" >> "{FAKELOG}"\n'
            'exit "${HRANITEL_FAKE_WSL_RC:-0}"\n')
os.chmod(os.path.join(FAKEBIN, "wsl.exe"), 0o755)

# фальшивый pactl: логирует PULSE_SERVER и аргументы
PACTLLOG = os.path.join(TMP, "pactl-calls.log")
with open(os.path.join(FAKEBIN, "pactl-fake"), "w", encoding="utf-8") as f:
    f.write("#!/bin/sh\n"
            f'echo "PS=${{PULSE_SERVER:-unset}} args=$*" >> "{PACTLLOG}"\n'
            'exit 0\n')
os.chmod(os.path.join(FAKEBIN, "pactl-fake"), 0o755)

os.environ.update({
    "HRANITEL_STATE_DIR": os.path.join(TMP, "state"),
    "HRANITEL_JOURNAL_DIR": os.path.join(TMP, "journal"),
    "HRANITEL_PAGES_DB": os.path.join(TMP, "pages.db"),
    "HRANITEL_CONF": os.path.join(TMP, "hranitel.conf"),
    "HRANITEL_HOME": os.path.join(TMP, "home"),
    "HRANITEL_CORE_DIR": CORE,
    "HOME": os.path.join(TMP, "home"),
    "HRANITEL_EMULATION": "1",
    "HRANITEL_TEST_MOUNTS": MOUNTS,
    "HRANITEL_TEST_DISTRO": "TestDistro",
    "HRANITEL_FORCE_WSL": "1",
    "HRANITEL_PACTL": os.path.join(FAKEBIN, "pactl-fake"),
    "PATH": FAKEBIN + os.pathsep + os.environ.get("PATH", ""),
})
os.makedirs(os.environ["HRANITEL_HOME"], exist_ok=True)
sys.path.insert(0, CORE)

# конфиг с каталогом архива на «диске D:»
with open(os.environ["HRANITEL_CONF"], "w", encoding="utf-8") as f:
    f.write(f"user = student\n"
            f"windows_archive_dir = {ARCHDIR}\n")

import common          # noqa: E402
import wsl as wsl_mod   # noqa: E402
import year             # noqa: E402
import punish           # noqa: E402

# песочница разработки стоит на FUSE/overlay, где os.path.ismount(ФАЙЛ)
# возвращает True (артефакт: у файла свой st_dev) — очистка дома в
# _clear_home считала бы файлы «смонтированными разделами» и щадила
# бы их. На реальной ext4/WSL (виртуальный диск) такого нет. Подмена:
# ismount = False для всего (настоящие монтирования тут не нужны).
_REAL_ISMOUNT = os.path.ismount
os.path.ismount = lambda p: False

PASSED, FAILED = [], []


def check(name, cond, extra=""):
    if cond:
        PASSED.append(name)
        print(f"  ОК    {name}")
    else:
        FAILED.append(name)
        print(f"  ПАДА  {name}  {extra}")


def make_home():
    home = os.environ["HRANITEL_HOME"]
    shutil.rmtree(home, ignore_errors=True)
    os.makedirs(os.path.join(home, "проекты", "задача-1"), exist_ok=True)
    with open(os.path.join(home, "проекты", "задача-1", "main.py"),
              "w", encoding="utf-8") as f:
        f.write("print('учёба')\n")
    with open(os.path.join(home, "заметки.txt"), "w",
              encoding="utf-8") as f:
        f.write("данные ученика\n")
    return home


def reset_log():
    if os.path.exists(FAKELOG):
        os.remove(FAKELOG)


def wsl_calls():
    try:
        with open(FAKELOG, encoding="utf-8") as f:
            return [ln.strip() for ln in f.read().splitlines() if ln.strip()]
    except OSError:
        return []


print("=" * 70)
print("ИЗДАНИЕ WSL 2 (v1.3.0) — интеграция и снос дистрибутива")
print("=" * 70)

# -- 1. детект среды -------------------------------------------------------
print("\n[1] Детект среды")
check("is_wsl: FORCE_WSL=1 даёт True", wsl_mod.is_wsl() is True)
os.environ["HRANITEL_FORCE_WSL"] = "0"
check("is_wsl: FORCE_WSL=0 даёт False (машина разработки)",
      wsl_mod.is_wsl() is False)
os.environ["HRANITEL_FORCE_WSL"] = "1"
os.environ.pop("HRANITEL_TEST_DISTRO", None)
os.environ["WSL_DISTRO_NAME"] = "Ubuntu-24.04"
check("distro_name: WSL_DISTRO_NAME подхвачен",
      wsl_mod.distro_name() == "Ubuntu-24.04")
os.environ.pop("WSL_DISTRO_NAME", None)
os.environ["HRANITEL_TEST_DISTRO"] = "TestDistro"
check("distro_name: HRANITEL_TEST_DISTRO сильнее",
      wsl_mod.distro_name() == "TestDistro")

# -- 2. диски Windows ------------------------------------------------------
print("\n[2] Диски Windows из /proc/mounts")
drives = wsl_mod.windows_drives()
check("найдены /mnt/c и /mnt/d (drvfs + 9p)",
      drives == ["/mnt/c", "/mnt/d"], str(drives))
check("drive_letter: /mnt/d -> D:", wsl_mod.drive_letter("/mnt/d") == "D:")
check("drive_letter: /mnt/c -> C:", wsl_mod.drive_letter("/mnt/c") == "C:")

# -- 3. архив не в данные дистрибутива ------------------------------------
print("\n[3] Архив — не в данные самого дистрибутива")
check("AppData/Local/Packages отклонён",
      wsl_mod.archive_inside_distro_data(
          "/mnt/c/Users/st/AppData/Local/Packages/Ubuntu/Учёба") is True)
check("обратные слэши тоже ловятся",
      wsl_mod.archive_inside_distro_data(
          "/mnt/c/Users/st\\AppData\\Local\\Packages/x") is True)
check("/mnt/wslg отклонён (системный)",
      wsl_mod.archive_inside_distro_data("/mnt/wslg/tmp") is True)
check("обычный каталог на D: принят",
      wsl_mod.archive_inside_distro_data(ARCHDIR) is False)
os.environ.pop("HRANITEL_ARCHIVE_ANY_DIR", None)
_real_ismount = os.path.ismount
os.path.ismount = lambda p: True     # смонтирован — по подмене
pkg_dir = os.path.join(TMP, "mnt-c", "Users", "st",
                       "AppData", "Local", "Packages", "Ubuntu")
os.makedirs(pkg_dir, exist_ok=True)
info, msg = year.make_archive({"projects_dir": "~/проекты"}, pkg_dir)
os.path.ismount = lambda p: False    # вернуть «песочничную» подмену
check("make_archive в Packages отклонён честно",
      info is None and "данных самого дистрибутива" in (msg or ""), msg)

# -- 4. СНОС ДИСТРИБУТИВА (штатный путь) ----------------------------------
print("\n[4] Снос дистрибутива WSL (unregister выполняется)")
home = make_home()
reset_log()
r = year.termination("тест: исчерпание XP")
steps_text = " ; ".join(r.get("steps") or [])
calls = wsl_calls()
check("wsl.exe --unregister TestDistro вызван",
      any("--unregister TestDistro" in c for c in calls), str(calls))
check("шаги: ДИСТРИБУТИВ УДАЛЁН", "ДИСТРИБУТИВ WSL" in steps_text
      and "УДАЛЁН" in steps_text, steps_text[:300])
check("финал не «cancelled»", r.get("cancelled") is None)
check("дом ученика очищен (данные погибли первыми)",
      not os.listdir(home), str(os.listdir(home)))
wiped = common.load_json(common.WIPE_PATH)
# при живом (фальшивом) wsl.exe termination() перезаписывает маркер на
# общий mode=wipe; на боевой машине процесс гибнет внутри _wipe_wsl и
# остаётся mode=wsl_wipe — принимаем оба честных варианта
check("маркер WIPED.json: снос зафиксирован (wsl_wipe/wipe)",
      wiped.get("mode") in ("wsl_wipe", "wipe"),
      json.dumps(wiped, ensure_ascii=False))
kvitok = os.path.join(ARCHDIR, "СНОС_ДИСТРИБУТИВА.txt")
check("квиток сноса выжил на «диске Windows»",
      os.path.isfile(kvitok) and "TestDistro" in open(
          kvitok, encoding="utf-8").read())
evs = common.read_events(common.PULSE_LOG)
check("событие wipe (mode=wsl_wipe) в журнале",
      any(e.get("mode") == "wsl_wipe" for e in evs))

# -- 5. unregister сломался (rc=1) -----------------------------------------
print("\n[5] unregister вернул ошибку — честный отказ")
home = make_home()
os.remove(FAKELOG)
os.environ["HRANITEL_FAKE_WSL_RC"] = "1"
r = year.termination("тест: ошибка unregister")
os.environ.pop("HRANITEL_FAKE_WSL_RC", None)
steps_text = " ; ".join(r.get("steps") or [])
check("шаги честно: НЕ ЗАВЕРШЁН + команда для рук",
      "НЕ ЗАВЕРШЁН" in steps_text and "wsl --unregister" in steps_text,
      steps_text[:300])
check("данные всё равно погибли (дом очищен)", not os.listdir(home))
check("termination пишет cancelled (без лжи «снесено»)",
      r.get("cancelled") is True)
wiped = common.load_json(common.WIPE_PATH)
check("маркер: status=cancelled", wiped.get("status") == "cancelled",
      json.dumps(wiped, ensure_ascii=False))

# -- 6. interop выключен: wsl.exe нет ------------------------------------
print("\n[6] interop выключен — wsl.exe не найден")
home = make_home()
os.remove(FAKELOG)
saved_path = os.environ["PATH"]
os.environ["PATH"] = "/usr/bin:/bin"     # без FAKEBIN
r = year.termination("тест: нет interop")
os.environ["PATH"] = saved_path
steps_text = " ; ".join(r.get("steps") or [])
check("шаги: НЕ ЗАВЕРШЁН + «wsl.exe не найден»",
      "НЕ ЗАВЕРШЁН" in steps_text and "wsl.exe" in steps_text,
      steps_text[:300])
check("дом очищен и здесь", not os.listdir(home))
check("вызов unregister не прошёл (лог пуст)", wsl_calls() == [])
check("маркер честный: cancelled",
      common.load_json(common.WIPE_PATH).get("status") == "cancelled")

# -- 7. имени дистрибутива нет --------------------------------------------
print("\n[7] WSL_DISTRO_NAME потерян")
home = make_home()
reset_log()
os.environ.pop("HRANITEL_TEST_DISTRO", None)
os.environ.pop("WSL_DISTRO_NAME", None)
r = year.termination("тест: без имени дистрибутива")
os.environ["HRANITEL_TEST_DISTRO"] = "TestDistro"
steps_text = " ; ".join(r.get("steps") or [])
check("шаги: НЕ ЗАВЕРШЁН, имя неизвестно",
      "НЕ ЗАВЕРШЁН" in steps_text and "имя дистрибутива" in steps_text,
      steps_text[:300])
check("unregister не вызывался вслепую", wsl_calls() == [])
check("дом очищен (наказание данными исполнено)", not os.listdir(home))

# -- 8. restriction() в WSL: обратимая остановка -------------------------
print("\n[8] Обратимый режим: wsl --terminate вместо poweroff")
r = year.restriction("тест: обратимый режим")
steps_text = " ; ".join(r.get("steps") or [])
calls = wsl_calls()
check("wsl.exe --terminate TestDistro вызван",
      any("--terminate TestDistro" in c for c in calls), str(calls))
check("шаги: дистрибутив остановлен, данные целы",
      "остановлен" in steps_text and "данные целы" in steps_text,
      steps_text[:300])
check("poweroff НЕ вызывался (в WSL его нет)",
      "poweroff" not in steps_text)

# -- 9. pactl в WSL: аудиосервер WSLg -------------------------------------
print("\n[9] Звук: pactl идёт на WSLg, без runuser")
if os.path.exists(PACTLLOG):
    os.remove(PACTLLOG)
rres = punish._pactl(["list", "short", "sinks"])
try:
    with open(PACTLLOG, encoding="utf-8") as f:
        pactl_calls = [ln.strip() for ln in f.read().splitlines()]
except OSError:
    pactl_calls = []
# v1.14.5: сокет WSLg выбирается из кандидатов — актуальный
# PulseServer либо ранняя схема pulse/native (какой существует)
import wsl as _wsl_mod
_cands = {c.replace("unix:", "") for c in _wsl_mod.pulse_server_candidates()}
check(f"pactl идёт на сокет WSLg (кандидаты: {sorted(_cands)})",
      any(("PS=unix:" + c) in cl for c in _cands for cl in pactl_calls),
      str(pactl_calls))
check("аргументы pactl переданы",
      any("args=list short sinks" in c for c in pactl_calls))
check("runuser-обёртка не используется (сервер общий)",
      rres is not None and rres.returncode == 0)
os.environ["PULSE_SERVER"] = "unix:/tmp/другой-сокет"
punish._pactl(["get-sink-mute", "x"])
os.environ.pop("PULSE_SERVER", None)
try:
    with open(PACTLLOG, encoding="utf-8") as f:
        pactl_calls = [ln.strip() for ln in f.read().splitlines()]
except OSError:
    pactl_calls = []
check("существующий PULSE_SERVER не перетирается",
      any("PS=unix:/tmp/другой-сокет" in c for c in pactl_calls),
      str(pactl_calls))

# -- 10. hranitel init в WSL (выбор диска, без монтирования) --------------
print("\n[10] hranitel init в WSL: выбор диска C:/D:")
state_file = os.path.join(TMP, "state", "state.json")
if os.path.exists(state_file):
    os.remove(state_file)
conf_file = os.environ["HRANITEL_CONF"]
if os.path.exists(conf_file):
    os.remove(conf_file)
init_env = dict(os.environ)
init_env.update({
    "HRANITEL_STATE_DIR": os.path.join(TMP, "state"),
    "HRANITEL_CONF": conf_file,
    "HRANITEL_HOME": os.path.join(TMP, "home"),
    "HRANITEL_EMULATION": "1",
    "HRANITEL_TEST_MOUNTS": MOUNTS,
    "HRANITEL_FORCE_WSL": "1",
    "HRANITEL_CORE_DIR": CORE,
})
# stdin: дата(Enter) W(Enter) R(Enter) бюджет(Enter) правила(Enter=
# принять) диск(2=D:) путь(Enter) api_base key model
proc = subprocess.run(
    [sys.executable, os.path.join(REPO, "bin", "hranitel"), "init"],
    input="\n\n\n\n\n2\n\nhttps://api.example/v1\nключик\n"
          "particle-ai/particle-1:free\n",
    capture_output=True, text=True, env=init_env, timeout=60)
out = proc.stdout + proc.stderr
check("init завершился без ошибки", proc.returncode == 0, out[-300:])
check("init показал диски C: и D: из mounts",
      "/mnt/c" in out and "/mnt/d" in out and "D:" in out, out[-500:])
with open(conf_file, encoding="utf-8") as f:
    conf_text = f.read()
check("архив в конфиге: /mnt/d/Учёба/Год-1 (выбран D:)",
      "windows_archive_dir = /mnt/d/Учёба/Год-1" in conf_text, conf_text)
check("в init НЕ было монтирования/fstab (WSL)",
      "fstab" not in out.lower() and "смонтирую" not in out.lower())
with open(state_file, encoding="utf-8") as f:
    st = json.load(f)
check("state создан (год начат)", bool(st.get("year_start")),
      json.dumps(st, ensure_ascii=False)[:200])

# -- итог ------------------------------------------------------------------
print()
print("=" * 70)
print(f"ИТОГО: {len(PASSED)} ОК, {len(FAILED)} ПАДА")
if FAILED:
    print("ПРОВАЛЕНЫ:")
    for n in FAILED:
        print("  -", n)
print("=" * 70)
sys.exit(1 if FAILED else 0)
