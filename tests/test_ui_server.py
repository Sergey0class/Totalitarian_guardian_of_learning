#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Тесты Web UI & JSON API сервера Хранителя (core/ui_server.py), v1.8.0.

Обновление патча v1.8.0:
  - защита Origin/Host/Content-Type (дефект rc: сервер 8788 принимал
    любые POST — чужой сайт мог обнулить правила года);
  - /api/init через общий core/init_year.py (дефект rc: запись state
    напрямую, минуя логику мастера);
  - новые маршруты: /api/ext/state, /api/notifications/read,
    /api/site-marks(+set), /api/xp-history, /api/service-logs,
    /api/browser/launch;
  - П2 «видео» удалён: действие video больше не принимается.

Запуск:  python3 tests/test_ui_server.py — автономный офлайн-суит:
поднимает живой ui_server на 127.0.0.1 во временном каталоге и бьёт
по маршрутам настоящими HTTP-запросами (итог — в последней строке).
"""
import json
import os
import shutil
import sys
import tempfile
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

ROOT = tempfile.mkdtemp(prefix="hranitel-ui-test-")
os.environ["HRANITEL_STATE_DIR"] = os.path.join(ROOT, "state")
os.environ["HRANITEL_JOURNAL_DIR"] = os.path.join(ROOT, "journal")
os.environ["HRANITEL_CONF"] = os.path.join(ROOT, "hranitel.conf")
os.environ["HRANITEL_PAGES_DB"] = os.path.join(ROOT, "pages.db")
os.environ["HRANITEL_SOCKET"] = os.path.join(ROOT, "pulse.sock")
os.environ["HRANITEL_LOG_DIR"] = os.path.join(ROOT, "logs")
os.environ["HRANITEL_AGENT_LOG_DIR"] = os.path.join(ROOT, "logs")
os.environ["HRANITEL_UI_PREFS"] = os.path.join(ROOT, "state", "shared", "ui_prefs.json")
os.environ["HRANITEL_NOTIFICATIONS_LOG"] = os.path.join(ROOT, "state", "shared", "notifications.jsonl")
os.environ["HRANITEL_ARCHIVE_ANY_DIR"] = "1"
os.environ["HRANITEL_EMULATION"] = "1"
os.environ["HRANITEL_LOCAL_JUDGE"] = "1"

CORE_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "core"))
sys.path.insert(0, CORE_DIR)

import seed_demo   # noqa: E402
import ui_server   # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, extra=""):
    if cond:
        PASSED.append(name)
        print(f"  ОК    {name}")
    else:
        FAILED.append(name)
        print(f"  ПАДА  {name}  {extra}")


def req(base, method, path, payload=None, headers=None):
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    hdrs = {"Content-Type": "application/json"} if data is not None else {}
    if headers:
        hdrs.update(headers)
    r = urllib.request.Request(base + path, data=data, method=method,
                               headers=hdrs)
    try:
        with urllib.request.urlopen(r, timeout=10) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read().decode("utf-8"))
        except ValueError:
            return e.code, {}


def main():
    print("=" * 72)
    print("ТЕСТ WEB UI & JSON API (ui_server.py) — v1.8.0")
    print("=" * 72)
    seed_demo.seed(ROOT)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), ui_server.UIHandler)
    port = srv.server_address[1]
    base = f"http://127.0.0.1:{port}"
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()

    try:
        code, snap = req(base, "GET", "/api/snapshot")
        check("GET /api/snapshot отдаёт 200 и все секции",
              code == 200 and all(k in snap for k in ("status", "rules", "conf", "uiPrefs", "notifications", "calendar", "journal", "doctor", "yearCheck", "logs")))
        check("journal содержит punishDetail, а logs содержит apiIncidents",
              isinstance(snap["journal"].get("punishDetail"), dict) and len(snap["logs"].get("apiIncidents", [])) >= 1)
        check("snapshot.status: unuseful и shift_not_started на месте (v1.8.0)",
              "unuseful" in snap["status"]
              and "clean_work_s" in snap["status"]["unuseful"]
              and isinstance(snap["status"].get("shift_not_started"), bool))
        check("в правилах НЕТ video_* (П2 удалён), есть useful_domains (v1.8.0)",
              all(not x["key"].startswith("video_") for x in snap["rules"]["items"])
              and any(x["key"] == "useful_domains" for x in snap["rules"]["items"]))

        # ---------------------------------------------- защита (v1.8.0)
        c_evil, _ = req(base, "POST", "/api/rules/set", {"key": "norm_hours", "value": "1"},
                        headers={"Origin": "https://evil.example"})
        check("POST с чужим Origin отклонён (403)", c_evil == 403)

        c_null, _ = req(base, "POST", "/api/rules/set", {"key": "norm_hours", "value": "1"},
                        headers={"Origin": "null"})
        check("POST с Origin: null отклонён (403)", c_null == 403)

        r = urllib.request.Request(base + "/api/health", method="GET",
                                   headers={"Host": "evil.example"})
        try:
            urllib.request.urlopen(r, timeout=5)
            c_host = 200
        except urllib.error.HTTPError as e:
            c_host = e.code
        check("GET с чужим Host отклонён (403, анти-DNS-rebinding)", c_host == 403)

        # не-JSON POST: локальный клиент, но Content-Type текстовый
        rq = urllib.request.Request(base + "/api/rules/set",
                                    data=b"x=1",
                                    method="POST",
                                    headers={"Content-Type": "text/plain"})
        try:
            urllib.request.urlopen(rq, timeout=5)
            c_ct = 200
        except urllib.error.HTTPError as e:
            c_ct = e.code
        check("POST с Content-Type text/plain отклонён (415)", c_ct == 415)

        c_ext, res_ext = req(base, "POST", "/api/pulse/action",
                             {"cmd": "agent_seen"},
                             headers={"Origin": "chrome-extension://testid"})
        check("POST от расширения (chrome-extension://) разрешён",
              c_ext == 200 and res_ext.get("ok"))

        # ---------------------------------------- базовые GET маршруты
        c_pg, pg = req(base, "GET", "/api/pages?q=stepik")
        check("GET /api/pages фильтрует базу страниц",
              c_pg == 200 and pg.get("dbExists") and len(pg.get("items", [])) >= 1)

        c_yc, yc = req(base, "GET", "/api/year-check")
        check("GET /api/year-check отдаёт статус года и архива",
              c_yc == 200 and yc.get("year_day") is not None and yc.get("archive_ok") is True)

        c_dc, dc = req(base, "GET", "/api/docs")
        check("GET /api/docs возвращает инструкцию",
              c_dc == 200 and dc.get("ok") and "Хранитель оболочки" in (dc.get("content") or ""))

        # ---------------------------------------- новые маршруты v1.8.0
        c_es, es = req(base, "GET", "/api/ext/state")
        check("GET /api/ext/state — компактный статус для расширения",
              c_es == 200 and es.get("ok")
              and all(k in es for k in ("state", "shift_not_started", "captcha",
                                        "notifications", "site_beat_s",
                                        "clean_work_s", "xp_norm")))

        c_xp, xp = req(base, "GET", "/api/xp-history")
        check("GET /api/xp-history — точки вердиктов и текущий XP",
              c_xp == 200 and xp.get("ok") and isinstance(xp.get("points"), list)
              and isinstance(xp.get("current"), (int, float)))

        c_sm, sm = req(base, "GET", "/api/site-marks")
        check("GET /api/site-marks — метки и белый список",
              c_sm == 200 and sm.get("ok") and isinstance(sm.get("marks"), list))

        c_sl, sl = req(base, "GET", "/api/service-logs?unit=pulse")
        check("GET /api/service-logs?unit=pulse — журнал службы",
              c_sl == 200 and sl.get("ok") and "hranitel-pulse" in (sl.get("unit") or ""))

        c_sl_bad, _ = req(base, "GET", "/api/service-logs?unit=nosuch")
        check("GET /api/service-logs с неизвестной службой — ошибка",
              c_sl_bad == 200 and not req(base, "GET", "/api/service-logs?unit=nosuch")[1].get("ok"))

        c_bl, bl = req(base, "POST", "/api/browser/launch", {})
        check("POST /api/browser/launch отвечает (эмуляция или запуск)",
              c_bl == 200 and bl.get("ok", False) is True or bl.get("emulated"))

        # ---------------------------------------- действия дня
        c, res = req(base, "POST", "/api/pulse/action", {"cmd": "trigger_check", "kind": "sudden"})
        check("POST trigger_check активирует проверку присутствия", c == 200 and res.get("ok"))

        _, st1 = req(base, "GET", "/api/status")
        check("status.captcha.pending стал True", st1.get("captcha", {}).get("pending") is True)

        c, res = req(base, "POST", "/api/pulse/action", {"cmd": "captcha_ok"})
        check("POST captcha_ok снимает проверку", c == 200 and res.get("ok"))

        c, res = req(base, "POST", "/api/pulse/action", {"cmd": "break"})
        check("POST break переводит в перерыв", c == 200 and res.get("ok"))

        c, res = req(base, "POST", "/api/pulse/action", {"cmd": "back"})
        check("POST back возвращает в работу", c == 200 and res.get("ok"))

        c_v, _ = req(base, "POST", "/api/pulse/action",
                     {"cmd": "video", "playing": True, "host": "stepik.org"})
        check("POST video больше НЕ принимается (П2 удалён)", c_v == 400)

        # ---------------------------------------- визуальные настройки
        c, res = req(base, "POST", "/api/ui-prefs", {
            "theme": "dark",
            "accentColor": "cobalt",
            "fontScale": "large",
            "timeFormat": "hhmm",
            "visibleWidgets": {"recentEvents": False, "xpHistory": True},
            "notifications": {"soundEnabled": False},
        })
        check("POST /api/ui-prefs сохраняет тему, fontScale, виджеты и уведомления",
              c == 200 and res["uiPrefs"]["theme"] == "dark"
              and res["uiPrefs"]["fontScale"] == "large"
              and res["uiPrefs"]["visibleWidgets"]["recentEvents"] is False
              and res["uiPrefs"]["notifications"]["soundEnabled"] is False)
        check("в настройках НЕТ toastDurationSec (автоскрытие удалено)",
              "toastDurationSec" not in res["uiPrefs"]["notifications"])

        # ---------------------------------------- правила года
        c_bad, _ = req(base, "POST", "/api/rules/set", {"key": "norm_hours", "value": "99"})
        check("POST /api/rules/set отклоняет невалидный norm_hours=99", c_bad == 400)

        c_ok, r_ok = req(base, "POST", "/api/rules/set",
                         {"updates": {"norm_hours": "7",
                                      "useful_domains": "stepik.org,coursera.org"}})
        check("POST /api/rules/set сохраняет валидные правила и useful_domains",
              c_ok == 200 and any(x["key"] == "norm_hours" and str(x["value"]) == "7"
                                  for x in r_ok["rules"]["items"])
              and any(x["key"] == "useful_domains"
                      and "stepik.org" in str(x["value"])
                      for x in r_ok["rules"]["items"]))

        # ---------------------------------------- конфиг и каскад API
        c, res = req(base, "POST", "/api/conf/set", {"send_page_text": False, "tz": "UTC"})
        check("POST /api/conf/set обновляет конфиг и приватность",
              c == 200 and res["conf"]["general"]["send_page_text"] is False and res["conf"]["general"]["tz"] == "UTC")

        c, res = req(base, "POST", "/api/api-cascade/add", {
            "base": "https://example.invalid/v1", "key": "k-demo", "models": "m1", "retries": "1", "wait": "2", "timeout": "15"
        })
        added_ep = res.get("conf", {}).get("apiCascade", [])[-1] if res.get("ok") else {}
        check("POST /api/api-cascade/add добавляет точку с timeout",
              c == 200 and added_ep.get("base") == "https://example.invalid/v1" and added_ep.get("timeout") == 15)

        if added_ep.get("n"):
            c_rm, res_rm = req(base, "POST", "/api/api-cascade/remove", {"n": added_ep["n"]})
            check("POST /api/api-cascade/remove удаляет точку API",
                  c_rm == 200 and all(ep["n"] != added_ep["n"] for ep in res_rm["conf"]["apiCascade"]))

        c_rb, _ = req(base, "POST", "/api/api-cascade/reset-breaker", {})
        check("POST /api/api-cascade/reset-breaker отвечает 200", c_rb == 200)

        # ---------------------------------------- уведомления
        c, res = req(base, "POST", "/api/notifications/test", {"title": "Проверка 1", "severity": "warn"})
        check("POST /api/notifications/test создаёт уведомление", c == 200 and res.get("ok"))
        c, res2 = req(base, "POST", "/api/notifications/test", {"title": "Проверка 2", "severity": "info"})
        check("второе тестовое уведомление тоже создано", c == 200 and res2.get("ok"))
        ids = [res["notification"]["id"], res2["notification"]["id"]]
        c, rr = req(base, "POST", "/api/notifications/read", {"ids": [ids[0]]})
        check("POST /api/notifications/read закрывает ПО ОДНОМУ (v1.8.0)",
              c == 200 and rr.get("count") == 1)
        _, notifs = req(base, "GET", "/api/notifications")
        by_id = {n["id"]: n for n in notifs["items"]}
        check("закрытое прочитано, второе — нет",
              by_id.get(ids[0], {}).get("read") is True
              and by_id.get(ids[1], {}).get("read") is False)
        c, _ = req(base, "POST", "/api/notifications/read-all", {})
        check("POST /api/notifications/read-all отмечает все", c == 200)

        # уникальные id при двух уведомлениях за одну миллисекунду
        check("id уведомлений уникальны (v1.8.0)",
              len({res["notification"]["id"], res2["notification"]["id"]}) == 2)

        # ---------------------------------------- метки сайтов из UI
        c, res = req(base, "POST", "/api/site-marks/set",
                     {"host": "vk.com", "section": "", "useful": False})
        check("POST /api/site-marks/set ставит метку «весь сайт»",
              c == 200 and res.get("ok"))
        _, sm2 = req(base, "GET", "/api/site-marks")
        vk = next((m for m in sm2["marks"] if m["host"] == "vk.com"), None)
        check("метка vk.com видна в списке с источником ui",
              vk is not None and vk["useful"] is False and vk["source"] == "ui")

        # ---------------------------------------- график, отпуск, вечер
        c, res = req(base, "POST", "/api/schedule", {"work_days": 5, "rest_days": 2})
        check("POST /api/schedule меняет график при снятом кулдауне", c == 200 and res.get("ok"))

        c, res = req(base, "POST", "/api/vacation", {"days": 1})
        check("POST /api/vacation оформляет отпуск", c == 200 and res.get("ok"))

        c, res = req(base, "POST", "/api/pulse/action", {"cmd": "close_day"})
        check("POST close_day закрывает день и формирует отчёт", c == 200 and res.get("ok"))

        c, res = req(base, "POST", "/api/summary", {"period": "month"})
        check("POST /api/summary генерирует сводку", c == 200 and res.get("ok") and bool(res.get("content")))

        c, doc = req(base, "GET", "/api/doctor")
        check("GET /api/doctor возвращает checks", c == 200 and len(doc.get("checks", [])) >= 6)

        # -------------------------------- агент и общие файлы (shared)
        # Дефект rc-сборки: агент сеанса собирал свои пути к ui_prefs /
        # notifications в STATE_DIR (root:root 750) и молча не мог ни
        # читать настройки, ни писать уведомления. Регрессия: пути
        # обязаны прийти из common.py (каталог shared).
        import importlib.util
        _spec = importlib.util.spec_from_file_location(
            "pulse_agent_under_test",
            os.path.join(CORE_DIR, "pulse-agent.py"))
        pa = importlib.util.module_from_spec(_spec)
        _spec.loader.exec_module(pa)
        check("агент читает ui_prefs/notifications из shared (как UI)",
              os.path.abspath(pa.UI_PREFS_PATH)
              == os.path.abspath(ui_server.UI_PREFS_PATH)
              and os.path.abspath(pa.NOTIFICATIONS_LOG)
              == os.path.abspath(ui_server.NOTIFICATIONS_LOG),
              f"agent: {pa.UI_PREFS_PATH} / {pa.NOTIFICATIONS_LOG}")
        pa._log_notif("test", "Проверка", "запись агента в shared")
        wrote = False
        try:
            with open(pa.NOTIFICATIONS_LOG, encoding="utf-8") as f:
                wrote = "запись агента в shared" in f.read()
        except OSError:
            pass
        check("агент дописывает уведомление в общий журнал", wrote)
        c, last = req(base, "GET", "/api/notifications")
        check("уведомление агента видно в UI",
              any(n.get("message") == "запись агента в shared"
                  for n in last.get("items", [])))

        # ------------------------- гонка: append агента vs перезапись UI
        # v1.8.0-ревью: mark_notifications_read перечитывает и пишет файл;
        # параллельный append_event (так пишет агент) обязан выживать.
        import common as common_mod
        nlog = ui_server.NOTIFICATIONS_LOG
        common_mod.append_event(nlog, {"id": "race-seed", "read": False})
        raced_ids = []
        stop = threading.Event()

        def _agent_writer():
            i = 0
            while not stop.is_set():
                i += 1
                ev = {"id": f"race-{i}", "kind": "race", "read": False}
                common_mod.append_event(nlog, ev)
                raced_ids.append(ev["id"])

        th = threading.Thread(target=_agent_writer, daemon=True)
        th.start()
        for _ in range(30):
            ui_server.mark_notifications_read(None)
        stop.set(); th.join(timeout=5)
        with open(nlog, encoding="utf-8") as f:
            survived = {json.loads(l).get("id")
                        for l in f if l.strip()}
        check("гонка: все append агента выжили при перезаписях",
              all(i in survived for i in raced_ids),
              f"потеряно: {sorted(set(raced_ids) - survived)[:5]}")
        ui_server.mark_notifications_read(None)
        check("гонка: финальная отметка прочитала всё",
              all(n.get("read")
                  for n in ui_server.read_notifications(limit=1000)))

        # ------------------------- потолок журнала уведомлений
        # Непрочитанные уведомления не должны расти файл бесконечно:
        # после порога сервер урезает журнал до последних KEEP строк.
        ui_server._NOTIF_THRESHOLD = 40       # сжать порог для теста
        ui_server._NOTIF_KEEP = 25
        for i in range(60):
            ui_server.append_notification("cap", f"Потолок {i}",
                                          "проверка ротации")
        with open(nlog, encoding="utf-8") as f:
            n_lines = sum(1 for l in f if l.strip())
        check("потолок: журнал не превышает порог",
              n_lines <= ui_server._NOTIF_THRESHOLD, f"строк: {n_lines}")
        check("потолок: ротация реально сработала (ранние выпали)",
              not any(n.get("title") == "Потолок 0"
                      for n in ui_server.read_notifications(limit=1000)))
        check("потолок: последние уведомления сохранились",
              any(n.get("title") == "Потолок 59"
                  for n in ui_server.read_notifications(limit=1000)))

    finally:
        srv.shutdown()
        shutil.rmtree(ROOT, ignore_errors=True)

    print(f"\nИТОГ: {len(PASSED)} ок, {len(FAILED)} падений")
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
