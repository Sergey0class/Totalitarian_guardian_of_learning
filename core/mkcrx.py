#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Упаковка расширения в CRX3 + манифест обновлений (v1.8.2).

Зачем: Яндекс Браузер (основа Chromium) не включает распакованные
расширения без «режима разработчика» — а включать его ученику нельзя
(жалоба владельца 2026-12-02 №1/№7: «браузер просит режим
разработчика»). Корпоративное решение — принудительная установка
расширения политикой ExtensionInstallForcelist из нашего локального
сервера (127.0.0.1:8788): ставится молча, без режима разработчика,
отключить/удалить ученик не может.

Формат CRX3 (components/crx_file/crx3.proto Chromium):
  [4]  магия "Cr24"
  [4]  версия формата = 3 (uint32 LE)
  [4]  N — длина заголовка (uint32 LE)
  [N]  protobuf CrxFileHeader:
         field 2  sha256_with_rsa (AsymmetricKeyProof):
                    1: public_key  — DER SubjectPublicKeyInfo
                    2: signature   — RSA-SHA256 (PKCS#1 v1.5) поверх
                       "CRX3 SignedData\\0" + uint32LE(len(signed_header_data))
                       + signed_header_data + ВЕСЬ zip-архив
         field 10000 signed_header_data — protobuf SignedData{crx_id}
  [M]  zip-архив расширения

  crx_id = первые 16 байт SHA256(public_key DER); в подписываемых
  данных — сырые 16 байт; в манифесте обновлений и политике — те же
  байты, закодированные как 32 символа [a-p] (ниббл → буква).

Ключ: один и тот же во всех установках (лежит в сборке рядом с
install.sh, при установке — /opt/hranitel/crx3.pem) — ID расширения
стабилен между переустановками, обновления встают на место.

Использование:
  python3 mkcrx.py <каталог_расширения> <ключ.pem> <out.crx>
                   <out_updates.xml> <url_crx>

Никаких зависимостей кроме python3-stdlib и openssl (есть в любой
Debian/Ubuntu/WSL). Выход: файлы + печать ID.

Ключевые структуры:
  _varint/_pb_bytes — минимальный protobuf-кодировщик (wire-формат
  вручную, без зависимостей);
  crx_id = SHA256(SPKI DER)[:16] — СТАБИЛЬНЫЙ ID расширения: тот же
  ID вшит в политику ExtensionInstallForcelist и в updates.xml,
  поэтому ключ crx3.pem менять НЕЛЬЗЯ: другой ключ → другой ID →
  политика и обновления перестанут совпадать с пакетом;
  zip_extension — детерминированный zip: все времена 1980-01-01,
  manifest.json первым — сборка побайтово воспроизводима.

Инварианты:
  - подпись RSA-SHA256 (PKCS#1 v1.5) поверх «CRX3 SignedData»,
    нулевого байта, LE-длины signed_header_data, самого SHD и zip;
  - заголовок CrxFileHeader: поле 2 — AsymmetricKeyProof (1 — SPKI,
    2 — подпись), поле 10000 — SignedData{crx_id};
  - encode_app_id: 16 байт → 32 символа [a-p] (ниббл → буква).
"""
import base64
import hashlib
import os
import subprocess
import sys
import zipfile


# --------------------------------------------------------------- protobuf
def _varint(n):
    """Неотрицательное целое → varint: 7 бит на байт, старший бит =
    «есть продолжение»."""
    out = bytearray()
    while True:
        b = n & 0x7F
        n >>= 7
        if n:
            out.append(b | 0x80)
        else:
            out.append(b)
            return bytes(out)


def _pb_bytes(field_no, payload):
    """Поле protobuf типа bytes/message: tag + varint длины + данные."""
    return _varint((field_no << 3) | 2) + _varint(len(payload)) + payload


def crx_id_from_spki(spki_der):
    """16 сырых байт ID из DER SubjectPublicKeyInfo."""
    return hashlib.sha256(spki_der).digest()[:16]


def encode_app_id(raw16):
    """ID строкой [a-p] (32 символа) — для XML и политики.

    Хром кодирует 16 байт как hex-нибблы и каждую цифру 0..f
    сдвигает в буквы a..p (base16 с алфавитом a-p).
    """
    return "".join(chr(ord("a") + int(c, 16)) for c in raw16.hex())


def signed_header_data(crx_id_raw):
    """protobuf SignedData{crx_id: <16 байт>}."""
    return _pb_bytes(1, crx_id_raw)


def _openssl(args, data=None):
    """Вызвать openssl (data на stdin); ненулевой код — RuntimeError
    с хвостом stderr."""
    p = subprocess.run(["openssl"] + args, input=data,
                       capture_output=True)
    if p.returncode != 0:
        raise RuntimeError("openssl " + " ".join(args[:2]) + ": "
                           + p.stderr.decode(errors="replace")[:200])
    return p.stdout


def load_key_spki(key_pem_path):
    """DER SubjectPublicKeyInfo закрытого ключа."""
    return _openssl(["rsa", "-in", key_pem_path,
                     "-pubout", "-outform", "DER"])


def rsa_sign_sha256(key_pem_path, payload):
    """Подпись RSA-SHA256 (PKCS#1 v1.5) закрытым ключом поверх payload."""
    return _openssl(["dgst", "-sha256", "-sign", key_pem_path], payload)


def rsa_verify_sha256(spki_der, signature, payload):
    """Проверка подписи (используется тестами и doctor-самопроверкой)."""
    import tempfile
    with tempfile.NamedTemporaryFile(suffix=".der", delete=False) as f:
        f.write(spki_der)
        pub = f.name
    try:
        p = subprocess.run(
            ["openssl", "dgst", "-sha256", "-verify", pub,
             "-signature", "/dev/stdin"],
            input=signature, capture_output=True)
        # /dev/stdin для подписи ненадёжен повсюду — подпишем файлом
        if p.returncode != 0:
            with tempfile.NamedTemporaryFile(suffix=".sig", delete=False) as sf:
                sf.write(signature)
                sig = sf.name
            try:
                p = subprocess.run(
                    ["openssl", "dgst", "-sha256", "-verify", pub,
                     "-signature", sig],
                    input=payload, capture_output=True)
            finally:
                os.unlink(sig)
        return p.returncode == 0 and b"Verified OK" in p.stdout
    finally:
        os.unlink(pub)


# --------------------------------------------------------------- упаковка
def zip_extension(ext_dir, out_path):
    """Детерминированный zip: фиксированные времена, архив сначала."""
    if os.path.exists(out_path):
        os.unlink(out_path)
    entries = []
    for dp, dns, fns in os.walk(ext_dir):
        dns.sort()
        for fn in sorted(fns):
            full = os.path.join(dp, fn)
            rel = os.path.relpath(full, ext_dir)
            entries.append((full, rel))
    with zipfile.ZipFile(out_path, "w", zipfile.ZIP_DEFLATED) as zf:
        # манифест первым — так делает магазин и crx3-упаковщики
        entries.sort(key=lambda e: (e[1] != "manifest.json", e[1]))
        for full, rel in entries:
            zi = zipfile.ZipInfo(rel, date_time=(1980, 1, 1, 0, 0, 0))
            zi.compress_type = zipfile.ZIP_DEFLATED
            zi.external_attr = 0o644 << 16
            with open(full, "rb") as f:
                zf.writestr(zi, f.read())
    return entries


def build_crx3(ext_dir, key_pem, out_crx):
    """Собрать CRX3. Возвращает (id_str, spki_der)."""
    spki = load_key_spki(key_pem)
    # ID = SHA256(SPKI)[:16]: СТАБИЛЬНЫЙ, пока жив ключ crx3.pem —
    # ID уже вшит в политику браузера, ключ менять НЕЛЬЗЯ
    crx_id_raw = crx_id_from_spki(spki)
    shd = signed_header_data(crx_id_raw)

    zip_path = out_crx + ".tmpzip"
    zip_extension(ext_dir, zip_path)
    with open(zip_path, "rb") as f:
        archive = f.read()
    os.unlink(zip_path)

    # подписываемые данные: префикс «CRX3 SignedData», нулевой байт,
    # длина SHD (LE), сам SHD и весь zip-архив — так требует формат CRX3
    payload = (b"CRX3 SignedData\x00"
               + len(shd).to_bytes(4, "little")
               + shd + archive)
    signature = rsa_sign_sha256(key_pem, payload)

    # AsymmetricKeyProof (protobuf): поле 1 — SPKI, поле 2 — подпись
    proof = _pb_bytes(1, spki) + _pb_bytes(2, signature)
    # CrxFileHeader: поле 2 — proof, поле 10000 — signed_header_data
    header = _pb_bytes(2, proof) + _pb_bytes(10000, shd)

    # контейнер CRX3: магия Cr24, версия 3 (LE), длина заголовка (LE),
    # protobuf-заголовок, затем весь zip-архив
    with open(out_crx, "wb") as f:
        f.write(b"Cr24")
        f.write((3).to_bytes(4, "little"))
        f.write(len(header).to_bytes(4, "little"))
        f.write(header)
        f.write(archive)
    return encode_app_id(crx_id_raw), spki


def updates_xml(app_id, version, crx_url, out_xml):
    """Omaha update manifest (формат developer.chrome.com/linux_hosting)."""
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<gupdate xmlns="http://www.google.com/update2/response"'
        ' protocol="2.0">\n'
        f'  <app appid="{app_id}">\n'
        f'    <updatecheck codebase="{crx_url}" version="{version}"'
        ' prodversionmin="64.0.3242" />\n'
        "  </app>\n"
        "</gupdate>\n")
    with open(out_xml, "w", encoding="utf-8") as f:
        f.write(xml)
    return xml


def extension_version(ext_dir):
    """Версия расширения из его manifest.json (для updatecheck)."""
    import json
    with open(os.path.join(ext_dir, "manifest.json"),
              encoding="utf-8") as f:
        return str(json.load(f).get("version", "1.0"))


def main(argv):
    """CLI: собрать CRX3 и updates.xml, напечатать ID расширения."""
    if len(argv) < 5:
        print("Использование: mkcrx.py <каталог_расширения> <ключ.pem> "
              "<out.crx> <out_updates.xml> <url_crx>")
        return 2
    ext_dir, key_pem, out_crx, out_xml, crx_url = argv[1:6]
    app_id, _spki = build_crx3(ext_dir, key_pem, out_crx)
    updates_xml(app_id, extension_version(ext_dir), crx_url, out_xml)
    size = os.path.getsize(out_crx)
    print(f"CRX3: {out_crx} ({size} байт)")
    print(f"ID расширения: {app_id}")
    print(f"Манифест обновлений: {out_xml}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
