#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Боевой тест учебных ссылок для Хранителя.

Проверяет всю цепочку, по которой проходит учебная страница:
  сайт -> (как расширение) извлечение текста article/main/body
       -> POST на настоящий приёмник receiver.py (127.0.0.1:8787)
       -> SQLite pages.db -> чтение сборщиком отчёта report.collect_pages

Плюс батарея краевых и опасных случаев: дедуп, гигантские запросы,
битый JSON, «SQL-инъекции» в тексте, инкогнито, длинные адреса,
редиректы, 404, PDF, пустые страницы.

Запуск:  python3 tests/test_courses.py — СЕТЕВОЙ боевой суит: тянет
реальные страницы курсов (mooc.fi, cs61a.org, stepik.org,
missing.csail.mit.edu); приёмник 8787 поднимается сам, если порт
свободен. Без интернета проверки доступности честно падают —
это не SKIP; итог — в последней строке вывода.
"""
import json
import os
import socket
import subprocess
import sqlite3
import sys
import time
import urllib.request
import urllib.error
import html.parser

UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 YaBrowser/25.1.0.0 Safari/537.36")
COURSES = [
    ("Хельсинкский курс Python",
     "https://programming-26.mooc.fi/part-3/2-working-with-strings"),
    ("MIT: Missing Semester",
     "https://missing.csail.mit.edu/2026/"),
    ("Беркли CS 61A",
     "https://cs61a.org/fa26/"),
    ("Степик: Поколение Python",
     "https://stepik.org/course/63054/promo"),
]
CORE = os.path.abspath(os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "..", "core"))
TMP = "/tmp/hranitel-courses"
# v1.2.2: изоляция прогона — БД страниц чистится перед запуском,
# иначе повторные прогоны суммируют строки и точные проверки
# (ровно 1 «инъекция», ровно 1 инкогнито) падают
import shutil as _sh
_sh.rmtree(TMP, ignore_errors=True)
os.makedirs(TMP, exist_ok=True)
os.environ["HRANITEL_PAGES_DB"] = os.path.join(TMP, "pages.db")
os.environ["HRANITEL_STATE_DIR"] = os.path.join(TMP, "state")
os.environ["HRANITEL_JOURNAL_DIR"] = os.path.join(TMP, "journal")

PASSED, FAILED, NOTES = [], [], []


def check(name, cond, extra=""):
    if cond:
        PASSED.append(name)
        print(f"  ОК    {name}")
    else:
        FAILED.append(name)
        print(f"  ПАДА  {name}  {extra}")


def note(msg):
    NOTES.append(msg)
    print(f"  ЗАМЕТКА: {msg}")


# ------------------------------------------------- извлечение как в content.js
SKIP_TAGS = {"script", "style", "noscript", "template", "svg", "head",
             "iframe"}
BLOCK_TAGS = {"p", "div", "li", "h1", "h2", "h3", "h4", "h5", "h6",
              "section", "article", "br", "tr", "ul", "ol", "table",
              "blockquote", "pre", "main"}


class Extractor(html.parser.HTMLParser):
    """Приближение innerText: article > main > body, без скриптов."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack = []            # (tag, in_target)
        self.title = ""
        self.in_title = False
        self.capture = []          # [(depth_target, text)]
        self.target_found = None   # 'article' | 'main' | 'body' | None

    def handle_starttag(self, tag, attrs):
        if tag in SKIP_TAGS:
            self.stack.append((tag, False))
            return
        if tag == "title":
            self.in_title = True
        in_target = False
        if self.target_found:
            in_target = self.stack[-1][1] if self.stack else False
        elif tag in ("article", "main", "body"):
            self.target_found = tag
            in_target = True
        self.stack.append((tag, in_target))
        if tag in BLOCK_TAGS and in_target:
            self.capture.append((True, "\n"))

    def handle_endtag(self, tag):
        if tag == "title":
            self.in_title = False
        while self.stack:
            t, in_target = self.stack.pop()
            if t == tag:
                if tag in BLOCK_TAGS and in_target:
                    self.capture.append((True, "\n"))
                break

    def handle_data(self, data):
        if self.in_title:
            self.title += data
        if self.stack and self.stack[-1][1]:
            self.capture.append((True, data))

    def result(self):
        text = "".join(c[1] for c in self.capture)
        lines = [ln.strip() for ln in text.splitlines()]
        text = "\n".join(ln for ln in lines if ln)
        return self.title.strip(), text[:1500]


def extract_like_extension(html_text):
    p = Extractor()
    try:
        p.feed(html_text)
        p.close()
    except Exception:
        pass
    return p.result()


def fetch(url, timeout=25):
    """Как браузер: следуем редиректам, честный User-Agent."""
    req = urllib.request.Request(url, headers={
        "User-Agent": UA,
        "Accept": "text/html,application/xhtml+xml,*/*;q=0.8",
        "Accept-Language": "ru,en;q=0.9"})
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return {"ok": True, "status": r.status, "final_url": r.url,
                    "html": r.read().decode("utf-8", "replace"),
                    "elapsed": round(time.time() - t0, 2)}
    except urllib.error.HTTPError as e:
        return {"ok": False, "status": e.code, "html": e.read().decode(
            "utf-8", "replace"), "elapsed": round(time.time() - t0, 2)}
    except Exception as e:
        return {"ok": False, "status": 0, "error": str(e),
                "html": "", "elapsed": round(time.time() - t0, 2)}


# ------------------------------------------------------------- приёмник
def receiver_alive(port=8787):
    """Живость проверяем настоящим HTTP-запросом (bind-проба врёт из-за
    TIME_WAIT-сокетов после прошлых соединений)."""
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}/log", data=b"{}",
        headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=2) as r:
            return True
    except urllib.error.HTTPError:
        return True          # любой HTTP-ответ = слушает
    except Exception:
        return False


def post_page(payload, timeout=10):
    body = payload if isinstance(payload, bytes) else \
        json.dumps(payload, ensure_ascii=False).encode()
    if isinstance(payload, str):        # сырое тело для битого JSON
        body = payload.encode()
    req = urllib.request.Request("http://127.0.0.1:8787/log", data=body,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code
    except Exception:
        return 0


def main():
    print("=" * 72)
    print("БОЕВОЙ ТЕСТ УЧЕБНЫХ ССЫЛОК")
    print("=" * 72)

    # --- 1. доступность и извлечение --------------------------------------
    print("\n[1] Доступность и извлечение текста (как в расширении)")
    pages = []
    for name, url in COURSES:
        r = fetch(url)
        check(f"{name}: доступен", r["ok"] and r["status"] == 200,
              f"статус {r['status']} {r.get('error', '')}")
        if not r["ok"]:
            continue
        title, text = extract_like_extension(r["html"])
        info = {"name": name, "url": url, "final": r.get("final_url"),
                "status": r["status"], "size": len(r["html"]),
                "title": title, "text": text}
        pages.append(info)
        print(f"    {name}: {len(r['html'])} байт HTML -> "
              f"{len(text)} символов текста; заголовок: {title[:70]}")
        if url.rstrip("/") != r.get("final_url", url).rstrip("/"):
            note(f"{name}: адрес меняется при переходе ({url} -> "
                 f"{r['final_url']}) — расширение запишет итоговый адрес")
        if len(text) < 200:
            note(f"{name}: текста всего {len(text)} символов — возможно, "
                 f"страница рисуется скриптами после загрузки (SPA); "
                 f"расширение может захватить пустой текст")
        pages[-1]["html"] = None
        with open(os.path.join(TMP, "page_%d.html" % len(pages)), "w",
                  encoding="utf-8") as f:
            f.write(r["html"])

    # Ключевые слова курса должны попадать в первые 1500 символов
    keywords = {
        "Хельсинкский курс Python": ["string", "строк"],
        "MIT: Missing Semester": ["shell", "командн", "инструмент", "lecture"],
        "Беркли CS 61A": ["61a", "cs", "python", "программ"],
        "Степик: Поколение Python": ["python", "курс", "поколение"],
    }
    for p in pages:
        kws = [k for k in keywords.get(p["name"], [])
               if k in p["text"].lower()]
        check(f"{p['name']}: текст узнаваем ({', '.join(kws) or '—'})",
              len(kws) > 0, p["text"][:120].replace("\n", " "))

    # --- 2. приёмник: полная цепочка --------------------------------------
    print("\n[2] Приёмник: расширение -> receiver.py -> SQLite -> отчёт")
    recv = None
    if receiver_alive():
        note("на 8787 уже отвечает живой приёмник — использую его")
    else:
        env = dict(os.environ)
        recv = subprocess.Popen(
            [sys.executable, os.path.join(CORE, "receiver.py")],
            env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(60):
            if receiver_alive():
                break
            if recv.poll() is not None:
                break
            time.sleep(0.25)
    check("приёмник поднялся на 8787", receiver_alive())
    rc = 1
    try:
        rc = _receiver_section(pages, rows_hint=len(pages))
    finally:
        if recv:
            recv.terminate()
            recv.wait()
    return rc


def _receiver_section(pages, rows_hint=0):
    global PASSED, FAILED, NOTES

    for p in pages:
        code = post_page({"url": p["final"] or p["url"], "title": p["title"],
                          "text": p["text"], "ts": "2026-11-28T10:00:00"})
        check(f"приёмник принял: {p['name']}", code == 200, f"код {code}")

    # дедуп: тот же адрес в течение 10 минут
    p0 = pages[0]
    code = post_page({"url": p0["final"] or p0["url"],
                      "title": p0["title"], "text": p0["text"]})
    check("дедуп: повторный адрес отвергнут (208)", code == 208, f"код {code}")

    # инкогнито
    code = post_page({"url": "https://stepik.org/lesson/999999/step/1",
                      "title": "Приватный урок", "text": "текст урока",
                      "incognito": True})
    check("инкогнито-страница принята (помечена)", code == 200, f"код {code}")

    # --- 3. краевые и опасные случаи --------------------------------------
    print("\n[3] Краевые и опасные случаи")
    # битый JSON
    code = post_page("{не json вообще", )
    check("битый JSON -> 400", code == 400, f"код {code}")
    # нет url
    code = post_page({"title": "без адреса", "text": "x"})
    check("запись без адреса -> 400", code == 400, f"код {code}")
    # «SQL-инъекция» в тексте
    code = post_page({"url": "https://x.example/inj",
                      "title": "t", "text": "'); DROP TABLE pages;--"})
    check("SQL-инъекция в тексте безопасно записана", code == 200,
          f"код {code}")
    # гигантский, но допустимый текст (~2 МБ байтами) — обрезывается до 1500
    code = post_page({"url": "https://x.example/big", "title": "t",
                      "text": "A" * (2 * 1024 * 1024)})
    check("текст 2 МБ принят и обрезан", code == 200, f"код {code}")
    # тело больше 3 МБ — вежливый отказ без обрыва соединения
    code = post_page({"url": "https://x.example/too-big", "title": "t",
                      "text": "Б" * (4 * 1024 * 1024)})
    check("тело больше 3 МБ -> 413 (без обрыва)", code == 413, f"код {code}")
    # длинный адрес
    code = post_page({"url": "https://x.example/" + "a" * 3000,
                      "title": "t", "text": "x"})
    check("адрес 3000 символов принят (обрежется)", code in (200, 208),
          f"код {code}")
    # пустой текст
    code = post_page({"url": "https://x.example/empty", "title": "Пусто",
                      "text": ""})
    check("пустой текст принят", code == 200, f"код {code}")
    # левый путь
    code = post_page({"url": "https://x.example/w", "title": "t", "text": "x"})
    try:
        req = urllib.request.Request("http://127.0.0.1:8787/other",
                                     data=b"{}", method="POST",
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=5) as r:
            other = r.status
    except urllib.error.HTTPError as e:
        other = e.code
    except Exception:
        other = 0
    check("левый путь -> 404", other == 404, f"код {other}")

    # 404-страница курса: журнал всё равно пишется
    r = fetch("https://programming-26.mooc.fi/part-99/netakoy-stranitsy")
    check("несуществующая страница курса: сайт отвечает (не вешает систему)",
          r["status"] in (200, 404), f"статус {r['status']}")
    if r["status"] == 404:
        t404, x404 = extract_like_extension(r["html"])
        code = post_page({"url": "https://programming-26.mooc.fi/part-99/"
                                "netakoy-stranitsy", "title": t404,
                          "text": x404})
        check("404-страница записана в журнал (факт перехода)", code == 200,
              f"код {code}")

    # PDF (у cs61a лабы в PDF)
    r = fetch("https://cs61a.org/")
    pdf_link = ""
    if r["ok"]:
        import re
        m = re.search(r'href="([^"]+\.pdf)"', r["html"])
        if m:
            pdf_link = m.group(1)
    if pdf_link:
        if pdf_link.startswith("/"):
            pdf_link = "https://cs61a.org" + pdf_link
        note(f"на cs61a.org есть PDF: {pdf_link} — расширение запишет адрес "
             f"и заголовок, но текста PDF-просмотрщик не отдаст (в журнале "
             f"появится факт работы с PDF)")
    else:
        note("PDF на главной cs61a.org не найден — проверка пропущена")

    # --- 4. чтение сборщиком отчёта --------------------------------------
    print("\n[4] Чтение из отчёта дня (report.collect_pages)")
    sys.path.insert(0, CORE)
    import report
    rows = report.collect_pages(time.strftime("%Y-%m-%d"))
    check("страницы читаются из базы", len(rows) >= len(pages),
          f"{len(rows)} строк")
    doms = {r0["url"].split("/")[2] for r0 in rows if "://" in r0["url"]}
    print("    домены в журнале дня:", ", ".join(sorted(doms)))
    for want in ("programming-26.mooc.fi", "cs61a.org", "stepik.org",
                 "missing.csail.mit.edu"):
        check(f"домен {want} попал в отчёт дня",
              any(want in (r0["url"] or "") for r0 in rows))
    inj = [r0 for r0 in rows if "DROP TABLE" in (r0["text"] or "")]
    check("«инъекция» лежит в базе как обычный текст",
          len(inj) == 1 and len(inj[0]["text"]) <= 1500)
    big = [r0 for r0 in rows if r0["url"].startswith("https://x.example/big")]
    check("гигантский текст обрезан до 1500",
          len(big) == 1 and len(big[0]["text"]) <= 1500)
    inc = [r0 for r0 in rows if "privat" in (r0["url"] or "") or
           "step" in (r0["url"] or "")]
    # инкогнито помечен в базе?
    con = sqlite3.connect(os.environ["HRANITEL_PAGES_DB"])
    inc_rows = con.execute("SELECT url, incognito FROM pages "
                           "WHERE incognito=1").fetchall()
    con.close()
    check("инкогнито помечен флагом в базе", len(inc_rows) == 1,
          str(inc_rows))

    # --- 5. объёмы за год ------------------------------------------------
    print("\n[5] Оценка объёмов")
    con = sqlite3.connect(os.environ["HRANITEL_PAGES_DB"])
    n = con.execute("SELECT COUNT(*) FROM pages").fetchone()[0]
    avg_row = con.execute("SELECT AVG(LENGTH(url)+LENGTH(title)+"
                          "LENGTH(text)) FROM pages").fetchone()[0] or 0
    con.close()
    if n:
        per_page_kb = avg_row / 1024
        year_mb = per_page_kb * 60 * 365 / 1024
        print(f"    записей: {n}, средняя строка ~{per_page_kb:.1f} КБ")
        print(f"    оценка за год при 60 страницах/день: ~{year_mb:.0f} МБ")
        if year_mb > 100:
            note(f"оценка {year_mb:.0f} МБ превышает план 40-100 МБ — "
                 f"нужно ужать дедуп или длину текста")
        else:
            note("объём за год укладывается в план 40-100 МБ")

    print("\n" + "=" * 72)
    print(f"Пройдено: {len(PASSED)}   Падений: {len(FAILED)}   "
          f"Заметок: {len(NOTES)}")
    if FAILED:
        print("ПАДЕНИЯ:", "; ".join(FAILED))
    if NOTES:
        print("ЗАМЕТКИ:")
        for n_ in NOTES:
            print("  -", n_)
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
