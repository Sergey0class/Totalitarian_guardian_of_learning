#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""v1.14.6: озвучка нотаций — Pocket TTS (русский, CPU).

Единственный движок нотаций. espeak-ng удалён по требованию владельца:
голос ИИ-критика теперь всегда естественный, «железного» запасного
больше нет. Если сервер озвучки не поднялся — нотация честно
срывается с причиной в журнале (вместо плохого голоса).

Архитектура: model живёт в отдельном venv (/opt/hranitel/tts-venv)
и отдельном процессе tts_server.py (systemd hranitel-tts.service).
Демон Пульса и стенды ходят в него по HTTP на 127.0.0.1:8791 и получают
готовый WAV. Так PyTorch/модель не таскаются в системный Python демона,
а модель грузится один раз и держится в памяти.

Ручной запуск сервера (для теста):
    /opt/hranitel/tts-venv/bin/python /opt/hranitel/core/tts_server.py
"""
import json
import os
import subprocess
import threading
import time
import urllib.error
import urllib.request
import wave

SERVER = os.environ.get("HRANITEL_TTS_URL", "http://127.0.0.1:8791").rstrip("/")
VENV_PY = os.environ.get(
    "HRANITEL_TTS_PYTHON", "/opt/hranitel/tts-venv/bin/python")
SERVER_PY = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                         "tts_server.py")
START_LOCK = threading.Lock()


def _health(timeout=1.5):
    try:
        with urllib.request.urlopen(SERVER + "/health", timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))
    except (urllib.error.URLError, OSError, ValueError):
        return None


def available():
    """Сервер озвучки жив и модель загружена?"""
    h = _health()
    return bool(h and h.get("ok"))


def service_state():
    """Состояние systemd-службы hranitel-tts (v1.14.8).

    Возвращает 'active'/'activating'/'failed'/'inactive' или 'unknown'
    (systemd недоступен — песочница/ручной запуск). Нужно, чтобы
    отличить «служба ЖИВА, но грузит модель в память» (порт
    привязывается ПОСЛЕ загрузки модели — это норма первые минуты
    после старта WSL) от «служба упала/перезапускается».
    """
    try:
        r = subprocess.run(
            ["systemctl", "is-active", "hranitel-tts"],
            capture_output=True, text=True, timeout=3)
        return (r.stdout or "").strip().lower() or "unknown"
    except (OSError, subprocess.SubprocessError):
        return "unknown"


def journal_tail(lines=4):
    """Последние строки журнала службы (для подсказок доктора, v1.14.8).

    Лучшее усилие: нет journalctl/прав — пустая строка.
    """
    try:
        r = subprocess.run(
            ["journalctl", "-u", "hranitel-tts",
             "-n", str(int(lines)), "--no-pager", "-q"],
            capture_output=True, text=True, timeout=3)
        return (r.stdout or "").strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def _spawn():
    """Поднять tts_server.py, если он не запущен (например, стенд).

    v1.14.8: если systemd-служба уже грузит модель — НЕ плодим второй
    процесс (дважды модель в RAM на ноуте ни к чему), просто ждём
    готовности. Самостоятельный Popen — только когда systemd рядом нет
    (песочница/ручной запуск).
    """
    with START_LOCK:
        if _health():
            return True
        state = service_state()
        if state in ("active", "activating", "failed"):
            # службой владеет systemd (failed — Restart=always поднимет
            # снова): ждём, второй процесс не стартуем
            deadline = time.time() + 180
            while time.time() < deadline:
                if _health():
                    return True
                time.sleep(1)
            return False
        if not (os.path.isfile(VENV_PY) and os.path.isfile(SERVER_PY)):
            return False
        try:
            log = open("/tmp/hranitel-tts-server.log", "ab")
        except OSError:
            log = subprocess.DEVNULL
        try:
            subprocess.Popen(
                [VENV_PY, SERVER_PY],
                stdout=log, stderr=subprocess.STDOUT,
                start_new_session=True)
        except OSError:
            return False
        # Модель грузится до bind: ждём до 3 минут (первый старт качает
        # модель с Hugging Face).
        deadline = time.time() + 180
        while time.time() < deadline:
            if _health():
                return True
            time.sleep(1)
        return False


def warmup():
    """Прогреть сервер в фоне (демон вызывает при старте)."""
    def _run():
        try:
            _spawn()
        except Exception:                              # noqa: BLE001
            pass
    threading.Thread(target=_run, daemon=True,
                     name="hranitel-tts-warmup").start()


def synthesize(text, out_path, voice=None):
    """Текст → WAV (24 кГц, mono, 16 бит). (ok, dur_s, error)."""
    if not _health():
        if not _spawn():
            return False, 0.0, "сервер Pocket TTS не запущен"
    payload = json.dumps({
        "text": text,
        "voice": (voice or os.environ.get("HRANITEL_TTS_VOICE")
                  or "male_deep"),
    }, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        SERVER + "/tts", data=payload,
        headers={"Content-Type": "application/json; charset=utf-8"},
        method="POST")
    try:
        with urllib.request.urlopen(req, timeout=600) as r:
            body = r.read()
    except urllib.error.HTTPError as e:
        try:
            err = json.loads(e.read().decode("utf-8")).get("error", "")
        except Exception:                              # noqa: BLE001
            err = ""
        return False, 0.0, f"HTTP {e.code}: {err}"[:200]
    except (urllib.error.URLError, OSError) as e:
        return False, 0.0, str(e)[:200]
    if len(body) < 44:
        return False, 0.0, "пустой ответ сервера озвучки"
    with open(out_path, "wb") as f:
        f.write(body)
    try:
        with wave.open(out_path, "rb") as w:
            dur = w.getnframes() / float(w.getframerate() or 1)
    except (wave.Error, OSError):
        dur = 0.0
    return True, dur, ""


if __name__ == "__main__":
    import sys
    import tempfile
    text = sys.argv[1] if len(sys.argv) > 1 else \
        "Проверка голоса Хранителя. Нотация звучит."
    voice = sys.argv[2] if len(sys.argv) > 2 else "male_deep"
    out = os.path.join(tempfile.gettempdir(), "hranitel-tts-test.wav")
    ok, dur, err = synthesize(text, out, voice)
    if not ok:
        print("ОШИБКА:", err)
        sys.exit(1)
    print(f"OK: {out} ({dur:.1f} с, голос {voice})")
