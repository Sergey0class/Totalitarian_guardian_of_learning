#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Финальные краевые тесты v1.2.4 — двухдисковая машина (диски C: и D:).

Автономный суит (как test_rules.py): свой счётчик проверок, свой
временный каталог; из pytest вызывается обёрткой test_script_final
в ОТДЕЛЬНОМ процессе (конфликт HRANITEL_* -переменных исключён).

Краевые сценарии:
  1. архив ВНУТРИ дома ученика отклоняется — даже если туда смонтиро-
     ван настоящий NTFS-раздел: снос дома не должен убивать архив;
  2. очистка дома при сносе НЕ заходит внутрь смонтированных разделов:
     «NTFS-диск Windows», смонтированный под /home/ученик/win-disk,
     остаётся со всеми файлами (umount + удаление пустой точки);
  3. снос не падает, если efibootmgr не установлен / systemctl нет;
  4. /boot/efi не смонтирован — честная пометка в шагах сноса;
  5. install.sh ставит efibootmgr и не стартует без пользователя;
  6. hranitel init при ДВУХ NTFS-разделах (C: и D:): выбор раздела
     владельцем, монтируется выбранный, fstab без дублей;
  7. init с уже смонтированным разделом — без перемонтирования,
     архив по умолчанию на его точке;
  8. NVRAM: записи нет (rc=1) — честная пометка, не падение;
  9. обратимый режим (HRANITEL_REAL_WIPE=0) жив после v1.2.4.

Запуск:  python3 tests/test_final_v124.py
"""
import importlib.machinery as imach
import importlib.util as ilu
import json
import os
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta, timezone

TMP = tempfile.mkdtemp(prefix="hranitel-v124-")
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, ".."))
CORE = os.path.join(REPO, "core")

os.environ.update({
    "HRANITEL_STATE_DIR": os.path.join(TMP, "state"),
    "HRANITEL_JOURNAL_DIR": os.path.join(TMP, "journal"),
    "HRANITEL_PAGES_DB": os.path.join(TMP, "pages.db"),
    "HRANITEL_CONF": os.path.join(TMP, "hranitel.conf"),
    "HRANITEL_HOME": os.path.join(TMP, "home"),
    "HRANITEL_DRY_RUN": "1",
    "HRANITEL_WIPE_DRY": "1",
    "HRANITEL_ARCHIVE_ANY_DIR": "1",
    "HRANITEL_CORE_DIR": CORE,
    "HOME": os.path.join(TMP, "home"),
    "HRANITEL_EMULATION": "1",
})
os.makedirs(os.environ["HRANITEL_HOME"], exist_ok=True)
sys.path.insert(0, CORE)

import common          # noqa: E402
import year            # noqa: E402

# настоящий ismount — для восстановления после подмен (артефакт
# FUSE/overlay в песочнице: ismount(файл) там = True)
_REAL_ISMOUNT = os.path.ismount

PASSED, FAILED = [], []


def check(name, cond, extra=""):
    if cond:
        PASSED.append(name)
        print(f"  ОК    {name}")
    else:
        FAILED.append(name)
        print(f"  ПАДА  {name}  {extra}")


def fresh_state():
    start = datetime.now(timezone.utc).date() - timedelta(days=4)
    st = {
        "year_start": str(start), "cycle_anchor": str(start),
        "schedule": {"work_days": 4, "rest_days": 1},
        "loss_budget_minutes": 30,
        "xp_norm": 4.0, "xp_skip": 4.0,
        "skips_year": 0, "fails_year": 0,
        "worked_days_total": 0, "work_days_on_schedule": 0,
        "vacation_balance": 0, "vacation_days_taken": 0,
        "strict_work_days_left": 0,
        "penalty_work_days_left": 0, "penalty_active_date": None,
    }
    common.save_json(common.STATE_PATH, st)
    return st


def load_cli(tag):
    path = os.path.join(REPO, "bin", "hranitel")
    loader = imach.SourceFileLoader(tag, path)
    spec = ilu.spec_from_loader(tag, loader)
    mod = ilu.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def _fake_mounts(mounts):
    """Подмена os.path.ismount с семантикой настоящей ext4.

    Песочница разработки стоит на FUSE/overlay, где st_dev у ФАЙЛА
    отличается от родителя — os.path.ismount(файл) там возвращает True.
    На реальном Linux Mint (ext4) такого нет. Подмена делает «точками
    монтирования» ТОЛЬКО перечисленные пути; umount_имитация снимает
    флаг — как настоящий umount.
    """
    state = {p: True for p in mounts}

    def fake(p, _state=state):
        return _state.get(p, False)

    def umount_fake(p, _state=state):
        if p in _state:
            _state[p] = False
        return True

    return fake, umount_fake, state


# ------------------------------------------- 1. архив внутрь дома = нет
def t_archive_inside_home():
    home = os.environ["HRANITEL_HOME"]
    win = os.path.join(home, "win-disk")
    dest = os.path.join(win, "Учёба", "Год-1")
    os.makedirs(dest, exist_ok=True)
    # даже если туда «настояще» смонтирован NTFS-раздел — отказ первым
    fake_ismount, _fake_um, _st = _fake_mounts([win])
    os.path.ismount = fake_ismount
    saved_any = os.environ.pop("HRANITEL_ARCHIVE_ANY_DIR", None)
    try:
        ok, msg = year._archive_dest_ok(dest)
        info, msg2 = year.make_archive(year.load_conf(), dest)
    finally:
        os.path.ismount = _REAL_ISMOUNT
        if saved_any is not None:
            os.environ["HRANITEL_ARCHIVE_ANY_DIR"] = saved_any
    check("архив внутрь дома отклоняется", ok is False
          and "ВНУТРИ дома ученика" in msg, msg)
    check("make_archive в дом не пишет", info is None
          and "ВНУТРИ дома ученика" in msg2, msg2)


# ------------------------- 2. снос не заходит в смонтированный раздел
def t_wipe_skips_mounts():
    home = os.environ["HRANITEL_HOME"]
    win = os.path.join(home, "win-disk")
    os.makedirs(os.path.join(win, "Учёба"), exist_ok=True)
    precious = os.path.join(win, "Учёба", "год.tar.gz")
    with open(precious, "w", encoding="utf-8") as f:
        f.write("данные года")
    with open(os.path.join(home, "мусор.txt"), "w",
              encoding="utf-8") as f:
        f.write("x")
    os.makedirs(os.path.join(home, "папка"), exist_ok=True)

    fake_ismount, fake_umount, _state = _fake_mounts([win])
    umount_calls = []

    def umount_spy(p):
        umount_calls.append(p)
        return fake_umount(p)

    os.path.ismount = fake_ismount
    year._umount = umount_spy
    saved = (year.WIPE_DRY, year.DRY_RUN, year.REAL_WIPE)
    year.WIPE_DRY, year.DRY_RUN, year.REAL_WIPE = False, False, True
    try:
        steps = year.wipe()
    finally:
        os.path.ismount = _REAL_ISMOUNT
        year.WIPE_DRY, year.DRY_RUN, year.REAL_WIPE = saved
    check("смонтированный раздел отмонтирован (umount вызван)",
          win in umount_calls and any("отмонтирован" in s for s in steps),
          steps)
    check("файлы НА разделе Windows целы", os.path.exists(precious))
    check("остальной дом снесён",
          not os.path.exists(os.path.join(home, "мусор.txt"))
          and not os.path.exists(os.path.join(home, "папка")))


# --------------------------------- 3. снос не падает без efibootmgr
def t_wipe_no_efibootmgr():
    home = os.environ["HRANITEL_HOME"]
    with open(os.path.join(home, "диплом.txt"), "w",
              encoding="utf-8") as f:
        f.write("данные")
    real_run = subprocess.run

    def boom(cmd, *a, **kw):
        raise FileNotFoundError(os.path.basename(str(cmd[0])))

    fake_ismount, _fu, _st = _fake_mounts([])   # ext4-семантика: нет монтий
    os.path.ismount = fake_ismount
    subprocess.run = boom          # «ни efibootmgr, ни systemctl, ни umount»
    saved = (year.WIPE_DRY, year.DRY_RUN, year.REAL_WIPE)
    year.WIPE_DRY, year.DRY_RUN, year.REAL_WIPE = False, False, True
    try:
        steps = year.wipe()         # раньше: падало FileNotFoundError
    finally:
        os.path.ismount = _REAL_ISMOUNT
        subprocess.run = real_run
        year.WIPE_DRY, year.DRY_RUN, year.REAL_WIPE = saved
    check("снос без efibootmgr/systemctl доходит до конца",
          isinstance(steps, list) and any("очищена" in s for s in steps),
          steps)
    check("честная пометка про efibootmgr",
          any("efibootmgr НЕ найден" in s for s in steps), steps)
    check("дом очищен", not os.path.exists(
        os.path.join(home, "диплом.txt")))


# -------------------------------- 4. /boot/efi не смонтирован — пометка
def t_wipe_esp_note():
    saved = (year.WIPE_DRY, year.DRY_RUN)
    year.WIPE_DRY, year.DRY_RUN = True, False
    try:
        steps = year.wipe()
    finally:
        year.WIPE_DRY, year.DRY_RUN = saved
    if os.path.ismount("/boot/efi"):
        print("  (~) /boot/efi смонтирован на этой машине — "
              "проверка пометки пропущена")
        return
    check("пометка про ESP без монтирования",
          any("/boot/efi не смонтирован" in s for s in steps), steps)


# --------------------------------------- 5. install.sh: статические
def t_install_sh_static():
    with open(os.path.join(REPO, "install.sh"), encoding="utf-8") as f:
        src = f.read()
    check("efibootmgr ставится установщиком", "efibootmgr" in src)
    check("пустой пользователь — громкий отказ",
          "В /home не найден пользователь" in src, "нет guard-выхода")


# ----------------------- 6. init: выбор NTFS-раздела на C:/D:
class _P:
    def __init__(self, args, rc=0, stdout=""):
        self.args = args
        self.returncode = rc
        self.stdout = stdout


def _init_run(cmds_out, inputs, records):
    """Поддельные input/subprocess для cmd_init."""
    real_input = input
    real_run = subprocess.run
    queue = list(inputs)

    def fake_input(prompt=""):
        if queue:
            return queue.pop(0)
        return ""

    def fake_run(cmd, *a, **kw):
        records.append(cmd)
        key = " ".join(str(x) for x in cmd)
        for pat, out in cmds_out.items():
            if pat in key:
                return _P(cmd, 0, out)
        return _P(cmd, 0, "")

    builtins_input = __builtins__["input"] if isinstance(
        __builtins__, dict) else __builtins__.input
    builtins_input = real_input
    import builtins as _b
    _b.input = fake_input
    subprocess.run = fake_run
    # чистые состояние/конфиг
    for p in (common.STATE_PATH, os.environ["HRANITEL_CONF"]):
        if os.path.exists(p):
            os.remove(p)
    try:
        cli = load_cli("hranitel_init_v124")
        rc = cli.cmd_init()
    finally:
        _b.input = real_input
        subprocess.run = real_run
    return rc


def t_init_no_mounting_and_default_archive():
    # v1.8.0: монтирование NTFS делает install.sh автоматически; init
    # больше НЕ монтирует и не спрашивает раздел — только путь архива
    records = []
    cmds = {
        "ls /home": "testuser\n",
    }
    inputs = ["", "4", "1", "30", "", "",
              "https://api.example/v1", "ключ", "модель"]
    rc = _init_run(cmds, inputs, records)
    check("init завершился", rc == 0, rc)
    mount_cmds = [c for c in records
                  if "mount /dev/" in " ".join(str(x) for x in c)]
    check("init НИЧЕГО не монтирует (автомонтирование — install.sh)",
          not mount_cmds, records)
    conf = common.load_conf()
    check("архив по умолчанию /mnt/windows/Учёба/Год-1",
          conf.get("windows_archive_dir") == "/mnt/windows/Учёба/Год-1",
          conf.get("windows_archive_dir"))
    check("пользователь записан в конфиг",
          conf.get("user") == "testuser", conf.get("user"))
    check("год начат (state.json)", common.load_json(
        common.STATE_PATH).get("year_start") is not None)


def t_init_lists_automounted():
    # v1.8.0: найденные автомонтированные разделы показываются списком,
    # последний — база пути архива по умолчанию
    records = []
    cmds = {
        "ls /home": "testuser\n",
    }
    real_isdir, real_listdir = os.path.isdir, os.listdir

    def fake_isdir(p):
        if p == "/mnt/windows" or p.startswith("/mnt/windows/"):
            return True
        return real_isdir(p)

    def fake_listdir(p):
        if p == "/mnt/windows":
            return ["Windows", "Data"]
        return real_listdir(p)

    os.path.isdir = fake_isdir
    os.listdir = fake_listdir
    try:
        inputs = ["", "4", "1", "30", "", "",
                  "https://api.example/v1", "ключ", "модель"]
        rc = _init_run(cmds, inputs, records)
    finally:
        os.path.isdir = real_isdir
        os.listdir = real_listdir
    check("init с автомонтированными разделами завершился", rc == 0, rc)
    conf = common.load_conf()
    check("архив на последнем автомонтированном разделе",
          conf.get("windows_archive_dir") == "/mnt/windows/Data/Учёба/Год-1",
          conf.get("windows_archive_dir"))
    st = common.load_json(common.STATE_PATH)
    check("инициализация через init_year (строгий цикл 4 дн.)",
          st.get("strict_work_days_left") == 4, st.get("strict_work_days_left"))


# ------------------- 8. NVRAM: записи нет (rc=1) — пометка, не падение
def t_nvram_entry_missing():
    real_run = subprocess.run

    def fake_run(cmd, *a, **kw):
        return _P(cmd, rc=1, stdout="")   # efibootmgr: записи нет

    subprocess.run = fake_run
    try:
        steps = year._efi_nvram_del(("ubuntu", "Linux Mint"))
    finally:
        subprocess.run = real_run
    check("отсутствующая NVRAM-запись — честная пометка",
          len(steps) == 2 and all("не удалилась" in s for s in steps),
          steps)


# ---------------- 9. обратимый режим (REAL_WIPE=0) жив после v1.2.4
def t_restriction_still_available():
    fresh_state()
    saved = (year.WIPE_DRY, year.DRY_RUN, year.REAL_WIPE)
    year.WIPE_DRY, year.DRY_RUN, year.REAL_WIPE = False, False, False
    try:
        r = year.termination("тест: откат v1.2.4")
    finally:
        year.WIPE_DRY, year.DRY_RUN, year.REAL_WIPE = saved
    check("обратимый финал работает (mode=restriction)",
          r.get("mode") == "restriction", r)
    st = common.load_json(common.STATE_PATH)
    check("os_lockdown выставлен", st.get("os_lockdown") is True)


if __name__ == "__main__":
    print("=" * 60)
    print("  КРАЕВЫЕ ТЕСТЫ v1.2.4 — двухдисковая машина (C: и D:)")
    print("=" * 60)
    t_archive_inside_home()
    t_wipe_skips_mounts()
    t_wipe_no_efibootmgr()
    t_wipe_esp_note()
    t_install_sh_static()
    t_init_no_mounting_and_default_archive()
    t_init_lists_automounted()
    t_nvram_entry_missing()
    t_restriction_still_available()
    print("=" * 60)
    print(f"Пройдено: {len(PASSED)}   Падений: {len(FAILED)}")
    if FAILED:
        print("ПАДЕНИЯ:", ", ".join(FAILED))
        sys.exit(1)
    print("ВСЕ КРАЕВЫЕ ТЕСТЫ ПРОЙДЕНЫ")
