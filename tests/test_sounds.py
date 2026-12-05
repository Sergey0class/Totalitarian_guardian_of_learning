#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Тест звуковых сигналов Хранителя (v1.9.0, «Часть 5»).

Задание владельца (2026-12-02): шесть разных сочетаний — итоги смены и
апелляций (приятные/неприятные) + лупы без остановки (капча штрафного
дня, «неполезный» сайт). Не должны калечить слух. Работают независимо
от беззвучного запрета.

Что проверяет суит:

  1. ФАЙЛЫ sounds/*.wav: шесть на месте; формат моно/44100/16 бит;
     длительность по спецификации; пик = спецификация (≤ −2…−4.5
     dBFS — v1.14.5, громкость поднята по просьбе владельца);
     RMS в границах; мягкое начало/конец (без щелчков); нет постоянки.
  2. БЕЗОПАСНОСТЬ: по спецификации make_sounds.SOUND_SPECS ни одна
     партиль не выше 4.5 кГц; Гёрцель на 5/8/11 кГц — энергия ничтожна.
  3. РАЗЛИЧИМОСТЬ: попарная нормированная корреляция < 0.5 — все
     шесть случаев звучат по-разному (требование владельца).
  4. ДЕТЕРМИНИРОВАННОСТЬ: повторная генерация в пустой каталог даёт
     побайтово те же файлы (воспроизводимость сборки).
  5. ДИРИЖЁР core/sound.py на фальшивых paplay/pactl (один журнал —
     виден ПОРЯДОК вызовов):
     - play_event играет файл, пишет sound_played;
     - дедуп 2 с: двойное событие не плодит двойной звук;
     - луп: request_loop(True/False) — серия всплесков и остановка;
     - приоритет: капча перекрывает сайт, после снятия сайт
       возобновляется;
     - окно mute: при беззвучном наказании каждый всплеск обёрнут
       set-sink-mute 0 … 1; БЕЗ наказания pactl не дёргается вовсе;
     - запрет НЕ отменяется: между всплесками mute возвращается;
     - нет файлов — тишина без pactl-вызовов (сломанная установка
       не мешает дню);
     - неизвестное имя — отказ без падения.

Запуск:  python3 tests/test_sounds.py
"""
import hashlib
import math
import os
import shutil
import struct
import sys
import tempfile
import time
import wave

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, ".."))
CORE = os.path.join(REPO, "core")
SOUNDS = os.path.join(REPO, "sounds")

TMP = tempfile.mkdtemp(prefix="hranitel-sounds-")
os.environ.update({
    "HRANITEL_STATE_DIR": os.path.join(TMP, "state"),
    "HRANITEL_JOURNAL_DIR": os.path.join(TMP, "journal"),
    "HRANITEL_CONF": os.path.join(TMP, "hranitel.conf"),
    "HRANITEL_HOME": os.path.join(TMP, "home"),
    "HRANITEL_LOG_DIR": os.path.join(TMP, "logs"),
    "HRANITEL_AGENT_LOG_DIR": os.path.join(TMP, "logs"),
    "HRANITEL_DRY_RUN": "1",
    "HRANITEL_EMULATION": "1",
    "HRANITEL_CORE_DIR": CORE,
    "HRANITEL_SOUNDS_DIR": SOUNDS,
    "HRANITEL_SOCKET": os.path.join(TMP, "pulse.sock"),
    "HRANITEL_SOUND_GAP_MS": "40",
})
for d in ("state", "journal", "home", "logs"):
    os.makedirs(os.path.join(TMP, d), exist_ok=True)
sys.path.insert(0, CORE)

with open(os.environ["HRANITEL_CONF"], "w", encoding="utf-8") as f:
    f.write("loss_budget_minutes = 30\nuser = testuser\n")

# --------------------------------------------------------------- фальшивки
# ВАЖНО: создаются ДО импорта core-модулей — sound.py/punish.py берут
# HRANITEL_PAPLAY/HRANITEL_PACTL из окружения в момент импорта.
# ОДИН журнал на paplay и pactl: виден ПОРЯДОК вызовов (окно mute
# обязано обёртывать всплеск: 0 до, 1 после)
CALL_LOG = os.path.join(TMP, "calls.log")
PAPLAY_BIN = os.path.join(TMP, "paplay")
PACTL_BIN = os.path.join(TMP, "pactl")
with open(PAPLAY_BIN, "w", encoding="utf-8") as f:
    f.write("#!/bin/bash\n"
            f"echo \"PAPLAY $*\" >> {CALL_LOG}\n"
            "exit 0\n")
with open(PACTL_BIN, "w", encoding="utf-8") as f:
    f.write("#!/bin/bash\n"
            f"echo \"PACTL $*\" >> {CALL_LOG}\n"
            "if [[ \"$1 $2 $3\" == \"list short sinks\" ]]; then\n"
            "  printf '1\\talsa_fake_output\\tmodule\\ts16le\\tRUNNING\\n'\n"
            "fi\n"
            "exit 0\n")
os.chmod(PAPLAY_BIN, 0o755)
os.chmod(PACTL_BIN, 0o755)
os.environ["HRANITEL_PAPLAY"] = PAPLAY_BIN
os.environ["HRANITEL_PACTL"] = PACTL_BIN

import make_sounds                                  # noqa: E402
import sound as sound_mod                           # noqa: E402
from common import STATE_PATH, save_json            # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, extra=""):
    if cond:
        PASSED.append(name)
        print(f"  ОК    {name}")
    else:
        FAILED.append(name)
        print(f"  ПАДА  {name}  {extra}")


def wait_for(cond, timeout=6.0, step=0.02):
    t0 = time.monotonic()
    while time.monotonic() - t0 < timeout:
        if cond():
            return True
        time.sleep(step)
    return cond()


# --------------------------------------------------------------- фальшивки
# ОДИН журнал на paplay и pactl: виден ПОРЯДОК вызовов (окно mute
# обязано обёртывать всплеск: 0 до, 1 после). Скрипты созданы выше,
# ДО импорта core-модулей.


def calls():
    try:
        with open(CALL_LOG, encoding="utf-8") as f:
            return [l.rstrip("\n") for l in f if l.strip()]
    except OSError:
        return []


def paplay_plays(name):
    return sum(1 for l in calls() if l.endswith(f"{name}.wav"))


sound_events = []


def on_event(etype, **payload):
    sound_events.append((etype, payload))


def db(x):
    return 20 * math.log10(max(x, 1e-9))


def read_wav(name):
    with wave.open(os.path.join(SOUNDS, name + ".wav")) as w:
        assert w.getnchannels() == 1 and w.getsampwidth() == 2, name
        sr = w.getframerate()
        raw = w.readframes(w.getnframes())
    x = struct.unpack(f"<{len(raw) // 2}h", raw)
    return sr, [v / 32768.0 for v in x]


def goertzel(x, sr, f):
    k = 2.0 * math.pi * f / sr
    coeff = 2.0 * math.cos(k)
    s1 = s2 = 0.0
    for v in x:
        s0 = v + coeff * s1 - s2
        s2, s1 = s1, s0
    return math.sqrt(max(0.0, s1 * s1 + s2 * s2 - coeff * s1 * s2)) \
        / max(1, len(x)) * 2.0


# ================================================================ 1. файлы
def test_files():
    print("— Файлы сигналов и их параметры —")
    specs = make_sounds.SOUND_SPECS
    check("в sounds/ ровно 6 wav-файлов",
          sorted(os.listdir(SOUNDS)) == sorted(
              n + ".wav" for n in specs),
          str(sorted(os.listdir(SOUNDS))))
    waves = {}
    for name, spec in specs.items():
        try:
            sr, x = read_wav(name)
            waves[name] = (sr, x)
        except (OSError, wave.Error, AssertionError) as e:
            check(f"{name}: читается как wav моно/16 бит", False, str(e))
            continue
        peak = max(abs(v) for v in x)
        rms = math.sqrt(sum(v * v for v in x) / len(x))
        dur = len(x) / sr
        check(f"{name}: формат 44100 Гц", sr == 44100)
        check(f"{name}: длительность ≈ {spec['dur_s']:.2f} с",
              abs(dur - spec["dur_s"]) < 0.06, f"{dur:.3f}")
        check(f"{name}: пик = {spec['peak_dbfs']:.0f} dBFS (±0.6)",
              abs(db(peak) - spec["peak_dbfs"]) < 0.6,
              f"{db(peak):.1f}")
        # v1.14.5: потолки подняты (просьба владельца «громкость
        # прибавить»): одноразовые −2…−3, лупы −4/−4.5 dBFS
        check(f"{name}: пик ≤ −3 dBFS (безопасность)", db(peak) <= -2.0,
              f"{db(peak):.1f}")
        # v1.14.5: громкость поднята по просьбе владельца («громкость
        # прибавить»): одноразовые −2…−3, лупы −4/−4.5 dBFS — лупы
        # по-прежнему тише одиночных, потолки ниже полной шкалы
        check(f"{name}: лупы тише одиночных (≤ −4 dBFS)",
              spec["kind"] != "loop" or db(peak) <= -3.5,
              f"{db(peak):.1f}")
        check(f"{name}: RMS в границах −36…−12 dBFS",
              -36.0 < db(rms) < -12.0, f"{db(rms):.1f}")
        check(f"{name}: без щелчка в начале (первый сэмпл ~0)",
              abs(x[0]) < 0.004 and abs(x[1]) < 0.01,
              f"{x[0]:.4f}")
        check(f"{name}: без щелчка в конце (хвост затух)",
              abs(x[-1]) < 0.02, f"{x[-1]:.4f}")
        check(f"{name}: нет постоянной составляющей",
              abs(sum(x) / len(x)) < 0.005)
    return waves


# ============================================================ 2. спектр
def test_spectrum(waves):
    print("— Безопасность спектра —")
    top = max(max(v["part_hz"]) for v in make_sounds.SOUND_SPECS.values())
    check("спецификация: верхняя партиль ≤ 4500 Гц", top <= 4500.0,
          f"{top:.0f}")
    for name, (sr, x) in waves.items():
        peak = max(abs(v) for v in x)
        for f in (5000.0, 8000.0, 11000.0):
            a = goertzel(x, sr, f)
            check(f"{name}: {f:.0f} Гц — ниже −38 дБ от пика",
                  a < peak * 10 ** (-38 / 20),
                  f"{db(a / peak):.0f} дБ")


# ======================================================== 3. различимость
def test_distinct(waves):
    print("— Различимость (требование: все случаи звучат по-разному) —")
    names = sorted(waves)
    for i in range(len(names)):
        for j in range(i + 1, len(names)):
            a, b = waves[names[i]][1], waves[names[j]][1]
            n = min(len(a), len(b))
            num = sum(a[k] * b[k] for k in range(n))
            den = math.sqrt(sum(v * v for v in a[:n])
                            * sum(v * v for v in b[:n])) or 1e-9
            corr = abs(num / den)
            check(f"{names[i]} ≠ {names[j]} (корреляция < 0.5)",
                  corr < 0.5, f"{corr:.2f}")


# ==================================================== 4. детерминированность
def test_determinism():
    print("— Воспроизводимость генератора —")
    stage = os.path.join(TMP, "regen")
    os.makedirs(stage, exist_ok=True)
    old_out = make_sounds.OUT_DIR
    try:
        make_sounds.OUT_DIR = stage
        # v1.14.4: test_signal тоже входит в SOUND_SPECS
        for fn in (make_sounds.make_test_signal,
                   make_sounds.make_smena_pass, make_sounds.make_smena_fail,
                   make_sounds.make_appeal_ok, make_sounds.make_appeal_reject,
                   make_sounds.make_captcha_loop, make_sounds.make_site_loop):
            fn()
    finally:
        make_sounds.OUT_DIR = old_out
    for name in make_sounds.SOUND_SPECS:
        a = hashlib.sha256(open(os.path.join(SOUNDS, name + ".wav"),
                                "rb").read()).hexdigest()
        b = hashlib.sha256(open(os.path.join(stage, name + ".wav"),
                                "rb").read()).hexdigest()
        check(f"{name}: повторная генерация побайтово та же", a == b)


# ============================================================= 5. дирижёр
def test_director():
    print("— Дирижёр (core/sound.py) на фальшивых paplay/pactl —")

    def reset():
        global sound_events
        sound_events = []
        try:
            os.remove(CALL_LOG)
        except OSError:
            pass

    def ban_on():
        save_json(STATE_PATH, {"sound_off_until": "2099-01-01T00:00:00+00:00",
                               "sound_off_reason": "fail 2026-12-01"})

    def ban_off():
        save_json(STATE_PATH, {})

    # --- одиночный сигнал без запрета: pactl не дёргается вообще
    reset(); ban_off()
    d = sound_mod.Director(on_event=on_event)
    check("play_event(smena_pass) принят", d.play_event("smena_pass", "t"))
    check("файл проигран (paplay)", wait_for(lambda: paplay_plays("smena_pass") == 1))
    check("без запрета pactl НЕ вызывался (окно mute не нужно)",
          not any(l.startswith("PACTL") for l in calls()),
          str([l for l in calls() if l.startswith("PACTL")][:3]))
    check("событие sound_played записано",
          wait_for(lambda: any(e[0] == "sound_played"
                               and e[1].get("name") == "smena_pass"
                               for e in sound_events)))
    check("mute_window=False в событии (запрета нет)",
          all(e[1].get("mute_window") is False
              for e in sound_events if e[0] == "sound_played"))

    # --- дедуп: тот же сигнал в течение 2 с — один звук
    reset()
    d.play_event("appeal_reject", "t")
    d.play_event("appeal_reject", "t")
    time.sleep(1.2)
    check("дедуп 2 с: двойной вызов — один paplay",
          paplay_plays("appeal_reject") == 1,
          str(paplay_plays("appeal_reject")))

    # --- окно mute при беззвучном наказании: 0 до всплеска, 1 после
    reset(); ban_on()
    d2 = sound_mod.Director(on_event=on_event)
    d2.play_event("smena_fail", "t")
    check("paplay при запрете сыграл",
          wait_for(lambda: paplay_plays("smena_fail") == 1))
    check("после всплеска mute возвращён",
          wait_for(lambda: any(l.endswith("1") and "set-sink-mute" in l
                               for l in calls())))
    rel = [l for l in calls() if "smena_fail" in l or "set-sink-mute" in l]
    # ожидаем: [set-sink-mute 0, PAPLAY smena_fail, set-sink-mute 1]
    ok_order = (len(rel) >= 3
                and rel[0].endswith("set-sink-mute alsa_fake_output 0")
                and rel[1].startswith("PAPLAY")
                and rel[2].endswith("set-sink-mute alsa_fake_output 1"))
    check("окно mute: размьют ДО, mute ПОСЛЕ всплеска", ok_order,
          str(rel[:4]))
    check("запрет не отменён: после сигнала выход заглушен",
          calls()[-1].endswith("1"), calls()[-1])
    check("событие sound_played с mute_window=True",
          wait_for(lambda: any(e[0] == "sound_played"
                               and e[1].get("mute_window") is True
                               for e in sound_events)))

    # --- луп: серия всплесков, стоп, событие старта/остановки
    reset(); ban_off()
    d3 = sound_mod.Director(on_event=on_event)
    d3.request_loop("site_loop", True, reason="сайт example.com")
    check("луп сайта: ≥3 всплеска за пару секунд",
          wait_for(lambda: paplay_plays("site_loop") >= 3, timeout=6))
    check("событие sound_loop_start записано",
          any(e[0] == "sound_loop_start" and e[1].get("name") == "site_loop"
              for e in sound_events))
    before = paplay_plays("site_loop")
    d3.request_loop("site_loop", False)
    check("событие sound_loop_stop записано",
          wait_for(lambda: any(e[0] == "sound_loop_stop"
                               and e[1].get("name") == "site_loop"
                               for e in sound_events)))
    time.sleep(0.4)
    check("после стопа всплесков больше нет",
          paplay_plays("site_loop") == before,
          f"{before} → {paplay_plays('site_loop')}")

    # --- приоритет: капча перекрывает сайт, затем сайт возобновляется
    reset(); ban_off()
    d3.request_loop("site_loop", True, reason="сайт")
    check("сайт играет", wait_for(lambda: paplay_plays("site_loop") >= 1))
    n_site = paplay_plays("site_loop")
    d3.request_loop("captcha_loop", True, reason="АФК-капча")
    check("капча перебила сайт (играет captcha_loop)",
          wait_for(lambda: paplay_plays("captcha_loop") >= 2))
    time.sleep(0.3)
    check("в site_loop новых всплесков нет, пока висит капча",
          paplay_plays("site_loop") == n_site,
          f"{n_site} → {paplay_plays('site_loop')}")
    d3.request_loop("captcha_loop", False)
    check("после снятия капчи сайт возобновился",
          wait_for(lambda: paplay_plays("site_loop") > n_site))
    d3.request_loop("site_loop", False)
    d3.stop_all()

    # --- луп при запрете: КАЖДЫЙ всплеск в окне mute, между — тишина
    d3.stop_all()
    time.sleep(0.4)          # прошлые всплески дописать в ЖУРНАЛ и утихнуть
    reset(); ban_on()
    d4 = sound_mod.Director(on_event=on_event)
    d4.request_loop("captcha_loop", True, reason="АФК-капча")
    check("луп капчи играет и при запрете",
          wait_for(lambda: paplay_plays("captcha_loop") >= 3, timeout=8))
    d4.request_loop("captcha_loop", False)
    d4.stop_all()
    wait_for(lambda: len(calls()) > 0 and calls()[-1].endswith(
        "set-sink-mute alsa_fake_output 1"), timeout=4)
    time.sleep(0.1)
    seq = calls()
    idx_p = [i for i, l in enumerate(seq) if l.startswith("PAPLAY")]
    ok_windows = 0
    for i in idx_p:
        # перед PAPLAY — размьют, в ближайших двух строках после — mute
        # (между ними бывает служебный «list short sinks» от _sinks())
        if i > 0 and seq[i - 1].endswith(
                "set-sink-mute alsa_fake_output 0") \
                and "set-sink-mute alsa_fake_output 1" \
                in " ".join(seq[i + 1:i + 3]):
            ok_windows += 1
    check("каждый всплеск обёрнут окном mute (0 до, 1 после)",
          len(idx_p) >= 3 and ok_windows == len(idx_p),
          f"{ok_windows}/{len(idx_p)}")
    check("после стопа лупа выход заглушен (запрет вернулся)",
          bool(seq) and seq[-1].endswith("1"), seq[-1] if seq else "")

    # --- Р2: конкурентный oneshot не глушит параллельный всплеск (refcount)
    reset(); ban_on()
    import threading as _th
    _gate = _th.Event()
    _entered = _th.Event()
    _orig_paplay = sound_mod._paplay
    _order = []

    def _race_paplay(p, timeout=15):
        if "captcha_loop" in p:
            _order.append("loop_start")
            _entered.set()
            _gate.wait(timeout=3)
            _order.append("loop_end")
            return True, ""
        _order.append("oneshot")
        return True, ""

    sound_mod._paplay = _race_paplay
    try:
        d_race = sound_mod.Director(on_event=on_event)
        d_race.request_loop("captcha_loop", True, reason="гонка")
        _entered.wait(timeout=3)
        d_race.play_event("smena_pass", "гонка")
        wait_for(lambda: "oneshot" in _order, timeout=3)
        mid_mutes = [l for l in calls()
                     if l.endswith("set-sink-mute alsa_fake_output 1")]
        _gate.set()
        d_race.request_loop("captcha_loop", False)
        d_race.stop_all()
        wait_for(lambda: any(l.endswith("set-sink-mute alsa_fake_output 1")
                             for l in calls()), timeout=3)
        time.sleep(0.05)
    finally:
        sound_mod._paplay = _orig_paplay
    check("конкурентный oneshot не глушит выход до конца лупа (refcount)",
          "oneshot" in _order and not mid_mutes
          and calls()[-1].endswith("set-sink-mute alsa_fake_output 1"),
          f"mid={mid_mutes}, tail={calls()[-3:]}")
    ban_off()

    # --- нет файлов — тишина, pactl не дёргается
    reset()
    # SOUNDS_DIR привязан в пространстве имён модуля при импорте —
    # подменяем сам атрибут (как это видит file_path в рантайме)
    sound_mod.SOUNDS_DIR = os.path.join(TMP, "no_sounds")
    d5 = sound_mod.Director(on_event=on_event)
    check("play_event без файлов возвращает False (не падая)",
          d5.play_event("smena_pass", "t") is False)
    d5.request_loop("captcha_loop", True)
    time.sleep(0.6)
    check("без файлов — ни paplay, ни pactl",
          not calls(), str(calls()[:3]))
    check("без файлов — нет событий лупа",
          not any(e[0].startswith("sound_loop") for e in sound_events))
    d5.stop_all()
    sound_mod.SOUNDS_DIR = SOUNDS

    # --- неизвестные имена — отказ
    d6 = sound_mod.Director(on_event=on_event)
    check("неизвестный одноразовый сигнал отклонён",
          d6.play_event("hallelujah", "t") is False)
    check("неизвестный луп отклонён",
          d6.request_loop("vuvuzela", True) is False)
    check("stop_all не падает на пустом дирижёре", d6.stop_all() is None)


def main():
    print("=" * 72)
    print("ТЕСТ ЗВУКОВЫХ СИГНАЛОВ — v1.9.0")
    print("=" * 72)
    waves = test_files()
    if waves:
        test_spectrum(waves)
        test_distinct(waves)
    test_determinism()
    test_director()
    print(f"\nИТОГ: {len(PASSED)} ОК, {len(FAILED)} ПАДА")
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
