# SPDX-License-Identifier: GPL-3.0-or-later
"""Conversion jobs shared by the desktop front ends."""
from dataclasses import dataclass
from pathlib import Path
import re
from urllib.parse import urlsplit

import converter as core
from media_sources import DownloadCancelled, clean_error, needs_verification, normalize_media_url
from qq_audio import QQKeyRequired


BITRATES = ('32', '64', '96', '128', '192', '256', '320')
UNFINISHED = {'等待', '失败', '需要验证', '无法解码', '部分完成', '已停止'}
FILE_PATTERNS = (
    '*.ncm *.mp3 *.flac *.wav *.aiff *.aif *.ogg *.opus *.m4a *.aac '
    '*.webm *.mp4 *.mov *.mkv *.avi *.m4v *.qmc* *.mflac* *.mgg* *.mmp4* '
    '*.666c6163 *.6f6767 *.6d7033 *.6d3461 *.776176 *.tkm *.bkc*'
)


@dataclass
class Task:
    source: Path | str
    name: str
    state: str = '等待'
    message: str = ''
    result: dict | None = None


def link_source(raw, *, expand_playlists=False):
    raw = raw.strip()
    if '://' not in raw:
        raw = 'https://' + raw
    playlist = expand_playlists or urlsplit(raw).path == '/playlist'
    return normalize_media_url(raw, allow_playlist=playlist)


_MEDIA_LINK = re.compile(
    r"""(?:https?://|(?<![\w./@-])(?:[\w-]+\.)*(?:soundcloud\.com|mixcloud\.com|"""
    r"""youtube(?:-nocookie)?\.com|youtu\.be|bandcamp\.com|bcbits\.com)/)"""
    r"""[^\s<>"，；。、【】《》“”]+""", re.I)


def parse_links(text, *, expand_playlists=False):
    """Extract links in paste order, retaining signed query strings for downloads."""
    links = []
    invalid = 0
    for line in text.splitlines():
        candidates = _MEDIA_LINK.findall(re.sub(r'[,;](?=https?://)', ' ', line, flags=re.I))
        if line.strip() and not candidates:
            invalid += 1
        for raw in candidates:
            raw = raw.rstrip(".,;!?'）]}")
            while raw.endswith(')') and raw.count(')') > raw.count('('):
                raw = raw[:-1]
            try:
                links.append(link_source(raw, expand_playlists=expand_playlists))
            except ValueError:
                invalid += 1
    return links, invalid


def readable_error(error):
    message = clean_error(error)
    if needs_verification(message):
        return '平台当前要求验证，软件未取得可下载的链接。'
    if any(word in message.lower() for word in ('timed out', 'ssl_connect', 'connection', 'unable to download webpage')):
        if 'http error 404' not in message.lower():
            return '暂时连不上平台，请稍后重试。\n' + message
    return message


def process_jobs(jobs, export_args, *, online, media_kind, quality, overrides, events, cancel):
    completed = failed = 0
    try:
        for task_id, source in jobs:
            if cancel.is_set():
                break
            events.put(('working', task_id, ''))

            def progress(message, current=task_id):
                events.put(('progress', current, message))

            try:
                if online:
                    source_quality = overrides.get(source, quality) if media_kind == 'audio' else quality
                    result = core.download_audio(
                        source, *export_args, progress=progress, quality=source_quality, cancel=cancel,
                        media_kind=media_kind, allow_playlist=urlsplit(source).path == '/playlist',
                    )
                else:
                    result = core.convert(source, *export_args, progress=progress, cancel=cancel)
                events.put(('result', task_id, result))
                if result.get('partial'):
                    failed += 1
                elif not result.get('cancelled'):
                    completed += 1
            except DownloadCancelled:
                events.put(('stopped', task_id, '已停止'))
                break
            except QQKeyRequired as error:
                events.put(('error', task_id, ('无法解码', str(error), str(error))))
                failed += 1
            except Exception as error:
                state = '需要验证' if online and needs_verification(error) else '失败'
                events.put(('error', task_id, (state, readable_error(error), clean_error(error))))
                failed += 1
    finally:
        events.put(('done', None, (completed, failed)))


def apply_result(task, result, *, online):
    task.result = result
    state = '部分完成' if result.get('partial') else '已停止' if result.get('cancelled') else '完成'
    outputs = result.get('outputs') or [result['output']]
    source = (result.get('tracks') or [result])[0].get('source', {})
    if online and (title := source.get('title')) and len(outputs) == 1:
        task.name = f"{source.get('platform') or '网络'}   {title}"
    summary = f'{len(outputs)} 个文件' if len(outputs) > 1 else Path(outputs[0]).name
    return state, summary


def task_details(task):
    result = task.result or {}
    outputs = result.get('outputs') or [result.get('output')]
    notes = dict.fromkeys((*result.get('warnings', []), *result.get('errors', [])))
    lines = [task.name, f'{task.state}   {task.message}'.strip()]
    lines.extend(str(output) for output in outputs if output)
    lines.extend(notes)
    return '\n\n'.join(lines)
