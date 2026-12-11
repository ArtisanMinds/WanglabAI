"""Patch the pinned vendor native font collection/combo, preserving SDK fonts."""

import gzip
import re
from pathlib import Path

ROOT = Path('/var/www/onlyoffice/documentserver/web-apps/apps')
ADAPTER = Path('/usr/local/lib/onlyoffice/font-picker.js')


def replace_once(source, pattern, replacement, label):
    result, count = re.subn(pattern, replacement, source)
    if count != 1:
        raise ValueError(f'Review the new ONLYOFFICE {label}: found {count} markers')
    return result


def patch(source, adapter):
    if 'window.WanglabOfficeFonts = ' in source:
        raise ValueError('ONLYOFFICE font picker was already adapted')
    source = replace_once(
        source,
        r'([a-z])&&\1\.add\(i\),Common\.NotificationCenter\.trigger\("fonts:load",\1,e\)',
        r'\1&&\1.add(window.WanglabOfficeFonts.curate(i)),Common.NotificationCenter.trigger("fonts:load",\1,e)',
        'Fonts collection',
    )
    source = replace_once(
        source,
        r'updateVisibleFontsTiles:function\(t,e\)\{',
        'updateVisibleFontsTiles:function(t,e){return window.WanglabOfficeFonts.render(this);',
        'font row rendering',
    )
    source = replace_once(
        source,
        r'return t\?([a-z])\[e\.displayField\]\.toLowerCase\(\)==i:0==\1\[e\.displayField\]\.toLowerCase\(\)\.indexOf\(i\)',
        r'return window.WanglabOfficeFonts.matches(\1,i,t)',
        'font alias search',
    )
    # Native completion may complete a Chinese prefix, but must leave an
    # English alias intact until the user clicks/presses Enter to select it.
    source = replace_once(
        source,
        r'i=e\._selectedItem\.get\(e\.displayField\),([a-z])=t\.value;',
        r'i=e._selectedItem.get(e.displayField),\1=t.value;if(0!==i.toLowerCase().indexOf(\1.toLowerCase()))return;',
        'font input completion',
    )
    font_setter = 'this.api.put_TextPrFontName(e.name)'
    count = source.count(font_setter)
    if count:
        if count != 2:
            raise ValueError(f'Review the native font setter: found {count} markers')
        source = source.replace(font_setter, 'window.WanglabOfficeFonts.apply(this.api,e.name)')
    return adapter + '\n' + source


def main():
    adapter = ADAPTER.read_text()
    for editor in ('documenteditor', 'presentationeditor', 'spreadsheeteditor'):
        path = ROOT / editor / 'main/app.js'
        result = patch(path.read_text(), adapter)
        path.write_text(result)
        path.with_suffix('.js.gz').write_bytes(gzip.compress(result.encode(), mtime=0))
        print('Native bilingual font picker:', editor)


if __name__ == '__main__':
    main()
