# SPDX-License-Identifier: GPL-3.0-or-later
"""Audio conversion and online audio extraction.
NCM container layout reference: taurusxin/ncmdump. Source files are never modified.
"""
from __future__ import annotations
import argparse
import base64
import errno
import io
import json
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import tempfile
import sys

from Crypto.Cipher import AES
from Crypto.Util.Padding import unpad
from PIL import Image
from mutagen import File as AudioFile, MutagenError
from mutagen.wave import WAVE
from mutagen.aiff import AIFF
from mutagen.mp3 import MP3
from mutagen.flac import FLAC, Picture
from mutagen.oggvorbis import OggVorbis
from mutagen.oggopus import OggOpus
from mutagen.mp4 import MP4, MP4Cover
from mutagen.id3 import TIT2, TPE1, TALB, APIC, TRCK, TCON, TPUB
from qq_audio import QQ_SUFFIXES, is_qq_file

APP_NAME = 'DJ工作台'
APP_VERSION = '1.3.0'
SOURCE_TAG = '----:com.apple.iTunes:DJWORKBENCH_SOURCE'
FORMATS = ('WAV', 'FLAC', 'MP3', 'OGG', 'M4A', 'AIFF', 'OPUS', '原格式')
VIDEO_CONTAINERS = {'.webm', '.mp4', '.mov', '.mkv', '.avi', '.m4v'}
INPUT_SUFFIXES = {'.ncm', '.mp3', '.flac', '.wav', '.aiff', '.aif', '.ogg', '.opus', '.m4a', '.aac'} | VIDEO_CONTAINERS
INPUT_SUFFIXES |= QQ_SUFFIXES
RATE_VALUES = ('与源一致', '8000', '11025', '12000', '16000', '22050', '24000', '32000', '44100', '48000', '88200', '96000')
APP_DIR = Path(sys.executable).parent if getattr(sys, 'frozen', False) else Path(__file__).parent
RESOURCE_DIR = Path(getattr(sys, '_MEIPASS', APP_DIR))
ON_MAC = sys.platform == 'darwin'
DEFAULT_OUTPUT = (Path.home() / 'Music' if ON_MAC else APP_DIR) / 'NCM 转换结果'


def ffmpeg_path():
    filename = 'ffmpeg.exe' if os.name == 'nt' else 'ffmpeg'
    bundled = RESOURCE_DIR / 'vendor' / filename
    if bundled.is_file():
        return str(bundled)
    installed = shutil.which('ffmpeg')
    if installed:
        return installed
    raise RuntimeError('找不到 FFmpeg。请使用打包版，或将 FFmpeg 加入 PATH。')

def read_exact(f, n):
    b = f.read(n)
    if len(b) != n:
        raise ValueError('NCM 文件截断或损坏')
    return b

def u32(f):
    return struct.unpack('<I', read_exact(f, 4))[0]

def block(f, limit):
    n = u32(f)
    if n > limit:
        raise ValueError('NCM 头部长度异常')
    return read_exact(f, n)

def unpack_ncm(path, folder):
    with path.open('rb') as f:
        if read_exact(f, 8) != b'CTENFDAM':
            raise ValueError('不是有效的 NCM 文件')
        read_exact(f, 2)
        key = block(f, 1024 * 1024)
        key = unpad(AES.new(bytes.fromhex('687A4852416D736F356B496E62617857'), AES.MODE_ECB).decrypt(bytes(x ^ 0x64 for x in key)), 16)
        if not key.startswith(b'neteasecloudmusic'):
            raise ValueError('无法解析 NCM 音频密钥')
        key = key[17:]
        if not key:
            raise ValueError('NCM 音频密钥为空')
        enc_meta = block(f, 16 * 1024 * 1024)
        meta = {}
        if enc_meta:
            decoded = bytes(x ^ 0x63 for x in enc_meta)
            raw = unpad(AES.new(bytes.fromhex('2331346C6A6B5F215C5D2630553C2728'), AES.MODE_ECB).decrypt(base64.b64decode(decoded[22:])), 16)
            raw = raw.split(b':', 1)[1]
            meta = json.loads(raw.decode('utf-8'))
            if 'mainMusic' in meta:
                meta = meta['mainMusic']
        read_exact(f, 5)
        capacity, size = u32(f), u32(f)
        if size > capacity or capacity > 64 * 1024 * 1024:
            raise ValueError('NCM 封面长度异常')
        cover = read_exact(f, size)
        read_exact(f, capacity - size)
        mime = None
        if cover:
            with Image.open(io.BytesIO(cover)) as im:
                mime = Image.MIME.get(im.format)
                im.verify()
            if mime not in ('image/jpeg', 'image/png'):
                raise ValueError('封面不是受支持的 JPEG/PNG')
        box = list(range(256))
        j = 0
        for i in range(256):
            j = (j + box[i] + key[i % len(key)]) & 255
            box[i], box[j] = box[j], box[i]
        stream = bytes(box[(box[(i + 1) & 255] + box[(box[(i + 1) & 255] + ((i + 1) & 255)) & 255]) & 255] for i in range(256))
        # Each byte position uses a 256-byte repeating XOR pattern.
        payload = folder / 'decoded.audio'
        offset = 0
        with payload.open('wb') as out:
            while data := f.read(1024 * 1024):
                buf = bytearray(data)
                for i in range(256):
                    part = buf[i::256]
                    buf[i::256] = part.translate(bytes(x ^ stream[(offset + i) & 255] for x in range(256)))
                out.write(buf)
                offset += len(data)
        # Use the parsed audio type so FLAC with a leading ID3 tag is recognized.
        probe = AudioFile(payload)
        if isinstance(probe, FLAC):
            original_format = 'flac'
        elif isinstance(probe, MP3):
            original_format = 'mp3'
        else:
            raise ValueError('NCM 中的音频不是受支持的 FLAC 或 MP3')
        return payload, original_format, meta, cover, mime

def write_tags(path, title, artists, album, cover, mime, extra=None):
    extra = extra or {}
    fmt = path.suffix.lower()
    if fmt in ('.wav', '.mp3', '.aiff', '.aif'):
        cls = {'.wav': WAVE, '.mp3': MP3, '.aiff': AIFF, '.aif': AIFF}[fmt]
        a = cls(path)
        if a.tags is None:
            a.add_tags()
        for name in ('TIT2', 'TPE1', 'TALB', 'APIC', 'TRCK', 'TCON', 'TPUB'):
            a.tags.delall(name)
        if title: a.tags.add(TIT2(encoding=1, text=[title]))
        if artists: a.tags.add(TPE1(encoding=1, text=['/'.join(artists)]))
        if album: a.tags.add(TALB(encoding=1, text=[album]))
        if cover: a.tags.add(APIC(encoding=1, type=3, mime=mime, desc='Front cover', data=cover))
        for key, cls in [("tracknumber", TRCK), ("genre", TCON), ("label", TPUB)]:
            if extra.get(key): a.tags.add(cls(encoding=1, text=[str(extra[key])]))
        a.save(v2_version=3)
    elif fmt == '.flac':
        a = FLAC(path)
        for k, v in [('title', [title]), ('artist', artists), ('album', [album])]:
            if any(v): a[k] = v
        a.clear_pictures()
        if cover: a.add_picture(picture(cover, mime))
        for key in ("tracknumber", "genre", "label"):
            if extra.get(key): a[key] = [str(extra[key])]
        a.save()
    elif fmt in ('.ogg', '.opus'):
        a = AudioFile(path)
        for k, v in [('title', [title]), ('artist', artists), ('album', [album])]:
            if any(v): a[k] = v
        if cover: a['metadata_block_picture'] = [base64.b64encode(picture(cover, mime).write()).decode('ascii')]
        for key in ("tracknumber", "genre", "label"):
            if extra.get(key): a[key] = [str(extra[key])]
        a.save()
    elif fmt == '.m4a':
        a = MP4(path)
        for k, v in [('\xa9nam', [title]), ('\xa9ART', artists), ('\xa9alb', [album])]:
            if any(v): a[k] = v
        if extra.get('tracknumber'):
            track = str(extra['tracknumber'])
            if re.fullmatch(r'\d+(?:/\d+)?', track):
                parts = track.split('/')
                a['trkn'] = [(int(parts[0]), int(parts[1]) if len(parts)>1 else 0)]
            a['----:com.apple.iTunes:TRACKNUMBER'] = [track.encode('utf-8')]
        if extra.get('genre'): a['\xa9gen'] = [str(extra['genre'])]
        if extra.get('label'): a['----:com.apple.iTunes:LABEL'] = [str(extra['label']).encode()]
        if cover: a['covr'] = [MP4Cover(cover, imageformat=MP4Cover.FORMAT_PNG if mime == 'image/png' else MP4Cover.FORMAT_JPEG)]
        a.save()

def picture(data, mime):
    p = Picture()
    p.type, p.mime, p.data = 3, mime, data
    with Image.open(io.BytesIO(data)) as im:
        p.width, p.height, p.depth = im.width, im.height, len(im.getbands()) * 8
    return p

def probe_audio(path):
    try:
        return AudioFile(path)
    except (MutagenError, ValueError, EOFError):
        # A streamed AAC payload can have an .m4a name before FFmpeg remuxes it.
        return None


def read_tags(path):
    a = probe_audio(path)
    if a is None:
        return [], [], [], []
    if isinstance(a, (WAVE, MP3, AIFF)):
        def val(k): return list(a.tags[k].text) if a.tags and k in a.tags else []
        return val('TIT2'), val('TPE1'), val('TALB'), [p.data for p in a.tags.getall('APIC')] if a.tags else []
    if isinstance(a, MP4):
        return a.get('\xa9nam', []), a.get('\xa9ART', []), a.get('\xa9alb', []), [bytes(x) for x in a.get('covr', [])]
    pics = [x.data for x in a.pictures] if isinstance(a, FLAC) else [Picture(base64.b64decode(x)).data for x in a.get('metadata_block_picture', [])]
    return a.get('title', []), a.get('artist', []), a.get('album', []), pics


def read_extra(path):
    a = probe_audio(path)
    extra = {}
    if a is None:
        return extra
    if isinstance(a, (WAVE, MP3, AIFF)):
        for key, tag in [('tracknumber', 'TRCK'), ('genre', 'TCON'), ('label', 'TPUB')]:
            if a.tags and tag in a.tags:
                extra[key] = str(a.tags[tag])
    elif isinstance(a, MP4):
        if a.get('trkn'):
            number, total = a['trkn'][0]
            extra['tracknumber'] = f'{number}/{total}' if total else str(number)
        for key, tag in [('tracknumber', 'TRACKNUMBER'), ('label', 'LABEL')]:
            if a.get('----:com.apple.iTunes:' + tag):
                extra[key] = bytes(a['----:com.apple.iTunes:' + tag][0]).decode('utf-8', 'replace')
        if a.get('\xa9gen'):
            extra['genre'] = a['\xa9gen'][0]
    else:
        for key in ('tracknumber', 'genre', 'label'):
            if a.get(key):
                extra[key] = a[key][0]
        if not extra.get('label') and a.get('organization'):
            extra['label'] = a['organization'][0]
        if not extra.get('label') and a.get('publisher'):
            extra['label'] = a['publisher'][0]
        total = a.get('tracktotal') or a.get('totaltracks')
        if total and extra.get('tracknumber') and '/' not in str(extra['tracknumber']):
            extra['tracknumber'] = str(extra['tracknumber']) + '/' + str(total[0])
    return extra


def normalize_cover(data):
    with Image.open(io.BytesIO(data)) as im:
        if im.format in ('JPEG', 'PNG'):
            return data, Image.MIME[im.format]
        output = io.BytesIO()
        im.convert('RGB').save(output, 'JPEG', quality=95)
        return output.getvalue(), 'image/jpeg'

def safe_name(name):
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', name).strip(' .')[:150]
    if not name or name.split('.')[0].upper() in {'CON','PRN','AUX','NUL',*(f'COM{i}' for i in range(1,10)),*(f'LPT{i}' for i in range(1,10))}:
        name = '_' + name
    return name

def publish_file(staged, target):
    if os.name == 'nt':
        staged.rename(target)  # Windows rename refuses an existing target.
        return
    try:
        os.link(staged, target)
    except OSError as error:
        if error.errno not in (errno.ENOTSUP, errno.EOPNOTSUPP, errno.EPERM):
            raise
        # Filesystems such as exFAT lack hard links. Claim the name before replacing it.
        with target.open('xb'):
            pass
        try:
            staged.replace(target)
        except OSError:
            target.unlink(missing_ok=True)
            raise


def publish_bundle(audio, outdir, sidecars):
    """Publish sidecars first and audio last; never replace an existing file."""
    count = 0
    while True:
        stem = audio.stem + (f' ({count})' if count else '')
        target = outdir / (stem + audio.suffix)
        created = []
        try:
            # Keep staging originals available if a concurrent task claims a name.
            for suffix, source in sidecars.items():
                destination = Path(str(target) + suffix)
                with source.open('rb') as input_file, destination.open('xb') as output:
                    created.append(destination)
                    shutil.copyfileobj(input_file, output)
            publish_file(audio, target)
            return target
        except FileExistsError:
            for path in created:
                path.unlink(missing_ok=True)
            count += 1
        except Exception:
            for path in created:
                path.unlink(missing_ok=True)
            raise


def convert(source, outdir, fmt='WAV', bitrate=320, rate=0, depth=24, *, metadata=None, qq_keys=None, progress=None, cancel=None):
    source, outdir = Path(source).expanduser(), Path(outdir).expanduser()
    if fmt not in FORMATS: raise ValueError('未知输出格式')
    outdir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.ncm-', dir=outdir) as tmp:
        work = Path(tmp)
        extra = {}
        warnings = []
        if metadata is not None:
            audio, original = source, metadata.get('native_ext') or source.suffix.lstrip('.').lower()
            meta = {'musicName': metadata['title'], 'artist': [[x] for x in metadata['artists']], 'album': metadata.get('album')}
            extra = metadata.get('extra') or {}
            cover, mime = metadata.get('cover'), metadata.get('mime')
        elif source.suffix.lower() == '.ncm':
            audio, original, meta, cover, mime = unpack_ncm(source, work)
            extra = read_extra(audio)
            for key, value in [('tracknumber', meta.get('trackNumber') or meta.get('track')),
                               ('genre', meta.get('genre')), ('label', meta.get('publisher'))]:
                if value: extra[key] = str(value)
        else:
            audio=source
            if is_qq_file(source):
                from qq_audio import decode_qq
                decoded=decode_qq(source,work,key_file=qq_keys,progress=progress,cancel=cancel)
                audio = decoded.path
                warnings.extend(decoded.warnings)
            original = audio.suffix.lstrip('.').lower()
            t, ar, al, pics = read_tags(audio)
            meta = {'musicName': t[0] if t else source.stem, 'artist': [[x] for x in ar], 'album': al[0] if al else ''}
            cover = pics[0] if pics else None
            mime = None
            if cover:
                cover, mime = normalize_cover(cover)
            extra = read_extra(audio)
        needs_remux = audio.suffix.lower() in VIDEO_CONTAINERS | {'.aac'}
        if fmt == '原格式' and needs_remux:
            codec = str((metadata or {}).get('acodec') or '')
            if not codec:
                probe = subprocess.run([ffmpeg_path(), '-hide_banner', '-i', str(audio)], capture_output=True,
                                       creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
                match = re.search(r'Audio: (\w+)', probe.stderr.decode('utf-8', 'replace'))
                codec = match.group(1) if match else ''
            original = ('opus' if 'opus' in codec else 'ogg' if 'vorbis' in codec else 'mp3' if codec.startswith('mp3')
                        else 'flac' if codec == 'flac' else 'wav' if codec.startswith('pcm_') else 'm4a')
        title = str(meta.get('musicName') or source.stem)
        artists = [str(x[0]) for x in meta.get('artist', []) if x and x[0]]
        album = str(meta.get('album') or '')
        suffix = original if fmt == '原格式' else fmt.lower()
        name = safe_name(('; '.join(artists) + ' - ' if artists else '') + title)
        staged = work / ('output.' + suffix)
        if fmt == '原格式' and not needs_remux and metadata is None:
            if is_qq_file(source):
                if progress:
                    progress('正在检查解码后的音频')
                checked = subprocess.run([ffmpeg_path(), '-v', 'error', '-xerror', '-nostdin', '-i', str(audio),
                                          '-map', '0:a:0', '-f', 'null', '-'], capture_output=True,
                                         creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
                if checked.returncode:
                    raise ValueError('解码后的音频无法完整播放，请检查源文件是否损坏')
            shutil.copyfile(audio, staged)
        else:
            encoders = {'WAV': ['-c:a', f'pcm_s{depth}le'], 'AIFF': ['-c:a', f'pcm_s{depth}be'], 'FLAC': ['-c:a', 'flac'], 'MP3': ['-c:a', 'libmp3lame', '-b:a', f'{bitrate}k'], 'OGG': ['-c:a', 'libvorbis', '-q:a', '6'], 'M4A': ['-c:a', 'aac', '-b:a', f'{bitrate}k'], 'OPUS': ['-c:a', 'libopus', '-b:a', f'{bitrate}k'], '原格式': ['-c:a', 'copy']}
            cmd = [ffmpeg_path(), '-v', 'error', '-nostdin', '-y']
            if is_qq_file(source):
                cmd.append('-xerror')
            cmd += ['-i', str(audio), '-map', '0:a:0', '-map_metadata', '-1', '-vn']
            if fmt == 'OPUS': cmd += ['-ar', '48000']
            elif rate and fmt != '原格式': cmd += ['-ar', str(rate)]
            if fmt == 'WAV':
                # Let FFmpeg write one RIFF INFO list for Windows property readers.
                for key, value in [('title', title), ('artist', '; '.join(artists)), ('album', album), ('track', extra.get('tracknumber')), ('genre', extra.get('genre'))]:
                    if value:
                        cmd.extend(['-metadata', f'{key}={value}'])
            def encode(args):
                return subprocess.run(
                    [*cmd, *args, str(staged)], stdin=subprocess.DEVNULL, capture_output=True,
                    creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
                )

            # Remux downloaded AAC at the default settings to avoid a lossy second pass.
            codec = str((metadata or {}).get('acodec') or '').lower()
            copy_aac = (metadata is not None and fmt == 'M4A' and not rate and bitrate == 320
                        and codec.startswith(('aac', 'mp4a.40.')))
            proc = encode(['-c:a', 'copy'] if copy_aac else encoders[fmt])
            if copy_aac and proc.returncode:
                proc = encode(encoders[fmt])
            if fmt == 'OPUS' and proc.returncode:
                # libopus caps bitrate by the number of channels in the input.
                limit = re.search(rb'\[libopus [^\]]+\] The bit rate \d+ bps is unsupported\. '
                                  rb'Please choose a value between \d+ and (\d+)', proc.stderr)
                if limit and int(limit[1]) < bitrate * 1000:
                    maximum = int(limit[1])
                    proc = encode(['-c:a', 'libopus', '-b:a', str(maximum)])
                    warnings.append(f'Opus 已使用该音轨支持的最高编码码率 {maximum // 1000} kbps')
            if proc.returncode: raise RuntimeError(proc.stderr.decode('utf-8', 'replace')[-2000:])
        write_tags(staged, title, artists, album, cover, mime, extra)
        t, ar, al, pics = read_tags(staged)
        expected_artists = ['/'.join(artists)] if suffix in ('wav', 'mp3', 'aiff', 'aif') else artists
        if t != [title]:
            raise ValueError('标题回读失败')
        if artists and ar != expected_artists:
            raise ValueError('艺术家回读失败')
        if album and al != [album]:
            raise ValueError('专辑回读失败')
        if cover and cover not in pics:
            raise ValueError('封面回读失败')
        reread = read_extra(staged)
        for key in ('tracknumber', 'genre', 'label'):
            if extra.get(key) and str(extra[key]) != str(reread.get(key)):
                raise ValueError(f'歌曲信息回读失败：{key}')
        if not cover: warnings.append('源音频未提供封面')
        if not artists: warnings.append('源音频未提供艺术家')
        if not album: warnings.append('源音频未提供专辑')
        # The staging directory is on the output drive. Publish the complete file
        # in one operation and use a new name if another conversion got there first.
        count = 0
        while True:
            stem = f'{name} ({count})' if count else name
            target = outdir / f'{stem}.{suffix}'
            try:
                publish_file(staged, target)
                break
            except FileExistsError:
                count += 1
        return {'output': str(target.resolve()), 'warnings': warnings}

def embed_m4a_source(path, source):
    """Keep the full sanitized extraction record and searchable player tags together."""
    tags = MP4(path)
    record = json.dumps(source, ensure_ascii=False).encode('utf-8')
    tags[SOURCE_TAG] = [record]
    if source.get('webpage_url'):
        tags['\xa9cmt'] = [' · '.join(filter(None, (source.get('platform'), source['webpage_url'])))]
        tags['----:com.apple.iTunes:SOURCE'] = [source['webpage_url'].encode()]
    if source.get('album_artist'):
        tags['aART'] = [str(source['album_artist'])]
    date = str(source.get('release_date') or source.get('release_year') or '')
    if re.fullmatch(r'\d{8}', date):
        date = f'{date[:4]}-{date[4:6]}-{date[6:]}'
    if date:
        tags['\xa9day'] = [date]
    bpm = str(source.get('bpm') or '')
    if re.fullmatch(r'\d{1,3}(?:\.\d+)?', bpm) and 0 < round(float(bpm)) < 1000:
        tags['tmpo'] = [round(float(bpm))]
    for key in ('isrc', 'initialkey'):
        if source.get(key):
            tags['----:com.apple.iTunes:' + key.upper()] = [str(source[key]).encode()]
    tags.save()
    if MP4(path).get(SOURCE_TAG) != [record]:
        raise ValueError('来源信息回读失败')


def export_downloaded_track(track, outdir, staging, fmt, bitrate, rate, depth, quality, progress):
    from media_sources import public_url
    info = track.info
    embedded = read_tags(track.path)
    purchased = info.get('source_access') == '下载链接提供的文件'
    title = (embedded[0][0] if purchased and embedded[0] else None) or info.get('track') or info.get('title') or next(iter(embedded[0]), '') or info.get('fallback_title') or '音频'
    artists = (embedded[1] if purchased else None) or info.get('artists') or info.get('artist') or embedded[1] or info.get('uploader') or []
    if isinstance(artists, str): artists = [artists]
    artists = [str(x) for x in artists if x]
    if info.get('platform') == 'Mixcloud' and info.get('uploader'):
        artists = [info['uploader']]
    album = (embedded[2][0] if purchased and embedded[2] else None) or info.get('album') or next(iter(embedded[2]), '')
    cover = embedded[3][0] if embedded[3] else None
    if track.cover:
        cover = track.cover.read_bytes()
    mime = None
    cover_warning = None
    if cover:
        try:
            cover, mime = normalize_cover(cover)
        except (OSError, ValueError) as error:
            cover = None
            cover_warning = '平台封面无法解析，音频和其他歌曲信息已保留'
    extra = read_extra(track.path)
    genres = info.get('genres') or ([info['genre']] if info.get('genre') else [])
    if not genres and info.get('platform') in ('Bandcamp', 'Mixcloud'):
        genres = info.get('tags') or []
    if isinstance(genres, str): genres = [genres]
    for key, value in [('tracknumber', info.get('track_number')), ('genre', ', '.join(str(x) for x in genres)),
                       ('label', info.get('label') or info.get('publisher'))]:
        if isinstance(value, (str, int, float)) and str(value) and not (purchased and extra.get(key)):
            extra[key] = str(value)
    metadata = dict(title=str(title), artists=artists, album=str(album), cover=cover, mime=mime,
                    extra=extra, acodec=info.get('acodec'))
    if progress: progress('正在转换：' + str(title))
    result = convert(track.path, staging, fmt, bitrate, rate, depth, metadata=metadata)
    source = {k: info.get(k) for k in ('platform', 'source_access', 'format_id', 'format', 'acodec', 'abr', 'asr', 'audio_channels', 'duration')}
    source.update(title=title, artists=artists, album=album, **extra,
                  webpage_url=public_url(info.get('webpage_url') or ''), requested_quality=quality,
                  output_format=Path(result['output']).suffix.lstrip('.'))
    for key in ('tracknumber','genre','label'):
        source.setdefault(key,'')
    original = probe_audio(track.path)
    if original is not None and original.info:
        source['asr'] = getattr(original.info, 'sample_rate', None) or source['asr']
        codec = getattr(original.info, 'codec', None) or ''
        source['source_bits_per_sample'] = (getattr(original.info, 'bits_per_sample', None)
                                            if isinstance(original,(FLAC,WAVE,AIFF)) or codec.startswith('alac') else None)
        source['abr'] = (getattr(original.info, 'bitrate', 0) or 0) / 1000 or source['abr']
        source['duration'] = getattr(original.info, 'length', None) or source['duration']
        source['acodec'] = getattr(original.info, 'codec', None) or ({FLAC:'flac', MP3:'mp3', OggOpus:'opus', OggVorbis:'vorbis'}.get(type(original))) or source['acodec']
    output = Path(result['output'])
    encoded = probe_audio(output)
    if encoded is not None and encoded.info:
        output_bits = (getattr(encoded.info,'bits_per_sample',None) if isinstance(encoded,(FLAC,WAVE,AIFF))
                       or str(getattr(encoded.info,'codec','')).startswith('alac') else None)
        source.update(output_sample_rate=getattr(encoded.info,'sample_rate',None),
                      output_bits_per_sample=output_bits,
                      output_bitrate=getattr(encoded.info,'bitrate',None))
    if output.suffix.lower() == '.m4a':
        source.update({k: info[k] for k in ('album_artist', 'release_date', 'release_year', 'upload_date',
                                             'bpm', 'initialkey', 'isrc') if info.get(k)})
        embed_m4a_source(output, source)
    result['output'] = str(publish_bundle(output, outdir, {}).resolve())
    description = source.get('acodec') or track.path.suffix.lstrip('.')
    if source.get('abr'): description += f" / {source['abr']:.0f} kbps"
    if source.get('asr'): description += f" / {source['asr']} Hz"
    if source.get('source_bits_per_sample'): description += f" / {source['source_bits_per_sample']} bit"
    result['warnings'].insert(0, str(info.get('source_access') or '') + '：' + description)
    for warning in info.get('extraction_warnings') or []:
        if warning not in result['warnings']: result['warnings'].append(warning)
    if cover_warning: result['warnings'].append(cover_warning)
    missing = [label for key,label in [('tracknumber','曲目编号'),('genre','流派'),('label','厂牌')] if not extra.get(key)]
    if missing: result['warnings'].append('平台未提供：'+'、'.join(missing))
    result['source'] = source
    return result


def export_downloaded_video(track, outdir, staging, quality):
    from media_sources import public_url

    # Verify that the merged container has a video stream and an audio stream.
    command = [ffmpeg_path(), '-v', 'error', '-nostdin', '-i', str(track.path),
               '-map', '0:v:0', '-map', '0:a:0', '-t', '0.1', '-c', 'copy', '-f', 'null', '-']
    checked = subprocess.run(command, capture_output=True, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    if checked.returncode:
        raise ValueError('下载的视频缺少可读取的画面或音轨')
    info = track.info
    title = info.get('title') or info.get('id') or '视频'
    staging.mkdir(exist_ok=True)
    output = staging / (safe_name(str(title)) + track.path.suffix.lower())
    track.path.replace(output)
    source = {key: info.get(key) for key in ('platform', 'title', 'uploader', 'width', 'height', 'fps',
                                            'vcodec', 'acodec', 'duration', 'format_id')}
    source.update(webpage_url=public_url(info.get('webpage_url') or ''), requested_quality=quality,
                  output_format=output.suffix.lstrip('.'))
    record = staging / (output.name + '.json')
    record.write_text(json.dumps(source, ensure_ascii=False, indent=2), encoding='utf-8')
    sidecars = {'.json': record}
    if track.cover:
        try:
            data, mime = normalize_cover(track.cover.read_bytes())
            suffix = '.cover.png' if mime == 'image/png' else '.cover.jpg'
            cover_file = staging / (output.name + suffix)
            cover_file.write_bytes(data)
            sidecars[suffix] = cover_file
        except (OSError, ValueError):
            pass
    final = publish_bundle(output, outdir, sidecars)
    resolution = f"{info['width']} × {info['height']}" if info.get('width') and info.get('height') else ''
    description = ' · '.join(part for part in (output.suffix[1:].upper(), resolution, info.get('vcodec')) if part)
    return {'output': str(final.resolve()), 'source': source, 'warnings': [description]}


def download_audio(url, outdir, fmt='M4A', bitrate=320, rate=0, depth=24, *, cookies=None,
                   progress=None, quality='best', proxy=None, cancel=None, allow_playlist=False, media_kind='audio'):
    """Download a public source and save audio or a complete video."""
    from media_sources import fetch_tracks, DownloadFailure, DownloadCancelled, clean_error
    outdir = Path(outdir).expanduser()
    outdir.mkdir(parents=True, exist_ok=True)
    results, errors = [], []
    cancelled = False
    with tempfile.TemporaryDirectory(prefix='.online-media-', dir=outdir) as tmp:
        work = Path(tmp)
        iterator = iter(fetch_tracks(url, work, ffmpeg_path(), RESOURCE_DIR, cookies, progress,
                                    quality=quality, proxy=proxy, cancel=cancel, allow_playlist=allow_playlist,
                                    media_kind=media_kind))
        try:
            for track in iterator:
                if isinstance(track, DownloadFailure):
                    errors.append(track.title + '：' + track.message)
                    continue
                try:
                    if media_kind == 'video':
                        result = export_downloaded_video(track, outdir, work / 'converted', quality)
                    else:
                        result = export_downloaded_track(track, outdir, work / 'converted', fmt, bitrate, rate, depth, quality, progress)
                    results.append(result)
                except Exception as error:
                    errors.append(clean_error(error))
                if cancel is not None and cancel.is_set():
                    cancelled = True
                    break
        except Exception as error:
            if isinstance(error, DownloadCancelled) or (cancel is not None and cancel.is_set()):
                cancelled = True
            else:
                errors.append(clean_error(error))
        finally:
            if hasattr(iterator, 'close'): iterator.close()
    if not results:
        if cancelled: raise DownloadCancelled('已停止')
        raise ValueError('；'.join(errors) or '未找到可提取的媒体')
    warnings = results[0]['warnings'] + ([f'已保存 {len(results)} 个文件'] if len(results) > 1 else [])
    if errors: warnings.append(f'另有 {len(errors)} 项失败：' + errors[0])
    if cancelled: warnings.append('已停止，已完成的文件已保留')
    return {'output': results[0]['output'], 'outputs': [r['output'] for r in results],
            'warnings': warnings, 'tracks': results, 'errors': errors, 'partial': bool(errors), 'cancelled': cancelled}


def download_soundcloud(*args, **kwargs):
    return download_audio(*args, **kwargs)


def gui():
    from desktop_app import run
    run()


def main():
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, 'reconfigure'):
            stream.reconfigure(encoding='utf-8', errors='replace')
    parser = argparse.ArgumentParser(description=f'{APP_NAME} · 链接提取与本地转换')
    parser.add_argument('--version', action='version', version=f'%(prog)s {APP_VERSION}')
    parser.add_argument('inputs', nargs='*')
    parser.add_argument('-o', '--output', type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument('-f', '--format', choices=FORMATS, help='默认链接用 M4A，本地转换用 WAV')
    parser.add_argument('--bitrate', type=int, choices=(32,64,96,128,192,256,320), default=320)
    parser.add_argument('--rate', type=int, choices=(0,8000,11025,12000,16000,22050,24000,32000,44100,48000,88200,96000), default=0)
    parser.add_argument('--depth', type=int, choices=(16,24,32), default=24)
    parser.add_argument('--cookies', type=Path, help='可选：Netscape 格式 cookies.txt')
    parser.add_argument('--qq-keys', type=Path, help='可选：QQ 音乐每文件 EKey / 原始密钥 JSON')
    parser.add_argument('--quality', default='best', help='下载音源：best（默认）、lossless、320/256/192/128/96/64，或 format:平台格式ID')
    parser.add_argument('--proxy', help='代理 URL；传入空字符串表示直连，省略时使用系统设置')
    parser.add_argument('--list-formats', action='store_true', help='查看网络链接的实际音源规格，不下载音频')
    parser.add_argument('--video', action='store_true', help='保存 YouTube 视频及音轨，--quality 设置画面高度上限')
    parser.add_argument('--youtube-playlist', action='store_true', help='显式展开 YouTube 普通播放列表')
    parser.add_argument('--report-json', type=Path, help='将转换结果写入 JSON')
    parser.add_argument('--diagnostics-json', type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.diagnostics_json:
        from importlib.metadata import version
        from media_sources import build_options
        from browser_session import find_browser
        try: browser_available = find_browser().is_file()
        except ValueError: browser_available = False
        with tempfile.TemporaryDirectory() as tmp:
            options = build_options(Path(tmp), ffmpeg_path(), RESOURCE_DIR)
        diagnostics = {'name': APP_NAME, 'version': APP_VERSION, 'ffmpeg': ffmpeg_path(),
                       'yt_dlp': version('yt-dlp'), 'ejs': version('yt-dlp-ejs'),
                       'js_runtimes': options.get('js_runtimes'),
                       'ejs_scripts': len(list((RESOURCE_DIR / 'yt_dlp_ejs').rglob('*.js'))),
                       'browser_verification_available':browser_available,
                       'qq_decoder_version':version('libtakiyasha')}
        args.diagnostics_json.write_text(json.dumps(diagnostics, indent=2), encoding='utf-8')
        return 0
    if not args.inputs:
        gui(); return 0
    inputs = []
    for value in args.inputs:
        if value.startswith(('http://', 'https://')):
            inputs.append(value)
        else:
            path = Path(value).expanduser()
            inputs.extend(sorted(p for p in path.rglob('*') if p.is_file() and p.suffix.lower() in INPUT_SUFFIXES)
                          if path.is_dir() else [path])
    inputs = list(dict.fromkeys(inputs))
    errors = 0; report = []
    if not inputs:
        print('没有找到支持的音频文件'); return 1
    from media_sources import clean_error, public_url
    for source in inputs:
        try:
            if isinstance(source, str):
                if args.list_formats:
                    from media_sources import inspect_source
                    with tempfile.TemporaryDirectory(prefix='audio-formats-') as tmp:
                        result = inspect_source(source,Path(tmp),ffmpeg_path(),RESOURCE_DIR,cookies=args.cookies,proxy=args.proxy,
                                                allow_playlist=args.youtube_playlist,media_kind='video' if args.video else 'audio')
                    report.append({'input':public_url(source),'ok':True,**result})
                    print(json.dumps(result,ensure_ascii=False,indent=2))
                    continue
                result = download_audio(source, args.output, args.format or 'M4A', args.bitrate, args.rate, args.depth,
                                        cookies=args.cookies,quality=args.quality,proxy=args.proxy,allow_playlist=args.youtube_playlist,
                                        media_kind='video' if args.video else 'audio')
            else:
                if args.list_formats: raise ValueError('查看音源规格需要网络链接')
                result = convert(source, args.output, args.format or 'WAV', args.bitrate, args.rate, args.depth,qq_keys=args.qq_keys)
            ok = not (result.get('partial') or result.get('cancelled'))
            if not ok: errors += 1
            report.append({'input': public_url(source) if isinstance(source,str) else str(source), 'ok': ok, **result})
            print('完成:', result['output'], '; '.join(result['warnings']))
        except Exception as error:
            message = clean_error(error)
            report.append({'input': public_url(source) if isinstance(source,str) else str(source), 'ok': False, 'error': message})
            print('失败:', message); errors += 1
    if args.report_json:
        args.report_json.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    return 1 if errors else 0


if __name__ == '__main__':
    raise SystemExit(main())
