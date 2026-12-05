# -*- coding: utf-8 -*-
"""Логика одного дня: события -> счётчики.

Используется и демоном Пульса, и сборщиком отчёта — одно место истины.
Состояния: none -> work <-> break -> closed.

v1.2.1 (баг №6 ревью): потери AFK и опоздавшей капчи считаются
ИНТЕРВАЛАМИ — пересечение двух потерь начисляется ровно один раз.

v1.6.0 (П1): проверка присутствия ОДНА вместо двух механизмов.
  - kind="idle"   — окно «Ты здесь?» по факту тишины; кнопка ПРОЩАЕТ;
  - kind="sudden" — внезапная проверка при активности, только кнопка;
  - kind отсутствует — события старого формата (до v1.6.0).

v1.7.0 — по третьему ревью Критика:
  - НАБЛЮДЕНИЕ АГЕНТА (анти-фейл-опен, баг №13): событие agent_seen —
    сердцебиение агента (раз в ~2 мин). Отрезок работы, в конце
    которого агент молчал дольше presence_agent_grace_s, —
    «неподтверждённая работа» (unverified_s): НЕ работа и НЕ потеря —
    просто не зачтена. Раньше мёртвый агент означал «нет ни потерь,
    ни проверок» — и день проходил по таймеру (дыра для обмана);
  - кламп старта простоя (баг №11): старт AFK не раньше открытия дня
    и последнего события — простой не «утекает» в перерыв/до старта
    дня и не раздувает потери в штрафной день;
  - точные интервалы списания капчи (баг №12): платится за окно
    [shown, shown+window], и только секунды, не покрытые AFK, —
    интервалы записи ровно те, что списаны (дедупликация честная);
  - day_start пишет ver=2 и day_type дня (баг №9): тип прожитого дня
    фиксируется в момент старта и не меняется задним числом отпусками.

v1.8.0 — П2 «видео = присутствие» упразднён, вместо него — метки
  сайтов и списание неполезного времени: событие unuseful (бит с
  видимой вкладки размеченного «не полезным» сайта, раз в site_beat_s
  секунд) копится в unuseful_s по сайтам. Вердикт, лестница и
  предсказатель сравнивают с нормой ЧИСТУЮ работу:
  max(0, work_s − unuseful_s). Биты вне состояния работы (перерыв,
  смена не начата) не списываются — событие пишется только в журнал
  для аудита.

v1.11.0 — «работа не у компьютера»: события away_work_on / away_work_off.
  Ученик объявляет, что работает РЯДОМ со столом (доска, бумаги,
  оборудование): тишина ввода — НЕ простой (день копит работу),
  проверки присутствия (idle и sudden) не приходят. Тумблер —
  в пульте расширения. Клик по тумблеру — доказательство
  присутствия: открытый простой закрывается БЕЗ списания, висящая
  проверка любого рода гасится подтверждением (с возвратом списания
  у idle, как кнопка «Я здесь»). При включении вне смены — отказ.
  Новый день начинается с away_work=False; рестарт демона состояние
  восстанавливает replay-ем (события в журнале). Остальное — как
  обычно: метки сайтов, биты, нотации, вердикт.

v1.12.0 — «приложения» (плашка «Это полезное приложение?»):
  - события app_gate_shown / app_approved / app_denied / app_focus;
  - РЕШЕНИЕ ВЛАДЕЛЬЦА (открытый вопрос ревью Р2 №1): «unuseful» —
    теперь AMBIENT-событие. Бит с «неполезного» сайта/приложения не
    доказывает присутствия человека и больше НЕ отодвигает порог
    простоя (last_active_wall): тишина на неполезном ресурсе
    списывается честно — и как простой, и как неполезное время.
    Раньше код противоречил собственному докстрингу «бит — НЕ
    доказательство присутствия»;
  - app_focus — наблюдение СИСТЕМЫ (какой класс окна в фокусе):
    ambient по той же логике, что agent_seen;
  - app_approved / app_denied — ответ человека на плашку (клик) —
    доказательство присутствия, НЕ ambient;
  - пока фокус на ОДОБРЕННОМ приложении, действует семантика
    «работа не у компьютера» (демон не открывает потери тишины и не
    присылает проверок) — сам гейт живёт в демоне (pulse-core),
    здесь только события и счётчики;
  - время фокуса на одобренных приложениях копится в app_ok_s
    (разбивка app_ok_hosts по классам) — вечерний отчёт и судья
    видят его отдельной строкой: «сидел в IDE N часов»;
  - время фокуса на НЕодобренном приложении списывается бтами
    «unuseful» с host="app:КЛАСС" — той же механикой, что сайты.

Обзор архитектуры (v1.14.0): день — словарь из new_day(); ЕДИНСТВЕННАЯ
точка мутации — apply_event: сначала спан от прошлого события относится
к текущему состоянию (работа — только под живым наблюдением агента,
перерыв — всегда), затем ветка события меняет состояние и счётчики.
Отсюда главный инвариант: replay_day повторным прогоном журнала обязан
давать тот же день, что живой демон, — после рестарта демона и в
вечернем отчёте считается одна история. Счётчики: work_s, break_s,
loss_s (причины afk/captcha), unverified_s (работа без агента),
unuseful_s («неполезные» сайты и «app:КЛАСС»), app_ok_s (одобренные
приложения). Потери — интервалы: пересечение причин AFK и капчи
списывается один раз. События окружения (AMBIENT_EVENTS) не двигают
last_active_wall — кламп старта простоя опирается только на действия
человека. Автозакрытие в полночь демоны штампуют моментом полуночи
ЗАКРЫВАЕМОГО дня (в поясе конфига) — day_close попадает в закрываемый
день при отборе read_events по местной дате метки.
"""
import os
import random
import sys
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import logs
import rules as rules_mod
from common import PULSE_LOG, read_events

# v1.8.0: сколько секунд неполезного времени засчитывается за один бит
# (расширение шлёт бит каждые site_beat_s секунд, пока вкладка с
# «неполезным» сайтом видима и смена идёт; потолок на один бит — защита
# от подделанного «часового» бита)
SITE_BEAT_S = 15      # v1.14.5: заводское = правилу site_beat_s (раньше 60)
SITE_BEAT_MAX_S = 300


# v1.7.0: события «окружения» — НЕ доказывают присутствие человека
# (сердцебиение агента, предсказания, загрузка). Кламп старта простоя
# (баг №11) опирается на ПОСЛЕДНЕЕ ДОКАЗАТЕЛЬСТВО присутствия, иначе
# ежеминутные agent_seen резали реальную тишину до минуты.
AMBIENT_EVENTS = {"agent_seen", "predict", "boot_detected",
                  "state_corrupt", "state_corrupt_hold",
                  "evening_error", "sound_mute_failed", "sound_restored",
                  # v1.11.0-ревью (P3): нотация — система ГОВОРИТ, а не
                  # ученик проявляется; тишина вокруг речи не должна
                  # считаться присутствием (сам сигнал предсказателя
                  # ambient и без того)
                  "notation",
                  # v1.12.0 (решение владельца, вопрос №1 ревью Р2): бит
                  # неполезного времени — НЕ доказательство присутствия;
                  # тишина на «неполезном» сайте/приложении не продлевает
                  # окно до АФК-капчи (раньше противоречило докстрингу
                  # cmd_unuseful_beat)
                  "unuseful",
                  # v1.12.0: смена фокуса окон — наблюдение системы,
                  # а не действие человека
                  "app_focus"}


def _parse_wall(s):
    """Метка «wall» события (ISO) → aware-datetime в UTC; пусто → None."""
    return datetime.fromisoformat(s).astimezone(timezone.utc) if s else None


def _overlap_s(intervals, a, b):
    """Сумма секунд пересечения [a, b] с накопленными интервалами потерь."""
    if not (a and b) or b <= a:
        return 0.0
    total = 0.0
    for s1, s2 in intervals:
        a1, a2 = _parse_wall(s1), _parse_wall(s2)
        if not (a1 and a2):
            continue
        lo, hi = max(a, a1), min(b, a2)
        if hi > lo:
            total += (hi - lo).total_seconds()
    return total


def _uncovered(intervals, a, b):
    """Незакрытые куски [a, b]: [(начало, конец), …] без интервалов.

    v1.7.0 (баг №12): списываются ровно эти секунды, и ровно они
    записываются как интервалы потери — последующая дедупликация
    (AFK против капчи) считает те же самые секунды.
    """
    if not (a and b) or b <= a:
        return []
    clipped = []
    for s1, s2 in intervals:
        a1, a2 = _parse_wall(s1), _parse_wall(s2)
        if not (a1 and a2):
            continue
        lo, hi = max(a, a1), min(b, a2)
        if hi > lo:
            clipped.append((lo, hi))
    if not clipped:
        return [(a, b)]
    clipped.sort()
    # слияние перекрывающихся кусков; дыры между ними (и по краям) —
    # ровно секунды [a, b], не покрытые ни одной потерей
    merged = [list(clipped[0])]
    for lo, hi in clipped[1:]:
        if lo <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], hi)
        else:
            merged.append([lo, hi])
    gaps = []
    cur = a
    for lo, hi in merged:
        if lo > cur:
            gaps.append((cur, lo))
        cur = max(cur, hi)
    if cur < b:
        gaps.append((cur, b))
    return gaps


def _close_afk(day, w, zero=False):
    """Закрыть открытый AFK-простой: начислить не задублированную часть.

    zero=True (v1.6.0, П1): простой подтверждён (кнопка/учебное видео) —
    списания НЕТ, вся тишина остаётся работой (чтение/размышление).
    Интервал всё равно записывается — для честного пересечения потерь.
    """
    start = day["afk_loss_start_wall"]
    if not start:
        return 0.0
    # снимок afk_open_work_s (работа на момент ухода — его читает
    # предсказатель, пока простой открыт) больше не нужен: простой закрыт
    day.pop("afk_open_work_s", None)
    dur = max(0.0, (w - start).total_seconds())
    charge = 0.0 if zero else dur
    if not zero:
        # v1.2.1 (баг №6): секунды, уже списанные опоздавшей капчей,
        # повторно в AFK не идут — секунда потерь считается ровно один раз
        dup = _overlap_s(day["captcha_intervals"], start, w)
        charge = max(0.0, dur - dup)
        day["work_s"] = max(0.0, day["work_s"] - charge)
        day["loss_s"] += charge
        day["loss_reasons"]["afk"] += charge
    day["afk_intervals"].append((start.isoformat(), w.isoformat()))
    # v1.6.0 (П1): запись для возможного возврата (кнопка после закрытия)
    day.setdefault("afk_refundable", []).append({
        "start": start.isoformat(), "end": w.isoformat(),
        "charged": round(charge, 3), "refunded": False})
    day["afk_loss_start_wall"] = None
    return charge


def _refund_check_afk(day, start_iso):
    """П1/П2: вернуть уже списанную потерю простоя, подтверждённого
    кнопкой «Я здесь» или учебным видео. Повторный возврат невозможен."""
    if not start_iso:
        return 0.0
    for ent in day.get("afk_refundable", []):
        if ent.get("start") == start_iso and not ent.get("refunded"):
            ent["refunded"] = True
            c = float(ent.get("charged", 0))
            if c > 0:
                day["work_s"] += c
                day["loss_s"] = max(0.0, day["loss_s"] - c)
                day["loss_reasons"]["afk"] = max(
                    0.0, day["loss_reasons"]["afk"] - c)
                logs.info("daylog", "presence_forgiven",
                          date=day.get("date"), refunded_s=round(c))
            return c
    return 0.0


def _confirm_presence(day, w):
    """П1/П2: присутствие подтверждено (кнопка/видео) — простить тишину.

    Открытый простой закрывается БЕЗ потерь, уже списанный кусок
    привязанного простоя возвращается, висящая проверка «по тишины»
    гасится подтверждением. Внезапную проверку (sudden) это НЕ снимает:
    её снимает только кнопка — иначе анти-джигглер обходится скриптом.
    """
    if day["afk_loss_start_wall"]:
        _close_afk(day, w, zero=True)
    cap = day["captcha"]
    if cap["shown_wall"] and cap.get("kind") == "idle":
        _refund_check_afk(day, cap.get("check_afk_start"))
        shown = cap["shown_wall"]
        waited = (w - (shown if isinstance(shown, datetime)
                       else _parse_wall(shown))).total_seconds() \
            if shown else 0
        logs.info("daylog", "presence_confirmed",
                  date=day.get("date"), kind=cap.get("kind"),
                  auto=False, by="button",
                  waited_s=round(waited))
        cap["shown_wall"] = None
        cap["deadline_wall"] = None
        cap["kind"] = None
        cap["check_afk_start"] = None


def new_day(date, kind="normal"):
    """Нулевой словарь дня: стартовые значения ВСЕХ счётчиков.

    Отправная точка replay: apply_event поверх этого словаря строит
    день и для живого демона, и для отчёта. kind: "normal" |
    "voluntary" — окончательный тип смены ставит событие day_start.
    """
    return {
        "date": date, "kind": kind,           # normal | voluntary
        "state": "none",                      # none|work|break|closed
        "work_s": 0.0, "break_s": 0.0, "loss_s": 0.0,
        # v1.14.4 (баг-репорт №5): неполезное время — ТАКЖЕ потеря:
        # сидение на неполезном сайте/приложении ест люфт наравне с
        # тишиной и капчами (старые дни без ключа читаются через .get)
        "loss_reasons": {"afk": 0.0, "captcha": 0.0, "unuseful": 0.0},
        # v1.2.1 (баг №6): интервалы потерь — AFK и капча считаются
        # пересечением, одна и та же секунда не начисляется дважды
        "afk_intervals": [],                  # [(ISO начала, ISO конца)]
        "captcha_intervals": [],
        "opened_wall": None, "last_wall": None,
        "last_active_wall": None,   # последнее НЕ-ambient событие (v1.7.0)
        "break_started_wall": None,
        "afk_loss_start_wall": None,
        # v1.6.0 (П1): закрытые простои с суммой списания — для возврата
        "afk_refundable": [],
        # v1.8.0: неполезные сайты — секунды и разбивка по хостам
        "unuseful_s": 0.0,
        "unuseful_hosts": {},
        # v1.7.0 (баг №13): наблюдение агента
        "agent_track": False,      # день живёт при живом наблюдении (ver>=2)
        "agent_seen_wall": None,   # последний heartbeat агента
        "unverified_s": 0.0,       # работа без наблюдения — не зачтена
        # v1.11.0: «работа не у компьютера» — тишина не простой,
        # проверки присутствия не приходят (тумблер в пульте)
        "away_work": False,
        # v1.12.0: приложения — фокус и счётчики (плашка-капча)
        "app_focus": None,        # {"cls": класс, "ok": True|False|None}
        "app_ok_s": 0.0,          # работа под фокусом одобренных приложений
        "app_ok_hosts": {},       # разбивка по классам окон
        "app_gate": None,         # висящая плашка {"cls", "shown_wall"}
        "captcha": {
            "next_wall": None, "shown_wall": None,
            "deadline_wall": None, "window_s": None,
            "shown_count": 0,
            "kind": None,              # idle | sudden | None (старые дни)
            "check_afk_start": None,   # к какому простою привязана idle-проверка
            "agent_seen": False,       # агент был жив, пока шла проверка
            "agent_holds": 0,          # сколько раз дедлайн откладывался (агент мёртв)
        },
        "clock_jumps": [],
        "closed_by": None,
    }


def next_sudden(after_wall, now_wall, avg_interval_s=None):
    """Случайный момент следующей ВНЕЗАПНОЙ проверки (v1.6.0, П1).

    Пуассоновский интервал со средним sudden_check_mean_s (0 = никогда,
    возвращаем None) и клампами: не чаще check_min_gap_s и не реже
    тройного среднего. Случайность — слой защиты от подстроенного
    «графика активности» (решение владельца по П1).
    """
    ru = rules_mod.rules()
    avg = avg_interval_s if avg_interval_s is not None \
        else int(ru["sudden_check_mean_s"])
    if avg <= 0:
        return None
    interval = random.expovariate(1.0 / avg)
    # клампы: не чаще check_min_gap_s (анти-джигглер не подстроит
    # «график» под проверки), не реже 3×avg (проверки не «забываются»)
    interval = max(int(ru["check_min_gap_s"]),
                   min(avg * 3, interval))
    # не раньше asap-границы (after_wall) и не в прошлом (now_wall)
    return max(after_wall, now_wall) + timedelta(seconds=interval)


# совместимость со старым именем (импорты в тестах v1.5)
next_captcha = next_sudden


def _agent_quiet_s(day, w):
    """Сколько секунд агент не подавал признаков жизни (None = никогда)."""
    if not day.get("agent_seen_wall"):
        return None
    last = _parse_wall(day["agent_seen_wall"])
    if last is None:
        return None
    return max(0.0, (w - last).total_seconds())


def _afk_calm(day, w, by="away_work"):
    """Погасить открытый простой и висящую проверку подтверждением.

    Общий код тумблера «работа не у компьютера» (v1.11.0: клик =
    присутствие) и одобрения/фокуса приложений (v1.13.0, P1 аудита
    Р3: ответ «Да» на плашку и ПЕРЕХОД фокуса на одобренное приложение
    — тоже доказательство присутствия: открытий до гейта простой
    закрывается без списания, idle-капча гасится с возвратом уже
    списанного куска — семантика гейта одна и та же во всех входах)."""
    if day["afk_loss_start_wall"]:
        _close_afk(day, w, zero=True)
    cap = day["captcha"]
    if cap["shown_wall"]:
        # гасится ЛЮБАЯ висящая проверка (клик/переход фокуса =
        # присутствие), но возврат уже списанного — только у idle:
        # она привязана к простою (check_afk_start)
        if cap.get("kind") == "idle":
            _refund_check_afk(day, cap.get("check_afk_start"))
        shown = cap["shown_wall"]
        waited = (w - (shown if isinstance(shown, datetime)
                       else _parse_wall(shown))).total_seconds() \
            if shown else 0
        logs.info("daylog", "presence_confirmed",
                  date=day.get("date"), kind=cap.get("kind"),
                  auto=False, by=by,
                  waited_s=round(waited))
        cap["shown_wall"] = None
        cap["deadline_wall"] = None
        cap["kind"] = None
        cap["check_afk_start"] = None


def apply_event(day, ev, silent=False):
    """Применить событие журнала к состоянию дня.

    silent=True (v1.14.5, баг-репорт №3): событие применяется к
    состоянию БЕЗ записи в логи — режим replay (восстановление дня по
    журналу: опросы snapshot, отчёты, судья). Раньше каждый опрос UI
    «перелогировал» day_closed: за полчаса закрытой смены в daylog.log
    осели 48 дублей (и по записи на каждый /api/snapshot). Живой путь
    (демон) зовёт без silent — события логируются один раз, когда
    случаются по-настоящему. Имя параметра — silent, НЕ quiet: в теле
    функции уже есть локальная переменная quiet (тишина агента в
    секундах), и пересечение имён ломало бы режим молчания.
    """
    w = _parse_wall(ev.get("wall"))
    t = ev.get("type")
    prev = _parse_wall(day.get("last_wall"))

    def span():
        """Секунды от прошлого события до текущего (0 — событие первое)."""
        return (w - prev).total_seconds() if prev else 0.0

    # 1) универсальный аккумулятор: всё время от прошлого события
    #    относится к текущему состоянию (работа или перерыв).
    #    v1.7.0 (баг №13): работа засчитывается только под наблюдением
    #    живого агента: если с последнего сердцебиения прошло больше
    #    presence_agent_grace_s — отрезок «не подтверждён» (не работа
    #    и не потеря). Перерывы объявлены самим учеником — им наблюдение
    #    не нужно. Старые журналы (ver<2, без agent_seen) не проверяются.
    s = span()
    if s > 0:
        if day["state"] == "work":
            quiet = _agent_quiet_s(day, w)
            grace = float(rules_mod.rules().get("presence_agent_grace_s", 300))
            if day.get("agent_track") and (quiet is None or quiet > grace):
                day["unverified_s"] += s
                logs.dbg("daylog", "work_unverified",
                         date=day.get("date"), span_s=round(s),
                         agent_quiet_s=(round(quiet) if quiet is not None
                                        else "никогда"))
            else:
                day["work_s"] += s
            # v1.12.0: счётчик фокуса одобренных приложений — тем же
            # спаном, что и работа (для отчёта/судьи отдельной строкой;
            # не зависит от того, зачтена ли работа наблюдением — это
            # факт фокуса, а не вердикт о работе)
            af = day.get("app_focus") or {}
            if af.get("ok") and af.get("cls"):
                day["app_ok_s"] += s
                day["app_ok_hosts"][af["cls"]] = \
                    day["app_ok_hosts"].get(af["cls"], 0.0) + s
        elif day["state"] == "break":
            day["break_s"] += s
    ru = rules_mod.rules()

    # 2) само событие: смена состояния, потери и т.д.
    # day_start: смена открыта — состояние work, фиксируются тип дня
    # и ver (наблюдение агента); первая внезапная — после грейса старта
    if t == "day_start":
        day["opened_wall"] = w
        day["kind"] = ev.get("kind", "normal")
        day["state"] = "work"
        # v1.7.0: ver=2 — день под наблюдением агента; day_type — тип
        # дня В МОМЕНТ старта (отпуск позже его не переписывает)
        if int(ev.get("ver") or 1) >= 2:
            day["agent_track"] = True
        if ev.get("day_type"):
            day["start_day_type"] = ev["day_type"]
        day["captcha"]["next_wall"] = next_sudden(
            w + timedelta(seconds=ru["check_grace_start_s"]), w)
    elif t == "agent_seen":
        # v1.7.0 (баг №13): сердцебиение агента — работа наблюдаема
        day["agent_track"] = True
        day["agent_seen_wall"] = ev.get("wall")
    elif t == "unuseful":
        # v1.8.0: бит неполезного времени с видимой вкладки. Списывается
        # ТОЛЬКО в состоянии работы: в перерыв и вне смены браузер
        # открыт на общих основаниях. Потолок на один бит — от
        # подделанных «часовых» битов (реальный интервал site_beat_s).
        # v1.13.0 (P2 аудита Р3): counted=False — бит только для журнала
        # (аудит): фокус ОС на приложении — те же секунды уже списывает
        # контур приложений (app:КЛАСС), двойное списание убрано.
        if day["state"] == "work" and ev.get("counted", True):
            try:
                # v1.8.0-ревью: «s=0 или None» — «или» считало 0 как 60;
                # явная проверка None (0 секунд — законный ноль).
                s_raw = ev.get("s")
                s = SITE_BEAT_S if s_raw is None else float(s_raw)
                s = min(SITE_BEAT_MAX_S, max(0.0, s))
            except (TypeError, ValueError):
                s = SITE_BEAT_S
            host = str(ev.get("host") or "?")[:100]
            section = str(ev.get("section") or "")[:60]
            key = host if not section else f"{host}/{section}"
            day["unuseful_s"] += s
            day["unuseful_hosts"][key] = \
                day["unuseful_hosts"].get(key, 0.0) + s
            # v1.14.4 (баг-репорт №5): неполезное время — потери (люфт).
            # РЕШЕНИЕ ВЛАДЕЛЬЦА: сидение на неполезном сайте/приложении
            # обязано съедать бюджет потерь, а не только вычитаться из
            # чистой работы: «Потери / люфт» на панели растут, при
            # превышении люфта день проваливается по потерям
            day["loss_s"] += s
            day["loss_reasons"]["unuseful"] = \
                day["loss_reasons"].get("unuseful", 0.0) + s
    elif t == "break_start":
        # открытый простой закрывается здесь, иначе уйдёт в перерыв
        _close_afk(day, w)
        day["state"] = "break"
        day["break_started_wall"] = w
    # break_end: возврат в работу; следующая внезапная проверка —
    # не раньше грейса check_grace_break_s после перерыва
    elif t == "break_end":
        day["state"] = "work"
        day["captcha"]["next_wall"] = next_sudden(
            w + timedelta(seconds=ru["check_grace_break_s"]), w)
    # day_close: открытый простой списывается, смена закрыта (closed)
    elif t == "day_close":
        _close_afk(day, w)
        day["state"] = "closed"
        day["closed_by"] = ev.get("by", "user")
        # v1.14.1 (Р4, R4-4): ручное закрытие смены снимает висящую плашку
        day["app_gate"] = None
        if not silent:
            logs.info("daylog", "day_closed",
                      date=day.get("date"), by=day.get("closed_by"),
                      work_s=round(day["work_s"]),
                      break_s=round(day["break_s"]),
                      loss_s=round(day["loss_s"]),
                      unverified_s=round(day.get("unverified_s", 0)))
    elif t == "afk_loss_start":
        start = _parse_wall(ev.get("at")) or w
        # v1.7.0 (баг №11 + agent_seen): кламп старта простоя — не раньше
        # открытия дня и последнего события, ДОКАЗЫВАЮЩЕГО присутствие
        # (ввод, кнопки, биты видео). Сердцебиения агента и предсказания —
        # «окружение»: они не доказывают, что человек за столом, и не
        # должны резать реальную тишину (иначе каждый уход «дарил»
        # до минуты непотерь).
        floor = None
        opened = day.get("opened_wall")
        if isinstance(opened, datetime):
            floor = opened          # day_start кладёт сюда datetime
        elif opened:
            floor = _parse_wall(opened)   # старые журналы: ISO-строка
        prev_active = day.get("last_active_wall") or day.get("last_wall")
        if prev_active is not None:
            pa = prev_active if isinstance(prev_active, datetime) \
                else _parse_wall(prev_active)
            if pa is not None:
                floor = pa if floor is None else max(floor, pa)
        if floor is not None and start < floor:
            start = floor
        day["afk_loss_start_wall"] = start
        # v1.5.0: снимок работы на момент ухода — события отсутствия
        # капают в work_s и списываются при закрытии простоя
        day["afk_open_work_s"] = day["work_s"]
    # afk_loss_end: активность вернулась — простой закрывается со списанием
    elif t == "afk_loss_end":
        _close_afk(day, w)
    elif t == "captcha_shown":
        # окно ответа берём из события: штрафной день — из правил года
        window = ev.get("window_s") or ru["presence_window_s"]
        day["captcha"]["shown_wall"] = w
        day["captcha"]["window_s"] = window
        day["captcha"]["kind"] = ev.get("kind")     # idle | sudden | None
        day["captcha"]["check_afk_start"] = ev.get("afk_start")
        day["captcha"]["agent_seen"] = bool(ev.get("agent_seen", False))
        day["captcha"]["agent_holds"] = 0
        day["captcha"]["shown_count"] = \
            int(day["captcha"].get("shown_count", 0)) + 1
        day["captcha"]["deadline_wall"] = w + timedelta(seconds=window)
    # captcha_ok: ответ получен; кнопка idle = прощение тишины,
    # опоздание = оплата секунд ожидания, не покрытых AFK
    elif t == "captcha_ok":
        shown = day["captcha"]["shown_wall"]
        if shown:
            kind = day["captcha"].get("kind")
            window = day["captcha"].get("window_s") or ru["presence_window_s"]
            dur = (w - shown).total_seconds()
            if kind == "idle" and not ev.get("auto"):
                # П1: кнопка «Я здесь» — тишина подтверждена
                _confirm_presence(day, w)
            elif dur > window:
                # подтвердили с опозданием: платят секунды ожидания,
                # НЕ покрытые AFK (v1.2.1, баг №6; v1.7.0, баг №12:
                # интервалы = ровно списанные куски, не «хвост»)
                gaps = _uncovered(day["afk_intervals"], shown, w)
                charge = sum((hi - lo).total_seconds() for lo, hi in gaps)
                if charge > 0:
                    day["work_s"] = max(0.0, day["work_s"] - charge)
                    day["loss_s"] += charge
                    day["loss_reasons"]["captcha"] += charge
                    day["captcha_intervals"] += [
                        (lo.isoformat(), hi.isoformat()) for lo, hi in gaps]
            day["captcha"]["shown_wall"] = None
            day["captcha"]["deadline_wall"] = None
            day["captcha"]["kind"] = None
            day["captcha"]["check_afk_start"] = None
            day["captcha"]["next_wall"] = next_sudden(w, w)
    elif t == "captcha_fail":
        shown = day["captcha"]["shown_wall"]
        if shown:
            kind = day["captcha"].get("kind")
            window = day["captcha"].get("window_s") or ru["presence_window_s"]
            logs.info("daylog", "captcha_fail",
                      date=day.get("date"), kind=kind,
                      waited_s=round((w - shown).total_seconds()))
            # v1.7.0 (баг №12): окно списания — [shown, shown+window]
            # (дедлайн мог быть ОТЛОЖЕН из-за мёртвого агента: платят
            # за окно, не за время ожидания системы). Вычитается
            # пересечение AFK именно с этим окном; в интервалы пишутся
            # ровно списанные куски — дедупликация дальше честная.
            end = min(w, shown + timedelta(seconds=float(window)))
            gaps = _uncovered(day["afk_intervals"], shown, end)
            charge = sum((hi - lo).total_seconds() for lo, hi in gaps)
            if charge > 0:
                day["work_s"] = max(0.0, day["work_s"] - charge)
                day["loss_s"] += charge
                day["loss_reasons"]["captcha"] += charge
                day["captcha_intervals"] += [
                    (lo.isoformat(), hi.isoformat()) for lo, hi in gaps]
            day["captcha"]["shown_wall"] = None
            day["captcha"]["deadline_wall"] = None
            day["captcha"]["kind"] = None
            day["captcha"]["check_afk_start"] = None
            day["captcha"]["next_wall"] = w + timedelta(
                seconds=ru["check_pause_after_fail_s"])
    elif t == "away_work_on":
        # v1.11.0: тумблер «работа не у компьютера» ВКЛ. Клик —
        # доказательство присутствия: открытый простой закрывается
        # без списания, висящая проверка (любого рода) гасится
        # подтверждением; у idle возвращается уже списанный кусок
        # (как кнопка «Я здесь», см. _confirm_presence).
        day["away_work"] = True
        _afk_calm(day, w, by="away_work")
    elif t == "away_work_off":
        # v1.11.0: тумблер ВЫКЛ — обычные правила возвращаются.
        # Внезапные проверки переарм с грейсом (как после перерыва):
        # сразу после выключения внезапная капча НЕ бьёт.
        day["away_work"] = False
        day["captcha"]["next_wall"] = next_sudden(
            w + timedelta(seconds=ru["check_grace_break_s"]), w)
    elif t == "app_gate_shown":
        # v1.12.0: показана плашка «Это полезное приложение?» — ждём
        # ответа (или автовето по таймауту — решает демон)
        day["app_gate"] = {"cls": str(ev.get("cls") or "")[:100],
                           "exe": str(ev.get("exe") or "")[:60],
                           "shown_wall": w}
    elif t in ("app_approved", "app_denied"):
        # v1.12.0 / v1.14.1 (Р4, R4-3): снимаем плашку и обновляем фокус ТОЛЬКО
        # при совпадении И класса, И exe (или при вайлдкарде CLI/UI без exe)
        cls = str(ev.get("cls") or "")[:100]
        ev_exe = str(ev.get("exe") or "")[:60]
        by = str(ev.get("by") or "")
        is_ok = (t == "app_approved")

        def _ev_match(target):
            """Событие отвечает именно этой цели (плашке/фокусу):
            класс совпал без регистра И exe — по правилам ниже."""
            if not target:
                return False
            if str(target.get("cls") or "").lower() != cls.lower():
                return False
            t_exe = str(target.get("exe") or "").lower()
            # ответ С exe (плашка/попап — точная метка «КЛАСС@exe»):
            # требуется точное совпадение exe у цели
            if ev_exe:
                return t_exe == ev_exe.lower()
            # ответ-ВАЙЛДКАРД (CLI/UI без exe): годится цели без exe
            # всегда; цели С exe — только не от plate/popup/timeout
            # (Р4: плашка не решает за весь класс)
            return (not t_exe) or (by not in ("plate", "popup", "timeout"))

        if _ev_match(day.get("app_gate")):
            day["app_gate"] = None
        af = day.get("app_focus") or {}
        if _ev_match(af):
            af["ok"] = is_ok
            if is_ok:
                _afk_calm(day, w, by="app_approved")
    elif t == "app_focus":
        # v1.12.0: сменился класс окна в фокусе (отчёт агента; событие
        # пишется только при ИЗМЕНЕНИИ — журнал не раздувается).
        # ok: True — одобренное (семантика «работа не у компьютера»),
        # False — неодобренное (биты списания + неприятный фон),
        # None — неизвестное/нейтральное (обычные правила)
        # v1.13.0: событие хранит метку времени и exe — фолбэк UI и
        # рестарт демона честно считают свежесть гейта (P3 взломщика
        # Р3); ПЕРЕХОД фокуса на одобренное приложение гасит открытый
        # простой/висящую капчу (P1 аудита Р3: переключение окна —
        # ввод, присутствие доказано; гейт обещает те же условия,
        # что и тумблер «работа не у компьютера»)
        was_ok = bool((day.get("app_focus") or {}).get("ok"))
        day["app_focus"] = {"cls": str(ev.get("cls") or "")[:100],
                            "ok": ev.get("ok"),
                            "wall": ev.get("wall"),
                            "exe": str(ev.get("exe") or "")[:60]}
        if day["app_focus"].get("ok") is True and not was_ok:
            _afk_calm(day, w, by="app_focus")
    # clock_jump: перевод часов — только запись в clock_jumps,
    # счётчики не трогает
    elif t == "clock_jump":
        day["clock_jumps"].append({"wall": ev.get("wall"),
                                   "delta_s": ev.get("delta_s")})
    elif t == "boot_detected":
        # v1.7.0 (завершение Windows/wsl --shutdown): машина была
        # выключена, пока висела проверка, — агент молчал не по своей
        # вине. Счётчик переносов дедлайна обнуляется: у ожившего
        # агента снова полный запас переносов (до 3). Провал всё
        # равно списывает не больше окна — границы наказания те же.
        if day["captcha"].get("shown_wall"):
            day["captcha"]["agent_holds"] = 0
            day["captcha"]["agent_seen"] = False
    day["last_wall"] = ev.get("wall")
    if t not in AMBIENT_EVENTS:
        day["last_active_wall"] = ev.get("wall")
    return day


def replay_day(date_s, close_open=False):
    """Восстановить день по журналу.

    Для демона (close_open=False) открытый день остаётся открытым.
    Для отчётов (close_open=True) незакрытый день помечается
    закрытым, но «хвост» после последнего события НЕ начисляется
    в работу: обрыв дня (выключенный компьютер, авария) не должен
    засчитываться как работа — иначе это дыра для обмана
    (найдено эмуляцией года 2026-11-28).
    """
    day = new_day(date_s)
    for ev in read_events(PULSE_LOG, day_prefix=date_s):
        # повторный day_start того же дня игнорируем — смена уже открыта
        if ev.get("type") == "day_start" and day["state"] != "none":
            continue
        apply_event(day, ev, silent=True)
    # «добив хвоста» (только для отчётов, close_open=True): обрыв дня
    # помечаем закрытым, но секунды после последнего события в работу
    # НЕ начисляем — обрыв (авария, выключенный ПК) работой не считается
    if close_open and day["state"] in ("work", "break"):
        day["state"] = "closed"
        day["closed_by"] = "обрыв (нет события закрытия)"
    return day
