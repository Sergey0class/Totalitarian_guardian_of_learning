#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Боевой тест самоустановщика install.sh — без root, на мак-системе.

Строится мак-корень (структура каталогов Linux Mint), системные
команды (apt-get, systemctl, chown, timedatectl…) подменяются макетами,
которые пишут журнал вызовов. Прогоны: установка с нуля, повторная
(идемпотентность), инцидент 404 ключа Яндекса (v1.7.1), WSL keep-alive
(v1.8.0-r3), провалы apt (v1.8.0-r4: лок списков с повтором через 30 с,
глухой сбой репозиториев — продолжение/именованный финал) и инцидент
Debian (v1.8.0-r5: дубль репозитория Яндекса с разными ключами ломает
apt целиком — саната лечит; одиночная старая строка мигрирует).

v1.8.0-r6: проверен триггер keep-alive — явно на текущего пользователя
Windows (New-ScheduledTaskTrigger -AtLogOn -User), чтобы задача
создавалась без прав администратора; телеметрия боевой работы
(тестируется отдельно — tests/test_telemetry.py).

Запуск:  python3 tests/test_install.py — автономный офлайн-суит без
root: install.sh гоняется на мак-системе, системные команды
подменены журналирующими макетами (итог — в последней строке).
"""
import os
import shutil
import subprocess
import sys
import time

SRC = os.path.abspath(os.path.join(
    os.path.dirname(os.path.abspath(__file__)), ".."))
MOCK = "/tmp/hranitel-install"
LOGS = []

PASSED, FAILED = [], []


def check(name, cond, extra=""):
    if cond:
        PASSED.append(name)
        print(f"  ОК    {name}")
    else:
        FAILED.append(name)
        print(f"  ПАДА  {name}  {extra}")


def w(path, content, mode=0o755):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(content)
    os.chmod(path, mode)


def build_mock():
    shutil.rmtree(MOCK, ignore_errors=True)
    # структура целевой системы
    w(f"{MOCK}/etc/os-release",
      'PRETTY_NAME="Linux Mint 22.3 Xfce"\nID=linuxmint\nID_LIKE="ubuntu"\n')
    # v1.8.0-r3: wsl.conf с уже включённым systemd — для сценария WSL [5]
    w(f"{MOCK}/etc/wsl.conf", "[boot]\nsystemd=true\n")
    for d in ("home/student", "usr/share/keyrings", "usr/local/bin",
              "etc/apt/sources.list.d", "etc/systemd/system",
              "etc/audit/rules.d", "etc/profile.d", "var/lib",
              "var/log", "run", "opt", "usr/bin"):
        os.makedirs(f"{MOCK}/{d}", exist_ok=True)
    # «системный» python3: ПРОБРОС в настоящий интерпретатор — как на
    # живой системе (v1.8.2: установщик зовёт python3 для сборки CRX;
    # заглушка-пустышка ломала её, а путь для проверки юнитов и так есть)
    w(f"{MOCK}/usr/bin/python3",
      f"#!/bin/bash\nexec {sys.executable} \"$@\"\n")

    bin_dir = f"{MOCK}/mockbin"
    os.makedirs(bin_dir, exist_ok=True)

    def mock(name, body):
        w(f"{bin_dir}/{name}",
          f'#!/bin/bash\necho "{name} $*" >> {MOCK}/вызовы.log\n{body}\n')

    # apt-get: «ставит» пакеты; yandex-browser реально появляется в PATH.
    # v1.8.0-r5: имитация реального поведения apt (проверено на настоящем
    # apt в песочнице): ДВА источника одного репозитория с РАЗНЫМИ
    # signed-by = жёсткий отказ «Conflicting values set for option
    # Signed-By … The list of sources could not be read» (ломает ВСЁ,
    # включая базовые пакеты); с одинаковыми — лишь предупреждение
    # (уникальных строк в этом счётчике одна — проход)
    mock("apt-get", """if [[ "$*" == *update* || "$*" == install* ]]; then
  n=$(grep -rh 'repo.yandex.ru/yandex-browser' \
      /tmp/hranitel-install/etc/apt/sources.list \
      /tmp/hranitel-install/etc/apt/sources.list.d/ 2>/dev/null \
      | sort -u | wc -l)
  if [[ $n -gt 1 ]]; then
    echo "E: Conflicting values set for option Signed-By regarding source https://repo.yandex.ru/yandex-browser/deb/ stable" >&2
    echo "E: The list of sources could not be read." >&2
    exit 100
  fi
fi
if [[ -f /tmp/hranitel-apt-dead ]]; then
  echo "E: The repository 'deb.debian.org' does not have a Release file." >&2
  exit 100
fi
if [[ -f /tmp/hranitel-apt-lock && "$*" == *update* ]]; then
  n=$(cat /tmp/hranitel-apt-lock); echo $((n+1)) > /tmp/hranitel-apt-lock
  if [[ $n -eq 0 ]]; then
    echo "E: Could not get lock /var/lib/apt/lists/lock" >&2
    exit 100
  fi
fi
if [[ "$*" == *yandex-browser-corporate* ]]; then
  mkdir -p /tmp/hranitel-install/opt/yandex/browser
  printf '#!/bin/bash\\necho yandex\\n' > /tmp/hranitel-install/opt/yandex/browser/yandex-browser
  chmod +x /tmp/hranitel-install/opt/yandex/browser/yandex-browser
  ln -sf /tmp/hranitel-install/opt/yandex/browser/yandex-browser \
    /tmp/hranitel-install/usr/bin/yandex-browser-corporate
fi
exit 0""")
    # v1.8.0-r4: sleep в повторе apt-get update — мгновенный (иначе
    # сценарий [6а] ждал бы полминуты)
    mock("sleep", "exit 0")
    mock("systemctl", "exit 0")
    mock("groupadd", "exit 0")
    mock("usermod", "exit 0")
    mock("chown", "exit 0")
    mock("timedatectl", "exit 0")
    mock("augenrules", "exit 0")
    mock("sudo", "exit 0")
    # curl: раздаёт нужные ответы по адресам
    mock("curl", """case "$*" in
  *example.com*) exit 0 ;;
  *api.github.com*) echo '{"assets":[{"browser_download_url":"https://github.com/ActivityWatch/activitywatch/releases/download/v0.13/activitywatch-v0.13-linux-x86_64.zip"}]}'; exit 0 ;;
  *aw.zip*) echo FAKEZIP > /tmp/aw.zip; exit 0 ;;
  *YANDEX-BROWSER-KEY.GPG*|*KEY.gpg*|*YANDEX-KEY.PUB*)
    # /tmp/hranitel-keys-dead — имитация инцидента 2026-11-30:
    # все адреса ключей Яндекса отвечают 404 (curl exit 22)
    [[ -f /tmp/hranitel-keys-dead ]] && exit 22
cat > "${@: -1}" <<GPG
FAKEGPGKEY
GPG
exit 0 ;;
  *) exit 0 ;;
esac""")
    # unzip: распаковывает «зип» в ожидаемую структуру
    mock("unzip", """mkdir -p /tmp/aw-unpack/activitywatch
touch /tmp/aw-unpack/activitywatch/aw-qt
chmod +x /tmp/aw-unpack/activitywatch/aw-qt
exit 0""")
    # v1.8.0-r3: WSL-инструменты для сценария [5] (keep-alive)
    # powershell.exe: декодирует -EncodedCommand (base64 UTF-16LE)
    # в читаемый скрипт (для проверки содержимого задачи) и отвечает
    # маркером успеха; schtasks.exe — всегда успех (/Create и /Query);
    # wslpath — возвращает UNC-путь вида \\wsl.localhost\TestDistro\,
    # чтобы проверить запасное определение имени дистрибутива
    # (sudo вычищает WSL_DISTRO_NAME)
    mock("powershell.exe", """if [[ "$*" == *-EncodedCommand* ]]; then
  printf '%s' "${@: -1}" | base64 -d \
    | iconv -f UTF-16LE -t UTF-8 >> /tmp/hranitel-ka-ps.log
  printf 'HRANITEL_KA_OK\\r\\n'
fi
exit 0""")
    mock("schtasks.exe", "exit 0")
    mock("wslpath", """if [[ "$1" == "-w" && "$2" == "/" ]]; then
  printf '%s\\n' '\\\\wsl.localhost\\TestDistro\\'
  exit 0
fi
exit 1""")
    return bin_dir


def run_install(bin_dir, env_updates=None):
    env = dict(os.environ)
    env.pop("WSL_DISTRO_NAME", None)   # v1.8.0-r3: имя дистрибутива — только явное обновы
    env["HRANITEL_INSTALL_ROOT"] = MOCK
    env["PATH"] = (f"{bin_dir}:{MOCK}/usr/bin:"
                   f"{MOCK}/usr/local/bin:" + env["PATH"])
    if env_updates:
        env.update(env_updates)
    env.pop("SUDO_USER", None)
    r = subprocess.run(["bash", f"{SRC}/install.sh"], env=env,
                       capture_output=True, text=True, timeout=300)
    return r


def calls():
    try:
        with open(f"{MOCK}/вызовы.log", encoding="utf-8") as f:
            return f.read()
    except OSError:
        return ""


def main():
    print("=" * 72)
    print("БОЕВОЙ ТЕСТ САМОУСТАНОВЩИКА (мак-система, без root)")
    print("=" * 72)
    bin_dir = build_mock()

    print("\n[1] Установка с нуля")
    r = run_install(bin_dir)
    check("установщик завершился успешно", r.returncode == 0,
          r.stdout[-400:] + r.stderr[-400:])
    out = r.stdout + r.stderr

    check("код системы в /opt/hranitel",
          os.path.isfile(f"{MOCK}/opt/hranitel/core/judge.py")
          and os.path.isfile(f"{MOCK}/opt/hranitel/core/pulse-core.py")
          and os.path.isfile(f"{MOCK}/opt/hranitel/extension/background.js"))
    check("документация и тесты скопированы",
          os.path.isfile(f"{MOCK}/opt/hranitel/docs/ИНСТРУКЦИЯ.md")
          and os.path.isfile(f"{MOCK}/opt/hranitel/tests/test_scenario.py"))
    # v1.8.2: расширение без режима разработчика — CRX3 собирается и в
    # макете (ROOT=): файлы пакета + ключ с правами 600
    check("v1.8.2: CRX3 и манифест обновлений собраны",
          os.path.isfile(f"{MOCK}/opt/hranitel/crx/hranitel.crx")
          and os.path.isfile(f"{MOCK}/opt/hranitel/crx/updates.xml")
          and open(f"{MOCK}/opt/hranitel/crx/hranitel.crx", "rb").read(4)
          == b"Cr24")
    check("v1.8.2: ключ CRX лежит с правами 600",
          oct(os.stat(f"{MOCK}/opt/hranitel/crx3.pem").st_mode & 0o777)
          == "0o600")
    with open(f"{MOCK}/opt/hranitel/crx/updates.xml", encoding="utf-8") as f:
        upd = f.read()
    check("v1.8.2: манифест указывает на наш сервер обновлений",
          'codebase="http://127.0.0.1:8788/crx/hranitel.crx"' in upd)
    check("v1.8.2: сводка называет расширение без dev-режима",
          "расширение без dev-режима" in out)
    check("исполняемые битвы стоят",
          os.access(f"{MOCK}/opt/hranitel/bin/pulse", os.X_OK)
          and os.access(f"{MOCK}/opt/hranitel/bin/hranitel", os.X_OK))
    check("ссылки в /usr/local/bin",
          os.path.islink(f"{MOCK}/usr/local/bin/pulse")
          and os.readlink(f"{MOCK}/usr/local/bin/pulse")
          == "/opt/hranitel/bin/pulse")
    check("конфиг создан с пользователем student",
          os.path.isfile(f"{MOCK}/etc/hranitel/hranitel.conf")
          and "user = student" in open(
              f"{MOCK}/etc/hranitel/hranitel.conf").read())
    units = ["hranitel-pulse.service", "hranitel-evening.service",
             "hranitel-evening.timer", "hranitel-year.service",
             "hranitel-year.timer"]
    check("5 системных юнитов установлены (бан-таймера больше нет)",
          all(os.path.isfile(f"{MOCK}/etc/systemd/system/{u}")
              for u in units)
          and not os.path.exists(
              f"{MOCK}/etc/systemd/system/hranitel-unban.timer"))
    check("2 пользовательских юнита установлены",
          os.path.isfile(
              f"{MOCK}/home/student/.config/systemd/user/hranitel-agent.service")
          and os.path.isfile(
              f"{MOCK}/home/student/.config/systemd/user/hranitel-pages.service"))
    check("правила auditd на перевод часов (5 шт.)",
          len(open(f"{MOCK}/etc/audit/rules.d/hranitel-time.rules")
              .read().strip().splitlines()) == 5)
    check("история bash с временем (profile.d)",
          "HISTTIMEFORMAT" in open(
              f"{MOCK}/etc/profile.d/hranitel-history.sh").read())
    check("приветствие терминала (motd)",
          "pulse mon" in open(
              f"{MOCK}/etc/profile.d/hranitel-motd.sh").read())
    check("автозапуск ActivityWatch",
          os.path.isfile(
              f"{MOCK}/home/student/.config/autostart/activitywatch.desktop"))
    yb_list = open(
        f"{MOCK}/etc/apt/sources.list.d/yandex-browser.list").read()
    check("репозиторий Яндекс Браузера прописан",
          "repo.yandex.ru" in yb_list
          and "signed-by=/usr/share/keyrings/yandex-browser.gpg" in yb_list)
    check("ключ записан под именем пакета (v1.8.0-r5)",
          os.path.getsize(
              f"{MOCK}/usr/share/keyrings/yandex-browser.gpg") > 0
          and not os.path.exists(f"{MOCK}/usr/share/keyrings/yandex.gpg"))
    check("ключ качается с нового адреса (инцидент 2026-11-30)",
          "YANDEX-BROWSER-KEY.GPG" in calls())
    check("ActivityWatch «распакован» в /opt/activitywatch",
          os.path.isfile(f"{MOCK}/opt/activitywatch/aw-qt"))
    check("папки ученика созданы (проекты, журнал)",
          os.path.isdir(f"{MOCK}/home/student/проекты")
          and os.path.isdir(f"{MOCK}/home/student/журнал"))

    c = calls()
    # v1.8.0-r3: hranitel-юниты — по-прежнему ровно 3 (без разбана);
    # отдельный enable --now auditd (подъём службы для загрузки правил)
    # появился в r3 и не должен попадать в этот счётчик
    check("службы включены (4 вызова enable --now hranitel-*)",
          c.count("systemctl enable --now hranitel-") == 4, c)
    check("auditd поднимается для загрузки правил (v1.8.0-r3)",
          c.count("systemctl enable --now auditd") >= 1, c)
    # v1.2.2: install.sh запускает их через runuser+XDG_RUNTIME_DIR (или
    # мок-вызовы в эмуляции) — проверяем сам факт включения обеих служб
    check("пользовательские службы включены",
          "systemctl --user daemon-reload" in c
          and "systemctl --user enable" in c
          and "hranitel-agent" in c and "hranitel-pages" in c, c[-200:])
    check("часы переведены в localtime",
          "timedatectl set-local-rtc 1" in c)
    check("группа hranitel создана, студент добавлен",
          "groupadd -f hranitel" in c and
          "usermod -aG hranitel student" in c)
    check("пакеты ставились (yad, xprintidle, auditd)",
          all(p in c for p in ("yad", "xprintidle", "auditd", "chrony")))
    check("Яндекс Браузер для организаций «установлен» из репозитория",
          "apt-get install -y -qq yandex-browser-corporate" in c
          and "Яндекс Браузер для организаций установлен" in out)
    check("симлинк yandex-browser на обёртку corporate-пакета",
          os.path.islink(f"{MOCK}/usr/local/bin/yandex-browser"),
          f"{MOCK}/usr/local/bin/yandex-browser")
    _pol = f"{MOCK}/etc/opt/yandex/browser/policies/managed/hranitel.json"
    _pol_txt = open(_pol, encoding="utf-8").read() if os.path.isfile(_pol) else ""
    check("политика расширения: одна запись ID;URL манифеста",
          "ExtensionInstallForcelist" in _pol_txt
          and _pol_txt.count(";http://127.0.0.1:8788/crx/updates.xml") == 1
          and "}" in _pol_txt, _pol_txt[:200])
    check("маркер первого запуска (First Run) в профиле ученика",
          os.path.isfile(
              f"{MOCK}/home/student/.config/yandex-browser/First Run"))

    # v1.8.0-r3: полный лог установки + итоговый вердикт по шагам
    log_path = f"{MOCK}/var/log/hranitel-install.log"
    log_text = ""
    if os.path.isfile(log_path):
        with open(log_path, encoding="utf-8") as f:
            log_text = f.read()
    check("лог установки пишется в var/log/hranitel-install.log",
          len(log_text) > 200, f"размер {len(log_text)}")
    check("в логе есть весь ход (пакеты, AW, службы, итог)",
          "— Пакеты системы" in log_text
          and "— ActivityWatch" in log_text
          and "— Системные службы" in log_text
          and "ИТОГ УСТАНОВКИ — вердикт по шагам" in log_text
          and "keep-alive" in log_text
          and "auditd" in log_text, log_text[:200])
    check("вердикт со статусами шагов — и на экране",
          "ИТОГ УСТАНОВКИ" in out
          and "OK — все пакеты" in out
          and "Полный лог установки:" in out)

    # пути из юнитов должны существовать в целевой системе
    import re
    broken = []
    for u in units + ["hranitel-agent.service", "hranitel-pages.service"]:
        p = (f"{MOCK}/etc/systemd/system/{u}" if u in units else
             f"{MOCK}/home/student/.config/systemd/user/{u}")
        for m in re.finditer(r"ExecStart=(\S+)(.*)",
                             open(p).read()):
            exe, args = m.group(1), m.group(2).split()
            if not os.path.exists(f"{MOCK}{exe}"):
                broken.append(f"{u}: {exe}")
                continue
            if args and args[0].startswith("/"):
                if not os.path.exists(f"{MOCK}{args[0]}"):
                    broken.append(f"{u}: {args[0]}")
    check("все пути ExecStart в юнитах существуют",
          not broken, "; ".join(broken))

    print("\n[2] Повторная установка (идемпотентность)")
    r2 = run_install(bin_dir)
    check("повторная установка проходит без ошибок", r2.returncode == 0,
          r2.stderr[-300:])
    check("каталоги не вложились друг в друга (core/core нет)",
          not os.path.isdir(f"{MOCK}/opt/hranitel/core/core"))
    # v1.8.0-r3: dl() использует curl -fsL и для ключа Яндекса (30 с),
    # и для архива AW (300 с) — «повторной» считаем именно загрузку AW:
    # у неё таймаут 300 с; ключ при уже стоящем браузере не качается тоже
    check("ActivityWatch не качается повторно",
          calls().count("curl -fsL --max-time 300") == 1)
    check("код обновлён, а не задублирован",
          os.path.isfile(f"{MOCK}/opt/hranitel/core/judge.py")
          and not os.path.exists(f"{MOCK}/opt/hranitel/core/judge.py/core"))

    print("\n[3] Инцидент 404: ключи Яндекса недоступны (v1.7.1)")
    # 2026-11-30: Яндекс перенёс ключ репозитория, старые адреса — 404.
    # До v1.7.1 установщик ПАДАЛ здесь под set -e; теперь обязан
    # пережить сбой и поставить всё остальное. Файл-флаг заставляет
    # мок curl отвечать кодом 22 на все адреса ключей.
    open("/tmp/hranitel-keys-dead", "w").close()
    try:
        bin_dir = build_mock()
        r = run_install(bin_dir)
        out404 = r.stdout + r.stderr
        check("установщик выжил при 404 ключей (код 0)",
              r.returncode == 0, out404[-300:])
        check("понятное сообщение о недоступном ключе",
              "Ключ репозитория Яндекса недоступен" in out404)
        check("репозиторий НЕ прописывается без ключа",
              not os.path.exists(
                  f"{MOCK}/etc/apt/sources.list.d/yandex-browser.list"))
        check("всё остальное ставится и без браузера",
              os.path.isfile(f"{MOCK}/opt/hranitel/core/judge.py")
              and os.path.isfile(
                  f"{MOCK}/etc/systemd/system/hranitel-pulse.service"))
    finally:
        os.remove("/tmp/hranitel-keys-dead")

    print("\n[5] WSL: keep-alive через PowerShell (v1.8.0-r3)")
    # sudo вычищает WSL_DISTRO_NAME; имя добывается из wslpath, задача
    # регистрируется Register-ScheduledTask через -EncodedCommand
    # (base64 UTF-16LE — никаких вложенных кавычек в /TR) и
    # подтверждается независимым /Query планировщика
    try:
        os.remove("/tmp/hranitel-ka-ps.log")
    except OSError:
        pass
    r5 = run_install(bin_dir, {"HRANITEL_FORCE_WSL": "1",
                               "WSL_DISTRO_NAME": "Debian"})
    out5 = r5.stdout + r5.stderr
    check("WSL-установка проходит до конца (код 0)",
          r5.returncode == 0, out5[-300:])
    check("keep-alive: задача создана и подтверждена",
          "задача планировщика Windows «HRANITEL KeepAlive» создана" in out5
          and "OK — задача создана и видна планировщику" in out5,
          out5[-400:])
    c5 = calls()
    check("keep-alive: регистрация через -EncodedCommand",
          "-EncodedCommand" in c5, c5[-200:])
    check("keep-alive: подтверждение независимым /Query",
          "schtasks.exe /Query" in c5, c5[-200:])
    check("keep-alive: основной путь — PowerShell (schtasks /Create не звался)",
          "schtasks.exe /Create" not in c5, c5[-200:])
    ps_text = ""
    try:
        with open("/tmp/hranitel-ka-ps.log", encoding="utf-8") as f:
            ps_text = f.read()
    except OSError:
        ps_text = ""
    check("скрипт задачи: Register-ScheduledTask для wsl.exe -d Debian",
          "Register-ScheduledTask" in ps_text
          and "wsl.exe -d Debian --exec /bin/sleep infinity" in ps_text
          and "HRANITEL KeepAlive" in ps_text, ps_text[:200])
    check("у задачи нет 72-часового лимита (sleep infinity не убьют)",
          "ExecutionTimeLimit ([TimeSpan]::Zero)" in ps_text, ps_text[:200])
    check("keep-alive: триггер на текущего пользователя Windows (r6)",
          "New-ScheduledTaskTrigger -AtLogOn -User" in ps_text
          and "USERDOMAIN" in ps_text, ps_text[:200])

    # sudo вычистил WSL_DISTRO_NAME: имя достаётся из UNC-пути wslpath
    r5b = run_install(bin_dir, {"HRANITEL_FORCE_WSL": "1"})
    out5b = r5b.stdout + r5b.stderr
    check("без WSL_DISTRO_NAME: имя из wslpath — задача создана",
          r5b.returncode == 0
          and "OK — задача создана и видна планировщику" in out5b,
          r5b.stdout[-300:])
    try:
        with open("/tmp/hranitel-ka-ps.log", encoding="utf-8") as f:
            ps_text_b = f.read()
    except OSError:
        ps_text_b = ""
    check("имя TestDistro добывается из UNC wslpath",
          "wsl.exe -d TestDistro --exec /bin/sleep infinity" in ps_text_b,
          ps_text_b[-200:])

    print("\n[6] Провалы apt: лок с повтором; глухой сбой; нехватка программ (v1.8.0-r4)")

    def rm_state(*paths):
        for p in paths:
            try:
                os.remove(p)
            except OSError:
                pass

    def read_log():
        try:
            with open(f"{MOCK}/var/log/hranitel-install.log",
                      encoding="utf-8") as f:
                return f.read()
        except OSError:
            return ""

    def make_stripped_path(with_tools):
        """Каталог для подмены PATH: копия /usr/bin БЕЗ python3/pip3/sqlite3/
        git/unzip; with_tools=True добавляет их заглушки (сценарий «всё уже
        стоит» — сбой apt не должен ронять рабочую систему)."""
        stripped = "/tmp/hranitel-path-stripped"
        tools = "/tmp/hranitel-path-tools"
        shutil.rmtree(stripped, ignore_errors=True)
        shutil.rmtree(tools, ignore_errors=True)
        os.makedirs(stripped, exist_ok=True)
        os.makedirs(tools, exist_ok=True)
        names = {"python3", "pip3", "sqlite3", "git", "unzip"}
        for base in ("/usr/bin", "/bin"):
            if os.path.isdir(base):
                for name in os.listdir(base):
                    if name in names:
                        continue
                    try:
                        os.symlink(os.path.join(base, name),
                                   os.path.join(stripped, name))
                    except OSError:
                        pass
        if with_tools:
            for name in sorted(names - {"unzip"}):   # unzip — мок в bin_dir
                w(f"{tools}/{name}", "#!/bin/bash\nexit 0\n")
        return stripped, tools

    # (а) фоновый apt-daily держит лок списков: первый apt-get update падает,
    # повтор через 30 с (мок sleep — мгновенный) проходит; установка жива
    w("/tmp/hranitel-apt-lock", "0")
    try:
        r6a = run_install(bin_dir)
        out6a = r6a.stdout + r6a.stderr
        check("лок apt переживается повтором: код 0", r6a.returncode == 0,
              out6a[-300:])
        check("в выводе — попытка повтора и успех со второй попытки",
              "жду 30 с и пробую ещё раз" in out6a
              and "со второй попытки списки пакетов обновились" in out6a,
              out6a[:400])
    finally:
        rm_state("/tmp/hranitel-apt-lock")

    # (б) репозитории лежат НАВСЕГДА, но все программы уже стоят
    # (PATH с заглушками): сбой apt НЕ роняет установку, ошибка — на экран
    stripped, tools = make_stripped_path(with_tools=True)
    w("/tmp/hranitel-apt-dead", "")
    try:
        r6b = run_install(bin_dir, {"PATH":
            f"{bin_dir}:{MOCK}/usr/bin:{MOCK}/usr/local/bin:{tools}:{stripped}"})
        out6b = r6b.stdout + r6b.stderr
        check("глухой сбой apt при стоящих программах: код 0",
              r6b.returncode == 0, out6b[-300:])
        check("в выводе — ошибка apt и честное «уже стоят»",
              "does not have a Release file" in out6b
              and "все нужные программы уже стоят" in out6b, out6b[:400])
        check("ошибка apt попадает в лог установки",
              "does not have a Release file" in read_log())
    finally:
        rm_state("/tmp/hranitel-apt-dead")

    # (в) те же мёртвые репозитории, программ НЕТ (PATH без заглушек;
    # python3 «стоит» в мак-системе — как в Debian из коробки):
    # громкий именованный финал, хвост ошибки apt — на экране и в логе
    w("/tmp/hranitel-apt-dead", "")
    try:
        r6c = run_install(bin_dir, {"PATH":
            f"{bin_dir}:{MOCK}/usr/bin:{MOCK}/usr/local/bin:{stripped}"})
        out6c = r6c.stdout + r6c.stderr
        time.sleep(0.7)          # ждём, пока tee дольёт хвост в лог
        check("мёртвый apt без программ: громкий финал (код 1)",
              r6c.returncode == 1, out6c[-300:])
        check("финал называет КОНКРЕТНЫЕ программы",
              "не хватает: pip3 sqlite3 git" in out6c, out6c[-400:])
        check("хвост вывода apt — на экране",
              "does not have a Release file" in out6c)
        check("хвост вывода apt — в логе установки",
              "does not have a Release file" in read_log()
              and "не хватает: pip3 sqlite3 git" in read_log())
        check("в финале — путь к логу для отправки",
              "Полный лог:" in out6c
              and "/var/log/hranitel-install.log" in out6c)
    finally:
        rm_state("/tmp/hranitel-apt-dead", "/tmp/hranitel-path-stripped",
                 "/tmp/hranitel-path-tools")

    print("\n[7] Инцидент Debian: дубль репозитория Яндекса (v1.8.0-r5)")
    # Состояние машины владельца: первая установка прошла, пакет
    # yandex-browser-stable завёл СВОЙ источник (yandex-browser.gpg),
    # наша старая строка (yandex.gpg, сборки r2-r4) осталась после сноса
    # (снос её не убирал) — apt падает ЦЕЛИКОМ на «Conflicting values
    # set for option Signed-By», повторная установка умирает на базовых
    # пакетах, хотя интернет есть
    SLD = f"{MOCK}/etc/apt/sources.list.d"
    KR = f"{MOCK}/usr/share/keyrings"
    OUR_LINE = ("deb [signed-by=/usr/share/keyrings/yandex.gpg] "
               "https://repo.yandex.ru/yandex-browser/deb stable main\n")
    PKG_LINE = ("deb [signed-by=/usr/share/keyrings/yandex-browser.gpg] "
                "https://repo.yandex.ru/yandex-browser/deb stable main\n")

    # (а) полный инцидент: два источника с разными ключами — саната
    # должна убрать НАШУ строку ДО первого apt-вызова, чужую не тронуть
    os.makedirs(SLD, exist_ok=True)
    os.makedirs(KR, exist_ok=True)
    w(f"{SLD}/yandex-browser.list", OUR_LINE)          # наша, старая
    w(f"{SLD}/yandex-browser-stable.list", PKG_LINE)   # пакета браузера
    w(f"{KR}/yandex.gpg", "OLDKEY")
    w(f"{KR}/yandex-browser.gpg", "PKGKEY")
    w(f"{MOCK}/usr/bin/yandex-browser", "#!/bin/bash\necho yandex\n")
    r7 = run_install(bin_dir)
    out7 = r7.stdout + r7.stderr
    check("дубль репозитория: саната лечит — установка проходит (код 0)",
          r7.returncode == 0, out7[-300:])
    check("наша старая строка удалена, строка пакета не тронута",
          not os.path.exists(f"{SLD}/yandex-browser.list")
          and open(f"{SLD}/yandex-browser-stable.list").read() == PKG_LINE)
    check("старый ключ убран, ключ пакета остался",
          not os.path.exists(f"{KR}/yandex.gpg")
          and os.path.exists(f"{KR}/yandex-browser.gpg"))
    check("саната отражена в выводе и в логе",
          "саната apt" in out7 and "саната apt" in read_log())
    check("apt после санаты работает (пакеты стали, а не «НЕ поставились»)",
          "OK — все пакеты" in out7)
    check("вердикт: браузер OK (corporate установлен)",
          "OK — corporate-браузер установлен" in out7)

    # (б) одиночная наша старая строка (r2-r4, без чужой): миграция на
    # имя пакета — ключ копируется, строка переписывается, старого нет
    os.remove(f"{SLD}/yandex-browser-stable.list")
    w(f"{SLD}/yandex-browser.list", OUR_LINE)
    w(f"{KR}/yandex.gpg", "OLDKEY")
    os.remove(f"{KR}/yandex-browser.gpg")     # миграция создаст копией
    r7b = run_install(bin_dir)
    out7b = r7b.stdout + r7b.stderr
    check("миграция одиночной строки: установка проходит (код 0)",
          r7b.returncode == 0, out7b[-300:])
    check("строка переписана на ключ имени пакета",
          "signed-by=/usr/share/keyrings/yandex-browser.gpg"
          in open(f"{SLD}/yandex-browser.list").read())
    check("ключ переименован копированием, старого файла нет",
          not os.path.exists(f"{KR}/yandex.gpg")
          and open(f"{KR}/yandex-browser.gpg").read() == "OLDKEY")
    check("миграция отражена в выводе",
          "миграция r5" in out7b)

    print("\n[4] Статические проверки")
    r = subprocess.run(["bash", "-n", f"{SRC}/install.sh"],
                       capture_output=True)
    check("install.sh: синтаксис bash", r.returncode == 0)
    r = subprocess.run(["bash", "-n", f"{SRC}/uninstall.sh"],
                       capture_output=True)
    check("uninstall.sh: синтаксис bash", r.returncode == 0)
    # v1.8.0-r5: статика инцидента Debian
    with open(f"{SRC}/install.sh", encoding="utf-8") as f:
        ins = f.read()
    with open(f"{SRC}/uninstall.sh", encoding="utf-8") as f:
        unn = f.read()
    check("install: подсказка при конфликте ключей репозитория",
          "Conflicting values set for option Signed-By" in ins)
    check("uninstall: убирает наш apt-источник Яндекса (r5)",
          "yandex-browser.list" in unn and "dpkg -S" in unn)

    print("\n" + "=" * 72)
    print(f"Пройдено: {len(PASSED)}   Падений: {len(FAILED)}")
    if FAILED:
        print("ПАДЕНИЯ:", "; ".join(FAILED))
        return 1
    print("УСТАНОВЩИК ПРОШЁЛ БОЕВОЙ ТЕСТ")
    return 0


if __name__ == "__main__":
    sys.exit(main())
