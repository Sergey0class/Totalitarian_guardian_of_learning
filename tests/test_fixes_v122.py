#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Регрессионные тесты v1.2.2 — проверки исправлений по ревью Критика.

Каждый тест привязан к конкретному багу из ревью:
  №1  снос управляем: v1.2.3 — АВТОМАТИЧЕСКИЙ по умолчанию,
      HRANITEL_REAL_WIPE=0 — обратимый; маркер без лжи
  №2  сон/перезагрузка не дают ложный clock_jump (BOOTTIME + boot_id)
  №3  догон ВСЕХ пропущенных дней (bin/hranitel evening)
  №4  ausearch ограничен концом суток (-te)
  №5  PULSE_SERVER — канонический путь сокета
  №6  телеметрия по-вотчерарам (AFK ≠ «ActivityWatch жив»)
  №7  недоступный ausearch = UNKNOWN, не «ноль»
  №8  архив пишется только на смонтированный отдельный раздел
  №9  дедуп приёмника под блокировкой
  №10 приёмник: чужой Origin отклоняется (анти-CSRF)
  №11 save_json: уникальный tmp + блокировка + .prev
  №12 load_json(strict): битое состояние останавливает обработку
  №13 .venv/build/dist исключены из «изменённых файлов»
  №14 tar-исключения зависимостей/кэшей в архиве года
  №15 install.sh: ошибки пользовательских служб громкие (+linger)
  №16 uninstall.sh: полное удаление
  №17 часовой пояс из конфига реально применяется
  +   приватность: тексты страниц в API — управляемо (judge)
  +   расширение: дедуп с query, метка после успеха (background.js)

Запуск:  python -m pytest tests/test_fixes_v122.py -v

Оркестратор: обёртки test_script_* запускают АВТОНОМНЫЕ офлайн-суиты
(test_rules.py … test_presence.py — все из conftest.collect_ignore)
ОТДЕЛЬНЫМИ процессами с чистым окружением (без HRANITEL_*-переменных,
таймаут 600 с) — иначе env-настройки соседних суитов конфликтуют;
падение суиты валит её обёртку с хвостом вывода в assert.
"""
import glob
import importlib.machinery as imach
import importlib.util as ilu
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone

import pytest

TMP = tempfile.mkdtemp(prefix="hranitel-fixes-")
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
})
os.makedirs(os.environ["HRANITEL_HOME"], exist_ok=True)
sys.path.insert(0, CORE)

import common            # noqa: E402
import cycle as cal      # noqa: E402


def fresh_state(w=7, r=0, strict=0, start=None):
    """Чистое состояние года, начавшегося 4 дня назад (для догонов)."""
    start = start or (datetime.now(timezone.utc).date() - timedelta(days=4))
    st = {
        "year_start": str(start), "cycle_anchor": str(start),
        "schedule": {"work_days": w, "rest_days": r},
        "loss_budget_minutes": 30,
        "xp_norm": 4.0, "xp_skip": 4.0,
        "skips_year": 0, "fails_year": 0,
        "worked_days_total": 0, "work_days_on_schedule": 0,
        "vacation_balance": 0, "vacation_days_taken": 0,
        "strict_work_days_left": strict,
        "penalty_work_days_left": 0, "penalty_active_date": None,
    }
    common.save_json(common.STATE_PATH, st)
    return st


def load_pulse():
    spec = ilu.spec_from_file_location("pulse_core_fixes",
                                       os.path.join(CORE, "pulse-core.py"))
    m = ilu.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def load_cli(tag):
    """bin/hranitel — файл БЕЗ .py: нужен явный SourceFileLoader."""
    path = os.path.join(REPO, "bin", "hranitel")
    loader = imach.SourceFileLoader(tag, path)
    spec = ilu.spec_from_loader(tag, loader)
    mod = ilu.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def pulse_events():
    return common.read_events(common.PULSE_LOG, day_prefix=None)


# ---------------------------------------------------------------- №2: сон
def test_clock_jump_after_sleep_gone():
    """№2: сон больше не считается переводом часов.

    С BOOTTIME монотонный счётчик тикает и во сне: wall и mono
    расходятся одинаково — drift = 0, события clock_jump НЕТ.
    """
    pc = load_pulse()
    fresh_state()
    if os.path.exists(common.PULSE_LOG):
        os.remove(common.PULSE_LOG)
    pc.TEST_NOW = "2026-06-01T09:00:00+00:00"
    pc.TEST_MONO = 1000.0
    p = pc.Pulse()
    p.log("day_start")
    # компьютер уснул в 12:00 и проснулся в 15:00: mono (BOOTTIME)
    # прошёл те же 3 часа сна, что и настенные часы
    pc.TEST_NOW = "2026-06-01T15:00:00+00:00"
    pc.TEST_MONO = 1000.0 + 6 * 3600        # 6 ч реального времени
    p.log("captcha_shown")
    evs = [e["type"] for e in pulse_events()]
    assert "clock_jump" not in evs, f"ложный clock_jump после сна: {evs}"


def test_clock_jump_real_change_still_detected():
    """№2 (контроль): настоящий перевод часов по-прежнему ловится."""
    pc = load_pulse()
    fresh_state()
    if os.path.exists(common.PULSE_LOG):
        os.remove(common.PULSE_LOG)
    pc.TEST_NOW = "2026-06-01T09:00:00+00:00"
    pc.TEST_MONO = 1000.0
    p = pc.Pulse()
    p.log("day_start")
    # wall перевели на час вперёд, mono прошёл только минуту
    pc.TEST_NOW = "2026-06-01T10:01:00+00:00"
    pc.TEST_MONO = 1000.0 + 60
    p.log("captcha_shown")
    jumps = [e for e in pulse_events() if e["type"] == "clock_jump"]
    assert jumps, "настоящий перевод часов перестал детектироваться"


def test_reboot_detected_not_clock_jump():
    """№2: перезагрузка = boot_detected, НЕ ложный clock_jump.

    После ребута mono начинается заново — раньше сравнение со старым
    значением из журнала давало гигантский drift и FAIL дня.
    """
    pc = load_pulse()
    fresh_state()
    if os.path.exists(common.PULSE_LOG):
        os.remove(common.PULSE_LOG)
    pc.boot_id = lambda: "boot-AAA"
    pc.TEST_NOW = "2026-06-01T09:00:00+00:00"
    pc.TEST_MONO = 90000.0            # большое mono до перезагрузки
    p = pc.Pulse()
    p.log("day_start")
    # ... компьютер перезагрузили ...
    pc.boot_id = lambda: "boot-BBB"
    pc.TEST_NOW = "2026-06-01T09:10:00+00:00"
    pc.TEST_MONO = 30.0               # mono начался заново
    p.log("captcha_shown")
    evs = [e["type"] for e in pulse_events()]
    assert "boot_detected" in evs, evs
    assert "clock_jump" not in evs, evs
    # и в отчёте дня переводов нет (судья не FAILит за перезагрузку)
    import report
    m = report.collect_pulse("2026-06-01")
    assert m["clock_jumps"] == []


# ------------------------------------------------------- №4/№7: ausearch
def test_ausearch_day_bounds_and_unknown(monkeypatch):
    """№4: выборка закрыта концом суток; №7: сбой = UNKNOWN, не 0."""
    import report
    captured = {}

    def fake_sh_rc(cmd, timeout=10):
        captured["cmd"] = cmd
        return 0, ""

    monkeypatch.setattr(report, "sh_rc", fake_sh_rc)
    out = report.collect_time_integrity("2026-11-20")
    cmd = captured["cmd"]
    assert "ausearch" in cmd[0]
    assert "-te" in cmd, f"нет конца диапазона: {cmd}"
    assert "2026-11-20" in cmd
    assert "23:59:59" in cmd
    assert out["audit_time_change_lines"] == 0      # проверено — пусто

    # ausearch недоступен → UNKNOWN (None), а не «ноль нарушений»
    monkeypatch.setattr(report, "sh_rc", lambda *a, **k: (None, ""))
    out2 = report.collect_time_integrity("2026-11-20")
    assert out2["audit_time_change_lines"] is None

    # судья не FAILит день за непроверенное и честно это пишет
    import judge
    m = {"date": "2026-11-20", "day_kind": "normal", "state": "closed",
         "work_s": 8 * 3600, "loss_s": 0, "loss_budget_s": 1800,
         "norm_s": 8 * 3600, "clock_jumps": [],
         "time_integrity": {"audit_time_change_lines": None}}
    v, reason = judge.local_verdict(m)
    assert v == "PASS"
    assert "не проверялся" in reason

    # а зафиксированные audit-строки — по-прежнему FAIL
    m["time_integrity"] = {"audit_time_change_lines": 2}
    v2, _ = judge.local_verdict(m)
    assert v2 == "FAIL"


# ------------------------------------------------------------ №5: pactl
def test_pactl_pulse_server_path(monkeypatch):
    """№5: сокет /run/user/<uid>/pulse/native (не pulse-native)."""
    import punish

    calls = {}

    class R:
        returncode = 0
        stdout = "alsa_out\n"

    monkeypatch.setattr(os, "geteuid", lambda: 0)
    monkeypatch.setattr(punish, "PACTL", "pactl")
    monkeypatch.setattr(punish, "_student_uid", lambda: ("stud", 1000))
    monkeypatch.setattr(punish.subprocess, "run",
                        lambda cmd, **k: calls.update(cmd=cmd) or R())
    punish._pactl(["set-sink-mute", "x", "1"])
    joined = " ".join(calls["cmd"])
    assert "PULSE_SERVER=unix:/run/user/1000/pulse/native" in joined, joined
    assert "pulse-native" not in joined, joined      # старый неверный путь
    assert "XDG_RUNTIME_DIR=/run/user/1000" in joined
    assert "runuser" in joined                        # от имени ученика


# -------------------------------------------------- №11/№12: state.json
def test_save_json_concurrent_and_prev(tmp_path):
    """№11: уникальный tmp + блокировка; .prev — страховка."""
    from common import save_json, load_json
    path = str(tmp_path / "state.json")
    save_json(path, {"v": 0})
    errors = []

    def writer(i):
        try:
            for n in range(25):
                save_json(path, {"i": i, "n": n})
        except Exception as e:              # noqa: BLE001
            errors.append(e)

    threads = [threading.Thread(target=writer, args=(i,)) for i in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors, errors
    assert isinstance(load_json(path), dict)      # файл валиден
    assert os.path.exists(path + ".prev")          # прежняя версия рядом
    leftovers = glob.glob(path + ".tmp.*")
    assert not leftovers, leftovers                 # tmp не остались


def test_load_json_strict_corrupt(tmp_path):
    """№12: битое состояние не «обнуляется» — стоп + .corrupt-копия."""
    from common import load_json
    p = str(tmp_path / "state.json")
    with open(p, "w", encoding="utf-8") as f:
        f.write("{это не json")
    with pytest.raises(ValueError):
        load_json(p, strict=True)
    assert glob.glob(p + ".corrupt-*"), "битая копия не сохранена"
    # диагностическое событие в журнале Пульса
    evs = [e for e in common.read_events(common.PULSE_LOG, day_prefix=None)
           if e.get("type") == "state_corrupt"]
    assert evs, "событие state_corrupt не записано"
    # отсутствующий файл — норма (первый запуск)
    assert load_json(str(tmp_path / "нет.json")) == {}


# ------------------------------------------------ №1/№8/№14: год/архив
def test_make_archive_requires_mount(tmp_path, monkeypatch):
    """№8: обычная папка на диске системы — НЕ место для архива."""
    import year
    monkeypatch.delenv("HRANITEL_ARCHIVE_ANY_DIR", raising=False)
    info, msg = year.make_archive(year.load_conf(), str(tmp_path / "win"))
    assert info is None
    assert "смонтированный" in msg or "ТОМ ЖЕ" in msg, msg


def test_make_archive_excludes_deps(tmp_path):
    """№14: node_modules/.venv/кэши не попадают в архив года."""
    import year
    proj = os.path.join(os.environ["HRANITEL_HOME"], "проекты", "p1")
    os.makedirs(os.path.join(proj, "node_modules", "leftpad"), exist_ok=True)
    os.makedirs(os.path.join(proj, ".venv"), exist_ok=True)
    with open(os.path.join(proj, "node_modules", "leftpad", "x.js"),
              "w", encoding="utf-8") as f:
        f.write("module.exports=1\n")
    with open(os.path.join(proj, ".venv", "bin"), "w", encoding="utf-8") as f:
        f.write("stub\n")
    with open(os.path.join(proj, "main.py"), "w", encoding="utf-8") as f:
        f.write("print('работа')\n")
    conf = year.load_conf()
    conf["projects_dir"] = os.path.join(os.environ["HRANITEL_HOME"], "проекты")
    info, msg = year.make_archive(conf, str(tmp_path / "arch"))
    assert info is not None, msg
    import tarfile
    with tarfile.open(info["path"], "r:gz") as tar:
        names = " ".join(tar.getnames())
    assert "main.py" in names
    assert "node_modules" not in names
    assert ".venv" not in names
    assert info["skipped_dirs"] >= 2


def test_restriction_is_reversible():
    """№1: финал по умолчанию ничего не удаляет; маркер честный."""
    import year
    home = os.environ["HRANITEL_HOME"]
    precious = os.path.join(home, "диплом.txt")
    with open(precious, "w", encoding="utf-8") as f:
        f.write("важные данные")
    fresh_state()
    r = year.restriction("тест: XP нормы 0")
    assert r["mode"] == "restriction"
    assert os.path.exists(precious), "данные ученика удалены!"
    marker = common.load_json(common.WIPE_PATH)
    assert marker["mode"] == "restriction"
    st = common.load_json(common.STATE_PATH)
    assert st.get("os_lockdown") is True
    assert st.get("sound_off_until")


def test_wipe_refuses_when_disabled(monkeypatch):
    """№1: HRANITEL_REAL_WIPE=0 запрещает прямой разрушительный вызов."""
    import year
    monkeypatch.setattr(year, "DRY_RUN", False)
    monkeypatch.setattr(year, "WIPE_DRY", False)
    monkeypatch.setattr(year, "REAL_WIPE", False)
    steps = year.wipe()
    assert any("ОТКЛЮЧЁН" in s for s in steps), steps


def test_wipe_default_is_automatic(monkeypatch):
    """№1 (v1.2.3): без переменных снос включён и выполняется."""
    import year
    assert year.REAL_WIPE is True, "снос должен быть умолчанием (v1.2.3)"
    monkeypatch.setattr(year, "DRY_RUN", False)
    monkeypatch.setattr(year, "WIPE_DRY", True)  # «всухую», но по-настоящему
    steps = year.wipe()
    assert any("очищена" in s for s in steps), steps
    # сухой прогон: данные реально не тронуты
    assert os.path.exists(os.environ["HRANITEL_HOME"])


def test_termination_optout_is_restriction(monkeypatch):
    """№1 (v1.2.3): HRANITEL_REAL_WIPE=0 — финал в обратимом режиме."""
    import year
    monkeypatch.setattr(year, "REAL_WIPE", False)
    fresh_state()
    r = year.termination("тест: откат")
    assert r["mode"] == "restriction"
    st = common.load_json(common.STATE_PATH)
    assert st.get("os_lockdown") is True


def test_student_home_rejects_container_path(monkeypatch, tmp_path):
    """№1 (v1.2.3): user=/home больше не проходит вслепую."""
    import common as c
    conf = tmp_path / "h.conf"
    conf.write_text("user=/home\n", encoding="utf-8")
    monkeypatch.setattr(c, "CONF_PATH", str(conf))
    monkeypatch.delenv("HRANITEL_HOME", raising=False)
    # /home не должен вернуться как «дом ученика»
    assert c.student_home() != "/home"


def test_termination_cancelled_marker_is_honest(monkeypatch):
    """№1-б: при отмене реального сноса маркер не врёт «выполнен»."""
    import year
    monkeypatch.setattr(year, "DRY_RUN", False)
    monkeypatch.setattr(year, "WIPE_DRY", False)
    monkeypatch.setattr(year, "REAL_WIPE", True)
    # «не смогли определить дом» → снос отменён
    monkeypatch.setattr(year, "student_home", lambda: "/root")
    r = year.termination("тест")
    assert r.get("cancelled") is True
    marker = common.load_json(common.WIPE_PATH)
    assert marker["status"] == "cancelled"
    assert marker["mode"] == "wipe"


# ------------------------------------------------------ №6: телеметрия
class _FakeAWHandler(object):
    def __init__(self, buckets, events):
        self.buckets, self.events = buckets, events


def _aw_server(buckets, events):
    import http.server

    class H(http.server.BaseHTTPRequestHandler):
        nonlocal_buckets, nonlocal_events = buckets, events

        def log_message(self, *a):
            pass

        def do_GET(self):
            path = self.path.split("?")[0]
            if path == "/api/0/buckets/":
                body = self.nonlocal_buckets
            elif path.startswith("/api/0/buckets/") \
                    and path.endswith("/events"):
                bid = path[len("/api/0/buckets/"):-len("/events")]
                body = self.nonlocal_events.get(bid, [])
            else:
                self.send_response(404)
                self.end_headers()
                return
            data = json.dumps(body).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    import socketserver
    srv = socketserver.TCPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, srv.server_address[1]


def test_telemetry_per_watcher():
    """№6: AFK-поток в одиночку не выдаёт ActivityWatch за живой."""
    import report
    today = datetime.now(timezone.utc).date().strftime("%Y-%m-%d")
    srv, port = _aw_server(
        buckets={"aw-afk_test": {"type": "afkstatus"}},
        events={"aw-afk_test": [
            {"timestamp": f"{today}T10:00:00+00:00", "duration": 60,
             "data": {"status": "not-afk"}}]})
    old_url = common.AW_URL
    common.AW_URL = f"http://127.0.0.1:{port}"
    try:
        res = report.build(today)
        tel = res["metrics"]["telemetry"]
        warns = " | ".join(tel["warnings"])
        assert "окна» не найден" in warns, warns
        assert "сайты» не найден" in warns, warns
        # afk-вотчер найден и события есть — не «мертв»
        assert tel["sources"]["ActivityWatch: AFK"] is True
    finally:
        common.AW_URL = old_url
        srv.shutdown()


# ------------------------------------------------------- №9/№10: приёмник
def test_receiver_origin_and_lock():
    """№9/№10: дедуп под блокировкой; чужой Origin → 403."""
    import receiver
    from http.server import ThreadingHTTPServer
    srv = ThreadingHTTPServer(("127.0.0.1", 0), receiver.Handler)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    def post(url_path, origin=None):
        body = json.dumps({"url": f"https://x.example/{url_path}",
                           "title": "t", "text": "x"}).encode()
        headers = {"Content-Type": "application/json"}
        if origin:
            headers["Origin"] = origin
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/log", data=body, headers=headers)
        try:
            return urllib.request.urlopen(req, timeout=5).status
        except urllib.error.HTTPError as e:
            return e.code

    # №10: обычный сайт из браузера (CSRF) — отказ
    assert post("csrf", origin="https://evil.example") == 403
    # расширение — можно
    assert post("ext", origin="chrome-extension://abcdef") == 200
    # локальный клиент без Origin — можно
    assert post("local") == 200

    # №9: параллельные POST одного URL (гонка) — одна строка в базе,
    # без исключений; потокобезопасность дедупа
    codes = []
    urls = [f"race/{i % 5}" for i in range(30)]   # суффиксы для post()

    def hammer(us):
        for u in us:
            codes.append(post(u))

    threads = [threading.Thread(target=hammer, args=(urls[i::3],))
               for i in range(3)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    srv.shutdown()
    con = sqlite3.connect(os.environ["HRANITEL_PAGES_DB"])
    all_urls = [r[0] for r in con.execute("SELECT url FROM pages").fetchall()]
    n_race = sum(1 for u in all_urls if u.startswith("https://x.example/race/"))
    n_all = len(all_urls)
    con.close()
    assert n_race == 5, (f"дедуп в гонке сломан: {n_race} строк вместо 5; "
                         f"коды: {sorted(set(codes))}; всего строк: {n_all}; "
                         f"db_env={os.environ['HRANITEL_PAGES_DB']} "
                         f"db_common={common.PAGES_DB} "
                         f"db_recv={receiver.PAGES_DB}")


# ------------------------------------------------------------ №3: догон
def test_evening_catches_up_all_missed_days(capsys):
    """№3: после недели простоя судятся ВСЕ дни, не только вчера."""
    cli = load_cli("hranitel_cli")
    if os.path.exists(common.PULSE_LOG):
        os.remove(common.PULSE_LOG)
    fresh_state()            # год начался 4 дня назад, 7+0 (все рабочие)
    for f in glob.glob(os.path.join(common.JOURNAL_DIR, "*.json")):
        os.remove(f)
    rc = cli.cmd_evening()
    out = capsys.readouterr().out
    assert rc == 0
    assert "Догнано необработанных дней: 4" in out, out
    # отчёты и вердикты появились для всех четырёх дней + сегодня
    today = common.day_str()
    start = common.load_json(common.STATE_PATH)["year_start"]
    d = datetime.strptime(start, "%Y-%m-%d").date()
    made = 0
    while d <= datetime.now(timezone.utc).date():
        v = os.path.join(common.JOURNAL_DIR, f"{d:%Y-%m-%d}.verdict.json")
        j = os.path.join(common.JOURNAL_DIR, f"{d:%Y-%m-%d}.json")
        assert os.path.exists(v) and os.path.exists(j), d
        made += 1
        d += timedelta(days=1)
    assert made >= 5
    # повторы не пере-судятся (идемпотентность)
    capsys.readouterr()
    cli.cmd_evening()
    out2 = capsys.readouterr().out
    assert "Догнано необработанных дней: 4" not in out2, out2


def test_evening_verdict_missing_report_present():
    """№3-б: отчёт есть, вердикта нет — день всё равно судится."""
    cli = load_cli("hranitel_cli2")
    if os.path.exists(common.PULSE_LOG):
        os.remove(common.PULSE_LOG)
    fresh_state()
    for f in glob.glob(os.path.join(common.JOURNAL_DIR, "*.json")):
        os.remove(f)
    # «вчера»: отчёт ЕСТЬ, вердикта НЕТ — старый код пропускал такой день
    import report as _rep
    yesterday = (datetime.now(timezone.utc).date()
                 - timedelta(days=1)).strftime("%Y-%m-%d")
    today = common.day_str()
    _rep.build(yesterday)
    assert os.path.exists(os.path.join(
        common.JOURNAL_DIR, f"{yesterday}.json"))
    cli.cmd_evening()
    vpath = os.path.join(common.JOURNAL_DIR, f"{yesterday}.verdict.json")
    assert os.path.exists(vpath), "день с отчётом без вердикта не судится"


# --------------------------------------------------------- №13: файлы
def test_collect_files_excludes_venv():
    """№13: .venv/build/dist не считаются работой ученика."""
    import report
    root = os.path.join(os.environ["HRANITEL_HOME"], "проекты")
    for sub in (".venv/lib", "build/out", "src"):
        os.makedirs(os.path.join(root, sub), exist_ok=True)
    for f in (".venv/lib/py.py", "build/out.min.js", "src/main.py"):
        with open(os.path.join(root, f), "w", encoding="utf-8") as fh:
            fh.write("x" * 10)
    day = datetime.now(timezone.utc).date().strftime("%Y-%m-%d")
    res = report.collect_files(day, root)
    sample = " ".join(res["sample"])
    assert "src/main.py" in sample or res["changed"] >= 1
    assert ".venv" not in sample and "build" not in sample, sample


# ----------------------------------------------------------- №17: пояс
def test_tz_from_env():
    """№17: пояс конфига реально применяется к границе суток."""
    was_now = os.environ.pop("HRANITEL_TEST_TODAY", None)
    try:
        os.environ["HRANITEL_TEST_NOW"] = "2026-11-28T21:30:00+00:00"
        os.environ["HRANITEL_TZ"] = "Europe/Moscow"
        assert common.today_utc_date().isoformat() == "2026-11-29"
        a, b = common.local_day_bounds("2026-11-29")
        assert "+03:00" in a and "+03:00" in b
        os.environ["HRANITEL_TZ"] = "UTC"
        assert common.today_utc_date().isoformat() == "2026-11-28"
    finally:
        os.environ.pop("HRANITEL_TZ", None)
        os.environ.pop("HRANITEL_TEST_NOW", None)
        if was_now:
            os.environ["HRANITEL_TEST_TODAY"] = was_now


# ------------------------------------------------------ приватность ИИ
def test_pages_payload_privacy():
    """Тексты страниц наружу — управляемо (send_page_text/исключения)."""
    import judge
    pages = [{"ts": "2026-11-20T10:05:00", "url": "https://site.com/a",
              "title": "Урок", "text": "СЕКРЕТНЫЙ ТЕКСТ", "incognito": False}]
    # по умолчанию — отправляется (так задумано владельцем ТЗ)
    assert "СЕКРЕТНЫЙ ТЕКСТ" in judge._pages_payload({}, pages)
    # выключено — текст не уходит, адрес остаётся
    s = judge._pages_payload({"send_page_text": "false"}, pages)
    assert "СЕКРЕТНЫЙ ТЕКСТ" not in s and "site.com/a" in s
    # домен в списке исключений — текст не уходит
    s2 = judge._pages_payload(
        {"send_page_text": "true", "page_text_exclude_domains": "site.com"},
        pages)
    assert "СЕКРЕТНЫЙ ТЕКСТ" not in s2


# ------------------------------------------------- расширение (статика)
def test_background_js_static():
    """Дедуп учитывает query; метка — только после успешной отправки."""
    src = open(os.path.join(REPO, "extension", "background.js"),
               encoding="utf-8").read()
    assert "u.search" in src, "query-параметры не в ключе дедупа"
    i_fetch = src.index("await fetch(RECEIVER")
    i_mark = src.index("lastSeen[key] = now")
    assert i_mark > i_fetch, "метка дедупа ставится до отправки"


# ------------------------------------------- install/uninstall (статика)
def test_install_sh_loud_user_services():
    ins = open(os.path.join(REPO, "install.sh"), encoding="utf-8").read()
    assert "enable-linger" in ins
    assert "systemctl --user enable --now hranitel-agent hranitel-pages" in ins
    assert "systemctl --user enable hranitel-agent hranitel-pages || true" \
        not in ins, "ошибки служб снова глушатся"


def test_uninstall_sh_full():
    un = open(os.path.join(REPO, "uninstall.sh"), encoding="utf-8").read()
    for frag in ("rm -rf /etc/hranitel", "/var/lib/hranitel",
                 "/var/log/hranitel", "rm -rf /opt/activitywatch",
                 "activitywatch.desktop", "/mnt/windows",
                 "disable-linger", "disable --now hranitel-agent"):
        assert frag in un, f"uninstall.sh не убирает: {frag}"


# ------------------------------------- скрипт-суиты в отдельных процессах
def _run_suite(script):
    env = {k: v for k, v in os.environ.items()
           if not k.startswith("HRANITEL_")}
    env["PATH"] = os.environ["PATH"]
    r = subprocess.run([sys.executable, os.path.join(HERE, script)],
                       capture_output=True, text=True, timeout=600, env=env)
    tail = r.stdout.strip().splitlines()[-2:] if r.stdout else []
    assert r.returncode == 0, f"{script} упал: {tail} {r.stderr[-400:]}"


def test_script_rules():
    _run_suite("test_rules.py")


def test_script_scenario():
    _run_suite("test_scenario.py")


def test_script_install():
    _run_suite("test_install.py")


def test_script_final_v124():
    """v1.2.4: краевые тесты двухдисковой машины (C:/D:)."""
    _run_suite("test_final_v124.py")


def test_script_wsl():
    """v1.3.0: издение WSL 2 — снос дистрибутива, keep-alive, WSLg."""
    _run_suite("test_wsl.py")


def test_script_api_cascade():
    """v1.4.0: каскад API судьи — порядок, ретраи, липкий маркер,
    явное «НЕ ОТПРАВЛЕН» при полном молчании каскада."""
    _run_suite("test_api_cascade.py")


def test_script_penalty_fair():
    """v1.4.0/v1.6.0: штрафной день — гугление/переключение вкладок это
    работа, а не потери; ручки presence_idle/window (П1)."""
    _run_suite("test_penalty_fair.py")


def test_script_rules_cfg():
    """v1.5.0: правила года — реестр, конфиг, env, init, hranitel rules."""
    _run_suite("test_rules_cfg.py")


def test_script_ladder():
    """v1.5.0: лестница доработки (К-2) — проценты по чистым часам."""
    _run_suite("test_ladder.py")


def test_script_appeal():
    """v1.5.0: апелляции (П3) и отложенный финал при XP=0."""
    _run_suite("test_appeal.py")


def test_script_predictor():
    """v1.5.0: предугадание штрафа (К-1) — риск/обречённость/поздний старт."""
    _run_suite("test_predictor.py")


def test_script_logging():
    """v1.5.0: логи боевого кода — события, уровни, ротация, без ключей."""
    _run_suite("test_logging.py")


def test_script_telemetry():
    """v1.8.0-r6: телеметрия боевой работы — запись/чтение/сводка/
    export/ротация/отказы; ключи API не попадают в журнал НИКОГДА."""
    _run_suite("test_telemetry.py")


def test_script_browser_fix_r7():
    """v1.8.0-r7 (инцидент «path 1001»): запуск браузера — самолечение
    root-own ~/.config, явный HOME, лог вместо DEVNULL, сторож краха;
    саната и предпроверка в install.sh; скрипт fix-browser."""
    _run_suite("test_browser_fix_r7.py")


def test_script_v182_fixes():
    """v1.8.2: CRX3+политика расширения (без режима разработчика),
    локаль, вердикт до старта года, agent_seen, docs-проверка,
    гейт капчи/апелляций, рамки уведомлений."""
    _run_suite("test_v182_fixes.py")


def test_script_sounds():
    """v1.9.0: звуковые сигналы — итоги смены/апелляций (приятно/
    неприятно), лупы капчи штрафного дня и «неполезного» сайта;
    безопасность слуха (пики, спектр), различимость, окна mute
    поверх беззвучного запрета; дирижёр на фальшивых paplay/pactl."""
    _run_suite("test_sounds.py")


def test_script_notation():
    """v1.10.0: нотации — жёсткий ИИ-критик по первому сигналу
    предсказателя за смену: данные как у вечернего судьи, те же
    API-каскады, робо-голос espeak-ng (пик ≤ −6 dBFS, окно mute при
    беззвучном наказании), 1 раз за смену (переживает рестарт демона),
    текст нигде не сохраняется."""
    _run_suite("test_notation.py")


def test_script_away_work():
    """v1.11.0: тумблер «работа не у компьютера» — капчи АФК не
    приходят в любом режиме (норма и штраф), тишина считается работой,
    остальное — как обычно; тумблер переживает рестарт демона,
    выключение возвращает правила с грейсом."""
    _run_suite("test_away_work.py")


def test_script_apps():
    """v1.12.0: приложения — плашка «Это полезное приложение?» на новый
    класс окна; одобренный фокус = семантика «работа не у компьютера»,
    неодобренный = списание + неприятный фон; таймаут = автовето;
    решения владельца по Р2 (ambient unuseful, полночный звук);
    P3-фиксы Р2 (IPv6 Host, 413, 664, clean_text)."""
    _run_suite("test_apps.py")


def test_script_r3_fixes():
    """v1.13.0: правки раунда 3 перекрёстного ревью — гейт гасит
    висящую капчу/потерю (P1 аудита), точные метки КЛАСС@exe и
    гейт под живым агентом (P1 взломщика), charset/XSS, дедуп
    списания, клампы паузы, ролловер, кэш журнала, рейт-лимиты,
    doctor, CLI/пульт, статические сверки версий и доков."""
    _run_suite("test_r3_fixes.py")


def test_script_r4_fixes():
    """v1.14.1: правки раунда 4 перекрёстного ревью — проброс exe из
    плашки/пульта и приоритет плашки, фильтрация '@' в WM_CLASS/exe,
    изоляция (cls, exe) при таймауте/ответе/daylog, снятие плашки
    при close_day, синхронизация app_reset и фолбэк trigger_check."""
    _run_suite("test_r4_fixes.py")


def test_script_r5_fixes():
    """v1.14.1: финальная сборка — пиннинг source в ui_server (HTTP не
    выдаёт себя за CLI; плашка/пульт без exe не пишут вайлдкард),
    категории 4 app-правил («Приложения» вместо скрытой «other»),
    _TXN_LOCK в каталоге баз, четыре формулировки «сайты/приложения»
    в UI + пересборка ui/, rc=0 честного SKIP сетевых суитов."""
    _run_suite("test_r5_fixes.py")


def test_script_notation_memory():
    """v1.14.0: память ИИ-критика («смена тактики», этап 1) — база
    злопамятства (отчёт о ярких косяках дня вместе с каждой
    прозвучавшей нотацией) и карта тёмной личности (негативный
    портрет); контекст в промт нотаций с правилом пропорции
    «нового больше, чем старого», лаконичность записей, дедуп,
    потолки, первая нотация без выдумок, изоляция от ИИ отчётов
    и апелляций (у них своя годовая история)."""
    _run_suite("test_notation_memory.py")


def test_script_r8_fixes():
    """v1.8.1-r8 (боевые жалобы 2026-12-02): AW-трей offscreen, сторож
    rc=0 — не «браузер упал», /ping + контакт расширения, отчёт
    объясняет ПОЧЕМУ молчит + время сборки."""
    _run_suite("test_r8_fixes.py")


def test_script_ui_server():
    """v1.8.0: Web UI API — защита Origin/Host/JSON, все маршруты,
    метки, история XP, логи служб, инициализация через init_year."""
    _run_suite("test_ui_server.py")


def test_script_site_marks():
    """v1.8.0: метки сайтов — капча, белый список, корень покрывает
    сайт, биты неполезного времени (замена test_video.py)."""
    _run_suite("test_site_marks.py")


def test_script_unuseful():
    """v1.8.0: списание неполезного времени меняет вердикт; биты
    вне работы и потолок на один бит."""
    _run_suite("test_unuseful.py")


def test_script_extension():
    """v1.8.0: расширение — синтаксис JS, схема manifest, паритет
    гранулярности host/section, в пульте нет апелляций/отпуска."""
    _run_suite("test_extension.py")


def test_script_docs():
    """v1.8.0: единая инструкция согласована с билдом — команды и
    кнопки существуют, П2/«день» не упоминаются."""
    _run_suite("test_docs.py")


def test_script_v143_fixes():
    """v1.14.3 (баг-лист 2026-12-04): .wslconfig установщиком, архив
    во вложенный каталог монтирования, честные «ключи не прописаны»,
    отклик UI без подвисаний, полнота телеметрии как снимок,
    формулировки переключателей."""
    _run_suite("test_v143_fixes.py")


def test_script_v144_fixes():
    """v1.14.4 (баг-лист №2): паровозик вердикт+разбор, пересуд NONE,
    неполезное в люфте, тест-звук, «Скачать логи», стенды."""
    _run_suite("test_v144_fixes.py")


def test_script_v145_fixes():
    """v1.14.5 (баг-лист №3): сокет WSLg для служб, дикция/громкость
    нотации (ресэмпл 44100 + честная длительность), TTL-кэши снимка,
    тихий replay, биты неполезного 15 с, звук апелляции без демона."""
    _run_suite("test_v145_fixes.py")


def test_script_presence():
    """v1.6.0 (П1): одна проверка присутствия — по событию тишины,
    кнопка прощает чтение, внезапные проверки анти-джигглер."""
    _run_suite("test_presence.py")


def test_script_courses():
    if os.environ.get("HRANITEL_RUN_COURSES") != "1":
        pytest.skip("сетевой прогон: HRANITEL_RUN_COURSES=1 для включения")
    _run_suite("test_courses.py")


def test_script_v146_fixes():
    """v1.14.6 (баг-лист №4): локальный тик, честный таймер, TTS."""
    _run_suite("test_v146_fixes.py")


def test_script_models():
    """Мок-ИИ: форматы ответов каскада (модели без сети)."""
    _run_suite("test_models.py")
