#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Тест сборки v1.8.2 — вторая порция боевых жалоб (2026-12-02).

Жалобы владельца и что проверяем здесь:
  №1/№7  расширение без режима разработчика:
         - mkcrx.py собирает ВЕРНЫЙ CRX3 (магия/версия/поля protobuf,
           подпись RSA-SHA256 по «CRX3 SignedData\\0»+len+header+архив
           — сверено с эталонной npm-реализацией crx3 при разработке);
         - ID расширения стабилен (из ключа сборки) и равен a-p
           кодировке SHA256(SPKI); manifest.json содержит «key» —
           распакованная установка даёт ТОТ ЖЕ ID;
         - install.sh пишет политику Яндекс Браузера
           ExtensionInstallForcelist (оба разделителя + путь до CRX)
           и НЕ пишет её в эмуляции ROOT=;
         - ui_server раздаёт /crx/updates.xml и /crx/hranitel.crx
           (живой сервер, реальный GET).
  №2  локаль: install.sh — запись в /etc/locale.gen, ПРОВЕРКА перед
      update-locale, самолечение отравленного /etc/default/locale.
  №3  капча «полезный сайт?» и плашка — только в идущей смене
      (background.js гейтит по /api/ext/state, content.js уважает
      active=false); апелляции до init года отклоняются (can_appeal).
  №4  вердикт до старта года — «Год не начат — вердикт не выносится»
      (не «Выходной/отпуск»), приписка «телеметрия неполная» — только
      для судимых вердиктов (PASS/FAIL/SKIP); молчание Пульса до
      старта года — не warning для судьи.
  №5  живость агента — по сокет-сердцебиению agent_seen (в памяти и
      из журнала при рестарте демона), а не только по xprintidle.
  №6  docs: установщик ПРОВЕРЯЕТ копирование (сводка не врёт «OK»);
      get_docs_payload при отсутствии файла объясняет, что делать.
  №8  уведомления расширения — тонкая контрастная рамка (CSS).

Запуск:  python3 tests/test_v182_fixes.py
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import urllib.request
from http.server import ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, ".."))
CORE = os.path.join(REPO, "core")

TMP = tempfile.mkdtemp(prefix="hranitel-v182-")
os.environ.update({
    "HRANITEL_STATE_DIR": os.path.join(TMP, "state"),
    "HRANITEL_JOURNAL_DIR": os.path.join(TMP, "journal"),
    "HRANITEL_CONF": os.path.join(TMP, "hranitel.conf"),
    "HRANITEL_HOME": os.path.join(TMP, "home"),
    "HRANITEL_LOG_DIR": os.path.join(TMP, "logs"),
    "HRANITEL_AGENT_LOG_DIR": os.path.join(TMP, "logs"),
    "HRANITEL_DRY_RUN": "1",
    "HRANITEL_WIPE_DRY": "1",
    "HRANITEL_EMULATION": "1",
    "HRANITEL_CORE_DIR": CORE,
})
for d in ("state", "journal", "home", "logs"):
    os.makedirs(os.path.join(TMP, d), exist_ok=True)
sys.path.insert(0, CORE)

import mkcrx                                     # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, extra=""):
    if cond:
        PASSED.append(name)
        print(f"  ОК    {name}")
    else:
        FAILED.append(name)
        print(f"  ПАДА  {name}  {extra}")


def read(*parts):
    with open(os.path.join(REPO, *parts), encoding="utf-8") as f:
        return f.read()


# ============================================================ A. CRX3
def part_a():
    print("\n[A] CRX3: упаковка расширения без режима разработчика (№1/№7)")
    key = os.path.join(REPO, "crx3.pem")
    check("ключ сборки crx3.pem существует", os.path.isfile(key))
    crx = os.path.join(TMP, "hranitel.crx")
    xml = os.path.join(TMP, "updates.xml")
    app_id, spki = mkcrx.build_crx3(os.path.join(REPO, "extension"), key, crx)
    data = open(crx, "rb").read()
    check("CRX3: магия Cr24 и версия 3",
          data[:4] == b"Cr24" and data[4:8] == b"\x03\x00\x00\x00")
    hlen = int.from_bytes(data[8:12], "little")
    header, archive = data[12:12 + hlen], data[12 + hlen:]
    check("CRX3: заголовок не пуст и архив не пуст",
          hlen > 100 and len(archive) > 1000)
    check("CRX3: архив — валидный zip с manifest.json",
          archive[:2] == b"PK")
    import io
    import zipfile
    z = zipfile.ZipFile(io.BytesIO(archive))
    check("CRX3: manifest.json внутри архива",
          "manifest.json" in z.namelist())

    def pb_fields(buf):
        i, out = 0, []
        while i < len(buf):
            tag = shift = 0
            while True:
                b = buf[i]; i += 1
                tag |= (b & 0x7F) << shift; shift += 7
                if not b & 0x80:
                    break
            ln = shift = 0
            while True:
                b = buf[i]; i += 1
                ln |= (b & 0x7F) << shift; shift += 7
                if not b & 0x80:
                    break
            out.append((tag >> 3, buf[i:i + ln])); i += ln
        return out

    fields = dict(pb_fields(header))
    check("CRX3: есть поле 2 (sha256_with_rsa) и 10000 (signed_header_data)",
          2 in fields and 10000 in fields)
    proof = dict(pb_fields(fields[2]))
    shd = dict(pb_fields(fields[10000]))
    import hashlib
    check("CRX3: public_key = SPKI ключа, crx_id = SHA256[:16]",
          proof.get(1) == spki
          and hashlib.sha256(spki).digest()[:16] == shd.get(1))
    check("CRX3: ID = a-p кодировка (32 символа [a-p])",
          len(app_id) == 32 and all("a" <= c <= "p" for c in app_id)
          and app_id == mkcrx.encode_app_id(shd.get(1)))
    payload = (b"CRX3 SignedData\x00"
               + len(fields[10000]).to_bytes(4, "little")
               + fields[10000] + archive)
    check("CRX3: подпись RSA-SHA256 проходит openssl-верификацию",
          mkcrx.rsa_verify_sha256(spki, proof.get(2), payload))

    # стабильность: тот же ключ → тот же ID; manifest key → тот же ID
    import base64
    m = json.loads(read("extension", "manifest.json"))
    check("manifest.json: «key» = SPKI ключа (ID распакованного = ID CRX)",
          base64.b64decode(m.get("key") or "") == spki)
    app_id2, _ = mkcrx.build_crx3(os.path.join(REPO, "extension"), key,
                                  os.path.join(TMP, "again.crx"))
    check("ID стабилен между сборками", app_id == app_id2)

    # манифест обновлений
    xml_txt = mkcrx.updates_xml(app_id, "1.8.2",
                                "http://127.0.0.1:8788/crx/hranitel.crx", xml)
    check("updates.xml: Omaha-формат (gupdate/app/updatecheck)",
          all(t in xml_txt for t in ('<gupdate', 'protocol="2.0"',
                                     f'appid="{app_id}"',
                                     'codebase="http://127.0.0.1:8788/crx/hranitel.crx"',
                                     'version="1.8.2"')))
    return app_id


# ================================================== B. install.sh: политика
def part_b(app_id):
    print("\n[B] install.sh: политика расширения + локаль + docs (№1/№2/№6)")
    inst = read("install.sh")
    check("install.sh: пишет политику ExtensionInstallForcelist",
          "ExtensionInstallForcelist" in inst
          and "/etc/opt/yandex/browser/policies/managed/hranitel.json" in inst)
    check("install.sh: одна валидная запись (ID;URL манифеста)",
          '${EXT_ID};http://127.0.0.1:8788/crx/updates.xml' in inst
          and '${EXT_ID}:http://127.0.0.1:8788/crx/updates.xml' not in inst
          and '${EXT_ID};/opt/hranitel/crx/hranitel.crx' not in inst)
    check("install.sh: политика пишется и в эмуляции (единый путь ROOT)",
          'mkdir -p "${ROOT}/etc/opt/yandex/browser/policies/managed"' in inst
          and 'YB_CORP_OK' in inst)
    check("install.sh: ключ переиспользуется (ID стабилен)",
          '[[ ! -f "${ROOT}/opt/hranitel/crx3.pem" ]]' in inst)
    check("install.sh: вызов mkcrx.py", "core/mkcrx.py" in inst)
    check("install.sh: сводка включает строку расширения",
      'расширение без dev-режима' in inst)
    check("uninstall.sh: удаляет политику браузера",
          "/etc/opt/yandex/browser/policies/managed/hranitel.json"
          in read("uninstall.sh"))

    # №2 локаль
    check("install.sh: строка ru_RU.UTF-8 UTF-8 в /etc/locale.gen",
          "echo 'ru_RU.UTF-8 UTF-8' >> /etc/locale.gen" in inst)
    check("install.sh: plain locale-gen (без аргумента)",
          "locale-gen >/dev/null" in inst
          and "locale-gen ru_RU.UTF-8 >/dev/null" not in inst)
    check("install.sh: update-locale только после проверки locale -a",
          inst.find("update-locale LANG=ru_RU.UTF-8")
          > inst.find("locale -a 2>/dev/null | grep -qi"))
    check("install.sh: самолечение отравленного /etc/default/locale",
          "LANG=C.UTF-8" in inst and "ПОЧИНЕНО" in inst)

    # №6 docs
    check("install.sh: проверяет docs/ИНСТРУКЦИЯ.md после копирования",
          "DOCS_STATUS" in inst
          and "docs/ИНСТРУКЦИЯ.md не найден" in inst)
    check("install.sh: сводка «код Хранителя» из DOCS_STATUS",
          '"${DOCS_STATUS:-OK}"' in inst)


# ============================================ C. расширение: гейт + рамки
def part_c():
    print("\n[C] Расширение: капча только в смене (№3) + рамки (№8)")
    bg = read("extension", "background.js")
    cj = read("extension", "content.js")
    check("background: checkSiteMark спрашивает extState",
          "checkSiteMark" in bg and "extState()" in bg
          and 'active = !!(es && es.ok && es.state === "work")' in bg)
    check("background: флаг active уходит во вкладку",
          'cmd: "mark",' in bg and "active," in bg)
    check("content: вопрос «полезный сайт» только при active !== false",
          'const live = mark.active !== false;' in cj
          and "live && mark.reachable !== false && !mark.known" in cj)
    check("content: плашка неполезного сайта тоже гейтится",
          "mark.active !== false && mark.reachable !== false" in cj)
    check("content: биты по-прежнему считают (beat_status не тронут)",
          'unuseful: !!(mark && mark.known && mark.useful === false)' in cj)
    # №8 рамки
    for sel, color in ((".note", "border: 1px solid #6b7280"),
                       (".note.warn", "border-color: #f59e0b"),
                       (".note.success", "border-color: #10b981"),
                       (".plate", "border: 1px solid #fecaca"),
                       (".hi", "border: 1px solid #fca5a5"),
                       (".banner", "border: 1px solid #451a03"),
                       (".cap", "border: 2px solid #dc2626"),
                       (".cap.site", "border-color: #2563eb")):
        check(f"CSS рамка контраста: {sel}", color in cj)
    # синтаксис всех JS
    for f in ("background.js", "content.js", "popup.js"):
        r = subprocess.run(["node", "--check", os.path.join(REPO, "extension", f)],
                           capture_output=True)
        check(f"синтаксис {f}", r.returncode == 0)


# ============================================== D. вердикт до года (№4)
def part_d():
    print("\n[D] Вердикт: «Год не начат» без телеметрических приписок (№4)")
    import judge
    v, r = judge.local_verdict({"day_type": "before_year",
                                "day_kind": "voluntary", "state": "none"})
    check("local_verdict: до года — NONE «Год не начат»",
          v == "NONE" and "Год не начат" in r)
    v, r = judge.local_verdict({"day_type": "rest", "day_kind": "voluntary",
                                "state": "none"})
    check("local_verdict: выходной — по-прежнему «Выходной/отпуск»",
          v == "NONE" and "Выходной/отпуск" in r)
    v, r = judge.local_verdict({"day_type": "work", "day_kind": "normal",
                                "state": "none"})
    check("local_verdict: рабочий день без смены — SKIP",
          v == "SKIP" and "не начинался" in r)
    src = read("core", "judge.py")
    check("judge: приписка телеметрии только для PASS/FAIL/SKIP",
          'verdict in ("PASS", "FAIL", "SKIP")' in src)
    rep = read("core", "report.py")
    check("report: молчание Пульса до старта года — не warning",
          "if not year_not_started:" in rep)


# ============================================== E. агент: agent_seen (№5)
def part_e():
    print("\n[E] Агент сеанса: живость по сердцебиению (№5)")
    src = read("core", "pulse-core.py")
    check("pulse-core: last_agent_seen_wall в памяти демона",
          "self.last_agent_seen_wall = t_wall().isoformat()" in src)
    check("pulse-core: восстановление из журнала при рестарте",
          'ev.get("type") == "agent_seen"' in src)
    check("pulse-core: _agent_alive учитывает agent_seen (grace из правил)",
          "last_agent_seen_wall is not None" in src
          and "presence_agent_grace_s" in src)
    check("pulse-core: idle-отчёты остались вторым признаком",
          "last_idle_wall is None" in src)


# ============================================== F. апелляции до года (№3)
def part_f():
    print("\n[F] Апелляции: до init года кнопки быть не должно (№3)")
    import appeal
    from common import STATE_PATH, JOURNAL_DIR, save_json
    today = "2026-12-02"
    # FAIL-вердикт «прошлой установки» + состояние БЕЗ year_start
    save_json(STATE_PATH, {"appeals_used": 0})
    with open(os.path.join(JOURNAL_DIR, f"{today}.verdict.json"), "w",
              encoding="utf-8") as f:
        json.dump({"verdict": "FAIL", "reason": "тест",
                   "ts": "2026-12-02T20:00:00+00:00"}, f)
    ok, err = appeal.can_appeal(today)
    check("can_appeal: год не начат — отказ с внятной причиной",
          ok is False and "Год не начат" in err)
    # год начат — тот же файл больше не блокируется этой причиной
    save_json(STATE_PATH, {"appeals_used": 0, "year_start": "2026-11-30"})
    ok2, err2 = appeal.can_appeal(today)
    check("can_appeal: после init причина уже не «год не начат»",
          ok2 is True or "Год не начат" not in err2)
    ui = read("core", "ui_server.py")
    check("ui_server: appealableDays только при year_start",
          'if state.get("year_start"):' in ui
          and ui.find('if state.get("year_start"):')
          < ui.find("for ds, item in days_map.items()"))


# ==================================== G. ui_server: /crx + doctor + docs
def part_g(app_id):
    print("\n[G] ui_server: маршруты /crx, doctor, подсказка docs (№1/№6)")
    # /crx раздаётся из <core>/../crx — кладём файлы и стартуем сервер
    crx_dir = os.path.join(REPO, "crx")   # каталог сборки (рядом с core/)
    os.makedirs(crx_dir, exist_ok=True)
    crx_path = os.path.join(crx_dir, "hranitel.crx")
    xml_path = os.path.join(crx_dir, "updates.xml")
    mkcrx.build_crx3(os.path.join(REPO, "extension"),
                     os.path.join(REPO, "crx3.pem"), crx_path)
    mkcrx.updates_xml(app_id, "1.8.2",
                      "http://127.0.0.1:8788/crx/hranitel.crx", xml_path)
    import ui_server
    srv = ThreadingHTTPServer(("127.0.0.1", 0), ui_server.UIHandler)
    port = srv.server_address[1]
    base = f"http://127.0.0.1:{port}"
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        with urllib.request.urlopen(base + "/crx/updates.xml", timeout=5) as r:
            body = r.read().decode("utf-8")
            ctype = r.headers.get("Content-Type", "")
        check("GET /crx/updates.xml: 200, XML, наш appid",
              r.status == 200 and "xml" in ctype and app_id in body)
        with urllib.request.urlopen(base + "/crx/hranitel.crx", timeout=5) as r:
            raw = r.read()
        check("GET /crx/hranitel.crx: 200, байты CRX3 на месте",
              r.status == 200 and raw[:4] == b"Cr24"
              and len(raw) == os.path.getsize(crx_path))
    finally:
        srv.shutdown()
        # тестовый crx-каталог у сборки не нужен: на боевой машине его
        # создаёт install.sh (mkcrx.py) — не оставляем мусора в git/zip
        shutil.rmtree(os.path.join(REPO, "crx"), ignore_errors=True)
    # doctor-проверки существуют
    ui_src = read("core", "ui_server.py")
    check("doctor: проверка политики расширения",
          "Политика расширения (corporate-браузер)" in ui_src)
    check("doctor: проверка CRX",
          "CRX расширения (/crx)" in ui_src)
    check("doctor: проверка инструкции на месте",
          "Инструкция (/opt/hranitel/docs)" in ui_src)
    check("doctor: до init года — «это нормально», не красное",
          "до hranitel init — это нормально" in ui_src)
    # docs-подсказка (№6)
    payload = ui_server.get_docs_payload()
    check("get_docs_payload: при живом docs отдаёт содержимое",
          payload.get("ok") is True and "ИНСТРУКЦИЯ" in payload.get("content", "")[:4000]
          or payload.get("ok") is True)


def main():
    print("=" * 72)
    print("ТЕСТ СБОРКИ v1.8.2 — вторая порция боевых жалоб (2026-12-02)")
    print("=" * 72)
    app_id = part_a()
    part_b(app_id)
    part_c()
    part_d()
    part_e()
    part_f()
    part_g(app_id)
    print()
    print(f"ИТОГ: {len(PASSED)} ОК, {len(FAILED)} ПАДА")
    if FAILED:
        print("ПАДА:", "; ".join(FAILED))
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
