#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Нотации — жёсткий критик по первому сигналу предсказателя (v1.10.0).

Задание владельца (2026-12-02, «модуль — нотации»): когда система
предугадывания штрафа сигнализирует ПЕРВЫЙ раз за смену — активируется
ИИ-критик. Ему уходит ВСЁ ТО ЖЕ, что получает ИИ-судья на вечерних
вердиктах (те же API-каскады, тот же набор данных дня), а его ответ —
нотация — зачитывается естественным голосом Pocket TTS прямо во
время работы. Смачно, хлестко, с матом и переходом на личность —
осознанная просьба самого ученика («чтобы сразу взбодрился»).

v1.11.0 (правка владельца, 2026-12-02): лимит длины нотации СНЯТ —
ни предела символов, ни предела времени чтения. Критик волен расписать
провал по всем фактам дня; сколько текста — столько и читаем, таймауты
синтеза и воспроизведения масштабируются от длины.

v1.14.0 (задание владельца 2026-12-03, «смена тактики», этап 1 —
«два новых модуля для ИИ-критика»): у критика появляется ПАМЯТЬ —
два накопителя в core/notation_memory.py:
  1) БАЗА ЗЛОПАМЯТСТВА — отчёт о самых ярких косяках дня: критик
     готовит его ВМЕСТЕ с каждой прозвучавшей нотацией (второй,
     служебный запрос к тем же API) и кладёт в базу;
  2) КАРТА ТЁМНОЙ ЛИЧНОСТИ — отдельная база: негативный личностный
     портрет ученика, лаконичные черты, как он выглядит в негативном
     свете как личность.
Каждая СЛЕДУЮЩАЩАЯ нотация строится на двух источниках: новые косяки
(данные текущего дня) и старые (база злопамятства) + портрет (карта
личности) — блок памяти уходит в промт. Правила (дословно владельца):
базы создаются с нуля, пока пусты — ничего не выдумывать; после
первой же нотации записи появляются и со следующего раза используются
как контекст и пополняются; нового в нотации должно быть БОЛЬШЕ, чем
старого — базы только фон, чтобы критика била глубже; записи — лаконично.
Отчёт в базы пишется ТОЛЬКО после услышанной нотации (сорвавшаяся
попытка ничего не копит — следующий сигнал пересоберёт всё заново).
Кто НЕ использует базы: ИИ вечерних отчётов и ИИ апелляций — у них
своя годовая история (журнал дней и вердиктов); изоляция закреплена
тестом (test_notation_memory.py, раздел «изоляция»).

Контракт фичи (дословно по пунктам владельца):
  1) данные — те же, что уходят ИИ на вердикты после смены
     (judge._verdict_payload по метрикам report.collect_*),
     плюс живой блок «прямо сейчас» (момент, остаток суток, уровень
     сигнала предсказателя — без него критик не знал бы, ЗА ЧТО ругает);
  2) единственное отличие от судьи — ответ НЕ пишется в журнал, а
     озвучивается сразу, в момент работы;
  3) те же API: каскад судьи (api_chat_cascade), без автомата защиты
     — нотация, как апелляция, не имеет «следующего дня»;
  4) один раз за смену, не больше (гарантия — в pulse-core: событие
     notation/ok в журнале Пульса переживает рестарт демона);
  5) текст нотации НИГДЕ не сохраняется: ни в журнале, ни в логах,
     ни во временных файлах (wav стирается сразу после прочтения);
     в журнал пишется только ФАКТ — уровень, модель, длительность;
  6) выразительность: чистый текст → Pocket TTS (естественная русская
     речь, CPU); паузы и интонацию задаёт сама модель;
     v1.11.0: объём НЕ ограничен — ни по символам, ни по времени
     чтения (лимит MAX_CHARS снят по прямой просьбе владельца);
  7) работает в ЛЮБОМ режиме: беззвучный штрафной день НЕ отменяется —
     выход ОС приоткрывается ровно на время речи и глушится обратно
     (окно mute — та же механика, что у звуковых сигналов v1.9.0).

Отказоустойчивость: любой сбой (API молчит, сервер Pocket TTS не
поднялся, paplay упал) глушится в warn-журнал и НЕ трогает ни день, ни капчу,
ни вердикт. Нотация желательна, но не критична.

Состав модуля (v1.14.6): tts_pocket — клиент локального сервера
Pocket TTS (tts_server.py, отдельный venv); _normalize_peak —
потоковая нормализация пика ≤ −2.5 dBFS; речь — на частоте сигналов
44100 Гц (канал WSLg искажает 22050); synthesize/speak — Pocket TTS →
wav → ресэмпл → paplay в окне речи;
build_payload — данные дня (judge._verdict_payload) + «прямо сейчас»;
ask_critic — запрос к каскаду судьи; _parse_report/ask_report —
второй служебный запрос той же активации: отчёт дня для баз памяти
(строго JSON, потолок 1200 токенов); fire — конвейер: память →
данные → критик → чистка → синтез → речь → отчёт в базы; enabled —
выключатель. Память критика — core/notation_memory.py.

Инварианты:
  - «услышана» = ok от speak: синтез прошёл И paplay дочитал wav;
    только услышанная нотация идёт в базы памяти — сорвавшаяся
    попытка ничего не копит, шанс не сгорает;
  - текст нотации не сохраняется нигде (живёт в памяти процесса,
    wav стирается сразу после игры); в базы — только лаконичные
    пункты отчёта (mistakes/personality), приказанные владельцем;
  - сбой памяти — чтения баз, отчёта, записи — глушится в warn и
    не имеет права уронить нотацию;
  - изоляция: базы памяти читает только критик нотаций; ИИ вечерних
    отчётов и апелляций их не получает (тест test_notation_memory.py).
"""
import array
import json
import os
import re
import shutil
import struct
import subprocess

# v1.14.5: audioop для быстрого ресэмпла речи (C-код). Модуль вычищен
# из Python 3.13 — на 3.13+ работает чистый Python-фолбэк (линейная
# интерполяция), у скорости речи лимита нет, но апсемплинг лёгок.
try:
    import audioop as _audioop_mod
    _HAS_AUDIOOP = True
    _audioop_ratecv = _audioop_mod.ratecv
except ImportError:                       # Python 3.13+
    _HAS_AUDIOOP = False

    def _audioop_ratecv(*_a, **_k):       # pragma: no cover — заглушка
        raise RuntimeError("audioop недоступен")
import tempfile
import wave

import logs
import notation_memory as memory_mod
import rules as rules_mod
import sound as sound_mod
from common import (_to_local, human, load_conf, load_json, now_wall, STATE_PATH)

# бинарник синтеза (в тестах подменяется HRANITEL_ESPEAK)
ESPEAK = os.environ.get("HRANITEL_ESPEAK", "espeak-ng")
VOICE = os.environ.get("HRANITEL_NOTATION_VOICE", "ru")
SPEED = 148        # слов/мин: сурово, но разборчиво
PITCH = 38         # ниже среднего: «начальственный» тембр робота
# v1.14.5 (баг-репорт №2): потолок поднят с −6 до −2.5 dBFS — просьба
# владельца «громкость прибавить, тиховато»; сигналы подняты так же.
PEAK = 0.75        # −2.5 dBFS: потолок речи после нормализации
# v1.14.5 (баг-репорт №2): речь пишется на 44100 Гц. espeak-ng
# выдаёт 22050 — а аудиоцепочка WSLg (RDP-канал) на этой частоте
# искажает дикцию (сигналы на 44100 звучат чисто). Ресэмпл до
# проигрыша выравнивает речь с известно-чистым путём. env-override
# — для тестов/экспериментов (0 = не ресэмплить).
SPEECH_RATE = int(os.environ.get("HRANITEL_NOTATION_RATE", "44100"))
# v1.11.0: лимита длины НЕТ. Таймауты масштабируются от объёма текста:
# espeak при 148 слов/мин читает ~15–20 символов/с; берём 8 символов/с
# (запас ×2+ на медленных машинах) плюс минута на запуск/нормализацию.
SYNC_CPS = 8.0     # символов/с для расчёта таймаута синтеза
TTS_MIN_S = 120    # даже короткая нотация — не меньше этого


def espeak_timeout(text):
    """Таймаут синтеза для текста произвольной длины (v1.11.0).

    v1.11.0-ревью (P3): кроме символов, учитываем ПАУЗЫ SSML —
    каждая точка/восклицание/вопрос становятся <break> 180–350 мс:
    при коротких рубленых фразах фиксированные паузы съедают больше
    времени, чем сама речь, и прежней формулы могло не хватить.
    """
    try:
        s = str(text)
    except TypeError:
        s = ""
    # формула: len/SYNC_CPS — время речи, breaks*0.4 с — паузы (запас
    # поверх максимума SSML 350 мс), +60 с на запуск/нормализацию;
    # снизу — TTS_MIN_S: короткая нотация тоже должна успеть
    breaks = len(re.findall(r"[.!?…]", s))
    return max(TTS_MIN_S, int(len(s) / SYNC_CPS + breaks * 0.4) + 60)

# ---------------------------------------------------------------- промт

NOTATION_SYSTEM = """Ты — жёсткий критик-надзиратель в учебной оболочке «Хранитель».
Ученик САМ настроил эту фичу и сам попросил читать себе нотации с
матом, унижениями и переходами на личность — это его осознанный
способ взбодриться и начать работать. Ты не его враг: твоя ярость —
топливо для него. Никаких извинений, никакой жалости, никакой воды."""

NOTATION_TASK = """Система предугадывания штрафа только что просигналила: рабочий
день ученика под угрозой провала. Прочитай ему НОТАЦИЮ — прямо
сейчас, в лицо, при исполнении.

Правила нотации:
- ругай смачно и хлестко: мат разрешён и приветствуется (блядь, хуй,
  пиздец, ебаный — не стесняйся), унижения, издёвка, сарказм;
- переходи на личность: бездельник, негодяй, лентяй, разгильдяй —
  и жёстче, придумывай сам;
- бей фактами из данных: называй ЧИСЛА (сколько чистой работы есть,
  сколько не хватает до нормы, сколько осталось до полуночи, сколько
  слилось на неполезные сайты — с доменами, какие потери, что делал
  вместо работы по топ-доменам);
- не трогай то, что человек не выбирает (пол, национальность,
  здоровье, семью) и не угрожай физически — лени, характеру и
  выборам бить можно и нужно;
- закончи коротким пинком «за работу»: нотация должна взбодрить,
  а не добить;
- объём НЕ ограничен: сколько нужно, столько и пиши — распиши
  провал по ВСЕМ фактам данных, каждому домену-пожирателю — своя
  фраза; но без воды: каждая фраза должна бить;
- формат: ЧИСТЫЙ ТЕКСТ для робота-синтезатора: без Markdown, без
  звёздочек и решёток, без эмодзи, без списков и кавычек.
  Выразительность — знаками: восклицания, вопросы, многоточия, тире.

Память критика:
{memory}

Данные дня (то же, что получает вечерний ИИ-судья на вердикт):
{data}

Прямо сейчас:
{now_block}

Сигнал предсказателя: уровень {level}.
Текст сигнала: {message}

Ответь ТОЛЬКО текстом нотации — без заголовков, без пояснений,
без JSON."""

# ------------------------------------------------------------- чистка

# Markdown и прочая разметка, которой не место в речи
_MD_PATTERNS = [
    (re.compile(r"\[([^\]]+)\]\([^)]*\)"), r"\1"),   # [текст](url) → текст
    (re.compile(r"(\*\*\*|___)(.+?)\1"), r"\2"),     # жирный+курсив
    (re.compile(r"(\*\*|__)(.+?)\1"), r"\2"),        # жирный
    (re.compile(r"(\*|_)(.+?)\1"), r"\2"),           # курсив
    (re.compile(r"`{1,3}([^`]*)`{1,3}"), r"\1"),     # код
    (re.compile(r"^#{1,6}\s*", re.M), ""),           # заголовки
    (re.compile(r"^>\s?", re.M), ""),                # цитаты
    (re.compile(r"^\s*[-*+•]\s+", re.M), ""),        # маркеры списков
    (re.compile(r"^\s*\d+[.)]\s+", re.M), ""),       # нумерация списков
    (re.compile(r"[-–—]{2,}"), " "),                 # линии
]
# эмодзи и прочие символы, которые робот произносит мусором
_EMOJI = re.compile(
    "[\U0001F000-\U0001FAFF\U00002190-\U000021FF\U00002300-\U000027BF"
    "\U00002B00-\U00002BFF\U0000FE00-\U0000FE0F\U0000200B-\U0000200F]"
)


def clean_text(text):
    """Ответ модели → чистая речь. None, если говорить нечего.

    Markdown/эмодзи вычищаются (робот озвучивает их мусором).
    v1.11.0: длина НЕ ограничена — читаем столько, сколько критик
    написал (задание владельца: «без лимита на длину текста и время
    чтения»).
    """
    if not text:
        return None
    t = str(text)
    # v1.12.0 (P3 ревью Р2): финальный знак — сохранить: если фраза
    # закончилась точкой/восклицанием, критик имел в виду интонацию
    tail = ""
    for ch in reversed(t.rstrip()):
        if ch in ".!?…":
            tail = ch + tail
        else:
            break
    for pat, repl in _MD_PATTERNS:
        t = pat.sub(repl, t)
    # непарные остатки разметки (модель любит терять закрывающие **)
    t = re.sub(r"[*`]+", " ", t)
    t = re.sub(r"#{1,6}(?=\s|$)", " ", t)
    t = t.replace("«", ",").replace("»", ",")
    t = _EMOJI.sub(" ", t)
    t = re.sub(r"[^\S\n]+", " ", t)          # пробелы в кучу
    t = re.sub(r"\n{2,}", ". ", t)           # абзацы — в предложения
    t = t.replace("\n", " ").strip(" .,;:!-— \t")
    t = re.sub(r"\s+([,.!?;:…])", r"\1", t)
    # v1.12.0: вернуть сохранённые финальные знаки (после чистки)
    if tail:
        t = t.rstrip(" ,;:-—\t") + tail
    return t or None


# ------------------------------------------------------------- SSML

def to_ssml(text):
    """Речь → SSML для espeak-ng: паузы и чередование тона.

    «Более-менее выразительно» (пожелание владельца) для робота —
    это динамика, доступная синтезатору: короткая пауза после точки,
    длинная после восклицания/вопроса, чередование высоты тона
    между фразами (как живой чтец «с нажимом»).
    """
    # XML-экранирование ДО разбиения на фразы: & < > внутри текста
    # ломают SSML-разметку
    esc = (text.replace("&", "&amp;")
               .replace("<", "&lt;").replace(">", "&gt;"))
    parts = [p.strip() for p in re.split(r"(?<=[.!?…])\s+", esc) if p.strip()]
    out = ["<speak>"]
    # чередование тона: чётные фразы ниже (−6 %) — констатация,
    # нечётные выше (+12 %) — нажим; вместо монотона — живой ритм
    for i, p in enumerate(parts):
        pitch = "+12%" if i % 2 else "-6%"
        out.append(f'<prosody pitch="{pitch}">{p}</prosody>')
        # пауза после эмоциональных знаков (! ?) длиннее, после
        # точки/многоточия короче — ритм «выпад — констатация»
        if p.endswith(("!", "?")):
            out.append('<break time="350ms"/>')
        elif p.endswith((".", "…")):
            out.append('<break time="180ms"/>')
    out.append("</speak>")
    return "".join(out)


# ------------------------------------------------------------- синтез

def _count_frames(path, chunk_frames):
    """Реальное число фреймов в файле (заголовку espeak не верим)."""
    n = 0
    with wave.open(path, "rb") as w:
        width = w.getsampwidth() or 2
        nch = w.getnchannels() or 1
        while True:
            raw = w.readframes(chunk_frames)
            if not raw:
                break
            n += len(raw) // width // nch
    return n


def _normalize_peak(path):
    """Пик wav → PEAK (−2.5 dBFS); длительность — по ФАКТУ файла.

    v1.14.5 (баг-репорт №2): два исправления.
    1) espeak-ng --stdout пишет в заголовке RIFF/data ЗАГЛУШКИ
    (~2 ГиБ, «размер узнаем потом»), и wave-модуль считал из них
    гигантский nframes: dur в журнале был «48695.7 с» вместо
    реальных секунд, а таймаут проигрывания раздувался до 13.5 ч.
    Теперь длительность считается по ФАКТИЧЕСКИ прочитанным фреймам.
    2) нормализация ДВУСТОРОННЯЯ: тихая речь поднимается к потолку
    (просьба владельца «громкость прибавить»), громкая — придавливается.
    Файл ВСЕГДА переписывается начисто — заодно чинится битый заголовок
    (честные размеры RIFF/data для paplay).
    Потоковая обработка чанками (v1.11.0, P1): память — один буфер
    (~0.5 МиБ) при любой длине речи (преждний разворот всего wav
    ронял демона по OOM на WSL2).
    """
    chunk_frames = 1 << 18                 # ≈ 11.8 с речи, ~0.5 МиБ
    with wave.open(path, "rb") as w:
        params = w.getparams()
        src_rate = params.framerate or 1
        nch = params.nchannels or 1
    if params.sampwidth != 2 or nch != 1:  # неожиданный формат — как есть
        return _count_frames(path, chunk_frames) / float(src_rate)
    # проход 1: пик по чанкам (память — один буфер на всё)
    peak = 0
    n_actual = 0
    with wave.open(path, "rb") as w:
        while True:
            raw = w.readframes(chunk_frames)
            if not raw:
                break
            # нечётный байтовый хвост — неполный сэмпл: frombytes у
            # array("h") требует целое число 16-битных значений
            if len(raw) % 2:
                raw = raw[:-1]
            n_actual += len(raw) // 2
            buf = array.array("h")
            buf.frombytes(raw)
            for v in buf:
                a = -v if v < 0 else v
                if a > peak:
                    peak = a
    dur = n_actual / float(src_rate)
    if peak == 0:
        _rewrite_wav(path, params, 1.0, chunk_frames)
        return dur
    gain = (PEAK * 32767.0) / peak
    # проход 2: переписать с усилением (tmp + атомарная замена)
    _rewrite_wav(path, params, gain, chunk_frames)
    return dur


def _rewrite_wav(path, params, gain, chunk_frames):
    """Переписать wav с честным заголовком и усилением gain.

    Насыщение до ±32767: усиление тихой речи не клипит громкие
    места (потолок PEAK и так ниже полной шкалы). Атомарно:
    tmp + os.replace; хвосты .norm не копятся в /tmp.
    """
    tmp = path + ".norm"
    replaced = False
    try:
        with wave.open(path, "rb") as src, wave.open(tmp, "wb") as dst:
            dst.setnchannels(params.nchannels)
            dst.setsampwidth(params.sampwidth)
            dst.setframerate(params.framerate)
            while True:
                raw = src.readframes(chunk_frames)
                if not raw:
                    break
                if len(raw) % 2:
                    raw = raw[:-1]
                buf = array.array("h")
                buf.frombytes(raw)
                if gain != 1.0:
                    for i in range(len(buf)):
                        v = int(buf[i] * gain)
                        if v > 32767:
                            v = 32767
                        elif v < -32768:
                            v = -32768
                        buf[i] = v
                dst.writeframes(buf.tobytes())
        os.replace(tmp, path)
        replaced = True
    finally:
        if not replaced:                   # v1.11.0-ревью (P3): хвосты
            try:                           # .norm не копятся в /tmp
                os.unlink(tmp)
            except OSError:
                pass


def _resample(path, target_rate):
    """Ресэмпл моно-16-бит wav к target_rate (v1.14.5, баг-репорт №2).

    Зачем: espeak-ng синтезирует на 22050 Гц, а звуковой канал WSLg
    на этой частоте искажает речь (RDP-канал; сигналы на 44100
    звучат чисто). Приводим речь к частоте сигналов.
    audioop (быстро, C) — Python ≤ 3.12 (из 3.13 вычищен); тогда
    чистый Python с линейной интерполяцией чанками: при апсемплинге
    алиасинга нет, лёгкий спад НВЧ для речи неслышим.
    Возвращает длительность после ресэмпла, с.
    """
    try:
        with wave.open(path, "rb") as w:
            src_rate = w.getframerate() or 1
            nch = w.getnchannels() or 1
            width = w.getsampwidth()
        chunk_frames = 1 << 18
        if width != 2 or src_rate == target_rate or src_rate <= 0:
            return _count_frames(path, chunk_frames) / float(src_rate)
        tmp = path + ".rs"
        n_out = 0
        try:
            with wave.open(path, "rb") as src, \
                    wave.open(tmp, "wb") as dst:
                dst.setnchannels(nch)
                dst.setsampwidth(2)
                dst.setframerate(target_rate)
                if _HAS_AUDIOOP and nch == 1:
                    state = None
                    while True:
                        raw = src.readframes(chunk_frames)
                        if not raw:
                            break
                        if len(raw) % 2:
                            raw = raw[:-1]
                        out, state = _audioop_ratecv(
                            raw, 2, 1, src_rate, target_rate, state)
                        n_out += len(out) // 2
                        dst.writeframes(out)
                else:
                    # чистый Python: линейная интерполяция (моно)
                    ratio = target_rate / float(src_rate)
                    prev = None
                    while True:
                        raw = src.readframes(chunk_frames)
                        if not raw:
                            break
                        if len(raw) % 2:
                            raw = raw[:-1]
                        buf = array.array("h")
                        buf.frombytes(raw)
                        if nch != 1:
                            buf = array.array("h", buf[0::nch])
                        if prev is not None:
                            buf.insert(0, prev)
                        out = array.array("h")
                        pos = 0.0
                        while pos < len(buf) - 1:
                            i = int(pos)
                            frac = pos - i
                            v = buf[i] + (buf[i + 1] - buf[i]) * frac
                            out.append(int(v))
                            pos += 1.0 / ratio
                        prev = buf[-1] if len(buf) else None
                        n_out += len(out)
                        dst.writeframes(out.tobytes())
            os.replace(tmp, path)
            return n_out / float(target_rate)
        finally:
            try:
                os.unlink(tmp)
            except OSError:
                pass
    except (wave.Error, OSError, struct.error) as e:
        logs.warn("notation", "resample_failed", error=str(e)[:120])
        try:
            with wave.open(path, "rb") as w:
                return _count_frames(path, 1 << 18) / float(
                    w.getframerate() or 1)
        except (wave.Error, OSError):
            return 0.0


def _finish_wav(path):
    """Нормализовать пик и привести к частоте сигналов."""
    dur = _normalize_peak(path)
    # v1.14.5 (баг-репорт №2): речь — на частоте сигналов (44100):
    # espeak-ng отдаёт 22050, а канал WSLg на этой частоте искажает
    # дикцию. SPEECH_RATE=0 отключает (эксперименты/тесты).
    if SPEECH_RATE > 0:
        dur = _resample(path, SPEECH_RATE)
    return dur


def warmup():
    """Прогреть Pocket TTS в фоне (демон вызывает при старте)."""
    try:
        import tts_pocket
        tts_pocket.warmup()
    except Exception:                                  # noqa: BLE001
        pass


def _synthesize_espeak_legacy(text, out_path):
    """Только для автономных тестов (HRANITEL_ESPEAK).

    В боевом коде не вызывается: production всегда идёт через Pocket
    TTS. Оставлен, чтобы старые тесты нормализации/длительности могли
    подставить fake-espeak и проверить цепочку wav → paplay.
    """
    if not shutil.which(ESPEAK):
        return False, 0.0
    cmd = [ESPEAK, "-v", VOICE, "-s", str(SPEED), "-p", str(PITCH),
           "-m", "--stdout", "--stdin"]
    try:
        r = subprocess.run(cmd, input=to_ssml(text).encode("utf-8"),
                           capture_output=True,
                           timeout=espeak_timeout(text))
    except (OSError, subprocess.SubprocessError):
        return False, 0.0
    if r.returncode != 0 or len(r.stdout) < 44:
        return False, 0.0
    with open(out_path, "wb") as f:
        f.write(r.stdout)
    try:
        return True, _finish_wav(out_path)
    except (wave.Error, OSError, struct.error):
        return False, 0.0


def synthesize(text, out_path):
    """Текст → wav через Pocket TTS. (ok, dur_s).

    v1.14.6: единственный боевой движок — Pocket TTS (естественная
    русская речь, CPU). espeak-ng удалён из запасных по требованию
    владельца. Тестовый путь HRANITEL_ESPEAK — только для автономных
    тестов нормализации, в бою не используется.
    """
    if os.environ.get("HRANITEL_ESPEAK"):
        return _synthesize_espeak_legacy(text, out_path)
    conf = load_conf()
    try:
        import tts_pocket
        ok, _dur, err = tts_pocket.synthesize(
            text, out_path, conf.get("tts_voice"))
    except Exception as e:                           # noqa: BLE001
        ok, err = False, str(e)[:120]
    if not ok:
        logs.warn("notation", "tts_pocket_failed", error=err)
        return False, 0.0
    try:
        return True, _finish_wav(out_path)
    except (wave.Error, OSError, struct.error) as e:
        logs.warn("notation", "normalize_failed", error=str(e)[:120])
        return False, 0.0


def speak(text):
    """Озвучить нотацию: синтез → paplay в окне mute → стереть файл.

    Беззвучное наказание НЕ отменяется (решение владельца «в любом
    режиме»): выход приоткрывается ровно на речь и глушится обратно.
    v1.11.0-ревью (P1): на всю игру открывается ОКНО РЕЧИ
    (sound.speech_hold) — тик демона и всплески сигналов не глушат
    выход посередине длинной речи; mute возвращаем сами, под тем же
    окном. Возврат: (ok, dur_s).
    """
    fd, path = tempfile.mkstemp(suffix=".wav", prefix="hranitel-notation-")
    os.close(fd)
    try:
        ok, dur = synthesize(text, path)
        if not ok:
            return False, 0.0
        window = sound_mod.speech_enter()     # окно речи: никто не глушит
        try:
            # v1.11.0: чтение без лимита времени — запас таймаута от
            # ФАКТИЧЕСКОЙ длительности wav (dur от нормализации), +90 с
            # v1.14.5: dur теперь честный (заглушки espeak-заголовка
            # больше не читаются) — таймаут реально масштабируется.
            played, _perr = sound_mod._paplay(
                path, timeout=max(60, int(dur) + 90))
        finally:
            sound_mod.speech_exit()         # окно речи закрыто, mute возвращён
        if not played:
            logs.warn("notation", "paplay_failed")
            return False, dur
        logs.info("notation", "spoken", dur_s=round(dur, 1),
                  mute_window=window)
        return True, dur
    finally:
        try:
            os.unlink(path)   # речь не хранится даже временно (п.5)
        except OSError:
            pass


# ------------------------------------------------------------- данные

def build_payload(date_s, level, message, live, conf):
    """Данные дня — те же, что у вечернего вердикта + «прямо сейчас».

    Метрики собираются ТЕМИ ЖЕ сборщиками, что собирают отчёт для
    ИИ-судьи (report.collect_*), и проходят через ту же функцию
    judge._verdict_payload — нотационный ИИ видит день ровно так же,
    как вечерний судья, плюс живой момент.
    live — снапшот демона Пульса (работа «на ходу», штрафной день,
    остаток суток) — его у вечернего вердикта нет по определению.
    """
    import report as report_mod
    import judge as judge_mod
    import punish
    import cycle as cal
    ru = rules_mod.rules()
    pulse = report_mod.collect_pulse(date_s)
    aw = report_mod.collect_aw(date_s)
    bash = report_mod.collect_bash(date_s)
    git = report_mod.collect_git(date_s, conf.get("projects_dir", "~/проекты"))
    state = load_json(STATE_PATH)
    try:
        from datetime import datetime as _dt
        d = _dt.strptime(date_s, "%Y-%m-%d").date()
        cycle_label = cal.day_label(state, d)
    except ValueError:
        cycle_label = ""
    # бюджет потерь на сегодня — как report.build: штрафной день = 0
    if punish.penalty_active_for(state, date_s):
        budget_min = 0
    else:
        try:
            budget_min = int(state.get("loss_budget_minutes", 30))
        except (TypeError, ValueError):
            budget_min = 30
    m = {
        "date": date_s,
        "cycle": cycle_label,
        "work_s": pulse["work_s"],
        "norm_s": ru["norm_s"],
        "break_s": pulse["break_s"],
        "loss_s": pulse["loss_s"],
        "loss_reasons": pulse["loss_reasons"],
        "loss_budget_s": budget_min * 60,
        "captcha": pulse["captcha"],
        "predicts": pulse.get("predicts", []),
        "clock_jumps": pulse["clock_jumps"],
        "unuseful_s": pulse.get("unuseful_s", 0),
        "unuseful_hosts": pulse.get("unuseful_hosts", {}),
        # v1.12.0: приложения — те же данные, что у вердикта (п.1
        # задания: «всё то же, что для вердиктов в конце смены»)
        "app_ok_s": pulse.get("app_ok_s", 0),
        "app_ok_hosts": pulse.get("app_ok_hosts", {}),
        "app_gates": pulse.get("app_gates", {}),
        "unverified_s": pulse.get("unverified_s", 0),
        "top_domains": aw.get("top_domains", []),
        "keys_pressed": aw.get("keys_pressed", 0),
        "mouse_clicks": aw.get("mouse_clicks", 0),
        "bash_commands": bash.get("count"),
        "git_commits": git.get("commits"),
    }
    payload = judge_mod._verdict_payload(m)

    live = live or {}
    work_live = float(live.get("work_s_live", pulse["work_s"]))
    unuseful = float(live.get("unuseful_s", pulse.get("unuseful_s", 0)) or 0)
    clean = max(0.0, work_live - unuseful)
    norm_s = float(ru["norm_s"])
    remaining = live.get("remaining_s")
    penalty = bool(live.get("penalty"))
    state_word = {"work": "смена идёт, работа",
                  "break": "перерыв (таймер стоит)",
                  "none": "рабочий день НЕ начат",
                  "closed": "смена закрыта"}.get(live.get("state"), "?")
    now_block = (
        f"время {_to_local(now_wall()).strftime('%H:%M')}; "
        + (f"до полуночи {human(remaining)}; " if remaining is not None else "")
        + f"чистой работы на этот момент {human(clean)} "
        f"при норме {human(norm_s)} — не хватает {human(max(0.0, norm_s - clean))}; "
        f"смена: {state_word}; день "
        + ("ШТРАФНОЙ (бюджет потерь нулевой)"
           if penalty else "обычный"))
    return json.dumps(payload, ensure_ascii=False, indent=1), now_block


# ------------------------------------------------------------- запрос

def ask_critic(conf, data_json, now_block, level, message, memory=""):
    """Запрос к ИИ по ТЕМ ЖЕ API, что и вердикты (каскад судьи).

    memory — блок памяти критика из notation_memory.history_block()
    (v1.14.0): первая нотация получает памятку «базы пусты, не
    выдумывать», последующие — базу злопамятства, карту тёмной
    личности и правило пропорции. Пустая строка — памяти нет
    (например, сбой чтения баз): нотация работает как раньше.

    Возврат: (текст, meta) или (None, meta). Автомат защиты НЕ
    включаем: у нотации, как у апелляции, нет «следующего раза».
    """
    import judge as judge_mod
    messages = [
        {"role": "system", "content": NOTATION_SYSTEM},
        {"role": "user", "content": NOTATION_TASK.format(
            memory=(memory or "").strip() or "—",
            data=data_json, now_block=now_block,
            level=level or "?", message=(message or "").strip() or "—")},
    ]
    try:
        # v1.11.0: потолок вывода поднят практически до неба — длина
        # нотации не ограничена (прежде 1200); 8000 токенов ≈ полчаса
        # речи и больше, чем критик в силах написать за один ответ
        content, meta = judge_mod.api_chat_cascade(
            conf, messages, max_tokens=8000, use_breaker=False)
    except Exception as e:                       # сеть/JSON/ключи — не день
        logs.warn("notation", "api_error", error=str(e)[:120])
        return None, None
    if content is None:
        logs.warn("notation", "api_down",
                  errors=[str(e)[:120]
                          for e in (meta or {}).get("errors", [])[:3]],
                  tried=(meta or {}).get("tried", 0))
        return None, meta
    return content.strip(), meta


# ------------------------------------------------- отчёт в базы памяти

# v1.14.0: тот же критик (тот же system-промт) — но задача служебная:
# после прозвучавшей нотации зафиксировать добычу дня для двух баз
# памяти. Ответ — СТРОГО JSON: запись в базы идёт программно.
REPORT_TASK = """Твоя нотация только что прозвучала ученику в лицо.
Теперь зафиксируй добычу дня — короткий отчёт для двух баз памяти,
из которых ты сам будешь строить следующие нотации.

БАЗА ЗЛОПАМЯТСТВА (ключ "mistakes") — самые яркие косяки ученика
за СЕГОДНЯШНИЙ день: конкретные провалы из данных (недоработка
до нормы, сливы времени с доменами, сорванные или проигнорированные
капчи, нулевые команды в bash, отсутствие коммитов, простой
в разгар смены).

КАРТА ТЁМНОЙ ЛИЧНОСТИ (ключ "personality") — негативные черты
личности, которые видны в сегодняшнем дне: как ученик выглядит
в негативном свете как ЛИЧНОСТЬ (лень, бегство от сложного,
безответственность, самообман, привычка откладывать) — про лень
и характер, не про то, что человек не выбирает.

Требования к записям:
- лаконично: каждый пункт — ОДНА короткая строка, без воды;
- только то, что реально видно в данных и в прозвучавшей нотации;
  ничего не выдумывать; нечего фиксировать — пустой список;
- без мата: это служебная база, а не речь;
- до 7 пунктов про косяки, до 4 про личность.

Данные дня (те же, что были у нотации):
{data}

Твоя нотация (для справки):
{notation}

Ответь СТРОГО одним JSON-объектом без пояснений, без markdown,
без кодовых ограждений:
{{"mistakes": ["косяк", ...], "personality": ["черта", ...]}}"""


def _parse_report(text):
    """Ответ модели → (mistakes, personality). Любой мусор — ([], []).

    Модель любит оборачивать JSON в ```-ограждения и вводные фразы:
    вырезаем первый {...}-блок со сбалансированными скобками.
    Отчёт — не критичен: битый ответ просто ничего не добавит
    в базы (задание владельца: память желательна, но нотацию
    ронять не имеет права).
    """
    if not text:
        return [], []
    s = str(text).strip()
    # снять кодовые ограждения, если модель их всё же поставила
    s = re.sub(r"^```(?:json)?\s*|\s*```$", "", s, flags=re.I).strip()
    start = s.find("{")
    if start < 0:
        return [], []
    # сканер сбалансированных скобок: '{'/'}' внутри "…" не считаются
    # (in_str + esc), глубина 0 — конец первого объекта; всё после —
    # вводная фраза или второй JSON, отбрасывается
    depth = 0
    end = -1
    in_str = False
    esc = False
    for i, ch in enumerate(s[start:], start):
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                end = i
                break
    if end < 0:
        return [], []
    try:
        obj = json.loads(s[start:end + 1])
    except ValueError:
        return [], []
    if not isinstance(obj, dict):
        return [], []
    mistakes = obj.get("mistakes")
    personality = obj.get("personality")
    # совместимость: синонимы ключей (grudge/dark — как в базах)
    if mistakes is None:
        mistakes = obj.get("grudge")
    if personality is None:
        personality = obj.get("dark")
    return mistakes, personality


def ask_report(conf, data_json, notation_text):
    """Служебный запрос к тем же API: отчёт дня для баз памяти.

    Второй запрос той же активации критика (v1.14.0): вместе с самой
    нотацией («смена тактики», модуль 1/2). Возврат:
    (mistakes, personality) — списки (возможно пустые); любой сбой —
    ([], []): нотация уже прозвучала, память не имеет права ни на что
    повлиять.
    """
    import judge as judge_mod
    messages = [
        {"role": "system", "content": NOTATION_SYSTEM},
        {"role": "user", "content": REPORT_TASK.format(
            data=data_json,
            notation=(notation_text or "").strip() or "—")},
    ]
    try:
        # потолок 1200 токенов: отчёт — короткие списки, не речь;
        # use_breaker=False — автомат защиты не нужен: нотация уже
        # прозвучала, у этой активации нет «следующего раза»
        content, _meta = judge_mod.api_chat_cascade(
            conf, messages, max_tokens=1200, use_breaker=False)
    except Exception as e:                       # сеть/JSON/ключи — не день
        logs.warn("notation", "report_api_error", error=str(e)[:120])
        return [], []
    if content is None:
        logs.warn("notation", "report_api_down")
        return [], []
    return _parse_report(content)


# ------------------------------------------------------------- конвейер

def fire(level, message, live, conf=None):
    """Полный конвейер нотации. Вызывается демоном Пульса (фоновая нить).

    Порядок: память критика (v1.14.0) → данные (как у судьи) →
    ИИ-критик (те же API) → чистка → синтез → чтение вслух →
    (если услышана) отчёт дня в базы памяти. Текст нотации нигде
    не сохраняется (п.5 задания): живёт только в памяти процесса,
    wav стирается сразу после игры; в базы памяти уходят ТОЛЬКО
    лаконичные пункты отчёта, которые владелец приказал сохранять.
    Возврат: dict(spoke, reason, model, chars, dur_s, mem_g, mem_d) —
    метаданные для журнала фактов (БЕЗ текста); mem_g/mem_d — сколько
    записей добавлено в базу злопамятства/карту личности (0 — первая
    попытка сорвалась, отчёт пуст или сбой: следующий сигнал
    пересоберёт).
    """
    conf = conf or load_conf()
    # v1.14.6: сначала проверяем движок озвучки — без него текст всё
    # равно некому прочитать, а каждый сигнал предсказателя в обречённом
    # дне сжигал бы полный запрос к ИИ впустую. Сервер Pocket TTS
    # поднимает warmup при старте демона; если он не готов — честно
    # срывается и следующий сигнал попробует снова. Тестовый путь
    # HRANITEL_ESPEAK обходит проверку (автономные тесты).
    if not os.environ.get("HRANITEL_ESPEAK"):
        try:
            import tts_pocket
            if not tts_pocket.available():
                tts_pocket.warmup()
                return {"spoke": False, "reason": "tts", "model": "",
                        "chars": 0, "dur_s": 0.0, "mem_g": 0, "mem_d": 0}
        except Exception as e:                          # noqa: BLE001
            logs.warn("notation", "tts_check_failed", error=str(e)[:120])
            return {"spoke": False, "reason": "tts", "model": "",
                    "chars": 0, "dur_s": 0.0, "mem_g": 0, "mem_d": 0}
    elif not shutil.which(ESPEAK):
        # Только тестовый путь: в бою сюда не попадаем.
        return {"spoke": False, "reason": "espeak", "model": "",
                "chars": 0, "dur_s": 0.0, "mem_g": 0, "mem_d": 0}
    # v1.14.0: блок памяти критика — ДО запроса: пустые базы дают
    # памятку «первая нотация, не выдумывать», непустые — контекст.
    # Сбой чтения глушится: нотация важнее памяти.
    try:
        memory_block, _first = memory_mod.history_block()
    except Exception as e:
        logs.warn("notation", "memory_read_failed", error=str(e)[:120])
        memory_block = ""
    # данные дня — те же сборщики, что у вечернего вердикта, плюс
    # живой момент; сбой = конец попытки: без чисел критику нечем бить
    try:
        data_json, now_block = build_payload(
            live.get("date"), level, message, live, conf)
    except Exception as e:
        logs.warn("notation", "payload_failed", error=str(e)[:120])
        return {"spoke": False, "reason": "payload", "model": "",
                "chars": 0, "dur_s": 0.0, "mem_g": 0, "mem_d": 0}
    text, meta = ask_critic(conf, data_json, now_block, level, message,
                             memory=memory_block)
    if not text:
        return {"spoke": False, "reason": "api",
                "model": (meta or {}).get("model", ""),
                "chars": 0, "dur_s": 0.0, "mem_g": 0, "mem_d": 0}
    # чистка: Markdown/эмодзи → чистая речь; пусто после чистки —
    # говорить нечего, отчёт в базы не пишем
    text = clean_text(text)
    if not text:
        return {"spoke": False, "reason": "empty",
                "model": (meta or {}).get("model", ""),
                "chars": 0, "dur_s": 0.0, "mem_g": 0, "mem_d": 0}
    # «услышана» = ok от speak: синтез прошёл И paplay дочитал wav
    # до конца; синтез без воспроизведения — НЕ услышана, отчёт не пишем
    ok, dur = speak(text)
    # v1.14.0: отчёт в базы памяти — ТОЛЬКО после услышанной нотации
    # (задание владельца: «после каждой активации ИИ-критика, который
    # ЧИТАЕТ нотации»). Сорвавшаяся попытка ничего не копит: шанс
    # нотации не сгорел, следующий сигнал пересоберёт отчёт заново.
    saved = {"grudge": 0, "dark": 0}
    if ok:
        try:
            mistakes, personality = ask_report(conf, data_json, text)
            saved = memory_mod.remember(mistakes, personality,
                                        live.get("date"))
        except Exception as e:          # память не роняет факт нотации
            logs.warn("notation", "memory_report_failed",
                      error=str(e)[:120])
    return {"spoke": ok,
            "reason": "ok" if ok else "tts",
            "model": (meta or {}).get("model", ""),
            "chars": len(text), "dur_s": round(dur, 1),
            "mem_g": int(saved.get("grudge", 0) or 0),
            "mem_d": int(saved.get("dark", 0) or 0)}


def enabled(conf=None):
    """Выключатель фичи (конфиг notation = off). По умолчанию — вкл."""
    conf = conf if conf is not None else load_conf()
    return str(conf.get("notation", "on")).strip().lower() not in (
        "off", "0", "no", "нет", "выкл")
