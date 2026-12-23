"""Regression tests for downloaded codecs, metadata and native extraction."""
import hashlib
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
import wave
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import converter as c
import media_sources as sources
import browser_session as browser
from PIL import Image


class AudioTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.temp.name)
        cls.wav = cls.root / 'source.wav'
        with wave.open(str(cls.wav), 'wb') as f:
            f.setparams((2, 2, 44100, 0, 'NONE', ''))
            f.writeframes(bytes(176400))
        image = io.BytesIO()
        Image.new('RGB', (80, 80), '#ff8800').save(image, 'JPEG')
        cls.cover = image.getvalue()
        cls.mp3 = cls.root / 'source.mp3'
        cls.run_ffmpeg('-i', cls.wav, cls.mp3)
        c.write_tags(cls.mp3, '测试标题', ['DJ Artist'], '测试专辑', cls.cover, 'image/jpeg',
                     {'tracknumber': '7/12', 'label': 'Example Label', 'genre': 'House'})

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    @staticmethod
    def run_ffmpeg(*args):
        subprocess.run([c.ffmpeg_path(), '-v', 'error', '-nostdin', '-y', *map(str, args)], check=True, capture_output=True)

    def test_mp3_metadata_in_all_formats(self):
        original_hash = hashlib.sha256(self.mp3.read_bytes()).digest()
        for fmt in c.FORMATS:
            with self.subTest(fmt=fmt):
                result = c.convert(self.mp3, self.root / fmt, fmt)
                path = Path(result['output'])
                self.assertEqual(c.read_tags(path), (['测试标题'], ['DJ Artist'], ['测试专辑'], [self.cover]))
                self.assertEqual(c.read_extra(path), {'tracknumber': '7/12', 'genre': 'House', 'label': 'Example Label'})
        self.assertEqual(hashlib.sha256(self.mp3.read_bytes()).digest(), original_hash)

    def test_vinyl_track_number_in_m4a(self):
        source = self.root / 'vinyl.mp3'
        source.write_bytes(self.mp3.read_bytes())
        c.write_tags(source, 'Side A', ['Artist'], '', None, None, {'tracknumber': 'A1'})
        result = c.convert(source, self.root / 'vinyl-out', 'M4A')
        self.assertEqual(c.read_extra(Path(result['output']))['tracknumber'], 'A1')

    def test_mono_opus_respects_the_encoder_bitrate_limit(self):
        mono = self.root / 'mono.wav'
        self.run_ffmpeg('-i', self.wav, '-ac', '1', mono)
        result = c.convert(mono, self.root / 'mono-opus', 'OPUS')
        self.assertEqual(c.AudioFile(result['output']).info.channels, 1)
        self.assertTrue(any('256 kbps' in warning for warning in result['warnings']))

    def test_ncm_conversion_retains_decoded_track_number(self):
        from scripts.smoke_test_macos import create_source
        source=self.root/'fixture.ncm'
        expected=create_source(source,self.mp3,'mp3',self.cover)
        digest=hashlib.sha256(source.read_bytes()).digest()
        for fmt in ('FLAC','原格式'):
            result=c.convert(source,self.root/('ncm-'+fmt),fmt)
            output=Path(result['output'])
            self.assertEqual(c.read_tags(output)[0],[expected['musicName']])
            self.assertEqual(c.read_extra(output)['tracknumber'],'7/12')
        self.assertEqual(hashlib.sha256(source.read_bytes()).digest(),digest)

    def test_native_webm_keeps_opus_packets_without_encoding(self):
        webm = self.root / 'youtube.webm'
        self.run_ffmpeg('-i', self.wav, '-c:a', 'libopus', webm)
        result = c.convert(webm, self.root / 'webm', '原格式', metadata={
            'title': 'Video audio', 'artists': ['Artist'], 'album': '', 'acodec': 'opus',
            'extra': {'genre': 'Electronic'}, 'cover': self.cover, 'mime': 'image/jpeg'})
        output = Path(result['output'])
        self.assertEqual(output.suffix, '.opus')
        def packet_hash(path):
            return subprocess.check_output([c.ffmpeg_path(), '-v','error','-i',str(path),'-map','0:a:0',
                                            '-c:a','copy','-f','hash','-hash','sha256','-'])
        self.assertEqual(packet_hash(webm), packet_hash(output))
        self.assertEqual(c.read_tags(output)[0], ['Video audio'])

    def test_hls_aac_with_m4a_filename(self):
        audio = self.root / 'hls.m4a'
        self.run_ffmpeg('-i', self.wav, '-c:a','aac','-f','adts', audio)
        result = c.convert(audio, self.root / 'hls', '原格式', metadata={
            'title': 'AAC audio', 'artists': ['Artist'], 'acodec': 'mp4a.40.2'})
        self.assertEqual(c.read_tags(Path(result['output']))[0], ['AAC audio'])

    def test_original_names_never_overwrite(self):
        first = c.convert(self.mp3, self.root / 'duplicates', 'FLAC')['output']
        second = c.convert(self.mp3, self.root / 'duplicates', 'FLAC')['output']
        self.assertNotEqual(first, second)
        self.assertTrue(Path(first).is_file())

    def test_downloaded_pipeline_writes_metadata_and_quality(self):
        track = sources.DownloadedTrack(self.mp3, {'platform': 'Bandcamp', 'track': 'New title',
                  'artists': ['Artist'], 'album': 'Album', 'track_number': 2, 'genres': ['House'],
                  'label': 'Label', 'format_id': 'mp3-128', 'source_access': '公开播放音源',
                  'webpage_url': 'https://test.bandcamp.com/track/test'})
        with patch('media_sources.fetch_tracks', return_value=iter([track])):
            result = c.download_audio('https://test.bandcamp.com/track/test', self.root / 'online', 'FLAC')
        output = Path(result['output'])
        self.assertEqual(c.read_extra(output)['tracknumber'], '2')
        self.assertEqual(c.read_extra(output)['label'], 'Label')
        report = result['tracks'][0]['source']
        self.assertEqual(report['source_access'], '公开播放音源')
        self.assertEqual(report['asr'], 44100)
        self.assertEqual(c.read_tags(output)[3], [self.cover])
        self.assertEqual(list(output.parent.iterdir()), [output])

    def test_single_m4a_contains_cover_source_and_original_aac(self):
        audio = self.root / 'original.m4a'
        self.run_ffmpeg('-i', self.wav, '-c:a', 'aac', audio)
        art = self.root / 'art.png'
        Image.new('RGB', (50, 50), 'blue').save(art)
        info = dict(platform='SoundCloud', title='Track', artist='Artist', album='Album',
                    genre='House', track_number=3, label='Label', acodec='mp4a.40.2',
                    release_date='20251231', bpm=128, initialkey='Gm',
                    webpage_url='https://soundcloud.com/artist/track?token=secret')
        track = sources.DownloadedTrack(audio, info, art)
        with patch('media_sources.fetch_tracks', return_value=iter([track])):
            result = c.download_audio(info['webpage_url'], self.root / 'single')
        output = Path(result['output'])
        self.assertEqual(list(output.parent.iterdir()), [output])
        self.assertEqual(output.suffix, '.m4a')
        self.assertEqual(c.read_tags(output), (['Track'], ['Artist'], ['Album'], [art.read_bytes()]))
        self.assertEqual(c.read_extra(output), dict(genre='House', label='Label', tracknumber='3'))
        tags = c.MP4(output)
        self.assertEqual(tags['tmpo'], [128])
        self.assertEqual(tags['\xa9day'], ['2025-12-31'])
        self.assertEqual(json.loads(tags[c.SOURCE_TAG][0]), result['tracks'][0]['source'])
        self.assertNotIn(b'secret', output.read_bytes())
        def packets(path):
            return subprocess.check_output([c.ffmpeg_path(), '-v', 'error', '-i', str(path), '-map', '0:a:0',
                                            '-c:a', 'copy', '-f', 'hash', '-hash', 'sha256', '-'])
        self.assertEqual(packets(audio), packets(output))

    def test_download_batch_preserves_completed_tracks_after_error(self):
        track = sources.DownloadedTrack(self.mp3, {'platform':'Bandcamp','title':'Completed'})
        def downloads(*args, **kwargs):
            yield track
            raise ValueError('second track unavailable')
        with patch('media_sources.fetch_tracks',side_effect=downloads):
            result = c.download_audio('https://test.bandcamp.com/album/test',self.root/'partial','FLAC')
        self.assertTrue(result['partial'])
        self.assertEqual(len(result['outputs']),1)
        self.assertTrue(Path(result['output']).is_file())
        self.assertIn('second track unavailable',result['errors'][0])

    def test_native_flac_master_keeps_sample_precision(self):
        flac = self.root/'master.flac'
        self.run_ffmpeg('-i',self.wav,'-ar','96000','-sample_fmt','s32',flac)
        result=c.convert(flac,self.root/'master-out','原格式',metadata={'title':'Master','artists':['Artist']})
        original=c.AudioFile(flac);output=c.AudioFile(result['output'])
        self.assertEqual(original.info.sample_rate,output.info.sample_rate)
        self.assertEqual(original.info.bits_per_sample,output.info.bits_per_sample)

    def test_flac_separate_track_total_is_preserved(self):
        source=self.root/'numbered.flac';self.run_ffmpeg('-i',self.wav,source)
        audio=c.FLAC(source);audio['tracknumber']='7';audio['tracktotal']='12';audio.save()
        result=c.convert(source,self.root/'numbered-out','MP3')
        self.assertEqual(c.read_extra(Path(result['output']))['tracknumber'],'7/12')

    def test_bundle_sidecar_collision_never_overwrites_existing_file(self):
        out=self.root/'bundle';out.mkdir()
        audio=self.root/'bundle.flac';audio.write_bytes(b'audio')
        metadata=self.root/'bundle.json';metadata.write_text('{}')
        existing=out/'bundle.flac.json';existing.write_text('keep')
        target=c.publish_bundle(audio,out,{'.json':metadata})
        self.assertEqual(existing.read_text(),'keep')
        self.assertEqual(target.name,'bundle (1).flac')

    def test_bundle_failure_leaves_no_audio_or_sidecars(self):
        out=self.root/'failed-bundle';out.mkdir()
        audio=self.root/'failed.flac';audio.write_bytes(b'audio')
        metadata=self.root/'failed.json';metadata.write_text('{}')
        with patch('converter.publish_file',side_effect=OSError('write failed')):
            with self.assertRaises(OSError): c.publish_bundle(audio,out,{'.json':metadata})
        self.assertEqual(list(out.glob('*')),[])

    def test_purchase_zip_preserves_per_track_metadata(self):
        archive = io.BytesIO()
        with zipfile.ZipFile(archive, 'w') as z:
            z.writestr('../../outside.mp3', self.mp3.read_bytes())
        class Response(io.BytesIO):
            headers = {'Content-Length': str(len(archive.getvalue()))}
        class YDL:
            def urlopen(self, request): return Response(archive.getvalue())
        work = self.root / 'purchase'; work.mkdir()
        tracks = list(sources._purchase_file(YDL(), 'https://p4.bcbits.com/download/album/token', work, {'title':'Album'}))
        self.assertEqual(len(tracks), 1)
        self.assertEqual(tracks[0].path.parent, work)
        self.assertEqual(c.read_extra(tracks[0].path)['tracknumber'], '7/12')


class SourceTests(unittest.TestCase):
    def test_platform_hosts_and_invalid_links(self):
        for url, platform in [('https://youtu.be/abc','YouTube'), ('https://music.youtube.com/watch?v=abc','YouTube'),
                              ('https://www.mixcloud.com/artist/mix/','Mixcloud'), ('https://artist.bandcamp.com/album/test','Bandcamp'),
                              ('https://soundcloud.com/artist/track','SoundCloud')]:
            self.assertEqual(sources.platform_for_url(url), platform)
        for url in ('https://youtube.com.evil.test/watch?v=abc', 'file:///c:/test', 'https://user:pass@youtube.com/watch?v=abc'):
            with self.assertRaises(ValueError): sources.platform_for_url(url)

    def test_lossless_master_wins_over_preview(self):
        formats = [{'format_id':'flac','vcodec':'none','acodec':'flac','ext':'flac'},
                   {'format_id':'mp3-128','vcodec':'none','acodec':'mp3','ext':'mp3','abr':128}]
        self.assertEqual(next(sources.best_audio({'formats':formats}))['format_id'], 'flac')

    def test_quality_caps_and_exact_format_selection(self):
        formats=[{'format_id':str(rate),'vcodec':'none','acodec':'mp3','ext':'mp3','abr':rate} for rate in (64,128,192,320)]
        self.assertEqual(next(sources.best_audio({'formats':formats},'best'))['abr'],320)
        self.assertEqual(next(sources.best_audio({'formats':formats},'192'))['abr'],192)
        self.assertEqual(next(sources.best_audio({'formats':formats},'format:128'))['abr'],128)
        with self.assertRaisesRegex(ValueError,'没有提供无损'):
            next(sources.best_audio({'formats':formats},'lossless'))
        with self.assertRaises(ValueError): next(sources.best_audio({'formats':formats},'format:missing'))

    def test_bandcamp_rate_from_explicit_format_identifier(self):
        formats=[{'format_id':name,'vcodec':'none','acodec':'mp3','ext':'mp3'} for name in ('mp3-128','mp3-320')]
        self.assertEqual(next(sources.best_audio({'formats':formats},'320'))['format_id'],'mp3-320')

    def test_login_failure_retains_actionable_diagnostic(self):
        logger = sources.SourceLogger()
        class YDL:
            params = {'cookiefile': 'user-cookies.txt'}
            def extract_info(self, *args, **kwargs):
                logger.warning('Sign in to confirm you’re not a bot')
                raise ValueError('No audio formats')
        with self.assertRaisesRegex(ValueError,'登录验证'):
            sources.extract_checked(YDL(),'https://www.youtube.com/watch?v=test',logger,download=False)

    def test_transient_metadata_connection_errors_retry_with_a_limit(self):
        logger=sources.SourceLogger()
        class YDL:
            calls=0
            def extract_info(self,*args,**kwargs):
                self.calls+=1
                if self.calls<3: raise OSError('SSL connection closed abruptly')
                return {'formats':[{'format_id':'test'}]}
        ydl=YDL()
        with patch('media_sources.time.sleep'):
            self.assertTrue(sources.extract_checked(ydl,'https://artist.bandcamp.com/track/test',logger,download=False)['formats'])
        self.assertEqual(ydl.calls,3)

    def test_public_youtube_compatibility_retry_keeps_the_next_item_on_default_clients(self):
        logger = sources.SourceLogger()
        class YDL:
            def __init__(self):
                self.params = {'extractor_args': {'youtube': {'player_client': ['default']}}}
                self.clients = []

            def extract_info(self, *args, **kwargs):
                self.clients.append(self.params['extractor_args']['youtube']['player_client'])
                if len(self.clients) == 1:
                    logger.warning('Sign in to confirm you’re not a bot')
                    raise ValueError('No audio formats')
                return {'formats': [{'format_id': 'opus'}]}

        ydl = YDL()
        for video in ('first', 'next'):
            result = sources.extract_checked(ydl, f'https://www.youtube.com/watch?v={video}', logger, download=False)
            self.assertTrue(result['formats'])
            self.assertFalse(logger.messages)
        self.assertEqual(ydl.clients, [['default'], ['web_safari', 'android_vr'], ['default']])

    def test_old_youtube_warning_does_not_replace_a_new_error(self):
        logger = sources.SourceLogger()
        logger.warning('Sign in to confirm you’re not a bot')
        class YDL:
            def extract_info(self, *args, **kwargs):
                raise ValueError('此视频不可用')

        with self.assertRaisesRegex(ValueError, '此视频不可用'):
            sources.extract_checked(YDL(), 'https://www.youtube.com/watch?v=next', logger, download=False)

    def test_cancelling_the_youtube_retry_stops_immediately_and_restores_options(self):
        logger = sources.SourceLogger()
        class YDL:
            def __init__(self):
                self.params = {}
                self.calls = 0

            def extract_info(self, *args, **kwargs):
                self.calls += 1
                if self.calls == 1:
                    raise ValueError('Sign in to confirm you’re not a bot')
                raise sources.DownloadCancelled('已停止')

        ydl = YDL()
        with self.assertRaises(sources.DownloadCancelled):
            sources.extract_checked(ydl, 'https://www.youtube.com/watch?v=test', logger, download=False)
        self.assertEqual(ydl.calls, 2)
        self.assertEqual(ydl.params, {})

    def test_highest_lossless_precision_wins(self):
        formats=[{'format_id':name,'vcodec':'none','acodec':'flac','ext':'flac','audio_bit_depth':bits,'asr':rate}
                 for name,bits,rate in [('master',24,96000),('cd',16,44100)]]
        self.assertEqual(next(sources.best_audio({'formats':formats}))['format_id'],'master')

    def test_original_master_priority_survives_unknown_sample_rate(self):
        formats=[{'format_id':'original','vcodec':'none','acodec':'pcm_s24le','ext':'wav','quality':10},
                 {'format_id':'converted','vcodec':'none','acodec':'flac','ext':'flac','quality':0,'asr':96000}]
        self.assertEqual(next(sources.best_audio({'formats':formats}))['format_id'],'original')

    def test_purchase_quality_matches_only_available_formats(self):
        item={'downloads':{name:{'url':'https://test.bandcamp.com/download/'+name} for name in ('flac','mp3-320','mp3-v0')}}
        self.assertEqual(sources.select_purchase_format(item,'best')[1]['format_id'],'flac')
        self.assertEqual(sources.select_purchase_format(item,'320')[1]['format_id'],'mp3-320')
        self.assertEqual(sources.select_purchase_format(item,'format:mp3-v0')[1]['format_id'],'mp3-v0')
        with self.assertRaises(ValueError): sources.select_purchase_format(item,'128')

    def test_download_status_inside_javascript_wrapper(self):
        value={'result':'ok','download_url':'https://p4.bcbits.com/download/track?x={fixture}'}
        wrapped='if ( window.Downloads ) { Downloads.statResult( '+json.dumps(value)+' ); }'
        self.assertEqual(sources.parse_download_status(wrapped),value)
        self.assertEqual(sources.parse_download_status(json.dumps(value)),value)
        with self.assertRaises(ValueError): sources.parse_download_status('<html>Client Challenge</html>')

    def test_explicit_free_page_can_follow_platform_refresh_url(self):
        from html import escape
        item={'is_pure_free':True,'downloads':{'mp3-320':{'url':'https://popplers5.bandcamp.com/download/track?fixture=1'}}}
        page='<div data-blob="'+escape(json.dumps({'digital_items':[item]}),quote=True)+'"></div>'
        status=json.dumps({'result':'err','errortype':'ExpiredFreeDownloadError','retry_url':'https://popplers5.bandcamp.com/download/track?fixture=2'})
        stub=sources.DownloadedTrack(Path('fixture.mp3'),{})
        with tempfile.TemporaryDirectory() as tmp,patch('media_sources._read_url',side_effect=[page,status]), \
             patch('media_sources._purchase_file',return_value=iter([stub])):
            self.assertEqual(list(sources.fetch_bandcamp_purchase(object(),'https://artist.bandcamp.com/download',Path(tmp))),[stub])
        item['is_pure_free']=False
        page='<div data-blob="'+escape(json.dumps({'digital_items':[item]}),quote=True)+'"></div>'
        with tempfile.TemporaryDirectory() as tmp,patch('media_sources._read_url',side_effect=[page,status]):
            with self.assertRaisesRegex(ValueError,'失效'):
                list(sources.fetch_bandcamp_purchase(object(),'https://artist.bandcamp.com/download',Path(tmp)))

    def test_cancel_and_invalid_cookies(self):
        stop=threading.Event();stop.set()
        with self.assertRaises(sources.DownloadCancelled): sources.check_cancel(stop)
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp);bad=path/'bad.txt';bad.write_text('not a cookie jar')
            with self.assertRaisesRegex(ValueError,'Netscape'):
                sources.build_options(path,c.ffmpeg_path(),c.RESOURCE_DIR,cookies=bad)

    def test_proxy_credentials_are_redacted(self):
        error=sources.clean_error('Cannot connect to http://user:password@127.0.0.1:8080')
        self.assertNotIn('password',error)
        self.assertNotIn('user:',error)

    def test_cookies_are_copied_and_runtime_is_bundled(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp); cookie=path/'original.txt'; cookie.write_text('# Netscape HTTP Cookie File\n')
            work=path/'work'; work.mkdir()
            options=sources.build_options(work,c.ffmpeg_path(),c.RESOURCE_DIR,cookie)
            self.assertNotEqual(Path(options['cookiefile']),cookie)
            self.assertEqual(Path(options['cookiefile']).read_bytes(),cookie.read_bytes())
            self.assertTrue(Path(options['js_runtimes']['node']['path']).is_file())

    def test_custom_extractors_replace_builtin_keys(self):
        self.assertEqual(sources.MetadataBandcampIE.ie_key(),'Bandcamp')
        self.assertEqual(sources.MetadataSoundcloudIE.ie_key(),'Soundcloud')

    def test_signed_urls_are_not_in_metadata_or_errors(self):
        url='https://test.bandcamp.com/download?token=secret&id=123'
        self.assertNotIn('secret',sources.public_url(url))
        self.assertNotIn('secret',sources.clean_error('Error fetching '+url))

    def test_unplayable_track_produces_no_fabricated_audio(self):
        with tempfile.TemporaryDirectory() as tmp, patch('media_sources.yt_dlp.YoutubeDL') as ydl:
            ydl.return_value.__enter__.return_value.extract_info.return_value = {'title':'Unavailable', 'formats':[]}
            with self.assertRaisesRegex(ValueError, 'Bandcamp 未提供'):
                list(sources.fetch_tracks('https://artist.bandcamp.com/track/unavailable', Path(tmp), c.ffmpeg_path(), c.RESOURCE_DIR))
            self.assertEqual(list(Path(tmp).glob('*')), [])

    def test_purchase_page_selects_provided_flac_link(self):
        from html import escape
        blob = {'digital_items': [{'artist':'Artist', 'downloads': {
            'mp3-320': {'url':'https://popplers5.bandcamp.com/download/track/mp3-320?id=123&token=secret'},
            'flac': {'url':'https://popplers5.bandcamp.com/download/track/flac?id=123&token=secret'}}}]}
        page = '<div data-blob="' + escape(json.dumps(blob), quote=True) + '"></div>'
        response = json.dumps({'download_url':'https://p4.bcbits.com/download/track/flac?token=secret'})
        stub=sources.DownloadedTrack(Path('fixture.flac'),{})
        with tempfile.TemporaryDirectory() as tmp, patch('media_sources._read_url', side_effect=[page,response]) as read, \
             patch('media_sources._purchase_file', return_value=iter([stub])) as download:
            result = list(sources.fetch_bandcamp_purchase(object(), 'https://artist.bandcamp.com/download?token=secret', Path(tmp)))
            self.assertEqual(result, [stub])
            self.assertIn('/statdownload/track/flac', read.call_args_list[1].args[1])
            self.assertEqual(download.call_args.args[1], 'https://p4.bcbits.com/download/track/flac?token=secret')


class BrowserSessionTests(unittest.TestCase):
    def test_cookie_export_is_scoped_and_readable_by_downloader(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'cookies.txt'
            count=browser.write_netscape_cookies([
                {'domain':'.youtube.com','name':'dummy','value':'fixture','path':'/','secure':True,'httpOnly':True},
                {'domain':'.unrelated.test','name':'exclude','value':'fixture','path':'/'},
                {'domain':'.youtube.com','name':'bad','value':'injected\nline','path':'/'}],path)
            self.assertEqual(count,1)
            self.assertNotIn('unrelated',path.read_text())
            work=Path(tmp)/'work';work.mkdir()
            options=sources.build_options(work,c.ffmpeg_path(),c.RESOURCE_DIR,cookies=path)
            self.assertTrue(Path(options['cookiefile']).is_file())

    def test_browser_launcher_uses_isolated_profile_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp)/'dedicated'
            def launch(command,**kwargs):
                self.assertIn('--user-data-dir='+str(folder),command)
                self.assertIn('--remote-debugging-port=0',command)
                folder.mkdir(exist_ok=True)
                (folder/'DevToolsActivePort').write_text('9222\n/devtools/browser/test\n')
            with patch('browser_session.find_browser',return_value=Path('browser.exe')), \
                 patch('browser_session.subprocess.Popen',side_effect=launch),patch('browser_session.cdp_call',return_value={}):
                result=browser.open_verification('https://www.youtube.com/',folder=folder)
                self.assertEqual(result['folder'],str(folder))

    def test_export_requires_dedicated_browser_endpoint(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(ValueError,'专用验证窗口'):
                browser.import_verification(folder=Path(tmp))


if __name__ == '__main__':
    unittest.main(verbosity=2)
