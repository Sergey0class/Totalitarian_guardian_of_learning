#!/usr/bin/env bash
# ============================================================
#  ХРАНИТЕЛЬ ОБОЛОЧКИ — самоустановщик (v1.14.8: правки
#  2026-12-05 — doctor отличает «Pocket TTS грузит модель» (норма
#  после загрузки WSL) от «не работает»; tts-test ждёт модель;
#  CLI-доктор «год не начат» — не ПАДА; v1.14.7: ActivityWatch
#  честная строка; v1.14.6: лаги UI, статичное
#  меню, сброс таймера, неполезное время, Pocket TTS; v1.14.4: отчёты «паровозиком», пересуд «Год не
#  начат», неполезное в люфте, звук-тест, скролл, «Скачать логи», стенды;
#  v1.14.3: баг-лист; v1.14.2: корпоративный браузер + расширение)
#  «Это полезное приложение?» при открытии нового приложения в Линуксе;
#  одобренные = семантика «работа не у компьютера» пока они в фокусе,
#  неодобренные = неполезное время + неприятный фон. v1.11.0: по первому
#  сигналу предсказателя ИИ-критик читает нотацию робо-голосом
#  Pocket TTS прямо во время работы, 1 раз за смену, в любом режиме;
#  текст нигде не сохраняется. v1.9.0: звуковые сигналы — итоги смены
#  и апелляций, луп капчи штрафного дня и «неполезного» сайта; играются
#  демоном Пульса через paplay, при беззвучном наказании — короткие
#  окна mute на каждый всплеск. Иначе как v1.8.2.
#  v1.8.0: Web UI на 8788,
#  метки сайтов и списание неполезного времени вместо П2 «видео»;
#  v1.7.1: ключ репозитория Яндекса — три адреса с запасным;
#  v1.7.0: сердцебиение агента, транзакции; v1.6.0: единая проверка)
#  v1.8.0-r6: 1) keep-alive — триггер входа Windows явно на текущего
#  пользователя (-User DOMAIN\имя): без прав администратора задача
#  «вход любого пользователя» НЕ создаётся — «Отказано в доступе»
#  (реальный кейс боевой установки r5); ответ PowerShell приходит
#  читаемым ([Console]::OutputEncoding=UTF8 + запасной decode
#  CP866→UTF-8 — раньше в логе были кракозябры); 2) в WSL audit
#  честно и ПОНЯТНО: ядро Microsoft собирается без подсистемы audit
#  — «Operation not permitted» это НОРМА для WSL, перевод часов
#  ловят другие слои (clock_jumps по CLOCK_BOOTTIME, HTTP Date,
#  chrony); 3) ТЕЛЕМЕТРИЯ БОЕВОЙ работы: локальный журнал
#  /var/lib/hranitel/telemetry/events.jsonl (вердикты, исходы
#  каскада API, заметные события дня, doctor) — при сборке новых
#  патчей по нему видно, что шло не так; ничего не отправляется.
#  v1.8.0-r7 (инцидент «path 1001», 2026-12-02): кнопка «Открыть
#  браузер» НЕ работала нигде — ни в Web UI, ни ярлыком Пуска Windows,
#  ни вручную из терминала: [FATAL:path_service.cc] «Failed to get
#  the path for 1001». 1001 = chrome::DIR_USER_DATA: браузер не смог
#  СОЗДАТЬ каталог профиля ~/.config/yandex-browser, потому что сам
#  ~/.config ученика на чистой системе создал наш установщик (mkdir
#  от root в шаге пользовательских служб), а chown касался только
#  подкаталога systemd — ученик не может писать в root-own каталог,
#  отсюда одинаковый крах во ВСЕХ путях запуска. Теперь: (1) chown
#  всей ~/.config; (2) предпроверка браузера после установки — запись
#  в ~/.config от имени ученика; (3) кнопка UI самолечит владение
#  и шлёт stderr браузера в лог (не DEVNULL), ранний крах виден
#  телеметрией и уведомлением; (4) bin/fix-browser — скорая починка
#  без переустановки.
#  v1.8.2 (боевые жалобы 2026-12-02, вторая порция): 1) РАСШИРЕНИЕ
#  БЕЗ РЕЖИМА РАЗРАБОТЧИКА — CRX3 + политика ExtensionInstallForcelist
#  Яндекс Браузера (жалобы №1/№7: браузер просил включить режим
#  разработчика, иначе расширение молчит); ключ в сборке — ID стабилен,
#  обновления — с нашего UI-сервера /crx/…; 2) локаль ru_RU.UTF-8 —
#  РОБАСТНО (жалоба №2: r8 прописал LANG, не сгенерировав локаль —
#  bash спамил setlocale; теперь строка в /etc/locale.gen → locale-gen
#  → проверка → update-locale + самолечение отравленных машин);
#  3) вердикт до старта года — «Год не начат», без телеметрических
#  приписок (жалоба №4 «Выходной/отпуск: вердикт не выносится
#  (телеметрия неполная: …)»); 4) капча «полезность сайта» и плашка —
#  только в идущей смене, апелляции — только после init (жалоба №3);
#  5) живость агента — по сокет-сердцебиению agent_seen, а не только
#  по xprintidle (жалоба №5: doctor ругался на живой агент в WSL);
#  6) docs/ проверяются установщиком — итог не врёт «OK» на пустом
#  месте (жалоба №6: кнопка «Инструкция» падала с ENOENT); 7) рамка
#  контраста вокруг уведомлений расширения (жалоба №8).
#  v1.8.1-r8 (боевые жалобы 2026-12-02, после r7): 1) ActivityWatch
#  валился по кругу (рестарт-луп №200+) на трей-иконке Qt — «Could not
#  load the Qt platform plugin xcb» → служба hranitel-aw теперь
#  работает с QT_QPA_PLATFORM=offscreen + ставится libxcb-cursor0
#  (половина «молчит» в панели полноты уходит); 2) «браузер упал»
#  при живом браузере — Chromium передаёт URL живому экземпляру
#  и выходит с кодом 0: сторож больше не считает это падением;
#  3) живость расширения — приёмник отмечает контакт (пинг раз в
#  30 с), отчёт/доктор говорят «на связи N мин назад» вместо «молчит»;
#  4) локаль ru_RU.UTF-8 + --lang=ru — интерфейс браузера по-русски;
#  5) ЕДИНАЯ версия билда v1.8.1-r8 во всех файлах (жалоба:
#  «рассинхрон версий в документации и программе»); 6) инструкция
#  переписана лаконичнее + разделы: память/плавность WSL,
#  расширение ActivityWatch из магазина.
#  v1.8.0-r5 (инцидент Debian 2026-12-02): два источника репозитория
#  Яндекса с РАЗНЫМИ ключами ломали ВЕСЬ apt — «E: Conflicting values
#  set for option Signed-By … The list of sources could not be read»
#  (наша строка от прежних сборок с yandex.gpg + собственная строка
#  пакета yandex-browser-stable с yandex-browser.gpg): переустановка
#  падала на «не ставится базовый минимум», хотя интернет был.
#  Теперь: саната дублей ДО первого apt-вызова, наш ключ называется
#  yandex-browser.gpg (как у пакета — одинаковые signed-by
#  не конфликтуют), миграция старых строк, снос убирает наш источник.
#  v1.8.0-r4 (Debian/WSL): вывод apt-get при неудаче больше НЕ глушится
#  — ошибки уходят и на экран, и в лог (реальный кейс: «ФАТАЛЬНО:
#  не ставится базовый минимум» без единой строки причины); апдейт
#  пакетных списков повторяется разово через 30 с (в свежем WSL лок
#  держит фоновый apt-daily); финал называет, каких ПРОГРАММ не
#  хватает, и не роняет установку, если всё уже стоит; имя дистрибутива
#  в заголовке — настоящее (Debian, а не «Ubuntu» по умолчанию).
#  v1.8.0-r3 (ревью, Debian): ПОЛНЫЙ лог установки
#  (/var/log/hranitel-install.log) + итоговый вердикт по шагам;
#  работа на чистом Debian без curl/wget; keep-alive создаётся
#  через PowerShell Register-ScheduledTask; auditd честно грузит
#  правила в ядро с диагностикой ошибки.)
#  Запускать на свежем Linux Mint (или Ubuntu/Debian) от root:
#      sudo bash install.sh
#  Либо ВНУТРИ дистрибутива WSL 2 (Ubuntu) — там же, от root:
#      sudo bash install.sh
#  После установки:      hranitel init
#
#  В WSL установщик сам:
#    - включает systemd в /etc/wsl.conf (нужен перезапуск
#      дистрибутива, если только что включили);
#    - ставит окна-инструменты (yad/notify/xprintidle) — GUI и звук
#      идут через WSLg прямо на рабочий стол Windows;
#    - создаёт задачу планировщика Windows «HRANITEL KeepAlive»,
#      чтобы дистрибутив не засыпал, пока Windows работает
#      (мониторинг честный весь день);
#    - ActivityWatch запускается пользовательской службой
#      (в WSLg нет автозапуска .desktop рабочего стола).
#  В WSL НЕ делаем: efibootmgr/NVRAM (загрузчика Linux нет),
#  timedatectl localtime (часами владеет Windows), fstab/NTFS
#  (диски уже смонтированы в /mnt/c, /mnt/d).
#
#  v1.8.0 на ЖЕЛЕЗЕ: АВТОМОНТИРОВАНИЕ всех NTFS-разделов (кроме
#  EFI и среды восстановления) в /mnt/windows/<метка> с записью
#  в /etc/fstab (nofail — система грузится и без диска). Пункт 1 ТЗ:
#  «разделы готовы сразу после установки». hranitel init про
#  монтирование больше не спрашивает.
#
#  Переменная HRANITEL_INSTALL_ROOT (только для тестов/эмуляции)
#  задаёт корень целевой системы, например /tmp/мак-система —
#  тогда root не нужен и системные команды подменяются макетами.
# ============================================================
set -euo pipefail

ROOT="${HRANITEL_INSTALL_ROOT:-}"
if [[ -z "$ROOT" && $EUID -ne 0 ]]; then
  echo "Запусти от root: sudo bash install.sh"; exit 1
fi

# v1.3.0: среда — WSL 2 или голое железо (HRANITEL_FORCE_WSL=1 —
# принудительный WSL-режим для испытаний на любой машине)
IS_WSL=0
if grep -qi microsoft /proc/sys/kernel/osrelease 2>/dev/null \
   || [[ "${HRANITEL_FORCE_WSL:-0}" == "1" ]]; then
  IS_WSL=1
fi

SRC_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# v1.7.0 (ревью 3, п.17): под set -o pipefail конвейер ls|grep|head
# ловит SIGPIPE (grep пишет дальше, когда head уже вышел) и РОНЯЕТ
# скрипт раньше дружелюбной проверки. || true гасит только статус
# подстановки, пустой результат по-прежнему ловится ниже.
TARGET_USER="${SUDO_USER:-$(ls "${ROOT}/home" 2>/dev/null \
  | grep -v -e lost+found -e hranitel | head -1 || true)}"
# v1.2.4: пустой пользователь (машина без /home-аккаунтов) не должен
# молча разваливать установку на невнятных путях
if [[ -z "${TARGET_USER// /}" ]]; then
  echo "В /home не найден пользователь ученика."
  echo "Создай пользователя (первый вход в новую систему) и повтори установку."
  exit 1
fi
TARGET_HOME="${ROOT}/home/$TARGET_USER"

# v1.8.0-r3: ПОЛНЫЙ лог — и на экран, и в файл: вердикт легко
# прислать целиком (раньше в файл попадал только stderr, и лог
# установки состоял из пустоты). Файл в /var/log, режим 644 —
# читается и учёткой ученика без root.
LOG_DIR="${ROOT}/var/log"
LOG="${LOG_DIR}/hranitel-install.log"
if ! mkdir -p "$LOG_DIR" 2>/dev/null || ! touch "$LOG" 2>/dev/null; then
  LOG="/tmp/hranitel-install.log"     # запасной путь (эмуляция без root)
fi
: > "$LOG"
chmod 644 "$LOG" 2>/dev/null || true
# подмена stdout/stderr: весь дальнейший вывод идёт и на экран,
# и в лог (tee в process substitution живёт до конца скрипта)
exec > >(tee -a "$LOG") 2>&1
# при провале (set -e) пишем в лог ГДЕ упали — присланный лог
# больше не «упало где-то в середине»
trap 'rc=$?; echo ""; echo "УСТАНОВКА ПРОВАЛЕНА НА ШАГЕ: $BASH_COMMAND"; echo "  (строка $LINENO, код $rc). Полный лог: $LOG — пришли файл целиком"' ERR

# вердикт по шагам — заполняется по ходу, печатается в конце
PKG_STATUS="?"
YB_STATUS="?"
AW_STATUS="?"
SVC_STATUS="?"
USVC_STATUS="?"
KEEPALIVE_STATUS="— не WSL, задача не нужна"
AUDIT_STATUS="?"

# v1.8.0-r3: скачивалки — curl, а на чистом Debian его может не быть
# (ставится ниже первым делом): тогда wget. Флаги эквивалентны.
dl() {    # dl <сек> <url> <файл> — скачать в файл
  if command -v curl >/dev/null 2>&1; then
    curl -fsL --max-time "$1" --retry 2 "$2" -o "$3" 2>/dev/null
  else
    wget -q --timeout="$1" --tries=2 -O "$3" "$2" 2>/dev/null
  fi
}
fetch() { # fetch <сек> <url> — напечатать тело в stdout
  if command -v curl >/dev/null 2>&1; then
    curl -fsL --max-time "$1" --retry 2 "$2" 2>/dev/null
  else
    wget -q --timeout="$1" --tries=2 -O - "$2" 2>/dev/null
  fi
}

# v1.8.0-r4: имя дистрибутива — ДО баннера. sudo вычищает переменные
# WSL, и заголовок на Debian-машине врал «дистрибутив Ubuntu».
# Берём из WSL_DISTRO_NAME, иначе из UNC-пути wslpath, иначе hostname
# (тот же алгоритм, что ниже в keep-alive, — вычисляем один раз).
if [[ $IS_WSL -eq 1 ]]; then
  DNAME="${WSL_DISTRO_NAME:-}"
  if [[ -z "$DNAME" ]] && command -v wslpath >/dev/null 2>&1; then
    WP="$(wslpath -w / 2>/dev/null || true)"   # вид: \\wsl.localhost\Debian\
    WP="${WP#\\\\wsl\$\\}"
    WP="${WP#\\\\wsl.localhost\\}"
    DNAME="${WP%\\}"
  fi
  [[ -z "$DNAME" ]] && DNAME="$(hostname 2>/dev/null || true)"
fi
echo "============================================================"
echo " Хранитель оболочки — установка (v1.14.8)"
echo " Пользователь ученика: $TARGET_USER"
echo " Лог установки: $LOG (при проблемах пришли его целиком)"
echo " Старт: $(date '+%F %T')"
if [[ $IS_WSL -eq 1 ]]; then
  echo " СРЕДА: WSL 2 (дистрибутив ${DNAME:-Ubuntu}),"
  echo "        графика и звук — через WSLg"
else
  echo " СРЕДА: голое железо (Linux рядом с Windows)"
fi
[[ -n "$ROOT" ]] && echo " РЕЖИМ ЭМУЛЯЦИИ: корень системы $ROOT"
echo "============================================================"

# ---------- 1. Проверки ---------------------------------------------------
if [[ ! -f "${ROOT}/etc/os-release" ]]; then
  echo "Не найден /etc/os-release — это Linux?"; exit 1
fi
. "${ROOT}/etc/os-release"
echo "Система: $PRETTY_NAME"

# v1.8.0-r5 (инцидент Debian): репозиторий Яндекса мог быть прописан
# ДВАЖДЫ с РАЗНЫМИ ключами — нашу строку писали прежние сборки
# (signed-by=/usr/share/keyrings/yandex.gpg), а пакет
# yandex-browser-stable при установке заводит СВОЙ источник с ключом
# yandex-browser.gpg. apt на такое отвечает принципиальным отказом:
# «E: Conflicting values set for option Signed-By … The list of
# sources could not be read» — ломаются ВСЕ apt-операции, включая
# базовый минимум (реальный случай: переустановка на Debian падала
# на «не ставится python3/pip/sqlite3/git/unzip», хотя интернет был).
# Саната ДО первого apt-вызова: если строк репозитория больше одной —
# нашу убираем, чужая (пакета) остаётся рабочей. Одиночную нашу строку
# не трогаем — её мигрирует шаг 3 на имя пакета.
YB_ENOUGH=0
YB_ENOUGH="$(grep -rsh 'repo\.yandex\.ru/yandex-browser' \
  "${ROOT}/etc/apt/sources.list" "${ROOT}/etc/apt/sources.list.d" \
  2>/dev/null | wc -l || true)"
if [[ "$YB_ENOUGH" -gt 1 ]] \
   && grep -rsq 'keyrings/yandex\.gpg' \
        "${ROOT}/etc/apt/sources.list" \
        "${ROOT}/etc/apt/sources.list.d" 2>/dev/null; then
  echo "— саната apt: дубль репозитория Яндекса с разными ключами..."
  for f in "${ROOT}/etc/apt/sources.list" \
           "${ROOT}/etc/apt/sources.list.d"/*.list; do
    [[ -f "$f" ]] || continue
    if grep -q 'keyrings/yandex\.gpg' "$f" 2>/dev/null; then
      sed -i '\#signed-by=/usr/share/keyrings/yandex\.gpg#d' "$f"
      [[ -s "$f" ]] || rm -f "$f"
      echo "  наша старая строка убрана из $f"
    fi
  done
  rm -f "${ROOT}/usr/share/keyrings/yandex.gpg"
fi

# v1.8.0-r3 (Debian): в чистом Debian нет ни curl, ни wget — ставим
# curl ДО первой сетевой проверки (apt работает и без них; старый
# код на машине без curl падал с «НЕТ ИНТЕРНЕТА», хотя сеть была)
if ! command -v curl >/dev/null 2>&1 && ! command -v wget >/dev/null 2>&1; then
  echo "— curl/wget отсутствуют (чистый Debian) — ставлю curl..."
  apt-get update -qq >/dev/null 2>&1 || true
  # v1.8.0-r4: при неудаче показываем ПРИЧИНУ (хвост вывода apt),
  # а не только «не поставился» — причина уходит и в лог
  if ! CURL_OUT="$(apt-get install -y -qq curl 2>&1)"; then
    echo "  (curl не поставился — проверку сети пропускаю; скажет apt)"
    [[ -n "$CURL_OUT" ]] && printf '%s\n' "$CURL_OUT" | tail -5 | sed 's/^/    /'
  fi
fi
NET_OK="skip"
if command -v curl >/dev/null 2>&1; then
  curl -s --max-time 10 https://example.com -o /dev/null && NET_OK="ok" || NET_OK="fail"
elif command -v wget >/dev/null 2>&1; then
  wget -q --spider --timeout=10 https://example.com && NET_OK="ok" || NET_OK="fail"
else
  echo "  (нет curl/wget для проверки сети — пропускаю; скажет apt-get)"
fi
if [[ "$NET_OK" == "fail" ]]; then
  echo "НЕТ ИНТЕРНЕТА. Проверь сеть и повтори."; exit 1
fi
[[ "$NET_OK" == "ok" ]] && echo "Интернет есть."

# ---------- 1b. WSL: systemd в /etc/wsl.conf ------------------------------
# Службы Хранителя — systemd. В WSL он по умолчанию выключен;
# включаем и, если пришлось ДОБАВИТЬ, честно требуем перезапуск
# дистрибутива ДО установки (иначе службы не стартуют).
if [[ $IS_WSL -eq 1 ]]; then
  WSL_CONF="${ROOT}/etc/wsl.conf"
  touch "$WSL_CONF"
  NEED_RESTART=0
  if grep -qsE '^[[:space:]]*systemd[[:space:]]*=[[:space:]]*true' "$WSL_CONF"; then
    echo "— WSL: systemd уже включён в /etc/wsl.conf"
  else
    # v1.8.0-ревью: при уже имеющемся systemd=false в секции [boot]
    # добавлялась ВТОРАЯ строка — поведение при дубле не определено.
    sed -i '/^[[:space:]]*systemd[[:space:]]*=/d' "$WSL_CONF"
    if grep -qsE '^\[boot\]' "$WSL_CONF"; then
      sed -i '/^\[boot\]/a systemd=true' "$WSL_CONF"
    else
      printf '\n[boot]\nsystemd=true\n' >> "$WSL_CONF"
    fi
    NEED_RESTART=1
  fi
  # v1.8.0-r3: в эмуляции (ROOT задан) /run/systemd/system проверять
  # нельзя — песочница без systemd; требование перезапуска — только
  # для настоящих запусков (на боевой WSL без systemd не подняться)
  if [[ $NEED_RESTART -eq 1 || ( -z "$ROOT" && ! -d /run/systemd/system ) ]]; then
    echo ""
    echo "=========================================================="
    echo " ВНИМАНИЕ: systemd только что включён (или ещё не работает)."
    echo " Перезапусти дистрибутив и повтори установку:"
    echo "   1) в PowerShell Windows:   wsl --shutdown"
    echo "      (или: wsl --terminate ${WSL_DISTRO_NAME:-<имя>})"
    echo "   2) снова открой Ubuntu и выполни:"
    echo "      sudo bash install.sh"
    echo " systemd нужен службам Хранителя (таймер дня, вечер 23:30,"
    echo " проверка года); без него система не работает."
    echo "=========================================================="
    exit 2
  fi
fi

# ---------- 2. Пакеты ------------------------------------------------------
echo "— Пакеты системы..."
# без интерактивных вопросов apt (tzdata и пр. не остановят установку)
export DEBIAN_FRONTEND=noninteractive
# v1.8.0-ревью: на свежем WSL списки пакетов пустые, а установка шла
# ДО единственного apt-get update — «Unable to locate package yad».
# v1.8.0-r4: вывод apt при неудаче больше НЕ глушится — ошибки уходят
# на экран и в лог. Разовый повтор через 30 с ловит лок фонового
# apt-daily (свежезагруженный WSL часто держит лок списков минутами).
APT_UPD_OK=0
APT_UPD_OUT=""
if APT_UPD_OUT="$(apt-get update -qq 2>&1)"; then
  APT_UPD_OK=1
else
  echo "  (apt-get update не удалось — жду 30 с и пробую ещё раз:"
  echo "   в свежем WSL лок часто держит фоновый apt-daily)"
  sleep 30
  if APT_UPD_OUT="$(apt-get update -qq 2>&1)"; then
    APT_UPD_OK=1
    echo "  (со второй попытки списки пакетов обновились — это был лок)"
  fi
fi
if [[ $APT_UPD_OK -eq 0 ]]; then
  echo "  (apt-get update не удалось — продолжаю)"
  if [[ -n "$APT_UPD_OUT" ]]; then
    echo "  ---- вывод apt-get update: ----"
    printf '%s\n' "$APT_UPD_OUT" | tail -15 | sed 's/^/  /'
    echo "  -------------------------------"
  fi
  echo "  Частые причины: (1) лок apt — подожди пару минут и повтори"
  echo "   установку; (2) уехавшие часы («is not valid yet») — в PowerShell"
  echo "   wsl --shutdown, потом снова открой дистрибутив; (3) зеркало/DNS —"
  echo "   проверь руками: sudo apt-get update (покажет точную ошибку)."
  # v1.8.0-r5: точный разбор конфликта ключей репозитория
  if printf '%s' "$APT_UPD_OUT" | grep -q 'Conflicting values set for option Signed-By'; then
    echo "  → ДУБЛИ репозитория с разными ключами (файлы названы в ошибке):"
    echo "    найди их: grep -rl repo.yandex /etc/apt/sources.list /etc/apt/sources.list.d/"
    echo "    и оставь ОДИН файл на репозиторий (лишний удали)."
    echo "    Наша старая строка уже вычищена санатой выше; остались чужие."
  fi
fi
# v1.8.0-r3: строгий минимум отделён от «мягких» пакетов, и мягкие
# ставятся ПО ОДНОМУ: раньше ОДИН отсутствующий в Debian пакет ронял
# общий вызов apt целиком (set -e убивал установку на середине)
# v1.8.0-r4: если apt всё-таки не смог — смотрим, чего РЕАЛЬНО не
# хватает: всё уже стоит (python3 в Debian из коробки) — установка
# продолжается; не хватает — финал называет программы ИМЕННО и
# приводит хвост вывода apt (в лог он попадает тоже).
if ! APT_OUT="$(apt-get install -y -qq python3 python3-pip python3-venv sqlite3 git unzip 2>&1)"; then
  MISSING_TOOLS=""
  for t in python3 pip3 sqlite3 git unzip; do
    command -v "$t" >/dev/null 2>&1 || MISSING_TOOLS="$MISSING_TOOLS $t"
  done
  if [[ -z "$MISSING_TOOLS" ]]; then
    echo "  apt не смог доустановить, но все нужные программы уже стоят —"
    echo "  продолжаю (сбой apt не должен ронять рабочую систему)"
  else
    echo "  ФАТАЛЬНО: не хватает:$MISSING_TOOLS — без них Хранитель не работает."
    echo "  ---- вывод apt-get install: ----"
    printf '%s\n' "$APT_OUT" | tail -15 | sed 's/^/  /'
    echo "  --------------------------------"
    echo "  Починка: sudo apt-get update  (покажет ошибку репозиториев),"
    echo "  затем снова:  sudo bash install.sh"
    echo "  Полный лог: $LOG — пришли файл целиком."
    exit 1
  fi
fi
SOFT_PKGS="curl wget yad libnotify-bin xprintidle wmctrl xdotool libcanberra-gtk3-module"
if [[ $IS_WSL -eq 0 ]]; then
  # v1.2.4: efibootmgr — нужен финалу года на железе (NVRAM); v1.7.0
  # (ревью 3, п.17): canberra-gtk-play — НЕ имя пакета — сразу пакет
  # с бинарем libcanberra-gtk3-module; chrony — часы железа
  SOFT_PKGS="$SOFT_PKGS pulseaudio-utils ntfs-3g efibootmgr chrony auditd"
else
  # WSL: GUI и звук — через WSLg; efibootmgr не нужен (в WSL нет
  # загрузчика Linux), chrony не нужен (часами владеет Windows);
  # auditd — попытка (ядро WSL может не уметь audit — тогда судья
  # честно пишет «не проверялось»)
  # v1.8.1-r8: libxcb-cursor0 — Qt 6.5+ без него не поднимает xcb
  # (трей aw-qt валился с SIGABRT: «xcb-cursor0 or libxcb-cursor0
  # is needed to load the Qt xcb platform plugin»)
  SOFT_PKGS="$SOFT_PKGS pulseaudio-utils ntfs-3g auditd libxcb-cursor0"
fi
SOFT_FAIL=""
for p in $SOFT_PKGS; do
  apt-get install -y -qq "$p" >/dev/null 2>&1 || SOFT_FAIL="$SOFT_FAIL $p"
done
if [[ -z "$SOFT_FAIL" ]]; then
  echo "  все пакеты установлены"
  PKG_STATUS="OK — все пакеты (в WSL GUI/звук — через WSLg)"
else
  echo "  НЕ поставились (установка продолжается, но проверь):$SOFT_FAIL"
  PKG_STATUS="частично — не стали:$SOFT_FAIL"
fi

# ---------- 3. Яндекс Браузер для организаций ---------------------------
echo "— Яндекс Браузер для организаций (Chromium)..."
# v1.14.2: ставим КОРПОРАТИВНЫЙ браузер (yandex-browser-corporate).
# Только он поддерживает ExtensionInstallForcelist: обычный
# yandex-browser-stable эту политику игнорирует (расширение не
# ставится), но её наличие блокирует ручную загрузку расширения с
# тем же ID («blocked by the administrator»). Пакет конфликтует со
# stable — apt заменит его при установке.
YB_CMD="yandex-browser-corporate"
YB_PKG="yandex-browser-corporate"
YB_CORP_OK=0
# v1.8.0-r5: МИГРАЦИЯ одиночной нашей старой строки (сборки r2-r4
# писали ключ yandex.gpg): ключ и строка переименовываются в
# yandex-browser.gpg — ровно так пишет СВОЙ источник пакет
# yandex-browser-stable; одинаковые signed-by не конфликтуют (apt
# объединяет их с W-предупреждением), а разные ломают ВЕСЬ apt
# (см. сана-блок в начале). Если старый ключ потерян — строка была
# сломана, убираем её: ниже ключ скачается и строка будет написана
# с новым именем.
if grep -rsq 'keyrings/yandex\.gpg' \
     "${ROOT}/etc/apt/sources.list" \
     "${ROOT}/etc/apt/sources.list.d" 2>/dev/null; then
  if [[ -f "${ROOT}/usr/share/keyrings/yandex.gpg" ]]; then
    mkdir -p "${ROOT}/usr/share/keyrings"
    cp -f "${ROOT}/usr/share/keyrings/yandex.gpg" \
          "${ROOT}/usr/share/keyrings/yandex-browser.gpg"
    for f in "${ROOT}/etc/apt/sources.list" \
             "${ROOT}/etc/apt/sources.list.d"/*.list; do
      [[ -f "$f" ]] || continue
      sed -i 's#keyrings/yandex\.gpg#keyrings/yandex-browser.gpg#' "$f"
    done
    rm -f "${ROOT}/usr/share/keyrings/yandex.gpg"
    echo "  (миграция r5: ключ репозитория переименован в yandex-browser.gpg)"
  else
    for f in "${ROOT}/etc/apt/sources.list" \
             "${ROOT}/etc/apt/sources.list.d"/*.list; do
      [[ -f "$f" ]] || continue
      if grep -q 'keyrings/yandex\.gpg' "$f" 2>/dev/null; then
        sed -i '\#signed-by=/usr/share/keyrings/yandex\.gpg#d' "$f"
        [[ -s "$f" ]] || rm -f "$f"
      fi
    done
    echo "  (сломанная старая строка репозитория без ключа убрана —"
    echo "   ниже настроится заново)"
  fi
fi
if ! command -v "$YB_CMD" >/dev/null 2>&1; then
  # v1.7.1 (инцидент 2026-11-30): Яндекс перенёс ключ репозитория —
  # старые адреса repo.yandex.ru/KEY.gpg и YANDEX-KEY.PUB стали
  # отвечать 404, и под set -e установщик ПАДАЛ прямо здесь, не
  # дойдя до ActivityWatch, служб и настройки. Теперь: (1) ключ качаем
  # по очереди с трёх адресов — действующий официальный первым;
  # (2) неудача скачивания НЕ роняет установку, а переводит браузер
  # в «поставь вручную» — всё остальное ставится как ни в чём не бывало
  YB_KEY=""
  for KEY_URL in \
      https://repo.yandex.ru/yandex-browser/YANDEX-BROWSER-KEY.GPG \
      https://repo.yandex.ru/KEY.gpg \
      https://repo.yandex.ru/YANDEX-KEY.PUB; do
    if dl 30 "$KEY_URL" /tmp/hranitel-yb.asc \
       && [[ -s /tmp/hranitel-yb.asc ]]; then
      YB_KEY="$KEY_URL"; break
    fi
  done
  if [[ -n "$YB_KEY" ]]; then
    # v1.8.0-r5: репозиторий уже настроен ЧУЖОЙ строкой (пакета) — НЕ
    # пишем свою вторую: два файла на один репозиторий не нужны, а при
    # разных ключах они вообще ломают apt. Наша строка пишется только
    # если репозитория нет вовсе.
    if grep -rsq 'repo\.yandex\.ru/yandex-browser' \
         "${ROOT}/etc/apt/sources.list" \
         "${ROOT}/etc/apt/sources.list.d" 2>/dev/null; then
      echo "  (репозиторий Яндекса уже настроен — вторую строку не пишу)"
      rm -f /tmp/hranitel-yb.asc
    else
      mkdir -p "${ROOT}/usr/share/keyrings" \
               "${ROOT}/etc/apt/sources.list.d"
      # ключ приходит ASCII-armored; деарморим при наличии gpg (так
      # поймут и старые apt), иначе кладём как есть — apt ≥ 2.4
      # (Ubuntu 22.04+/Mint 21+) читает armored-ключи напрямую.
      # v1.8.0-r5: имя ключа — yandex-browser.gpg, как у пакета.
      if ! gpg --dearmor -o "${ROOT}/usr/share/keyrings/yandex-browser.gpg" \
               < /tmp/hranitel-yb.asc 2>/dev/null; then
        cp /tmp/hranitel-yb.asc \
           "${ROOT}/usr/share/keyrings/yandex-browser.gpg"
      fi
      rm -f /tmp/hranitel-yb.asc "${ROOT}/usr/share/keyrings/yandex.gpg"
      echo "deb [signed-by=/usr/share/keyrings/yandex-browser.gpg] https://repo.yandex.ru/yandex-browser/deb stable main" \
        > "${ROOT}/etc/apt/sources.list.d/yandex-browser.list"
    fi
    apt-get update -qq 2>/dev/null || true
    # v1.8.0-r4: при неудаче — хвост вывода apt в сообщение (и в лог)
    if ! YB_OUT="$(apt-get install -y -qq "$YB_PKG" 2>&1)"; then
      echo "  НЕ УДАЛОСЬ поставить Яндекс Браузер для организаций из репозитория."
      [[ -n "$YB_OUT" ]] && printf '%s\n' "$YB_OUT" | tail -8 | sed 's/^/    /'
    else
      echo "  Яндекс Браузер для организаций установлен"
    fi
  else
    echo "  Ключ репозитория Яндекса недоступен (404 или нет сети) —"
    echo "  браузер пропущен; поставить можно позже вручную."
  fi
fi
if ! command -v "$YB_CMD" >/dev/null 2>&1; then
  echo "  Поставь его вручную: https://browser.yandex.ru — и повтори установку"
  echo "  (или продолжай: hranitel init потом всё равно понадобится)."
  YB_STATUS="НЕТ — поставь вручную с browser.yandex.ru"
else
  YB_CORP_OK=1
  # пакет ставит команду yandex-browser-corporate; остальной код
  # (Web UI, fix-browser, doctor) зовёт yandex-browser — даём симлинк
  # на обёртку пакета (она сама находит бинарник по своему пути)
  if [[ -x "${ROOT}/opt/yandex/browser/yandex-browser" ]]; then
    mkdir -p "${ROOT}/usr/local/bin"
    ln -sf "${ROOT}/opt/yandex/browser/yandex-browser" \
      "${ROOT}/usr/local/bin/yandex-browser" 2>/dev/null || true
  fi
  # v1.8.0-r7 (инцидент «Failed to get the path for 1001»): браузер
  # падает по FATAL ДО окна, если не может СОЗДАТЬ ~/.config/<браузер>
  # — а ~/.config ученика на чистой системе создали МЫ от root (шаг
  # пользовательских служб), и он остался ПРИНАДЛЕЖАЩИМ root. Чиним
  # владение и ДОКАЗЫВАЕМ записью от имени ученика
  # (1001 = chrome::DIR_USER_DATA).
  YB_ENV_OK=1
  if [[ -n "$TARGET_USER" && $EUID -eq 0 ]]; then
    mkdir -p "$TARGET_HOME/.config" "$TARGET_HOME/.cache"
    chown -R "$TARGET_USER:$TARGET_USER" "$TARGET_HOME/.config" \
      2>/dev/null || true
    chown "$TARGET_USER:$TARGET_USER" "$TARGET_HOME/.cache" \
      2>/dev/null || true
    if [[ -z "$ROOT" ]] && ! runuser -u "$TARGET_USER" -- \
         env HOME="$TARGET_HOME" \
         sh -c 'd="$HOME/.config"; touch "$d/.hranitel-probe" 2>/dev/null && rm -f "$d/.hranitel-probe"'; then
      YB_ENV_OK=0
      echo "  ПРЕДУПРЕЖДЕНИЕ: ученик не может писать в ~/.config —"
      echo "    проверь руками: ls -ld $TARGET_HOME/.config"
      echo "    (владелец должен быть $TARGET_USER; починка без"
      echo "     переустановки: sudo /opt/hranitel/bin/fix-browser)"
    else
      [[ -z "$ROOT" ]] && echo "  окружение браузера ОК: ~/.config принадлежит ученику"
    fi
  fi
  # v1.14.2: маркер первого запуска. Пока приветствие (first-run) не
  # завершено, браузер НЕ запускает установку расширения политикой
  # (проверено: с --no-first-run или с файлом «First Run» расширение
  # ставится сразу). Файл «First Run» в профиле говорит Chromium, что
  # первый запуск уже был — расширение появляется при первом же
  # открытии браузера, без ручного завершения приветствия.
  if [[ -n "$TARGET_USER" ]]; then
    mkdir -p "$TARGET_HOME/.config/yandex-browser"
    touch "$TARGET_HOME/.config/yandex-browser/First Run"
    chown "$TARGET_USER:$TARGET_USER" \
      "$TARGET_HOME/.config/yandex-browser" \
      "$TARGET_HOME/.config/yandex-browser/First Run" 2>/dev/null || true
  fi
  if [[ $YB_ENV_OK -eq 1 ]]; then
    YB_STATUS="OK — corporate-браузер установлен"
  else
    YB_STATUS="OK — corporate-браузер установлен; ~/.config НЕ прошло проверку (см. выше)"
  fi
  if [[ $IS_WSL -eq 1 ]]; then
    echo "  (WSL: окна браузера открываются на рабочий стол Windows через WSLg)"
  fi
  # v1.8.2 (жалоба №2): локаль ru_RU.UTF-8 — РОБАСТНО. Прошлая попытка
  # (r8: locale-gen ru_RU.UTF-8 с аргументом + update-locale без
  # проверки) на Debian 13 сгенерировала НЕЧГО: locale-gen там читает
  # ТОЛЬКО /etc/locale.gen, аргумент игнорирует; update-locale честно
  # прописал LANG=ru_RU.UTF-8 в /etc/default/locale — и каждый bash
  # стал ругаться «setlocale: cannot change locale» на каждый чих.
  # Теперь: строка в /etc/locale.gen → plain locale-gen → ПРОВЕРКА
  # locale -a → только после успеха update-locale; и САМОЛЕЧЕНИЕ
  # отравленных машин ( LANG указывает на несуществующую локаль →
  # откат на C.UTF-8, предупреждения исчезают).
  if [[ -z "$ROOT" ]]; then
    LOCALE_OK=0
    if command -v locale >/dev/null 2>&1 \
       && locale -a 2>/dev/null | grep -qi '^ru_RU\.utf-?8$|^ru_RU\.utf8$'; then
      LOCALE_OK=1
    fi
    if [[ $LOCALE_OK -eq 0 ]] && command -v locale-gen >/dev/null 2>&1; then
      grep -q '^ru_RU\.UTF-8 UTF-8' /etc/locale.gen 2>/dev/null || \
        echo 'ru_RU.UTF-8 UTF-8' >> /etc/locale.gen
      locale-gen >/dev/null 2>&1 || true
      locale -a 2>/dev/null | grep -qi '^ru_RU\.utf-?8$|^ru_RU\.utf8$' \
        && LOCALE_OK=1
    fi
    if [[ $LOCALE_OK -eq 1 ]]; then
      update-locale LANG=ru_RU.UTF-8 >/dev/null 2>&1 || true
      echo "  локаль ru_RU.UTF-8 сгенерирована (язык браузера — русский)"
    else
      echo "  локаль ru_RU.UTF-8 НЕ получилась — LANG не трогаю (браузеру хватит --lang=ru)"
    fi
    # самолечение: /etc/default/locale ссылается на несуществующую
    # локаль (наследие старых установок) — bash спамит setlocale
    if [[ -f /etc/default/locale ]]; then
      BAD_LANG="$(sed -n 's/^LANG=//p' /etc/default/locale | tail -1 | tr -d '"')"
      if [[ -n "$BAD_LANG" && "$BAD_LANG" != "C.UTF-8" ]] \
         && ! locale -a 2>/dev/null | grep -qi "^${BAD_LANG//./\\.}$"; then
        update-locale LANG=C.UTF-8 >/dev/null 2>&1 || \
          echo 'LANG=C.UTF-8' > /etc/default/locale
        echo "  ПОЧИНЕНО: LANG указывал на несуществующую локаль «$BAD_LANG» —"
        echo "  предупреждения setlocale в терминале больше не появятся"
      fi
    fi
  fi
fi

# ---------- 4. ActivityWatch ----------------------------------------------
echo "— ActivityWatch (локальный учёт окон и сайтов)..."
if [[ ! -d "${ROOT}/opt/activitywatch" ]]; then
  # v1.8.0-ревью: на странице релиза есть ДВА zip — основной
  # activitywatch-v<версия>-linux-x86_64.zip (с aw-qt) и
  # activitywatch-tauri-v<версия>-linux-x86_64.zip (без aw-qt).
  # Старый grep по «linux-x86_64...zip» мог выбрать tauri-архив, и
  # установка молча заканчивалась «нет исполняемого aw-qt».
  # Берём тег через redirect /releases/latest (не через API — он
  # часто упирается в rate limit) и собираем имя основного актива.
  # v1.8.0-r3: redirect-трюк — только curl; на wget-машине сразу API.
  AW_TAG=""
  if command -v curl >/dev/null 2>&1; then
    AW_TAG="$(curl -fsIL --max-time 30 -o /dev/null -w '%{url_effective}' \
      https://github.com/ActivityWatch/activitywatch/releases/latest \
      2>/dev/null | sed -n 's#.*/tag/\(v[0-9][^/]*\).*#\1#p' | head -1)"
  fi
  AW_URL=""
  if [[ -n "$AW_TAG" ]]; then
    AW_URL="https://github.com/ActivityWatch/activitywatch/releases/download/${AW_TAG}/activitywatch-${AW_TAG}-linux-x86_64.zip"
  else
    AW_URL=$(fetch 30 https://api.github.com/repos/ActivityWatch/activitywatch/releases/latest \
      | grep -oE 'https://[^"]*activitywatch-v[0-9][^"]*linux-x86_64\.zip' \
      | head -1 || true)
  fi
  if [[ -n "$AW_URL" ]]; then
    dl 300 "$AW_URL" /tmp/aw.zip
    rm -rf /tmp/aw-unpack
    unzip -q /tmp/aw.zip -d /tmp/aw-unpack
    # v1.7.0 (ревью 3, п.17): пустой find давал dirname "" = "." и
    # mv УДАЛЯЛ ТЕКУЩИЙ КАТАЛОГ — теперь находка проверяется до mv
    AW_BIN="$(find /tmp/aw-unpack -name aw-qt | head -1 || true)"
    if [[ -n "$AW_BIN" && -x "$AW_BIN" ]]; then
      mkdir -p "${ROOT}/opt"
      mv "$(dirname "$AW_BIN")" "${ROOT}/opt/activitywatch"
      echo "  ActivityWatch установлен в /opt/activitywatch"
      AW_STATUS="OK — /opt/activitywatch (aw-qt есть)"
    else
      echo "  В архиве ActivityWatch нет исполняемого aw-qt — не установлено."
      echo "  Архив: $AW_URL"
      echo "  Верхний уровень:"
      find /tmp/aw-unpack -maxdepth 2 -mindepth 1 -printf '    %P\n' \
        2>/dev/null | head -20
      echo "  Скачай вручную с activitywatch.net и распакуй в /opt/activitywatch"
      AW_STATUS="ПАД — в архиве нет aw-qt (адрес выше; поставь вручную)"
    fi
    rm -rf /tmp/aw.zip /tmp/aw-unpack
  else
    echo "  Не удалось скачать ActivityWatch (GitHub недоступен?)."
    echo "  Скачай вручную с activitywatch.net и распакуй в /opt/activitywatch"
    AW_STATUS="ПАД — не скачался (GitHub недоступен; поставь вручную)"
  fi
else
  echo "  уже стоит"
  AW_STATUS="OK — уже стоял, не трогаю"
fi

# ---------- 5. Код Хранителя -----------------------------------------------
echo "— Код системы в /opt/hranitel..."
mkdir -p "${ROOT}/opt/hranitel"
# чистое обновление (повторная установка не должна вкладывать каталоги)
rm -rf "${ROOT}/opt/hranitel/core" "${ROOT}/opt/hranitel/bin" \
       "${ROOT}/opt/hranitel/extension" "${ROOT}/opt/hranitel/docs" \
       "${ROOT}/opt/hranitel/tests" "${ROOT}/opt/hranitel/config" \
       "${ROOT}/opt/hranitel/ui" "${ROOT}/opt/hranitel/sounds" \
       "${ROOT}/opt/hranitel/stands"
cp -r "$SRC_DIR/core" "$SRC_DIR/bin" "$SRC_DIR/extension" "${ROOT}/opt/hranitel/"
[[ -d "$SRC_DIR/docs" ]] && cp -r "$SRC_DIR/docs" "${ROOT}/opt/hranitel/"
[[ -d "$SRC_DIR/tests" ]] && cp -r "$SRC_DIR/tests" "${ROOT}/opt/hranitel/"
# v1.14.4: тестовые стенды (боевой код, эмулируемые данные) — в /opt
[[ -d "$SRC_DIR/stands" ]] && cp -r "$SRC_DIR/stands" "${ROOT}/opt/hranitel/"
# v1.8.0-ревью: каталог config с ключами API больше НЕ копируется в
# /opt (там он был world-readable 755). Конфиг живёт только в
# /etc/hranitel/hranitel.conf (root:hranitel 640).
[[ -d "$SRC_DIR/ui" ]] && cp -r "$SRC_DIR/ui" "${ROOT}/opt/hranitel/"
# v1.9.0 (Часть 5): звуковые сигналы — играются демоном Пульса (paplay)
[[ -d "$SRC_DIR/sounds" ]] && cp -r "$SRC_DIR/sounds" "${ROOT}/opt/hranitel/"
chmod +x "${ROOT}/opt/hranitel/bin/pulse" "${ROOT}/opt/hranitel/bin/hranitel"
# v1.8.0-r7: скорая починка браузера (инцидент «path 1001»)
[[ -f "${ROOT}/opt/hranitel/bin/fix-browser" ]] && \
  chmod +x "${ROOT}/opt/hranitel/bin/fix-browser"
# симлинки в PATH: команды pulse и hranitel доступны везде
mkdir -p "${ROOT}/usr/local/bin"
ln -sf /opt/hranitel/bin/pulse "${ROOT}/usr/local/bin/pulse"
ln -sf /opt/hranitel/bin/hranitel "${ROOT}/usr/local/bin/hranitel"

# v1.8.2 (жалоба №1/№7): расширение БЕЗ режима разработчика. Chromium-
# браузеры не включают распакованные расширения без него, а флаг
# --load-extension удалён в Chrome 137. Корпоративный путь: CRX3
# (свой ключ из сборки, стабильный ID) + локальный манифест обновлений
# + политика ExtensionInstallForcelist Яндекс Браузера — расширение
# ставится молча, ученик не может его выключить. Ключ: берём
# существующий /opt/hranitel/crx3.pem (ID не меняется между
# переустановками), иначе — из сборки.
CRX_STATUS=""
# v1.14.2: политика имеет смысл ТОЛЬКО на corporate-браузере. Обычный
# yandex-browser-stable игнорирует принудительную установку, но само
# наличие ID в ExtensionInstallForcelist блокирует ручную загрузку
# расширения («blocked by the administrator»). Старую политику снимаем
# всегда, свежую запишем только при успешной сборке CRX и corporate.
rm -f "${ROOT}/etc/opt/yandex/browser/policies/managed/hranitel.json" \
  2>/dev/null || true
if command -v python3 >/dev/null 2>&1 \
   && [[ -f "${ROOT}/opt/hranitel/core/mkcrx.py" ]] \
   && { [[ -f "${ROOT}/opt/hranitel/crx3.pem" ]] || [[ -f "$SRC_DIR/crx3.pem" ]]; }; then
  if [[ ! -f "${ROOT}/opt/hranitel/crx3.pem" ]]; then
    cp "$SRC_DIR/crx3.pem" "${ROOT}/opt/hranitel/crx3.pem"
  fi
  chmod 600 "${ROOT}/opt/hranitel/crx3.pem" 2>/dev/null || true
  mkdir -p "${ROOT}/opt/hranitel/crx"
  # сборка CRX3 ядром mkcrx.py: подпись ключом crx3.pem, на выходе
  # .crx + манифест обновлений updates.xml (URL — наш UI-сервер :8788)
  CRX_OUT="$(python3 "${ROOT}/opt/hranitel/core/mkcrx.py" \
    "${ROOT}/opt/hranitel/extension" \
    "${ROOT}/opt/hranitel/crx3.pem" \
    "${ROOT}/opt/hranitel/crx/hranitel.crx" \
    "${ROOT}/opt/hranitel/crx/updates.xml" \
    "http://127.0.0.1:8788/crx/hranitel.crx" 2>&1)" || CRX_OUT="ОШИБКА: $CRX_OUT"
  # стабильный ID печатает сам mkcrx — он пойдёт в политику браузера
  EXT_ID="$(sed -n 's/^ID расширения: //p' <<<"$CRX_OUT" | head -1)"
  if [[ -n "$EXT_ID" && -f "${ROOT}/opt/hranitel/crx/hranitel.crx" \
        && -f "${ROOT}/opt/hranitel/crx/updates.xml" ]]; then
    if [[ "$YB_CORP_OK" -eq 1 ]]; then
      # Ровно ОДНА валидная запись: ID;URL манифеста обновлений.
      # Прежние «ID:URL» (Chromium не понимает «:») и «ID;/путь.crx»
      # (локальный путь браузер не брал) убраны: они не помогали
      # установке и могли ломать разбор политики.
      mkdir -p "${ROOT}/etc/opt/yandex/browser/policies/managed"
      cat > "${ROOT}/etc/opt/yandex/browser/policies/managed/hranitel.json" <<POL
{
  "ExtensionInstallForcelist": [
    "${EXT_ID};http://127.0.0.1:8788/crx/updates.xml"
  ]
}
POL
      chmod 644 "${ROOT}/etc/opt/yandex/browser/policies/managed/hranitel.json" \
        2>/dev/null || true
      echo "  расширение упаковано в CRX3 (ID: $EXT_ID)"
      echo "  политика corporate-браузера: принудительная установка без режима разработчика"
      CRX_STATUS="OK — CRX3 + политика corporate (ID $EXT_ID)"
    else
      echo "  ПРЕДУПРЕЖДЕНИЕ: CRX собран, но corporate-браузер не установлен —"
      echo "  политика не пишется (иначе ручная загрузка была бы заблокирована)."
      echo "  Расширение ставится вручную (режим разработчика, §4.1)."
      CRX_STATUS="CRX собран, но нет corporate-браузера — ручная установка"
    fi
  else
    echo "  ПРЕДУПРЕЖДЕНИЕ: CRX не собран ($CRX_OUT)"
    echo "  расширение ставится вручную (режим разработчика, §4.1)"
    CRX_STATUS="не собран — ручная установка (режим разработчика)"
  fi
else
  CRX_STATUS="нет python3/ключа — ручная установка (режим разработчика)"
fi

# v1.8.2 (жалоба №6): docs обязаны быть на месте — Web UI показывает
# ИНСТРУКЦИЮ из /opt/hranitel/docs. Итоговая строка «код Хранителя»
# больше не врёт «OK» на пустом месте (инцидент 2026-12-02: кнопка
# «Инструкция» падала с ENOENT, а лог установки говорил «ОК»).
if [[ -f "${ROOT}/opt/hranitel/docs/ИНСТРУКЦИЯ.md" \
      && -f "${ROOT}/opt/hranitel/docs/ОТЧЁТ_ТЕСТОВ.md" ]]; then
  DOCS_STATUS="OK"
else
  DOCS_STATUS="ПАД — docs/ не скопировался (проверь каталог сборки!)"
  echo "  ОШИБКА: docs/ИНСТРУКЦИЯ.md не найден в /opt/hranitel/docs."
  echo "  В каталоге запуска ($SRC_DIR) нет docs/? Распакуй сборку ЦЕЛИКОМ"
  echo "  и запусти install.sh снова — иначе кнопка «Инструкция» не работает."
fi

# v1.9.0 (Часть 5): звуковые сигналы — без них демон Пульса молча
# пропускает звуки (итоги смены/апелляций, лупы). Итог не врёт «OK».
SOUNDS_NEED="smena_pass smena_fail appeal_ok appeal_reject captcha_loop site_loop"
SOUNDS_MISS=""
for _s in $SOUNDS_NEED; do
  [[ -f "${ROOT}/opt/hranitel/sounds/${_s}.wav" ]] \
    || SOUNDS_MISS="$SOUNDS_MISS $_s"
done
if [[ -z "$SOUNDS_MISS" ]]; then
  SOUNDS_STATUS="OK"
else
  SOUNDS_STATUS="ПАД — нет:${SOUNDS_MISS}"
  echo "  ОШИБКА: звуковые сигналы не скопировались (${SOUNDS_MISS})."
  echo "  В каталоге запуска ($SRC_DIR) нет sounds/? Распакуй сборку ЦЕЛИКОМ"
  echo "  и запусти install.sh снова — иначе сигналы будут молчать."
fi

# ---------- 6. Группа и каталоги -------------------------------------------
echo "— Каталоги состояния и журналов..."
# группа hranitel: через неё ученик читает конфиг (640) и говорит
# с демоном по сокету (660); -f — «уже существует» не ошибка
groupadd -f hranitel
usermod -aG hranitel "$TARGET_USER"
mkdir -p "${ROOT}/var/lib/hranitel" "${ROOT}/var/log/hranitel" \
         "${ROOT}/run/hranitel" "${ROOT}/etc/hranitel"
# v1.8.0: общий каталог shared — его читают и пишут root-сервер UI
# и агент ученика (настройки вида ui_prefs.json, журнал уведомлений
# notifications.jsonl). Дефект сборки rc: они лежали в root:root 750
# и агент молча не мог их трогать.
mkdir -p "${ROOT}/var/lib/hranitel/shared"
chown root:hranitel "${ROOT}/var/lib/hranitel/shared" 2>/dev/null || true
# 2775 = rwxrwsr-x: бит setgid — новые файлы наследуют группу hranitel
chmod 2775 "${ROOT}/var/lib/hranitel/shared"
# обновление поверх старой установки: переезжаем в shared
for f in ui_prefs.json notifications.jsonl; do
  if [[ -f "${ROOT}/var/lib/hranitel/$f" \
        && ! -f "${ROOT}/var/lib/hranitel/shared/$f" ]]; then
    mv "${ROOT}/var/lib/hranitel/$f" \
       "${ROOT}/var/lib/hranitel/shared/$f"
  fi
done
for f in ui_prefs.json notifications.jsonl; do
  touch "${ROOT}/var/lib/hranitel/shared/$f"
  chown root:hranitel "${ROOT}/var/lib/hranitel/shared/$f" 2>/dev/null || true
  chmod 664 "${ROOT}/var/lib/hranitel/shared/$f"
done
# v1.8.0-r6: телеметрия боевой работы — локальный журнал событий
# (вердикты, каскад API, заметные события дня, doctor). Пишут root-
# компоненты; ученик может читать (0755). Никуда не отправляется.
mkdir -p "${ROOT}/var/lib/hranitel/telemetry"
chown root:root "${ROOT}/var/lib/hranitel/telemetry" 2>/dev/null || true
chmod 755 "${ROOT}/var/lib/hranitel/telemetry"

echo "— Телеметрия боевой работы..."
echo "  журнал: ${ROOT}/var/lib/hranitel/telemetry/events.jsonl (локально,"
echo "  ничего не отправляется; сводка — hranitel telemetry status,"
echo "  выгрузка для баг-репорта — hranitel telemetry export)"

# v1.7.0 (ревью 3, п.2): состояние и журналы — ТОЛЬКО root: раньше
# root:hranitel 775 позволяло ученику (он в группе) править state.json
# (xp_norm, punish_applied) и вырезать строки pulse.jsonl — обход
# всей системы наказаний. Ученику доступен только сокет Пульса
# (/run/hranitel/pulse.sock, 660 root:hranitel) — команды через него —
# и общий каталог shared.
chown root:root "${ROOT}/var/lib/hranitel" "${ROOT}/var/log/hranitel" \
  "${ROOT}/var/lib/hranitel/telemetry" 2>/dev/null || true
# v1.8.0-ревью: parent root:root 750 не пускал группу hranitel в
# подкаталог shared (нужен бит x для прохода). 711 даёт только traverse
# (без листинга и чтения state.json); сам shared — 2775 root:hranitel.
chmod 711 "${ROOT}/var/lib/hranitel"
chmod 750 "${ROOT}/var/log/hranitel"
# конфиг создаём ТОЛЬКО если его нет: повторная установка не должна
# затирать живой конфиг (там ключи API и правила года)
if [[ ! -f "${ROOT}/etc/hranitel/hranitel.conf" ]]; then
  sed "s/^user *=.*/user = $TARGET_USER/" \
    "$SRC_DIR/config/hranitel.conf.example" > "${ROOT}/etc/hranitel/hranitel.conf"
fi
chown root:hranitel "${ROOT}/etc/hranitel/hranitel.conf" 2>/dev/null || true
chmod 640 "${ROOT}/etc/hranitel/hranitel.conf"

# ---------- 6b. Автомонтирование NTFS (только железо, ТЗ п.1) -------------
if [[ $IS_WSL -eq 0 ]]; then
  echo "— Автомонтирование разделов Windows (NTFS)..."
  # Все NTFS, КРОМЕ служебных: EFI и среду восстановления скипаем
  # (они маленькие и не для архива). Точки: /mnt/windows/<метка>.
  # fstab: nofail (грузимся и без диска), владелец — ученик,
  # umask 022, windows_names. Драйвер: ntfs3 (ядро ≥ 5.15,
  # Ubuntu 22.04+/Mint 21+); на старом ядре — запасной ntfs-3g
  # (решение владельца, вопрос 6, вариант А).
  NTFS_DRIVER="ntfs3"
  # пробуем загрузить модуль: поддержка видна по /proc/filesystems
  modprobe ntfs3 2>/dev/null || true
  if ! grep -qw ntfs3 /proc/filesystems 2>/dev/null \
     && command -v ntfs-3g >/dev/null 2>&1; then
    NTFS_DRIVER="ntfs-3g"
    echo "  ядро без ntfs3 — используется запасной ntfs-3g"
  fi
  # lsblk: только РАЗДЕЛЫ (TYPE=part) с ntfs — целые диски не берём
  NTFS_LIST="$(lsblk -rno NAME,FSTYPE,SIZE,TYPE,MOUNTPOINTS \
    | awk '$2=="ntfs" && $4=="part" {print $1, $3}' || true)"
  echo "$NTFS_LIST" | while read -r DEV SIZE _rest; do
    [[ -z "${DEV:-}" ]] && continue
    # служебные разделы: EFI (c12a...), Windows recovery (de94...)
    PT="$(lsblk -rno PARTTYPE "/dev/$DEV" 2>/dev/null | head -1 || true)"
    if [[ "$PT" == "c12a7328-f81f-11d2-ba4b-00a0c93ec93b" \
       || "$PT" == "de94bba4-06d1-4d40-a16a-bfd50179d6ac" ]]; then
      echo "  /dev/$DEV — служебный (EFI/восстановление), пропущен"
      continue
    fi
    # уже смонтирован: не монтируем повторно, но строку fstab всё равно
    # обновляем — после перезагрузки раздел обязан вернуться в ту же точку
    # (v1.8.0-ревью: раньше он выпадал из fstab и «исчезал» после ребута).
    # метка тома → имя точки монтирования (без пробелов)
    LABEL="$(lsblk -rno LABEL "/dev/$DEV" 2>/dev/null | head -1 || true)"
    [[ -z "$LABEL" ]] && LABEL="disk-${DEV}"
    MNT_NAME="$(echo "$LABEL" | tr '/ ' '__' | sed 's/\(^_*\|_*\)$//')"
    [[ -z "$MNT_NAME" ]] && MNT_NAME="disk-${DEV}"
    MOUNTPT="${ROOT}/mnt/windows/$MNT_NAME"
    mkdir -p "$MOUNTPT"
    # uid/gid ученика: NTFS не хранит unix-владельцев — их задаёт
    # монтирование; umask=022 — остальные только читают
    TUID="$(id -u "$TARGET_USER")"; TGID="$(id -g "$TARGET_USER")"
    # nofail — грузимся и без диска; windows_names — только имена,
    # валидные в Windows; маркер «# hranitel:v1.8.0» ищет uninstall.sh
    FSTAB_LINE="/dev/$DEV $MOUNTPT $NTFS_DRIVER nofail,uid=$TUID,gid=$TGID,umask=022,windows_names 0 0 # hranitel:v1.8.0"
    # idempotentность: строку с этим устройством обновляем, не дублируем
    if [[ -z "$ROOT" ]] && grep -qs "^/dev/$DEV " /etc/fstab; then
      # v1.8.0-ревью: & в метке тома раскрывался в sed в всю совпавшую
      # строку и портил fstab. Экранируем спецсимволы замены.
      FSTAB_ESC="$(printf '%s' "$FSTAB_LINE" | sed -e 's/[&/\]/\\&/g')"
      sed -i "s|^/dev/$DEV .*|$FSTAB_ESC|" /etc/fstab
    elif [[ -z "$ROOT" ]]; then
      echo "$FSTAB_LINE" >> /etc/fstab
    fi
    if [[ -z "$ROOT" ]]; then
      if lsblk -rno MOUNTPOINTS "/dev/$DEV" 2>/dev/null | grep -q /; then
        echo "  /dev/$DEV уже смонтирован — строка fstab обновлена, не трогаю"
      # «грязный» том (быстрый запуск Windows): ntfs3 откажет в записи —
      # монтируем только для чтения и честно сообщаем
      elif ! mount "$MOUNTPT" 2>/dev/null; then
        if mount -o ro "$MOUNTPT" 2>/dev/null; then
          echo "  /dev/$DEV: Windows не завершила работу (быстрый запуск) —"
          echo "    смонтирован ТОЛЬКО ДЛЯ ЧТЕНИЯ. Перезагрузись в Windows"
          echo "    и выключи её полностью — запись появится."
          # v1.8.0-ревью: строка fstab осталась rw — после перезагрузки
          # том не смонтировался бы вообще. Фиксируем ro до исправления.
          RO_LINE="$(printf '%s' "$FSTAB_LINE" | sed 's/ nofail,/ ro,nofail,/')"
          RO_ESC="$(printf '%s' "$RO_LINE" | sed -e 's/[&/\]/\\&/g')"
          sed -i "s|^/dev/$DEV .*|$RO_ESC|" /etc/fstab
        else
          echo "  /dev/$DEV: смонтировать не удалось (строка в fstab осталась,"
          echo "    диск можно подключить позже; загрузке это не мешает: nofail)"
        fi
      else
        echo "  /dev/$DEV → $MOUNTPT (чтение и запись)"
      fi
    else
      echo "  (эмуляция) /dev/$DEV → $MOUNTPT: $FSTAB_LINE"
    fi
  done
  [[ -z "$NTFS_LIST" ]] && echo "  NTFS-разделы не найдены (подключи диск Windows и повтори установку)"
else
  echo "— WSL: диски Windows уже смонтированы (/mnt/c, /mnt/d) — пропускаю"
fi

# ---------- 6b. Pocket TTS (озвучка нотаций) -------------------------------
echo "— Pocket TTS: окружение озвучки..."
TTS_VENV="${ROOT}/opt/hranitel/tts-venv"
if [[ ! -x "$TTS_VENV/bin/python" ]]; then
  if python3 -m venv "$TTS_VENV"; then
    "$TTS_VENV/bin/pip" install --upgrade pip >/dev/null 2>&1 || true
    echo "  ставлю CPU-PyTorch и xVibePocketTTS (~700 МБ, несколько минут)..."
    if "$TTS_VENV/bin/pip" install --no-cache-dir torch --index-url https://download.pytorch.org/whl/cpu \
       && "$TTS_VENV/bin/pip" install --no-cache-dir "xvibe-pocket-tts @ git+https://github.com/GenVoice/xVibePocketTTS.git"; then
      echo "  Pocket TTS готов: $TTS_VENV"
    else
      echo "  ОШИБКА: не удалось поставить Pocket TTS."
      echo "  Нотации будут срываться с reason=tts. Повтори вручную:"
      echo "    sudo python3 -m venv /opt/hranitel/tts-venv"
      echo "    sudo /opt/hranitel/tts-venv/bin/pip install torch --index-url https://download.pytorch.org/whl/cpu"
      echo "    sudo /opt/hranitel/tts-venv/bin/pip install 'xvibe-pocket-tts @ git+https://github.com/GenVoice/xVibePocketTTS.git'"
    fi
  else
    echo "  ПРЕДУПРЕЖДЕНИЕ: python3-venv не работает — Pocket TTS не установлен."
  fi
else
  echo "  Pocket TTS уже установлен: $TTS_VENV"
fi

# ---------- 7. systemd службы ----------------------------------------------
echo "— Системные службы..."
for u in hranitel-pulse.service hranitel-evening.service hranitel-evening.timer \
         hranitel-year.service hranitel-year.timer hranitel-tts.service; do
  cp "$SRC_DIR/systemd/$u" "${ROOT}/etc/systemd/system/"
done
if [[ -f "$SRC_DIR/systemd/hranitel-ui.service" ]]; then
  cp "$SRC_DIR/systemd/hranitel-ui.service" "${ROOT}/etc/systemd/system/"
fi
systemctl daemon-reload
systemctl enable --now hranitel-pulse.service
systemctl enable --now hranitel-evening.timer
systemctl enable --now hranitel-year.timer
systemctl enable --now hranitel-tts.service 2>/dev/null || \
  echo "  ПРЕДУПРЕЖДЕНИЕ: hranitel-tts не запущена (нотации без голоса)"
# v1.8.0: служба Web UI — работает сразу (мастер инициализации
# открывают из браузера; без года сервер честно скажет «не начат»)
if [[ -f "${ROOT}/etc/systemd/system/hranitel-ui.service" ]]; then
  if [[ -z "$ROOT" ]]; then
    systemctl enable --now hranitel-ui.service 2>/dev/null || \
      { echo "  ПРЕДУЖДЕНИЕ: hranitel-ui не запущена (systemctl status hranitel-ui)"; UI_WARN=1; }
    # v1.8.0-ревью: повторная установка не перезапускала уже работающие
    # службы — демоны продолжали крутить старый код до перезагрузки.
    systemctl restart hranitel-pulse.service hranitel-ui.service hranitel-tts.service \
      2>/dev/null || true
  else
    systemctl enable hranitel-ui.service 2>/dev/null || true
  fi
fi
if [[ -f "${ROOT}/etc/systemd/system/hranitel-ui.service" ]]; then
  if [[ "${UI_WARN:-0}" -eq 1 ]]; then
    SVC_STATUS="частично — hranitel-ui НЕ поднялась (предупреждение выше)"
  else
    SVC_STATUS="OK — pulse, evening, year, ui (Web UI :8788)"
  fi
else
  SVC_STATUS="OK — pulse, evening, year"
fi

echo "— Пользовательские службы (агент сеанса, приёмник страниц)..."
mkdir -p "$TARGET_HOME/.config/systemd/user"
cp "$SRC_DIR/systemd/hranitel-agent.service" \
   "$SRC_DIR/systemd/hranitel-pages.service" \
   "$TARGET_HOME/.config/systemd/user/"
# v1.3.0 (WSL): агенту и ActivityWatch нужен DISPLAY WSLg (XWayland :0)
# — пользовательские службы его не наследуют из логина
if [[ $IS_WSL -eq 1 ]]; then
  sed -i '/^\[Service\]/a Environment=DISPLAY=:0' \
    "$TARGET_HOME/.config/systemd/user/hranitel-agent.service"
fi
# v1.3.0 (WSL): ActivityWatch — пользовательской службой (автозапуск
# .desktop рабочего стола в WSLg нет). На железе — как раньше, через
# .config/autostart (ниже).
# v1.8.0-r7: чиним ВСЮ ~/.config (инцидент «path 1001»): раньше chown
# касался только systemd-подкаталога, а сам ~/.config оставался
# root-own — и первый Chromium-браузер падал, не сумев создать профиль
chown -R "$TARGET_USER:$TARGET_USER" "$TARGET_HOME/.config" 2>/dev/null || true
# v1.2.2 (баг №15 ревью): ошибки пользовательских служб больше НЕ
# глушатся молча (|| true). sudo -u … systemctl --user от root часто
# не находит пользовательскую шину D-Bus — и телеметрия молча
# отсутствовала с первого дня. Теперь: включаем linger (пользовательский
# менеджер доступен всегда), запускаем через runuser с XDG_RUNTIME_DIR,
# а при неудаче — ГРОМКОЕ предупреждение и точная инструкция.
if [[ -z "$ROOT" && $EUID -eq 0 ]]; then
  USER_SERVICES_OK=1
  loginctl enable-linger "$TARGET_USER" 2>/dev/null || \
    echo "  ПРЕДУПРЕЖДЕНИЕ: enable-linger не сработал"
  TARGET_UID=$(id -u "$TARGET_USER")
  if ! runuser -u "$TARGET_USER" -- env \
       "XDG_RUNTIME_DIR=/run/user/$TARGET_UID" \
       systemctl --user daemon-reload; then
    USER_SERVICES_OK=0
  fi
  USER_UNITS="hranitel-agent hranitel-pages"
  # WSL + ActivityWatch установлен — служба запускается тоже
  if [[ $IS_WSL -eq 1 && -x /opt/activitywatch/aw-qt ]]; then
    cp "$SRC_DIR/systemd/hranitel-aw.service" \
       "$TARGET_HOME/.config/systemd/user/"
    chown "$TARGET_USER:$TARGET_USER" \
      "$TARGET_HOME/.config/systemd/user/hranitel-aw.service"
    USER_UNITS="$USER_UNITS hranitel-aw"
  fi
  if [[ $USER_SERVICES_OK -eq 1 ]] && \
     ! runuser -u "$TARGET_USER" -- env \
       "XDG_RUNTIME_DIR=/run/user/$TARGET_UID" \
       systemctl --user enable --now $USER_UNITS; then
    USER_SERVICES_OK=0
  fi
  # v1.8.0-ревью: перезапуск, чтобы повторная установка подхватила новый код
  if [[ $USER_SERVICES_OK -eq 1 ]]; then
    runuser -u "$TARGET_USER" -- env \
      "XDG_RUNTIME_DIR=/run/user/$TARGET_UID" \
      systemctl --user restart $USER_UNITS 2>/dev/null || true
  fi
  if [[ $USER_SERVICES_OK -eq 0 ]]; then
    echo "  ОШИБКА: пользовательские службы НЕ запущены."
    echo "  После первого входа ученика в сеанс выполни от его имени:"
    echo "    systemctl --user daemon-reload"
    echo "    systemctl --user enable --now $USER_UNITS"
    echo "  Иначе телеметрия (капчи, страницы) работать не будет."
    echo "  (сообщение НЕ глушится: раньше || true прятал эту проблему)"
    USVC_STATUS="ПАД — НЕ запущены (команды запуска выше)"
  else
    echo "  пользовательские службы запущены и включены ($USER_UNITS)"
    USVC_STATUS="OK — $USER_UNITS"
  fi
else
  # эмуляция (без root): прогоняем ЭКВИВАЛЕНТ настоящего пути через
  # мок-команды — тест установщика продолжает проверять, что
  # пользовательские службы включаются
  echo "  (эмуляция/не-root: пользовательские службы — мок-вызовы)"
  USVC_STATUS="(эмуляция) мок-включение agent/pages"
  systemctl --user daemon-reload 2>/dev/null || true
  systemctl --user enable --now hranitel-agent hranitel-pages 2>/dev/null || true
fi

# ActivityWatch на ЖЕЛЕЗЕ — автозапуском сеанса (как в v1.2.4)
if [[ $IS_WSL -eq 0 ]]; then
  if [[ -d "${ROOT}/opt/activitywatch" && ! -f "$TARGET_HOME/.config/autostart/activitywatch.desktop" ]]; then
    mkdir -p "$TARGET_HOME/.config/autostart"
    cat > "$TARGET_HOME/.config/autostart/activitywatch.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=ActivityWatch
Exec=/opt/activitywatch/aw-qt
X-GNOME-Autostart-enabled=true
EOF
    chown -R "$TARGET_USER:$TARGET_USER" "$TARGET_HOME/.config/autostart" \
      2>/dev/null || true
  fi
fi

# ---------- 7b. WSL: не даём дистрибутиву засыпать (keep-alive) -----------
if [[ $IS_WSL -eq 1 ]]; then
  echo "— WSL: keep-alive (дистрибутив не засыпает без открытых окон)..."
  # v1.8.0-r4: имя дистрибутива уже вычислено в начале скрипта (тем же
  # способом: WSL_DISTRO_NAME → wslpath → hostname) — берём готовое
  # имя дистрибутива пойдёт ВНУТРЬ команды задачи Windows —
  # оставляем только символы, безопасные для её парсера
  DNAME_SAFE="$(printf '%s' "${DNAME:-}" | tr -c 'A-Za-z0-9._-' '\n' | head -1 || true)"
  echo "  дистрибутив: ${DNAME_SAFE:-<имя не определено>}"
  # v1.8.0-ревью: в минимальном PATH user-сессии schtasks.exe может
  # отсутствовать, хотя он есть в /mnt/c/Windows/System32. Ищем и там.
  SCHTASKS="$(command -v schtasks.exe || true)"
  if [[ -z "$SCHTASKS" ]]; then
    for c in /mnt/c/Windows/System32/schtasks.exe \
             /mnt/c/Windows/System32/en-US/schtasks.exe; do
      if [[ -f "$c" ]]; then
        SCHTASKS="$c"
        break
      fi
    done
  fi
  PS_EXE="$(command -v powershell.exe || true)"
  if [[ -z "$PS_EXE" ]]; then
    for c in /mnt/c/Windows/System32/WindowsPowerShell/v1.0/powershell.exe; do
      if [[ -f "$c" ]]; then
        PS_EXE="$c"
        break
      fi
    done
  fi
  KA_CREATED=0
  KA_OUT=""
  # путь 1 (основной, v1.8.0-r3): PowerShell Register-ScheduledTask
  # через -EncodedCommand (base64 UTF-16LE) — никакого парсинга
  # вложенных кавычек в /TR (именно они ломали schtasks /Create).
  # v1.8.0-r6: 1) триггер входа — явно НА ТОГО ЖЕ пользователя
  # Windows (-User …\…): триггер «вход ЛЮБОГО пользователя» без прав
  # администратора не регистрируется — «Отказано в доступе» (реальный
  # кейс боевой установки r5); 2) [Console]::OutputEncoding=UTF8 —
  # ответ и текст ошибки приходят читаемыми, без кракозябр CP866.
  # Заодно честно задаём: без лимита времени выполнения (72-часовой
  # лимит по умолчанию убил бы sleep infinity на третий день),
  # старт на батарее (ноутбук) и при пропущенном триггере.
  if [[ -n "$DNAME_SAFE" && -n "$PS_EXE" ]]; then
    KA_PS_FILE="$(mktemp)"
    cat > "$KA_PS_FILE" <<EOF
\$ErrorActionPreference = 'Stop'
try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch {}
\$a = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument '-WindowStyle Hidden -Command "wsl.exe -d ${DNAME_SAFE} --exec /bin/sleep infinity"'
\$t = New-ScheduledTaskTrigger -AtLogOn -User "\$env:USERDOMAIN\\\$env:USERNAME"
\$s = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable -ExecutionTimeLimit ([TimeSpan]::Zero)
Register-ScheduledTask -TaskName 'HRANITEL KeepAlive' -Action \$a -Trigger \$t -Settings \$s -Force | Out-Null
Write-Output 'HRANITEL_KA_OK'
EOF
    # -EncodedCommand ждёт base64 от UTF-16LE — требование PowerShell
    KA_B64="$(iconv -f UTF-8 -t UTF-16LE < "$KA_PS_FILE" 2>/dev/null \
      | base64 | tr -d '\n' || true)"
    rm -f "$KA_PS_FILE"
    if [[ -n "$KA_B64" ]] \
       && KA_OUT="$("$PS_EXE" -NoProfile -NonInteractive \
                     -EncodedCommand "$KA_B64" 2>&1)" \
       && [[ "$KA_OUT" == *HRANITEL_KA_OK* ]]; then
      KA_CREATED=1
    fi
  fi
  # путь 2 (запасной): schtasks /Create с командой БЕЗ вложенных
  # кавычек — парсер schtasks их не переваривал (минус: у задачи
  # остаётся 72-часовой лимит выполнения — переживаемо для резерва)
  if [[ $KA_CREATED -eq 0 && -n "$DNAME_SAFE" && -n "$SCHTASKS" ]]; then
    if KA_OUT="$("$SCHTASKS" /Create /F /TN "HRANITEL KeepAlive" /SC ONLOGON \
         /TR "powershell.exe -NoProfile -WindowStyle Hidden -Command wsl.exe -d ${DNAME_SAFE} --exec /bin/sleep infinity" 2>&1)"; then
      KA_CREATED=1
    fi
  fi
  # контроль независимым запросом: задача реально видна планировщику
  if [[ $KA_CREATED -eq 1 && -n "$SCHTASKS" ]] \
     && ! "$SCHTASKS" /Query /TN "HRANITEL KeepAlive" >/dev/null 2>&1; then
    KA_CREATED=0
    KA_OUT="заявлено создано, но /Query задачу не видит"
  fi
  if [[ $KA_CREATED -eq 1 ]]; then
    echo "  задача планировщика Windows «HRANITEL KeepAlive» создана"
    echo "  и подтверждена запросом /Query: при входе в Windows"
    echo "  дистрибутив остаётся живым весь день"
    KEEPALIVE_STATUS="OK — задача создана и видна планировщику"
  else
    echo "  НЕ УДАЛОСЬ создать задачу keep-alive. Диагностика:"
    if [[ -n "${KA_OUT:-}" ]]; then
      # v1.8.0-r6: ответ Windows приходит в OEM-кодировке (CP866 на
      # русской локали) — bash показывает его кракозябрами. Если это
      # не валидный UTF-8, перекодируем; не вышло — показываем как есть.
      KA_OUT_DEC="$(printf '%s' "$KA_OUT" | tr -d '\r' \
        | sed '/^$/d' | head -6)"
      if ! printf '%s' "$KA_OUT_DEC" \
           | iconv -f UTF-8 -t UTF-8 >/dev/null 2>&1; then
        KA_OUT_DEC2="$(printf '%s' "$KA_OUT_DEC" \
          | iconv -f CP866 -t UTF-8 2>/dev/null)" || KA_OUT_DEC2=""
        [[ -n "$KA_OUT_DEC2" ]] && KA_OUT_DEC="$KA_OUT_DEC2"
      fi
      printf '%s\n' "$KA_OUT_DEC" | sed 's/^/    ответ: /'
    fi
    echo "    дистрибутив: ${DNAME_SAFE:-?}; schtasks: ${SCHTASKS:-нет}; powershell: ${PS_EXE:-нет}"
    echo "  v1.8.0-r6: задачу можно создать руками без прав администратора —"
    echo "  см. docs/ИНСТРУКЦИЯ.md, раздел «Диагностика» (keep-alive):"
    echo "  триггер указывается на текущего пользователя Windows."
    echo "  (Создай руками — там же готовый блок команд.)"
    KEEPALIVE_STATUS="ПАД — НЕ создана (диагностика выше)"
  fi
fi

# ---------- 7c. WSL: .wslconfig — лимит памяти/своп (баг №1, v1.14.3) ------
# Жалоба 2026-12-04: на 8 ГБ RAM WSL без лимита съедает 50% + своп,
# браузер душит Windows. Установщик пишет .wslconfig в профиль
# Windows СРАЗУ (если файла ещё нет; существующий — НЕ трогаем).
WSLCONF_STATUS="— не WSL, .wslconfig не нужен"
if [[ $IS_WSL -eq 1 ]]; then
  echo "— WSL: .wslconfig (лимит памяти/своп — браузер и WSL не съедают всю RAM)..."
  WIN_USERS_DIR="${HRANITEL_WIN_USERS_DIR:-/mnt/c/Users}"
  WCFG_DIR=""
  if [[ -d "$WIN_USERS_DIR" ]]; then
    # профиль Windows: сначала спрашиваем у Windows, потом скан
    WIN_USER_NAME=""
    PS_EXE2="$(command -v powershell.exe || true)"
    [[ -z "$PS_EXE2" ]] && [[ -f /mnt/c/Windows/System32/WindowsPowerShell/v1.0/powershell.exe ]] \
      && PS_EXE2=/mnt/c/Windows/System32/WindowsPowerShell/v1.0/powershell.exe
    if [[ -n "$PS_EXE2" ]]; then
      WIN_USER_NAME="$("$PS_EXE2" -NoProfile -NonInteractive -Command '[Environment]::UserName' 2>/dev/null | tr -d '\r\n' || true)"
      [[ -n "$WIN_USER_NAME" ]] && [[ -d "$WIN_USERS_DIR/$WIN_USER_NAME/AppData" ]] \
        || WIN_USER_NAME=""
    fi
    if [[ -z "$WIN_USER_NAME" ]]; then
      # скан профилей: настоящий профиль содержит AppData; Public и
      # шаблонные пропускаем; при нескольких — совпадение с $TARGET_USER,
      # иначе единственный; неоднозначно — не пишем, скажем руками
      _CANDS="$(ls -d "$WIN_USERS_DIR"/*/ 2>/dev/null | while read -r _d; do
        _b="$(basename "$_d")"
        [[ -d "$_d/AppData" ]] || continue
        case "$_b" in Public|'All Users'|Default|'Default User'|defaultuser*|Windows) continue;; esac
        printf '%s\n' "$_b"
      done || true)"
      _N="$(printf '%s' "$_CANDS" | grep -c . || true)"
      if [[ "$_N" == "1" ]]; then
        WIN_USER_NAME="$(printf '%s' "$_CANDS" | head -1)"
      else
        _MATCH="$(printf '%s' "$_CANDS" | grep -ix "$TARGET_USER" | head -1 || true)"
        [[ -n "$_MATCH" ]] && WIN_USER_NAME="$_MATCH"
      fi
    fi
    if [[ -n "$WIN_USER_NAME" ]]; then
      WCFG_DIR="$WIN_USERS_DIR/$WIN_USER_NAME"
    fi
  fi
  WCFG_PATH="${WCFG_DIR%/}/.wslconfig"
  if [[ -z "$WCFG_DIR" ]]; then
    echo "  профиль Windows не найден однозначно ($WIN_USERS_DIR) —"
    echo "  .wslconfig не пишу. При желании создай руками:"
    echo "    C:\\Users\\<имя>\\.wslconfig  c [wsl2] memory=4GB swap=4GB"
    echo "  (см. инструкцию §4.6)"
    WSLCONF_STATUS="ПРЕДУПРЕЖДЕНИЕ — профиль Windows не найден, файл руками (§4.6)"
  elif [[ -f "$WCFG_PATH" ]]; then
    echo "  уже есть .wslconfig — НЕ трогаю (твои настройки): $WCFG_PATH"
    WSLCONF_STATUS="OK — существующий файл не тронут ($WCFG_PATH)"
  else
    # память — половина RAM (как дефолт WSL, но явно и видимо),
    # потолок 8 ГБ, пол 2 ГБ: на 8-гигабайтной машине = 4GB
    MEM_KB="$(awk '/^MemTotal:/{print $2}' /proc/meminfo 2>/dev/null || echo 0)"
    MEM_GB=$(( MEM_KB / 1024 / 1024 / 2 ))
    (( MEM_GB < 2 )) && MEM_GB=2
    (( MEM_GB > 8 )) && MEM_GB=8
    cat > "$WCFG_PATH" <<EOF
# Хранитель оболочки — лимиты WSL 2 (создано установщиком, v1.14.3)
# Правь смело; применяется после: PowerShell → wsl --shutdown → открой
# дистрибутив снова. Подробности: docs/ИНСТРУКЦИЯ.md, раздел «Память».
[wsl2]
# потолок RAM для WSL (браузер + службы не должны душить Windows)
memory=${MEM_GB}GB
# дисковый запас — Chromium при нехватке RAM ходит в своп
swap=4GB
# сеть как в Windows (нужно Windows 11 22H2+; на Windows 10 строка
# просто игнорируется; если сеть в WSL сломается — закомментируй)
networkingMode=mirrored
virtio=true
virtiofs=true
hostFileSystemAccess=true

[experimental]
# возвращать освобождённую память WSL обратно Windows (медленно и бережно)
autoMemoryReclaim=gradual
EOF
    echo "  создан $WCFG_PATH"
    echo "  (memory=${MEM_GB}GB, swap=4GB, autoMemoryReclaim=gradual)"
    echo "  вступит в силу после wsl --shutdown (см. шаг 1 ниже)"
    WSLCONF_STATUS="OK — создан: memory=${MEM_GB}GB swap=4GB + возврат памяти"
  fi
fi

# ---------- 8. auditd: ловим перевод часов ---------------------------------
echo "— auditd: правила детекции перевода часов..."
# все пути перевода часов: adjtimex/settimeofday/clock_settime
# (b32+b64) и запись в /etc/localtime; ключ time-change читает судья
cat > "${ROOT}/etc/audit/rules.d/hranitel-time.rules" <<'EOF'
-a always,exit -F arch=b64 -S adjtimex -S settimeofday -k time-change
-a always,exit -F arch=b32 -S adjtimex -S settimeofday -S stime -k time-change
-a always,exit -F arch=b64 -S clock_settime -k time-change
-a always,exit -F arch=b32 -S clock_settime -k time-change
-w /etc/localtime -p wa -k time-change
EOF
# v1.8.0-r3 (Debian): правила писались, но в ядро не грузились — и
# «не применился» оставалось загадкой (stderr глушился целиком).
# Теперь: поднимаем службу auditd, грузим augenrules, при неудаче —
# auditctl напрямую, а в вердикт попадает ПРИЧИНА (последние строки
# вывода), а не молчаливое «не применилось».
if command -v augenrules >/dev/null 2>&1; then
  systemctl enable --now auditd >/dev/null 2>&1 || true
  if augenrules --load >/tmp/hranitel-aug.out 2>&1; then
    echo "  правила загружены в ядро (ключ time-change)"
    AUDIT_STATUS="OK — правила в ядре"
  elif command -v auditctl >/dev/null 2>&1 \
       && auditctl -R "${ROOT}/etc/audit/rules.d/hranitel-time.rules" \
            >/dev/null 2>&1; then
    echo "  правила загружены в ядро (через auditctl)"
    AUDIT_STATUS="OK — правила в ядре (auditctl)"
  else
    AUG_TAIL="$(tr -d '\r' < /tmp/hranitel-aug.out 2>/dev/null \
      | sed '/^$/d' | tail -2 | head -c 300 || true)"
    # v1.8.0-r6: в WSL ядро Microsoft собирается БЕЗ подсистемы audit
    # — «Operation not permitted» это НЕ сбой, а норма. Сказать об
    # этом прямо (пугающее «в ядро НЕ применились» сбивало с толку),
    # перевод часов в WSL ловят другие слои: clock_jumps по
    # CLOCK_BOOTTIME (не зависит от перевода настенных часов), сверка
    # HTTP Date и chrony — их достаточно.
    if [[ $IS_WSL -eq 1 ]] \
       && printf '%s' "$AUG_TAIL" \
            | grep -qi 'Operation not permitted'; then
      echo "  ядро WSL (сборка Microsoft) без подсистемы audit — НОРМА для WSL:"
      echo "    правила записаны в /etc/audit/rules.d, но в ядро не грузятся"
      echo "    (и после перезагрузки не будут). Перевод часов ловят другие"
      echo "    слои: clock_jumps (CLOCK_BOOTTIME), HTTP Date, chrony;"
      echo "    судья пишет «не проверялось» по audit — и НЕ проваливает день"
      AUDIT_STATUS="норма для WSL — ядро без audit; ловят clock_jumps/HTTP Date/chrony"
    else
      echo "  правила записаны в /etc/audit/rules.d, но в ядро НЕ применились:"
      [[ -n "$AUG_TAIL" ]] && echo "    ответ audit: $AUG_TAIL"
      echo "    (применятся после перезагрузки; в WSL ядро может не поддерживать"
      echo "     audit — тогда судья пишет «не проверялось»)"
      AUDIT_STATUS="записано, в ядро НЕ применилось (некритично; причина выше)"
    fi
  fi
  rm -f /tmp/hranitel-aug.out
else
  echo "  augenrules нет (auditd не установлен) — правила записаны в"
  echo "  /etc/audit/rules.d и применятся после установки auditd и перезагрузки"
  AUDIT_STATUS="нет auditd (некритично; правила записаны на будущее)"
fi

# ---------- 9. История команд с временем -----------------------------------
echo "— История bash с метками времени..."
# метки времени в истории: ядру видно, КОГДА шла каждая команда
cat > "${ROOT}/etc/profile.d/hranitel-history.sh" <<'EOF'
export HISTTIMEFORMAT='%F %T '
export HISTSIZE=100000
export HISTFILESIZE=200000
shopt -s histappend
PROMPT_COMMAND="history -a; ${PROMPT_COMMAND:-}"
EOF
chmod 644 "${ROOT}/etc/profile.d/hranitel-history.sh"
# v1.8.0-ревью: profile.d читают только login-shell. Графический
# терминал запускает НЕ-login bash — меток времени в истории не было,
# и collect_bash видел 0 команд. Дублируем в /etc/bash.bashrc.
# вырезаем свой прежний блок — повторная установка не дублирует строки
sed -i '/# hranitel-history-begin/,/# hranitel-history-end/d' \
  "${ROOT}/etc/bash.bashrc" 2>/dev/null || true
cat >> "${ROOT}/etc/bash.bashrc" <<'EOF'
# hranitel-history-begin
export HISTTIMEFORMAT='%F %T '
shopt -s histappend
# hranitel-history-end
EOF

# ---------- 10. Приветствие терминала --------------------------------------
echo "— Приветствие терминала (день года и цикла)..."
# одна строка статуса при открытии терминала; HRANITEL_MOTD_SHOWN
# защищает от повторов в субшеллах; sed вырезает XML-теги из pulse mon
cat > "${ROOT}/etc/profile.d/hranitel-motd.sh" <<'EOF'
if [ -x /usr/local/bin/pulse ] && [ -z "${HRANITEL_MOTD_SHOWN:-}" ]; then
  export HRANITEL_MOTD_SHOWN=1
  pulse mon 2>/dev/null | sed -e 's/<[^>]*>//g' \
    -e 's/^/  [Хранитель] /' || true
fi
EOF
chmod 644 "${ROOT}/etc/profile.d/hranitel-motd.sh"

# ---------- 11. Часы двойной загрузки (только железо) ----------------------
if [[ $IS_WSL -eq 0 ]]; then
  echo "— Часы: режим localtime (мир с Windows)..."
  # RTC в ЛОКАЛЬНОМ времени, как ждёт Windows: Linux по умолчанию
  # пишет в RTC UTC — и часы соседней ОС уезжают на часовой пояс;
  # --adjust-system-clock пересчитывает системные часы сразу
  timedatectl set-local-rtc 1 --adjust-system-clock 2>/dev/null || true
else
  echo "— Часы: WSL (часами владеет Windows — ничего не делаем)"
fi

# ---------- 12. Папки ученика ----------------------------------------------
# папки ученика (проекты, журнал): при сносе НЕ удаляются (uninstall.sh)
mkdir -p "$TARGET_HOME/проекты" "$TARGET_HOME/журнал"
# v1.8.0-r7: .config и .cache — в санате тоже (инцидент «path 1001»):
# root-own ~/.config роняет браузер по FATAL до окна
chown "$TARGET_USER:$TARGET_USER" "$TARGET_HOME/проекты" \
      "$TARGET_HOME/журнал" "$TARGET_HOME/.config" \
      "$TARGET_HOME/.cache" 2>/dev/null || true

# ---------- Готово ----------------------------------------------------------
echo ""
echo "============================================================"
echo " ИТОГ УСТАНОВКИ — вердикт по шагам (v1.14.8):"
printf '  пакеты системы:         %s\n' "$PKG_STATUS"
printf '  Яндекс Браузер (corporate): %s\n' "$YB_STATUS"
printf '  ActivityWatch:          %s\n' "$AW_STATUS"
printf '  код Хранителя:           %s — /opt/hranitel (bin, core, ui, docs)\n' "${DOCS_STATUS:-OK}"
printf '  звуковые сигналы:        %s — /opt/hranitel/sounds (демон Пульса, paplay)\n' "${SOUNDS_STATUS:-OK}"
printf '  расширение без dev-режима: %s\n' "${CRX_STATUS:-нет данных}"
printf '  системные службы:        %s\n' "$SVC_STATUS"
printf '  службы ученика:          %s\n' "$USVC_STATUS"
printf '  keep-alive (WSL):        %s\n' "$KEEPALIVE_STATUS"
printf '  лимит памяти (.wslconfig): %s\n' "$WSLCONF_STATUS"
printf '  auditd (перевод часов):  %s\n' "$AUDIT_STATUS"
printf '  телеметрия боя:          OK — /var/lib/hranitel/telemetry (hranitel telemetry status)\n'
printf '  тестовые стенды (v1.14.8): %s — hranitel стенд звуки/нотации/вердикт/апелляция\n' \
       "$([[ -f "${ROOT}/opt/hranitel/stands/standlib.py" ]] && echo OK || echo НЕТ)"
echo " Полный лог установки: $LOG"
echo " (при проблемах пришли ЭТОТ ФАЙЛ целиком — там весь ход установки;"
echo "  посмотреть: sudo cat $LOG)"
if [[ $IS_WSL -eq 1 ]]; then
  echo "  из Windows лог виден как \\wsl.localhost\\${DNAME:-<дистрибутив>}\\var\\log\\hranitel-install.log"
fi
echo "============================================================"
echo " Установка завершена."
echo " Дальше:"
echo "   1. Перезагрузись (чтобы применилась группа hranitel)."
if [[ $IS_WSL -eq 1 ]]; then
  echo "      В WSL: в PowerShell — wsl --shutdown, потом снова открой"
  echo "      дистрибутив (группа применится к новому сеансу)."
fi
echo "   2. Войди и запусти:   hranitel init"
echo "      (или открой http://127.0.0.1:8788 — мастер инициализации там же)"
echo "   3. Браузер: открой Яндекс Браузер для организаций — расширение"
echo "      «Хранитель» поставится САМО при первом открытии (политика,"
echo "      без режима разработчика). Приветствие браузера можно закрыть."
echo "      Если расширение не появилось — browser://extensions и §4.1."
echo "   4. Ключи ИИ-судьи НЕ вшиты в сборку (v1.14.8): впиши свои —"
echo "      Web UI → Настройки → Каскад ИИ-судьи, или hranitel init,"
echo "      или sudo hranitel api add АДРЕС КЛЮЧ МОДЕЛИ."
echo "      Проверка точек: sudo hranitel api test (без ключей судья"
echo "      работает локально по числам — это честно, но не ИИ)"
echo "   5. Начни день:        pulse start  (или кнопкой в Web UI/расширении)"
echo "      Web UI:            http://127.0.0.1:8788"
echo " При проблемах в бою:"
echo "      hranitel telemetry export — выгрузка журнала боевой работы"
echo "      (пришли файл вместе с логом установки — видно, что шло не так)"
if [[ $IS_WSL -eq 1 ]]; then
  echo " WSL-специфика (подробно — docs/ИНСТРУКЦИЯ.md):"
  echo "   - проверь keep-alive: в PowerShell  wsl -l -v  — "
  echo "     дистрибутив должен быть Running при закрытых окнах;"
  echo "   - если задача не создалась — раздел keep-alive в инструкции;"
  echo "   - окна Linux-приложений и звук идут через WSLg."
  echo "   - если браузер тормозит/ест память: раздел «Память и плавность»"
  echo "     в инструкции (.wslconfig уже создан установщиком + browser_flags);"
fi
echo " Полная инструкция: /opt/hranitel/docs/ИНСТРУКЦИЯ.md"
echo "============================================================"
