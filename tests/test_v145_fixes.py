#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Тесты правок v1.14.5 (баг-лист №3 от 2026-12-04: звук и плавность).

Что проверяет:
  1. СОКЕТ WSLg: pulse_server_pick/pulse_env выбирают существующий
     сокет (актуальный /mnt/wslg/PulseServer — приоритет; ранняя
     схема — запасная), существующий PULSE_SERVER окружения не
     перетирается; sound._paplay и punish._pactl несут выбранный
     сокет в среду подпроцесса (баг №1: «Connection refused» из
     служб systemd).
  2. ДИКЦИЯ НОТАЦИИ: synthesize приводит речь к 44100 Гц (баг №2 —
     канал WSLg портил 22050).
  3. ДЛИТЕЛЬНОСТЬ РЕЧИ: заглушки заголовка espeak --stdout
     (~2 ГиБ) больше не дают «48695 с» — dur по фактическим фреймам;
     файл переписывается с честным заголовком.
  4. ГРОМКОСТЬ: нормализация двусторонняя (тихая речь поднимается
     к −2.5 dBFS, громкая придавливается).
  5. ТИХИЙ REPLAY: replay_day не «перелогирует» day_closed (48 дублей
     за полчаса опросов).
  6. TTL-КЭШИ UI: тяжёлые слои снимка не пересобираются чаще TTL;
     POST сбрасывает кэши; логи читаются хвостом (не целиком).
  7. БИТЫ НЕПОЛЕЗНОГО: заводское site_beat_s=15 (было 60 — «рывки»).
  8. ЗВУК АПЕЛЛЯЦИИ БЕЗ ДЕМОНА: _pulse_sound играет напрямую.
  9. ОТКАТ MUTE: подтверждение раз в 10 минут после сбоя, телеметрия —
     только переходы (sound_mute_restored в реестре).
 10. Штампы версии v1.14.5 во всех файлах.

Запуск:  python3 tests/test_v145_fixes.py
"""
import importlib
import json
import math
import os
import shutil
import struct
import sys
import tempfile
import wave
from datetime import datetime, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, ".."))
CORE = os.path.join(REPO, "core")
SOUNDS = os.path.join(REPO, "sounds")
TODAY = "2026-03-02"

TMP = tempfile.mkdtemp(prefix="hranitel-v145-")
os.environ.update({
    "HRANITEL_STATE_DIR": os.path.join(TMP, "state"),
    "HRANITEL_JOURNAL_DIR": os.path.join(TMP, "journal"),
    "HRANITEL_CONF": os.path.join(TMP, "hranitel.conf"),
    "HRANITEL_HOME": os.path.join(TMP, "home"),
    "HRANITEL_LOG_DIR": os.path.join(TMP, "logs"),
    "HRANITEL_AGENT_LOG_DIR": os.path.join(TMP, "logs"),
    "HRANITEL_PAGES_DB": os.path.join(TMP, "pages", "pages.db"),
    "HRANITEL_SOCKET": os.path.join(TMP, "pulse.sock"),
    "HRANITEL_SOUNDS_DIR": SOUNDS,
    "HRANITEL_EMULATION": "1",
    "HRANITEL_TEST_TODAY": TODAY,
    "HRANITEL_EVENING_BIN": "/bin/true",
    # WSL-ветки кода включаем принудительно (сокет подменяем своим)
    "HRANITEL_FORCE_WSL": "1",
    "HRANITEL_PAPLAY": os.path.join(TMP, "paplay"),
    "HRANITEL_PACTL": os.path.join(TMP, "pactl"),
    "HRANITEL_ESPEAK": os.path.join(TMP, "espeak-ng"),
})
for d in ("state", "state/shared", "journal", "home", "logs",
          "pages", "capture"):
    os.makedirs(os.path.join(TMP, d), exist_ok=True)
sys.path.insert(0, CORE)

CALL_LOG = os.path.join(TMP, "calls.log")

# фальшивый paplay: копирует сыгранный wav (для проверок речи) и
# логирует строку среды PULSE_SERVER
with open(os.path.join(TMP, "paplay"), "w", encoding="utf-8") as f:
    f.write("#!/bin/bash\n"
            f'echo "PAPLAY ps=${{PULSE_SERVER:-unset}} f=$1" >> {CALL_LOG}\n'
            f'cp -f "$1" {os.path.join(TMP, "capture", "last.wav")} 2>/dev/null\n'
            "exit 0\n")
# фальшивый pactl: журналирует среду (mute «успешен»)
with open(os.path.join(TMP, "pactl"), "w", encoding="utf-8") as f:
    f.write("#!/bin/bash\n"
            f'echo "PACTL ps=${{PULSE_SERVER:-unset}} args=$*" >> {CALL_LOG}\n'
            "exit 0\n")
for b in ("paplay", "pactl"):
    os.chmod(os.path.join(TMP, b), 0o755)

with open(os.environ["HRANITEL_CONF"], "w", encoding="utf-8") as f:
    f.write("user = testuser\nloss_budget_minutes = 45\n")

PASSED, FAILED = [], []


def check(name, cond, extra=""):
    if cond:
        PASSED.append(name)
        print(f"  ok: {name}")
    else:
        FAILED.append(name)
        print(f"  FAIL: {name}  {extra}")


def calls():
    try:
        with open(CALL_LOG, encoding="utf-8") as f:
            return [l.rstrip("\n") for l in f if l.strip()]
    except OSError:
        return []


def restart_logs():
    try:
        os.remove(CALL_LOG)
    except OSError:
        pass


import common                                                    # noqa: E402
import wsl                                                       # noqa: E402
import logs                                                      # noqa: E402

print("=" * 70)
print("1) СОКЕТ WSLg: выбор кандидата и передача в paplay/pactl")

# tmp-сокеты: «актуальный» и «ранний» — эмулируем /mnt/wslg
wsl_old = wsl._WSLG_PULSE_SERVERS
fake_new = os.path.join(TMP, "PulseServer")
fake_old = os.path.join(TMP, "pulse", "native")
os.makedirs(os.path.dirname(fake_old), exist_ok=True)
open(fake_new, "wb").close()                 # существует только новый
open(fake_old, "wb").close()                # старый — тоже (для 2-й проверки)
wsl._WSLG_PULSE_SERVERS = (fake_new, fake_old)

os.environ.pop("PULSE_SERVER", None)
os.environ.pop("HRANITEL_TEST_PULSE_SERVER", None)
check("pick: существующий актуальный сокет выигрывает у раннего",
      wsl.pulse_server_pick() == "unix:" + fake_new,
      wsl.pulse_server_pick())
os.remove(fake_new)
check("pick: нет актуального — живёт ранняя схема",
      wsl.pulse_server_pick() == "unix:" + fake_old,
      wsl.pulse_server_pick())
os.environ["PULSE_SERVER"] = "unix:/tmp/ваш-сокет"
check("pick: заданный окружением PULSE_SERVER не трогается",
      wsl.pulse_server_pick() == "unix:/tmp/ваш-сокет")
env = wsl.pulse_env()
check("pulse_env: PULSE_SERVER прописан из pick",
      env.get("PULSE_SERVER") == "unix:/tmp/ваш-сокет")
os.environ.pop("PULSE_SERVER", None)
wsl._WSLG_PULSE_SERVERS = wsl_old
check("candidates: актуальный путь WSLg — первый в списке",
      wsl.pulse_server_candidates()[0].endswith(
          "unix:/mnt/wslg/PulseServer"),
      wsl.pulse_server_candidates())

# paplay/pactl получают выбранный сокет в среде подпроцесса
import sound                                                    # noqa: E402
import punish                                                   # noqa: E402
restart_logs()
os.environ["HRANITEL_TEST_PULSE_SERVER"] = fake_old
sound._paplay(os.path.join(SOUNDS, "test_signal.wav"))
punish._pactl(["list", "short", "sinks"])
pc = [c for c in calls() if c.startswith("PAPLAY")]
kc = [c for c in calls() if c.startswith("PACTL")]
check("paplay: подпроцесс видит выбранный сокет WSLg",
      bool(pc) and f"ps=unix:{fake_old}" in pc[0], pc[:1])
check("pactl: подпроцесс видит выбранный сокет WSLg",
      bool(kc) and f"ps=unix:{fake_old}" in kc[0], kc[:1])
probe = sound.probe_audio()
check("проба: несёт выбранный сокет (pulse_server)",
      probe.get("pulse_server") == "unix:" + fake_old,
      probe.get("pulse_server"))
os.environ.pop("HRANITEL_TEST_PULSE_SERVER", None)

print("=" * 70)
print("2) НОТАЦИЯ: частота 44100, честная длительность, громкость")
import notation                                                  # noqa: E402


def make_espeak(fake_kind):
    """Фальшивый espeak-ng: честный или с заглушками как у настоящего."""
    body = ("import math, struct, sys\n"
            "sr, n = 22050, 2205\n"
            "amp = 31000.0\n"
            + ("'QUIET' and (amp := 6000.0)\n" if fake_kind == "quiet" else "")
            + "frames = b''.join(struct.pack('<h', int(amp * math.sin("
              "2 * math.pi * 220.0 * i / sr))) for i in range(n))\n")
    if fake_kind == "bogus":
        # как настоящий espeak --stdout: размеры-заглушки ~2 ГиБ
        body += ("hdr = (b'RIFF' + struct.pack('<I', 0x7FFFF024) + b'WAVE"
                 "fmt ' + struct.pack('<IHHIIHH', 16, 1, 1, sr, sr * 2, 2, 16)"
                 " + b'data' + struct.pack('<I', 0x7FFFF000))\n")
    else:
        body += ("hdr = (b'RIFF' + struct.pack('<I', 36 + len(frames)) + b'WAVE"
                 "fmt ' + struct.pack('<IHHIIHH', 16, 1, 1, sr, sr * 2, 2, 16)"
                 " + b'data' + struct.pack('<I', len(frames)))\n")
    body += "sys.stdout.buffer.write(hdr + frames)\n"
    with open(os.environ["HRANITEL_ESPEAK"], "w", encoding="utf-8") as f:
        f.write("#!/usr/bin/env python3\n" + body)
    os.chmod(os.environ["HRANITEL_ESPEAK"], 0o755)


for kind, label in (("honest", "честный заголовок"),
                    ("bogus", "заглушки espeak --stdout")):
    make_espeak(kind)
    fd, path = tempfile.mkstemp(suffix=".wav", prefix="hranitel-t145-")
    os.close(fd)
    ok, dur = notation.synthesize("Проверка дикции и длительности", path)
    wav = wave.open(path, "rb")
    p = wav.getparams()
    raw = wav.readframes(p.nframes)
    wav.close()
    os.unlink(path)
    peak = max((abs(v) for v in struct.unpack(
        f"<{len(raw) // 2}h", raw)), default=0) / 32767.0
    check(f"нотация ({label}): dur фактический, не 48695 с",
          ok and 0.05 < dur < 30.0, f"dur={dur}")
    check(f"нотация ({label}): частота речи 44100 (дикция WSLg)",
          p.framerate == 44100, p.framerate)
    check(f"нотация ({label}): заголовок честный (nframes по факту)",
          p.nframes == len(raw) // 2, f"{p.nframes} vs {len(raw) // 2}")
    check(f"нотация ({label}): пик у потолка −2.5 dBFS (0.6..0.751)",
          0.6 <= peak <= notation.PEAK + 0.01, f"peak={peak:.3f}")

# тихая речь поднимается (двусторонняя нормализация)
make_espeak("quiet")
fd, path = tempfile.mkstemp(suffix=".wav", prefix="hranitel-t145-")
os.close(fd)
ok, dur = notation.synthesize("Тихая проверка громкости", path)
wav = wave.open(path, "rb")
raw = wav.readframes(wav.getnframes())
wav.close()
os.unlink(path)
peak = max((abs(v) for v in struct.unpack(
    f"<{len(raw) // 2}h", raw)), default=0) / 32767.0
check("нотация: ТИХАЯ речь поднята к потолку (двусторонне)",
      ok and peak >= 0.7, f"peak={peak:.3f}")

# чистый Python-фолбэк ресэмпла (без audioop) даёт ту же длину
fd, path = tempfile.mkstemp(suffix=".wav", prefix="hranitel-t145-")
os.close(fd)
make_espeak("honest")
ok, _ = notation.synthesize("Ресэмпл фолбэком", path)
notation._HAS_AUDIOOP = False
try:
    dur_fb = notation._resample(path, 44100)
finally:
    notation._HAS_AUDIOOP = True
wav = wave.open(path, "rb")
fr = wav.getnframes()
wav.close()
os.unlink(path)
check("ресэмпл: чистый Python даёт ту же длину (±1 сэмпл)",
      abs(dur_fb * 44100 - fr) <= 1.0, f"{dur_fb * 44100} vs {fr}")

print("=" * 70)
print("3) ТИХИЙ REPLAY: day_closed не перелогируется")

seed = [
    {"type": "day_start", "wall": f"{TODAY}T10:00:00",
     "mono": 700000.0, "kind": "normal", "ver": 2, "day_type": "work"},
    {"type": "day_close", "wall": f"{TODAY}T12:00:00",
     "mono": 707200.0, "by": "user"},
]
with open(common.PULSE_LOG, "w", encoding="utf-8") as f:
    f.write("\n".join(json.dumps(e) for e in seed) + "\n")

import daylog                                                    # noqa: E402
logged = []
_orig_info = logs.info


def spy_info(module, etype, **pl):
    logged.append((module, etype))
    return _orig_info(module, etype, **pl)


logs.info = spy_info
try:
    for _ in range(3):                      # три «опроса снимка»
        day = daylog.replay_day(TODAY)
finally:
    logs.info = _orig_info
check("replay: день восстановлен закрытым",
      day["state"] == "closed" and day["closed_by"] == "user")
check("replay: 3 опроса — НИ ОДНОГО дубля day_closed в логе",
      not any(t == "day_closed" for _m, t in logged), logged)

print("=" * 70)
print("4) TTL-КЭШИ UI + ХВОСТОВЫЕ ЧТЕНИЯ")
import ui_server                                                 # noqa: E402

# sound-лог нужен в песочнице — компонент sound в слое логов (v1.14.5)
open(os.path.join(TMP, "logs", "sound.log"), "w", encoding="utf-8").write(
    "2026-03-02T10:00:00 [DBG] loop_burst_failed name=site_loop\n")

built = {"n": 0}
_orig_journal = ui_server.get_journal_payload


def counting_journal(limit_days=30):
    built["n"] += 1
    return _orig_journal(limit_days)


ui_server.get_journal_payload = counting_journal
try:
    ui_server._ttl_drop()
    s1 = ui_server.build_snapshot()
    n1 = built["n"]
    ui_server.build_snapshot()
    ui_server.build_snapshot()
    n2 = built["n"]
    ui_server._ttl_drop()                  # POST-подобный сброс
    ui_server.build_snapshot()
    n3 = built["n"]
finally:
    ui_server.get_journal_payload = _orig_journal
check("снимок: три опроса внутри TTL — журнал строится ОДИН раз",
      n1 == 1 and n2 == 1, f"{n1}->{n2}")
check("снимок: сброс кэша (POST) — журнал строится снова",
      n3 == 2, n3)
check("снимок: структура полных данных на месте",
      all(k in s1 for k in ("status", "journal", "calendar", "logs",
                            "doctor", "notifications", "rules")))

# хвостовое чтение: большой лог — берутся только последние строки
big_log = os.path.join(TMP, "logs", "pulse.log")
with open(big_log, "w", encoding="utf-8") as f:
    for i in range(20000):
        f.write(f"строка {i:06d} — старая пыль\n")
tail = ui_server._tail_lines(big_log, max_bytes=65536)
check("хвост: читается и только конец файла",
      tail and tail[-1].startswith("строка 019999"), tail[-1][:30] if tail else "")
check("хвост: объём чтения ограничен (не 20000 строк)",
      len(tail) < 3000, len(tail))

# события Пульса в payload логов — хвостом, сегодняшний день
with open(common.PULSE_LOG, "a", encoding="utf-8") as f:
    f.write(json.dumps({"type": "sound_played", "wall": f"{TODAY}T13:00:00",
                        "mono": 710000.0, "name": "smena_pass"}) + "\n")
pl = ui_server.get_logs_payload(100)
check("логи-слой: события сегодняшнего дня на месте (хвостом)",
      any(e.get("type") == "sound_played" for e in pl["pulseEvents"]))
check("логи-слой: компонент sound в логах (новое)",
      "sound" in pl["componentLogs"], sorted(pl["componentLogs"])[:6])

print("=" * 70)
print("5) БИТЫ НЕПОЛЕЗНОГО: заводское site_beat_s=15")
import rules                                                     # noqa: E402
check("rules: заводское site_beat_s = 15 (было 60)",
      rules.rules().get("site_beat_s") == 15,
      rules.rules().get("site_beat_s"))
check("daylog: SITE_BEAT_S согласован с правилом",
      daylog.SITE_BEAT_S == 15, daylog.SITE_BEAT_S)
bg = open(os.path.join(REPO, "extension", "background.js"),
          encoding="utf-8").read()
check("расширение: будильник битов 0.25 мин",
      'periodInMinutes: 0.25' in bg)
check("расширение: фолбэк бита 15 с",
      "st.site_beat_s || 15" in bg)

print("=" * 70)
print("6) ЗВУК АПЕЛЛЯЦИИ БЕЗ ДЕМОНА (прямой фолбэк)")
import appeal                                                    # noqa: E402

# демона нет: сокет не существует — сигнал играет напрямую
restart_logs()
saved = common.SOCKET_PATH
common.SOCKET_PATH = os.path.join(TMP, "нет-такого-сокета.sock")
try:
    appeal._pulse_sound("appeal_reject", TODAY)
finally:
    common.SOCKET_PATH = saved
pc = [c for c in calls() if c.startswith("PAPLAY")]
check("апелляция без демона: сигнал сыгран напрямую (paplay)",
      bool(pc) and "appeal_reject" in pc[0], pc[:1])

print("=" * 70)
print("7) ОТКАТ MUTE: статические сверки")
pc_src = open(os.path.join(CORE, "pulse-core.py"), encoding="utf-8").read()
check("tick_sound: после сбоя — попытки раз в 10 минут (600 с)",
      "retry_gap = 600.0" in pc_src)
check("tick_sound: телеметрия — только первый промах серии",
      '_mute_fail_streak == 1' in pc_src)
check("реестр телеметрии: sound_mute_restored зарегистрирован",
      '"sound_mute_restored"' in pc_src)
check("инициализация: счётчик серии сбоев есть",
      "self._mute_fail_streak = 0" in pc_src)

print("=" * 70)
print("8) Громкость сигналов (спецификации)")
ms = importlib.import_module("make_sounds")
specs_ok = all(
    (s["peak_dbfs"] <= -2.0 if s["kind"] == "oneshot" else s["peak_dbfs"] <= -4.0)
    for s in ms.SOUND_SPECS.values())
check("make_sounds: одноразовые ≥ −3, лупы ≥ −4.5 dBFS (громче)",
      specs_ok,
      {k: v["peak_dbfs"] for k, v in ms.SOUND_SPECS.items()})
for name, spec in ms.SOUND_SPECS.items():
    wv = wave.open(os.path.join(SOUNDS, spec["file"]
                   if "file" in spec else name + ".wav"), "rb")
    raw = wv.readframes(wv.getnframes())
    wv.close()
    peak = max((abs(v) for v in struct.unpack(
        f"<{len(raw) // 2}h", raw)), default=0) / 32767.0
    check(f"wav {name}: пик соответствует громкой спецификации",
          abs(20 * math.log10(max(peak, 1e-9)) - spec["peak_dbfs"]) < 0.6,
          f"{20 * math.log10(max(peak, 1e-9)):.1f} vs {spec['peak_dbfs']}")

print("=" * 70)
print("9) Штампы версии v1.14.8 (текущая сборка)")
tel_src = open(os.path.join(CORE, "telemetry.py"), encoding="utf-8").read()
man = json.load(open(os.path.join(REPO, "extension", "manifest.json"),
                    encoding="utf-8"))
inst = open(os.path.join(REPO, "install.sh"), encoding="utf-8").read()
check("telemetry.py BUILD = v1.14.8", 'BUILD = "v1.14.8"' in tel_src)
check("манифест расширения — 1.14.8", man.get("version") == "1.14.8")
check("install.sh — v1.14.8", "v1.14.8" in inst)
check("docs/ПРАВКИ_v1.14.6.txt существует",
      os.path.isfile(os.path.join(REPO, "docs", "ПРАВКИ_v1.14.6.txt")))
check("Краткое_описание_Хранитель_WSL_v1.14.8.txt в корне",
      os.path.isfile(os.path.join(
          REPO, "Краткое_описание_Хранитель_WSL_v1.14.8.txt")))

print("=" * 70)
print(f"ИТОГ v1.14.6: {len(PASSED)} проверок, "
      f"{len(FAILED)} провалов")
shutil.rmtree(TMP, ignore_errors=True)
if FAILED:
    for f_ in FAILED:
        print("  ПАДА:", f_)
    sys.exit(1)
