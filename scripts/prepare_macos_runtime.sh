#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/.."
arch=$(uname -m)
case "$arch" in
    arm64) node_arch=arm64; node_sha=5ed4db0fcf1eaf84d91ad12462631d73bf4576c1377e192d222e48026a902640 ;;
    x86_64) node_arch=x64; node_sha=5ea50c9d6dea3dfa3abb66b2656f7a4e1c8cef23432b558d45fb538c7b5dedce ;;
    *) echo "Unsupported Mac architecture: $arch" >&2; exit 2 ;;
esac
if [[ "$(uname -s)" != Darwin ]]; then
    echo 'Prepare these runtimes on macOS.' >&2
    exit 2
fi

work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
download() {
    curl --fail --location --silent --show-error --retry 3 --max-time 180 "$1" -o "$2"
}

source_archive="$work/corresponding-sources.zip"
download https://github.com/lueyaoGeng/ncm-converter/releases/download/v1.0.0/corresponding-sources.zip "$source_archive"
printf '%s  %s\n' 2d0641e5b7d5b58368a2733b21e18fdbce76c1acf1067f6c5c1294ed384ee88c "$source_archive" | shasum -a 256 --check
unzip -q "$source_archive" -d "$work/upstream"
download https://downloads.xiph.org/releases/opus/opus-1.5.2.tar.gz "$work/upstream/opus-1.5.2.tar.gz"
bash build-ffmpeg.sh "$work/upstream" vendor/ffmpeg

node_version=v22.22.0
node_dir="node-$node_version-darwin-$node_arch"
node_archive="$work/$node_dir.tar.gz"
download "https://nodejs.org/download/release/$node_version/$node_dir.tar.gz" "$node_archive"
printf '%s  %s\n' "$node_sha" "$node_archive" | shasum -a 256 --check
tar -xOzf "$node_archive" "$node_dir/bin/node" > "$work/node"
install -m 755 "$work/node" vendor/node
lipo vendor/ffmpeg -verify_arch "$arch"
lipo vendor/node -verify_arch "$arch"
vendor/node --version
