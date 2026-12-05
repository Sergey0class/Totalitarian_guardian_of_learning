# -*- coding: utf-8 -*-
"""pytest-конфигурация тестов Хранителя.

Суиты tests/test_*.py — СТАНДАЛОН-скрипты (свой вывод, свой счётчик
проверок, env-настройка на уровне модуля). Если pytest попытается
импортировать их как тест-модули, глобальный импорт common.py с
чужими путями ломает сбор (PermissionError /var/lib/hranitel —
ровно то, что ловил Критик; v1.8.0-rc: так ломал и чужой
test_ui_server.py — sqlite-ошибка в соседнем суите). Поэтому pytest
их НЕ импортирует: каждый суит запускается ОТДЕЛЬНЫМ процессом из
test_fixes_v122.py (обёртки test_script_*), а напрямую собирается
только pytest-суит регрессий v1.2.2.

    python3 tests/test_rules.py        # по-прежнему работает автономно
    python -m pytest tests/            # и ЭТО теперь тоже работает
"""
import os

HERE = os.path.dirname(os.path.abspath(__file__))

collect_ignore = [
    "test_rules.py",
    "test_scenario.py",
    "test_install.py",
    "test_courses.py",
    "test_api.py",
    "test_models.py",
    "test_final_v124.py",
    "test_wsl.py",
    "test_api_cascade.py",
    "test_penalty_fair.py",
    "test_rules_cfg.py",
    "test_ladder.py",
    "test_appeal.py",
    "test_predictor.py",
    "test_logging.py",
    "test_telemetry.py",
    "test_browser_fix_r7.py",   # v1.8.0-r7: инцидент «path 1001»
    "test_r8_fixes.py",         # v1.8.1-r8: AW-трей, rc=0, контакт расширения
    "test_v182_fixes.py",       # v1.8.2: CRX-политика, локаль, вердикт до года, agent_seen
    "test_sounds.py",           # v1.9.0: звуковые сигналы (смена/апелляции/лупы)
    "test_notation.py",         # v1.10.0: нотации (жёсткий критик по сигналу
                                # предсказателя, робо-голос, 1 раз за смену)
    "test_away_work.py",        # v1.11.0: тумблер «работа не у компьютера»
                                # (капчи АФК не приходят, тишина = работа)
    "test_apps.py",             # v1.12.0: приложения — плашка «Это полезное
                                # приложение?», фокус = работа/списание
    "test_r3_fixes.py",         # v1.13.0: правки раунда 3 перекрёстного
                                # ревью (гейт/спуфинг/списание/кэш/доки)
    "test_r4_fixes.py",         # v1.14.1: правки раунда 4 перекрёстного
                                # ревью (exe-привязка/инъекция @/таймаут/сброс/фолбэк)
    "test_r5_fixes.py",         # v1.14.1: финальная сборка — пиннинг source
                                # (R5-1), категории app-правил (R4-7), замок
                                # баз (R4-9), формулировки UI (R4-10+R5-2),
                                # rc честного SKIP (R5-4), стамп v1.14.1
    "test_notation_memory.py",  # v1.14.0: память ИИ-критика — база
                                # злопамятства + карта тёмной личности
                                # (контекст нотаций, изоляция от судьи)
    "test_presence.py",
    # v1.7.0 П2 удалён (решение владельца): test_video.py заменён
    # на test_site_marks.py + test_unuseful.py
    "test_ui_server.py",
    "test_site_marks.py",
    "test_unuseful.py",
    "test_extension.py",
    "test_docs.py",
    "test_ui_e2e.py",
    "test_extension_e2e.py",
    "test_v143_fixes.py",       # v1.14.3: баг-лист 2026-12-04 (.wslconfig,
                                # архив, ключи API, отклик UI, снимок
                                # телеметрии, формулировки, раздел F5)
    "test_v144_fixes.py",       # v1.14.4: баг-лист №2 2026-12-04 (паровозик,
                                # пересуд «Год не начат», неполезное в люфте,
                                # тест-звук, логи-кнопка, стенды, ozone-скролл)
    "test_v145_fixes.py",       # v1.14.5: баг-лист №3 2026-12-04 (сокет WSLg,
                                # дикция/громкость нотации, честная длительность,
                                # TTL-кэши снимка, тихий replay, биты 15 с)
    "test_v146_fixes.py",       # v1.14.6: баг-лист №4 2026-12-05 (лаги UI,
                                # статичное меню, сброс таймера, неполезное время)
    "emulate_year.py",
]
