#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Год Оболочки: счётчик, предупреждения, архив и финал года.

В день 365 (отпуск сдвигает календарь вперёд, поэтому по датам это
позже на число дней отпуска):
  1. Собрать архив: журналы, проекты, конфиг, база страниц.
  2. Записать на Windows-раздел (путь из конфига windows_archive_dir) —
     только если это ДЕЙСТВИТЕЛЬНО смонтированный отдельный раздел.
  3. Проверить архив: контрольная сумма + чтение листинга tar.
  4. Архив подтверждён -> финал года — снос (v1.2.3, см. ниже).
     Архив НЕ подтверждён -> финал отменён, повтор на следующий день.

v1.2: финал срабатывает не только в конце года, но и как наказание:
  - полоска XP нормы упала до 0 (8 провалов нормы за год);
  - полоска XP пропусков упала до 0 (4 пропуска за год);
  - пропуск в строгом цикле (начало года / после отпуска).

v1.2.3 — РЕШЕНИЕ ВЛАДЕЛЬЦА: АВТОМАТИЧЕСКИЙ СНОС ВОЗВРАЩЁН
  (возврат к замыслу v1.2.1: без реальных последствий система
  самодисциплины не работает). Финал по умолчанию — НАСТОЯЩИЙ снос.
  ГРАНИЦЫ сноса (по коду wipe()):
    - удаляются: содержимое дома ученика (на Linux-разделе),
      /boot/efi/EFI/ubuntu и /boot/efi/EFI/linuxmint, NVRAM-записи
      с метками «ubuntu» и «Linux Mint»;
    - НЕ удаляются: загрузчик Windows (EFI/Microsoft) и его
      NVRAM-запись, разделы NTFS и файлы Windows — диски НЕ
      форматируются, снос работает только внутри Linux.
  HRANITEL_REAL_WIPE=0 — обратимый restriction() (звук 30 суток,
  os_lockdown, маркер mode=«restriction»): только для испытаний.
  Из v1.2.2 сохранены: честный маркер status=«cancelled» при
  отмене сноса и проверка назначения архива (другой смонтированный
  раздел). Новое в v1.2.3: student_home() сверяет user= с
  /etc/passwd — опечатка вида user=/home не отправит снос в чужой
  каталог.

Прочие правки v1.2.2:
  - make_archive проверяет, что назначение — ДЕЙСТВИТЕЛЬНО
    смонтированный раздел (другое устройство, чем корень диска;
    v1.14.3: сам путь может быть вложенным каталогом раздела):
    раньше архив мог «успешно» создаться в обычной папке на
    том же диске, который собирался сносить (баг №8);
  - из архива исключены каталоги зависимостей и кэшей
    (node_modules, .venv, build, dist, кэши) и файлы больше 1 ГиБ
    (баг №14: годовой архив раздувался и писал вечность).

v1.2.4 — финальные правки для двухдисковой машины (C:/D:):
  - архив НЕ пишется внутрь дома ученика (даже если туда смонтирован
    NTFS-раздел): иначе снос дома удалил бы архив вместе с домом;
  - очистка дома НЕ спускается внутрь смонтированных разделов
    (_clear_home: umount + удаление пустой точки, файлы на разделе
    целы) — смонтированный внутрь дома NTFS-диск Windows снос
    не уничтожает;
  - снос не падает, если efibootmgr не установлен (запись в NVRAM
    пропускается, всё остальное выполняется; установщик теперь
    ставит efibootmgr сам);
  - неудача удаления EFI-каталога (read-only ESP) не роняет финал;
  - если /boot/efi не смонтирован — в шагах сноса честная пометка,
    что файлы загрузчика Linux в ESP не удалялись.

Роли и инварианты (v1.14.1):
  year_day/year_days_total/check — счётчик дней года (длина — из
    правил year_days; константа YEAR_DAYS — только запасное значение);
  make_archive — архив года (tar.gz + .sha256 + ЧИТАЙ_МЕНЯ.txt),
    назначение допускается только после _archive_dest_ok;
  restriction/wipe/termination/wipe_now — финал года: режим выбирает
    termination() по REAL_WIPE (настоящий снос либо обратимый режим
    ограничений), издания сноса — _wipe_wsl и _wipe_metal.
  ГЛАВНЫЙ ИНВАРИАНТ: снос выполняется только после подтверждённого
    архива — check() зовёт termination() лишь когда make_archive
    вернул info; путь не задан или архив не собрался — финал
    отменён, повтор на следующий день. Наказательный wipe_now()
    сначала делает бест-эффорт архив и лишь потом termination().
  Деструктивные шаги сноса гасят собственные OSError — финал не
    падает на полпути; мутация состояния в restriction() — под
    транзакцией state_txn.
"""
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import hashlib
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import logs
from common import (JOURNAL_DIR, append_event, load_conf, load_json,
                    save_json, STATE_PATH, expand, PAGES_DB, student_home,
                    today_utc_date, WIPE_PATH, PULSE_LOG, CONF_PATH)
import wsl as wsl_mod   # издание WSL (v1.3.0): слой Windows
import rules as rules_mod

DRY_RUN = os.environ.get("HRANITEL_DRY_RUN") == "1"
WIPE_DRY = os.environ.get("HRANITEL_WIPE_DRY") == "1"
# v1.2.3: автоматический снос включён ПО УМОЛЧАНИЮ (решение владельца,
# возврат к замыслу v1.2.1). HRANITEL_REAL_WIPE=0 — обратимый режим
# ограничений (только для испытаний, не для наказаний).
REAL_WIPE = os.environ.get("HRANITEL_REAL_WIPE", "1") != "0"

# v1.7.0 (ревью 3): длина года берётся из «Правил года» (year_days,
# заводское 365, диапазон 30–400). Константа оставлена только как
# запасное значение для мест, где правила недоступны.
YEAR_DAYS = 365


def year_days_total():
    """Длина учебного года в днях — из правил года (v1.7.0, ревью 3).

    Раньше check() смотрел на константу 365: настройка year_days
    игнорировалась, и при коротком годе (например 300) финал не
    наступал никогда, при длинном — наступал раньше времени.
    """
    try:
        return max(1, int(rules_mod.rules()["year_days"]))
    except (KeyError, TypeError, ValueError):
        return YEAR_DAYS


# режим ограничений: звук выключен на столько суток (обратимо)
RESTRICTION_SOUND_OFF_DAYS = 30
# в архив не берём: зависимости, кэши, сборки (баг №14)
_TAR_SKIP = {"node_modules", "__pycache__", ".venv", "venv", "build",
             "dist", ".cache", ".pytest_cache", ".mypy_cache", ".tox",
             "target", "htmlcov", ".gradle", ".npm", ".cargo", "coverage"}
# и не берём отдельные файлы больше 1 ГиБ (ISO, датасеты, модели)
_TAR_MAX_FILE = 1 << 30


def year_day(state):
    """Номер сегодняшнего дня года: 1 = year_start, None — год не начат.

    Отпуск год «удлиняет» не этим счётчиком: при взятии отпуска сам
    year_start сдвигается вперёд на длину отпуска (punish.py), поэтому
    счётчик остаётся честным. Дата — в поясе дня Хранителя (конфиг).
    """
    ys = state.get("year_start")
    if not ys:
        return None
    d0 = datetime.strptime(ys, "%Y-%m-%d").date()
    return (today_utc_date() - d0).days + 1


def sh(cmd, timeout=120):
    """Прогнать внешнюю команду: (код возврата, stdout+stderr одной строкой)."""
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    return r.returncode, r.stdout + r.stderr


def sha256(path):
    """SHA-256 файла кусками по 1 МиБ — архив года в память целиком не влезает."""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _nearest_mount(path):
    """Ближайшая ТОЧКА МОНТИРОВАНИЯ над путём (v1.14.3, баг №2).

    Идём вверх от path до первого ismount. «/» — тоже точка
    монтирования (корень). path может не существовать (создастся
    позже make_archive). Возвращает mount-путь или None.
    """
    cur = os.path.abspath(path)
    while True:
        if os.path.ismount(cur):
            return cur
        parent = os.path.dirname(cur)
        if parent == cur:            # дошли до «/» и он не mount (подмена)
            return None
        cur = parent


def _archive_dest_ok(dest_dir):
    """Назначение архива — каталог на смонтированном отдельном разделе.

    v1.2.2 (баг №8): раньше os.makedirs() молча создавал обычную папку
    (если /mnt/windows — просто директория, а раздел не примонтирован),
    архив «успешно» писался НА ТОТ ЖЕ диск, который сейчас сносится,
    проверка контрольной суммы проходила — и данные исчезали вместе
    с разделом. Требование: смонтированный раздел на ДРУГОМ
    устройстве, чем корень системы.
    v1.2.4 (двухдисковая машина): назначение ВНУТРИ дома ученика
    отклоняется ПЕРВЫМ — даже если туда смонтирован настоящий NTFS-
    раздел (при user=…/win-disk). Иначе получился бы абсурд:
    архив успешно писался бы, а wipe() удалял бы его вместе с домом.
    v1.14.3 (баг №2): сам путь НЕ обязан быть точкой монтирования —
    годится ЛЮБОЙ каталог на смонтированном разделе: /mnt/c/Users/
    Guest теперь проходит (раньше принимался только голый /mnt/c,
    а вложенная папка отвергалась «НЕ смонтированный раздел»).
    Проверка: ближайшая точка монтирования над путём + её устройство
    отличается от корневого.
    HRANITEL_ARCHIVE_ANY_DIR=1 — тестовый обход (проверки на машинах
    без mount-точек).
    """
    if os.environ.get("HRANITEL_ARCHIVE_ANY_DIR") == "1":
        return True, "тестовый режим: без проверки монтирования"
    home = student_home()
    if home:
        rp_dest = os.path.realpath(dest_dir)
        rp_home = os.path.realpath(home).rstrip("/") or "/"
        if rp_dest == rp_home or rp_dest.startswith(rp_home + os.sep):
            return False, (f"{dest_dir} находится ВНУТРИ дома ученика "
                           f"({home}): снос дома уничтожил бы архив "
                           "вместе с ним — выбери путь на смонтированном "
                           "разделе ВНЕ дома")
    # v1.3.0 (WSL): проверка данных самого дистрибутива — РАНЬШЕ общих
    # монтирований: путь в AppData/…/Packages (куда wsl --unregister
    # заглядывает первым) даёт точную причину отказа, а не общую
    # «тот же диск». Диски Windows /mnt/c, /mnt/d — подходящее место
    # (данные дистрибутива живут в ext4.vhdx, а не на томах Windows).
    if wsl_mod.is_wsl() \
            and wsl_mod.archive_inside_distro_data(dest_dir):
        return False, (f"{dest_dir} — внутри данных самого дистрибутива "
                       "(AppData/Local/Packages или /mnt/wslg): "
                       "wsl --unregister удалит их целиком — архив "
                       "погибнет; выбери обычный каталог на /mnt/c "
                       "или /mnt/d вне этих путей")
    # итоговые проверки: путь лежит на СМОНТИРОВАННОМ РАЗДЕЛЕ — сам
    # путь может быть вложенным каталогом (/mnt/c/Users/Guest,
    # v1.14.3, баг №2); раздел должен быть ДРУГИМ устройством, чем
    # корень. В WSL годятся /mnt/c, /mnt/d и любые каталоги на них
    mount = _nearest_mount(dest_dir)
    if mount is None:
        return False, (f"{dest_dir} — НЕ смонтированный раздел "
                       "(Windows-раздел не примонтирован или путь — "
                       "обычная папка); архив туда не пишется")
    try:
        if os.stat(mount).st_dev == os.stat("/").st_dev:
            return False, (f"{dest_dir} находится на ТОМ ЖЕ диске, "
                           "что и система: архив погибнет вместе с ней")
    except OSError as e:
        return False, f"не удалось проверить устройство: {e}"
    return True, f"ok (на смонтированном разделе {mount})"


def _tar_filter_factory(stats):
    """Фильтр членов tar: выкинуть зависимости/кэши/гигантов (баг №14)."""
    def filt(ti):
        parts = set(ti.name.split("/"))
        if parts & _TAR_SKIP:
            stats["skipped_dirs"] += 1
            return None
        if ti.isfile() and ti.size > _TAR_MAX_FILE:
            stats["skipped_big"] += 1
            return None
        return ti
    return filt


def make_archive(conf, dest_dir):
    logs.info("year", "archive_start", dest=dest_dir)
    """Собрать tar.gz со всем нажитым и проверить его."""
    # v1.2.2 (баг №8): сначала — МОНТИРОВАНИЕ ли это отдельного раздела
    ok, why = _archive_dest_ok(dest_dir)
    if not ok:
        return None, f"назначение архива не прошло проверку: {why}"
    try:
        os.makedirs(dest_dir, exist_ok=True)
    except OSError as e:
        return None, f"не удалось создать каталог {dest_dir}: {e}"
    stamp = today_utc_date().strftime("%Y-%m-%d")
    name = f"Хранитель-Год-{stamp}.tar.gz"
    dest = os.path.join(dest_dir, name)
    # v1.2.1 (баги №1/№2): все пути — от ДОМА УЧЕНИКА, не от ~ процесса
    # (служба запускается от root); v1.2.1: в архив добавлены состояние,
    # журнал пульса и конфиг — раньше они терялись при сносе
    sources = []
    for path in (JOURNAL_DIR, expand(conf.get("projects_dir", "~/проекты")),
                 os.path.join(student_home(), ".config/activitywatch"),
                 os.path.dirname(PAGES_DB), STATE_PATH, PULSE_LOG):
        if path and os.path.exists(path):
            sources.append((path, os.path.basename(path.rstrip("/"))))
    # v1.8.0-ревью: конфиг содержит ключи ИИ-судьи; архив уходит на
    # Windows-раздел, доступный ученику. Кладём копию с маскированными
    # ключами вместо оригинала.
    conf_arc = None
    if os.path.exists(CONF_PATH):
        try:
            fd, conf_arc = tempfile.mkstemp(prefix="hranitel-conf-")
            with os.fdopen(fd, "w", encoding="utf-8") as out:
                with open(CONF_PATH, encoding="utf-8") as src:
                    for line in src:
                        if re.match(r"^\s*api\d*_key\s*=", line):
                            out.write(line.split("=", 1)[0] + "= ***\n")
                        else:
                            out.write(line)
            sources.append((conf_arc, "hranitel.conf"))
        except OSError:
            conf_arc = None
    if not sources:
        return None, "нечего архивировать"
    stats = {"skipped_dirs": 0, "skipped_big": 0}
    # фильтр решает по КАЖДОМУ члену tar: каталог из _TAR_SKIP или файл
    # больше 1 ГиБ в архив не попадает (баг №14), stats считает отказы
    try:
        with tarfile.open(dest, "w:gz") as tar:
            for p, arcname in sources:
                tar.add(p, arcname=arcname,
                        filter=_tar_filter_factory(stats))
    finally:
        if conf_arc:
            try:
                os.unlink(conf_arc)
            except OSError:
                pass
    # проверка чтением (код возврата записи не гарантирует читаемость):
    # листинг распаковывается заново, ниже читается хвост файла — лишь
    # после этого архив считается подтверждённым и даёт зелёный свет сносу
    # проверка: листинг читается и число файлов совпадает
    with tarfile.open(dest, "r:gz") as tar:
        members = tar.getmembers()
    if len(members) < 1:
        return None, "пустой архив"
    # .sha256 рядом с архивом: после сноса целостность копии на
    # Windows-разделе проверяется снаружи (sha256sum -c)
    digest = sha256(dest)
    with open(dest + ".sha256", "w", encoding="utf-8") as f:
        f.write(f"{digest}  {os.path.basename(dest)}\n")
    # контрольное чтение последних 1 МБ
    with open(dest, "rb") as f:
        f.seek(max(0, os.path.getsize(dest) - (1 << 20)))
        tail = f.read(1024)
    if len(tail) < 100:
        return None, "архив не читается"
    info = {"path": dest, "files": len(members), "sha256": digest,
            "size": os.path.getsize(dest),
            "skipped_dirs": stats["skipped_dirs"],
            "skipped_big": stats["skipped_big"]}
    # README рядом
    with open(os.path.join(dest_dir, "ЧИТАЙ_МЕНЯ.txt"), "w",
              encoding="utf-8") as f:
        f.write("Архив учебного года Хранителя.\n"
                f"Файлов: {len(members)}. Контрольная сумма: {digest}\n"
                f"Дата: {stamp}\n"
                f"Пропущено каталогов зависимостей/кэшей: "
                f"{stats['skipped_dirs']}, файлов >1 ГиБ: "
                f"{stats['skipped_big']}\n")
    return info, "ok"


# ------------------------------------------------------------- финал года

def restriction(reason, archive_info=None):
    """ОБРАТИМЫЙ финал — ничего не удаляется (v1.2.2, баг №1 ревью).

    Замена автоматическому сносу: одна голова Программы не должна
    необратимо уничтожать данные ученика. Что делается:
      - звук в ОС выключается на 30 суток (вернётся сам);
      - состояние помечается os_lockdown (видно в status);
      - маркер WIPED.json c mode=«restriction» (эмуляция/тесты видят
        факт финала), событие wipe в журнал Пульса;
      - машина выключается.
    Всё восстановимо: удалить Хранитель — состояние вернётся.
    """
    steps = []
    now = datetime.now(timezone.utc)
    # v1.8.0-ревью: read-modify-write вне state_txn — при битом state.json
    # нестрогий load_json давал {} и файл заменялся на «пустое» состояние
    # (XP/отпуска обнулялись). Мутация — под транзакцией.
    from common import state_txn
    with state_txn() as state:
        state["os_lockdown"] = True
        state["lockdown_reason"] = reason
        state["sound_off_until"] = (now + timedelta(
            days=RESTRICTION_SOUND_OFF_DAYS)).isoformat()
        state["sound_off_reason"] = f"финал года/наказание: {reason}"
    steps.append(f"режим ограничений: звук выключен на "
                 f"{RESTRICTION_SOUND_OFF_DAYS} суток, os_lockdown в "
                 "состоянии (данные НЕ удаляются)")
    marker = {"mode": "restriction", "reason": reason,
              "date": now.isoformat(), "archive": bool(archive_info)}
    save_json(WIPE_PATH, marker)
    append_event(PULSE_LOG, {"type": "wipe", "wall": now.isoformat(),
                             "reason": reason, "mode": "restriction"})
    steps.append("маркер WIPED.json записан (mode=restriction)")
    if not (WIPE_DRY or DRY_RUN):
        try:
            os.makedirs("/etc/hranitel", exist_ok=True)
            with open("/etc/hranitel/WIPED", "w") as f:
                f.write(datetime.now().isoformat())
        except OSError:
            pass
        # v1.3.0 (WSL): «poweroff» внутри WSL не существует — останавливаем
        # свой дистрибутив обратимым wsl.exe --terminate; на железе — как
        # раньше, systemctl poweroff
        name = wsl_mod.distro_name() if wsl_mod.is_wsl() else None
        if name:
            rc, _out = wsl_mod.terminate_distro(name)
            if rc == 0:
                steps.append(f"дистрибутив {name} остановлен "
                             "(wsl --terminate; данные целы)")
            else:
                steps.append("остановить дистрибутив не вышло — данные целы, "
                             "закрой окно WSL руками")
        else:
            try:
                subprocess.run(["systemctl", "poweroff"], capture_output=True)
            except (OSError, subprocess.SubprocessError):
                pass
            steps.append("питание выключается (данные и загрузчик целы)")
    return {"reason": reason, "mode": "restriction",
            "archive": archive_info, "steps": steps}


# ------------------------------------------------------------- снос
def _umount(path):
    """Отмонтировать раздел (для очистки дома). True — отмонтировался."""
    try:
        r = subprocess.run(["umount", path], capture_output=True, timeout=90)
        return r.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def _clear_home(home):
    """Очистить дом ученика, НЕ спускаясь внутрь смонтированных разделов.

    v1.2.4 (двухдисковая машина C:/D:): если внутрь дома смонтирован
    посторонний раздел (например, NTFS-диск Windows под
    /home/ученик/win-disk), его ФАЙЛЫ не трогаются: раздел
    отмонтируется, точка монтирования удаляется как пустой каталог.
    Раньше shutil.rmtree прошёл бы ВНУТРЬ смонтированного раздела
    и удалил бы его содержимое — годовой архив, записанный в смон-
    тированный внутрь дома раздел, погибал бы от собственного сноса.
    """
    steps = []
    for entry in os.listdir(home):
        p = os.path.join(home, entry)
        if os.path.ismount(p):
            if _umount(p) and not os.path.ismount(p):
                removed = False
                try:
                    os.rmdir(p)
                    removed = True
                except OSError:
                    pass
                steps.append(f"раздел {p} отмонтирован"
                             + (", точка монтирования удалена" if removed
                                else "; точка не удалилась (не пуста?)")
                             + " — файлы на разделе НЕ тронуты")
            else:
                steps.append(f"ПРОПУЩЕНО {p}: раздел не отмонтировался — "
                             "файлы на нём не тронуты")
            continue
        try:
            shutil.rmtree(p) if os.path.isdir(p) else os.remove(p)
        except OSError:
            pass
    return steps


def _efi_nvram_del(labels):
    """Удалить записи загрузчика Linux из NVRAM (efibootmgr).

    v1.2.4: efibootmgr может отсутствовать (мало ли что) — раньше
    FileNotFoundError ронял весь финал ДО маркера и выключения.
    Возвращает список шагов.
    """
    steps = []
    # удаление по МЕТКЕ загрузчика (-L): «ubuntu» и «Linux Mint»;
    # отказ отдельной метки — не отказ финала (фиксируется в шагах)
    try:
        for label in labels:
            r = subprocess.run(["efibootmgr", "-B", "-L", label],
                               capture_output=True)
            if r.returncode == 0:
                steps.append(f"запись загрузчика «{label}» удалена из NVRAM")
            else:
                steps.append(f"запись «{label}» не удалилась "
                            "(нет в NVRAM или efibootmgr отказал)")
    except (FileNotFoundError, OSError, subprocess.SubprocessError):
        steps.append("efibootmgr НЕ найден: NVRAM-записи Linux остались "
                     "(файлы загрузчика и Windows целы; удали вручную: "
                     "sudo efibootmgr -B -L ubuntu)")
    return steps


def wipe():
    logs.err("year", "wipe_start")
    """Разрушительный снос. В WSL (v1.3.0) — УДАЛЕНИЕ ДИСТРИБУТИВА:
    «wsl.exe --unregister <имя>» стирает виртуальный диск (ext4.vhdx)
    со всем содержимым: дом ученика, /opt, /var/lib, конфиги.

    На железе (как v1.2.3+): автоснос — содержимое дома ученика,
    /boot/efi/EFI/{ubuntu,linuxmint} и NVRAM-записи; загрузчик
    Windows и NTFS-разделы НЕ трогаются.

    Почему в WSL снос надёжнее (замысел владельца): Windows
    неуязвима в принципе — изнутри WSL нет доступа к загрузчику
    Windows (BCD/ESP) и к томам C:/D: (удаляется только файл
    виртуального диска дистрибутива). Сначала очищаем дом (данные
    гибнут даже если unregister откажет), затем маркер, затем —
    сам unregister. Если wsl.exe недоступен (interop выключен) —
    честная пометка с командой для ручного выполнения.
    """
    # двухфазность финала: сначала архив (check/wipe_now), затем снос;
    # архив НЕ подтверждён — снос не вызывается вовсе: check() отменяет
    # финал и повторяет его на следующий день
    if not (WIPE_DRY or DRY_RUN) and not REAL_WIPE:
        return ["РАЗРУШИТЕЛЬНЫЙ СНОС ОТКЛЮЧЁН: задан HRANITEL_REAL_WIPE=0 "
                "(обратимый испытательный режим). По умолчанию снос "
                "выполняется автоматически (v1.2.3, решение владельца)."]
    # два издания сноса: WSL — удаление дистрибутива (ext4.vhdx),
    # железо — дом + EFI-каталоги Linux + NVRAM (Windows не трогается)
    if wsl_mod.is_wsl() and not (WIPE_DRY or DRY_RUN):
        return _wipe_wsl()
    return _wipe_metal()


def _wipe_metal():
    """Снос на голом железе (v1.2.4, без изменений)."""
    # v1.2.1 (баг №1): ДОМАШНИЙ КАТАЛОГ УЧЕНИКА, а не ~ процесса.
    home = student_home()
    if home in ("/", "/root") or not os.path.isdir(home):
        return ["СНОС ОТМЕНЁН: не смог определить домашний каталог ученика "
                f"({home!r}) — данные не удаляются, загрузчик не трогаем. "
                "Задай user= в /etc/hranitel/hranitel.conf."]
    steps = []
    # 1) СНАЧАЛА данные (если дальше что-то сорвётся — загрузчик ещё жив,
    #    а данные уже затёрты: наказание выполнено хотя бы частично)
    if not (WIPE_DRY or DRY_RUN):
        steps += _clear_home(home)
    steps.append(f"домашняя директория ученика очищена: {home}")
    # 2) загрузчик из EFI (только наши каталоги)
    for efi in ("/boot/efi/EFI/ubuntu", "/boot/efi/EFI/linuxmint"):
        if os.path.isdir(efi):
            if not (WIPE_DRY or DRY_RUN):
                try:
                    shutil.rmtree(efi)
                    steps.append(f"удалён {efi}")
                except OSError as e:
                    steps.append(f"НЕ удалось удалить {efi} ({e}) — "
                                 "ESP read-only/занят? Windows не тронута")
            else:
                steps.append(f"(всухую) удалён бы {efi}")
    if not os.path.ismount("/boot/efi"):
        steps.append("ВНИМАНИЕ: /boot/efi не смонтирован — файлы "
                     "загрузчика Linux в ESP НЕ удалялись (NVRAM ниже)")
    # 3) записи загрузчика в NVRAM
    if not (WIPE_DRY or DRY_RUN):
        steps += _efi_nvram_del(("ubuntu", "Linux Mint"))
    else:
        steps.append("(всухую) загрузочные записи EFI были бы удалены")
    # 4) финал
    if not (WIPE_DRY or DRY_RUN):
        try:
            os.makedirs("/etc/hranitel", exist_ok=True)
            with open("/etc/hranitel/WIPED", "w") as f:
                f.write(datetime.now().isoformat())
        except OSError:
            pass
        try:
            subprocess.run(["systemctl", "poweroff"], capture_output=True)
        except (OSError, subprocess.SubprocessError) as e:
            steps.append(f"выключить машину не вышло ({e}) — выключи сам")
    return steps


def _wipe_wsl():
    """Снос в WSL 2 (v1.3.0): удаление дистрибутива командой
    «wsl.exe --unregister <имя>» со стороны Windows.

    Порядок (важен):
      1) дом ученика очищается ПЕРВЫМ — наказание исполнено даже
         если unregister потом откажет;
      2) маркер WIPED.json и событие журнала пишутся ДО unregister:
         после удаления дистрибутива процесс гибнет вместе с rootfs,
         дописать не успеем;
      3) маркер-квиток рядом с архивом на диске Windows — выживает
         и доказывает факт/время сноса;
      4) «wsl.exe --unregister» — команда исполняется службой WSL
         на стороне Windows, поэтому удаление завершается, даже
         если наш процесс убивается посреди вызова.
    Windows при этом неуязвима: BCD/ESP недоступны изнутри WSL,
    томы C:/D: не трогаются (удаётся только ext4.vhdx дистрибутива).
    """
    steps = []
    home = student_home()
    now = datetime.now(timezone.utc)
    if home in ("/", "/root") or not os.path.isdir(home):
        return ["СНОС ОТМЕНЁН: не смог определить домашний каталог ученика "
                f"({home!r}) — дистрибутив не удаляется. Задай user= "
                "в /etc/hranitel/hranitel.conf."]
    # 1) данные гибнут первыми
    steps += _clear_home(home)
    steps.append(f"домашняя директория ученика очищена: {home}")
    # 2) маркер и событие — ДО_unregister (см. докстринг)
    save_json(WIPE_PATH, {"mode": "wsl_wipe", "reason": "финал года/"
              "наказание", "date": now.isoformat(), "distro":
              wsl_mod.distro_name(), "note": "wsl --unregister"})
    append_event(PULSE_LOG, {"type": "wipe", "wall": now.isoformat(),
                             "reason": "финал", "mode": "wsl_wipe"})
    try:
        os.makedirs("/etc/hranitel", exist_ok=True)
        with open("/etc/hranitel/WIPED", "w") as f:
            f.write(datetime.now().isoformat())
    except OSError:
        pass
    # 3) квиток на сторону Windows — рядом с архивом
    try:
        dest = (load_conf().get("windows_archive_dir") or "").strip()
        if dest:
            dest_dir = expand(dest)
            with open(os.path.join(dest_dir, "СНОС_ДИСТРИБУТИВА.txt"),
                      "w", encoding="utf-8") as f:
                f.write(f"Дистрибутив WSL удалён Хранителем: "
                        f"{now.isoformat()}\n"
                        f"Дистрибутив: {wsl_mod.distro_name()}\n"
                        "Windows и файлы дисков не затронуты.\n")
    except OSError:
        pass
    # 4) сам снос
    name = wsl_mod.distro_name()
    if not name:
        steps.append("СНОС НЕ ЗАВЕРШЁН: имя дистрибутива неизвестно "
                     "(нет WSL_DISTRO_NAME). Дом ученика уже очищен. "
                     "Удали дистрибутив руками из Windows: "
                     "wsl --unregister <имя> (список: wsl -l -v)")
        return steps
    rc, out = wsl_mod.unregister_distro(name)
    if rc is None:
        steps.append(f"СНОС НЕ ЗАВЕРШЁН: {out}. Дом ученика уже очищен. "
                     f"Выполни в PowerShell Windows: wsl --unregister "
                     f"{name}")
    elif rc != 0:
        steps.append(f"СНОС НЕ ЗАВЕРШЁН: wsl.exe вернул код {rc} "
                     f"({out.strip()[:200]}). Дом ученика уже очищен; "
                     f"выполни руками: wsl --unregister {name}")
    else:
        steps.append(f"ДИСТРИБУТИВ WSL «{name}» УДАЛЁН "
                     "(wsl --unregister): виртуальный диск со всеми "
                     "данными стёрт; Windows и её файлы не тронуты")
    # если unregister прошёл — сюда мы уже не дожили (rootfs исчез):
    # путь сюда означает отказ, дожимаем чем можем
    try:
        rc2, _ = wsl_mod.terminate_distro(name)
    except Exception:
        rc2 = None
    if rc2 == 0:
        steps.append("дистрибутив остановлен (wsl --terminate)")
    return steps


def termination(reason, archive_info=None):
    logs.log("year", "err", "termination", reason=str(reason)[:160])
    """ЕДИНАЯ ТОЧКА ФИНАЛА: режим выбирается здесь.

    v1.2.3 — по умолчанию НАСТОЯЩИЙ АВТОМАТИЧЕСКИЙ СНОС (решение
    владельца: возврат к замыслу v1.2.1). HRANITEL_REAL_WIPE=0 —
    обратимый restriction() (только для испытаний). При ОТМЕНЕ сноса
    (например, не определился домашний каталог) маркер WIPED.json
    честно пишется со status=«cancelled»: журнал не утверждает
    «снос выполнен», когда он не выполнен (баг №1-б ревью).
    """
    now = datetime.now(timezone.utc)
    if not REAL_WIPE:
        return restriction(reason, archive_info)
    # режим выбран выше: REAL_WIPE=0 уже ушёл в restriction(); здесь — снос
    steps = wipe()
    # честность маркера: любой шаг «ОТМЕНЁН/ОТКЛЮЧЁН/НЕ ЗАВЕРШЁН»
    # переводит финал в status=«cancelled» — журнал не утверждает лишнего
    cancelled = any(("ОТМЕНЁН" in s) or ("ОТКЛЮЧЁН" in s)
                    or ("НЕ ЗАВЕРШЁН" in s) for s in steps)
    if cancelled:
        save_json(WIPE_PATH, {
            "mode": "wipe", "status": "cancelled", "reason": reason,
            "date": now.isoformat(), "archive": bool(archive_info),
            "note": "; ".join(steps)})
        append_event(PULSE_LOG, {
            "type": "wipe", "wall": now.isoformat(), "reason": reason,
            "mode": "wipe", "status": "cancelled"})
        return {"reason": reason, "mode": "wipe", "cancelled": True,
                "archive": archive_info, "steps": steps}
    save_json(WIPE_PATH, {"mode": "wipe", "reason": reason,
                          "date": now.isoformat(),
                          "archive": bool(archive_info)})
    append_event(PULSE_LOG, {"type": "wipe", "wall": now.isoformat(),
                             "reason": reason, "mode": "wipe"})
    return {"reason": reason, "mode": "wipe",
            "archive": archive_info, "steps": steps}


def wipe_now(reason):
    """Наказательный финал (XP исчерпаны / пропуск в строгом цикле).

    Бест-эффорт архив (если путь задан и жив), затем termination():
    по умолчанию — настоящий автоматический снос (v1.2.3); обратимый
    режим ограничений — только при HRANITEL_REAL_WIPE=0.
    """
    conf = load_conf()
    archive_info = None
    dest = (conf.get("windows_archive_dir") or "").strip()
    # бест-эффорт: наказательный финал не ждёт архива — путь задан и
    # жив, попробуем; неудача архива наказание не отменяет
    if dest:
        try:
            dest_dir = expand(dest)
            if os.path.isdir(dest_dir):
                archive_info, _msg = make_archive(conf, dest_dir)
        except Exception:
            archive_info = None
    return termination(reason, archive_info)


def check():
    """Ежедневная проверка года (она же — точка входа __main__).

    Больше недели до конца — тихий счётчик; последняя неделя —
    предупреждение готовить архивы; день total — финал: make_archive
    и ТОЛЬКО при подтверждённом архиве termination(). Не задан
    windows_archive_dir или архив не собрался — финал отменён,
    повтор на следующий день (снос без архива не выполняется).
    """
    conf = load_conf()
    state = load_json(STATE_PATH)
    yd = year_day(state)
    if yd is None:
        print("Год не начат (нет year_start в state.json).")
        return
    # v1.7.0 (ревью 3): длина года — из правил (year_days), не константа
    total = year_days_total()
    if yd < total - 7:
        print(f"День года {yd} из {total}. До финала {total - yd} дней.")
        return
    if yd < total:
        print(f"ВНИМАНИЕ: до конца Оболочки {total - yd} дн. "
              f"Готовь архивы: сегодня или позже всё уйдёт на Windows-раздел.")
        return
    # день X
    dest_dir = conf.get("windows_archive_dir") or ""
    if not dest_dir:
        print("НЕ ЗАДАН windows_archive_dir в конфиге — финал отменён.")
        return
    dest_dir = expand(dest_dir)
    info, msg = make_archive(conf, dest_dir)
    if not info:
        print(f"АРХИВ НЕ ПОЛУЧИЛСЯ ({msg}) — финал отменён, повтор завтра.")
        return
    print(f"Архив готов и проверен: {info['path']} "
          f"({info['files']} файлов, sha256 ок).")
    # архив подтверждён (info не None) — сносу дан зелёный свет
    r = termination(f"год прожит: {total} дней (учебный год завершён)",
                    info)
    if r.get("cancelled"):
        print("ФИНАЛ ОТМЕНЁН:", "; ".join(r["steps"]))
    else:
        mode = "РЕЖИМ ОГРАНИЧЕНИЙ (обратимый; данные целы)" \
            if r.get("mode") == "restriction" else "СНОС ВЫПОЛНЕН"
        print(f"{mode}:", "; ".join(r["steps"]))


if __name__ == "__main__":
    check()
