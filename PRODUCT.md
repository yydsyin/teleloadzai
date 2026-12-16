# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

(One HTML page, `teleloadzai/web/index.html`, shown in a pywebview window with WebView2 on Windows 10/11. Not a browser tab for the user. Minimum window 520×560, opens maximized (since 2026-10-25); un-maximized, 860×900 when it fits, else at the free space above the taskbar (860×846 on the user's PC, 175 % scaling), can go full screen.)

## Users

Everyday Windows users who are **not technical** (confirmed by the user, 2026-10-21). They paste a link from a site they use — YouTube, TikTok, Douyin, Bilibili, Instagram, Xiaohongshu, Kuaishou, Weibo… — and want the video or the sound as a file. They may never have heard the word "cookie" and must still be able to decide (CLAUDE.md decision 35). The developer reads English as a second language: every word on screen is simple English, short sentences.

## Product Purpose

One window that groups the best download programs behind a single box. The user pastes a link; Teleloadzai finds the site, picks the right tool, and says plainly what will happen before Download. Success: the file the user wanted is in the folder, and the app never claims a success that did not happen.

## Positioning

- It **chooses the tool for each site by itself** (yt-dlp, gallery-dl, streamlink, N_m3u8DL-RE, TikTokDownloader, KS-Downloader, XHS-Downloader, yutto), where other apps drive one engine or make the user write rules.
- It **logs in inside the app** (one site's cookies only), where free apps ask for an exported file or a password.
- It **manages its own tools, and itself**: install, update, "Update and retry", and its own new version on a press.
- It speaks in plain sentences: what happened, and what to do — and says "unknown" when it does not know (decisions 33, 34, 38).

## Operating Context

The main moment (confirmed 2026-10-21): **paste one link, get it.** The downloads list comes second. A session: paste a link → it waits in the box, so it can be changed, then Read or Enter (Settings → "Read a link as soon as it is pasted", off by default since 2026-10-26) → a card shows the title, the picture, MP4 / MP3, the quality the video really has, the tool (a switch with program names, decided — decision 13) → Download → a row with real progress (size, speed, time left), Stop, then Open (and Show in folder in its ⋯ menu). A menu on the left (2026-10-25) holds five pages: **Download** (the link box, the card, the list), **Console** (downloads, title reads, program installs and updates, and Teleloadzai's own messages; since 2026-11-15 it also runs one of Teleloadzai's programs with the options you type — no shell — beside a guide of basic commands), **Programs** (installed programs, update mode, yt-dlp version), **Sites** (the site table first, one row per site: its program where there is a choice, what it needs — a visit or an account — and its log-in state, Logged in / Visited / Expired; log in on the site or import a cookie file, folded under one line; forget), and **Settings** at the bottom (folder, "Ask where to save" on/off, "Read a link as soon as it is pasted", "Use a link I copied", messages, downloads at once, live recording limit). The window opens maximized. Pasting several links gives one card; the list keeps its history and brings back downloads cut off by closing.

## Capabilities and Constraints

- Standard library only, one HTML file, no framework, no build step (decision 20). Fonts and assets must be local or system (no network at run time for the UI).
- Every button, list and switch has a real action seen working (decision 40); only real choices are shown.
- A task never looks frozen (decision 33); a problem is always said (decision 34).
- **Built 2026-10-24:** several links at once — one paste, one card, one folder window; status filters with counts; the failed downloads grouped, with "Retry all" and their shared reason said once (2026-10-25).
- **Built 2026-10-24:** the user picks how several links or a YouTube playlist are handled, and the pick is kept — **Same for all** (one set of choices) or **Choose for each** (each video's own format, quality, program and, with "Ask where to save", its own window). Programs that name their files themselves (gallery-dl, XHS-Downloader) are asked a folder, never a name they would throw away.
- **Built 2026-10-24:** a list that survives closing — the last 500 rows come back (200 until 2026-11-01); downloads cut off by closing come back interrupted and wait for "Continue"; closing during a download asks first.
- **Built 2026-10-24:** the link from the clipboard + a Paste button — only links are taken from what was copied, and nothing is kept; a switch in Settings, on by default.
- **Built 2026-10-24:** Ctrl+Enter = Download, written on the button — the only shortcut (the user's rule: no useless keys).
- **Built 2026-10-24:** MP3 tags + cover art — title, artist and the video's picture inside every MP3 (Windows Explorer shows them); where no picture is known, the row says "Saved without a cover picture."
- **Built 2026-10-24:** a Windows message when a download ends, only while the user is in another window ("Me at the zoo.mp3 is in your folder."; several at once in one message); a click on it brings Teleloadzai back; a switch in Settings, on by default.
- **Built 2026-10-25 for one link:** subtitles — a Subtitles row on the card, only in MP4 and only when the video has them: Off, In the video, Separate file (.srt), and the video's own languages; the last choice is remembered. Several links: in "Choose for each", one subtitles list per video that has them.
- **Built 2026-12-13 → 16:** an installer and a portable zip; a setup window asks which sites the user uses and installs all their programs, with Teleloadzai's own Python when one needs it (the user never installs Python).
- **Built 2026-12-16:** a welcome card and a guided tour of 8 steps on the real pages (also in About); Teleloadzai's own new version, said in a bar and on About, installed on a press.
- No DRM sites, ever. No browser extension (the stores refuse YouTube downloaders).

## Brand Commitments

- Name: **Teleloadzai** (lives in one config constant; injected as `__APP_NAME__`).
- Voice: direct, plain, honest; never a guessed cause; never "done" for nothing.
- No logo or palette is binding: the user asked for a **total change of the look, "more comfortable"** (2026-10-21).

## Evidence on Hand

- The study `reports/Similar downloader apps study.md` (22 apps, popularity, design lessons: cobalt's single box, 4K's remembered choices, Parabolic's filters with counts; no second "found links" list).
- No users' testimonials, no download numbers of Teleloadzai itself: none may be invented.

## Product Principles

1. Paste and know: before Download, the user already knows what he will get and what is missing.
2. The truth on screen: real numbers, real states, the tool's own words folded under plain ones.
3. One way in: one box; choices are remembered, not asked again and again.
4. Calm under failure: every failure ends on one clear way out.

## Accessibility & Inclusion

Keyboard focus visible on every control; text contrast at least 4.5:1 (checked in past reviews); dark mode follows Windows; screen-reader announcements for finished / failed downloads (already in place).
