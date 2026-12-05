#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Семь правок v1.14.3 по баг-листу владельца от 2026-12-04.

Баг-лист (дословно — docs/ПРАВКИ_v1.14.3.txt):
  1) установщик пишет .wslconfig при установке;
  2) архив года — вложенный каталог смонтированного раздела
     (/mnt/c/Users/Guest, не только сама точка монтирования);
  3) ключи API: заглушки «ВСТАВЬ_СВОЙ_КЛЮЧ…» больше не «делают вид»,
     что API настроены (судья их не опрашивает, UI/доктор показывают
     «ключ не задан»/баннер, в примере конфига поля пустые);
  4) UI не подвисает на add/remove API: переснимок в фоне,
     просроченный кэш доктора не строится синхронно;
  5) «Полнота телеметрии» — честный снимок (формулировки причин,
     пометка «на момент сбора»), догонный вечер ждёт ActivityWatch;
  6) формулировки двух переключателей (send_page_text и разбор
     наставника) разъяснены в исходниках Web UI;
  7) активный раздел Web UI восстанавливается после reload
     (localStorage) — проверяется e2e-суитом (test_ui_e2e.py).

Запуск:  python3 tests/test_v143_fixes.py — автономный офлайн-суит.
"""
import json
import os
import shutil
import sys
import tempfile
import threading
import time

TMP = tempfile.mkdtemp(prefix="hranitel-v143-")
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, ".."))
CORE = os.path.join(REPO, "core")

os.environ.update({
    "HRANITEL_STATE_DIR": os.path.join(TMP, "state"),
    "HRANITEL_JOURNAL_DIR": os.path.join(TMP, "journal"),
    "HRANITEL_CONF": os.path.join(TMP, "hranitel.conf"),
    "HRANITEL_HOME": os.path.join(TMP, "home"),
    "HRANITEL_PAGES_DB": os.path.join(TMP, "pages.db"),
    "HRANITEL_LOG_DIR": os.path.join(TMP, "logs"),
    "HRANITEL_AGENT_LOG_DIR": os.path.join(TMP, "logs"),
    "HRANITEL_UI_PREFS": os.path.join(TMP, "state", "shared", "ui_prefs.json"),
    "HRANITEL_NOTIFICATIONS_LOG": os.path.join(TMP, "state", "shared", "notifications.jsonl"),
    "HRANITEL_EMULATION": "1",
    "HRANITEL_LOCAL_JUDGE": "1",
    "HRANITEL_DRY_RUN": "1",
    "HRANITEL_WIPE_DRY": "1",
    "HRANITEL_CORE_DIR": CORE,
})
sys.path.insert(0, CORE)

import common                                    # noqa: E402
import judge                                     # noqa: E402
import report                                    # noqa: E402
import year                                      # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, extra=""):
    if cond:
        PASSED.append(name)
        print(f"  ОК    {name}")
    else:
        FAILED.append(name)
        print(f"  ПАДА  {name}  {extra}")


def no_sleep(_s):
    pass


print("=" * 72)
print("БАГ-ЛИСТ 2026-12-04 — СЕМЬ ПРАВОК v1.14.3")
print("=" * 72)

# -------------------------------------------------------- [3] ключи-заглушки
print("\n[3] Ключи API: заглушки не «делают вид»")
check("пустой ключ — заглушка", common.api_key_placeholder("") is True)
check("заглушка примера распознаётся",
      common.api_key_placeholder("ВСТАВЬ_СВОЙ_КЛЮЧ_ТОЧКИ_1") is True)
check("латинская заглушка распознаётся",
      common.api_key_placeholder("PASTE_YOUR_KEY") is True)
check("живой ключ — НЕ заглушка",
      common.api_key_placeholder("sk-abc123def456ghi789") is False)

conf_ph = {
    "api1_base": "https://api.z.ai/api/paas/v4",
    "api1_key": "ВСТАВЬ_СВОЙ_КЛЮЧ_ТОЧКИ_1",
    "api1_models": "glm-4.5-flash",
    "api2_base": "https://api.kodikrouter.ru/v1",
    "api2_key": "",
    "api2_models": "m-free",
}
pts = common.api_cascade(conf_ph)
check("обе точки остаются в списке (видны в UI/CLI)",
      [p["n"] for p in pts] == [1, 2])
check("ключ-заглушка обнуляется (hasKey=False по факту)",
      all(p["key"] == "" for p in pts))

legacy_ph = {"api_base": "http://x/v1", "api_key": "ВСТАВЬ_КЛЮЧ", "model": "m1"}
check("старый одиночный формат: заглушка тоже гасится",
      common.api_cascade(legacy_ph)[0]["key"] == "")

# судья не стучится мусорным ключом — мгновенный отказ «без ключей»
t0 = time.time()
content, meta = judge.api_chat_cascade(
    conf_ph, [{"role": "user", "content": "вопрос"}],
    max_tokens=100, sleep=no_sleep)
dt = time.time() - t0
check("судья не опрашивает точки без ключей (мгновенно)",
      content is None and meta.get("tried") == 0 and dt < 1.0,
      f"meta={meta}")
check("ошибка называет причину и способ лечения",
      any("без ключей" in e for e in meta.get("errors", []))
      and any("api add" in e for e in meta.get("errors", [])),
      meta.get("errors"))

content2, meta2 = judge.api_chat_cascade(
    {"api1_base": "http://127.0.0.1:9/v1", "api1_key": "sk-real",
     "api1_models": "m1", "api1_retries": "1", "api1_retry_wait_s": "0"},
    [{"role": "user", "content": "вопрос"}], max_tokens=100, sleep=no_sleep)
check("точка с живым ключом опрашивается (мертвый порт ≠ «без ключа»)",
      meta2.get("tried", 0) >= 1, meta2)

# конфиг-пример: поля ПУСТЫЕ (чистое поле при первом старте)
example = open(os.path.join(REPO, "config", "hranitel.conf.example"),
               encoding="utf-8").read()
check("пример конфига: ключи пустые (чистое поле)",
      "api1_key =" in example and "api1_key = ВСТАВЬ" not in example
      and "api2_key =" in example and "api2_key = ВСТАВЬ" not in example)
check("пример конфига: честный комментарий про не-вшитые ключи",
      "НЕ вшиты" in example or "не вшиты" in example)

# -------------------------------------------------- [2] архив: вложенный путь
print("\n[2] Архив года: вложенный каталог смонтированного раздела")
_REAL_ISMOUNT = os.path.ismount
_REAL_STAT = os.stat


class _St:
    def __init__(self, dev):
        self.st_dev = dev


def fake_mount_env(mount_dir, devs):
    """Подмена: ismount — только mount_dir; stat — устройство по префиксу."""
    def fake_ismount(p, _m=mount_dir):
        return os.path.abspath(p) == os.path.abspath(_m)
    dev_map = [(os.path.abspath(k), v) for k, v in devs.items()]

    def fake_stat(p, *a, **kw):
        ap = os.path.abspath(str(p))
        for prefix, dev in dev_map:
            if ap == prefix or ap.startswith(prefix + os.sep):
                return _St(dev)
        return _St(1)
    os.path.ismount = fake_ismount
    os.stat = fake_stat


home = os.path.join(TMP, "home")
os.makedirs(home, exist_ok=True)
mount = os.path.join(TMP, "mnt", "win")
os.makedirs(mount, exist_ok=True)
home_disk = os.path.join(home, "win-disk")
os.makedirs(os.path.join(home_disk, "Учёба"), exist_ok=True)
saved_any = os.environ.pop("HRANITEL_ARCHIVE_ANY_DIR", None)
try:
    # вложенный (не существующий!) каталог внутри монтирования
    dest = os.path.join(mount, "Users", "Guest", "Учёба", "Год-1")
    fake_mount_env(mount, {mount: 99, "/": 1, home: 3})
    # «/» в подмене — тоже точка монтирования (как в настоящей ОС)
    _fm = os.path.ismount
    _fm_real = _fm
    def fake_ismount2(p, _m=mount):
        ap = os.path.abspath(p)
        return ap == os.path.abspath(_m) or ap == "/"
    os.path.ismount = fake_ismount2
    ok, why = year._archive_dest_ok(dest)
    check("вложенный каталог на смонтированном разделе — принят (баг №2)",
          ok is True and "на смонтированном разделе" in why, why)
    check("принят с указанием раздела монтирования",
          "на смонтированном разделе" in why, why)
    # сам корень монтирования — по-прежнему принят
    ok2, why2 = year._archive_dest_ok(mount)
    check("сама точка монтирования — принята, как раньше",
          ok2 is True, why2)
    # путь на корневом устройстве (ближайшая монтия = «/») — отказ
    dest_root = os.path.join(TMP, "обычная-папка", "Год-1")
    ok3, why3 = year._archive_dest_ok(dest_root)
    check("путь на корневом диске — отказ «тот же диск»",
          ok3 is False and "ТОМ ЖЕ" in why3, why3)
    # внутри дома ученика — отказ первым (даже с монтированием в доме)
    dest_home = os.path.join(home_disk, "Учёба")
    fake_mount_env(home_disk, {home_disk: 5, "/": 1, home: 3})
    ok4, why4 = year._archive_dest_ok(dest_home)
    check("внутрь дома ученика — по-прежнему отказ",
          ok4 is False and "ВНУТРИ дома" in why4, why4)
    # монтирования нет вообще
    os.path.ismount = lambda p: False
    ok5, why5 = year._archive_dest_ok(os.path.join(TMP, "nowhere", "x"))
    check("без монтирования — честный отказ",
          ok5 is False and "НЕ смонтированный" in why5, why5)
finally:
    os.path.ismount = _REAL_ISMOUNT
    os.stat = _REAL_STAT
    if saved_any is not None:
        os.environ["HRANITEL_ARCHIVE_ANY_DIR"] = saved_any

# ------------------------------------------------------- [5] снимок телеметрии
print("\n[5] Полнота телеметрии — честный снимок")
tel = {
    "sources": {"ActivityWatch: окна": False, "ActivityWatch: AFK": False,
                "ActivityWatch: сайты": False, "Пульс (таймер дня)": True,
                "Расширение браузера / приёмник страниц": False},
    "sources_detail": {
        "ActivityWatch: окна": {"ok": False, "reason":
                                "на момент сбора отчёта ActivityWatch не "
                                "отвечал (5600) — служба hranitel-aw не "
                                "поднялась после загрузки или падает"},
        "ActivityWatch: AFK": {"ok": False, "reason": "то же"},
        "ActivityWatch: сайты": {"ok": False, "reason": "то же"},
        "Пульс (таймер дня)": {"ok": True, "reason": None},
        "Расширение браузера / приёмник страниц": {"ok": False, "reason":
                                                   "последний контакт 511 "
                                                   "мин назад — браузер "
                                                   "закрыт (§4.1)"},
    },
    "warnings": ["ActivityWatch недоступен на момент сбора отчёта "
                 "(сервер/REST не отвечает)"],
    "notes": [], "ext_seen_age_s": 30660, "counts": {"pages": 0},
}
metrics = {
    "generated_at": "2026-12-04T03:21:44", "cycle": "Год не начат",
    "day_kind": "voluntary", "norm_s": 28800, "work_s": 0,
    "break_s": 0, "breaks_count": 0, "loss_s": 0,
    "loss_reasons": {}, "loss_budget_s": 1800, "penalty_day": False,
    "captcha": {"idle_shown": 0, "sudden_shown": 0, "ok": 0, "fail": 0},
    "predicts": [], "clock_jumps": 0, "top_apps": [], "top_domains": [],
    "keys_pressed": 0, "mouse_clicks": 0, "bash_commands": 0,
    "ipython_commands": 0, "git_commits": 0, "files_changed": 0,
    "pages_count": 0, "telemetry": tel, "time_integrity": {
        "chrony_system_time": "недоступно", "chrony_leap": "",
        "http_date_diff_s": 1, "audit_time_change_lines": 0},
    "unverified_s": 0, "unuseful_s": 0, "unuseful_hosts": {},
    "app_ok_s": 0, "app_ok_hosts": {}, "app_gates": {},
}
md = report.render_md("2026-12-04", metrics, [], {"examples": []},
                       {"list": [], "commits": 0}, {"sample": []})
check("раздел полноты помечен как снимок с моментом",
      "Снимок на 03:21" in md and "момент сбора отчёта" in md)
check("формулировка AW — снимковая (не «не работает» сейчас)",
      "на момент сбора отчёта ActivityWatch не отвечал" in md)
check("строка «не работает — служба падает» ушла",
      "не работает — служба падает" not in md)

# _aw_wait_ready: эмуляция — ожидание выключено
check("эмуляция: ожидание AW не включается",
      report._aw_wait_ready() is False)
# вечерняя служба: ждёт, но недолго (aw_get молчит)
_env_backup = {}
for k in ("HRANITEL_EMULATION", "HRANITEL_EVENING_SERVICE", "HRANITEL_AW_WAIT_S"):
    _env_backup[k] = os.environ.pop(k, None)
os.environ["HRANITEL_EVENING_SERVICE"] = "1"
os.environ["HRANITEL_AW_WAIT_S"] = "0.2"
_saved_aw_get = report.aw_get
_saved_sleep = time.sleep
try:
    calls = {"n": 0}

    def fake_aw_get(path):
        calls["n"] += 1
        return None
    report.aw_get = fake_aw_get
    time.sleep = lambda _s: None        # паузы ожидания — мгновенно
    t0 = time.time()
    r = report._aw_wait_ready()
    dt = time.time() - t0
    time.sleep = _saved_sleep
    check("вечерняя служба: ждёт поднятия AW (счётчик проб)",
          r is False and calls["n"] >= 2 and dt < 1.5, (r, calls, dt))
    report.aw_get = lambda p: {}
    check("AW поднялся — ожидание сразу успешно",
          report._aw_wait_ready() is True)
finally:
    report.aw_get = _saved_aw_get
    time.sleep = _saved_sleep
    os.environ.pop("HRANITEL_EVENING_SERVICE", None)
    os.environ.pop("HRANITEL_AW_WAIT_S", None)
    for k, v in _env_backup.items():
        if v is not None:
            os.environ[k] = v

# ---------------------------------------------------------- [4] отклик UI/API
print("\n[4] UI-сервер: каскад и доктор без подвисаний")
import ui_server                                    # noqa: E402

# конфиг с заглушками: payload честно говорит «ключа нет»
common.save_text(common.CONF_PATH,
                 "user = student\n"
                 "api1_base = https://api.z.ai/api/paas/v4\n"
                 "api1_key = ВСТАВЬ_СВОЙ_КЛЮЧ_ТОЧКИ_1\n"
                 "api1_models = glm-4.5-flash\n"
                 "api2_base = https://api.kodikrouter.ru/v1\n"
                 "api2_key =\n"
                 "api2_models = m-free\n")
payload = ui_server.get_conf_payload()
check("conf-payload: точки без ключей — hasKey=False",
      payload["apiCascade"] and all(not p["hasKey"] for p in payload["apiCascade"]),
      payload["apiCascade"])

doc = ui_server._build_doctor_payload()
api_check = next((c for c in doc["checks"] if c["name"] == "Каскад ИИ-судьи"), None)
check("доктор: без ключей — красная строка с подсказкой",
      api_check is not None and api_check["ok"] is False
      and "ключей нет" in api_check["detail"]
      and "api add" in (api_check.get("hint") or ""), api_check)

# кэш доктора: свежий — без прогона; просроченный — отдаётся СТАРЫЙ
# немедленно, обновление — в фоне (не в запросе)
_calls = {"n": 0}
_real_build = ui_server._build_doctor_payload


def counting_build():
    _calls["n"] += 1
    return _real_build()


ui_server._build_doctor_payload = counting_build
try:
    ui_server._DOCTOR_CACHE["data"] = None
    ui_server._DOCTOR_CACHE["ts"] = 0.0
    d1 = ui_server.get_doctor_payload(max_age=45.0)
    check("первый запрос — честная синхронная сборка",
          _calls["n"] == 1 and isinstance(d1.get("checks"), list))
    # свежий кэш — без новой сборки
    d2 = ui_server.get_doctor_payload(max_age=45.0)
    check("свежий кэш — мгновенный ответ без пересборки",
          _calls["n"] == 1 and d2 is d1)
    # просроченный: старый отдаётся НЕМЕДЛЕННО, сборка — в фоне
    ui_server._DOCTOR_CACHE["ts"] = time.time() - 1000.0
    t0 = time.time()
    d3 = ui_server.get_doctor_payload(max_age=45.0)
    dt = time.time() - t0
    check("просроченный кэш отдан сразу (не в запросе)",
          d3 is d1 and dt < 0.05, dt)
    deadline = time.time() + 3
    while time.time() < deadline and _calls["n"] < 2:
        time.sleep(0.05)
    check("фоновая нить обновила кэш",
          _calls["n"] >= 2, _calls["n"])
finally:
    ui_server._build_doctor_payload = _real_build

# systemctl-проверки — одним вызовом (по исходнику)
src = open(os.path.join(CORE, "ui_server.py"), encoding="utf-8").read()
check("доктор: ОДИН вызов systemctl на 4 юнита (v1.14.3)",
      '["systemctl", "is-active", *units]' in src)

# ------------------------------------------- [6] формулировки переключателей
print("\n[6] Переключатели разъяснены (исходники Web UI)")
jv = open(os.path.join(REPO, "ui-src", "src", "components",
                       "JournalView.tsx"), encoding="utf-8").read()
rsv = open(os.path.join(REPO, "ui-src", "src", "components",
                        "RulesSettingsView.tsx"), encoding="utf-8").read()
check("журнал: «С разбором наставника» + подпись «разовая опция»",
      "С разбором наставника от ИИ" in jv
      and "Разовая опция" in jv and "Не связано с" in jv)
check("настройки: «Приватность: отправлять тексты…» + охват",
      "Приватность: отправлять тексты страниц" in rsv
      and "при ЛЮБОМ запросе" in rsv)

# ------------------------------------------- [1] установщик: .wslconfig
print("\n[1] Установщик пишет .wslconfig (мак-система)")
sys.path.insert(0, HERE)
import test_install                                    # noqa: E402

USERS = tempfile.mkdtemp(prefix="hranitel-v143-users-")
os.makedirs(os.path.join(USERS, "Guest", "AppData"), exist_ok=True)
os.makedirs(os.path.join(USERS, "Public"), exist_ok=True)
bin_dir = test_install.build_mock()
env = {"HRANITEL_FORCE_WSL": "1", "HRANITEL_WIN_USERS_DIR": USERS}
r = test_install.run_install(bin_dir, env)
out = r.stdout + r.stderr
check("установка в WSL-режиме прошла (профиль подменён)", r.returncode == 0,
      out[-300:])
wcfg = os.path.join(USERS, "Guest", ".wslconfig")
check(".wslconfig создан в профиле Windows", os.path.isfile(wcfg),
      os.listdir(USERS))
text = open(wcfg, encoding="utf-8").read() if os.path.isfile(wcfg) else ""
need = ["[wsl2]", "memory=", "swap=4GB", "networkingMode=mirrored",
        "virtio=true", "virtiofs=true", "hostFileSystemAccess=true",
        "[experimental]", "autoMemoryReclaim=gradual"]
miss = [k for k in need if k not in text]
check("в .wslconfig весь список из баг-листа", not miss, miss)
check("лимит памяти вычислен по RAM (в диапазоне 2–8 ГБ)",
      any(f"memory={n}GB" == ln.strip()
          for ln in text.splitlines() for n in range(2, 9)) if text else False,
      [ln for ln in text.splitlines() if "memory" in ln][:3])
check("итог установки: строка про .wslconfig", "лимит памяти (.wslconfig)" in out)
check("устновщик рапортует вступление в силу после wsl --shutdown",
      "wsl --shutdown" in out)

# существующий .wslconfig НЕ перезаписывается
with open(wcfg, "a", encoding="utf-8") as f:
    f.write("\n# мой персональный маркер — установщик не должен стирать\n")
mtime_before = os.stat(wcfg).st_mtime
bin_dir2 = test_install.build_mock()
r2 = test_install.run_install(bin_dir2, env)
out2 = r2.stdout + r2.stderr
text2 = open(wcfg, encoding="utf-8").read()
check("повторная установка НЕ трогает существующий .wslconfig",
      "мой персональный маркер" in text2
      and os.stat(wcfg).st_mtime == mtime_before)
check("итог: «существующий файл не тронут»",
      "не тронут" in out2 or "НЕ трогаю" in out2, "")
check("memory-лимит доктора: подсказка при отсутствии .wslconfig",
      ".wslconfig" in open(os.path.join(REPO, "bin", "hranitel"),
                           encoding="utf-8").read())

# профиль Windows не найден — не падаем, подсказка руками
bin_dir3 = test_install.build_mock()
r3 = test_install.run_install(bin_dir3, {
    "HRANITEL_FORCE_WSL": "1",
    "HRANITEL_WIN_USERS_DIR": os.path.join(TMP, "нет-такого-каталога")})
check("без профиля Windows установка не падает", r3.returncode == 0)
check("без профиля — честная подсказка «руками»",
      "руками" in (r3.stdout + r3.stderr) or "не пишу" in (r3.stdout + r3.stderr))

# ------------------------------------------------------- [3+] уведомление API
print("\n[3+] Инициализация года без ключей — уведомление")
import urllib.request                                # noqa: E402
from http.server import ThreadingHTTPServer          # noqa: E402

srv = ThreadingHTTPServer(("127.0.0.1", 0), ui_server.UIHandler)
port = srv.server_address[1]
threading.Thread(target=srv.serve_forever, daemon=True).start()
try:
    def req(method, path, payload=None):
        data = json.dumps(payload).encode() if payload is not None else None
        rq = urllib.request.Request(
            f"http://127.0.0.1:{port}{path}", data=data, method=method,
            headers={"Content-Type": "application/json"} if data else {})
        with urllib.request.urlopen(rq, timeout=15) as resp:
            return json.loads(resp.read().decode())

    import init_year
    # POST /api/init без ключей — год стартует и приходит уведомление
    t0 = time.time()
    r4 = req("POST", "/api/init", {"year_start": "2026-12-01",
                                   "work_days": 4, "rest_days": 1,
                                   "loss_budget_minutes": 30})
    dt = time.time() - t0
    notifs = req("GET", "/api/notifications")
    items = [n for n in notifs["items"] if n.get("kind") == "api_missing"]
    check("POST /api/init: уведомление «Ключи API не прописаны»",
          r4.get("ok") is True and len(items) >= 1,
          (r4.get("ok"), [n.get("kind") for n in notifs["items"]][:8]))
    # отклик мутаций — быстрый (баг №4)
    t0 = time.time()
    req("POST", "/api/api-cascade/add",
        {"base": "https://example.com/v1", "key": "sk-x", "models": "m"})
    dt_add = time.time() - t0
    check("POST add API отвечает мгновенно (<0.5 с)", dt_add < 0.5, dt_add)
    t0 = time.time()
    req("POST", "/api/api-cascade/remove", {"n": 3})
    dt_rm = time.time() - t0
    check("POST remove API отвечает мгновенно (<0.5 с)", dt_rm < 0.5, dt_rm)
finally:
    srv.shutdown()

# ------------------------------------------------------------- итог
print()
print("=" * 72)
print(f"Пройдено: {len(PASSED)}   Падений: {len(FAILED)}")
if FAILED:
    print("ПАДЕНИЯ:", "; ".join(FAILED))
shutil.rmtree(TMP, ignore_errors=True)
shutil.rmtree(USERS, ignore_errors=True)
sys.exit(1 if FAILED else 0)
