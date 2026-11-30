# SPDX-License-Identifier: GPL-3.0-or-later
"""Streaming QMCv1/QMCv2 decoding of local audio files.

Crypto primitives: libtakiyasha (MIT). Public format constants are documented
in bczhc/qmc-dec and its qmc2-rust component (MIT/Apache-2.0).
Per-file external keys are read only from an explicitly selected JSON file.
"""
from __future__ import annotations

import base64
from dataclasses import dataclass
import json
from pathlib import Path
import re
import shutil
import threading

from libtakiyasha.qmc import probe_qmcv2
from libtakiyasha.qmc._qmcdataciphers import Mask128, HardenedRC4
from libtakiyasha.qmc._qmckeyciphers import QMCv2KeyEncryptV1, QMCv2KeyEncryptV2, make_core_key
from mutagen import File, MutagenError
from mutagen.flac import FLAC
from mutagen.mp3 import MP3
from mutagen.mp4 import MP4
from mutagen.oggopus import OggOpus
from mutagen.oggvorbis import OggVorbis
from mutagen.wave import WAVE
from mutagen.aiff import AIFF


LEGACY_SUFFIXES = {'.qmc', '.qmcflac', '.qmcogg', '.666c6163', '.6f6767', '.6d7033', '.6d3461', '.776176',
                   '.tkm', '.bkcmp3', '.bkcm4a', '.bkcflac', '.bkcwav', '.bkcogg', *(f'.qmc{i}' for i in range(10))}
QQ_SUFFIXES=LEGACY_SUFFIXES | {f'.{name}{suffix}' for name in ('mflac','mgg','mmp4') for suffix in ('',*'0123456789abcdefghijklmnopqrstuvwxyz')}
CORE_KEY=make_core_key(106,8)
GARBLE_KEYS=(b'386ZJY!@#*$%^&)(',b'**#!(#$%&^a1cZ,T')
_STATIC64=bytes.fromhex('c34ad6ca9067f752d8a166629f5b0900c35e95239f13117ed8923fbc90bb740ec347743d90aa3f51d8f411849fde951dc3c609d59ffa66f9d8f0f7a090a1d6f3')
LEGACY_MASK=bytes(_STATIC64[i if i<64 else (128-i)&63] for i in range(128))
_LOCK=threading.RLock()
MAX_KEY_BYTES=1024*1024


class QQKeyRequired(ValueError):
    pass


@dataclass
class DecodedQQ:
    path: Path
    scheme: str
    warnings: list[str]


def qq_suffix(path):
    suffixes = [suffix.lower() for suffix in Path(path).suffixes]
    if suffixes and suffixes[-1] in QQ_SUFFIXES:
        return suffixes[-1]
    if (len(suffixes) >= 2 and suffixes[-1] in ('.flac', '.ogg', '.mp3', '.m4a', '.wav', '.opus')
            and suffixes[-2] in QQ_SUFFIXES):
        return suffixes[-2]
    return None


def is_qq_file(path):
    return qq_suffix(path) is not None


def decode_ekey(value):
    try:
        data=base64.b64decode(value.strip().strip('\x00'),validate=True)
        if data.startswith(b'QQMusic EncV2,Key:'):
            return QMCv2KeyEncryptV2(CORE_KEY,GARBLE_KEYS).decrypt(data[18:])
        return QMCv2KeyEncryptV1(CORE_KEY).decrypt(data)
    except Exception as error:
        raise ValueError('QQ 音乐 EKey 格式或内容无效，请核对该文件对应的密钥') from error


def load_key_options(key_file, source, info=None):
    if not key_file:
        return {}
    path=Path(key_file).expanduser()
    if not path.is_file() or path.stat().st_size>4*1024*1024:
        raise ValueError('QQ 密钥配置文件不存在或超过大小限制')
    try:
        config=json.loads(path.read_text(encoding='utf-8-sig'))
        entries=config.get('files',config)
        names=[source.name,source.stem,str(source.resolve())]
        extra=getattr(info,'extra_info',None)
        for name in ('song_mid','song_id'):
            if getattr(extra,name,None): names.append(str(getattr(extra,name)))
        entry=next((entries[name] for name in names if name in entries), config.get('default',{}))
        if isinstance(entry,str): entry={'ekey':entry}
        if not isinstance(entry,dict): raise ValueError('invalid entry')
        return entry
    except (ValueError,TypeError,AttributeError) as error:
        raise ValueError('QQ 密钥配置应为 JSON，按文件名或歌曲 ID 填写 ekey / master_key_base64') from error


def _raw_key(options):
    if options.get('ekey'):
        return decode_ekey(options['ekey'])
    value=options.get('master_key_base64')
    if value:
        try: return base64.b64decode(value,validate=True)
        except Exception as error: raise ValueError('QQ 原始密钥不是有效的 Base64') from error
    return None


def _cipher_for_key(key):
    if len(key)==128: return Mask128(key)
    if len(key)==256: return Mask128.from_qmcv2_key256(key)
    if len(key)==512:
        if b'\0' in key: raise ValueError('该 QQ RC4 密钥类型暂不支持，请核对是否提供了正确的原始密钥')
        return HardenedRC4(key)
    raise ValueError('该 QQ 文件的密钥长度不受支持，请核对密钥是否对应此文件')


def _native_suffix(path):
    try:
        with Path(path).open('rb') as input_file: header=input_file.read(128)
        if header.startswith(b'OggS'):
            audio=OggOpus(path) if b'OpusHead' in header else OggVorbis(path)
        elif header.startswith(b'fLaC'): audio=FLAC(path)
        elif header[4:8]==b'ftyp': audio=MP4(path)
        elif header.startswith(b'RIFF') and header[8:12]==b'WAVE': audio=WAVE(path)
        elif header.startswith(b'FORM') and header[8:12] in (b'AIFF',b'AIFC'): audio=AIFF(path)
        else: audio=File(path)
    except (MutagenError,ValueError,EOFError): return None
    for cls,suffix in ((FLAC,'.flac'),(MP3,'.mp3'),(MP4,'.m4a'),(OggOpus,'.opus'),
                       (OggVorbis,'.ogg'),(WAVE,'.wav'),(AIFF,'.aiff')):
        if isinstance(audio,cls): return suffix
    return None


def decode_qq(source,work,*,key_file=None,progress=None,cancel=None):
    from media_sources import check_cancel
    source=Path(source);work=Path(work)
    if source.stat().st_size<16: raise ValueError('QQ 音乐文件为空、截断或不完整')
    decoded=work/'qq-decoded.audio'
    native=_native_suffix(source)
    if native:
        target=decoded.with_suffix(native);shutil.copyfile(source,target)
        return DecodedQQ(target,'普通音频',['该文件本身已是普通音频，直接保留源编码'])
    with _LOCK:
        check_cancel(cancel)
        size=source.stat().st_size
        with source.open('rb') as input_file:
            input_file.seek(-8,2);tail=input_file.read(8)
        if tail == b'musicex\0':
            raise QQKeyRequired('新版 QQ MusicEx 文件未内置解码密钥，无法仅凭此文件离线还原。')
        marker=tail[-4:]
        length=int.from_bytes(tail[:4],'big') if marker in (b'QTag',b'STag') else int.from_bytes(marker,'little')
        info=None
        if 0<length<=min(MAX_KEY_BYTES,size-8):
            try: info=probe_qmcv2(source)[1]
            except (ValueError,TypeError,UnicodeError): info=None
        options=load_key_options(key_file,source,info)
        raw_key=_raw_key(options)
        if info is not None:
            if raw_key is None and info.master_key_encrypted:
                try:
                    if info.master_key_encryption_ver==2:
                        raw_key=QMCv2KeyEncryptV2(CORE_KEY,GARBLE_KEYS).decrypt(info.master_key_encrypted)
                    else:
                        raw_key=QMCv2KeyEncryptV1(CORE_KEY).decrypt(info.master_key_encrypted)
                except Exception as error:
                    raise QQKeyRequired('无法解析此 QQ 文件的内置密钥。文件可能损坏或使用了更新的格式。') from error
            if raw_key is None:
                raise QQKeyRequired('该 QQ STag 文件未内置解码密钥，无法仅凭此文件离线还原。')
            cipher=_cipher_for_key(raw_key);data_size=info.cipher_data_len
            scheme=f'QMCv2 / {"RC4" if isinstance(cipher,HardenedRC4) else "Map"}'
        elif qq_suffix(source) in LEGACY_SUFFIXES:
            cipher=Mask128(raw_key or LEGACY_MASK);data_size=size;scheme='QMCv1'
        elif raw_key is not None:
            cipher=_cipher_for_key(raw_key);data_size=size;scheme='QMCv2 / 外部密钥'
        else:
            raise QQKeyRequired('此 QQ 文件没有可识别的内置密钥，无法仅凭此文件离线还原。')
        offset=0
        with source.open('rb') as input_file,decoded.open('wb') as output:
            while offset<data_size:
                check_cancel(cancel)
                block=input_file.read(min(1024*1024,data_size-offset))
                if not block: raise ValueError('QQ 音乐文件在解码时被截断')
                output.write(cipher.decrypt(block,offset));offset+=len(block)
                if progress: progress(f'正在解码 QQ 音乐：{offset/data_size:.0%}')
        suffix=_native_suffix(decoded)
        if not suffix:
            decoded.unlink(missing_ok=True)
            raise ValueError('QQ 解码结果不是可识别的音频：文件版本不支持、密钥不匹配或源文件损坏；未生成成品')
        target=decoded.with_suffix(suffix);decoded.rename(target)
        return DecodedQQ(target,scheme,[f'QQ 音乐 {scheme} 解码完成，已验证音频格式'])
