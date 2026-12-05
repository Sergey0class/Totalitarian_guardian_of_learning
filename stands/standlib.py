#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Общая библиотека тестовых стендов Хранителя (v1.14.4).

Стенды — про БОЕВОЙ код: они не подделывают ответы, а гоняют настоящие
модули (judge / appeal / notation / sound) по настоящему каскаду API
ученика. Подделываются только ВВОДНЫЕ ДАННЫЕ: журнал дня Пульса, база
страниц, состояние года. Всё пишется в песочницу
~/.hranitel-stands/<имя>/ — боевые /var/lib/hranitel и журнал года
не трогаются вообще.

Конфиг: один на все стенды, ~/.hranitel-stands/hranitel.conf. Первый
запуск копирует его из боевого /etc/hranitel/hranitel.conf (если
читается — вместе с твоими ключами API); иначе — из example-конфига
сборки, и в него нужно вписать apiN_key. Правишь ОДИН файл — все
стенды видят твои рабочие точки API.

Стенды (запуск из оболочки, как боевые команды):
  hranitel стенд нотации    — ИИ-критик зачитывает нотацию голосом
  hranitel стенд вердикт    — вечерний суд: вердикт + разбор (паровозик)
  hranitel стенд апелляция  — подача апелляции, суд ИИ, амнистия
  hranitel стенд звуки      — все сигналы + диагностика звуковой цепи
"""
import json
import os
import shutil
import sqlite3
import sys
import time
from datetime import datetime, timedelta

# --- где лежит боевой код -------------------------------------------------
HERE = os.path.dirname(os.path.abspath(__file__))
# сборка: stands/ лежит рядом с core/; в бою: /opt/hranitel/stands
CORE = os.path.abspath(os.path.join(HERE, "..", "core"))
if not os.path.isdir(CORE):
    CORE = "/opt/hranitel/core"
STANDS_ROOT = os.environ.get(
    "HRANITEL_STANDS_ROOT", os.path.expanduser("~/.hranitel-stands"))

# --- конфиг стендов (один на все) ------------------------------------------


def stand_conf_path():
    return os.path.join(STANDS_ROOT, "hranitel.conf")


def _readable(path):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return f.read()
    except OSError:
        return None


def ensure_stand_conf():
    """Создать общий конфиг стендов при первом запуске. (источник, текст)"""
    os.makedirs(STANDS_ROOT, exist_ok=True)
    path = stand_conf_path()
    existing = _readable(path)
    if existing is not None:
        return "exists", existing
    real = _readable("/etc/hranitel/hranitel.conf")
    if real is not None:
        text = real
        src = "боевой /etc/hranitel/hranitel.conf"
    else:
        example = os.path.abspath(os.path.join(CORE, "..", "config",
                                               "hranitel.conf.example"))
        text = _readable(example) or "user = student\n"
        src = "example-конфиг (ключи API НЕ скопированы — впиши сам)"
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    return src, text


def conf_has_api(text):
    """Есть ли в конфиге хотя бы одна точка API с ключом?"""
    import re
    for n in range(1, 9):
        m = re.search(rf"api{n}_key\s*=\s*(\S+)", text or "")
        if m and m.group(1) and "***" not in m.group(1):
            return True
    return False


# --- песочница стенда ------------------------------------------------------


def prepare(name, gap_s=None, verbose=True):
    """Поднять песочницу стенда: каталоги, env, конфиг.

    Возвращает (runtime_dir). Все HRANITEL_* переменные указывают в
    песочницу; боевые пути не затрагиваются.
    """
    src, conf_text = ensure_stand_conf()
    runtime = os.path.join(STANDS_ROOT, name)
    for sub in ("state", "state/shared", "state/telemetry",
                "journal", "logs", "pages", "home", "archive"):
        os.makedirs(os.path.join(runtime, sub), exist_ok=True)
    os.environ.update({
        "HRANITEL_STATE_DIR": os.path.join(runtime, "state"),
        "HRANITEL_JOURNAL_DIR": os.path.join(runtime, "journal"),
        "HRANITEL_CONF": stand_conf_path(),
        "HRANITEL_HOME": os.path.join(runtime, "home"),
        "HRANITEL_LOG_DIR": os.path.join(runtime, "logs"),
        "HRANITEL_AGENT_LOG_DIR": os.path.join(runtime, "logs"),
        "HRANITEL_PAGES_DB": os.path.join(runtime, "pages", "pages.db"),
        "HRANITEL_SOCKET": os.path.join(runtime, "pulse.sock"),
        "HRANITEL_SOUNDS_DIR": os.path.abspath(
            os.path.join(CORE, "..", "sounds")),
        # стенд НЕ поднимает демона: звуки играем напрямую
        "HRANITEL_EVENING_BIN": "/bin/true",
        "HRANITEL_DRY_RUN": "1",
        "HRANITEL_WIPE_DRY": "1",
    })
    if gap_s is not None:
        os.environ["HRANITEL_TRAIN_GAP_S"] = str(gap_s)
    if CORE not in sys.path:
        sys.path.insert(0, CORE)
    if verbose:
        print(f"Песочница стенда: {runtime}")
        print(f"Конфиг: {stand_conf_path()} (источник: {src})")
        if not conf_has_api(conf_text):
            print("ВНИМАНИЕ: в конфиге нет ключей API — судья будет "
                  "локальным по числам, ИИ не ответит.")
            print(f"Впиши api1_base/api1_key/api1_models в "
                  f"{stand_conf_path()} и перезапусти стенд.")
    return runtime


def seed_state(year_days_ago=9, xp=2000, appeals_used=0):
    """Год начат N дней назад, цикл 4+1, XP на счету."""
    import common
    start = (datetime.now() - timedelta(days=year_days_ago)).date()
    st = {
        "year_start": str(start),
        "cycle_anchor": str(start),
        "anchor_log": [{"from": str(start), "anchor": str(start)}],
        "work_days": 4, "rest_days": 1,
        "loss_budget_minutes": 45,
        "xp": xp,
        "appeals_quota": 2, "appeals_used": appeals_used,
        "appeals_log": [],
        "vacations_total": 0, "vacations_used": 0,
    }
    with open(common.STATE_PATH, "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False, indent=1)
    return st


def seed_pulse_day(date, events):
    """Записать журнал Пульса за дату: (сек_от_полуночи, тип, поля)."""
    import common
    base = datetime.strptime(date, "%Y-%m-%d")
    lines = []
    for sec, etype, payload in events:
        t = base + timedelta(seconds=sec)
        ev = {"type": etype, "wall": t.isoformat(),
              "mono": sec + 123456.0}
        ev.update(payload or {})
        lines.append(json.dumps(ev, ensure_ascii=False))
    with open(common.PULSE_LOG, "a", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


def seed_pages_db(pages, marks):
    """База страниц + метки сайтов (как писал бы приёмник расширения)."""
    import common
    con = sqlite3.connect(common.PAGES_DB)
    con.execute("""CREATE TABLE IF NOT EXISTS pages(
        id INTEGER PRIMARY KEY, ts TEXT NOT NULL, url TEXT NOT NULL,
        title TEXT, text TEXT, incognito INTEGER DEFAULT 0)""")
    con.execute("""CREATE TABLE IF NOT EXISTS site_marks(
        id INTEGER PRIMARY KEY, host TEXT NOT NULL,
        section TEXT NOT NULL DEFAULT '', useful INTEGER NOT NULL,
        source TEXT NOT NULL DEFAULT 'captcha',
        first_ts TEXT NOT NULL, last_ts TEXT NOT NULL)""")
    for p in pages:
        con.execute("INSERT INTO pages(ts, url, title, text, incognito)"
                    " VALUES (?,?,?,?,?)",
                    (p.get("ts"), p.get("url"), p.get("title"),
                     p.get("text"), 1 if p.get("incognito") else 0))
    for host, useful in marks:
        now = time.strftime("%Y-%m-%dT%H:%M:%S")
        con.execute(
            "INSERT INTO site_marks(host, section, useful, source,"
            " first_ts, last_ts) VALUES (?,?,?,?,?,?)",
            (host, "", 1 if useful else 0, "captcha", now, now))
    con.commit()
    con.close()


def play_signal(name):
    """Сыграть боевой сигнал напрямую (стенд звука/апелляции).

    Возвращает (ok, err) — честный результат paplay.
    """
    import sound
    path = sound.file_path(name)
    if not path or not os.path.isfile(path):
        return False, f"нет файла {path}"
    return sound._paplay(path, timeout=12)


def hr(sec):
    """Секунды → «ЧЧч ММм»."""
    m = sec // 60
    return f"{m // 60}ч {m % 60:02d}м" if m >= 60 else f"{m}м"


def ask_confirm(prompt):
    """Спросить подтверждение (Enter) — стенды лезут в платный API.

    HRANITEL_STAND_YES=1 (тесты) — без вопросов.
    """
    if os.environ.get("HRANITEL_STAND_YES") == "1":
        return
    try:
        input(f"\n{prompt} [Enter — продолжить, Ctrl+C — выход] ")
    except (EOFError, KeyboardInterrupt):
        print("\nОтменено.")
        sys.exit(0)
