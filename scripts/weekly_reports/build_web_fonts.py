"""One-time font packaging, not a runtime/build dependency.

Run with fonttools[woff]==4.61.1. Select the Simplified Chinese face from the
system Noto CJK collection and preserve its full glyph set in a WOFF2 container.
"""
import hashlib
import json
from pathlib import Path
from fontTools.ttLib import TTCollection, TTFont

ROOT = Path(__file__).resolve().parents[2]
SOURCE = Path('/usr/share/fonts/opentype/noto')
TARGET = ROOT / 'frontend/public/report-fonts/v1'
TARGET.mkdir(parents=True, exist_ok=True)
manifest = {'family': 'Report Sans SC', 'format': 'woff2', 'glyph_subset': False, 'files': {}}
for weight in ('Regular', 'Bold'):
    source = SOURCE / f'NotoSansCJK-{weight}.ttc'
    collection = TTCollection(source, lazy=True)
    index = next(i for i, font in enumerate(collection.fonts) if font['name'].getDebugName(1) == 'Noto Sans CJK SC')
    collection.close()
    font = TTFont(source, fontNumber=index, recalcTimestamp=False)
    # A distinct family identifies the packaged version; retain copyright/license records.
    for record in font['name'].names:
        names = {1: 'Report Sans SC', 3: f'ReportSansSC-{weight}-v1', 4: f'Report Sans SC {weight}',
                 6: f'ReportSansSC-{weight}', 16: 'Report Sans SC'}
        if record.nameID in names:
            record.string = names[record.nameID].encode(record.getEncoding())
    font.flavor = 'woff2'
    target = TARGET / f'ReportSansSC-{weight}.woff2'
    font.save(target); font.close()
    manifest['files'][target.name] = {
        'sha256': hashlib.sha256(target.read_bytes()).hexdigest(), 'bytes': target.stat().st_size,
        'source_sha256': hashlib.sha256(source.read_bytes()).hexdigest(), 'source_face_index': index,
    }
    print(target.name, target.stat().st_size, flush=True)
(TARGET / 'manifest.json').write_text(json.dumps(manifest, indent=2) + '\n')
license_text = Path('/usr/share/doc/fonts-noto-cjk/copyright').read_text()
license_text = license_text.split('License: SIL-1.1\n', 2)[2].split('\nLicense: GPL-3+')[0]
(TARGET / 'LICENSE.txt').write_text('Copyright 2010-2012 Google Corporation\nDerived from Noto Sans CJK SC, packaged as Report Sans SC (WOFF2).\nSource: https://github.com/notofonts/noto-cjk\n\n' + license_text)
