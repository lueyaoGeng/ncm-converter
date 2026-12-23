# DJ工作台使用说明

## 链接提取

1. 在输入框粘贴一批链接，用换行或空格分隔。点击「开始提取」按顺序提取。Windows 快捷键为 Ctrl+Enter，Mac 为 ⌘+Return。也可用「粘贴」追加内容，点「加入队列」预览，选中不需要的链接后点「移除所选」。程序会跳过重复链接和无法识别的输入，某条失败后会继续下一条。选中失败的任务点「重试所选」即可。
2. 音频支持 YouTube、SoundCloud、Mixcloud 和 Bandcamp。视频支持 YouTube，同时保存画面和声音。
3. 默认取最高可用规格，每首歌只保存一个 M4A。可从格式菜单切换到「原格式」等其他格式。「更多选项」可设置音源码率上限、仅无损、指定单条音源或限制视频清晰度。直接粘贴 YouTube 播放列表页面会展开列表。视频链接带有列表时，可以决定是否展开。
4. 「结果目录」打开保存文件夹，「更多选项」可修改位置。Windows 默认保存到 EXE 旁的「链接提取结果」，macOS 默认保存到「音乐/链接提取结果」。双击任务查看结果。

M4A 内嵌封面、标题、艺术家、专辑、流派、曲号、厂牌、发行日期、BPM、调性等可获取的信息。来源链接保存在备注里，提取规格保存在文件内部。平台未提供的信息会留空。音频提取不再另存图片和 JSON，原有文件不受影响。

默认设置下，可直接封装的 AAC 音源保留原码流，其他音源转成 AAC。如需保留无损音源，请选「原格式」。转换成 WAV 或 FLAC 无法恢复有损音源已丢失的细节。

平台要求验证或网络暂时不可达时，任务会提示原因。部分 YouTube 和 SoundCloud 单条链接会显示「备用网页」，点击后可将复制的链接粘贴到 Cobalt。

### Bandcamp

- 公开播放曲目使用页面提供的音源，常见为 MP3 128 kbps。
- 免费下载页面或有效购买下载链接可以选择页面实际提供的原始规格，默认优先使用可获取的无损格式。专辑会分别保存曲目。
- 付费曲目的下载链接可从购买邮件或收藏页取得。仅公开试听时，软件使用公开播放音源。

## 本地转换

1. 切到「本地转换」，拖入文件或文件夹，也可用「添加文件」或「添加文件夹」。支持音频、本地视频、NCM 和受支持的 QQ 音乐文件。
2. 选择输出格式和目录，点击「开始转换」。「原格式」优先保留音频编码。「更多选项」可调整码率、采样率和位深。
3. 保留源文件中可读取的标题、歌手、专辑、曲目编号（含 7/12）、流派、厂牌和封面。文件重名时增加编号。

支持 WAV、FLAC、MP3、OGG Vorbis、M4A AAC、AIFF、OPUS 和原格式。Windows 默认保存到 EXE 旁的「NCM 转换结果」，macOS 默认保存到「音乐/NCM 转换结果」。

### QQ 音乐

像 NCM 一样添加文件。常见的 .qmc0、.qmcflac、.qmcogg，以及带内置密钥的 .mflac、.mgg、.mmp4 等文件可以在本机解码，无需登录 QQ。部分 MusicEx 或 STag 文件缺少解码所需的内置数据，队列会显示「无法解码」。

## 开发与验证

平台识别、原始规格选择、Bandcamp 下载页和链接下载逻辑在 [media_sources.py](media_sources.py)，格式输出及标签保存在 [converter.py](converter.py)。Windows 和 macOS 共用 [桌面界面](desktop_app.py)。

```text
python -m unittest scripts.test_online_audio scripts.test_youtube_updates scripts.test_qq_audio scripts.test_desktop_app
```

命令行用 `--list-formats` 查看实际规格，用 `--video` 下载 YouTube 视频。展开播放列表时加 `--youtube-playlist`。

- [yt-dlp](https://github.com/yt-dlp/yt-dlp)
- [Bandcamp 购买下载入口](https://get.bandcamp.help/en/articles/15263100-where-do-i-download-my-purchase)
