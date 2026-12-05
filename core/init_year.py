# -*- coding: utf-8 -*-
"""Инициализация учебного года — ЕДИНЫЙ путь для терминала и Web UI.

v1.8.0 (дефект сборки rc): /api/init писал state.json напрямую, минуя
логику терминального мастера hranitel init, — инициализация из UI
и из терминала давала разные состояния. Теперь обе точки сходятся
в одну функцию: одна схема state.json, одни и те же записи конфига.

Монтирование NTFS сюда НЕ входит: с v1.8.0 его делает install.sh
автоматически (раздел 1 ТЗ); мастер init и UI спрашивают только
путь архива года.

Состав state.json (build_state, схема v1.7.0): якорная группа —
  year_start, cycle_anchor (при старте совпадают), anchor_log с
  первой записью, schedule {work_days, rest_days}; бюджет и XP —
  loss_budget_minutes, xp_norm/xp_skip (из правил года); счётчики —
  skips_year, fails_year, worked_days_total, work_days_on_schedule;
  отпуск — vacation_balance, vacation_days_taken; дисциплина —
  strict_work_days_left (= W: первый цикл года строгий),
  penalty_work_days_left/penalty_active_date; апелляции —
  appeals_used, appeals_log.

Инварианты: повторный init поверх начатого года запрещён; конфиг
  обновляется ТОЧЕЧНО (комментарии и чужие строки не теряются);
  после записи — rules_cache_drop(): новый год сразу видит свои
  правила, кэш не держит старый словарь.
"""
import os
import sys
from datetime import date, datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common          # noqa: E402
import rules as rules_mod  # noqa: E402


def validate_params(year_start, work_days, rest_days, budget):
    """Проверка параметров года: (ok, приведённые, ошибка)."""
    if isinstance(year_start, str):
        try:
            year_start = datetime.strptime(year_start, "%Y-%m-%d").date()
        except ValueError:
            return False, None, "Дата старта: формат ГГГГ-ММ-ДД."
    elif not isinstance(year_start, date):
        # v1.8.0-ревью: в /api/init приходил любой JSON (словарь/список),
        # и он строкой уходил в state.json.
        return False, None, "Дата старта: формат ГГГГ-ММ-ДД."
    try:
        w = int(work_days)
        r = int(rest_days)
        b = int(budget)
    except (TypeError, ValueError):
        return False, None, "Расписание и бюджет — целые числа."
    if not (1 <= w <= 14):
        return False, None, "Рабочих дней в цикле: от 1 до 14."
    if not (0 <= r <= 14):
        return False, None, "Выходных дней в цикле: от 0 до 14."
    if not (1 <= b <= common.LOSS_BUDGET_MAX_MIN):
        return False, None, (f"Бюджет потерь: от 1 до "
                             f"{common.LOSS_BUDGET_MAX_MIN} минут.")
    return True, (year_start, w, r, b), ""


def build_state(year_start, w, r, budget):
    """Свежее состояние года (та же схема, что hranitel init v1.7.0).

    Стартовые полоски XP — из «Правил года» (xp_norm_start /
    xp_skip_start), не из констант; журнал якорей — первая запись
    (тип ПРОЖИТЫХ дней считается по якорю, действовавшему В ТОТ ДЕНЬ).
    """
    ru = rules_mod.rules()
    # пять групп ключей state.json (подробно — в docstring модуля):
    # 1) якорь/расписание 2) бюджет и XP 3) счётчики года 4) отпуск
    # 5) строгий цикл, штрафные дни, апелляции
    return {
        "year_start": str(year_start),
        "cycle_anchor": str(year_start),
        "anchor_log": [{"from": str(year_start),
                        "anchor": str(year_start),
                        "schedule": {"work_days": w, "rest_days": r}}],
        "schedule": {"work_days": w, "rest_days": r},
        # бюджет потерь (мин/день) и стартовые XP — из правил года
        "loss_budget_minutes": budget,
        "xp_norm": ru["xp_norm_start"],
        "xp_skip": ru["xp_skip_start"],
        # счётчики года и отпуск: заполняются демоном по ходу года
        "skips_year": 0,
        "fails_year": 0,
        "worked_days_total": 0,
        "work_days_on_schedule": 0,
        "vacation_balance": 0,
        "vacation_days_taken": 0,
        # первый рабочий цикл года строгий: пропуск = немедленный снос
        "strict_work_days_left": w,      # первый цикл года — строгий
        "penalty_work_days_left": 0,
        "penalty_active_date": None,
        # апелляции: сколько взято из appeals_per_year и журнал
        "appeals_used": 0,
        "appeals_log": [],
    }


def init_year(year_start, work_days, rest_days, budget,
              archive_dir=None, user=None, conf_updates=None):
    """Запустить учебный год: state.json + записи в конфиг.

    conf_updates — словарь ДОПОЛНИТЕЛЬНЫХ записей конфига (правки
    правил из мастера init, точки API каскада); значения caller
    валидирует сам (ask_rules — через rules.validate, UI — тоже).
    Возвращает (ok, state|None, ошибка). Год уже начат — отказ
    с пояснением (продолжение года поверх старого state.json
    запрещено, как и в hranitel init).
    """
    ok, params, err = validate_params(year_start, work_days, rest_days,
                                      budget)
    if not ok:
        return False, None, err
    year_start, w, r, b = params

    state = common.load_json(common.STATE_PATH, default={})
    if isinstance(state, dict) and state.get("year_start"):
        return False, None, ("Год уже начат: " + str(state["year_start"]))

    st = build_state(year_start, w, r, b)
    common.save_json(common.STATE_PATH, st)

    # конфиг: бюджет, архив, пользователь + дополнения мастера.
    # v1.8.0-ревью: раньше конфиг перезаписывался целиком из load_conf()
    # (который теряет комментарии) — после первого init все подсказки
    # из hranitel.conf.example исчезали. Теперь точечно обновляем ключи.
    updates = {"loss_budget_minutes": str(b)}
    if archive_dir:
        updates["windows_archive_dir"] = str(archive_dir).strip()
    if user:
        updates["user"] = str(user).strip()
    for k, v in (conf_updates or {}).items():
        updates[str(k)] = str(v).replace("\r", " ").replace(
            "\n", " ").strip()
    conf_path = common.CONF_PATH
    os.makedirs(os.path.dirname(conf_path) or ".", exist_ok=True)
    lines, seen = [], set()
    try:
        with open(conf_path, "r", encoding="utf-8") as f:
            for ln in f:
                s = ln.strip()
                if s and not s.startswith("#") and "=" in ln:
                    k = ln.split("=", 1)[0].strip()
                    if k in updates:
                        lines.append(f"{k} = {updates[k]}\n")
                        seen.add(k)
                        continue
                lines.append(ln)
    except OSError:
        pass
    for k, v in updates.items():
        if k not in seen:
            lines.append(f"{k} = {v}\n")
    common.save_text(conf_path, "".join(lines))
    # год начался с новыми правилами — кэш правил сбрасываем,
    # чтобы новые значения действовали немедленно
    rules_mod.rules_cache_drop()
    return True, st, ""
