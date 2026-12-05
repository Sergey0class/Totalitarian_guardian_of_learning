#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Звуковой сигнальщик Хранителя (v1.9.0, «Часть 5»).

Шесть сигналов (задание владельца 2026-12-02, «две фишки»):
  ОДНОРАЗОВЫЕ:
    smena_pass    — смена закрыта, норма выполнена (приятное сочетание)
    smena_fail    — смена закрыта, норма НЕ выполнена (неприятное)
    appeal_ok     — апелляция принята (приятное)
    appeal_reject — апелляция отклонена (неприятное)
  ЛУПЫ (до смены условия):
    captcha_loop  — висит АФК-капча в ШТРАФНОЙ день: неприятное
                    сочетание без остановки, пока капча не закрыта;
    site_loop     — активная вкладка на сайте, помеченном «не полезным»:
                    неприятный фон в ЛЮБОМ режиме, пока не ушёл с сайта.

Архитектура (почему демон, а не браузер):
  браузер играет звук через беззвучный во время наказания выход ОС —
  сигнал штрафного дня просто не был бы слышен. Поэтому играет сам
  демон Пульса через paplay: РЕШЕНИЕ ВЛАДЕЛЬЦА «фича работает
  независимо от запрета» — на время КАЖДОГО всплеска звука выход
  ненадолго размучивается и сразу глушится обратно (окно mute
  длится ровно столько, сколько играет всплеск). Беззвучное
  наказание при этом НЕ отменяется: между всплесками (и после них)
  выход снова заглушен, музыку «под прикрытием сигнала» слушать
  не получается — всплески со скважностью ~75 % делают это
  бессмысленным.

Безопасность слуха: файлы генерирует core/make_sounds.py (пики
≤ −2…−3 dBFS, лупы ≤ −4…−4.5 dBFS (v1.14.5 — просьба владельца
«громкость прибавить»; потолок по-прежнему ниже полной шкалы),
нет партиалей выше 4.5 кГц, атаки ≥ 5 мс);
параметры каждого файла проверяет tests/test_sounds.py.

Отказоустойчивость: любой сбой paplay/pactl глушится в журнал
(logs.warn) и НЕ ломает ни капчу, ни вердикт, ни день — сигнал
желателен, но не критичен. Все действия логируются в pulse.jsonl
через колбэк (типы sound_played / sound_loop_start / sound_loop_stop)
и телеметрию.

Ключевые структуры:
  LOOPS — лупы: имя → (файл, приоритет 1..9, пауза между всплесками,
  описание); меньший номер — выше приоритет (captcha_loop > site_loop);
  ONESHOTS — одноразовые: имя → (файл, описание);
  Director._requests — активные лупы (name → reason), _last_oneshot —
  mono-время последнего сигнала (дедуп 2 с);
  _SPEECH (Event) + _MUTE_LOCK + _MUTE_HOLDERS — окно речи нотации
  и счётчик держателей окна mute.

Инварианты:
  - mute трогаем только под _MUTE_LOCK и только сверившись с окном
    речи В МОМЕНТ перехода — иначе нотация в штрафной день замолкала
    через 0–60 с (P1-баг v1.11.0, закрыт);
  - окно mute открывается только при активном беззвучном наказании
    (_ban_active по свежему state.json) и возвращается последним
    держателем (_mute_release);
  - сбой paplay/pactl — logs.warn и дальше: день не роняется.
"""
import os
import signal
import subprocess
import threading
import time

import logs
import punish
import wsl as wsl_mod
from common import load_json, SOUNDS_DIR, STATE_PATH

PAPLAY = os.environ.get("HRANITEL_PAPLAY", "paplay")

# разрыв между всплесками лупа, с (для тестов — HRANITEL_SOUND_GAP_MS)
def _gap_s(default):
    """Пауза между всплесками лупа (с); переопределяется
    HRANITEL_SOUND_GAP_MS для тестов."""
    try:
        return max(0.01, int(os.environ.get("HRANITEL_SOUND_GAP_MS",
                                            int(default * 1000))) / 1000.0)
    except (TypeError, ValueError):
        return default


# name -> (файл, приоритет 1..9, пауза между всплесками с, описание)
LOOPS = {
    "captcha_loop": ("captcha_loop.wav", 1, _gap_s(0.45),
                     "АФК-капча в штрафной день"),
    "site_loop": ("site_loop.wav", 2, _gap_s(0.70),
                  "неполезный сайт в активной вкладке"),
}
ONESHOTS = {
    # v1.14.4 (баг-репорт №11): тест-сигнал — кнопка «Тест уведомления»
    # и стенд «Звуки» играют его для проверки цепочки (paplay → WSLg)
    "test": ("test_signal.wav", "проверка звуковой цепочки"),
    "smena_pass": ("smena_pass.wav", "норма выполнена"),
    "smena_fail": ("smena_fail.wav", "норма не выполнена"),
    "appeal_ok": ("appeal_ok.wav", "апелляция принята"),
    "appeal_reject": ("appeal_reject.wav", "апелляция отклонена"),
}


def file_path(name):
    """Полный путь до wav-файла сигнала (или None)."""
    spec = LOOPS.get(name) or ONESHOTS.get(name)
    if not spec:
        return None
    return os.path.join(SOUNDS_DIR, spec[0])


_ORIG_RUN = subprocess.run


def _run_audio(cmd, timeout=15, env=None):
    """Запуск аудио-команды; при таймауте убивает всю группу (включая runuser→paplay)."""
    if subprocess.run is not _ORIG_RUN:
        return subprocess.run(cmd, capture_output=True, text=True,
                              timeout=timeout, env=env)
    kw = dict(stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env)
    if os.name == "posix":
        kw["start_new_session"] = True
    proc = subprocess.Popen(cmd, **kw)
    try:
        out, err = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        if os.name == "posix":
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except OSError:
                pass
        else:
            proc.kill()
        proc.communicate()
        raise
    return subprocess.CompletedProcess(cmd, proc.returncode, out, err)


def _paplay(path, timeout=15):
    """Запустить paplay — окружение как у punish._pactl (WSLg/ученик).

    Возвращает (True, "") при успехе; при сбое — (False, причина:
    stderr/исключение). v1.14.4 (баг-репорт №7): причина возврщается
    вызывающему — тест-кнопка и стенд показывают ЧТО именно сломано,
    а не молчат.
    v1.14.5 (баг-репорт №1): в WSL сокет WSLg ищется wsl.pulse_env()
    (актуальный /mnt/wslg/PulseServer, ранняя схема — запасной);
    прежний жёсткий unix:/mnt/wslg/pulse/native на актуальных WSLg
    давал «Connection refused» из служб systemd — звука не было
    ни у теста уведомления, ни у лупа неполезных сайтов.
    v1.10.0: timeout — параметр: всплески сигналов ≤ 15 с, нотация
    же читает речь без лимита времени (core/notation.py, v1.11.0 —
    таймаут масштабируется от фактической длительности).
    """
    cmd = [PAPLAY, path]
    try:
        if wsl_mod.is_wsl():
            env = wsl_mod.pulse_env()
            r = _run_audio(cmd, timeout=timeout, env=env)
        else:
            env = None
            if os.geteuid() == 0 and PAPLAY == "paplay":
                user, uid = punish._student_uid()
                if user:
                    cmd = ["runuser", "-u", user, "--", "env",
                           f"XDG_RUNTIME_DIR=/run/user/{uid}",
                           f"PULSE_SERVER=unix:/run/user/{uid}/pulse/native",
                           PAPLAY, path]
            r = _run_audio(cmd, timeout=timeout, env=env)
        if r.returncode == 0:
            return True, ""
        err = ((r.stderr or "").strip() or f"код {r.returncode}")[:200]
        logs.warn("sound", "paplay_failed", file=os.path.basename(path),
                  error=err)
        return False, err
    except (OSError, subprocess.SubprocessError) as e:
        logs.warn("sound", "paplay_failed", file=os.path.basename(path),
                  error=str(e)[:120])
        return False, str(e)[:200]


def _set_mute(flag):
    """Быстрый mute/unmute всех выходов (БЕЗ касания state.json).

    Это НЕ punish.sound_mute/unmute: те восстанавливают сохранённые
    исходные состояния и рассчитаны на начало/конец наказания. Здесь —
    короткое окно на время всплеска: беззвучный режим в state.json
    не трогаем, беззвучие остаётся «включённым» всё время вне всплеска.
    """
    try:
        for sink in punish._sinks():
            punish._pactl(["set-sink-mute", sink, "1" if flag else "0"])
    except Exception as e:                    # звук не должен ронять день
        logs.warn("sound", "mute_window_failed", error=str(e)[:120])


def _ban_active():
    """Активно ли беззвучное наказание (по свежему state.json)."""
    try:
        return punish.sound_active(load_json(STATE_PATH))
    except (ValueError, OSError):
        return False


# v1.11.0-ревью (P1): окно речи нотации. Пока открыто, НИКТО больше
# не трогает mute: ежеминутный assert тика и «окно на всплеск» у
# лупов/одноразовых сигналов глушат выход ПРЯМО ПОСЕРЕДИНЕ речи
# (речь без лимита длины — минуты), и нотация в штрафной день
# замолкала через 0–60 с. Держит окно тот, кто его открыл
# (notation.speak), — он же и возвращает mute по окончании речи.
_SPEECH = threading.Event()
_MUTE_LOCK = threading.Lock()
_MUTE_HOLDERS = 0


def speech_hold(on):
    """Открыть/закрыть окно речи (нотация). Идемпотентно."""
    # единое окно речи: каждый переход mute обязан проверять флаг
    # В МОМЕНТ перехода — гонка ежеминутного mute против длящейся
    # нотации (P1-баг v1.11.0) закрыта именно этой проверкой
    if on:
        _SPEECH.set()
    else:
        _SPEECH.clear()


def speech_active():
    """Идёт ли прямо сейчас речь нотации (окно открыто)."""
    return _SPEECH.is_set()


def _mute_acquire():
    """Открыть окно mute (счётчик держателей). Возвращает (held, window)."""
    global _MUTE_HOLDERS
    with _MUTE_LOCK:
        window = _ban_active()
        # окно речи проверяется В МОМЕНТ перехода: нотация играет —
        # mute не трогаем, даже если беззвучие активно
        if speech_active() or not window:
            return False, window
        if _MUTE_HOLDERS == 0:
            _set_mute(False)
        _MUTE_HOLDERS += 1
        return True, True


def _mute_release(held):
    """Закрыть окно mute; вернуть mute только последнему держателю."""
    global _MUTE_HOLDERS
    if not held:
        return
    with _MUTE_LOCK:
        _MUTE_HOLDERS = max(0, _MUTE_HOLDERS - 1)
        if _MUTE_HOLDERS == 0 and not speech_active() and _ban_active():
            _set_mute(True)


def speech_enter():
    """Открыть окно речи и размутить выход при активном беззвучии."""
    with _MUTE_LOCK:
        _SPEECH.set()
        window = _ban_active()
        if window and _MUTE_HOLDERS == 0:
            _set_mute(False)
        return window


def speech_exit():
    """Закрыть окно речи и вернуть mute, если беззвучие действует."""
    with _MUTE_LOCK:
        _SPEECH.clear()
        if _MUTE_HOLDERS == 0 and _ban_active():
            _set_mute(True)


class Director:
    """Одиночные сигналы + лупы с приоритетом (капча важнее сайта).

    Поток-воркер один: лупы не накладываются (два «шлифовщика» сразу —
    бессмысленный шум), одноразовый сигнал может прозвучать поверх
    лупа (он короткий, 0.5–1.8 с). Владельцем потока является демон
    Пульса; при рестарте демона лупы стартуют заново по фактическому
    состоянию (капча/присутствие) — самовосстановление ≤ 30 с.
    """

    def __init__(self, on_event=None):
        """Каркас директора: колбэк журнала, пустые реестры; воркер
        поднимается лениво, при первом запросе."""
        self._on_event = on_event        # колбэк лога: (etype, **payload)
        self._lock = threading.Lock()
        self._requests = {}              # name -> reason (активные лупы)
        self._wake = threading.Event()
        self._last_oneshot = {}          # name -> mono-время (дедуп)
        # воркер один и ленивый: нет активных запросов — нет и нити
        self._worker = None

    # ---------------------------------------------------------- служебное
    def _log(self, etype, **payload):
        """Событие в журнал дня через колбэк; сбой колбэка глушится."""
        if self._on_event:
            try:
                self._on_event(etype, **payload)
            except Exception:
                pass                      # лог не критичен

    def _ensure_worker(self):
        """Поднять поток-воркер, если его ещё нет или он уже мёртв."""
        with self._lock:
            if self._worker is None or not self._worker.is_alive():
                self._worker = threading.Thread(
                    target=self._worker_loop, daemon=True,
                    name="hranitel-sound")
                self._worker.start()

    def _active_loop(self):
        """Имя самого приоритетного активного лупа (или None)."""
        with self._lock:
            if not self._requests:
                return None
            return min(self._requests,
                       key=lambda n: LOOPS[n][1] if n in LOOPS else 9)

    # ---------------------------------------------------------- интерфейс
    def play_event(self, name, reason=""):
        """Одноразовый сигнал — неблокирующе, в своей нити."""
        if name not in ONESHOTS:
            logs.warn("sound", "unknown_event", name=str(name)[:40])
            return False
        # дедуп: тот же сигнал в течение 2 с не проигрывается дважды
        now = time.monotonic()
        with self._lock:
            last = self._last_oneshot.get(name)
            if last is not None and now - last < 2.0:
                return True               # дубль события — не пугаем дважды
            self._last_oneshot[name] = now
        path = file_path(name)
        if not os.path.isfile(path):
            logs.warn("sound", "file_missing", path=str(path)[:160])
            return False

        def run():
            """Нить одноразового сигнала: окно mute → paplay → вернуть
            mute; в журнал дня — только успешное воспроизведение."""
            held, window = _mute_acquire()
            try:
                ok, _err = _paplay(path)
            finally:
                _mute_release(held)
            # событие в журнал дня — только об УСПЕШНОМ сигнале:
            # журнал — истина для судьи/эмулятора, «хотели, но не
            # смогло» — в warn-лог и доктор
            if ok:
                self._log("sound_played", name=name,
                          reason=str(reason)[:80], mute_window=window)
            else:
                logs.warn("sound", "play_failed", name=name)

        self._ensure_worker()             # воркер жив и дальше (лупы)
        threading.Thread(target=run, daemon=True,
                         name=f"hranitel-snd-{name}").start()
        return True

    def request_loop(self, name, on, reason=""):
        """Включить/выключить луп (идемпотентно; пробуждает воркер)."""
        if name not in LOOPS:
            logs.warn("sound", "unknown_loop", name=str(name)[:40])
            return False
        with self._lock:
            was = name in self._requests
            if on and not was:
                self._requests[name] = str(reason)[:80]
            elif not on and was:
                del self._requests[name]
            changed = on != was
        if changed:
            self._ensure_worker()
            # толчок воркеру: перечитать приоритет лупов немедленно
            self._wake.set()
        return True

    def loops_active(self):
        """Снимок активных лупов: копия name → reason."""
        with self._lock:
            return dict(self._requests)

    def stop_all(self):
        """Выключить всё (вызов при остановке демона не обязателен:
        нити daemon, но пригодится тестам)."""
        with self._lock:
            self._requests.clear()
        self._wake.set()

    # ---------------------------------------------------------- воркер
    def _worker_loop(self):
        """Воркер лупов: играет только самый приоритетный, всплеск за
        всплеском с паузой; без лупов — сон до будильника (≤ 30 с)."""
        current = None                    # что играет прямо сейчас
        warned_missing = None
        while True:
            # очередь лупов — не FIFO: из активных берётся самый
            # приоритетный (капча важнее сайта)
            want = self._active_loop()
            path = file_path(want) if want else None
            # нет файла — луп НЕ стартует (и события не пишет): журнал
            # дня остаётся чистым, сломанная установка видна в doctor
            # и warn-логах; как только файлы появятся (переустановка)
            # — очередной запрос включит луп
            if want and (not path or not os.path.isfile(path)):
                if warned_missing != want:
                    warned_missing = want
                    logs.warn("sound", "file_missing",
                              path=str(path)[:160])
                want = None
            else:
                warned_missing = None
            if want != current:
                if current is not None:
                    self._log("sound_loop_stop", name=current)
                current = want
                if current is not None:
                    self._log("sound_loop_start", name=current,
                              reason=self._requests.get(current, ""))
            if current is None:
                # пусто — спим до нового запроса, но ≤ 30 с:
                # самовосстановление лупов после рестарта демона
                self._wake.wait(timeout=30.0)
                self._wake.clear()
                continue
            path = file_path(current)
            # всплеск: [окно mute] → paplay → [вернуть mute] → пауза.
            # v1.11.0-ревью: во время речи нотации окно mute не трогаем
            # (иначе каждый всплеск глушил бы речь на своей границе)
            held, _window = _mute_acquire()
            try:
                ok, _err = _paplay(path)
            finally:
                _mute_release(held)
            if not ok:
                logs.dbg("sound", "loop_burst_failed", name=current)
            time.sleep(LOOPS[current][2])


# ------------------------------------------------- тест и диагностика (v1.14.4)

def probe_audio():
    """Диагностика звуковой цепочки БЕЗ воспроизведения (v1.14.4).

    Проверяет: наличие бинарников paplay/pactl, сокет WSLg (v1.14.5:
    оба известных пути + выбранный), ответ сервера PulseAudio
    (pactl info) и доступность каталога сигналов.
    Возвращает dict для телеметрии/доктора/UI. Воспроизведения НЕТ:
    самопроверка при старте демона не должна пугать звуком.
    """
    import shutil as _sh
    out = {"paplay": bool(_sh.which(PAPLAY)),
           "pactl": bool(_sh.which("pactl")),
           "wsl": bool(wsl_mod.is_wsl()),
           "wslg_socket": os.path.exists("/mnt/wslg/PulseServer")
                          or os.path.exists("/mnt/wslg/pulse/native"),
           "pulse_server": None,
           "sounds_dir": os.path.isdir(SOUNDS_DIR),
           "server": None, "error": ""}
    try:
        import subprocess as _sp
        env = dict(os.environ)
        if out["wsl"] and not env.get("PULSE_SERVER"):
            env["PULSE_SERVER"] = wsl_mod.pulse_server_pick(env)
        out["pulse_server"] = env.get("PULSE_SERVER")
        r = _sp.run(["pactl", "info"], capture_output=True, text=True,
                    timeout=6, env=env)
        if r.returncode == 0:
            for ln in (r.stdout or "").splitlines():
                if ln.startswith("Server Name"):
                    out["server"] = ln.split(":", 1)[1].strip()[:60]
        else:
            out["error"] = ((r.stderr or "").strip()
                            or f"pactl exit {r.returncode}")[:200]
    except (OSError, ValueError, _sp.SubprocessError) as e:
        out["error"] = str(e)[:200]
    return out


def play_test_signal(sync=True):
    """Сыграть тест-сигнал и вернуть честный результат (v1.14.4).

    Синхронно: для кнопки «Тест уведомления» и стенда важно знать,
    прозвучал ли звук на самом деле и почему нет. Окно mute — как у
    одноразовых сигналов (беззвучное наказание не глушит проверку).
    """
    path = file_path("test")
    if not path or not os.path.isfile(path):
        return {"ok": False, "error": "нет файла test_signal.wav"}
    held, window = _mute_acquire()
    try:
        ok, err = _paplay(path, timeout=10)
    finally:
        _mute_release(held)
    return {"ok": ok, "error": err, "mute_window": window}
