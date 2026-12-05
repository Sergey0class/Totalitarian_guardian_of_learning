# -*- coding: utf-8 -*-
r"""WSL 2 — слой интеграции с Windows (издание WSL, v1.3.0).

Хранитель v1.3.0 работает в двух средах с ОДНОЙ кодовой базой:
  - голое железо: Linux Mint/Ubuntu рядом с Windows (как v1.2.x);
  - WSL 2 с графической оболочкой WSLg: окна Linux-приложений
    открываются прямо на рабочем столе Windows, звук идёт через
    WSLg, диски Windows уже смонтированы в /mnt/c, /mnt/d —
    ничего размечать и монтировать не нужно.

Ключевое отличие финала года: сносу подлежит ДИСТРИБУТИВ WSL,
а не загрузчик/ОС железа. «wsl.exe --unregister <дистрибутив>»
удаляет виртуальный диск дистрибутива (ext4.vhdx) целиком: дом
ученика, /opt, /var/lib, конфиги — всё содержимое. Windows при
этом НЕУЯЗВИМА (это и был главный замысел переезда на WSL):
  - загрузчик Windows (BCD на скрытом разделе EFI) недоступен
    изнутри WSL в принципе — снос не может его задеть;
  - файлы на C:\ и D:\ не затрагиваются: unregister удаляет
    ТОЛЬКО файл виртуального диска дистрибутива, а не том;
  - другие дистрибутивы WSL (если стоят) не затрагиваются.

Определение среды: /proc/sys/kernel/osrelease содержит «microsoft»
(ядро WSL2). HRANITEL_FORCE_WSL=1 принудительно включает WSL-ветки
(тесты на машинах разработки с обычным ядром). Имя дистрибутива —
env WSL_DISTRO_NAME (ставится самим WSL; HRANITEL_TEST_DISTRO —
подмена для тестов).

Карта функций:
  is_wsl/distro_name — среда и имя дистрибутива (для сноса/остановки);
  windows_drives/drive_letter — диски Windows из /proc/mounts;
  run_wsl/schtasks — interop: Windows-бинарники (wsl.exe, schtasks.exe)
  запускаются ИЗ LINUX, вывод декодирует _decode (UTF-16 по BOM/нулям,
  иначе UTF-8);
  unregister_distro — снос (НЕОБРАТИМ), terminate_distro — обратимая
  остановка; archive_inside_distro_data — защита архива от сноса.

Инварианты:
  - wsl.exe исполняет служба WSL на стороне Windows: даже если наш
    процесс умирает вместе с дистрибутивом, --unregister завершается
    (возврата из вызова может не быть);
  - все вызовы с таймаутом; сбой interop = (None, причина).
"""
import os
import subprocess

# Каталог регистрации дистрибутивов из Store: unregister удаляет
# данные пакета целиком — архив туда писать нельзя (погибнет вместе
# с дистрибутивом). Проверяется часть пути в Windows-примечании.
_PACKAGES_MARK = "appdata/local/packages"
# системные каталоги WSLg — не место для архива
_WSLG_MARKS = ("/mnt/wslg",)


def is_wsl():
    """Мы внутри WSL 2? (env HRANITEL_FORCE_WSL=1 — принудительно)"""
    if os.environ.get("HRANITEL_FORCE_WSL") == "1":
        return True
    if os.environ.get("HRANITEL_FORCE_WSL") == "0":
        return False
    try:
        with open("/proc/sys/kernel/osrelease", "r",
                  encoding="ascii", errors="ignore") as f:
            rel = f.read().lower()
        return "microsoft" in rel or "wsl" in rel
    except OSError:
        return False


# v1.14.5 (баг-репорт №1): сокет аудиосервера WSLg. Настоящий путь,
# которым WSLg проецирует PulseAudio-сервер системного дистрибутива —
# /mnt/wslg/PulseServer (именно его WSLg прописывает в PULSE_SERVER
# интерактивным оболочкам). Старый запасной путь unix:/mnt/wslg/pulse/
# native — ранняя схема WSLg: на актуальных сборках файл не является
# живым сокетом, paplay/pactl получают «Connection refused». Службы
# systemd (демон Пульса, UI-сервер) окружения оболочки НЕ имеют —
# WSLg им PULSE_SERVER не ставит — и раньше молча брели по старому
# пути: звука не было ни у теста уведомлений, ни у лупа неполезных
# сайтов, ни у итогов смены/апелляции (стенды при этом из оболочки
# ученика звучали — оттуда и путаница «стенды работают, бой нет»).
_WSLG_PULSE_SERVERS = (
    "/mnt/wslg/PulseServer",        # актуальный WSLg (2022+)
    "/mnt/wslg/pulse/native",       # ранние сборки WSLg (2021)
)


def pulse_server_candidates():
    """Кандидаты сокета PulseAudio в WSL по приоритету (список путей)."""
    cands = []
    env = os.environ.get("PULSE_SERVER") or os.environ.get(
        "HRANITEL_TEST_PULSE_SERVER")
    if env and not env.startswith(("tcp:", "unix:")):
        env = "unix:" + env
    if env:
        cands.append(env)
    cands.extend("unix:" + p for p in _WSLG_PULSE_SERVERS)
    # дедуп, порядок приоритета сохраняем
    seen, out = set(), []
    for c in cands:
        if c not in seen:
            seen.add(c)
            out.append(c)
    return out


def _socket_exists(path):
    """Файл сокета существует и не каталог? (сбой = нет)."""
    try:
        return os.path.exists(path) and not os.path.isdir(path)
    except OSError:
        return False


def pulse_server_pick(env=None):
    """Выбрать сокет WSLg: первый существующий из кандидатов, иначе первый.

    env=None — взять os.environ; иначе — подставить (тесты). Возвращает
    строку PULSE_SERVER («unix:/mnt/wslg/PulseServer»). Приоритет: уже
    заданное окружением (WSLg сам знает лучше), затем актуальный путь
    WSLg, затем ранняя схема. Если ни один файл не существует —
    возвращаем первый кандидат (подключение честно ошибётся с верным
    адресом, см. диагностику sound.probe_audio).
    """
    environ = os.environ if env is None else env
    if environ.get("PULSE_SERVER"):
        return environ["PULSE_SERVER"]
    for spec in pulse_server_candidates():
        path = spec[len("unix:"):] if spec.startswith("unix:") else spec
        if _socket_exists(path):
            return spec
    return "unix:" + _WSLG_PULSE_SERVERS[0]


def pulse_env(base=None):
    """Окружение с рабочим PULSE_SERVER для аудио-команд в WSL (v1.14.5).

    Копия окружения (или base) с прописанным PULSE_SERVER, если его там
    нет: службы systemd переменных WSLg не получают, интерактивные
    оболочки — получают (тогда значение не трогаем вовсе).
    """
    environ = dict(os.environ if base is None else base)
    if not environ.get("PULSE_SERVER"):
        environ["PULSE_SERVER"] = pulse_server_pick(environ)
    return environ


def distro_name():
    """Имя текущего дистрибутива WSL (для unregister/terminate)."""
    return (os.environ.get("HRANITEL_TEST_DISTRO")
            or os.environ.get("WSL_DISTRO_NAME") or None)


def _mounts_file():
    """Таблица монтирования: /proc/mounts (подмена для тестов — env)."""
    return os.environ.get("HRANITEL_TEST_MOUNTS", "/proc/mounts")


def windows_drives():
    """Смонтированные диски Windows: ['/mnt/c', '/mnt/d', ...].

    В WSL2 диски Windows стоят в /mnt/<буква> с типом 9p (новые
    сборки) или drvfs (старые). Читаем /proc/mounts; для тестов
    файл подменяется env HRANITEL_TEST_MOUNTS.
    """
    drives = []
    try:
        with open(_mounts_file(), "r", encoding="utf-8",
                  errors="ignore") as f:
            for line in f:
                parts = line.split()
                if len(parts) < 3:
                    continue
                dev, mnt, fstype = parts[0], parts[1], parts[2]
                # /mnt/<одна буква> — точка автомонтирования диска WSL
                if mnt.startswith("/mnt/") and len(mnt) == 6 \
                        and mnt[5].isalpha():
                    if fstype in ("9p", "drvfs", "fuseblk") \
                            or dev.lower().lstrip("/").endswith(":"):
                        drives.append(mnt)
    except OSError:
        pass
    # стабильный порядок: c, d, e…
    return sorted(set(drives))


def drive_letter(mount):
    """«/mnt/d» -> «D:» (для сообщений человеку)."""
    if mount and len(mount) >= 6 and mount.startswith("/mnt/") \
            and mount[5].isalpha():
        return mount[5].upper() + ":"
    return mount


def archive_inside_distro_data(path):
    """Архив внутри данных самого дистрибутива? True — отказ.

    Внутри WSL путь /mnt/c/…/AppData/Local/Packages/<пакет>/… —
    это каталог, который «wsl --unregister» удаляет целиком
    (там лежит ext4.vhdx). Архив в таком месте погибнет вместе
    с дистрибутивом — как архив внутри дома ученика на железе.
    """
    p = (path or "").lower()
    if _PACKAGES_MARK in p.replace("\\", "/"):
        return True
    for mark in _WSLG_MARKS:
        if p.startswith(mark.lower()):
            return True
    return False


def interop_available():
    """Есть ли связь с Windows-исполняемыми файлами (wsl.exe)?"""
    try:
        subprocess.run(["wsl.exe", "--version"],
                       capture_output=True, timeout=20)
        return True
    except (OSError, subprocess.SubprocessError):
        return False


def _decode(bytes_):
    """wsl.exe печатает UTF-16LE при вызове изнутри WSL.

    v1.8.0-ревью: раньше utf-16-le пробовался первым ВСЕГДА и «успешно»
    декодировал любой ASCII-ответ (с errors=replace) — диагностика сноса
    превращалась в мусор. UTF-16 берём только по BOM или обилию нулей.
    """
    if not bytes_:
        return ""
    if bytes_[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return bytes_.decode("utf-16", errors="replace")
    sample = bytes_[:200]
    if b"\x00" in sample:
        return bytes_.decode("utf-16-le", errors="replace")
    return bytes_.decode("utf-8", errors="replace")


def run_wsl(args, timeout=60):
    """Выполнить «wsl.exe <args>» через interop.

    Возвращает (код возврата, текст) или (None, причина), если
    interop недоступен (выключен в /etc/wsl.conf). ВАЖНО: для
    --unregister возврата может не быть вообще — процесс убивается
    вместе с дистрибутивом; см. year._wipe_wsl.
    """
    try:
        # interop: wsl.exe — Windows-исполняемый файл, вызванный из
        # Linux; команду исполняет служба WSL на стороне Windows
        r = subprocess.run(["wsl.exe"] + list(args),
                           capture_output=True, timeout=timeout)
        return r.returncode, _decode(r.stdout) + _decode(r.stderr)
    except FileNotFoundError as e:
        return None, f"wsl.exe не найден ({e}) — interop выключен?"
    except (OSError, subprocess.SubprocessError) as e:
        return None, f"запуск wsl.exe не удался: {e}"


def unregister_distro(name):
    """Удалить дистрибутив (виртуальный диск) — снос в WSL.

    Выполняется ИЗНУТРИ удаляемого дистрибутива: wsl.exe — это
    Windows-процесс, команду исполняет служба WSL на стороне
    Windows, поэтому даже если наш процесс убивается посреди
    вызова (rootfs исчезает под ногами), удаление завершается.
    """
    # НЕОБРАТИМО: сносится ext4.vhdx со всем содержимым дистрибутива;
    # ответа изнутри жертвы может не быть — снос доделает WSL
    rc, out = run_wsl(["--unregister", name], timeout=120)
    return rc, out


def terminate_distro(name):
    """Остановить дистрибутив (обратимо; для restriction())."""
    rc, out = run_wsl(["--terminate", name], timeout=60)
    return rc, out


def schtasks(*args, timeout=60):
    """schtasks.exe через interop — задачи планировщика Windows.
    Возвращает (код, текст) или (None, причина)."""
    try:
        r = subprocess.run(["schtasks.exe"] + list(args),
                           capture_output=True, timeout=timeout)
        return r.returncode, _decode(r.stdout) + _decode(r.stderr)
    except (OSError, subprocess.SubprocessError) as e:
        return None, f"schtasks.exe недоступен: {e}"
