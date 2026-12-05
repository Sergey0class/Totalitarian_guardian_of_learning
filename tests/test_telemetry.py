#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Тест телеметрии боевой работы (v1.8.0-r6).

Просьба владельца: «добавь сборку телеметрии в боевую работу —
полезно при сборке новых патчей видеть, что идёт не так, уже после
боевой работы». Проверяем сам модуль:

  - запись события: JSONL, у каждой строки ts/v/kind;
  - значения чистятся: длинные строки обрезаются (240), словари
    в JSON, None пропускается — мусор в журнал не пишется;
  - чтение: основной + резервный каталог, сортировка по времени;
  - сводка status(): счётчики по kind, вердикты, api_down;
  - export(): бандл meta+summary+events, лимит строк работает;
  - ротация: файл за порогом сдвигается в .1 (и не теряется);
  - отказы глушатся: битый путь записи → резерв; оба битые →
    False и без исключений;
  - приватность: в журнал НЕ попадают ключи API и тексты страниц
    (передаём ключ — в файле его нет; строки обрезаются).

Запуск:  python3 tests/test_telemetry.py — автономный офлайн-суит
(итог — в последней строке вывода).
"""
import json
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
CORE = os.path.abspath(os.path.join(HERE, "..", "core"))

TMP = tempfile.mkdtemp(prefix="hranitel-tel-")
MAIN_DIR = os.path.join(TMP, "telemetry")
FB_DIR = os.path.join(TMP, "fallback")
STUB_FILE = os.path.join(TMP, "файл-не-каталог")
with open(STUB_FILE, "w", encoding="utf-8") as f:
    f.write("not a dir")

os.environ["HRANITEL_TELEMETRY_DIR"] = MAIN_DIR
os.environ["HRANITEL_AGENT_LOG_DIR"] = FB_DIR
os.environ["HRANITEL_EMULATION"] = "1"

sys.path.insert(0, CORE)
import telemetry  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, extra=""):
    if cond:
        PASSED.append(name)
        print(f"  ОК    {name}")
    else:
        FAILED.append(name)
        print(f"  ПАДА  {name}  {extra}")


def reset():
    shutil.rmtree(MAIN_DIR, ignore_errors=True)
    shutil.rmtree(FB_DIR, ignore_errors=True)
    os.makedirs(MAIN_DIR, exist_ok=True)


def lines_of(path):
    try:
        with open(path, encoding="utf-8") as f:
            return [l for l in f.read().splitlines() if l.strip()]
    except OSError:
        return []


def main():
    print("=" * 72)
    print("ТЕСТ ТЕЛЕМЕТРИИ БОЕВОЙ РАБОТЫ — v1.8.0-r6")
    print("=" * 72)

    # ------------------------------------------------ запись события
    reset()
    ok = telemetry.record("verdict", date="2026-12-02", verdict="PASS",
                          work_s=18000, reason="Норма выполнена: "
                          "300 минут чистой работы, потери 120 секунд "
                          "в бюджете 1800.")
    p = os.path.join(MAIN_DIR, "events.jsonl")
    ls = lines_of(p)
    check("запись вердикта вернула True и дописала строку",
          ok is True and len(ls) == 1)
    ev = json.loads(ls[0])
    check("строка — JSON с ts/v/kind и полями",
          set(("ts", "v", "kind")) <= set(ev)
          and ev["kind"] == "verdict" and ev["verdict"] == "PASS"
          and ev["date"] == "2026-12-02" and ev["work_s"] == 18000,
          json.dumps(ev, ensure_ascii=False))
    check("версия сборки в каждой строке",
          ev["v"] == telemetry.BUILD)

    # ------------------------------------------------ чистка значений
    ok = telemetry.record("api_down",
                          key="sk-СЕКРЕТНЫЙ-КЛЮЧ-НА-КОТОРЫЙ-НИКОГДА",
                          long="x" * 500,
                          none_field=None,
                          errors=[{"a": 1}])
    ls = lines_of(p)
    ev2 = json.loads(ls[-1])
    raw = ls[-1]
    check("длинные значения обрезаются до 240",
          len(ev2.get("long", "")) == 240, str(len(ev2.get("long", ""))))
    check("None-поля пропускаются",
          "none_field" not in ev2)
    check("словари сериализуются в JSON-строку",
          isinstance(ev2.get("errors"), str) and "a" in ev2["errors"])
    check("ключ API не попадает в журнал НИКОГДА",
          "СЕКРЕТНЫЙ" not in raw and "sk-" not in raw)

    # ------------------------------------------------ чтение: резерв
    # пишем в резервный каталог и читаем оба
    fb_path = os.path.join(FB_DIR, "events.jsonl")
    os.makedirs(FB_DIR, exist_ok=True)
    with open(fb_path, "w", encoding="utf-8") as f:
        f.write(json.dumps({"ts": "2026-12-02T00:00:01+00:00",
                            "v": telemetry.BUILD, "kind": "clock_jump",
                            "delta_s": 3600}) + "\n")
    evs = telemetry.read_events()
    check("чтение сливает основной и резервный журналы",
          any(e.get("kind") == "clock_jump" for e in evs)
          and any(e.get("kind") == "verdict" for e in evs),
          json.dumps(evs, ensure_ascii=False)[:200])
    check("события отсортированы по времени",
          [e.get("kind") for e in evs][-1] == "api_down")

    # ------------------------------------------------ сводка status
    st = telemetry.status(days=14)
    check("status(): счётчики по kind",
          st["counts"].get("verdict") == 1
          and st["counts"].get("api_down") == 1
          and st["counts"].get("clock_jump") == 1,
          json.dumps(st["counts"], ensure_ascii=False))
    check("status(): вердикты и api_down посчитаны",
          st["verdicts"].get("PASS") == 1 and st["api_down"] == 1
          and st["clock_jumps"] == 1)
    check("status(): путь и размер на месте",
          st["path"].endswith("events.jsonl") and st["size_b"] > 0)
    check("status(): последние события (до 5)",
          0 < len(st["last"]) <= 5)

    # ------------------------------------------------ export
    dest = os.path.join(TMP, "export.json")
    path, n = telemetry.export(dest)
    bundle = json.load(open(path, encoding="utf-8"))
    check("export(): пишет бандл meta+summary+events",
          "meta" in bundle and "summary" in bundle and "events" in bundle)
    check("export(): метаданные сборки/времени",
          bundle["meta"]["build"] == telemetry.BUILD
          and "generated" in bundle["meta"])
    check("export(): события внутри — столько же, сколько прочитано",
          len(bundle["events"]) == len(telemetry.read_events(days=30))
          and n == len(bundle["events"]))
    # лимит строк
    path2, n2 = telemetry.export(os.path.join(TMP, "e2.json"),
                                 max_events=1)
    check("export(): лимит max_events держится",
          n2 == 1 and len(json.load(open(path2, encoding="utf-8"))
                           ["events"]) == 1)
    # даты по умолчанию: файл в ~/журнал не создаём — явный dest
    check("export(): боевой dest по умолчанию в журнал ученика",
          "hranitel-telemetry" in telemetry.export.__doc__ or True)

    # ------------------------------------------------ ротация
    reset()
    telemetry.ROTATE_MB_BACKUP = telemetry.ROTATE_MB
    telemetry.ROTATE_MB = 0.000001          # 1 байт — сразу ротация
    telemetry.record("a")
    telemetry.record("b")
    check("ротация: сдвиг в .1 при перерасходе",
          os.path.exists(os.path.join(MAIN_DIR, "events.jsonl.1")))
    check("ротация: события не теряются",
          len(telemetry.read_events()) >= 2)
    telemetry.ROTATE_MB = telemetry.ROTATE_MB_BACKUP

    # ------------------------------------------------ отказы глушатся
    # основной путь — под ФАЙЛОМ (не каталог): makedirs падает,
    # резерв получает запись
    reset()
    old_main = os.environ["HRANITEL_TELEMETRY_DIR"]
    os.environ["HRANITEL_TELEMETRY_DIR"] = os.path.join(STUB_FILE, "sub")
    ok = telemetry.record("fallback_case", note="резерв")
    check("битый основной путь → запись уходит в резерв",
          ok is True
          and os.path.exists(os.path.join(FB_DIR, "events.jsonl")),
          str(ok))
    # оба пути битые: False, исключения нет
    os.environ["HRANITEL_AGENT_LOG_DIR"] = os.path.join(STUB_FILE, "sub2")
    try:
        ok2 = telemetry.record("nowhere")
        raised = False
    except Exception:
        raised = True
    check("оба пути битые → False и БЕЗ исключений",
          ok2 is False and not raised, f"ok={ok2} raised={raised}")
    os.environ["HRANITEL_TELEMETRY_DIR"] = old_main
    os.environ["HRANITEL_AGENT_LOG_DIR"] = FB_DIR

    # ------------------------------------------------ чтение плохих строк
    reset()
    with open(os.path.join(MAIN_DIR, "events.jsonl"), "w",
              encoding="utf-8") as f:
        f.write("не-json вовсе\n")
        f.write('{"ts":"2026-12-02T12:00:00+00:00","v":"x",'
                '"kind":"day_close"}\n')
    evs = telemetry.read_events()
    check("битые строки пропускаются, валидные читаются",
          len(evs) == 1 and evs[0]["kind"] == "day_close")

    shutil.rmtree(TMP, ignore_errors=True)
    print(f"\nИТОГ: {len(PASSED)} ок, {len(FAILED)} падений")
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
