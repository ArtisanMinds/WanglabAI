"""Verify real ONLYOFFICE PDF output using an isolated, networkless container.

Run from the repository root: python3 wangh/runtime/onlyoffice-fonts/verify.py
Requires Docker and the host's existing Poppler tools; no production services.
"""

import hashlib
import json
import re
import shutil
import subprocess
import sys
import uuid
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

IMAGE = sys.argv[1] if len(sys.argv) > 1 else 'wanglabai-onlyoffice:9.2.1-fonts.3'
OUTPUT = Path(sys.argv[2] if len(sys.argv) > 2 else '/tmp/onlyoffice-font-verification').resolve()
ROOT = Path(__file__).resolve().parents[3]
MATCHES = {
    'SimSun': 'Noto Serif CJK SC', '宋体': 'Noto Serif CJK SC',
    'DengXian': 'Noto Sans CJK SC', '等线': 'Noto Sans CJK SC',
    'DengXian Light': 'Noto Sans CJK SC', '等线 Light': 'Noto Sans CJK SC',
    'SimHei': 'FandolHei', '黑体': 'FandolHei',
    'Microsoft YaHei': 'Noto Sans CJK SC', '微软雅黑': 'Noto Sans CJK SC',
    'Microsoft YaHei UI': 'Noto Sans CJK SC', '微软雅黑 UI': 'Noto Sans CJK SC',
    'FangSong': 'FandolFang', '仿宋': 'FandolFang',
    'FangSong_GB2312': 'FandolFang', '仿宋_GB2312': 'FandolFang',
    'KaiTi': 'FandolKai', '楷体': 'FandolKai',
    'KaiTi_GB2312': 'FandolKai', '楷体_GB2312': 'FandolKai',
    'Aptos': 'Carlito', 'Calibri': 'Carlito', 'Arial': 'Arial',
    'Times New Roman': 'Times New Roman', 'Cambria': 'Caladea',
    'Garamond': 'EB Garamond', 'Cambria Math': 'Asana Math', 'Asana Math': 'Asana Math',
}
FAMILIES = list(MATCHES)


def run(*args, **kwargs):
    return subprocess.check_output(args, text=True, **kwargs).strip()


def specimen():
    # Adapt the repository's existing Office render fixture, preserving its
    # established package relationships rather than building a new OOXML stack.
    template = ROOT / 'wangh/dsh/scripts/fixtures/office-render/color-blocks.docx'
    parts = []
    for index, family in enumerate(FAMILIES):
        if index:
            parts.append('<w:p><w:r><w:br w:type="page"/></w:r></w:p>')
        value = escape(family)
        parts.append(f'<w:p><w:r><w:rPr><w:rFonts w:ascii="{value}" w:hAnsi="{value}" '
                     f'w:eastAsia="{value}"/><w:sz w:val="36"/></w:rPr><w:t>{value} '
                     '中文字体测试，仿宋与宋体；English 123 QgY. 数学 ∫∑√∞ αβγ</w:t></w:r></w:p>')
        for style in ['<w:b/>', '<w:i/>', '<w:b/><w:i/>']:
            parts.append(f'<w:p><w:r><w:rPr><w:rFonts w:ascii="{value}" w:hAnsi="{value}" '
                         f'w:eastAsia="{value}"/>{style}<w:sz w:val="28"/></w:rPr>'
                         '<w:t>中英文 Bold italic metrics 0123456789.</w:t></w:r></w:p>')
        if family == 'Cambria Math':
            parts.append('<w:p><m:oMath><m:f><m:num><m:r><m:t>x² + α</m:t></m:r></m:num>'
                         '<m:den><m:rad><m:radPr><m:degHide m:val="1"/></m:radPr>'
                         '<m:deg/><m:e><m:r><m:t>2</m:t></m:r></m:e></m:rad></m:den></m:f></m:oMath></w:p>')
    body = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
            'xmlns:m="http://schemas.openxmlformats.org/officeDocument/2006/math"><w:body>'
            + ''.join(parts) + '<w:sectPr><w:pgSz w:w="12240" w:h="15840"/>'
            '<w:pgMar w:top="1440" w:right="1440" w:bottom="1440" w:left="1440"/>'
            '</w:sectPr></w:body></w:document>')
    with zipfile.ZipFile(template) as source, zipfile.ZipFile(OUTPUT / 'font-specimen.docx', 'w') as target:
        for item in source.infolist():
            target.writestr(item, body.encode() if item.filename == 'word/document.xml' else source.read(item))


def main():
    OUTPUT.mkdir(parents=True, exist_ok=True)
    specimen()
    original_hash = hashlib.sha256((OUTPUT / 'font-specimen.docx').read_bytes()).hexdigest()
    presentation = ROOT / 'subproject/skill/open-ppt-skill/example/xiaomi-yu7-ppt-animation/xiaomi-yu7.pptx'
    shutil.copyfile(presentation, OUTPUT / 'presentation.pptx')
    presentation_hash = hashlib.sha256((OUTPUT / 'presentation.pptx').read_bytes()).hexdigest()
    (OUTPUT / 'convert.xml').write_text(
        '<TaskQueueDataConvert><m_sFileFrom>/tmp/check/font-specimen.docx</m_sFileFrom>'
        '<m_sFileTo>/tmp/check/font-specimen.pdf</m_sFileTo><m_nFormatTo>513</m_nFormatTo>'
        '<m_sFontDir>/var/www/onlyoffice/documentserver/server/FileConverter/bin</m_sFontDir>'
        '<m_sThemeDir>/var/www/onlyoffice/documentserver/sdkjs/slide/themes</m_sThemeDir></TaskQueueDataConvert>')
    (OUTPUT / 'convert-ppt.xml').write_text((OUTPUT / 'convert.xml').read_text()
        .replace('font-specimen.docx', 'presentation.pptx').replace('font-specimen.pdf', 'presentation.pdf'))
    name = 'onlyoffice-font-check-' + uuid.uuid4().hex[:12]
    run('docker', 'run', '-d', '--name', name, '--network', 'none', '--entrypoint', 'sleep', IMAGE, '600')
    try:
        run('docker', 'cp', str(OUTPUT), name + ':/tmp/check')
        run('docker', 'exec', '-w', '/var/www/onlyoffice/documentserver/server/FileConverter/bin',
            '-e', 'LD_LIBRARY_PATH=.', name, './x2t', '/tmp/check/convert.xml')
        run('docker', 'cp', name + ':/tmp/check/font-specimen.pdf', str(OUTPUT / 'font-specimen.pdf'))
        run('docker', 'exec', '-w', '/var/www/onlyoffice/documentserver/server/FileConverter/bin',
            '-e', 'LD_LIBRARY_PATH=.', name, './x2t', '/tmp/check/convert-ppt.xml')
        run('docker', 'cp', name + ':/tmp/check/presentation.pdf', str(OUTPUT / 'presentation.pdf'))
        manifest = json.loads(run('docker', 'exec', name, 'cat', '/var/www/onlyoffice/documentserver/font-fallbacks.json'))
        matched, pdf = {}, {}
        for index, (family, expected) in enumerate(MATCHES.items(), start=1):
            matched[family] = run('docker', 'exec', name, 'fc-match', family, '-f', '%{family}')
            assert expected in matched[family], (family, matched[family])
            fonts = run('pdffonts', '-f', str(index), '-l', str(index), str(OUTPUT / 'font-specimen.pdf'))
            assert expected in fonts, (family, fonts)
            pdf[family] = fonts
        text = run('pdftotext', str(OUTPUT / 'font-specimen.pdf'), '-')
        assert text.count('中文字体测试') == len(FAMILIES), text
        # Stretchy OMML radicals are drawn as outlines, so Poppler need not
        # expose a literal U+221A. Check the math operands and inspect its PNG.
        assert '𝑥²' in text and '𝛼' in text and re.search(r'𝑥²\s*\+\s*𝛼\s*2', text), text
        assert hashlib.sha256((OUTPUT / 'font-specimen.docx').read_bytes()).hexdigest() == original_hash
        assert hashlib.sha256((OUTPUT / 'presentation.pptx').read_bytes()).hexdigest() == presentation_hash
        presentation_fonts = run('pdffonts', str(OUTPUT / 'presentation.pdf'))
        for expected in ['Arial', 'Droid Sans Fallback', 'NanumGothic', 'Noto Sans KR']:
            assert expected in presentation_fonts, (expected, presentation_fonts)
        presentation_text = run('pdftotext', str(OUTPUT / 'presentation.pdf'), '-')
        assert 'YU7' in presentation_text and any('\u4e00' <= c <= '\u9fff' for c in presentation_text)
        assert re.search(r'^Pages:\s+8$', run('pdfinfo', str(OUTPUT / 'presentation.pdf')), re.MULTILINE)
        inventory = json.loads(run('docker', 'exec', name, 'python3', '-c',
            'from pathlib import Path; p=Path("/usr/local/share/licenses/office-fonts/inventory.json"); '
            'print(p.read_text() if p.exists() else "{}")'))
        report = {'image': IMAGE, 'imageId': run('docker', 'image', 'inspect', IMAGE, '--format', '{{.Id}}'),
                  'manifest': manifest, 'fontconfig': matched, 'pdfFontsByDeclaredFamily': pdf,
                  'expectedFamilies': MATCHES, 'originalOOXMLUnchanged': True, 'nativeOMMLExtracted': True,
                  'fontInventory': inventory,
                  'presentation': {'pages': 8, 'fonts': presentation_fonts, 'chineseTextExtracted': True,
                                   'originalOOXMLUnchanged': True}}
        (OUTPUT / 'report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n')
        run('pdftoppm', '-f', str(FAMILIES.index('Cambria Math') + 1), '-singlefile', '-scale-to', '1100', '-png', str(OUTPUT / 'font-specimen.pdf'), str(OUTPUT / 'math'))
        print(json.dumps({'passed': FAMILIES, 'report': str(OUTPUT / 'report.json')}, ensure_ascii=False))
    finally:
        run('docker', 'rm', '-f', '-v', name)


if __name__ == '__main__':
    main()
