#!/usr/bin/env bash
# Полное удаление Хранителя оболочки.
# v1.2.2 (баг №16 ревью): «полное» теперь означает ПОЛНОЕ — раньше
# оставались конфиг (включая API-ключ!), состояние /var/lib/hranitel,
# журналы служб, автозапуск ActivityWatch и строка в /etc/fstab.
# НЕ удаляются данные ученика: ~/журнал, база страниц ~/…/pages.db,
# ~/проекты — они перечислены в финальном сообщении.
# v1.3.0 (WSL): в WSL сносится задача планировщика Windows
# «HRANITEL KeepAlive»; /etc/wsl.conf НЕ трогаем (systemd может
# использоваться и другими вещами), fstab в WSL не нужен.
# ------------------------------------------------------------------
# Порядок сноса: системные службы и юниты → пользовательские службы
# (через runuser с его D-Bus) → симлинки и /opt/hranitel → политика
# браузера и profile.d → audit-правила → конфиг/состояние/журналы →
# autostart и /opt/activitywatch → наш apt-источник Яндекса → строки
# /mnt/windows в fstab → группа; в WSL — задача планировщика. Данные
# ученика (~/журнал, pages.db, ~/проекты) остаются — финал их
# перечисляет. Запуск: sudo bash uninstall.sh (проверка root ниже).
set -euo pipefail
if [[ $EUID -ne 0 ]]; then echo "sudo bash uninstall.sh"; exit 1; fi

IS_WSL=0
# тот же признак WSL, что в install.sh (osrelease от Microsoft)
if grep -qi microsoft /proc/sys/kernel/osrelease 2>/dev/null; then
  IS_WSL=1
fi

# сначала стоп/disable ВСЕХ системных служб; 2>/dev/null — каких-то
# могло не быть (установка оборвалась на середине)
systemctl disable --now hranitel-pulse.service hranitel-evening.timer \
  hranitel-year.timer hranitel-ui.service hranitel-tts.service 2>/dev/null || true
rm -f /etc/systemd/system/hranitel-*.service /etc/systemd/system/hranitel-*.timer
# v1.14.6: venv и кэш модели Pocket TTS (~1 ГБ)
rm -rf /opt/hranitel/tts-venv /var/cache/hranitel/huggingface
# перечитать юниты после удаления файлов
systemctl daemon-reload

# v1.8.0-ревью: пустой /home (или только hranitel/lost+found) под
# set -euo pipefail ронял скрипт на этом присваивании ДО удаления.
TARGET_USER="${SUDO_USER:-$(ls /home | grep -v -e lost+found -e hranitel | head -1 || true)}"
TARGET_USER="${TARGET_USER:-hranitel-unknown}"
# v1.2.2: гасим пользовательские службы через runuser с его шиной
# (sudo -u … systemctl --user от root-шелла часто не находит D-Bus)
if command -v runuser >/dev/null && id "$TARGET_USER" >/dev/null 2>&1; then
  TARGET_UID=$(id -u "$TARGET_USER")
  runuser -u "$TARGET_USER" -- env \
    "XDG_RUNTIME_DIR=/run/user/$TARGET_UID" \
    systemctl --user disable --now hranitel-agent hranitel-pages hranitel-aw \
    2>/dev/null || echo "  (пользовательские службы уже не активны)"
  runuser -u "$TARGET_USER" -- env \
    "XDG_RUNTIME_DIR=/run/user/$TARGET_UID" \
    systemctl --user daemon-reload 2>/dev/null || true
  loginctl disable-linger "$TARGET_USER" 2>/dev/null || true
fi
# пользовательские юниты из ~/.config/systemd/user (агент, pages, aw)
rm -f "/home/$TARGET_USER/.config/systemd/user/hranitel-"*.service

# симлинки CLI и весь код системы
rm -f /usr/local/bin/pulse /usr/local/bin/hranitel
rm -rf /opt/hranitel
# v1.8.2: политика принудительной установки расширения Яндекс Браузера
# (без неё браузер продолжал бы ставить уже удалённый CRX) и файлы CRX
rm -f /etc/opt/yandex/browser/policies/managed/hranitel.json
rm -f /etc/profile.d/hranitel-history.sh /etc/profile.d/hranitel-motd.sh
# наши audit-правила убраны — augenrules перечитывает набор в ядре
rm -f /etc/audit/rules.d/hranitel-time.rules
augenrules --load 2>/dev/null || true

# ---------- v1.2.2: то, что раньше «оставалось» --------------------------
# конфиг целиком (ВКЛЮЧАЯ API-ключ) и маркеры сноса
rm -rf /etc/hranitel
# системное состояние: state.json (XP/отпуск/наказания), pulse.jsonl,
# WIPED.json, judge.lock — история программы, не данные ученика
rm -rf /var/lib/hranitel /var/log/hranitel
rm -rf /run/hranitel
# автозапуск ActivityWatch, поставленный установщиком
rm -f "/home/$TARGET_USER/.config/autostart/activitywatch.desktop"
# ActivityWatch сам (ставился установщиком в /opt)
rm -rf /opt/activitywatch
# v1.8.0-r5: наш apt-источник Яндекса и ключи. Дубль с чужой строкой
# (пакет yandex-browser-stable при установке заводит СВОЮ с ключом
# yandex-browser.gpg) ломает ВЕСЬ apt — «E: Conflicting values set for
# option Signed-By» — реальный инцидент на Debian: снос не убирал нашу
# строку, и повторная установка падала на базовых пакетах. Убираем
# ТОЛЬКО своё: файлы, принадлежащие пакету (dpkg -S), не трогаем.
for f in /etc/apt/sources.list.d/yandex-browser.list \
         /usr/share/keyrings/yandex.gpg \
         /usr/share/keyrings/yandex-browser.gpg; do
  if [[ -f "$f" ]] && { ! command -v dpkg >/dev/null 2>&1 \
       || ! dpkg -S "$f" >/dev/null 2>&1; }; then
    rm -f "$f"
    echo "  убран наш файл: $f"
  fi
done
# строка монтирования Windows-раздела, добавленная установщиком v1.8.0
# (автомонтирование в /mnt/windows/<метка>). Удаляем ТОЛЬКО свои строки
# по маркеру; старые установки (без маркера) — по /mnt/windows.
if grep -qs '# hranitel:v1.8.0' /etc/fstab; then
  sed -i '/# hranitel:v1.8.0$/d' /etc/fstab && \
    echo "  убраны строки /mnt/windows из /etc/fstab"
elif grep -qs '/mnt/windows' /etc/fstab; then
  sed -i '\#/mnt/windows#d' /etc/fstab && \
    echo "  убраны строки /mnt/windows из /etc/fstab (legacy)"
fi
# отмонтируем наши тома; rmdir уберёт только ПУСТЫЕ каталоги —
# чужое содержимое под /mnt/windows не пострадает
umount /mnt/windows/* 2>/dev/null || true
rmdir /mnt/windows/* /mnt/windows 2>/dev/null || true
# группа больше не нужна: сокет демона и конфиг уже удалены
groupdel hranitel 2>/dev/null || true

# ---------- v1.3.0 (WSL): задача keep-alive и подсказки ------------
if [[ $IS_WSL -eq 1 ]]; then
  # v1.8.0-r3: sudo вычищает PATH — ищем schtasks.exe по полному пути
  # (как в install.sh), иначе задача не удалялась «молча»
  SCHTASKS="$(command -v schtasks.exe || true)"
  if [[ -z "$SCHTASKS" ]]; then
    for c in /mnt/c/Windows/System32/schtasks.exe \
             /mnt/c/Windows/System32/en-US/schtasks.exe; do
      if [[ -f "$c" ]]; then SCHTASKS="$c"; break; fi
    done
  fi
  if [[ -n "$SCHTASKS" ]]; then
    # /F — удалить без вопроса; «не найдена» = её уже нет (не ошибка)
    "$SCHTASKS" /Delete /F /TN "HRANITEL KeepAlive" >/dev/null 2>&1 \
      && echo "  задача Windows «HRANITEL KeepAlive» удалена" \
      || echo "  (задача HRANITEL KeepAlive не найдена/не удалилась — проверь в планировщике Windows)"
  fi
  echo "(WSL: /etc/wsl.conf оставлен — systemd может быть нужен другим вещам;"
  echo " чтобы удалить дистрибутив целиком, в PowerShell:"
  echo "  wsl --unregister ${WSL_DISTRO_NAME:-<имя>})"
fi

echo "Хранитель удалён полностью (конфиг, состояние, службы, fstab-строка,"
echo "автозапуск ActivityWatch, /opt/activitywatch, наш apt-источник Яндекса)."
echo "ОСТАВЛЕНЫ данные ученика:"
echo "  журнал:   /home/$TARGET_USER/журнал"
echo "  страницы: /home/$TARGET_USER/.local/share/hranitel/pages.db"
echo "  проекты: /home/$TARGET_USER/проекты"
echo "Удали их вручную, если не нужны."
