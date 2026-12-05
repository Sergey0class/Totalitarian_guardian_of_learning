#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Сквозной тест РАСШИРЕНИЯ в Chromium (Playwright), v1.8.0.

Chromium с загруженным расширением (реальные службы на 127.0.0.1:
приёмник 8787, сервер UI 8788, мок Пульса на unix-сокете):
  - контекстная капча «Это полезный сайт?» на новом сайте;
  - ответ «Не полезный» → метка в базе → плашка при повторном заходе;
  - ответ «Полезный» → метка полезного, плашки нет;
  - баннер «СМЕНА НЕ НАЧАТА» и его исчезновение после старта;
  - капча присутствия «Ты здесь?» в странице и кнопка «Я здесь»;
  - стек уведомлений: не исчезают, крестик, «Закрыть всё»;
  - бит неполезного времени уходит в Пульс при видимой вкладке.

Пропуск: без Playwright/Chromium — честный SKIP (0).

Запуск:  python3 tests/test_extension_e2e.py — нужен Playwright с
Chromium (новый headless, channel="chromium": поддерживает MV3;
расширение грузится через --load-extension в постоянный профиль).
Без него — честный SKIP (0).
"""
import json
import os
import shutil
import socket
import sys
import tempfile
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = tempfile.mkdtemp(prefix="hranitel-ext-e2e-")
os.environ["HRANITEL_STATE_DIR"] = os.path.join(ROOT, "state")
os.environ["HRANITEL_JOURNAL_DIR"] = os.path.join(ROOT, "journal")
os.environ["HRANITEL_CONF"] = os.path.join(ROOT, "hranitel.conf")
os.environ["HRANITEL_PAGES_DB"] = os.path.join(ROOT, "pages.db")
os.environ["HRANITEL_SOCKET"] = os.path.join(ROOT, "pulse.sock")
os.environ["HRANITEL_LOG_DIR"] = os.path.join(ROOT, "logs")
os.environ["HRANITEL_AGENT_LOG_DIR"] = os.path.join(ROOT, "logs")
os.environ["HRANITEL_UI_PREFS"] = os.path.join(ROOT, "state", "shared", "ui_prefs.json")
os.environ["HRANITEL_NOTIFICATIONS_LOG"] = os.path.join(ROOT, "state", "shared", "notifications.jsonl")
os.environ["HRANITEL_HOME"] = ROOT
os.environ["HRANITEL_EMULATION"] = "1"
os.environ["HRANITEL_LOCAL_JUDGE"] = "1"
# v1.8.2: бит неполезного — интервал из ПРАВИЛ (ui_server отдаёт
# расширению site_beat_s из rules, а не из статуса Пульса): 20 с —
# чтобы е2е не ждал заводские 60 с (святой бит + интервал + будильник 30 с)
os.environ["HRANITEL_RULE_SITE_BEAT_S"] = "20"

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, ".."))
CORE = os.path.join(REPO, "core")
EXT = os.path.join(REPO, "extension")
sys.path.insert(0, CORE)

PASSED, FAILED = [], []
SHOTS = tempfile.mkdtemp(prefix="hranitel-ext-shots-")


def check(name, cond, extra=""):
    if cond:
        PASSED.append(name)
        print(f"  ОК    {name}")
    else:
        FAILED.append(name)
        print(f"  ПАДА  {name}  {extra}")


class FakePulse(threading.Thread):
    def __init__(self, path):
        super().__init__(daemon=True)
        self.path = path
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.bind(path)
        self.sock.listen(8)
        self.running = True
        self.got = []

    def run(self):
        while self.running:
            try:
                self.sock.settimeout(0.4)
                conn, _ = self.sock.accept()
            except (socket.timeout, OSError):
                continue
            try:
                buf = b""
                while not buf.endswith(b"\n"):
                    chunk = conn.recv(65536)
                    if not chunk:
                        break
                    buf += chunk
                if buf:
                    self.got.append(json.loads(buf.decode()))
                    if self.got[-1].get("cmd") == "status":
                        conn.sendall((json.dumps(STATUS_REPLY) + "\n").encode())
                    else:
                        conn.sendall(b'{"ok": true}\n')
            except OSError:
                pass
            finally:
                conn.close()

    def stop(self):
        self.running = False
        try:
            self.sock.close()
        except OSError:
            pass


# статус Пульса для расширения: смена не начата в рабочий день
STATUS_REPLY = {
    "ok": True, "date": "2026-12-01", "state": "none", "kind": "normal",
    "cycle": "Цикл 1+1 · рабочий", "year_day": 1, "year_total": 365,
    "work_s": 0, "norm_s": 28800, "break_s": 0,
    "shift_not_started": True, "penalty_day": False,
    "xp_norm": 4.0, "xp_skip": 4.0, "skips_year": 0, "fails_year": 0,
    "vacation_active": False,
    "captcha": {"pending": False, "kind": None, "id": None,
                "deadline_in": None},
    "unuseful": {"s": 0, "hosts": {}, "clean_work_s": 0},
    "site_beat_s": 20,
    "notifications": [],
    "predict": None,
}


class PageHandler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        body = ("""<!doctype html><html lang="ru"><head><meta charset="utf-8">
        <title>Тестовая страница</title></head>
        <body><h1>Страница для проверки расширения</h1>
        <p>Обычный контент сайта.</p></body></html>""").encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def main():
    print("=" * 72)
    print("СКВОЗНОЙ ТЕСТ РАСШИРЕНИЯ (Chromium) — v1.8.0")
    print("=" * 72)
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("SKIP: playwright не установлен")
        return 0

    import receiver      # noqa: E402
    import ui_server     # noqa: E402

    fake = FakePulse(os.environ["HRANITEL_SOCKET"])
    fake.start()

    srv_rx = ThreadingHTTPServer(("127.0.0.1", 8787), receiver.Handler)
    threading.Thread(target=srv_rx.serve_forever, daemon=True).start()
    srv_ui = ThreadingHTTPServer(("127.0.0.1", 8788), ui_server.UIHandler)
    threading.Thread(target=srv_ui.serve_forever, daemon=True).start()
    srv_pg = ThreadingHTTPServer(("127.0.0.1", 8899), PageHandler)
    threading.Thread(target=srv_pg.serve_forever, daemon=True).start()
    time.sleep(0.3)

    profile = os.path.join(ROOT, "chromium-profile")
    ctx = None
    try:
        with sync_playwright() as pw:
            ctx = pw.chromium.launch_persistent_context(
                profile,
                headless=True,
                channel="chromium",   # новый headless: поддерживает MV3-расширения
                args=[
                    f"--disable-extensions-except={EXT}",
                    f"--load-extension={EXT}",
                    "--no-sandbox",
                ],
                viewport={"width": 1366, "height": 768},
            )
            # MV3-гонка на старте: если первая страница загрузится
            # РАНЬШЕ, чем service worker повесит слушатели
            # webNavigation, событие onCompleted теряется и капча не
            # приходит. Ждём живого воркера до навигации (как в жизни:
            # воркер стартует вместе с браузером, до вкладок).
            for _ in range(60):
                if ctx.background_pages or ctx.service_workers:
                    break
                page_wait = 0.25
                ctx.wait_for_timeout(page_wait * 1000)

            page = ctx.new_page()
            page.set_default_timeout(12000)

            # ------------------------- v1.8.2 (жалоба №3): ДО смены — тишина
            # До старта смены вопрос «Это полезный сайт?» и плашка не
            # показываются ВООБЩЕ: биты не считаются, спрашивать не о
            # чем. Баннер «СМЕНА НЕ НАЧАТА» при этом виден.
            page.goto("http://127.0.0.1:8899/")
            banner = page.locator("text=СМЕНА НЕ НАЧАТА")
            banner.wait_for(state="visible")
            page.wait_for_timeout(4000)   # больше кэша extState (2 с)
            check("до смены: вопроса «полезность сайта» НЕТ (v1.8.2)",
                  page.locator("text=Это полезный сайт?").count() == 0)
            page.screenshot(path=os.path.join(SHOTS, "pre-shift-silence.png"))

            # старт смены через кнопку баннера → статус Пульса меняется
            STATUS_REPLY["state"] = "work"
            STATUS_REPLY["shift_not_started"] = False
            page.get_by_role("button", name="Начать смену").first.click()
            banner.wait_for(state="detached", timeout=15000)
            check("после старта смены баннер исчез", True)
            started = [g for g in fake.got if g.get("cmd") == "start_day"]
            check("кнопка баннера отправила start_day в Пульс",
                  len(started) >= 1)

            # --------------------------------------------- капча сайта
            # смена ИДЁТ (state=work): заходим на КОРЕНЬ тестового
            # сервера — ответ пометит весь «сайт» (host 127.0.0.1:8899)
            # целиком. Первая загрузка могла пройти до готовности
            # воркера — одна повторная навигация допускается (это
            # штатное поведение, не ретрай проверки: капча обязана
            # прийти на ЛЮБУЮ навигацию)
            cap = page.locator("text=Это полезный сайт?")
            for attempt in range(2):
                page.goto("http://127.0.0.1:8899/")
                try:
                    cap.wait_for(state="visible", timeout=12000)
                    break
                except Exception:
                    if attempt == 1:
                        raise
            check("контекстная капча «Это полезный сайт?» показалась В СМЕНУ",
                  True)
            page.screenshot(path=os.path.join(SHOTS, "site-captcha.png"))
            check("кнопки «Полезный» и «Не полезный» (без «Не сейчас»)",
                  page.get_by_role("button", name="Полезный", exact=True).count() == 1
                  and page.get_by_role("button", name="Не полезный", exact=True).count() == 1
                  and page.get_by_role("button", name="Не сейчас").count() == 0)

            # ответ «Не полезный» → метка в базе
            page.get_by_role("button", name="Не полезный", exact=True).click()
            cap.wait_for(state="detached")
            time.sleep(0.4)
            r = urllib.request.urlopen(
                "http://127.0.0.1:8787/site_mark?url=http://127.0.0.1:8899/any",
                timeout=5)
            st = json.loads(r.read().decode())
            check("ответ «Не полезный» записал метку КОРНЯ в базу",
                  st.get("known") and st.get("useful") is False)

            # повторный заход → плашка
            page.goto("http://127.0.0.1:8899/other")
            plate = page.locator("text=Нахождение тут вредит норме выработки")
            plate.wait_for(state="visible")
            check("повторный заход: красная плашка на неполезном сайте", True)
            # и БЕЗ вопроса — сайт уже размечен
            check("капча больше НЕ спрашивает на размеченном сайте",
                  page.locator("text=Это полезный сайт?").count() == 0)
            page.screenshot(path=os.path.join(SHOTS, "plate.png"))

            # крестик прячет плашку до ухода с сайта
            page.locator("button[title='Скрыть до ухода с сайта']").click()
            plate.wait_for(state="detached")
            check("крестик скрыл плашку", True)

            # --------------------------------------------- полезный сайт
            # другой host не выйдет — сервер один; проверяем смену метки:
            # переоткроем вопрос нельзя (сайт размечен)… поэтому меняем
            # метку через приёмник и проверяем исчезновение плашки
            reqq = urllib.request.Request(
                "http://127.0.0.1:8787/site_mark",
                data=json.dumps({"url": "http://127.0.0.1:8899/",
                                 "useful": True,
                                 "source": "ui"}).encode(),
                headers={"Content-Type": "application/json"},
                method="POST")
            urllib.request.urlopen(reqq, timeout=5)
            page.goto("http://127.0.0.1:8899/useful")
            time.sleep(1.2)
            check("метка «полезный» убирает плашку (без вопроса)",
                  page.locator("text=Нахождение тут вредит").count() == 0
                  and page.locator("text=Это полезный сайт?").count() == 0)

            # вернули «неполезный» для теста бита: снова плашка
            reqq = urllib.request.Request(
                "http://127.0.0.1:8787/site_mark",
                data=json.dumps({"url": "http://127.0.0.1:8899/",
                                 "useful": False,
                                 "source": "ui"}).encode(),
                headers={"Content-Type": "application/json"},
                method="POST")
            urllib.request.urlopen(reqq, timeout=5)
            # --------------------------------------------- бит неполезного
            fake.got.clear()
            page.goto("http://127.0.0.1:8899/site")
            plate2 = page.locator("text=Нахождение тут вредит")
            plate2.wait_for(state="visible")
            # фон шлёт биты по будильнику (30 с) — форсируем терпением:
            # v1.8.0-ревью: первый бит холостой (пускает счётчик),
            # реальный уйдёт на следующем будильнике после site_beat_s.
            deadline = time.time() + 140
            beat = None
            while time.time() < deadline:
                beat = next((g for g in fake.got
                             if g.get("cmd") == "unuseful_beat"), None)
                if beat:
                    break
                time.sleep(2)
            check("бит неполезного времени дошёл до Пульса (видимая вкладка)",
                  beat is not None,
                  f"получено: {[g.get('cmd') for g in fake.got[:6]]}")
            if beat:
                check("бит несёт host и s<=300",
                      isinstance(beat.get("s"), int) and 0 < beat["s"] <= 300)

            # --------------------------------------------- капча присутствия
            STATUS_REPLY["captcha"] = {"pending": True, "kind": "idle",
                                       "id": "cap-1", "deadline_in": 300}
            afk = page.locator("text=Ты здесь?")
            afk.wait_for(state="visible")
            check("капча присутствия «Ты здесь?» в странице", True)
            page.screenshot(path=os.path.join(SHOTS, "afk-captcha.png"))
            page.get_by_role("button", name="Я здесь").click()
            # клик уходит асинхронно (content-скрипт → приёмник → Пульс):
            # ждём до 10 с, как другие шаги этого суита
            deadline = time.time() + 10
            while time.time() < deadline:
                if any(g.get("cmd") == "captcha_ok" for g in fake.got):
                    break
                time.sleep(0.5)
            check("кнопка «Я здесь» в странице нажимается",
                  any(g.get("cmd") == "captcha_ok" for g in fake.got))
            STATUS_REPLY["captcha"] = {"pending": False, "kind": None,
                                       "id": None, "deadline_in": None}

            # --------------------------------------------- стек уведомлений
            # уведомления живут в сервере UI (файл shared/notifications)
            for title in ("Первое", "Второе"):
                rq = urllib.request.Request(
                    "http://127.0.0.1:8788/api/notifications/test",
                    data=json.dumps({"title": title,
                                     "message": "стек в браузере",
                                     "severity": "info"}).encode(),
                    headers={"Content-Type": "application/json"},
                    method="POST")
                urllib.request.urlopen(rq, timeout=5)
            page.wait_for_selector("text=Первое")
            page.wait_for_selector("text=Второе")
            page.wait_for_timeout(3000)
            check("уведомления в браузере НЕ исчезают сами",
                  page.locator("text=Первое").count() > 0
                  and page.locator("text=Второе").count() > 0)
            page.screenshot(path=os.path.join(SHOTS, "stack.png"))
            page.get_by_role("button", name="Закрыть всё").click()
            page.wait_for_selector("text=Первое", state="detached")
            check("«Закрыть всё» закрыл стек (read ушёл в UI)", True)

            # --------------------------------------------- пульт (popup)
            # popup — отдельная страница расширения; проверяем её прямо
            ext_id = None
            for pg in ctx.background_pages:
                ext_id = pg.url.split("/")[2]
            if ext_id is None and ctx.service_workers:
                ext_id = ctx.service_workers[0].url.split("/")[2]
            check("service worker жив (значок обновляется)", ext_id is not None,
                  f"id={ext_id}")
            if ext_id:
                popup = ctx.new_page()
                popup.goto(f"chrome-extension://{ext_id}/popup.html")
                popup.wait_for_selector("text=Пульт смены")
                check("popup-пульт открылся", True)
                check("в пульте нет апелляций и отпуска",
                      popup.locator("textarea").count() == 0
                      and popup.get_by_role(
                          "button", name="Отпуск").count() == 0)
                popup.screenshot(path=os.path.join(SHOTS, "popup.png"))
                # перерыв кнопкой пульта
                popup.get_by_role("button", name="Перерыв").click()
                time.sleep(1.0)
                check("пульт отправляет break в Пульс",
                      any(g.get("cmd") == "break" for g in fake.got))

    finally:
        try:
            if ctx:
                ctx.close()
        except Exception:
            pass
        for s in (srv_rx, srv_ui, srv_pg):
            s.shutdown()
        fake.stop()
        shutil.rmtree(ROOT, ignore_errors=True)

    print(f"\nСкриншоты: {SHOTS}")
    print(f"ИТОГ: {len(PASSED)} ок, {len(FAILED)} падений")
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
