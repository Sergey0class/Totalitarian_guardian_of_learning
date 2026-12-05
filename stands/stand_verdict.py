#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""СТЕНД 2 — «Вердикт + разбор»: вечерний суд дня (боевой конвейер).

Что происходит (по живому коду, без подделок):
  1) в песочницу сеется ЗАВЕРШЁННЫЙ рабочий день (вчера): смена
     08:00–16:30 (8 ч 10 м на таймере), перерыв 20 минут, 35 минут
     на неполезном сайте (vk.com), несколько страниц в базе;
  2) запускается БОЕВОЙ вечер: report.build собирает отчёт дня,
     локальный вердикт считается по числам, запрос 1 «Вердикт» уходит
     в ТВОЙ каскад API;
  3) «паровозик» (v1.14.4): пауза 60 с после первого ответа — затем
     запрос 2 «Разбор наставника» (с текстами страниц, если приватность
     их разрешает — send_page_text в конфиге стенда);
  4) вердикт-файл и журнал дня .md пишутся как в бою; стенд печатает
     итоговый .md целиком — вердикт судьи + разбор наставника.

Логика дня подобрана так, чтобы видеть списание: 8ч10м работы минус
35 м неполезного = 7ч35м чистой — норма 8 ч не выполнена (FAIL), а
неполезное время ест люфт 45 м (v1.14.4).

Запуск:  hranitel стенд вердикт
Быстрый паровозик (пауза 5 с вместо 60):  hranitel стенд вердикт fast
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import standlib as S                                        # noqa: E402


def main():
    fast = len(sys.argv) > 1 and sys.argv[1].lower() in ("fast", "--fast")
    gap = os.environ.get("STAND_GAP_S")
    S.prepare("вердикт", gap_s=int(gap) if gap else None)
    import common

    from datetime import datetime, timedelta
    day = (datetime.now() - timedelta(days=1)).strftime("%Y-%m-%d")

    # ---- вводные данные: завершённый день -------------------------------
    # 08:00 старт → 12:00 перерыв → 12:20 возврат → 16:30 закрытие
    events = [
        (8 * 3600, "day_start",
         {"kind": "normal", "ver": 2, "day_type": "work"}),
        (8 * 3600 + 60, "agent_seen", {}),
        (12 * 3600, "break_start", {}),
        (12 * 3600 + 1200, "break_end", {}),
        (16 * 3600 + 1800, "day_close", {"by": "user"}),
    ]
    # сердце агента каждые 5 минут смены
    t = 8 * 3600 + 300
    while t < 16 * 3600 + 1200:
        events.append((t, "agent_seen", {}))
        t += 300
    # 35 минут неполезного сайта тремя битами (14:00, 14:15, 14:30)
    for at, s in ((14 * 3600, 900), (14 * 3600 + 900, 900),
                  (14 * 3600 + 1800, 300)):
        events.append((at, "unuseful",
                       {"host": "vk.com", "section": "", "s": s,
                        "counted": True}))
    S.seed_state()
    S.seed_pulse_day(day, events)
    S.seed_pages_db(
        pages=[
            {"ts": f"{day}T10:12:00", "url": "https://vk.com/feed",
             "title": "Лента",
             "text": "пусто"},
            {"ts": f"{day}T11:40:00",
             "url": "https://docs.python.org/3/tutorial/classes",
             "title": "Classes — Python docs",
             "text": "пусто"},
            {"ts": f"{day}T14:05:00", "url": "https://vk.com/video",
             "title": "Видео", "text": "пусто"},
        ],
        marks=[("vk.com", False)])

    print(f"Судимый день: {day}")
    print("День: 8ч10м на таймере, перерыв 20м, 35м на неполезном "
          "vk.com → чистая работа 7ч35м из 8ч нормы (FAIL)")
    S.ask_confirm("Сейчас ДВА запроса к твоему API (судья, затем "
                  + ("5 с" if fast else "60 с (паровозик)")
                  + " паузы — наставник)")

    import report
    import judge
    if fast:
        os.environ["HRANITEL_TRAIN_GAP_S"] = "5"
    rep = report.build(day)
    m = rep.get("metrics", {}) if rep else {}
    print(f"\nОтчёт дня собран: работа {S.hr(m.get('work_s', 0))}, "
          f"потери {S.hr(m.get('loss_s', 0))} "
          f"(бюджет {S.hr(m.get('loss_budget_s', 0))}), "
          f"неполезное {S.hr(m.get('unuseful_s', 0))}")
    if not fast and gap is None:
        os.environ["HRANITEL_TRAIN_GAP_S"] = "60"
    v = judge.judge(day, analysis=True)
    print(f"\nВердикт: {v.get('verdict')} — {v.get('reason')}")
    api = v.get("api") or {}
    if api.get("model"):
        print(f"Модель судьи: {api.get('model')} @ {api.get('endpoint')}")

    # ---- итоговый журнал дня: вердикт + разбор наставника ---------------
    md = os.path.join(common.JOURNAL_DIR, f"{day}.md")
    if os.path.isfile(md):
        with open(md, encoding="utf-8") as f:
            text = f.read()
        tail = text[text.find("## Вердикт судьи"):] \
            if "## Вердикт судьи" in text else text
        print("\n=== ЖУРНАЛ ДНЯ (вердикт + разбор наставника) ===")
        print(tail.strip())
        print("=== КОНЕЦ ЖУРНАЛА ===")
        print(f"Файл целиком: {md}")
    else:
        print(f"Журнал дня не записан: {md} (см. логи)")


if __name__ == "__main__":
    main()
