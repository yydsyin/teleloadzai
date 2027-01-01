<div align="center">

<img src="docs/pictures/icon.png" width="112" alt="Teleloadzai 图标">

# Teleloadzai

[English](README.md) · [Français](README.fr.md) · **简体中文**

**粘贴链接，保存视频。**<br>
哔哩哔哩、抖音、小红书、快手、YouTube、TikTok、Instagram……一个 Windows 软件就够了。

[![下载](https://img.shields.io/github/v/release/yydsyin/teleloadzai?label=%E4%B8%8B%E8%BD%BD&color=2ea44f)](https://github.com/yydsyin/teleloadzai/releases/latest)
![Windows 10 和 11](https://img.shields.io/badge/Windows-10%20%7C%2011-0078D4)
[![MIT 许可证](https://img.shields.io/github/license/yydsyin/teleloadzai?label=%E8%AE%B8%E5%8F%AF%E8%AF%81)](LICENSE)

[下载](#下载) · [功能](#功能) · [支持的网站](#支持的网站) · [Cookie 安全](#cookie-安全) · [常见问题](#常见问题) · [开发](#开发)

<img src="docs/pictures/zh/demo.gif" width="860" alt="粘贴链接，出现视频卡片，选择 MKV 和 720p，视频下载完成">

<sub>真实的下载过程，只剪掉了等待的时间。</sub>

</div>

## 为什么做它

最好用的下载程序大多没有界面，要自己敲命令。而且它们各有所长：大部分网站用 yt-dlp，抖音、快手、小红书和直播又要用别的程序。

Teleloadzai 把九个程序放进同一个窗口。你只管粘贴链接，它会选出合适的程序，没装的话帮你装好，然后把视频保存下来。

## 下载

**[⬇ 下载最新版](https://github.com/yydsyin/teleloadzai/releases/latest)**（Windows 10 或 11，免费）

| 文件 | 适合谁 |
|---|---|
| `Teleloadzai-setup.exe` | 大多数人 |
| `Teleloadzai.zip` | 不想安装的人：解压后打开 `Teleloadzai.exe` 即可 |

本项目只在 GitHub 发布。其他地方的安装包都是别人转载的，请不要使用。

**zip 版第一次打开时**，会让你选择主题和常用的网站，然后把需要的程序下载到它自己的文件夹里。这一步需要联网，可能要几分钟，放在 U 盘上会更慢，但只需要做一次。在 U 盘上运行时，窗口的临时文件（不含登录信息）会放在电脑的临时文件夹里，关闭软件时自动删除。

> [!NOTE]
> 因为软件没有购买签名证书，Windows 会弹出蓝色提示“Windows 已保护你的电脑”。点击**更多信息**，再点击**仍要运行**。每个版本都附有文件的 SHA-256，你可以先核对。

**下载第一个视频：**

1. 打开 Teleloadzai，勾选你常用的网站，它会装好需要的程序。
2. 复制视频链接，然后点击**粘贴**。
3. 选择视频或音频，再选格式和画质或音质，然后点击**下载**。

## 功能

- **视频或音频**：视频可存为 MP4、MKV、WebM、MOV 或 AVI，只列出视频真正有的清晰度；音频可存为 MP3、M4A、Opus、OGG、FLAC 或 WAV，带艺术家信息，格式支持时也带封面。
- **部分网站下载更快**：如果网站把视频分成很多小段，软件会同时下载 4 段。我在 Dailymotion 上测试：2.3 MB/s 提高到 4.7 MB/s。YouTube 和 B 站没有变化。
- **字幕**：放进视频里，或者单独存成文件。
- **批量下载**：一次粘贴多个链接，也支持播放列表和直播。
- **列表不会丢**：下载到一半关掉软件，下次打开可以继续。
- **提前告诉你**：哪个网站要登录、哪个程序今天有问题，下载之前就能看到。
- **看得懂的错误提示**：下载失败时，知道原因就直接告诉你，并给出下一步。
- **保持最新**：下载程序和软件本身都可以更新，由你决定。

| 同时下载多个链接 | 每个网站支持哪些链接 |
|:---:|:---:|
| <img src="docs/pictures/zh/several.jpg" width="400" alt="四部影片同时下载为 MP3"> | <img src="docs/pictures/zh/links.jpg" width="400" alt="帮助页面：如何复制 YouTube 链接"> |
| **所有网站和对应的程序** | **主题：图片、浅色或深色** |
| <img src="docs/pictures/zh/sites.jpg" width="400" alt="“网站”页面"> | <img src="docs/pictures/themes.jpg" width="400" alt="同一个页面的四种主题，三种语言"> |

## 支持的网站

| 类型 | 网站 |
|---|---|
| **中国和日本** | 哔哩哔哩、抖音、小红书、快手、微博、虎牙、知乎、Niconico |
| **视频和社交** | YouTube、Instagram、TikTok、X（Twitter）、Facebook、Reddit、Pinterest、Vimeo、Dailymotion、Odysee、Bluesky、LinkedIn、TED、Archive.org、Rumble、Snapchat |
| **直播** | Twitch |
| **音乐** | SoundCloud、Bandcamp、Mixcloud |

**以上 28 个主流网站由我亲自测试。** 理论上，Teleloadzai 支持 1000 多个网站，因为 yt-dlp 都能识别。其他网站我没有测试过，可以直接粘贴链接试试。

**截至 2027 年 1 月 1 日**：快手、Reddit 和 Vimeo 需要登录；抖音需要先在软件里打开一次它的网站；Snapchat 暂时无法下载，要等对应的程序修复；Rumble 有时能用，有时失败。最新情况请看软件里的**网站**页面：橙色波浪表示“不稳定”，三角形表示“无法使用”。

**永远不会支持**：Netflix、Disney+、Prime Video 和 Spotify。它们的内容有防复制保护，Teleloadzai 不会去破解。

## Cookie 安全

Cookie 是网站存在浏览器里、用来记住你已登录的信息。它和密码一样重要，所以这里把软件的做法全部说清楚。

- **用不用由你决定**：不登录，软件里就没有你任何账号的 Cookie。
- **在网站自己的页面上登录**：登录窗口由软件打开，但 Teleloadzai 不会读取或保存你的密码。
- **只存在你的电脑上**：只有一个文件，`data/cookies.txt`。点击软件里的**清除登录信息**就会删除它。
- **只发给它所属的网站**：由负责下载的程序发送，别人都收不到。我们也没有自己的服务器。
- **不会显示出来**：软件的提示和错误报告里都会隐藏 Cookie。

Teleloadzai 会连接这些地方：

| 连接谁 | 为什么 |
|---|---|
| 链接所在的网站 | 读取并下载视频 |
| GitHub | 下载程序及其更新、软件自己的更新、已知问题列表 |
| python.org 和 PyPI | Python 和其中两个程序，只在你安装它们时 |
| Microsoft | 只在安装时，而且电脑上没有 WebView2 才会连接 |

没有统计，没有广告，不用注册。你可以自己查看代码：[`cookies.py`](teleloadzai/cookies.py) 保存 Cookie，[`login.py`](teleloadzai/login.py) 是登录窗口，[`runners.py`](teleloadzai/runners.py) 和 [`ytdlp.py`](teleloadzai/ytdlp.py) 启动各个下载程序。

> [!WARNING]
> 用自己的账号大量下载，可能导致账号被封。建议使用小号。

## 常见问题

<details>
<summary><b>Windows 防火墙询问 DouK-Downloader 或 KS-Downloader，该怎么选？</b></summary>
<br>
选择拒绝（<b>取消</b>或<b>阻止</b>）。这两个程序用于 TikTok、抖音和快手，工作时会在本机开一个小服务器。Teleloadzai 只在你的电脑内部和它们通信，别人不需要连接。只有下载时才会启动它们，下载完就关闭。
</details>

<details>
<summary><b>下载失败了怎么办？</b></summary>
<br>
先看那一行下面的提示：通常会有一个按钮，比如更新程序，或者换一个程序。如果还是不行，点击错误旁边的复制图标，把报告粘贴到<a href="https://github.com/yydsyin/teleloadzai/issues">新的 issue</a> 里，用中文写就可以。报告里的登录信息会自动隐藏。
</details>

<details>
<summary><b>支持 Mac 或 Linux 吗？</b></summary>
<br>
目前不支持，只能在 Windows 10 和 11 上使用。
</details>

<details>
<summary><b>什么视频都可以下载吗？</b></summary>
<br>
请只下载你有权下载的内容：自己的视频、免费影片，或者作者允许下载的视频。请遵守各网站的规定。
</details>

## 开发

需要 Windows 和 Python 3（用 3.13 测试过）。

```bash
git clone https://github.com/yydsyin/teleloadzai
cd teleloadzai
pip install -r requirements.txt
python -m teleloadzai
```

| 位置 | 内容 |
|---|---|
| `teleloadzai/` | 整个软件：一个小型本地服务器和一个页面，显示在窗口里。唯一的依赖库是 pywebview。 |
| `teleloadzai/platforms.py`, `detect.py` | 从链接判断网站，再选择程序 |
| `teleloadzai/runners.py`, `ytdlp.py` | 如何启动每个程序 |
| `teleloadzai/texts/` | 三种语言的界面文字 |
| `dev/` | 打包和检查软件的脚本 |

发现了 bug？欢迎[提交 issue](https://github.com/yydsyin/teleloadzai/issues)。

## 致谢

Teleloadzai 只是一个窗口，真正干活的是下面这些程序，它们各有自己的许可证：

[yt-dlp](https://github.com/yt-dlp/yt-dlp) · [FFmpeg](https://ffmpeg.org) · [gallery-dl](https://github.com/mikf/gallery-dl) · [Streamlink](https://github.com/streamlink/streamlink) · [TikTokDownloader](https://github.com/JoeanAmier/TikTokDownloader) · [KS-Downloader](https://github.com/JoeanAmier/KS-Downloader) · [XHS-Downloader](https://github.com/JoeanAmier/XHS-Downloader) · [N_m3u8DL-RE](https://github.com/nilaoda/N_m3u8DL-RE) · [yutto](https://github.com/yutto-dev/yutto)

**感谢这些程序的作者，一直免费开发和维护它们。** 没有他们，就没有 Teleloadzai。如果其中哪个程序帮到了你，欢迎去它的项目点个 star。

图片中的影片来自 [Blender Foundation](https://studio.blender.org/films/)（CC BY）。背景图片和作者见[这份列表](teleloadzai/web/pictures/LICENCES.md)。

## 制作过程

这是一个人做的项目。软件做什么、用哪些程序，由我决定，我也在真实的网站上做了测试。代码是用 [Claude Code](https://claude.com/claude-code) 写的。

## 许可证

[MIT](LICENSE)
