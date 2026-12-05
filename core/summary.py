#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Сводки периодов: месяц, 3 месяца, 6 месяцев, год.

По решению владельца: на каждой ступени ИИ получает УЖЕ ГОТОВЫЕ
сводки предыдущих ступеней, а не сырые дневные строки. Поэтому:
  - месяц: агрегат по дням (30 строк) + разбор ИИ;
  - 3 мес: агрегат по неделям + готовые месячные сводки;
  - 6 мес: агрегат по неделям + готовые месячные сводки;
  - год:   агрегат по месяцам + готовые сводные разборы.

Наказаний на уровне сводок нет — наказуем только день.

Периоды (PERIODS): month 30, quarter 90, half 182, year 365 дней;
файлы — сводка-<period>-<ГГГГ-ММ-ДД>.md в JOURNAL_DIR. Источник —
журналы дней: *.verdict.json (вердикты, имя файла = дата) и
<дата>.json (метрики). NONE-вердикты (выходной/отпуск) не
считаются; день с принятой апелляцией идёт отдельной строкой
appeased и из failed не вычитается.

Функции: collect — окно последних days дней; aggregate — сжатие
(месяц — дни как есть; квартал/полугодие — ISO-недели; год —
месяцы ГГГГ-ММ); previous_analyses — секции «Анализ ИИ» готовых
сводок предыдущих ступеней (до 6000 символов, хвост обрезается);
summarize — итоговый файл: показатели + ИИ-разбор (тренды и 3
совета, 2500 токенов; judge импортируется внутри функции). Запись
атомарная (save_text).
"""
import glob
import json
import os
import re
import sys
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import JOURNAL_DIR, load_conf, save_text, today_utc_date

# ступени сводок, в днях; ключ = <period> в имени файла сводка-<period>-*.md
PERIODS = {"month": 30, "quarter": 90, "half": 182, "year": 365}


def collect(days):
    """Собрать вердикты и метрики дней за период."""
    today = today_utc_date()
    since = today - timedelta(days=days)
    rows, passed, failed, skipped = [], 0, 0, 0
    appeased = 0      # v1.5.0: провалы, прощённые апелляцией
    # вердикты — из файлов *.verdict.json, имя файла = дата дня;
    # дни вне окна [since, сегодня] пропускаются
    for path in glob.glob(os.path.join(JOURNAL_DIR, "*.verdict.json")):
        d = os.path.basename(path)[:10]
        try:
            dd = datetime.strptime(d, "%Y-%m-%d").date()
        except ValueError:
            continue
        if dd < since:
            continue
        with open(path, encoding="utf-8") as f:
            v = json.load(f)
        verdict = v.get("verdict")
        if (v.get("appeal") or {}).get("status") == "accept":
            appeased += 1
        if verdict == "PASS":
            passed += 1
        elif verdict == "FAIL":
            failed += 1
        elif verdict == "SKIP":
            skipped += 1
        else:                       # NONE: выходной/отпуск — не считается
            continue
        rows.append(d)
    daily = {}
    for d in rows:
        jpath = os.path.join(JOURNAL_DIR, f"{d}.json")
        if os.path.exists(jpath):
            with open(jpath, encoding="utf-8") as f:
                m = json.load(f)["metrics"]
            daily[d] = {
                "work_h": round(m.get("work_s", 0) / 3600, 1),
                "loss_min": round(m.get("loss_s", 0) / 60),
                "bash": m.get("bash_commands", 0),
                "git": m.get("git_commits", 0),
            }
    return {"days_with_verdict": len(rows), "passed": passed,
            "failed": failed, "skipped": skipped, "appeased": appeased,
            "daily": daily}


def aggregate(daily, period):
    """Сжать дневные метрики до разумного размера для ИИ."""
    if period == "month":
        return [{"день": d, **v} for d, v in sorted(daily.items())]
    # недели для quarter/half, месяцы для year
    bucket = {}
    keys = sorted(daily)
    if not keys:
        return []
    for d in keys:
        dt = datetime.strptime(d, "%Y-%m-%d").date()
        if period == "year":
            k = d[:7]                      # ГГГГ-ММ
        else:
            iso = dt.isocalendar()
            k = f"{iso[0]}-н{iso[1]:02d}"  # неделя года
        b = bucket.setdefault(k, {"работа_ч": 0.0, "потери_мин": 0,
                                  "bash": 0, "git": 0, "дней": 0})
        b["работа_ч"] += daily[d]["work_h"]
        b["потери_мин"] += daily[d]["loss_min"]
        b["bash"] += daily[d]["bash"]
        b["git"] += daily[d]["git"]
        b["дней"] += 1
    # v1.7.0 (баг ревью 3): ключом был k (название периода) вместо kk
    # (имя метрики) — все пять значений перезаписывали ОДНУ ячейку, и
    # на выходе оставался только счётчик «дней». Квартальные/годовые
    # сводки кормили ИИ мусором вида {"2026-11": 2}. Месячная не страдала.
    return [{kk: (round(v[kk], 1) if kk == "работа_ч" else v[kk])
             for kk in ("работа_ч", "потери_мин", "bash", "git", "дней")}
            | {"период": k} for k, v in sorted(bucket.items())]


def previous_analyses(period, limit=6000):
    """Готовые сводки предыдущих ступеней (для принципа «сводка из сводок»).

    month -> берём нечего; quarter/half -> месячные; year -> месячные
    и квартальные.
    """
    order = {"month": [], "quarter": ["month"],
             "half": ["month"], "year": ["month", "quarter", "half"]}
    texts = []
    for prev in order.get(period, []):
        for path in sorted(glob.glob(
                os.path.join(JOURNAL_DIR, f"сводка-{prev}-*.md"))):
            try:
                with open(path, encoding="utf-8") as f:
                    content = f.read()
            except OSError:
                continue
            # из готовой сводки берём только разбор ИИ: сырые числа у
            # текущего периода свои, дубль не нужен
            m = re.search(r"## Анализ ИИ\s*\n(.+?)(\n## |\Z)",
                          content, re.S)
            if m:
                texts.append(f"[{os.path.basename(path)}]\n"
                             + m.group(1).strip())
    joined = "\n\n".join(texts)
    return joined[:limit] if joined else ""


def summarize(period, days):
    """Сводка периода в файл. Возврат — путь к сводка-<period>-<дата>.md.

    ИИ-разбор (тренды, 3 совета) добавляется только при непустом
    дневном агрегате и живом api_chat; сбой сети оставляет сводку без
    секции «Анализ ИИ». Запись атомарная — читатель не увидит
    половину файла.
    """
    conf = load_conf()
    agg = collect(days)
    out_path = os.path.join(
        JOURNAL_DIR,
        f"сводка-{period}-{today_utc_date().strftime('%Y-%m-%d')}.md")
    L = [f"# Сводка за {period} ({days} дней)\n",
         f"- Дней с вердиктом: {agg['days_with_verdict']} "
         f"(зачёт: {agg['passed']}, провал: {agg['failed']}, "
         f"пропуски: {agg.get('skipped', 0)}"
         + (f", прощено апелляциями: {agg['appeased']}"
            if agg.get("appeased") else "") + ")\n",
         "## Показатели\n",
         "```",
         json.dumps(aggregate(agg["daily"], period), ensure_ascii=False,
                    indent=0),
         "```"]
    # ИИ-анализ трендов: из готовых сводок, а не из сырых чисел
    from judge import api_chat
    prev = previous_analyses(period)
    prompt = (f"Вот показатели ученика за {days} дней "
              f"(агрегат: {'дни' if period == 'month' else 'недели/месяцы'}):"
              f"\n{json.dumps(aggregate(agg['daily'], period), ensure_ascii=False)}"
              + (f"\n\nИ вот готовые разборы предыдущих периодов:\n{prev}"
                 if prev else "")
              + "\n\nДай анализ трендов и 3 совета на следующий период. "
                "Кратко, по-русски.")
    text = api_chat(conf, [
        {"role": "system", "content": "Ты аналитик учебного процесса."},
        {"role": "user", "content": prompt}], max_tokens=2500) \
        if agg["daily"] else None
    if text:
        L.append("\n## Анализ ИИ\n")
        L.append(text.strip())
    # v1.7.0 (ревью 3): атомарная запись — вечерний процесс мог читать
    # сводку наполовину записанной
    save_text(out_path, "\n".join(L) + "\n")
    return out_path


if __name__ == "__main__":
    # CLI: имя периода (month/quarter/half/year) или чистое число дней;
    # нераспознанное — 30 дней
    period = sys.argv[1] if len(sys.argv) > 1 else "month"
    days = PERIODS.get(period, int(period) if period.isdigit() else 30)
    print("Сводка:", summarize(period, days))
