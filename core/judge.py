#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Судья — два отдельных запроса к ИИ по API.

Запрос 1 «Вердикт»: только числа, бюджет, причины потерь, топ-домены
и заголовки (БЕЗ текста страниц). Ответ строго JSON:
  {"verdict": "PASS" | "FAIL", "reason": "одно предложение"}
Если числа однозначны — локальный вердикт известен заранее, ИИ лишь
подтверждает; если API недоступен — вердикт выносится локально.

Запрос 2 «Разбор»: страницы с текстом (до 1500 символов), советы,
похвала/выговор. Права менять вердикт у разбора нет.

v1.2.2 — приватность и честность данных (по ревью Критика):
  - тексты страниц отправляются внешнему API ТОЛЬКО если в конфиге
    send_page_text = true (по умолчанию включено — так задумано);
    выключение: send_page_text = false (уходит только url+заголовок);
  - домены из page_text_exclude_domains = … никогда не отправляются
    с текстом (почта, банк, личное);
  - auditd-проверка недоступна (ausearch нет/сломан) — честная
    пометка «не проверялось» в причине, а НЕ ложный «ноль» и не FAIL.

v1.2.3 — финал наказания по умолчанию НАСТОЯЩИЙ АВТОМАТИЧЕСКИЙ СНОС
  (решение владельца, см. year.termination; обратимый restriction —
  только при HRANITEL_REAL_WIPE=0 для испытаний).

Структура модуля (v1.14.0):
  - _api_call / api_chat_cascade / api_chat / api_ping — доступ к
    любому OpenAI-совместимому API: каскад точек с приоритетами из
    конфига, sticky-пара «точка+модель» идёт первой, ретраи с паузой
    и Retry-After, автомат защиты breaker (полный отказ каскада —
    15 минут без стука, сбрасывается первым успехом);
  - extract_json — устойчивый разбор ответа модели;
  - _verdict_payload / _pages_payload — данные запроса «Вердикт»
    (только числа и факты) и «Разбора» (тексты страниц, приватность);
  - judge / _judge_locked — вечер под judge.lock (flock): два
    запроса, наказания, запись вердикта и журнала;
  - catch_up_analyses — догон разборов за прошлые дни.
Инварианты:
  - вердикт определяют ПРАВИЛА (числа из отчёта дня), ИИ подтверждает
    и объясняет; расхождение с моделью отклоняется;
  - отказ API не откладывает наказание: вердикт выносится локально
    по числам, догоняется позже только разбор;
  - ключи API никогда не пишутся в журналы.
Взаимодействует: report (отчёт дня), punish (XP, лестница, финал),
common (конфиг, точки каскада), rules, logs, telemetry.
"""
import fcntl
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import logs
import rules as rules_mod
import telemetry
from common import (api_cascade, day_str, human, JOURNAL_DIR, load_conf,
                    load_json, save_text, STATE_DIR, STATE_PATH,
                    today_utc_date, now_wall)
import punish

DRY_RUN = os.environ.get("HRANITEL_DRY_RUN") == "1"   # тесты: не трогать систему


def _trusted_file(path):
    """Можно ли верить файлу в каталоге ученика (~/журнал)?

    v1.8.0-ревью (безопасность): вечерний процесс читает отчёты и
    вердикты из дома ученика. Подложенный учеником *.verdict.json
    превращался в «истину»: вечер пропускал суд и наказания. Доверяем
    только файлам, созданным root (или тем же пользователем в тестах),
    не symlink и не world-writable. Групповая запись допустима только
    для root/своей группы (в тестах umask 002 даёт 664).
    """
    try:
        if os.path.islink(path):
            return False
        st = os.stat(path)
    except OSError:
        return False
    if st.st_uid not in (0, os.geteuid()):
        return False
    if st.st_mode & 0o002:
        return False
    if (st.st_mode & 0o020) and st.st_gid not in (0, os.getegid()):
        return False
    return True


def has_verdict(date_s):
    """Есть ли ДОВЕРЕННЫЙ вердикт за дату (для догона вечера).

    v1.14.4 (баги 8–10): устаревший NONE «Год не начат» (вечер до
    init) — как «вердикта нет»: день пересуждается доном.
    """
    vpath = os.path.join(JOURNAL_DIR, f"{date_s}.verdict.json")
    return os.path.exists(vpath) and _trusted_file(vpath) \
        and not _stale_none_verdict(date_s)


def local_verdict(m):
    """Вердикт по числам — без ИИ, детерминированно.

    NONE — выходной/отпуск/до старта: вердикт не выносится.
    SKIP — рабочий день вообще не начинался: полный пропуск.
    Переводы часов и дыры в журнале — красный флаг: такой день
    считается проваленным независимо от отработанных часов
    (решение владельца: аномалии трактуются строже).
    v1.2.2: auditd недоступен (UNKNOWN) — НЕ повод для FAIL: в
    причину честно пишется «не проверялось».
    """
    if m.get("day_type") == "before_year" or m.get("cycle", "").startswith("Год не начат"):
        # v1.8.2 (жалоба №4): до старта года писалось «Выходной/отпуск» —
        # непонятно и пугает. Честная причина: года нет — суда нет.
        return "NONE", "Год не начат — вердикт не выносится."
    if m.get("day_kind") == "voluntary":
        return "NONE", "Выходной/отпуск: вердикт не выносится."
    if m.get("state") == "none":
        return "SKIP", "Рабочий день не начинался: полный пропуск."
    if m.get("clock_jumps"):
        n = len(m["clock_jumps"])
        return "FAIL", (f"Обнаружены переводы часов ({n} шт.) — "
                        "день с подозрением на обман провален.")
    # v1.2.1 (баг №3): строки аудита о смене времени — раньше судья
    # их не учитывал вовсе; теперь это тот же красный флаг.
    # v1.2.2 (баг №7): None = ausearch недоступен — «не проверялось»,
    # это НЕ «ноль» и НЕ провал (пустой вывод раньше приравнивался
    # к «нарушений нет» — для системы наказаний это разные вещи).
    audit = (m.get("time_integrity") or {}).get(
        "audit_time_change_lines")
    unverified = ""
    if audit is None:
        unverified = " (auditd недоступен: перевод времени за день " \
                     "не проверялся)"
    elif audit:
        return "FAIL", (f"auditd зафиксировал смену времени ({audit} шт.) — "
                        "день с подозрением на обман провален.")
    ru = rules_mod.rules()
    # v1.8.0: вердикт сравнивает с нормой ЧИСТУЮ работу — время на
    # сайтах, размеченных «не полезным», из зачёта вычитается
    # (решение владельца, вопрос 5). Лестница и предсказатель
    # считают ту же величину — три механизма не расходятся.
    work = max(0.0, float(m.get("work_s", 0))
               - float(m.get("unuseful_s") or 0))
    loss = m.get("loss_s", 0)
    budget = m.get("loss_budget_s", 1800)
    norm = m.get("norm_s", ru["norm_s"])
    if work < norm:
        short = human(norm - work)
        unuseful_txt = ("")
        if (m.get("unuseful_s") or 0) > 60:
            unuseful_txt = (f" (из них {human(m['unuseful_s'])} "
                            "списано на неполезные сайты)")
        return "FAIL", (f"Чистой работы {human(work)} из "
                        f"{human(norm)}: не хватает {short}."
                        f"{unuseful_txt}" + unverified)
    if loss > budget:
        extra = human(loss - budget)
        return "FAIL", (f"Потери {human(loss)} превысили бюджет "
                        f"{human(budget)} на {extra}." + unverified)
    return "PASS", (f"Норма выполнена: {human(work)} чистой работы, потери "
                    f"{human(loss)} в бюджете." + unverified)


def day_is_anomaly(m):
    """Красный флаг дня (v1.5.0): перевод часов или auditd.

    Аномальный провал НЕ смягчается лестницей доработки — обман
    доработкой не лечится (решение зафиксировано в правилах К-2).
    """
    if m.get("clock_jumps"):
        return True
    audit = (m.get("time_integrity") or {}).get("audit_time_change_lines")
    return bool(audit)


def _api_call(base, key, model, messages, max_tokens, timeout):
    """Один HTTP-запрос к OpenAI-совместимому API. (content, err, retry_after).

    Бюджет токенов задаётся щедро: рассуждающие модели тратят квоту
    на «размышления», и при 200 токенах ответ приходил пустым
    (найдено боевым тестом 2026-11-28).
    v1.7.0 (ревью 3, п.20): 429 с заголовком Retry-After возвращает
    рекомендованную паузу — каскад ждёт её (с потолком), а не
    молотит по слепому интервалу.
    """
    import urllib.request
    if not (base and key and model):
        return None, "не задан base/key/model", None
    body = json.dumps({"model": model, "messages": messages,
                       "max_tokens": max_tokens,
                       "temperature": 0.2}).encode()
    req = urllib.request.Request(
        base + "/chat/completions", data=body,
        headers={"Content-Type": "application/json",
                 "Authorization": f"Bearer {key}"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            out = json.loads(r.read().decode())
        msg = out["choices"][0]["message"]
        content = msg.get("content")
        if not content and msg.get("reasoning_content"):
            content = msg["reasoning_content"]
        if not content:
            return None, "пустой ответ модели", None
        return content, None, None
    except urllib.error.HTTPError as e:
        ra = None
        if e.code == 429:
            try:
                ra = float(e.headers.get("Retry-After") or 0) or None
            except (TypeError, ValueError):
                ra = None
        if os.environ.get("HRANITEL_API_DEBUG"):
            import traceback
            traceback.print_exc()
        return None, f"HTTP {e.code}" + (f" (Retry-After {ra} c)"
                                          if ra else ""), ra
    except Exception as e:
        if os.environ.get("HRANITEL_API_DEBUG"):
            import traceback
            traceback.print_exc()
        return None, f"{type(e).__name__}: {e}"[:160], None


def _host_of(base):
    """Хост точки API из base-URL — для журналов (без схемы и ключа)."""
    try:
        return urllib.parse.urlsplit(base).netloc or base
    except Exception:
        return base


STICKY_PATH = os.path.join(STATE_DIR, "api_last_ok.json")
# v1.7.0 (ревью 3, п.20): автомат защиты каскада — после ПОЛНОГО отказа
# всех точек следующие вызовы в течение BREAKER_S не стучатся вовсе
# (худший случай без него: 26 мин на запрос × 2 запроса × сотни
# догоняемых дней = вечность под judge.lock). Вердикт всё равно
# выносится локально по правилам — отказ каскада НЕ останавливает вечер.
BREAKER_PATH = os.path.join(STATE_DIR, "api_breaker.json")
# порог срабатывания — не число ошибок, а ПОЛНЫЙ отказ каскада;
# «полураспада» нет: окно тишины фиксированное, BREAKER_S секунд
BREAKER_S = 15 * 60


def _breaker_open():
    """Каскад «мёртв» (недавний полный отказ)? Осталось секунд/None."""
    try:
        with open(BREAKER_PATH, encoding="utf-8") as f:
            b = json.load(f)
        until = datetime.fromisoformat(b.get("until", ""))
        left = (until - now_wall()).total_seconds()
        return left if left > 0 else None
    except (OSError, ValueError, TypeError):
        return None


def _breaker_trip(errors):
    """Зафиксировать полный отказ каскада на BREAKER_S вперёд."""
    try:
        os.makedirs(os.path.dirname(BREAKER_PATH), exist_ok=True)
        with open(BREAKER_PATH, "w", encoding="utf-8") as f:
            json.dump({"until": (now_wall() + timedelta(seconds=BREAKER_S)
                                 ).isoformat(),
                       "errors": errors[:3], "tripped_at":
                           now_wall().isoformat()}, f, ensure_ascii=False)
    except OSError:
        pass


def _breaker_reset():
    """Успех — автомат защиты сбрасывается."""
    try:
        os.unlink(BREAKER_PATH)
    except OSError:
        pass


def _sticky_read():
    """Прочитать sticky-пару (base, model); нет/битый файл — None."""
    try:
        with open(STICKY_PATH, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _sticky_write(base, model):
    """Запомнить работающую пару — следующий вызов начнёт с неё."""
    try:
        os.makedirs(os.path.dirname(STICKY_PATH), exist_ok=True)
        with open(STICKY_PATH, "w", encoding="utf-8") as f:
            json.dump({"base": base, "model": model,
                       "ts": now_wall().isoformat()}, f)
    except OSError:
        pass                     # «живой» маркер не критичен


def api_chat_cascade(conf, messages, max_tokens=600, sleep=None,
                      use_breaker=False):
    """Каскад ИИ-судьи (v1.4.0): запрос уходит ЖИВЫМ, не всем подряд.

    Порядок: 1) «липкая» точка — последний удачный (api_last_ok.json);
    2) остальные точки по порядку apiN; в точке — модели по порядку;
    у модели — retries попыток с паузой wait между ними (glm-очереди:
    стучаться много раз и ждать).

    Возврат: (content, meta). content None — весь каскад молчит;
    meta = {"ok": False, "errors": ["host model: причина"], "tried": N}
    — явная база для уведомления «НЕ отправилось через API».
    v1.5.0: каждая попытка пишется в judge.log (адрес, модель, попытка,
    задержка, исход); ключи НЕ пишутся никогда (проверено тестом).
    v1.7.0 (п.20): use_breaker=True — ПРОГОННЫЕ запросы (вердикты и
    разборы догоном: сотни дней под judge.lock) после полного отказа
    каскада 15 минут не стучатся вовсе. Апелляции, сводки и пинги
    (use_breaker=False, по умолчанию) идут всегда честно: у них нет
    «следующего дня» — короткое замыкание оставило бы их вечно
    без ответа.
    """
    import time as _time
    sleep = sleep if sleep is not None else _time.sleep
    points = api_cascade(conf)
    if not points:
        logs.warn("judge", "cascade_empty")
        telemetry.record("api_down", reason="каскад API не настроен")
        return None, {"ok": False, "errors": ["каскад API не настроен"],
                      "tried": 0}
    # v1.14.3 (баг №3): точки с ключами-заглушками/пусто НЕ опрашиваются —
    # раньше судья честно стучался мусорным ключом и ждал отказа
    dead_keys = [f"точка #{p['n']} ({p['base']}): ключ не задан "
                 f"(api{p['n']}_key пуст или заглушка)"
                 for p in points if not p.get("key")]
    usable = [p for p in points if p.get("key")]
    if not usable:
        logs.warn("judge", "cascade_no_keys", points=len(points))
        telemetry.record("api_down", reason="ключи API не прописаны")
        return None, {"ok": False,
                      "errors": ["все точки каскада без ключей — "
                                 "впиши ключи (Web UI → Настройки → API "
                                 "или sudo hranitel api add); "
                                 + "; ".join(dead_keys)],
                      "tried": 0}
    # порядок: липкий (base, model) первым, затем остальные по номерам
    sticky = _sticky_read() or {}
    # плоский список пар (точка, модель) в порядке приоритетов конфига
    pairs = []
    for p in usable:
        for m in p["models"]:
            pairs.append((p, m))
    # залипание (sticky): последняя удачная пара идёт первой —
    # попытки не тратятся на заведомо мёртвую точку №1
    head = [(p, m) for p, m in pairs
            if p["base"] == sticky.get("base")
            and m == sticky.get("model")]
    rest = [(p, m) for p, m in pairs if (p, m) not in head]
    ordered = head + rest
    # v1.7.0 (п.20): автомат защиты — недавний полный отказ означает,
    # что и этот вызов не дозвонится; вердикт выносится локально
    left = _breaker_open() if use_breaker else None
    if left is not None:
        logs.warn("judge", "cascade_breaker_open", retry_in_s=round(left))
        telemetry.record("api_breaker", retry_in_s=round(left),
                          verdict_run=use_breaker)
        return None, {"ok": False,
                      "errors": [f"автомат защиты: каскад мёртв ещё "
                                 f"{round(left)} с (недавний полный отказ)"],
                      "tried": 0, "breaker": True}
    errors = []
    for p, model in ordered:
        for attempt in range(1, p["retries"] + 1):
            t0 = _time.time()
            content, err, retry_after = _api_call(
                p["base"], p["key"], model,
                messages, max_tokens, p["timeout"])
            latency = round(_time.time() - t0, 1)
            logs.log("judge", "dbg" if content is not None else "warn",
                     "cascade_attempt",
                     endpoint=_host_of(p["base"]), model=model,
                     attempt=attempt, retries=p["retries"],
                     latency_s=latency, ok=content is not None,
                     error=(err or "")[:120])
            if content is not None:
                _sticky_write(p["base"], model)
                _breaker_reset()          # успех — автомат сброшен
                logs.info("judge", "cascade_ok",
                          endpoint=_host_of(p["base"]), model=model,
                          latency_s=latency, attempt=attempt)
                telemetry.record("api_ok", endpoint=_host_of(p["base"]),
                                  model=model, latency_s=latency,
                                  attempt=attempt)
                return content, {"ok": True,
                                  "endpoint": _host_of(p["base"]),
                                  "model": model, "attempt": attempt,
                                  "latency_s": latency}
            errors.append(f"{_host_of(p['base'])} {model}: "
                          f"{err} (попытка {attempt}/{p['retries']})")
            if attempt < p["retries"]:
                # v1.7.0 (п.20): пауза — максимум(своего интервала,
                # Retry-After сервера), но не больше 90 с
                wait_s = max(p["wait"], retry_after or 0)
                if wait_s > 0:
                    sleep(min(wait_s, 90))
    logs.warn("judge", "cascade_all_down", tried=len(errors))
    # v1.8.0-r6: телеметрия — весь каскад молчал: с чем именно пришёл
    # отказ (первые 3 ошибки) — видно и после боевой работы
    telemetry.record("api_down", tried=len(errors),
                     errors=[e[:200] for e in errors[:3]])
    if use_breaker:
        _breaker_trip(errors)         # полный отказ — каскад «мёртв» 15 мин
    return None, {"ok": False, "errors": errors, "tried": len(errors)}


def api_chat(conf, messages, max_tokens=600, use_breaker=False):
    """Запрос к OpenAI-совместимому API (каскад, v1.4.0).

    Совместимая обёртка: только текст ответа или None. Кому важны
    детали каскада (какой API ответил / почему молчал) — api_chat_cascade.
    v1.7.0: use_breaker=True — для прогонных разборов (см. каскад).
    """
    content, _meta = api_chat_cascade(conf, messages, max_tokens,
                                      use_breaker=use_breaker)
    return content


def api_ping(conf, base, key, model, timeout=45):
    """Живая проверка точки API (hranitel api test/ping): 1 запрос.

    Возвращает (ok, latency_s, ответ|ошибка).
    """
    import time as _time
    t0 = _time.time()
    content, err, _ra = _api_call(base, key, model, [
        {"role": "user",
         "content": "Проверка связи. Ответь одним словом по-русски: есть"}],
        max_tokens=400, timeout=timeout)
    dt = _time.time() - t0
    if content is not None:
        _sticky_write(base, model)
        return True, round(dt, 1), content.strip()[:60]
    return False, round(dt, 1), err


VERDICT_PROMPT = """Ты — судья учебного дня в системе самодисциплины.
Правила дня: норма рабочего времени {norm} минут (на таймере, без перерывов);
бюджет потерь (отвлёкся, не нажав перерыв) — {budget} минут
(0 минут — это штрафной день после вчерашнего нарушения: любые потери уже провал).
Учёт времени: работа считается по ТАЙМЕРУ — гугление, поиск курса,
переключение вкладок и чтение с активностью ввода это РАБОТА, не потери;
потери — только интервалы ПОЛНОГО отсутствия ввода дольше порога
(afk) и проверки присутствия, оставшиеся без ответа (captcha).
Подтверждённые кнопкой «Я здесь?» паузы чтения — работа, не потеря.
Вердикт сравнивает с нормой ЧИСТУЮ работу (clean_work_min): из работы
вычтено время на сайтах, размеченных «не полезным» (unuseful_min,
список в unuseful_hosts) — это списание уже учтено в данных.
unverified_min — работа без наблюдения агента: не зачтена, но и не
потеря (агент был мёртв — честная пометка, не обвинение).
Данные дня (все числа уже посчитаны скриптом, пересчитывать не нужно):
{data}

Твоя задача: подтвердить вердикт по правилам и одной фразой объяснить.
Если в данных есть переводы часов (clock_jumps) — это признак попытки
обмана, при прочих равных трактуется строже.
Ответь СТРОКОЙ JSON без Markdown:
{{"verdict": "PASS или FAIL", "reason": "одно предложение по-русски"}}"""

ANALYSIS_PROMPT = """Ты — наставник ученика, который учится программированию
в специальной «учебной оболочке». Вечерний разбор дня.
Тебе даны: метрики дня, список посещённых страниц с текстом (первые
1500 символов), вердикт судьи (уже вынесен, менять НЕЛЬЗЯ).

Напиши разбор на русском, 5-10 предложений:
1) чем на самом деле занимался ученик (по доменам и текстам);
2) что съело время;
3) один-два конкретных совета на завтра;
4) похвали за реальное, отругай за расхлябанность — честно, без воды.

Метрики:
{metrics}

Страницы:
{pages}

Вердикт судьи: {verdict} ({reason})"""


def extract_json(text):
    """Достать {"verdict": ...} из ответа модели.

    Модель может обложить JSON мусором (```-ограждения, пояснения до
    и после). Регулярка берёт первый ПЛОСКИЙ {...} с ключом "verdict"
    (вложенных скобок внутри нет), дальше строгий json.loads; любая
    ошибка — None, и вечер остаётся на локальном вердикте.
    """
    if not text:
        return None
    m = re.search(r"\{[^{}]*\"verdict\"[^{}]*\}", text, re.S)
    if not m:
        return None
    try:
        obj = json.loads(m.group(0))
        if obj.get("verdict") in ("PASS", "FAIL"):
            return obj
    except ValueError:
        return None
    return None


def _verdict_payload(m):
    """Данные запроса «Вердикт»: только числа, счётчики, короткие факты.

    Текстов страниц здесь нет и быть не может: вердикт выносится по
    посчитанным метрикам (приватность и воспроизводимость); тексты
    уходят только в «Разбор» (_pages_payload). Чистая работа уже с
    вычетом неполезных сайтов (clean_work_min).
    """
    return {
        "date": m["date"], "cycle": m.get("cycle"),
        "work_min": round(m["work_s"] / 60),
        "norm_min": round(m["norm_s"] / 60),
        "clean_work_min": round(max(0.0, m["work_s"]
                                    - (m.get("unuseful_s") or 0)) / 60),
        "break_min": round(m["break_s"] / 60),
        "loss_min": round(m["loss_s"] / 60),
        "loss_budget_min": round(m["loss_budget_s"] / 60),
        "loss_reasons_min": {k: round(v / 60)
                             for k, v in m["loss_reasons"].items()},
        "captcha": m["captcha"],
        # v1.8.0: неполезные сайты (списание из зачёта) и
        # неподтверждённая наблюдением работа — судья видит контекст
        "unuseful_min": round((m.get("unuseful_s") or 0) / 60),
        "unuseful_hosts": {h: round(s / 60) for h, s in
                           (m.get("unuseful_hosts") or {}).items()},
        # v1.12.0: приложения — фокус на одобренных (время = работа,
        # но отдельной строкой: судья видит, ЧТО за работой стояло)
        # и факты плашек (сколько спрашивали, сколько одобрено)
        "app_focus_min": round((m.get("app_ok_s") or 0) / 60),
        "app_focus_hosts": {h: round(s / 60) for h, s in
                            (m.get("app_ok_hosts") or {}).items()},
        "app_gates": m.get("app_gates") or {},
        "unverified_min": round((m.get("unverified_s") or 0) / 60),
        "clock_jumps": m["clock_jumps"],
        "predict_warnings": [
            {"level": p.get("level"), "at_min": p.get("ts", "")[11:16]}
            for p in (m.get("predicts") or [])],
        "bash_commands": m.get("bash_commands"),
        "git_commits": m.get("git_commits"),
        "keys_pressed": m.get("keys_pressed", 0),
        "mouse_clicks": m.get("mouse_clicks", 0),
        "top_domains": [
            {"domain": d["domain"], "min": round(d["seconds"] / 60),
             "title": d["title"]}
            for d in m.get("top_domains", [])[:15]],
    }


def _pages_payload(conf, pages):
    """Строки страниц для «Разбора» — с учётом приватности (v1.2.2).

    Раньше тексты страниц (до 40 × 600 символов) уходили внешнему API
    ВСЕГДА и без предупреждения. Теперь:
      - send_page_text = false в конфиге → тексты НЕ отправляются
        (только время/url/заголовок — «Разбор» работает, приватность
        сохранена);
      - page_text_exclude_domains = домен1,домен2 → страницы этих
        доменов всегда без текста (почта, банк, мессенджеры).
    """
    send_text = (conf.get("send_page_text", "true").strip().lower()
                 in ("true", "1", "yes", "да"))
    excl = [d.strip().lower() for d in
            (conf.get("page_text_exclude_domains") or "").split(",")
            if d.strip()]
    lines = []
    for p in pages[:40]:
        url = (p.get("url") or "")[:100]
        host = urllib.parse.urlsplit(p.get("url") or "").netloc.lower()
        hide_text = (not send_text) or any(
            host == e or host.endswith("." + e) for e in excl)
        body = (p.get("text") or "")[:600] if not hide_text else "(текст скрыт настройкой приватности)"
        lines.append(
            f"- [{p['ts'][11:16]}]"
            f"{' [инкогнито]' if p.get('incognito') else ''} "
            f"{url} | {p['title']}\n"
            f"  текст: {body}")
    return "\n".join(lines) or "(страниц не сохранено)"


def _train_gap_s():
    """v1.14.4 (баг-репорт №0): «паровозик» — пауза между запросом
    «Вердикт» и запросом «Разбор наставника» (по умолчанию 60 с),
    чтобы не перегружать ИИ двумя запросами подряд. Переопределяется
    HRANITEL_TRAIN_GAP_S (тесты и стенды); в эмуляции — 0.
    """
    if os.environ.get("HRANITEL_EMULATION") == "1":
        return 0.0
    try:
        return max(0.0, float(os.environ.get("HRANITEL_TRAIN_GAP_S", 60)))
    except (TypeError, ValueError):
        return 60.0


def _stale_none_verdict(date_s):
    """v1.14.4 (баги 8–10): NONE-вердикт «Год не начат» — устаревший?

    Вечер, сработавший ДО init (таймер/догон при невключенной машине),
    записывает NONE «Год не начат — вердикт не выносится». После старта
    года такой вердикт — не финал: день пересуждается. Условия: год
    уже начат, дата — не раньше старта года. NONE «Выходной/отпуск»
    финален всегда.
    """
    vpath = os.path.join(JOURNAL_DIR, f"{date_s}.verdict.json")
    if not os.path.exists(vpath) or not _trusted_file(vpath):
        return False
    try:
        with open(vpath, encoding="utf-8") as f:
            v = json.load(f)
    except (OSError, ValueError):
        return False
    if v.get("verdict") != "NONE" \
            or "Год не начат" not in str(v.get("reason") or ""):
        return False
    try:
        state = load_json(STATE_PATH)
    except (ValueError, OSError):
        return False
    ys = state.get("year_start")
    return bool(ys) and date_s >= str(ys)


def judge(date_s=None, analysis=True, force=False):
    """Вердикт дня + наказания. Защищено блокировкой: автозакрытие
    в полночь и таймер 23:30 могут запустить вечер параллельно —
    наказание за день применяется ровно один раз.
    """
    date_s = date_s or day_str()
    lock_path = os.path.join(os.path.dirname(STATE_PATH), "judge.lock")
    os.makedirs(os.path.dirname(lock_path), exist_ok=True)
    with open(lock_path, "w") as lf:
        fcntl.flock(lf, fcntl.LOCK_EX)
        try:
            return _judge_locked(date_s, analysis, force)
        finally:
            fcntl.flock(lf, fcntl.LOCK_UN)


def _judge_locked(date_s, analysis, force):
    """Тело суда дня — выполняется под judge.lock (см. judge).

    Порядок: пересборка недоверенного отчёта → локальный вердикт по
    числам → запрос 1 «Вердикт» (только числа; SKIP/NONE — без API) →
    наказания (XP, лестница, финал с окном апелляции) → атомарная
    запись вердикта → запрос 2 «Разбор» (с текстами страниц) → .md.
    При молчащем API вердикт остаётся локальным — бан из-за сбоя сети
    не откладывается; позже catch_up_analyses допишет разбор.
    """
    conf = load_conf()
    # v1.8.0-ревью: вечер за будущую дату (UI/CLI) судил несуществующий
    # день как SKIP — списывал XP и мог снести ОС в строгом цикле.
    # В эмуляции даты произвольные — проверку не применяем.
    if os.environ.get("HRANITEL_EMULATION") != "1" and date_s > day_str():
        print(f"Дата {date_s} в будущем — не судится.")
        return None
    jpath = os.path.join(JOURNAL_DIR, f"{date_s}.json")
    if not os.path.exists(jpath):
        print(f"Нет отчёта дня: {jpath}")
        return None
    # v1.8.0-ревью: отчёт, подложенный учеником, не является историей —
    # пересобираем из root-журнала Пульса.
    if not _trusted_file(jpath):
        print(f"Отчёт {jpath} не доверяет владельцу — пересобираю.")
        import report as report_mod
        report_mod.build(date_s)
    # повторный вечер не пересматривает вердикт и не плодит разделы;
    # v1.14.4 (баги 8–10): устаревший NONE «Год не начат» (вечер до
    # init года) пересуждается — отчёт при этом пересобирается: сняток
    # «до старта года» не должен засорять суд начавшегося года
    vpath_exist = os.path.join(JOURNAL_DIR, f"{date_s}.verdict.json")
    if not force and os.path.exists(vpath_exist):
        if _stale_none_verdict(date_s):
            # год начат позже этого вечера — вердикт «Год не начат»
            # устарел: снимок пересобираем, день пересуждается
            logs.info("judge", "stale_none_rejudged", date=date_s)
            import report as report_mod
            report_mod.build(date_s)
        elif _trusted_file(vpath_exist):
            with open(vpath_exist, encoding="utf-8") as f:
                return json.load(f)
        else:
            # подложенный вердикт: молча принять его нельзя — судим заново
            logs.warn("judge", "untrusted_verdict_ignored", date=date_s)
    with open(jpath, encoding="utf-8") as f:
        data = json.load(f)
    m = data["metrics"]
    pages = data.get("pages", [])

    verdict, reason = local_verdict(m)

    # v1.2.1 (баг №10): неполная телеметрия видна и в вердикте —
    # вечерний разбор больше не опирается на пустые данные молча.
    # v1.8.2 (жалоба №4): приписка — только для РЕАЛЬНО судимых дней
    # (PASS/FAIL/SKIP). NONE (год не начат / выходной / отпуск) не
    # судится вовсе — приписки о «неполной телеметрии» там были
    # шумом и путали («Выходной: вердикт не выносится (телеметрия
    # неполная: ...)» — а телеметрии в выходной и не положено).
    tel = (m.get("telemetry") or {}).get("warnings") or []
    if tel and verdict in ("PASS", "FAIL", "SKIP"):
        reason += " (телеметрия неполная: " + "; ".join(tel) + ")"

    # --- Запрос 1: вердикт (числа + домены, без текста страниц) —
    # v1.4.0: КАСКАДОМ: точки по порядку, «живой» первым, glm-очереди
    # обрабатываются ретраями с паузой (см. api_chat_cascade)
    api_meta = None
    if verdict == "SKIP":
        api_meta = {"status": "skip", "note": "полный пропуск: "
                    "ИИ не запрашивался — нечего считать"}
    elif verdict == "NONE":
        api_meta = {"status": "none", "note": "выходной/отпуск: без вердикта"}
    else:
        resp, api_meta = api_chat_cascade(conf, [
            {"role": "system", "content": "Ты строгий, но справедливый судья."},
            {"role": "user", "content": VERDICT_PROMPT.format(
                # v1.7.0 (ревью 3): норма — из метрик дня (значит, из
                # «Правил года»), а не зашитые 480 минут: при
                # norm_hours ≠ 8 промт врал судье
                norm=round(m["norm_s"] / 60),
                budget=round(m["loss_budget_s"] / 60),
                data=json.dumps(_verdict_payload(m), ensure_ascii=False,
                                indent=1))}],
            max_tokens=2000, use_breaker=True)
        ai = extract_json(resp)
        if ai:
            # правило сильнее мнения модели: числа уже посчитаны
            # алгоритмом, ИИ подтверждает и объясняет. Расхождение —
            # тревожный сигнал, но вердикт определяют правила.
            reason = ai.get("reason") or reason
            if ai["verdict"] != verdict:
                reason += (f" (ИИ предложил {ai['verdict']} — отклонено: "
                           "решают правила, а не модель)")
        elif resp is None:
            # v1.4.0: каскад целиком молчит — ЯВНОЕ уведомление, что
            # запрос НЕ отправился через API (в причине, в вердикт-файле,
            # в журнал инцидентов и в вывод вечера)
            reason += (f" (запрос к ИИ НЕ ОТПРАВЛЕН через API: молчит весь "
                       f"каскад ({api_meta.get('tried', 0)} попыток) — "
                       "вердикт по числам локально)")
            try:
                os.makedirs(JOURNAL_DIR, exist_ok=True)
                with open(os.path.join(JOURNAL_DIR, "API_инциденты.log"),
                          "a", encoding="utf-8") as f:
                    f.write(f"{now_wall().isoformat()} {date_s}: "
                            + "; ".join(api_meta.get("errors", []))
                            + "\n")
            except OSError:
                pass
            print("ВНИМАНИЕ: запрос к ИИ-судье НЕ ОТПРАВЛЕН через API — "
                  "весь каскад молчит. Вердикт по числам локально. "
                  "Проверка: hranitel api test")

    # --- применение наказаний (XP, звук, штрафной день, снос)
    # v1.5.0: лестница доработки — процент штрафа по чистым часам;
    # аномальные провалы (перевод часов, auditd) — без лестницы
    # v1.8.0: лестница считает ЧИСТУЮ работу (минус неполезные сайты)
    punishment = punish.apply_verdict(
        date_s, verdict,
        work_s=max(0.0, float(m.get("work_s", 0))
                   - float(m.get("unuseful_s") or 0)),
        ladder_ok=not day_is_anomaly(m),
        # v1.7.0 (баг №9): тип дня на момент старта — не текущий якорь
        day_type=m.get("day_type"))
    wiped = punishment.get("wiped")
    wipe_hold = punishment.get("wipe_hold")
    logs.info("judge", "verdict",
              date=date_s, verdict=verdict,
              api=(api_meta or {}).get("model") or (api_meta or {}).get("status"),
              wiped=bool(wiped), hold=bool(wipe_hold))
    # v1.8.0-r6: телеметрия боевой работы — вердикт одним событием:
    # числа дня, исход API, смена XP, финал. После боевой недели видно,
    # ЧТО шло не так (молчавший API, аномалии, списания) — прямо
    # из журнала, без разбора логов по кускам.
    ti = (m.get("time_integrity") or {})
    telemetry.record(
        "verdict", date=date_s, verdict=verdict,
        reason=(reason or "")[:160],
        work_s=round(float(m.get("work_s", 0) or 0)),
        norm_s=round(float(m.get("norm_s", 0) or 0)),
        loss_s=round(float(m.get("loss_s", 0) or 0)),
        unuseful_s=round(float(m.get("unuseful_s") or 0)),
        clock_jumps=len(m.get("clock_jumps") or []),
        audit=ti.get("audit_time_change_lines"),
        http_date_diff_s=ti.get("http_date_diff_s"),
        api_status=((api_meta or {}).get("ok") and "ok")
                   or (api_meta or {}).get("status") or "down",
        api_model=(api_meta or {}).get("model"),
        xp_norm=punishment.get("xp_norm"),
        xp_skip=punishment.get("xp_skip"),
        wiped=bool(wiped), hold=bool(wipe_hold))

    result = {"date": date_s, "verdict": verdict, "reason": reason,
              "ts": now_wall().isoformat(),
              "punishment": punishment,
              "api": ({"status": "ok",
                       "endpoint": api_meta.get("endpoint"),
                       "model": api_meta.get("model")}
                      if api_meta and api_meta.get("ok") else
                      {"status": (api_meta or {}).get("status", "down")})}
    vpath = os.path.join(JOURNAL_DIR, f"{date_s}.verdict.json")
    # v1.7.0 (ревью 3): атомарная запись (tmp + один os.replace) —
    # параллельный читатель не ловит файл наполовину записанным
    save_text(vpath, json.dumps(result, ensure_ascii=False, indent=1))

    # --- Запрос 2: разбор (с текстами страниц; приватность — см.
    # _pages_payload: send_page_text/page_text_exclude_domains).
    # v1.14.4 (баг-репорт №0): «паровозик» — после ответа на «Вердикт»
    # делаем паузу (60 с по умолчанию), чтобы не дёргать ИИ запросами
    # подряд; SKIP/NONE — пауза не нужна, запроса не будет
    analysis_text = None
    if analysis and verdict in ("PASS", "FAIL"):
        _gap = _train_gap_s()
        if _gap:
            print(f"Паровозик: пауза {_gap:.0f} с перед разбором наставника...")
            time.sleep(_gap)
        pages_payload = _pages_payload(conf, pages)
        analysis_text = api_chat(conf, [
            {"role": "system", "content": "Ты внимательный наставник."},
            {"role": "user", "content": ANALYSIS_PROMPT.format(
                metrics=json.dumps(
                    {k: m[k] for k in
                     ("work_s", "break_s", "loss_s", "loss_reasons",
                      "bash_commands", "git_commits", "files_changed")
                     if k in m}, ensure_ascii=False),
                pages=pages_payload, verdict=verdict, reason=reason)}],
            max_tokens=1600)

    # --- журнал дня: вердикт пишем и при analysis=False («Закрыть день»
    # без разбора) — v1.8.0-ревью: блок был только внутри if analysis_text.
    # При analysis=True и молчащем API md не создаём (как раньше): это
    # отдельный тест-контракт «разбор не дописан».
    mpath = os.path.join(JOURNAL_DIR, f"{date_s}.md")
    verdict_md = ""
    if verdict in ("PASS", "FAIL", "SKIP"):
        verdict_md = (
            "\n## Вердикт судьи\n\n"
            f"**{verdict}** — {reason}\n")
        if api_meta and api_meta.get("ok"):
            verdict_md += (f"- ИИ: {api_meta.get('model')} @ "
                           f"{api_meta.get('endpoint')}\n")
        elif api_meta and api_meta.get("status") not in ("skip", "none"):
            verdict_md += ("- ИИ: НЕ ДОСТУЧАЛСЯ (весь каскад API молчит — "
                           "запрос не отправился; см. API_инциденты.log)\n")
        if punishment.get("actions"):
            for a in punishment["actions"]:
                verdict_md += f"- {a}\n"
        if verdict == "FAIL":
            verdict_md += ("- Есть уважительная причина? Апелляция: "
                           "sudo hranitel appeal (квота на год)\n")
        if wipe_hold:
            verdict_md += (f"- ФИНАЛ ОТЛОЖЕН: XP на нуле, но окно "
                           f"апелляции открыто до "
                           f"{wipe_hold.get('expires', '')[:16].replace('T', ' ')}"
                           f" (sudo hranitel appeal)\n")
    existing_md = ""
    try:
        with open(mpath, encoding="utf-8") as f:
            existing_md = f.read()
    except OSError:
        pass
    if analysis_text:
        with open(mpath, "a", encoding="utf-8") as f:
            # защита от дубля при повторном вечере (report.build сохраняет хвост)
            if "## Вердикт судьи" not in existing_md:
                f.write(verdict_md)
            f.write("\n## Разбор наставника\n\n")
            f.write(analysis_text.strip() + "\n")
    elif not analysis and verdict_md and "## Вердикт судьи" not in existing_md:
        with open(mpath, "a", encoding="utf-8") as f:
            f.write(verdict_md)

    # --- финал при исчерпании XP / пропуске в строгом цикле (v1.2.3:
    # автоматический снос — как в v1.2.1 по замыслу владельца; обратимый
    # режим ограничений — только при HRANITEL_REAL_WIPE=0; year.termination)
    # v1.5.0 (П3): снос откладывается на окно апелляции — см. wipe_hold;
    # демон и вечер исполнят его, когда окно закроется без амнистии
    if wiped and not wipe_hold:
        try:
            info = punish.wipe_now(wiped_reason_text(punishment))
            result["wipe"] = info
            save_text(vpath, json.dumps(result, ensure_ascii=False, indent=1))
            mode = (info or {}).get("mode") or "restriction"
            try:
                mpath = os.path.join(JOURNAL_DIR, f"{date_s}.md")
                with open(mpath, "a", encoding="utf-8") as f:
                    if mode == "wipe":
                        f.write("\n**ОС УДАЛЕНА (реальный снос).**\n")
                    else:
                        f.write("\n**СИСТЕМА ЗАБЛОКИРОВАНА — обратимый режим "
                                "ограничений (автоудаление данных отключено, "
                                "v1.2.2).**\n")
            except OSError:
                pass
        except Exception as e:
            print("Финальное наказание не удалось:", e)
    elif wipe_hold:
        print("ВНИМАНИЕ: XP упал до 0, но снос ОТЛОЖЕН — открыто окно "
              f"апелляции до {wipe_hold.get('expires', '')[:16]}: "
              "sudo hranitel appeal")
    return result


def wiped_reason_text(wiped):
    """Человекочитаемая причина финала — для журнала и уведомления."""
    r = wiped.get("reason") if isinstance(wiped, dict) else str(wiped)
    return {
        "xp_norm": "полоска XP нормы упала до 0",
        "xp_skip": "полоска XP пропусков упала до 0 (4-й пропуск за год)",
        "strict_skip": "пропуск рабочего дня в строгом цикле "
                       "(начало года / после отпуска)",
    }.get(r, f"исчерпание XP: {r}")


def catch_up_analyses(conf=None, days=7):
    """Догон разборов: дни, когда API был недоступен и разбор не записался.

    Вердикт не пересматривается (он уже записан), наказания не
    применяются повторно — дописывается только «Разбор наставника».
    """
    conf = conf or load_conf()
    caught = 0
    today = today_utc_date()
    for back in range(1, days + 1):
        d = (today - timedelta(days=back)).strftime("%Y-%m-%d")
        mpath = os.path.join(JOURNAL_DIR, f"{d}.md")
        vpath = os.path.join(JOURNAL_DIR, f"{d}.verdict.json")
        jpath = os.path.join(JOURNAL_DIR, f"{d}.json")
        if not (os.path.exists(vpath) and os.path.exists(jpath)):
            continue
        # v1.8.0-ревью: подложенные учеником файлы не читаем
        if not (_trusted_file(vpath) and _trusted_file(jpath)):
            continue
        try:
            with open(mpath, encoding="utf-8") as f:
                md = f.read()
        except OSError:
            continue
        if "## Разбор наставника" in md:
            continue
        with open(jpath, encoding="utf-8") as f:
            data = json.load(f)
        m, pages = data["metrics"], data.get("pages", [])
        with open(vpath, encoding="utf-8") as f:
            v = json.load(f)
        verdict, reason = v.get("verdict"), v.get("reason", "")
        if verdict not in ("PASS", "FAIL"):
            continue
        pages_payload = _pages_payload(conf, pages)
        # v1.8.0-ревью: догон шёл без автомата защиты — 7 дней по
        # полному каскаду могли съесть вечер. Теперь с use_breaker.
        if _breaker_open():
            break
        text = api_chat(conf, [
            {"role": "system", "content": "Ты внимательный наставник."},
            {"role": "user", "content": ANALYSIS_PROMPT.format(
                metrics=json.dumps(
                    {k: m[k] for k in
                     ("work_s", "break_s", "loss_s", "loss_reasons",
                      "bash_commands", "git_commits", "files_changed")
                     if k in m}, ensure_ascii=False),
                pages=pages_payload, verdict=verdict, reason=reason)}],
            max_tokens=1600, use_breaker=True)
        if text:
            with open(mpath, "a", encoding="utf-8") as f:
                f.write("\n## Разбор наставника\n\n")
                f.write("(догнано позже: в тот день ИИ был недоступен)\n\n")
                f.write(text.strip() + "\n")
            caught += 1
            # v1.14.4 (баг-репорт №0): «паровозик» — пауза перед следующим
            # днём догона: не дёргаем ИИ запросами подряд (дни без
            # запроса паузу не копят)
            _gap = _train_gap_s()
            if _gap and back < days:
                time.sleep(_gap)
    return caught


if __name__ == "__main__":
    d = sys.argv[1] if len(sys.argv) > 1 else None
    only_verdict = "--no-analysis" in sys.argv
    r = judge(d, analysis=not only_verdict)
    if r:
        print(json.dumps(r, ensure_ascii=False, indent=1))
