# -*- coding: utf-8 -*-
"""Пульс — демон рабочего дня.

Запускается от root как systemd-служба. Общается через unix-сокет
/run/hranitel/pulse.sock (группа hranitel). Источник истины — журнал
событий /var/lib/hranitel/pulse.jsonl; при рестарте состояние
восстанавливается replay-ем сегодняшних событий.

Состояния дня: none -> work <-> break -> closed. Кнопки «стоп» нет.

v1.2: банов нет. Наказания — в punish.py (полоски XP, звук, штрафной
день). Демон на каждом тике перечитывает state.json (календарь,
штрафной день, звук, отпуск всегда свежие) и:
  - привязывает штрафной день к первому рабочему дню после нарушения;
  - держит звук выключенным, пока идёт беззвучное наказание (каждую
    минуту подтверждает mute), и возвращает его сам по истечении;
  - сдвигает календарь после отпуска (якорь переносится при взятии).

Потери (бюджет по конфигу, максимум 60 мин; в штрафной день — 0):
  v1.6.0 (П1): проверка присутствия ОДНА — окно «Ты здесь?» возникает
  ПО СОБЫТИЮ тишины (порог presence_idle_s, обычный день 900 с,
  штрафной 180 с; ± presence_idle_jitter_pct — от эпизода к эпизоду),
  подтверждение кнопкой прощает тишину; плюс редкие ВНЕЗАПНЫЕ проверки
  при активности (анти-джигглер, sudden_check_mean_s). Расписания
  капч больше нет. Агент мёртв — проверки не вооружаются и дедлайн
  откладывается (нельзя провалить то, что никто не мог увидеть).

Все метки двойные: wall (настенные) и mono (BOOTTIME — тикает и во
сне, v1.2.2). Рассинхрон между соседними событиями > 60 c = событие
clock_jump (перевод часов попадает в отчёт). Смена boot_id — была
перезагрузка: событие boot_detected, база сравнения сбрасывается
(v1.2.2: раньше обычный сон/перезагрузка давали ЛОЖНЫЙ clock_jump
и FAIL дня).

Клиенты сокета (одна JSON-строка — один ответ): агент сеанса
(idle, agent_seen, app_report), приёмник расширения браузера
(unuseful_beat, presence), CLI/пульт (start_day, close_day,
app_mark, set_budget, status, ...). Журнал pulse.jsonl хранит
ТОЛЬКО факты (тип, wall/mono/boot_id, счётчики): тексты нотаций
ИИ-критика не пишутся нигде.

Кэш _events_today: сегодняшний срез журнала живёт в памяти,
инвалидация — по отпечатку (день, размер файла, mtime_ns):
свои записи попадают в кэш сразу (_cache_note), чужие (тесты,
восстановление) ловятся честным перечитыванием.

ЛОВУШКА ИМПОРТА: модуль common импортирован ПО ИМЕНАМ
(from common import ...), поэтому внутри пишется now_mono(),
а НЕ common.now_mono(); обращение через common_mod — только к
тому, чего нет в списке импорта (app_marks_*, _to_local;
state_txn доимпортируется внутри функций). Время в тестах
подменяют HRANITEL_TEST_NOW / HRANITEL_TEST_MONO (t_wall/t_mono).
"""
import json
import os
import queue
import random
import re
import socket
import socketserver
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import logs
import telemetry
import rules as rules_mod
import common as common_mod
from common import (CONF_PATH, append_event, boot_id, day_str,
                    load_conf, load_json, now_mono, now_wall, read_events,
                    SOCKET_PATH, STATE_DIR, STATE_PATH, PULSE_LOG,
                    LOSS_BUDGET_MAX_MIN,
                    CLOCK_JUMP_THRESHOLD_S, tzinfo)
import cycle as cal
import punish
import predict as predict_mod
import sound as sound_mod
import notation as notation_mod

TEST_NOW = os.environ.get("HRANITEL_TEST_NOW")        # для тестов: iso-время
TEST_MONO = os.environ.get("HRANITEL_TEST_MONO")      # для тестов: float


def t_wall():
    """Сейчас wall-время (aware UTC); в тестах — HRANITEL_TEST_NOW."""
    if TEST_NOW:
        return datetime.fromisoformat(TEST_NOW).astimezone(timezone.utc)
    return now_wall()


def t_mono():
    """Сейчас mono-время (BOOTTIME); в тестах — HRANITEL_TEST_MONO."""
    if TEST_MONO is not None:
        return float(TEST_MONO)
    return now_mono()


# Логика дня (события -> счётчики) живёт в daylog.py — единое место истины.
from daylog import apply_event, new_day, next_sudden, replay_day  # noqa: F401


def _parse_wall(s):
    """ISO-строка -> aware-datetime UTC; пусто/None -> None
    (мусорная строка бросает ValueError)."""
    return datetime.fromisoformat(s).astimezone(timezone.utc) if s else None


def _day_end_local(day_date_s):
    """23:59:59 указанных суток в поясе дня Хранителя (конфиг tz)."""
    naive = datetime.strptime(day_date_s, "%Y-%m-%d").replace(
        hour=23, minute=59, second=59)
    tz = tzinfo()
    return naive.replace(tzinfo=tz) if tz is not None else naive.astimezone()


# v1.13.0 (P2 взломщика Р3): класс окна — ВНЕШНИЙ ввод (X11/сокет) и
# попадает в чувствительные стоки: innerHTML пульта расширения,
# промпт ИИ-судьи, markdown отчёта и Pango-плашку yad. Консервативный
# charset: буквы/цифры (в т.ч. юникод), «.», «-», «@», «+», «_» — всё
# остальное (скобки, кавычки, угловые скобки, переводы строк)
# вырезается. Один фикс закрывает XSS, prompt-injection и поломку
# Pango-разметки сразу.
_APP_CLASS_RE = re.compile(r"[^\w.@+-]", re.UNICODE)


def clean_app_class(s):
    """Нормализация класса окна / имени бинарника: charset + длина."""
    return _APP_CLASS_RE.sub("", str(s or "")).strip()[:100].strip()


def app_key(cls, exe=""):
    """Ключ реестра меток приложений (v1.13.0, P1 взломщика Р3).

    «КЛАСС@exe» — точная метка (ставит плашка/пульт): чужое окно,
    назвавшееся WM_CLASS'ом одобренного класса, доверие НЕ наследует,
    плашка спросит снова. Голый «КЛАСС» — вайлдкард (CLI/UI без exe):
    осознанное доверие всем бинарникам класса."""
    cls = clean_app_class(cls)
    exe = clean_app_class(exe)
    if not cls:
        return ""
    return f"{cls}@{exe}" if exe else cls


# ---------------------------------------------------------------- ядро

class Pulse:
    """Ядро демона: смена дня, капчи, звук, приложения, нотации.

    Один экземпляр на процесс. Состояние дня — self.day (словарь
    daylog, после старта пополняется событиями), календарь и
    наказания — state.json, перечитываются на каждом кадре.
    Кадр tick() и команды сокета выполняются под self.lock (RLock),
    поэтому не гоняются друг с другом.
    """
    def __init__(self):
        """Старт демона: replay сегодняшних событий из pulse.jsonl.

        Восстанавливает: базу сравнения clock_jump (last_wall/mono/
        boot_id), свежесть агента, висящую плашку приложения с
        дедлайном, фокус приложения, флаг «нотация уже звучала»,
        кэш событий. Чистит осиротевшие wav нотаций в /tmp и сразу
        синхронизирует луп капчи штрафного дня.
        """
        self.conf = load_conf()
        self._conf_mtime = None
        # v1.14.6: прогреваем сервер Pocket TTS в фоне, чтобы первая
        # нотация не ждала загрузки модели десятки секунд.
        try:
            if notation_mod.enabled(self.conf):
                notation_mod.warmup()
        except Exception:                             # noqa: BLE001
            pass
        # v1.2.2 (баг №12): битое state.json — не «пустое состояние»:
        # load_json(strict=True) сохранит .corrupt-копию и возбудит ошибку,
        # демон упадёт громко (systemd перезапустит; причина — в журнале).
        self.state = load_json(STATE_PATH, strict=True)
        self.today = day_str()
        self.day = replay_day(self.today)
        # v1.8.0-ревью: рейт-лимит битов неполезного времени (по хостам)
        self._unuseful_last = {}
        # v1.14.6 (баг-лист №5): момент последнего бита неполезного времени —
        # для живой оценки счётчика между битами (иначе он «прыгал» раз в
        # 30–60 с и выглядел как аномалия).
        self._last_unuseful_wall = None
        # v1.14.5 (баг-репорт №4): серия неудач подтверждения
        # mute — для отката частоты попыток (см. tick_sound)
        self._mute_fail_streak = 0
        self.last_idle_ms = None
        self.last_idle_mono = None
        # v1.6.0 (П1): момент последнего отчёта агента о простое —
        # «агент жив»; и джиттер порога тишины текущего эпизода
        self.last_idle_wall = None
        # v1.8.2 (жалоба №5): момент последнего СОКЕТ-сердцебиения агента
        # (cmd agent_seen, раз в 60 с). Отчёты о простое требуют X
        # (xprintidle) — в WSL DISPLAY в пользовательской службе может
        # не быть, и живой агент без X выглядел «мёртвым» в doctor и
        # помечал работу «неподтверждённой». Сердцебиение — основной
        # признак жизни, X — дополнительный.
        self.last_agent_seen_wall = None
        self._idle_jitter = 1.0
        # очередь дублей в ActivityWatch
        self._aw_queue = queue.Queue(maxsize=50)
        self._aw_thread = None
        # v1.2.1 (баг №3): последняя пара (wall, mono) реального события —
        # по ней детектируется перевод настенных часов
        self.last_wall = None
        self.last_mono = None
        # v1.2.2 (баг №2): идентификатор загрузки из последнего события —
        # по его смене отличаем ПЕРЕЗАГРУЗКУ от перевода часов
        self.last_boot_id = None
        self.lock = threading.RLock()   # v1.2.1: тик/команды не гоняются
        # v1.5.0: предугадание штрафа — состояние уведомлений
        self.predict_note = {"level": None, "id": 0, "last_notice": None,
                             "last_remind": None}
        self._dbg_every = {"t": None}
        # v1.9.0 («Часть 5», решение владельца от 2026-12-02): звуковой
        # сигнальщик — итоги смены/апелляций + лупы капчи штрафного дня
        # и «неполезного» сайта; и присутствие на сайтах (отчёты фона)
        self.sound = sound_mod.Director(on_event=self._sound_log)
        self._presence = {"wall": None, "host": ""}
        # v1.12.0: приложения (плашка «Это полезное приложение?»).
        # Реестр меток — файл (переживает рестарты и годы); фокус и
        # висящая плашка — состояние дня, восстанавливается replay-ем.
        self._app_focus = {"cls": "", "ok": None, "wall": None, "exe": ""}
        self._app_bad_since = None    # начало непрерывного фокуса на неодобренном
        # v1.13.0 (P2 взломщика Р3): рейт-лимиты сокет-команд — флуд
        # app_report/agent_seen/меток не раздувает журнал и не гоняет
        # tick на каждом сообщении (легальные каденции: отчёты ~10 с,
        # сердцебиения 60 с, метки — руки человека)
        self._app_report_last = None
        self._app_answer_last = None
        self._agent_seen_log_last = None
        self._app_report_wall = None  # для doctor: жив ли контур приложений
        self._flood_last = None
        # v1.13.0 (P2 эксплуатационщика Р3): кэш сегодняшних событий —
        # status() читает журнал из памяти. Полный скан pulse.jsonl
        # (к концу года 50–70 МБ) на каждом опросе каждые ~5 с — линейная
        # деградация (~215–300 мс и удержание замка демона к концу
        # года). Кэш инвалидируется по (день, размер, mtime): свои
        # записи учитываются мгновенно, чужие (тесты, восстановление)
        # — честным перечитыванием файла.
        self._ev_cache = []
        self._ev_cache_key = None
        _today_events = read_events(PULSE_LOG, day_prefix=self.today)
        self._ev_cache = _today_events
        self._ev_cache_key = self._journal_key()
        for ev in _today_events:
            if ev.get("wall") and ev.get("mono") is not None:
                self.last_wall = ev["wall"]
                self.last_mono = ev["mono"]
            if ev.get("boot_id"):
                self.last_boot_id = ev["boot_id"]
            # v1.8.2: восстановить момент жизни агента после рестарта
            # демона — агент всё это время слал сердцебиения, не «с нуля»
            if ev.get("type") == "agent_seen" and ev.get("wall"):
                self.last_agent_seen_wall = ev["wall"]
        self._app_gate = None         # {"cls", "exe", "shown_wall", "deadline"}
        _ag = self.day.get("app_gate")
        if _ag and _ag.get("cls"):
            _sw = _ag.get("shown_wall")
            if isinstance(_sw, datetime):
                _sw_dt = _sw
            else:
                _sw_dt = _parse_wall(_sw)
            try:
                _to = int(rules_mod.rules().get("app_gate_timeout_s", 120))
            except (TypeError, ValueError):
                _to = 120
            # v1.13.0 (P3 эксплуатационщика Р3): битая/отсутствующая метка
            # времени показа — не «вечный вопрос»: дедлайн от сейчас,
            # автовето сработает и после грязного рестарта
            self._app_gate = {"cls": str(_ag["cls"])[:100],
                              "exe": str(_ag.get("exe") or "")[:60],
                              "shown_wall": _sw_dt,
                              "deadline": (_sw_dt + timedelta(seconds=_to)
                                           if _sw_dt
                                           else t_wall() + timedelta(
                                               seconds=_to))}
        # v1.13.0 (P3 взломщика Р3): фокус восстанавливается С меткой
        # времени и exe — событие app_focus теперь их хранит (фолбэк UI
        # и рестарт честно считают свежесть гейта, а не «нет метки =
        # выключено»)
        _af = self.day.get("app_focus") or {}
        if _af.get("cls"):
            self._app_focus = {"cls": str(_af["cls"])[:100],
                               "ok": _af.get("ok"),
                               "wall": _parse_wall(_af.get("wall")),
                               "exe": str(_af.get("exe") or "")[:60]}
        # v1.10.0 («нотации»): жёсткий ИИ-критик по первому сигналу
        # предсказателя. «Уже прочитана сегодня» восстанавливается из
        # журнала Пульса — рестарт демона среди смены не даёт нотации
        # прозвучать дважды (событие notation хранит только ФАКТ, без
        # текста — текст нигде не сохраняется, п.5 задания владельца)
        self._notation_spoken = any(
            e.get("type") == "notation" and e.get("ok")
            and (e.get("shift_date") or self.today) == self.today
            for e in _today_events)
        self._notation_busy = False
        # v1.11.0-ревью (P2): рестарт демона мог случиться ПОСЕРЕДИНЕ
        # речи — осиротевший wav (и его .norm-двойник) остался в /tmp.
        # Нотации сейчас точно нет (демон только стартует) — чистим
        # хвосты, чтобы они не копились и не «жили» на диске (п.5).
        try:
            import glob as _glob
            import tempfile as _tf
            for _f in _glob.glob(
                    os.path.join(_tf.gettempdir(),
                                 "hranitel-notation-*")):
                os.unlink(_f)
        except OSError:
            pass                     # чистка желательна, не критична
        # рестарт демона среди висящей капчи штрафного дня — луп
        # возобновляется сразу, не дожидаясь первого тика
        self._sync_captcha_sound()
        logs.info("pulse", "daemon_start",
                  day=self.today, state=self.day["state"])

    # -- служебное ------------------------------------------------------

    def reload_state(self):
        """Перечитать состояние: вечерний судья мог сменить календарь."""
        try:
            self.state = load_json(STATE_PATH, strict=True)
        except ValueError:
            # v1.2.2 (баг №12): состояние БИТОЕ — держим последнее
            # известное в памяти, а не пустое (иначе сброс XP/наказаний).
            # Битая копия уже сохранена .corrupt-<штамп> самим load_json.
            append_event(PULSE_LOG, {
                "type": "state_corrupt_hold",
                "wall": t_wall().isoformat(),
                "note": "демон держит последнее валидное состояние"})
            self._cache_note({"type": "state_corrupt_hold",
                              "wall": t_wall().isoformat()})
            # v1.8.0-r6: телеметрия — битое состояние = потерянный бой,
            # это первый кандидат на разбор при сборке нового патча
            telemetry.record("state_corrupt_hold")

    def reload_conf(self):
        """Перечитать конфиг по mtime (v1.5.0: правила года живые).

        Правила, изменённые «hranitel rules set …», применяются с
        ближайшего тика — без перезапуска службы.
        """
        try:
            m = os.stat(CONF_PATH).st_mtime
        except OSError:
            m = None
        if m is not None and m != self._conf_mtime:
            self._conf_mtime = m
            self.conf = load_conf()
            logs.info("pulse", "conf_reloaded")

    # -- кэш журнала (v1.13.0, P2 эксплуатационщика Р3) ---------------

    def _journal_key(self):
        """Отпечаток файла журнала: (день, размер, mtime_ns)."""
        try:
            st = os.stat(PULSE_LOG)
            return (self.today, st.st_size, st.st_mtime_ns)
        except OSError:
            return (self.today, None, None)

    def _events_today(self):
        """Сегодняшние события журнала — из кэша, без скана файла.

        Изменение файла (своё или чужое) ловится по отпечатку: своё уже
        учтено в кэше (_cache_note), чужое (тесты/восстановление)
        — перечитыванием."""
        if self._ev_cache_key is None \
                or self._ev_cache_key != self._journal_key():
            self._ev_cache = read_events(PULSE_LOG, day_prefix=self.today)
            self._ev_cache_key = self._journal_key()
        return self._ev_cache

    def _cache_note(self, ev):
        """Своя запись в журнал — учесть в кэше без перечитывания."""
        try:
            _d = common_mod._to_local(
                datetime.fromisoformat(ev.get("wall"))).date().isoformat()
        except (ValueError, TypeError, AttributeError):
            _d = ""
        if _d == self.today:
            self._ev_cache.append(ev)
        # ключ обновляется всегда: файл уже вырос (append_event),
        # свою запись перечитывать незачем
        self._ev_cache_key = self._journal_key()

    def _flood_note(self, now_m):
        """Телеметрия-аномалия: флуд по сокету (не чаще раза в минуту)."""
        if self._flood_last is None or (now_m - self._flood_last) >= 60.0:
            self._flood_last = now_m
            telemetry.record("socket_flood_throttled")

    def log(self, etype, **payload):
        """Записать событие дня: журнал + daylog + кэш + телеметрия.

        Перед записью детектирует перезагрузку (смена boot_id) и
        перевод часов (drift пары wall/mono) — служебные события
        boot_detected/clock_jump создаются только здесь. Обновляет
        базу сравнения last_*, дублирует кнопку в ActivityWatch.
        """
        w, m = t_wall(), t_mono()
        bid = boot_id()
        # v1.2.2 (баг №2): ПЕРЕЗАГРУЗКА. После неё монотонный счётчик
        # начинается заново; сравнение «сегодняшний mono − вчерашний
        # mono из журнала» давало гигантский ложный drift → clock_jump
        # → FAIL дня. Смена boot_id = была перезагрузка: логируем
        # boot_detected и сбрасываем базу сравнения ВМЕСТО обвинения
        # в переводе часов.
        rebooted = (self.last_boot_id is not None and bid is not None
                    and bid != self.last_boot_id)
        if rebooted:
            boot_ev = {"type": "boot_detected", "wall": w.isoformat(),
                       "mono": round(m, 3), "boot_id": bid}
            append_event(PULSE_LOG, boot_ev)
            apply_event(self.day, boot_ev)   # daylog: unknown type = no-op
            self._cache_note(boot_ev)
            telemetry.record("boot_detected")  # v1.8.0-r6: перезагрузка ≠ перевод часов
            self.last_wall = None
            self.last_mono = None
        # v1.2.1 (баг №3): сравниваем пару (wall, mono) с прошлым событием;
        # рассинхрон больше порога — перевод часов, событие clock_jump
        # создаётся ЗДЕСЬ (раньше его не создавал никто, судья не видел).
        # v1.2.2: mono теперь BOOTTIME, поэтому обычный СОН машины
        # (mono не тикал) больше НЕ даёт ложного срабатывания.
        elif self.last_wall is not None and self.last_mono is not None:
            try:
                drift = (w - datetime.fromisoformat(self.last_wall)
                         .astimezone(timezone.utc)).total_seconds() \
                    - (m - float(self.last_mono))
            except (ValueError, TypeError):
                drift = 0.0
            if abs(drift) >= CLOCK_JUMP_THRESHOLD_S:
                jump = {"type": "clock_jump", "wall": w.isoformat(),
                        "mono": round(m, 3), "delta_s": round(drift, 1)}
                append_event(PULSE_LOG, jump)
                apply_event(self.day, jump)
                self._cache_note(jump)
                # v1.8.0-r6: телеметрия — перевод часов = провал дня;
                # каждое событие обязано попасть в журнал телеметрии
                telemetry.record("clock_jump", delta_s=round(drift, 1))
        ev = {"type": etype, "wall": w.isoformat(),
              "mono": round(m, 3)}
        if bid:
            ev["boot_id"] = bid
        ev.update(payload)
        append_event(PULSE_LOG, ev)
        self._cache_note(ev)
        if etype == "unuseful":
            self._last_unuseful_wall = w
        self.last_wall = ev["wall"]
        self.last_mono = ev["mono"]
        self.last_boot_id = bid or self.last_boot_id
        apply_event(self.day, ev)
        # v1.8.0-r6: телеметрия боевой работы — заметные события дня
        # (капчи, старт/закрытие, списание неполезного, звук). Тики и
        # сердцебиения НЕ пишутся — журнал не разбухает. Параметр kind
        # у события (тип дня/капчи) переименован в sub_kind: имя kind
        # занято самим типом записи телеметрии.
        if etype in ("captcha_shown", "captcha_fail", "captcha_ok",
                     "day_start", "day_close", "unuseful",
                     "sound_mute_failed", "afk_loss_end",
                     # v1.14.5: восстановление mute после серии сбоев
                     "sound_mute_restored",
                     "sound_played", "sound_loop_start",
                     "sound_loop_stop", "notation",
                     "away_work_on", "away_work_off",
                     # v1.12.0: приложения — заметные события дня
                     "app_gate_shown", "app_approved", "app_denied",
                     "app_focus"):
            pl = {k: v for k, v in payload.items() if k != "kind"}
            if "kind" in payload:
                pl["sub_kind"] = payload["kind"]
            telemetry.record(etype, **pl)
        self.mirror_to_aw(etype)
        return ev

    def mirror_to_aw(self, etype):
        """Дублировать кнопку в ActivityWatch (если сервер жив).

        v1.7.0 (ревью 3): HTTP — В ФОНЕ. Раньше два запроска с таймаутом
        2 с выполнялись ВНУТРИ self.lock (тик/команды держат RLock):
        зависший ActivityWatch замораживал сокет Пульса и тики демона
        на 4–6 с. Теперь — одна фоновая нить-воркер и очередь с
        отбрасыванием старины (дубль — бест-эффорт, не критичен).
        """
        # воркер один на процесс — ленивый старт при первой кнопке
        if self._aw_thread is None:
            def worker():
                while True:
                    item = self._aw_queue.get()
                    if item is None:
                        return
                    try:
                        self._aw_send(item)
                    except Exception:
                        pass          # дубль не критичен
            self._aw_thread = threading.Thread(target=worker,
                                               daemon=True)
            self._aw_thread.start()
        try:
            self._aw_queue.put_nowait(etype)
        except queue.Full:
            pass                      # воркер отстаёт — старьё не нужно

    def _aw_send(self, etype):
        """Синхронный POST heartbeat в ActivityWatch (localhost:5600).

        Вызывается только нитью-воркером mirror_to_aw: создание
        bucket + heartbeat, таймаут 2 с; ошибки подавлены — дубль
        бест-эффорт, живость Пульса от него не зависит.
        """
        import urllib.request
        host = socket.gethostname()
        bucket = f"hranitel-pulse_{host}"
        base = "http://localhost:5600/api/0"
        def req(url, data=None):
            r = urllib.request.Request(url, method="POST" if data else "GET",
                data=json.dumps(data).encode() if data else None,
                headers={"Content-Type": "application/json"})
            urllib.request.urlopen(r, timeout=2).read()
        try:
            req(f"{base}/buckets/{bucket}",
                {"hostname": host, "client": "hranitel-pulse",
                 "type": "hranitel.pulse"})
        except Exception:
            pass
        req(f"{base}/buckets/{bucket}/heartbeat?pulsetime=86400",
            {"timestamp": t_wall().isoformat(), "duration": 0,
             "data": {"action": etype}})

    def _today_date(self):
        """self.today («ГГГГ-ММ-ДД») как date — для календаря цикла."""
        return datetime.strptime(self.today, "%Y-%m-%d").date()

    def day_type(self):
        """Тип сегодня: cal.WORK / rest / vacation / before_year."""
        return cal.day_type(self.state, self._today_date())

    def captcha_params(self):
        """Параметры проверок присутствия на сегодня (v1.6.0, П1).

        Возвращает словарь: порог тишины, окно ответа, окно и средний
        интервал внезапных проверок. Штрафной день жёстче.
        """
        return punish.check_params_for(self.state, self.today)

    def penalty_today(self):
        """Сегодня штрафной день (penalty_active_date == today)? -> bool."""
        return punish.penalty_active_for(self.state, self.today)

    def budget_seconds(self):
        """Действующий бюджет потерь.

        Штрафной день: принудительно 0 минут (через день — исходное).
        Иначе бюджет по состоянию/конфигу (максимум 60) с учётом
        24-часовой задержки смены.
        v1.7.0 (баг №7 ревью 3): фиксация отложенного бюджета — под
        транзакцией (как и все записи состояния демона).
        """
        if self.penalty_today():
            return 0
        pend = self.state.get("loss_budget_pending")
        if pend:
            eff = _parse_wall(pend.get("effective_at"))
            if eff and eff <= t_wall():
                from common import state_txn
                with state_txn() as st:
                    p = st.get("loss_budget_pending")
                    if p and _parse_wall(p.get("effective_at")) <= t_wall():
                        st["loss_budget_minutes"] = p["value"]
                        st.pop("loss_budget_pending", None)
                self.state = load_json(STATE_PATH)
        try:
            v = int(self.state.get("loss_budget_minutes",
                                   self.conf.get("loss_budget_minutes", 30)))
        except (TypeError, ValueError):
            v = 30
        return max(0, min(LOSS_BUDGET_MAX_MIN, v)) * 60

    # -- тик (каждые несколько секунд) ----------------------------------

    def tick(self):
        """Регулярный пульс: календарь, автозакрытие, капчи, звук,
        предугадание штрафа и отложенный финал (v1.5.0)."""
        w = t_wall()
        self.reload_conf()
        self.reload_state()
        # новый календарный день -> автозакрытие предыдущего
        today = day_str()
        if today != self.day["date"]:
            if self.day["state"] in ("work", "break"):
                # ВАЖНО: событие закрытия датой ЗАКРЫВАЕМОГО дня
                # (23:59:59 вчера) — иначе оно попадает в журнал нового
                # дня по префиксу даты и ломает его восстановление.
                # v1.2.1 (баг №4): штамп — МЕСТНАЯ полночь этого дня,
                # а не 23:59:59 UTC (в Москве это было 02:59:59:
                # три часа фантомной работы за каждый открытый день)
                # v1.2.2 (баг №17): полночь этого дня — в поясе конфига
                # tz= (не системном): naive → aware через tzinfo().
                day_end = _day_end_local(self.day["date"])
                ev = {
                    "type": "day_close", "by": "auto_midnight",
                    "wall": day_end.isoformat(),
                    "mono": round(t_mono(), 3)}
                # v1.8.0-ревью: висящая проверка не молча пропадает
                # на полуночи — закрываем подтверждением, как в ручном
                # закрытии дня (тишина всё равно спишется своим окном).
                if self.day["captcha"]["shown_wall"]:
                    _ce = {
                        "type": "captcha_ok",
                        "wall": day_end.isoformat(),
                        "mono": round(t_mono(), 3)}
                    append_event(PULSE_LOG, _ce)
                    apply_event(self.day, _ce)
                    self._cache_note(_ce)
                # v1.13.0 (P3 аудита Р3): хвост смены до 23:59:59 виден и
                # звуку итогов — закрывающие события применяются к дню
                # (раньше _smena_sound считал вердикт по счётчикам без
                # последнего отрезка — у самой границы нормы/бюджета
                # звук мог сказать «провал» при вечернем зачёте)
                self._flush_app_bad(day_end, stamp=day_end)
                append_event(PULSE_LOG, ev)
                apply_event(self.day, ev)
                self._cache_note(ev)
                # РЕШЕНИЕ ВЛАДЕЛЬЦА (открытый вопрос №2 ревью Р2):
                # автоматическое закрытие смены в полночь озвучивается
                # тем же сигналом итогов, что и ручное закрытие —
                # обратная связь одинакова в обоих случаях. Если смена
                # ещё жива в полночь — ученик скорее всего за столом;
                # спящему звук не слышен, а журналу событие не мешает.
                self._smena_sound()
                self.run_evening(self.day["date"])
            self.today = today
            self.day = new_day(today)
            # v1.13.0 (P2 аудита Р3): ролловер сбрасывает контур
            # приложений. Иначе _app_focus со вчерашними cls/ok не даёт
            # записать app_focus-событие нового дня (пара не меняется)
            # — app_ok_s нового дня не копится до первой смены окна;
            # висящая плашка умерла вместе с вчерашним днём: автовето
            # после полуночи больше не попадает в журнал нового дня
            # (P3), следующий отчёт агента (≤10 с) всё восстановит.
            self._app_focus = {"cls": "", "ok": None, "wall": None,
                               "exe": ""}
            self._app_bad_since = None
            self._app_gate = None
            # кэш событий начинается с чистого листа: ключ сброшен,
            # первый _events_today честно перечитает новый день
            self._ev_cache = []
            self._ev_cache_key = None
            # v1.11.0-ревью (P1): новый день — новый шанс нотации:
            # «первый сигнал ЗА СМЕНУ» — у каждой смены свой. Прежде
            # флаг _notation_spoken жил до рестарта службы: после
            # первой же нотации все следующие дни молчали. Память
            # предсказателя сбрасываем тоже — уровень нового дня
            # (совпал со вчерашним) не должен подавлять новое событие.
            # Незавершённую нить не трогаем: она сама снимет busy,
            # а её результат не попадёт в новый день (гвард в run()).
            self._notation_spoken = False
            self.predict_note = {"level": None, "id": 0,
                                 "last_notice": None, "last_remind": None}
        # конец отпуска: разморозить состояния (звук продолжает тикать)
        # v1.2.1 (баг №4): сравнение по МЕСТНОЙ дате, не UTC-дате;
        # v1.2.2: пояс — из конфига tz (баг №17), не системный
        tz = tzinfo()
        local_today = w.astimezone(tz).date() if tz \
            else w.astimezone().date()
        vuntil = self.state.get("vacation_until")
        if vuntil and local_today > datetime.strptime(vuntil, "%Y-%m-%d").date() \
                and self.state.get("vacation_from"):
            punish.resume_after_vacation(self.state, w)
            self.reload_state()
        # штрафной день привязывается к первому рабочему дню
        if cal.day_type(self.state, local_today) == cal.WORK:
            punish.bind_penalty_day(self.state, self.today)
            # v1.7.0 (ревью 3, п.15): СТРОГОЕ чтение с удержанием —
            # раньше нестрогий load_json при битом файле подсовывал {}
            # и календарь «уезжал» на пустое состояние до конца суток
            try:
                self.state = load_json(STATE_PATH, strict=True)
            except ValueError:
                append_event(PULSE_LOG, {
                    "type": "state_corrupt_hold", "wall": t_wall().isoformat(),
                    "note": "тик держит последнее валидное состояние"})
                self._cache_note({"type": "state_corrupt_hold",
                                  "wall": t_wall().isoformat()})
        # v1.5.0 (П3): отложенный на окно апелляции финал —
        # исполняется демоном, когда окно закрылось без амнистии
        try:
            punish.wipe_hold_check(self.state, w)
            self.reload_state()
        except Exception as e:
            logs.err("pulse", "wipe_hold_check_error", error=str(e)[:120])
        # звук: держим выключенным, пока идёт наказание; вернём сами
        self.tick_sound(w)
        # v1.5.0: предугадание штрафа (К-1) — предупреждения в журнал
        # и агенту; сам предсказатель НЕ наказывает
        self.tick_predict(w)
        # тихий отладочный пульс раз в минуту (первая неделя — тестовая)
        key = (self.today, int(w.timestamp() // 60))
        if self._dbg_every["t"] != key:
            self._dbg_every["t"] = key
            logs.dbg("pulse", "tick",
                     day=self.today, state=self.day["state"],
                     work_s=round(self.day["work_s"]),
                     break_s=round(self.day["break_s"]),
                     loss_s=round(self.day["loss_s"]),
                     predict=self.predict_note["level"])
        # v1.6.0 (П1): проверки присутствия. Дедлайн истёк — провал;
        # если агент ПРЯМО СЕЙЧАС мёртв (окно некому показать и некому
        # нажать) — дедлайн откладывается, а не казнит: нельзя провалить
        # проверку, которую никто не мог увидеть. Потолок — 3 переноса.
        cap = self.day["captcha"]
        if cap["shown_wall"] and cap["deadline_wall"] and w >= cap["deadline_wall"]:
            if int(cap.get("agent_holds", 0)) < 3 \
                    and not self._agent_alive(w):
                cap["agent_holds"] = int(cap.get("agent_holds", 0)) + 1
                cap["deadline_wall"] = w + timedelta(seconds=60)
                logs.warn("pulse", "check_hold_agent_dead",
                          holds=cap["agent_holds"])
            else:
                self.log("captcha_fail")
        # внезапные проверки (анти-джигглер): редкие, случайные,
        # ТОЛЬКО при активности и живом агенте; тишину ловит своя проверка
        # v1.11.0: «работа не у компьютера» — внезапных нет; момент
        # следующей уходит в будущее, чтобы после выключения тумблера
        # капча не била мгновенно
        # v1.12.0: то же при живом фокусе на одобренном приложении
        if self.day.get("away_work") or self._approved_focus_active():
            if cap.get("next_wall") and w >= cap["next_wall"]:
                cap["next_wall"] = next_sudden(w, w)
                logs.dbg("pulse", "sudden_held_away_work")
        elif (self.day["state"] == "work" and cap.get("next_wall")
                and w >= cap["next_wall"] and not cap["shown_wall"]
                and not self.day["afk_loss_start_wall"]):
            ru = rules_mod.rules()
            if int(cap.get("shown_count", 0)) >= int(ru["check_max_per_day"]):
                cap["next_wall"] = next_sudden(w, w)   # лимит дня — позже
                logs.dbg("pulse", "check_day_limit",
                         shown=cap.get("shown_count"))
            elif self._agent_alive(w) and self._user_active():
                p = self.captcha_params()
                self.log("captcha_shown", kind="sudden",
                         window_s=p["sudden_window_s"], agent_seen=True)
                logs.info("pulse", "sudden_check_shown",
                          window_s=p["sudden_window_s"],
                          count=cap.get("shown_count"))
            else:
                # тишина или агент молчит — внезапность не имеет смысла
                cap["next_wall"] = next_sudden(w, w)
        # v1.9.0: луп «неполезного сайта» И/ИЛИ неодобренного
        # приложения (v1.12.0) гасим по стухшим источникам: сайты —
        # 100 с = 3 бита по 30 с + запас; приложения — app_focus_gap_s.
        # Синхронизация — в одном месте (_sync_site_loop), чтобы два
        # владельца лупа не гасили друг друга.
        if self.sound.loops_active().get("site_loop"):
            self._sync_site_loop(w)
        # v1.9.0: луп капчи штрафного дня — синхронно с состоянием
        self._sync_captcha_sound()
        # v1.12.0: плашка «Это полезное приложение?» — автовето по
        # таймауту (неприятное давление, как у «неполезных» сайтов:
        # пока не ответишь — фон и списание; ответ «Да» с пульта/CLI
        # в любой момент снимает метку)
        if self._app_gate and self._app_gate.get("deadline") \
                and w >= self._app_gate["deadline"]:
            cls = self._app_gate["cls"]
            exe = self._app_gate.get("exe") or ""
            self._app_gate = None
            # v1.13.0: автовето — ключом «КЛАСС@exe», как и ручной ответ
            common_mod.app_marks_set(app_key(cls, exe), False)
            self.log("app_denied", cls=cls, exe=exe, by="timeout")
            logs.info("pulse", "app_gate_timeout", cls=cls)
            # v1.14.1 (Р4, R4-3): не заражать фокус другого exe того же класса
            f_cls = self._app_focus.get("cls") or ""
            f_exe = self._app_focus.get("exe") or ""
            if f_cls.lower() == cls.lower() and f_exe.lower() == exe.lower():
                self._app_focus["ok"] = False
            self._sync_site_loop(w)
        return self

    def tick_predict(self, w):
        """Предугадание штрафа (v1.5.0): оценка исхода и уведомления.

        Уровни — см. core/predict.py. События пишутся в журнал Пульса
        (type=predict) — вечер и судья их видят; агент показывает
        уведомление, когда в статусе меняется notice_id. Напоминания
        об обречённом дне повторяются раз в predict_remind_min минут.
        """
        ru = rules_mod.rules()
        if str(ru.get("predictor", "on")).lower() == "off":
            self.predict_note = {"level": None, "id": 0,
                                 "last_notice": None, "last_remind": None}
            return
        try:
            day_end = _day_end_local(self.today)
        except ValueError:
            return
        dtype = cal.day_type(self.state, self._today_date())
        ev = predict_mod.evaluate(self.day, w, day_end, ru, day_type=dtype)
        pn = self.predict_note
        level = (ev or {}).get("level")
        if level in (None, "ok"):
            if pn["level"] not in (None, "ok") and level == "ok":
                logs.info("pulse", "predict_recovered",
                          date=self.today, was=pn["level"])
            pn["level"] = level
            return
        # новое состояние или пора напомнить
        remind_s = int(ru.get("predict_remind_min", 60)) * 60
        is_new = level != pn["level"]
        is_remind = (level == "doom" and pn["last_remind"] is not None
                     and (w - pn["last_remind"]).total_seconds() >= remind_s)
        first = (level == "doom" and pn["last_remind"] is None)
        if is_new or is_remind or first:
            pn["id"] = int(pn.get("id", 0)) + 1
            pn["level"] = level
            pn["last_notice"] = w.isoformat()
            if level == "doom":
                pn["last_remind"] = w
            self.log("predict", level=level, message=ev.get("message", ""))
            logs.log("pulse", "warn" if level == "doom" else "info",
                     "predict_" + level, date=self.today,
                     message=ev.get("message", "")[:200],
                     notice_id=pn["id"])
            # v1.10.0: нотация — ПЕРВЫЙ сигнал предсказателя за смену
            # (в любом режиме, включая беззвучный штрафной день)
            self._maybe_fire_notation(level, ev.get("message", ""))
        else:
            pn["level"] = level

    # -- нотации (v1.10.0) -------------------------------------------

    def _maybe_fire_notation(self, level, message):
        """Нотация по первому сигналу предсказателя за смену.

        Правила (задание владельца 2026-12-02):
          - один раз за смену, не больше: флаг _notation_spoken
            ставится только после УСЛЫШАННОЙ нотации и переживает
            рестарт демона (событие notation/ok в журнале Пульса);
            сорвавшаяся попытка (API молчал, нет espeak) НЕ сжигает
            шанс — следующий сигнал предсказателя попробует ещё;
          - в любом режиме: беззвучный штрафной день не отменяется,
            речь идёт сквозь него в окне mute (механика v1.9.0);
          - сбор данных и запрос к ИИ занимают секунды — фоновая
            нить, тик не ждёт; снапшот дня берётся под замком,
            дальше нить журнала не трогает (коллекторы читают файлы).
        """
        # гвард «один раз за смену»: busy — нить ещё говорит; spoken —
        # уже услышана (после рестарта поднимается из notation/ok)
        if self._notation_busy or self._notation_spoken:
            return
        if not notation_mod.enabled(self.conf):
            return
        w = t_wall()
        last = _parse_wall(self.day.get("last_wall"))
        # снапшот дня на запуск: незакрытый отрезок работы ещё не в
        # work_s (log() спишет его следующим событием) — добавляем сами
        live_work = 0.0
        if last and self.day["state"] == "work":
            live_work = max(0.0, (w - last).total_seconds())
        live = {
            "date": self.today,
            "state": self.day["state"],
            "kind": self.day["kind"],
            "work_s_live": round(float(self.day.get("work_s", 0))
                                  + live_work),
            "unuseful_s": round(float(self.day.get("unuseful_s", 0) or 0)),
            "penalty": self.penalty_today(),
            "remaining_s": None,
        }
        try:
            day_end = _day_end_local(self.today)
            live["remaining_s"] = round(
                max(0.0, (day_end - w).total_seconds()))
        except ValueError:
            pass
        self._notation_busy = True

        def run():
            try:
                res = notation_mod.fire(level=level, message=message,
                                        live=live, conf=self.conf)
            except Exception as e:          # нотация не роняет день
                logs.err("pulse", "notation_crash", error=str(e)[:160])
                res = {"spoke": False, "reason": "crash", "model": "",
                       "chars": 0, "dur_s": 0.0}
            with self.lock:
                # событие — ТОЛЬКО факт (уровень, модель, длительность,
                # сколько записей ушло в базы памяти критика v1.14.0):
                # текст нотации не сохраняется нигде (п.5 задания)
                self.log("notation", level=level,
                         ok=bool(res.get("spoke")),
                         shift_date=live["date"],
                         reason=str(res.get("reason", ""))[:40],
                         model=str(res.get("model", ""))[:60],
                         chars=int(res.get("chars", 0) or 0),
                         dur_s=float(res.get("dur_s", 0) or 0),
                         mem_g=int(res.get("mem_g", 0) or 0),
                         mem_d=int(res.get("mem_d", 0) or 0))
                # v1.11.0-ревью (P1): речь перешла через полночь —
                # «уже прочитано» относится к ВЧЕРАШНЕЙ смене, новый
                # день своего шанса не теряет
                if res.get("spoke") and self.today == live["date"]:
                    self._notation_spoken = True
                self._notation_busy = False

        threading.Thread(target=run, daemon=True,
                         name="hranitel-notation").start()

    def tick_sound(self, w):
        """Беззвучное наказание: mute держим, по истечении unmute.

        v1.7.0 (баг №7 ревью 3): обе записи состояния — под
        транзакцией: ежеминутное подтверждение mute больше не может
        затереть параллельный вечерний вердикт (гонка read-modify-write).
        v1.14.5 (баг-репорт №4, «лаги»): подтверждение с ОТКАТОМ.
        Пока аудиосервер недоступен (pactl не подключается), демон
        продолжал рожать pactl-подпроцесс КАЖДУЮ минуту и по событию
        sound_mute_failed в телеметрию — 460 событий за полчаса,
        лишняя нагрузка на слабой машине. Теперь: после сбоя
        следующая попытка через 10 минут (успех — снова каждую
        минуту), в телеметрию пишем только ПЕРЕХОДЫ (первый сбой и
        восстановление), а не каждый промах.
        """
        st = self.state
        if punish.sound_active(st, w):
            # v1.11.0-ревью (P1): идёт РЕЧЬ нотации (без лимита длины —
            # минуты) — окно речи держит выход открытым; ежеминутный assert
            # глушить его не должен, notation.speak сам вернёт mute по
            # окончании. Подтверждение сдвигаем, не глушим.
            if sound_mod.speech_active():
                pass
            else:
                last = st.get("sound_asserted")
                # v1.14.5: серия сбоев — следующие попытки раз в 10 минут
                retry_gap = 600.0 if self._mute_fail_streak else 60.0
                need = (not last) or \
                    (w - datetime.fromisoformat(last)).total_seconds() >= retry_gap
                if need:
                    # v1.2.1 (баг №7): состояние помечается только при
                    # успешном pactl; исходные состояния выходов — в state
                    from common import state_txn
                    with state_txn() as stx:
                        if punish.sound_mute(stx):
                            stx["sound_asserted"] = w.isoformat()
                            ok = True
                        else:
                            ok = False
                    self.state = load_json(STATE_PATH)
                    if not ok:
                        self._mute_fail_streak += 1
                        # телеметрия — только ПЕРВЫЙ промах серии
                        if self._mute_fail_streak == 1:
                            self.log("sound_mute_failed")
                    elif self._mute_fail_streak:
                        # восстановление после серии сбоев — один раз
                        self._mute_fail_streak = 0
                        self.log("sound_mute_restored")
        # наказание истекло (или после рестарта остались метки mute) —
        # вернуть звук и подчистить метки, транзакцией
        elif st.get("sound_off_until") or st.get("sound_asserted"):
            from common import state_txn
            with state_txn() as stx:
                punish.sound_unmute(stx)
                stx.pop("sound_off_until", None)
                stx.pop("sound_asserted", None)
                stx.pop("sound_off_reason", None)
            self.state = load_json(STATE_PATH)
            self.log("sound_restored")

    def run_evening(self, for_date):
        """Сформировать отчёт и вердикт (после закрытия дня или в 23:30).

        HRANITEL_EVENING_BIN подменяет команду вечера — используется
        эмулятором года; на боевой машине переменной нет.
        """
        evening_cmd = os.environ.get(
            "HRANITEL_EVENING_BIN", "/opt/hranitel/bin/hranitel")
        try:
            try:
                os.makedirs("/var/log/hranitel", exist_ok=True)
                log_f = open("/var/log/hranitel/evening.log", "ab")
            except OSError:
                log_f = subprocess.DEVNULL
            # v1.12.0 (P3 ревью Р2): явный finally — дескриптор вечера
            # не ждёт сборщика мусора
            try:
                _proc = subprocess.Popen(
                    [evening_cmd, "evening", for_date],
                    stdout=log_f, stderr=subprocess.STDOUT)
                # v1.13.0 (P3 эксплуатационщика Р3): нить-провожатый —
                # ребёнок вечера не висит зомби до следующего Popen
                threading.Thread(target=_proc.wait, daemon=True,
                                 name="hranitel-evening-wait").start()
            finally:
                if log_f is not subprocess.DEVNULL:
                    try:
                        log_f.close()
                    except OSError:
                        pass
        except Exception as e:
            append_event(PULSE_LOG, {"type": "evening_error",
                                     "wall": t_wall().isoformat(),
                                     "error": str(e)})
            self._cache_note({"type": "evening_error",
                              "wall": t_wall().isoformat()})
            telemetry.record("evening_error", error=str(e))

    # -- команды от клиента ---------------------------------------------

    def cmd_start_day(self):
        """Начать смену; вне рабочего дня (выходной/отпуск/до старта)
        день помечается kind="voluntary" — без вечернего вердикта."""
        if self.day["state"] != "none":
            return {"ok": False, "error": "День уже начат или закрыт."}
        kind = "normal"
        t = self.day_type()
        if t != cal.WORK:
            kind = "voluntary"   # выходной/отпуск/до старта: без вердикта
        # v1.7.0: ver=2 — день живёт под наблюдением агента (баг №13:
        # работа без сердцебиений агента не зачитывается); day_type —
        # тип дня В МОМЕНТ старта (отпуск позже его не переписывает)
        self.log("day_start", kind=kind, ver=2, day_type=t)
        return {"ok": True, "kind": kind}

    def cmd_break(self):
        """Уйти в перерыв (только из work): добивает хвост неодобрен-
        ного приложения, висящая капча закрывается подтверждением."""
        if self.day["state"] != "work":
            return {"ok": False, "error": "Перерыв возможен только в работе."}
        # v1.13.0 (P3 эксплуатационщика Р3): остаток интервала фокуса
        # на неодобренном приложении добивается до ухода в перерыв —
        # раньше хвост < site_beat_s молча обнулялся
        self._flush_app_bad(t_wall())
        # нажатие кнопки — доказательство присутствия: проверка закрывается
        # (для «по тишине» — ещё и прощает открытый простой, см. daylog)
        if self.day["captcha"]["shown_wall"]:
            self.log("captcha_ok")
            self._sync_captcha_sound()
        self.log("break_start")
        return {"ok": True}

    def cmd_back(self):
        """Вернуться из перерыва в работу (только из break)."""
        if self.day["state"] != "break":
            return {"ok": False, "error": "Возврат возможен только с перерыва."}
        self.log("break_end")
        return {"ok": True}

    def cmd_close_day(self):
        """Ручное закрытие смены: добив битов приложения, снятие
        висящей плашки, капча — подтверждением, звук итогов и
        вечерний суд для сегодняшней даты (run_evening)."""
        if self.day["state"] not in ("work", "break"):
            return {"ok": False, "error": "День не начат или уже закрыт."}
        # v1.13.0: добив остатка неодобренного приложения до закрытия
        self._flush_app_bad(t_wall())
        # v1.14.1 (Р4, R4-4): ручное закрытие смены снимает висящую плашку
        # (как полночный ролловер), чтобы автовето не срабатывало в закрытом дне
        self._app_gate = None
        # v1.6.0: клик по кнопке дня — присутствие; висящая проверка
        # закрывается подтверждением (а не провалом после закрытия)
        if self.day["captcha"]["shown_wall"]:
            self.log("captcha_ok")
        self.log("day_close", by="user")
        # v1.9.0: звук завершения смены (норма выполнена/нет) — критерий
        # тот же, что у вечернего вердикта; капча закрыта — луп погасить
        self._smena_sound()
        self._sync_captcha_sound()
        self.run_evening(self.today)
        return {"ok": True}

    def _agent_alive(self, w):
        """Агент сеанса жив?

        v1.8.2 (жалоба №5): основной признак — сокет-сердцебиение
        agent_seen (раз в 60 с, X не требует). Отчёты о простое
        (последние ~90 с) — дополнительный: агент жив И видит ввод.
        Раньше живой в WSL агент без DISPLAY (xprintidle молчит)
        считался мёртвым — doctor ругался, работа помечалась
        «неподтверждённой».
        """
        try:
            grace = int(rules_mod.rules().get(
                "presence_agent_grace_s", 300))
        except Exception:
            grace = 300
        if self.last_agent_seen_wall is not None:
            try:
                seen = datetime.fromisoformat(self.last_agent_seen_wall)
                if (w - seen).total_seconds() <= max(120, grace):
                    return True
            except ValueError:
                pass
        if self.last_idle_wall is None:
            return False
        return (w - self.last_idle_wall).total_seconds() <= 90

    # -- звуковые сигналы (v1.9.0, «Часть 5») --------------------------

    def _sound_log(self, etype, **payload):
        """Лог событий сигнальщика — под замком Пульса: нити сигнальщика
        не должны гоняться с тиком за self.day."""
        with self.lock:
            self.log(etype, **payload)

    def _sync_captcha_sound(self):
        """Луп неприятного звука на время АФК-капчи в ШТРАФНОЙ день.

        РЕШЕНИЕ ВЛАДЕЛЬЦА (2026-12-02): пока капча не закрыта — звучит
        без остановки; работает НЕЗАВИСИМО от беззвучного наказания
        (окно mute на каждый всплеск — core/sound.py). Оба вида капчи
        присутствия (по тишине и внезапная) — АФК-капчи.
        """
        cap = self.day["captcha"]
        want = bool(cap["shown_wall"]) and self.penalty_today()
        self.sound.request_loop("captcha_loop", want,
                                reason="АФК-капча" if want else "")

    def _smena_sound(self):
        """Звук завершения смены: норма выполнена → приятное сочетание,
        нет → неприятное.

        Критерий — ЧИСТАЯ работа против нормы и потери против бюджета,
        ровно как в вечернем вердикте (judge.local_verdict): звук не
        обещает иного, чем скажет вечер. ИИ-судья может смягчить
        аномальный FAIL (перевод часов) — редкий случай расхождения,
        задокументирован в ОТЧЁТЕ ТЕСТОВ. Добровольный день (выходной/
        отпуск/до старта года) — вердикта нет, звука тоже нет.
        """
        if self.day.get("kind") != "normal":
            return
        import judge as judge_mod
        ru = rules_mod.rules()
        m = {"day_kind": self.day.get("kind"),
             "state": self.day.get("state"),
             "clock_jumps": self.day.get("clock_jumps"),
             "work_s": self.day.get("work_s", 0),
             "unuseful_s": self.day.get("unuseful_s", 0) or 0,
             "loss_s": self.day.get("loss_s", 0),
             "loss_budget_s": self.budget_seconds(),
             "norm_s": ru["norm_s"]}
        try:
            verdict, why = judge_mod.local_verdict(m)
        except Exception as e:
            logs.warn("pulse", "smena_sound_skip", error=str(e)[:120])
            return
        if verdict not in ("PASS", "FAIL"):
            return
        self.sound.play_event(
            "smena_pass" if verdict == "PASS" else "smena_fail",
            reason=f"close:{self.today}")

    def cmd_presence(self, unuseful=False, host=None, section=None):
        """Присутствие на «неполезном» сайте (v1.9.0, решение владельца):
        неприятный фон в ЛЮБОМ режиме, пока активная вкладка на
        помеченном сайте. Отчёт шлёт фон расширения (навигация активной
        вкладки, переключение вкладок, бит 30 с), приёмник пересылает
        сюда. До старта года сигнала нет — как у капч и апелляций
        (жалоба №3, v1.8.2: до init система молчит).
        """
        w = t_wall()
        want = bool(unuseful) and bool(self.state.get("year_start"))
        self._presence = {"wall": w.isoformat(),
                          "host": str(host or "")[:100],
                          "unuseful": want}
        # v1.9.0: луп «неполезного сайта» — с v1.12.0 через общий
        # синхронизатор (у лупа два владельца: сайт и приложение)
        self._sync_site_loop(w)
        return {"ok": True, "unuseful": want}

    def cmd_sound(self, name, reason=""):
        """Одноразовый сигнал по команде другого процесса (апелляции —
        из appeal.py через сокет: у аудио один владелец, демон)."""
        if name not in sound_mod.ONESHOTS:
            return {"ok": False, "error": f"неизвестный сигнал: {name}"}
        return {"ok": self.sound.play_event(
            name, reason=str(reason or "")[:80])}

    def cmd_sound_test(self):
        """v1.14.4 (баг-репорт №7/№11): синхронный тест звука.

        Играет test_signal.wav и возвращает ЧЕСТНЫЙ результат —
        кнопка «Тест уведомления» в UI и стенд «Звуки» показывают,
        прозвучало ли и почему нет (pactl/paplay не нашли сервер —
        пользователь видит причину, а не тишину).
        """
        import telemetry
        r = sound_mod.play_test_signal()
        telemetry.record("sound_test", ok=r.get("ok"),
                         error=(r.get("error") or "")[:120])
        if not r.get("ok"):
            logs.warn("pulse", "sound_test_failed",
                      error=(r.get("error") or "")[:160])
        return r

    def cmd_unuseful_beat(self, host=None, section=None, s=None):
        """v1.8.0: бит неполезного времени (расширение → приёмник → сюда).

        Пока вкладка с сайтом, размеченным «не полезным», видима и
        смена идёт — расширение шлёт бит раз в site_beat_s секунд.
        День копит unuseful_s; вердикт сравнивает с нормой ЧИСТУЮ
        работу max(0, work_s − unuseful_s). Бит — НЕ доказательство
        присутствия (в отличие от упразднённого П2): тишина на
        «неполезном» сайте списывает время дважды честно — и как
        простой, и как неполезный ресурс. Вне работы событие пишется
        только в журнал (аудит), daylog его не списывает.
        """
        try:
            if s is None or float(s) < 1:
                # v1.8.0-ревью: пустой/нулевой/отрицательный бит — не
                # «+5 секунд», а штатный интервал правила.
                beat = int(rules_mod.rules().get("site_beat_s", 60))
            else:
                beat = min(300, int(float(s)))
        except (TypeError, ValueError):
            beat = 60
        # v1.8.0-ревью: без хоста бит не принимаем — иначе в разбивке
        # появляется мусорный «?».
        if not host:
            return {"ok": False, "error": "unuseful_beat: пустой host"}
        # v1.8.0-ревью: рейт-лимит — бит чаще половины интервала
        # считается подделкой (флудом можно было размыть счётчик).
        # В эмуляции (HRANITEL_EMULATION=1) сутки сжаты в секунды —
        # лимит там не применяется.
        now_m = t_mono()   # v1.12.0 (P3 ревью Р2): t_mono — тесты подменяют время
        if os.environ.get("HRANITEL_EMULATION") != "1":
            min_gap = max(5.0, beat / 2.0)
            last = self._unuseful_last.get(host)
            if last is not None and (now_m - last) < min_gap:
                return {"ok": False, "error": "unuseful_beat: слишком часто"}
            self._unuseful_last[host] = now_m
        self.log("unuseful",
                 host=str(host or "")[:100],
                 section=str(section or "")[:60],
                 s=beat,
                 # v1.13.0 (P2 аудита Р3): фокус ОС на приложении (не
                 # браузере) → бит сайта идёт только в журнал: те же
                 # секунды уже списывает контур приложений (app:КЛАСС).
                 # Раньше при видимой «неполезной» вкладке рядом с окном
                 # игры unuseful рос вдвое быстрее стенного времени.
                 counted=(self.day["state"] == "work"
                          and not self._app_focus_on()))
        return {"ok": True,
                "counted": (self.day["state"] == "work"
                            and not self._app_focus_on())}

    def cmd_agent_seen(self):
        """Сердцебиение агента сеанса (v1.7.0, баг №13).

        Работа засчитывается только под наблюдением живого агента:
        если агент молчит дольше presence_agent_grace_s — работа за
        это время «не подтверждена» (unverified_s). Раньше мёртвый
        агент означал «нет ни потерь, ни проверок» — и день проходил
        по таймеру (дыра для обмана).
        v1.8.2 (жалоба №5): момент сердцебиения — ещё и в памяти:
        _agent_alive (статус, doctor) видит живость сразу; раньше
        «жив» определялся ТОЛЬКО по отчётам xprintidle, которых в
        WSL без DISPLAY нет — живой агент выглядел мёртвым.
        v1.13.0 (P2 взломщика Р3): событие в журнал — не чаще раза
        в 30 с (легальная каденция 60 с); флуд по сокету не раздувает
        pulse.jsonl. Память обновляется всегда.
        """
        self.last_agent_seen_wall = t_wall().isoformat()
        now_m = t_mono()
        min_gap = 0.0 if os.environ.get("HRANITEL_EMULATION") == "1" \
            else 30.0
        if self._agent_seen_log_last is None \
                or (now_m - self._agent_seen_log_last) >= min_gap:
            self._agent_seen_log_last = now_m
            self.log("agent_seen")
        return {"ok": True}

    def _user_active(self):
        """Пользователь активен прямо сейчас? (для внезапных проверок).

        Внезапная проверка — анти-джигглер: имеет смысл при активности.
        Тишину ловит своя проверка «по бездействию».
        """
        return self.last_idle_ms is not None \
            and self.last_idle_ms / 1000.0 < self._base_idle_threshold()

    def _base_idle_threshold(self):
        """Порог тишины на сегодня из правил (без джиттера)."""
        ru = rules_mod.rules()
        if not self.penalty_today():
            return int(ru["presence_idle_s"])
        return int(ru["presence_idle_penalty_s"])

    def _jittered_threshold(self):
        """Порог тишины текущего эпизода: база × джиттер-множитель.

        Случайность — слой защиты от подстроенного «графика тишины»
        (решение владельца по П1). Множитель переразыгрывается при
        ЗАКРЫТИИ эпизода тишины и живёт весь следующий эпизод: порог
        стабилен внутри эпизода, скачет между ними.
        """
        base = self._base_idle_threshold()
        return max(30, int(round(base * self._idle_jitter)))

    def _reroll_idle_jitter(self):
        """Новый множитель порога для СЛЕДУЮЩЕГО эпизода тишины."""
        j = float(rules_mod.rules().get("presence_idle_jitter_pct", 0) or 0)
        if j <= 0:
            self._idle_jitter = 1.0
        else:
            self._idle_jitter = 1.0 + random.uniform(-j / 100.0, j / 100.0)

    def _arm_idle_check(self):
        """П1: вооружить проверку «Ты здесь?» по факту тишины.

        Условия: работа, простой открыт, проверка не висит, лимит дня
        не исчерпан, агент жив (иначе окно некому показать).
        v1.11.0: «работа не у компьютера» — проверки не приходят вовсе.
        v1.12.0: то же при живом фокусе на одобренном приложении.
        """
        day = self.day
        cap = day["captcha"]
        ru = rules_mod.rules()
        if day.get("away_work") or self._approved_focus_active():
            return False
        if cap["shown_wall"] or not day["afk_loss_start_wall"]:
            return False
        if int(cap.get("shown_count", 0)) >= int(ru["check_max_per_day"]):
            logs.dbg("pulse", "check_day_limit", shown=cap.get("shown_count"))
            return False
        p = self.captcha_params()
        self.log("captcha_shown", kind="idle", window_s=p["window_s"],
                 afk_start=day["afk_loss_start_wall"].isoformat(),
                 agent_seen=self._agent_alive(t_wall()))
        logs.info("pulse", "presence_check_shown",
                  window_s=p["window_s"], count=cap.get("shown_count"))
        return True

    def penalty_threshold_s(self):
        """Действующий порог тишины текущего эпизода (с джиттером).

        Обычный день — presence_idle_s (заводское 900 с = 15 мин:
  чтение и размышление без ввода — работа, пока не доказано иное).
        Штрафной день — presence_idle_penalty_s (заводское 180 с).
        Гугление и переключение вкладок — работа по таймеру и в потери
        НЕ попадают; порог — только про паузы чтения БЕЗ ввода.
        """
        return self._jittered_threshold()

    def cmd_idle(self, idle_ms):
        """Отчёт пользовательского агента о простое ввода (xprintidle).

        ВАЖНО (v1.4.0): в «простой» попадает только ПОЛНОЕ отсутствие
        ввода (клавиатура+мышь) — гугление, переключение вкладок и
        чтение с активностью ввода остаются РАБОТОЙ по таймеру.
        v1.6.0 (П1): пересечение порога тишины открывает потерю И
        вооружает проверку «Ты здесь?»; возвращение ввода закрывает
        потерю и снимает висящую проверку по тишины (auto — тишина
        при этом НЕ прощается: прощает только кнопка).
        v1.11.0 («работа не у компьютера»): пока тумблер включён,
        тишина — НЕ потеря (ученик объявил, что работает рядом со
        столом): порог не применяется, потеря не открывается, капча
        не вооружается. Остальное (агент жив, last_idle_ms) — как
        обычно.
        v1.12.0: то же самое действует, пока фокус на ОДОБРЕННОМ
        приложении (плашка «Это полезное приложение?»): тишина в
        IDE — работа, проверки не приходят.
        """
        w = t_wall()
        self.last_idle_wall = w
        # порог тишины с джиттером ТЕКУЩЕГО эпизода (_reroll_idle_jitter)
        threshold_s = self._jittered_threshold()
        idle_s = idle_ms / 1000.0
        cap = self.day["captcha"]
        # v1.13.0 (P1 аудита Р3): гейт (тумблер/одобренный фокус) гасит
        # только ОТКРЫТИЕ новой потери — ветка ЗАКРЫТИЯ работает всегда:
        # активность закрывает потерю, открытую ДО включения гейта
        # (раньше часы честной работы в одобренном приложении
        # дотекали в счётчик простоя, открытого в браузере)
        gate_off = not self.day.get("away_work") \
            and not self._approved_focus_active()
        if self.day["state"] == "work":
            if cap["shown_wall"]:
                # агент жив и видит окно — дедлайн больше не откладывается
                cap["agent_seen"] = True
            if idle_s >= threshold_s and not self.day["afk_loss_start_wall"]:
                if gate_off:
                    # старт потери — на threshold раньше текущего момента
                    start = w - timedelta(seconds=threshold_s)
                    self.log("afk_loss_start", at=start.isoformat())
                    self.day["afk_loss_start_wall"] = start
                    # П1: та же секунда — событие для проверки присутствия
                    self._arm_idle_check()
            elif idle_s < threshold_s and self.day["afk_loss_start_wall"]:
                self.log("afk_loss_end")
                # активность = присутствие: проверка «по тишине» снимается
                if cap["shown_wall"] and cap.get("kind") == "idle":
                    self.log("captcha_ok", auto=True)
                # эпизод тишины закрыт — новый порог для следующего
                self._reroll_idle_jitter()
                logs.dbg("pulse", "idle_threshold_rerolled",
                         next_s=self._jittered_threshold())
        # память активности для _user_active (внезапные проверки)
        self.last_idle_ms = idle_ms
        self._sync_captcha_sound()
        return {"ok": True}

    def cmd_away_work(self, on):
        """v1.11.0: тумблер «работа не у компьютера» (пульт расширения).

        Включённый режим = «я работаю рядом со столом» (доска, бумаги,
        оборудование): проверки присутствия НЕ приходят в любом
        режиме дня (обычном и штрафном), тишина ввода — НЕ потеря.
        Всё остальное — как обычно: метки сайтов, биты неполезного
        времени, нотации, вечерний вердикт. Клик по тумблеру =
        присутствие: daylog закрывает открытый простой без списания и
        гасит висящую проверку подтверждением. Работает только в
        смене (work/break); новый день всегда начинается с Выкл.
        """
        on = bool(on)
        if self.day["state"] not in ("work", "break"):
            return {"ok": False,
                    "error": "Тумблер работает только во время смены."}
        if bool(self.day.get("away_work")) == on:
            return {"ok": True, "already": True, "away_work": on}
        self.log("away_work_on" if on else "away_work_off")
        # висящая проверка могла быть погашена daylog-ом — луп капчи
        # штрафного дня обязан остановиться синхронно
        self._sync_captcha_sound()
        return {"ok": True, "away_work": on}

    def cmd_captcha_ok(self):
        """Кнопка «Я здесь»: закрыть висящую капчу подтверждением
        (прощает и тишину капчи «по бездействию» — см. daylog)."""
        if not self.day["captcha"]["shown_wall"]:
            return {"ok": False, "error": "Капча не была показана."}
        self.log("captcha_ok")
        self._sync_captcha_sound()
        return {"ok": True}

    # -- приложения: плашка «Это полезное приложение?» (v1.12.0) ------

    def _app_gap_s(self):
        """Свежесть фокуса приложений из правил (с полом 30 с)."""
        try:
            return max(30, int(rules_mod.rules().get("app_focus_gap_s", 90)))
        except (TypeError, ValueError):
            return 90

    def _agent_seen_fresh(self):
        """Свежее сокет-сердцебиение агента? (v1.13.0, P1 взломщика Р3)

        Гейт «одобренный фокус» держится только под наблюдением живого
        агента: поддельные app_report при убитом (или подменённом)
        агенте больше не отключают проверки навсегда — гейт гаснет
        вместе со свежестью сердцебиений, симметрично unverified_s."""
        if self.last_agent_seen_wall is None:
            return False
        try:
            seen = datetime.fromisoformat(self.last_agent_seen_wall)
        except ValueError:
            return False
        return 0 <= (t_wall() - seen).total_seconds() \
            <= max(90, self._app_gap_s())

    def _app_focus_on(self):
        """Фокус ОС сейчас на НЕ-браузерном приложении (свежий отчёт)?

        Браузеры/терминалы игнорируются контуром приложений (cls=""),
        поэтому непустой свежий cls = внимание на приложении (v1.13.0,
        P2 аудита Р3: дедупликация с битами сайтов)."""
        f = self._app_focus or {}
        fw = f.get("wall")
        if not f.get("cls") or not isinstance(fw, datetime):
            return False
        return 0 <= (t_wall() - fw).total_seconds() <= self._app_gap_s()

    def _app_class_ok(self, cls, exe=""):
        """Классификация класса окна: True (полезное) | False (нет) | None.

        Порядок: белый список useful_apps (доверие владельца — по
        классу) → реестр меток. Метки бывают точные «КЛАСС@exe»
        (ставит плашка/пульт; v1.13.0, P1 взломщика Р3: чужое окно,
        назвавшееся WM_CLASS'ом одобренного класса, доверие НЕ
        наследует — плашка спросит снова) и вайлдкарды «КЛАСС» без
        exe (CLI/UI — осознанное доверие всем бинарникам класса).
        Системные классы сюда не попадают: агент и правила
        app_is_ignored фильтруют их заранее."""
        # v1.14.1 (Р4, R4-2): класс окна не должен содержать "@"
        cls = clean_app_class(cls).replace("@", "")
        exe = clean_app_class(exe).replace("@", "")
        if not cls:
            return None
        ru = rules_mod.rules()
        if rules_mod.app_is_useful(cls, ru):
            return True
        key = app_key(cls, exe).lower()
        low = cls.lower()
        marks = common_mod.app_marks_load()
        approved_l = [x.lower() for x in marks["approved"]]
        denied_l = [x.lower() for x in marks["denied"]]
        if key in approved_l:
            return True
        if key in denied_l:
            return False
        # вайлдкард-сравнение — только по записям БЕЗ "@" (иначе WM_CLASS="Code@code"
        # совпал бы с точной меткой другого exe)
        if low in [x for x in approved_l if "@" not in x]:
            return True
        if low in [x for x in denied_l if "@" not in x]:
            return False
        return None

    def _approved_focus_active(self):
        """Фокус СЕЙЧАС на одобренном приложении (свежий отчёт агента)?

        Свежесть — app_focus_gap_s (заводское 90 с при отчётах агента
        раз в 10 с: три пропущенных отчёта подряд — и обычные правила
        возвращаются; «мёртвый» агент не держит вечное освобождение).
        v1.13.0 (P1 взломщика Р3): + свежесть сердцебиений агента —
        «фокус держится только под наблюдением живого агента»."""
        f = self._app_focus
        if not f or not f.get("ok") or not f.get("cls"):
            return False
        if f.get("wall") is None:
            return False        # восстановлено replay-ем без метки времени
        if not self._agent_seen_fresh():
            return False        # агент молчит — наблюдения нет
        return (t_wall() - f["wall"]).total_seconds() <= self._app_gap_s()

    def _app_bad_emit(self, cls, since, now, min_gap, stamp=None):
        """Выписать биты unuseful за [since, now] с потолком 300 с на
        один бит (SITE_BEAT_MAX_S у daylog): длинный интервал режется
        на несколько битов — суммарно честно, секунды не теряются.
        stamp (v1.13.0) — метка времени событий: полночный добив пишется
        датой ЗАКРЫВАЕМОГО дня (23:59:59), как и его day_close."""
        try:
            beat = max(5, int(rules_mod.rules().get("site_beat_s", 60)))
        except (TypeError, ValueError):
            beat = 60
        elapsed = (now - since).total_seconds()
        guard = 0
        while elapsed >= min_gap and guard < 40:
            chunk = min(300.0, elapsed)
            if stamp is not None:
                bev = {"type": "unuseful",
                       "wall": stamp.isoformat(),
                       "mono": round(t_mono(), 3),
                       "host": f"app:{cls}"[:100], "section": "фокус",
                       "s": int(round(chunk)), "counted": True}
                append_event(PULSE_LOG, bev)
                apply_event(self.day, bev)
                self._cache_note(bev)
                self._last_unuseful_wall = stamp or t_wall()
            else:
                self.log("unuseful", host=f"app:{cls}"[:100],
                         section="фокус", s=int(round(chunk)), counted=True)
            since = since + timedelta(seconds=chunk)
            elapsed = (now - since).total_seconds()
            guard += 1
        return since

    def _app_bad_beat(self, cls, now):
        """Бит неполезного времени за фокус на НЕодобренном приложении.

        Накапливает интервал от прошлого бита; очередной бит списывается,
        когда накопилось site_beat_s и больше (host вида app:КЛАСС —
        той же механикой, что сайты: вердикт и предсказатель видят его
        в общем списке неполезного времени). Работает только в
        состоянии работы — в перерыве и вне смены списания нет, как
        у сайтов. v1.13.0 (P2 аудита/эксплуатационщика Р3): пауза в
        отчётах агента НЕ списывается — интервал клампится свежестью
        app_focus_gap_s («мёртвый час» без наблюдения не билится,
        только живой фокус).
        """
        if self.day["state"] != "work":
            self._app_bad_since = None
            return
        # первый отчёт о неодобренном — только начало интервала;
        # списание пойдёт, когда накопится site_beat_s
        if self._app_bad_since is None:
            self._app_bad_since = now
            return
        gap = self._app_gap_s()
        since = self._app_bad_since
        if (now - since).total_seconds() > gap:
            since = now - timedelta(seconds=gap)   # стухший фокус не билим
            self._app_bad_since = since
        try:
            beat = max(5, int(rules_mod.rules().get("site_beat_s", 60)))
        except (TypeError, ValueError):
            beat = 60
        self._app_bad_since = self._app_bad_emit(
            cls, since, now, min_gap=beat)

    def _flush_app_bad(self, w_end, stamp=None):
        """Добить остаток интервала фокуса на неодобренном приложении
        до границы (перерыв/закрытие смены/полночь) — v1.13.0, P3
        эксплуатационщика Р3: раньше хвост < site_beat_s молча
        обнулялся. Пауза в отчётах не списывается (кламп свежести)."""
        since = self._app_bad_since
        if since is None or self.day["state"] != "work":
            return
        f = self._app_focus or {}
        # добиваем только ЖИВОЙ неодобренный фокус (ok is False)
        if not f.get("cls") or f.get("ok") is not False:
            self._app_bad_since = None
            return
        gap = self._app_gap_s()
        if (w_end - since).total_seconds() > gap:
            since = w_end - timedelta(seconds=gap)
        # min_gap=5: хвост от 5 с списывается целиком, а не ждёт
        # полного бита site_beat_s
        self._app_bad_emit(f["cls"], since, w_end, min_gap=5, stamp=stamp)
        self._app_bad_since = None

    def _sync_site_loop(self, w):
        """Луп «неполезного фона» — теперь ДВА владельца (v1.12.0):
        неполезный сайт в активной вкладке (отчёты расширения) ИЛИ
        фокус на неодобренном приложении. Играет, пока жив ХОТЯ БЫ
        один источник; гаснет, когда оба замолчали (свежесть — как у
        v1.9.0: 100 с для сайтов, app_focus_gap_s для приложений).
        """
        want = False
        reason = ""
        # 1) сайт: свежий отчёт присутствия с неполезной вкладкой
        pw = self._presence.get("wall")
        site_want = False
        if pw and self._presence.get("unuseful"):
            try:
                site_want = (w - datetime.fromisoformat(pw)) \
                    .total_seconds() <= 100
            except ValueError:
                site_want = False
        if site_want:
            want = True
            reason = f"сайт {self._presence.get('host', '')}"[:80]
        # 2) приложение: свежий фокус на неодобренном классе
        f = self._app_focus
        app_want = False
        if f and f.get("ok") is False and f.get("cls") and f.get("wall"):
            app_want = (w - f["wall"]).total_seconds() <= self._app_gap_s()
        if app_want and not want:
            want = True
            reason = f"приложение {f.get('cls', '')}"[:80]
        self.sound.request_loop("site_loop", want, reason=reason)

    def cmd_app_report(self, active_cls=None, exe=None, dialog=False):
        """Единый отчёт агента об окнах X11 (раз в ~10 с).

        Агент шлёт класс АКТИВНОГО окна, базовое имя его исполняемого
        файла и флаг «окно — диалог» (v1.13.0). Демон решает всё сам:
        фильтр системных классов и диалогов, отслеживание фокуса
        (событие app_focus пишется только при ИЗМЕНЕНИИ), плашка для
        нового неизвестного АКТИВНОГО класса, биты списания для
        неодобренных. Ответ содержит ask — агент показывает плашку.

        Гейт работает только в смене и после старта года (как капчи и
        апелляции — жалоба №3 v1.8.2: до init система молчит).
        v1.13.0 (P2 взломщика Р3): рейт-лимит — отчёт чаще 5 с
        игнорируется (легальный агент шлёт раз в ~10 с); флуд не
        раздувает журнал и не гоняет tick на каждом сообщении.
        """
        now_m = t_mono()
        if os.environ.get("HRANITEL_EMULATION") != "1":
            if self._app_report_last is not None \
                    and (now_m - self._app_report_last) < 5.0:
                self._flood_note(now_m)
                return {"ok": True, "skipped": True, "ask": None}
            self._app_report_last = now_m
        w = t_wall()
        self._app_report_wall = w
        ru = rules_mod.rules()
        # v1.14.1 (Р4, R4-2): внешний ввод (X11) не может подменить разделитель "@"
        cls = clean_app_class(active_cls).replace("@", "")
        exe = clean_app_class(exe).replace("@", "")
        if cls and rules_mod.app_is_ignored(cls, ru, dialog=bool(dialog)):
            cls = ""            # браузер/терминал/система/диалог — нейтрально
            exe = ""
        ask_out = None
        # -- плашка: новый неизвестный АКТИВНЫЙ класс в смену ----------
        if (cls and self._app_gate is None
                and self.state.get("year_start")
                and self.day["state"] in ("work", "break")
                and self._app_class_ok(cls, exe) is None):
            try:
                timeout_s = int(ru.get("app_gate_timeout_s", 120))
            except (TypeError, ValueError):
                timeout_s = 120
            self._app_gate = {"cls": cls, "exe": exe, "shown_wall": w,
                              "deadline": w + timedelta(seconds=timeout_s)}
            self.log("app_gate_shown", cls=cls, exe=exe,
                     timeout_s=timeout_s)
            logs.info("pulse", "app_gate_shown", cls=cls,
                      timeout_s=timeout_s)
            # v1.14.1 (Р4, R4-1): передаём exe в ask_out для точной привязки
            ask_out = {"cls": cls, "exe": exe, "timeout_s": timeout_s}
        # -- фокус: событие только при изменении -----------------------
        prev = self._app_focus
        # классификация ПАРЫ (cls, exe): True/False/None — неизвестно
        ok = self._app_class_ok(cls, exe) if cls else None
        if cls != prev.get("cls") or ok != prev.get("ok") \
                or exe != prev.get("exe"):
            if prev.get("ok") is False and prev.get("cls"):
                # ушли с неодобренного — добить остаток интервала (≥5 с);
                # пауза в отчётах не билится (кламп свежести, P2 Р3)
                if self._app_bad_since is not None \
                        and self.day["state"] == "work":
                    since = self._app_bad_since
                    gap = self._app_gap_s()
                    if (w - since).total_seconds() > gap:
                        since = w - timedelta(seconds=gap)
                    self._app_bad_emit(prev["cls"], since, w, min_gap=5)
                self._app_bad_since = None
            self.log("app_focus", cls=cls, ok=ok, exe=exe)
        # фокус обновляется каждым отчётом (и на нейтральный cls=""):
        # метка wall и есть «свежесть» для гейтов _app_focus_on и др.
        self._app_focus = {"cls": cls, "ok": ok, "wall": w, "exe": exe}
        # -- биты неполезного за фокус на неодобренном -----------------
        if ok is False and cls:
            self._app_bad_beat(cls, w)
        else:
            self._app_bad_since = None
        self._sync_site_loop(w)
        return {"ok": True, "ask": ask_out}

    def cmd_app_answer(self, cls, ok, source="plate", exe=None):
        """Ответ на плашку «Это полезное приложение?» (кнопка агента,
        пульт расширения) и установка метки из CLI/UI (source="cli").

        v1.13.0 (P1 взломщика Р3): метка ставится ключом «КЛАСС@exe»,
        когда exe известен (плашка/пульт — точное доверие бинарнику);
        CLI без exe ставит вайлдкард «КЛАСС» (весь класс), явный
        «КЛАСС@exe» из CLI принимается как есть. v1.13.0 (P2 взломщика
        Р3): рейт-лимит установки меток — флуд по сокету не раздувает
        журнал; ответ на ВИСЯЩУЮ плашку своего класса лимитом не
        касается (клик обязан сработать всегда)."""
        cls = clean_app_class(cls)
        exe = clean_app_class(exe)
        if "@" in cls and not exe:
            cls, _, exe = cls.partition("@")   # явный ключ из CLI
        cls = cls.replace("@", "")
        exe = exe.replace("@", "")
        if not cls:
            return {"ok": False, "error": "app_answer: пустой класс"}
        ok = bool(ok)
        ru = rules_mod.rules()
        if rules_mod.app_is_ignored(cls, ru):
            return {"ok": False,
                    "error": "Системные/браузерные окна не размечаются."}
        # v1.14.1 (Р4, R4-1/R4-3): если exe не передан от плашки/пульта,
        # приоритетно берём exe висящей плашки (отвечаем за неё, даже если фокус ушёл),
        # и только без плашки смотрим текущий фокус
        g = self._app_gate
        g_cls_match = bool(g and (g.get("cls") or "").lower() == cls.lower())
        if not exe and source in ("plate", "popup"):
            if g_cls_match:
                exe = clean_app_class(g.get("exe")).replace("@", "")
            else:
                f = self._app_focus or {}
                if f.get("exe") and (f.get("cls") or "").lower() == cls.lower():
                    exe = clean_app_class(f.get("exe")).replace("@", "")
        # v1.14.1 (Р5, R5-1): плашка/пульт, у которых exe НЕ разрешён
        # (нет ни висящей плашки этого класса, ни совпадающего фокуса),
        # вайлдкард «КЛАСС» не пишут — это привилегия CLI-канала
        # (осознанное доверие владельца). Раньше такой ответ молча
        # ставил вайлдкард, и HTTP-клиент мог «предодобрить» класс,
        # который ещё ни разу не запускался
        if not exe and source in ("plate", "popup") and not g_cls_match:
            return {"ok": False,
                    "error": "Бинарник неизвестен, плашка не висит — "
                             "ответ из пульта принят только для висящей "
                             "плашки. Вайлдкард ставится из CLI: "
                             "hranitel app approve КЛАСС"}
        g_exe = (g.get("exe") or "") if g else ""
        # вайлдкард «КЛАСС» (доверие всем бинарникам класса) — только
        # от CLI/UI; плашка/пульт обязаны отвечать конкретным exe
        is_wildcard = (not exe) and (source not in ("plate", "popup"))
        gate_hit = bool(
            g_cls_match and (g_exe.lower() == exe.lower() or is_wildcard))
        now_m = t_mono()
        if not gate_hit \
                and os.environ.get("HRANITEL_EMULATION") != "1":
            if self._app_answer_last is not None \
                    and (now_m - self._app_answer_last) < 5.0:
                self._flood_note(now_m)
                return {"ok": True, "skipped": True, "cls": cls,
                        "useful": ok}
            self._app_answer_last = now_m
        # метка реестра: точная «КЛАСС@exe» при известном exe,
        # иначе вайлдкард «КЛАСС»
        key = app_key(cls, exe)
        common_mod.app_marks_set(key, ok)
        self.log("app_approved" if ok else "app_denied",
                 cls=cls, exe=exe, by=str(source)[:20])
        # висящая плашка снята только при совпадении И класса, И exe (или вайлдкарда)
        if gate_hit:
            self._app_gate = None
        # фокус меняется только при совпадении И класса, И exe (или вайлдкарда);
        # при этом учитывается useful_apps и очищается _app_bad_since при выходе из denied
        f_cls = self._app_focus.get("cls") or ""
        f_exe = self._app_focus.get("exe") or ""
        if f_cls.lower() == cls.lower() \
                and (f_exe.lower() == exe.lower() or is_wildcard):
            self._app_focus["ok"] = self._app_class_ok(f_cls, f_exe)
            if self._app_focus["ok"] is not False:
                self._app_bad_since = None
        self._sync_site_loop(t_wall())
        logs.info("pulse", "app_mark_set", cls=cls, useful=ok,
                  source=str(source)[:20])
        return {"ok": True, "cls": cls, "useful": ok}

    def cmd_app_reset(self, cls):
        """Снять метку приложения (вернуть вопрос плашки). Снимает и
        точные метки «КЛАСС@exe» этого класса (v1.13.0)."""
        cls = clean_app_class(cls)
        # база без «@exe»: app_marks_reset снимет и вайлдкард, и все
        # точные метки «КЛАСС@*» этого класса
        base = cls.split("@", 1)[0].replace("@", "")
        if not base:
            return {"ok": False, "error": "app_reset: пустой класс"}
        common_mod.app_marks_reset(base)
        w = t_wall()
        # v1.14.1 (Р4, R4-5): фиксируем сброс фокуса и в журнале дня (app_focus),
        # добивая/сбрасывая _app_bad_since и учитывая белый список useful_apps
        if (self._app_focus.get("cls") or "").lower() == base.lower():
            prev_ok = self._app_focus.get("ok")
            if prev_ok is False:
                self._flush_app_bad(w)
            self._app_bad_since = None
            new_ok = self._app_class_ok(
                self._app_focus["cls"], self._app_focus.get("exe") or "")
            self._app_focus["ok"] = new_ok
            if new_ok != prev_ok:
                self.log("app_focus", cls=self._app_focus["cls"],
                         ok=new_ok, exe=self._app_focus.get("exe") or "")
        self._sync_site_loop(w)
        return {"ok": True, "cls": base}

    def cmd_set_budget(self, minutes):
        """Смена бюджета потерь: действует через 24 часа, максимум 60."""
        r = punish.set_budget(minutes, self.state)
        if r.get("ok"):
            self.state = load_json(STATE_PATH)
        return r

    def cmd_trigger_check(self, kind="idle"):
        """Ручной или тестовый запуск проверки присутствия (для UI/диагностики)."""
        if self.day["state"] != "work":
            return {"ok": False, "error": "Проверку присутствия можно запустить только во время работы."}
        # v1.11.0: в режиме «работа не у компьютера» проверок нет —
        # даже ручных: тумблер обещает «капчи АФК не приходят»
        if self.day.get("away_work"):
            return {"ok": False, "error": "Режим «работа не у компьютера» активен — проверки присутствия отключены."}
        # v1.12.0: то же при живом фокусе на одобренном приложении —
        # плашка «Да» обещает те же условия, что и тумблер
        if self._approved_focus_active():
            return {"ok": False, "error": "Фокус на одобренном приложении — проверки присутствия отключены."}
        if self.day["captcha"].get("shown_wall"):
            return {"ok": False, "error": "Проверка уже активна."}
        kind = "sudden" if kind == "sudden" else "idle"
        p = self.captcha_params()
        win_s = p["sudden_window_s"] if kind == "sudden" else p["window_s"]
        self.log("agent_seen")
        self.log("captcha_shown", kind=kind, window_s=win_s, agent_seen=True)
        self._sync_captcha_sound()
        return {"ok": True, "kind": kind, "window_s": win_s}

    def status(self):
        """Полный снапшот дня для UI/CLI/расширения (команда «status»).

        Незакрытый отрезок смены добавляется к счётчикам «на лету»;
        события — из кэша _events_today; в журнал статус не пишет
        (но budget_seconds может зафиксировать отложенный бюджет
        в state.json). Клиенты опрашивают каждые ~5 с.
        """
        w = t_wall()
        day = self.day
        cap = day["captcha"]
        ru = rules_mod.rules()
        agent_alive = self._agent_alive(w)
        # текущий отрезок (незакрытый) добавляем к счётчикам для отображения
        last = _parse_wall(day["last_wall"])
        live_work, live_break = 0.0, 0.0
        if last and day["state"] == "work":
            live_work = max(0.0, (w - last).total_seconds())
        if last and day["state"] == "break":
            live_break = max(0.0, (w - last).total_seconds())
        # v1.14.6 (баг-лист №4): «живой» хвост работы засчитывается только
        # под наблюдением живого агента. Раньше статус добавлял его к work_s
        # даже при мёртвом агенте: пульт показывал растущий таймер, а
        # первое же событие (перерыв/закрытие) применяло день через daylog
        # и обнуляло work_s — «счётчик сбросился». Теперь неподтверждённый
        # хвост сразу идёт в unverified_s, а work_s честно стоит на месте.
        if day.get("agent_track") and not agent_alive \
                and not day.get("away_work"):
            live_unverified = live_work
            live_work = 0.0
        else:
            live_unverified = 0.0
        # v1.14.6 (баг-лист №5): живая оценка неполезного времени между
        # битами. Бит приходит раз в site_beat_s (заводское 15 с, но Chrome
        # может держать будильник 30 с, а старый конфиг — 60 с), поэтому
        # счётчик обновлялся «рывками» и выглядел как аномалия. Пока
        # активная вкладка помечена неполезной, добавляем время после
        # последнего бита (с потолком одного бита) — пульт тикает плавно.
        try:
            beat_s = max(5, int(ru.get("site_beat_s", 15)))
        except (TypeError, ValueError):
            beat_s = 15
        un_active = (bool((self._presence or {}).get("unuseful"))
                     and day["state"] == "work"
                     and not self._app_focus_on())
        # Отчёт присутствия должен быть свежим: расширение шлёт его при
        # каждом бите (15–30 с). Протухший отчёт — вкладка уже не активна.
        if un_active:
            pw = (self._presence or {}).get("wall")
            pw_dt = _parse_wall(pw) if pw else None
            if pw_dt is None or (w - pw_dt).total_seconds() > 120:
                un_active = False
        live_unuseful = 0.0
        if un_active:
            base = self._last_unuseful_wall
            if base is None:
                base = _parse_wall((self._presence or {}).get("wall"))
            if base is not None:
                live_unuseful = max(
                    0.0, min(120.0, (w - base).total_seconds()))
        year_day = None
        # «день N из 365»: нумерация с единицы от старта года
        if self.state.get("year_start"):
            ys = cal.year_start_of(self.state)
            year_day = (self._today_date() - ys).days + 1
        window_s = self.captcha_params()["window_s"]
        # v1.5.0: предугадание штрафа — агент и панель показывают
        # предупреждение, когда меняется notice_id
        # v1.13.0 (P2 эксплуатационщика Р3): события — из кэша, без
        # полного прохода pulse.jsonl на каждом опросе
        try:
            events_today = self._events_today()
        except OSError:
            events_today = []
        day_events_count = len(events_today)
        pn = self.predict_note
        predict_out = None
        if pn.get("level") in ("risk", "doom", "late_start"):
            pevs = [e for e in events_today if e.get("type") == "predict"]
            last_msg = (pevs[-1].get("message") if pevs else "") or ""
            predict_out = {"level": pn["level"], "notice_id": pn.get("id", 0),
                           "message": last_msg}
        return {
            "date": self.today,
            "state": day["state"],
            "kind": day["kind"],
            # v1.7.0 (ревью 3, п.2): hranitel status читает состояние
            # ТОЛЬКО через сокет (файл state.json больше не доступен
            # ученику) — отдаём и календарные поля здесь
            "year_start": self.state.get("year_start"),
            "schedule": cal.schedule_of(self.state),
            "loss_budget_minutes": self.state.get("loss_budget_minutes"),
            "loss_budget_pending": self.state.get("loss_budget_pending"),
            # v1.7.0 (п.30, doctor): жив ли агент сеанса (для самопроверки)
            "agent_alive": agent_alive,
            "cycle": cal.day_label(self.state, self._today_date()),
            "year_day": year_day, "year_total": int(ru["year_days"]),
            "work_s": round(day["work_s"] + live_work),
            "break_s": round(day["break_s"] + live_break),
            "loss_s": round(day["loss_s"]),
            "loss_reasons": {k: round(v) for k, v in day["loss_reasons"].items()},
            "loss_budget_s": self.budget_seconds(),
            "norm_s": ru["norm_s"],
            "captcha": {
                # v1.6.0 (П1): kind idle = «по тишине» (кнопка прощает
                # тишину), sudden = внезапная при активности. next_in
                # НЕ отдаём: момент внезапной проверки — секрет.
                "pending": bool(cap["shown_wall"]),
                "kind": cap.get("kind"),
                # v1.8.0-ревью: в журнале shown_wall — datetime; прямой
                # json.dumps статуса падал, пока капча висела (клиент
                # получал ошибку вместо статуса). Отдаём ISO-строку.
                "id": (cap["shown_wall"].isoformat()
                       if isinstance(cap["shown_wall"], datetime)
                       else cap["shown_wall"]),
                "shown_elapsed": (int((w - cap["shown_wall"]).total_seconds())
                                  if cap["shown_wall"] else None),
                "deadline_in": (int((cap["deadline_wall"] - w).total_seconds())
                                if cap["deadline_wall"] else None),
                "window_s": cap.get("window_s") or window_s,
                "shown_count": cap.get("shown_count", 0),
            },
            "predict": predict_out,
            "clock_jumps": day["clock_jumps"],
            # v1.11.0: тумблер «работа не у компьютера» (пульт)
            "away_work": bool(day.get("away_work")),
            # v1.12.0: приложения — фокус, висящая плашка, счётчики
            "apps": {
                "focus": ({"cls": self._app_focus.get("cls"),
                            "ok": self._app_focus.get("ok"),
                            "exe": self._app_focus.get("exe")}
                           if self._app_focus.get("cls") else None),
                "focus_held": self._approved_focus_active(),
                "report_fresh_s": (int((w - self._app_report_wall)
                                       .total_seconds())
                                   if self._app_report_wall else None),
                "pending": (({"cls": self._app_gate["cls"],
                              "exe": self._app_gate.get("exe") or "",
                              "timeout_s": int(max(
                                  0, (self._app_gate["deadline"] - w)
                                  .total_seconds()))}
                             if self._app_gate and self._app_gate.get("deadline")
                             else {"cls": self._app_gate["cls"],
                                   "exe": self._app_gate.get("exe") or "",
                                   "timeout_s": None}
                             ) if self._app_gate else None),
                "ok_s": round(day.get("app_ok_s", 0)),
                "ok_hosts": {h: round(x) for h, x in
                             (day.get("app_ok_hosts") or {}).items()},
                "approved": len(common_mod.app_marks_load()["approved"]),
                "denied": len(common_mod.app_marks_load()["denied"]),
            },
            # v1.8.0: неполезные сайты — списание из зачёта смены
            "unuseful": {
                "s": round(day.get("unuseful_s", 0) + live_unuseful),
                "hosts": {h: round(x) for h, x in
                          (day.get("unuseful_hosts") or {}).items()},
                "clean_work_s": round(max(
                    0.0, day["work_s"] + live_work
                    - day.get("unuseful_s", 0))),
                # v1.14.6: признаки живого списания — UI докручивает
                # счётчик между опросами и не даёт ему «прыгать» раз в бит
                "active": un_active,
                "beat_s": beat_s,
            },
            # v1.8.0: смена не начата в рабочий день — баннер в UI
            # и расширении (в выходные/отпуск напоминаний нет)
            "shift_not_started": (day["state"] == "none"
                                  and self.day_type() == cal.WORK),
            # v1.7.0 (баг №13): работа без наблюдения агента
            "unverified_s": round(day.get("unverified_s", 0) + live_unverified),
            "afk_active": bool(day.get("afk_loss_start_wall")),
            "strict_left": cal.strict_left(self.state),
            "penalty_day": self.penalty_today(),
            "penalty_for_date": self.state.get("penalty_for_date"),
            "sound_off": punish.sound_off_remaining_s(self.state, w),
            "sound_active": punish.sound_active(self.state, w),
            "sound_off_reason": self.state.get("sound_off_reason"),
            "xp_norm": self.state.get("xp_norm"),
            "xp_skip": self.state.get("xp_skip"),
            "xp_norm_start": ru["xp_norm_start"],
            "xp_skip_start": ru["xp_skip_start"],
            "skips_year": self.state.get("skips_year", 0),
            "fails_year": self.state.get("fails_year", 0),
            "vacation_balance": self.state.get("vacation_balance", 0),
            "vacation_days_taken": self.state.get("vacation_days_taken", 0),
            "vacation_active": bool(self.state.get("vacation_until")),
            "vacation_from": self.state.get("vacation_from"),
            "vacation_until": self.state.get("vacation_until"),
            "worked_days_total": self.state.get("worked_days_total", 0),
            "schedule_change_allowed": punish.schedule_change_allowed(
                self.state),
            "work_days_on_schedule": self.state.get("work_days_on_schedule", 0),
            "schedule_cooldown_workdays": int(ru["schedule_cooldown_workdays"]),
            "appeals_used": self.state.get("appeals_used", 0),
            "appeals_quota": int(ru["appeals_per_year"]),
            "appeals_log": self.state.get("appeals_log", []),
            "wipe_hold": self.state.get("wipe_hold"),
            "os_lockdown": bool(self.state.get("os_lockdown")),
            "lockdown_reason": self.state.get("lockdown_reason"),
            "day_events_count": day_events_count,
        }

    def handle(self, msg):
        """Диспетчер сокет-команд: msg["cmd"] -> cmd_*/status/app_list.
        Возвращает словарь-ответ (Handler сериализует его в JSON)."""
        cmd = msg.get("cmd")
        if cmd == "status":
            return self.status()
        if cmd == "start_day":
            return self.cmd_start_day()
        if cmd == "break":
            return self.cmd_break()
        if cmd == "back":
            return self.cmd_back()
        if cmd == "close_day":
            return self.cmd_close_day()
        if cmd == "idle":
            return self.cmd_idle(msg.get("idle_ms", 0))
        if cmd == "captcha_ok":
            return self.cmd_captcha_ok()
        if cmd == "trigger_check":
            return self.cmd_trigger_check(msg.get("kind") or "idle")
        if cmd == "unuseful_beat":
            return self.cmd_unuseful_beat(host=msg.get("host"),
                                          section=msg.get("section"),
                                          s=msg.get("s"))
        if cmd == "presence":
            return self.cmd_presence(unuseful=bool(msg.get("unuseful")),
                                     host=msg.get("host"),
                                     section=msg.get("section"))
        if cmd == "sound":
            return self.cmd_sound(msg.get("name"), msg.get("reason"))
        if cmd == "sound_test":
            return self.cmd_sound_test()
        if cmd == "agent_seen":
            return self.cmd_agent_seen()
        if cmd == "away_work_on":
            return self.cmd_away_work(True)
        if cmd == "away_work_off":
            return self.cmd_away_work(False)
        # v1.12.0: приложения (плашка «Это полезное приложение?»)
        if cmd == "app_report":
            return self.cmd_app_report(active_cls=msg.get("active_cls"),
                                       exe=msg.get("exe"),
                                       dialog=bool(msg.get("dialog")))
        if cmd == "app_answer":
            return self.cmd_app_answer(cls=msg.get("cls"),
                                       ok=msg.get("ok"),
                                       source=msg.get("source") or "plate",
                                       exe=msg.get("exe"))
        if cmd == "app_mark":
            # установка/снятие метки из CLI/Web UI (source="cli"/"ui")
            if msg.get("reset"):
                return self.cmd_app_reset(cls=msg.get("cls"))
            return self.cmd_app_answer(cls=msg.get("cls"),
                                       ok=msg.get("ok"),
                                       source=msg.get("source") or "cli",
                                       exe=msg.get("exe"))
        if cmd == "app_list":
            marks = common_mod.app_marks_load()
            f = self._app_focus or {}
            # v1.13.0 (P1 аудита Р3): без wall — datetime не сериализуется
            # в JSON, и «hranitel app list» падал на живом демоне
            # («Пульс не отвечает»); фокус — только читаемые поля
            return {"ok": True, **marks,
                    "focus": ({"cls": f.get("cls"), "ok": f.get("ok"),
                               "exe": f.get("exe")}
                              if f.get("cls") else None),
                    "focus_held": self._approved_focus_active(),
                    "pending": (self._app_gate or {}).get("cls")}
        if cmd == "set_budget":
            return self.cmd_set_budget(msg.get("minutes"))
        return {"ok": False, "error": f"Неизвестная команда: {cmd}"}


# ---------------------------------------------------------------- сокет

class Handler(socketserver.StreamRequestHandler):
    """Одно соединение = одна JSON-строка запроса, ответ, закрытие.

    Перед обработкой любой команды гоняет кадр tick() под общим
    замком — дедлайны капч/плашек не ждут тишины клиентов.
    pulse — атрибут КЛАССА (кладётся в main), на запрос свой
    экземпляр Handler, но один общий Pulse.
    """
    pulse = None  # type: Pulse
    # v1.8.0-ревью: таймаут — «молчащий» клиент не висит в потоке
    # вечно (каждое такое соединение съедало поток).
    timeout = 10

    def handle(self):
        try:
            data = self.rfile.readline(65536)
            msg = json.loads(data.decode("utf-8"))
            with self.pulse.lock:      # v1.2.1: тик и команды не гоняются
                self.pulse.tick()
                resp = self.pulse.handle(msg)
        except Exception as e:
            resp = {"ok": False, "error": f"ошибка: {e}"}
        try:
            # v1.13.0 (P1 аудита Р3): default=str — даже если в ответе
            # случайно окажется datetime, клиент получит ISO-строку,
            # а не оборванный ответ (страховка после бага app_list)
            self.wfile.write((json.dumps(resp, ensure_ascii=False,
                                         default=str) + "\n").encode())
        except OSError:
            pass


class Server(socketserver.ThreadingUnixStreamServer):
    """Unix-сокет Пульса: поток на каждое соединение (daemon_threads)."""
    allow_reuse_address = True
    daemon_threads = True


def main():
    """Точка входа службы: каталоги, сокет root:hranitel 0660, тикер.

    Фоновая нить ticker дёргает tick() каждые 5 с; каждая команда
    сокета тоже бежит tick() до обработки (Handler), так что кадры
    не зависят от клиентов. serve_forever() — до конца процесса.
    """
    # v1.7.0: каталог сокета — от настроенного SOCKET_PATH (env для
    # тестов), а не жёстко /run/hranitel (systemd даёт его через
    # RuntimeDirectory на боевой машине)
    os.makedirs(os.path.dirname(SOCKET_PATH) or "/run/hranitel",
                exist_ok=True)
    os.makedirs(STATE_DIR, exist_ok=True)
    try:
        os.makedirs("/var/log/hranitel", exist_ok=True)
    except OSError:
        pass    # нет прав (не-root контур теста) — logs сам глушит ошибки
    pulse = Pulse()
    Handler.pulse = pulse
    # v1.14.4 (баг-репорт №7): стартовая самопроверка звука — без
    # воспроизведения (probe_audio), результат в телеметрию: если
    # paplay/pactl не находят сервер WSLg, это видно в докторе/панели
    # с первого дня, а не «звуки почему-то молчат»
    try:
        probe = sound_mod.probe_audio()
        telemetry.record("sound_probe",
                         paplay=probe.get("paplay"),
                         pactl=probe.get("pactl"),
                         server=probe.get("server"),
                         error=(probe.get("error") or "")[:120])
        if not probe.get("paplay") or (probe.get("error") and not
                                       probe.get("server")):
            logs.warn("pulse", "sound_probe_failed",
                      error=(probe.get("error")
                             or "paplay отсутствует")[:160])
    except Exception as e:
        logs.warn("pulse", "sound_probe_failed", error=str(e)[:160])
    if os.path.exists(SOCKET_PATH):
        os.unlink(SOCKET_PATH)
    # сокет: root:hranitel, rw для группы — кнопки без sudo
    old_umask = os.umask(0o117)
    try:
        srv = Server(SOCKET_PATH, Handler)
    finally:
        os.umask(old_umask)
    try:
        os.chown(SOCKET_PATH, 0, _gr_gid("hranitel"))
        os.chmod(SOCKET_PATH, 0o660)
    except Exception as e:
        # v1.7.0 (ревью 3): сбой chown больше не глушится молча — без
        # группы hranitel на сокете кнопки Пульса не работают у ученика,
        # и раньше это выяснялось только по молчанию кнопок
        logs.warn("pulse", "socket_perm_failed",
                  error=str(e)[:120],
                  hint="группа hranitel существует? ученик в ней?")
    # фоновый тик: календарь, автозакрытие суток, дедлайны капч, звук
    def ticker():
        while True:
            time.sleep(5)
            try:
                with pulse.lock:     # v1.2.1: тик и команды не гоняются
                    pulse.tick()
            except Exception:
                pass
    threading.Thread(target=ticker, daemon=True).start()
    print("Пульс: слушаю", SOCKET_PATH, flush=True)
    srv.serve_forever()


def _gr_gid(name):
    """GID группы по имени; нет группы -> -1 (chown без изменений) + warn."""
    import grp
    try:
        return grp.getgrnam(name).gr_gid
    except KeyError:
        # v1.8.0-ревью: -1 для os.chown означает «не менять» — сбой
        # был бы ТИХИМ (сокет оставался root:root). Теперь — громко.
        logs.warn("pulse", "group_missing",
                  group=name,
                  hint="sudo groupadd hranitel && sudo gpasswd -a USER hranitel")
        return -1


if __name__ == "__main__":
    main()
