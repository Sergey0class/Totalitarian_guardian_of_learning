#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Наказания v1.2: две полоски XP, звук, штрафной день, отпуск, снос ОС.

Банов больше нет вообще. Вместо них:

Полоска «XP нормы» (4.0 на год):
  провал нормы за день = -0.5 XP; на следующие сутки (24 часа) полностью
  отключается звук в ОС; при падении до 0 XP — удаление ОС.

Полоска «XP пропусков» (4.0 на год):
  полный пропуск рабочего дня = -1.0 XP; звук отключается на 1 день только
  первые 3 раза за год; 4 пропуска (0 XP) — безусловное удаление ОС.

Штрафной день (после ЛЮБОГО нарушения — провала нормы или пропуска):
  люфт потерь 0, проверка присутствия по тишине раньше (180 с) и окно
  ответа короче (90 с); внезапные проверки — те же.

Строгий режим (первый цикл года и первый цикл после отпуска):
  хотя бы один пропуск рабочего дня — немедленное удаление ОС.

Отпуск: каждые 32 отработанных дня +2 дня; замораживает все состояния
(в том числе таймеры звука и штрафного дня) и сдвигает календарные
даты вперёд на срок отпуска.

Снос ОС при наказании — безусловный: сначала попытка быстрого архива
(если путь задан и жив), затем снос; неудача архива снос не отменяет.

v1.2.2 — по повторному ревью Критика:
  - PULSE_SERVER исправлен на канонический путь сокета
    /run/user/<uid>/pulse/native (был несуществующий …/pulse-native:
    на реальном Mint mute не работал бы вовсе);
  - _state() строго читает state.json: битый файл останавливает
    обработку, а не «сбрасывает» наказания (common.load_json strict).

v1.2.3 — РЕШЕНИЕ ВЛАДЕЛЬЦА: АВТОМАТИЧЕСКИЙ СНОС ВОЗВРАЩЁН
  (финал наказания — настоящий снос, как в v1.2.1; границы сноса
  и обратимый откат HRANITEL_REAL_WIPE=0 — см. year.termination).

v1.14.1 (Р4, документационный проход): карта состояния и инварианты.
Ключевые поля state.json, которыми владеет модуль:
  xp_norm, xp_skip       — две полоски XP (норма / пропуски);
  fails_year, skips_year — счётчики провалов и пропусков за год;
  punish_applied         — дата → вердикт: маркер применённости
                           (идемпотентность двух вечеров);
  punish_detail          — дата → {xp_delta, xp_before, ladder_pct,
                           work_s}: фактура для амнистии (П3);
  sound_off_until / sound_off_reason / sound_asserted — беззвучие;
  penalty_work_days_left / penalty_active_date / penalty_for_date —
                           штрафной день и день-владелец;
  wipe_hold              — снос, отложенный на окно апелляции;
  vacation_*             — баланс, окно и история отпусков;
  cycle_anchor, year_start, strict_work_days_left — календарь цикла
                           (отпуск сдвигает якорь и начало года).

Инварианты:
  - все мутации state.json — под common.state_txn (flock на весь цикл
    «прочитал → изменил → записал»); функции *_locked только мутируют
    словарь, запись — на владельце транзакции;
  - снос необратим и безусловен: перед ним best-effort архив
    (windows_archive_dir), неудача архива снос НЕ отменяет; обратимый
    режим — только HRANITEL_REAL_WIPE=0 (испытания);
  - чтение состояния строгое (load_json strict): битый state.json
    останавливает вечер, а не «обнуляет» наказания.
"""
import json
import os
import signal
import subprocess
import sys
from datetime import datetime, timedelta, timezone

_ORIG_SUBPROCESS_RUN = subprocess.run

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import logs
import rules as rules_mod
from common import (LOSS_BUDGET_MAX_MIN, STATE_PATH,
                    load_conf, load_json, save_json)
import wsl as wsl_mod   # v1.3.0: звук WSLg при работе в WSL

DRY_RUN = os.environ.get("HRANITEL_DRY_RUN") == "1"
PACTL = os.environ.get("HRANITEL_PACTL", "pactl")   # подмена в тестах


def _ru():
    """Правила года (v1.5.0): все числа — из настройки, не из кода."""
    return rules_mod.rules()


def _now():
    """UTC-сейчас; HRANITEL_TEST_NOW подменяет время в тестах."""
    fake = os.environ.get("HRANITEL_TEST_NOW")
    if fake:
        return datetime.fromisoformat(fake)
    return datetime.now(timezone.utc)


def _state():
    """state.json целиком; строгость чтения — см. ниже (баг №12)."""
    # v1.2.2 (баг №12): строгое чтение — битое состояние поднимет
    # ValueError и остановит вечер/наказание, вместо молчаливого {}
    # (пустое состояние = «сброшенные» XP и наказания)
    return load_json(STATE_PATH, strict=True)


def _save(state):
    """Записать состояние (атомарная save_json: tmp → fsync → rename)."""
    save_json(STATE_PATH, state)


def _d(s):
    """«YYYY-MM-DD» → date (даты в state.json — строки)."""
    return datetime.strptime(s, "%Y-%m-%d").date()


def _s(d):
    """date → «YYYY-MM-DD» (обратное к _d)."""
    return d.strftime("%Y-%m-%d")


# ------------------------------------------------------------------ звук
def _student_uid():
    """(пользователь, uid) ученика для его аудиосервера; (None, None)."""
    try:
        import pwd
        conf = load_conf()
        user = (conf.get("user") or "").strip()
        if not user:
            return None, None
        pw = pwd.getpwnam(user)
        return user, pw.pw_uid
    except (KeyError, ImportError, OSError):
        return None, None


def _run_pactl(cmd, env=None, timeout=10):
    """Вызов pactl/runuser с зачисткой группы процессов при таймауте."""
    # тесты подменяют subprocess.run целиком — зовём подмену как есть
    # (обёртка с группой процессов ей не нужна)
    if subprocess.run is not _ORIG_SUBPROCESS_RUN:
        return subprocess.run(cmd, capture_output=True, text=True,
                              timeout=timeout, env=env)
    kw = dict(stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env)
    # своя сессия = своя группа процессов: при таймауте killpg уберёт
    # ВСЮ цепочку (runuser → env → pactl), а не только её родителя
    if os.name == "posix":
        kw["start_new_session"] = True
    proc = subprocess.Popen(cmd, **kw)
    try:
        out, err = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        if os.name == "posix":
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except OSError:
                pass
        else:
            proc.kill()
        proc.communicate()
        raise
    return subprocess.CompletedProcess(cmd, proc.returncode, out, err)


def _pactl(args):
    """Запустить pactl — ОТ ИМЕНИ УЧЕНИКА, если мы root (баг №7).

    Root без XDG_RUNTIME_DIR/PULSE_SERVER не видит аудиосервер
    пользовательской сессии: pactl возвращает rc=1, а раньше это
    никак не проверялось. Тестовая подмена бинарника через
    HRANITEL_PACTL работает как есть, без обёртки runuser.
    v1.2.2 (баг №5): путь сокета — КАНОНИЧЕСКИЙ
    /run/user/<uid>/pulse/native (каталог pulse, файл native);
    раньше писали …/pulse-native через дефис — такого сокета не
    существует, и с явно заданным PULSE_SERVER клиент не падает
    обратно на автопоиск: mute молча не работал бы на реальном
    Linux Mint (PulseAudio и PipeWire-pulse располагают сокет именно
    в $XDG_RUNTIME_DIR/pulse/native).
    v1.3.0 (WSL): звук в WSL — аудиосервер WSLg, ОБЩИЙ для всей
    системы. Аудио-наказание глушит вывод Windows-приложений
    Linux-дистрибутива — как задумано; runuser-обёртка не нужна
    (и бессмысленна: сервер не пользовательский). PULSE_SERVER
    берётся из окружения, если WSLg его уже задал, иначе подставляем
    найденный сокет WSLg.
    v1.14.5 (баг-репорт №1): сокет ищет wsl.pulse_env() — актуальный
    путь WSLg unix:/mnt/wslg/PulseServer, ранняя схема
    unix:/mnt/wslg/pulse/native остаётся запасной. Прежний жёсткий
    старый путь из служб systemd давал «Connection refused»: mute
    молча не работал (460 событий sound_mute_failed за полчаса).
    """
    cmd = [PACTL] + args
    if wsl_mod.is_wsl():
        env = wsl_mod.pulse_env()
        try:
            return _run_pactl(cmd, timeout=10, env=env)
        except (OSError, subprocess.SubprocessError):
            return None
    if os.geteuid() == 0 and PACTL == "pactl":
        user, uid = _student_uid()
        if user:
            cmd = ["runuser", "-u", user, "--", "env",
                   f"XDG_RUNTIME_DIR=/run/user/{uid}",
                   f"PULSE_SERVER=unix:/run/user/{uid}/pulse/native",
                   PACTL] + args
    try:
        return _run_pactl(cmd, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return None


def _sinks():
    """Список выходов звука; при ошибке pactl — пусто (не заглушка)."""
    r = _pactl(["list", "short", "sinks"])
    if r is None or r.returncode != 0:
        return []
    names = []
    for ln in (r.stdout or "").splitlines():
        ln = ln.rstrip()
        if not ln:
            continue
        parts = ln.split("\t")
        names.append(parts[1] if len(parts) > 1 else ln.strip())
    return names or ["@DEFAULT_SINK@"]


def _sink_muted(sink):
    """Текущий mute выхода: True/False/None (неизвестно)."""
    r = _pactl(["get-sink-mute", sink])
    if r is None or r.returncode != 0:
        return None
    out = (r.stdout or "").lower()
    if "yes" in out or "muted: 1" in out:
        return True
    if "no" in out:
        return False
    return None


def sound_mute(state=None):
    """Полностью выключить звук в ОС (все выходы ученика).

    v1.2.1 (баг №7): код возврата pactl проверяется — при неудаче
    (root без доступа к аудиосерверу) возвращается False, состояние
    НЕ помечается «звук выключен». Исходные состояния выходов
    сохраняются в state["sound_mute_before"], чтобы по окончании
    наказания вернуть их, а не включать всем подряд.
    """
    sinks = _sinks()
    if not sinks:
        return False
    # исходную карту mute собираем один раз — при повторном наложении
    # (продление) она не перезаписывается более поздней картиной
    prior = {} if state is not None and \
        "sound_mute_before" not in state else None
    ok = True
    for sink in sinks:
        if prior is not None:
            prior[sink] = _sink_muted(sink)
        r = _pactl(["set-sink-mute", sink, "1"])
        if r is None or r.returncode != 0:
            ok = False
    if prior is not None:
        state["sound_mute_before"] = prior
    return ok


def sound_unmute(state=None):
    """Вернуть звук после наказания — в ИСХОДНЫЕ состояния выходов.

    v1.2.1 (баг №7): раньше безусловно mute 0 всем — выход, который
    пользователь сам держал выключенным до наказания, принудительно
    включался. Теперь восстанавливаем сохранённое состояние.
    """
    prior = None
    if state is not None:
        prior = state.pop("sound_mute_before", None)
    sinks = _sinks()
    if not sinks:
        return False
    ok = True
    for sink in sinks:
        if prior and prior.get(sink) is True:
            arg = "1"        # и до наказания был выключен — остаётся
        else:
            arg = "0"
        r = _pactl(["set-sink-mute", sink, arg])
        if r is None or r.returncode != 0:
            ok = False
    return ok


def sound_off_for(state, seconds, reason):
    """Включить беззвучный режим на seconds вперёд (продлевая)."""
    logs.dbg("punish", "sound_off_for", seconds=round(seconds),
             reason=reason)
    # срок живёт в state.json, а не в pactl: перезагрузка (в которой
    # mute слетает) не спасает — демон Пульса на очередном тике
    # дочитает sound_off_until и снова заглушит выходы
    until = _now() + timedelta(seconds=seconds)
    cur = state.get("sound_off_until")
    if cur:
        try:
            if datetime.fromisoformat(cur) > until:
                return state          # уже выключено дольше — не сокращаем
        except ValueError:
            pass
    state["sound_off_until"] = until.isoformat()
    state["sound_off_reason"] = reason
    state["sound_asserted"] = None    # заставить демон сразу применить
    return state


def sound_active(state, now=None):
    """Беззвучие сейчас действует (срок sound_off_until не истёк)?"""
    until = state.get("sound_off_until")
    if not until:
        return False
    try:
        return (now or _now()) < datetime.fromisoformat(until)
    except ValueError:
        return False


def sound_off_remaining_s(state, now=None):
    """Остаток беззвучия в секундах (0 — не активно); отпуск
    замораживает остаток (sound_off_left_s, take_vacation).
    """
    until = state.get("sound_off_until")
    if not until:
        return 0
    try:
        return max(0, int((datetime.fromisoformat(until)
                           - (now or _now())).total_seconds()))
    except ValueError:
        return 0


# ---------------------------------------------------------- снос ОС
def wipe_now(reason):
    """Финальное наказание (XP исчерпаны / пропуск в строгом цикле).

    v1.2.3: АВТОМАТИЧЕСКИЙ снос ПО УМОЛЧАНИЮ (решение владельца —
    возврат к замыслу v1.2.1). Границы сноса: дом ученика +
    EFI/ubuntu, EFI/linuxmint + NVRAM-записи Linux; загрузчик
    Windows и NTFS-разделы НЕ трогаются (см. year.wipe).
    Обратимый режим ограничений — только при HRANITEL_REAL_WIPE=0
    (испытания). Сначала — попытка быстрого архива (неудача его
    не отменяет).
    """
    import year as year_mod
    conf = {}
    try:
        from common import load_conf
        conf = load_conf()
    except Exception:
        pass
    archive_info = None
    # двухфазность финала: сперва best-effort архив (только если путь
    # задан и каталог жив), затем снос; подтверждения архива снос не
    # ждёт — неудача или отсутствие архива наказание не отменяют
    try:
        dest = (conf.get("windows_archive_dir") or "").strip()
        if dest:
            from common import expand
            dest_dir = expand(dest)
            if os.path.isdir(dest_dir):
                archive_info, _msg = year_mod.make_archive(conf, dest_dir)
    except Exception:
        archive_info = None
    # WSL vs железо выбирает year.termination/wipe: в WSL —
    # wsl.exe --unregister (виртуальный диск дистрибутива целиком),
    # на железе — дом ученика + EFI/ubuntu,linuxmint + NVRAM
    return year_mod.termination(reason, archive_info)


# ---------------------------------------------------------- вердикт дня
def _worked_seconds(date_s):
    """ЧИСТАЯ работа дня по журналу (для лестницы доработки).

    v1.8.0: из зачёта вычитается неполезное время (unuseful_s) —
    лестница и вердикт считают одну и ту же величину.
    """
    m = None
    try:
        with open(os.path.join(_journal_dir(), f"{date_s}.json"),
                  encoding="utf-8") as f:
            m = (json.load(f) or {}).get("metrics") or {}
    except (OSError, ValueError):
        m = None
    if not isinstance(m, dict) or not isinstance(m.get("work_s"),
                                                  (int, float)):
        try:
            from daylog import replay_day
            m = replay_day(date_s, close_open=True)
        except Exception:
            return 0.0
    if not isinstance(m, dict):
        return 0.0
    work = float(m.get("work_s", 0) or 0)
    unuseful = float(m.get("unuseful_s", 0) or 0)
    return max(0.0, work - unuseful)


def _journal_dir():
    """Каталог журналов дней (общая константа JOURNAL_DIR)."""
    from common import JOURNAL_DIR
    return JOURNAL_DIR


def apply_verdict(date_s, verdict, work_s=None, ladder_ok=True,
                  day_type=None):
    """Применить наказания за день. Возвращает описание изменений.

    Идемпотентно: повторный вечер (автозакрытие + таймер 23:30 могут
    состязаться) не применяет наказание дважды — факт применения
    отмечается в состоянии по дате.
    verdict: PASS | FAIL | SKIP | NONE.
      PASS  — зачёт на РАБОЧЕМ дне: +1 к счётчику отработанных
              (каждые 32 дня дают 2 дня отпуска);
      FAIL  — провал нормы: −xp_fail XP полоски нормы, звук на 24 ч,
              штрафной день. v1.5.0 ЛЕСТНИЦА ДОРАБОТКИ (К-2, решение
              владельца): наказание уменьшается доработкой до полуночи —
              итоговые чистые часы решают: <6 ч — 100 %, от 6 ч — 80 %,
              от 7 ч — 60 % (правила года, penalty_ladder). Аномальные
              провалы (перевод часов, auditd — ladder_ok=False) лестницу
              НЕ смягчают: обман доработкой не лечится;
      SKIP  — полный пропуск рабочего дня: -1.0 XP пропусков, звук на
              24 ч только если это пропуск №1..3 за год, штрафной день;
      NONE   — выходной/отпуск/до старта: ничего.

    v1.7.0 (баг №7 ревью 3): весь цикл «прочитал→изменил→записал» —
    под ОДНОЙ блокировкой (common.state_txn). Раньше flock защищал
    только саму запись: параллельный тик демона (звук каждые 60 с,
    привязка штрафного дня в полночь) успевал записать СВОЮ версию
    состояния, и списанный XP откатывался, квота апелляций «не
    тратилась». Мутации — в _apply_verdict_locked; персистентностью
    владеет транзакция.
    """
    from common import state_txn
    with state_txn() as state:
        return _apply_verdict_locked(state, date_s, verdict,
                                     work_s, ladder_ok, day_type)


def _apply_verdict_locked(state, date_s, verdict, work_s=None,
                          ladder_ok=True, day_type=None):
    """Мутации вердикта над состоянием (запись — на владельце вызова).

    verdict: PASS | FAIL | SKIP | NONE — семантика прежняя (см. историю
    в ЖУРНАЛЕ.md, шаги 21–22).
    """
    ru = _ru()
    actions = []
    # маркер применённости ставится ДО мутаций: состязание вечеров
    # (автозакрытие и таймер 23:30) применит наказание один раз
    applied = state.setdefault("punish_applied", {})
    if applied.get(date_s) is not None:
        return {"wiped": False, "actions": ["(наказания за день уже "
                                            "применены — повтор пропущен)"],
                "xp_norm": state.get("xp_norm"),
                "xp_skip": state.get("xp_skip")}
    applied[date_s] = verdict

    # 1) «израсходован» ли штрафной день, назначенный на эту дату
    # v1.2.1 (баг №5): только на ПРОЖИТОМ дне (PASS/FAIL/SKIP).
    # Раньше NONE (день отпуска) молча списывал штрафной день —
    # наказание исчезало, не будучи применённым ни разу.
    if state.get("penalty_active_date") == date_s \
            and verdict in ("PASS", "FAIL", "SKIP"):
        state["penalty_active_date"] = None
        state["penalty_work_days_left"] = 0
        actions.append("штрафной день израсходован")

    # 2) день был рабочим — строгий счётчик тикает.
    # v1.7.0 (баг №9 ревью 3): тип дня берётся КАК ОН БЫЛ В МОМЕНТ
    # старта (записан в событии day_start ver=2) или из журнала якорей
    # (day_type_at: отпуск/смена графика задним числом прожитые дни
    # не переписывают). Раньше считалось по ТЕКУЩЕМУ якорю — догон
    # после отпуска судил вчерашний рабочий как выходной, и пропуск
    # исчезал (или появлялся из ниоткуда).
    dt = _d(date_s)
    if day_type is None:
        try:
            import cycle as cal
            day_type = cal.day_type_at(state, dt)
        except Exception:
            day_type = day_type_of(state, dt)
    was_work = day_type == "work"

    if verdict == "PASS" and was_work:
        # зачёт на рабочем дне: +1 к отработанным; каждый
        # vacation_every-й зачёт начисляет vacation_bonus дней отпуска
        worked = int(state.get("worked_days_total", 0)) + 1
        state["worked_days_total"] = worked
        if worked % int(ru["vacation_every"]) == 0:
            state["vacation_balance"] = int(
                state.get("vacation_balance", 0)) + int(ru["vacation_bonus"])
            actions.append(f"начислено {int(ru['vacation_bonus'])} дня "
                            f"отпуска (каждые {int(ru['vacation_every'])})")
    elif verdict == "FAIL" and was_work:
        # провал: счётчик года +1 (амнистия откатит и его); списание —
        # только с полоски НОРМЫ, полоску пропусков FAIL не трогает
        state["fails_year"] = int(state.get("fails_year", 0)) + 1
        # v1.5.0: лестница доработки (К-2) — процент штрафа по чистым часам
        if work_s is None:
            work_s = _worked_seconds(date_s)
        pct = rules_mod.ladder_percent(work_s, ru) if ladder_ok else 100.0
        penalty = round(float(ru["xp_fail"]) * pct / 100.0, 2)
        xp_before = round(float(state.get("xp_norm", ru["xp_norm_start"])), 2)
        xp = round(xp_before - penalty, 2)
        # кламп в 0: при почти пустой полоске фактическое списание
        # меньше номинала — амнистия вернёт именно фактическое
        state["xp_norm"] = max(0.0, xp)
        # детали дня для апелляции (П3): сколько списано и почему.
        # xp_before нужен амнистии: при клампе в 0 фактическое списание
        # меньше номинала — вернуть надо фактическое, не больше
        state.setdefault("punish_detail", {})[date_s] = {
            "verdict": "FAIL", "xp_delta": -penalty,
            "xp_before": xp_before, "ladder_pct": pct,
            "work_s": round(work_s)}
        hours_txt = f"{work_s / 3600:.2f} ч"
        if pct < 100:
            actions.append(f"-{penalty} XP нормы (лестница доработки: "
                           f"{hours_txt} чистой работы — {pct:g} % штрафа)")
        else:
            actions.append(f"-{penalty} XP нормы (полный штраф: "
                           f"{hours_txt} чистой работы)")
        logs.log("punish", "info", "verdict_fail",
                 date=date_s, work_s=round(work_s), ladder_pct=pct,
                 xp_delta=-penalty, xp_after=state["xp_norm"],
                 ladder_ok=ladder_ok)
        # полоска исчерпана: дальше — отложенный финал или снос;
        # беззвучие и штрафной день этого дня уже не назначаются
        if xp <= 0:
            # v1.5.0 (П3): XP упал в 0 от ПРОВАЛА — снос откладывается
            # на окно апелляции, если квота ещё есть (см. wipe_hold).
            # v1.7.0: фиксацию на диск делает транзакция apply_verdict
            hold = _make_wipe_hold(state, date_s, "xp_norm")
            if hold:
                return {"wiped": False, "wipe_hold": hold,
                        "xp_norm": 0.0, "actions": actions}
            return {"wiped": True, "reason": "xp_norm",
                    "xp_norm": 0.0, "actions": actions}
        sound_off_for(state, int(float(ru["sound_off_hours"]) * 3600),
                      f"провал нормы {date_s}")
        state["penalty_work_days_left"] = 1
        # v1.7.0: штрафной день ПРИНАДЛЕЖИТ этому дню — амнистия по
        # другому дню чужой штраф не снимает
        state["penalty_for_date"] = date_s
        actions.append("звук выключен на 24 ч; завтра штрафной день "
                       "(люфт 0, капча чаще и жёстче)")
    elif verdict == "SKIP" and was_work:
        # строгий цикл (первый года / первый после отпуска): любой
        # пропуск — снос сразу, без списаний и беззвучия
        if state.get("strict_work_days_left"):
            logs.log("punish", "err", "strict_skip_wipe", date=date_s)
            return {"wiped": True,
                    "reason": "strict_skip",
                    "actions": actions + ["пропуск в строгом цикле"]}
        # пропуск бьёт по полоске ПРОПУСКОВ фиксированным xp_skip —
        # лестницы доработки для пропусков нет (дорабатывать нечего)
        skips = int(state.get("skips_year", 0)) + 1
        state["skips_year"] = skips
        penalty_skip = round(float(ru["xp_skip"]), 2)
        xp = round(float(state.get("xp_skip", ru["xp_skip_start"]))
                   - penalty_skip, 2)
        state["xp_skip"] = max(0.0, xp)
        if xp <= 0:
            logs.log("punish", "err", "xp_skip_wipe", date=date_s,
                     skips=skips)
            return {"wiped": True, "reason": "xp_skip",
                    "skips_year": skips,
                    "actions": actions}
        actions.append(f"-{penalty_skip} XP пропусков "
                       f"(пропуск №{skips} за год)")
        # беззвучие — только на первые sound_off_skip_count пропусков
        # года (заводское 3); далее — только списание XP
        if skips <= int(ru["sound_off_skip_count"]):
            sound_off_for(state, int(float(ru["sound_off_hours"]) * 3600),
                          f"пропуск №{skips} ({date_s})")
            actions.append("звук выключен на 24 ч")
        else:
            actions.append("звук не гасится — лимит пропусков исчерпан")
        state["penalty_work_days_left"] = 1
        state["penalty_for_date"] = date_s
        actions.append("завтра штрафной день (люфт 0, капча чаще и жёстче)")
        logs.log("punish", "info", "verdict_skip", date=date_s,
                 skips=skips, xp_delta=-penalty_skip,
                 xp_after=state["xp_skip"])
    if verdict in ("PASS", "FAIL", "SKIP") and was_work:
        # рабочий день прожит (любым исходом) — счётчики двигаются
        if state.get("strict_work_days_left"):
            state["strict_work_days_left"] = int(
                state["strict_work_days_left"]) - 1
        if state.get("work_days_on_schedule") is not None:
            state["work_days_on_schedule"] = int(
                state["work_days_on_schedule"]) + 1

    return {"wiped": False, "actions": actions,
            "xp_norm": state.get("xp_norm"),
            "xp_skip": state.get("xp_skip")}


def day_type_of(state, dt):
    """Тип даты по ТЕКУЩЕМУ якорю цикла: work / rest / vacation /
    before_year (прошлые даты — cycle.day_type_at, см. баг №9 выше).
    """
    import cycle as cal
    return cal.day_type(state, dt)


# --------------------------------------------- отложенный финал (П3, v1.5.0)
def _make_wipe_hold(state, date_s, reason, now=None):
    """Снос при XP=0 от ПРОВАЛА откладывается на окно апелляции.

    Просьба владельца — апелляции должны иметь шанс сработать ДО сноса.
    Если квоты нет или апелляция уже подана и отклонена — откладывать
    нечего, снос исполняется сразу (возврат None).
    Пока окно открыто, снос держится; поданная апелляция продлевает
    удержание до её решения (см. wipe_hold_check / on_appeal_rejected).
    """
    now = now or _now()
    ru = _ru()
    # v1.8.0-ревью: повторный FAIL при уже открытом окне не должен
    # переносить дедлайн сноса на новые сутки — окно уже назначено.
    if state.get("wipe_hold"):
        return state["wipe_hold"]
    # отсрочка оправдана, только пока ученик ЕЩЁ может подать:
    # квота выключена (0) или исчерпана → None → снос немедленно
    quota = int(ru.get("appeals_per_year", 2))
    if quota <= 0:
        return None
    used = int(state.get("appeals_used", 0))
    if used >= quota:
        return None
    hold = {"date": date_s, "reason": reason,
            "expires": (now + timedelta(
                hours=float(ru.get("appeal_window_h", 24)))).isoformat()}
    state["wipe_hold"] = hold
    # v1.7.0: запись — на владельце вызова (транзакция apply_verdict);
    # функция только мутирует состояние
    logs.log("punish", "warn", "wipe_hold_set",
             date=date_s, reason=reason, expires=hold["expires"])
    return hold


def _appeal_rejected_locked(state, date_s, now=None):
    """Мутация отклонённой апелляции (запись — на владельце вызова).

    Возвращает True, если после мутации нужен снос (XP нормы на нуле
    и финал был отложен именно на эту апелляцию).
    """
    now = now or _now()
    hold = state.get("wipe_hold")
    if not hold:
        return False
    state.pop("wipe_hold", None)
    return bool(hold.get("reason") == "xp_norm"
                and float(state.get("xp_norm", 0)) <= 0)


def on_appeal_rejected(state, date_s, now=None):
    """Апелляция отклонена: если финал был отложен — исполняем снос.

    Вызывается из appeal.judge_appeal (внутри его транзакции — тогда
    передайте _appeal_rejected_locked) и отдельно. Возврат: True —
    снос исполнен.
    v1.7.0 (баг №7 ревью 3): мутация — под транзакцией, снос — ПОСЛЕ
    закрытия транзакции (снос внутри блокировки писал бы состояние
    поверх незакрытой транзакции).
    """
    from common import state_txn
    with state_txn() as st:
        need_wipe = _appeal_rejected_locked(st, date_s, now)
    if need_wipe:
        logs.log("punish", "err", "wipe_after_reject", date=date_s)
        wipe_now(f"полоска XP нормы упала до 0; апелляция {date_s} "
                 f"отклонена")
        return True
    return False


def wipe_hold_check(state=None, now=None):
    """Исполнить отложенный снос, если окно апелляции закрылось.

    Вызывается демоном на каждом тике и вечерним процессом.
    Пока апелляция по этому дню на рассмотрении — держим (не сносим).
    Возврат: None | {"wiped": True} | {"hold": …}.
    v1.7.0 (баг №7 ревью 3): БЕЗ держателя запись не выполняется вовсе
    (демон тикает каждые 5 с — state.json не должен перезаписываться
    вхолостую); мутация — под транзакцией, снос — после неё.
    """
    state = state if state is not None else _state()
    now = now or _now()
    hold = state.get("wipe_hold")
    if not hold:
        return None
    try:
        exp = datetime.fromisoformat(hold.get("expires", ""))
    except ValueError:
        exp = now
    # апелляция по этому дню подана и ещё рассматривается?
    try:
        import appeal as appeal_mod
        a = appeal_mod.appeal_for(hold.get("date", ""), state)
        if a and a.get("status") == "pending":
            return {"hold": hold, "pending": True}
    except Exception:
        pass
    if now <= exp:
        return {"hold": hold}
    # окно закрылось без амнистии — снос (мутация транзакционно)
    from common import state_txn
    with state_txn() as st:
        st.pop("wipe_hold", None)
    reason = (f"XP упал до 0 ({hold.get('reason')}); окно апелляции "
              f"закрылось {exp.isoformat()} без амнистии")
    logs.log("punish", "err", "wipe_after_hold",
             date=hold.get("date"), reason=hold.get("reason"))
    wipe_now(reason)
    return {"wiped": True, "reason": hold.get("reason")}


# ---------------------------------------------------------- штрафной день
def penalty_active_for(state, date_s):
    """Штрафной день привязан к этой дате?"""
    return state.get("penalty_active_date") == date_s


def bind_penalty_day(state, date_s):
    """Назначить штрафной день на первый рабочий день (вызывает демон).

    v1.2.1 (баг №5): если старая привязка УЖЕ прошла (её накрыл
    отпуск или машина не включалась) — перепривязываем к текущему
    рабочему дню, а не отказываемся навсегда: раньше застрявшая
    дата блокировала все последующие привязки до конца года.
    v1.7.0 (баг №7 ревью 3): запись — под транзакцией (перечитать →
    изменить → записать одной блокировкой): полночная привязка
    демона больше не может затереть параллельный вечерний вердикт.
    Переданный словарь мутируется как раньше (контракт тестов).
    """
    if not state.get("penalty_work_days_left"):
        return False
    cur = state.get("penalty_active_date")
    if cur == date_s:
        return False                 # уже привязан к сегодня
    if cur and _d(cur) > _d(date_s):
        return False                 # привязка на будущее — не трогаем
    state["penalty_active_date"] = date_s
    from common import state_txn
    with state_txn() as st:
        # перепроверка на свежем состоянии: за время ожидания блокировки
        # вечерний вердикт мог изменить счётчик
        if not st.get("penalty_work_days_left"):
            state["penalty_active_date"] = cur
            return False
        st["penalty_active_date"] = date_s
    logs.info("punish", "penalty_day_bound", date=date_s)
    return True


# ---------------------------------------------------------- отпуск
def vacation_balance(state):
    """Доступные дни отпуска (начисляются зачётами — apply_verdict)."""
    return int(state.get("vacation_balance", 0))


def take_vacation(n_days, now=None):
    """Взять отпуск на n_days дней начиная с завтрашнего дня.

    Замораживает все состояния и сдвигает календарные даты вперёд
    на срок отпуска: якорь цикла и начало года переносятся на n_days,
    цикл продолжится ровно с того места, где остановился.
    Выход из отпуска включает строгий режим на первый рабочий цикл.
    Звук, если был выключен, замирает на время отпуска и продолжает
    тикать после возвращения.
    v1.7.0 (баг №7 ревью 3): мутации — под транзакцией state_txn
    (команда пользователя может совпасть с вечерним вердиктом).
    """
    from common import state_txn, _to_local
    now = now or _now()
    n_days = int(n_days)
    if n_days < 1:
        return {"ok": False, "error": "Отпуск: нужно число дней от 1."}
    with state_txn() as state:
        if state.get("vacation_until"):
            return {"ok": False, "error": "Отпуск уже идёт "
                                          f"до {state.get('vacation_until')}."}
        bal = vacation_balance(state)
        if n_days > bal:
            return {"ok": False,
                    "error": f"Недостаточно дней отпуска: есть {bal}, "
                             f"запрошено {n_days}."}
        # v1.8.0-ревью: «завтра» — в МЕСТНОМ поясе дня, а не по UTC:
        # после полуночи по Москве UTC-дата ещё вчерашняя, и отпуск
        # начинался на день раньше.
        today_local = _to_local(now).date()
        start = today_local + timedelta(days=1)
        until = start + timedelta(days=n_days - 1)
        state["vacation_from"] = _s(start)
        state["vacation_until"] = _s(until)
        # v1.8.0-ревью: история отпусков — после разморозки окно
        # очищается, а прожитые отпускные дни обязаны остаться
        # отпусками (иначе догон вечера судит их как SKIP).
        log = state.get("vacation_log")
        if not isinstance(log, list):
            log = []
        log.append({"from": _s(start), "until": _s(until)})
        state["vacation_log"] = log
        state["vacation_balance"] = bal - n_days
        state["vacation_days_taken"] = int(
            state.get("vacation_days_taken", 0)) + n_days
        # v1.2.1 (баг №5): отпуск НЕ глотает штрафной день — если
        # назначенный день попал в отпуск, снимаем привязку (счётчик
        # остаётся), после отпуска демон привяжет его к первому рабочему
        pdate = state.get("penalty_active_date")
        if pdate and start <= _d(pdate) <= until:
            state["penalty_active_date"] = None
        # сдвиг календарных дат вперёд на срок отпуска
        anchor = _d(state.get("cycle_anchor", _s(today_local))) + timedelta(days=n_days)
        state["cycle_anchor"] = _s(anchor)
        # выход из отпуска: первый рабочий цикл — строгий
        import cycle as cal
        w, _r = cal.schedule_of(state)
        # v1.7.0 (баг №9): новый якорь действует С ПЕРВОГО ДНЯ ОТПУСКА —
        # прожитые до отпуска дни остаются на старом якоре (тип дня
        # считается по якорю, действовавшему В ТОТ ДЕНЬ)
        cal.anchor_log_append(state, _s(start), _s(anchor), (w, _r))
        ys = _d(state.get("year_start", _s(today_local))) + timedelta(days=n_days)
        state["year_start"] = _s(ys)
        # v1.2.4: отпуск, взятый СЕРЕДИНОЙ рабочего дня, опережает вечерний
        # вердикт этого дня — вердикт снимет один день со СВЕЖЕГО счётчика,
        # и цикл после отпуска остался бы на день «недострогим» (3 вместо 4).
        # Если сегодня рабочий день и вердикта ещё нет — компенсируем +1.
        try:
            pending_today = (cal.day_type(state, today_local) == cal.WORK
                             and (state.get("punish_applied") or {}).get(
                                 _s(today_local)) is None)
        except Exception:
            pending_today = False
        state["strict_work_days_left"] = w + (1 if pending_today else 0)
        # заморозить таймер звука
        rem = sound_off_remaining_s(state, now)
        if rem > 0:
            state["sound_off_left_s"] = rem
            state.pop("sound_off_until", None)
            state.pop("sound_asserted", None)   # иначе демон снимет mute в отпуске
            state["sound_off_reason"] = (state.get("sound_off_reason") or "" \
                + "") + " (заморожен на время отпуска)"
        return {"ok": True, "from": _s(start), "until": _s(until),
                "days": n_days, "balance_left": state["vacation_balance"],
                "anchor_shifted_to": state["cycle_anchor"],
                "year_start_shifted_to": state["year_start"]}


def resume_after_vacation(state, now=None):
    """Разморозка после отпуска (вызывает демон на первый день после).

    v1.7.0 (баг №7 ревью 3): запись — транзакцией (полночная разморозка
    демона больше не может затереть параллельный вечерний вердикт).
    Переданный словарь синхронизируется для последующего тика.
    """
    from common import state_txn
    now = now or _now()
    with state_txn() as st:
        left = st.pop("sound_off_left_s", None)
        if left is not None and left > 0:
            st["sound_off_until"] = (now + timedelta(seconds=int(left))
                                     ).isoformat()
        st.pop("vacation_from", None)
        st.pop("vacation_until", None)   # окно закрыто — иначе следующий
        #                              отпуск посчитается «уже идущим»
    # синхронизация переданного состояния (демон тикает им дальше)
    if left is not None and left > 0:
        state["sound_off_until"] = (now + timedelta(seconds=int(left))
                                    ).isoformat()
    state.pop("sound_off_left_s", None)
    state.pop("vacation_from", None)
    state.pop("vacation_until", None)


# ---------------------------------------------------------- смена графика
def change_schedule(w, r, now=None):
    """Смена расписания: не раньше N отработанных рабочих дней по текущему
    (кулдаун из правил года, заводское 7).

    Действует со следующего дня: новый цикл начинается с рабочего №1.
    v1.7.0 (баг №7 ревью 3): мутация — под транзакцией state_txn.
    """
    from common import state_txn, _to_local
    now = now or _now()
    ru = _ru()
    cooldown = int(ru["schedule_cooldown_workdays"])
    try:
        w, r = int(w), int(r)
    except (TypeError, ValueError):
        return {"ok": False, "error": "Нужны два числа: рабочие и выходные."}
    if not (1 <= w <= 14):
        return {"ok": False,
                "error": "Рабочих дней в цикле: от 1 до 14."}
    if not (0 <= r <= 14):
        return {"ok": False,
                "error": "Выходных дней в цикле: от 0 до 14."}
    with state_txn() as state:
        elapsed = int(state.get("work_days_on_schedule", 0))
        if elapsed < cooldown:
            need = cooldown - elapsed
            return {"ok": False,
                    "error": f"Кулдаун: по текущему графику отработано "
                             f"{elapsed} из {cooldown} "
                             f"рабочих дней (осталось {need})."}
        if state.get("vacation_until"):
            return {"ok": False,
                    "error": "Нельзя менять график во время отпуска."}
        # v1.8.0-ревью: «завтра» — по МЕСТНОЙ дате (как в take_vacation).
        tomorrow = _to_local(now).date() + timedelta(days=1)
        old = state.get("schedule")
        state["schedule"] = {"work_days": w, "rest_days": r}
        state["cycle_anchor"] = _s(tomorrow)      # завтра — рабочий №1
        # v1.7.0 (баг №9): смена графика НЕ переписывает тип прожитых дней
        import cycle as _cal
        _cal.anchor_log_append(state, _s(tomorrow), _s(tomorrow), (w, r))
        state["work_days_on_schedule"] = 0         # кулдаун с нуля
        if state.get("strict_work_days_left"):
            state["strict_work_days_left"] = w    # строгий цикл не пройден —
            #                              первый цикл нового графика строгий
    logs.info("punish", "schedule_changed",
              work=w, rest=r, from_=_s(tomorrow))
    return {"ok": True, "schedule": {"work_days": w, "rest_days": r},
            "from": _s(tomorrow), "old": old}


def schedule_change_allowed(state):
    """Кулдаун смены графика пройден? (запрос UI/CLI, без мутаций)."""
    return int(state.get("work_days_on_schedule", 0)) \
        >= int(_ru()["schedule_cooldown_workdays"])


# ---------------------------------------------------------- проверки дня
def check_params_for(state, date_s):
    """Параметры проверки присутствия на дату (v1.6.0, П1).

    Возвращает словарь:
      idle_s         — порог тишины до окна «Ты здесь?»;
      window_s       — окно ответа на это окно;
      sudden_window_s— окно ответа внезапной проверки;
      sudden_mean_s  — средний интервал внезапных проверок (0 = выкл).
    Штрафной день жёстче: тишина ловится раньше, окно короче
    (заводские 180 с / 90 с — как задумано в П1 журнала патча).
    """
    ru = _ru()
    pen = penalty_active_for(state, date_s)
    return {
        "idle_s": int(ru["presence_idle_penalty_s"] if pen
                      else ru["presence_idle_s"]),
        "window_s": int(ru["presence_window_penalty_s"] if pen
                        else ru["presence_window_s"]),
        "sudden_window_s": int(ru["sudden_check_window_s"]),
        "sudden_mean_s": int(ru["sudden_check_mean_s"]),
    }


def set_budget(minutes, state=None):
    """Смена люфта: свободный ввод, потолок 60 минут, действует через 24 ч."""
    from common import LOSS_CHANGE_DELAY_H, state_txn
    try:
        minutes = int(minutes)
    except (TypeError, ValueError):
        return {"ok": False, "error": "Нужно число минут."}
    if not (1 <= minutes <= LOSS_BUDGET_MAX_MIN):
        return {"ok": False,
                "error": f"Бюджет потерь: от 1 до {LOSS_BUDGET_MAX_MIN} минут."}
    # v1.8.0-ревью: read-modify-write вне state_txn терял параллельный
    # вечерний вердикт (демон передавал устаревший self.state и записывал
    # его целиком). Теперь мутация — под общей транзакцией.
    with state_txn() as st:
        st["loss_budget_pending"] = {
            "value": minutes,
            "effective_at": (_now() + timedelta(
                hours=LOSS_CHANGE_DELAY_H)).isoformat(),
        }
        if state is not None:
            state.clear()
            state.update(st)
    return {"ok": True, "effective_in_hours": LOSS_CHANGE_DELAY_H}
