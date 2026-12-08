#!/usr/bin/env python3
"""Build the shareable single-file N7500 simulator.

Reads server/static/index.html, inlines the demo mock, the audio worklet and
the natural voice engine, and writes server/static/simulator.html. The output
is fully self-contained: anyone can open it without the N1, the tailnet or any
network, and every control is safe because demo-mock.js fakes the device.
"""
import io
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STATIC = ROOT / 'server' / 'static'
MARKER = "if (location.pathname === '/demo' || location.pathname === '/simulator.html') {"

index = (STATIC / 'index.html').read_text(encoding='utf-8')
mock = (STATIC / 'demo-mock.js').read_text(encoding='utf-8')
worklet = (STATIC / 'pcm-worklet.js').read_text(encoding='utf-8')
voice = None
voice_path = STATIC / 'natural-voice.js'
if voice_path.is_file():
    voice = voice_path.read_text(encoding='utf-8')
for name, source in (('demo-mock.js', mock), ('pcm-worklet.js', worklet)):
    assert '</script' not in source.lower(), f'{name} contains a script terminator'

loader_start = index.index('<script>\n' + MARKER)
loader_end = index.index('</script>', loader_start) + len('</script>')
built = index[:loader_start] + '<script>\n' + mock + '\n</script>' + index[loader_end:]

# natural voice engine inlined when the page still references it
voice_tag = re.search(r'<script src="/natural-voice\.js\?v=[^"]+"></script>', built)
if voice_tag and voice:
    built = built.replace(voice_tag.group(0), '<script>\n' + voice + '\n</script>', 1)

# audio worklet served from a blob so addModule works offline
worklet_ref = re.search(r"'/pcm-worklet\.js\?v=[^']+'", built)
assert worklet_ref, 'worklet module reference not found'
built = built.replace(worklet_ref.group(0), 'WORKLET_BLOB_URL', 1)
inject = ('<script type="text/plain" id="workletSource">' + worklet + '</script>\n'
          '<script>\n'
          'const WORKLET_BLOB_URL = URL.createObjectURL(new Blob(['
          'document.getElementById("workletSource").textContent], {type: "text/javascript"}));\n'
          '</script>')
built = built.replace('<body>', '<body>' + inject, 1)

leftover = re.findall(r'(?:src|addModule)\(["\']/(?!/)', built)
assert not leftover, f'unexpected absolute resource references: {leftover}'

out = STATIC / 'simulator.html'
io.open(out, 'w', encoding='utf-8', newline='').write(built)
print('built %s (%.1f KB)' % (out, out.stat().st_size / 1024))
