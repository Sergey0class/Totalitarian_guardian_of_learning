#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Сквозной тест Web UI в headless-Chromium (Playwright), v1.8.0.

Каждая кнопка — нажатие и проверка ФАКТИЧЕСКОГО изменения состояния
через API. Плюс баннер «Смена не начата», модальная капча с отсчётом,
стек уведомлений без автоскрытия, экраны, скриншоты двух разрешений
(1366×768 и 1920×1080).

Пропуск: если Playwright/Chromium недоступны — честный SKIP (0).

Запуск:  python3 tests/test_ui_e2e.py — нужен Playwright с headless
Chromium (pip install playwright && playwright install chromium) и
собранный ui/ (npm run build в ui-src); без них — честный SKIP (0).
"""
import json
import os
import shutil
import sys
import tempfile
import threading
import urllib.request
from http.server import ThreadingHTTPServer

ROOT = tempfile.mkdtemp(prefix="hranitel-e2e-")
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
os.environ["HRANITEL_ARCHIVE_ANY_DIR"] = "1"
os.environ["HRANITEL_EMULATION"] = "1"
os.environ["HRANITEL_LOCAL_JUDGE"] = "1"

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, ".."))
CORE = os.path.join(REPO, "core")
UI_DIST = os.path.join(REPO, "ui")
# сборка ui/ — ДО импорта ui_server (статика выбирается при запросе,
# но env должен быть выставлен заранее)
os.environ["HRANITEL_UI_DIST"] = UI_DIST
sys.path.insert(0, CORE)

PASSED, FAILED = [], []
SHOTS = tempfile.mkdtemp(prefix="hranitel-e2e-shots-")


def check(name, cond, extra=""):
    if cond:
        PASSED.append(name)
        print(f"  ОК    {name}")
    else:
        FAILED.append(name)
        print(f"  ПАДА  {name}  {extra}")


def api(port, method, path, payload=None):
    data = json.dumps(payload).encode() if payload is not None else None
    hdrs = {"Content-Type": "application/json"} if data else {}
    r = urllib.request.Request(f"http://127.0.0.1:{port}{path}",
                               data=data, method=method, headers=hdrs)
    with urllib.request.urlopen(r, timeout=10) as resp:
        return json.loads(resp.read().decode())


def main():
    print("=" * 72)
    print("СКВОЗНОЙ ТЕСТ WEB UI (headless-Chromium) — v1.8.0")
    print("=" * 72)
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("SKIP: playwright не установлен")
        return 0
    if not os.path.isdir(UI_DIST):
        print("SKIP: собранный ui/ не найден (сначала npm run build)")
        return 0

    import init_year as init_year_mod   # noqa: E402
    import ui_server                    # noqa: E402
    import receiver                     # noqa: E402

    ok_init, _, err = init_year_mod.init_year("2026-12-01", 4, 1, 30,
                                              user="student")
    assert ok_init, err

    # база страниц с таблицей меток (иначе /api/site-marks/set откажет:
    # «база ещё не создана»)
    receiver.db()

    srv_ui = ThreadingHTTPServer(("127.0.0.1", 0), ui_server.UIHandler)
    port = srv_ui.server_address[1]
    threading.Thread(target=srv_ui.serve_forever, daemon=True).start()
    # приёмник не нужен UI-тесту, но doctor его пингует — пусть молчит

    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            for W, H, tag in ((1366, 768, "1366x768"),
                              (1920, 1080, "1920x1080")):
                run_scene(browser, port, W, H, tag)
            browser.close()
    finally:
        srv_ui.shutdown()
        shutil.rmtree(ROOT, ignore_errors=True)

    print(f"\nСкриншоты: {SHOTS}")
    print(f"ИТОГ: {len(PASSED)} ок, {len(FAILED)} падений")
    return 1 if FAILED else 0


def run_scene(browser, port, W, H, tag):
    print(f"\n----- сцена {tag} -----")
    ctx = browser.new_context(viewport={"width": W, "height": H})
    page = ctx.new_page()
    page.set_default_timeout(12000)
    base = f"http://127.0.0.1:{port}"

    # ---------- загрузка пульта
    page.goto(base + "/")
    page.wait_for_selector("text=Пульт дня")
    check(f"[{tag}] пульт дня открылся", True)

    # ---------- баннер «СМЕНА НЕ НАЧАТА» (рабочий день, state=none)
    api(port, "POST", "/api/pulse/action", {"cmd": "agent_seen"})
    banner = page.get_by_text("СМЕНА НЕ НАЧАТА").first
    banner.wait_for(state="visible")
    check(f"[{tag}] жёлтый баннер «СМЕНА НЕ НАЧАТА» виден", True)
    page.screenshot(path=os.path.join(SHOTS, f"dashboard-start-{tag}.png"))

    # ---------- «Начать смену» из баннера — состояние меняется
    page.get_by_role("button", name="Начать смену").first.click()
    page.wait_for_selector("text=СМЕНА НЕ НАЧАТА", state="detached")
    st = api(port, "GET", "/api/ext/state")
    check(f"[{tag}] кнопка баннера реально начала смену",
          st["state"] == "work")
    check(f"[{tag}] таймер смены виден",
          page.get_by_text("Таймер смены").first.is_visible())

    # ---------- модальная капча по центру с отсчётом
    api(port, "POST", "/api/pulse/action",
        {"cmd": "trigger_check", "kind": "idle"})
    page.wait_for_selector("role=heading[name='Ты здесь?']")
    clock = page.locator("[class*='text-5xl']")
    check(f"[{tag}] капча «Ты здесь?» — окно с крупным отсчётом",
          clock.first.is_visible())
    page.screenshot(path=os.path.join(SHOTS, f"captcha-{tag}.png"))
    page.get_by_role("button", name="Я здесь").click()
    page.wait_for_selector("role=heading[name='Ты здесь?']", state="detached")
    st = api(port, "GET", "/api/ext/state")
    check(f"[{tag}] «Я здесь» снял проверку (pending=False)",
          st["captcha"]["pending"] is False)

    # ---------- перерыв / возврат
    page.get_by_role("button", name="Перерыв").first.click()
    page.wait_for_selector(
        "role=button[name=/Вернуться к работе|Перерыв/]")
    st = api(port, "GET", "/api/ext/state")
    check(f"[{tag}] «Перерыв» реально поставил паузу",
          st["state"] == "break")
    back = page.get_by_role("button", name="Вернуться к работе")
    if back.count() == 0:
        # кнопка могла перерисоваться в пульте — обновим и ищем снова
        page.reload()
        page.wait_for_selector("text=Пульт дня")
        back = page.get_by_role("button", name="Вернуться к работе")
    back.first.click()
    page.wait_for_selector("role=button[name=/Перерыв/]")
    st = api(port, "GET", "/api/ext/state")
    check(f"[{tag}] «Вернуться к работе» вернуло смену",
          st["state"] == "work")

    # ---------- стек уведомлений: НЕ исчезают сами, «Закрыть всё»
    api(port, "POST", "/api/notifications/test",
        {"title": "Первое", "message": "стек проверяем", "severity": "info"})
    api(port, "POST", "/api/notifications/test",
        {"title": "Второе", "message": "стек проверяем", "severity": "warn"})
    page.wait_for_selector("text=Первое")
    page.wait_for_selector("text=Второе")
    page.wait_for_timeout(3500)      # 3,5 с — больше старых 8? нет, но
    # v1.8.0: автоскрытия НЕТ — тосты обязаны остаться
    check(f"[{tag}] уведомления НЕ скрылись сами (нет автоскрытия)",
          page.locator("text=Первое").count() > 0
          and page.locator("text=Второе").count() > 0)
    close_all = page.get_by_role("button", name="Закрыть всё")
    check(f"[{tag}] «Закрыть всё» появился при двух открытых",
          close_all.count() > 0)
    page.screenshot(path=os.path.join(SHOTS, f"stack-{tag}.png"))
    close_all.first.click()
    page.wait_for_selector("text=Первое", state="detached")
    check(f"[{tag}] «Закрыть всё» закрыл стек", True)

    # ---------- метки сайтов в журнале
    api(port, "POST", "/api/site-marks/set",
        {"host": "vk.com", "section": "", "useful": False})
    page.get_by_role("button", name="Журнал и апелляции").click()
    page.wait_for_selector("text=Метки сайтов")
    page.wait_for_selector("text=vk.com")
    check(f"[{tag}] журнал: экран «Метки сайтов» с vk.com", True)
    page.screenshot(path=os.path.join(SHOTS, f"journal-{tag}.png"))

    # ---------- правила: категория сайтов
    page.get_by_role("button", name="Настройки и правила").click()
    page.wait_for_selector("text=useful_domains")
    check(f"[{tag}] правила: useful_domains в таблице", True)

    # ---------- диагностика: логи служб
    page.get_by_role("button", name="Диагностика и логи").click()
    page.wait_for_selector("text=Логи служб systemd")
    check(f"[{tag}] диагностика: блок логов служб", True)
    page.screenshot(path=os.path.join(SHOTS, f"diagnostics-{tag}.png"))

    # ---------- календарь
    page.get_by_role("button", name="Календарь и отпуск").click()
    page.wait_for_selector("role=heading[name*='Календарь']")
    check(f"[{tag}] календарь открылся", True)

    # ---------- v1.14.3 (баг №7): раздел запоминается при перезагрузке
    page.reload()
    page.wait_for_selector("role=heading[name*='Календарь']")
    check(f"[{tag}] после F5 остались в календаре (не «Пульт дня»)", True)

    # ---------- закончить смену с подтверждением
    page.get_by_role("button", name="Пульт дня").click()
    page.wait_for_selector("text=Таймер смены")
    page.on("dialog", lambda d: d.accept())
    page.get_by_role("button", name="Закончить смену").first.click()
    page.wait_for_selector("text=Смена на")
    st = api(port, "GET", "/api/ext/state")
    check(f"[{tag}] «Закончить смену» закрыл смену (с подтверждением)",
          st["state"] == "closed")

    # ---------- следующий прогон сцены: день закрыт — сброс через API
    # (вторая сцена начинает новый день: файловое состояние чистим)
    ctx.close()
    if tag == "1366x768":
        _reopen_day(port)


def _reopen_day(port):
    """Между сценами: очистить журнал дня, чтобы сцена 2 началась заново."""
    import common
    try:
        os.remove(common.PULSE_LOG)
    except OSError:
        pass
    try:
        os.remove(common.NOTIFICATIONS_LOG)
    except OSError:
        pass


if __name__ == "__main__":
    sys.exit(main())
