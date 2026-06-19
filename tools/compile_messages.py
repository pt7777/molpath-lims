"""Kompiliert alle .po-Dateien unter locale/ zu .mo – reines Python, ohne gettext.

Hintergrund: Auf diesem Windows-System ist kein gettext (msgfmt) installiert,
daher funktioniert Djangos `manage.py compilemessages` nicht. Dieses Skript
erzeugt die .mo-Dateien im Standard-GNU-Format selbst.

Aufruf:
    ./venv/Scripts/python.exe tools/compile_messages.py
"""
import re
import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LOCALE = ROOT / "locale"

ENTRY = re.compile(r'^(msgid|msgstr)\s+"(.*)"\s*$')
_ESCAPES = {"n": "\n", "t": "\t", "r": "\r", '"': '"', "\\": "\\"}


def unescape(s: str) -> str:
    out = []
    i = 0
    while i < len(s):
        c = s[i]
        if c == "\\" and i + 1 < len(s):
            out.append(_ESCAPES.get(s[i + 1], s[i + 1]))
            i += 2
        else:
            out.append(c)
            i += 1
    return "".join(out)


def parse_po(text: str) -> dict:
    """Erwartet einzeilige msgid/msgstr-Einträge (so wie hier gepflegt)."""
    catalog = {}
    key = None
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        m = ENTRY.match(line)
        if not m:
            continue
        kind, value = m.group(1), unescape(m.group(2))
        if kind == "msgid":
            key = value
        elif kind == "msgstr" and key is not None:
            catalog[key] = value
            key = None
    return catalog


def write_mo(catalog: dict, path: Path) -> None:
    keys = sorted(catalog.keys())
    ids = b""
    strs = b""
    spans = []
    for k in keys:
        kb = k.encode("utf-8")
        vb = catalog[k].encode("utf-8")
        spans.append((len(kb), len(ids), len(vb), len(strs)))
        ids += kb + b"\x00"
        strs += vb + b"\x00"

    keystart = 7 * 4 + 16 * len(keys)
    valuestart = keystart + len(ids)
    koffsets, voffsets = [], []
    for klen, koff, vlen, voff in spans:
        koffsets += [klen, koff + keystart]
        voffsets += [vlen, voff + valuestart]

    output = struct.pack(
        "Iiiiiii", 0x950412DE, 0, len(keys),
        7 * 4, 7 * 4 + len(keys) * 8, 0, 0,
    )
    output += struct.pack("i" * len(koffsets), *koffsets)
    output += struct.pack("i" * len(voffsets), *voffsets)
    output += ids + strs
    path.write_bytes(output)


def main() -> int:
    if not LOCALE.exists():
        print("Kein locale/-Verzeichnis gefunden.")
        return 1
    count = 0
    for po in sorted(LOCALE.rglob("*.po")):
        catalog = parse_po(po.read_text(encoding="utf-8"))
        write_mo(catalog, po.with_suffix(".mo"))
        print(f"{po.relative_to(ROOT)} -> {po.with_suffix('.mo').name} ({len(catalog)} Einträge)")
        count += 1
    if not count:
        print("Keine .po-Dateien gefunden.")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
