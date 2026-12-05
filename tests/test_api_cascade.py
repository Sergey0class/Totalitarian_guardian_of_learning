#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Каскад ИИ-судьи (v1.4.0) — боевые правила обхода API-точек.

Проверяется на НАСТОЯЩЕМ коде (core/judge.py, core/common.py) с
мок-серверами по протоколу OpenAI (/chat/completions):
  1) парсинг каскада из конфига (apiN_*) и обратная совместимость
     со старым одиночным api_base/api_key/model;
  2) порядок обхода: точка 1 молчит → отвечает точка 2;
  3) ретраи с паузой: 429/пусто дважды → успех на 3-й попытке
     (модель «в очереди», как glm);
  4) липкий «живой» маркер: последняя удачная пара пробуется ПЕРВОЙ;
  5) весь каскад молчит → meta.ok=False со списком ошибок; вечер
     честно пишет «НЕ ОТПРАВЛЕН через API» (+ API_инциденты.log,
     verdict.json api.status=down) — ЯВНОЕ уведомление;
  6) промпт судьи называет гугление/переключение вкладок работой
     (не потерями) — ИИ не «штрафует за секунды» в формулировках.

Запуск:  python3 tests/test_api_cascade.py
"""
import http.server
import json
import os
import shutil
import socket
import sys
import tempfile
import threading
from datetime import datetime, timezone

TMP = tempfile.mkdtemp(prefix="hranitel-cascade-")
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, ".."))
CORE = os.path.join(REPO, "core")

os.environ.update({
    "HRANITEL_STATE_DIR": os.path.join(TMP, "state"),
    "HRANITEL_JOURNAL_DIR": os.path.join(TMP, "journal"),
    "HRANITEL_CONF": os.path.join(TMP, "hranitel.conf"),
    "HRANITEL_HOME": os.path.join(TMP, "home"),
    "HRANITEL_DRY_RUN": "1",
    "HRANITEL_WIPE_DRY": "1",
    "HRANITEL_CORE_DIR": CORE,
})
sys.path.insert(0, CORE)

import common                                    # noqa: E402
import judge                                     # noqa: E402
import punish                                    # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, extra=""):
    if cond:
        PASSED.append(name)
        print(f"  ОК    {name}")
    else:
        FAILED.append(name)
        print(f"  ПАДА  {name}  {extra}")


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


class MockAPI(http.server.BaseHTTPRequestHandler):
    """Мок OpenAI-API: политика задаётся НА СЕРВЕРЕ (self.server.scene).

    fail_first_n — первые N запросов 429 (модель «в очереди»);
    models_seen  — список моделей (проверка порядка каскада);
    body_for     — dict модель → текст ответа.
    """

    def log_message(self, *a):
        pass

    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0) or 0)
        body = json.loads(self.rfile.read(n).decode())
        model = body["model"]
        sc = self.server.scene
        sc["models_seen"].append(model)
        if sc["fail_first_n"] > 0:
            sc["fail_first_n"] -= 1
            data = json.dumps({"error": {"message": "queued",
                                        "code": "rate_limited"}}).encode()
            self.send_response(429)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        content = sc["body_for"].get(model) or "ответ модели"
        data = json.dumps({"choices": [
            {"message": {"role": "assistant", "content": content}}]}
        ).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


class Server(http.server.ThreadingHTTPServer):
    daemon_threads = True


def serve(scene):
    port = free_port()
    srv = Server(("127.0.0.1", port), MockAPI)
    srv.scene = scene
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{port}/v1"


def no_sleep(_s):
    pass


# ---------------------------------------------------- 1) парсинг каскада
print("\n[1] Парсинг каскада из конфига")
conf = {
    "api1_base": "https://api.z.ai/api/paas/v4",
    "api1_key": "k1",
    "api1_models": "glm-4.7-flash, glm-4.5-flash, glm-4.6v-flash",
    "api1_retries": "4",
    "api1_retry_wait_s": "15",
    "api2_base": "https://api.kodikrouter.ru/v1",
    "api2_key": "k2",
    "api2_models": "particle-ai/particle-1:free, "
                   "nvidia/nemotron-3.5-super-vl:free",
    "api2_retries": "2",
}
points = common.api_cascade(conf)
check("каскад: две точки по порядку", [p["n"] for p in points] == [1, 2])
check("каскад: модели точки 1 (glm) распарсены",
      points[0]["models"] == ["glm-4.7-flash", "glm-4.5-flash",
                              "glm-4.6v-flash"], points[0])
check("каскад: ретраи/пауза точки 1 заданы (4 / 15)",
      points[0]["retries"] == 4 and points[0]["wait"] == 15.0)
check("каскад: точка 2 — дефолтная пауза",
      points[1]["retries"] == 2 and points[1]["wait"] == common.
      API_DEFAULT_RETRY_WAIT_S)

legacy = {"api_base": "http://x/v1", "api_key": "k", "model": "m1"}
lp = common.api_cascade(legacy)
check("совместимость: старый одиночный формат = одна точка",
      len(lp) == 1 and lp[0]["models"] == ["m1"])
check("совместимость: пустой конфиг = пустой каскад",
      common.api_cascade({}) == [])

# --------------------------------------- 2) отказоустойчивость порядка
print("\n[2] Порядок обхода: точка 1 молчит — отвечает точка 2")
srv1, base1 = serve({"fail_first_n": 999, "models_seen": [],
                     "body_for": {}})
srv2, base2 = serve({"fail_first_n": 0, "models_seen": [],
                     "body_for": {"m-живая": "ЖИВОЙ ОТВЕТ"}})
conf2 = {"api1_base": base1, "api1_key": "a", "api1_models": "m-мёртвая",
         "api1_retries": "2", "api1_retry_wait_s": "0",
         "api2_base": base2, "api2_key": "b", "api2_models": "m-живая",
         "api2_retries": "1", "api2_retry_wait_s": "0"}
content, meta = judge.api_chat_cascade(conf2, [
    {"role": "user", "content": "вопрос"}], max_tokens=100, sleep=no_sleep)
check("ответ взят со второй точки", content == "ЖИВОЙ ОТВЕТ", content)
check("meta называет живую точку и модель",
      meta.get("ok") and meta.get("model") == "m-живая"
      and "127.0.0.1" in (meta.get("endpoint") or ""), meta)
sticky = common.load_json(os.path.join(TMP, "state", "api_last_ok.json"))
check("липкий маркер записан (живая пара)",
      sticky.get("base") == base2 and sticky.get("model") == "m-живая",
      sticky)

# ------------------------------------------------ 3) ретраи «очереди»
print("\n[3] Ретраи: 429, 429, успех на 3-й попытке")
srv3, base3 = serve({"fail_first_n": 2, "models_seen": [],
                     "body_for": {"m-glm": "ОТВЕТ ПОСЛЕ ОЧЕРЕДИ"}})
conf3 = {"api1_base": base3, "api1_key": "k", "api1_models": "m-glm",
         "api1_retries": "3", "api1_retry_wait_s": "0"}
content, meta = judge.api_chat_cascade(conf3, [
    {"role": "user", "content": "вопрос"}], max_tokens=100, sleep=no_sleep)
check("ретраи добили модель «в очереди»", content == "ОТВЕТ ПОСЛЕ ОЧЕРЕДИ")
check("meta знает номер попытки (3)", meta.get("attempt") == 3, meta)

# ------------------------------------------------ 4) липкий — первым
print("\n[4] Липкий маркер: живая пара идёт ПЕРВОЙ")
srv4, base4 = serve({"fail_first_n": 0, "models_seen": [],
                     "body_for": {"m-a": "A", "m-b": "B"}})
judge._sticky_write(base4, "m-b")
conf4 = {"api1_base": base4, "api1_key": "k", "api1_models": "m-a, m-b",
         "api1_retries": "1", "api1_retry_wait_s": "0"}
judge.api_chat_cascade(conf4, [{"role": "user", "content": "?"}],
                       max_tokens=10, sleep=no_sleep)
check("первым опрошен липкий m-b (не m-a)",
      srv4.scene["models_seen"] and srv4.scene["models_seen"][0]
      == "m-b", srv4.scene["models_seen"])

# ------------------------------------------- 5) весь каскад молчит — явно
print("\n[5] Весь каскад молчит — явное «НЕ ОТПРАВЛЕН через API»")
srv5, base5 = serve({"fail_first_n": 999, "models_seen": [],
                     "body_for": {}})
conf5 = {"api1_base": base5, "api1_key": "k", "api1_models": "m-х",
         "api1_retries": "2", "api1_retry_wait_s": "0"}
content, meta = judge.api_chat_cascade(conf5, [
    {"role": "user", "content": "?"}], max_tokens=10, sleep=no_sleep)
check("ответа нет", content is None)
check("meta.ok=False со списком ошибок попыток",
      meta.get("ok") is False and len(meta.get("errors", [])) == 2
      and "попытка 1/2" in meta["errors"][0], meta)

# интеграционно: вечер судит день, API нет — причина честная
date_s = "2026-11-30"
jdir = os.environ["HRANITEL_JOURNAL_DIR"]
os.makedirs(jdir, exist_ok=True)
with open(os.path.join(jdir, f"{date_s}.json"), "w",
          encoding="utf-8") as f:
    json.dump({"metrics": {
        "date": date_s, "cycle": "Рабочий день 1 из 4",
        "work_s": 5 * 3600, "break_s": 0, "loss_s": 0,
        "loss_reasons": {"afk": 0, "captcha": 0}, "loss_budget_s": 1800,
        "norm_s": 8 * 3600, "captcha": {"shown": 0, "ok": 0, "fail": 0},
        "clock_jumps": [], "pages_count": 0}, "pages": []}, f)
with open(os.environ["HRANITEL_CONF"], "w", encoding="utf-8") as f:
    f.write(f"api1_base = {base5}\napi1_key = k\n"
            f"api1_models = m-х\napi1_retries = 1\n"
            f"api1_retry_wait_s = 0\nuser = student\n")
res = judge.judge(date_s, analysis=True)
check("вердикт FAIL по числам (недобор, ИИ молчит)",
      res["verdict"] == "FAIL", res.get("verdict"))
check("причина: запрос НЕ ОТПРАВЛЕН через API + вердикт локально",
      "НЕ ОТПРАВЛЕН через API" in res["reason"]
      and "локально" in res["reason"], res["reason"])
check("verdict.json: api.status = down",
      (res.get("api") or {}).get("status") == "down", res.get("api"))
check("журнал API_инциденты.log записан",
      os.path.exists(os.path.join(jdir, "API_инциденты.log")))
check("разбор наставника НЕ дописан (API молчал)",
      not os.path.exists(os.path.join(jdir, f"{date_s}.md")))

# --------------------------------------- 6) промпт: гугление = работа
print("\n[6] Промпт судьи: гугление/переключение вкладок — работа")
check("VERDICT_PROMPT называет учёт времени",
      "гугление" in judge.VERDICT_PROMPT
      and "РАБОТА, не потери" in judge.VERDICT_PROMPT)

# ------------------------------------------------------- итог
print()
print("=" * 70)
print(f"ИТОГО: {len(PASSED)} ОК, {len(FAILED)} ПАДА")
if FAILED:
    print("ПРОВАЛЕНЫ:")
    for n in FAILED:
        print("  -", n)
print("=" * 70)
shutil.rmtree(TMP, ignore_errors=True)
sys.exit(1 if FAILED else 0)
