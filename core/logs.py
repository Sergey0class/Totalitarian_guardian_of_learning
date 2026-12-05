# -*- coding: utf-8 -*-
"""Логи боевого кода (v1.5.0).

Просьба владельца: «очень прошу обложить весь боевой код логами,
потому что первая неделя+ будет тестовой».

Куда пишется:
  root-компоненты (демон Пульса, вечер, судья, наказания, отчёт,
  приёмник, год) — /var/log/hranitel/<компонент>.log;
  агент сеанса (пользовательская служба) — ~/журнал/система/agent.log
  (каталог журнала архивируется в конце года — логи первой недели
  сохраняются вместе с годом).

Формат строки:
  2026-11-30T21:15:03+00:00 [INFO] pulse captcha_shown window_s=300

  время — UTC (единый эталон, как в журнале Пульса);
  уровень — DBG | INFO | WARN | ERR; log_level из правил года режет
  всё, что ниже (по умолчанию debug — первая неделя тестовая).

Ротация: файл больше log_rotate_mb МБ сдвигается в .1 … .N
(log_keep штук) — без внешних зависимостей.

Безопасность: ключи API сюда НЕ пишутся никогда — только адрес точки,
имя модели, попытка, задержка и исход. Тест test_logging это проверяет.

Любая ошибка самого логгера глушится: логи не должны ломать бой.

Ключевые структуры:
  _LEVELS — уровень → номер (dbg 0 … err 3); всё ниже порога правил
  года отбрасывается до записи;
  _RULES_CACHE — уровень/ротация с кэшем по mtime конфига: правила
  перечитываются, только когда файл изменился;
  _LOCK — глобальный замок на пару «ротация + запись» (потоки).

Инварианты:
  - log() не поднимает ошибок НИКОГДА — логгер не ломает бой;
  - значения полей однострочные: CR/LF заменяются пробелом — перенос
    не может разорвать или подделать запись;
  - компонент agent пишет в пользовательский каталог; root-компонент
    при недоступном /var/log/hranitel откатывается туда же.
"""
import json
import os
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

# один замок на ротацию+запись: параллельные потоки не рвут файл
_LOCK = threading.Lock()
_LEVELS = {"dbg": 0, "info": 1, "warn": 2, "err": 3}
# кэш правил логирования; mtime — сигнал перечитать конфиг
_RULES_CACHE = {"mtime": None, "level": "debug", "rotate_mb": 5.0, "keep": 4}


def _log_dir():
    """Каталог логов: env (тесты) → /var/log/hranitel."""
    return os.environ.get("HRANITEL_LOG_DIR", "/var/log/hranitel")


def _agent_log_dir():
    """Каталог логов агентской (пользовательской) службы."""
    env = os.environ.get("HRANITEL_AGENT_LOG_DIR")
    if env:
        return env
    try:
        from common import JOURNAL_DIR
        return os.path.join(JOURNAL_DIR, "система")
    except Exception:
        return _log_dir()


def _cfg():
    """Уровень/ротация из правил года (кэш по mtime конфига)."""
    try:
        import rules as rules_mod
        conf_path = os.environ.get("HRANITEL_CONF", "/etc/hranitel/hranitel.conf")
        try:
            m = os.stat(conf_path).st_mtime
        except OSError:
            m = None
        if _RULES_CACHE["mtime"] != m:
            ru = rules_mod.rules()
            _RULES_CACHE.update(
                mtime=m, level=str(ru.get("log_level", "debug")).lower(),
                rotate_mb=float(ru.get("log_rotate_mb", 5)),
                keep=int(ru.get("log_keep", 4)))
    except Exception:
        pass
    return _RULES_CACHE


def log(component, level, event, **fields):
    """Записать строку в лог компонента. Никогда не поднимает ошибок.

    component: pulse | evening | judge | punish | report | receiver |
               year | agent | cli
    level:     dbg | info | warn | err
    """
    try:
        lv = _LEVELS.get(str(level).lower(), 1)
        cfg = _cfg()
        if lv < _LEVELS.get(cfg.get("level", "debug"), 0):
            return
        d = _agent_log_dir() if component == "agent" else _log_dir()
        # v1.8.0-ревью: приёмник страниц — пользовательская служба
        # (ученик), а /var/log/hranitel root:root 750 — все его
        # диагностики молча терялись. Если каталог недоступен на запись,
        # пишем в пользовательский каталог (как агент).
        if component != "agent":
            try:
                os.makedirs(d, exist_ok=True)
                if not os.access(d, os.W_OK):
                    raise PermissionError(d)
            except OSError:
                d = _agent_log_dir()
        os.makedirs(d, exist_ok=True)
        path = os.path.join(d, f"{component}.log")
        parts = []
        for k, v in fields.items():
            if isinstance(v, (dict, list)):
                v = json.dumps(v, ensure_ascii=False)
            else:
                # v1.8.0-ревью: перенос строки в значении разрывал
                # строку лога и позволял подделать запись.
                v = str(v).replace("\r", " ").replace("\n", " ")
            parts.append(f"{k}={v}")
        line = (f"{time.strftime('%Y-%m-%dT%H:%M:%S+00:00', time.gmtime())} "
                f"[{level.upper()}] {event}"
                + (" " + " ".join(parts) if parts else "") + "\n")
        with _LOCK:
            _rotate(path, cfg)
            with open(path, "a", encoding="utf-8") as f:
                f.write(line)
    except Exception:
        pass


def _rotate(path, cfg):
    """Ротация по размеру: file → file.1 → … → file.N (самая старая удаляется)."""
    try:
        limit = max(0.000001, float(cfg.get("rotate_mb", 5))) * 1024 * 1024
        if not os.path.exists(path) or os.path.getsize(path) < limit:
            return
        keep = max(1, int(cfg.get("keep", 4)))
        for i in range(keep - 1, 0, -1):
            src, dst = f"{path}.{i}", f"{path}.{i + 1}"
            if os.path.exists(src):
                os.replace(src, dst)
        os.replace(path, f"{path}.1")
    except Exception:
        pass


def dbg(component, event, **fields):
    """Обёртка log(…, "dbg", …) — детальная трассировка."""
    log(component, "dbg", event, **fields)


def info(component, event, **fields):
    """Обёртка log(…, "info", …) — штатные события."""
    log(component, "info", event, **fields)


def warn(component, event, **fields):
    """Обёртка log(…, "warn", …) — деградация без падения."""
    log(component, "warn", event, **fields)


def err(component, event, **fields):
    """Обёртка log(…, "err", …) — сбой компонента."""
    log(component, "err", event, **fields)
