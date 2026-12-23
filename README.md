# DJ工作台

[![License: GPL-3.0-or-later](https://img.shields.io/badge/License-GPL--3.0--or--later-blue.svg)](LICENSE)

粘贴链接提取音乐和视频。支持 YouTube、SoundCloud、Mixcloud 和 Bandcamp 的音频，以及 YouTube 的有声视频。本地转换可批量处理普通音频、视频音轨、NCM 和受支持的 QQ 音乐文件。

## 下载

在 [GitHub Releases](https://github.com/lueyaoGeng/ncm-converter/releases) 选择安装包。

| 系统 | 安装包 |
| --- | --- |
| Windows x64 | `DJWorkbench.exe` |
| macOS 12 或更新版本，Apple 芯片 | `DJWorkbench-macos-arm64.zip` |
| macOS 12 或更新版本，Intel 芯片 | `DJWorkbench-macos-x86_64.zip` |

Windows 直接运行 EXE。Mac 解压后打开 `DJ工作台.app`。在「苹果菜单 → 关于本机」查看芯片。Mac 包使用临时签名，首次打开遇到系统提示时可查看 [Apple 的打开方法](https://support.apple.com/zh-cn/102445)。

## 使用

1. 在「链接提取」粘贴一个或多个网址，用换行或空格分隔。点「加入队列」预览，或直接点「开始提取」。重复链接会自动跳过。可在「更多选项」切换规格、设置清晰度或更改保存目录。
2. 点「结果目录」打开成品。音频默认每首保存一个 M4A，内嵌可获取的封面、曲目标签、来源和提取规格。默认设置下优先直接封装 AAC，其他编码会转成 AAC。需要保留无损音源时请选择「原格式」。
3. 转换本地文件时切到「本地转换」。拖入文件或文件夹，选择输出格式后开始转换。

提取由本机的 yt-dlp 和 FFmpeg 完成。平台可能要求浏览器验证或限制部分音源。部分 YouTube 和 SoundCloud 单条链接可手动打开 Cobalt 网页备用。Bandcamp 支持公开播放源和有效的免费下载或购买下载链接。

更多操作和兼容范围见 [使用说明](ONLINE_AUDIO.md)。

## 从源码运行

使用 Python 3.11 或 3.13。安装依赖后运行 `python converter.py`。将 FFmpeg 和 Node.js 加入 PATH，或使用下面的打包流程准备程序所需的运行时。

```powershell
python -m pip install -r requirements.txt
python converter.py
```

### Windows 构建

在 64 位 Windows 用 Python 3.11 创建环境。发行包的 FFmpeg 7.1 Gyan 版本来自 imageio-ffmpeg 0.6.0，Node.js 为 24.15.0。成品在 `dist/DJWorkbench.exe`。

```powershell
py -3.11 -m venv .venv
$python = '.\.venv\Scripts\python.exe'
& $python -m pip install -r build-requirements.txt imageio-ffmpeg==0.6.0
New-Item -ItemType Directory -Path vendor -Force | Out-Null
$ffmpeg = & $python -c 'import imageio_ffmpeg; print(imageio_ffmpeg.get_ffmpeg_exe())'
Copy-Item -LiteralPath $ffmpeg -Destination 'vendor\ffmpeg.exe'
Invoke-WebRequest -Uri 'https://nodejs.org/dist/v24.15.0/win-x64/node.exe' -OutFile 'vendor\node.exe'
(Get-FileHash 'vendor\ffmpeg.exe').Hash
(Get-FileHash 'vendor\node.exe').Hash
.\build.ps1 -Python $python
```

发行包的运行时 SHA-256。

| 文件 | SHA-256 |
| --- | --- |
| `ffmpeg.exe` | `2ce797a0f88d7f067180338fb227f7b1928ea727bd9a4d7a1d022f7c52af71a3` |
| `node.exe` | `3331e1ffe19874215472217c5e94f5a0c6d8e18c4ac7111d3937aa0ad5e9b4a5` |

### macOS 构建

在对应架构的 Mac 上安装 Xcode 命令行工具、`pkg-config` 和原生架构的 [Python 3.13.17](https://www.python.org/downloads/release/python-31317/)。运行时准备脚本会核对 FFmpeg、编码库和 Node 的下载校验值。

```bash
python3.13 -m venv .venv
.venv/bin/python -m pip install -r build-requirements.txt
bash scripts/prepare_macos_runtime.sh
PYTHON=.venv/bin/python bash build-macos.sh
```

GitHub Actions 的「Build DJ Workbench for macOS」为两种架构分别构建、解压并检查 ZIP。输出位于 `dist/`。

## 许可

DJ工作台的源代码以 [GNU 通用公共许可证第 3 版或任何后续版本（GPL-3.0-or-later）](LICENSE) 发布。第三方组件各自的许可证与源码地址见 [THIRD_PARTY_NOTICES.txt](THIRD_PARTY_NOTICES.txt)。

请仅处理你有权下载、转换和使用的音视频。软件许可证不涵盖提取的音乐、视频或封面。
