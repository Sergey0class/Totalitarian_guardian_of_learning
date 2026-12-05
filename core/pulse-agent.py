#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Агент сеанса — связывает Пульс с рабочим столом.

Пользовательская служба (systemd --user). Работает в сеансе XFCE:
  - каждые 20 секунд сообщает Пульсу простой ввода (xprintidle);
  - v1.7.0 (баг №13): каждые 60 секунд шлёт сердцебиение agent_seen —
    работа засчитывается только под наблюдением живого агента
    (мёртвый агент = «неподтверждённая работа», а не тихий проход
    дня по таймеру);
  - v1.6.0 (П1): показывает ЕДИНУЮ проверку присутствия — окно
    «Ты здесь?» сразу, по факту события (тишина или внезапная
    проверка при активности); лестница уведомлений упразднена:
    живому человеку окно почти бесплатно, отсутствующего оно
    честно ловит; если yad недоступен — критическое уведомление;
  - v1.5.0: показывает ПРЕДУГАДАНИЕ ШТРАФА — предупреждения
    «высокий шанс провала нормы» и «норму уже не закрыть, доработка
    уменьшит наказание» (предсказатель живёт в демоне, агент только
    показывает уведомление при смене notice_id);
  - v1.12.0: ПРИЛОЖЕНИЯ — раз в ~10 секунд смотрит окна X11
    (wmctrl -lx + активное окно) и шлёт демону единый отчёт
    app_report (класс активного окна + список классов); по ответу
    демона показывает плашку «Это полезное приложение?» (Да/Нет).
    Фокус/гейт/реестр решает демон — агент только глаза и голос;
  - при старте сеанса показывает приветствие (день года и цикла).

Всё через тот же сокет Пульса; права — членство в группе hranitel.
Логи: ~/журнал/система/agent.log — первая неделя тестовая.

Структуры и каденции (main):
  tick = 5 с — база цикла: agent_seen каждые 12 тиков (60 с), idle —
  каждые 4 тика (20 с), app_report — каждые 2 тика (10 с);
  holder (check_holder/gate_holder) — словарь {"proc", "thread"}:
  живой процесс yad хранится, чтобы снять окно, когда демон закрывает
  вопрос (terminate), а не ждать таймаута yad.

Инварианты:
  - демон — единственный судья (фокус, гейт, вердикты); агент —
    только глаза (X11) и голос (yad/notify/sound);
  - каждый внешний подпроцесс — с таймаутом: зависший notify-send
    не должен рвать каденции agent_seen/idle/app_report;
  - сбой доставки ответа ≠ пустой статус: показанные окна и плашки
    при сбое не трогаются;
  - ключ метки приложения — (cls, exe): «@» из класса вырезается,
    exe берётся из /proc/<pid>/exe (см. x_window_exe).
"""
import json
import os
import re
import socket
import subprocess
import sys
import threading
import time

sys_dir = os.environ.get("HRANITEL_CORE_DIR", "/opt/hranitel/core")
sys.path.insert(0, sys_dir)
from common import (SOCKET_PATH, load_json, append_event, now_wall,   # noqa: E402
                    UI_PREFS_PATH, NOTIFICATIONS_LOG)
import logs                                    # noqa: E402

# v1.8.0: общие файлы (ui_prefs.json, notifications.jsonl) живут
# в каталоге shared (root:hranitel 2775) — пути берём из common.py,
# ЕДИНЫЕ с сервером UI. Раньше агент собрал свои пути в STATE_DIR
# (root:root 750) и молча не мог ни прочесть настройки уведомлений,
# ни дописать уведомление — галочки UI не влияли на звук/окна.


def _notif_prefs():
    """Раздел notifications из общих ui_prefs.json → dict (сбой — пустой)."""
    prefs = load_json(UI_PREFS_PATH, default={})
    if not isinstance(prefs, dict):
        return {}
    n = prefs.get("notifications")
    return n if isinstance(n, dict) else {}


def _log_notif(kind, title, message, severity="info"):
    """Дописать уведомление в общий notifications.jsonl (журнал UI)."""
    try:
        append_event(NOTIFICATIONS_LOG, {
            "id": f"ag-{int(time.time() * 1000)}",
            "ts": now_wall().isoformat(),
            "kind": kind,
            "severity": severity,
            "title": title,
            "message": message,
            "read": False,
        })
    except Exception:
        pass


def ask(msg, timeout=10):
    """Запрос-ответ демону по UNIX-сокету: JSON-строка → JSON-словарь;
    любой сбой — {"ok": False}."""
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(timeout)
    try:
        s.connect(SOCKET_PATH)
        s.sendall((json.dumps(msg) + "\n").encode())
        buf = b""
        while not buf.endswith(b"\n"):
            chunk = s.recv(65536)
            if not chunk:
                break
            buf += chunk
        return json.loads(buf.decode())
    except (OSError, ValueError):
        return {"ok": False}
    finally:
        s.close()


def notify(text, critical=False, timeout_ms=60000, kind="info", title="Хранитель"):
    """Уведомление рабочего стола (notify-send): в журнал — всегда;
    показ — по галочкам ui_prefs; таймаут процесса обязателен."""
    np = _notif_prefs()
    _log_notif(kind, title, text, severity="error" if critical else "info")
    if not np.get("enabled", True) or not np.get("desktopNotify", True):
        return
    urgency = "critical" if critical else "normal"
    # v1.8.0-ревью: зависший notify-send/canberra (нет аудио-сервера,
    # битый D-Bus) блокировал цикл агента — прекращались agent_seen/idle,
    # и работа помечалась «неподтверждённой». Таймаут обязателен.
    try:
        subprocess.run(["notify-send", "-u", urgency, "-t", str(timeout_ms),
                        "Хранитель", text],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       timeout=10)
    except (OSError, subprocess.SubprocessError):
        pass
    logs.dbg("agent", "notify_shown", critical=critical,
             text=(text or "")[:80])


def sound():
    """Короткий системный звук (canberra) — по галочкам ui_prefs."""
    np = _notif_prefs()
    if not np.get("enabled", True) or not np.get("soundEnabled", True):
        return
    try:
        subprocess.run(["canberra-gtk-play", "-i", "message"],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       timeout=10)
    except (OSError, subprocess.SubprocessError):
        pass


def idle_ms():
    """Простой ввода из X11 (мс). Если X недоступен — None."""
    try:
        out = subprocess.run(["xprintidle"], capture_output=True, timeout=5)
        return int(out.stdout.strip())
    except Exception:
        return None


# ------------------------------------------------ приложения (v1.12.0)

# v1.13.0 (P2 взломщика Р3): класс окна и имя бинарника — внешний
# ввод (X11); консервативный charset, как в демоне — до yad/notify
# доходит только безопасный текст (Pango-разметку сломать нельзя)
_CLASS_RE = re.compile(r"[^\w.@+-]", re.UNICODE)


def _clean_cls(s):
    """Очистка класса/exe из X11: посторонние символы и «@» (разделитель
    ключа «КЛАСС@exe») вырезаются; длина ≤ 100."""
    # v1.14.1 (Р4, R4-2): класс/exe из X11 не может содержать разделитель "@"
    return _CLASS_RE.sub("", str(s or "")).replace("@", "").strip()[:100].strip()


def _x(cmd, timeout=4):
    """Выполнить X-команду, вернуть stdout или None (нет инструмента/X)."""
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        if r.returncode == 0:
            return r.stdout or ""
    except (OSError, subprocess.SubprocessError):
        pass
    return None


def x_windows():
    """Список окон X11: [(id_int, класс, заголовок)].

    wmctrl -lx: «0x03a00007  0 hostname Code  заголовок». Класс окна —
    вторая часть поля «экземпляр.класс» WM_CLASS (для совпадения с
    тем, что вернёт xprop/xdotool). Нет wmctrl/X — пустой список
    (фича тихо не работает, как xprintidle без DISPLAY).
    """
    out = _x(["wmctrl", "-lx"])
    if out is None:
        return []
    wins = []
    for ln in out.splitlines():
        parts = ln.split(None, 4)
        if len(parts) >= 4 and parts[0].startswith("0x"):
            try:
                wid = int(parts[0], 16)
            except ValueError:
                continue
            cls = _clean_cls(parts[3])
            if "." in cls:
                cls = cls.rsplit(".", 1)[1]     # экземпляр.класс → класс
            title = parts[4].strip() if len(parts) > 4 else ""
            wins.append((wid, cls[:100], title[:200]))
    return wins


def x_active_window_id():
    """ID активного окна (int) или None. xdotool → запасной xprop."""
    out = _x(["xdotool", "getactivewindow"])
    if out is not None:
        try:
            return int(out.strip().splitlines()[0])
        except (ValueError, IndexError):
            pass
    out = _x(["xprop", "-root", "_NET_ACTIVE_WINDOW"])
    if out and "window id #" in out:
        try:
            return int(out.split("window id #")[1].strip().split()[0], 0)
        except (ValueError, IndexError):
            pass
    return None


def x_window_class(wid):
    """WM_CLASS конкретного окна по ID (запасной путь)."""
    out = _x(["xprop", "-id", hex(wid), "WM_CLASS"])
    if out and "=" in out:
        try:
            tail = out.split("=", 1)[1]
            # 'WM_CLASS(STRING) = "code", "Code"' → вторая строка
            parts = [p.strip().strip('"') for p in tail.split(",")]
            for p in reversed(parts):
                if p:
                    return _clean_cls(p)[:100]
        except (ValueError, IndexError):
            pass
    return ""


def x_window_pid(wid):
    """PID процесса-владельца окна (xdotool) или None."""
    out = _x(["xdotool", "getwindowpid", str(wid)])
    if out is not None:
        try:
            return int(out.strip().splitlines()[0])
        except (ValueError, IndexError):
            pass
    return None


def x_window_exe(wid):
    """Базовое имя исполняемого файла окна (v1.13.0, P1 взломщика Р3).

    WM_CLASS самодекларируется приложением — игра, назвавшая окно
    «Code», была неотличима от IDE и наследовала одобрение. Ключ
    метки теперь «КЛАСС@exe»: /proc/<pid>/exe — свойство процесса,
    его имя подделать через строку класса нельзя."""
    pid = x_window_pid(wid)
    if not pid:
        return ""
    try:
        # /proc/<pid>/exe — свойство ПРОЦЕССА, а не строки окна:
        # подделка WM_CLASS («игра назвалась Code») не наследует
        # одобрение метки «КЛАСС@exe» — имя бинарника не подделать
        return _clean_cls(os.path.basename(os.readlink(f"/proc/{pid}/exe")))[:60]
    except OSError:
        return ""     # процесс не наш (WSLg/Windows-окно) — без exe


# атомы _NET_WM_WINDOW_TYPE, которые делают окно «не самостоятельным»
_DIALOG_ATOMS = {"dialog", "splash", "utility", "menu", "tooltip",
                 "notification", "dnd"}


def x_window_is_dialog(wid):
    """Окно — диалог/сплэш/тултип? (v1.13.0, P2 взломщика Р3)

    Тип окна и transiency — свойства оконного менеджера: приложение
    не может получить «невидимость», назвав класс с подстрокой
    «dialog» (прежняя эвристика в rules.py упразднена)."""
    out = _x(["xprop", "-id", hex(wid), "_NET_WM_WINDOW_TYPE",
              "WM_TRANSIENT_FOR"])
    if out is None:
        return False
    low = out.lower()
    if "wm_transient_for(window): window id #" in low:
        return True
    m = re.search(r"_net_wm_window_type\([^)]*\):\s*(.+)", low)
    if m:
        atoms = {a.strip() for a in m.group(1).split(",")}
        if atoms & _DIALOG_ATOMS:
            return True
    return False


def x_app_report_payload():
    """Данные отчёта app_report: (класс, exe, диалог) активного окна.

    exe — базовое имя бинарника владельца (привязка доверия к
    процессу, v1.13.0); диалог — флаг для игнор-фильтра демона
    (замена эвристики «имя содержит dialog»)."""
    wins = x_windows()
    act = x_active_window_id()
    act_cls = ""
    if act is not None:
        for wid, cls, _title in wins:
            if wid == act:
                act_cls = cls
                break
        else:
            act_cls = x_window_class(act)
    exe = x_window_exe(act) if act is not None else ""
    dialog = x_window_is_dialog(act) if act is not None else False
    return act_cls, exe, dialog


def captcha_window(kind, deadline_in, holder):
    """Модальное окно проверки присутствия (П1) с кнопкой «Я здесь».

    Окно возникает СРАЗУ и висит до дедлайна (yad --timeout).
    Пара секунд живому человеку; отсутствующего не спасает.
    """
    holder["proc"] = None

    def run():
        """Нить окна: yad висит до дедлайна; кнопка «Я здесь» (rc 0)
        шлёт демону captcha_ok — прощение тишины."""
        left_min = max(1, (deadline_in or 60) // 60)
        if kind == "idle":
            text = ("Ты на месте? Подтверди присутствие.\n"
                    "Кнопка прощает тишину: чтение и размышление — работа.\n"
                    f"Осталось: {left_min} мин.")
        else:
            text = ("ВНЕЗАПНАЯ ПРОВЕРКА.\n"
                    "Подтверди, что ты за столом.\n"
                    f"Осталось: {left_min} мин.")
        try:
            proc = subprocess.Popen(
                ["yad", "--title=Проверка присутствия", "--center",
                 "--text", text,
                 "--button=Я здесь:0", "--undecorated", "--on-top",
                 "--sticky", "--no-escape",
                 "--timeout", str(max(60, deadline_in or 60)),
                 "--timeout-indicator", "top"],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            holder["proc"] = proc
            rc = proc.wait()
            # окно ответа: rc 0 — нажата «Я здесь», тишина прощается;
            # таймаут/закрытие — ответа нет, демон сам решает исход
            if rc == 0:
                ask({"cmd": "captcha_ok"})
        except FileNotFoundError:
            # yad нет/сломан — уведомляем громко, чтобы не провалить
            # проверку, которую никто не мог увидеть
            notify("ПРОВЕРКА ПРИСУТСТВИЯ: окно недоступно. Нажми "
                   "любую кнопку Пульса (перерыв/закрыть) — это тоже "
                   "подтверждение.", critical=True, timeout_ms=300000,
                   kind="presence_check", title="Проверка присутствия")
            logs.err("agent", "yad_missing", kind=kind)

    t = threading.Thread(target=run, daemon=True)
    t.start()
    holder["thread"] = t


def app_gate_plate(info, holder):
    """Плашка «Это полезное приложение?» (v1.12.0).

    Кнопки «Да»/«Нет»; таймаут — молча (демон сам ставит автовето по
    своему дедлайну). Плашка НЕ модальная и не глушит приложение:
    давление — не заморозкой, а неприятным фоном и списанием времени
    (у неодобренного), как у «неполезных» сайтов.
    v1.13.0 (P3 взломщика Р3): перед новым показом терминируется
    старый процесс — быстрая смена вопроса A→B не оставляет
    осиротевших плашек до их таймаута. v1.13.0 (P3 эксплуатационщика
    Р3): ответ доставляется с ОДНИМ повтором — клик больше не
    теряется молча при секундном сбое сокета/замке демона (раньше
    «Да» не доходил и автовето помечало полезное приложение).
    """
    # смена вопроса A→B: старую плашку терминируем сразу — иначе
    # осиротевшее окно висит до таймаута и собирает чужой клик
    old = holder.get("proc")
    if old is not None:
        try:
            old.terminate()
        except OSError:
            pass
    holder["proc"] = None
    cls = _clean_cls(info.get("cls"))[:100]
    exe = _clean_cls(info.get("exe"))[:60]
    timeout_s = max(30, int(info.get("timeout_s") or 120))

    def send(ok):
        """Доставить ответ демону (app_answer с cls+exe); при сбое —
        ровно один повтор и громкое уведомление, клик не тонет."""
        # v1.14.1 (Р4, R4-1): передаём exe для точной привязки «КЛАСС@exe»
        r = ask({"cmd": "app_answer", "cls": cls, "exe": exe, "ok": ok})
        if isinstance(r, dict) and r.get("ok"):
            return True
        time.sleep(2.5)                      # один повтор — клик дорог
        # повтор перекрывает секундный сбой сокета/замок демона: без
        # него «Да» терялся и автовето метило полезное приложение
        r2 = ask({"cmd": "app_answer", "cls": cls, "exe": exe, "ok": ok})
        if isinstance(r2, dict) and r2.get("ok"):
            return True
        notify(f"Ответ про «{cls}» не доставлен Пульсу — ответь ещё "
               "раз в пульте расширения или: hranitel app approve "
               + cls,
               critical=True, timeout_ms=300000, kind="app_gate",
               title="Это полезное приложение?")
        logs.err("agent", "app_answer_undelivered", cls=cls)
        return False

    def run():
        """Нить плашки: yad «Да/Нет»; таймаут (rc 70) — молчим, автовето
        по своему дедлайну ставит сам демон."""
        try:
            proc = subprocess.Popen(
                ["yad", "--title=Хранитель: приложение",
                 "--center", "--on-top",
                 "--text", f"Открылось приложение «{cls}».\n\n"
                           f"Это полезное приложение?\n"
                           f"Да — пока оно в фокусе, тишина считается "
                           f"работой и проверки не приходят.\n"
                           f"Нет — время в нём списывается как "
                           f"неполезное.",
                 "--button=Да, полезное:0",
                 "--button=Нет, неполезное:1",
                 "--timeout", str(timeout_s),
                 "--timeout-indicator", "top"],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            holder["proc"] = proc
            rc = proc.wait()
            if rc == 0:
                send(True)
            elif rc == 1:
                send(False)
            # rc 70 (таймаут yad) — молчим: автовето ставит демон
        except FileNotFoundError:
            notify(f"Открылось приложение «{cls}». Полезное ли оно? "
                   "Ответь из пульта расширения или: "
                   "hranitel app approve " + cls,
                   critical=True, timeout_ms=300000,
                   kind="app_gate", title="Это полезное приложение?")
            logs.err("agent", "yad_missing_app_gate")

    t = threading.Thread(target=run, daemon=True)
    t.start()
    holder["thread"] = t


def main():
    """Главный цикл агента: тик 5 с; отчёты демону по каденциям; окна,
    плашки и уведомления — по ответам статуса."""
    predict_shown_id = 0   # какое предсказание уже показано (notice_id)
    check_shown_id = None  # какая проверка уже показана (id = shown_wall)
    check_holder = {}      # живой процесс yad текущей проверки
    gate_shown_key = None  # v1.14.1 (Р4, R4-1): (cls, exe) текущей плашки
    gate_holder = {}       # живой процесс yad плашки приложения

    def welcome():
        """Приветствие сеанса (день цикла/года) — в нити, старт не ждёт."""
        st = ask({"cmd": "status"})
        if st.get("ok") is False and "error" in st:
            return
        msg = st.get("cycle", "")
        if st.get("year_day"):
            msg += f"\nГод: день {st['year_day']} из {st.get('year_total', 365)}"
        if msg:
            notify(msg, timeout_ms=15000, kind="welcome", title="Старт сеанса")

    threading.Thread(target=welcome, daemon=True).start()
    logs.info("agent", "agent_start")

    tick = 0
    last_seen_sent = -1        # тик последнего сердцебиения agent_seen
    while True:
        # тик = 5 с — база всех каденций: seen 12 тиков (60 с),
        # idle 4 тика (20 с), app_report 2 тика (10 с)
        time.sleep(5)
        tick += 1
        # v1.7.0 (баг №13): сердцебиение агента — раз в 60 секунд.
        # Дёшево (один локальный сокет), но без него работа дня
        # помечается «не подтверждена наблюдением» после
        # presence_agent_grace_s молчания (заводское 300 с)
        if tick - last_seen_sent >= 12:
            last_seen_sent = tick
            r = ask({"cmd": "agent_seen"})
            if tick % 60 == 0:
                logs.dbg("agent", "agent_seen_sent", ok=r.get("ok"))
        # простой ввода шлём раз в 20 секунд
        if tick % 4 == 0:
            ms = idle_ms()
            if ms is not None:
                r = ask({"cmd": "idle", "idle_ms": ms})
                if tick % 20 == 0:      # раз в ~100 секунд — в лог
                    logs.dbg("agent", "idle_report", idle_ms=ms,
                             ok=r.get("ok"))
        # v1.12.0: окна X11 — единый отчёт раз в ~10 секунд (тик = 5 с).
        # Демон в ответе может попросить плашку (ask) — новый класс окна
        # v1.13.0: + exe активного окна (привязка доверия к бинарнику)
        # и флаг «диалог» (замена эвристики по имени); список всех
        # классов из протокола убран — демон его не использовал
        if tick % 2 == 0:
            try:
                act_cls, exe, dialog = x_app_report_payload()
            except Exception:
                act_cls, exe, dialog = "", "", False
            r = ask({"cmd": "app_report", "active_cls": act_cls,
                     "exe": exe, "dialog": dialog})
            if isinstance(r, dict):
                ask_gate = r.get("ask")
                ask_key = ((ask_gate.get("cls"), ask_gate.get("exe") or "")
                           if ask_gate else None)
                if ask_gate and gate_shown_key != ask_key:
                    gate_shown_key = ask_key
                    notify(f"Открылось приложение «{ask_gate.get('cls')}». "
                           "Полезное ли оно? Ответь на плашке.",
                           timeout_ms=60000, kind="app_gate",
                           title="Это полезное приложение?")
                    sound()
                    app_gate_plate(ask_gate, gate_holder)
                    logs.info("agent", "app_gate_shown",
                              cls=ask_gate.get("cls"))
        st = ask({"cmd": "status"})
        # v1.13.0 (P3 эксплуатационщика Р3): «не достучались» (пустой
        # ответ без полей статуса) ≠ «получили ответ без pending» —
        # при сбое доставки окна/плашки не трогаем (раньше замок
        # демона >10 с убивал живую плашку и мог терять клик)
        if "error" in st or "date" not in st:
            continue
        np = _notif_prefs()
        # v1.5.0: предугадание штрафа — показывать при смене notice_id
        pr = st.get("predict") or {}
        if pr.get("notice_id") and pr["notice_id"] != predict_shown_id:
            predict_shown_id = pr["notice_id"]
            lvl = pr.get("level")
            crit = lvl in ("doom", "late_start")
            allow = ((crit and np.get("predictDoomAlert", True))
                     or (not crit and np.get("predictRiskAlert", True)))
            if allow:
                notify(pr.get("message") or "Предупреждение дня",
                       critical=crit, timeout_ms=300000 if crit else 120000,
                       kind=f"predict_{lvl or 'risk'}", title="Предугадание дня")
                if crit:
                    sound()
        # v1.6.0 (П1): проверка присутствия — окно СРАЗУ по факту события
        cap = st.get("captcha") or {}
        if cap.get("pending") and cap.get("id"):
            if cap["id"] != check_shown_id:
                check_shown_id = cap["id"]
                kind = cap.get("kind") or "sudden"
                # уведомление-двойка + звук: окно могло потеряться среди
                # вкладок; критичность — внезапной проверке
                if np.get("presenceCheckAlert", True):
                    if kind == "idle":
                        notify("Проверка присутствия: подтверди, что ты "
                               "на месте — кнопка прощает тишину.",
                               kind="presence_check", title="Проверка присутствия")
                    else:
                        notify("ВНЕЗАПНАЯ ПРОВЕРКА — подтверди, что ты за "
                               "столом.", critical=True, timeout_ms=180000,
                               kind="presence_check", title="Внезапная проверка")
                    sound()
                captcha_window(kind, cap.get("deadline_in"), check_holder)
                logs.info("agent", "check_shown", kind=kind,
                          window_s=cap.get("window_s"))
        elif not cap.get("pending") and check_shown_id is not None:
            # проверка снята (кнопка дня/активность/провал) — убираем окно
            check_shown_id = None
            proc = check_holder.get("proc")
            if proc is not None:
                try:
                    proc.terminate()
                except OSError:
                    pass
            logs.dbg("agent", "check_window_closed")
        # v1.12.0: плашка приложения из статуса — рестарт демона/агента
        # не должен терять висящий вопрос (id = класс плашки)
        apps = st.get("apps") or {}
        pend = apps.get("pending")
        if pend and pend.get("cls"):
            pend_key = (pend["cls"], pend.get("exe") or "")
            if pend_key != gate_shown_key:
                gate_shown_key = pend_key
                app_gate_plate({"cls": pend["cls"],
                                "exe": pend.get("exe") or "",
                                "timeout_s": pend.get("timeout_s")},
                               gate_holder)
                logs.info("agent", "app_gate_reshown", cls=pend["cls"])
        elif not pend and gate_shown_key is not None:
            # вопрос закрыт (ответ/автовето) — убираем плашку
            gate_shown_key = None
            proc = gate_holder.get("proc")
            if proc is not None:
                try:
                    proc.terminate()
                except OSError:
                    pass
            logs.dbg("agent", "app_gate_closed")


if __name__ == "__main__":
    main()
