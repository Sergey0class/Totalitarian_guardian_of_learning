#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Тесты браузерного расширения «Хранитель — Пульт смены» (v1.8.0).

  - синтаксис всех JS-файлов (node --check);
  - схема manifest.json: версия 1.8.0, popup-пульт, доступы только
    к localhost, content script на http(s);
  - ПАРИТЕТ гранулярности: hostSection() в background.js даёт те же
    (host, section), что rules.host_section() в Python (тест-векторы
    прогоняются через node);
  - в пульте НЕТ апелляций, отпуска и разборов ИИ (ТЗ: только в UI);
  - капчи: закрыть можно только ответом (в content.js нет кнопки
    «Не сейчас» и нет автоскрытия уведомлений);
  - биты неполезного: идут только от активной вкладки (beat_status
    проверяет visibility) и только когда смена идёт (state=work).

Запуск:  python3 tests/test_extension.py — автономный офлайн-суит
(итог — в последней строке вывода); для проверок синтаксиса JS и
паритета hostSection нужен установленный node.
"""
import json
import os
import re
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, ".."))
EXT = os.path.join(REPO, "extension")
CORE = os.path.join(REPO, "core")

sys.path.insert(0, CORE)
os.environ.setdefault("HRANITEL_HOME", tempfile.mkdtemp(prefix="hranitel-ext-"))

import rules   # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, extra=""):
    if cond:
        PASSED.append(name)
        print(f"  ОК    {name}")
    else:
        FAILED.append(name)
        print(f"  ПАДА  {name}  {extra}")


def main():
    print("=" * 72)
    print("ТЕСТ РАСШИРЕНИЯ БРАУЗЕРА — v1.8.0")
    print("=" * 72)

    js_files = ["background.js", "content.js", "popup.js"]
    for f in js_files:
        path = os.path.join(EXT, f)
        check(f"{f} существует", os.path.isfile(path))
        r = subprocess.run(["node", "--check", path],
                           capture_output=True, text=True)
        check(f"{f}: синтаксис JS валиден (node --check)",
              r.returncode == 0, r.stderr[:200])

    # --------------------------------------------- manifest
    with open(os.path.join(EXT, "manifest.json"), encoding="utf-8") as f:
        m = json.load(f)
    check("manifest: версия 1.14.8 и стабильный key (ID как у CRX)",
          m.get("version") == "1.14.8" and bool(m.get("key")))
    check("manifest: имя — Пульт смены", "Пульт" in m.get("name", ""))
    check("manifest: есть popup-пульт (action.default_popup)",
          m.get("action", {}).get("default_popup") == "popup.html")
    check("manifest: доступы только к localhost",
          m.get("host_permissions") == ["http://127.0.0.1/*",
                                        "http://localhost/*"])
    check("manifest: content script на http(s)-страницах",
          m["content_scripts"][0]["matches"] == ["http://*/*", "https://*/*"]
          and m["content_scripts"][0]["js"] == ["content.js"])
    check("manifest: MV3 service worker",
          m.get("background", {}).get("service_worker") == "background.js")
    check("manifest: П2-описание удалено (нет «видео»)",
          "видео" not in m.get("description", ""))

    # --------------------------------------------- паритет host/section
    vectors = [
        "https://www.YouTube.com/watch?v=abc",
        "https://youtube.com/watch?v=1",
        "https://youtube.com/playlist?list=x",
        "https://youtube.com/",
        "https://vk.com/feed?w=wall1",
        "https://docs.google.com/document/d/1/edit",
        "https://docs.google.com/spreadsheets/x",
        "http://STEPIK.ORG/course/123/",
        "https://sub.coursera.org/learn/abc/lecture/1",
    ]
    py = [rules.host_section(u) for u in vectors]
    # вытаскиваем hostSection из background.js и гоняем в node
    bg = open(os.path.join(EXT, "background.js"), encoding="utf-8").read()
    fn = re.search(r"function hostSection\(url\) \{.*?\n\}", bg, re.S)
    check("background.js содержит hostSection()", fn is not None)
    if fn:
        script = (fn.group(0)
                  + "\nconst vs = " + json.dumps(vectors) + ";\n"
                  + "console.log(JSON.stringify(vs.map(hostSection)));\n")
        r = subprocess.run(["node", "-e", script],
                           capture_output=True, text=True)
        try:
            js = [(d["host"], d["section"])
                  for d in json.loads(r.stdout)]
        except (ValueError, KeyError, TypeError):
            js = None
        check("паритет host/section Python ↔ JS на тест-векторах",
              js == [tuple(x) for x in py],
              f"js={js} py={py}")

    # --------------------------------------------- чистка по ТЗ
    content = open(os.path.join(EXT, "content.js"), encoding="utf-8").read()
    popup_js = open(os.path.join(EXT, "popup.js"), encoding="utf-8").read()
    popup_html = open(os.path.join(EXT, "popup.html"), encoding="utf-8").read()

    check("в пульте НЕТ подачи апелляций (ТЗ: только Web UI)",
          "appeal" not in popup_js.lower()
          and "textarea" not in popup_html.lower()
          and "отпуск" not in popup_html.lower()
          and "vacation" not in popup_js.lower())
    check("контекстная капча НЕ закрывается «Не сейчас»",
          "Не сейчас" not in content)
    check("уведомления без автоскрытия (нет setTimeout-скрытия стека)",
          "toastDuration" not in content)
    check("капча присутствия — с таймером (закроется при просрочке)",
          "hr-cap-clock" in content)
    check("обе капчи крупно и по центру (класс cap + center)",
          'class="cap' in content and 'class="center' in content)
    check("две капчи показываются РЯДОМ (flex-строка)",
          "display: flex; gap: 24px" in content or "flex; gap" in content)
    check("баннер «СМЕНА НЕ НАЧАТА» сверху с кнопкой",
          "СМЕНА НЕ НАЧАТА" in content and "Начать смену" in content)
    check("плашка «вредит норме выработки»",
          "вредит норме выработки" in content)
    check("стек уведомлений справа со столбиком",
          "right: 16px" in content and "flex-direction: column" in content)
    check("«Закрыть всё» появляется при двух и больше",
          "midNotes.length >= 2" in content and "Закрыть всё" in content)
    check("крестик у каждого уведомления",
          'data-act="close-note"' in content)
    check("Shadow DOM изолирует стили",
          "attachShadow" in content)

    # --------------------------------------------- пульт: 3 кнопки
    check("пульт: кнопка «Начать смену»",
          "Начать смену" in popup_html)
    check("пульт: «Закончить смену» с подтверждением",
          "Закончить смену" in popup_html and "confirm(" in popup_js)
    check("пульт: перерыв — переключатель Вернуться/Перерыв",
          "Вернуться к работе" in popup_js and "Перерыв" in popup_html)
    check("пульт: «Я здесь» прямо в окне при капче",
          "Я здесь" in popup_js)

    # --------------------------------------------- фоновая логика
    check("фон шлёт биты только при state=work",
          'st.state !== "work"' in bg or 'st.state !== "work"' in bg)
    check("бит идёт только от ВИДИМОЙ активной вкладки",
          "lastFocusedWindow: true" in bg
          and 'reply.visible' in bg)
    check("все запросы идут из фона (content не ходит в сеть)",
          "fetch(" not in content)
    check("расширение опрашивает лёгкий /api/ext/state",
          "/api/ext/state" in bg)
    check("метки: GET /site_mark при навигации",
          "/site_mark?url=" in bg)
    check("ответ капчи уходит POST /site_mark",
          '"/site_mark"' in bg)
    check("биты: POST /unuseful_beat с потолком на стороне приёмника",
          '"/unuseful_beat"' in bg)
    check("уведомления закрываются по одному (/api/notifications/read)",
          "/api/notifications/read" in bg)
    check("П2 удалён: в фоне нет битов видео",
          '"/video"' not in bg and "video_beat" not in bg
          and "video_domains" not in bg)

    # --------------------------------------------- читатель страниц
    check("текст страницы всё ещё собирается (cmd grab)",
          '"grab"' in content and '"cmd": "grab"' in content
          or 'cmd: "grab"' in content or '"grab"' in content)
    check("дедуп страниц с query сохранился",
          "u.origin + u.pathname + u.search" in bg)

    print(f"\nИТОГ: {len(PASSED)} ок, {len(FAILED)} падений")
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
