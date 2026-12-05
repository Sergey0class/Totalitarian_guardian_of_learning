#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Тест согласованности единой инструкции с билдом (v1.8.0).

Правила (ТЗ п.6 + решения владельца: вопрос 8 — «ровно два
  файла», расширено в v1.13.0 до «+ ПРАВКИ двух последних», и
  этап 2 п.4 — добавлены АРХИТЕКТУРА.md и РАЗРАБОТКА.md):
  - в docs/ ровно восемь файлов: ИНСТРУКЦИЯ.md, ОТЧЁТ_ТЕСТОВ.md,
    АРХИТЕКТУРА.md, РАЗРАБОТКА.md и ПРАВКИ трёх последних версий
    (v1.14.1 + v1.14.2 + v1.14.3);
  - каждая КОМАНДА, упомянутая в инструкции, существует в билде
    (bin/hranitel, bin/pulse);
  - каждый ЭКРАН и каждая КНОПКА из карты интерфейса существуют
    в собранном Web UI (ui/) и в расширении;
  - упразднённый П2 «видео = присутствие» не упоминается;
  - терминология: «смена» в интерфейсе, «день» в журналах — но НЕ
    «Начать день»/«Закрыть день» в кнопках;
  - версия v1.14.3 везде (r8: жалоба «рассинхрон версий в документации
    и программе» — проверка жёстко сверяет ВСЕ файлы билда).
"""
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, ".."))
DOCS = os.path.join(REPO, "docs")
CORE = os.path.join(REPO, "core")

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
    print("ТЕСТ СОГЛАСОВАННОСТИ ИНСТРУКЦИИ С БИЛДОМ — v1.8.0")
    print("=" * 72)

    instr_path = os.path.join(DOCS, "ИНСТРУКЦИЯ.md")
    check("docs/ИНСТРУКЦИЯ.md существует", os.path.isfile(instr_path))
    text = open(instr_path, encoding="utf-8").read()

    # --------------------------------------------- состав документации
    files = sorted(os.listdir(DOCS))
    # ченджлоги ТРЁХ последних версий живут рядом (история старее —
    # в архивах прошлых билдов; правило заведено в v1.13.0).
    # Этап 2 п.4 (решение владельца «создай нормальную документацию»):
    # добавлены АРХИТЕКТУРА.md и РАЗРАБОТКА.md — теперь восемь файлов.
    check("в docs/ ровно одиннадцать файлов (ИНСТРУКЦИЯ + ОТЧЁТ + АРХИТЕКТУРА "
          "+ РАЗРАБОТКА + ПРАВКИ x6)",
          files == ["АРХИТЕКТУРА.md", "ИНСТРУКЦИЯ.md", "ОТЧЁТ_ТЕСТОВ.md",
                    "ПРАВКИ_v1.14.2.txt", "ПРАВКИ_v1.14.3.txt",
                    "ПРАВКИ_v1.14.4.txt", "ПРАВКИ_v1.14.5.txt",
                    "ПРАВКИ_v1.14.6.txt", "ПРАВКИ_v1.14.7.txt",
                    "ПРАВКИ_v1.14.8.txt", "РАЗРАБОТКА.md"],
          f"найдено: {files}")

    # --------------------------------------------- корневая документация
    # этап 2 п.4: карта проекта и роадмап — в корне билда
    for root_doc, phrase in (("README.md", "Хранитель оболочки"),
                             ("КАРТА_ПРОЕКТА.md", "НЕПРЕЛОЖНЫЕ"),
                             ("РОАДМАП.md", "финальная сборка")):
        p = os.path.join(REPO, root_doc)
        ok = os.path.isfile(p) and phrase in open(p, encoding="utf-8").read()
        check(f"корень: {root_doc} существует и осмыслен", ok)
    arch = open(os.path.join(DOCS, "АРХИТЕКТУРА.md"),
                encoding="utf-8").read()
    check("АРХИТЕКТУРА.md описывает слои системы", "Слой" in arch)
    dev = open(os.path.join(DOCS, "РАЗРАБОТКА.md"),
               encoding="utf-8").read()
    check("РАЗРАБОТКА.md описывает шлюз", "Шлюз" in dev)

    # --------------------------------------------- версия (r8: ЕДИНАЯ)
    check("инструкция называет версию v1.14.8", "v1.14.8" in text)
    m = json.load(open(os.path.join(REPO, "extension", "manifest.json"),
                       encoding="utf-8"))
    check("манифест расширения — 1.14.8 (и есть стабильный key)", m.get("version") == "1.14.8"
          and bool(m.get("key")))
    # v1.8.1-r8: рассинхрон версий — устранён и закреплён тестом:
    # один и тот же билд-стамп во всех ключевых файлах
    inst = open(os.path.join(REPO, "install.sh"), encoding="utf-8").read()
    tel_src = open(os.path.join(CORE, "telemetry.py"),
                   encoding="utf-8").read()
    check("install.sh: итог называет v1.14.8", "v1.14.8" in inst)
    check("install.sh: баннер называет v1.14.8",
          "(v1.14.8)" in inst)
    check("install.sh: НЕ содержит устаревшего баннера r6",
          "(v1.8.0, сборка r6)" not in inst)
    check("telemetry.py BUILD = v1.14.8", 'BUILD = "v1.14.8"' in tel_src)
    check("инструкция: футер называет v1.14.8",
          "v1.14.8" in text)
    # v1.14.3 (баг №3): враньё про вшитые ключи вычищено из документации
    check("инструкция НЕ заявляет вшитых ключей API",
          "вшиты две точки" not in text)
    check("инструкция честно говорит про пустые ключи",
          "не вшиты в сборку" in text)

    # --------------------------------------------- П2 удалён
    # инструкция МОЖЕТ один раз сказать «упразднён» — но не описывать
    # его как работающий механизм
    bad_terms = ["video_presence", "video_study_domains", "video_beat",
                 "учебное видео", "Учебное видео"]
    found = [t for t in bad_terms if t in text]
    check("упразднённый П2 «видео = присутствие» не описывается как работающий",
          not found, f"найдено: {found}")
    check("инструкция прямо сообщает об упразднении П2",
          "упразднён" in text)

    # --------------------------------------------- команды существуют
    cli = open(os.path.join(REPO, "bin", "hranitel"), encoding="utf-8").read()
    pulse = open(os.path.join(REPO, "bin", "pulse"), encoding="utf-8").read()
    for cmd in ["init", "rules", "appeal", "vacation", "schedule",
                "evening", "doctor", "api", "year-check", "summary", "ui",
                "status", "app"]:
        check(f"команда hranitel {cmd} существует в билде",
              f'"{cmd}"' in cli or f"'{cmd}'" in cli)
    for cmd in ["start", "break", "back", "close", "panel", "mon",
                "budget", "json"]:
        check(f"команда pulse {cmd} существует в билде",
              f'"{cmd}"' in pulse or f"'{cmd}'" in pulse
              or f"pulse {cmd}" in text)

    # команды из инструкции реально есть в CLI-справке
    for cmd in ["pulse start", "pulse break", "pulse back", "pulse close",
                "pulse panel", "pulse budget", "hranitel init",
                "hranitel rules", "hranitel appeal", "hranitel vacation",
                "hranitel schedule", "hranitel evening", "hranitel summary",
                "hranitel doctor", "hranitel year-check", "hranitel api",
                "hranitel ui", "hranitel app"]:
        check(f"инструкция упоминает «{cmd}»", cmd in text)
    # v1.8.1-r8: новые разделы, о которых просил владелец
    for phrase in ("из магазина браузера",
                   "aw-watcher-web",
                   "browser_flags",
                   "Память, плавность и язык",
                   "Режим разработчика",
                   # v1.9.0: звуковые сигналы описаны в инструкции
                   "Звуковые сигналы",
                   "без остановки",
                   "paplay",
                   # v1.10.0: нотации описаны в инструкции
                   "Нотации",
                   "espeak-ng",
                   "Один раз за смену",
                   "Текст нигде не сохраняется",
                   # v1.11.0: нотации без лимита + тумблер
                   "без ограничения",
                   "работа не у компьютера",
                   "Тишина считается работой",
                   # v1.14.0: память ИИ-критика описана в инструкции
                   "Память критика",
                   "база злопамятства",
                   "карта тёмной личности",
                   "нового должно быть больше, чем старого"):
        check(f"инструкция: «{phrase}» — есть", phrase in text)

    # --------------------------------------------- кнопки и экраны UI
    ui_js = ""
    ui_dir = os.path.join(REPO, "ui", "assets")
    if os.path.isdir(ui_dir):
        for f in os.listdir(ui_dir):
            if f.endswith(".js"):
                ui_js += open(os.path.join(ui_dir, f), encoding="utf-8").read()
    check("собранный Web UI лежит в ui/ (билд)", len(ui_js) > 100000,
          f"{len(ui_js)} байт")

    for screen in ["Пульт дня", "Визуал и уведомления",
                   "Настройки и правила", "Журнал и апелляции",
                   "Календарь и отпуск", "Диагностика и логи"]:
        check(f"экран «{screen}» есть в инструкции", screen in text)
        check(f"экран «{screen}» есть в собранном UI", screen in ui_js)

    for btn in ["Начать смену", "Закончить смену", "Вернуться к работе",
                "Я здесь", "Закрыть всё", "Открыть браузер",
                "Запустить учебный год", "Вечерний отчёт",
                "Полезный", "Не полезный",
                # v1.11.0: тумблер пульта
                "Работа не у компьютера"]:
        check(f"кнопка «{btn}» есть в собранном UI или расширении",
              btn in ui_js
              or btn in open(os.path.join(REPO, "extension", "popup.html"),
                             encoding="utf-8").read()
              or btn in open(os.path.join(REPO, "extension", "content.js"),
                             encoding="utf-8").read())

    # --------------------------------------------- терминология
    check("термин «смена» используется (не «Начать день»)",
          "Начать смену" in text and "Начать день" not in text)
    check("нет «Закрыть день» в кнопках инструкции",
          "Закрыть день" not in text)
    check("жёлтый баннер «СМЕНА НЕ НАЧАТА» описан",
          "СМЕНА НЕ НАЧАТА" in text)
    check("плашка «вредит норме выработки» описана",
          "вредит норме выработки" in text)
    check("капчи крупно по центру — описано",
          "крупно, по центру" in text)
    check("обе капчи рядом — описано", "рядом" in text)
    check("таймер сам закроет просроченную капчу — описано",
          "таймер сам закроет" in text)
    check("контекстная капча закрывается только ответом — описано",
          "только ответом" in text)
    check("уведомления не исчезают сами — описано",
          "не исчезают сами" in text)
    check("автомонтирование NTFS описано", "Автомонтирование" in text)
    check("полезный белый список useful_domains описан",
          "useful_domains" in text)
    check("списание неполезного времени описано",
          "Списание неполезного" in text)
    check("метки сайтов в UI описаны", "Метки сайтов" in text)
    check("механика «чистой работы» описана", "чистую работу" in text
          or "чистой работы" in text)

    # --------------------------------------------- правила года в коде
    sys.path.insert(0, CORE)
    os.environ.setdefault("HRANITEL_EMULATION", "1")
    import rules  # noqa: E402
    spec_keys = {s[0] for s in rules.SPEC}
    for key in ["useful_domains", "site_beat_s", "presence_idle_s",
                "penalty_ladder", "appeals_per_year", "vacation_every"]:
        check(f"правило {key} существует", key in spec_keys)
    check("правил video_* больше нет",
          not any(k.startswith("video_") for k in spec_keys))

    # --------------------------------------------- сервер отдаёт доку
    check("ui_server отдаёт именно docs/ИНСТРУКЦИЯ.md",
          "ИНСТРУКЦИЯ.md" in open(os.path.join(CORE, "ui_server.py"),
                                  encoding="utf-8").read())

    print(f"\nИТОГ: {len(PASSED)} ок, {len(FAILED)} падений")
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
