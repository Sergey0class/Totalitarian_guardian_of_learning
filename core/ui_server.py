#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Web UI & JSON API сервер Хранителя оболочки (v1.8.0).

Чистый стандартный Python (без pip-зависимостей).
Отдаёт полный живой статус, правила года, общие/приватные настройки,
визуальные настройки (ui_prefs.json), уведомления (notifications.jsonl),
журналы дней, апелляции, сводки, календарь цикла, диагностику (doctor)
и логи — и принимает все действия и изменения настроек в реальном времени.

Работает поверх unix-сокета pulse-core.py (если демон запущен) ИЛИ
напрямую поверх state.json / pulse.jsonl / hranitel.conf (если демон
остановлен или в автономном/песочничном режиме).

Привилегии: процесс крутится службой от root и имеет полный паритет
с sudo-CLI ученика без пароля (правила года, конфиг, график, отпуск,
апелляции, сводки, инициализация года) — осознанное решение владельца:
Web UI — часть контура самодисциплины, а не привилегия для ученика.
Изменения правил/конфига и действия с годом протоколируются
уведомлением (notifications.jsonl); правки правил года — ещё и
строкой в журнале logs (ui/rule_set).

Модель безопасности: слушаем только localhost (по умолчанию
127.0.0.1:8788, ThreadingHTTPServer). На каждом запросе проверяется
Host — анти-DNS-rebinding (только 127.0.0.1/localhost/[::1]); на
мутирующих POST дополнительно Origin (сам UI, расширение браузера,
небраузерные клиенты без Origin) и Content-Type: application/json;
тело ограничено 1 МБ (413).

Фолбэк при мёртвом Пульсе: _fallback_status/_fallback_pulse_action
читают журнал дня напрямую из pulse.jsonl и дописывают события — UI
продолжает показывать и менять день; команды, чья логика живёт в
демоне (away_work, метки приложений), честно отказывают.

Расширению браузера: лёгкий /api/ext/state (опрос каждые 5 с), CRX и
updates.xml через /crx/* (установка политикой ExtensionInstallForcelist).
"""
import glob
import json
import mimetypes
import os
import pwd
import re
import shutil
import socket
import sqlite3
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

CORE_DIR = os.path.dirname(os.path.abspath(__file__))
if CORE_DIR not in sys.path:
    sys.path.insert(0, CORE_DIR)

import appeal as appeal_mod  # noqa: E402
import common  # noqa: E402
import cycle as cal  # noqa: E402
import daylog  # noqa: E402
import init_year as init_year_mod  # noqa: E402
import judge as judge_mod  # noqa: E402
import logs  # noqa: E402
import predict as predict_mod  # noqa: E402
import punish  # noqa: E402
import receiver as receiver_mod  # noqa: E402
import report as report_mod  # noqa: E402
import rules as rules_mod  # noqa: E402
import summary as summary_mod  # noqa: E402
import telemetry as telemetry_mod  # noqa: E402  # v1.8.0-r7: крах браузера — событием
import wsl as wsl_mod  # noqa: E402
import year as year_mod  # noqa: E402

# v1.8.0: пути общих файлов — ЕДИНАЯ точка в common.py (каталог
# shared: root:hranitel 2775). env HRANITEL_UI_PREFS /
# HRANITEL_NOTIFICATIONS_LOG по-прежнему работает (тесты).
UI_PREFS_PATH = common.UI_PREFS_PATH
NOTIFICATIONS_LOG = common.NOTIFICATIONS_LOG

DEFAULT_UI_PREFS = {
    "theme": "light",
    "accentColor": "emerald",
    "density": "comfortable",
    "fontScale": "normal",
    "refreshIntervalSec": 5,
    "timeFormat": "human",
    "xpDisplayMode": "both",
    "showSeconds": True,
    "customLabels": {
        "appTitle": "Хранитель оболочки",
        "workLabel": "Работа",
        "breakLabel": "Перерыв",
    },
    "visibleWidgets": {
        "xpBars": True,
        "dayTimer": True,
        "predictor": True,
        "xpHistory": True,
        "unusefulSites": True,
        "telemetry": True,
        "ladder": True,
        "calendarCycle": True,
        "activityTop": True,
        "recentEvents": True,
    },
    "notifications": {
        "enabled": True,
        "soundEnabled": True,
        "desktopNotify": True,
        "presenceCheckAlert": True,
        "predictRiskAlert": True,
        "predictDoomAlert": True,
        "soundMuteAlert": True,
        "eveningVerdictAlert": True,
        "telemetryWarnAlert": True,
        # v1.8.0: toastDurationSec УДАЛЁН — уведомления не исчезают
        # сами никогда (ТЗ, вопрос-ответ 4/5): ручное закрытие только
    },
}

# Категории правил для страницы «Правила» UI: ключ правила → группа.
# Отсутствующий ключ идёт в «other»; явное None скрывает правило
# (ветка упразднённых video_* в get_rules_payload).
RULE_CATEGORIES = {
    "norm_hours": "norm",
    "loss_budget_minutes": "norm",
    "presence_idle_s": "presence",
    "presence_idle_penalty_s": "presence",
    "presence_window_s": "presence",
    "presence_window_penalty_s": "presence",
    "presence_idle_jitter_pct": "presence",
    "sudden_check_mean_s": "presence",
    "sudden_check_window_s": "presence",
    "check_min_gap_s": "checks",
    "check_max_per_day": "checks",
    "check_grace_start_s": "checks",
    "check_grace_break_s": "checks",
    "check_pause_after_fail_s": "checks",
    "presence_agent_grace_s": "checks",
    "xp_norm_start": "punish",
    "xp_skip_start": "punish",
    "xp_fail": "punish",
    "xp_skip": "punish",
    "penalty_ladder": "punish",
    "sound_off_hours": "punish",
    "sound_off_skip_count": "punish",
    "appeals_per_year": "appeal",
    "appeal_window_h": "appeal",
    "vacation_every": "cycle",
    "vacation_bonus": "cycle",
    "schedule_cooldown_workdays": "cycle",
    "year_days": "cycle",
    "predictor": "predict",
    "predict_risk_slack_min": "predict",
    "predict_remind_min": "predict",
    "useful_domains": "sites",
    "site_beat_s": "sites",
    # v1.14.1 (Р5, R4-7): правила приложений получили свою категорию —
    # раньше они падали в скрытую в UI «other» и были доступны только
    # через режим «Все» и поиск (вкладка «other» скрыта в RulesSettings)
    "useful_apps": "apps",
    "app_gate_timeout_s": "apps",
    "app_focus_gap_s": "apps",
    "app_ignore_classes": "apps",
    "log_level": "logs",
    "log_rotate_mb": "logs",
    "log_keep": "logs",
}

_LOCAL_DAY_LOCK = threading.RLock()


class _BodyTooLarge(Exception):
    """v1.12.0 (P3 ревью Р2): тело POST больше 1 МБ → честный 413."""
    pass
_NOTIF_SEQ = 0        # v1.8.0: уникальный id при нескольких за одну мс
_NOTIF_LOCK = threading.Lock()   # v1.8.0-ревью: сервер потоковый
_NOTIF_KEEP = 250     # v1.8.0-ревью: сколько уведомлений храним при ротации
_NOTIF_THRESHOLD = 400  # v1.8.0-ревью: после скольких строк — ротация
_JUDGE_LOCK = threading.Lock()   # v1.8.0-ревью: монкипатч судьи
_CONF_LOCK = threading.Lock()    # v1.8.0-ревью: конфиг/настройки вида
_DOCTOR_CACHE = {"ts": 0.0, "data": None}   # v1.8.0-ревью: snapshot

# v1.14.5 (баг-репорт №4, «тормоза браузера»): TTL-кэши тяжёлых слоёв
# снимка. UI опрашивает /api/snapshot каждые 5 с (каждая вкладка!), а
# сбор каждый раз перечитывал десятки файлов: журнал ~20 дней ×
# (json+md+вердикт), календарь 35 × verdict.json, логи компонентов
# ЦЕЛИКОМ (до 5 МиБ на файл при ротации), уведомления целиком — на
# слабой WSL-машине это 1.5–3 с на запрос и постоянный диск-трафик
# (ui.log: /api/snapshot ms=3024 и десятки подобных). Теперь тяжёлые
# слои живут в кэшах с TTL (секунды: журнал 10, календарь 30, конфиг
# 5, логи 5, год 15, ext-state 1), а чтения хвостов — только хвост
# файла (см. _tail_lines), не весь файл. Любой POST сбрасывает кэши
# (действие должно быть видно сразу), GET-опросы — размазаны.
_TTL_CACHE = {}                                  # имя -> {"ts", "value"}
_TTL_LOCK = threading.Lock()


def _ttl_cached(name, ttl, fn):
    """Значение из кэша, если свежее (моложе ttl с); иначе fn()."""
    now = time.time()
    with _TTL_LOCK:
        ent = _TTL_CACHE.get(name)
        if ent is not None and now - ent["ts"] < ttl:
            return ent["value"]
    val = fn()
    with _TTL_LOCK:
        _TTL_CACHE[name] = {"ts": now, "value": val}
    return val


def _ttl_drop():
    """Сбросить все кэши (действие пользователя меняет данные)."""
    with _TTL_LOCK:
        _TTL_CACHE.clear()


def _tail_lines(path, max_bytes=65536):
    """Последние строки файла (читаем только хвост, не весь файл).

    v1.14.5: чтение логов/уведомлений для снимка больше не разворачивает
    файл целиком — при ротации 5 МиБ это были десятки МиБ I/O на каждый
    опрос UI. Первая строка хвоста могла быть обрезана — выбрасываем.
    """
    try:
        size = os.path.getsize(path)
        with open(path, "rb") as f:
            if size > max_bytes:
                f.seek(-max_bytes, os.SEEK_END)
                data = f.read(max_bytes)
            else:
                data = f.read()
    except OSError:
        return []
    text = data.decode("utf-8", errors="replace")
    lines = text.splitlines()
    if size > max_bytes and lines:
        lines = lines[1:]            # обрезанная первая строка — мусор
    return lines
_DOCTOR_LOCK = threading.Lock()
_DOCTOR_MAX_AGE = 45.0            # кэш диагностики для частого опроса
_DOCTOR_REFRESH_LOCK = threading.Lock()   # v1.14.3: фоновое обновление


def _isodate(v):
    """Строгая дата ГГГГ-ММ-ДД (идёт в имена файлов журнала)."""
    if not isinstance(v, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", v):
        return False
    try:
        datetime.strptime(v, "%Y-%m-%d")
        return True
    except ValueError:
        return False


def _now():
    """Сейчас по стене UTC; тесты подменяют время через HRANITEL_TEST_NOW."""
    fake = os.environ.get("HRANITEL_TEST_NOW")
    if fake:
        return datetime.fromisoformat(fake).astimezone(timezone.utc)
    return common.now_wall()


def _deep_merge(base, patch):
    """Рекурсивное слияние: patch поверх base, оба словаря не мутируются."""
    out = dict(base)
    for k, v in (patch or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def load_ui_prefs():
    """Настройки вида UI: DEFAULT_UI_PREFS, перекрытые ui_prefs.json."""
    saved = common.load_json(UI_PREFS_PATH, default={})
    return _deep_merge(DEFAULT_UI_PREFS, saved if isinstance(saved, dict) else {})


def save_ui_prefs(patch):
    """Сохранить патч настроек вида; вернуть полное слитое значение."""
    # v1.8.0-ревью: чтение-слияние-запись под замком — два одновременных
    # POST не должны терять правки друг друга.
    with _CONF_LOCK:
        cur = load_ui_prefs()
        merged = _deep_merge(cur, patch or {})
        common.save_json(UI_PREFS_PATH, merged)
    return merged


def append_notification(kind, title, message, severity="info", extra=None):
    """Дописать уведомление в notifications.jsonl; вернуть объект события."""
    global _NOTIF_SEQ
    with _NOTIF_LOCK:
        _NOTIF_SEQ += 1
        seq = _NOTIF_SEQ
    ev = {
        "id": f"n-{int(time.time() * 1000)}-{seq}",
        "ts": _now().isoformat(),
        "kind": kind,
        "severity": severity,
        "title": title,
        "message": message,
        "read": False,
    }
    if extra and isinstance(extra, dict):
        ev.update(extra)
    # v1.8.0-ревью: дописываем СВОЕЙ записью под замком jsonl_locked
    # (append_event берёт тот же замок — вызывать его здесь нельзя,
    # вложенный замок повиснет) и держим потолок журнала: непрочитанные
    # уведомления больше не растят файл бесконечно.
    line = json.dumps(ev, ensure_ascii=False) + "\n"
    with common.jsonl_locked(NOTIFICATIONS_LOG):
        existed = os.path.exists(NOTIFICATIONS_LOG)
        with open(NOTIFICATIONS_LOG, "a", encoding="utf-8") as f:
            f.write(line)
            f.flush()
            os.fsync(f.fileno())
        if not existed:
            common._group_writable(NOTIFICATIONS_LOG)
        try:
            with open(NOTIFICATIONS_LOG, "r", encoding="utf-8") as f:
                n_lines = sum(1 for l in f if l.strip())
        except OSError:
            n_lines = 0
        # потолок: держим последние _NOTIF_KEEP строк — файл не растёт
        if n_lines > _NOTIF_THRESHOLD:
            with open(NOTIFICATIONS_LOG, "r", encoding="utf-8") as f:
                lines = [l for l in (ln.strip() for ln in f) if l]
            common.save_text(NOTIFICATIONS_LOG,
                             "".join(l + "\n" for l in lines[-_NOTIF_KEEP:]))
    return ev


def read_notifications(limit=60):
    """Прочитать уведомления jsonl: свежие первыми, не более limit."""
    # v1.14.5: хвост файла, а не весь журнал (см. _tail_lines)
    items = []
    for line in _tail_lines(NOTIFICATIONS_LOG, max_bytes=262144):
        line = line.strip()
        if not line:
            continue
        try:
            items.append(json.loads(line))
        except ValueError:
            continue
    # в файле старые внизу — разворачиваем, свежие уходят наверх списка
    items.reverse()
    return items[:limit]


def mark_notifications_read(ids=None):
    """Пометить прочитанными: все (ids=None) или только перечисленные.

    v1.8.0: расширение и UI закрывают уведомления по одному —
    раньше был только «прочитать всё».
    """
    want = None
    if ids is not None:
        want = {str(x) for x in ids if x}
    items = []
    changed = 0
    # v1.8.0-ревью: чтение и перезапись под одним замком — иначе строка,
    # дописанная агентом ученика в момент перезаписи, терялась.
    with common.jsonl_locked(NOTIFICATIONS_LOG):
        try:
            with open(NOTIFICATIONS_LOG, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        ev = json.loads(line)
                        if want is None or str(ev.get("id")) in want:
                            if not ev.get("read"):
                                changed += 1
                            ev["read"] = True
                        items.append(ev)
                    except ValueError:
                        continue
        except OSError:
            return 0
        os.makedirs(os.path.dirname(NOTIFICATIONS_LOG) or ".", exist_ok=True)
        text = "".join(json.dumps(x, ensure_ascii=False) + "\n"
                       for x in items[-_NOTIF_KEEP:])
        common.save_text(NOTIFICATIONS_LOG, text)
    return changed


def _pulse_ask(msg, timeout=3):
    """Запрос к живому демону Пульса по unix-сокету; None = ответа нет."""
    # timeout действует и на connect, и на recv: зависший демон не
    # вешает поток ThreadingHTTPServer дольше пары секунд
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(timeout)
    try:
        s.connect(common.SOCKET_PATH)
        s.sendall((json.dumps(msg) + "\n").encode("utf-8"))
        buf = b""
        while not buf.endswith(b"\n"):
            chunk = s.recv(65536)
            if not chunk:
                break
            buf += chunk
        return json.loads(buf.decode("utf-8"))
    # нет сокета/обрыв/битый JSON — трактуем как «демона нет»
    except (OSError, ValueError):
        return None
    finally:
        s.close()


def _day_end_local(day_date_s):
    """Конец суток 23:59:59 в местной таймзоне — граница для предиктора."""
    naive = datetime.strptime(day_date_s, "%Y-%m-%d").replace(
        hour=23, minute=59, second=59)
    tz = common.tzinfo()
    return naive.replace(tzinfo=tz) if tz is not None else naive.astimezone()


def _fallback_status():
    """Живой статус без запущенного сокета pulse-core.py."""
    w = _now()
    today = common.day_str()
    # демон лежит — state.json и журнал дня читаем напрямую с диска
    state = common.load_json(common.STATE_PATH, default={})
    # replay_day восстанавливает день по событиям pulse.jsonl
    day = daylog.replay_day(today)
    ru = rules_mod.rules()

    # хвост после последней стены журнала: смена ещё открыта — таймер
    # продолжает тикать «вживую» до момента опроса
    last = daylog._parse_wall(day.get("last_wall"))
    live_work, live_break = 0.0, 0.0
    if last and day["state"] == "work":
        live_work = max(0.0, (w - last).total_seconds())
    if last and day["state"] == "break":
        live_break = max(0.0, (w - last).total_seconds())

    # Авто-снятие просроченного pending бюджета (как в pulse-core.budget_seconds)
    pend = state.get("loss_budget_pending")
    if pend:
        try:
            eff = datetime.fromisoformat(pend.get("effective_at")).astimezone(timezone.utc)
            if eff <= w:
                with common.state_txn() as stx:
                    stx["loss_budget_minutes"] = pend["value"]
                    stx.pop("loss_budget_pending", None)
                state = common.load_json(common.STATE_PATH, default={})
        except Exception:
            pass

    today_dt = datetime.strptime(today, "%Y-%m-%d").date()
    pen_today = punish.penalty_active_for(state, today)
    if pen_today:
        budget_s = 0
    else:
        try:
            bmin = int(state.get("loss_budget_minutes", ru["loss_budget_minutes"]))
        except (TypeError, ValueError):
            bmin = int(ru["loss_budget_minutes"])
        budget_s = max(0, min(common.LOSS_BUDGET_MAX_MIN, bmin)) * 60

    year_day = None
    if state.get("year_start"):
        ys = cal.year_start_of(state)
        if ys:
            year_day = (today_dt - ys).days + 1

    cap = day["captcha"]
    # Авто-провал истекшей капчи в автономном режиме.
    # v1.8.0-ревью: под _LOCAL_DAY_LOCK — два параллельных опроса
    # (UI каждые 5 с + расширение) не пишут captcha_fail дважды.
    with _LOCAL_DAY_LOCK:
        if cap.get("shown_wall") and cap.get("deadline_wall") \
                and w >= cap["deadline_wall"]:
            common.append_event(common.PULSE_LOG, {
                "type": "captcha_fail",
                "wall": w.isoformat(),
                "mono": round(common.now_mono(), 3),
            })
            day = daylog.replay_day(today)
            cap = day["captcha"]
            append_notification(
                "presence_fail",
                "Проверка присутствия просрочена",
                "Окно ответа истекло, время ожидания списано в потери.",
                severity="error",
            )

    dtype = cal.day_type(state, today_dt)
    try:
        day_end = _day_end_local(today)
        pred = predict_mod.evaluate(day, w, day_end, ru, day_type=dtype)
    except Exception:
        pred = None
    predict_out = None
    if pred and pred.get("level") in ("risk", "doom", "late_start"):
        predict_out = {
            "level": pred["level"],
            "notice_id": 1,
            "message": pred.get("message", ""),
        }

    # Проверка недавнего агента
    events = common.read_events(common.PULSE_LOG, day_prefix=today)
    agent_alive = False
    if day.get("agent_seen_wall"):
        try:
            asw = datetime.fromisoformat(day["agent_seen_wall"]).astimezone(timezone.utc)
            agent_alive = (w - asw).total_seconds() <= int(ru.get("presence_agent_grace_s", 300))
        except ValueError:
            pass
    # v1.14.6 (баг-лист №4): живой хвост без наблюдения агента — не работа
    if day.get("agent_track") and not agent_alive \
            and not day.get("away_work"):
        live_unverified = live_work
        live_work = 0.0
    else:
        live_unverified = 0.0

    params = punish.check_params_for(state, today)
    return {
        "date": today,
        "state": day["state"],
        "kind": day["kind"],
        "source": "file_fallback",
        "year_start": state.get("year_start"),
        "schedule": cal.schedule_of(state),
        "loss_budget_minutes": state.get("loss_budget_minutes", ru["loss_budget_minutes"]),
        "loss_budget_pending": state.get("loss_budget_pending"),
        "agent_alive": agent_alive,
        "cycle": cal.day_label(state, today_dt),
        "year_day": year_day,
        "year_total": int(ru["year_days"]),
        "work_s": round(day["work_s"] + live_work),
        "break_s": round(day["break_s"] + live_break),
        "loss_s": round(day["loss_s"]),
        "loss_reasons": {k: round(v) for k, v in day["loss_reasons"].items()},
        "loss_budget_s": budget_s,
        "norm_s": ru["norm_s"],
        "captcha": {
            "pending": bool(cap.get("shown_wall")),
            "kind": cap.get("kind"),
            "id": cap["shown_wall"].isoformat() if isinstance(cap.get("shown_wall"), datetime) else cap.get("shown_wall"),
            "shown_elapsed": (int((w - cap["shown_wall"]).total_seconds())
                              if isinstance(cap.get("shown_wall"), datetime) else None),
            "deadline_in": (int((cap["deadline_wall"] - w).total_seconds())
                            if isinstance(cap.get("deadline_wall"), datetime) else None),
            "window_s": cap.get("window_s") or params["window_s"],
            "shown_count": cap.get("shown_count", 0),
        },
        "predict": predict_out,
        "clock_jumps": day["clock_jumps"],
        # v1.8.0: неполезные сайты — списание из зачёта смены
        "unuseful": {
            "s": round(day.get("unuseful_s", 0)),
            "hosts": {h: round(s) for h, s in (day.get("unuseful_hosts") or {}).items()},
            "clean_work_s": round(max(
                0.0, day["work_s"] + live_work
                - day.get("unuseful_s", 0))),
        },
        # v1.8.0: смена не начата в рабочий день — баннер в UI
        "shift_not_started": (day["state"] == "none" and dtype == cal.WORK),
        "unverified_s": round(day.get("unverified_s", 0) + live_unverified),
        "afk_active": bool(day.get("afk_loss_start_wall")),
        "strict_left": cal.strict_left(state),
        "penalty_day": pen_today,
        "penalty_for_date": state.get("penalty_for_date"),
        "sound_off": punish.sound_off_remaining_s(state, w),
        "sound_active": punish.sound_active(state, w),
        "sound_off_reason": state.get("sound_off_reason"),
        "xp_norm": state.get("xp_norm", ru["xp_norm_start"]),
        "xp_skip": state.get("xp_skip", ru["xp_skip_start"]),
        "xp_norm_start": ru["xp_norm_start"],
        "xp_skip_start": ru["xp_skip_start"],
        "skips_year": state.get("skips_year", 0),
        "fails_year": state.get("fails_year", 0),
        "vacation_balance": state.get("vacation_balance", 0),
        "vacation_days_taken": state.get("vacation_days_taken", 0),
        "vacation_active": bool(state.get("vacation_until")),
        "vacation_from": state.get("vacation_from"),
        "vacation_until": state.get("vacation_until"),
        "worked_days_total": state.get("worked_days_total", 0),
        "schedule_change_allowed": punish.schedule_change_allowed(state),
        "work_days_on_schedule": state.get("work_days_on_schedule", 0),
        "schedule_cooldown_workdays": int(ru["schedule_cooldown_workdays"]),
        "appeals_used": state.get("appeals_used", 0),
        "appeals_quota": int(ru["appeals_per_year"]),
        "appeals_log": state.get("appeals_log", []),
        "wipe_hold": state.get("wipe_hold"),
        "os_lockdown": bool(state.get("os_lockdown")),
        "lockdown_reason": state.get("lockdown_reason"),
        "away_work": bool(day.get("away_work")),
        # v1.12.0: приложения — фокус/плашка из журнала дня, счётчики
        # реестра — из файла (фолбэк без демона: без звука, но честно)
        # v1.13.0 (P3 взломщика/могильщика Р3): focus_held — по свежести
        # метки времени события (раньше фолбэк брал ok без проверки —
        # «почему проверки отключены» врёт по стухшему журналу);
        # daylog теперь хранит wall в app_focus
        "apps": {
            "focus": day.get("app_focus") or None,
            "focus_held": _focus_held_fallback(day.get("app_focus"), ru),
            "pending": (({"cls": day["app_gate"]["cls"],
                          "exe": day["app_gate"].get("exe") or "",
                          "timeout_s": None}
                         if day.get("app_gate") else None)),
            "ok_s": round(day.get("app_ok_s", 0)),
            "ok_hosts": {h: round(x) for h, x in
                         (day.get("app_ok_hosts") or {}).items()},
            "approved": len(common.app_marks_load()["approved"]),
            "denied": len(common.app_marks_load()["denied"]),
        },
        "day_events_count": len(events),
    }


def _focus_held_fallback(af, ru, now=None):
    """v1.13.0: свежесть одобренного фокуса для фолбэк-статуса.

    Тот же критерий, что у живого демона (_approved_focus_active):
    ok + непустой класс + метка времени не старше app_focus_gap_s
    (пол 30 с). Битые/старые журналы без wall — честный False.
    now — точка отсчёта (тесты подменяют; в бою — текущее время)."""
    if not af or not af.get("ok") or not af.get("cls"):
        return False
    try:
        aw = datetime.fromisoformat(str(af.get("wall")))
    except ValueError:
        return False
    try:
        gap = max(30, int(ru.get("app_focus_gap_s", 90)))
    except (TypeError, ValueError):
        gap = 90
    now = now or datetime.now(timezone.utc)
    return 0 <= (now - aw).total_seconds() <= gap


def get_live_status():
    """Статус дня: приоритет — живой демон, иначе файловый фолбэк."""
    st = _pulse_ask({"cmd": "status"})
    state = common.load_json(common.STATE_PATH, default={})
    ru = rules_mod.rules()
    if st and isinstance(st, dict) and st.get("ok") is not False:
        # демон не обязан проталкивать всё — недостающие поля добираем
        # из state.json/правил, чтобы UI получал единый набор ключей
        st.setdefault("source", "pulse_socket")
        st.setdefault("loss_budget_pending", state.get("loss_budget_pending"))
        st.setdefault("xp_norm_start", ru["xp_norm_start"])
        st.setdefault("xp_skip_start", ru["xp_skip_start"])
        st.setdefault("vacation_days_taken", state.get("vacation_days_taken", 0))
        st.setdefault("vacation_from", state.get("vacation_from"))
        st.setdefault("vacation_until", state.get("vacation_until"))
        st.setdefault("sound_off_reason", state.get("sound_off_reason"))
        st.setdefault("penalty_for_date", state.get("penalty_for_date"))
        st.setdefault("schedule_cooldown_workdays", int(ru["schedule_cooldown_workdays"]))
        st.setdefault("appeals_log", state.get("appeals_log", []))
        st.setdefault("os_lockdown", bool(state.get("os_lockdown")))
        st.setdefault("lockdown_reason", state.get("lockdown_reason"))
        return st
    return _fallback_status()


from contextlib import contextmanager


@contextmanager
def _local_judge_ctx(local_only=False):
    """На время запроса подменить сетевые вызовы ИИ-судьи заглушками."""
    # v1.8.0-ревью (гонка): замена глобальных функций судьи без замка
    # могла оставить заглушку навсегда (два потока восстанавливают
    # друг друга) — все обращения сериализуем.
    if local_only or os.environ.get("HRANITEL_LOCAL_JUDGE") == "1":
        with _JUDGE_LOCK:
            orig_cascade = judge_mod.api_chat_cascade
            orig_chat = judge_mod.api_chat
            judge_mod.api_chat_cascade = lambda conf, msgs, **kw: (None, {"status": "local", "tried": 0, "errors": []})
            judge_mod.api_chat = lambda conf, msgs, **kw: None
            try:
                yield
            finally:
                judge_mod.api_chat_cascade = orig_cascade
                judge_mod.api_chat = orig_chat
    else:
        yield


def _run_judge(date_s, analysis=False, local_only=False):
    """Вердикт судьи за дату; сбой процесса — честный FAIL с текстом."""
    with _local_judge_ctx(local_only):
        try:
            return judge_mod.judge(date_s, analysis=(analysis and os.environ.get("HRANITEL_LOCAL_JUDGE") != "1"))
        except Exception as e:
            return {"verdict": "FAIL", "reason": str(e)}


def _fallback_pulse_action(cmd, body):
    """Выполнить действие дня напрямую через журнал/транзакции при отсутствии сокета."""
    with _LOCAL_DAY_LOCK:
        w = _now()
        m = round(common.now_mono(), 3)
        today = common.day_str()
        day = daylog.replay_day(today)
        state = common.load_json(common.STATE_PATH, default={})
        ru = rules_mod.rules()

        # событие дня: общий wall/mono + boot_id (перезагрузки видны
        # в журнале и отличают сессии друг от друга)
        def _append(etype, **payload):
            """Дописать событие дня в pulse.jsonl (wall/mono + boot_id)."""
            ev = {"type": etype, "wall": w.isoformat(), "mono": m}
            bid = common.boot_id()
            if bid:
                ev["boot_id"] = bid
            ev.update(payload)
            common.append_event(common.PULSE_LOG, ev)
            return ev

        if cmd == "start_day":
            if day["state"] != "none":
                return {"ok": False, "error": "День уже начат или закрыт."}
            today_dt = datetime.strptime(today, "%Y-%m-%d").date()
            dtype = cal.day_type(state, today_dt)
            kind = "normal" if dtype == cal.WORK else "voluntary"
            _append("agent_seen")
            _append("day_start", kind=kind, ver=2, day_type=dtype)
            append_notification(
                "day_start",
                "Рабочий день начат",
                f"Старт зафиксирован ({'рабочий день' if kind == 'normal' else 'выходной/отпуск, добровольно'}).",
                severity="info",
            )
            return {"ok": True, "kind": kind}

        if cmd == "break":
            if day["state"] != "work":
                return {"ok": False, "error": "Перерыв возможен только в работе."}
            if day["captcha"].get("shown_wall"):
                _append("captcha_ok")
            _append("break_start")
            append_notification("break", "Перерыв начат", "Таймер работы поставлен на паузу.", severity="info")
            return {"ok": True}

        if cmd == "back":
            if day["state"] != "break":
                return {"ok": False, "error": "Возврат возможен только с перерыва."}
            _append("agent_seen")
            _append("break_end")
            append_notification("back", "Возврат к работе", "Таймер работы возобновлён.", severity="info")
            return {"ok": True}

        if cmd == "close_day":
            if day["state"] not in ("work", "break"):
                return {"ok": False, "error": "День не начат или уже закрыт."}
            if day["captcha"].get("shown_wall"):
                _append("captcha_ok")
            _append("day_close", by="user")
            # v1.14.4 (баг-репорт №0 и №12): вечер уходит в ФОН.
            # Вердикт и разбор наставника уходят к ИИ ВМЕСТЕ
            # («паровозик»: после ответа на «Вердикт» пауза 60 с,
            # затем «Разбор»), а кнопка не подвешивает панель на
            # минуты каскада API — раньше судья выполнялся прямо в
            # HTTP-потоке и UI «зависал» при нажатии
            rep = report_mod.build(today)
            local_only = bool(body.get("local_only"))

            def _bg_evening():
                try:
                    verdict_res = _run_judge(today, analysis=True,
                                             local_only=local_only)
                    v_str = (verdict_res or {}).get("verdict", "—")
                    v_reason = (verdict_res or {}).get("reason", "")
                    append_notification(
                        "evening_verdict",
                        f"Вечерний вердикт: {v_str}",
                        (v_reason or "Вердикт вынесен; разбор наставника "
                                     "дописан в журнал дня."),
                        severity="success" if v_str == "PASS"
                        else ("warn" if v_str == "NONE" else "error"),
                    )
                except Exception as e:
                    append_notification(
                        "evening_error", "Вечерний прогон не удался",
                        str(e)[:300], severity="error")

            threading.Thread(target=_bg_evening, daemon=True,
                              name="hranitel-evening-close").start()
            return {"ok": True, "report": rep, "queued": True}

        if cmd == "captcha_ok":
            if not day["captcha"].get("shown_wall"):
                return {"ok": False, "error": "Проверка присутствия не активна."}
            _append("agent_seen")
            _append("captcha_ok")
            append_notification(
                "presence_ok",
                "Присутствие подтверждено",
                "Проверка «Ты здесь?» закрыта, время сохранено.",
                severity="success",
            )
            return {"ok": True}

        if cmd == "trigger_check":
            if day["state"] != "work":
                return {"ok": False, "error": "Проверку присутствия можно запустить только во время работы."}
            # v1.11.0-ревью (P2): тот же запрет, что у демона — в режиме
            # «работа не у компьютера» проверки не запускаются ВООБЩЕ,
            # даже вручную из диагностики (тумблер обещает «капчи АФК
            # не приходят» в любом режиме)
            if day.get("away_work"):
                return {"ok": False,
                        "error": "Режим «работа не у компьютера» активен — проверки присутствия отключены."}
            # v1.14.1 (Р4, R4-6): паритет с живым демоном (pulse-core.py:1661) —
            # при свежем одобренном фокусе проверки присутствия тоже отключены
            if _focus_held_fallback(day.get("app_focus"), ru, now=w):
                return {"ok": False,
                        "error": "Фокус на одобренном приложении — проверки присутствия отключены."}
            if day["captcha"].get("shown_wall"):
                return {"ok": False, "error": "Проверка уже активна."}
            kind = body.get("kind") or "idle"
            params = punish.check_params_for(state, today)
            win_s = params["sudden_window_s"] if kind == "sudden" else params["window_s"]
            _append("agent_seen")
            _append("captcha_shown", kind=kind, window_s=win_s, agent_seen=True)
            append_notification(
                "presence_check",
                "Внезапная проверка" if kind == "sudden" else "Проверка присутствия: Ты здесь?",
                f"Подтвердите присутствие в течение {max(1, win_s // 60)} мин.",
                severity="warn",
            )
            return {"ok": True, "kind": kind, "window_s": win_s}

        if cmd == "agent_seen":
            _append("agent_seen")
            return {"ok": True}

        if cmd == "set_budget":
            r = punish.set_budget(body.get("minutes"))
            if r.get("ok"):
                append_notification(
                    "budget_pending",
                    "Бюджет потерь изменён",
                    f"Новый люфт {body.get('minutes')} мин вступит в силу через 24 часа.",
                    severity="info",
                )
            return r

        if cmd in ("away_work_on", "away_work_off"):
            # v1.11.0-ревью (P3): сюда попадаем только при лежащем
            # демоне (сокет не ответил). Тумблер живёт в живом демоне:
            # честный отказ вместо «Неизвестная команда»
            return {"ok": False,
                    "error": "Демон Пульса недоступен — тумблер «работа не у компьютера» работает только при живом демоне."}

        if cmd in ("app_answer", "app_mark"):
            # v1.12.0: метки приложений ставит демон (реестр + событие
            # + синхронизация звука) — при лежащем демоне честный отказ
            return {"ok": False,
                    "error": "Демон Пульса недоступен — метки приложений работают только при живом демоне."}

        return {"ok": False, "error": f"Неизвестная команда: {cmd}"}


def dispatch_pulse_action(cmd, body):
    """Действие дня: сначала живому демону, молчание — файловый фолбэк."""
    socket_map = {
        "start_day": {"cmd": "start_day"},
        "break": {"cmd": "break"},
        "back": {"cmd": "back"},
        "close_day": {"cmd": "close_day"},
        "captcha_ok": {"cmd": "captcha_ok"},
        "trigger_check": {"cmd": "trigger_check",
                          "kind": body.get("kind") or "idle"},
        "agent_seen": {"cmd": "agent_seen"},
        # v1.11.0: тумблер «работа не у компьютера» (пульт расширения)
        "away_work_on": {"cmd": "away_work_on"},
        "away_work_off": {"cmd": "away_work_off"},
        # v1.12.0 / v1.14.1 (Р4, R4-1): пробрасываем exe для точной привязки КЛАСС@exe.
        # v1.14.1 (Р5, R5-1): source НЕ берём из тела HTTP — иначе любой
        # локальный POST мог выдать себя за CLI и получить вайлдкард
        # «КЛАСС» (by=cli в аудите подделываем). HTTP-канал — это пульт
        # расширения, поэтому source всегда «popup»; вайлдкард остаётся
        # только каналу CLI-сокета (осознанное доверие владельца)
        "app_answer": {"cmd": "app_answer", "cls": body.get("cls"),
                        "exe": body.get("exe") or "",
                        "ok": bool(body.get("ok")),
                        "source": "popup"},
        "app_mark": {"cmd": "app_mark", "cls": body.get("cls"),
                     "exe": body.get("exe") or "",
                     "ok": bool(body.get("ok")),
                     "reset": bool(body.get("reset")),
                     "source": "popup"},
        "set_budget": {"cmd": "set_budget", "minutes": body.get("minutes")},
    }
    # None от сокета = демона нет → та же команда идёт файловым путём
    if cmd in socket_map:
        resp = _pulse_ask(socket_map[cmd])
        if resp is not None:
            return resp
    return _fallback_pulse_action(cmd, body)


def _write_conf_updates(updates):
    """Переписать ключи в hranitel.conf, сохранив комментарии файла."""
    # v1.8.0-ревью: перечитать-и-перезаписать конфиг под замком —
    # одновременные POST (правила + конфиг) не теряют правки.
    # v1.8.0-ревью (безопасность): значение с переносом строки ломало
    # конфиг (можно было вписать чужой ключ). Символы \r\n — в пробел.
    clean = {}
    for k, v in (updates or {}).items():
        clean[str(k)] = str(v).replace("\r", " ").replace("\n", " ").strip()
    updates = clean
    with _CONF_LOCK:
        conf_path = common.CONF_PATH
        os.makedirs(os.path.dirname(conf_path) or ".", exist_ok=True)
        lines = []
        seen = set()
        try:
            with open(conf_path, "r", encoding="utf-8") as f:
                for ln in f:
                    stripped = ln.strip()
                    if stripped and not stripped.startswith("#") and "=" in ln:
                        k = ln.split("=", 1)[0].strip()
                        if k in updates:
                            lines.append(f"{k} = {updates[k]}\n")
                            seen.add(k)
                            continue
                    lines.append(ln)
        except OSError:
            pass
        # ключей не было в файле — дописываем в конец
        for k, v in updates.items():
            if k not in seen:
                lines.append(f"{k} = {v}\n")
        common.save_text(conf_path, "".join(lines))
        # конфиг изменился — кэш правил сбрасываем немедленно
        rules_mod.rules_cache_drop()


def get_rules_payload():
    """Правила года для UI: значения, границы, типы полей и категории."""
    ru = rules_mod.rules()
    items = []
    for key, default, lo, hi, label in rules_mod.SPEC:
        category = RULE_CATEGORIES.get(key, "other")
        if category is None:
            continue      # v1.8.0: упразднённые правила (video_*) не показываем
        if isinstance(default, bool):
            vtype = "boolean"
        elif isinstance(default, int):
            vtype = "int"
        elif isinstance(default, float):
            vtype = "float"
        elif key == "predictor":
            vtype = "toggle"
        elif key == "log_level":
            vtype = "select"
        else:
            vtype = "string"
        items.append({
            "key": key,
            "value": ru.get(key, default),
            "default": default,
            "min": lo if lo != "" else None,
            "max": hi if hi != "" else None,
            "type": vtype,
            "options": (["on", "off"] if vtype == "toggle"
                        else (["debug", "info", "warn"] if key == "log_level" else None)),
            "label": label,
            "category": category,
        })
    return {
        "items": items,
        "computed": {
            "norm_s": ru.get("norm_s"),
            "ladder": ru.get("ladder"),
            "useful_list": ru.get("useful_list"),
        },
    }


def _mask_key(key):
    """Маска ключа API для UI: начало + «…» + последние 4 символа."""
    k = key or ""
    # полный секрет никогда не уходит в браузер
    if len(k) > 18:
        return k[:10] + "…" + k[-4:]
    return k or "—"


def get_conf_payload():
    """Конфиг для UI: общие настройки + каскад API с масками ключей."""
    conf = common.load_conf()
    cascade = common.api_cascade(conf)
    sticky = judge_mod._sticky_read()
    breaker_left = judge_mod._breaker_open()
    return {
        "general": {
            "tz": conf.get("tz", ""),
            "projects_dir": conf.get("projects_dir", "~/проекты"),
            "windows_archive_dir": conf.get("windows_archive_dir", ""),
            "user": conf.get("user", ""),
            "send_page_text": str(conf.get("send_page_text", "true")).lower() in ("true", "1", "yes", "да"),
            "page_text_exclude_domains": conf.get("page_text_exclude_domains", ""),
        },
        "apiCascade": [
            {
                "n": p["n"],
                "base": p["base"],
                "keyMasked": _mask_key(p["key"]),
                "hasKey": bool(p["key"]),
                "models": p["models"],
                "retries": p["retries"],
                "wait": p["wait"],
                "timeout": p["timeout"],
            }
            for p in cascade
        ],
        "apiSticky": sticky,
        "apiBreakerLeftS": round(breaker_left) if breaker_left else None,
    }


def get_calendar_payload(days_ahead=35):
    """Сетка календаря: неделя в прошлое + days_ahead дней вперёд."""
    state = common.load_json(common.STATE_PATH, default={})
    today = common.today_utc_date()
    start = today - timedelta(days=7)
    cells = []
    for i in range(days_ahead):
        d = start + timedelta(days=i)
        ds = d.strftime("%Y-%m-%d")
        # прошедшие дни — по якорю того дня (anchor_log), сегодня и
        # будущее — по текущему расписанию
        dtype = cal.day_type_at(state, d) if d < today else cal.day_type(state, d)
        vpath = os.path.join(common.JOURNAL_DIR, f"{ds}.verdict.json")
        verdict = None
        if os.path.exists(vpath):
            try:
                with open(vpath, "r", encoding="utf-8") as f:
                    verdict = (json.load(f) or {}).get("verdict")
            except (OSError, ValueError):
                pass
        cells.append({
            "date": ds,
            "weekday": d.weekday(),
            "type": dtype,
            "isToday": d == today,
            "isPast": d < today,
            "penalty": punish.penalty_active_for(state, ds),
            "verdict": verdict,
        })
    return {
        "days": cells,
        "anchor_log": state.get("anchor_log", []),
        "schedule": cal.schedule_of(state),
        "year_start": state.get("year_start"),
        "vacation_from": state.get("vacation_from"),
        "vacation_until": state.get("vacation_until"),
        "vacation_balance": state.get("vacation_balance", 0),
        "vacation_days_taken": state.get("vacation_days_taken", 0),
    }


def get_journal_payload(limit_days=30):
    """Журнал ~/журнал: дни, вердикты, апелляции, сводные записки."""
    jdir = common.JOURNAL_DIR
    days_map = {}
    if os.path.isdir(jdir):
        # свежие дни первыми: имена файлов — даты, сортировка обратная
        for path in sorted(glob.glob(os.path.join(jdir, "????-??-??.json")), reverse=True):
            ds = os.path.basename(path)[:10]
            try:
                with open(path, "r", encoding="utf-8") as f:
                    data = json.load(f)
            except (OSError, ValueError):
                continue
            vpath = os.path.join(jdir, f"{ds}.verdict.json")
            mpath = os.path.join(jdir, f"{ds}.md")
            verdict_obj = None
            md_text = ""
            if os.path.exists(vpath):
                try:
                    with open(vpath, "r", encoding="utf-8") as f:
                        verdict_obj = json.load(f)
                except (OSError, ValueError):
                    pass
            if os.path.exists(mpath):
                try:
                    with open(mpath, "r", encoding="utf-8") as f:
                        md_text = f.read()
                except OSError:
                    pass
            # на день: метрики, до 40 страниц, вердикт и markdown-текст
            days_map[ds] = {
                "date": ds,
                "metrics": data.get("metrics") or {},
                "pages": (data.get("pages") or [])[:40],
                "verdict": verdict_obj,
                "markdown": md_text,
            }
            if len(days_map) >= limit_days:
                break

    state = common.load_json(common.STATE_PATH, default={})
    now = _now()
    appealable = []
    # v1.8.2 (жалоба №3): до старта года апеллировать нечего — кнопки
    # быть не должно, даже если в ~/журнал остались FAIL-вердикты прошлых
    # установок (can_appeal отклоняет по той же причине).
    if state.get("year_start"):
        for ds, item in days_map.items():
            v = item.get("verdict") or {}
            if v.get("verdict") == "FAIL":
                ok, err = appeal_mod.can_appeal(ds, now, state)
                appealable.append({
                    "date": ds,
                    "canAppeal": ok,
                    "note": err,
                    "reason": v.get("reason", ""),
                    "existing": appeal_mod.appeal_for(ds, state),
                })

    summaries = []
    if os.path.isdir(jdir):
        # последние 12 сводок (сводка-*.md из того же каталога)
        for sp in sorted(glob.glob(os.path.join(jdir, "сводка-*.md")), reverse=True)[:12]:
            try:
                with open(sp, "r", encoding="utf-8") as f:
                    summaries.append({
                        "file": os.path.basename(sp),
                        "content": f.read(),
                    })
            except OSError:
                pass

    return {
        "days": list(days_map.values()),
        "appealsLog": appeal_mod.appeals_log(state),
        "appealableDays": appealable,
        "punishDetail": state.get("punish_detail", {}),
        "summaries": summaries,
    }


def get_doctor_payload(max_age=0):
    """Диагностика. max_age>0 — можно отдать кэш (частый опрос snapshot:
    doctor делает сетевые пробы и systemctl, гонять его каждые 5 секунд
    незачем).

    v1.14.3 (баг №4): ПРОСРОЧЕННЫЙ кэш больше не строится синхронно внутри
    запроса — на WSL systemctl-пробы занимали секунды и снимок (а с ним
    отклик кнопок «добавить/удалить API») подвисал. Просроченный кэш
    отдаётся сразу, обновление идёт в фоновой нити. Полный честный
    прогон остаётся у /api/doctor (max_age=0) и первого запроса.
    """
    if max_age > 0:
        with _DOCTOR_LOCK:
            data = _DOCTOR_CACHE["data"]
            age = time.time() - _DOCTOR_CACHE["ts"]
        if data is not None and age < max_age:
            return data            # свежий — как раньше
        if data is not None:
            # просрочен: старый — немедленно, новый — в фоне
            threading.Thread(target=_doctor_bg_refresh, daemon=True).start()
            return data
        # кэша нет вообще (первый запрос) — строим честно
    data = _build_doctor_payload()
    with _DOCTOR_LOCK:
        _DOCTOR_CACHE["ts"] = time.time()
        _DOCTOR_CACHE["data"] = data
    return data


def _doctor_bg_refresh():
    """Фоновое обновление кэша диагностики (один поток за раз)."""
    if not _DOCTOR_REFRESH_LOCK.acquire(blocking=False):
        return
    try:
        data = _build_doctor_payload()
        with _DOCTOR_LOCK:
            _DOCTOR_CACHE["ts"] = time.time()
            _DOCTOR_CACHE["data"] = data
    finally:
        _DOCTOR_REFRESH_LOCK.release()


def _build_doctor_payload():
    """Прогон всех проверок диагностики с хинтами «что делать».

    Конфиг, демон/год, агент, инструменты X11 и фокус приложений,
    приёмник страниц, ActivityWatch, расширение (политика/CRX),
    инструкция, архив года, каскад API, юниты systemd."""
    checks = []
    conf = common.load_conf()
    user = (conf.get("user") or "").strip()
    if not user:
        checks.append({
            "name": "Конфиг (user)",
            "ok": False,
            "detail": "user= не задан",
            "hint": "Укажите пользователя в настройках",
        })
    else:
        user_ok = False
        user_detail = f"user = {user}"
        user_hint = None
        try:
            import pwd
            pwd.getpwnam(user)
            user_ok = True
        except KeyError:
            if os.environ.get("HRANITEL_EMULATION") == "1":
                user_ok = True
                user_detail = f"user = {user} (режим эмуляции/песочницы)"
            else:
                user_ok = False
                user_detail = f"Пользователь «{user}» не найден в /etc/passwd"
                user_hint = "Проверьте параметр user= в настройках"
        except Exception:
            user_ok = True
        entry = {"name": "Конфиг (user)", "ok": user_ok, "detail": user_detail}
        if user_hint:
            entry["hint"] = user_hint
        checks.append(entry)

    # два взгляда: живой сокет демона и state.json с диска — могут
    # расходиться (демон упал после старта года)
    st_sock = _pulse_ask({"cmd": "status"})
    st_file = common.load_json(common.STATE_PATH, default={})
    if st_sock and st_sock.get("year_start"):
        checks.append({"name": "Демон Пульса (сокет)", "ok": True,
                       "detail": f"Активен, день {st_sock.get('year_day')}/{st_sock.get('year_total')}"})
    elif st_file.get("year_start"):
        checks.append({"name": "Состояние года (автономный режим)", "ok": True,
                       "detail": f"Старт {st_file.get('year_start')}, сокет демона не запущен (работает файловый режим UI)"})
    elif st_sock:
        # v1.8.2 (жалоба №5): до hranitel init это НЕ поломка — демон
        # жив, просто год ещё не начат. Раньше светилось красным и
        # путало («8/13 пройдено» на здоровой системе).
        checks.append({"name": "Демон Пульса / год", "ok": True,
                       "detail": "Пульс жив; год не начат (до hranitel init — это нормально)",
                       "hint": "Инициализация года: кнопка в Web UI или sudo hranitel init"})
    else:
        checks.append({"name": "Демон Пульса / год", "ok": False, "detail": "Демон не отвечает, год не начат",
                       "hint": "sudo systemctl status hranitel-pulse"})

    live = get_live_status()
    checks.append({
        "name": "Агент сеанса (heartbeat)",
        "ok": bool(live.get("agent_alive")),
        # v1.8.2 (жалоба №5): живость — по сокет-сердцебиению (не только
        # по xprintidle; в WSL без DISPLAY агент был «мёртв» зря)
        "detail": "Сердцебиения поступают" if live.get("agent_alive") else "Нет недавних heartbeat — агент не запущен или не доходит до сокета Пульса",
        **({"hint": "systemctl --user status hranitel-agent; группа hranitel (перезайди в WSL после установки)"} if not live.get("agent_alive") else {}),
    })

    # v1.13.0 (P3 эксплуатационщика Р3): мягкие зависимости контура
    # приложений — без wmctrl/xdotool фича «Это полезное приложение?»
    # тихо мертва (агент шлёт пустые отчёты) и владелец не отличит
    # «новых приложений нет» от «глаза агента не работают»
    import shutil as _shutil
    _missing_tools = [t for t in ("wmctrl", "xdotool")
                      if not _shutil.which(t)]
    if os.environ.get("HRANITEL_EMULATION") == "1":
        checks.append({"name": "Окна X11 (wmctrl/xdotool)", "ok": True,
                       "detail": "Режим эмуляции/песочницы — инструменты не проверяются"})
    elif not _missing_tools:
        checks.append({"name": "Окна X11 (wmctrl/xdotool)", "ok": True,
                       "detail": "Инструменты на месте — плашка приложений и учёт фокуса работают"})
    else:
        checks.append({"name": "Окна X11 (wmctrl/xdotool)", "ok": False,
                       "detail": f"Нет: {', '.join(_missing_tools)} — контур приложений («Это полезное приложение?») не работает",
                       "hint": "sudo apt install wmctrl xdotool"})
    # свежесть отчётов о фокусе (живой демон знает точный момент)
    _apps_fresh = (st_sock or {}).get("apps", {}).get("report_fresh_s") \
        if isinstance(st_sock, dict) else None
    if _apps_fresh is not None and _apps_fresh <= 30:
        checks.append({"name": "Отчёты о фокусе приложений", "ok": True,
                       "detail": f"Последний отчёт агента {_apps_fresh} с назад"})
    elif isinstance(st_sock, dict) and st_sock.get("agent_alive") \
            and not _missing_tools \
            and os.environ.get("HRANITEL_EMULATION") != "1":
        checks.append({"name": "Отчёты о фокусе приложений", "ok": False,
                       "detail": "Агент жив и инструменты есть, но отчёты об окнах не поступают — контур приложений не работает",
                       "hint": "systemctl --user restart hranitel-agent; есть ли X-сеанс (echo $DISPLAY)?"})
    else:
        checks.append({"name": "Отчёты о фокусе приложений", "ok": True,
                       "detail": "Ждём первый отчёт (нужны X-сеанс и запущенный агент)"})

    # сетевая проба приёмника 8787: метки сайтов должны отвечать
    try:
        with urllib.request.urlopen(
                "http://127.0.0.1:8787/site_mark?url=https://example.com/doctor",
                timeout=1.5) as r:
            sm = json.loads(r.read().decode("utf-8"))
        if sm.get("ok"):
            checks.append({
                "name": "Приёмник страниц (127.0.0.1:8787)",
                "ok": True,
                "detail": "Жив; метки сайтов работают",
            })
        else:
            checks.append({
                "name": "Приёмник страниц (127.0.0.1:8787)",
                "ok": False,
                "detail": "Отвечает, но метки сайтов не работают",
                "hint": "systemctl --user restart hranitel-pages",
            })
    except Exception:
        checks.append({
            "name": "Приёмник страниц (127.0.0.1:8787)",
            "ok": False,
            "detail": "Не отвечает (в веб-песочнице служба может быть не запущена)",
            "hint": "Проверьте службу hranitel-pages",
        })

    # ActivityWatch: какие корзины-вотчеры реально созданы (окна/AFK/сайты)
    try:
        with urllib.request.urlopen(common.AW_URL + "/api/0/buckets", timeout=1.5) as r:
            buckets = json.loads(r.read().decode("utf-8")) or {}
        kinds = {((m or {}).get("type") or "") for m in buckets.values()}
        need = {"currentwindow", "afkstatus", "web.tab.current"}
        missing = sorted(need - kinds)
        if missing:
            miss_ru = ", ".join(
                {"currentwindow": "окна", "afkstatus": "AFK",
                 "web.tab.current": "сайты"}.get(k, k)
                for k in missing)
            hint = ("Служба hranitel-aw падает? journalctl --user "
                    "-u hranitel-aw -n 30")
            if "web.tab.current" in missing:
                hint = ("Корзина «сайты» появится, когда расширение "
                        "ActivityWatch поставится из магазина браузера "
                        "(инструкция §4.5); окна/AFK — journalctl "
                        "--user -u hranitel-aw -n 30")
            checks.append({
                "name": "ActivityWatch (5600)",
                "ok": False,
                "detail": f"Корзин: {len(buckets)}, нет вотчеров: {miss_ru}",
                "hint": hint,
            })
        else:
            # v1.14.7 (баг-репорт 2026-12-05): «все вотчеры на месте»
            # теперь с ЧЕСТНОЙ деталью — какой клиент ведёт «сайты» и
            # когда был последний бит данных (last_updated корзины).
            # Корзину web.tab.current создаёт браузерное расширение
            # ActivityWatch (aw-client-web) — в том числе из браузера
            # на стороне Windows через mirrored-сеть (.wslconfig с
            # networkingMode=mirrored, v1.14.3); встроенные вотчеры
            # aw-qt её не создают никогда.
            def _last_bit_ru(meta):
                try:
                    lu = (meta or {}).get("last_updated") or ""
                    age = time.time() \
                        - datetime.fromisoformat(lu).timestamp()
                except (ValueError, TypeError):
                    return "бита не было"
                if age < -300:
                    return "часы разошлись (бит из будущего)"
                age = max(0.0, age)
                if age < 60:
                    return f"бит {int(age)} с назад"
                if age < 3600:
                    return f"бит {int(age // 60)} мин назад"
                if age < 86400:
                    return f"бит {age / 3600:.1f} ч назад"
                return f"бит {age / 86400:.1f} дн назад"

            def _freshest(btype):
                best = None
                for meta in buckets.values():
                    if (meta or {}).get("type") == btype:
                        if best is None or str((meta or {}).get("last_updated") or "") \
                                > str((best or {}).get("last_updated") or ""):
                            best = meta
                return best

            web = _freshest("web.tab.current") or {}
            checks.append({
                "name": "ActivityWatch (5600)", "ok": True,
                "detail": (f"Все вотчеры на месте (корзин: {len(buckets)}); "
                           f"окна: {_last_bit_ru(_freshest('currentwindow'))}, "
                           f"AFK: {_last_bit_ru(_freshest('afkstatus'))}, "
                           f"сайты: {(web.get('client') or 'расширение браузера')} — "
                           f"{_last_bit_ru(web)}"),
                "hint": ("«Сайты» ведёт браузерное расширение ActivityWatch "
                         "(aw-client-web), не aw-qt: если в WSL-Яндексе его "
                         "нет — пишет браузер на Windows через mirrored-"
                         "сеть (§4.5); кто пишет: curl localhost:5600/api/0/"
                         "buckets/aw-watcher-web-*/events?limit=3"),
            })
    except Exception:
        checks.append({
            "name": "ActivityWatch (5600)", "ok": False,
            "detail": "REST API недоступен (localhost:5600) — служба hranitel-aw не работает",
            "hint": "journalctl --user -u hranitel-aw -n 30 — вероятно, падает трей-иконка (v1.8.1-r8 лечит offscreen)",
        })

    checks.append({
        "name": "База страниц (pages.db)",
        "ok": os.path.exists(common.PAGES_DB),
        "detail": common.PAGES_DB if os.path.exists(common.PAGES_DB) else "База ещё не создана",
    })

    # v1.14.8: нотации — Pocket TTS (паритет с CLI-доктором). Сервер
    # привязывает порт ПОСЛЕ загрузки модели: первые минуты после
    # старта WSL он «не отвечает», хотя служба жива — различаем
    # состояния (active/грузит модель, перезапускается, выключена).
    try:
        import tts_pocket as _tts
        if _tts.available():
            checks.append({
                "name": "Нотации (Pocket TTS)", "ok": True,
                "detail": "Сервер озвучки жив; модель загружена",
            })
        else:
            state = _tts.service_state()
            if state == "active":
                checks.append({
                    "name": "Нотации (Pocket TTS)", "ok": True,
                    "detail": "Служба запущена, грузит модель — норма "
                               "первые минуты после загрузки WSL (до 10 мин)",
                    "hint": "Повторите диагностику через пару минут; "
                            "медленнее 10 мин — journalctl -u hranitel-tts -e",
                })
            elif state in ("activating", "failed"):
                tail = _tts.journal_tail(4)
                checks.append({
                    "name": "Нотации (Pocket TTS)", "ok": False,
                    "detail": "Служба перезапускается/падает "
                              f"(состояние: {state})",
                    "hint": (tail or "journalctl -u hranitel-tts -e"),
                })
            elif state == "inactive":
                checks.append({
                    "name": "Нотации (Pocket TTS)", "ok": False,
                    "detail": "Служба озвучки выключена",
                    "hint": "sudo systemctl enable --now hranitel-tts",
                })
            else:
                checks.append({
                    "name": "Нотации (Pocket TTS)", "ok": False,
                    "detail": "Сервер Pocket TTS не отвечает (8791)",
                    "hint": "systemctl status hranitel-tts; "
                            "journalctl -u hranitel-tts -e; hranitel tts-test",
                })
    except Exception:
        checks.append({
            "name": "Нотации (Pocket TTS)", "ok": False,
            "detail": "Не удалось проверить Pocket TTS",
            "hint": "systemctl status hranitel-tts; hranitel tts-test",
        })

    # v1.8.1-r8: честная живость расширения — не «страниц нет», а
    # «был на связи N мин назад» (жалоба 2026-12-02 «враки: браузер
    # открыт и расширение включено, а панель твердит „молчит“»).
    try:
        age = common.ext_seen_age_s()
    except Exception:
        age = None
    if age is None:
        checks.append({
            "name": "Расширение браузера",
            "ok": False,
            "detail": "Ни одного контакта: расширение не ставилось или выключено",
            "hint": "Перезапусти Яндекс Браузер — расширение ставится политикой автоматически (§4.1); запасной путь — режим разработчика",
        })
    elif age <= 120:
        checks.append({
            "name": "Расширение браузера",
            "ok": True,
            "detail": f"На связи ({int(age)} с назад)",
        })
    else:
        checks.append({
            "name": "Расширение браузера",
            "ok": False,
            "detail": f"Последний контакт {int(age // 60)} мин назад — браузер закрыт или расширение выключено",
            "hint": "Если браузер открыт — проверьте значок Хранителя; при переустановке запусти sudo bash install.sh (политика расширения обновится)",
        })

    # v1.8.2 (жалоба №1/№7): расширение без режима разработчика —
    # проверка контура: политика corporate-браузера + CRX + манифест.
    # v1.14.2: политика имеет смысл только на corporate-браузере; кроме
    # того, проверяем, что расширение ДЕЙСТВИТЕЛЬНО появилось в профиле
    # (инцидент «политика есть, расширения нет»).
    policy_path = "/etc/opt/yandex/browser/policies/managed/hranitel.json"
    crx_dir = os.path.abspath(os.path.join(CORE_DIR, "..", "crx"))
    crx_ok = os.path.isfile(os.path.join(crx_dir, "hranitel.crx")) \
        and os.path.isfile(os.path.join(crx_dir, "updates.xml"))
    pol_entry = None
    ext_id = None
    try:
        with open(policy_path, encoding="utf-8") as f:
            pol = json.load(f)
        ext_ids = pol.get("ExtensionInstallForcelist") or []
        if ext_ids:
            ext_id = ext_ids[0].split(";")[0].split(":")[0]
            valid = (len(ext_ids) == 1 and ";http://127.0.0.1:8788/crx/updates.xml"
                     in ext_ids[0])
            pol_entry = {"name": "Политика расширения (corporate-браузер)",
                         "ok": crx_ok and valid,
                         "detail": f"Принудительная установка включена (ID {ext_id})"
                                   + ("" if crx_ok else ", но CRX не собран")
                                   + ("" if valid else ", но запись политики невалидна")}
            if not crx_ok:
                pol_entry["hint"] = "sudo bash install.sh — пересоберёт CRX"
            elif not valid:
                pol_entry["hint"] = "sudo bash install.sh перепишет политику"
        else:
            pol_entry = {"name": "Политика расширения (corporate-браузер)",
                         "ok": False,
                         "detail": "Файл есть, список установки пуст",
                         "hint": "sudo bash install.sh"}
    except OSError:
        pol_entry = {"name": "Политика расширения (corporate-браузер)",
                     "ok": False,
                     "detail": "Нет " + policy_path,
                     "hint": "sudo bash install.sh создаст политику — расширение встанет без режима разработчика"}
    except ValueError:
        pol_entry = {"name": "Политика расширения (corporate-браузер)",
                     "ok": False,
                     "detail": "Файл политики не читается как JSON",
                     "hint": "sudo bash install.sh перепишет файл"}
    checks.append(pol_entry)
    checks.append({
        "name": "CRX расширения (/crx)",
        "ok": crx_ok,
        "detail": (f"{crx_dir}/hranitel.crx + updates.xml готовы"
                   if crx_ok else "CRX/манифест не собраны"),
        **({"hint": "sudo bash install.sh (core/mkcrx.py соберёт пакет)"} if not crx_ok else {}),
    })

    # v1.14.2: расширение реально в профиле? location=7 — установлено
    # политикой (не удалить/не отключить). До первого запуска браузера
    # профиля может не быть — это честное «ещё не поставилось».
    if ext_id and user:
        _found = None
        try:
            import glob as _glob
            import pwd as _pwd
            _home = _pwd.getpwnam(user).pw_dir
            for _pref in _glob.glob(os.path.join(
                    _home, ".config", "yandex-browser", "*", "Preferences")):
                try:
                    with open(_pref, encoding="utf-8") as _f:
                        _d = json.load(_f)
                except Exception:
                    continue
                _s = ((_d.get("extensions") or {}).get("settings") or {}).get(ext_id)
                if _s:
                    _found = _s
                    break
        except Exception:
            _found = None
        if _found is None:
            checks.append({
                "name": "Расширение в профиле браузера",
                "ok": False,
                "detail": "В профиле нет — браузер ещё не запускался или установка не прошла",
                "hint": "Открой Яндекс Браузер для организаций, заверши приветствие и перезапусти его; затем проверь browser://extensions",
            })
        else:
            _loc = _found.get("location")
            checks.append({
                "name": "Расширение в профиле браузера",
                "ok": _loc == 7,
                "detail": f"Установлено (location={_loc})"
                          + ("" if _loc == 7 else " — не политикой, можно отключить"),
                **({"hint": "sudo bash install.sh — перепишет политику и переустановит расширение"}
                   if _loc != 7 else {}),
            })

    # v1.8.2 (жалоба №6): инструкция должна быть на месте — Web UI
    # показывает её из /opt/hranitel/docs.
    doc_path = os.path.abspath(os.path.join(CORE_DIR, "..", "docs", "ИНСТРУКЦИЯ.md"))
    checks.append({
        "name": "Инструкция (/opt/hranitel/docs)",
        "ok": os.path.isfile(doc_path),
        "detail": "ИНСТРУКЦИЯ.md на месте" if os.path.isfile(doc_path)
                  else "ИНСТРУКЦИЯ.md не найдена — кнопка «Инструкция» не сможет её показать",
        **({"hint": "sudo bash install.sh (установщик v1.8.2 проверяет копирование и скажет, если файлов нет)"} if not os.path.isfile(doc_path) else {}),
    })

    dest = (conf.get("windows_archive_dir") or "").strip()
    if dest:
        dd = common.expand(dest)
        arch_ok, arch_why = year_mod._archive_dest_ok(dd)
        checks.append({
            "name": "Каталог архива года",
            "ok": arch_ok,
            "detail": f"{dest} — {arch_why}",
            **({"hint": "Назначьте смонтированный внешний раздел вне дома ученика"} if not arch_ok else {}),
        })
    elif st_file.get("year_start") or (st_sock or {}).get("year_start"):
        checks.append({"name": "Каталог архива года", "ok": False, "detail": "windows_archive_dir не задан", "hint": "Укажите путь в настройках (раздел Windows для архива года)"})
    else:
        # v1.8.2: до старта года путь архива ещё не нужен — не пугаем
        checks.append({"name": "Каталог архива года", "ok": True, "detail": "Не задан (укажете при инициализации года — это нормально)", "hint": "Раздел Windows для финального архива выбирается в мастере инициализации"})

    # без ЖИВЫХ ключей каскада вечерний судья наружу не пойдёт
    # v1.14.3 (баг №3): точки с заглушками «ВСТАВЬ_СВОЙ_КЛЮЧ…» раньше
    # считались настроенными — «Настроено точек: 2» при пустых ключах
    pts = common.api_cascade(conf)
    usable = [p for p in pts if p.get("key")]
    if usable:
        detail = (f"Настроено точек: {len(usable)} "
                  f"(живой пинг: sudo hranitel api test)")
        if len(pts) > len(usable):
            detail += f"; ещё {len(pts) - len(usable)} без ключей"
        checks.append({"name": "Каскад ИИ-судьи", "ok": True, "detail": detail})
    else:
        checks.append({
            "name": "Каскад ИИ-судьи",
            "ok": False,
            "detail": (f"Точек {len(pts)}, ключей нет (заглушки/пусто) — "
                       "ИИ-запросы наружу не уйдут"
                       if pts else "Каскад API пуст"),
            "hint": "Впиши ключи: Web UI → Настройки → API или "
                    "sudo hranitel api add (проверка: sudo hranitel api test)",
        })

    # статус юнитов — только там, где есть systemd
    if os.path.isdir("/run/systemd/system"):
        import subprocess
        # v1.14.3 (баг №4): ОДИН вызов systemctl вместо четырёх — в WSL
        # каждый is-active стоит сотни мс, четыре подряд держали ответ
        # снимка (и вместе с ним клики UI) секундами
        units = ("hranitel-pulse", "hranitel-evening.timer",
                 "hranitel-year.timer", "hranitel-ui")
        try:
            r = subprocess.run(["systemctl", "is-active", *units],
                               capture_output=True, text=True, timeout=3)
            states = (r.stdout or "").split()
        except Exception:
            states = []
        for unit, state in zip(units, states):
            active = state == "active"
            checks.append({
                "name": f"Служба {unit}",
                "ok": active,
                "detail": "active" if active else (state or "inactive"),
                **({"hint": f"sudo systemctl enable --now {unit}"} if not active else {}),
            })

    return {
        "checks": checks,
        "passed": sum(1 for c in checks if c["ok"]),
        "total": len(checks),
        "isWsl": wsl_mod.is_wsl(),
    }


def get_year_check_payload():
    """Стадия года (ok/warning/due), архив и маркер сноса ОС."""
    conf = common.load_conf()
    state = common.load_json(common.STATE_PATH, default={})
    yd = year_mod.year_day(state)
    total = year_mod.year_days_total()
    days_left = max(0, total - yd) if yd is not None else None
    if yd is None:
        stage = "not_started"
    elif yd >= total:
        stage = "due"
    elif yd >= total - 7:
        stage = "warning"
    else:
        stage = "ok"
    dest = (conf.get("windows_archive_dir") or "").strip()
    if dest:
        arch_ok, arch_note = year_mod._archive_dest_ok(common.expand(dest))
    else:
        arch_ok, arch_note = False, "windows_archive_dir не задан"
    wipe_marker = common.load_json(common.WIPE_PATH, default=None)
    return {
        "year_day": yd,
        "year_total": total,
        "days_left": days_left,
        "stage": stage,
        "archive_dir": dest,
        "archive_ok": arch_ok,
        "archive_note": arch_note,
        "real_wipe": bool(year_mod.REAL_WIPE),
        "os_lockdown": bool(state.get("os_lockdown")),
        "lockdown_reason": state.get("lockdown_reason"),
        "wipe_marker": wipe_marker if wipe_marker else None,
    }


def get_pages_payload(query="", limit=80):
    """Поиск по базе посещённых страниц (pages.db, только чтение)."""
    limit = max(1, min(200, int(limit or 80)))
    if not os.path.exists(common.PAGES_DB):
        return {"items": [], "total": 0, "dbExists": False}
    try:
        # открываем БД в mode=ro — UI не может испортить базу приёмника
        con = sqlite3.connect(f"file:{common.PAGES_DB}?mode=ro", uri=True)
        cols = {row[1] for row in con.execute("PRAGMA table_info(pages)").fetchall()}
        has_domain = "domain" in cols
        q = (query or "").strip()
        sel_cols = "id, ts, url, title, text, incognito" + (", domain" if has_domain else "")
        if q:
            like = f"%{q}%"
            total = con.execute(
                "SELECT COUNT(*) FROM pages WHERE url LIKE ? OR title LIKE ? OR text LIKE ?",
                (like, like, like),
            ).fetchone()[0]
            rows = con.execute(
                f"SELECT {sel_cols} FROM pages WHERE url LIKE ? OR title LIKE ? OR text LIKE ? ORDER BY ts DESC, id DESC LIMIT ?",
                (like, like, like, limit),
            ).fetchall()
        else:
            total = con.execute("SELECT COUNT(*) FROM pages").fetchone()[0]
            rows = con.execute(
                f"SELECT {sel_cols} FROM pages ORDER BY ts DESC, id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        con.close()
        items = []
        for r in rows:
            url = r[2] or ""
            dom = r[6] if (has_domain and len(r) > 6 and r[6]) else (urllib.parse.urlsplit(url).netloc or "")
            items.append({
                "id": r[0],
                "ts": r[1],
                "url": url,
                "title": r[3] or "",
                "snippet": (r[4] or "")[:240],
                "incognito": bool(r[5]),
                "domain": dom,
            })
        return {"items": items, "total": total, "dbExists": True}
    except sqlite3.Error as e:
        return {"items": [], "total": 0, "dbExists": True, "error": str(e)}


def get_docs_payload():
    """Текст ИНСТРУКЦИЯ.md из docs/ для экрана «Инструкция»."""
    doc_path = os.path.abspath(os.path.join(CORE_DIR, "..", "docs", "ИНСТРУКЦИЯ.md"))
    try:
        with open(doc_path, "r", encoding="utf-8") as f:
            content = f.read()
        return {"ok": True, "title": "Инструкция — Хранитель оболочки", "content": content}
    except OSError as e:
        # v1.8.2 (жалоба №6): файл пропал на машине ученика — говорим
        # ЧТО делать, а не только «не удалось»
        return {
            "ok": False, "title": "Инструкция",
            "content": (
                "Не удалось прочитать инструкцию: " + str(e)
                + "\n\nФайл должен лежать в /opt/hranitel/docs/" 
                "ИНСТРУКЦИЯ.md. Если его нет — переустановите систему:"
                "  sudo bash install.sh\n(установщик v1.8.2 проверяет"
                " копирование и скажет, если что-то не так)."),
        }


def get_logs_payload(limit=120):
    """События Пульса + хвосты журналов компонентов и API-инцидентов."""
    today = common.day_str()
    # v1.14.5: события сегодняшнего дня лежат в КОНЦЕ журнала — читаем
    # хвост (1 МиБ хватает на самый насыщенный день) и фильтруем по
    # датам местного дня, как read_events; прежний полный проход по
    # годовому журналу на каждом опросе — со секундами CPU на слабой
    # машине (ui.log: snapshot ms=3000).
    needles = None
    try:
        start_s, end_s = common.local_day_bounds(today)
        sd = datetime.fromisoformat(start_s).astimezone(timezone.utc).date()
        ed = datetime.fromisoformat(end_s).astimezone(timezone.utc).date()
        needles = {f'"{(sd + timedelta(days=i)).isoformat()}T'
                   for i in range((ed - sd).days + 1)}
    except ValueError:
        needles = {f'"{today}T'}
    events = []
    for line in _tail_lines(common.PULSE_LOG, max_bytes=1048576):
        if needles is not None and not any(n in line for n in needles):
            continue
        line = line.strip()
        if not line:
            continue
        try:
            events.append(json.loads(line))
        except ValueError:
            continue
    # событий дня нет — показываем хвост всего журнала Пульса
    if not events:
        events = common.read_events(common.PULSE_LOG)[-limit:]
    else:
        events = events[-limit:]
    events.reverse()

    log_dir = logs._log_dir()
    # v1.14.5: только хвосты (по 64 КиБ) — файл до ротации 5 МиБ
    # читался целиком на КАЖДОМ опросе снимка (баг №4, тормоза UI)
    component_logs = {}
    for comp in ("pulse", "judge", "punish", "report", "receiver",
                 "cli", "year", "sound"):
        p = os.path.join(log_dir, f"{comp}.log")
        if os.path.exists(p):
            lines = _tail_lines(p)[-80:]
            if lines:
                component_logs[comp] = list(reversed(lines))
    agent_p = os.path.join(logs._agent_log_dir(), "agent.log")
    if os.path.exists(agent_p):
        lines = _tail_lines(agent_p)[-80:]
        if lines:
            component_logs["agent"] = list(reversed(lines))

    api_incidents = []
    inc_path = os.path.join(common.JOURNAL_DIR, "API_инциденты.log")
    if os.path.exists(inc_path):
        api_incidents = list(reversed(_tail_lines(inc_path)[-80:]))

    return {
        "pulseEvents": events,
        "componentLogs": component_logs,
        "apiIncidents": api_incidents,
    }


# --------------------------------------------- v1.8.0: новые слои данных

def get_ext_state():
    """Компактное состояние для расширения (опрос каждые 5 секунд).

    Лёгкий эндпоинт: статус дня + висящая капча + непрочитанные
    уведомления + параметры битов. Полный snapshot не гоняем —
    расширение опрашивает часто.
    """
    st = get_live_status()
    ru = rules_mod.rules()
    # v1.14.5 (баг №4): опрос расширением/пультом каждые 5-15 с —
    # статус живой, уведомления хвостом; кэшировать нечего сверх этого
    unread = [n for n in read_notifications(limit=40) if not n.get("read")]
    cap = st.get("captcha") or {}
    un = st.get("unuseful") or {}
    return {
        "ok": True,
        "date": st.get("date"),
        "cycle": st.get("cycle"),
        "year_day": st.get("year_day"),
        "year_total": st.get("year_total"),
        "state": st.get("state"),
        "shift_not_started": bool(st.get("shift_not_started")),
        "work_s": st.get("work_s", 0),
        "norm_s": st.get("norm_s"),
        "break_s": st.get("break_s", 0),
        "clean_work_s": un.get("clean_work_s", st.get("work_s", 0)),
        "unuseful_s": un.get("s", 0),
        "penalty_day": bool(st.get("penalty_day")),
        "xp_norm": st.get("xp_norm"),
        "xp_skip": st.get("xp_skip"),
        "skips_year": st.get("skips_year", 0),
        "fails_year": st.get("fails_year", 0),
        "vacation_active": bool(st.get("vacation_active")),
        "captcha": {
            "pending": bool(cap.get("pending")),
            "kind": cap.get("kind"),
            "id": cap.get("id"),
            "deadline_in": cap.get("deadline_in"),
        },
        # v1.11.0: тумблер «работа не у компьютера» — капчи АФК
        # не приходят в любом режиме, тишина считается работой
        "away_work": bool(st.get("away_work")),
        # v1.12.0: приложения — фокус и висящая плашка для баннера пульта
        "apps": {
            "focus": (st.get("apps") or {}).get("focus"),
            "pending": (st.get("apps") or {}).get("pending"),
        },
        "site_beat_s": int(ru.get("site_beat_s", 60)),
        "notifications": unread[-10:],
        "predict": st.get("predict"),
    }


def get_site_marks_payload():
    """Метки сайтов из базы страниц + белый список из правил года."""
    ru = rules_mod.rules()
    marks = []
    err = None
    try:
        if os.path.exists(common.PAGES_DB):
            marks = receiver_mod.marks_list(limit=500)
        else:
            err = "база страниц ещё не создана (открой браузер с расширением)"
    except sqlite3.OperationalError as e:
        err = f"таблица меток недоступна: {e}"
    except Exception as e:                      # noqa: BLE001
        err = str(e)[:200]
    return {
        "ok": err is None,
        "marks": marks,
        "whitelist": ru.get("useful_list") or [],
        "error": err,
    }


def get_app_marks_payload():
    """v1.12.0: реестр меток приложений + текущий фокус/статистика дня."""
    ru = rules_mod.rules()
    marks = common.app_marks_load()
    try:
        day = daylog.replay_day(common.day_str())
        ok_hosts = {h: round(x) for h, x in
                    (day.get("app_ok_hosts") or {}).items()}
        ok_s = round(day.get("app_ok_s", 0))
        focus = day.get("app_focus") or None
        pending = ((day.get("app_gate") or {}).get("cls") or None)
    except Exception:                           # noqa: BLE001
        ok_hosts, ok_s, focus, pending = {}, 0, None, None
    return {
        "ok": True,
        "approved": marks["approved"],
        "denied": marks["denied"],
        "whitelist": ru.get("useful_app_list") or [],
        "focus": focus,
        "pending": pending,
        "ok_s": ok_s,
        "ok_hosts": ok_hosts,
    }


def set_site_mark(host, section, useful):
    """Поставить метку из UI (журнал → «Страницы и метки»).

    Переиспользует логику приёмника: те же правила «корень покрывает
    сайт», тот же upsert. База страниц принадлежит ученику; сервер
    UI пишет в неё короткой транзакцией (WAL не блокирует приёмник).
    """
    host = str(host or "").strip().lower()[:100]
    section = str(section or "").strip().lower()[:60]
    if not host or "." not in host:
        return {"ok": False, "error": "Нужен домен сайта."}
    if not os.path.exists(common.PAGES_DB):
        return {"ok": False,
                "error": "База страниц ещё не создана — метки появятся "
                         "после первого захода в браузере с расширением."}
    url = f"https://{host}/{section}" if section else f"https://{host}/"
    return receiver_mod.mark_set(url, useful, source="ui")


def get_xp_history():
    """Годовая история XP нормы: вердикты, лестница, амнистии.

    Точки строятся из punish_detail (списание дня) и appeals_log
    (принятая апелляция возвращает фактическое списание). Текущее
    значение — из state.json (источник истины).
    """
    state = common.load_json(common.STATE_PATH, default={})
    ru = rules_mod.rules()
    detail = state.get("punish_detail") or {}
    # индекс апелляций по дате: принятая возвращает списание того дня
    appeals = {a.get("date"): a for a in appeal_mod.appeals_log(state)
               if isinstance(a, dict)}
    start = round(float(ru["xp_norm_start"]), 2)
    points = []
    xp = start
    # реконструкция графика: дни по возрастанию, дельты punish_detail
    for ds in sorted(detail):
        d = detail[ds] or {}
        try:
            delta = float(d.get("xp_delta") or 0)
        except (TypeError, ValueError):
            delta = 0.0
        a = appeals.get(ds)
        appeal_status = a.get("status") if a else None
        if appeal_status == "accept":
            # амнистия возвращает фактическое списание (кламп в 0)
            try:
                xp_before = float(d.get("xp_before", xp))
                returned = round(xp_before
                                 - max(0.0, round(xp_before + delta, 2)), 2)
                delta = round(delta + returned, 2)
            except (TypeError, ValueError):
                pass
        xp = max(0.0, round(xp + delta, 2))
        points.append({"date": ds, "verdict": d.get("verdict"),
                       "delta": round(delta, 2), "xp": xp,
                       "appeal": appeal_status})
    # текущее значение — из state.json (источник истины); график — реконструкция
    current = state.get("xp_norm")
    return {
        "ok": True,
        "start": start,
        "current": round(float(current), 2) if current is not None else xp,
        "points": points,
    }


_SERVICE_UNITS = {
    "pulse": "hranitel-pulse.service",
    "evening": "hranitel-evening.service",
    "ui": "hranitel-ui.service",
    "year": "hranitel-year.service",
    "agent": "user:hranitel-agent.service",
    "pages": "user:hranitel-pages.service",
    "aw": "user:hranitel-aw.service",
}


def get_service_logs(unit_key, limit=200):
    """Последние строки journalctl по службе (экран «Диагностика»)."""
    limit = max(20, min(500, int(limit or 200)))
    spec = _SERVICE_UNITS.get(str(unit_key or "").strip().lower())
    if not spec:
        return {"ok": False,
                "error": f"Неизвестная служба: {unit_key}. "
                         f"Доступны: {', '.join(sorted(_SERVICE_UNITS))}"}
    if os.environ.get("HRANITEL_EMULATION") == "1" or \
            not os.path.isdir("/run/systemd/system"):
        return {"ok": True, "unit": spec, "lines": [],
                "note": "journalctl недоступен (эмуляция/без systemd)"}
    try:
        # юниты ученика — фильтр по _SYSTEMD_USER_UNIT, системные — флаг -u
        if spec.startswith("user:"):
            cmd = ["journalctl", f"_SYSTEMD_USER_UNIT={spec[5:]}",
                   "-n", str(limit), "--no-pager", "-o", "short-iso"]
        else:
            cmd = ["journalctl", "-u", spec, "-n", str(limit),
                   "--no-pager", "-o", "short-iso"]
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
        lines = [ln for ln in (r.stdout or "").splitlines() if ln.strip()]
        return {"ok": True, "unit": spec, "lines": lines[-limit:]}
    except Exception as e:                      # noqa: BLE001
        return {"ok": False, "unit": spec, "error": str(e)[:200]}


# v1.8.0-r7 (инцидент 2026-12-02 «Failed to get the path for 1001"):
# Chromium-браузер умирал ДО окна с FATAL:path_service — 1001 это
# chrome::DIR_USER_DATA: браузер не смог СОЗДАТЬ каталог профиля
# ~/.config/yandex-browser, потому что сам ~/.config ученика на
# чистой системе создал установщик (mkdir от root в шаге
# пользовательских служб), а chown касался только systemd-подкаталога.
# Ученик не может писать в root-own каталог — отсюда одинаковый крах
# ВО ВСЕХ путях запуска: кнопка UI, ярлык Пуска WSLg, терминал.


def _browser_log_path():
    """Куда писать вывод браузера (r7): stderr больше не глушим DEVNULL."""
    cands = []
    env_dir = (os.environ.get("HRANITEL_LOG_DIR") or "").strip()
    if env_dir:
        cands.append(os.path.join(env_dir, "browser.log"))
    cands.extend(("/var/log/hranitel/browser.log",
                  "/tmp/hranitel-browser.log"))
    for p in cands:
        try:
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "a"):
                pass
            return p
        except OSError:
            continue
    return None


def _fix_xdg_ownership(user, pw):
    """Самолечение кнопки: ~/.config/~/.cache ученика — его собственность.

    Возвращает список выполненных правок (для уведомления); пустой —
    окружение в порядке или мы не root (не трогаем).
    """
    notes = []
    if os.geteuid() != 0:
        return notes
    for rel in (".config", ".cache"):
        d = os.path.join(pw.pw_dir, rel)
        try:
            if os.path.isdir(d):
                n_fixed = 0
                if os.stat(d).st_uid != pw.pw_uid:
                    shutil.chown(d, user, user)
                    n_fixed += 1
                for root, dirs, files in os.walk(d):
                    for name in dirs + files:
                        p2 = os.path.join(root, name)
                        try:
                            if os.stat(p2).st_uid != pw.pw_uid:
                                shutil.chown(p2, user, user)
                                n_fixed += 1
                        except OSError:
                            pass
                if n_fixed:
                    notes.append(f"владение {d} исправлено ({n_fixed})")
            elif not os.path.exists(d):
                os.makedirs(d)
                shutil.chown(d, user, user)
                notes.append(f"создан {d}")
        except OSError:
            pass
    return notes


def _browser_watchdog(proc, browser, log_path):
    """Браузер умер в первые 12 секунд — крах запуска или передача?

    v1.8.1-r8 (жалоба 2026-12-02 «сказал, что браузер упал, хотя
    запустился»): Chromium при УЖЕ РАБОТАЮЩЕМ экземпляре просто
    передаёт ему URL и выходит мгновенно С КОДОМ 0 — это норма,
    а не падение. Падение (FATAL/SIGTRAP) — это код != 0.
    Раньше вывод уходил в DEVNULL и крах был невидим: телеметрия +
    уведомление показывают причину (как «Failed to get the path …»).
    """
    try:
        rc = proc.wait(timeout=12)
    except subprocess.TimeoutExpired:
        return                      # жив дольше 12 с — стартовал нормально
    if rc == 0:
        # быстрый выход с нулём: URL передан живому браузеру (или
        # ученик сам закрыл окно в первую секунду) — НЕ «падение»
        try:
            telemetry_mod.record("browser_launch_handoff",
                                 browser=browser, rc=rc)
        except Exception:           # noqa: BLE001
            pass
        return
    # хвост лога запуска — единственная зацепка о причине краха
    tail = ""
    if log_path:
        try:
            with open(log_path, encoding="utf-8", errors="replace") as f:
                lines = [l for l in f.read().splitlines() if l.strip()]
            tail = " | ".join(lines[-6:])[-400:]
        except OSError:
            pass
    try:
        telemetry_mod.record("browser_launch_failed",
                             browser=browser, rc=rc, error=tail)
        append_notification(
            "browser_launch_failed", "Браузер не запустился",
            f"{browser} упал сразу после запуска (код {rc}). "
            + (f"Последние строки: {tail}. " if tail else "")
            + (f"Лог: {log_path}." if log_path else ""),
            severity="warn")
    except Exception:               # noqa: BLE001
        pass


def launch_browser():
    """Кнопка «Открыть браузер»: запустить браузер от имени ученика.

    WSL: окно уходит на рабочий стол Windows через WSLg (DISPLAY=:0).
    Железо: обычный запуск в сеансе ученика. Не ждём завершения.

    v1.8.0-r7: (1) ДО запуска чинится владение ~/.config/~/.cache
    (инцидент «path 1001»); (2) HOME задаётся явно из passwd —
    не полагаемся на то, что runuser унаследует правильный дом;
    (3) вывод браузера пишется в лог, ранний крах ловит сторож
    и сообщает телеметрией/уведомлением, а не молчит в DEVNULL.
    """
    if os.environ.get("HRANITEL_EMULATION") == "1":
        return {"ok": True, "emulated": True}
    conf = common.load_conf()
    user = (conf.get("user") or "").strip()
    if not user:
        return {"ok": False, "error": "user не задан в конфиге"}
    try:
        pw = pwd.getpwnam(user)
    except KeyError:
        return {"ok": False, "error": f"пользователь «{user}» не найден"}
    home = pw.pw_dir or f"/home/{user}"
    fixed = _fix_xdg_ownership(user, pw)
    if fixed:
        append_notification(
            "browser_env_fixed", "Окружение браузера починено",
            "Кнопка сама вылечила права на домашние каталоги ученика "
            "(инцидент «path 1001»): " + "; ".join(fixed),
            severity="info")
    url = "http://127.0.0.1:8788/"
    log_path = _browser_log_path()
    # v1.8.1-r8: доп. флаги запуска из конфига (browser_flags, через
    # пробел, без «--») — для слабых ноутбуков в WSL рекомендованы
    # «disable-gpu process-per-site» (плавнее прокрутка, меньше RAM);
    # и язык интерфейса: Яндекс Браузер берёт язык из LANG среды, в WSL
    # тот бывает пуст — шлём --lang=ru явно (жалоба «не смог сделать ру»).
    extra = []
    for flag in (conf.get("browser_flags") or "").split():
        extra.append("--" + flag.lstrip("-"))
    # v1.14.4 (баг-репорт №3): скролл колёсиком в WSLg. Chromium под
    # XWayland теряет дробные дельты колеса RDP (клик срабатывает
    # «редко»). Лечение — нативный Wayland-бэкенд: ozone-platform-hint
    # заставляет браузер идти мимо XWayland, колесо приходит дискретно.
    # Отключается ключом browser_ozone = false в конфиге.
    try:
        ozone_on = str(conf.get("browser_ozone", "true")).strip().lower() \
            not in ("false", "0", "no", "off")
    except Exception:
        ozone_on = True
    wslg = os.path.exists("/mnt/wslg")
    if ozone_on and wslg and \
            "--ozone-platform" not in extra and "--ozone" not in extra:
        extra.append("--ozone-platform-hint=auto")
    # browser_lang: ключа нет → по умолчанию «ru»; ключ пустой →
    # НЕ шлём --lang (браузер возьмёт язык из локали сам)
    lang_raw = conf.get("browser_lang")
    lang = ("ru" if lang_raw is None else str(lang_raw)).strip().lower()
    for browser in ("yandex-browser-corporate", "yandex-browser",
                    "yandex-browser-stable", "chromium", "google-chrome"):
        if shutil.which(browser):
            try:
                uid = pw.pw_uid
                env_display = os.environ.get("DISPLAY", ":0")
                argv = [browser, url]
                if lang:
                    argv.append(f"--lang={lang}")
                argv += extra
                # запуск от имени ученика: HOME/DISPLAY/XDG_RUNTIME_DIR
                # задаём явно — сервис root не должен тащить своё окружение.
                # v1.14.4 (баг-репорт №3): для нативного Wayland отдаём
                # сокет WSLg: WAYLAND_DISPLAY + XDG_RUNTIME_DIR каталога
                # /mnt/wslg/runtime-dir (там же живёт pulse) — иначе
                # ozone-wayland не найдёт дисплей и упал бы обратно в X11
                env_extra = [f"HOME={home}", f"DISPLAY={env_display}"]
                if wslg and os.path.isdir("/mnt/wslg/runtime-dir"):
                    env_extra += [
                        "WAYLAND_DISPLAY=wayland-0",
                        "XDG_RUNTIME_DIR=/mnt/wslg/runtime-dir",
                    ]
                else:
                    env_extra.append(f"XDG_RUNTIME_DIR=/run/user/{uid}")
                cmd = ["runuser", "-u", user, "--", "env"] + env_extra \
                    + argv
                # stderr → лог (не DEVNULL): FATAL-крах станет виден
                logf = open(log_path, "ab") if log_path \
                    else open(os.devnull, "wb")
                try:
                    proc = subprocess.Popen(cmd, stdout=logf,
                                            stderr=subprocess.STDOUT)
                finally:
                    logf.close()
                threading.Thread(target=_browser_watchdog,
                                 args=(proc, browser, log_path),
                                 daemon=True).start()
                return {"ok": True, "browser": browser, "url": url,
                        "fixed": fixed}
            except Exception as e:              # noqa: BLE001
                return {"ok": False, "error": str(e)[:200]}
    return {"ok": False,
            "error": "Браузер не найден (yandex-browser/chromium)"}


def build_snapshot():
    """Единый ответ /api/snapshot — все слои данных первой отрисовки.

    v1.14.5 (баг-репорт №4): тяжёлые слои — из TTL-кэшей (см. шапку
    _TTL_CACHE): журнал 10 с, календарь 30, правила/конфиг 5, логи 5,
    год 15. Живыми остаются статус демона, uiPrefs и уведомления
    (свежесть тостов); уведомления читаются теперь хвостом файла.
    Посты сбрасывают кэши — изменения видны сразу.
    """
    status = get_live_status()
    journal = _ttl_cached("journal", 10.0,
                          lambda: get_journal_payload(limit_days=20))
    # сегодняшняя запись поднимается из журнала, чтобы не строить дважды
    today_entry = next((d for d in journal["days"] if d["date"] == status["date"]), None)
    return {
        "status": status,
        "rules": _ttl_cached("rules", 5.0, get_rules_payload),
        "conf": _ttl_cached("conf", 5.0, get_conf_payload),
        "uiPrefs": load_ui_prefs(),
        "notifications": read_notifications(limit=60),
        "calendar": _ttl_cached("calendar", 30.0,
                                lambda: get_calendar_payload(35)),
        "journal": journal,
        "todayReport": today_entry,
        "doctor": get_doctor_payload(max_age=_DOCTOR_MAX_AGE),
        "yearCheck": _ttl_cached("year_check", 15.0, get_year_check_payload),
        "logs": _ttl_cached("logs", 5.0, lambda: get_logs_payload(100)),
    }


def _static_dir():
    """Каталог собранного React UI: env → /opt/hranitel/ui → repo/dist."""
    env = os.environ.get("HRANITEL_UI_DIST")
    if env and os.path.isdir(env):
        return env
    opt_ui = "/opt/hranitel/ui"
    if os.path.isdir(opt_ui):
        return opt_ui
    repo_dist = os.path.abspath(os.path.join(CORE_DIR, "..", "..", "dist"))
    if os.path.isdir(repo_dist):
        return repo_dist
    return None


class UIHandler(BaseHTTPRequestHandler):
    """HTTP-обработчик UI: маршруты /api/*, /crx/* и статика React.

    Ответы почти всегда JSON; сбой маршрута — единый 500 с текстом,
    а не обрыв соединения.
    """
    # v1.8.0-ревью: таймаут соединения — «молчащий» клиент не висит
    # в потоке сервера вечно (StreamRequestHandler ставит его на сокет).
    timeout = 30

    # v1.8.0: защита как у приёмника 8787 (дефект сборки rc: сервер
    # принимал любые POST — чужой сайт мог обнулить правила года).
    #   Origin: нет — локальный клиент (curl/urllib); «null» — отказ
    #   (песочницы iframe/data:); chrome-extension://… — расширение;
    #   http://<наш хост> — сам Web UI (совпадает с Host).
    #   Host: только 127.0.0.1 / localhost / [::1] (анти-DNS-rebinding).
    #   POST: только Content-Type: application/json (form-post не пройдёт).
    _ALLOWED_ORIGINS = ("chrome-extension://", "moz-extension://",
                        "safari-extension://")

    def log_message(self, *args):
        """Глушим дефолтный access-лог BaseHTTPRequestHandler в stderr."""
        pass

    # ---- защита -------------------------------------------------------
    def _host_ok(self):
        """Host обязан быть loopback (анти-DNS-rebinding); пустой — можно."""
        # v1.12.0 (P3 ревью Р2): IPv6-безопасный парсинг как в
        # receiver._host_ok — «[::1]:8788» и «[::1]» без порта
        host = (self.headers.get("Host") or "").strip().lower()
        if host.startswith("["):
            name = host.split("]", 1)[0] + "]" if "]" in host else host
        else:
            name = host.rsplit(":", 1)[0] if ":" in host else host
        return name in ("127.0.0.1", "localhost", "[::1]", "::1", "")

    def _origin_ok(self):
        """Origin: пустой (curl) / расширение / наш же хост — истина."""
        origin = (self.headers.get("Origin") or "").strip()
        if not origin:
            return True     # не браузерный клиент (curl, urllib)
        if origin == "null":
            return False    # песочница iframe / data:-страница
        if origin.startswith(self._ALLOWED_ORIGINS):
            return True     # наше расширение
        # тот же источник, что и сам UI (схема+хост+порт совпадают с Host)
        try:
            o = urllib.parse.urlsplit(origin)
            if o.scheme in ("http", "https"):
                oport = o.port or (443 if o.scheme == "https" else 80)
                host = (self.headers.get("Host") or "").strip()
                hport = None
                if ":" in host:
                    hport = int(host.rsplit(":", 1)[1])
                elif o.scheme == "http":
                    hport = 80
                return o.netloc == host or (
                    o.hostname in ("127.0.0.1", "localhost")
                    and hport == oport)
        except ValueError:
            return False
        return False

    def _json_content_type(self):
        """POST-тело обязано быть application/json (charset допускается)."""
        ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        return ctype == "application/json"

    def _cors(self):
        """Разрешаем источники только расширениям браузера."""
        origin = (self.headers.get("Origin") or "").strip()
        if origin.startswith(self._ALLOWED_ORIGINS):
            self.send_header("Access-Control-Allow-Origin", origin)
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Access-Control-Allow-Methods", "POST, GET, OPTIONS")

    def _reject(self, code, why):
        """Отказ (403/413/415): JSON-ошибка + закрытие соединения."""
        # v1.13.0 (P3 эксплуатационщика Р3): осушение не делаем, но
        # соединение ЗАКРЫВАЕМ — после 413/403 keep-alive читал остаток
        # тела как новый запрос и сыпал мусорные 400 в консоль
        self.close_connection = True
        self._send_json(code, {"ok": False, "error": why})

    def do_OPTIONS(self):
        """CORS-preflight для расширения; чужим источникам — 403."""
        if not self._origin_ok() or not self._host_ok():
            self._reject(403, "Origin/Host запрещён")
            return
        self.send_response(204)
        self._cors()
        self.end_headers()

    def _send_json(self, code, payload):
        """Единый JSON-ответ: UTF-8, длина, no-store, CORS-заголовки."""
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self._cors()
        self.end_headers()
        self.wfile.write(raw)

    def _serve_crx_file(self, name, ctype):
        """v1.8.2: файлы из /opt/hranitel/crx — обновления расширения.

        Читает браузер по политике ExtensionInstallForcelist (ставит
        расширение молча, без режима разработчика). Файл собирает
        установщик: core/mkcrx.py (CRX3 + манифест Omaha).
        """
        crx_path = os.path.join(CORE_DIR, "..", "crx", name)
        try:
            with open(os.path.abspath(crx_path), "rb") as f:
                data = f.read()
        except OSError:
            self._send_json(404, {
                "ok": False,
                "error": f"{name} не найден — запусти sudo bash install.sh",
            })
            return
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    # ------------------------------------------------- выгрузка логов (v1.14.4)
    _KEY_RE = re.compile(r"(api\d*_key\s*=\s*)([^\s#]+.*)")

    def _logs_export(self):
        """v1.14.4 (баг-репорт №12): собрать архив логов для баг-репорта.

        Что уходит в zip (ключи API в копии конфига ЗАМАЗАНЫ):
          конфиг/hranitel.conf      — с замазанными apiN_key;
          телеметрия/events.jsonl   — журнал боевой работы (хвост);
          логи/*.log                — /var/log/hranitel (хвост каждого);
          состояние/state.json      — XP, год, лестница;
          уведомления.jsonl         — хвост;
          журнал/вердикты           — все {дата}.verdict.json;
          журнал/API_инциденты.log  — все сбои каскада;
          журнал/дни                — {дата}.md (хвост) и {дата}.json
                                      последних 7 дней (тексты страниц
                                      входят: это данные ученика и они
                                      нужны для разбора жалоб);
          README.txt                — время сбора и состав архива.
        Ответ — application/zip (браузер сохранит файл).
        """
        import io
        import zipfile as _zip
        buf = io.BytesIO()
        collected = []
        pieces = []          # (arcname, bytes)

        def _mask_conf(text):
            return self._KEY_RE.sub(lambda m: m.group(1) + "***", text)

        def _piece_file(path, arcname, tail=None, mask=False):
            try:
                with open(path, "rb") as f:
                    data = f.read()
            except OSError:
                return
            if tail is not None and len(data) > tail:
                # хвост по строкам: режем по последнему \n внутри хвоста
                cut = data[-tail:]
                nl = cut.find(b"\n")
                data = cut[nl + 1:] if nl >= 0 else cut
            if mask:
                data = _mask_conf(data.decode("utf-8", "replace")) \
                    .encode("utf-8")
            pieces.append((arcname, data))
            collected.append(arcname)

        # 1. конфиг (замазанный) + состояние + уведомления
        _piece_file(common.CONF_PATH, "конфиг/hranitel.conf", mask=True)
        _piece_file(os.path.join(common.STATE_DIR, "state.json"),
                    "состояние/state.json")
        _piece_file(os.path.join(common.STATE_DIR, "shared",
                                 "notifications.jsonl"),
                    "уведомления.jsonl", tail=200 * 1024)
        # 2. телеметрия боевой работы
        _piece_file(os.path.join(common.STATE_DIR, "telemetry",
                                 "events.jsonl"),
                    "телеметрия/events.jsonl", tail=400 * 1024)
        # 3. логи /var/log/hranitel
        log_dir = os.environ.get("HRANITEL_LOG_DIR", "/var/log/hranitel")
        try:
            names = sorted(os.listdir(log_dir))
        except OSError:
            names = []
        for nm in names:
            if nm.endswith(".log"):
                _piece_file(os.path.join(log_dir, nm), f"логи/{nm}",
                            tail=400 * 1024)
        # 4. журнал: вердикты (все), инциденты API, дни (7 последних)
        try:
            jnames = sorted(os.listdir(common.JOURNAL_DIR))
        except OSError:
            jnames = []
        verdicts = [n for n in jnames if n.endswith(".verdict.json")]
        for nm in verdicts:
            _piece_file(os.path.join(common.JOURNAL_DIR, nm),
                        f"журнал/вердикты/{nm}")
        _piece_file(os.path.join(common.JOURNAL_DIR, "API_инциденты.log"),
                    "журнал/API_инциденты.log")
        days = sorted(n for n in jnames if n.endswith(".md"))[-7:]
        for nm in days:
            _piece_file(os.path.join(common.JOURNAL_DIR, nm),
                        f"журнал/дни/{nm}", tail=120 * 1024)
            jn = nm[:-3] + ".json"
            _piece_file(os.path.join(common.JOURNAL_DIR, jn),
                        f"журнал/дни/{jn}", tail=400 * 1024)
        # 5. README: состав и время
        readme = ["Архив логов Хранителя (v1.14.4)",
                  f"Собран: {time.strftime('%Y-%m-%d %H:%M:%S')}",
                  f"Каталоги: state={common.STATE_DIR} journal={common.JOURNAL_DIR}",
                  "Ключи API в конфиге замазаны (***).",
                  "Состав:"]
        readme += [f"  {n}" for n in collected]
        pieces.append(("README.txt", "\n".join(readme).encode("utf-8")))

        with _zip.ZipFile(buf, "w", _zip.ZIP_DEFLATED) as z:
            for arcname, data in pieces:
                z.writestr(arcname, data)
        out = buf.getvalue()
        self.send_response(200)
        self.send_header("Content-Type", "application/zip")
        self.send_header(
            "Content-Disposition",
            'attachment; filename="hranitel-logs-'
            + time.strftime("%Y%m%d-%H%M") + '.zip"')
        self.send_header("Content-Length", str(len(out)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(out)
        logs.info("ui", "logs_exported", files=len(pieces),
                  bytes=len(out))
        telemetry_mod.record("logs_exported", files=len(pieces),
                             bytes=len(out))

    def _read_json(self):
        """Тело POST как JSON-объект; пустое или битое → {}."""
        try:
            length = int(self.headers.get("Content-Length", "0") or 0)
        except ValueError:
            length = 0
        # v1.8.0-ревью: потолок тела — лживый Content-Length не вешает
        # поток сервера на бесконечное чтение.
        if length <= 0:
            return {}
        if length > 1024 * 1024:
            # v1.12.0 (P3 ревью Р2): 413 вместо непонятного 500
            raise _BodyTooLarge()
        try:
            return json.loads(self.rfile.read(length).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return {}

    def do_GET(self):
        """GET: вызвать маршрутизатор, поймать сбой в единый 500."""
        # v1.8.0-ревью: любой непойманный сбой маршрута ронял ответ
        # (браузер видел обрыв сети) — теперь единый 500 с JSON.
        # v1.14.4 (баг-репорт №12): пролаги — медленные (>1.5 с) запросы
        # пишутся в телеметрию и лог: «браузер болеет зависаниями»
        # перестаёт быть загадкой (какой маршрут, сколько мс)
        _t0 = time.monotonic()
        try:
            self._route_get()
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as e:
            logs.info("ui", "route_error", method="GET",
                      path=self.path, error=str(e))
            try:
                self._send_json(500, {"ok": False,
                                      "error": f"Внутренняя ошибка: {e}"})
            except OSError:
                pass
        finally:
            self._note_lag("GET", _t0)

    def do_POST(self):
        """POST: вызвать маршрутизатор, поймать сбой в единый 500."""
        _t0 = time.monotonic()
        try:
            self._route_post()
            # v1.14.5: действие меняет данные — кэши снимка сбрасываем,
            # чтобы следующий опрос увидел результат сразу (а не по TTL)
            _ttl_drop()
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as e:
            logs.info("ui", "route_error", method="POST",
                      path=self.path, error=str(e))
            try:
                self._send_json(500, {"ok": False,
                                      "error": f"Внутренняя ошибка: {e}"})
            except OSError:
                pass
        finally:
            self._note_lag("POST", _t0)

    def _note_lag(self, method, t0):
        """v1.14.4 (баг-репорт №12): пролаг запроса — в телеметрию/лог."""
        try:
            ms = int((time.monotonic() - t0) * 1000)
            if ms >= 1500:
                path = (self.path or "")[:80]
                telemetry_mod.record("ui_slow", method=method,
                                     path=path, ms=ms)
                logs.info("ui", "slow_request", method=method,
                          path=path, ms=ms)
        except Exception:
            pass

    def _route_get(self):
        """Все GET-маршруты: /api/*, /crx/*, статика UI, HTML-заглушка."""
        # Host-фильтр действует и на GET (анти-DNS-rebinding)
        if not self._host_ok():
            self._reject(403, "Host запрещён: только 127.0.0.1/localhost")
            return
        parsed = urllib.parse.urlsplit(self.path)
        path = parsed.path

        if path == "/api/health":
            self._send_json(200, {"ok": True, "service": "hranitel-ui"})
            return
        if path == "/api/snapshot":
            self._send_json(200, build_snapshot())
            return
        if path == "/api/status":
            self._send_json(200, get_live_status())
            return
        if path == "/api/rules":
            self._send_json(200, get_rules_payload())
            return
        if path == "/api/conf":
            self._send_json(200, get_conf_payload())
            return
        if path == "/api/ui-prefs":
            self._send_json(200, load_ui_prefs())
            return
        if path == "/api/notifications":
            self._send_json(200, {"items": read_notifications()})
            return
        if path == "/api/doctor":
            self._send_json(200, get_doctor_payload())
            return
        if path == "/api/journal":
            self._send_json(200, get_journal_payload())
            return
        if path == "/api/calendar":
            self._send_json(200, get_calendar_payload())
            return
        if path == "/api/logs":
            self._send_json(200, get_logs_payload())
            return
        if path == "/api/year-check":
            self._send_json(200, get_year_check_payload())
            return
        if path == "/api/pages":
            qs = urllib.parse.parse_qs(parsed.query)
            q = (qs.get("q") or [""])[0]
            try:
                lim = int((qs.get("limit") or ["80"])[0])
            except ValueError:
                lim = 80
            self._send_json(200, get_pages_payload(query=q, limit=lim))
            return
        if path == "/api/docs":
            self._send_json(200, get_docs_payload())
            return
        # v1.8.0: новые маршруты (расширение, метки, история XP, логи)
        if path == "/api/ext/state":
            self._send_json(200, get_ext_state())
            return
        if path == "/api/site-marks":
            self._send_json(200, get_site_marks_payload())
            return
        # v1.12.0: реестр меток приложений (экран управления/CLI)
        if path == "/api/app-marks":
            self._send_json(200, get_app_marks_payload())
            return
        if path == "/api/xp-history":
            self._send_json(200, get_xp_history())
            return
        if path == "/api/service-logs":
            qs = urllib.parse.parse_qs(parsed.query)
            unit = (qs.get("unit") or [""])[0]
            try:
                lim = int((qs.get("limit") or ["200"])[0])
            except ValueError:
                lim = 200
            self._send_json(200, get_service_logs(unit, lim))
            return

        # v1.8.2: раздача CRX-расширения и манифеста обновлений для
        # принудительной установки политикой Яндекс Браузера
        # (ExtensionInstallForcelist → http://127.0.0.1:8788/crx/...).
        # Браузер качает их сам, без рук ученика и режима разработчика.
        if path == "/crx/updates.xml":
            self._serve_crx_file("updates.xml", "text/xml; charset=utf-8")
            return
        if path == "/crx/hranitel.crx":
            self._serve_crx_file("hranitel.crx",
                                 "application/x-chrome-extension")
            return

        # Статика собранного React UI (если собрана)
        sdir = _static_dir()
        if sdir:
            rel = path.lstrip("/") or "index.html"
            target = os.path.realpath(os.path.join(sdir, rel))
            # v1.8.0-ревью (обход): префикс без разделителя пропускал
            # каталоги-соседи (/ui-xxx при корне /ui).
            sroot = os.path.realpath(sdir)
            inside = target == sroot or target.startswith(sroot + os.sep)
            if not inside or not os.path.isfile(target):
                target = os.path.join(sdir, "index.html")
            if os.path.isfile(target):
                ctype, _ = mimetypes.guess_type(target)
                with open(target, "rb") as f:
                    data = f.read()
                self.send_response(200)
                self.send_header("Content-Type", ctype or "application/octet-stream")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                return

        # статики нет (UI не собран) — минимальная заглушка со ссылкой
        html = (
            "<!doctype html><html lang='ru'><meta charset='utf-8'>"
            "<title>Хранитель — API UI</title>"
            "<body style='font-family:sans-serif;padding:24px'>"
            "<h1>Хранитель — локальный API интерфейса работает</h1>"
            "<p>Эндпоинт состояния: <a href='/api/snapshot'>/api/snapshot</a></p>"
            "</body></html>"
        ).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(html)))
        self.end_headers()
        self.wfile.write(html)

    def _route_post(self):
        """Все POST-маршруты; вход — фильтры Host → Origin → JSON."""
        # v1.8.0: анти-CSRF (как у приёмника) — чужой сайт не может
        # обнулить правила года или перезапустить год тихим POST
        if not self._host_ok():
            self._reject(403, "Host запрещён: только 127.0.0.1/localhost")
            return
        if not self._origin_ok():
            self._reject(403, "Origin запрещён: пишут только сам UI, "
                             "расширение браузера и локальные клиенты")
            return
        if not self._json_content_type():
            self._reject(415, "Content-Type должен быть application/json")
            return
        parsed = urllib.parse.urlsplit(self.path)
        path = parsed.path
        # тело читаем только после фильтров — чужой POST не читаем вовсе
        try:
            body = self._read_json()
        except _BodyTooLarge:
            self._reject(413, "Тело запроса больше 1 МБ")
            return

        # единая точка действий дня (старт/перерыв/капча/тумблеры/метки)
        if path == "/api/pulse/action":
            cmd = body.get("cmd")
            if not cmd:
                self._send_json(400, {"ok": False, "error": "Не указана команда cmd."})
                return
            res = dispatch_pulse_action(cmd, body)
            self._send_json(200 if res.get("ok") else 400, res)
            return

        if path == "/api/rules/set":
            updates = body.get("updates")
            if not isinstance(updates, dict):
                k, v = body.get("key"), body.get("value")
                if not k:
                    self._send_json(400, {"ok": False, "error": "Нужны key и value."})
                    return
                updates = {k: v}
            # каждое значение проходит валидатор SPEC (типы и границы)
            validated = {}
            for k, v in updates.items():
                ok, coerced, err = rules_mod.validate(k, v)
                if not ok:
                    self._send_json(400, {"ok": False, "key": k, "error": err})
                    return
                validated[k] = str(coerced)
            _write_conf_updates(validated)
            for k, v in validated.items():
                logs.info("ui", "rule_set", key=k, value=v)
            append_notification(
                "rule_updated",
                "Правила года обновлены",
                ", ".join(f"{k} = {v}" for k, v in validated.items()),
                severity="info",
            )
            self._send_json(200, {"ok": True, "updated": validated, "rules": get_rules_payload()})
            return

        if path == "/api/conf/set":
            # белый список ключей: прочие поля тела молча игнорируются
            # v1.14.4 (баг-репорт №3): + browser_ozone/browser_flags —
            # тумблер лечения скролла и флаги браузера правятся из UI
            allowed = {"tz", "projects_dir", "windows_archive_dir", "user",
                       "send_page_text", "page_text_exclude_domains",
                       "browser_ozone", "browser_flags", "browser_lang"}
            updates = {}
            for k, v in (body or {}).items():
                if k not in allowed:
                    continue
                if k == "send_page_text":
                    updates[k] = "true" if str(v).lower() in ("true", "1", "yes", "on") else "false"
                elif k == "browser_ozone":
                    updates[k] = "true" if str(v).lower() in ("true", "1", "yes", "on") else "false"
                else:
                    updates[k] = str(v).strip()
            if not updates:
                self._send_json(400, {"ok": False, "error": "Нет допустимых полей для сохранения."})
                return
            _write_conf_updates(updates)
            append_notification("conf_updated", "Настройки сохранены", "Конфигурация обновлена.", severity="info")
            self._send_json(200, {"ok": True, "conf": get_conf_payload()})
            return

        if path == "/api/ui-prefs":
            if body.get("reset"):
                common.save_json(UI_PREFS_PATH, DEFAULT_UI_PREFS)
                merged = load_ui_prefs()
            else:
                merged = save_ui_prefs(body)
            self._send_json(200, {"ok": True, "uiPrefs": merged})
            return

        if path == "/api/notifications/test":
            # v1.14.4 (баг-репорт №11): тест ОБЯЗАН звучать. Раньше
            # кнопка «проверить сигнализацию» рисовала только
            # уведомление — звуковой проверки не существовало вовсе.
            # Сигнал играет демон Пульса (у аудио один владелец и там
            # же окно mute); если демон лежит — играем сами: тест
            # звука не должен зависеть от живости демона
            sound = None
            if not body.get("silent"):
                r = _pulse_ask({"cmd": "sound_test"}, timeout=20)
                if isinstance(r, dict) and "ok" in r:
                    sound = r
                else:
                    try:
                        import sound as sound_mod
                        sound = sound_mod.play_test_signal()
                    except Exception as e:
                        sound = {"ok": False, "error": str(e)[:200]}
            msg = body.get("message") or \
                "Проверка визуальной и звуковой сигнализации Хранителя."
            if sound is not None:
                if sound.get("ok"):
                    msg += " Звук прозвучал (test_signal)."
                else:
                    msg += (" ЗВУК НЕ ПРОЗВУЧАЛ: "
                            + str(sound.get("error") or "причина неизвестна")[:180])
            ev = append_notification(
                "test",
                body.get("title") or "Тестовое уведомление",
                msg,
                severity=body.get("severity") or "info",
            )
            self._send_json(200, {"ok": True, "notification": ev,
                                  "sound": sound})
            return

        if path == "/api/notifications/read-all":
            n = mark_notifications_read()
            self._send_json(200, {"ok": True, "count": n})
            return

        # v1.14.4 (баг-репорт №12): кнопка «Скачать логи» — сервер сам
        # собирает архив (включая root-файлы: телеметрию, журналы
        # Пульса и вердикты), ученику не нужно гулять по привилегированным
        # каталогам руками; ключи API в копии конфига замазаны
        if path == "/api/logs/export":
            self._logs_export()
            return

        # v1.8.0: закрытие по одному (расширение и стек уведомлений UI)
        if path == "/api/notifications/read":
            ids = body.get("ids")
            if not isinstance(ids, list) or not ids:
                self._send_json(400, {"ok": False,
                                      "error": "Нужен список ids."})
                return
            n = mark_notifications_read(ids=ids)
            self._send_json(200, {"ok": True, "count": n})
            return

        # v1.8.0: метки сайтов из UI
        if path == "/api/site-marks/set":
            r = set_site_mark(body.get("host"), body.get("section"),
                              body.get("useful"))
            if r.get("ok"):
                append_notification(
                    "site_mark",
                    "Метка сайта обновлена",
                    f"{body.get('host')}{('/' + body.get('section')) if body.get('section') else ''}: "
                    f"{'полезный' if body.get('useful') else 'не полезный'}.",
                    severity="info")
            self._send_json(200 if r.get("ok") else 400, r)
            return

        # v1.8.0: кнопка «Открыть браузер»
        if path == "/api/browser/launch":
            r = launch_browser()
            self._send_json(200 if r.get("ok") else 400, r)
            return

        if path == "/api/schedule":
            r = punish.change_schedule(body.get("work_days"), body.get("rest_days"), _now())
            if r.get("ok"):
                append_notification(
                    "schedule_changed",
                    "График изменён",
                    f"Новое расписание {r['schedule']['work_days']}+{r['schedule']['rest_days']} с {r['from']}.",
                    severity="info",
                )
            self._send_json(200 if r.get("ok") else 400, r)
            return

        if path == "/api/vacation":
            try:
                days = int(body.get("days", 0))
            except (TypeError, ValueError):
                self._send_json(400, {"ok": False, "error": "Нужно целое число дней."})
                return
            r = punish.take_vacation(days, _now())
            if r.get("ok"):
                append_notification(
                    "vacation",
                    "Отпуск оформлен",
                    f"{r['days']} дн. ({r['from']} … {r['until']}). Все состояния заморожены.",
                    severity="info",
                )
            self._send_json(200 if r.get("ok") else 400, r)
            return

        if path == "/api/appeal":
            date_s = body.get("date")
            text = body.get("text") or ""
            # v1.8.0-ревью (безопасность): дата уходит в имена файлов
            # журнала — только ГГГГ-ММ-ДД, иначе запись вне каталога.
            if not _isodate(date_s):
                self._send_json(400, {"ok": False,
                                      "error": "Дата апелляции: формат ГГГГ-ММ-ДД."})
                return
            if date_s > common.day_str():
                self._send_json(400, {"ok": False,
                                      "error": "Дата апелляции в будущем."})
                return
            with _local_judge_ctx(bool(body.get("local_only"))):
                r = appeal_mod.submit(date_s, text, _now())
            if r.get("ok"):
                a = r.get("appeal") or {}
                append_notification(
                    "appeal",
                    f"Апелляция {date_s}: {a.get('status', 'pending')}",
                    a.get("reason") or a.get("last_note") or "Апелляция отправлена.",
                    severity="success" if a.get("status") == "accept" else "warn",
                )
            self._send_json(200 if r.get("ok") else 400, r)
            return

        if path == "/api/evening":
            date_s = body.get("date") or common.day_str()
            # v1.8.0-ревью (безопасность): дата уходит в имена файлов —
            # только ГГГГ-ММ-ДД.
            if not _isodate(date_s):
                self._send_json(400, {"ok": False,
                                      "error": "Дата отчёта: формат ГГГГ-ММ-ДД."})
                return
            if date_s > common.day_str():
                self._send_json(400, {"ok": False,
                                      "error": "Дата отчёта в будущем."})
                return
            # v1.14.4 (баг-репорт №8): открытую смену не судим — вердикт
            # по неполным данным обманывает; сначала «Закрыть смену»
            # (вечер тогда придёт сам, вместе с разбором наставника)
            if date_s == common.day_str():
                live = daylog.replay_day(date_s)
                if live["state"] in ("work", "break"):
                    self._send_json(409, {"ok": False,
                                          "error": "Смена ещё открыта — сначала закрой смену: вечерний прогон (вердикт и разбор) придёт автоматически."})
                    return
            analysis = bool(body.get("analysis", False))
            local_only = bool(body.get("local_only"))

            # v1.14.4 (баг-репорт №0 и №12): вечер — в ФОНОВОЙ нити:
            # вердикт + разбор идут «паровозиком» (пауза 60 с между
            # запросами), HTTP-ответ мгновенный — панель не «болеет»
            # зависаниями на минуту каскада API. Догон разборов
            # последних 7 дней — здесь же: кнопка «Вечерний отчёт»
            # служит и кнопкой «догон» после сбоя API (как в CLI).
            def _bg_evening():
                try:
                    rep = report_mod.build(date_s)
                    v = _run_judge(date_s, analysis=analysis,
                                   local_only=local_only)
                    try:
                        caught = judge_mod.catch_up_analyses()
                    except Exception:
                        caught = 0
                    v_str = (v or {}).get("verdict", "—")
                    note = (v or {}).get("reason", "") or "Отчёт собран."
                    if caught:
                        note += f" Догнано разборов: {caught}."
                    append_notification(
                        "evening",
                        f"Отчёт за {date_s}: {v_str}",
                        note,
                        severity="success" if v_str == "PASS" else "warn",
                    )
                except Exception as e:
                    append_notification("evening_error",
                                        "Вечерний прогон не удался",
                                        str(e)[:300], severity="error")

            threading.Thread(target=_bg_evening, daemon=True,
                              name="hranitel-evening-btn").start()
            self._send_json(200, {"ok": True, "date": date_s, "queued": True})
            return

        if path == "/api/summary":
            period = body.get("period") or "month"
            # v1.8.0-ревью (безопасность): period попадает в имя файла
            # сводки — только ключи из PERIODS, без свободных строк.
            if period not in summary_mod.PERIODS:
                self._send_json(400, {"ok": False,
                                      "error": "Период: " + "/".join(summary_mod.PERIODS)})
                return
            days = summary_mod.PERIODS[period]
            with _local_judge_ctx(bool(body.get("local_only"))):
                out_path = summary_mod.summarize(period, days)
            content = ""
            try:
                with open(out_path, "r", encoding="utf-8") as f:
                    content = f.read()
            except OSError:
                pass
            append_notification("summary", f"Сводка ({period}) готова", os.path.basename(out_path), severity="info")
            self._send_json(200, {"ok": True, "path": out_path, "content": content})
            return

        if path == "/api/api-cascade/add":
            base = (body.get("base") or "").strip().rstrip("/")
            key = (body.get("key") or "").strip()
            models = ", ".join(x.strip() for x in (body.get("models") or "").split(",") if x.strip())
            if not (base and models):
                self._send_json(400, {"ok": False, "error": "Нужны адрес API и хотя бы одна модель."})
                return
            conf = common.load_conf()
            cascade = common.api_cascade(conf)
            n = max([p["n"] for p in cascade], default=0) + 1
            updates = {
                f"api{n}_base": base,
                f"api{n}_key": key,
                f"api{n}_models": models,
            }
            if body.get("retries"):
                updates[f"api{n}_retries"] = str(body["retries"])
            if body.get("wait"):
                updates[f"api{n}_retry_wait_s"] = str(body["wait"])
            if body.get("timeout"):
                updates[f"api{n}_timeout_s"] = str(body["timeout"])
            _write_conf_updates(updates)
            append_notification("api_added", f"Добавлена точка API #{n}", f"{base} ({models})", severity="info")
            self._send_json(200, {"ok": True, "conf": get_conf_payload()})
            return

        if path == "/api/api-cascade/remove":
            try:
                n = int(body.get("n"))
            except (TypeError, ValueError):
                self._send_json(400, {"ok": False, "error": "Не указан номер точки API."})
                return
            prefix = f"api{n}_"
            conf_path = common.CONF_PATH
            kept = []
            removed = 0
            # v1.8.0-ревью: удаление точки шло вне _CONF_LOCK —
            # параллельный POST (add/rules set) терял правку.
            with _CONF_LOCK:
                try:
                    with open(conf_path, "r", encoding="utf-8") as f:
                        for ln in f:
                            s = ln.strip()
                            if s and not s.startswith("#") and "=" in ln:
                                k = ln.split("=", 1)[0].strip()
                                if k.startswith(prefix):
                                    removed += 1
                                    continue
                            kept.append(ln)
                except OSError:
                    pass
                if removed == 0:
                    self._send_json(404, {"ok": False, "error": f"Точка API #{n} не найдена в конфиге."})
                    return
                common.save_text(conf_path, "".join(kept))
            rules_mod.rules_cache_drop()
            append_notification("api_removed", f"Удалена точка API #{n}", "Каскад API обновлён.", severity="info")
            self._send_json(200, {"ok": True, "conf": get_conf_payload()})
            return

        if path == "/api/api-cascade/reset-breaker":
            judge_mod._breaker_reset()
            append_notification("api_breaker_reset", "Автомат защиты API сброшен", "Следующий запрос снова проверит каскад.", severity="info")
            self._send_json(200, {"ok": True, "conf": get_conf_payload()})
            return

        if path == "/api/api-cascade/test":
            conf = common.load_conf()
            cascade = common.api_cascade(conf)
            results = []
            for p in cascade:
                for m in p["models"]:
                    ok, lat, note = judge_mod.api_ping(conf, p["base"], p["key"], m, timeout=min(10, p["timeout"]))
                    results.append({
                        "n": p["n"],
                        "base": p["base"],
                        "model": m,
                        "ok": ok,
                        "latency_s": lat,
                        "note": note,
                    })
            self._send_json(200, {"ok": True, "results": results})
            return

        if path == "/api/init":
            # v1.8.0: единый путь с терминалом — core/init_year.py
            # (дефект rc: запись state.json напрямую миновала мастера)
            ys = body.get("year_start") or common.day_str()
            try:
                w = max(1, min(14, int(body.get("work_days", 4))))
                r = max(0, min(14, int(body.get("rest_days", 1))))
                budget = max(1, min(60, int(body.get("loss_budget_minutes", 30))))
            except (TypeError, ValueError):
                self._send_json(400, {"ok": False, "error": "Некорректные числа расписания или бюджета."})
                return
            ok_init, st, err_init = init_year_mod.init_year(
                ys, w, r, budget,
                archive_dir=body.get("windows_archive_dir") or None,
                user=(common.load_conf().get("user") or None))
            if not ok_init:
                self._send_json(400, {"ok": False, "error": err_init})
                return
            append_notification("year_init", "Учебный год запущен",
                                f"Старт {st['year_start']}, цикл {w}+{r}.",
                                severity="success")
            # v1.14.3 (баг №3): сразу и громко — если ключей API нет,
            # вечерний ИИ-разбор не уйдёт наружу; раньше заглушки в
            # конфиге «делали вид», что всё настроено
            _pts = common.api_cascade(common.load_conf())
            if not any(p.get("key") for p in _pts):
                append_notification(
                    "api_missing",
                    "Ключи API ИИ-судьи не прописаны",
                    "Вечерний вердикт будет локальным по числам. Впиши "
                    "ключи: Настройки → Каскад ИИ-судьи (или sudo hranitel "
                    "api add).",
                    severity="warn",
                )
            self._send_json(200, {"ok": True, "state": st})
            return

        self._send_json(404, {"ok": False, "error": "Неизвестный маршрут"})


def run_server(host=None, port=None):
    """Поднять потоковый HTTP-сервер (по умолчанию 127.0.0.1:8788)."""
    host = host or os.environ.get("HRANITEL_UI_HOST", "127.0.0.1")
    port = int(port or os.environ.get("HRANITEL_UI_PORT", "8788"))
    os.makedirs(common.STATE_DIR, exist_ok=True)
    os.makedirs(common.JOURNAL_DIR, exist_ok=True)
    srv = ThreadingHTTPServer((host, port), UIHandler)
    print(f"Хранитель UI/API слушает http://{host}:{port}", flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description="Хранитель — Web UI и JSON API сервер")
    ap.add_argument("--host", default=os.environ.get("HRANITEL_UI_HOST", "127.0.0.1"))
    ap.add_argument("--port", type=int, default=int(os.environ.get("HRANITEL_UI_PORT", "8788")))
    args = ap.parse_args()
    run_server(args.host, args.port)
