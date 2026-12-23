# SPDX-License-Identifier: GPL-3.0-or-later
"""Download public media and user-supplied Bandcamp purchase links.

No credentials are discovered automatically. Cookies are optional, supplied by
the user, and copied to the temporary workspace before use.
"""
from __future__ import annotations

from dataclasses import dataclass
from functools import partial
from html import unescape
import json
from pathlib import Path
import re
import shutil
import time
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit, parse_qs, unquote
import zipfile

import yt_dlp
from yt_dlp.extractor.bandcamp import BandcampIE
from yt_dlp.extractor.soundcloud import SoundcloudIE
from yt_dlp.networking import Request
from yt_dlp.networking.impersonate import ImpersonateTarget
from yt_dlp.networking.exceptions import RequestError, HTTPError


AUDIO_SUFFIXES = {'.mp3', '.flac', '.wav', '.aiff', '.aif', '.ogg', '.opus', '.m4a', '.aac', '.webm', '.mp4'}
QUALITY_CHOICES = {'best': '最高可用（默认）', 'lossless': '仅无损音源',
                   '320': '不超过 320 kbps', '256': '不超过 256 kbps',
                   '192': '不超过 192 kbps', '128': '不超过 128 kbps',
                   '96': '不超过 96 kbps', '64': '不超过 64 kbps'}
VIDEO_QUALITY_CHOICES = {'best': '最高可用（默认）', '2160': '最高 2160p', '1440': '最高 1440p',
                         '1080': '最高 1080p', '720': '最高 720p', '480': '最高 480p', '360': '最高 360p'}


class DownloadCancelled(Exception):
    pass


class SourceLogger:
    def __init__(self, cancel=None):
        self.messages = []
        self.cancel = cancel

    def debug(self, message):
        pass

    def warning(self, message):
        check_cancel(self.cancel)
        self.messages.append(clean_error(message))
        self.messages = self.messages[-30:]

    def error(self, message):
        self.warning(message)


def extract_checked(ydl, url, logger, **kwargs):
    for attempt in range(3):
        # Each lookup gets its own diagnostics, including within a playlist.
        logger.messages.clear()
        try:
            result = _extract_with_clients(ydl, url, logger, **kwargs)
            if attempt:
                logger.warning('平台连接短暂中断，重试后已恢复')
            return result
        except DownloadCancelled:
            raise
        except Exception as error:
            message = str(error).lower()
            transient = any(term in message for term in (
                'ssl_connect', 'ssl connection', 'connection reset', 'closed abruptly',
                'timed out', 'http error 502', 'http error 503', 'http error 504',
            ))
            if not transient or needs_verification(message) or attempt == 2:
                raise
            if logger.cancel is not None:
                logger.cancel.wait(.5 * (attempt + 1))
                check_cancel(logger.cancel)
            else:
                time.sleep(.5 * (attempt + 1))


def _extract_with_clients(ydl, url, logger, **kwargs):
    try:
        return ydl.extract_info(url, **kwargs)
    except Exception as error:
        if isinstance(error, DownloadCancelled):
            raise
        host = (urlsplit(url).hostname or '').lower()
        youtube = host == 'youtu.be' or host == 'youtube.com' or host.endswith('.youtube.com')
        diagnostics = [clean_error(error), *logger.messages]
        bot_check = any('not a bot' in message.lower() for message in diagnostics)
        if youtube and bot_check and not ydl.params.get('cookiefile'):
            original_args = ydl.params.get('extractor_args')
            arguments = dict(original_args or {})
            youtube_args = dict(arguments.get('youtube') or {})
            youtube_args['player_client'] = ['web_safari', 'android_vr']
            arguments['youtube'] = youtube_args
            ydl.params['extractor_args'] = arguments
            first_warnings = list(logger.messages)
            logger.messages.clear()
            try:
                info = ydl.extract_info(url, **kwargs)
                if info and info.get('formats'):
                    logger.messages[:] = [line for line in logger.messages if not needs_verification(line)]
                    return info
            except DownloadCancelled:
                raise
            except Exception:
                pass
            finally:
                if original_args is None:
                    ydl.params.pop('extractor_args', None)
                else:
                    ydl.params['extractor_args'] = original_args
            logger.messages[:] = first_warnings
        for message in reversed(diagnostics):
            if needs_verification(message) or 'No supported JavaScript runtime' in message:
                raise ValueError(message) from error
        raise


def check_cancel(cancel):
    if cancel is not None and cancel.is_set():
        raise DownloadCancelled('已停止，已完成的音频已保留')


def platform_for_url(url):
    parsed = urlsplit(url.strip())
    host = (parsed.hostname or '').lower()
    if parsed.scheme not in ('http', 'https') or parsed.username or parsed.password or parsed.port not in (None, 80, 443):
        raise ValueError('请输入完整的 http:// 或 https:// 音频链接')
    for domain, platform in (('soundcloud.com', 'SoundCloud'), ('mixcloud.com', 'Mixcloud'),
                             ('youtube.com', 'YouTube'), ('youtu.be', 'YouTube'),
                             ('youtube-nocookie.com', 'YouTube'), ('bandcamp.com', 'Bandcamp')):
        if host == domain or host.endswith('.' + domain):
            if platform == 'Bandcamp' and not re.match(r'^/(?:track/[^/]+|album/[^/]+|download(?:/|$))', parsed.path):
                raise ValueError('Bandcamp 请使用单曲、专辑或购买后的下载页面链接')
            if platform == 'YouTube' and parsed.path.startswith(('/channel', '/@')):
                raise ValueError('YouTube 请使用视频或播放列表链接')
            if platform == 'SoundCloud' and len(parsed.path.strip('/').split('/')) < 2 and not host.startswith('on.'):
                raise ValueError('SoundCloud 请使用单曲链接')
            if platform == 'Mixcloud' and len(parsed.path.strip('/').split('/')) != 2:
                raise ValueError('Mixcloud 请使用单个节目链接')
            return platform
    if (host == 'bcbits.com' or host.endswith('.bcbits.com')) and parsed.path.startswith('/download/'):
        return 'Bandcamp'
    raise ValueError('支持 SoundCloud、Mixcloud、YouTube 和 Bandcamp 链接')


def normalize_media_url(url, *, allow_playlist=False):
    url=url.strip();platform=platform_for_url(url)
    if platform!='YouTube': return url
    parsed=urlsplit(url);query=parse_qs(parsed.query);parts=parsed.path.strip('/').split('/')
    if parsed.path=='/attribution_link':
        target=(query.get('u') or [''])[0]
        target=urljoin('https://www.youtube.com/',target)
        if urlsplit(target).path=='/attribution_link' or platform_for_url(target)!='YouTube':
            raise ValueError('无效的 YouTube 分享链接')
        return normalize_media_url(target,allow_playlist=allow_playlist)
    video=(parts[0] if (parsed.hostname or '').lower().endswith('youtu.be') else
           parts[1] if len(parts)>=2 and parts[0] in ('shorts','live','embed','v') else (query.get('v') or [''])[0])
    playlist=(query.get('list') or [''])[0]
    if playlist and (parsed.path=='/playlist' or allow_playlist):
        if not allow_playlist: raise ValueError('请勾选“展开 YouTube 列表”后添加播放列表，或使用单个视频链接')
        if playlist.startswith('RD'): raise ValueError('YouTube 自动电台 Mix 不支持批量，请使用普通播放列表')
        if not re.fullmatch(r'[A-Za-z0-9_-]{1,128}',playlist): raise ValueError('无效的 YouTube 播放列表编号')
        return 'https://www.youtube.com/playlist?'+urlencode({'list':playlist})
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,64}',video): raise ValueError('请添加具体的 YouTube 视频或播放列表链接')
    return 'https://www.youtube.com/watch?'+urlencode({'v':video})


def needs_verification(message):
    message=str(message).lower()
    return any(term in message for term in ('登录验证', '平台返回了网站验证页', 'client challenge',
                                            'not a bot', 'sign in', 'login required', 'authentication required'))


def cobalt_link(url):
    """Return a public source link suitable for explicitly opening Cobalt."""
    parsed = urlsplit(url)
    host = (parsed.hostname or '').lower()
    if parsed.path.startswith(('/download', '/playlist')) or 'secret_token' in parse_qs(parsed.query):
        return None
    platform = platform_for_url(url)
    if platform == 'YouTube':
        return normalize_media_url(url)
    if platform == 'SoundCloud' and host in ('soundcloud.com', 'www.soundcloud.com', 'm.soundcloud.com'):
        if len(parsed.path.strip('/').split('/')) == 2:
            return public_url(url)
    return None


def public_url(url):
    """Do not persist signed download tokens in metadata or error messages."""
    try:
        p = urlsplit(url or '')
        port = p.port
    except ValueError:
        return '[无效链接]'
    host = p.hostname or ''
    if ':' in host:
        host = '[' + host + ']'
    if port:
        host += ':' + str(port)
    if '/download' in p.path or '/statdownload' in p.path:
        return urlunsplit((p.scheme, host, '/download', '', ''))
    return urlunsplit((p.scheme, host, p.path, urlencode([(k, v) for k, v in parse_qsl(p.query) if k in ('v','list')]), ''))


def clean_error(message):
    text = re.sub(r'\x1b\[[0-9;]*m', '', str(message))
    text = re.sub(r'https?://[^\s<>"\']+', lambda m: public_url(m.group()), text)[-1400:]
    if 'Sign in to confirm' in text and not text.startswith('平台要求登录验证'):
        return '平台要求登录验证，当前请求未取得下载许可。\n' + text
    if ('client challenge' in text or 'Cloudflare' in text) and not text.startswith('平台返回了网站验证页'):
        return '平台返回了网站验证页，当前请求未取得可下载的链接。\n' + text
    if 'No video formats' in text or 'Requested format is not available' in text:
        note = ('页面未提供可用音源。Bandcamp 受限曲目请使用有效的购买下载链接。'
                if 'bandcamp' in text.lower() else '页面未提供符合当前选项的媒体格式。')
        return note + '\n' + text
    return text


def is_lossless(fmt):
    return bool(fmt.get('lossless')) or fmt.get('ext') in ('flac', 'wav', 'aiff', 'aif', 'alac') or str(fmt.get('acodec', '')).startswith(('flac', 'alac', 'pcm_'))


def audio_formats(info):
    formats = []
    for original in info.get('formats', []):
        if original.get('has_drm') or original.get('acodec') == 'none':
            continue
        fmt = dict(original)
        rate = re.fullmatch(r'mp3-(\d+)', str(fmt.get('format_id') or ''))
        if not fmt.get('abr') and rate:
            fmt['abr'] = int(rate.group(1))
        formats.append(fmt)
    return [f for f in formats if f.get('vcodec') == 'none'] or formats


def best_audio(ctx, quality='best'):
    """Prefer an available lossless master, then yt-dlp's quality ordering."""
    audio = audio_formats(ctx)
    if not audio:
        raise ValueError('平台没有提供可下载的音频流')
    if all(f.get('vcodec') not in (None,'none') for f in audio):
        audio=sorted(audio,key=lambda f: (f.get('abr') or 0,f.get('asr') or 0,-(f.get('height') or 0)))
    if quality.startswith('format:'):
        matching = [f for f in audio if f.get('format_id') == quality[7:]]
        if not matching:
            raise ValueError('所选音源规格已不可用，请重新查看规格或选择最高可用')
        yield matching[-1]
        return
    lossless = [f for f in audio if is_lossless(f)]
    if quality == 'lossless' and not lossless:
        raise ValueError('平台没有提供无损音源，请选择最高可用或其他实际音源规格')
    if quality not in ('best', 'lossless'):
        if quality not in QUALITY_CHOICES:
            raise ValueError('未知的下载音源规格')
        audio = [f for f in audio if not is_lossless(f) and
                 0 < (f.get('abr') or (f.get('tbr') if f.get('vcodec') == 'none' else 0) or 0) <= int(quality)]
        if not audio:
            raise ValueError(f'平台没有提供已知码率不超过 {quality} kbps 的音源；请选择最高可用或查看实际规格')
        yield audio[-1]
        return
    if lossless:
        # Prefer the highest documented master precision, retaining the platform
        # quality ordering when sample rate / precision are not supplied.
        preference = {'flac':4, 'alac':3, 'wav':2, 'aiff':1, 'aif':1}
        yield max(enumerate(lossless), key=lambda item: (item[1].get('quality') or 0,
                   item[1].get('source_preference') or 0, item[1].get('audio_bit_depth') or 0,
                   item[1].get('asr') or 0, preference.get(item[1].get('acodec'), preference.get(item[1].get('ext'), 0)), item[0]))[1]
    else:
        yield audio[-1]


class MetadataSoundcloudIE(SoundcloudIE):
    IE_NAME = 'soundcloud'

    @classmethod
    def ie_key(cls):
        return SoundcloudIE.ie_key()

    def _extract_info_dict(self, info, *args, **kwargs):
        result = super()._extract_info_dict(info, *args, **kwargs)
        publisher = info.get('publisher_metadata') or {}
        result.update(label=info.get('label_name') or publisher.get('publisher'),
                      album=publisher.get('album_title'), track_number=publisher.get('track_number'),
                      bpm=info.get('bpm'), initialkey=info.get('key_signature'), isrc=publisher.get('isrc'))
        return result


class MetadataBandcampIE(BandcampIE):
    IE_NAME = 'Bandcamp'

    @classmethod
    def ie_key(cls):
        return BandcampIE.ie_key()

    def _download_webpage(self, *args, **kwargs):
        page = super()._download_webpage(*args, **kwargs)
        if page and 'data-tralbum=' in page:
            self._metadata_page = page
        return page

    def _real_extract(self, url):
        self._metadata_page = ''
        result = super()._real_extract(url)
        page = self._metadata_page
        band = data_attribute(page, 'band', {})
        tralbum = data_attribute(page, 'tralbum', {})
        if band.get('is_label'):
            result['label'] = band.get('name')
        result['label'] = result.get('label') or tralbum.get('label')
        result['genres'] = result.get('tags') or []
        thumb = result.get('thumbnail') or ''
        if '.bcbits.com/img/' in thumb and re.search(r'_\d+\.(?:jpg|png)$', thumb):
            original = re.sub(r'_\d+(\.(?:jpg|png))$', r'_0\1', thumb)
            result['thumbnails'] = [{'url':thumb,'preference':0}, {'url':original,'preference':1}]
        result['source_access'] = '公开播放音源'
        return result


def data_attribute(page, name, default=None):
    match = re.search(r'\bdata-' + re.escape(name) + r'''\s*=\s*(["'])(.*?)\1''', page, re.S)
    if not match:
        return default
    try:
        return json.loads(unescape(match.group(2)))
    except (ValueError, TypeError):
        return default


@dataclass
class DownloadedTrack:
    path: Path
    info: dict
    cover: Path | None = None


@dataclass
class DownloadFailure:
    title: str
    message: str


def video_format_selector(quality):
    if quality not in VIDEO_QUALITY_CHOICES:
        raise ValueError('未知的视频清晰度')
    limit = '' if quality == 'best' else f'[height<={quality}]'
    return f'bestvideo{limit}+bestaudio/best{limit}'


def build_options(work, ffmpeg, resource_dir, cookies=None, progress=None, *, quality='best', proxy=None,
                  cancel=None, allow_playlist=False, media_kind='audio'):
    options = {
        'format': partial(best_audio, quality=quality), 'noplaylist': not allow_playlist, 'outtmpl': str(work / '%(id)s.%(ext)s'),
        'writethumbnail': True, 'noprogress': True, 'quiet': True,
        'fixup': 'never', 'socket_timeout': 30, 'retries': 3, 'fragment_retries': 3,
        'skip_unavailable_fragments': False, 'concurrent_fragment_downloads': 3,
        'ffmpeg_location': ffmpeg, 'cachedir': False, 'overwrites': False,
        'extract_flat': 'in_playlist', 'lazy_playlist': True,
        'logger': SourceLogger(cancel),
    }
    if media_kind == 'video':
        options['format'] = video_format_selector(quality)
    elif media_kind != 'audio':
        raise ValueError('未知的提取类型')
    if proxy is not None:
        if proxy and urlsplit(proxy).scheme not in ('http', 'https', 'socks4', 'socks4a', 'socks5', 'socks5h'):
            raise ValueError('代理地址须以 http://、https:// 或 socks5:// 等协议开头')
        options['proxy'] = proxy
    node = Path(resource_dir) / 'vendor' / ('node.exe' if __import__('os').name == 'nt' else 'node')
    if node.is_file():
        options['js_runtimes'] = {'node': {'path': str(node)}}
    elif shutil.which('node'):
        options['js_runtimes'] = {'node': {}}
    if cookies:
        cookie_source = Path(cookies).expanduser()
        if not cookie_source.is_file():
            raise ValueError('找不到 Cookies 文件，请重新选择 Netscape 格式的 cookies.txt')
        if cookie_source.stat().st_size>8*1024*1024:
            raise ValueError('Cookies 文件超过大小限制，请只导出相关平台的 Netscape Cookies')
        cookie_copy = work / 'session-cookies.txt'
        from yt_dlp.cookies import YoutubeDLCookieJar
        try:
            with cookie_source.open(encoding='utf-8-sig') as input_file:
                if not re.match(r'^# (?:Netscape )?HTTP Cookie File',input_file.readline()):
                    raise ValueError('invalid cookie header')
                for line in input_file:
                    if not line.strip() or line.startswith('#') and not line.startswith('#HttpOnly_'):continue
                    if len(line.rstrip('\r\n').split('\t'))!=7:raise ValueError('invalid cookie entry')
            jar = YoutubeDLCookieJar(str(cookie_source))
            jar.load(ignore_discard=True, ignore_expires=True)
        except Exception as error:
            raise ValueError('Cookies 文件不是有效的 Netscape cookies.txt 格式') from error
        shutil.copyfile(cookie_source, cookie_copy)
        options['cookiefile'] = str(cookie_copy)
        from browser_session import load_browser_session
        metadata=load_browser_session(cookie_source,proxy)
        if metadata.get('user_agent'): options['http_headers']={'User-Agent':metadata['user_agent']}
    if progress or cancel:
        last_progress = [0.0]
        def hook(data):
            check_cancel(cancel)
            if progress is None:
                return
            if data['status'] == 'downloading':
                now = time.monotonic()
                if now - last_progress[0] < .4:
                    return
                last_progress[0] = now
                total = data.get('total_bytes') or data.get('total_bytes_estimate')
                value = f"{data.get('downloaded_bytes', 0) / total:.0%}" if total else ''
                progress('正在下载 ' + value)
            elif data['status'] == 'finished':
                progress('下载完成，正在写入音频和歌曲信息')
        options['progress_hooks'] = [hook]
    return options


def _thumbnail(work, info):
    for entry in reversed(info.get('thumbnails') or []):
        filename = entry.get('filepath')
        if filename and Path(filename).is_file():
            return Path(filename)
    stem = str(info.get('id') or '')
    return next((p for p in work.glob('*') if p.stem == stem and p.suffix.lower() in ('.jpg', '.jpeg', '.png', '.webp')), None)


def fetch_tracks(url, work, ffmpeg, resource_dir, cookies=None, progress=None, *, quality='best', proxy=None,
                 cancel=None, allow_playlist=False, media_kind='audio'):
    """Yield complete downloads; YouTube playlist expansion is explicit opt-in."""
    url=normalize_media_url(url,allow_playlist=allow_playlist)
    platform = platform_for_url(url)
    if media_kind == 'video' and platform != 'YouTube':
        raise ValueError(f'{platform} 在此软件中支持音频提取。视频提取请使用 YouTube 视频链接。')
    options = build_options(work, ffmpeg, resource_dir, cookies, progress, quality=quality, proxy=proxy, cancel=cancel,
                            allow_playlist=allow_playlist and platform=='YouTube', media_kind=media_kind)
    if platform == 'Bandcamp':
        options['impersonate'] = ImpersonateTarget.from_str('firefox')
        options['ignore_no_formats_error'] = True
    check_cancel(cancel)
    with yt_dlp.YoutubeDL(options) as ydl:
        ydl.add_info_extractor(MetadataSoundcloudIE())
        ydl.add_info_extractor(MetadataBandcampIE())
        if platform == 'Bandcamp' and '/download' in urlsplit(url).path:
            yield from fetch_bandcamp_purchase(ydl, url, work, progress, quality=quality, cancel=cancel)
            return
        info = extract_checked(ydl, url, options['logger'], download=False)
        if info.get('is_live') or info.get('live_status') == 'is_upcoming':
            raise ValueError('请等待直播结束后再提取音频')
        if info.get('_type') in ('playlist', 'multi_video'):
            if not (platform=='Bandcamp' and urlsplit(url).path.startswith('/album/') or platform=='YouTube' and allow_playlist):
                raise ValueError('请添加单曲、视频或节目链接；播放列表需要勾选展开选项')
            entries = info.get('entries') or []
        else:
            entries = [info]
        for entry in entries:
            try:
                check_cancel(cancel)
                if not entry:
                    raise ValueError('列表中包含当前不可播放的曲目')
                if progress:
                    progress('正在提取：' + str(entry.get('title') or entry.get('id') or platform))
                if entry.get('_type') in ('url', 'url_transparent'):
                    entry = extract_checked(ydl, entry['url'], options['logger'], download=False)
                if entry.get('is_live') or entry.get('live_status') == 'is_upcoming':
                    raise ValueError('请等待直播结束后再提取')
                if not entry.get('formats'):
                    note = ('请使用公开曲目或有效的购买下载链接。' if platform == 'Bandcamp' else '')
                    raise ValueError(f'{platform} 未提供符合当前选项的媒体格式。' + note)
                downloaded = ydl.process_ie_result(entry, download=True)
                paths = [Path(path) for item in downloaded.get('requested_downloads', [])
                         if (path := item.get('filepath'))]
                path = next((p for p in paths if p.is_file() and p.stat().st_size), None)
                if path is None:
                    candidate = Path(ydl.prepare_filename(downloaded))
                    if candidate.is_file() and candidate.stat().st_size:
                        path = candidate
                if path is None:
                    raise ValueError('未找到完整的下载文件')
                downloaded['platform'] = platform
                downloaded['extraction_warnings'] = list(options['logger'].messages)
                if platform == 'Bandcamp':
                    fmt = downloaded.get('format_id') or ''
                    downloaded['source_access'] = '页面提供的下载音源' if fmt != 'mp3-128' else '公开播放音源'
                else:
                    downloaded['source_access'] = '平台视频' if media_kind == 'video' else '平台音源'
                yield DownloadedTrack(path, downloaded, _thumbnail(work, downloaded))
            except DownloadCancelled:
                raise
            except Exception as error:
                if platform=='YouTube' and 'not a bot' in str(error): raise
                if info.get("_type") not in ("playlist", "multi_video"):
                    raise
                yield DownloadFailure(str((entry or {}).get("title") or "专辑曲目"), clean_error(error))


def _read_url(ydl, url, limit=16 * 1024 * 1024, *, cancel=None):
    for attempt in range(3):
        check_cancel(cancel)
        try:
            with ydl.urlopen(Request(url)) as response:
                content = response.read(limit + 1)
            break
        except (RequestError, OSError) as error:
            if attempt == 2 or isinstance(error, HTTPError) and error.status not in (408,429,500,502,503,504):
                raise
            if cancel is not None:
                cancel.wait(attempt+1)
            else:
                time.sleep(attempt+1)
    if len(content) > limit:
        raise ValueError('下载页面大小异常')
    return content.decode('utf-8', 'replace')


def _bandcamp_download_url(url):
    p = urlsplit(url)
    host = (p.hostname or '').lower()
    if p.scheme not in ('http', 'https') or not any(host == d or host.endswith('.' + d) for d in ('bandcamp.com', 'bcbits.com')):
        raise ValueError('Bandcamp 返回了无效的下载地址')
    return url


def parse_download_status(payload):
    """Accept JSON or JSON inside Downloads.statResult(...), without eval."""
    decoder=json.JSONDecoder()
    for match in re.finditer(r'\{',payload):
        try:
            value,_=decoder.raw_decode(payload,match.start())
        except ValueError:
            continue
        if isinstance(value,dict) and any(key in value for key in ('download_url','retry_url','errortype','result')):
            return value
    raise ValueError('Bandcamp 下载准备接口没有返回有效状态，请重新打开下载页面后重试')


def purchase_formats(item):
    lossless_names = ('flac', 'wav', 'aiff-lossless', 'alac')
    result = []
    for name, value in (item.get('downloads') or {}).items():
        if not isinstance(value, dict) or not value.get('url'):
            continue
        rate = re.fullmatch(r'mp3-(\d+)', name)
        result.append({'format_id': name, 'ext': 'm4a' if name in ('alac', 'aac-hi') else name.split('-')[0],
                       'acodec': name.split('-')[0], 'vcodec': 'none',
                       'abr': int(rate.group(1)) if rate else None,
                       'lossless': name in lossless_names, 'format_note': value.get('description') or name})
    return result


def select_purchase_format(item, quality):
    available = {f['format_id']: f for f in purchase_formats(item)}
    if quality.startswith('format:'):
        chosen = quality[7:]
        if chosen not in available:
            raise ValueError('此购买页面没有提供所选音源规格，请重新查看规格')
    else:
        order = ('flac', 'wav', 'aiff-lossless', 'alac', 'mp3-320', 'mp3-v0', 'aac-hi', 'vorbis')
        if quality == 'lossless':
            order = order[:4]
        elif quality != 'best':
            if quality not in QUALITY_CHOICES:
                raise ValueError('未知的下载音源规格')
            order = tuple(name for name in order if name in available and 0 < (available[name].get('abr') or 0) <= int(quality))
        chosen = next((name for name in order if name in available), None)
        if chosen is None:
            raise ValueError('此下载页面没有提供符合所选规格的文件，请查看实际音源规格或选择最高可用')
    return (item['downloads'][chosen], available[chosen])


def inspect_source(url, work, ffmpeg, resource_dir, *, cookies=None, proxy=None, allow_playlist=False, media_kind='audio'):
    """Return user-visible metadata and formats, without persisting media URLs."""
    url=normalize_media_url(url,allow_playlist=allow_playlist)
    platform = platform_for_url(url)
    if media_kind == 'video' and platform != 'YouTube':
        raise ValueError(f'{platform} 在此软件中支持音频提取')
    options = build_options(work, ffmpeg, resource_dir, cookies, proxy=proxy,
                            allow_playlist=allow_playlist and platform=='YouTube', media_kind=media_kind)
    options.update(writethumbnail=False, extract_flat='in_playlist')
    if platform == 'Bandcamp':
        options['impersonate'] = ImpersonateTarget.from_str('firefox')
        options['ignore_no_formats_error'] = True
    with yt_dlp.YoutubeDL(options) as ydl:
        ydl.add_info_extractor(MetadataSoundcloudIE())
        ydl.add_info_extractor(MetadataBandcampIE())
        if platform == 'Bandcamp' and '/download' in urlsplit(url).path:
            if (urlsplit(url).hostname or '').endswith('bcbits.com'):
                raise ValueError('这是音频文件直链；查看可选规格请添加对应的 Bandcamp 下载页面链接')
            blob = data_attribute(_read_url(ydl, url), 'blob', {})
            items = blob.get('digital_items') or blob.get('download_items') or []
            if len(items) != 1:
                raise ValueError('请使用单个购买条目的下载页面链接')
            info = {'title': items[0].get('title'), 'artist': items[0].get('artist'),
                    'formats': purchase_formats(items[0])}
        else:
            info = extract_checked(ydl, url, options['logger'], download=False)
            if info.get('_type') in ('playlist', 'multi_video'):
                raise ValueError('专辑或播放列表可选择最高可用、仅无损或码率上限；查看实际规格请添加具体单曲或视频链接')
        formats = []
        if media_kind == 'video':
            for fmt in info.get('formats', []):
                if fmt.get('vcodec') not in (None, 'none') and not fmt.get('has_drm'):
                    formats.append({key: fmt.get(key) for key in ('format_id', 'ext', 'vcodec', 'width', 'height', 'fps')})
        else:
            for fmt in audio_formats(info):
                formats.append({key: fmt.get(key) for key in ('format_id', 'ext', 'acodec', 'abr', 'asr', 'audio_bit_depth', 'audio_channels', 'format_note', 'lossless')})
        if not formats:
            raise ValueError('页面未提供可用的音源规格')
        return {'platform': platform, 'title': info.get('track') or info.get('title') or platform,
                'artist': info.get('artist') or ', '.join(info.get('artists') or []) or info.get('uploader'),
                'album': info.get('album'), 'label': info.get('label'), 'formats': formats}


def fetch_bandcamp_purchase(ydl, url, work, progress=None, *, quality='best', cancel=None):
    """Resolve only download URLs actually supplied by a purchase/download page."""
    p = urlsplit(url)
    if (p.hostname or '').endswith('bcbits.com'):
        if quality != 'best':
            raise ValueError('文件直链只有一个实际规格；更换规格请使用对应的 Bandcamp 下载页面链接')
        yield from _purchase_file(ydl, url, work, {}, progress, cancel=cancel)
        return
    page = _read_url(ydl, url, cancel=cancel)
    blob = data_attribute(page, 'blob', {})
    items = blob.get('digital_items') or blob.get('download_items') or []
    if not items:
        raise ValueError('下载页面未提供文件，请使用购买邮件或收藏页中的有效下载链接。')
    for index, item in enumerate(items):
        check_cancel(cancel)
        selected, source_format = select_purchase_format(item, quality)
        download_url = _bandcamp_download_url(urljoin(url, unescape(selected['url'])))
        split = urlsplit(download_url)
        stat_url = urlunsplit((split.scheme, split.netloc, split.path.replace('/download/', '/statdownload/', 1),
                             urlencode(parse_qsl(split.query) + [('.vrs', '1')]), ''))
        if progress:
            progress('正在准备 Bandcamp 下载文件')
        for attempt in range(10):
            check_cancel(cancel)
            payload = _read_url(ydl, stat_url, cancel=cancel)
            status = parse_download_status(payload)
            failure = str(status.get('errortype') or '').lower()
            # For a page explicitly marked pure-free, the platform can return
            # ExpiredFreeDownloadError plus its own refresh/download URL.
            # Follow only that supplied URL; no signatures or purchase data are generated.
            free_refresh = failure == 'expiredfreedownloaderror' and item.get('is_pure_free') is True
            if not free_refresh and any(word in failure for word in ('expir','permission','auth','purchase','notfound','invalid')):
                raise ValueError('Bandcamp 下载链接已失效或没有权限，请从购买页重新复制有效下载链接')
            ready = status.get('download_url') or status.get('retry_url')
            if ready:
                break
            if status.get('errortype'):
                raise ValueError('Bandcamp 下载链接已失效或没有权限，请从购买页重新复制下载链接')
            if cancel is not None:
                cancel.wait(2)
            else:
                time.sleep(2)
        else:
            raise ValueError('Bandcamp 文件尚未准备完成，请稍后重试')
        item_work = work / f'purchase-{index}'
        item_work.mkdir()
        for track in _purchase_file(ydl, _bandcamp_download_url(urljoin(download_url, ready)), item_work, item, progress, cancel=cancel):
            track.info.update({k: source_format.get(k) for k in ('format_id', 'acodec', 'abr')})
            yield track


def _purchase_file(ydl, url, work, item, progress=None, *, cancel=None):
    """Unpack an album without trusting archive paths; retain embedded masters."""
    payload = work / 'purchase.bin'
    if progress:
        progress('正在下载 Bandcamp 原始文件')
    with ydl.urlopen(Request(url)) as response, payload.open('wb') as out:
        expected = response.headers.get('Content-Length')
        while block := response.read(1024 * 1024):
            check_cancel(cancel)
            out.write(block)
            if progress:
                amount = payload.stat().st_size
                progress(f'正在下载 Bandcamp 原始文件：{amount / 1048576:.1f} MB' + (f' / {int(expected) / 1048576:.1f} MB' if expected else ''))
        if expected and payload.stat().st_size != int(expected):
            raise ValueError('Bandcamp 下载未完成，请重试')
        disposition = response.headers.get('Content-Disposition', '')
        content_type = response.headers.get('Content-Type', '')
    info = {'platform': 'Bandcamp', 'source_access': '下载链接提供的文件',
            'webpage_url': public_url(item.get('page_url') or url),
            'album': item.get('album_title') or (item.get('title') if item.get('type') in ('a','album') else None),
            'artist': item.get('artist')}
    cover = None
    art_id = str(item.get('art_id') or '')
    if art_id.isdigit():
        try:
            with ydl.urlopen(Request(f'https://f4.bcbits.com/img/a{art_id}_0.jpg')) as response:
                data=response.read(20*1024*1024+1)
            if len(data)<=20*1024*1024:
                cover=work/'purchase-cover.jpg';cover.write_bytes(data)
        except (RequestError,OSError):
            info['extraction_warnings']=['无法下载页面封面，优先保留音频内已有封面']
    if zipfile.is_zipfile(payload):
        with zipfile.ZipFile(payload) as archive:
            if cover is None:
                art=next((e for e in archive.infolist() if Path(e.filename).name.lower() in ('cover.jpg','cover.png','folder.jpg','front.jpg') and e.file_size<=20*1024*1024),None)
                if art:
                    cover=work/('archive-cover'+Path(art.filename).suffix.lower());cover.write_bytes(archive.read(art))
            entries = [e for e in archive.infolist() if not e.is_dir() and Path(e.filename).suffix.lower() in AUDIO_SUFFIXES
                       and '__MACOSX' not in e.filename]
            if not entries:
                raise ValueError('Bandcamp 压缩包中没有支持的音频文件')
            for number, entry in enumerate(entries):
                check_cancel(cancel)
                audio = work / f'track-{number}{Path(entry.filename).suffix.lower()}'
                with archive.open(entry) as src, audio.open('wb') as target:
                    shutil.copyfileobj(src, target)
                yield DownloadedTrack(audio, {**info, 'fallback_title': Path(entry.filename).stem}, cover)
    else:
        suffix = Path(urlsplit(url).path).suffix.lower()
        name = re.search(r'filename\*?=(?:UTF-8\x27\x27)?["\x27]?([^;"\r\n]+)', disposition, re.I)
        if name:
            from urllib.parse import unquote
            suffix = Path(unquote(name.group(1))).suffix.lower()
        if suffix not in AUDIO_SUFFIXES:
            from mutagen import File
            audio = File(payload)
            suffix = next((ext for mime, ext in [('audio/flac', '.flac'), ('audio/mpeg', '.mp3'), ('audio/mp4', '.m4a'),
                                                ('audio/x-flac', '.flac'), ('audio/x-wav', '.wav')]
                           if mime in (getattr(audio, 'mime', []) or [content_type])), None)
            if not suffix:
                raise ValueError('下载链接没有返回支持的音频文件，请从 Bandcamp 下载页重新复制链接')
        audio = work / ('master' + suffix)
        payload.rename(audio)
        yield DownloadedTrack(audio, {**info, 'fallback_title': item.get('title') or 'Bandcamp'}, cover)
