#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Инициализация демонстрационного рабочего контура (.hranitel-runtime) для Web UI.

Запускается только если state.json ещё не создан, не перезаписывая живые изменения.
Все структуры данных полностью соответствуют схемам report.py, judge.py, punish.py и receiver.py.

Создаваемый контур (.hranitel-runtime):
  hranitel.conf — example-конфиг с заменой tz/projects_dir/
  windows_archive_dir/user на демо-пути;
  state/state.json — год: старт 12 дней назад, цикл 4+1,
  9 отработанных дней, 1 пропуск, 1 провал (вчерашний FAIL —
  апелляция ещё доступна);
  journal/<дата>.json|verdict.json|md — 12 дней истории, месячная
  сводка, журнал API-инцидентов;
  state/pulse.jsonl — «сегодня»: day_start 2ч18м назад, agent_seen
  каждые 4 мин, перерыв, бит неполезного vk.com минуту назад;
  pages/pages.db — SQLite (id, ts, url, title, text, incognito);
  logs/pulse|judge|receiver.log, state/shared/notifications.jsonl.

Инварианты:
  - идемпотентность: state.json существует → return False, живой
    контур не перезаписывается;
  - «сегодня» демо — полдень в местном поясе Хранителя (tz конфига).
"""
import os
import sqlite3
import sys
from datetime import datetime, timedelta, timezone

CORE_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT_SRC = os.path.abspath(os.path.join(CORE_DIR, ".."))
if CORE_DIR not in sys.path:
    sys.path.insert(0, CORE_DIR)

import common  # noqa: E402


def seed(runtime_dir):
    """Засеять демо-контур в runtime_dir; False — state.json уже есть
    (живое не трогаем)."""
    state_dir = os.path.join(runtime_dir, "state")
    journal_dir = os.path.join(runtime_dir, "journal")
    log_dir = os.path.join(runtime_dir, "logs")
    archive_dir = os.path.join(runtime_dir, "archive")
    projects_dir = os.path.join(runtime_dir, "projects")
    pages_dir = os.path.join(runtime_dir, "pages")
    for d in (state_dir, journal_dir, log_dir, archive_dir, projects_dir, pages_dir):
        os.makedirs(d, exist_ok=True)

    state_path = os.path.join(state_dir, "state.json")
    conf_path = os.path.join(runtime_dir, "hranitel.conf")

    if not os.path.exists(conf_path):
        example = os.path.join(ROOT_SRC, "config", "hranitel.conf.example")
        text = ""
        if os.path.exists(example):
            with open(example, "r", encoding="utf-8") as f:
                text = f.read()
        lines = []
        replaced = set()
        overrides = {
            "tz": "Europe/Moscow",
            "projects_dir": projects_dir,
            "windows_archive_dir": archive_dir,
            "user": "student",
            "page_text_exclude_domains": "mail.yandex.ru,online.sberbank.ru",
        }
        for ln in text.splitlines():
            s = ln.strip()
            if s and not s.startswith("#") and "=" in ln:
                k = ln.split("=", 1)[0].strip()
                if k in overrides:
                    lines.append(f"{k} = {overrides[k]}")
                    replaced.add(k)
                    continue
            lines.append(ln)
        for k, v in overrides.items():
            if k not in replaced:
                lines.append(f"{k} = {v}")
        common.save_text(conf_path, "\n".join(lines) + "\n")

    # уже засеяно или это боевая установка — живое не перезаписываем
    if os.path.exists(state_path):
        return False

    # v1.8.0-ревью: «сегодня» демо — в МЕСТНОМ поясе Хранителя, а не
    # по UTC-дате момента запуска. После 21:00 UTC (00:00 Москвы) демо
    # писало журнал на вчерашнюю дату, и test_ui_server падал на
    # trigger_check: состояние дня не находилось.
    today = common.today_utc_date()
    tz = common.tzinfo()
    if tz is not None:
        now = datetime.combine(today, datetime.min.time(), tzinfo=tz) \
            + timedelta(hours=12)
    else:
        now = datetime.combine(today, datetime.min.time()).astimezone() \
            + timedelta(hours=12)
    year_start = today - timedelta(days=12)

    state = {
        "year_start": year_start.strftime("%Y-%m-%d"),
        "cycle_anchor": year_start.strftime("%Y-%m-%d"),
        "anchor_log": [
            {
                "from": year_start.strftime("%Y-%m-%d"),
                "anchor": year_start.strftime("%Y-%m-%d"),
                "schedule": {"work_days": 4, "rest_days": 1},
            }
        ],
        "schedule": {"work_days": 4, "rest_days": 1},
        "loss_budget_minutes": 30,
        "xp_norm": 3.5,
        "xp_skip": 3.0,
        "skips_year": 1,
        "fails_year": 1,
        "worked_days_total": 9,
        "work_days_on_schedule": 8,
        "vacation_balance": 2,
        "vacation_days_taken": 0,
        "strict_work_days_left": 0,
        "penalty_work_days_left": 0,
        "penalty_active_date": None,
        "appeals_used": 0,
        "appeals_log": [],
        "punish_applied": {},
        "punish_detail": {},
    }

    # Исторические 12 дней по точной схеме report.py и judge.py
    for offset in range(12, 0, -1):
        d = today - timedelta(days=offset)
        ds = d.strftime("%Y-%m-%d")
        is_rest = (d - year_start).days % 5 == 4
        punish_obj = {"wiped": False, "actions": [], "xp_norm": 3.5, "xp_skip": 3.0}

        if is_rest:
            verdict = "NONE"
            reason = "Выходной/отпуск: вердикт не выносится."
            work_s = 0
            loss_s = 0
            break_s = 0
            state["punish_applied"][ds] = "NONE"
            api_info = {"status": "none"}
        elif offset == 1:
            # Вчерашний день — FAIL (доступен для подачи апелляции в пределах 24 ч!)
            verdict = "FAIL"
            reason = "Чистая работа 6ч 20м из 8ч (лестница доработки 80%: списано -0.40 XP)."
            work_s = 6 * 3600 + 20 * 60
            loss_s = 38 * 60
            break_s = 45 * 60
            state["punish_applied"][ds] = "FAIL"
            state["punish_detail"][ds] = {
                "verdict": "FAIL",
                "xp_delta": -0.4,
                "xp_before": 3.9,
                "ladder_pct": 80.0,
                "work_s": work_s,
            }
            punish_obj["actions"] = [
                "-0.4 XP нормы (лестница доработки: 6.33 ч чистой работы — 80 % штрафа)",
                "звук выключен на 24 ч; завтра штрафной день (люфт 0, капча чаще и жёстче)",
            ]
            api_info = {"status": "ok", "endpoint": "https://api.z.ai/api/paas/v4", "model": "glm-4.5-flash"}
        elif offset == 7:
            verdict = "SKIP"
            reason = "Рабочий день не начинался: полный пропуск (-1.0 XP пропусков)."
            work_s = 0
            loss_s = 0
            break_s = 0
            state["punish_applied"][ds] = "SKIP"
            punish_obj["actions"] = [
                "-1.0 XP пропусков (пропуск №1 за год)",
                "звук выключен на 24 ч",
            ]
            api_info = {"status": "skip"}
        else:
            verdict = "PASS"
            reason = "Норма выполнена: 8ч+ чистой работы, потери в пределах люфта."
            work_s = 8 * 3600 + (offset % 3) * 14 * 60
            loss_s = (offset % 4) * 6 * 60
            break_s = 35 * 60
            state["punish_applied"][ds] = "PASS"
            api_info = {"status": "ok", "endpoint": "https://api.z.ai/api/paas/v4", "model": "glm-4.5-flash"}

        pages_list = [
            {
                "url": "https://stepik.org/lesson/1245",
                "title": "Алгоритмы на графах — Stepik",
                "text": "Поиск в глубину и кратчайшие пути в ориентированных графах.",
                "ts": f"{ds}T11:20:00+00:00",
                "incognito": False,
            },
            {
                "url": "https://docs.python.org/3/library/asyncio.html",
                "title": "asyncio — Asynchronous I/O",
                "text": "Документация по асинхронному циклу событий Python.",
                "ts": f"{ds}T14:45:00+00:00",
                "incognito": False,
            },
        ] if work_s else []

        report_obj = {
            "metrics": {
                "date": ds,
                "cycle": "Выходной" if is_rest else f"Рабочий день {((d - year_start).days % 5) + 1} из 4",
                "day_kind": "voluntary" if is_rest else "normal",
                "state": "closed" if work_s else "none",
                "closed_by": "user" if work_s else None,
                "norm_s": 8 * 3600,
                "work_s": work_s,
                "break_s": break_s,
                "loss_s": loss_s,
                "loss_reasons": {
                    "afk": round(loss_s * 0.7) if loss_s else 0,
                    "captcha": round(loss_s * 0.3) if loss_s else 0,
                },
                "loss_budget_s": 30 * 60,
                "penalty_day": False,
                "breaks_count": 2 if work_s else 0,
                "captcha": {
                    "idle_shown": 1 if work_s else 0,
                    "sudden_shown": 1 if verdict == "PASS" else 0,
                    "ok": 2 if verdict == "PASS" else (1 if work_s else 0),
                    "fail": 1 if verdict == "FAIL" else 0,
                    "forgiven_min": 4 if verdict == "PASS" else 0,
                },
                "predicts": (
                    [{"ts": f"{ds}T18:10:00+00:00", "level": "risk"}]
                    if verdict == "FAIL" else []
                ),
                "clock_jumps": [],
                "top_apps": [
                    {"app": "code", "seconds": round(work_s * 0.48)},
                    {"app": "yandex-browser", "seconds": round(work_s * 0.34)},
                    {"app": "xfce4-terminal", "seconds": round(work_s * 0.18)},
                ] if work_s else [],
                "top_domains": [
                    {"domain": "stepik.org", "seconds": round(work_s * 0.22), "title": "Алгоритмы на графах — Stepik"},
                    {"domain": "docs.python.org", "seconds": round(work_s * 0.14), "title": "asyncio — Asynchronous I/O"},
                    {"domain": "github.com", "seconds": round(work_s * 0.12), "title": "Репозиторий учебных проектов"},
                ] if work_s else [],
                "keys_pressed": 4820 if work_s else 0,
                "mouse_clicks": 1140 if work_s else 0,
                "pages_count": len(pages_list),
                "bash_commands": 42 if work_s else 0,
                "ipython_commands": 9 if work_s else 0,
                "git_commits": 3 if verdict == "PASS" else (1 if work_s else 0),
                "files_changed": 7 if work_s else 0,
                "unuseful_s": 0 if verdict == "PASS" else (900 if work_s else 0),
                "unuseful_hosts": {} if verdict == "PASS" else ({"vk.com/feed": 900} if work_s else {}),
                "unverified_s": 0,
                "day_type": "rest" if is_rest else "work",
                "system": {
                    "suspend_count": 0,
                    "lid_events": 0,
                    "time_changed": 0,
                    "logins": 1 if work_s else 0,
                },
                "time_integrity": {
                    "chrony_system_time": "0.000120 seconds fast of NTP time",
                    "chrony_leap": "Normal",
                    "http_date_diff_s": 0,
                    "audit_time_change_lines": 0,
                },
                "telemetry": {
                    "sources": {
                        "Пульс (таймер дня)": bool(work_s),
                        "ActivityWatch: окна": bool(work_s),
                        "ActivityWatch: AFK": bool(work_s),
                        "ActivityWatch: сайты": bool(work_s),
                        "Расширение браузера / приёмник страниц": bool(pages_list),
                    },
                    "watchers_present": {"окна": bool(work_s), "afk": bool(work_s), "сайты": bool(work_s)},
                    "aw_reachable": bool(work_s),
                    "pages_db": True,
                    "counts": {
                        "pulse_events": 24 if work_s else 0,
                        "aw_watchers": {"окна": 140 if work_s else 0, "afk": 48 if work_s else 0, "сайты": 95 if work_s else 0},
                        "pages": len(pages_list),
                    },
                    "warnings": [] if work_s else (["телеметрия не поступала: Пульс"] if verdict == "SKIP" else []),
                    "notes": [],
                },
            },
            "pages": pages_list,
        }
        common.save_json(os.path.join(journal_dir, f"{ds}.json"), report_obj)
        common.save_json(os.path.join(journal_dir, f"{ds}.verdict.json"), {
            "date": ds,
            "verdict": verdict,
            "reason": reason,
            "ts": (now - timedelta(days=offset)).replace(hour=23, minute=30).isoformat(),
            "punishment": punish_obj,
            "api": api_info,
        })
        md_text = (
            f"# Журнал дня — {ds}\n\n"
            f"- Вердикт: {verdict} — {reason}\n"
            f"- Чистая работа: {work_s // 3600}ч {(work_s % 3600) // 60}м\n"
            f"- Перерывы: {break_s // 60}м, потери: {loss_s // 60}м\n"
            f"- Активность: {report_obj['metrics']['git_commits']} коммитов, "
            f"{report_obj['metrics']['bash_commands']} команд bash\n"
        )
        common.save_text(os.path.join(journal_dir, f"{ds}.md"), md_text)

    common.save_json(state_path, state)

    # Сегодняшний живой журнал pulse.jsonl: старт 2ч 18м назад + регулярный agent_seen + бит неполезного сайта
    pulse_log = os.path.join(state_dir, "pulse.jsonl")
    t_start = now - timedelta(hours=2, minutes=18)
    t_break = now - timedelta(hours=1, minutes=5)
    t_back = now - timedelta(minutes=52)
    t_unuseful = now - timedelta(minutes=1)

    def mono_at(ts):
        """Монотонная метка события: условные 100.0 + секунды от старта."""
        return round(100.0 + (ts - t_start).total_seconds(), 2)

    # сцена «сегодня»: старт дня → серия agent_seen → перерыв →
    # возвращение → свежий бит неполезного сайта
    events = [
        {"type": "day_start", "kind": "normal", "ver": 2, "day_type": "work",
         "wall": t_start.isoformat(), "mono": mono_at(t_start)},
    ]
    # сердцебиения агента каждые 4 минуты между событиями сцены
    cur = t_start + timedelta(seconds=5)
    while cur < t_break:
        events.append({"type": "agent_seen", "wall": cur.isoformat(), "mono": mono_at(cur)})
        cur += timedelta(minutes=4)
    events.append({"type": "agent_seen", "wall": t_break.isoformat(), "mono": mono_at(t_break)})
    events.append({"type": "break_start", "wall": t_break.isoformat(), "mono": mono_at(t_break) + 1.0})
    events.append({"type": "break_end", "wall": t_back.isoformat(), "mono": mono_at(t_back)})
    cur = t_back + timedelta(seconds=5)
    while cur < t_unuseful:
        events.append({"type": "agent_seen", "wall": cur.isoformat(), "mono": mono_at(cur)})
        cur += timedelta(minutes=4)
    events.append({"type": "agent_seen", "wall": t_unuseful.isoformat(), "mono": mono_at(t_unuseful)})
    for ev in events:
        common.append_event(pulse_log, ev)

    # Сводка периода
    common.save_text(
        os.path.join(journal_dir, f"сводка-{today.strftime('%Y-%m')}.md"),
        f"# Сводка за месяц ({today.strftime('%Y-%m')})\n\n"
        f"- Отработано дней: 9 (норма 8ч в среднем выполнена).\n"
        f"- Пропусков: 1, провалов: 1 (доступна апелляция за {(today - timedelta(days=1)).strftime('%Y-%m-%d')}).\n"
        f"- Накоплен отпускной баланс: 2 дня.\n",
    )

    # Инциденты API (journal/API_инциденты.log)
    common.save_text(
        os.path.join(journal_dir, "API_инциденты.log"),
        f"{(now - timedelta(days=3)).replace(hour=23, minute=31).isoformat()} {(today - timedelta(days=3)).strftime('%Y-%m-%d')}: "
        "api.z.ai glm-4.5-flash: HTTP 429 (Retry-After 5 c); переключаюсь на запасную точку kodikrouter.\n",
    )

    # База страниц pages.db в точной схеме receiver.py (id, ts, url, title, text, incognito)
    db_path = os.environ.get("HRANITEL_PAGES_DB") or os.path.join(pages_dir, "pages.db")
    os.makedirs(os.path.dirname(db_path), exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.execute(
        """CREATE TABLE IF NOT EXISTS pages(
            id INTEGER PRIMARY KEY,
            ts TEXT NOT NULL,
            url TEXT NOT NULL,
            title TEXT,
            text TEXT,
            incognito INTEGER DEFAULT 0)"""
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_pages_ts ON pages(ts)")
    seed_pages = [
        ((now - timedelta(minutes=2)).isoformat(), "https://stepik.org/lesson/1245", "Алгоритмы на графах — Stepik", "Практическое занятие: поиск в ширину, поиск в глубину и топологическая сортировка.", 0),
        ((now - timedelta(minutes=28)).isoformat(), "https://docs.python.org/3/library/sqlite3.html", "sqlite3 — DB-API 2.0 interface for SQLite", "Справочник стандартной библиотеки Python по работе с базами SQLite в режиме чтения.", 0),
        ((now - timedelta(minutes=65)).isoformat(), "https://github.com/python/cpython", "GitHub · python/cpython", "Исходный код интерпретатора Python и стандартных модулей.", 0),
        ((now - timedelta(minutes=95)).isoformat(), "https://coursera.org/learn/algorithms-part1", "Algorithms Part I — Coursera", "Видеолекция по системам непересекающихся множеств и анализу сложности.", 1),
    ]
    conn.executemany(
        "INSERT INTO pages (ts, url, title, text, incognito) VALUES (?, ?, ?, ?, ?)",
        seed_pages,
    )
    conn.commit()
    conn.close()

    # Уведомления и логи
    notif_path = os.path.join(state_dir, "shared", "notifications.jsonl")
    for sev, kind, title, msg, delta_m in [
        ("info", "welcome", "Старт сеанса", "Рабочий цикл 4+1, день 13/365.", 130),
        ("warn", "unuseful_beat", "Время списывается", "vk.com размечен «не полезным» — нахождение тут вредит норме выработки.", 12),
    ]:
        common.append_event(notif_path, {
            "id": f"seed-{delta_m}",
            "ts": (now - timedelta(minutes=delta_m)).isoformat(),
            "kind": kind,
            "severity": sev,
            "title": title,
            "message": msg,
            "read": False,
        })

    common.save_text(
        os.path.join(log_dir, "pulse.log"),
        f"{t_start.isoformat()} [INFO] pulse day_start kind=normal ver=2\n"
        f"{t_back.isoformat()} [INFO] pulse break_end work_resumed\n"
        f"{t_unuseful.isoformat()} [DBG] pulse unuseful_beat host=vk.com section=feed s=60\n",
    )
    common.save_text(
        os.path.join(log_dir, "judge.log"),
        f"{(now - timedelta(days=1)).isoformat()} [INFO] judge verdict=FAIL api=api1 model=glm-4.5-flash lat=4.2\n",
    )
    common.save_text(
        os.path.join(log_dir, "receiver.log"),
        f"{(now - timedelta(minutes=2)).isoformat()} [INFO] receiver page_saved host=stepik.org\n"
        f"{t_unuseful.isoformat()} [DBG] receiver unuseful_forwarded host=vk.com s=60\n",
    )
    return True


if __name__ == "__main__":
    target = sys.argv[1] if len(sys.argv) > 1 else os.path.abspath(".hranitel-runtime")
    seed(target)
