"""Keep the existing Office families and measured native fallback dependencies.

Only product-image font directories are touched. Font bytes and document
declarations are unchanged; the vendor generator recreates browser resources.
"""

import argparse
import hashlib
import json
import subprocess
from pathlib import Path

ROOT = Path('/var/www/onlyoffice/documentserver')
SOURCES = [Path('/usr/share/fonts'), Path('/usr/local/share/fonts'), ROOT / 'core-fonts']
MANIFEST = Path('/usr/local/share/licenses/office-fonts/inventory.json')
SUFFIXES = ('.ttf', '.ttc', '.otf', '.pfa', '.pfb', '.pcf', '.pcf.gz', '.bdf', '.bdf.gz', '.woff', '.woff2')
FAMILIES = {
    'Noto Serif CJK SC': 'SimSun / 宋体 and serif CJK fallback',
    'Noto Sans CJK SC': 'DengXian / YaHei and sans CJK fallback',
    'FandolFang': 'FangSong / 仿宋', 'FandolFang R': 'FangSong / 仿宋',
    'FandolHei': 'SimHei / 黑体', 'FandolKai': 'KaiTi / 楷体',
    'Carlito': 'Calibri / Aptos', 'Caladea': 'Cambria',
    'EB Garamond 12': 'Garamond', 'Arial': 'genuine Arial',
    'Times New Roman': 'genuine Times New Roman', 'Asana Math': 'native OMML MATH table',
    'Droid Sans Fallback': 'observed DOCX/PPTX mixed-script PDF fallback',
    'NanumGothic': 'observed DOCX/PPTX mixed-script PDF fallback',
    'Noto Sans KR': 'observed PPTX PDF fallback, regular and bold only',
    'DejaVu Sans': 'observed DOCX PDF and supplementary-symbol fallback',
    'DejaVu Sans Mono': 'measured fontconfig monospace fallback',
    'Liberation Sans': 'measured fontconfig generic sans-serif fallback',
    'Liberation Serif': 'measured fontconfig generic serif fallback',
    'Symbola': 'supplementary Unicode symbols', 'ASCW3': 'vendor Office symbol face',
    'OpenSymbol': 'vendor Office symbol face', 'Webdings': 'existing legacy dingbat symbols',
}


def font_file(path):
    return path.name.lower().endswith(SUFFIXES)


def source_fonts():
    return sorted(p for root in SOURCES if root.exists() for p in root.rglob('*') if p.is_file() and font_file(p))


def measure():
    fonts = source_fonts()
    regular = [p for p in fonts if not p.is_symlink()]
    browser = [p for p in (ROOT / 'fonts').glob('*') if p.is_file()]
    return {'sourceFiles': len(regular), 'sourceSymlinks': len(fonts) - len(regular),
            'sourceBytes': sum(p.stat().st_size for p in regular),
            'browserFiles': len(browser), 'browserBytes': sum(p.stat().st_size for p in browser)}


def inspect(path):
    if not path.name.lower().endswith(('.ttf', '.ttc', '.otf')):
        return []
    result = subprocess.run(['fc-scan', '-f', '%{family}\n', str(path)], capture_output=True, text=True)
    families = {part.strip() for line in result.stdout.splitlines() for part in line.split(',')}
    matches = sorted(families & FAMILIES.keys())
    # Different Noto regions share their TTC bytes. Keep those collections
    # intact, but do not keep unrelated narrow/light/condensed Latin faces.
    if not path.name.endswith('.ttc') and any(word in path.stem for word in ('Condensed', 'Narrow', 'ExtraLight')):
        matches = []
    if 'Noto Sans KR' in matches and path.name not in ('NotoSansKR-Regular.otf', 'NotoSansKR-Bold.otf'):
        matches = []
    return matches


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--apply', action='store_true')
    parser.add_argument('--record-generated', action='store_true')
    args = parser.parse_args()
    if args.record_generated:
        data = json.loads(MANIFEST.read_text())
        data['afterGeneration'] = measure()
        MANIFEST.write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n')
        print(json.dumps(data['afterGeneration']))
        return

    before = measure()
    kept, removed, seen = [], [], {}
    fonts = source_fonts()
    # Resolve symlinks before deleting their targets, then remove only aliases
    # whose physical font was removed. Do not follow paths outside the image.
    links = {p: p.resolve() for p in fonts if p.is_symlink()}
    for path in fonts:
        if path in links:
            continue
        families = inspect(path)
        item = {'path': str(path), 'bytes': path.stat().st_size}
        if families:
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            if digest not in seen:
                seen[digest] = str(path)
                kept.append({**item, 'families': families, 'sha256': digest})
                continue
            item['duplicateOf'] = seen[digest]
        removed.append(item)
        if args.apply:
            path.unlink()
    kept_paths = {Path(item['path']) for item in kept}
    for link, target in links.items():
        if target not in kept_paths and args.apply:
            link.unlink()
    # allfontsgen overwrites numbered files but does not remove old high IDs.
    # Empty only the generated font outputs before rebuilding its native list.
    generated = [p for p in (ROOT / 'fonts').glob('*') if p.is_file()]
    generated += [p for p in (ROOT / 'sdkjs/common/Images').glob('fonts_thumbnail*') if p.is_file()]
    if args.apply:
        for path in generated:
            path.unlink()
    data = {'before': before, 'kept': kept, 'removed': removed,
            'generatedOutputsRemoved': len(generated),
            'fontBytesChanged': False, 'sharedCJKCollectionsPreserved': True}
    if args.apply:
        data['afterPruning'] = measure()
        MANIFEST.parent.mkdir(parents=True, exist_ok=True)
        MANIFEST.write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n')
    print(json.dumps({'before': before, 'keptFonts': len(kept),
                      'keptBytes': sum(p['bytes'] for p in kept),
                      'removedFonts': len(removed), 'removedBytes': sum(p['bytes'] for p in removed),
                      'keptFamilies': sorted({f for p in kept for f in p['families']})}, ensure_ascii=False))


if __name__ == '__main__':
    main()
