"""Test the packaged downloader with the upstream's 10-second public fixture."""
import json
from pathlib import Path
import subprocess
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import converter as c

root=Path(__file__).resolve().parents[1]
app=root/'dist'/'DJWorkbench.exe'
out=root/'validation'/'completion'/'frozen-network'
out.mkdir(parents=True,exist_ok=True)
url='https://youtube-dl.bandcamp.com/track/youtube-dl-test-song'
checks=[]
for quality,expected in [('best',True),('64',False)]:
    report=out/(quality+'.json')
    result=subprocess.run([str(app),url,'--quality',quality,'--format','原格式','--output',str(out),
                           '--report-json',str(report)],timeout=150,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    data=json.loads(report.read_text(encoding='utf-8'))
    assert len(data)==1 and data[0]['ok']==expected,data
    if expected:
        audio=c.MP3(data[0]['output'])
        assert audio.info.bitrate==128000
        assert c.read_tags(Path(data[0]['output']))[3]
        assert data[0]['tracks'][0]['source']['requested_quality']=='best'
    else:
        assert result.returncode==1
        assert '64 kbps' in data[0]['error']
    checks.append({'quality':quality,'expected_success':expected,'passed':True})
(out/'summary.json').write_text(json.dumps(checks,indent=2),encoding='utf-8')
print(json.dumps(checks))
