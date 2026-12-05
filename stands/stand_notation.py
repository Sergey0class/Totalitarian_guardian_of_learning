#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""СТЕНД 1 — «Нотации»: ИИ-критик ругает вслух (боевой конвейер).

Что происходит (по живому коду, без подделок):
  1) в песочницу сеется рабочий день: смена идёт 2 ч 20 м, был перерыв,
     сидел 25 минут на неполезном сайте, агент жив;
  2) эмулируется СИГНАЛ ПРЕДСКАЗАТЕЛЯ — то, что будит критика в бою
     («при текущем темпе чистой работы не хватает N часов»);
  3) вызывается боевой notation.fire: данные дня собираются теми же
     сборщиками, что для вечернего вердикта, запрос уходит в ТВОЙ
     каскад API (см. ~/.hranitel-stands/hranitel.conf), ответ чистится
     и зачитывается голосом Pocket TTS через paplay в окне звука;
  4) текст нотации нигде не печатается и не сохраняется (контракт
     фичи, п.5) — на экране только метаданные: модель, длина, время.

Что слышишь: естественный голос Pocket TTS читает смачную нотацию
с числами твоего дня. Если тишина — стенд печатает ПРИЧИНУ
(сервер Pocket TTS не запущен / API молчит / paplay не нашёл сервер).

Запуск:  hranitel стенд нотации     (или: python3 stand_notation.py)
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import standlib as S                                        # noqa: E402


def main():
    gap = os.environ.get("STAND_GAP_S")       # скрытая пауза для отладки
    S.prepare("нотации", gap_s=int(gap) if gap else None)
    import common

    from datetime import datetime, timedelta
    today = datetime.now().strftime("%Y-%m-%d")
    now_sec = datetime.now().hour * 3600 + datetime.now().minute * 60

    # ---- вводные данные: живая смена ------------------------------------
    start = max(300, now_sec - 2 * 3600 - 20 * 60)      # 2ч20м назад
    events = [(start, "day_start",
               {"kind": "normal", "ver": 2, "day_type": "work"}),
              (start + 30, "agent_seen", {}),
              (start + 600, "break_start", {}),
              (start + 900, "break_end", {})]
    # сердце агента каждые 4 минуты
    t = start + 60
    while t < now_sec - 60:
        events.append((t, "agent_seen", {}))
        t += 240
    # 25 минут на неполезном сайте (двумя битами, как шлёт расширение)
    events.append((now_sec - 1500, "unuseful",
                   {"host": "vk.com", "section": "", "s": 900,
                    "counted": True}))
    events.append((now_sec - 500, "unuseful",
                   {"host": "vk.com", "section": "", "s": 600,
                    "counted": True}))
    S.seed_state()
    S.seed_pulse_day(today, events)
    S.seed_pages_db(
        pages=[{"ts": today + "T" + datetime.now().strftime("%H:%M:%S"),
                "url": "https://vk.com/feed", "title": "Лента",
                "text": "пусто"}],
        marks=[("vk.com", False)])

    print(f"Дата стенда: {today} — смена идёт "
          f"{S.hr(now_sec - start)}, из них 25 м на неполезном vk.com")

    # ---- сигнатура предсказателя (как в бою будит критика) --------------
    live_day = {"work_s": now_sec - start - 300,   # минус перерыв
                "unuseful_s": 1500}
    level = "warn"
    message = (f"Прогноз штрафа: при текущем темпе чистой работы "
               f"не хватает {S.hr(480 * 60 - live_day['work_s'] + live_day['unuseful_s'])}"
               f" до нормы.")

    import notation
    S.ask_confirm(f"Сейчас ОДИН запрос к твоему API (критик) + синтез "
                  f"речи Pocket TTS. Сигнал: {message}")
    live = {
        "date": today,
        "state": "work",
        "kind": "normal",
        "work_s_live": int(live_day["work_s"]),
        "unuseful_s": int(live_day["unuseful_s"]),
        "penalty": False,
        "remaining_s": 3600 * 6,
    }
    res = notation.fire(level=level, message=message, live=live,
                        conf=common.load_conf())
    print("\n--- итог нотации (без текста — он не сохраняется) ---")
    if res.get("spoke"):
        print(f"ПРОЗВУЧАЛО: модель={res.get('model')} "
              f"символов={res.get('chars')} "
              f"длительность={res.get('dur_s', 0):.0f} с")
        print(f"Записей в память критика: злопамятство={res.get('mem_g')} "
              f"карта личности={res.get('mem_d')}")
    else:
        why = res.get("reason")
        hints = {"tts": "сервер Pocket TTS не запущен — проверь "
                        "systemctl status hranitel-tts и лог "
                        "/tmp/hranitel-tts-server.log",
                 "api": "каскад API молчит — проверь ключи "
                        "(hranitel api test) или точку в "
                        "~/.hranitel-stands/hranitel.conf",
                 "payload": "не собрались данные дня (см. лог стенда)",
                 "clean": "ИИ ответил пусто/мусором — попробуй ещё раз"}
        print(f"НЕ прозвучало (причина: {why}).")
        if why in hints:
            print("Подсказка:", hints[why])
    print(f"Логи стенда: {os.environ['HRANITEL_LOG_DIR']}")


if __name__ == "__main__":
    main()
