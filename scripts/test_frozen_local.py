"""Check the Windows EXE using one second of generated silence; no network."""
import json
from pathlib import Path
import subprocess
import sys
import wave

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import converter as c

root = Path(__file__).resolve().parents[1]
work = root / 'validation' / 'frozen-local'
work.mkdir(parents=True, exist_ok=True)
app = root / 'dist' / 'DJWorkbench.exe'
audio = work / 'generated-silence.wav'
with wave.open(str(audio), 'wb') as wav:
    wav.setparams((2, 2, 44100, 0, 'NONE', ''))
    wav.writeframes(bytes(176400))
c.write_tags(audio, 'Generated silence', ['Local test'], 'Test', None, None,
             {'tracknumber': '7/12', 'genre': 'Test', 'label': 'Local fixture'})
checks = []
for fmt in ('WAV', 'M4A', 'OPUS'):
    report = work / (fmt + '.json')
    result = subprocess.run([str(app), str(audio), '-o', str(work / fmt), '-f', fmt, '--report-json', str(report)],
                            timeout=40, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    assert result.returncode == 0, (fmt, result.returncode)
    data = json.loads(report.read_text(encoding='utf-8'))
    assert data[0]['ok'], data
    output = Path(data[0]['output'])
    assert c.read_tags(output)[0] == ['Generated silence']
    assert c.read_extra(output)['tracknumber'] == '7/12'
    checks.append({'format':fmt, 'ok':True})

diagnostics = work / 'diagnostics.json'
result = subprocess.run([str(app), '--diagnostics-json', str(diagnostics)], timeout=40,
                        creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
assert result.returncode == 0
data = json.loads(diagnostics.read_text(encoding='utf-8'))
assert data['ejs_scripts'] >= 2 and 'node' in data['js_runtimes']
assert data['name'] == c.APP_NAME and data['version'] == c.APP_VERSION
checks.append({'embedded_runtimes':True})
(work / 'summary.json').write_text(json.dumps(checks, indent=2), encoding='utf-8')
print(json.dumps(checks))
