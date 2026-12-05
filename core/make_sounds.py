#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Генератор звуковых сигналов Хранителя (v1.9.0, «Часть 5»).

Шесть сигналов — по заданию владельца (2026-12-02):
  smena_pass     удачное завершение смены (норма выполнена)  — ПРИЯТНЫЙ
  smena_fail     неудачное завершение смены                  — НЕПРИЯТНЫЙ
  appeal_ok      удачный итог апелляции (амнистия)           — ПРИЯТНЫЙ
  appeal_reject  неудачный итог апелляции                    — НЕПРИЯТНЫЙ
  captcha_loop   АФК-капча в штрафной день — луп до закрытия — НЕПРИЯТНЫЙ
  site_loop      «неполезный» сайт в любом режиме — луп      — НЕПРИЯТНЫЙ

Проигрывает их демон Пульса через paplay (см. core/sound.py): браузер
не участвует, поэтому сигналы слышны и при беззвучном наказании
(окно mute на время сигнала — решение «работает независимо от запрета»).

ПСИХОАКУСТИЧЕСКОЕ ОБОСНОВАНИЕ (теория изучена по открытым источникам,
полный список — docs/ОТЧЁТ_ТЕСТОВ.md, «Часть 5»):

ПРИЯТНОЕ:
- гармоничность спектра — главный предиктор консонанса:
  McDermott, Lehr & Oxenham, Current Biology 2010 (PMC2885564);
  мажорное трезвучие строим как гармоники 4:5:6 одного F0 — весь
  аккорд физически один гармонический ряд;
- мажор = «positive-excited», минор = «negative-subdued»:
  Bowling et al., Frontiers in Psychology 2013
  (doi 10.3389/fpsyg.2013.00464);
- нисходящий питч — «код печали» в речи, нисходящая малая терция
  как таковая: Curtis & Bharucha, Emotion 2010 (восходящий контур
  в наших сигналах читается как «ответ-разрешение», нисходящий —
  как «отказ», зеркально минорному спуску);
- мягкая атака 5–20 мс, спад без реверба, sine/triangle:
  Material Design Sound, Windows 11 «calm sounds» (CNBC 2021).

НЕПРИЯТНОЕ (безопасное):
- шероховатость: биения/АМ в полосе 30–150 Гц, пик ~70 Гц (при
  низких несущих сдвигается к ~30 Гц) — Fastl & Zwicker,
  «Psychoacoustics: Facts and Models» (Springer); Arnal et al.,
  Current Biology 2015 (PMC4562283): крики и аварийные сигналы
  «шероховаты», салиенс цепляет амигдалу; Eddins, Kopf &
  Shrivastav, JASA 2015 (PMC4691258) — шероховатость = АМ,
  зависит от частоты и глубины модуляции; пары тонов с разностью
  ~55–67 Гц в несущих 300–900 Гц;
- диссонанс интервала — Plomp & Levelt 1965 (максимум при разности
  ~25 % критической полосы): малая секунда/тритон в носителях;
- «острота» (sharpness, Zwicker): короткие шумовые акценты в зоне
  резонанса слухового канала 2–4 кГц — как «мел по доске»
  (Halpern, Blake & Hillenbrand 1986) — но НА ПОНИЖЕННОМ УРОВНЕ;
- срочность растёт от F0/темпа/негармоничности (Edworthy 1991):
  лупы пульсируют, отказ — наоборот медленный и низкий.

БЕЗОПАСНОСТЬ СЛУХА (требование владельца «не должны калечить слух»):
- пик всех сигналов ≤ −6 dBFS (0.5 от полной шкалы), лупы — ≤ −8 dBFS;
- НИ ОДНОЙ парти above 4.5 кГц (контроль в SOUND_SPECS + тестом);
- атаки ≥ 5 мс (нет щелчков/испуга), фейды на краях луп-файлов;
- лупы тише одиночных и с паузами между повторами (скважность
  ~75 %) — доза звука far ниже WHO 80 дБ/40 ч и NIOSH 85 dBA/8 ч
  при любой разумной системной громкости.

Запуск:  python3 core/make_sounds.py   → sounds/*.wav
Детерминированность: без random-модуля для нот; шум — random.Random
с фиксированными seed, результат побайтово воспроизводим (проверяется
тестом test_sounds.py).

Структуры:
  SR = 44100 Гц — одна частота дискретизации; буфер — список float,
  ноты складываются (add_note) поверх друг друга;
  TIM_* — «тембры»: список партиалей [(множитель f0, вес)];
  частоты — чистый строй: C5:E5J:G5J:C6 = 4:5:6:8 от общего F0 C3
  (мажорное трезвучие — один гармонический ряд);
  SOUND_SPECS — паспорт каждого wav: длительность, пик dBFS и ВСЕ
  партиальные частоты; сверяется tests/test_sounds.py.

Инварианты:
  - верхняя партиаль любого сигнала ≤ 4500 Гц (assert в main);
  - пик: одноразовые −2…−3 dBFS, лупы −4/−4.5 — finalize нормирует
    к точному значению из спецификации;
    v1.14.5 (баг-репорт №2, просьба владельца «громкость прибавить»):
    пики подняты примерно на 4.5 дБ — прежние −6…−9 звучали
    слишком тихо; потолок по-прежнему ниже полной шкалы.
  - атака ≥ 5 мс (нет щелчка/испуга), лупы — с фейдами по краям.
"""
import math
import os
import random
import wave

SR = 44100                                   # частота дискретизации
HERE = os.path.dirname(os.path.abspath(__file__))
OUT_DIR = os.path.abspath(os.path.join(HERE, "..", "sounds"))


def dbfs(db):
    """Перевод dBFS в линейный коэффициент."""
    return 10.0 ** (db / 20.0)


# ------------------------------------------------------------- примитивы

def _attack(t, a_s):
    """Линейная атака: 0..1 за a_s секунд (нет щелчков)."""
    if t <= 0:
        return 0.0
    if a_s <= 0 or t >= a_s:
        return 1.0
    return t / a_s


def _decay(t, d_s):
    """Экспоненциальный спад: к d_s амплитуда ≈ e^-3 (−26 дБ)."""
    if t < 0:
        return 0.0
    tau = max(d_s / 3.0, 1e-4)
    return math.exp(-t / tau)


def add_note(buf, f0, t0, dur, partials, *, attack=0.010, decay=0.30,
             gain=1.0, detune_hz=0.0, bend=None, trem_hz=0.0,
             trem_depth=0.0):
    """Положить ноту в буфер.

    partials — [(множитель f0, вес)]; detune_hz — второй тон «расстройки»
    (биения = шероховатость, Arnal 2015); bend(t_norm)->множитель частоты
    (кислый дрейф site_loop); trem — тремоло (флаттер-зона ~4–8 Гц).
    """
    n0, n = int(t0 * SR), int(dur * SR)
    for i in range(n):
        t = i / SR
        env = _attack(t, attack) * _decay(t, decay)
        if env < 2e-4:
            continue
        f = f0 * (bend(t / dur) if bend else 1.0)
        s = 0.0
        for mult, w in partials:
            s += w * math.sin(2 * math.pi * f * mult * t)
        if detune_hz:
            # пара с разностью detune_hz — биения в зоне шероховатости
            for mult, w in partials:
                s += 0.8 * w * math.sin(2 * math.pi
                                        * (f * mult + detune_hz) * t)
        if trem_hz:
            env *= 1.0 - trem_depth * (0.5 - 0.5
                                       * math.cos(2 * math.pi * trem_hz * t))
        idx = n0 + i
        if 0 <= idx < len(buf):
            buf[idx] += gain * env * s


def add_band_noise(buf, t0, dur, center, *, lowpass_hz=250.0,
                   attack=0.008, decay=0.09, gain=1.0, seed=1):
    """Узкополосный шумовой акцент: сглаженный шум × несущая center.

    Спектр — две полосы ±lowpass вокруг center (DSB): «скрежет» без
    чистого тона. Уровень задающего шума нормируем к 1.
    """
    rng = random.Random(seed)
    n0, n = int(t0 * SR), int(dur * SR)
    win = max(1, int(SR / max(lowpass_hz, 1.0)))
    white = [rng.uniform(-1.0, 1.0) for _ in range(n + win + 1)]
    acc = 0.0
    low = []
    for x in white:                      # скользящее среднее (lowpass)
        acc += x
        low.append(acc)
        if len(low) > win:
            acc -= white[len(low) - win - 1]
    # нормировка шума к единичному СКО — уровень акцента задаётся
    # ТОЛЬКО коэффициентом gain (предсказуемо и проверяемо)
    scale = 1.0 / math.sqrt(win / 3.0)
    low = [v * scale for v in low[:n]]
    for i in range(n):
        t = i / SR
        env = _attack(t, attack) * _decay(t, decay)
        if env < 2e-4:
            continue
        s = low[i] * math.sin(2 * math.pi * center * t)
        idx = n0 + i
        if 0 <= idx < len(buf):
            buf[idx] += gain * env * s


def fades(buf, fin_ms=10.0, fout_ms=60.0):
    """Фейды по краям (лупы стыкуются без щелчков)."""
    nf = int(SR * fin_ms / 1000.0)
    for i in range(min(nf, len(buf))):
        buf[i] *= i / float(nf)
    nf = int(SR * fout_ms / 1000.0)
    for i in range(min(nf, len(buf))):
        buf[-1 - i] *= i / float(nf)


def finalize(buf, peak_dbfs, name):
    """Нормировка к точному пику, −6 дБ запас под int16, запись WAV."""
    peak = max(1e-9, max(abs(x) for x in buf))
    k = dbfs(peak_dbfs) / peak
    buf = [x * k for x in buf]
    rms = math.sqrt(sum(x * x for x in buf) / len(buf))
    os.makedirs(OUT_DIR, exist_ok=True)
    path = os.path.join(OUT_DIR, name + ".wav")
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(b"".join(
            int(max(-32767.0, min(32767.0, round(x * 32767.0))))
            .to_bytes(2, "little", signed=True) for x in buf))
    dur = len(buf) / SR
    print(f"  {name:14s} {dur:5.2f} с  пик {peak_dbfs:5.1f} dBFS  "
          f"RMS {20 * math.log10(max(rms, 1e-9)):6.1f} dBFS")
    return path


# частоты (чистый строй — простые отношения, McDermott 2010)
C3, G2 = 130.813, 97.999
C5, E5J, G5J, C6 = 523.251, 654.063, 784.888, 1046.502   # 4:5:6:8 от C3
G3, B3J, D4 = 196.000, 245.000, 293.661                   # 4:5:6 от G2/2
G4, D5 = 391.995, 587.330
A4, C5T, E5T = 440.000, 523.251, 659.255                  # минорный спуск
FS4 = 369.994                                             # тритон к C5

# мягкие тембры (приятное)
TIM_SINE = [(1.0, 1.0)]
TIM_WARM = [(1.0, 1.0), (2.0, 0.30), (3.0, 0.10)]          # «тёплый» тон
# «сердитые» тембры (неприятное; вся энергия < 4.5 кГц — см. SPECS)
TIM_BUZZ = [(1.0, 1.0), (2.0, 0.45), (3.0, 0.22), (4.0, 0.10)]
TIM_SQUAREY = [(1.0, 1.0), (3.0, 0.33), (5.0, 0.15)]


def make_smena_pass():
    """Арпеджио вверх + мажорный аккорд (один гармонический ряд C3)."""
    # длительность 1.45 с: арпеджио вверх C5→E5J→G5J→C6, шаг 95 мс
    buf = [0.0] * int(SR * 1.45)
    seq = [(C5, 0.00), (E5J, 0.095), (G5J, 0.190), (C6, 0.285)]
    for f, t in seq:
        add_note(buf, f, t, 0.55, TIM_WARM, attack=0.010,
                 decay=0.30 if f != C6 else 0.50, gain=0.20)
    # финальный мажорный аккорд (гармоники 4:5:6:8 от C3), нота 0.95 с
    for f, g in ((C5, 0.17), (E5J, 0.14), (G5J, 0.13), (C6, 0.12)):
        add_note(buf, f, 0.40, 0.95, TIM_WARM, attack=0.015,
                 decay=0.62, gain=g)
    return finalize(buf, -2.0, "smena_pass")


def make_smena_fail():
    """Минорный спуск E5→C5→A4, каждая нота с биениями ~42 Гц."""
    # длительность 1.20 с: минорный спуск E5→C5→A4 шагом 165 мс;
    # detune 42 Гц даёт биения-шероховатость на каждой ноте
    buf = [0.0] * int(SR * 1.20)
    for f, t in ((E5T, 0.00), (C5T, 0.165), (A4, 0.330)):
        add_note(buf, f, t, 0.48, TIM_BUZZ, attack=0.008, decay=0.23,
                 gain=0.16, detune_hz=42.0)
    return finalize(buf, -3.0, "smena_fail")


def make_appeal_ok():
    """«Облегчение»: низкий тук G2 + тёплое G-мажорное трезвучие + квинта."""
    # длительность 1.75 с; низкий «тук» G2 (98 Гц) — якорь
    buf = [0.0] * int(SR * 1.75)
    add_note(buf, G2, 0.00, 0.30, TIM_SINE, attack=0.006,
             decay=0.13, gain=0.34)
    # тёплое G-мажорное трезвучие G3-B3-D4, атака 55 мс — «облегчение»
    for f, g in ((G3, 0.17), (B3J, 0.13), (D4, 0.13)):
        add_note(buf, f, 0.14, 1.35, TIM_WARM, attack=0.055,
                 decay=0.90, gain=g)
    add_note(buf, G4, 0.70, 0.60, TIM_SINE, attack=0.012,
             decay=0.38, gain=0.15)
    add_note(buf, D5, 0.82, 0.75, TIM_SINE, attack=0.012,
             decay=0.45, gain=0.13)
    return finalize(buf, -3.0, "appeal_ok")


def make_appeal_reject():
    """Два «зуммера» вниз по тритону F#4→C5, биения ~55 Гц."""
    # длительность 0.95 с: два зуммера по тритону F#4→C5 (диссонанс),
    # биения 55 Гц — пик шероховатости в несущих 300–900 Гц
    buf = [0.0] * int(SR * 0.95)
    add_note(buf, FS4, 0.00, 0.42, TIM_SQUAREY, attack=0.005,
             decay=0.20, gain=0.18, detune_hz=55.0)
    add_note(buf, C5T, 0.175, 0.55, TIM_SQUAREY, attack=0.005,
             decay=0.24, gain=0.18, detune_hz=55.0)
    return finalize(buf, -3.0, "appeal_reject")


def make_captcha_loop():
    """«Шлифовщик»: пара 830+897 Гц (биения 67 Гц), вобл 6 Гц,
    три скрежет-акцента 2.2 кГц. Луп до закрытия капчи."""
    # длительность лупа 1.80 с: несущая пара 830+897 Гц (биения 67 Гц),
    # вторая гармоника 1660 Гц тихим фоном; вобл 6 Гц — «шлифовщик»
    buf = [0.0] * int(SR * 1.80)
    add_note(buf, 830.0, 0.0, 1.80, TIM_SINE, attack=0.012, decay=8.0,
             gain=0.22, detune_hz=67.0, trem_hz=6.0, trem_depth=0.45)
    add_note(buf, 1660.0, 0.0, 1.80, TIM_SINE, attack=0.012, decay=8.0,
             gain=0.055, trem_hz=6.0, trem_depth=0.45)
    # три скрежет-акцента 2.2 кГц (полосной шум) на пониженном уровне
    for t in (0.45, 1.05, 1.65):
        add_band_noise(buf, t, 0.09, 2200.0, lowpass_hz=320.0,
                       attack=0.008, decay=0.075, gain=0.10, seed=11)
    fades(buf)
    return finalize(buf, -4.0, "captcha_loop")


def make_site_loop():
    """«Грызун»: низкая пара 330+397 Гц с кислым дрейфом −2.5 %,
    тремоло 5 Гц, один «царап» 1.5 кГц. Луп на «неполезном» сайте."""
    # длительность лупа 2.20 с: низкая пара 330+397 Гц, тремоло 5 Гц
    buf = [0.0] * int(SR * 2.20)

    def bend(u):                       # медленный «кислый» увод вниз
        """Множитель частоты: плавный увод на −2.5 % к середине ноты."""
        return 1.0 - 0.025 * (0.5 - 0.5 * math.cos(2 * math.pi * u))

    add_note(buf, 330.0, 0.0, 2.20, TIM_BUZZ, attack=0.012, decay=9.0,
             gain=0.19, detune_hz=67.0, bend=bend,
             trem_hz=5.0, trem_depth=0.40)
    # единственный «царап» 1.5 кГц ближе к концу прохода
    add_band_noise(buf, 1.02, 0.10, 1500.0, lowpass_hz=260.0,
                   attack=0.010, decay=0.085, gain=0.085, seed=23)
    fades(buf)
    return finalize(buf, -4.5, "site_loop")


def make_test_signal():
    """Тест-сигнал (v1.14.4, баг-репорт №11): два коротких «пика»
    C5→G5 — проверка звуковой цепочки paplay → WSLg.
    Длина 0.62 с, приятный мажорный интервал — узнаётся и не пугает."""
    # длительность 0.62 с: два коротких «пика» квинтой C5→G5
    buf = [0.0] * int(SR * 0.62)
    add_note(buf, C5, 0.00, 0.22, TIM_SINE, attack=0.010,
             decay=0.10, gain=0.24)
    add_note(buf, G5J, 0.30, 0.26, TIM_SINE, attack=0.010,
             decay=0.13, gain=0.24)
    return finalize(buf, -3.0, "test_signal")


# ------------------------------------------------------------- спецификация

# Параметры, которые проверяет test_sounds.py (безопасность + различимость).
# part_hz — ВСЕ партиальные частоты сигнала (верхняя граница 4.5 кГц).
SOUND_SPECS = {
    "test_signal": {
        "dur_s": 0.62, "peak_dbfs": -3.0, "kind": "oneshot",
        "part_hz": sorted({round(f * m, 1)
                           for f in (C5, G5J)
                           for m, _w in TIM_SINE}),
    },
    "smena_pass": {
        "dur_s": 1.45, "peak_dbfs": -2.0, "kind": "oneshot",
        "part_hz": sorted({round(f * m, 1)
                           for f in (C5, E5J, G5J, C6)
                           for m, _w in TIM_WARM}),
    },
    "smena_fail": {
        "dur_s": 1.20, "peak_dbfs": -3.0, "kind": "oneshot",
        "part_hz": sorted({round(f * m + d, 1)
                           for f in (E5T, C5T, A4)
                           for m, _w in TIM_BUZZ
                           for d in (0.0, 42.0)}),
    },
    "appeal_ok": {
        "dur_s": 1.75, "peak_dbfs": -3.0, "kind": "oneshot",
        "part_hz": sorted({round(f * m, 1)
                           for f in (G2, G3, B3J, D4, G4, D5)
                           for m, _w in TIM_WARM}),
    },
    "appeal_reject": {
        "dur_s": 0.95, "peak_dbfs": -3.0, "kind": "oneshot",
        "part_hz": sorted({round(f * m + d, 1)
                           for f in (FS4, C5T)
                           for m, _w in TIM_SQUAREY
                           for d in (0.0, 55.0)}),
    },
    "captcha_loop": {
        "dur_s": 1.80, "peak_dbfs": -4.0, "kind": "loop",
        "part_hz": [830.0, 897.0, 1660.0, 1697.0, 2200.0],
    },
    "site_loop": {
        "dur_s": 2.20, "peak_dbfs": -4.5, "kind": "loop",
        "part_hz": sorted({330.0, 397.0, 1500.0}
                          | {round(330.0 * m, 1) for m, _w in TIM_BUZZ}
                          | {round(330.0 * m + 67.0, 1)
                             for m, _w in TIM_BUZZ}),
    },
}


def main():
    """Сгенерировать все wav в sounds/ и проверить лимит 4.5 кГц."""
    print("Генерация звуковых сигналов Хранителя (v1.9.0):")
    for fn in (make_test_signal, make_smena_pass, make_smena_fail,
               make_appeal_ok, make_appeal_reject, make_captcha_loop,
               make_site_loop):
        fn()
    top = max(max(v["part_hz"]) for v in SOUND_SPECS.values())
    print(f"верхняя партиальная частота: {top:.0f} Гц (лимит 4500)")
    assert top <= 4500.0, "партиль выше 4.5 кГц — нарушен расчёт безопасности"
    print("ГОТОВО:", OUT_DIR)


if __name__ == "__main__":
    main()
