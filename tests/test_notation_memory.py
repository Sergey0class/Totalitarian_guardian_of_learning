#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Тест памяти ИИ-критика (v1.14.0, «смена тактики», этап 1).

Задание владельца (2026-12-03) — два модуля:
  МОДУЛЬ 1 — база злопамятства: после каждой активации критика,
  читающего нотации, он вместе с самой нотацией готовит отчёт о самых
  ярких косяках дня и сохраняет в базу; каждая следующая нотация
  строится на новых косяках (данные дня) и старых (база); первая
  нотация — база пуста, ничего не выдумывать; нового больше, чем
  старого; записи — лаконично.
  МОДУЛЬ 2 — карта тёмной личности: отдельная база, негативный
  личностный портрет, лаконично, контекст для новых нотаций.
  Кто НЕ использует базы: ИИ вечерних отчётов и ИИ апелляций (у них
  своя годовая история) — изоляция закреплена в разделе [7].

Что проверяет суит:

  1. БАЗЫ С НУЛЯ: файлов нет при старте, пустые базы → памятка
     «первая нотация, не выдумывать» (FIRST_NOTE, first=True).
  2. ЛАКОНИЧНОСТЬ: санитизация записей (одна строка, ≤160 символов,
     без пустых), потолки 7 косяков / 4 черты за нотацию.
  3. ЗАПИСЬ: remember пишет обе базы, дедуп по тексту, вытеснение
     старейших по потолку, дата = дата смены, битый JSON не падает.
  4. КОНТЕКСТ: history_block — обе секции с записями, даты у косяков,
     черты без дат, порядок старые→свежие, правило пропорции,
     срез в промт, одна непустая база — один блок.
  5. ПРОМТЫ И ЗАПРОСЫ: {memory} в NOTATION_TASK, память доходит до
     сообщений критика, REPORT_TASK (mistakes/personality, лимиты,
     «без мата», без выдумывания), _parse_report (чистый JSON,
     ```-ограждения, мусор вокруг, синонимы ключей, битое → ([],[])),
     ask_report по каскаду судьи и его мягкий сбой.
  6. КОНВЕЙЕР fire(): первая нотация (FIRST_NOTE в промте, записи в
     базах после успеха), вторая нотация (контекст + правило
     пропорции, без памятки), сбой TTS — базы не тронуты, пустой
     отчёт — mem_g/mem_d = 0, сбой ask_report — нотация цела,
     текст нотации НЕ попадает в базы (канарейка).
  7. ИЗОЛЯЦИЯ: judge/report/appeal/summary не читают базы критика;
     notation_memory импортирует только notation.py.
  8. ЖУРНАЛ ПУЛЬСА: событие notation несёт поля mem_g/mem_d (факт
     пополнения баз, без текста) — исходная сверка конвейера.

Запуск:  python3 tests/test_notation_memory.py — автономный офлайн-суит
(итог — в последней строке вывода).
"""
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

TMP = tempfile.mkdtemp(prefix="hranitel-notation-memory-")
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, ".."))
CORE = os.path.join(REPO, "core")
SOUNDS = os.path.join(REPO, "sounds")
TODAY = "2026-03-02"

os.environ.update({
    "HRANITEL_STATE_DIR": os.path.join(TMP, "state"),
    "HRANITEL_JOURNAL_DIR": os.path.join(TMP, "journal"),
    "HRANITEL_CONF": os.path.join(TMP, "hranitel.conf"),
    "HRANITEL_HOME": os.path.join(TMP, "home"),
    "HRANITEL_LOG_DIR": os.path.join(TMP, "logs"),
    "HRANITEL_AGENT_LOG_DIR": os.path.join(TMP, "logs"),
    "HRANITEL_DRY_RUN": "1",
    "HRANITEL_WIPE_DRY": "1",
    "HRANITEL_EMULATION": "1",
    "HRANITEL_CORE_DIR": CORE,
    "HRANITEL_TEST_TODAY": TODAY,
    "HRANITEL_SOUNDS_DIR": SOUNDS,
    "HRANITEL_SOCKET": os.path.join(TMP, "pulse.sock"),
    "HRANITEL_EVENING_BIN": "/bin/true",
})
for d in ("state", "journal", "home", "logs", "capture"):
    os.makedirs(os.path.join(TMP, d), exist_ok=True)
sys.path.insert(0, CORE)

with open(os.environ["HRANITEL_CONF"], "w", encoding="utf-8") as f:
    f.write("loss_budget_minutes = 30\nuser = testuser\n")

# --------------------------------------------------------------- фальшивки
# папlay/pactl/espeak — как в test_notation.py: конвейер озвучки
# настоящий, бинарники — фальшивые (в журнал флагов — только флаги)
CALL_LOG = os.path.join(TMP, "calls.log")
ESPEAK_LOG = os.path.join(TMP, "espeak.log")
CAPTURE = os.path.join(TMP, "capture")

PAPLAY_BIN = os.path.join(TMP, "paplay")
with open(PAPLAY_BIN, "w", encoding="utf-8") as f:
    f.write("#!/bin/bash\n"
            f"echo \"PAPLAY $*\" >> {CALL_LOG}\n"
            f"cp -f \"$1\" {CAPTURE}/last.wav 2>/dev/null\n"
            "exit 0\n")
PACTL_BIN = os.path.join(TMP, "pactl")
with open(PACTL_BIN, "w", encoding="utf-8") as f:
    f.write("#!/bin/bash\n"
            f"echo \"PACTL $*\" >> {CALL_LOG}\n"
            "if [[ \"$1 $2 $3\" == \"list short sinks\" ]]; then\n"
            "  printf '1\\talsa_fake_output\\tmodule\\ts16le\\tRUNNING\\n'\n"
            "fi\n"
            "exit 0\n")
ESPEAK_BIN = os.path.join(TMP, "espeak-ng")
with open(ESPEAK_BIN, "w", encoding="utf-8") as f:
    f.write("#!/usr/bin/env python3\n"
            "import math, struct, sys\n"
            "sr, n = 22050, 2205\n"
            "frames = b''.join(struct.pack('<h', int(31000.0 * math.sin("
            "2 * math.pi * 220.0 * i / sr))) for i in range(n))\n"
            "hdr = (b'RIFF' + struct.pack('<I', 36 + len(frames)) + b'WAVE"
            "fmt ' + struct.pack('<IHHIIHH', 16, 1, 1, sr, sr * 2, 2, 16)"
            " + b'data' + struct.pack('<I', len(frames)))\n"
            "sys.stdout.buffer.write(hdr + frames)\n")
for b in (PAPLAY_BIN, PACTL_BIN, ESPEAK_BIN):
    os.chmod(b, 0o755)
os.environ["HRANITEL_PAPLAY"] = PAPLAY_BIN
os.environ["HRANITEL_PACTL"] = PACTL_BIN
os.environ["HRANITEL_ESPEAK"] = ESPEAK_BIN

import notation                                   # noqa: E402
import notation_memory                            # noqa: E402
from common import STATE_PATH, save_json          # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, extra=""):
    if cond:
        PASSED.append(name)
        print(f"  ОК    {name}")
    else:
        FAILED.append(name)
        print(f"  ПАДА  {name}  {extra}")


def wait_for(cond, timeout=8.0, step=0.02):
    t0 = time.monotonic()
    while time.monotonic() - t0 < timeout:
        if cond():
            return True
        time.sleep(step)
    return cond()


# состояние года: build_payload требует цикл и правила
save_json(STATE_PATH, {
    "year_start": TODAY, "cycle_anchor": TODAY,
    "schedule": {"work_days": 4, "rest_days": 1},
    "loss_budget_minutes": 30, "xp_norm": 4.0, "xp_skip": 4.0,
    "skips_year": 0, "fails_year": 0, "worked_days_total": 0,
    "work_days_on_schedule": 0, "vacation_balance": 0,
    "vacation_days_taken": 0, "strict_work_days_left": 0,
    "penalty_work_days_left": 0, "penalty_active_date": None,
    "appeals_used": 0, "appeals_log": [],
})

LIVE = {"date": TODAY, "state": "work", "kind": "normal",
        "work_s_live": 2 * 3600, "unuseful_s": 0, "penalty": False,
        "remaining_s": 4 * 3600}
CONF = {"projects_dir": os.path.join(TMP, "home", "проекты")}

# ============================================== 1. базы с нуля
print("\n[1] Обе базы создаются с нуля (пока пусты — не выдумывать)")

check("файлов баз нет при старте (создаются с нуля)",
      not os.path.exists(notation_memory.GRUDGE_PATH)
      and not os.path.exists(notation_memory.DARK_PATH),
      notation_memory.GRUDGE_PATH)
check("пути баз — в защищённом STATE_DIR, рядом с state.json",
      os.path.dirname(notation_memory.GRUDGE_PATH)
      == os.path.dirname(STATE_PATH)
      and notation_memory.GRUDGE_PATH != notation_memory.DARK_PATH)
check("базы — два РАЗНЫХ файла (злопамятство ≠ карта личности)",
      os.path.basename(notation_memory.GRUDGE_PATH) == "notation_grudge.json"
      and os.path.basename(notation_memory.DARK_PATH) == "notation_dark.json")
check("пустые базы: load_entries → []",
      notation_memory.load_entries(notation_memory.GRUDGE_PATH) == []
      and notation_memory.load_entries(notation_memory.DARK_PATH) == [])
block, first = notation_memory.history_block()
check("пустые базы: история = памятка первой нотации, first=True",
      first is True and block == notation_memory.FIRST_NOTE)
check("памятка первой нотации: «первая» + «не выдумывать»",
      "ПЕРВАЯ нотация".lower() in notation_memory.FIRST_NOTE.lower()
      and "не выдумывай" in notation_memory.FIRST_NOTE.lower())
check("памятка запрещает прошлое и черты вне данных дня",
      "прошлом" in notation_memory.FIRST_NOTE.lower()
      and "личности" in notation_memory.FIRST_NOTE.lower())

# ============================================== 2. лаконичность
print("\n[2] Записи — лаконично (санитизация)")

s = notation_memory._sanitize(
    ["косяк один",
     "многострочный\nкосяк   с\nпереносами",
     "   ",
     None,
     "а" * 500,
     "x", "y", "z", "w", "q"], 7)
check("одна строка на запись: переносы строк схлопнуты",
      s[1] == "многострочный косяк с переносами", s[1])
check("пустые и None отброшены", all(x for x in s) and len(s) == 7)
check("длина ≤ ENTRY_MAX_LEN (160)",
      all(len(x) <= notation_memory.ENTRY_MAX_LEN for x in s)
      and len(s[2]) == notation_memory.ENTRY_MAX_LEN, len(s[2]))
check("потолок 7 косяков за нотацию соблюдён", len(s) == 7)
p = notation_memory._sanitize(["a", "b", "c", "d", "e"], 4)
check("потолок 4 черты за нотацию соблюдён", len(p) == 4)
check("не-список → пусто (строка-огрызок не роняет запись)",
      notation_memory._sanitize(None, 7) == []
      and notation_memory._sanitize(42, 7) == [])

# ============================================== 3. запись в базы
print("\n[3] remember(): запись, дедуп, потолки")

r = notation_memory.remember(
    ["недоработал 3 часа до нормы",
     "слил 90 минут на youtube.com"], ["лень"], TODAY)
check("первая запись: счётчики grudge=2, dark=1",
      r == {"grudge": 2, "dark": 1}, r)
g = notation_memory.load_entries(notation_memory.GRUDGE_PATH)
d = notation_memory.load_entries(notation_memory.DARK_PATH)
check("файлы обеих баз появились после первой нотации",
      os.path.exists(notation_memory.GRUDGE_PATH)
      and os.path.exists(notation_memory.DARK_PATH))
check("записи с датой смены", all(e["date"] == TODAY for e in g + d))
check("тексты записей целы",
      g[0]["text"] == "недоработал 3 часа до нормы"
      and d[0]["text"] == "лень")
r2 = notation_memory.remember(
    ["Недоработал 3 часа до нормы", "совсем новый косяк"],
    ["Лень"], TODAY)
check("дедуп: тот же косяк (регистр/пробелы) не дублируется",
      r2 == {"grudge": 1, "dark": 0}, r2)
g2 = notation_memory.load_entries(notation_memory.GRUDGE_PATH)
check("в базе злопамятства 3 записи (без дублей)",
      len(g2) == 3 and g2[-1]["text"] == "совсем новый косяк")

# потолок: старейшие вытесняются
_old_cap = notation_memory.MAX_GRUDGE_ENTRIES
notation_memory.MAX_GRUDGE_ENTRIES = 4
try:
    notation_memory.remember(["косяк-4"], [], "2026-03-03")
    notation_memory.remember(["косяк-5"], [], "2026-03-04")
    g3 = notation_memory.load_entries(notation_memory.GRUDGE_PATH)
finally:
    notation_memory.MAX_GRUDGE_ENTRIES = _old_cap
check("потолок базы: вытесняются СТАРЕЙШИЕ, свежие остаются",
      len(g3) == 4 and g3[-1]["text"] == "косяк-5"
      and g3[0]["text"] == "слил 90 минут на youtube.com",
      [e["text"] for e in g3])

# битый JSON — не ошибка: база «пуста», ничего не падает
with open(notation_memory.DARK_PATH, "w", encoding="utf-8") as f:
    f.write("{это не json")
check("битый файл базы → load_entries [] (память не роняет ничего)",
      notation_memory.load_entries(notation_memory.DARK_PATH) == [])
os.remove(notation_memory.DARK_PATH)

# ============================================== 4. контекст истории
print("\n[4] history_block(): контекст для следующей нотации")

# чистые базы с известным содержимым
save_json(notation_memory.GRUDGE_PATH, {"entries": [
    {"date": "2026-03-01", "text": "старый косяк"},
    {"date": "2026-03-02", "text": "свежий косяк"},
    {"date": "2026-03-03", "text": "новейший косяк"},
]})
save_json(notation_memory.DARK_PATH, {"entries": [
    {"date": "2026-03-01", "text": "лень"},
    {"date": "2026-03-02", "text": "бегство от сложного"},
]})
block, first = notation_memory.history_block()
check("непустые базы: first=False, текст не памятка",
      first is False and block != notation_memory.FIRST_NOTE)
check("секция базы злопамятства названа",
      "злопамятства" in block.lower())
check("косяки — С ДАТАМИ (видна повторяемость)",
      "2026-03-01: старый косяк" in block
      and "2026-03-03: новейший косяк" in block)
check("порядок косяков: от старых к свежим",
      block.index("старый косяк") < block.index("свежий косяк")
      < block.index("новейший косяк"))
check("секция карты тёмной личности названа",
      "тёмной личности" in block.lower())
check("черты личности — БЕЗ дат (портрет вне времени)",
      "- лень" in block and "- 2026" not in block.split(
          "тёмной личности")[1].split("Правило")[0])
check("правило пропорции: нового больше, чем старого",
      "БОЛЬШЕ" in notation_memory.RATIO_RULE
      and notation_memory.RATIO_RULE in block)
check("правило пропорции: базы — только фон",
      "фон" in notation_memory.RATIO_RULE.lower())
check("памятки первой нотации в контексте НЕТ",
      notation_memory.FIRST_NOTE not in block)

# срез в промт: только последние записи
_old_pg = notation_memory.PROMPT_GRUDGE
notation_memory.PROMPT_GRUDGE = 2
try:
    block2, _ = notation_memory.history_block()
finally:
    notation_memory.PROMPT_GRUDGE = _old_pg
check("в промт — свежий срез (PROMPT_GRUDGE последних)",
      "старый косяк" not in block2 and "новейший косяк" in block2)

# одна база пуста — работает блок одной секции
save_json(notation_memory.DARK_PATH, {"entries": []})
block3, first3 = notation_memory.history_block()
check("пустая карта личности — блок злопамятства всё равно собирается",
      first3 is False and "злопамятства" in block3.lower()
      and "тёмной личности" not in block3.lower())

# ============================================== 5. промты и запросы
print("\n[5] Промты: нотация с памятью, отчёт в базы")

check("NOTATION_TASK: подстановка {memory}",
      "{memory}" in notation.NOTATION_TASK)
check("NOTATION_TASK: прежние подстановки целы",
      all(f in notation.NOTATION_TASK
          for f in ("{data}", "{now_block}", "{level}", "{message}")))
rt = notation.REPORT_TASK
check("REPORT_TASK: обе базы названы (mistakes/personality)",
      '"mistakes"' in rt and '"personality"' in rt)
check("REPORT_TASK: границы 7/4",
      "до 7" in rt and "до 4" in rt)
check("REPORT_TASK: без мата (служебная база)",
      "без мата" in rt)
check("REPORT_TASK: ничего не выдумывать, пустой список допустим",
      "ничего не выдумывать" in rt and "пустой список" in rt)
check("REPORT_TASK: подстановки {data}/{notation}",
      "{data}" in rt and "{notation}" in rt)
check("REPORT_TASK: границы «не то, что не выбирает» переносятся",
      "не выбирает" in rt)

# --- ask_critic: память доходит до сообщений
import judge                                     # noqa: E402
CAPTURED = []


def _fake_cascade(conf, messages, max_tokens=600, **k):
    CAPTURED.append(messages)
    return "Нотация! Работай!", {"model": "fake"}


_orig_cascade = judge.api_chat_cascade
judge.api_chat_cascade = _fake_cascade
try:
    notation.ask_critic(CONF, "данные", "момент", "risk", "сигнал",
                        memory="ПАМЯТЬ-МАРКЕР-123")
    notation.ask_critic(CONF, "данные", "момент", "risk", "сигнал")
finally:
    judge.api_chat_cascade = _orig_cascade
check("ask_critic: память уходит в сообщение критика",
      "ПАМЯТЬ-МАРКЕР-123" in CAPTURED[0][1]["content"])
check("ask_critic: без памяти секция не пустует («—»)",
      "Память критика:\n—"
      in CAPTURED[1][1]["content"])
check("ask_critic: system-промт критика первый",
      CAPTURED[0][0]["role"] == "system"
      and CAPTURED[0][0]["content"] == notation.NOTATION_SYSTEM)

# --- _parse_report: модель отвечает по-всякому
good = ('{"mistakes": ["косяк а", "косяк б"], '
        '"personality": ["лень"]}')
m, p = notation._parse_report(good)
check("parse: чистый JSON",
      m == ["косяк а", "косяк б"] and p == ["лень"])
m, p = notation._parse_report("```json\n" + good + "\n```")
check("parse: ```json-ограждения сняты",
      m == ["косяк а", "косяк б"] and p == ["лень"])
m, p = notation._parse_report("Вот отчёт:\n" + good + "\nКонец.")
check("parse: мусор вокруг JSON вырезан",
      m == ["косяк а", "косяк б"] and p == ["лень"])
m, p = notation._parse_report('{"grudge": ["косяк"], "dark": ["лень"]}')
check("parse: синонимы ключей grudge/dark приняты",
      m == ["косяк"] and p == ["лень"])
m, p = notation._parse_report('{"mistakes": ["косяк"]}')
check("parse: отсутствующая личность → пусто",
      m == ["косяк"] and p is None)
for bad in ("", None, "вообще не JSON", '{"mistakes": [}', "[1,2]"):
    m, p = notation._parse_report(bad)
    if not (m in ([], None) and p in ([], None)):
        check(f"parse: битое «{bad}» → пусто", False, (m, p))
        break
else:
    check("parse: битое/пустое → ([], [])", True)

# --- ask_report: служебный запрос и мягкий сбой
CAPTURED.clear()


def _fake_cascade2(conf, messages, max_tokens=600, **k):
    CAPTURED.append((messages, max_tokens))
    return good, {"model": "fake"}


judge.api_chat_cascade = _fake_cascade2
try:
    m, p = notation.ask_report(CONF, "данные дня", "текст нотации")
finally:
    judge.api_chat_cascade = _orig_cascade
check("ask_report: возвращает распарсенные списки",
      m == ["косяк а", "косяк б"] and p == ["лень"])
check("ask_report: задачей уходит REPORT_TASK с данными и нотацией",
      CAPTURED[0][0][1]["content"] == notation.REPORT_TASK.format(
          data="данные дня", notation="текст нотации"))
check("ask_report: потолок вывода мал (служебный, не речь)",
      CAPTURED[0][1] <= 2000)


def _boom_cascade(conf, messages, max_tokens=600, **k):
    raise RuntimeError("сеть умерла")


judge.api_chat_cascade = _boom_cascade
try:
    m, p = notation.ask_report(CONF, "данные", "нотация")
    m2, _ = notation.ask_critic(CONF, "данные", "момент", "risk", "с")
finally:
    judge.api_chat_cascade = _orig_cascade
check("ask_report: сбой каскада → ([], []) без исключения",
      m == [] and p == [])

# ============================================== 6. конвейер fire()
print("\n[6] Конвейер fire(): память в бою")

# чистые базы: первая нотация. ВАЖНО: load_json умеет откатываться
# к .prev-копии (защита от обрыва записи) — чистим ОБА файла,
# иначе «пустая» база оживает из .prev
for path in (notation_memory.GRUDGE_PATH, notation_memory.DARK_PATH):
    for p in (path, path + ".prev"):
        if os.path.exists(p):
            os.remove(p)
CANARY = "КАНАРЕЕЧНЫЙТЕКСТНОТАЦИИ5512"
SEEN_MEMORY = []


def _critic_with_memory(conf, data, now_block, level, message, memory=""):
    SEEN_MEMORY.append(memory)
    return f"Ты бездельник! {CANARY} За работу!", {"model": "critic-mem"}


def _report_ok(conf, data_json, notation_text):
    return (["недоработал 2 часа до нормы",
             "слил 60 минут на youtube.com"],
            ["лень", "бегство от сложного"])


notation.ask_critic = _critic_with_memory
notation.ask_report = _report_ok
res = notation.fire(level="doom", message="норму не закрыть",
                    live=dict(LIVE), conf=CONF)
check("первая нотация озвучена (spoke=True)", res.get("spoke") is True,
      str(res))
check("первая нотация: критик получил памятку FIRST_NOTE",
      SEEN_MEMORY and SEEN_MEMORY[-1] == notation_memory.FIRST_NOTE,
      SEEN_MEMORY[-1][:80] if SEEN_MEMORY else "нет вызова")
check("mem_g/mem_d: 2 косяка и 2 черты легли в базы",
      res.get("mem_g") == 2 and res.get("mem_d") == 2, str(res))
g = notation_memory.load_entries(notation_memory.GRUDGE_PATH)
d = notation_memory.load_entries(notation_memory.DARK_PATH)
check("базы наполнены после первой нотации",
      len(g) == 2 and len(d) == 2)
check("даты записей = дата смены",
      all(e["date"] == TODAY for e in g + d))
blob = ""
for path in (notation_memory.GRUDGE_PATH, notation_memory.DARK_PATH):
    with open(path, encoding="utf-8") as f:
        blob += f.read()
check("текст нотации в базы НЕ попадает (канарейка)",
      CANARY not in blob)

# вторая нотация: базы уже накоплены — контекст вместо памятки;
# отчёт дня ДРУГОЙ (новые косяки/черты) — базы пополняются
SEEN_MEMORY.clear()
notation.ask_report = lambda conf, data, text: (
    ["опять слил полсмены на youtube.com"], ["прокрастинация"])
res2 = notation.fire(level="doom", message="норму не закрыть",
                     live=dict(LIVE, date="2026-03-03"), conf=CONF)
mem2 = SEEN_MEMORY[-1] if SEEN_MEMORY else ""
check("вторая нотация: памятки первой НЕТ",
      mem2 != notation_memory.FIRST_NOTE)
check("вторая нотация: контекст содержит записи баз",
      "недоработал 2 часа до нормы" in mem2 and "лень" in mem2, mem2[:120])
check("вторая нотация: правило пропорции в промте",
      notation_memory.RATIO_RULE in mem2)
check("вторая нотация: новые записи добавились (пополнение)",
      res2.get("mem_g") == 1 and res2.get("mem_d") == 1, str(res2))
g = notation_memory.load_entries(notation_memory.GRUDGE_PATH)
check("даты новых записей — новая смена",
      any(e["date"] == "2026-03-03" for e in g))

# сбой TTS: папlay падает → базы не тронуты
_before_g = notation_memory.load_entries(notation_memory.GRUDGE_PATH)
_before_d = notation_memory.load_entries(notation_memory.DARK_PATH)


def _paplay_fail(path, timeout=15):
    # v1.14.4: _paplay возвращает (ok, причина)
    return False, "stub: сбой проигрывания"


import sound                                    # noqa: E402
_orig_pp = sound._paplay
sound._paplay = _paplay_fail
try:
    res3 = notation.fire(level="doom", message="провал",
                         live=dict(LIVE, date="2026-03-04"), conf=CONF)
finally:
    sound._paplay = _orig_pp
check("сбой TTS: нотация не озвучена (spoke=False)",
      res3.get("spoke") is False and res3.get("reason") == "tts", str(res3))
check("сбой TTS: базы НЕ тронуты (попытка ничего не копит)",
      notation_memory.load_entries(notation_memory.GRUDGE_PATH)
      == _before_g
      and notation_memory.load_entries(notation_memory.DARK_PATH)
      == _before_d)
check("сбой TTS: mem_g/mem_d = 0",
      res3.get("mem_g") == 0 and res3.get("mem_d") == 0)

# пустой отчёт модели: нотация озвучена, базы не растут
notation.ask_report = lambda conf, data, text: ([], [])
res4 = notation.fire(level="doom", message="провал",
                     live=dict(LIVE, date="2026-03-05"), conf=CONF)
check("пустой отчёт: нотация озвучена, mem = 0/0",
      res4.get("spoke") is True and res4.get("mem_g") == 0
      and res4.get("mem_d") == 0, str(res4))

# сбой отчёта (исключение): нотация уже прозвучала — ничего не роняем
notation.ask_report = lambda conf, data, text: (_ for _ in ()).throw(
    RuntimeError("API отчёта умер"))
res5 = notation.fire(level="doom", message="провал",
                     live=dict(LIVE, date="2026-03-06"), conf=CONF)
check("сбой ask_report: нотация озвучена (spoke=True)",
      res5.get("spoke") is True, str(res5))
check("сбой ask_report: mem = 0/0, без исключения наружу",
      res5.get("mem_g") == 0 and res5.get("mem_d") == 0)

# ============================================== 7. изоляция
print("\n[7] Изоляция: базы — ТОЛЬКО у критика нотаций")

ISOLATED = ("judge.py", "report.py", "appeal.py", "summary.py",
            "predict.py", "year.py", "init_year.py")
leaks = []
for fn in ISOLATED:
    with open(os.path.join(CORE, fn), encoding="utf-8") as f:
        src = f.read()
    for needle in ("notation_memory", "notation_grudge", "notation_dark"):
        if needle in src:
            leaks.append(f"{fn}: {needle}")
check("судья/отчёты/апелляции/сводки не читают базы критика",
      not leaks, leaks)
importers = []
for fn in os.listdir(CORE):
    if not fn.endswith(".py"):
        continue
    with open(os.path.join(CORE, fn), encoding="utf-8") as f:
        src = f.read()
    if "notation_memory" in src and fn != "notation_memory.py":
        importers.append(fn)
check("notation_memory импортирует только notation.py",
      importers == ["notation.py"], importers)
with open(os.path.join(CORE, "notation_memory.py"), encoding="utf-8") as f:
    mem_src = f.read()
check("изоляция закреплена комментарием в модуле памяти",
      "НЕ использует" in mem_src and "апелляц" in mem_src)

# ============================================== 8. журнал Пульса
print("\n[8] Журнал Пульса: факт пополнения баз — без текста")

with open(os.path.join(CORE, "pulse-core.py"), encoding="utf-8") as f:
    pc_src = f.read()
check("pulse-core: событие notation несёт mem_g/mem_d",
      "mem_g=int(res.get(\"mem_g\", 0) or 0)" in pc_src
      and "mem_d=int(res.get(\"mem_d\", 0) or 0)" in pc_src)
check("pulse-core: комментарий факта обновлён (базы памяти v1.14.0)",
      "базы памяти" in pc_src)

# ============================================== итог
print("\n" + "=" * 60)
print(f"ИТОГО: {len(PASSED)} ОК, {len(FAILED)} ПАДА")
if FAILED:
    print("ПРОВАЛЕНЫ:")
    for f in FAILED:
        print(f"  - {f}")
    shutil.rmtree(TMP, ignore_errors=True)
    sys.exit(1)
print("ВСЕ ТЕСТЫ ПРОЙДЕНЫ")
shutil.rmtree(TMP, ignore_errors=True)
