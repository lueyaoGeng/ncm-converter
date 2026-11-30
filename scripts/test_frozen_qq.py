"""Exercise packaged QMC decoding using generated audio, never user music."""
import base64
import io
import json
from pathlib import Path
import subprocess
import sys
import warnings
import wave

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import converter as c
import qq_audio as qq
from libtakiyasha.qmc import QMCv1,QMCv2,QMCv2STag
from PIL import Image

root=Path(__file__).resolve().parents[1];work=root/'validation'/'qq-youtube'/'frozen-qq'
work.mkdir(parents=True,exist_ok=True)
app=root/'dist/DJWorkbench.exe'
wav=work/'fixture.wav'
with wave.open(str(wav),'wb') as file:
    file.setparams((2,2,44100,0,'NONE',''));file.writeframes(bytes(176400))
flac=work/'fixture.flac'
subprocess.run([c.ffmpeg_path(),'-v','error','-y','-i',str(wav),str(flac)],check=True)
buf=io.BytesIO();Image.new('RGB',(64,64),'#336699').save(buf,'PNG');cover=buf.getvalue()
c.write_tags(flac,'QQ 成品测试',['测试歌手'],'测试专辑',cover,'image/png',{'tracknumber':'7/12','genre':'House','label':'Test Label'})
payload=flac.read_bytes();cases=[]
for method,suffix in [('v1','.qmcflac'),('mask','.mflac'),('rc4','.mflac0')]:
    source=work/(method+suffix)
    encrypted=QMCv1.new(qq.LEGACY_MASK) if method=='v1' else QMCv2.new(method)
    encrypted.write(payload)
    if method=='v1':encrypted.save(source)
    else:encrypted.save(qq.CORE_KEY,source)
    cases.append((method,source,None,True))
external=QMCv2.new('mask');external.write(payload);external.extra_info=QMCv2STag(song_id=42)
stag=work/'external.mflac1'
with warnings.catch_warnings():
    warnings.simplefilter('ignore');external.save(filething=stag,with_extra_info=True)
keys=work/'fixture-keys.json'
keys.write_text(json.dumps({'files':{stag.name:{'master_key_base64':base64.b64encode(external.master_key).decode()}}}))
cases.extend([('external-key',stag,keys,True),('missing-key',stag,None,False)])
checks=[]
def packet_hash(path):
    return subprocess.check_output([c.ffmpeg_path(),'-v','error','-i',str(path),'-map','0:a:0','-c:a','copy','-f','hash','-hash','sha256','-'])
original_hash=packet_hash(flac)
for name,source,key_file,expected in cases:
    out=work/name;report=work/(name+'.json')
    cmd=[str(app),str(source),'-o',str(out),'-f','原格式','--report-json',str(report)]
    if key_file:cmd+=['--qq-keys',str(key_file)]
    process=subprocess.run(cmd,timeout=45,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    data=json.loads(report.read_text(encoding='utf-8'))
    assert len(data)==1 and data[0]['ok']==expected,data
    if expected:
        output=Path(data[0]['output'])
        assert c.read_tags(output)==(['QQ 成品测试'],['测试歌手'],['测试专辑'],[cover])
        assert c.read_extra(output)['tracknumber']=='7/12'
        assert packet_hash(output)==original_hash
    else:
        assert process.returncode==1 and '密钥' in data[0]['error']
        assert not list(out.glob('*'))
    checks.append({'case':name,'passed':True,'expected_success':expected})
(work/'summary.json').write_text(json.dumps(checks,indent=2),encoding='utf-8')
print(json.dumps(checks))
