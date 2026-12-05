# -*- coding: utf-8 -*-
"""Календарь Хранителя v1.2: цикл W+R, отпуск, отложенный старт.

Год начинается с выбранной даты (можно в будущем — до старта дни
не судятся). Расписание: W рабочих дней + R выходных в цикле,
выбирается при инициализации, может меняться в течение года
(не раньше чем после 7 отработанных по графику рабочих дней).

Отпуск: каждые 32 отработанных дня начисляется 2 дня отпуска.
Отпуск замораживает все состояния и сдвигает календарные даты
вперёд на срок отпуска: якорь цикла и начало года переносятся
на длину отпуска, поэтому цикл продолжается ровно с того места,
где остановился, а год удлиняется на сумму дней отпуска.

v1.7.0 (баг №9 ревью 3) — ИСТОРИЧЕСКИЕ ТИПЫ ДНЕЙ:
  смена якоря (отпуск, смена графика) раньше задним числом меняла
  тип УЖЕ ПРОЖИТЫХ дней: вечерний догон после отпуска судил вчерашний
  рабочий день как выходной (или наоборот) — пропуск исчезал или
  появлялся из ниоткуда. Теперь state хранит ЖУРНАЛ ЯКОРЕЙ
  anchor_log = [{from, anchor, schedule}…]; тип исторической даты
  считается по якорю, действовавшему В ТОТ ДЕНЬ. day_type() без
  изменений отвечает за СЕГОДНЯ (живой календарь), day_type_at() —
  за любую дату (догон вечера, отчёты, наказания).

v1.7.0 (баг №14): нет year_start (до hranitel init) — тип любого
  дня BEFORE: демон в режиме ожидания, ничто не судится и не
  наказывается. Раньше отсутствующий ключ давал 1970-01-01,
  все дни считались рабочими и ловили ложные привязки/предупреждения.

Ключи state.json, которыми живёт календарь:
  year_start — дата старта года (может быть в будущем: до неё любой
    день — BEFORE и не судится);
  schedule {work_days, rest_days} — текущее расписание W+R;
  cycle_anchor — якорь цикла: дата, от которой cycle_pos() считает
    позицию дня. Сдвигают якорь только init, отпуск (вперёд на длину
    отпуска) и смена графика (завтра — рабочий №1); пропуск или
    провал дня якорь НЕ двигает — за них платят XP-полосками и
    строгим циклом, расписание прожитых дней остаётся стабильным;
  anchor_log — журнал якорей (историческая точность, v1.7.0);
  vacation_from/vacation_until + vacation_log — текущий и прошлые
    отпуска (отпуск удлиняет год, сдвигая year_start и якорь);
  strict_work_days_left — счётчик строгого цикла (strict_left).

Модуль время не читает: дату передаёт вызывающий (демон вычисляет
её в поясе дня Хранителя из конфига) — все функции чисты
относительно (state, date), граница суток = полночь этого пояса.
"""

WORK = "work"
REST = "rest"
VACATION = "vacation"     # день отпуска (замороженное состояние)
BEFORE = "before_year"    # до отложенного старта года (или до init)


def schedule_of(state):
    """(W, R) текущего расписания из состояния."""
    sched = state.get("schedule") or {}
    try:
        w = int(sched.get("work_days", 4))
        r = int(sched.get("rest_days", 1))
    except (TypeError, ValueError):
        w, r = 4, 1
    return max(1, w), max(0, r)


def _d(s):
    """«ГГГГ-ММ-ДД» → date; кривая строка — ValueError (ловят вызывающие)."""
    from datetime import datetime
    return datetime.strptime(s, "%Y-%m-%d").date()


def year_start_of(state):
    """Дата старта года или None (год не начат — v1.7.0, баг №14)."""
    ys = state.get("year_start")
    if not ys:
        return None
    try:
        return _d(ys)
    except ValueError:
        return None


def cycle_anchor_of(state):
    """Якорь цикла: cycle_anchor, иначе year_start, иначе None.

    Якорь — дата, от которой cycle_pos() считает позицию дня в W+R.
    Сдвигают его только init, отпуск и смена графика (см.
    anchor_log_append); пропуск/провал якорь не двигает. None —
    цикл не начат, cycle_pos() в таком случае отвечает 1.
    """
    ys = state.get("cycle_anchor") or state.get("year_start")
    if not ys:
        return None
    try:
        return _d(ys)
    except ValueError:
        return None


def on_vacation(state, date):
    """Дата — день отпуска? Сначала живое окно, затем ИСТОРИЯ.

    v1.8.0-ревью: после выхода из отпуска окно vacation_from/until
    очищается — прожитые отпускные дни добираются из vacation_log,
    иначе вечерний догон судил бы их рабочими (SKIP, в строгом
    цикле — снос). Битые записи журнала молча пропускаются.
    """
    vfrom, vuntil = state.get("vacation_from"), state.get("vacation_until")
    if vfrom and vuntil:
        try:
            if _d(vfrom) <= date <= _d(vuntil):
                return True
        except ValueError:
            pass
    # v1.8.0-ревью: после выхода из отпуска vacation_from/until
    # очищаются, и прожитые отпускные дни без истории превращались в
    # рабочие — вечерний догон судил их как SKIP (в строгом цикле это
    # снос). История отпусков хранится в vacation_log.
    log = state.get("vacation_log")
    if isinstance(log, list):
        for e in log:
            try:
                if _d(e.get("from")) <= date <= _d(e.get("until")):
                    return True
            except (TypeError, ValueError, AttributeError):
                continue
    return False


def _anchor_entry_for(state, date):
    """Запись журнала якорей, действовавшая НА дату (или None)."""
    log = state.get("anchor_log")
    if not isinstance(log, list) or not log:
        return None
    best = None
    for e in log:
        try:
            frm = _d(e.get("from"))
        except (TypeError, ValueError):
            continue
        if frm <= date:
            best = e
    return best


def cycle_pos(state, date):
    """Номер дня цикла: 1..W — рабочие, W+1..W+R — выходные."""
    w, r = schedule_of(state)
    anchor = cycle_anchor_of(state)
    if anchor is None:
        return 1
    delta = (date - anchor).days
    # позиция зациклена: (дата - якорь) по модулю длины цикла W+R
    return (delta % (w + r)) + 1


def day_type(state, date):
    """Тип дня СЕГОДНЯ: work / rest / vacation / before_year.

    v1.7.0: год не начат (нет year_start) — честный BEFORE, а не
    «рабочий день с 1970 года».
    """
    ys = year_start_of(state)
    if ys is None or date < ys:
        return BEFORE
    if on_vacation(state, date):
        return VACATION
    w, _r = schedule_of(state)
    return WORK if cycle_pos(state, date) <= w else REST


def day_type_at(state, date):
    """Тип ЛЮБОЙ даты по якорю, действовавшему В ТОТ ДЕНЬ (v1.7.0).

    Для сегодняшнего дня совпадает с day_type(). Для прошлых —
    используется журнал якорей anchor_log: отпуск и смена графика
    задним числом тип прожитых дней больше не меняют. Старые
    состояния без anchor_log деградируют до текущего якоря
    (поведение v1.2–v1.6).
    """
    t = day_type(state, date)
    if t == BEFORE:
        return BEFORE
    if t == VACATION:
        return VACATION
    # границы суток решает вызывающий (дата — в поясе дня Хранителя
    # из конфига); исторический тип — по якорю ЖУРНАЛА на ту дату,
    # текущий якорь прошлое не переписывает
    e = _anchor_entry_for(state, date)
    if not e:
        return t
    try:
        anchor = _d(e["anchor"])
        sched = e.get("schedule") or {}
        w = int(sched.get("work_days", 4))
        w = max(1, w)
    except (TypeError, ValueError, KeyError):
        return t
    if date < anchor:
        return BEFORE
    delta = (date - anchor).days
    try:
        total = w + max(0, int(sched.get("rest_days", 1)))
    except (TypeError, ValueError):
        total = w + 1
    if total <= 0:
        total = w + 1
    return WORK if (delta % total) + 1 <= w else REST


def anchor_log_append(state, date_from, anchor, schedule):
    """Добавить запись в журнал якорей (вызывают init/отпуск/смена)."""
    log = state.get("anchor_log")
    if not isinstance(log, list):
        log = []
    # запись фиксирует дату действия (from), сам якорь и расписание —
    # ровно то, что читают day_type_at/_anchor_entry_for
    log.append({
        "from": str(date_from), "anchor": str(anchor),
        "schedule": {"work_days": int(schedule[0]),
                     "rest_days": int(schedule[1])},
    })
    state["anchor_log"] = log


def day_label(state, date):
    """Человекочитаемо: «Рабочий день 3 из 4», «Выходной», «Отпуск»…"""
    t = day_type(state, date)
    w, r = schedule_of(state)
    if t == BEFORE:
        if year_start_of(state) is None:
            return "Год не начат (sudo hranitel init)"
        return f"До начала года (старт {state.get('year_start')})"
    if t == VACATION:
        return "Отпуск (все состояния заморожены)"
    if t == REST:
        return f"Выходной ({w + 1}-й день цикла… {w + r} из {w + r})"
    return f"Рабочий день {cycle_pos(state, date)} из {w}"


def strict_left(state):
    """Сколько рабочих дней осталось в строгом цикле (0 = обычные правила).

    Строгий режим действует в самом первом рабочем цикле года и в первом
    рабочем цикле сразу после выхода из отпуска: пропуск любого из этих
    рабочих дней — немедленное удаление ОС.
    """
    # счётчик списывает судья по отработанным рабочим дням (punish.py);
    # выход из отпуска и смена графика заново делают цикл строгим
    try:
        return max(0, int(state.get("strict_work_days_left", 0)))
    except (TypeError, ValueError):
        return 0
