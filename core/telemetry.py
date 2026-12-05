#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Телеметрия боевой работы (v1.8.0-r6).

Просьба владельца: «добавь сборку телеметрии в боевую работу —
полезно при сборке новых патчей видеть, что идёт не так, уже после
боевой работы».

Что это: ЛОКАЛЬНЫЙ append-only журнал событий — по одному факту на
строку JSONL. Пишут:
  демон Пульса   — заметные события дня (перевод часов, перезагрузка,
                   капчи, списание неполезного, битое состояние);
  судья         — вердикт дня и исход КАЖДОГО каскада API;
  вечер         — итог прогона (догнано дней, вердикт);
  doctor        — окружение (что живо, что пало).

Зачем: когда после недели-двух боевой работы собирается новый патч,
этот журнал показывает, ЧТО именно шло не так: сколько раз молчал
каскад API и с какой ошибкой, падал ли агент, были ли ложные
clock_jump, сколько капч заваливалось. По одному файлу видна вся
жизнь системы — без чтения разрозненных логов.

Пути (как в logs.py):
  основной  /var/lib/hranitel/telemetry/events.jsonl — root:root 755
  (пишут root-компоненты; читать может и ученик);
  резерв    ~/журнал/система/events.jsonl — если основной недоступен
  на запись (пользовательская служба).

Формат строки:
  {"ts": "2026-12-02T18:00:03+00:00", "v": "v1.8.0-r6",
   "kind": "verdict", ...}

kind: verdict | api_ok | api_down | api_breaker | clock_jump |
      boot_detected | captcha_shown | captcha_fail | captcha_ok |
      day_start | day_close | unuseful | state_corrupt_hold |
      evening_error | evening_done | doctor

Ротация: файл больше ROTATE_MB (2 МБ) сдвигается в .1 … .N
(KEEP штук) — без внешних зависимостей, как в logs.py.

Приватность: из сети — НИЧЕГО, журнал целиком локален. В строках —
только числа, вердикты, состояния служб и обрезанные до 240
символов тексты ошибок; тексты страниц и ключи API НЕ пишутся
никогда (поля с именами *key*/*token*/*secret* и значения вида
sk-… отбрасываются на уровне record). Наружу отдаётся ТОЛЬКО
руками: hranitel telemetry export.

Любая ошибка самого журнала глушится: телеметрия не ломает бой.

Ключевые структуры:
  BUILD — версия сборки, штампуется в каждую строку ("v");
  строка события — {"ts", "v", "kind", …поля}: имя поля ≤ 64
  символов, значение ≤ 240; kind — тип из списка выше;
  _DENY_NAME/_DENY_PREFIX — фильтр приватности на уровне record;
  read_events читает текущий файл + .1 в основном И резервном
  каталогах — пары недель для «что шло не так» достаточно.

Инварианты:
  - record() не поднимает ошибок (возвращает bool);
  - поля key/token/secret/password/passwd и значения sk-…, hf_…,
    ghp_…, xoxb- не пишутся НИКОГДА — защита от будущих патчей;
  - запись: основной путь → недоступен → резерв пользовательский;
  - журнал целиком локален; наружу — только export() вручную.
"""
import json
import os
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

BUILD = "v1.14.8"     # v1.14.8: баг-репорт 2026-12-05 №3 (доктор отличает «Pocket TTS грузит модель» от «не работает»; tts-test ждёт модель; CLI-доктор: «год не начат» — не ПАДА)
#                        автоустановка расширения (политика
#                        ExtensionInstallForcelist); v1.14.1: правки Р4
#                        (герметичность КЛАСС@exe) + Р5, документация
ROTATE_MB = 2.0
KEEP = 5
EVENTS_NAME = "events.jsonl"

_LOCK = threading.Lock()

# Приватность (v1.8.0-r6): поля с такими именами НЕ пишутся вообще,
# а строковые значения, похожие на ключи API (sk-…, hf_…), отбрасываются —
# даже если какой-то будущий патч по ошибке передаст их в телеметрию.
_DENY_NAME = ("key", "token", "secret", "password", "passwd")
_DENY_PREFIX = ("sk-", "sk_", "hf_", "ghp_", "xoxb-")


def _field_ok(name, value):
    """Можно ли писать поле: имя без key/token/secret/password и
    значение не с префикса ключа API."""
    lname = str(name).lower()
    if any(h in lname for h in _DENY_NAME):
        return False
    if isinstance(value, str) and value.startswith(_DENY_PREFIX):
        return False
    return True


def _primary_path():
    """Основной путь журнала: env (тесты) → /var/lib/hranitel/…."""
    env = os.environ.get("HRANITEL_TELEMETRY_DIR")
    if env:
        return os.path.join(env, EVENTS_NAME)
    try:
        import common
        return os.path.join(common.STATE_DIR, "telemetry", EVENTS_NAME)
    except Exception:
        return "/var/lib/hranitel/telemetry/events.jsonl"


def _fallback_path():
    """Резервный путь (пользовательский каталог, как agent.log)."""
    env = os.environ.get("HRANITEL_AGENT_LOG_DIR")
    if env:
        return os.path.join(env, EVENTS_NAME)
    try:
        from common import JOURNAL_DIR
        return os.path.join(JOURNAL_DIR, "система", EVENTS_NAME)
    except Exception:
        return None


def _write_path():
    """Путь для ЗАПИСИ: основной; недоступен — резерв; нет — None."""
    p = _primary_path()
    try:
        os.makedirs(os.path.dirname(p), exist_ok=True)
        if not os.access(os.path.dirname(p), os.W_OK):
            raise PermissionError(p)
        return p
    except OSError:
        fb = _fallback_path()
        if fb:
            try:
                os.makedirs(os.path.dirname(fb), exist_ok=True)
                return fb
            except OSError:
                pass
    return None


def events_path():
    """Путь журнала для показа: где реально лежат события."""
    p = _primary_path()
    if os.path.exists(p):
        return p
    fb = _fallback_path()
    if fb and os.path.exists(fb):
        return fb
    return p


def _clean(v):
    """Значение для записи: строки обрезаем, словари — в JSON."""
    if isinstance(v, str):
        return v[:240]
    if isinstance(v, (dict, list)):
        try:
            return json.dumps(v, ensure_ascii=False)[:240]
        except Exception:
            return None
    return v


def record(kind, **fields):
    """Дописать событие в журнал. Никогда не поднимает ошибок."""
    try:
        path = _write_path()
        if not path:
            return False
        ev = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S+00:00",
                                  time.gmtime()),
              "v": BUILD, "kind": str(kind)[:64]}
        for k, v in fields.items():
            if not _field_ok(k, v):
                continue          # ключи/секреты — не пишем НИКОГДА
            v = _clean(v)
            if v is not None:
                ev[str(k)[:64]] = v
        line = json.dumps(ev, ensure_ascii=False) + "\n"
        # ротация и запись под одним замком — целостность при потоках
        with _LOCK:
            _rotate(path)
            with open(path, "a", encoding="utf-8") as f:
                f.write(line)
        return True
    except Exception:
        return False


def _rotate(path):
    """Ротация по размеру: events.jsonl → .1 … .N (старейшая сносится)."""
    try:
        limit = ROTATE_MB * 1024 * 1024
        if not os.path.exists(path) or os.path.getsize(path) < limit:
            return
        for i in range(KEEP - 1, 0, -1):
            src, dst = f"{path}.{i}", f"{path}.{i + 1}"
            if os.path.exists(src):
                os.replace(src, dst)
        os.replace(path, f"{path}.1")
    except Exception:
        pass


# --------------------------------------------------------------- чтение

def _read_file(path, cutoff, out):
    """Читать JSONL-файл в out; пустые и битые строки и события
    старее cutoff пропускаются, ошибки чтения глушатся."""
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    ev = json.loads(line)
                except ValueError:
                    continue
                if cutoff is not None and str(ev.get("ts", "")) < cutoff:
                    continue
                out.append(ev)
    except OSError:
        pass


def read_events(days=None, limit=None):
    """События журнала (основной + резерв), отсечённые по времени.

    Читается текущий файл + .1 (свежая ротация) каждого каталога:
    для вопроса «что шло не так» последней пары недель этого
    хватает, полный дамп событий не тянется.
    """
    cutoff = None
    if days is not None:
        cutoff = time.strftime(
            "%Y-%m-%dT%H:%M:%S",
            time.gmtime(time.time() - days * 86400))
    out = []
    for base in (_primary_path(), _fallback_path()):
        if not base:
            continue
        for p in (base, f"{base}.1"):
            _read_file(p, cutoff, out)
    # файлы двух каталогов читаются раздельно — сводим по времени
    out.sort(key=lambda e: str(e.get("ts", "")))
    if limit is not None:
        out = out[-limit:]
    return out


def status(days=14):
    """Сводка по журналу: счётчики по kind, вердикты, API, объём."""
    evs = read_events(days=days)
    st = {"build": BUILD, "days": days, "events": len(evs),
          "path": events_path()}
    try:
        st["size_b"] = os.path.getsize(st["path"])
    except OSError:
        st["size_b"] = 0
    if evs:
        st["first_ts"] = evs[0].get("ts")
        st["last_ts"] = evs[-1].get("ts")
    counts = {}
    for e in evs:
        counts[e.get("kind", "?")] = counts.get(e.get("kind", "?"), 0) + 1
    st["counts"] = counts
    verdicts = [e for e in evs if e.get("kind") == "verdict"]
    st["verdicts"] = {}
    for e in verdicts:
        v = e.get("verdict", "?")
        st["verdicts"][v] = st["verdicts"].get(v, 0) + 1
    downs = [e for e in evs if e.get("kind") == "api_down"]
    st["api_down"] = len(downs)
    st["api_down_errors"] = [
        (e.get("errors") or [])[:3] for e in downs[-3:]]
    jumps = [e for e in evs if e.get("kind") == "clock_jump"]
    st["clock_jumps"] = len(jumps)
    st["last"] = evs[-5:]
    return st


def _is_wsl():
    """Запуск в WSL? env WSL_DISTRO_NAME или «microsoft» в /proc/version."""
    if os.environ.get("WSL_DISTRO_NAME"):
        return True
    try:
        with open("/proc/version", encoding="utf-8", errors="ignore") as f:
            return "microsoft" in f.read().lower()
    except OSError:
        return False


def export(dest=None, days=30, max_events=4000):
    """Собрать выгрузку для передачи с баг-репортом — один JSON.

    meta — версия/система; summary — сводка status(); events — сами
    события (свежие N). Файл создаётся в каталоге журнала ученика
    (или /tmp — если и он недоступен), наружу ничего не уходит.
    """
    evs = read_events(days=days, limit=max_events)
    meta = {"build": BUILD,
            "generated": time.strftime("%Y-%m-%dT%H:%M:%S+00:00",
                                       time.gmtime()),
            "wsl": _is_wsl(),
            "python": sys.version.split()[0],
            "events_in_export": len(evs)}
    try:
        import platform
        meta["kernel"] = platform.release()
    except Exception:
        pass
    try:
        from common import student_home
        meta["student_home"] = student_home()
    except Exception:
        pass
    bundle = {"meta": meta, "summary": status(days=days),
              "events": evs}
    if not dest:
        stamp = time.strftime("%Y%m%d", time.gmtime())
        try:
            from common import JOURNAL_DIR
            dest = os.path.join(JOURNAL_DIR,
                                f"hranitel-telemetry-{stamp}.json")
        except Exception:
            dest = f"/tmp/hranitel-telemetry-{stamp}.json"
    os.makedirs(os.path.dirname(dest) or ".", exist_ok=True)
    with open(dest, "w", encoding="utf-8") as f:
        json.dump(bundle, f, ensure_ascii=False, indent=1)
    return dest, len(evs)
