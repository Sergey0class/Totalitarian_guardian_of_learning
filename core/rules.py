# -*- coding: utf-8 -*-
"""Правила года (v1.5.0) — единая настройка вместо захардкоженных чисел.

Просьба владельца: «вынесем на начало года все хардкор значения…
АФК таймер в разных режимах, штраф/норма, количество апелляций в год,
проценты наказаний за доработку и все другие значения, которые мы
захардкодили, вынесем в настройку перед годом».

Где живут значения:
  1) env HRANITEL_RULE_<КЛЮЧ> (тесты и эмуляция);
  2) конфиг /etc/hranitel/hranitel.conf (правка: sudo hranitel rules set …
     или init — шаг «Правила года»);
  3) ЗАВОДСКИЕ УМОЛЧАНИЯ ниже — в точности поведение v1.2–v1.4,
     ничего не менялось, просто перестало быть спрятанным в коде.

Все значения действуют с ближайшего тика демона (конфиг перечитывается
по mtime) и на все СЛЕДУЮЩИЕ события; уже начисленные наказания задним
числом не пересчитываются.

Ключевые структуры:
  SPEC — полный реестр правил: (ключ конфига, заводское значение,
    минимум, максимум, подпись для init/rules). Новое правило = одна
    строка в SPEC: чтение ключа, границы, подпись (labels) и проверка
    при set (validate) подхватятся автоматически; у строковых правил
    границы пустые ("", ""), спец-значения проверяет validate;
  _SPEC_MAP — ключ → строка SPEC (для validate);
  _ALIASES — старые имена v1.2–v1.5, читаются как синонимы;
  rules() — словарь года: ключи SPEC + производные (norm_s, ladder,
    useful_list, useful_app_list, app_ignore_list);
  _RULES_CACHE — кэш rules() по ключу _cache_key() (mtime конфига +
    подпись env HRANITEL_RULE_*); инвалидируется при смене mtime,
    изменении env или вызове rules_cache_drop().

Инварианты: приоритет источника env → конфиг → заводское значение;
  числа вне границ SPEC молча прижимаются к ближайшей границе
  (диалоги init/rules не пускают вовсе); кэш не может вернуть
  устаревший словарь при подмене env — подпись env входит в ключ.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import load_conf

# Реестр правил года: одна строка = одно правило. Добавить новое —
# дописать строку сюда (инварианты — в docstring модуля); _SPEC_MAP,
# labels() и validate() работают по этому списку автоматически
# (ключ конфига, значение по умолчанию, мин, макс, подпись для init/rules)
SPEC = [
    # --- норма и потери -----------------------------------------------
    ("norm_hours",              8,      1,    16,   "норма чистой работы в день, часов"),
    ("loss_budget_minutes",    30,      1,    60,   "люфт потерь в день, минут"),
    # --- проверка присутствия (П1, v1.6.0) -----------------------------
    # Одна проверка вместо двух (АФК + капча по таймеру): окно «Ты
    # здесь?» возникает ПО СОБЫТИЮ тишины, не по расписанию, плюс
    # редкие внезапные проверки при активности (анти-джигглер).
    # Подтверждение кнопкой прощает тишину: чтение и размышление
    # без ввода остаются работой, а не потерей.
    ("presence_idle_s",        900,     30,   7200,   "порог тишины до проверки «Ты здесь?», обычный день, секунд"),
    ("presence_idle_penalty_s", 180,    30,   7200,   "порог тишины, штрафной день, секунд"),
    ("presence_window_s",      600,     30,   7200,   "окно ответа «Ты здесь?», обычный день, секунд"),
    ("presence_window_penalty_s", 90,   15,   7200,   "окно ответа, штрафной день, секунд"),
    ("presence_idle_jitter_pct", 15,    0,     50,   "случайный разброс порога тишины (защита от подстроенного графика), %"),
    ("sudden_check_mean_s",   7200,      0,  86400,   "средний интервал внезапных проверок при активности (0 = выкл.), секунд"),
    ("sudden_check_window_s",  120,     15,   1800,   "окно ответа внезапной проверки, секунд"),
    # --- общие правила проверок ----------------------------------------
    ("check_min_gap_s",        900,     60,   7200,   "минимальный зазор между проверками, секунд"),
    ("check_max_per_day",       10,      1,    50,   "максимум проверок за день"),
    ("check_grace_start_s",    600,      0,   3600,   "без проверок после старта дня, секунд"),
    ("check_grace_break_s",    600,      0,   3600,   "без проверок после возврата из перерыва, секунд"),
    ("check_pause_after_fail_s", 600,    0,   3600,   "пауза после проваленной проверки, секунд"),
    # --- XP и наказания ---------------------------------------------------
    ("xp_norm_start",          4.0,    0.5,    20,   "полоска XP нормы на год"),
    ("xp_skip_start",          4.0,    0.5,    20,   "полоска XP пропусков на год"),
    ("xp_fail",                0.5,   0.05,    10,   "полный штраф за провал дня, XP"),
    ("xp_skip",                1.0,   0.05,    10,   "штраф за пропуск рабочего дня, XP"),
    ("penalty_ladder",   "6:80,7:60", "",    "",    "лестница доработки: от N часов → % штрафа (через запятую)"),
    ("sound_off_hours",         24,     1,    720,   "беззвучное наказание, часов"),
    ("sound_off_skip_count",     3,     0,    50,   "звук гасится только на первые N пропусков"),
    # --- апелляции (П3) ----------------------------------------------------
    ("appeals_per_year",         2,     0,    20,   "апелляций на год (0 = отключить)"),
    ("appeal_window_h",         24,     1,    168,   "окно подачи апелляции после провала, часов"),
    # --- отпуск и график ----------------------------------------------------
    ("vacation_every",          32,     5,   200,   "зачётов до начисления отпуска"),
    ("vacation_bonus",           2,     1,    10,   "дней отпуска за начисление"),
    ("schedule_cooldown_workdays", 7,   1,    60,   "кулдаун смены графика, рабочих дней"),
    ("year_days",              365,    30,   400,   "длина учебного года, дней"),
    # --- предугадание штрафа (К-1, переработанный) ---------------------------
    ("predictor",             "on",    "",    "",    "предугадание штрафа: on | off"),
    ("predict_risk_slack_min",  45,     5,   240,   "запас до полуночи для предупреждения, минут"),
    ("predict_remind_min",      60,      5,   720,   "напоминание о предсказанном провале, минут"),
    # --- сайты: метки полезности (v1.8.0, вместо П2 «видео») --------------
    # Контекстная капча «Это полезный сайт?» спрашивает при первом
    # заходе на новый домен и новые крупные разделы знакомого домена
    # (хост + первый уровень пути). Ответ сохраняется в базе меток.
    # useful_domains — белый список: на этих сайтах капча НЕ спрашивает
    # и время НЕ списывается (наследник учебных доменов П2).
    # Лимита вопросов в день НЕТ (решение владельца, вопрос 3).
    ("useful_domains",            "",    "",    "",   "белый список полезных сайтов (домен или домен/раздел через запятую): капча не спрашивает, время не списывается"),
    # v1.14.5 (баг-репорт №1): 60 с → 15 с — списание неполезного шло
    # «рывками» по минуте (заходы короче минуты не считались вовсе:
    # в логах дня dzen.ru 85 с в 4 захода — 0 списано, youtube 71 с
    # одним куском — 75 с). Биты каждые 15 с делают счётчик плавным
    # и честным на коротких заходах.
    ("site_beat_s",               15,    15,   300,   "интервал бита неполезного времени с видимой вкладки, секунд"),
    # --- приложения: метки полезности (v1.12.0, плашка-капча) ----------
    # Добровольный контракт владельца: ВСЕ нужные приложения запускаются
    # из-под Линукса с Хранителем (WSLg/XFCE). Новое окно неизвестного
    # класса получает плашку «Это полезное приложение?». «Да» → пока
    # фокус на окнах этого класса, действует семантика «работа не у
    # компьютера» (тишина — работа, проверки не приходят). «Нет»/
    # молчание до таймаута → фокус на этом классе = неполезное время
    # (биты списания + неприятный фон, как у «неполезных» сайтов).
    ("useful_apps",               "",    "",    "",   "белый список полезных приложений (классы окон через запятую): плашка не спрашивает, фокус не списывается"),
    ("app_gate_timeout_s",        120,    30,  3600,   "сколько висит плашка «Это полезное приложение?» до автовето (неполезное), секунд"),
    ("app_focus_gap_s",            90,    30,   600,   "максимум тишины отчётов о фокусе: после этого проверки возвращаются, секунд"),
    ("app_ignore_classes",        "",    "",    "",   "классы окон, которые не спрашиваются и не списываются (браузер/терминал/система уже встроены; через запятую)"),
    # --- наблюдение агента (v1.7.0, анти-фейл-опен) ---------------------------
    # Агент сеанса шлёт сердцебиения в журнал. Если в состоянии работы
    # агент молчит дольше N секунд — работа за это время НЕ засчитывается
    # (не подтверждена наблюдением); днём это видно как «неподтверждённая
    # работа». Раньше мёртвый агент = никаких потерь и проверок — день
    # «проходил» по таймеру (дыра для обмана).
    ("presence_agent_grace_s", 300,    60,   3600,   "молчание агента свыше N с: работа без наблюдения не засчитывается, секунд"),
    # --- логи (первая неделя — тестовая) -------------------------------------
    ("log_level",         "debug",    "",    "",    "уровень логов: debug | info | warn"),
    ("log_rotate_mb",           5,  0.001,  100,   "ротация лога после N МБ"),
    ("log_keep",                 4,      1,    20,   "сколько старых логов хранить"),
]

_SPEC_MAP = {s[0]: s for s in SPEC}

# Совместимость со старыми ключами конфига (v1.2–v1.5): читаются как
# синонимы новых названий, чтобы чужой конфиг не молча потерял настройку.
# Выбыли без замены (механизма больше нет): captcha_interval_s,
# captcha_interval_penalty_s (капчи по расписанию), captcha_escalate2_pct,
# captcha_escalate3_pct (лестница уведомлений — окно возникает сразу).
_ALIASES = {
    "presence_idle_s": ("idle_loss_threshold_s",),
    "presence_idle_penalty_s": ("penalty_idle_threshold_s",),
    "presence_window_s": ("captcha_window_s",),
    "presence_window_penalty_s": ("captcha_window_penalty_s",
                                  "penalty_captcha_window_s"),
    "check_min_gap_s": ("captcha_min_gap_s",),
    "check_max_per_day": ("captcha_max_per_day",),
    "check_grace_start_s": ("captcha_grace_start_s",),
    "check_grace_break_s": ("captcha_grace_break_s",),
    "check_pause_after_fail_s": ("captcha_pause_after_fail_s",),
    # v1.8.0: П2 «видео = присутствие» упразднён — учебные домены
    # переезжают в белый список полезных сайтов (механика та же,
    # смысл шире: не только видео)
    "useful_domains": ("video_study_domains",),
}


def _coerce(val, default):
    """Приведение значения к типу образца (int/float/str)."""
    if isinstance(default, float):
        try:
            return float(val)
        except (TypeError, ValueError):
            return default
    if isinstance(default, int):
        try:
            return int(float(val))
        except (TypeError, ValueError):
            return default
    return str(val).strip()


def _ladder_parts(s):
    """Разбор «6:80,7:60» → [(6.0, 80), …]; мусорные части отбрасываются."""
    out = []
    for part in (s or "").split(","):
        part = part.strip()
        if not part or ":" not in part:
            continue
        h, p = part.split(":", 1)
        try:
            hf, pf = float(h), float(p)
        except ValueError:
            continue
        if hf > 0 and 1 <= pf <= 100:
            out.append((hf, pf))
    return out


def parse_ladder(s, default=((6.0, 80), (7.0, 60))):
    """«6:80,7:60» -> [(6.0, 80), (7.0, 60)] по возрастанию часов.

    Некорректная строка честно заменяется заводской лестницей.
    """
    out = _ladder_parts(s)
    if not out:
        return list(default)
    # сортировка по возрастанию часов: ladder_percent берёт последнюю
    # подходящую ступень (7,5 ч при «6:80,7:60» → 60 %)
    return sorted(out)


def _cache_key():
    """Ключ кэша rules(): mtime конфига + значения env-переопределений.

    v1.7.0 (баг №23): rules() открывал и парсил конфиг при КАЖДОМ вызове,
    а apply_event зовёт его на каждое событие журнала — replay дня из
    ~1000 событий читал файл 1000 раз. Кэш как в logs._cfg(): по mtime;
    в ключ добавлены env HRANITEL_RULE_* (тесты меняют их на лету —
    кэш обязан заметить подмену).
    """
    try:
        m = os.stat(os.environ.get("HRANITEL_CONF",
                                   "/etc/hranitel/hranitel.conf")).st_mtime
    except OSError:
        m = None
    env_sig = tuple(sorted(
        (k, v) for k, v in os.environ.items()
        if k.startswith("HRANITEL_RULE_")))
    return (m, env_sig)


_RULES_CACHE = {"key": None, "value": None}


def rules(conf=None):
    """Все правила года: env → конфиг → заводское умолчание.

    Возвращает словарь; ключи совпадают с ключами конфига. Числа
    сверяются с границами SPEC и при выходе за них молча берётся
    ближайшая граница (диалог init/rules врёт не молча — он не пускает).
    v1.7.0: результат кэшируется по mtime конфига + env-подписи
    (см. _cache_key); conf= (явный словарь) кэш обходит — для тестов.
    """
    # кэш: попадание только при том же mtime конфига И той же подписи
    # HRANITEL_RULE_* (тесты меняют env на лету); conf= обходит кэш
    if conf is None:
        key = _cache_key()
        if _RULES_CACHE["key"] == key and _RULES_CACHE["value"] is not None:
            return _RULES_CACHE["value"]
    conf = conf if conf is not None else load_conf()
    out = {}
    for key, default, lo, hi, _label in SPEC:
        v = default
        # источник значения: env HRANITEL_RULE_* (тесты/эмуляция) —
        # ВЫШЕ конфига; пусто — ниже пробуем синонимы _ALIASES
        env = os.environ.get("HRANITEL_RULE_" + key.upper())
        src = env if env is not None else conf.get(key)
        if (src is None or src == "") and key in _ALIASES:
            for alt in _ALIASES[key]:          # старое имя из v1.4.0
                src = conf.get(alt)
                if src not in (None, ""):
                    break
        if src is not None and src != "":
            v = _coerce(src, default)
        if isinstance(default, (int, float)) and not isinstance(default, bool):
            try:
                if v < lo:
                    v = lo
                if v > hi:
                    v = hi
            except TypeError:
                v = default
        out[key] = v
    # производные ключи: их нет в SPEC — считаются из базовых правил
    out["norm_s"] = int(round(out["norm_hours"] * 3600))
    out["ladder"] = parse_ladder(out["penalty_ladder"])
    out["useful_list"] = [x.strip() for x in
                          str(out.get("useful_domains", "") or "").split(",")
                          if x.strip()]
    # v1.12.0: списки классов окон (полезные/игнорируемые) — нижний
    # регистр, сравнение без учёта регистра
    out["useful_app_list"] = [x.strip().lower() for x in
                              str(out.get("useful_apps", "") or "").split(",")
                              if x.strip()]
    out["app_ignore_list"] = [x.strip().lower() for x in
                              str(out.get("app_ignore_classes", "") or "").split(",")
                              if x.strip()]
    if conf is None:
        _RULES_CACHE["key"] = key
        _RULES_CACHE["value"] = out
    return out


def rules_cache_drop():
    """Сброс кэша правил (тесты, смена конфига без смены mtime)."""
    _RULES_CACHE["key"] = None
    _RULES_CACHE["value"] = None


def app_is_useful(cls, ru=None):
    """v1.12.0: класс окна — из белого списка полезных приложений?

    Сравнение без учёта регистра: класс «Code» и запись «code» — одно.
    Пустой список → False.
    """
    cls = str(cls or "").strip().lower()
    if not cls:
        return False
    ru = ru or rules()
    # сравнение ТОЧНОЕ по всей строке (после нижнего регистра):
    # вайлдкардов и подстрок нет — запись «code» не покроет «vscode»
    return cls in (ru.get("useful_app_list") or [])


# v1.12.0: классы окон, которые НИКОГДА не спрашиваются и не списываются:
# браузер (его судит расширение по сайтам), терминалы (оболочка Хранителя
# и командная строка), системные окна сеанса XFCE/WSLg, диалоги выбора
# файлов (они принадлежат родительскому приложению, а не сами по себе).
# Сравнение — нижний регистр.
# v1.13.0 (P3 аудита Р3): + браузеры microsoft-edge[-stable], brave,
# голый vivaldi, epiphany — «браузеры не спрашиваются НИКОГДА» теперь
# честно для всех ходовых; эвристика «имя содержит dialog» УПРАЩЕНА
# (P2 взломщика Р3: любой класс с подстрокой «dialog» получал бесплатную
# невидимость) — диалоги теперь распознаёт АГЕНТ по свойствам окна
# (_NET_WM_WINDOW_TYPE / WM_TRANSIENT_FOR → флаг dialog), которые
# приложение не может подделать названием.
APP_IGNORE_BUILTIN = {
    # браузеры (контур сайтов уже занят расширением)
    "yandex-browser", "yandex-browser-beta", "yandex-browser-stable",
    "yandex-browser-corporate",
    "chromium", "chromium-browser", "google-chrome", "chrome",
    "firefox", "navigator", "firefox-esr", "vivaldi-stable", "opera",
    "microsoft-edge", "microsoft-edge-stable", "brave-browser",
    "vivaldi", "epiphany", "org.gnome.epiphany",
    # терминалы и оболочка
    "xfce4-terminal", "terminal", "konsole", "gnome-terminal",
    "gnome-terminal-server", "kitty", "alacritty", "xterm", "guake",
    "tilda", "terminator", "st", "urxvt", "rxvt",
    # система/сеанс
    "yad", "xfce4-notifyd", "notify-send", "xfce4-panel", "xfdesktop",
    "xfce4-settings-manager", "plank", "cairo-dock", "wrapper",
    "wrapper-2.0", "activitywatch", "aw-qt", "aw-server", "aw-watcher",
    "xdg-desktop-portal-gtk", "xdg-desktop-portal", "xfrun4",
    "xfce4-appfinder", "xfce4-power-manager", "orage",
    "gtkfilechooserdialog", "gtkfilechoosernative",
}


def app_is_ignored(cls, ru=None, dialog=False):
    """v1.12.0: класс окна — системный/браузерный/терминальный (не трогаем)?

    Встроенный набор + правило app_ignore_classes + флаг «окно — диалог»
    (v1.13.0: агент определяет по _NET_WM_WINDOW_TYPE/WM_TRANSIENT_FOR;
    прежняя эвристика «имя содержит dialog» была бесплатной
    невидимостью — P2 взломщика Р3).
    """
    cls = str(cls or "").strip().lower()
    if not cls:
        return True
    ru = ru or rules()
    if cls in APP_IGNORE_BUILTIN:
        return True
    if dialog:
        return True
    return cls in (ru.get("app_ignore_list") or [])


def url_is_useful(url, ru=None):
    """v1.8.0: URL — из белого списка полезных сайтов (useful_domains)?

    Запись «host» или «host/path…» (без схемы): совпадает хост
    (точно или как поддомен) и путь начинается с указанного префикса.
    Примеры: «coursera.org» — весь сайт; «youtube.com/@лекторий» —
    канал. Пустой список → False (белый список не настроен).
    Прежнее имя: video_is_study (П2, v1.7.0) — механика та же.
    """
    import urllib.parse
    ru = ru or rules()
    entries = ru.get("useful_list") or []
    if not entries:
        return False
    try:
        u = urllib.parse.urlsplit(url or "")
        host = (u.netloc or "").lower().split("@")[-1].split(":")[0]
        path = (u.path or "").rstrip("/")
    except ValueError:
        return False
    for e in entries:
        e = e.strip().lower().rstrip("/")
        if not e:
            continue
        e = e.split("//", 1)[-1]
        ehost, _, epath = e.partition("/")
        # хост: точное совпадение ИЛИ поддомен записи (запись
        # «coursera.org» покрывает и ru.coursera.org); путь — префикс
        host_ok = host == ehost or host.endswith("." + ehost)
        if not host_ok:
            continue
        if not epath or path.startswith("/" + epath):
            return True
    return False


def host_section(url):
    """v1.8.0: (хост, раздел) URL — гранулярность контекстной капчи.

    Хост — без схемы/порта, «www.» отбрасывается. Раздел — ПЕРВЫЙ
    уровень пути в нижнем регистре (решение владельца, вопрос 3):
    youtube.com/watch и youtube.com/playlist — разные разделы;
    youtube.com/watch?v=1 и ?v=2 — один. Корень сайта — пустой
    раздел; ответ на корне помечает весь сайт целиком.
    """
    import urllib.parse
    try:
        u = urllib.parse.urlsplit(str(url or ""))
    except ValueError:
        return "", ""
    host = (u.netloc or "").lower().split("@")[-1].split(":")[0]
    if host.startswith("www."):
        host = host[4:]
    path = u.path or ""
    # раздел = ПЕРВЫЙ сегмент пути: youtube.com/watch и /playlist —
    # разные разделы капчи; пустой путь — корень (весь сайт целиком)
    parts = [p for p in path.split("/") if p]
    section = parts[0].lower() if parts else ""
    return host[:100], section[:60]


def ladder_percent(work_s, ru=None):
    """Процент штрафа по лестнице доработки (К-2, решение владельца).

    Итоговые ЧИСТЫЕ часы дня (на таймере) решают, насколько уменьшится
    наказание: меньше 6 ч — полный штраф; от 6 ч — 80 %; от 7 ч — 60 %
    (заводские значения; настраивается penalty_ladder). Лестница — про
    честную доработку: аномальные провалы (перевод часов, auditd) она
    не смягчает — там полный штраф всегда.
    """
    ru = ru or rules()
    hours = work_s / 3600.0
    pct = 100.0
    for h, p in ru["ladder"]:
        if hours >= h - 1e-9:
            pct = p
    return pct


def validate(key, value):
    """Проверка значения для init/rules set: (ок, приведённое, ошибка)."""
    s = _SPEC_MAP.get(key)
    if s is None:
        return False, None, f"Неизвестный ключ: {key} (список: hranitel rules)"
    _k, default, lo, hi, _label = s
    if isinstance(default, (int, float)):
        try:
            v = float(value)
        except (TypeError, ValueError):
            return False, None, "Нужно число."
        v = int(v) if isinstance(default, int) else v
        try:
            if not (lo <= v <= hi):
                return False, v, (f"Значение должно быть от {lo} до {hi}.")
        except TypeError:
            return False, v, "Нужно число."
        return True, v, ""
    v = str(value).strip()
    # v1.8.0-ревью: перенос строки в строковом правиле ломал конфиг
    # (следующая строка становилась чужим ключом).
    v = v.replace("\r", " ").replace("\n", " ").strip()
    if key == "predictor" and v not in ("on", "off"):
        return False, v, "Значение: on или off."
    if key == "log_level" and v not in ("debug", "info", "warn"):
        return False, v, "Значение: debug, info или warn."
    if key == "penalty_ladder" and not _ladder_parts(v):
        return False, v, "Формат: ЧАСЫ:ПРОЦЕНТ через запятую (6:80,7:60)."
    return True, v, ""


def labels():
    """[(ключ, подпись)] для таблиц init и hranitel rules."""
    return [(s[0], s[4]) for s in SPEC]
