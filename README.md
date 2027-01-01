<div align="center">

<img src="docs/pictures/icon.png" width="112" alt="Teleloadzai's icon">

# Teleloadzai

**English** · [Français](README.fr.md) · [简体中文](README.zh-CN.md)

**Paste a link. Get the video.**<br>
YouTube, Bilibili, Douyin, TikTok, Xiaohongshu, Instagram and more, in one Windows app.

[![Download](https://img.shields.io/github/v/release/yydsyin/teleloadzai?label=download&color=2ea44f)](https://github.com/yydsyin/teleloadzai/releases/latest)
![Windows 10 and 11](https://img.shields.io/badge/Windows-10%20%7C%2011-0078D4)
[![MIT licence](https://img.shields.io/github/license/yydsyin/teleloadzai)](LICENSE)

[Download](#download) · [What it does](#what-it-does) · [Sites](#which-sites) · [Your cookies](#where-do-my-cookies-go) · [Questions](#questions) · [For developers](#for-developers)

<img src="docs/pictures/demo.gif" width="860" alt="A link is pasted, the video's card appears, MKV and 720p are chosen, the video is downloaded">

<sub>A real download. Only the waiting time was cut.</sub>

</div>

## Why

The best download programs have no window: you type commands. And each one is good at different sites: yt-dlp for most of the web, others for Douyin, Kuaishou, Xiaohongshu or live streams.

Teleloadzai puts nine programs behind one window. You paste a link, it picks the right program, installs it if needed, and saves the video.

## Download

**[⬇ Get the newest version](https://github.com/yydsyin/teleloadzai/releases/latest)** (Windows 10 or 11, free)

| File | For whom |
|---|---|
| `Teleloadzai-setup.exe` | Most people |
| `Teleloadzai.zip` | No installation: unzip it, then open `Teleloadzai.exe` |

Teleloadzai is published only on GitHub. Anywhere else, it is a copy made by someone else: please do not use it.

**The zip's first start:** it asks you to choose a theme and the sites you use, then it downloads their programs into its own folder. You need the internet, and it can take a few minutes, longer on a USB key. It asks only once. From a USB key, the window's temporary files (no log-in in them) go to the PC's own temporary folder, and are deleted when you close the app.

> [!NOTE]
> Windows shows a blue warning, "Windows protected your PC", because the app has no paid signature. Press **More info**, then **Run anyway**. Each release gives the files' SHA-256, so you can check them first.

**Your first video:**

1. Open Teleloadzai and tick the sites you use. It installs their programs.
2. Copy a video's link, then press **Paste**.
3. Choose video or sound, the format and the quality, then press **Download**.

## What it does

- **Video or sound.** Video as MP4, MKV, WebM, MOV or AVI, in the sizes the video really has. Sound as MP3, M4A, Opus, OGG, FLAC or WAV, with its artist, and its cover where the format can hold one.
- **Faster on some sites.** When a site sends its video in small pieces, the app takes 4 at once. In my test on Dailymotion: 4.7 MB/s instead of 2.3. No change on YouTube or Bilibili.
- **Subtitles**, in the video or in their own file.
- **Several links at once**, playlists, and live streams.
- **A list that stays.** Close the app in the middle of a download, open it again, and continue.
- **It tells you before.** A site needs a log-in, or a program has a problem today? You read it before you press Download.
- **Clear errors.** When a download fails, the app says why if it knows, and offers a next step.
- **It keeps the programs up to date**, and itself too, when you ask.

| Several links at once | Which links work, site by site |
|:---:|:---:|
| <img src="docs/pictures/several.jpg" width="400" alt="Four films downloaded at the same time as MP3"> | <img src="docs/pictures/links.jpg" width="400" alt="The help page: how to copy a YouTube link"> |
| **Every site and its programs** | **Your theme: a picture, light or dark** |
| <img src="docs/pictures/sites.jpg" width="400" alt="The Sites page"> | <img src="docs/pictures/themes.jpg" width="400" alt="The same page with four themes, in three languages"> |

## Which sites

| Kind | Sites |
|---|---|
| **Video and social** | YouTube, Instagram, TikTok, X (Twitter), Facebook, Reddit, Pinterest, Vimeo, Dailymotion, Odysee, Bluesky, LinkedIn, TED, Archive.org, Rumble, Snapchat |
| **Chinese and Japanese sites** | Bilibili, Douyin, Xiaohongshu, Kuaishou, Weibo, Huya, Zhihu, Niconico |
| **Live** | Twitch |
| **Music** | SoundCloud, Bandcamp, Mixcloud |

**These 28 are the ones I test myself.** In theory, Teleloadzai supports more than 1,000 sites, because yt-dlp knows them. I have not tested the others: paste the link and try.

**On 1 January 2027:** Kuaishou, Reddit and Vimeo need a log-in, Douyin needs one visit to the site from the app, and Snapchat does not work until its program is repaired. Rumble works on some days and fails on others. The app's **Sites** page always has the newest state: an orange wave means "not stable", a triangle means "does not work".

**Never supported:** Netflix, Disney+, Prime Video and Spotify. They protect their videos and music against copying, and Teleloadzai does not break that.

## Where do my cookies go?

A cookie is what a site gives your browser to remember that you are logged in. It is as private as a password, so here is exactly what the app does with it.

- **It is your choice.** Without a log-in, the app has none of your accounts' cookies.
- **You log in on the site's own page**, in a window of the app. Teleloadzai never reads or keeps your password.
- **They stay on your PC**, in one file: `data/cookies.txt`. **Forget them** in the app deletes it.
- **They are sent only to the site they came from**, by the program that downloads your video. Nobody else receives them, and there is no server of ours.
- **They are hidden** in the app's messages and in its error reports.

What Teleloadzai contacts:

| Who | Why |
|---|---|
| The site of your link | To read and download the video |
| GitHub | The programs, their updates, the app's own updates, and the list of known problems |
| python.org and PyPI | Python and two programs, only if you install one of them |
| Microsoft | Only during installation, if your PC has no WebView2 |

No statistics, no advertising, no account. Check it yourself: [`cookies.py`](teleloadzai/cookies.py) keeps the cookies, [`login.py`](teleloadzai/login.py) is the log-in window, and [`runners.py`](teleloadzai/runners.py) and [`ytdlp.py`](teleloadzai/ytdlp.py) start the programs.

> [!WARNING]
> Downloading a lot with your own account can get it suspended. Use a second account if you can.

## Questions

<details>
<summary><b>Windows' firewall asks about DouK-Downloader or KS-Downloader. What do I press?</b></summary>
<br>
Refuse (<b>Cancel</b> or <b>Block</b>). These two programs, for TikTok, Douyin and Kuaishou, open a small server while they work. Teleloadzai talks to them inside your PC, so nobody else needs to reach them. It starts them only for a download, and stops them after.
</details>

<details>
<summary><b>My download failed. What can I do?</b></summary>
<br>
Read the line under it: it often offers a button, such as updating the program or trying another one. If it still fails, press the copy icon beside the error and paste the report in a <a href="https://github.com/yydsyin/teleloadzai/issues">new issue</a>. Log-ins are hidden in it.
</details>

<details>
<summary><b>Does it work on Mac or Linux?</b></summary>
<br>
Not today. Only Windows 10 and 11.
</details>

<details>
<summary><b>Can I really download any video?</b></summary>
<br>
Download only what you have the right to: your own videos, free films, or videos whose author allows it. Respect each site's rules.
</details>

## For developers

It needs Windows and Python 3 (tested with 3.13).

```bash
git clone https://github.com/yydsyin/teleloadzai
cd teleloadzai
pip install -r requirements.txt
python -m teleloadzai
```

| Where | What |
|---|---|
| `teleloadzai/` | The whole app: a small local server and one page, shown in a window. Its only library is pywebview. |
| `teleloadzai/platforms.py`, `detect.py` | From a link to a site to a program |
| `teleloadzai/runners.py`, `ytdlp.py` | How each program is started |
| `teleloadzai/texts/` | The sentences, in three languages |
| `dev/` | The scripts that build the setup and check the app |

Found a bug? [Open an issue](https://github.com/yydsyin/teleloadzai/issues).

## Thanks

Teleloadzai is a window. These programs do the hard work, each under its own licence:

[yt-dlp](https://github.com/yt-dlp/yt-dlp) · [FFmpeg](https://ffmpeg.org) · [gallery-dl](https://github.com/mikf/gallery-dl) · [Streamlink](https://github.com/streamlink/streamlink) · [TikTokDownloader](https://github.com/JoeanAmier/TikTokDownloader) · [KS-Downloader](https://github.com/JoeanAmier/KS-Downloader) · [XHS-Downloader](https://github.com/JoeanAmier/XHS-Downloader) · [N_m3u8DL-RE](https://github.com/nilaoda/N_m3u8DL-RE) · [yutto](https://github.com/yutto-dev/yutto)

**Thank you to the people who make these programs and keep them working for free.** Without them, Teleloadzai would not exist. If one of them helps you, give its project a star.

The films in the pictures are by the [Blender Foundation](https://studio.blender.org/films/) (CC BY). The backgrounds and their authors are in [this list](teleloadzai/web/pictures/LICENCES.md).

## How it was built

I am one person. I decided what the app does, chose the programs and tested it on real sites. The code was written with [Claude Code](https://claude.com/claude-code).

## Licence

[MIT](LICENSE)
