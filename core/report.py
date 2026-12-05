#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Сборка отчёта дня: ~/журнал/ГГГГ-ММ-ДД.md и .json.

Все числа считает этот скрипт; ИИ получает готовые метрики.
Источники (каждый опционален — сбой одного не роняет отчёт):
  1. Журнал Пульса (работа/перерывы/потери/капчи/переводы часов)
  2. ActivityWatch (окна, AFK, сайты) через REST localhost:5600
  3. Приёмник страниц (SQLite: url, заголовок, текст 1500 символов)
  4. История bash с метками времени
  5. IPython/Jupyter history.sqlite
  6. git log по всем репозиториям в папке проектов
  7. Изменённые файлы за сутки (снимок)
  8. Системный журнал: входы, сон, крышка, смена времени
  9. Целостность времени: chrony, HTTP Date

v1.2.2 — правки по повторному ревью Критика:
  - ausearch: диапазон обрезан концом суток (-te; раньше был открытый
    «от -ts и до сих пор»: пересборка старого отчёта цепляла переводы
    часов ДРУГИХ дней — ложный FAIL);
  - недоступный ausearch ≠ «переводов нет»: статус UNKNOWN (None),
    судья не FAILит день за непроверенное;
  - аудит телеметрии ПО-ВОТЧЕРАМ (окна / AFK / сайты отдельно;
    отсутствие расширения ≠ «браузер не открывался»);
  - collect_files: исключены .venv/venv/build/dist/кэши.

Сборка (v1.14.0): collect_pulse → collect_aw → collect_pages →
collect_bash / collect_ipython → collect_git / collect_files →
collect_system → collect_time_integrity → build() → ~/журнал/дата.json
(метрики + страницы; читает судья) и .md (render_md — человеку).
Инварианты:
  - все числа считает скрипт; ИИ получает готовые метрики;
  - каждый источник опционален: сбой глушится на месте, вечер жив;
  - «источник мёртв» ≠ «активности не было» — аудит телеметрии
    различает недоступность и пустоту (warnings / notes);
  - ausearch недоступен → audit_time_change_lines = None (UNKNOWN),
    «не проверено» и «нарушений нет» — разные вещи;
  - записи .json/.md атомарны (save_text); при пересборке .md хвост
    судьи/разбора/апелляции сохраняется.
Взаимодействует: daylog (replay_day), cycle (типы дней), rules,
common (конфиг, пути, границы суток), logs; результат читают judge, UI.
"""
import json
import os
import re
import sqlite3
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common
import logs
import rules as rules_mod
from common import (day_str, expand, human, JOURNAL_DIR, load_conf,
                    local_day_bounds, PAGES_DB, PULSE_LOG, read_events,
                    save_text, STATE_PATH, load_json, student_home)
import cycle as cal
from daylog import replay_day


def sh(cmd, timeout=10):
    """Внешняя команда: stdout при rc=0, иначе пустая строка.

    Сбой фиксируется в журнале (source_failed/source_error) —
    телеметрия-аудит вечера увидит источник пустым.
    """
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=timeout, text=True)
        if r.returncode != 0:
            # v1.7.0 (ревью 3): источник не «молчит», а ОТКАЗАЛ —
            # видно в логе (телеметрия-аудит покажет его пустым в отчёте)
            logs.dbg("report", "source_failed", cmd=cmd[0],
                     rc=r.returncode, err=(r.stderr or "")[:80])
        return r.stdout if r.returncode == 0 else ""
    except Exception as e:
        logs.dbg("report", "source_error", cmd=cmd[0], err=str(e)[:80])
        return ""


def sh_rc(cmd, timeout=10):
    """Команда с кодом возврата: (rc, stdout). rc=None — не запустилась.

    v1.2.2 (баг №7): «пустой вывод» и «не смог выполнить» — разные
    вещи для системы наказаний: пусто = проверено и нарушений нет,
    None = НЕ ПРОВЕРЕНО (дальше статус UNKNOWN, а не «ноль»).
    """
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=timeout,
                           text=True)
        return r.returncode, r.stdout or ""
    except Exception:
        return None, ""


# ------------------------------------------------------------------ Пульс

def collect_pulse(date_s):
    """Метрики смены Пульса за дату — главный источник чисел отчёта.

    replay_day пересобирает день из журнала событий (незакрытая смена
    закрывается полночью), события капч/плашек считаются по журналу
    напрямую. Даёт work/break/loss_s, причины потерь, статистику капч,
    предсказания, переводы часов, неполезные сайты и приложения.
    """
    # отчёт — исторический взгляд: незакрытый день закрывается полночью
    day = replay_day(date_s, close_open=True)
    events = read_events(PULSE_LOG, day_prefix=date_s)
    shown = [e for e in events if e["type"] == "captcha_shown"]
    captcha_stats = {
        "shown": len(shown),
        "ok": sum(1 for e in events if e["type"] == "captcha_ok"),
        "fail": sum(1 for e in events if e["type"] == "captcha_fail"),
        # v1.6.0 (П1): проверок «по тишины» и внезапных — раздельно
        "idle_shown": sum(1 for e in shown if e.get("kind") == "idle"),
        "sudden_shown": sum(1 for e in shown if e.get("kind") == "sudden"),
        # прощено кнопкой: тишина, подтверждённая присутствием
        "forgiven_min": round(sum(
            ent.get("charged", 0) for ent in day.get("afk_refundable", [])
            if ent.get("refunded")) / 60),
    }
    breaks = [e for e in events if e["type"] == "break_start"]
    # v1.5.0: предугадания штрафа за день — вечер и судья видят,
    # что система предупреждала и когда
    predicts = [{"ts": e.get("wall", ""), "level": e.get("level")}
                for e in events if e.get("type") == "predict"]
    return {
        "kind": day["kind"], "state": day["state"],
        # v1.7.0 (баг №9): тип дня, зафиксированный в момент старта
        "start_day_type": day.get("start_day_type"),
        "work_s": round(day["work_s"]),
        "break_s": round(day["break_s"]),
        "loss_s": round(day["loss_s"]),
        "loss_reasons": {k: round(v) for k, v in day["loss_reasons"].items()},
        "breaks_count": len(breaks),
        "captcha": captcha_stats,
        "clock_jumps": day["clock_jumps"],
        "closed_by": day["closed_by"],
        "predicts": predicts,
        # v1.8.0: неполезные сайты — секунды и разбивка (списание из
        # зачёта; судья и вечерний журнал видят контекст)
        "unuseful_s": round(day.get("unuseful_s", 0)),
        "unuseful_hosts": {h: round(s) for h, s in
                           (day.get("unuseful_hosts") or {}).items()},
        # v1.12.0: приложения — фокус на одобренных (время = работа)
        # и факты плашек/ответов (за день)
        "app_ok_s": round(day.get("app_ok_s", 0)),
        "app_ok_hosts": {h: round(s) for h, s in
                         (day.get("app_ok_hosts") or {}).items()},
        "app_gates": {
            "shown": sum(1 for e in events
                         if e["type"] == "app_gate_shown"),
            "approved": sum(1 for e in events
                             if e["type"] == "app_approved"),
            "denied": sum(1 for e in events
                           if e["type"] == "app_denied"),
        },
        # v1.7.0 (баг №13): работа без наблюдения агента — не зачтена
        "unverified_s": round(day.get("unverified_s", 0)),
    }


# ---------------------------------------------------------- ActivityWatch

def _aw_wait_ready(max_wait_s=None):
    """Дождаться ActivityWatch перед вечерним отчётом (v1.14.3, баг №5).

    Таймер вечера Persistent=true: если машина стояла в 23:30, отчёт
    строится при первом включении — когда пользовательские службы
    (hranitel-aw) ещё поднимаются. Пробуем /api/0/buckets до N секунд
    (по умолчанию 45; HRANITEL_AW_WAIT_S=0 — выключить). Ждём ТОЛЬКО
    в вечерней службе (env HRANITEL_EVENING_SERVICE=1) — интерактивный
    «Вечерний отчёт» из Web UI не должен вешать кнопку на 45 с.
    """
    if os.environ.get("HRANITEL_EMULATION") == "1" \
            or os.environ.get("HRANITEL_EVENING_SERVICE") != "1":
        return False
    try:
        max_wait_s = float(max_wait_s if max_wait_s is not None
                           else os.environ.get("HRANITEL_AW_WAIT_S", 45))
    except (TypeError, ValueError):
        max_wait_s = 45.0
    deadline = time.time() + max(0.0, max_wait_s)
    while time.time() < deadline:
        if aw_get("/api/0/buckets/") is not None:
            return True
        time.sleep(3)
    return False


def aw_get(path):
    """GET к REST ActivityWatch (таймаут 5 с); None — сервер недоступен."""
    # v1.8.2: localhost в WSL может резолвиться только в ::1, а сервер
    # ActivityWatch слушает 127.0.0.1 — пробуем и числовой адрес.
    bases = [common.AW_URL]
    if "localhost" in common.AW_URL:
        bases.append(common.AW_URL.replace("localhost", "127.0.0.1"))
    for base in bases:
        try:
            with urllib.request.urlopen(base + path, timeout=5) as r:
                return json.loads(r.read().decode())
        except Exception:
            continue
    return None


def collect_aw(date_s):
    """Окна + AFK + сайты + нажатия за МЕСТНЫЕ сутки (v1.2.1, баг №4).

    v1.2.2 (баг №6): отдельно возвращается, КАКИЕ вотчеры вообще
    присылали события и какие присутствуют — «источник мёртв» и
    «активности не было» больше не смешиваются.
    """
    day_start, day_end = local_day_bounds(date_s)
    raw = aw_get("/api/0/buckets/")
    reachable = raw is not None          # None = сервер/REST недоступны
    buckets = raw or {}
    # какие типы вотчеров есть среди корзин (по типу корзины)
    watchers_present = {"окна": False, "afk": False, "сайты": False}
    for bid, meta in buckets.items():
        btype = (meta or {}).get("type", "")
        if btype == "currentwindow":
            watchers_present["окна"] = True
        elif btype == "afkstatus":
            watchers_present["afk"] = True
        elif btype == "web.tab.current":
            watchers_present["сайты"] = True
    win_events, afk_events, web_events, input_events = [], [], [], []
    for bid, meta in buckets.items():
        if not bid:
            continue
        btype = (meta or {}).get("type", "")
        # события одной корзины за МЕСТНЫЕ сутки [start, end);
        # потолок — 20000 событий на корзину
        qs = (f"?start={urllib.parse.quote(day_start)}"
              f"&end={urllib.parse.quote(day_end)}&limit=20000")
        evs = aw_get(f"/api/0/buckets/{bid}/events{qs}") or []
        if btype == "currentwindow":
            win_events += [e for e in evs
                           if (e.get("data") or {}).get("app") not in (None, "unknown")]
        elif btype == "afkstatus":
            afk_events += evs
        elif btype == "web.tab.current":
            web_events += evs
        elif btype == "input" or bid.startswith("aw-watcher-input"):
            input_events += evs

    # периоды «не AFK»: epoch-float + слияние + бисект (v1.7.0, п.21).
    # Раньше на КАЖДОЕ из ~20000 событий AW перебирались ВСЕ интервалы
    # присутствия (квадрат) — вечер года собирался минутами. Теперь:
    # интервалы сливаются один раз, поиск — бисектом по началу.
    _raw_afk = []
    for e in afk_events:
        if (e.get("data") or {}).get("status") != "not-afk":
            continue
        try:
            a = datetime.fromisoformat(e["timestamp"]).timestamp()
        except (KeyError, ValueError):
            continue
        _raw_afk.append((a, a + float(e.get("duration", 0) or 0)))
    _raw_afk.sort()
    not_afk = []
    for a, b in _raw_afk:
        if not_afk and a <= not_afk[-1][1]:
            not_afk[-1][1] = max(not_afk[-1][1], b)
        else:
            not_afk.append([a, b])
    # начала слитых интервалов — отдельный массив для бисекта
    _starts = [iv[0] for iv in not_afk]

    def overlap_not_afk(ts, dur):
        """Секунды пересечения [ts, ts+dur] с периодами присутствия.

        v1.2.1 (баг №9): время считается ПЕРЕСЕЧЕНИЕМ с не-AFK, а не
        по точке старта события — раньше приложение, стартовавшее при
        человеке и тянувшееся после его ухода, засчитывалось целиком.
        v1.7.0: бисект по слитым интервалам — O(log N) на событие.
        """
        if not dur or not not_afk:
            return 0.0
        import bisect
        t0 = ts.timestamp()
        t1 = t0 + float(dur)
        total = 0.0
        # первый интервал, чей конец может пересекать t0
        i = max(0, bisect.bisect_right(_starts, t0) - 1)
        for a, b in not_afk[i:]:
            if a >= t1:
                break
            lo, hi = max(t0, a), min(t1, b)
            if hi > lo:
                total += hi - lo
        return total

    # окна: считаем время ПЕРЕСЕЧЕНИЯ события с присутствием человека
    app_time = {}
    for e in win_events:
        d = e.get("data") or {}
        dur = e.get("duration", 0)
        try:
            ts = datetime.fromisoformat(e["timestamp"])
        except (KeyError, ValueError):
            continue
        if dur:
            secs = overlap_not_afk(ts, dur)
            if secs > 0:
                app_time[d.get("app", "?")] = \
                    app_time.get(d.get("app", "?"), 0) + secs
    top_apps = sorted(app_time.items(), key=lambda x: -x[1])[:10]

    # сайты: домены и заголовки — тоже только время присутствия (баг №9)
    dom_time, dom_titles = {}, {}
    for e in web_events:
        d = e.get("data") or {}
        url = d.get("url") or ""
        if not url:
            continue
        dom = urllib.parse.urlsplit(url).netloc
        try:
            ts = datetime.fromisoformat(e["timestamp"])
        except (KeyError, ValueError):
            continue
        dur = e.get("duration", 0)
        secs = overlap_not_afk(ts, dur)
        if secs > 0:
            dom_time[dom] = dom_time.get(dom, 0) + secs
            if d.get("title"):
                dom_titles.setdefault(dom, d["title"])
    top_domains = sorted(dom_time.items(), key=lambda x: -x[1])[:20]
    # счётчики нажатий (aw-watcher-input): суммируем по всем событиям
    keys = clicks = 0
    for e in input_events:
        d = e.get("data") or {}
        keys += int(d.get("keysPressed") or d.get("keys") or 0)
        clicks += int(d.get("mouseClicks") or d.get("clicks") or 0)
    return {
        "top_apps": [{"app": a, "seconds": round(s)} for a, s in top_apps],
        "top_domains": [{"domain": d, "seconds": round(s),
                         "title": dom_titles.get(d, "")[:120]}
                        for d, s in top_domains],
        "aw_events": len(win_events) + len(afk_events) + len(web_events),
        "keys_pressed": keys,
        "mouse_clicks": clicks,
        # v1.2.2 (баг №6): аудит ПО-ВОТЧЕРАМ — «ActivityWatch жив» по
        # одному лишь AFK-потоку раньше скрывал мёртвые окна/сайты
        "aw_watchers": {
            "окна": len(win_events),
            "afk": len(afk_events),
            "сайты": len(web_events),
        },
        "aw_watchers_present": watchers_present,
        "aw_reachable": reachable,
    }


# ----------------------------------------------------------------- страницы

def collect_pages(date_s):
    """Страницы за дату из SQLite приёмника (mode=ro, без записи).

    Диапазон [датаT00:00, дата+1 T00:00) идёт по индексу idx_pages_ts;
    текст уже обрезан приёмником до 1500 символов при записи.
    """
    if not os.path.exists(PAGES_DB):
        return []
    try:
        con = sqlite3.connect(f"file:{PAGES_DB}?mode=ro", uri=True)
        # v1.7.0 (ревью 3): диапазон вместо substr(ts,1,10)=? — сравнение
        # по префиксу не использовало индекс idx_pages_ts и сканировало
        # всю таблицу (год страниц) на каждый отчёт; ts хранится как
        # 'ГГГГ-ММ-ДДTЧЧ:ММ:СС', диапазон [дата, дата+1) берёт индекс
        nxt = (datetime.strptime(date_s, "%Y-%m-%d")
               + timedelta(days=1)).strftime("%Y-%m-%d")
        cur = con.execute(
            "SELECT url, title, substr(text,1,1500), ts, incognito "
            "FROM pages WHERE ts >= ? AND ts < ? ORDER BY ts",
            (date_s + "T00:00:00", nxt + "T00:00:00"))
        rows = [{"url": r[0], "title": (r[1] or "")[:120],
                 "text": r[2] or "", "ts": r[3],
                 "incognito": bool(r[4])} for r in cur.fetchall()]
        con.close()
        return rows
    except sqlite3.Error:
        return []


# ---------------------------------------------------------------- терминал

def collect_bash(date_s):
    """Команды bash за дату из ~/.bash_history ученика.

    Формат history с метками времени: строка «#<epoch>» перед
    командой; команды без метки дате не атрибутируются и
    пропускаются. Возвращает счёт и первые 15 примеров.
    """
    # v1.2.1 (баг №2): история — ученика, не процесса-службы (root)
    hist = os.path.join(student_home(), ".bash_history")
    out = []
    try:
        with open(hist, "r", encoding="utf-8", errors="replace") as f:
            lines = f.readlines()
    except OSError:
        return {"count": 0, "examples": []}
    ts = None
    for ln in lines:
        if ln.startswith("#") and ln[1:].strip().isdigit():
            ts = int(ln[1:].strip())
            continue
        if ts and ln.strip():
            local = datetime.fromtimestamp(ts).strftime("%Y-%m-%d")
            if local == date_s:
                out.append(ln.strip())
            ts = None
    examples = out[:15] if out else []
    return {"count": len(out), "examples": examples}


def collect_ipython(date_s):
    """Число команд IPython/Jupyter за дату (history.sqlite, mode=ro)."""
    # v1.2.1 (баг №2): история IPython — ученика, не процесса
    p = os.path.join(student_home(),
                     ".ipython/profile_default/history.sqlite")
    if not os.path.exists(p):
        return {"count": 0}
    try:
        con = sqlite3.connect(f"file:{p}?mode=ro", uri=True)
        rows = con.execute(
            "SELECT s.start, h.source FROM history h JOIN sessions s "
            "ON h.session=s.session").fetchall()
        con.close()
        n = sum(1 for start, _ in rows
                if datetime.fromtimestamp(start).strftime("%Y-%m-%d") == date_s)
        return {"count": n}
    except sqlite3.Error:
        return {"count": 0}


# -------------------------------------------------------------- git и файлы

def collect_git(date_s, projects_dir):
    """Коммиты за дату по всем репозиториям в папке проектов.

    os.walk ищет каталоги с .git (не более 50; внутрь репо не
    спускаемся, мусорные каталоги отсечены); коммиты — git log --all
    за сутки. В отчёт — счёт, до 30 коммитов, список репозиториев.
    """
    repos = []
    root = expand(projects_dir)
    if not os.path.isdir(root):
        return {"commits": 0, "repos": []}
    since = f"{date_s} 00:00"
    until = f"{date_s} 23:59:59"
    for dirpath, dirnames, _ in os.walk(root):
        if ".git" in dirnames:
            repos.append(dirpath)
            dirnames[:] = []          # не спускаемся внутрь репо
        else:
            dirnames[:] = [d for d in dirnames
                           if d not in (".git", "node_modules", ".venv",
                                        "__pycache__")]
        if len(repos) > 50:
            break
    commits = []
    for r in repos:
        outp = sh(["git", "-C", r, "log", "--all", "--no-merges",
                   f"--since={since}", f"--until={until}",
                   "--pretty=format:%aI|%s"], timeout=10)
        for line in outp.splitlines():
            if "|" in line:
                when, subj = line.split("|", 1)
                commits.append({"repo": os.path.basename(r),
                                "when": when, "subject": subj[:100]})
    return {"commits": len(commits), "list": commits[:30],
            "repos": [os.path.basename(r) for r in repos]}


def collect_files(date_s, projects_dir):
    """Изменённые за сутки файлы проектов — снимок find -newermt.

    Каталоги-мусор (.venv, node_modules, кэши, …) исключены из
    выборки. Возвращается счёт и выборка до 40 имён.
    """
    root = expand(projects_dir)
    if not os.path.isdir(root):
        # v1.2.1: словарь, а не [] — раньше report.build() падал с
        # TypeError на files["changed"] и вечер умирал до вердикта
        return {"changed": 0, "sample": []}
    # v1.2.2 (баг №13): .venv/venv/build/dist/кэши не считаются
    # «изменёнными файлами» ученика — сотни ложных строк в отчёте
    skip = (".git", "node_modules", "__pycache__", ".venv", "venv",
            "build", "dist", ".cache", ".pytest_cache", ".mypy_cache",
            ".tox", "target", "htmlcov", ".gradle")
    args = ["find", root, "-type", "f", "-newermt", f"{date_s} 00:00",
            "!", "-newermt", f"{date_s} 23:59:59"]
    for d in skip:
        args += ["-not", "-path", f"*/{d}/*"]
    outp = sh(args, timeout=30)
    files = [f.replace(root + "/", "") for f in outp.splitlines() if f]
    return {"changed": len(files), "sample": files[:40]}


# ------------------------------------------------------------- система/время

def collect_system(date_s):
    """Системные факты суток из journalctl — счётчики по regexp:
    засыпания, крышка, входы в систему, смена времени."""
    since, until = f"{date_s} 00:00", f"{date_s} 23:59:59"
    journal = sh(["journalctl", "--since", since, "--until", until,
                  "--no-pager", "-q"], timeout=30)
    def count(pat):
        return len(re.findall(pat, journal, re.M))
    return {
        "suspend_count": count(r"PM: suspend entry|Suspending system"),
        "lid_events": count(r"Lid (closed|opened)"),
        "time_changed": count(r"Time has been changed"),
        "logins": count(r"New session|session opened"),
    }


def collect_time_integrity(date_s=None):
    """chrony + сверка с HTTP Date + auditd (по дате отчёта).

    v1.2.2 (баги №4 и №7):
      - ausearch ограничен КОНЦОМ отчётных суток (-te): раньше выборка
        шла «от начала дня и до сих пор», и пересборка старого отчёта
        цепляла переводы часов, случившиеся в ПОСЛЕДУЮЩИЕ дни —
        ложный FAIL за чужой перевод часов;
      - недоступный ausearch даёт audit_time_change_lines = None
        (UNKNOWN), а не «ноль нарушений»: для системы наказаний
        «не проверили» и «проверили — нарушений нет» — разные вещи.
        rc=1 отдельно не считается ошибкой: многие версии ausearch
        возвращают его при пустой выборке.
    """
    # три независимых источника о часах: chrony (синхронизация),
    # HTTP Date (расхождение локальных часов с внешним сервером) и
    # auditd (факт смены времени за эти сутки, ausearch -k time-change)
    out = {}
    tr = sh(["chronyc", "tracking"])
    m = re.search(r"System time\s*:\s*(.+)", tr)
    out["chrony_system_time"] = m.group(1).strip() if m else "недоступно"
    leap = re.search(r"Leap status\s*:\s*(.+)", tr)
    out["chrony_leap"] = leap.group(1).strip() if leap else ""
    # HTTP Date — независимая сверка
    try:
        req = urllib.request.Request("https://example.com", method="HEAD")
        with urllib.request.urlopen(req, timeout=8) as r:
            server = r.headers.get("Date")
        from email.utils import parsedate_to_datetime
        srv = parsedate_to_datetime(server).astimezone(timezone.utc)
        local = datetime.now(timezone.utc)
        out["http_date_diff_s"] = round(abs((srv - local).total_seconds()))
    except Exception:
        out["http_date_diff_s"] = None
    # v1.2.1: ausearch по дате отчёта — раньше всегда по «сегодня»;
    # v1.2.2: дата+время НАЧАЛА и КОНЦА суток (-ts/-te) — закрытый
    # диапазон именно ЭТИХ суток
    ts = date_s or day_str()
    rc, au = sh_rc(["ausearch", "-k", "time-change",
                    "-ts", ts, "00:00:00",
                    "-te", ts, "23:59:59", "-i"], timeout=10)
    if rc is None or rc > 1:
        # ausearch отсутствует/не смог выполниться — НЕ «ноль»:
        # перевод времени за этот день НЕ ПРОВЕРЕН (UNKNOWN = None)
        out["audit_time_change_lines"] = None
    else:
        out["audit_time_change_lines"] = len(
            [l for l in au.splitlines() if l.startswith("----")])
    return out


# ------------------------------------------------------------------- сборка

def build(date_s=None):
    """Собрать отчёт дня: .json (метрики + страницы) и .md (журнал).

    Склеивает секции: Пульс (главные числа) + бюджет потерь (штрафной
    день — 0) + ActivityWatch + страницы + терминал + git + файлы +
    система + целостность времени + аудит телеметрии. Будущая дата не
    строится (кроме эмуляции); записи атомарны; хвост .md (судья,
    разбор, апелляция) при пересборке переносится в конец.
    """
    date_s = date_s or day_str()
    # v1.8.0-ревью: отчёт за будущую дату не строится — иначе вечер
    # судил несуществующий день как SKIP и списывал XP. В эмуляции даты
    # произвольные (стендовые сутки), проверку не применяем.
    if os.environ.get("HRANITEL_EMULATION") != "1" and date_s > day_str():
        print(f"Дата {date_s} в будущем — отчёт не строится.")
        return None
    conf = load_conf()
    state = load_json(STATE_PATH)
    logs.info("report", "build_start", date=date_s)

    pulse = collect_pulse(date_s)
    import punish
    try:
        d = datetime.strptime(date_s, "%Y-%m-%d").date()
        # v1.7.0 (баг №9): тип дня — КАК В МОМЕНТ старта (записан в
        # day_start ver=2), иначе по журналу якорей (задним числом не
        # переписывается); только при пустом журнале — текущий якорь
        dtype = pulse.get("start_day_type") or cal.day_type_at(state, d)
        cycle_label = cal.day_label(state, d)
    except ValueError:
        dtype = cal.WORK
        cycle_label = ""
    # день не начинался: если это выходной / отпуск / до старта года —
    # он добровольный, вердикта не будет (иначе ложный провал отдыха)
    if pulse["kind"] == "normal" and pulse["state"] == "none" \
            and dtype != cal.WORK:
        pulse["kind"] = "voluntary"
    # действующий бюджет потерь на эту дату (штрафной день = 0)
    if punish.penalty_active_for(state, date_s):
        budget_min = 0
    else:
        try:
            budget_min = int(state.get("loss_budget_minutes", 30))
        except (TypeError, ValueError):
            budget_min = 30

    _aw_wait_ready()          # v1.14.3 (баг №5): догонный вечер ждёт AW
    aw = collect_aw(date_s)
    pages = collect_pages(date_s)
    bash = collect_bash(date_s)
    ipy = collect_ipython(date_s)
    git = collect_git(date_s, conf.get("projects_dir", "~/проекты"))
    files = collect_files(date_s, conf.get("projects_dir", "~/проекты"))
    system = collect_system(date_s)
    time_int = collect_time_integrity(date_s)

    # v1.2.1 (баг №10): контроль полноты телеметрии — пустые источники
    # видны в отчёте и вердикте, а не молча дают «пустой день».
    # v1.2.2 (баг №6): аудит ПО-ВОТЧЕРАМ и разделение «источник мёртв» /
    # «активности не было»: AFK-поток в одиночку больше не выдаёт весь
    # ActivityWatch за живой; отсутствие страниц ≠ «расширение сломано»
    # (могли просто не открывать браузер).
    pulse_events = len(read_events(PULSE_LOG, day_prefix=date_s))
    aw_counts = aw.get("aw_watchers") or {}
    aw_present = aw.get("aw_watchers_present") or {}
    aw_reachable = bool(aw.get("aw_reachable"))
    pages_db_exists = os.path.exists(PAGES_DB)
    # v1.8.1-r8: контакт расширения — живость проверяется фактом
    # (пинг приёмника раз в 30 с), а не догадкой «страниц нет»
    # (жалоба 2026-12-02 «враки: браузер открыт, расширение включено»)
    ext_age = common.ext_seen_age_s()
    ext_fresh = ext_age is not None and ext_age <= 15 * 60
    telemetry = {
        "sources": {
            "Пульс (таймер дня)": pulse_events > 0,
            "ActivityWatch: окна": aw_counts.get("окна", 0) > 0,
            "ActivityWatch: AFK": aw_counts.get("afk", 0) > 0,
            "ActivityWatch: сайты": aw_counts.get("сайты", 0) > 0,
            "Расширение браузера / приёмник страниц": (
                len(pages) > 0 or ext_fresh),
        },
        "watchers_present": aw_present,
        "aw_reachable": aw_reachable,
        "pages_db": pages_db_exists,
        "ext_seen_age_s": (None if ext_age is None else int(ext_age)),
        "counts": {
            "pulse_events": pulse_events,
            "aw_watchers": aw_counts,
            "pages": len(pages),
        },
        "warnings": [],
        "notes": [],
    }
    # v1.8.1-r8: ПОЧЕМУ молчит — причина для каждого источника, а не
    # слепое «молчит — данных нет» (жалоба 2026-12-02). Пульс молчит
    # ЗАКОННО, пока год не начат — так и пишем.
    year_not_started = "не начат" in str(cycle_label or "").lower()
    reasons = {}
    if not pulse_events:
        reasons["Пульс (таймер дня)"] = (
            "год не начат — смена не запускалась, это законно"
            if year_not_started else "день не начинался")
    if not aw_reachable:
        aw_dead = ("на момент сбора отчёта ActivityWatch не отвечал "
                   "(5600) — служба hranitel-aw не поднялась после "
                   "загрузки или падает; текущее состояние — вкладка "
                   "«Диагностика»")
        for label in ("окна", "afk", "сайты"):
            reasons[f"ActivityWatch: {label}"] = aw_dead
    else:
        for label in ("окна", "afk", "сайты"):
            key = f"ActivityWatch: {label}"
            if not aw_present.get(label):
                extra = (" — расширение ActivityWatch из магазина, §4.5"
                         if label == "сайты" else "")
                reasons[key] = ("вотчер не найден — не установлен/"
                                f"не работает{extra}")
            elif aw_counts.get(label, 0) == 0:
                reasons[key] = "жив, событий не было (активности не было)"
    if ext_fresh:
        reasons["Расширение браузера / приёмник страниц"] = (
            f"живо — на связи {int(ext_age // 60)} мин назад")
    elif ext_age is not None:
        reasons["Расширение браузера / приёмник страниц"] = (
            f"последний контакт {int(ext_age // 60)} мин назад —"
            " браузер закрыт или расширение выключено (§4.1)")
    else:
        reasons["Расширение браузера / приёмник страниц"] = (
            "ни одного контакта — расширение не ставилось или"
            " выключено (§4.1)")
    telemetry["sources_detail"] = {
        k: {"ok": bool(v), "reason": reasons.get(k)}
        for k, v in telemetry["sources"].items()}
    if not pulse_events:
        # v1.8.2 (жалоба №4): до старта года молчание Пульса — НЕ
        # предупреждение для судьи (день и так NONE), а норма:
        # причина уже объяснена в панели sources_detail.
        if not year_not_started:
            telemetry["warnings"].append("телеметрия не поступала: Пульс")
    if not aw_reachable:
        telemetry["warnings"].append(
            "ActivityWatch недоступен на момент сбора отчёта (сервер/REST "
            "не отвечает) — служба hranitel-aw не поднялась после загрузки "
            "или падает; текущее состояние — вкладка «Диагностика»")
    else:
        # вотчер есть среди корзин, но событий 0 — это «нет активности»,
        # а вотчера НЕТ ВООБЩЕ — источник мёртв (разные вещи, v1.2.2)
        for label in ("окна", "afk", "сайты"):
            if not aw_present.get(label):
                telemetry["warnings"].append(
                    f"вотчер ActivityWatch «{label}» не найден "
                    "(не установлен или выключен)")
            elif aw_counts.get(label, 0) == 0:
                telemetry["notes"].append(
                    f"AW «{label}»: событий нет — вероятно, активности "
                    "не было")
    if not pages_db_exists:
        telemetry["warnings"].append(
            "расширение/приёмник страниц не писали никогда (базы нет)")
    elif not pages and not ext_fresh:
        telemetry["notes"].append(
            "страниц нет (браузер не открывался или расширение выключено)")

    # склейка секций отчёта в один словарь метрик — его читает судья
    metrics = {
        "date": date_s,
        # v1.8.1-r8: отчёт — СНЯМОК: когда собран, видно и в UI, и в .md
        # (жалоба 2026-12-02 «враки»: сняток утром — а browsing был позже)
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "cycle": cycle_label,
        "day_kind": pulse["kind"],
        "state": pulse["state"],
        "closed_by": pulse["closed_by"],
        "norm_s": rules_mod.rules()["norm_s"],
        "work_s": pulse["work_s"],
        "break_s": pulse["break_s"],
        "loss_s": pulse["loss_s"],
        "loss_reasons": pulse["loss_reasons"],
        "loss_budget_s": budget_min * 60,
        "penalty_day": punish.penalty_active_for(state, date_s),
        "breaks_count": pulse["breaks_count"],
        "captcha": pulse["captcha"],
        "predicts": pulse.get("predicts", []),
        "clock_jumps": pulse["clock_jumps"],
        "top_apps": aw["top_apps"],
        "top_domains": aw["top_domains"],
        "keys_pressed": aw.get("keys_pressed", 0),
        "mouse_clicks": aw.get("mouse_clicks", 0),
        "pages_count": len(pages),
        "bash_commands": bash["count"],
        "ipython_commands": ipy["count"],
        "git_commits": git["commits"],
        "files_changed": files["changed"],
        # v1.8.0 (баг №13): неподтверждённая работа и неполезные сайты
        "unuseful_s": pulse.get("unuseful_s", 0),
        "unuseful_hosts": pulse.get("unuseful_hosts", {}),
        # v1.12.0: приложения — время под фокусом одобренных и плашки
        "app_ok_s": pulse.get("app_ok_s", 0),
        "app_ok_hosts": pulse.get("app_ok_hosts", {}),
        "app_gates": pulse.get("app_gates", {}),
        "clean_work_s": round(max(0.0, pulse.get("work_s", 0)
                                   - pulse.get("unuseful_s", 0))),
        "unverified_s": pulse.get("unverified_s", 0),
        # v1.7.0 (баг №9): тип дня на момент старта — вердикт судит по нему
        "day_type": pulse.get("start_day_type") or dtype,
        "system": system,
        "time_integrity": time_int,
        "telemetry": telemetry,
    }

    os.makedirs(JOURNAL_DIR, exist_ok=True)
    json_path = os.path.join(JOURNAL_DIR, f"{date_s}.json")
    # v1.7.0 (ревью 3): атомарные записи — вечерние процессы не читают
    # файлы наполовину записанными
    save_text(json_path, json.dumps({"metrics": metrics, "pages": pages},
                                    ensure_ascii=False, indent=1))

    md_path = os.path.join(JOURNAL_DIR, f"{date_s}.md")
    # v1.8.0-ревью: повторная сборка отчёта (UI «Вечер» за прошлое,
    # hranitel evening <дата>) перезаписывала .md целиком и стирала
    # append-разделы судьи/апелляции. Сохраняем хвост от первого
    # служебного раздела до конца.
    old_tail = ""
    try:
        if os.path.exists(md_path):
            with open(md_path, encoding="utf-8") as f:
                old_md = f.read()
            markers = [old_md.find("\n## Вердикт судьи"),
                       old_md.find("\n## Разбор наставника"),
                       old_md.find("\n## Апелляция")]
            found = [i for i in markers if i >= 0]
            if found:
                old_tail = old_md[min(found):]
    except OSError:
        old_tail = ""
    save_text(md_path, render_md(date_s, metrics, pages, bash, git, files)
              + old_tail)
    logs.info("report", "build_done", date=date_s,
              work_s=metrics["work_s"], loss_s=metrics["loss_s"],
              pages=len(pages), predicts=len(metrics.get("predicts") or []))
    return {"json": json_path, "md": md_path, "metrics": metrics}


def render_md(date_s, m, pages, bash, git, files):
    """Человекочитаемый журнал дня (Markdown) по метрикам.

    Секции по порядку: шапка (дата, время снятка, цикл, тип дня) →
    Итоги → Полнота телеметрии → Целостность времени → Топ
    приложений → Топ сайтов → Терминал → Git → Изменённые файлы →
    Страницы. Разделы судьи/разбора/апелляции дописывает judge
    поверх этого текста (append), report их не генерирует.
    """
    L = []
    L.append(f"# Журнал дня — {date_s}\n")
    gen = m.get("generated_at") or ""
    if gen:
        L.append(f"*Отчёт собран в {gen[11:16]} — активность позже "
                 f"этого момента не учтена*\n")
    L.append(f"**Цикл:** {m['cycle']}  \n"
             f"**Тип дня:** {m['day_kind'] or 'не начат'}\n")
    L.append("## Итоги\n")
    # v1.8.0: зачёт смены — чистая работа (минус неполезные сайты)
    clean = max(0.0, m.get("work_s", 0) - (m.get("unuseful_s") or 0))
    L.append(f"- Чистая работа (зачёт): **{human(clean)}** "
             f"из нормы {human(m['norm_s'])}")
    if m.get("unuseful_s"):
        hosts = ", ".join(f"{h} ({round(s / 60)} мин)" for h, s in
                          sorted((m.get("unuseful_hosts") or {}).items(),
                                 key=lambda kv: -kv[1])[:5])
        # v1.13.0 (P3 аудита Р3): в списке теперь и хосты app:КЛАСС/
        # фокус — подпись честно называет оба источника
        L.append(f"- Списано на неполезных сайтах/приложениях: "
                 f"**{human(m['unuseful_s'])}**"
                 + (f" — {hosts}" if hosts else ""))
    # v1.12.0: приложения — время под фокусом одобренных + факты плашек
    if m.get("app_ok_s"):
        hosts = ", ".join(f"{h} ({round(s / 60)} мин)" for h, s in
                          sorted((m.get("app_ok_hosts") or {}).items(),
                                 key=lambda kv: -kv[1])[:5])
        L.append(f"- Работа в одобренных приложениях (по фокусу): "
                 f"**{human(m['app_ok_s'])}**"
                 + (f" — {hosts}" if hosts else ""))
    gates = m.get("app_gates") or {}
    if gates.get("shown"):
        L.append(f"- Плашки «Это полезное приложение?»: "
                 f"{gates.get('shown', 0)} (одобрено "
                 f"{gates.get('approved', 0)}, помечено неполезным "
                 f"{gates.get('denied', 0)})")
    L.append(f"- Всего на таймере: {human(m['work_s'])} "
             f"(перерывы {human(m['break_s'])}, {m['breaks_count']} раз)")
    L.append(f"- Потери: **{human(m['loss_s'])}** "
             f"из бюджета {human(m['loss_budget_s'])} "
             f"(отсутствие {human(m['loss_reasons'].get('afk', 0))}, "
             f"неподтверждённые проверки {human(m['loss_reasons'].get('captcha', 0))}"
             + (f", неполезные сайты {human(m['loss_reasons'].get('unuseful', 0))}"
                if (m['loss_reasons'].get('unuseful', 0) or 0) >= 60 else "")
             + ")"
             + ("  ←  ШТРАФНОЙ ДЕНЬ (люфт 0)" if m.get("penalty_day") else ""))
    cap = m["captcha"]
    L.append(f"- Проверки присутствия: по тишины {cap.get('idle_shown', 0)}, "
             f"внезапных {cap.get('sudden_shown', 0)}; подтверждено "
             f"{cap['ok']}, пропущено {cap['fail']}"
             + (f"; прощено кнопкой {cap.get('forgiven_min', 0)} мин"
                if cap.get("forgiven_min") else ""))
    # v1.7.0 (баг №13): работа без наблюдения агента
    if m.get("unverified_s"):
        L.append(f"- НЕ ПОДТВЕРЖДЕНО наблюдением агента (не зачтено): "
                 f"{human(m['unverified_s'])} — агент сеанса молчал")
    preds = m.get("predicts") or []
    if preds:
        marks = {"risk": "риск провала", "doom": "провал неизбежен",
                 "late_start": "поздний старт"}
        ptxt = ", ".join(f"{p['ts'][11:16]} — {marks.get(p['level'], p['level'])}"
                         for p in preds)
        L.append(f"- Предупреждения дня (предугадание штрафа): {ptxt}")
    L.append(f"- Команд терминала: {m['bash_commands']}; "
             f"Jupyter: {m['ipython_commands']}; "
             f"коммитов: {m['git_commits']}; "
             f"файлов изменено: {m['files_changed']}; "
             f"нажатий клавиш: {m.get('keys_pressed', 0)} "
             f"(кликов: {m.get('mouse_clicks', 0)})\n")
    if m["clock_jumps"]:
        L.append(f"**ВНИМАНИЕ: переводы часов:** {m['clock_jumps']}\n")
    tel = m.get("telemetry") or {}
    if tel:
        L.append("## Полнота телеметрии\n")
        # v1.14.3 (баг №5): это СНИМОК на момент сбора, а не live-статус —
        # раньше строка «ActivityWatch не работает» читалась как текущая
        # и противоречила вкладке «Диагностика» (догонный вечер в 03:21
        # против живого AW днём)
        L.append(f"*Снимок на {m.get('generated_at', '?')[11:16]} — состояние "
                 "источников в момент сбора отчёта; текущее — вкладка "
                 "«Диагностика».*\n")
        detail = tel.get("sources_detail") or {}
        for src, ok_src in (tel.get("sources") or {}).items():
            why = (detail.get(src) or {}).get("reason")
            if ok_src:
                L.append(f"- {src}: жив"
                         + (f" ({why})" if why else ""))
            else:
                L.append(f"- {src}: МОЛЧИТ — "
                         + (why or "данных нет"))
        # v1.2.2 (баг №6): «нет событий» ≠ «источник мёртв» — заметки
        # отдельно от предупреждений
        for note in (tel.get("notes") or []):
            L.append(f"  (~) {note}")
        for w in (tel.get("warnings") or []):
            L.append(f"  **(!) {w}**")
        L.append("")
    ti = m["time_integrity"]
    L.append("## Целостность времени\n")
    L.append(f"- chrony: {ti.get('chrony_system_time', '—')} "
             f"({ti.get('chrony_leap', '')})")
    L.append(f"- Расхождение с HTTP-временем: "
             f"{ti.get('http_date_diff_s', '—')} с")
    # v1.2.2 (баг №7): «не проверялось» честно показывается как
    # НЕИЗВЕСТНО, а не «ноль записей»
    audit = ti.get("audit_time_change_lines")
    if audit is None:
        L.append("- auditd (смена времени): НЕИЗВЕСТНО — ausearch "
                 "недоступен, перевод времени за день НЕ проверялся\n")
    else:
        L.append(f"- auditd (смена времени): {audit} записей\n")
    # потолки объёма: 10 приложений, 20 сайтов, 15 команд, 30 коммитов,
    # 40 файлов, 60 страниц — журнал остаётся читаемым
    L.append("## Топ приложений\n")
    for a in m["top_apps"][:10]:
        L.append(f"- {a['app']}: {human(a['seconds'])}")
    L.append("\n## Топ сайтов\n")
    for d in m["top_domains"][:20]:
        L.append(f"- {d['domain']}: {human(d['seconds'])} — {d['title']}")
    L.append("\n## Терминал (примеры)\n")
    for c in bash.get("examples", [])[:15]:
        L.append(f"    {c}")
    L.append("\n## Git\n")
    for c in git.get("list", [])[:30]:
        L.append(f"- [{c['repo']}] {c['when']} {c['subject']}")
    L.append("\n## Изменённые файлы (выборка)\n")
    for f_ in files.get("sample", [])[:40]:
        L.append(f"- {f_}")
    L.append("\n## Страницы за день\n")
    for p in pages[:60]:
        L.append(f"- {p['ts'][11:16]} {p['url'][:90]} — {p['title']}")
    return "\n".join(L) + "\n"


if __name__ == "__main__":
    d = sys.argv[1] if len(sys.argv) > 1 else None
    r = build(d)
    print("Отчёт:", r["md"])
    print("Метрики:", r["json"])
