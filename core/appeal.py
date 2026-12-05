# -*- coding: utf-8 -*-
"""Апелляции — проверка уважительной причины (П3, v1.5.0).

Правила (решение владельца):
  - квота на год: appeals_per_year (заводское 2); 0 = отключить;
  - апеллировать можно ТОЛЬКО проваленный день (FAIL); пропуск (SKIP)
    не апеллируется — для пропусков есть отпуск;
  - окно подачи: appeal_window_h часов после вечера провала;
  - судит ИИ: может ПРОСТИТЬ, а может ОТКАЗАТЬ — гарантии нет;
    отказ — легитимный исход, а не сбой, и записывается так же честно;
  - расхождение с числами допускается ТОЛЬКО с объяснением: судья
    видит метрики дня и признаки реальной работы (git-коммиты,
    команды, страницы документации) и объяснение ученика;
  - если API молчит — апелляция остаётся «на рассмотрении» и
    автоматически повторяется следующим вечером (квота не тратится
    дважды: она расходуется в момент ПОДАЧИ);
  - амнистия возвращает списанные XP, отменяет штрафной день и
    возвращает звук; зачётом день НЕ становится (отпуск не начисляется).

Отсрочка финала: провал, обнуливший полоску XP, НЕ сносит ОС сразу —
снос откладывается на окно апелляции (см. punish.wipe_hold): у ученика
есть шанс объясниться. Отклонение или молчание окна — снос исполняется.

v1.14.1 (Р4, документационный проход): карта данных и инварианты.

Данные:
  state["appeals_log"] — записи апелляций: {date, text, status
    (pending | accept | reject | expired), submitted_at, attempts,
    reason, decided_by, decided_at, note}; годовая история — сама
    по себе (журналы дней и вердикты), отдельного хранилища нет;
  state["appeals_used"] — израсходованная квота года (тратится
    в момент ПОДАЧИ, повторными попытками не расходуется);
  JOURNAL_DIR/<дата>.json — метрики дня: из них собирается payload
    судьи (работа, потери, git-коммиты, страницы, домены);
  JOURNAL_DIR/<дата>.verdict.json — вердикт вечера (апеллируется
    только FAIL); итог дописывается и в .md того же дня.

Инварианты:
  - все мутации state.json — под common.state_txn; запрос к ИИ —
    ВНЕ блокировки (десятки секунд), запись решения и амнистия —
    в транзакции, снос — после её закрытия;
  - квота расходуется один раз: can_appeal перепроверяется на свежем
    состоянии уже внутри транзакции подачи;
  - исход решает только ИИ: молчание каскада или нечитаемый ответ —
    НЕ отказ, а pending с повтором вечером (не вечно: 7 суток
    от подачи — expired).
"""
import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import logs
import rules as rules_mod
from common import (JOURNAL_DIR, load_conf, load_json, save_json,
                    save_text, SOCKET_PATH, STATE_PATH)
import punish

DRY_RUN = os.environ.get("HRANITEL_DRY_RUN") == "1"


def _now():
    """UTC-сейчас; HRANITEL_TEST_NOW подменяет время в тестах."""
    fake = os.environ.get("HRANITEL_TEST_NOW")
    if fake:
        return datetime.fromisoformat(fake)
    return datetime.now(timezone.utc)


def _state():
    """state.json целиком; strict=True — битый файл валит вызов, а не
    молча «обнуляет» квоту и историю апелляций."""
    return load_json(STATE_PATH, strict=True)


def _save(state):
    """Записать состояние атомарно (save_json); в коде модуля напрямую
    не вызывается — мутации идут через state_txn."""
    save_json(STATE_PATH, state)


def _d(s):
    """«YYYY-MM-DD» → date (даты журналов и состояния — строки)."""
    return datetime.strptime(s, "%Y-%m-%d").date()


def _pulse_sound(name, date_s):
    """v1.9.0: звуковой сигнал итога апелляции (решение владельца
    2026-12-02: удачный итог — приятное сочетание, неудачный —
    неприятное).

    Играет демон Пульса (у аудио один владелец — см. core/sound.py):
    посылаем ему сокет-команду sound. Сигнал желателен, но не
    критичен: Пульс недоступен (остановлен/рестарт) — тихо
    переживаем, вердикт апелляции важнее звука.
    v1.14.5 (баг-репорт №2, «недоделка»): демона нет (стенды
    апелляции, ручной прогон после остановки Пульса) — раньше звук
    молча пропускался вовсе. Теперь пробуем сыграть сигнал сами,
    напрямую через core/sound (окно mute — как у одноразовых
    сигналов: беззвучное наказание не глушит итог апелляции).
    """
    import socket as _sock
    import sound as sound_mod
    try:
        s = _sock.socket(_sock.AF_UNIX, _sock.SOCK_STREAM)
        s.settimeout(3)
        try:
            s.connect(SOCKET_PATH)
            s.sendall((json.dumps({"cmd": "sound", "name": name,
                                   "reason": f"appeal:{date_s}"})
                       + "\n").encode())
            try:
                s.recv(4096)
            except OSError:
                pass
        finally:
            s.close()
    except OSError as e:
        logs.dbg("punish", "appeal_sound_fallback", error=str(e)[:100],
                 hint="Пульс недоступен — играем напрямую")
        try:
            path = sound_mod.file_path(name)
            if path and os.path.isfile(path):
                held, _window = sound_mod._mute_acquire()
                try:
                    ok, _err = sound_mod._paplay(path, timeout=10)
                finally:
                    sound_mod._mute_release(held)
                if not ok:
                    logs.dbg("punish", "appeal_sound_skip",
                             error="прямой paplay не сыграл")
        except Exception as ex:                # звук не роняет апелляцию
            logs.dbg("punish", "appeal_sound_skip",
                     error=str(ex)[:100])


def verdict_of(date_s):
    """Вердикт дня из журнала (или None)."""
    vpath = os.path.join(JOURNAL_DIR, f"{date_s}.verdict.json")
    try:
        with open(vpath, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def appeals_log(state=None):
    """Список записей апелляций из состояния (нет поля — пусто)."""
    state = state if state is not None else _state()
    lg = state.get("appeals_log")
    if not isinstance(lg, list):
        lg = []
    return lg


def appeal_for(date_s, state=None):
    """Запись апелляции конкретного дня или None (день без апелляции)."""
    for a in appeals_log(state):
        if a.get("date") == date_s:
            return a
    return None


def can_appeal(date_s, now=None, state=None):
    """(ок, причина_отказа) — можно ли подать апелляцию на дату."""
    now = now or _now()
    state = state if state is not None else _state()
    ru = rules_mod.rules()
    # appeals_per_year = 0 — апелляции выключены правилами года
    if int(ru.get("appeals_per_year", 2)) <= 0:
        return False, "Апелляции отключены правилами года."
    # v1.8.2 (жалоба №3): до инициализации года апеллировать нечего —
    # кнопка в UI активна не была бы вовсе, но CLI/API должны говорить
    # то же самое (старые журналы прошлых установок не открывают окно).
    if not state.get("year_start"):
        return False, "Год не начат — апеллировать нечего (sudo hranitel init)."
    v = verdict_of(date_s)
    if not v or v.get("verdict") != "FAIL":
        return False, "Апеллировать можно только проваленный день (FAIL)."
    if appeal_for(date_s, state):
        return False, "Апелляция на этот день уже подана."
    # лимит appeals_per_year (заводское 2) — на ГОД, не на день;
    # тратится подачей — см. submit
    used = int(state.get("appeals_used", 0))
    if used >= int(ru.get("appeals_per_year", 2)):
        return False, (f"Квота апелляций исчерпана: "
                       f"{used} из {ru.get('appeals_per_year')}.")
    # окно: от вечера вердикта (или от конца самого дня)
    # база дедлайна по убыванию надёжности: ts вердикта →
    # 23:59:59 UTC того дня → сейчас (битая база не закроет окно)
    base = None
    ts = (v.get("ts") or "").strip()
    if ts:
        try:
            base = datetime.fromisoformat(ts)
            # v1.14.4: наивная метка (сторонний вердикт/стенд) — считаем
            # её UTC: сравнение с tz-aware now иначе падает TypeError
            if base.tzinfo is None:
                base = base.replace(tzinfo=timezone.utc)
        except ValueError:
            base = None
    if base is None:
        try:
            base = datetime.strptime(date_s + " 23:59:59",
                                     "%Y-%m-%d %H:%M:%S").replace(
                tzinfo=timezone.utc)
        except ValueError:
            base = now
    if now > base + timedelta(hours=float(ru.get("appeal_window_h", 24))):
        return False, (f"Окно апелляции закрыто "
                       f"({ru.get('appeal_window_h')} ч после вечера).")
    return True, ""


APPEAL_PROMPT = """Ты — апелляционный судья учебной системы самодисциплины.
Ученик провалил рабочий день по числам (норма не закрыта или потери
превысили бюджет). Теперь он просит прощения, ссылаясь на уважительную
причину. Твоя задача — проверить его слова ПО ДАННЫМ дня.

Правила проверки:
- если в данных видна реальная работа (git-коммиты, команды в
  терминале, страницы документации и учебных курсов, часы на таймере) —
  причина может быть принята;
- если данных нет или работа ничтожна — откажи, отказ легитимен;
- принять можно ТОЛЬКО при явном несоответствии: числа говорят
  «провал», а признаки работы говорят «он трудился» (авария, болезнь,
  сбой техники, пограничные минуты);
- расхождение с числами допускается только с объяснением.

Данные дня (числа уже посчитаны скриптом):
{data}

Объяснение ученика:
{text}

Ответь СТРОКОЙ JSON без Markdown:
{{"decision": "accept или reject", "reason": "одно-два предложения по-русски: почему"}}"""


def _appeal_payload(date_s):
    """Числа и признаки работы из отчёта дня."""
    jpath = os.path.join(JOURNAL_DIR, f"{date_s}.json")
    try:
        with open(jpath, encoding="utf-8") as f:
            data = json.load(f)
        m = data.get("metrics", {})
        return {
            "date": date_s,
            "work_min": round(m.get("work_s", 0) / 60),
            "norm_min": round(m.get("norm_s", 480) / 60),
            "loss_min": round(m.get("loss_s", 0) / 60),
            "loss_budget_min": round(m.get("loss_budget_s", 0) / 60),
            "bash_commands": m.get("bash_commands"),
            "ipython_commands": m.get("ipython_commands"),
            "git_commits": m.get("git_commits"),
            "files_changed": m.get("files_changed"),
            "pages_count": m.get("pages_count"),
            "keys_pressed": m.get("keys_pressed", 0),
            "top_domains": [
                {"domain": d.get("domain"), "min": round(d.get("seconds", 0) / 60)}
                for d in (m.get("top_domains") or [])[:10]],
            "predict_warnings": len(m.get("predicts") or []),
        }
    # журнала нет (день не закрыт / потерян) — честная заглушка:
    # судья увидит её в данных и учтёт в объяснении решения
    except (OSError, ValueError):
        return {"date": date_s, "note": "отчёт дня недоступен"}


def _extract_decision(text):
    """Достать {"decision": accept|reject, "reason": …} из ответа ИИ.

    Плоский JSON выуживается регэкспом (судьи любят обёртки и
    Markdown); нет JSON или чужой decision — None → pending.
    """
    if not text:
        return None
    m = re.search(r"\{[^{}]*\"decision\"[^{}]*\}", text, re.S)
    if not m:
        return None
    try:
        obj = json.loads(m.group(0))
        if str(obj.get("decision", "")).lower() in ("accept", "reject"):
            return {"decision": str(obj["decision"]).lower(),
                    "reason": obj.get("reason", "")}
    except ValueError:
        return None
    return None


def judge_appeal(date_s, conf=None, state=None):
    """Просить ИИ рассмотреть апелляцию. Возвращает статус записи.

    accept → амнистия применена; reject → отказ записан;
    pending → API молчит, повторим следующим вечером.
    Квота НЕ тратится здесь — она расходуется при подаче.
    v1.7.0 (баг №7 ревью 3): запрос к API — ВНЕ блокировки (длится
    десятки секунд), запись решения — под транзакцией state_txn;
    снос (отказ при нулевом XP) — после закрытия транзакции.
    """
    import judge as judge_mod
    import time as _time
    conf = conf or load_conf()
    state = state if state is not None else _state()
    a = appeal_for(date_s, state)
    if not a or a.get("status") != "pending":
        return a or {"status": "none"}
    t0 = _time.time()
    # каскад ИИ-судьи (judge.api_chat_cascade): липкая точка →
    # остальные apiN по порядку; апелляции идут БЕЗ breaker —
    # «следующего вечера» у них нет, каждая попытка честная
    resp, meta = judge_mod.api_chat_cascade(conf, [
        {"role": "system", "content": "Ты строгий, но справедливый "
                                      "апелляционный судья."},
        {"role": "user", "content": APPEAL_PROMPT.format(
            data=json.dumps(_appeal_payload(date_s), ensure_ascii=False,
                            indent=1),
            text=(a.get("text") or "")[:1000])}],
        max_tokens=1200)
    logs.log("judge", "info", "appeal_request",
             date=date_s, api_ok=bool(meta.get("ok")),
             latency_s=round(_time.time() - t0, 1))
    # локальный «отказ» не выдумываем: пустой или нечитаемый ответ —
    # это pending (повтор вечером), а не reject
    decision = _extract_decision(resp)
    if decision is None:
        # каскад молчит ИЛИ ответ не разобран — честно держим на
        # рассмотрении (мутация — под транзакцией, v1.7.0)
        from common import state_txn
        with state_txn() as st:
            a2 = appeal_for(date_s, st) or a
            a2["attempts"] = int(a2.get("attempts", 0)) + 1
            if meta.get("ok"):
                a2["last_note"] = ("судья ответил не по форме — "
                                   "повтор запроса")
            else:
                a2["last_note"] = "API молчит — повтор следующим вечером"
            _write_back_locked(st, a2)
            a = a2
        logs.log("judge", "warn", "appeal_pending", date=date_s,
                 note=a["last_note"])
        return a
    a["status"] = decision["decision"]
    a["reason"] = decision.get("reason", "")
    # кто решил: модель каскада; «локально» — редкая ветка, когда
    # решение разобрано, но каскад успехом его не считает (ok=False)
    a["decided_by"] = (meta.get("model") if meta.get("ok") else "локально")
    a["decided_at"] = _now().isoformat()
    need_wipe = False
    decided_here = False        # v1.9.0: звук — только СВЕЖЕМУ решению
    from common import state_txn
    with state_txn() as st:
        a2 = appeal_for(date_s, st) or a
        # v1.7.0 (гонка двух вечеров): автозакрытие в полночь и таймер
        # 23:30 (и ручной вечер) могут параллельно рассмотреть ОДНУ
        # апелляцию: оба прочитали «pending» до своего API-запроса.
        # Повторная проверка ВНУТРИ транзакции: если параллельный
        # процесс уже решил — его решение законно, амнистия НЕ
        # применяется второй раз (двойной возврат XP).
        if a2.get("status") not in (None, "pending"):
            a = a2
        else:
            decided_here = True
            a2.update({k: a[k] for k in ("status", "reason",
                                         "decided_by", "decided_at")})
            if decision["decision"] == "accept":
                _apply_amnesty(st, date_s, a2)
            else:
                # отказ: если финал был отложен на окно апелляции —
                # снос ПОСЛЕ закрытия транзакции (v1.7.0, баг №7)
                need_wipe = punish._appeal_rejected_locked(st, date_s)
            _write_back_locked(st, a2)
            a = a2
    if need_wipe:
        logs.log("punish", "err", "wipe_after_reject", date=date_s)
        punish.wipe_now(f"полоска XP нормы упала до 0; апелляция {date_s} "
                        f"отклонена")
    logs.log("punish", "info", "appeal_decided",
             date=date_s, status=a["status"], reason=a.get("reason", ""))
    # v1.9.0: сигнал итога — принял/отклонил (решение владельца);
    # pending/expired — без звука (исхода ещё нет / уже неактуален)
    if decided_here and a.get("status") in ("accept", "reject"):
        _pulse_sound("appeal_ok" if a["status"] == "accept"
                     else "appeal_reject", date_s)
    _append_to_journal(date_s, a)
    return a


def _write_back_locked(state, a):
    """Записать/обновить апелляцию в состоянии — БЕЗ записи на диск.

    Вызывается внутри транзакции (v1.7.0, баг №7 ревью 3):
    персистентностью владеет владелец state_txn.
    """
    lg = state.get("appeals_log")
    if not isinstance(lg, list):
        lg = []
    # замена по дате: запись дня одна; нет её — дописываем в конец
    # (порядок журнала = хронология подач)
    out, found = [], False
    for x in lg:
        if x.get("date") == a.get("date"):
            out.append(a)
            found = True
        else:
            out.append(x)
    if not found:
        out.append(a)          # новая апелляция, а не замена
    state["appeals_log"] = out


def _write_back(state, a):
    """Записать/обновить апелляцию (совместимая обёртка с записью)."""
    from common import state_txn
    with state_txn() as st:
        _write_back_locked(st, a)


def _apply_amnesty(state, date_s, a):
    """Амнистия: вернуть XP (фактическое списание), отменить штрафной
    день, вернуть звук, снять отложенный финал. Зачётом день не
    становится: отпуск за него не начисляется.

    v1.7.0 (ревью 3) — границы амнистии по принадлежности наказания:
      - звук возвращается ТОЛЬКО если беззвучие наложено за ЭТОТ день
        (дата есть в sound_off_reason) — раньше амнистия понедельника
        снимала беззвучие, наложенное вторником;
      - штрафной день снимается, только если он ПРИНАДЛЕЖИТ этому дню
        (penalty_for_date) — чужой (более поздний) штраф остаётся;
      - возвращаемый XP не выше стартовой полоски правил года.
    """
    ru = rules_mod.rules()
    detail = (state.get("punish_detail") or {}).get(date_s) or {}
    xp_delta = detail.get("xp_delta")
    if xp_delta is None:
        # страховка: пересчитать по лестнице из фактических ЧИСТЫХ часов
        # v1.8.0-ревью: списание идёт по work_s − unuseful_s, а не по
        # «таймеру» — иначе амнистия возвращает больше, чем списано.
        import daylog
        day = daylog.replay_day(date_s, close_open=True)
        clean = max(0.0, day.get("work_s", 0) - day.get("unuseful_s", 0))
        pct = rules_mod.ladder_percent(clean)
        xp_delta = -round(rules_mod.rules()["xp_fail"] * pct / 100.0, 2)
    # полоска ДО списания: из деталей дня; при их отсутствии —
    # реконструкция «было» из «стало» (текущая + |списание|)
    xp_before = float(detail.get("xp_before",
                                 float(state.get("xp_norm", 0))
                                 + abs(float(xp_delta))))
    # фактическое списание: при клампе полоски в 0 оно меньше номинала
    actual = round(xp_before - max(0.0, round(xp_before
                                              + float(xp_delta), 2)), 2)
    # v1.7.0: потолок — стартовая полоска правил года
    ceiling = float(ru.get("xp_norm_start", 4.0))
    state["xp_norm"] = round(min(ceiling, float(state.get("xp_norm", 0))
                                  + actual), 2)
    # откат наказания FAIL: счётчик провалов года −1; полоску ПРОПУСКОВ
    # амнистия не трогает — день был FAIL, не SKIP (списание — только xp_norm)
    state["fails_year"] = max(0, int(state.get("fails_year", 1)) - 1)
    # v1.7.0: штрафной день — только если он принадлежит этому дню
    # (в старых состояниях метки нет — трактуем как принадлежащий)
    if state.get("penalty_for_date", date_s) == date_s:
        pdate = state.get("penalty_active_date")
        if pdate == date_s:
            a["note"] = ("штрафной день снят посреди дня; потери, "
                         "начисленные до снятия, остались в журнале дня")
        state["penalty_active_date"] = None
        state["penalty_work_days_left"] = 0
        state.pop("penalty_for_date", None)
    else:
        a["note"] = ("штрафной день НЕ снят: он принадлежит другому дню "
                     "(более поздний провал)")
    # v1.7.0: звук — только если беззвучие наложено за ЭТОТ день
    if date_s in (state.get("sound_off_reason") or ""):
        state.pop("sound_off_until", None)
        state.pop("sound_asserted", None)
        state.pop("sound_off_reason", None)
    elif not a.get("note"):
        a["note"] = "беззвучие не тронуто: оно наложено за другой день"
    # отложенный финал этого дня снят (чужой — остаётся)
    hold = state.get("wipe_hold") or {}
    if hold.get("date") == date_s:
        state.pop("wipe_hold", None)


def _append_to_journal(date_s, a):
    """Дописать исход апелляции в журнал дня."""
    try:
        os.makedirs(JOURNAL_DIR, exist_ok=True)
        mpath = os.path.join(JOURNAL_DIR, f"{date_s}.md")
        with open(mpath, "a", encoding="utf-8") as f:
            f.write("\n## Апелляция\n\n")
            word = ("ПРОЩЕНО" if a.get("status") == "accept" else "ОТКЛОНЕНО")
            f.write(f"**{word}** — {a.get('reason', '')}\n")
            f.write(f"- Объяснение: {(a.get('text') or '')[:300]}\n")
            if a.get("status") == "accept":
                f.write("- Возвращены списанные XP, штрафной день отменён, "
                        "звук восстановлен.\n")
        vpath = os.path.join(JOURNAL_DIR, f"{date_s}.verdict.json")
        if os.path.exists(vpath):
            with open(vpath, encoding="utf-8") as f:
                v = json.load(f)
            v["appeal"] = {"status": a.get("status"),
                           "reason": a.get("reason", ""),
                           "decided_by": a.get("decided_by")}
            # v1.8.0-ревью: атомарная замена — параллельный читатель
            # (сводка/UI) не ловит наполовину записанный JSON.
            save_text(vpath, json.dumps(v, ensure_ascii=False, indent=1))
    except OSError:
        pass


def submit(date_s, text, now=None, conf=None):
    """Подать апелляцию (квота тратится здесь) и сразу просить судью.

    v1.7.0 (баг №7 ревью 3): трата квоты — под транзакцией с перепроверкой
    на свежем состоянии (две параллельные подачи не съедят одну квоту).
    """
    from common import state_txn
    now = now or _now()
    state = _state()
    ok, err = can_appeal(date_s, now, state)
    if not ok:
        return {"ok": False, "error": err}
    text = (text or "").strip()
    if len(text) < 10:
        return {"ok": False,
                "error": "Объяснение должно быть содержательным "
                         "(хотя бы 10 символов)."}
    a = {"date": date_s, "text": text[:1000], "status": "pending",
         "submitted_at": now.isoformat(), "attempts": 0}
    with state_txn() as st:
        ok2, err2 = can_appeal(date_s, now, st)   # свежая перепроверка
        if not ok2:
            return {"ok": False, "error": err2}
        # квота тратится здесь и один раз: повторные суды (judge_appeal,
        # retry_pending) её больше не трогают
        st["appeals_used"] = int(st.get("appeals_used", 0)) + 1
        _write_back_locked(st, a)
        used = st["appeals_used"]
    logs.log("punish", "info", "appeal_submitted",
             date=date_s, quota_used=used)
    a = judge_appeal(date_s, conf=conf)
    return {"ok": True, "appeal": a,
            "quota_left": max(0, rules_mod.rules()["appeals_per_year"]
                              - int(load_json(STATE_PATH).get("appeals_used", 0)))}


def retry_pending(conf=None, now=None):
    """Повторить рассмотрение зависших апелляций (вызывает вечер)."""
    now = now or _now()
    state = _state()
    out = []
    for a in appeals_log(state):
        if a.get("status") != "pending":
            continue
        # догоняются только «подвисшие»: API молчал или судья ответил
        # не по форме (попытки копятся в judge_appeal)
        # не рассматриваем вечно: окно подачи давно закрылось + 7 суток
        try:
            sub = datetime.fromisoformat(a.get("submitted_at", ""))
            # дедлайн — 7 суток от ПОДАЧИ (submitted_at), а не от конца
            # окна; истёк — expired, потраченная квота не вернётся
            if now > sub + timedelta(days=7):
                a["status"] = "expired"
                a["reason"] = "API так и не ответил за неделю — окно закрыто"
                _write_back(state, a)
                continue
        except ValueError:
            pass
        # полноценный суд: и амнистия, и отказ с возможным сносом
        out.append(judge_appeal(a["date"], conf=conf))
    return out
