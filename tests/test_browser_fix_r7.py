#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Тест починки запуска браузера (v1.8.0-r7 — инцидент «path 1001»).

Инцидент (реальный, 2026-12-02): кнопка «Открыть браузер» не работала
НИГДЕ — ни в Web UI, ни ярлыком Пуска Windows, ни вручную в терминале:

  [FATAL:path_service.cc:264] Failed to get the path for 1001
  Trace/breakpoint trap

1001 = chrome::DIR_USER_DATA: браузер не может СОЗДАТЬ каталог профиля
~/.config/yandex-browser, если сам ~/.config ученика принадлежит root
— а его создал от root установщик (mkdir в шаге пользовательских
служб, chown касался только подкаталога systemd).

Проверяем:
  A. install.sh (статика r7): саната владения ВСЕЙ ~/.config,
     предпроверка записи от имени ученика, итог r7, chmod fix-browser;
  B. launch_browser(): самолечение владения (root-own ~/.config →
     chown ученика); HOME передаётся явно из passwd; вывод браузера
     пишется в лог-файл, а НЕ в DEVNULL; ранний крах ловит сторож —
     событие телеметрии browser_launch_failed с хвостом ошибки
     и уведомление в Web UI;
  C. bin/fix-browser (скорая починка): чинит владение, доказывает
     записью, синтаксис bash -n чист.

Запуск:  python3 tests/test_browser_fix_r7.py — автономный офлайн-суит
(итог — в последней строке вывода).
"""
import os
import shutil
import subprocess
import sys
import tempfile
import time
from collections import namedtuple

HERE = os.path.dirname(os.path.abspath(__file__))
PROJ = os.path.abspath(os.path.join(HERE, ".."))
CORE = os.path.join(PROJ, "core")

TMP = tempfile.mkdtemp(prefix="hranitel-r7-")
os.environ["HRANITEL_STATE_DIR"] = os.path.join(TMP, "state")
os.environ["HRANITEL_JOURNAL_DIR"] = os.path.join(TMP, "journal")
os.environ["HRANITEL_CONF"] = os.path.join(TMP, "hranitel.conf")
os.environ["HRANITEL_PAGES_DB"] = os.path.join(TMP, "pages.db")
os.environ["HRANITEL_SOCKET"] = os.path.join(TMP, "pulse.sock")
os.environ["HRANITEL_LOG_DIR"] = os.path.join(TMP, "logs")
os.environ["HRANITEL_AGENT_LOG_DIR"] = os.path.join(TMP, "logs")
os.environ["HRANITEL_TELEMETRY_DIR"] = os.path.join(TMP, "telemetry")
os.environ["HRANITEL_UI_PREFS"] = os.path.join(TMP, "state",
                                               "shared", "ui_prefs.json")
os.environ["HRANITEL_NOTIFICATIONS_LOG"] = os.path.join(
    TMP, "state", "shared", "notifications.jsonl")
os.environ.pop("HRANITEL_EMULATION", None)   # важно: НЕ эмуляция

sys.path.insert(0, CORE)
import ui_server as us   # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, extra=""):
    if cond:
        PASSED.append(name)
        print(f"  ОК    {name}")
    else:
        FAILED.append(name)
        print(f"  ПАДА  {name}  {extra}")


def read(path):
    try:
        with open(path, encoding="utf-8") as f:
            return f.read()
    except OSError:
        return ""


def jsonl(path):
    out = []
    for l in read(path).splitlines():
        if l.strip():
            try:
                out.append(__import__("json").loads(l))
            except ValueError:
                pass
    return out


def poll_jsonl(path, kind, tries=50):
    """Ждём событие от фонового сторожа (поток пишет асинхронно)."""
    for _ in range(tries):
        for ev in jsonl(path):
            if ev.get("kind") == kind:
                return ev
        time.sleep(0.1)
    return None


class _Proxy:
    """Прокси модуля: подменяет только перечисленные атрибуты."""

    def __init__(self, base, **overrides):
        object.__setattr__(self, "_b", base)
        object.__setattr__(self, "_o", overrides)

    def __getattr__(self, name):
        if name in self._o:
            return self._o[name]
        return getattr(self._b, name)


def main():
    print("=" * 72)
    print("ТЕСТ ПОЧИНКИ БРАУЗЕРА — v1.8.0-r7 (инцидент «path 1001»)")
    print("=" * 72)

    # ---------------------------------------- A. install.sh (статика)
    print("\n[A] install.sh — саната и предпроверка")
    inst = read(os.path.join(PROJ, "install.sh"))
    check("chown всей ~/.config в шаге пользовательских служб",
          'chown -R "$TARGET_USER:$TARGET_USER" '
          '"$TARGET_HOME/.config"' in inst)
    check("предпроверка: запись в ~/.config от имени ученика",
          'sh -c \'d="$HOME/.config"' in inst
          and ".hranitel-probe" in inst)
    check("предпроверка владения в шаге браузера (chown -R .config)",
          inst.count('"$TARGET_HOME/.config"') >= 3)
    check("инцидент «path 1001» объяснён в заголовке",
          "Failed to get the path for 1001" in inst
          and "DIR_USER_DATA" in inst)
    check("итог установки называет v1.8.2",
          "v1.8.2" in inst)
    check("fix-browser делают исполняемым при установке",
          "bin/fix-browser" in inst)

    # ---------------------------------------- C. bin/fix-browser
    print("\n[C] bin/fix-browser — скорая починка")
    fixbr_path = os.path.join(PROJ, "bin", "fix-browser")
    fixbr = read(fixbr_path)
    check("скрипт существует", os.path.isfile(fixbr_path))
    check("чинит владение ~/.config (chown -R)",
          'chown -R "$STUDENT:$STUDENT" "$HOME_DIR/.config"' in fixbr)
    check("доказывает записью от имени ученика",
          ".fix-browser-probe" in fixbr and "runuser" in fixbr)
    check("называет причину (1001)", "1001" in fixbr)
    for f in (os.path.join(PROJ, "install.sh"), fixbr_path):
        r = subprocess.run(["bash", "-n", f], capture_output=True, text=True)
        check(f"синтаксис bash -n: {os.path.basename(f)}", r.returncode == 0,
              r.stderr[-200:])

    # ---------------------------------------- B. launch_browser
    print("\n[B] launch_browser — самолечение, HOME, лог, сторож")
    home_stu = os.path.join(TMP, "home-student")
    cfg = os.path.join(home_stu, ".config")
    os.makedirs(cfg, exist_ok=True)
    log_fb = us._browser_log_path() or "/tmp/hranitel-browser.log"
    try:
        with open(log_fb, "w", encoding="utf-8"):
            pass
    except OSError:
        pass
    with open(log_fb, "a", encoding="utf-8") as f:
        f.write("FATAL:path_service.cc:264] Failed to get the path "
                "for 1001\n")

    pw = namedtuple("Pw", "pw_name pw_uid pw_gid pw_dir pw_shell")(
        "student", 4242, 4242, home_stu, "/bin/bash")
    chowns, launches = [], []

    class FakeProc:
        def __init__(self, cmd, **kw):
            self.cmd, self.kw = cmd, kw
            launches.append(self)

        def wait(self, timeout=None):
            return 1          # мгновенный крах, как в инциденте

    def fake_which(b):
        return "/usr/bin/yandex-browser" if b == "yandex-browser" else None

    def fake_chown(path, user=None, group=None):
        chowns.append((path, user, group))

    real_geteuid, real_stat = os.geteuid, os.stat

    def fake_stat(p, *a, **k):
        st = real_stat(p, *a, **k)
        if isinstance(p, str) and p == cfg:
            # ~/.config «принадлежит root» — суть инцидента
            return os.stat_result(
                (st.st_mode, st.st_ino, st.st_dev, st.st_nlink, 0, 0,
                 st.st_size, st.st_atime, st.st_mtime, st.st_ctime))
        return st

    saved = (us.shutil, us.pwd, us.subprocess, us.common)
    try:
        os.geteuid = lambda: 0
        os.stat = fake_stat
        us.shutil = _Proxy(shutil, which=fake_which, chown=fake_chown)
        us.pwd = _Proxy(__import__("pwd"),
                        getpwnam=lambda u: pw)
        us.subprocess = _Proxy(subprocess, Popen=FakeProc)
        us.common = _Proxy(us.common, load_conf=lambda: {"user": "student"})
        r = us.launch_browser()
    finally:
        us.shutil, us.pwd, us.subprocess, us.common = saved
        os.geteuid, os.stat = real_geteuid, real_stat

    check("запуск отвечает ok (браузер найден)",
          r.get("ok") is True and r.get("browser") == "yandex-browser",
          str(r))
    check("самолечение выполнилось и отмечено в ответе",
          bool(r.get("fixed")), str(r))
    check("самолечение вернуло ~/.config ученику",
          any(p == cfg for p, _, _ in chowns), str(chowns[:3]))
    check("HOME передаётся явно из passwd",
          f"HOME={home_stu}" in (launches[0].cmd if launches else []),
          str(launches[0].cmd if launches else []))
    check("вывод браузера — в лог-файл, НЕ в DEVNULL",
          bool(launches)
          and launches[0].kw.get("stdout") is not None
          and launches[0].kw.get("stdout") != subprocess.DEVNULL
          and launches[0].kw.get("stderr") == subprocess.STDOUT,
          str(launches[0].kw if launches else []))

    ev = poll_jsonl(os.path.join(TMP, "telemetry", "events.jsonl"),
                    "browser_launch_failed")
    check("сторож: событие телеметрии о крахе",
          ev is not None and ev.get("browser") == "yandex-browser"
          and ev.get("rc") == 1, str(ev))
    check("сторож: хвост ошибки с «1001» дошёл до телеметрии",
          ev is not None and "1001" in str(ev.get("error", "")), str(ev))

    notif = ""
    for _ in range(50):
        notif = read(os.environ["HRANITEL_NOTIFICATIONS_LOG"])
        if "Браузер не запустился" in notif:
            break
        time.sleep(0.05)
    check("уведомление «Браузер не запустился» в Web UI",
          "Браузер не запустился" in notif and "1001" in notif,
          notif[-200:])
    check("уведомление «Окружение починено» (самолечение)",
          "Окружение браузера починено" in notif, notif[-200:])

    # ---------------------------------------- D. v1.8.1-r8: rc=0 — не падение
    print("\n[D] v1.8.1-r8: быстрый выход с кодом 0 — НЕ «браузер упал»")
    try:
        with open(os.environ["HRANITEL_NOTIFICATIONS_LOG"], "w",
                  encoding="utf-8") as f:
            f.write("")
    except OSError:
        pass

    class FakeProcHandoff:
        def __init__(self, cmd, **kw):
            self.cmd, self.kw = cmd, kw

        def wait(self, timeout=None):
            return 0          # URL передан живому экземпляру — мгновенно, код 0

    saved = (us.shutil, us.pwd, us.subprocess, us.common)
    try:
        os.geteuid = lambda: 0
        us.shutil = _Proxy(shutil, which=fake_which, chown=fake_chown)
        us.pwd = _Proxy(__import__("pwd"), getpwnam=lambda u: pw)
        us.subprocess = _Proxy(subprocess, Popen=FakeProcHandoff)
        us.common = _Proxy(us.common, load_conf=lambda: {"user": "student"})
        r2 = us.launch_browser()
    finally:
        us.shutil, us.pwd, us.subprocess, us.common = saved
        os.geteuid = real_geteuid

    check("запуск-2 отвечает ok", r2.get("ok") is True, str(r2))
    ev2 = poll_jsonl(os.path.join(TMP, "telemetry", "events.jsonl"),
                     "browser_launch_handoff")
    check("телеметрия: событие browser_launch_handoff (rc=0)",
          ev2 is not None and ev2.get("rc") == 0, str(ev2))
    notif2 = read(os.environ["HRANITEL_NOTIFICATIONS_LOG"])
    check("ЛОЖНОГО уведомления «Браузер не запустился» нет",
          "Браузер не запустился" not in notif2, notif2[-200:])

    print()
    print("=" * 72)
    print(f"ИТОГ: {len(PASSED)} ОК, {len(FAILED)} ПАДА")
    if FAILED:
        for n in FAILED:
            print(f"  ПАДА: {n}")
    print("=" * 72)
    shutil.rmtree(TMP, ignore_errors=True)
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
