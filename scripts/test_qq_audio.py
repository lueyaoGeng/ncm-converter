"""QQ decoder: independent key/map vectors plus full audio container round trips."""
import base64
import hashlib
import io
import json
from pathlib import Path
import random
import subprocess
import sys
import tempfile
import threading
import unittest
import warnings
import wave

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import converter as c
import qq_audio as qq
from libtakiyasha.qmc import QMCv1,QMCv2,QMCv2QTag,QMCv2STag
from libtakiyasha.qmc._qmcdataciphers import Mask128
from PIL import Image


class QQTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp=tempfile.TemporaryDirectory();cls.root=Path(cls.temp.name)
        wav=cls.root/'noise.wav'
        with wave.open(str(wav),'wb') as f:
            f.setparams((2,2,44100,0,'NONE',''))
            f.writeframes(random.Random(28).randbytes(176400*7))
        cls.flac=cls.root/'original.flac'
        subprocess.run([c.ffmpeg_path(),'-v','error','-y','-i',str(wav),str(cls.flac)],check=True)
        buf=io.BytesIO();Image.new('RGB',(64,64),'#2244bb').save(buf,'PNG');cls.cover=buf.getvalue()
        c.write_tags(cls.flac,'QQ 测试',['测试歌手'],'测试专辑',cls.cover,'image/png',{'tracknumber':'9/12','label':'测试厂牌','genre':'House'})
        cls.payload=cls.flac.read_bytes();assert len(cls.payload)>1024*1024
        cls.files={}
        first=QMCv1.new(qq.LEGACY_MASK);first.write(cls.payload)
        cls.files['v1']=cls.root/'legacy.qmcflac';first.save(cls.files['v1'])
        mapped=QMCv2.new('mask');mapped.write(cls.payload)
        cls.files['map']=cls.root/'map.mflac';mapped.save(qq.CORE_KEY,cls.files['map'])
        cls.files['encv2']=cls.root/'nested.mflac0';mapped.save(qq.CORE_KEY,cls.files['encv2'],garble_keys=qq.GARBLE_KEYS)
        mapped.extra_info=QMCv2QTag(song_id=123)
        cls.files['qtag']=cls.root/'qtag.mflac1';mapped.save(qq.CORE_KEY,cls.files['qtag'],with_extra_info=True)
        rc4=QMCv2.new('rc4');rc4.write(cls.payload)
        cls.files['rc4']=cls.root/'rc4.mflac';rc4.save(qq.CORE_KEY,cls.files['rc4'])
        mapped.extra_info=QMCv2STag(song_id=123,song_mid='test-song-mid0')
        cls.files['stag']=cls.root/'external.mflac2'
        with warnings.catch_warnings():
            warnings.simplefilter('ignore');mapped.save(filething=cls.files['stag'],with_extra_info=True)
        cls.keys=cls.root/'keys.json'
        cls.keys.write_text(json.dumps({'files':{cls.files['stag'].name:{'master_key_base64':base64.b64encode(mapped.master_key).decode()}}}),encoding='utf-8')
        cls.files['raw']=cls.root/'no-tail.mflac0';cls.files['raw'].write_bytes(mapped.getvalue(nocryptlayer=True))
        cls.rawkeys=cls.root/'raw-keys.json'
        cls.rawkeys.write_text(json.dumps({'files':{cls.files['raw'].name:{'master_key_base64':base64.b64encode(mapped.master_key).decode()}}}),encoding='utf-8')

    @classmethod
    def tearDownClass(cls):cls.temp.cleanup()

    def decode(self,name,keys=None):
        work=self.root/('decode-'+name);work.mkdir(exist_ok=True)
        source=self.files[name];before=hashlib.sha256(source.read_bytes()).digest()
        decoded=qq.decode_qq(source,work,key_file=keys)
        self.assertEqual(decoded.path.read_bytes(),self.payload)
        self.assertEqual(hashlib.sha256(source.read_bytes()).digest(),before)
        return decoded

    def test_public_key_derivation_vector(self):
        self.assertEqual(qq.decode_ekey('VGhpcyBpcyBHFWEh4cjZ1Vi7rJ56XeoPlqGM1sxBGPg7mt89umKclFBr9iqfmFdS'),
                         b'This is a test key for test purpose :D')

    def test_independent_map_vectors_and_boundary(self):
        cipher=Mask128.from_qmcv2_key256(b'ABCDEFGHIJKLMNOP'*16)
        self.assertEqual(cipher.decrypt(bytes(16)),bytes.fromhex('3f8ac1493f49c18a3f8ac1493f49c18a'))
        self.assertEqual(cipher.decrypt(bytes(16),32759),bytes.fromhex('8a3f8ac1493f49c18a8ac1493f49c18a'))
        self.assertEqual(Mask128(qq.LEGACY_MASK).decrypt(bytes(16)),bytes.fromhex('c34ad6ca9067f752d8a166629f5b0900'))

    def test_qmcv1_full_file(self):self.decode('v1')
    def test_qmcv2_map_full_file(self):self.decode('map')
    def test_qmcv2_rc4_full_file(self):self.decode('rc4')
    def test_encv2_key_full_file(self):self.decode('encv2')
    def test_qtag_embedded_key_full_file(self):self.decode('qtag')
    def test_stag_external_key(self):self.decode('stag',self.keys)
    def test_no_tail_external_key(self):self.decode('raw',self.rawkeys)

    def test_mp3_legacy_extension(self):
        mp3=self.root/'plain.mp3'
        subprocess.run([c.ffmpeg_path(), '-v', 'error', '-y', '-i', str(self.flac),
                        '-map', '0:a:0', '-vn', str(mp3)], check=True)
        data=mp3.read_bytes();encrypted=QMCv1.new(qq.LEGACY_MASK);encrypted.write(data)
        source=self.root/'song.qmc3';encrypted.save(source)
        work=self.root/'mp3-work';work.mkdir()
        decoded=qq.decode_qq(source,work)
        self.assertEqual(decoded.path.suffix,'.mp3');self.assertEqual(decoded.path.read_bytes(),data)

    def test_mgg_ogg_container(self):
        ogg=self.root/'plain.ogg'
        subprocess.run([c.ffmpeg_path(), '-v', 'error', '-y', '-i', str(self.flac),
                        '-map', '0:a:0', '-vn', '-c:a', 'libvorbis', str(ogg)], check=True)
        data=ogg.read_bytes();encrypted=QMCv2.new('mask');encrypted.write(data)
        source=self.root/'song.mgg1';encrypted.save(qq.CORE_KEY,source)
        work=self.root/'ogg-work';work.mkdir()
        decoded=qq.decode_qq(source,work)
        self.assertEqual(decoded.path.suffix,'.ogg');self.assertEqual(decoded.path.read_bytes(),data)

    def test_mmp4_aac_container(self):
        audio=self.root/'plain.m4a'
        subprocess.run([c.ffmpeg_path(),'-v','error','-y','-i',str(self.flac),'-map','0:a:0','-vn',str(audio)],check=True)
        data=audio.read_bytes();encrypted=QMCv2.new('mask');encrypted.write(data)
        source=self.root/'song.mmp4';encrypted.save(qq.CORE_KEY,source)
        work=self.root/'mmp4-work';work.mkdir()
        decoded=qq.decode_qq(source,work)
        self.assertEqual(decoded.path.suffix,'.m4a');self.assertEqual(decoded.path.read_bytes(),data)

    def test_stag_ekey_lookup_by_song_id(self):
        from libtakiyasha.qmc._qmckeyciphers import QMCv2KeyEncryptV1
        options=json.loads(self.keys.read_text())['files'][self.files['stag'].name]
        key=base64.b64decode(options['master_key_base64'])
        config=self.root/'song-id-keys.json'
        config.write_text(json.dumps({'files':{'123':{'ekey':base64.b64encode(QMCv2KeyEncryptV1(qq.CORE_KEY).encrypt(key)).decode()}}}))
        work=self.root/'ekey-work';work.mkdir()
        decoded=qq.decode_qq(self.files['stag'],work,key_file=config)
        self.assertEqual(decoded.path.read_bytes(),self.payload)

    def test_missing_key_does_not_create_final_audio(self):
        out=self.root/'missing-key'
        with self.assertRaises(qq.QQKeyRequired):c.convert(self.files['stag'],out,'FLAC')
        self.assertEqual(list(out.glob('*')),[])

    def test_output_formats_keep_metadata(self):
        for fmt in ('原格式','WAV','MP3'):
            with self.subTest(fmt=fmt):
                result=c.convert(self.files['map'],self.root/('converted-'+fmt),fmt)
                path=Path(result['output'])
                self.assertEqual(c.read_tags(path),(['QQ 测试'],['测试歌手'],['测试专辑'],[self.cover]))
                self.assertEqual(c.read_extra(path),{'tracknumber':'9/12','genre':'House','label':'测试厂牌'})

    def test_plain_audio_with_qq_extension_is_identified(self):
        source=self.root/'plain.mflac';source.write_bytes(self.payload)
        work=self.root/'plain-work';work.mkdir()
        result=qq.decode_qq(source,work)
        self.assertEqual(result.scheme,'普通音频');self.assertEqual(result.path.read_bytes(),self.payload)

    def test_file_with_qq_and_normal_audio_suffix_decodes_offline(self):
        source = self.root / 'wrapped.mflac0.flac'
        source.write_bytes(self.files['map'].read_bytes())
        self.assertTrue(qq.is_qq_file(source))
        result = c.convert(source, self.root / 'wrapped-output', '原格式')
        self.assertEqual(c.read_tags(Path(result['output']))[0], ['QQ 测试'])

    def test_musicex_explains_offline_limit_without_a_credential_prompt(self):
        source = self.root / 'new.mflac'
        source.write_bytes(b'not playable' * 100 + b'musicex\0')
        destination = self.root / 'musicex-out'
        with self.assertRaisesRegex(qq.QQKeyRequired, 'MusicEx.*离线还原'):
            c.convert(source, destination, '原格式')
        self.assertEqual(list(destination.glob('*')), [])

    def test_corrupt_file_never_publishes_output(self):
        source=self.root/'broken.qmcflac';source.write_bytes(b'not encrypted audio'*100)
        with self.assertRaises(ValueError):c.convert(source,self.root/'broken-output','FLAC')
        self.assertEqual(list((self.root/'broken-output').glob('*')),[])

    def test_cancelled_decoding(self):
        from media_sources import DownloadCancelled
        stop=threading.Event();stop.set();work=self.root/'cancelled';work.mkdir()
        with self.assertRaises(DownloadCancelled):qq.decode_qq(self.files['map'],work,cancel=stop)
        self.assertEqual(list(work.glob('*')),[])


if __name__=='__main__':unittest.main(verbosity=2)
