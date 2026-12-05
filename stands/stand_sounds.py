#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""СТЕНД 4 — «Звуки»: все сигналы + диагностика цепочки (боевой код).

Что происходит:
  1) диагностика БЕЗ воспроизведения: есть ли paplay/pactl, где сокет
     WSLg, отвечает ли сервер PulseAudio (pactl info), цел ли каталог
     сигналов — если что-то сломано, стенд печатает ПРИЧИНУ (это же
     увидит доктор при старте демона v1.14.4);
  2) последовательно играются ВСЕ 7 сигналов (тест + 4 одноразовых +
     2 лупа), каждый — с честным результатом: прозвучал или почему нет;
  3) лупы играют по 2 всплеска, чтобы услышать «неприятность» без
     многочасового спектакля.

Если звука нет — стенд назовёт виновника (обычно paplay не находит
сервер PulseAudio WSLg или пакет pulseaudio-utils не установлен).

Запуск:  hranitel стенд звуки
"""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import standlib as S                                        # noqa: E402


def main():
    S.prepare("звуки", verbose=False)
    import sound

    print("=" * 64)
    print("СТЕНД «ЗВУКИ» — диагностика и прогон всех сигналов")
    print("=" * 64)

    # ---- 1. диагностика цепочки (без звука) ------------------------------
    probe = sound.probe_audio()
    print("\n1) Диагностика звуковой цепочки (без воспроизведения):")
    print(f"   paplay:            {'ЕСТЬ' if probe.get('paplay') else 'НЕТ (apt-get install pulseaudio-utils)'}")
    print(f"   pactl:             {'ЕСТЬ' if probe.get('pactl') else 'НЕТ (apt-get install pulseaudio-utils)'}")
    print(f"   WSL (среда):       {'да' if probe.get('wsl') else 'нет (обычный Linux)'}")
    print(f"   сокет WSLg:        "
          f"{'есть' if probe.get('wslg_socket') else 'нет'}"
          f" (unix:/mnt/wslg/pulse/native)")
    print(f"   сервер PulseAudio: "
          f"{probe.get('server') or 'НЕ ОТВЕЧАЕТ'}")
    if probe.get("error"):
        print(f"   ОШИБКА: {probe.get('error')}")
    print(f"   каталог сигналов: {'ок' if probe.get('sounds_dir') else 'НЕТ'}")

    # ---- 2. прогон всех сигналов ------------------------------------------
    order = [
        ("test", "тест-сигнал: «пик-пик» (кнопка «Тест уведомления»)"),
        ("smena_pass", "смена закрыта, норма выполнена"),
        ("smena_fail", "смена закрыта, норма НЕ выполнена"),
        ("appeal_ok", "апелляция принята"),
        ("appeal_reject", "апелляция отклонена"),
        ("site_loop", "неполезный сайт (луп, 2 всплеска)"),
        ("captcha_loop", "АФК-капча в штрафной день (луп, 2 всплеска)"),
    ]
    print("\n2) Прогон сигналов (громкость системы — твоя):")
    fails = 0
    for name, desc in order:
        path = sound.file_path(name)
        if not path or not os.path.isfile(path):
            print(f"   [ {name:14s} ] ФАЙЛ ОТСУТСТВУЕТ: {path}")
            fails += 1
            continue
        print(f"   [ {name:14s} ] {desc} — слушай...")
        sys.stdout.flush()
        ok, err = S.play_signal(name)
        if not ok:
            print(f"        НЕ ПРОЗВУЧАЛО: {err}")
            fails += 1
        time.sleep(1.2)

    # ---- 3. итог ----------------------------------------------------------
    print("\n3) Итог:")
    if fails == 0:
        print("   ВСЕ сигналы прозвучали. Звуковая цепочка Хранителя "
              "здорова: и сигналы, и озвучка нотаций будут слышны.")
    else:
        print(f"   НЕ ПРОЗВУЧАЛО/ОТСУТСТВУЕТ: {fails} шт. — см. причины "
              "выше; чаще всего:")
        print("   * pulseaudio-utils не установлен: "
              "sudo apt-get install -y pulseaudio-utils")
        print("   * paplay не находит сервер WSLg — проверь "
              "/mnt/wslg/pulse/native и PULSE_SERVER")
        print("   * упаковка обновления не скопировала sounds/: "
              "sudo bash install.sh")
    print(f"   Логи стенда: {os.environ['HRANITEL_LOG_DIR']}")


if __name__ == "__main__":
    main()
