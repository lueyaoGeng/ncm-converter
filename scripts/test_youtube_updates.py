"""YouTube URL, playlist, session binding, and GUI retry regression tests."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import converter as c
import media_sources as m
import browser_session as browser


class YouTubeSourceTests(unittest.TestCase):
    def test_share_shorts_live_embed_and_music_links(self):
        for url in ['https://youtu.be/abcdefghijk?si=tracking', 'https://www.youtube.com/shorts/abcdefghijk',
                    'https://m.youtube.com/live/abcdefghijk','https://www.youtube-nocookie.com/embed/abcdefghijk',
                    'https://music.youtube.com/watch?v=abcdefghijk&list=PLfixture',
                    'https://www.youtube.com/attribution_link?u=%2Fwatch%3Fv%3Dabcdefghijk']:
            self.assertEqual(m.normalize_media_url(url),'https://www.youtube.com/watch?v=abcdefghijk')

    def test_playlists_are_explicit_and_radio_is_rejected(self):
        url='https://www.youtube.com/playlist?list=PLfixture'
        with self.assertRaisesRegex(ValueError,'勾选'):m.normalize_media_url(url)
        self.assertEqual(m.normalize_media_url(url,allow_playlist=True),url)
        self.assertEqual(m.normalize_media_url('https://youtu.be/abcdefghijk?list=PLfixture',allow_playlist=True),url)
        with self.assertRaises(ValueError):m.normalize_media_url('https://www.youtube.com/playlist?list=RDabcdefghijk',allow_playlist=True)
        with self.assertRaises(ValueError):m.normalize_media_url('https://www.youtube.com/@channel')

    def test_combined_video_fallback_prefers_audio_quality_then_smaller_video(self):
        formats=[{'format_id':'low','vcodec':'h264','acodec':'aac','abr':128,'height':360},
                 {'format_id':'best-audio','vcodec':'h264','acodec':'aac','abr':192,'height':480},
                 {'format_id':'huge','vcodec':'h264','acodec':'aac','abr':128,'height':2160}]
        self.assertEqual(next(m.best_audio({'formats':formats}))['format_id'],'best-audio')
        self.assertEqual(next(m.best_audio({'formats':[formats[0],formats[2]]}))['format_id'],'low')

    def test_video_resolution_cap_applies_to_both_stream_paths(self):
        selector = m.video_format_selector('720')
        self.assertEqual(selector, 'bestvideo[height<=720]+bestaudio/best[height<=720]')
        with self.assertRaises(ValueError):
            m.video_format_selector('format:audio')

    def test_web_fallback_excludes_private_source_paths(self):
        self.assertIsNone(m.cobalt_link('https://artist.bandcamp.com/download?token=private'))
        self.assertIsNone(m.cobalt_link('https://soundcloud.com/artist/track/s-private-token'))
        self.assertIsNone(m.cobalt_link('https://soundcloud.com/artist/track?secret_token=private'))
        self.assertEqual(m.cobalt_link('https://youtu.be/fixture?si=share'), 'https://www.youtube.com/watch?v=fixture')

    def test_playlist_continues_after_one_unavailable_video(self):
        with tempfile.TemporaryDirectory() as tmp:
            work=Path(tmp);audio=work/'fixture.mp3';audio.write_bytes(b'fixture')
            root={'_type':'playlist','entries':[{'_type':'url','url':'https://www.youtube.com/watch?v=private','title':'Private'},
                                              {'_type':'url','url':'https://www.youtube.com/watch?v=public','title':'Public'}]}
            entry={'id':'public','title':'Public','formats':[{'format_id':'audio','acodec':'mp3','vcodec':'none'}]}
            with patch('media_sources.yt_dlp.YoutubeDL') as factory:
                ydl=factory.return_value.__enter__.return_value
                ydl.extract_info.side_effect=[root,ValueError('Private video'),entry]
                ydl.process_ie_result.return_value={**entry,'requested_downloads':[{'filepath':str(audio)}]}
                result=list(m.fetch_tracks('https://www.youtube.com/playlist?list=PLfixture',work,c.ffmpeg_path(),c.RESOURCE_DIR,allow_playlist=True))
                self.assertFalse(factory.call_args.args[0]['noplaylist'])
            self.assertIsInstance(result[0],m.DownloadFailure)
            self.assertIsInstance(result[1],m.DownloadedTrack)


class SessionBindingTests(unittest.TestCase):
    def test_proxy_and_user_agent_binding(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp);cookie=folder/'cookies.txt';cookie.write_text('# Netscape HTTP Cookie File\n')
            browser.save_session_metadata(folder,None,{'userAgent':'FixtureBrowser/1.0'})
            self.assertEqual(browser.load_browser_session(cookie,None,folder=folder)['user_agent'],'FixtureBrowser/1.0')
            with self.assertRaises(browser.BrowserProxyMismatch):browser.load_browser_session(cookie,'',folder=folder)
            work=folder/'work';work.mkdir()
            with patch('browser_session.session_directory',return_value=folder):
                options=m.build_options(work,c.ffmpeg_path(),c.RESOURCE_DIR,cookies=cookie)
            self.assertEqual(options['http_headers']['User-Agent'],'FixtureBrowser/1.0')

    def test_live_session_with_other_proxy_is_not_silently_reused(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp);(folder/'DevToolsActivePort').write_text('9222\n/devtools/browser/test\n')
            browser.save_session_metadata(folder,None,{'userAgent':'Fixture'})
            with patch('browser_session.cdp_call',return_value={}),patch('browser_session.subprocess.Popen') as launch:
                with self.assertRaises(browser.BrowserProxyMismatch):browser.open_verification('https://www.youtube.com/',proxy='',folder=folder)
                launch.assert_not_called()

    def test_session_metadata_rejects_header_injection(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp);browser.save_session_metadata(folder,None,{'userAgent':'Bad\r\nHeader: value'})
            with self.assertRaises(ValueError):browser.load_browser_session(folder/'cookies.txt',None,folder=folder)


if __name__=='__main__':unittest.main(verbosity=2)
