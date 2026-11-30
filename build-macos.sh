#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")"
if [[ "$(uname -s)" != Darwin ]]; then
    echo "Run this build on macOS." >&2
    exit 2
fi
if [[ ! -x vendor/ffmpeg || ! -x vendor/node ]]; then
    echo "Run bash scripts/prepare_macos_runtime.sh first." >&2
    exit 2
fi
python=${PYTHON:-python3}
arch=$("$python" -c 'import platform; print(platform.machine())')
native_arch=$(uname -m)
if [[ "$arch" != "$native_arch" ]]; then
    echo "The Python interpreter must run on this Mac's native architecture." >&2
    exit 2
fi

"$python" -m PyInstaller --onedir --windowed --noconfirm --noupx \
    --name DJWorkbench --target-arch "$arch" \
    --osx-bundle-identifier io.github.lueyaogeng.ncmconverter \
    --exclude-module numpy --add-binary 'vendor/ffmpeg:vendor' --add-binary 'vendor/node:vendor' \
    --copy-metadata yt-dlp --copy-metadata yt-dlp-ejs --collect-data yt_dlp_ejs \
    --collect-data libtakiyasha --copy-metadata libtakiyasha \
    --add-data 'LICENSE:.' --add-data 'THIRD_PARTY_NOTICES.txt:.' \
    --add-data 'licenses:licenses' converter.py

app=dist/DJWorkbench.app
"$python" - "$app/Contents/Info.plist" <<'PY'
import plistlib
import sys
from pathlib import Path
from converter import APP_NAME, APP_VERSION

path = Path(sys.argv[1])
info = plistlib.loads(path.read_bytes())
info.update(CFBundleName=APP_NAME, CFBundleDisplayName=APP_NAME, CFBundleShortVersionString=APP_VERSION,
            CFBundleVersion=APP_VERSION, LSMinimumSystemVersion='12.0')
path.write_bytes(plistlib.dumps(info))
PY
codesign --force --sign - "$app"
codesign --verify --deep --strict "$app"
lipo "$app/Contents/MacOS/DJWorkbench" -verify_arch "$arch"
archive_root=$(mktemp -d)
trap 'rm -rf -- "$archive_root"' EXIT
ditto "$app" "$archive_root/DJ工作台.app"
ditto -c -k --sequesterRsrc --keepParent "$archive_root/DJ工作台.app" "dist/DJWorkbench-macos-$arch.zip"
