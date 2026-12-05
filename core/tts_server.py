#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""v1.14.6: локальный сервер озвучки Pocket TTS (нотации Хранителя).

Зачем сервер, а не импорт в демоне: xVibePocketTTS тянет PyTorch и
модель ~458 МБ. Демон Пульса работает от root на системном Python;
вставлять туда тяжёлые зависимости нельзя. Поэтому модели живёт в
отдельном venv (/opt/hranitel/tts-venv), а этот сервер держит её в
памяти и отдаёт WAV по HTTP на 127.0.0.1.

    POST /tts {"text": "...", "voice": "male_deep"} -> audio/wav
    GET  /health -> {"ok": true}

Сервер запускается systemd-службой hranitel-tts.service. Первый старт
скачивает модель с Hugging Face (HF_HOME=/var/cache/hranitel/huggingface)
 и занимает несколько минут; дальше генерация — быстрее реального
времени на CPU.
"""
import argparse
import io
import json
import os
import threading
import time
import wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

os.environ.setdefault("HF_HOME", "/var/cache/hranitel/huggingface")
os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")

_tts = None
_tts_lock = threading.Lock()
_load_error = None


def _load():
    global _tts, _load_error
    if _tts is not None:
        return _tts
    with _tts_lock:
        if _tts is not None:
            return _tts
        try:
            from xvibe_pocket_tts import RussianTTS
            _tts = RussianTTS()
            # Прогрев: RUAccent грузит словарь при первом prepare_text,
            # а первый generate — компилирует путь. Делаем это один раз
            # на старте, чтобы первая нота не ждала полминуты.
            _tts.prepare_text("Прогрев голоса.")
            _tts.generate("Прогрев голоса.", voice="male_deep")
            _load_error = None
        except Exception as e:                        # noqa: BLE001
            _load_error = str(e)[:400]
            raise
    return _tts


def _wav_bytes(audio, sample_rate):
    import numpy as np
    arr = audio.detach().cpu().numpy() if hasattr(audio, "detach") \
        else np.asarray(audio)
    arr = np.asarray(arr, dtype="float32").reshape(-1)
    pcm = (np.clip(arr, -1.0, 1.0) * 32767.0).astype("<i2")
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(int(sample_rate))
        w.writeframes(pcm.tobytes())
    return buf.getvalue()


class Handler(BaseHTTPRequestHandler):
    server_version = "HranitelTTS/1.0"

    def log_message(self, fmt, *args):                # noqa: A003
        print("[tts]", fmt % args, flush=True)

    def _json(self, code, obj):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):                                  # noqa: N802
        if self.path == "/health":
            try:
                tts = _load()
                self._json(200, {"ok": True,
                                 "sample_rate": int(tts.sample_rate)})
            except Exception as e:                      # noqa: BLE001
                self._json(503, {"ok": False, "error": str(e)[:200]})
            return
        self._json(404, {"ok": False, "error": "unknown route"})

    def do_POST(self):                                 # noqa: N802
        if self.path != "/tts":
            self._json(404, {"ok": False, "error": "unknown route"})
            return
        try:
            n = int(self.headers.get("Content-Length") or 0)
            req = json.loads(self.rfile.read(n) or b"{}")
            text = str(req.get("text") or "").strip()
            voice = str(req.get("voice") or "male_deep").strip() or "male_deep"
            if not text:
                self._json(400, {"ok": False, "error": "пустой текст"})
                return
            tts = _load()
            with _tts_lock:
                audio = tts.generate(text, voice=voice)
            body = _wav_bytes(audio, tts.sample_rate)
            self.send_response(200)
            self.send_header("Content-Type", "audio/wav")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        except Exception as e:                          # noqa: BLE001
            self._json(500, {"ok": False, "error": str(e)[:300]})


def main():
    ap = argparse.ArgumentParser(description="Hranitel Pocket TTS server")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int,
                    default=int(os.environ.get("HRANITEL_TTS_PORT", "8791")))
    args = ap.parse_args()
    # Модель грузим до bind: health не должен отвечать раньше готовности.
    try:
        _load()
    except Exception as e:                              # noqa: BLE001
        print(f"[tts] загрузка модели не удалась: {e}", flush=True)
        # Не держим порт с незагруженной моделью: systemd перезапустит
        # службу, а daemon/stand увидят честный отказ.
        raise SystemExit(1)
    srv = ThreadingHTTPServer((args.host, args.port), Handler)
    print(f"[tts] слушаю http://{args.host}:{args.port}", flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
