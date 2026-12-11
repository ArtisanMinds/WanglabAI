"""Add explicit fallbacks to ONLYOFFICE's generated alternate family names.

Reuse the record layout written by ONLYOFFICE core DesktopEditor/fontengine/
ApplicationFonts.cpp CFontList::ToBuffer / CFontInfo::ToBuffer. Keep every font
file, canonical family, face, glyph range and original document unchanged.
"""

import base64
import json
import re
import struct
from pathlib import Path

ROOT = Path('/var/www/onlyoffice/documentserver')
FALLBACKS = {
    'Noto Serif CJK SC': ['SimSun', '宋体'],
    'FandolFang R': ['FangSong', '仿宋', 'FangSong_GB2312', '仿宋_GB2312'],
    'Noto Sans CJK SC': ['DengXian', '等线', 'DengXian Light', '等线 Light',
                         'Microsoft YaHei', '微软雅黑', 'Microsoft YaHei UI', '微软雅黑 UI'],
    'FandolHei': ['SimHei', '黑体'],
    'FandolKai': ['KaiTi', '楷体', 'KaiTi_GB2312', '楷体_GB2312'],
    'Carlito': ['Calibri', 'Aptos'],
    'Caladea': ['Cambria'],
    'EB Garamond 12': ['Garamond'],
    'Asana Math': ['Cambria Math'],
    'Liberation Serif': ['Times New Roman'],
}


def _string(data, offset):
    size = struct.unpack_from('<I', data, offset)[0]
    offset += 4
    if size > len(data) - offset:
        raise ValueError('Invalid ONLYOFFICE font string')
    return data[offset:offset + size].decode('utf-8'), offset + size


def _encode(value):
    data = value.encode('utf-8')
    return struct.pack('<I', len(data)) + data


def add_aliases(data):
    count = struct.unpack_from('<I', data)[0]
    if not 1 <= count <= 100000:
        raise ValueError('Unsupported ONLYOFFICE font cache')
    records, present, offset = [], set(), 4
    for _ in range(count):
        size = struct.unpack_from('<I', data, offset)[0]
        if size < 100 or size > len(data) - offset:
            raise ValueError('Unsupported ONLYOFFICE font record')
        record = data[offset:offset + size]
        offset += size
        name, position = _string(record, 4)
        names_count = struct.unpack_from('<I', record, position)[0]
        position += 4
        names = []
        for _ in range(names_count):
            alias, position = _string(record, position)
            names.append(alias)
        present.update(value.casefold() for value in [name, *names])
        records.append((record, name, names, position))

    output, installed = [], {}
    for record, name, names, position in records:
        # A genuine installed family or existing alias always takes precedence.
        extra = [alias for alias in FALLBACKS.get(name, []) if alias.casefold() not in present]
        installed.update({alias: name for alias in FALLBACKS.get(name, []) if alias in names})
        if extra:
            installed.update({alias: name for alias in extra})
            names = [*names, *extra]
            body = (_encode(name) + struct.pack('<I', len(names))
                    + b''.join(_encode(alias) for alias in names) + record[position:])
            record = struct.pack('<I', len(body) + 4) + body
        output.append(record)
    # The trailing glyph-to-family range table uses the original canonical
    # names. Preserve it byte-for-byte, including font counts and file IDs.
    return struct.pack('<I', count) + b''.join(output) + data[offset:], installed


def main():
    binary = ROOT / 'server/FileConverter/bin/font_selection.bin'
    data, installed = add_aliases(binary.read_bytes())
    binary.write_bytes(data)
    pattern = re.compile(r'(window\["g_fonts_selection_bin"\] = ")([^"\n]+)(";)')
    for path in [ROOT / 'sdkjs/common/AllFonts.js', ROOT / 'server/FileConverter/bin/AllFonts.js']:
        source = path.read_text(encoding='utf-8-sig')
        match = pattern.search(source)
        if match is None:
            raise ValueError('Unsupported ONLYOFFICE AllFonts.js')
        patched, aliases = add_aliases(base64.b64decode(match[2], validate=True))
        if aliases != installed:
            raise ValueError('Browser and converter font aliases differ')
        source = source[:match.start(2)] + base64.b64encode(patched).decode() + source[match.end(2):]
        path.write_text(source, encoding='utf-8')
    (ROOT / 'font-fallbacks.json').write_text(json.dumps({
        'fallbacks': installed, 'policy': 'Installed original fonts take precedence; font files and OOXML are unchanged',
    }, ensure_ascii=False, indent=2) + '\n')
    print('ONLYOFFICE font fallbacks: ' + json.dumps(installed, ensure_ascii=False))


if __name__ == '__main__':
    main()
