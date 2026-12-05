#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Тест нотаций Хранителя (v1.10.0, «жёсткий критик»).

Задание владельца (2026-12-02, «модуль — нотации»): предсказательная
система просигналила ПЕРВЫЙ раз за смену — активируется ИИ, ему уходит
всё то же, что ИИ-судье на вечерних вердиктах (по тем же API), а его
ответ — смачная нотация с матом и переходом на личность — зачитывается
роботизированной озвучкой прямо во время работы. 1 раз за смену,
в любом режиме, текст нигде не сохраняется.

Что проверяет суит:

  1. ПРОМТ: система и задача критика содержат обязательные части —
     роль жёсткого критика, осознанное согласие ученика (мат и
     унижения разрешены им самим), требование бить числами из данных,
     объём (v1.11.0 — НЕ ограничен), формат «чистый текст для
     синтезатора», подстановки {data}/{now_block}/{level}/{message}.
  2. ЧИСТКА ТЕКСТА: markdown/эмодзи/ёлочки вычищаются, длиннота НЕ
     режется (v1.11.0: без лимита длины), мусор → None;
     SSML-превращение (паузы после ! и ., чередование тона,
     экранирование &<>).
  3. КОНВЕЙЕР ОЗВУЧКИ на фальшивых espeak-ng/paplay/pactl:
     espeak зовётся с русским голосом и SSML; пик речи после
     нормализации ≤ −6 dBFS (безопасность слуха); paplay играет файл
     и временный wav СТИРАЕТСЯ; беззвучный штрафной день НЕ
     отменяется: речь обёрнута окном mute (0 до, 1 после), без
     наказания pactl не дёргается вовсе; нет espeak — мягкий отказ.
  4. ДАННЫЕ = ДАННЫЕ СУДЬИ: payload нотации и payload вечернего
     вердикта собираются одними сборщиками и совпадают по числам;
     живой блок «прямо сейчас» содержит момент, остаток суток и
     «не хватает».
  5. ЖИВОЙ ДЕМОН: первый сигнал предсказателя запускает нотацию;
     повторные сигналы (напоминания doom, смена уровня) — НЕТ;
     рестарт демона среди смены — НЕТ (факт переживает рестарт);
     сорвавшаяся попытка (API молчал) не сжигает шанс — следующий
     сигнал пробует снова, после услышанной — никогда; late_start
     (смена не начата) тоже будит критика; ШТРАФНОЙ день — нотация
     всё равно звучит (любой режим); predictor=off и notation=off —
     тишина.
  6. КОНЕЦ-В-КОНЕЦ БЕЗ УТЕЧЕК: живой демон + фальшивый ИИ (канареечный
     текст) + фальшивый espeak/paplay: нотация озвучена (ok=True,
     модель записана), а КАНАРЕЕЧНЫЙ ТЕКСТ не встречается ни в журнале
     Пульса, ни в логах, ни в журнале дня — текст нотации не
     сохраняется нигде (п.5 задания).

Запуск:  python3 tests/test_notation.py
"""
import importlib.util
import json
import math
import os
import shutil
import struct
import sys
import tempfile
import time
import wave
from datetime import datetime, timedelta, timezone

TMP = tempfile.mkdtemp(prefix="hranitel-notation-")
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
# ДО импорта core-модулей: sound.py берёт HRANITEL_PAPLAY/HRANITEL_PACTL
# из окружения в момент импорта; notation.py — HRANITEL_ESPEAK.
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
# фальшивый espeak-ng: пишет в stdout честный wav 22050/моно/16 бит
# с пиком ~0.95 (нормализация обязана его придавить). В журнал — ТОЛЬКО
# флаги вызова, НЕ текст: иначе тест на «текст нигде не сохраняется»
# ловил бы собственную писанину фальшивки
ESPEAK_BIN = os.path.join(TMP, "espeak-ng")
with open(ESPEAK_BIN, "w", encoding="utf-8") as f:
    f.write("#!/usr/bin/env python3\n"
            "import math, os, struct, sys\n"
            f"log = {ESPEAK_LOG!r}\n"
            "argv = sys.argv[1:]\n"
            "raw = sys.stdin.read() if '--stdin' in argv else ''\n"
            "def dig(a):\n"
            "    if len(a) < 40:\n"
            "        return a\n"
            "    if a.startswith('<speak>'):\n"
            "        return 'ssml:' + str(len(a))\n"
            "    return '<long>'\n"
            "parts = [dig(a) for a in argv]\n"
            "if raw.startswith('<speak>'):\n"
            "    parts.append('ssml:' + str(len(raw)))\n"
            "digest = ' '.join(parts)\n"
            "with open(log, 'a') as fh:\n"
            "    fh.write(digest + '\\n')\n"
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

import notation                                    # noqa: E402
import rules                                       # noqa: E402
from common import STATE_PATH, PULSE_LOG, save_json  # noqa: E402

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


def calls():
    try:
        with open(CALL_LOG, encoding="utf-8") as f:
            return [l.rstrip("\n") for l in f if l.strip()]
    except OSError:
        return []


def espeak_calls():
    try:
        with open(ESPEAK_LOG, encoding="utf-8") as f:
            return [l.rstrip("\n") for l in f if l.strip()]
    except OSError:
        return []


def pulse_events(etype=None, day=None):
    out = []
    try:
        with open(PULSE_LOG, encoding="utf-8") as f:
            for line in f:
                try:
                    ev = json.loads(line)
                except ValueError:
                    continue
                if etype and ev.get("type") != etype:
                    continue
                if day and not str(ev.get("wall", "")).startswith(day):
                    continue
                out.append(ev)
    except OSError:
        pass
    return out


def db(x):
    return 20 * math.log10(max(x, 1e-9))


# ============================================================ 1. промт
print("[1] Промт критика и чистка текста")

check("система: роль жёсткого критика-надзирателя",
      "критик" in notation.NOTATION_SYSTEM.lower())
check("система: согласие ученика на мат и унижения (осознанно)",
      "сам" in notation.NOTATION_SYSTEM.lower()
      and ("мат" in notation.NOTATION_SYSTEM.lower()
           or "унижени" in notation.NOTATION_SYSTEM.lower()))
for frag in ("{data}", "{now_block}", "{level}", "{message}"):
    check(f"задача: подстановка {frag}", frag in notation.NOTATION_TASK)
task_l = notation.NOTATION_TASK.lower()
check("задача: мат разрешён явно", "мат разрешён" in task_l)
check("задача: переход на личность обязателен",
      "переходи на личность" in task_l)
check("задача: бить числами из данных", "числ" in task_l and "данные" in task_l)
check("задача: чистый текст без Markdown/эмодзи",
      "без markdown" in task_l and "эмодзи" in task_l)
check("задача: объём НЕ ограничен (правка v1.11.0)",
      "не ограничен" in task_l and "60" not in task_l.split("не ограничен")[1][:120])
check("задача: финал — пинок «за работу»", "за работу" in task_l)
check("задача: границы — не то, что не выбирают, без физики",
      "не выбирает" in task_l and "не угрожай" in task_l)

md = ("# Заголовок\n**Ты** — *негодяй* и `бездельник`!\n"
      "- слил 2 часа на youtube.com\n"
      "Читать [вот это](https://example.com/x)! 😡🔥")
clean = notation.clean_text(md)
check("чистка: markdown вычищен",
      clean and "*" not in clean and "`" not in clean
      and "#" not in clean and "]((" not in clean, clean)
check("чистка: эмодзи убраны", clean and "😡" not in clean and "🔥" not in clean)
check("чистка: ссылка → текст", clean and "вот это" in clean
      and "example.com" not in clean)
check("чистка: ёлочки убраны, слова целы",
      (lambda c: c and "«" not in c and "»" not in c and "бездельник" in c)(
          notation.clean_text("Ты, «бездельник», опять?")))
check("чистка: пустота → None",
      notation.clean_text("") is None
      and notation.clean_text("**### 😡") is None)
long_text = ("Ты бездельник! " * 400).strip()   # ~5800 знаков — длиннота
cut = notation.clean_text(long_text)
check("чистка: длиннота НЕ режется (v1.11.0, без лимита)",
      cut and len(cut) >= len(long_text) - 5
      and cut.startswith("Ты бездельник! Ты бездельник")
      and "бездельник" in cut[-30:],
      f"{len(cut) if cut else 0} из {len(long_text)}")
check("v1.11.0: константы MAX_CHARS больше нет",
      not hasattr(notation, "MAX_CHARS"))
check("v1.11.0: таймаут синтеза растёт с длиной",
      notation.espeak_timeout(long_text) > notation.espeak_timeout("Коротко!"),
      f"{notation.espeak_timeout(long_text)} vs "
      f"{notation.espeak_timeout('Коротко!')}")
check("v1.11.0: таймаут синтеза не меньше минимума",
      notation.espeak_timeout("") >= 120)
ssml = notation.to_ssml("Первое предложение! Второе? Третье.")
check("SSML: обёрнуто в <speak> с просодией",
      ssml.startswith("<speak>") and ssml.endswith("</speak>")
      and "<prosody pitch=" in ssml, ssml[:80])
check("SSML: пауза после восклицания/вопроса длиннее, чем после точки",
      ssml.count('<break time="350ms"/>') == 2
      and '<break time="180ms"/>' in ssml, ssml)
check("SSML: чередование тона между фразами",
      ssml.count('pitch="+12%"') >= 1 and ssml.count('pitch="-6%"') >= 1)
check("SSML: экранирование & < >",
      "&amp;" in notation.to_ssml("А & Б < В > Г")
      and "<lt/>" not in notation.to_ssml("А & Б < В > Г"))
check("выключатель: по умолчанию вкл, off — выкл",
      notation.enabled({"notation": "on"}) and notation.enabled({})
      and not notation.enabled({"notation": "off"}))

# ==================================================== 2. конвейер озвучки
print("\n[2] Конвейер озвучки (фальшивые espeak-ng/paplay/pactl)")


def reset_logs():
    for p in (CALL_LOG, ESPEAK_LOG):
        try:
            os.remove(p)
        except OSError:
            pass
    for f_ in os.listdir(CAPTURE):
        try:
            os.unlink(os.path.join(CAPTURE, f_))
        except OSError:
            pass


def ban_on():
    save_json(STATE_PATH, {"sound_off_until": "2099-01-01T00:00:00+00:00",
                           "sound_off_reason": "fail 2026-12-01"})


def ban_off():
    save_json(STATE_PATH, {})


reset_logs(); ban_off()
ok, dur = notation.speak("Ты бездельник, и это слышно! Работай!")
check("speak: синтез и игра прошли", ok is True and dur >= 0.09, (ok, dur))
ec = espeak_calls()
check("espeak: русский голос и SSML-режим",
      bool(ec) and "-v" in ec[0] and "ru" in ec[0].split()
      and "-m" in ec[0] and "--stdout" in ec[0]
      and "ssml:" in ec[0], ec[:1])
check("espeak: тон/скорость заданы (суровый робот)",
      bool(ec) and "-p" in ec[0] and "-s" in ec[0])
check("paplay: файл речи проигран",
      any(l.startswith("PAPLAY") and "hranitel-notation-" in l
          for l in calls()), calls()[:2])
check("без наказания pactl НЕ дёргался (окно mute не нужно)",
      not any(l.startswith("PACTL") for l in calls()))
wav_path = os.path.join(CAPTURE, "last.wav")
peak_ok = False
try:
    with wave.open(wav_path) as w:
        raw = w.readframes(w.getnframes())
    x = struct.unpack(f"<{len(raw) // 2}h", raw)
    peak = max(abs(v) for v in x) / 32768.0
    peak_ok = peak <= notation.PEAK + 0.01
    check(f"безопасность: пик речи ≤ −2.5 dBFS после нормализации "
          f"(факт {db(peak):.1f} dBFS)", peak_ok)
except (OSError, wave.Error, struct.error) as e:
    check("безопасность: wav речи читается и придавлен", False, str(e))
leftovers = [f_ for f_ in os.listdir(tempfile.gettempdir())
             if f_.startswith("hranitel-notation-")
             and f_.endswith(".wav")
             and os.path.isfile(os.path.join(tempfile.gettempdir(), f_))]
check("временный wav речи СТЁРТ после игры (текст не живёт на диске)",
      not leftovers, leftovers[:3])

# --- беззвучный штрафной день: речь сквозь запрет, в окне mute
reset_logs(); ban_on()
ok2, _ = notation.speak("Даже штрафной день тебя не спасёт!")
rel = [l for l in calls() if "hranitel-notation-" in l or "set-sink-mute" in l]
check("речь при запрете: сыграна (любой режим)",
      ok2 is True and any(l.startswith("PAPLAY") for l in rel))
ok_order = (len(rel) >= 3
            and rel[0].endswith("set-sink-mute alsa_fake_output 0")
            and rel[1].startswith("PAPLAY")
            and rel[2].endswith("set-sink-mute alsa_fake_output 1"))
check("окно mute: размьют ДО речи, mute ПОСЛЕ (запрет не отменён)",
      ok_order, str(rel[:4]))
check("после речи выход снова заглушен",
      bool(calls()) and calls()[-1].endswith("set-sink-mute alsa_fake_output 1"))
ban_off()

# --- нет espeak — мягкий отказ, день не трогаем
old_espeak = notation.ESPEAK
notation.ESPEAK = os.path.join(TMP, "нет-такого-бинарника")
ok3, dur3 = notation.speak("Проверка отсутствия синтезатора")
notation.ESPEAK = old_espeak
check("нет espeak-ng: отказ без падения (ok=False)",
      ok3 is False and dur3 == 0.0)

# --- v1.11.0-ревью (P1): окно речи — координация с тиком и сигналами
import sound                                          # noqa: E402
reset_logs(); ban_on()
_seen = {}
_orig_paplay = sound._paplay


def _spy_paplay(path, timeout=15):
    _seen["held_during"] = sound.speech_active()
    _seen["mute_back_during"] = any(
        l.endswith("set-sink-mute alsa_fake_output 1") for l in calls())
    return _orig_paplay(path, timeout=timeout)


sound._paplay = _spy_paplay
try:
    okh, _ = notation.speak("Окно речи! Никто не смеет глушить!")
finally:
    sound._paplay = _orig_paplay
check("окно речи: держится ВСЮ игру и закрыто после",
      _seen.get("held_during") is True and not sound.speech_active(),
      str(_seen))
check("окно речи: выход не заглушен до конца речи",
      _seen.get("mute_back_during") is False)
check("окно речи: mute возвращён после речи (запрет жив)",
      bool(calls())
      and calls()[-1].endswith("set-sink-mute alsa_fake_output 1"))

# всплеск одноразового сигнала во время речи не трогает mute
reset_logs()
sound.speech_hold(True)
_dir = sound.Director(on_event=lambda *a, **k: None)
_dir.play_event("smena_pass")
ok_burst = wait_for(lambda: any(l.startswith("PAPLAY") for l in calls()))
check("всплеск во время речи: играет, mute НЕ трогает",
      ok_burst and not any("set-sink-mute" in l for l in calls()),
      calls()[:3])
sound.speech_hold(False)
_dir.stop_all()
ban_off()

# --- v1.11.0-ревью (P1): нормализация длинного wav — потоково (чанками)
_big = os.path.join(TMP, "big-notation.wav")
_sr = 22050
_total = int((1 << 18) * 2.5) + 7      # больше двух чанков + нечётный хвост
with wave.open(_big, "wb") as _w:
    _w.setnchannels(1); _w.setsampwidth(2); _w.setframerate(_sr)
    _fr = bytearray(b"\x00\x00" * _total)
    _fr[100:102] = struct.pack("<h", 30000)             # громкий пик
    _fr[(1 << 18) * 2 + 4:(1 << 18) * 2 + 6] = struct.pack("<h", -29000)
    _w.writeframes(bytes(_fr))
_dur_big = notation._normalize_peak(_big)
with wave.open(_big, "rb") as _w:
    _raw = _w.readframes(_w.getnframes())
_xs = struct.unpack(f"<{len(_raw) // 2}h", _raw)
_peak = max(abs(v) for v in _xs) / 32768.0
check("нормализация чанками: длинный wav придавлен до −6 dBFS",
      abs(_dur_big - _total / _sr) < 0.02
      and _peak <= notation.PEAK + 0.01,
      f"peak={_peak:.3f} dur={_dur_big:.2f} ожидалось {_total / _sr:.2f}")
check("нормализация чанками: .norm-хвоста не осталось",
      not os.path.exists(_big + ".norm"))
os.unlink(_big)

# --- v1.11.0-ревью (P2): без espeak-ng fire не сжигает запрос к ИИ
_old_espeak2 = notation.ESPEAK
notation.ESPEAK = os.path.join(TMP, "нет-такого-бинарника-2")
_api = {"n": 0}
_orig_ask = notation.ask_critic


def _sentinel_ask(*a, **k):
    _api["n"] += 1
    return None, {}


notation.ask_critic = _sentinel_ask
try:
    _res = notation.fire(level="risk", message="проверка раннего отказа",
                         live={})
finally:
    notation.ask_critic = _orig_ask
    notation.ESPEAK = _old_espeak2
check("нет espeak-ng: fire отказывает ДО запроса к ИИ (reason=espeak)",
      _res.get("reason") == "espeak" and _api["n"] == 0, str(_res))

# ==================================================== 3. данные = судье
print("\n[3] Данные нотации = данные вечернего судьи")

_spec = importlib.util.spec_from_file_location(
    "pulse_core", os.path.join(CORE, "pulse-core.py"))
pulse_core = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(pulse_core)
pulse_core.TEST_MONO = None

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

D0 = datetime(2026, 3, 2, tzinfo=timezone.utc)


def vset(dt):
    pulse_core.TEST_NOW = dt.isoformat()
    pulse_core.TEST_MONO = dt.timestamp()
    os.environ["HRANITEL_TEST_NOW"] = dt.isoformat()
    os.environ["HRANITEL_TEST_TODAY"] = dt.date().isoformat()


def at(h, m=0):
    return D0 + timedelta(hours=h, minutes=m)


# сцена для данных: день начат, 3 часа работы, предсказание doom
vset(at(9))
p1 = pulse_core.Pulse()
p1.tick()
p1.handle({"cmd": "start_day"})
vset(at(12))
p1.tick()
p1.handle({"cmd": "break"})
vset(at(20))
p1.tick()

import report                                    # noqa: E402
import judge                                     # noqa: E402
live = {"date": TODAY, "state": "break", "kind": "normal",
        "work_s_live": 3 * 3600, "unuseful_s": 0, "penalty": False,
        "remaining_s": 4 * 3600 - 60}
data_json, now_block = notation.build_payload(
    TODAY, "doom", "Норму сегодня закрыть уже не выйдет.", live,
    {"projects_dir": os.path.join(TMP, "home", "проекты")})
payload_n = json.loads(data_json)
rep = report.build(TODAY)
payload_v = judge._verdict_payload(rep["metrics"])
same_keys = [k for k in payload_v if k in payload_n]
check("payload: все поля вечернего вердикта на месте",
      len(same_keys) == len(payload_v)
      and set(payload_v) == set(payload_n),
      f"только у судьи: {set(payload_v) - set(payload_n)}")
check("payload: числа дня совпадают с вердиктными",
      payload_n["work_min"] == payload_v["work_min"]
      and payload_n["norm_min"] == payload_v["norm_min"]
      and payload_n["loss_min"] == payload_v["loss_min"]
      and payload_n["clean_work_min"] == payload_v["clean_work_min"],
      (payload_n["work_min"], payload_v["work_min"]))
check("payload: предупреждения предсказателя доходят критику",
      len(payload_n.get("predict_warnings") or []) >= 1)
check("payload: топ-домены/клавиши/команды — как у судьи",
      payload_n.get("top_domains") == payload_v.get("top_domains")
      and payload_n.get("bash_commands") == payload_v.get("bash_commands"))
check("живой блок: момент, «до полуночи», «не хватает»",
      "до полуночи" in now_block and "не хватает" in now_block
      and "чистой работы" in now_block, now_block)
check("живой блок: состояние смены названо", "перерыв" in now_block)

# ==================================================== 4. живой демон
print("\n[4] Живой демон: один раз за смену, рестарт, режимы")


def notation_events(day=None):
    return pulse_events("notation", day)


FIRE_CALLS = []


def fake_fire(level, message, live, conf):
    FIRE_CALLS.append({"level": level, "message": message, "live": dict(live)})
    return {"spoke": True, "reason": "ok", "model": "fake-critic",
            "chars": 84, "dur_s": 12.5}


notation.fire = fake_fire


def notation_ok_count(day=None):
    return sum(1 for e in notation_events(day) if e.get("ok"))


# --- 4.1 обычный день: первый сигнал → нотация, повторы → тишина
vset(at(13))
p2 = pulse_core.Pulse()
p2.tick()
vset(at(19))
p2.tick()                                     # первый doom — нотация!
check("первый сигнал предсказателя запустил нотацию",
      wait_for(lambda: len(FIRE_CALLS) == 1) and FIRE_CALLS[0]["level"] == "doom",
      len(FIRE_CALLS))
check("нотации передан сигнал и живые данные",
      "не выйдет" in FIRE_CALLS[0]["message"]
      and FIRE_CALLS[0]["live"].get("date") == TODAY
      and "remaining_s" in FIRE_CALLS[0]["live"])
check("событие notation записано (факт, без текста)",
      wait_for(lambda: notation_ok_count(TODAY) == 1))
for hour in (20, 21, 22, 23):
    vset(at(hour))
    p2.tick()
check("напоминания doom нотацию НЕ повторяют (1 раз за смену)",
      len(FIRE_CALLS) == 1 and notation_ok_count(TODAY) == 1,
      (len(FIRE_CALLS), notation_ok_count(TODAY)))
oks = [e for e in notation_events(TODAY) if e.get("ok")]
ev = oks[0] if oks else {}
check("событие notation: только метаданные (нет текста нотации)",
      bool(ev) and set(ev) & {"text", "message", "notation"} == set()
      and ev.get("model") == "fake-critic" and ev.get("level") == "doom",
      sorted(ev))

# --- 4.2 рестарт демона среди смены — второй нотации нет
vset(at(23, 30))
p3 = pulse_core.Pulse()
p3.tick()
check("рестарт демона: нотация не повторяется",
      len(FIRE_CALLS) == 1)
p3.handle({"cmd": "close_day"})

# --- 4.3 поздний старт: late_start будит критика ДО начала смены
TODAY2 = "2026-03-03"
os.environ["HRANITEL_TEST_TODAY"] = TODAY2
vset(datetime(2026, 3, 3, 17, tzinfo=timezone.utc))
p4 = pulse_core.Pulse()
p4.tick()
check("late_start (смена не начата) — нотация звучит («взбодриться»)",
      wait_for(lambda: len(FIRE_CALLS) == 2)
      and FIRE_CALLS[1]["level"] == "late_start",
      [f["level"] for f in FIRE_CALLS])
check("нотация late_start видит, что день НЕ начат",
      FIRE_CALLS[1]["live"].get("state") == "none")
vset(datetime(2026, 3, 3, 19, tzinfo=timezone.utc))
p4.tick()
check("повторный late_start — тишина (уже прозвучало)",
      len(FIRE_CALLS) == 2)

# --- 4.4 ШТРАФНОЙ день: нотация в любом режиме
TODAY3 = "2026-03-04"
os.environ["HRANITEL_TEST_TODAY"] = TODAY3
save_json(STATE_PATH, {
    "year_start": TODAY, "cycle_anchor": TODAY,
    "schedule": {"work_days": 4, "rest_days": 1},
    "loss_budget_minutes": 30, "xp_norm": 4.0, "xp_skip": 4.0,
    "skips_year": 0, "fails_year": 0, "worked_days_total": 0,
    "work_days_on_schedule": 0, "vacation_balance": 0,
    "vacation_days_taken": 0, "strict_work_days_left": 0,
    "penalty_work_days_left": 1, "penalty_active_date": TODAY3,
    "appeals_used": 0, "appeals_log": [],
})
vset(datetime(2026, 3, 4, 9, tzinfo=timezone.utc))
p5 = pulse_core.Pulse()
p5.tick()
check("штрафной день: демона поднял, привязка действует",
      p5.penalty_today() is True)
p5.handle({"cmd": "start_day"})
vset(datetime(2026, 3, 4, 12, tzinfo=timezone.utc))
p5.tick()
p5.handle({"cmd": "break"})     # работа заморожена на 3 ч — день обречён
vset(datetime(2026, 3, 4, 22, 30, tzinfo=timezone.utc))
p5.tick()
check("ШТРАФНОЙ день: нотация всё равно звучит (любой режим)",
      wait_for(lambda: len(FIRE_CALLS) == 3)
      and FIRE_CALLS[2]["live"].get("penalty") is True,
      [f["live"].get("penalty") for f in FIRE_CALLS])
check("критику назван штрафной день в данных",
      FIRE_CALLS[2]["live"].get("penalty") is True)

# --- 4.5 сорвавшаяся попытка не сжигает шанс, услышанная — закрывает день
TODAY4 = "2026-03-05"
os.environ["HRANITEL_TEST_TODAY"] = TODAY4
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
flaky = {"n": 0}


def flaky_fire(level, message, live, conf):
    flaky["n"] += 1
    spoke = flaky["n"] >= 2          # первая попытка сорвалась (API молчал)
    return {"spoke": spoke, "reason": "ok" if spoke else "api",
            "model": "fake-critic", "chars": 84, "dur_s": 12.5}


notation.fire = flaky_fire
# смена: 9:00 старт, перерыв с 12:00. Агент молчит — работа не
# зачитана (анти-обман v1.7.0), поэтому день обречён уже к вечеру
vset(datetime(2026, 3, 5, 9, tzinfo=timezone.utc))
p6 = pulse_core.Pulse()
p6.tick()
p6.handle({"cmd": "start_day"})
vset(datetime(2026, 3, 5, 12, tzinfo=timezone.utc))
p6.tick()
p6.handle({"cmd": "break"})
vset(datetime(2026, 3, 5, 18, 16, tzinfo=timezone.utc))
p6.tick()                             # doom — сигнал № 1 (попытка сорвётся)
check("первая (сорвавшаяся) попытка записана как ok=False",
      wait_for(lambda: flaky["n"] == 1
               and any(not e.get("ok") for e in notation_events(TODAY4))))
vset(datetime(2026, 3, 5, 19, 20, tzinfo=timezone.utc))
p6.tick()                             # напоминание doom (60+ мин) — сигнал № 2
check("следующий сигнал пробует снова (шанс не сгорел)",
      wait_for(lambda: flaky["n"] == 2))
check("услышанная нотация закрывает день нотаций",
      wait_for(lambda: notation_ok_count(TODAY4) == 1))
vset(datetime(2026, 3, 5, 20, 20, tzinfo=timezone.utc))
p6.tick()                             # ещё напоминание — сигналы идут
vset(datetime(2026, 3, 5, 21, 20, tzinfo=timezone.utc))
p6.tick()                             # …и ещё одно
check("после услышанной — больше никогда (в рамках смены)",
      flaky["n"] == 2)

# --- 4.6 выключатели: predictor=off и notation=off — тишина
TODAY5 = "2026-03-06"
os.environ["HRANITEL_TEST_TODAY"] = TODAY5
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
n_off = {"n": 0}


def counting_fire(level, message, live, conf):
    n_off["n"] += 1
    return {"spoke": True, "reason": "ok", "model": "x",
            "chars": 1, "dur_s": 1.0}


notation.fire = counting_fire
# 2026-03-07 — РАБОЧИЙ день цикла (6-е — выходной: там предсказатель
# молчит по определению, проверка была бы ложной)
with open(os.environ["HRANITEL_CONF"], "w", encoding="utf-8") as f:
    f.write("notation = off\n")
vset(datetime(2026, 3, 7, 22, tzinfo=timezone.utc))
p7 = pulse_core.Pulse()
p7.tick()
check("notation=off: нотации нет (предсказатель работает)",
      wait_for(lambda: pulse_events("predict", "2026-03-07"))
      and n_off["n"] == 0,
      n_off["n"])
with open(os.environ["HRANITEL_CONF"], "w", encoding="utf-8") as f:
    f.write("predictor = off\n")
vset(datetime(2026, 3, 8, 22, tzinfo=timezone.utc))
os.environ["HRANITEL_TEST_TODAY"] = "2026-03-08"
p8 = pulse_core.Pulse()
p8.tick()
check("predictor=off: ни сигналов, ни нотаций",
      n_off["n"] == 0 and not pulse_events("predict", "2026-03-08"))
with open(os.environ["HRANITEL_CONF"], "w", encoding="utf-8") as f:
    f.write("loss_budget_minutes = 30\nuser = testuser\n")

# ============================================ 5. конец-в-конец без утечек
print("\n[5] Конец-в-конец: живой конвейер и отсутствие сохранений")
CANARY = "КАНАРЕЕЧНЫЙТЕКСТНОТАЦИИ7812"
# reload возвращает НАСТОЯЩИЙ fire (его подменяли в [4]); модуль
# в sys.modules тот же объект — pulse_core видит восстановление.
# Затем подменяем только ИИ (ask_critic): дальше конвейер настоящий —
# данные судьи, чистка, espeak-синтез, paplay, окно mute.
import importlib                                   # noqa: E402
importlib.reload(notation)
assert notation.fire is not fake_fire and notation.fire is not flaky_fire
# v1.14.0: два запроса активации критика — нотация и отчёт в базы
# памяти; оба фейкуются (сеть в тестах запрещена). Сигнатура ask_critic
# выросла (memory), лямбда обязана её принимать.
notation.ask_critic = lambda conf, data, now_block, level, message, \
    memory="": (f"Ты бездельник! {CANARY} Работай, негодяй!",
               {"model": "critic-e2e"})
notation.ask_report = lambda conf, data_json, notation_text: (
    ["недоработал 3 часа до нормы", "слил 90 минут на youtube.com"],
    ["лень", "бегство от сложного"])

TODAY6 = "2026-03-09"          # рабочий день цикла (7–10 марта — работа)
os.environ["HRANITEL_TEST_TODAY"] = TODAY6
# ВАЖНО: бан-сброс раньше восстановления года — ban_off() пишет пустой
# state.json и иначе ЗАТИРАЛ бы year_start (день становился «до года»,
# предсказатель молчал, нотации не было — ловлено отладкой)
reset_logs(); ban_off()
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
vset(datetime(2026, 3, 9, 9, tzinfo=timezone.utc))
p9 = pulse_core.Pulse()
p9.tick()
p9.handle({"cmd": "start_day"})
vset(datetime(2026, 3, 9, 12, tzinfo=timezone.utc))
p9.tick()
p9.handle({"cmd": "break"})    # работа заморожена на 3 ч — вечер обречён
vset(datetime(2026, 3, 9, 22, 55, tzinfo=timezone.utc))
p9.tick()
check("e2e: нотация озвучена (ok=True, модель записана)",
      wait_for(lambda: any(e.get("ok") and e.get("model") == "critic-e2e"
                           for e in notation_events(TODAY6)), timeout=25),
      notation_events(TODAY6))
# v1.14.0: событие несёт ФАКТ пополнения баз памяти (без текста)
_ev6 = [e for e in notation_events(TODAY6) if e.get("ok")]
check("e2e: событие notation несёт mem_g/mem_d (2 косяка, 2 черты)",
      bool(_ev6) and _ev6[-1].get("mem_g") == 2
      and _ev6[-1].get("mem_d") == 2,
      {k: _ev6[-1].get(k) for k in ("mem_g", "mem_d")} if _ev6 else "нет")
import notation_memory as _nmem                   # noqa: E402
check("e2e: после услышанной нотации базы памяти наполнены",
      len(_nmem.load_entries(_nmem.GRUDGE_PATH)) == 2
      and len(_nmem.load_entries(_nmem.DARK_PATH)) == 2,
      (len(_nmem.load_entries(_nmem.GRUDGE_PATH)),
       len(_nmem.load_entries(_nmem.DARK_PATH))))
check("e2e: речь реально играла через paplay",
      any(l.startswith("PAPLAY") and "hranitel-notation-" in l
          for l in calls()), calls()[:3])
check("e2e: espeak получил SSML (метка в журнале флагов, без текста)",
      bool(espeak_calls()) and all("ssml:" in c for c in espeak_calls())
      and all(CANARY not in c for c in espeak_calls()),
      espeak_calls()[:1])
# канарейка не должна встречаться НИГДЕ на диске (кроме capture-копии wav,
# это бинарный артефакт фальшивого paplay, не системы)
leaks = []
for dp, dns, fns in os.walk(TMP):
    if os.path.basename(dp) == "capture":
        continue
    for fn in fns:
        p = os.path.join(dp, fn)
        try:
            with open(p, "rb") as fh:
                if CANARY.encode() in fh.read():
                    leaks.append(p)
        except OSError:
            pass
check("текст нотации НЕ сохраняется нигде (журнал, логи, состояние)",
      not leaks, leaks[:3])
check("e2e: событие notation без канарейки",
      all(CANARY not in json.dumps(e, ensure_ascii=False)
          for e in notation_events(TODAY6)))

# --- v1.11.0-ревью (P1): полночь в ЖИВОМ демоне возвращает шанс нотации
# (прежде флаг «уже прочитано» жил до рестарта службы: все дни после
# первого молчали). День 09-го закрыт автозакрытием, нить закончила.
wait_for(lambda: not p9._notation_busy)
TODAY7 = "2026-03-10"                            # тоже рабочий день цикла
vset(datetime(2026, 3, 10, 9, tzinfo=timezone.utc))
p9.tick()                                        # полночь: автозакрытие
check("rollover: новый день — шанс нотации вернулся (флаг сброшен)",
      p9._notation_spoken is False and p9.day["date"] == TODAY7,
      f"spoken={p9._notation_spoken} day={p9.day['date']}")
p9.handle({"cmd": "start_day"})
vset(datetime(2026, 3, 10, 12, tzinfo=timezone.utc))
p9.tick()
p9.handle({"cmd": "break"})       # работа заморожена — день обречён
vset(datetime(2026, 3, 10, 22, 55, tzinfo=timezone.utc))
p9.tick()
check("rollover: нотация НОВОГО дня озвучена (не потеряна до рестарта)",
      wait_for(lambda: any(e.get("ok") and e.get("model") == "critic-e2e"
                           for e in notation_events(TODAY7)), timeout=25),
      notation_events(TODAY7))
check("rollover: дедуп — одинаковый отчёт нового дня не дублирует записи",
      len(_nmem.load_entries(_nmem.GRUDGE_PATH)) == 2
      and len(_nmem.load_entries(_nmem.DARK_PATH)) == 2,
      (len(_nmem.load_entries(_nmem.GRUDGE_PATH)),
       len(_nmem.load_entries(_nmem.DARK_PATH))))

# --- Р2: речь началась в TODAY7, но дошла до конца ПОСЛЕ полуночи (D+1):
# запись в журнале имеет wall в D+1, но shift_date=TODAY7 — рестарт демона
# в D+1 НЕ должен отключать нотацию D+1.
TODAY8 = "2026-03-11"
os.environ["HRANITEL_TEST_TODAY"] = TODAY8
vset(datetime(2026, 3, 11, 0, 5, tzinfo=timezone.utc))
from common import append_event as _append_ev          # noqa: E402
_append_ev(PULSE_LOG, {"type": "notation", "wall": "2026-03-11T00:00:20+00:00",
                       "mono": 1.0, "level": "doom", "ok": True,
                       "shift_date": TODAY7, "reason": "", "model": "m",
                       "chars": 10, "dur_s": 1.0})
p10 = pulse_core.Pulse()
check("Р2 rollover+рестарт: нотация с shift_date=вчера не глушит новый день",
      p10._notation_spoken is False, str(p10._notation_spoken))

# --- Р2: бан включился ПОСЕРЕДИНЕ речи — по окончании речи звук глушится сразу
reset_logs(); ban_off()
_orig_pp = sound._paplay


def _mid_ban_paplay(path, timeout=15):
    ban_on()
    return _orig_pp(path, timeout=timeout)


sound._paplay = _mid_ban_paplay
try:
    notation.speak("Беззвучие включилось во время речи!")
finally:
    sound._paplay = _orig_pp
check("Р2 речь: бан, включённый посреди речи, глушит выход на выходе",
      bool(calls()) and calls()[-1].endswith("set-sink-mute alsa_fake_output 1"),
      str(calls()[-3:]))
ban_off()

# --- Р2: время в now_block идёт по местному поясу (tz из конфига), не UTC
with open(os.environ["HRANITEL_CONF"], "a", encoding="utf-8") as _cf:
    _cf.write("tz = Europe/Moscow\n")
_orig_nw = notation.now_wall
notation.now_wall = lambda: datetime(2026, 3, 11, 12, 0, tzinfo=timezone.utc)
try:
    _, _nb = notation.build_payload("2026-03-11", "risk", "m",
                                    {"state": "work"}, {"tz": "Europe/Moscow"})
finally:
    notation.now_wall = _orig_nw
check("Р2 now_block: местное время (Europe/Moscow 15:00 при 12:00 UTC)",
      "время 15:00;" in _nb, _nb)

shutil.rmtree(TMP, ignore_errors=True)
print("\n" + "=" * 60)
print(f"ИТОГО: {len(PASSED)} ОК, {len(FAILED)} ПАДА")
if FAILED:
    print("ПРОВАЛЕНЫ:")
    for f in FAILED:
        print(f"  - {f}")
    sys.exit(1)
print("ВСЕ ТЕСТЫ ПРОЙДЕНЫ")
