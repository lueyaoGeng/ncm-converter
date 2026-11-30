# SPDX-License-Identifier: GPL-3.0-or-later
"""User-initiated login in an isolated browser profile.

Never attach to the user's existing browser profile or scan its credentials.
Cookies are exported only when the user clicks the import button in the app.
"""
from __future__ import annotations

import json
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import time
from urllib.parse import urlsplit


COOKIE_DOMAINS = ('youtube.com', 'google.com', 'soundcloud.com', 'mixcloud.com', 'bandcamp.com', 'bcbits.com')


class BrowserProxyMismatch(ValueError):
    pass


def proxy_fingerprint(proxy):
    return hashlib.sha256(('system' if proxy is None else 'direct' if proxy=='' else proxy).encode('utf-8')).hexdigest()


def save_session_metadata(folder,proxy,version):
    metadata={'proxy_fingerprint':proxy_fingerprint(proxy),'user_agent':version.get('userAgent') or ''}
    path=folder/'session.json';staging=folder/'session.json.tmp'
    staging.write_text(json.dumps(metadata),encoding='utf-8');staging.replace(path)


def load_browser_session(cookie_file,proxy,*,folder=None):
    folder=Path(folder) if folder else session_directory()
    if Path(cookie_file).resolve() != (folder/'cookies.txt').resolve(): return {}
    path=folder/'session.json'
    if not path.is_file(): return {}
    try:
        if path.stat().st_size>16384: raise ValueError('invalid metadata')
        metadata=json.loads(path.read_text(encoding='utf-8'))
        if metadata.get('proxy_fingerprint')!=proxy_fingerprint(proxy):
            raise BrowserProxyMismatch('当前网络设置与浏览器验证时不同，请切回相同代理设置，或关闭专用窗口后重新验证')
        user_agent=metadata.get('user_agent') or ''
        if not isinstance(user_agent,str) or len(user_agent)>1024 or any(c in user_agent for c in '\r\n'):
            raise ValueError('invalid user agent')
        return {'user_agent':user_agent}
    except BrowserProxyMismatch: raise
    except (OSError,ValueError,TypeError) as error:
        raise ValueError('浏览器验证会话信息无效，请重新打开验证窗口并导入') from error


def session_directory():
    base = Path(os.environ.get('LOCALAPPDATA') or Path.home() / '.local' / 'share')
    return base / 'NCMConverter' / 'BrowserSession'


def find_browser():
    candidates = []
    for root in (os.environ.get('PROGRAMFILES'), os.environ.get('PROGRAMFILES(X86)'), os.environ.get('LOCALAPPDATA')):
        if root:
            candidates.extend([Path(root)/'Google/Chrome/Application/chrome.exe', Path(root)/'Microsoft/Edge/Application/msedge.exe'])
    candidates.extend(Path(path) for command in ('google-chrome', 'chromium', 'chromium-browser', 'msedge') if (path := shutil.which(command)))
    for path in candidates:
        if path.is_file(): return path
    raise ValueError('未找到 Chrome 或 Edge。仍可手动选择 Netscape 格式的 cookies.txt')


def read_endpoint(folder):
    path = folder / 'DevToolsActivePort'
    lines = path.read_text(encoding='utf-8').splitlines()
    if len(lines) < 2 or not lines[0].isdigit() or not lines[1].startswith('/devtools/browser/'):
        raise ValueError('浏览器会话尚未准备完成')
    port = int(lines[0])
    if not 0 < port < 65536:
        raise ValueError('浏览器会话端口无效')
    return f'ws://127.0.0.1:{port}{lines[1]}'


def cdp_call(endpoint, method, params=None):
    from websockets.sync.client import connect
    # Explicit proxy=None: the loopback debugging connection must stay local.
    with connect(endpoint, proxy=None, open_timeout=5, close_timeout=2, max_size=16*1024*1024) as socket:
        socket.send(json.dumps({'id':1,'method':method,'params':params or {}}))
        deadline=time.monotonic()+10
        while True:
            remaining=deadline-time.monotonic()
            if remaining<=0: raise TimeoutError('浏览器验证会话未及时响应，请重试')
            response=json.loads(socket.recv(timeout=min(8,remaining)))
            if response.get('id') != 1: continue
            if response.get('error'):
                raise ValueError('无法读取专用浏览器会话，请重新打开验证窗口')
            return response.get('result') or {}


def open_verification(url, *, proxy=None, folder=None):
    from media_sources import platform_for_url
    platform = platform_for_url(url)
    if proxy:
        parsed=urlsplit(proxy)
        if parsed.username or parsed.password:
            raise ValueError('浏览器验证请使用系统代理或不带账号密码的本地代理地址')
    folder = Path(folder) if folder else session_directory()
    folder.mkdir(parents=True,exist_ok=True)
    try:
        endpoint=read_endpoint(folder)
        version=cdp_call(endpoint,'Browser.getVersion')
        if (folder/'session.json').is_file():
            load_browser_session(folder/'cookies.txt',proxy,folder=folder)
        cdp_call(endpoint,'Target.createTarget',{'url':url})
        save_session_metadata(folder,proxy,version)
        return {'platform':platform,'folder':str(folder)}
    except BrowserProxyMismatch:
        raise
    except (OSError,ValueError,TimeoutError):
        pass
    command=[str(find_browser()),'--user-data-dir='+str(folder),'--remote-debugging-port=0',
             '--no-first-run','--no-default-browser-check','--new-window']
    if proxy is not None:
        command.append('--no-proxy-server' if not proxy else '--proxy-server='+proxy)
    command.append(url)
    subprocess.Popen(command,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    deadline=time.monotonic()+15
    while time.monotonic()<deadline:
        try:
            endpoint=read_endpoint(folder)
            version=cdp_call(endpoint,'Browser.getVersion')
            save_session_metadata(folder,proxy,version)
            return {'platform':platform,'folder':str(folder)}
        except (OSError,ValueError,TimeoutError):
            time.sleep(.25)
    raise ValueError('浏览器已启动但验证会话尚不可用；请关闭该专用窗口后重试，或手动选择 cookies.txt')


def write_netscape_cookies(cookies, path):
    lines=['# Netscape HTTP Cookie File','# Exported from the app isolated browser after explicit user action.']
    count=0
    for cookie in cookies:
        domain=str(cookie.get('domain') or '')
        host=domain.lstrip('.').lower()
        if not any(host==name or host.endswith('.'+name) for name in COOKIE_DOMAINS): continue
        name=str(cookie.get('name') or '');value=str(cookie.get('value') or '')
        cookie_path=str(cookie.get('path') or '/')
        if not name or any(char in domain+name+value+cookie_path for char in '\r\n\t'): continue
        expires=max(0,int(cookie.get('expires') or 0))
        prefix='#HttpOnly_' if cookie.get('httpOnly') else ''
        lines.append('\t'.join((prefix+domain,'TRUE' if domain.startswith('.') else 'FALSE',cookie_path,
                                'TRUE' if cookie.get('secure') else 'FALSE',str(expires),name,value)))
        count+=1
    if not count: raise ValueError('验证窗口中尚无支持平台的会话数据，请先打开页面并完成验证')
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    staging=path.with_suffix('.tmp')
    try:
        with staging.open('w',encoding='utf-8',newline='\n') as output:
            output.write('\n'.join(lines)+'\n')
        os.chmod(staging,0o600)
        staging.replace(path)
    finally:
        staging.unlink(missing_ok=True)
    return count


def import_verification(*, folder=None):
    folder=Path(folder) if folder else session_directory()
    try:
        endpoint=read_endpoint(folder)
        data=cdp_call(endpoint,'Storage.getCookies')
    except (OSError,ValueError,TimeoutError) as error:
        raise ValueError('请先打开专用验证窗口，完成页面验证或登录，并保持窗口打开') from error
    path=folder/'cookies.txt'
    count=write_netscape_cookies(data.get('cookies') or [],path)
    return {'path':str(path),'count':count}
