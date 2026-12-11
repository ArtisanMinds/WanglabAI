"""Adapt the pinned vendor's native word filter for Han-only words.

The image has no Chinese dictionary. Documents can label Chinese runs as
English; keep those words out of the English dictionary without changing
document language, spelling preferences, or English proofreading.
"""

import gzip
from pathlib import Path

ROOT = Path('/var/www/onlyoffice/documentserver/sdkjs')
MARKER = '/^\\p{Script=Han}+$/u.test('
# The three SDKs contain the same native paragraph spellchecker with
# independently minified names. Pin its complete predicate, as font-picker.py
# pins its native UI markers, so an upstream change requires review.
PREDICATES = {
    'word': 'd.prototype.tnf=function(n){if(1>=n.length||this.ng&1&&AscCommon.kch(n))return!1;if(this.ng&2)for(var k=n.jw();k.check();k.next()){if(n=k.value(),e(n))return!1}else{k=!1;for(n=n.jw();n.check();n.next()){var r=n.value();if(!e(r)){k=!0;break}}if(!k)return!1}return!0}',
    'slide': 'd.prototype.Mcf=function(n){if(1>=n.length||this.Zf&1&&AscCommon.ZYg(n))return!1;if(this.Zf&2)for(var k=n.Dv();k.check();k.next()){if(n=k.value(),e(n))return!1}else{k=!1;for(n=n.Dv();n.check();n.next()){var p=n.value();if(!e(p)){k=!0;break}}if(!k)return!1}return!0}',
    'cell': 'd.prototype.JFf=function(g){if(1>=g.length||this.Xg&1&&AscCommon.bFf(g))return!1;if(this.Xg&2)for(var h=g.ez();h.check();h.next()){if(g=h.value(),e(g))return!1}else{h=!1;for(g=g.ez();g.check();g.next()){var p=g.value();if(!e(p)){h=!0;break}}if(!h)return!1}return!0}',
}


def patch(source, editor):
    if MARKER in source:
        raise ValueError('ONLYOFFICE Han spellcheck filter was already adapted')
    predicate = PREDICATES[editor]
    count = source.count(predicate)
    if count != 1:
        raise ValueError(f'Review the new ONLYOFFICE {editor} spellchecker: found {count} markers')
    argument = 'g' if editor == 'cell' else 'n'
    replacement = predicate.replace(
        '{if(1>=', '{if(' + MARKER + argument + ')||1>=', 1,
    )
    return source.replace(predicate, replacement, 1)


def main():
    for editor in PREDICATES:
        path = ROOT / editor / 'sdk-all.js'
        result = patch(path.read_text(), editor)
        path.write_text(result)
        path.with_suffix('.js.gz').write_bytes(gzip.compress(result.encode(), mtime=0))
        print('Native Han spellcheck filter:', editor)


if __name__ == '__main__':
    main()
