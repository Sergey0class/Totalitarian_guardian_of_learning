#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""СТЕНД 3 — «Апелляция»: подача и суд ИИ (боевой конвейер).

Что происходит (по живому коду, без подделок):
  1) в песочницу сеется ВЧЕРАШНИЙ проваленный день: смена 2 ч (нормы
     8 ч нет), вердикт FAIL уже записан, XP 2000, квота апелляций 2;
  2) подаётся ТЕКСТ апелляции (можно свой: --text «...») — квота
     тратится по-боевому;
  3) судья апелляций — живой код: запрос в ТВОЙ каскад API, строгий
     промт «апелляционный судья», решение accept/reject;
  4) при accept — амнистия: XP вернётся, день помечен извинённым;
     при reject — отказ; при молчащем API — pending (повтор вечером);
  5) звучит боевой сигнал итога: appeal_ok (принято) или
     appeal_reject (отклонено) — играется напрямую через paplay.

Запуск:  hranitel стенд апелляция
Свой текст:  hranitel стенд апелляция --text «сломался интернет...»
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import standlib as S                                        # noqa: E402

APPEAL_TEXT = ("Прошу амнистировать день: провайдер отключал интернет "
               "на 6 часов (авария на линии, заявка №4512 в поддержке "
               "провайдера). Работал локально над учебным проектом, "
               "коммиты в git есть, но онлайн-уроки зависели от сети.")


def main():
    text = APPEAL_TEXT
    args = [a for a in sys.argv[1:] if not a.startswith("-")]
    if "--text" in sys.argv:
        i = sys.argv.index("--text")
        if i + 1 < len(sys.argv):
            text = sys.argv[i + 1]
    elif args:
        text = " ".join(args)

    gap = os.environ.get("STAND_GAP_S")
    S.prepare("апелляция", gap_s=int(gap) if gap else None)
    import common

    from datetime import datetime, timedelta
    day = (datetime.now() - timedelta(days=1)).strftime("%Y-%m-%d")

    # ---- вводные данные: проваленный вчерашний день ----------------------
    events = [
        (10 * 3600, "day_start",
         {"kind": "normal", "ver": 2, "day_type": "work"}),
        (10 * 3600 + 60, "agent_seen", {}),
        (12 * 3600, "day_close", {"by": "user"}),
    ]
    S.seed_state(xp=2000)
    S.seed_pulse_day(day, events)
    S.seed_pages_db(
        pages=[{"ts": f"{day}T10:30:00",
                "url": "https://vk.com/feed", "title": "Лента",
                "text": "пусто"}],
        marks=[("vk.com", False)])

    # отчёт дня собираем (локальные сборщики, БЕЗ API), а вердикт FAIL
    # записываем руками — как оставил бы вечер: API-квоту стенд не жжёт
    import report
    rep = report.build(day)
    v_fail = {"date": day, "verdict": "FAIL",
              "reason": "Чистой работы 2ч 0м из 8ч 0м: не хватает 6ч.",
              "ts": f"{day}T23:31:00+00:00",
              "punishment": {"xp_delta": -50},
              "api": {"status": "ok"}}
    vpath = os.path.join(common.JOURNAL_DIR, f"{day}.verdict.json")
    with open(vpath, "w", encoding="utf-8") as f:
        json.dump(v_fail, f, ensure_ascii=False, indent=1)
    print(f"Судимый день: {day} — вердикт {v_fail.get('verdict')} "
          f"({v_fail.get('reason')})")
    print(f"Текст апелляции: «{text[:120]}…»")

    import appeal
    S.ask_confirm("Сейчас подача (потратится 1 из 2 квоты) + ОДИН запрос "
                  "к твоему API (апелляционный судья)")
    res = appeal.submit(day, text)
    if not res.get("ok"):
        print("Подача отклонена:", res.get("error"))
        return

    a = res.get("appeal") or {}
    status = a.get("status")
    print(f"\nСтатус апелляции: {status}")
    if status == "accept":
        print(f"ПРИНЯТА: {a.get('reason', '')}")
        print(f"XP возвращено, день извинён; остаток квоты: "
              f"{res.get('quota_left')}")
    elif status == "reject":
        print(f"ОТКЛОНЕНА: {a.get('reason', '')}")
        print(f"Остаток квоты: {res.get('quota_left')}")
    elif status == "pending":
        print("API молчит — на рассмотрении (в бою повторит следующий "
              "вечер). Причина попыток:", a.get("attempts"))
        return
    else:
        print("Неожиданный статус:", json.dumps(a, ensure_ascii=False)[:400])
        return

    # ---- боевой сигнал итога (напрямую: демона в стенде нет) -------------
    name = "appeal_ok" if status == "accept" else "appeal_reject"
    print(f"\nИграю сигнал «{name}»...")
    ok, err = S.play_signal(name)
    print("Звук прозвучал." if ok else f"Звук НЕ прозвучал: {err}")
    print(f"Логи стенда: {os.environ['HRANITEL_LOG_DIR']}")


if __name__ == "__main__":
    main()
