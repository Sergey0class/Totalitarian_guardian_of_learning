# -*- coding: utf-8 -*-
"""Хранитель оболочки — общие константы и утилиты.

Всё на чистом стандартном модуле Python: никаких pip-зависимостей,
чтобы самоустановщик работал на голой системе.

v1.2: расписание на выбор (W+R), отложенный старт, люфт до 60 минут,
отпуск, две полоски XP, строгий режим, отключение звука, снос ОС
при исчерпании XP. Баны полностью убраны.

v1.2.1 — правки по ревью Критика (10 подтверждённых багов):
  - все пути считаются от ДОМАШНЕГО КАТАЛОГА УЧЕНИКА (student_home),
    а не от ~ процесса — службы от root больше не читают/пишут /root;
  - события журнала отбираются по МЕСТНОЙ дате, автозакрытие штампует
    местную полночь (было: смешение локального дня и UTC-префиксов);
  - демон сравнивает wall и mono и создаёт событие clock_jump;
  - потери AFK и капчи объединяются как интервалы (без двойного счёта);
  - отпуск не глотает штрафной день (перепривязка на первый рабочий);
  - pactl вызывается от пользователя ученика, код возврата проверяется,
    исходные состояния выходов сохраняются и восстанавливаются;
  - расширение передаёт реальный флаг инкогнито;
  - время ActivityWatch считается пересечением с интервалами присутствия,
    сайты фильтруются по AFK; выборка — по местным суткам;
  - контроль полноты телеметрии: пустые источники видны в отчёте и вердикте.

v1.2.2 — правки по повторному ревью Критика:
  - now_mono() = CLOCK_BOOTTIME (сон машины больше не даёт ложный
    clock_jump: MONOTONIC не тикает во сне) + детект перезагрузки по
    boot_id из /proc (демон логирует boot_detected и НЕ обвиняет
    перезагрузку в переводе часов);
  - часовой пояс из конфига tz= (и env HRANITEL_TZ) реально применяется
    к границам суток (v1.2.1 заявлял это в докстринге, но не делал);
  - save_json(): уникальный tmp + межпроцессная блокировка + fsync +
    страховочная копия .prev (гонки демона и вечернего процесса);
  - load_json(strict=True): битое состояние не «обнуляется» молча —
    сохраняется .corrupt-<время>, пишется событие, обработка стопорится;
  - read_events отбирает события по суткам в поясе из конфига.

v1.7.0 — по третьему ревью Критика (гонки и атомарность):
  - state_txn(): транзакция на ВЕСЬ цикл «прочитал→изменил→записал»
    под одной блокировкой — раньше flock защищал только саму запись,
    и вечерний вердикт мог потеряться от параллельного тика демона
    (списанный XP откатывался, квота апелляций не уменьшалась);
  - save_json(): .prev теперь КОПИЯ (shutil.copy2), замена файла —
    ОДИН атомарный os.replace; раньше между двумя replace было окно
    без файла, и параллельный читатель получал .prev на шаг назад;
  - save_text(): атомарная запись текстовых файлов (журналы .md);
  - read_events(): быстрый префильтр по подстроке даты ДО json.loads —
    годовой журнал не парсится целиком ради одного дня.

Роль (обзор v1.14.0): единая инфраструктура всех частей Хранителя —
демона Пульса, вечернего судьи, предсказателя, агента сеанса, сервера
UI, CLI и тестов; остальные модули core берут отсюда константы и
утилиты и не строят пути к состоянию сами.

Ключевые сущности:
  - пути: STATE_DIR (/var/lib/hranitel, root) — state.json, журнал
    pulse.jsonl, app_marks.json, WIPED.json; SHARED_DIR — общий
    каталог root+ученик (ui_prefs.json, notifications.jsonl); журнал
    и страницы — в доме УЧЕНИКА (student_home); всё перекрывается env
    HRANITEL_* (тесты без root);
  - время: now_wall() — UTC (эталон меток журнала); now_mono() —
    CLOCK_BOOTTIME (тикает во сне, пары wall/mono ловят перевод
    часов, boot_id отличает перезагрузку); местные сутки — по поясу
    конфига tz= (day_str/local_day_bounds/read_events);
  - персистентность: save_json/load_json (tmp+flock+fsync+replace,
    копия .prev, strict-режим), save_text, state_txn (транзакция
    состояния), jsonl_locked/append_event (замок сайдкар-файлом);
  - реестр приложений (app_marks_*: точные «КЛАСС@exe», вайлдкарды
    «КЛАСС», потолок 500) и конфиг (load_conf, api_cascade).

Инварианты: метки в журнале — только UTC (местный день считается при
чтении); мутации state.json боевого кода — через state_txn; файлы
SHARED_DIR после каждой записи остаются группой-записываемыми (664).
"""
import fcntl
import json
import os
import pwd
import shutil
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

# Каталоги. Переопределяются переменными окружения HRANITEL_* —
# это нужно для тестов (прогон без root на чистых каталогах).
CONF_PATH = os.environ.get("HRANITEL_CONF", "/etc/hranitel/hranitel.conf")
STATE_DIR = os.environ.get("HRANITEL_STATE_DIR", "/var/lib/hranitel")
STATE_PATH = os.path.join(STATE_DIR, "state.json")
PULSE_LOG = os.path.join(STATE_DIR, "pulse.jsonl")
WIPE_PATH = os.path.join(STATE_DIR, "WIPED.json")
# v1.8.0: общий каталог root+ученик. /var/lib/hranitel принадлежит root
# (750), поэтому настройки вида (ui_prefs.json) и журнал уведомлений
# (notifications.jsonl) живут в подкаталоге shared: root:hranitel 2775.
# Их читает и пишет сервер UI (root) и агент сеанса (ученик) —
# раньше агент молча не мог ни прочитать настройки, ни дописать
# уведомление (дефект сборки v1.8.0-rc).
SHARED_DIR = os.environ.get(
    "HRANITEL_SHARED_DIR", os.path.join(STATE_DIR, "shared"))
UI_PREFS_PATH = os.environ.get(
    "HRANITEL_UI_PREFS", os.path.join(SHARED_DIR, "ui_prefs.json"))
NOTIFICATIONS_LOG = os.environ.get(
    "HRANITEL_NOTIFICATIONS_LOG",
    os.path.join(SHARED_DIR, "notifications.jsonl"))
# Порог расхождения (wall − mono) между событиями: больше — перевод
# часов, событие clock_jump (демон Пульса создаёт и сравнивает сам).
CLOCK_JUMP_THRESHOLD_S = 60

# v1.12.0: реестр меток приложений (плашка «Это полезное приложение?»).
# Живёт рядом с state.json в STATE_DIR (root:root): пишет только демон
# Пульса (через сокет — CLI/UI/расширение); UI читает файл напрямую
# для отображения (v1.13.0, P3 могильщика Р3: прежний комментарий
# обещал «только через сокет» и неточно описывал читателей).
# Формат: {"approved": ["Code@code", …], "denied": ["Steam", …]} —
# ключи «КЛАСС@exe» (точные, ставит плашка) и голые «КЛАСС» (CLI).
APP_MARKS_PATH = os.environ.get(
    "HRANITEL_APP_MARKS", os.path.join(STATE_DIR, "app_marks.json"))

def student_home():
    """Домашний каталог УЧЕНИКА — единая точка разрешения путей.

    Службы systemd запускаются от root, и os.path.expanduser("~") отдал
    бы /root (баг №2 ревью). Поэтому порядок такой:
      1. HRANITEL_HOME (тесты/эмуляция);
      2. user из конфига (пишет install.sh при установке);
      3. $HOME, если он не /root и не /;
      4. первый реальный пользователь из /home;
      5. expanduser("~") — последний резерв.

    v1.2.3: значение user= СВЕРЯЕТСЯ с /etc/passwd (pwd.getpwnam):
    абсолютный путь принимается только как pw_dir живого пользователя
    (user=/home/student — ок; user=/home, user=/mnt — отклоняются:
    снос не может уйти в чужой/опечатанный каталог).
    """
    env = os.environ.get("HRANITEL_HOME")
    if env:
        return env
    try:
        with open(CONF_PATH, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                if k.strip() == "user":
                    v = v.strip()
                    if v:
                        if v.startswith("~"):
                            cand = os.path.expanduser(v)
                            if cand not in ("/", "/root") \
                                    and os.path.isdir(cand):
                                return cand
                            # «~» от root больше не возвращаем вслепую
                        elif not os.path.isabs(v):
                            if os.path.isdir(os.path.join("/home", v)):
                                return os.path.join("/home", v)
                            # v1.2.3: живой пользователь из /etc/passwd
                            try:
                                pw = pwd.getpwnam(v)
                                if pw.pw_dir and os.path.isdir(pw.pw_dir):
                                    return pw.pw_dir
                            except (KeyError, ValueError):
                                pass
                            return "/home/" + v
                        else:
                            # v1.2.3: АБСОЛЮТНЫЙ путь — только если это
                            # pw_dir живого пользователя (user=/home/student);
                            # вслепую НЕ принимаем: user=/home больше не
                            # может вернуть /home «домом ученика».
                            try:
                                base = os.path.basename(v.rstrip("/") or "/")
                                pw = pwd.getpwnam(base)
                                if os.path.realpath(pw.pw_dir) == \
                                        os.path.realpath(v):
                                    return pw.pw_dir
                            except (KeyError, ValueError):
                                pass
                            # проваливаемся дальше по цепочке ($HOME и т.д.)
    except OSError:
        pass
    home = os.environ.get("HOME") or ""
    if home and home not in ("/", "/root") and os.path.isdir(home):
        return home
    # v1.7.0 (ревью 3): резерв «первый каталог /home» раньше брал ЛЮБОЙ
    # каталог — на многопользовательской машине это мог быть чужой дом
    # (снос/архив ушли бы не туда). Теперь каталог принимается, только
    # если он совпадает с pw_dir живого пользователя с uid >= 1000
    # (обычный человек, не системная учётка).
    try:
        cands = sorted(os.listdir("/home"))
        for c in cands:
            if c in ("hranitel", "lost+found"):
                continue
            p = os.path.join("/home", c)
            if not os.path.isdir(p):
                continue
            try:
                pw = pwd.getpwnam(c)
                if pw.pw_uid >= 1000 \
                        and os.path.realpath(pw.pw_dir) == os.path.realpath(p):
                    return p
            except (KeyError, ValueError):
                continue
    except OSError:
        pass
    return os.path.expanduser("~")


JOURNAL_DIR = os.environ.get(
    "HRANITEL_JOURNAL_DIR",
    os.path.join(student_home(), "журнал"))
SOCKET_PATH = os.environ.get("HRANITEL_SOCKET", "/run/hranitel/pulse.sock")
# v1.9.0: каталог звуковых сигналов (генератор core/make_sounds.py,
# ставит install.sh; проигрывает демон Пульса — core/sound.py)
SOUNDS_DIR = os.environ.get("HRANITEL_SOUNDS_DIR", "/opt/hranitel/sounds")
AW_URL = os.environ.get("HRANITEL_AW_URL", "http://localhost:5600")
PAGES_DB = os.environ.get(
    "HRANITEL_PAGES_DB",
    os.path.join(student_home(), ".local/share/hranitel/pages.db"))
# v1.8.1-r8: «контакт расширения» — приёмник трогает этот файл при каждом
# обращении с Origin расширения. mtime файла = момент последнего контакта:
# по нему отчёт дня и доктор честно говорят «расширение живо N мин назад»
# вместо слепого «молчит — данных нет» (жалоба 2026-12-02: расширение
# работало, страницы писались, а панель полноты показывала «молчит»).
EXT_SEEN_PATH = os.environ.get(
    "HRANITEL_EXT_SEEN",
    os.path.join(student_home(), ".local/share/hranitel/ext_seen"))


def touch_ext_seen():
    """Отметить «сейчас расширение было на связи» (обновить mtime)."""
    try:
        p = EXT_SEEN_PATH
        os.makedirs(os.path.dirname(p), exist_ok=True)
        if os.path.exists(p):
            os.utime(p, None)
        else:
            with open(p, "w", encoding="utf-8") as f:
                f.write("hranitel ext contact marker\n")
        return True
    except OSError:
        return False


def ext_seen_age_s():
    """Сколько секунд назад был контакт расширения; None — никогда."""
    try:
        return max(0, time.time() - os.path.getmtime(EXT_SEEN_PATH))
    except OSError:
        return None

# Правила дня
WORK_NORM_SECONDS = 8 * 3600       # норма: 8 часов рабочего времени
LOSS_BUDGET_MAX_MIN = 60           # v1.2: потолок люфта — 1 час (60 минут)
LOSS_BUDGET_DEFAULT_MIN = 30
LOSS_CHANGE_DELAY_H = 24           # смена бюджета вступает в силу через 24 ч
# v1.6.0 (П1): порог тишины по умолчанию переехал в «Правила года»
# (core/rules.py: presence_idle_s = 900); здесь оставлена только
# историческая справка о поведении v1.2–v1.5 (180 с)

# Расписание (v1.2): W рабочих + R выходных в цикле, выбор при инициализации
SCHEDULE_WORK_DEFAULT = 4
SCHEDULE_REST_DEFAULT = 1
SCHEDULE_MAX_WORK_DAYS = 14        # разумный потолок цикла
SCHEDULE_MAX_REST_DAYS = 14
SCHEDULE_CHANGE_COOLDOWN_WORK_DAYS = 7   # смена графика: не раньше чем после
                                         # 7 отработанных по графику рабочих дней

# Отпуск (v1.2): каждые 32 отработанных дня начисляется 2 дня отпуска
VACATION_ACCRUE_EVERY_WORK_DAYS = 32
VACATION_ACCRUE_DAYS = 2

# Наказания (v1.2): две полоски XP
XP_NORM_INITIAL = 4.0              # полоска «XP нормы» на год
XP_SKIP_INITIAL = 4.0              # полоска «XP пропусков» на год
XP_NORM_FAIL_PENALTY = 0.5         # провал нормы за день
XP_SKIP_PENALTY = 1.0              # полный пропуск рабочего дня
SOUND_OFF_SKIP_COUNT = 3           # звук гасится только на первые 3 пропуска
SOUND_OFF_DURATION_S = 24 * 3600  # звук отключается на сутки (24 часа)

# Штрафной день (v1.2): после ЛЮБОГО нарушения (провал нормы или пропуск)
# на следующий рабочий день ровно на 1 день включаются ограничения
PENALTY_BUDGET_MIN = 0             # люфт принудительно 0 минут
# v1.6.0 (П1): все параметры проверки присутствия живут в «Правилах года»
# (core/rules.py: presence_*, sudden_check_*, check_*) — константы капчи
# v1.2 из common.py удалены как мёртвые.

# Год
YEAR_DAYS = 365

# Каскад ИИ-судья (v1.4.0): несколько API пробуются по порядку —
# «живым» (последний удачный) первым; в точке — модели по порядку;
# у модели — retries попыток с паузой retry_wait_s (glm-очереди:
# стучаться много раз и ждать).
API_DEFAULT_RETRIES = 3
API_DEFAULT_RETRY_WAIT_S = 15
API_DEFAULT_TIMEOUT_S = 90

FMT = "%Y-%m-%d %H:%M:%S"


def now_wall():
    """Настенные часы, UTC (все метки пишем в UTC — единый эталон)."""
    return datetime.now(timezone.utc)


def now_mono():
    """Счётчик времени, тикающий ВСЕГДА: и при работе, и ВО СНЕ.

    v1.2.2 (баг №2 ревью): был time.monotonic() = CLOCK_MONOTONIC,
    который в Linux не тикает во время сна машины. Обычный сон
    (12:00 → 15:00) давал расхождение wall−mono в 3 часа и ложный
    clock_jump с FAILом дня. CLOCK_BOOTTIME учитывает сон.
    Перевод часов на него по-прежнему не влияет.
    """
    try:
        return time.clock_gettime(time.CLOCK_BOOTTIME)
    except (AttributeError, OSError):
        return time.monotonic()


def boot_id():
    """Идентификатор текущей загрузки ОС — для детекта перезагрузок.

    v1.2.2 (баг №2): после перезагрузки монотонный счётчик начинается
    заново, и старые значения из журнала нельзя сравнивать с новыми.
    По смене boot_id демон понимает: была перезагрузка, а не перевод
    часов, и логирует событие boot_detected вместо clock_jump.
    """
    try:
        with open("/proc/sys/kernel/random/boot_id", "r",
                  encoding="ascii") as f:
            return f.read().strip() or None
    except OSError:
        return None


def iso(dt):
    """datetime → строку: aware — «…T…+00:00» (формат меток журнала;
    aware-моменты по соглашению модуля — UTC), naive — FMT."""
    return dt.strftime("%Y-%m-%dT%H:%M:%S+00:00" if dt.tzinfo else FMT)


def parse_iso(s):
    """Строку формата iso() → aware-datetime в UTC (обратный ход)."""
    return datetime.strptime(s, "%Y-%m-%dT%H:%M:%S+00:00").replace(
        tzinfo=timezone.utc)


def _conf_tz_name():
    """Имя часового пояса: env HRANITEL_TZ → конфиг tz= (кэш по mtime)."""
    env = os.environ.get("HRANITEL_TZ")
    if env:
        return env
    try:
        m = os.stat(CONF_PATH).st_mtime
    except OSError:
        m = None
    if _TZ_CACHE["mtime"] == m and _TZ_CACHE["name"] is not None:
        return _TZ_CACHE["name"]
    _TZ_CACHE["mtime"] = m
    _TZ_CACHE["name"] = (load_conf().get("tz") or "").strip()
    return _TZ_CACHE["name"]


_TZ_CACHE = {"mtime": None, "name": None}


def tzinfo():
    """tzinfo из конфига (tz=Europe/Moscow); None = системный пояс.

    v1.2.2 (баг №17): раньше докстринг обещал пояс из конфига, но ключ
    tz никто не читал — день жил по системному поясу машины.
    """
    name = _conf_tz_name()
    if name:
        try:
            from zoneinfo import ZoneInfo
            return ZoneInfo(name)
        except Exception:
            return None
    return None


def _to_local(dt):
    """Момент UTC → момент в поясе дня Хранителя (конфиг/система)."""
    tz = tzinfo()
    return dt.astimezone(tz) if tz else dt.astimezone()


def today_utc_date():
    """Дата СЕГОДНЯ в поясе дня Хранителя (конфиг tz → системный).

    Имя историческое (v1.0); v1.2.2: пояс действительно берётся из
    конфига. HRANITEL_TEST_TODAY / HRANITEL_TEST_NOW подменяют дату/время
    — только для эмуляции и тестов.
    """
    fake = os.environ.get("HRANITEL_TEST_TODAY")
    if fake:
        return datetime.strptime(fake, "%Y-%m-%d").date()
    now = None
    fake_now = os.environ.get("HRANITEL_TEST_NOW")
    if fake_now:
        try:
            now = datetime.fromisoformat(fake_now)
        except ValueError:
            now = None
    if now is None:
        now = datetime.now(timezone.utc)
    return _to_local(now).date()


def day_str(d=None):
    """Дату → «ГГГГ-ММ-DD»; без аргумента — сегодня в поясе дня."""
    d = d or today_utc_date()
    return d.strftime("%Y-%m-%d")


def local_day_bounds(day_prefix):
    """(начало, конец) МЕСТНЫХ суток дня, ISO с офсетом.

    День Хранителя живёт по местным суткам; выборки ActivityWatch и
    автозакрытие работают в этих границах (v1.2.1, баг №4: раньше
    границы были 00:00–23:59 UTC — вечерняя работа уезжала в чужой
    день, автозакрытие дарило фантомные часы).
    """
    d = datetime.strptime(day_prefix, "%Y-%m-%d")
    # пояс ДНЯ Хранителя: tz= из конфига (env HRANITEL_TZ), None —
    # системный пояс машины; при ненулевом офсете местные сутки ≠ UTC
    tz = tzinfo()
    # наивные границы: первая и последняя секунда суток дня
    start = d.replace(hour=0, minute=0, second=0)
    end = d.replace(hour=23, minute=59, second=59)
    if tz is not None:
        # цепляем пояс КОНФИГА — isoformat() отдаст офсет (например
        # +03:00), готовый к сравнению с UTC-метками журнала/AW
        start = start.replace(tzinfo=tz)
        end = end.replace(tzinfo=tz)
    else:
        # пояса в конфиге нет: astimezone() цепляет системный офсет
        start, end = start.astimezone(), end.astimezone()
    return start.isoformat(), end.isoformat()


def human(seconds):
    """ЧЧ:ММ:СС или ММ:СС для людей."""
    if seconds is None:
        return "—"
    seconds = int(max(0, seconds))
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    if h:
        return f"{h} ч {m:02d} мин"
    if m:
        return f"{m} мин {s:02d} с"
    return f"{s} с"


def load_json(path, default=None, strict=False):
    """Прочитать JSON-файл.

    v1.2.2 (баг №12): strict=True — для критичных файлов (state.json):
    СУЩЕСТВУЮЩИЙ, но битый JSON не превращается молча в {} — иначе
    повреждение state.json выглядело бы как «сброшенные» XP/отпуска.
    Битая копия сохраняется рядом (.corrupt-<штамп>), в журнал Пульса
    пишется диагностическое событие, возбуждается ValueError (вечер/демон
    останавливаются, а не наказывают «пустым состоянием»).
    Отсутствие файла (первый запуск) — норма: возвращается default.
    """
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        # v1.2.2: восстановление после обрыва записи (см. save_json)
        try:
            with open(path + ".prev", "r", encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            return {} if default is None else default
    except ValueError:
        if strict:
            stamp = time.strftime("%Y%m%d-%H%M%S")
            try:
                os.replace(path, f"{path}.corrupt-{stamp}")
                append_event(PULSE_LOG, {
                    "type": "state_corrupt", "path": path,
                    "saved_as": f"{path}.corrupt-{stamp}",
                    "wall": datetime.now(timezone.utc).isoformat()})
            except OSError:
                pass
            raise
        return {} if default is None else default
    except OSError:
        return {} if default is None else default


def save_json(path, obj, quiet=True):
    """Атомарная запись JSON: уникальный tmp + блокировка + fsync.

    v1.2.2 (баг №11): был один общий path.tmp на ВСЕ процессы — демон
    Пульса (тик каждую минуту) и вечерний процесс судьи пишут state.json
    параллельно и перезаписывали tmp друг друга. Теперь: имя tmp
    уникально (pid+время), запись под межпроцессной блокировкой
    (.lock), fsync перед заменой, прежняя версия сохраняется как .prev.

    v1.7.0 (баг №8 ревью 3): .prev — теперь КОПИЯ текущего файла
    (shutil.copy2), а не «файл переименован в .prev». Раньше между
    os.replace(path, path.prev) и os.replace(tmp, path) было окно,
    в котором path НЕ СУЩЕСТВУЕТ: параллельный load_json ловил
    FileNotFoundError и молча возвращал .prev — версию на шаг назад.
    Теперь замена ОДНА и атомарная, «окна без файла» нет в принципе.
    """
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    # ШАГ 1: tmp уникален для каждого процесса (pid+mono) — параллельные
    # писатели (демон и вечерний судья) не перезаписывают tmp друг друга
    tmp = f"{path}.tmp.{os.getpid()}.{time.monotonic():.6f}"
    # ШАГ 2: эксклюзивный flock на весь цикл записи — писатели строятся
    # в очередь; читатель без замка видит лишь старый или новый файл
    lock_path = path + ".lock"
    with open(lock_path, "w") as lf:
        fcntl.flock(lf, fcntl.LOCK_EX)
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(obj, f, ensure_ascii=False, indent=2)
                f.flush()
                # ШАГ 3: fsync ДО замены — при обрыве питания цель не
                # останется наполовину записанной (мусорный tmp не в счёт)
                os.fsync(f.fileno())
            if os.path.exists(path):
                try:
                    shutil.copy2(path, path + ".prev")
                except OSError:
                    pass
            # ШАГ 4 (блок выше): .prev — копия ещё живого файла — path
            # ни на миг не исчезает; ШАГ 5: единственная мутация цели —
            # атомарный rename (tmp → path) внутри той же ФС
            os.replace(tmp, path)
        finally:
            fcntl.flock(lf, fcntl.LOCK_UN)
    # v1.12.0 (P3 ревью Р2): права группы — единообразно с save_text и
    # jsonl: файлы общего каталога (ui_prefs.json) обязаны оставаться
    # 664 после КАЖДОЙ перезаписи, иначе агент ученика терял запись.
    _group_writable(path)


def app_marks_load():
    """v1.12.0: реестр меток приложений (одобрено/нет).
    v1.13.0 (P3 взломщика Р3): держим ПОСЛЕДНИЕ 500 меток каждого
    списка — раньше потолок отрезал НОВЕЙШИЕ, и заполненный флудом
    реестр переспрашивал одну и ту же плашку вечно."""
    m = load_json(APP_MARKS_PATH, default={})
    if not isinstance(m, dict):
        return {"approved": [], "denied": []}
    out = {"approved": [], "denied": []}
    for key in ("approved", "denied"):
        v = m.get(key)
        if isinstance(v, list):
            out[key] = [str(x).strip()[:160] for x in v
                        if str(x).strip()][-500:]
    return out


def app_marks_set(cls, ok):
    """v1.12.0: поставить метку приложения; v1.13.0 — ключи
    «КЛАСС@exe» (точное доверие бинарнику, ставит плашка/пульт) и
    вайлдкарды «КЛАСС» (CLI/UI без exe).

    Удаление старых меток того же класса (сравнение без учёта регистра,
    P3 аудита Р3 — «Blender» в approved и «blender» в denied больше не
    живут одновременно):
      - точный ключ: удаляется только он (другие exe класса живут);
      - вайлдкард: удаляется он и ВСЕ точные «КЛАСС@*» этого класса
        (вайлдкард заменяет точные метки).
    """
    key = str(cls or "").strip()[:160]
    if not key:
        return app_marks_load()
    # класс ключа (до «@») в нижнем регистре — база сравнения
    # без учёта регистра: «Blender» и «blender» — один класс
    base = key.split("@", 1)[0].lower()
    marks = app_marks_load()

    # _keep: True — старая метка выживает, False — поглощается новой
    def _keep(x):
        """True — старая метка x выживает после установки key."""
        xl = str(x).strip().lower()
        # точное совпадение с новым ключом (регистр не важен)
        if xl == key.lower():
            return False
        # НОВЫЙ ВАЙЛДКАРД (без «@») стирает вайлдкард класса и все его
        # точные метки; новый точный ключ чужие метки не трогает
        if "@" not in key and xl.split("@", 1)[0] == base:
            return False     # вайлдкард поглощает точные метки класса
        return True

    marks["approved"] = [x for x in marks["approved"] if _keep(x)]
    marks["denied"] = [x for x in marks["denied"] if _keep(x)]
    marks["approved" if ok else "denied"].append(key)
    marks["approved"] = marks["approved"][-500:]
    marks["denied"] = marks["denied"][-500:]
    save_json(APP_MARKS_PATH, marks)
    return marks


def app_marks_reset(cls):
    """v1.13.0: снять метку класса — точную, вайлдкард и все
    «КЛАСС@*» этого класса (плашка спросит снова)."""
    base = str(cls or "").strip().lower().split("@", 1)[0]
    if not base:
        return app_marks_load()
    marks = app_marks_load()
    marks["approved"] = [x for x in marks["approved"]
                         if str(x).strip().lower().split("@", 1)[0] != base]
    marks["denied"] = [x for x in marks["denied"]
                       if str(x).strip().lower().split("@", 1)[0] != base]
    save_json(APP_MARKS_PATH, marks)
    return marks


def _group_writable(path):
    """v1.8.0: файл в общем каталоге — 664 (root:hranitel / ученик).

    Файлы, которые пишут и root, и агент ученика (notifications.jsonl),
    обязаны оставаться доступными группе после КАЖДОЙ перезаписи:
    атомарный tmp+replace сбрасывает права к 644 по umask, и агент
    после первой же перезаписи сервером UI молча терял запись.
    Ошибки игнорируем: на путях вне shared chmod не критичен.

    v1.8.0-ревью: chmod 664 применялся КО ВСЕМ текстовым файлам, включая
    ~/журнал/*.verdict.json и *.md. Ученик состоит в группе hranitel —
    и мог править вердикты. Теперь 664 только внутри shared.
    """
    try:
        shared = os.path.abspath(SHARED_DIR)
        if os.path.abspath(path).startswith(shared + os.sep):
            os.chmod(path, 0o664)
    except OSError:
        pass


def save_text(path, text):
    """Атомарная запись ТЕКСТОВОГО файла (tmp + один os.replace).

    v1.7.0 (баг №27): журнал дня .md и вердикты писались через
    open("w"), пока соседний процесс читал файл наполовину записанным.
    """
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = f"{path}.tmp.{os.getpid()}.{time.monotonic():.6f}"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)
    _group_writable(path)


@contextmanager
def state_txn(path=None):
    """Транзакция над state.json: читать→изменить→записать под ОДНИМ flock.

    v1.7.0 (баг №7 ревью 3): раньше цикл «load_json → правка → save_json»
    не был атомарен: flock защищал только саму запись. Вечерний процесс
    (apply_verdict) и демон (tick: бюджет, привязка штрафного дня,
    звук) гонялись read-modify-write — списанный XP откатывался к
    предыдущей версии, квота апелляций «не тратилась».

    Правила использования:
      - ВНУТРИ транзакции вложенные state_txn НЕ открываются (flock
        на разных дескрипторах в одном процессе взаимоблокируется);
        вложенные функции только мутируют словарь — персистентностью
        владеет ВНЕШНЯЯ транзакция.
      - при исключении в теле запись НЕ выполняется (откат).
    """
    path = path or STATE_PATH
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    # Замок ТРАНЗАКЦИИ — отдельный .txn.lock, держится весь цикл
    # «прочитал → изменил → записал». Конкуренты по state.json —
    # тик демона Пульса и вечерний судья/апелляции; без этой очереди
    # их правки перезаписывали друг друга (lost update)
    lf = open(path + ".txn.lock", "w")
    try:
        fcntl.flock(lf, fcntl.LOCK_EX)
        # чтение уже под замком: конкурент не вклинится между чтением
        # и записью — весь read-modify-write атомарен
        st = load_json(path, strict=True)
        yield st
        # запись — только если тело прошло без исключений (иначе откат)
        save_json(path, st)
    finally:
        try:
            fcntl.flock(lf, fcntl.LOCK_UN)
        finally:
            lf.close()


def _jsonl_lock_fd(path):
    """fd сайдкар-замка для jsonl-журнала.

    v1.8.0-ревью: сам jsonl перезаписывается атомарным os.replace —
    замок на нём не защищает (новый inode). Замок — отдельный файл
    <path>.lock, который никто не заменяет. Он лежит рядом с журналом
    и обязан быть доступен обоим писателям (root и агент ученика
    в общем каталоге): создаём с режимом 664 и best-effort fchmod.
    Если root создал его раньше без групповой записи — лок EX работает
    и на дескрипторе, открытом только на чтение.
    """
    lock_path = path + ".lock"
    os.makedirs(os.path.dirname(lock_path) or ".", exist_ok=True)
    try:
        fd = os.open(lock_path, os.O_RDWR | os.O_CREAT, 0o664)
    except PermissionError:
        fd = os.open(lock_path, os.O_RDONLY)
    try:
        os.fchmod(fd, 0o664)
    except OSError:
        pass
    return fd


@contextmanager
def jsonl_locked(path):
    """Эксклюзивный доступ к jsonl: читать → изменить → перезаписать.

    v1.8.0-ревью (гонка): перезапись notifications.jsonl (отметки
    «прочитано», ротация) шла без блокировки — параллельный append_event
    агента ученика в этот миг терял строку. Теперь и перезапись,
    и append_event берут один замок <path>.lock.

    НЕ вызывайте append_event(тот же path) ВНУТРИ контекста — замок
    вложится сам в себя и повиснет (flock блокирует второй fd того же
    файла даже в одном процессе).
    """
    fd = _jsonl_lock_fd(path)
    try:
        # эксклюзивно на весь контекст: перезапись журнала целиком
        # (ротация, отметки «прочитано» — root) и параллельный
        # append_event агента ученика идут одной очередью
        fcntl.flock(fd, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)


def append_event(path, event):
    """Дописать событие в jsonl-журнал (под замком jsonl_locked).

    Замок нужен из-за перезаписей журнала другими процессами
    (ротация notifications.jsonl): без него строка, дописанная
    в момент перезаписи, терялась.
    """
    os.makedirs(os.path.dirname(path), exist_ok=True)
    existed = os.path.exists(path)
    fd = _jsonl_lock_fd(path)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        try:
            with open(path, "a", encoding="utf-8") as f:
                f.write(json.dumps(event, ensure_ascii=False) + "\n")
                f.flush()
                os.fsync(f.fileno())
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)
    if not existed:
        _group_writable(path)   # v1.8.0: новый файл — группе можно писать


def read_events(path, day_prefix=None):
    """Прочитать события jsonl; можно только за МЕСТНУЮ дату.

    Метки в журнале пишутся в UTC, но день Хранителя живёт по местным
    суткам: событие относится к дню по МЕСТНОЙ дате его метки
    (v1.2.1: раньше сравнение шло по префиксу UTC-даты — в ненулевых
    часовых поясах вечерняя работа уезжала в чужой день, баг №4).
    """
    out = []
    target = None
    if day_prefix:
        try:
            target = datetime.strptime(day_prefix, "%Y-%m-%d").date()
        except ValueError:
            return []
    # v1.7.0 (баг №22): префильтр ДО json.loads. Годовой журнал — это
    # сотни тысяч строк; парсить их все ради одного дня — секунды CPU
    # на каждом status/replay. Быстрая проверка подстроки '"ГГГГ-ММ-DDT'
    # отсекает ~все чужие дни почти бесплатно (события чужих дат могут
    # проскочить по другим полям — их отсекает точная проверка ниже).
    # v1.8.0-ревью: метки в журнале — UTC, а день живёт по МЕСТНОМУ
    # поясу. Для Москвы 00:30local = 21:30UTC предыдущей даты: старый
    # префильтр по одной дате терял ранние утренние и поздние вечерние
    # события. Берём ВСЕ UTC-даты, которые накрывает местный день.
    needles = None
    if day_prefix:
        try:
            start_s, end_s = local_day_bounds(day_prefix)
            sd = datetime.fromisoformat(start_s).astimezone(
                timezone.utc).date()
            ed = datetime.fromisoformat(end_s).astimezone(
                timezone.utc).date()
            needles = {f'"{(sd + timedelta(days=i)).isoformat()}T'
                       for i in range((ed - sd).days + 1)}
        except ValueError:
            needles = {f'"{day_prefix}T'}
    try:
        with open(path, "r", encoding="utf-8") as f:
            for line in f:
                if needles is not None and not any(n in line
                                                   for n in needles):
                    continue
                line = line.strip()
                if not line:
                    continue
                try:
                    ev = json.loads(line)
                except ValueError:
                    continue
                if target is not None:
                    w = ev.get("wall")
                    if not w:
                        continue
                    try:
                        d = _to_local(datetime.fromisoformat(w)).date()
                    except ValueError:
                        continue
                    if d != target:
                        continue
                out.append(ev)
    except OSError:
        pass
    return out


def expand(p):
    """Развернуть путь с ~ относительно ДОМА УЧЕНИКА, не процесса.

    Службы от root иначе разворачивают ~/проекты в /root/проекты
    (баг №2): исполнение — student_home.
    """
    p = p or ""
    if p.startswith("~"):
        p = student_home() + p[1:]
    return os.path.expanduser(p)   # переменные $... и относительные — как есть


def load_conf():
    """Конфиг: простые строки key = value, комментарии #.

    v1.6.0: прошивка idle_loss_threshold_s/loss_budget_minutes убрана —
    умолчания правил года живут в core/rules.py (SPEC). Иначе алиас
    старого имени вытеснял заводское значение П1 на чистой установке
    (найдено test_rules_cfg: presence_idle_s был бы 180 вместо 900).
    """
    conf = {
        "api_base": "",
        "api_key": "",
        "model": "",
        "projects_dir": "~/проекты",
        "windows_archive_dir": "",
        "user": "",
    }
    try:
        with open(CONF_PATH, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                conf[k.strip()] = v.strip()
    except OSError:
        pass
    return conf


def api_key_placeholder(key):
    """Ключ API — пустышка/заглушка, а не настоящий ключ (v1.14.3, баг №3).

    Установщик создаёт конфиг из примера; поля apiN_key в примере
    заполняются заглушками «ВСТАВЬ_СВОЙ_КЛЮЧ…». Раньше такие точки
    считались «настроенными» (доктор: «Настроено точек: 2», судья
    честно стучался с мусорным ключом) — в UI это выглядело как
    работающие API. Теперь заглушка = «ключа нет».
    """
    k = (key or "").strip()
    if not k:
        return True
    up = k.upper()
    return ("ВСТАВЬ" in up or "PASTE_YOUR" in up or "DEMO_KEY" in up
            or set(k) <= {"-", "—", "_", "."})


def api_cascade(conf=None):
    """Каскад API ИИ-судья из конфига — список точек ПО ПОРЯДКУ.

    Формат (v1.4.0): пронумерованные ключи apiN_*:
        apiN_base, apiN_key, apiN_models (модели через запятую),
        apiN_retries, apiN_retry_wait_s, apiN_timeout_s
    Порядок обхода = номер N (1 пробуется первым). Ретраи и паузы
    нужны «очередям» glm: точка стучится в модель много раз и ждёт.

    Совместимость: старый одиночный api_base/api_key/model работает
    как единственная точка каскада (если пронумерованных нет).

    Возвращает список словарей:
      {n, base, key, models:[...], retries, wait, timeout}
    Точки без base или без моделей пропускаются. Точка с ключом-
    заглушкой остаётся в списке (видна в UI/CLI), но её key = "" —
    судья и пинги её честно считают «без ключа» (v1.14.3, баг №3).
    """
    import re
    conf = conf if conf is not None else load_conf()
    # первый проход: номера N точек с непустым apiN_base
    nums = set()
    for k in conf:
        m = re.match(r"^api(\d+)_base$", k)
        if m and (conf.get(k) or "").strip():
            nums.add(int(m.group(1)))
    out = []
    for n in sorted(nums):
        base = conf.get(f"api{n}_base", "").strip().rstrip("/")
        models = [x.strip() for x in
                  (conf.get(f"api{n}_models") or "").split(",")
                  if x.strip()]
        if not (base and models):
            continue
        try:
            retries = max(1, int(float(conf.get(
                f"api{n}_retries", API_DEFAULT_RETRIES))))
        except (TypeError, ValueError):
            retries = API_DEFAULT_RETRIES
        try:
            wait = max(0.0, float(conf.get(
                f"api{n}_retry_wait_s", API_DEFAULT_RETRY_WAIT_S)))
        except (TypeError, ValueError):
            wait = API_DEFAULT_RETRY_WAIT_S
        try:
            timeout = max(5, int(float(conf.get(
                f"api{n}_timeout_s", API_DEFAULT_TIMEOUT_S))))
        except (TypeError, ValueError):
            timeout = API_DEFAULT_TIMEOUT_S
        key = conf.get(f"api{n}_key", "") or ""
        if api_key_placeholder(key):
            key = ""          # v1.14.3: заглушка из примера — НЕ ключ
        out.append({"n": n, "base": base, "key": key,
                    "models": models, "retries": retries, "wait": wait,
                    "timeout": timeout})
    if out:
        return out
    # старый одиночный формат (совместимость: test_api, эмуляция года)
    base = (conf.get("api_base") or "").strip().rstrip("/")
    model = (conf.get("model") or "").strip()
    if base and model:
        _k = conf.get("api_key", "") or ""
        if api_key_placeholder(_k):
            _k = ""
        return [{"n": 1, "base": base, "key": _k,
                 "models": [model], "retries": API_DEFAULT_RETRIES,
                 "wait": API_DEFAULT_RETRY_WAIT_S,
                 "timeout": API_DEFAULT_TIMEOUT_S}]
    return []
