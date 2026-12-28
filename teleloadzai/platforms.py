"""The data of the brain: which site a link belongs to, and which tools can download it.

Two tables live here:

* ``TOOLS``     -- every download tool Teleloadzai knows about.
* ``PLATFORMS`` -- every site, its domains, and the tools that support it.

For a platform, the FIRST tool is the Teleloadzai default. The user may pick
another one (CLAUDE.md, decision 13), so every option carries a short ``why``
text that the UI shows in the dropdown.
"""

from __future__ import annotations

from dataclasses import dataclass

from .texts import N


# --------------------------------------------------------------------------
# Tools
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class Tool:
    """One download program."""

    id: str
    name: str
    repo: str   # GitHub "owner/name" -- the Tool Manager (step 4) uses it to check versions
    kind: str   # "exe" = single binary, "python" = pip package. PROVISIONAL: confirm in step 4.


_TOOL_LIST = (
    Tool("yt-dlp", "yt-dlp", "yt-dlp/yt-dlp", "exe"),
    Tool("ffmpeg", "FFmpeg", "BtbN/FFmpeg-Builds", "exe"),
    Tool("gallery-dl", "gallery-dl", "mikf/gallery-dl", "exe"),
    Tool("streamlink", "Streamlink", "streamlink/streamlink", "python"),
    Tool("tiktokdownloader", "TikTokDownloader", "JoeanAmier/TikTokDownloader", "python"),
    Tool("xhs-downloader", "XHS-Downloader", "JoeanAmier/XHS-Downloader", "python"),
    Tool("ks-downloader", "KS-Downloader", "JoeanAmier/KS-Downloader", "exe"),
    Tool("n-m3u8dl-re", "N_m3u8DL-RE", "nilaoda/N_m3u8DL-RE", "exe"),
    Tool("yutto", "yutto", "yutto-dev/yutto", "python"),
)

TOOLS: dict[str, Tool] = {t.id: t for t in _TOOL_LIST}


# --------------------------------------------------------------------------
# Platforms
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class ToolOption:
    """One tool proposed for a platform, with the reason shown to the user."""

    tool_id: str
    why: str


@dataclass(frozen=True)
class Platform:
    id: str
    name: str
    domains: tuple[str, ...]
    tools: tuple[ToolOption, ...]   # first one = Teleloadzai default
    note: str = ""
    # The help page "Which links work": the forms of a video's link, "…" for
    # the part that changes. Only forms SEEN read (decision 40), by the site's
    # first program too; the others wait here in no list.
    links: tuple[str, ...] = ()
    links_note: str = ""

    @property
    def default_tool(self) -> str | None:
        return self.tools[0].tool_id if self.tools else None

    @property
    def alternatives(self) -> tuple[ToolOption, ...]:
        return self.tools[1:]

    @property
    def is_supported(self) -> bool:
        return bool(self.tools)


# Marked here, translated where they are shown (the names too, 2026-12-13: a
# Chinese user knows 小红书, not Xiaohongshu -- the translator decides,
# English unchanged; server.py: tr(platform.note),
# tr(option.why), and the two names that are words, not a brand).
_DRM = N("This site protects its videos and music against copying (DRM). "
         "{app} does not download protected content.")


def _only_ytdlp(why: str = "") -> tuple[ToolOption, ...]:
    return (ToolOption("yt-dlp", why),)


# Pinterest's bar shows the country's own address (2026-12-23: "Unknown
# site" for all of them). yt-dlp's own list; .fr, .ca and .co.uk seen read.
_PINTEREST = tuple("pinterest." + end for end in (
    "com", "fr", "de", "ch", "jp", "cl", "ca", "it", "co.uk", "nz", "ru", "com.au", "at", "pt",
    "co.kr", "es", "com.mx", "dk", "ph", "th", "com.uy", "co", "nl", "info", "kr", "ie", "vn",
    "com.vn", "ec", "mx", "in", "pe", "co.at", "hu", "co.in", "co.nz", "id", "com.ec", "com.py",
    "tw", "be", "uk", "com.bo", "com.pe"))

PLATFORMS: tuple[Platform, ...] = (
    Platform("youtube", N("YouTube"),
             ("youtube.com", "youtu.be", "youtube-nocookie.com"),
             _only_ytdlp(),
             links=("youtube.com/watch?v=…", "youtu.be/…",
                    "youtube.com/shorts/…", "youtube.com/live/…", "youtube.com/playlist?list=…")),
    Platform("bilibili", N("Bilibili"),
             ("bilibili.com", "bilibili.tv", "b23.tv"),
             # Seen 2026-11-09 on one video, with and without the user's
             # log-in: yt-dlp up to 1080p without one; yutto 480p without,
             # the whole 1080p with -- where yt-dlp's "Best" took an AV1 file
             # Bilibili's main server cuts. yutto reads bilibili.com only
             # (runners.READS_ONLY).
             (ToolOption("yt-dlp", N("1080p, no log-in needed")),
              ToolOption("yutto", N("1080p with your log-in, 480p without"))),
             links=("bilibili.com/video/BV…", "b23.tv/…", "bilibili.tv/…/video/…")),
    Platform("instagram", N("Instagram"),
             ("instagram.com", "instagr.am"),
             (ToolOption("gallery-dl", N("Photos, videos and stories")),
              ToolOption("yt-dlp", N("Videos only"))),
             links=("instagram.com/reel/…", "instagram.com/reels/…", "instagram.com/p/…")),
    Platform("tiktok", N("TikTok"),
             ("tiktok.com",),
             # Measured 2026-09-25 on the same video: TikTokDownloader
             # 1280x720 (27.0 MB), yt-dlp 1024x576 (18.3 MB) -- and NEITHER
             # had a watermark. These lines said "no watermark" / "may keep
             # the watermark" until then, never checked (decision 38).
             (ToolOption("tiktokdownloader", N("Better quality")),
              ToolOption("yt-dlp", N("Smaller file"))),
             links=("tiktok.com/@…/video/…", "vm.tiktok.com/…", "vt.tiktok.com/…")),
    Platform("douyin", N("Douyin"),
             ("douyin.com", "iesdouyin.com"),
             (ToolOption("tiktokdownloader", ""),),
             links=("douyin.com/video/…", "douyin.com/…?modal_id=…", "v.douyin.com/…")),
    # One tool, and the only one that works (decision 39). Tested 2026-09-23
    # on the same video: KS-Downloader downloaded it; yt-dlp ("Unsupported
    # URL"), lux and you-get failed. f2, listed here until 2026-09-22, has no
    # Kuaishou at all ("the ks app was not found").
    Platform("kuaishou", N("Kuaishou"),
             ("kuaishou.com", "gifshow.com"),
             (ToolOption("ks-downloader", ""),),
             links=("kuaishou.com/short-video/…",)),
    # rednote.com: the same site outside China, where every
    # xiaohongshu.com page goes there (seen 2026-12-23), so its links are the
    # ones people copy; XHS-Downloader 2.9 reads them in the form
    # /discovery/item/..., not /explore/... (both tried that day).
    Platform("xiaohongshu", N("Xiaohongshu"),
             ("xiaohongshu.com", "rednote.com", "xhslink.com", "xhslink.cn"),
             (ToolOption("xhs-downloader", ""),),
             links=("xiaohongshu.com/explore/…", "xiaohongshu.com/discovery/item/…",
                    "rednote.com/discovery/item/…", "xhslink.com/…"),
             links_note=N("On rednote.com, only links with /discovery/item/ work.")),
    # f2 was listed first here until 2026-09-26, and never ran once: with
    # the user's Weibo cookies, through its own config file, it saved only
    # the post's text (329 B, 77 B) on two posts where gallery-dl and yt-dlp
    # both gave the same video (118,485,736 B at 1920x1080; 1,810,094 B).
    # Removed from Teleloadzai (decision 39).
    Platform("weibo", N("Weibo"),
             ("weibo.com", "weibo.cn"),
             (ToolOption("gallery-dl", N("Videos and photos, as posted")),
              ToolOption("yt-dlp", N("Videos, or only the sound"))),
             links=("weibo.com/…/…", "m.weibo.cn/status/…", "weibo.com/tv/show/…"),
             links_note=N("For a weibo.com/tv/show/… link, choose yt-dlp.")),
    Platform("twitter", N("X (Twitter)"),
             ("twitter.com", "x.com"),
             (ToolOption("yt-dlp", N("Videos")),
              ToolOption("gallery-dl", N("Images and threads"))),
             links=("x.com/…/status/…",)),
    Platform("facebook", N("Facebook"),
             ("facebook.com", "fb.watch", "fb.com"),
             _only_ytdlp(N("Private videos need your log-in")),
             links=("facebook.com/…/videos/…", "facebook.com/watch/?v=…", "facebook.com/reel/…",
                    "facebook.com/share/…", "fb.watch/…")),
    Platform("reddit", N("Reddit"),
             ("reddit.com", "redd.it"),
             (ToolOption("yt-dlp", N("Videos")),
              ToolOption("gallery-dl", N("Images and galleries"))),
             links=("reddit.com/r/…/comments/…",)),
    Platform("twitch", N("Twitch"),
             ("twitch.tv",),
             (ToolOption("streamlink", N("Live streams")),
              ToolOption("yt-dlp", N("Past videos and clips"))),
             links=("twitch.tv/…", "twitch.tv/videos/…", "twitch.tv/…/clip/…", "clips.twitch.tv/…"),
             links_note=N("A channel's link records its live.")),
    Platform("pinterest", N("Pinterest"),
             (*_PINTEREST, "pin.it"),
             (ToolOption("gallery-dl", N("Boards and pins")),
              ToolOption("yt-dlp", N("Video pins"))),
             links=("pinterest.com/pin/…", "pin.it/…")),
    Platform("vimeo", N("Vimeo"), ("vimeo.com",), _only_ytdlp(),
             links=("vimeo.com/…",)),
    Platform("dailymotion", N("Dailymotion"), ("dailymotion.com", "dai.ly"), _only_ytdlp(),
             links=("dailymotion.com/video/…", "dai.ly/…")),
    Platform("rumble", N("Rumble"), ("rumble.com",), _only_ytdlp(),
             links=("rumble.com/v…", "rumble.com/embed/…")),
    Platform("odysee", N("Odysee"), ("odysee.com",), _only_ytdlp(),
             links=("odysee.com/@…/…",)),
    Platform("soundcloud", N("SoundCloud"), ("soundcloud.com",), _only_ytdlp(),
             links=("soundcloud.com/…/…", "on.soundcloud.com/…")),
    Platform("bandcamp", N("Bandcamp"), ("bandcamp.com",), _only_ytdlp(),
             links=("….bandcamp.com/track/…",)),
    Platform("mixcloud", N("Mixcloud"), ("mixcloud.com",), _only_ytdlp(),
             links=("mixcloud.com/…/…",)),
    Platform("niconico", N("Niconico"), ("nicovideo.jp", "nico.ms"), _only_ytdlp(),
             links=("nicovideo.jp/watch/…", "nico.ms/…")),
    Platform("archive", N("Archive.org"), ("archive.org",), _only_ytdlp(),
             links=("archive.org/details/…",)),
    Platform("ted", N("TED"), ("ted.com",), _only_ytdlp(),
             links=("ted.com/talks/…",)),
    # Added 2026-11-27 at the user's request, each seen once with yt-dlp, no
    # log-in (a real file, ffprobe: picture + sound): Bluesky 1.8 MB / 29.8 s,
    # LinkedIn 1.7 MB / 13.2 s, Huya 0.8 MB / 14.3 s, Zhihu 6.9 MB / 146 s.
    # Not added: Kick (this PC could not resolve kick.com), Snapchat (yt-dlp's
    # reader broken: "Unable to extract next.js data"), Douyu (needs PhantomJS).
    Platform("bluesky", N("Bluesky"), ("bsky.app",), _only_ytdlp(),
             links=("bsky.app/profile/…/post/…",)),
    Platform("linkedin", N("LinkedIn"), ("linkedin.com",), _only_ytdlp(),
             links=("linkedin.com/posts/…", "linkedin.com/feed/update/…")),
    Platform("huya", N("Huya"), ("huya.com",), _only_ytdlp(),
             links=("huya.com/video/play/…",)),
    Platform("zhihu", N("Zhihu"), ("zhihu.com",), _only_ytdlp(),
             links=("zhihu.com/zvideo/…",)),
    # Snapchat, added the same day WITH a warning (signs.json): yt-dlp's reader
    # is broken (issue 18052); the daily check says when it works again.
    Platform("snapchat", N("Snapchat"), ("snapchat.com",), _only_ytdlp(),
             links=("snapchat.com/spotlight/…",)),
    Platform("wechat_channels", N("WeChat Channels"),
             ("channels.weixin.qq.com", "finder.video.qq.com"),
             (),  # a tool exists, but it does not fit the "paste a link" model
             # Said to the user, so in the user's words and with a next step
             # (§6: "v1 shows a clear message + link"). It used to speak of
             # "the user" and a "root certificate", and stopped there.
             note=N("WeChat videos cannot be downloaded from a link. A separate "
                    "program does it from inside the WeChat PC app: "
                    "github.com/ltaoo/wx_channels_download. It needs "
                    "administrator rights, so {app} does not run it for you.")),
    # Decision 10: protected against copying (DRM), out of scope for good.
    # Named here so a link is REFUSED on sight. Before 2026-09-25 a Netflix
    # link fell through to "Unknown site" and was offered for download with
    # a bright button; Spotify's got yt-dlp's own "[DRM]" error AND the button.
    # No tools, so `is_supported` is False and no log-in is offered.
    Platform("netflix", N("Netflix"), ("netflix.com",), (), note=_DRM),
    Platform("disneyplus", N("Disney+"), ("disneyplus.com",), (), note=_DRM),
    Platform("primevideo", N("Prime Video"), ("primevideo.com",), (), note=_DRM),
    Platform("spotify", N("Spotify"), ("spotify.com",), (), note=_DRM),
)

# A link that points straight at a stream manifest, whatever the site is.
STREAM = Platform(
    "stream", N("Direct stream link"), (),
    (ToolOption("yt-dlp", N("Works most of the time")),
     ToolOption("n-m3u8dl-re", N("Faster, reads more kinds of streams"))),
    links=("….m3u8", "….mpd"),
)


@dataclass(frozen=True)
class Guide:
    """How to copy one site's link, for the help page (the user, 2026-12-23:
    "every platform has its own guide"). [[ ]] marks the part of an example
    that finds the video. The numbers are public test videos; the codes of
    the share links are made up."""

    bar: str                        # what the browser's address bar shows
    must: tuple[str, ...]           # what the address must have, one of them
    open: str = N("Open the video.")
    share: str = ""                 # what the app copies; "" = never seen read
    app: bool = True                # the site has an app with a Share button
    avoid: str = N("The home page of the site.")
    all_of_it: bool = False         # the end of the link matters too


_TRACK, _POST = N("Open the track."), N("Open the post.")

# Every long form was read on 2026-12-23 (docs/BELIEFS.md), and so was every
# kind of share link written here; Kuaishou's could not be (a log-in).
GUIDES: dict[str, Guide] = {
    "youtube": Guide("https://www.youtube.com/[[watch?v=jNQXAC9IVRw]]&list=RDjNQXAC9IVRw&start_radio=1&t=5s",
                     ("watch?v=…", "/shorts/…", "/live/…", "playlist?list=…"), share="[[https://youtu.be/jNQXAC9IVRw]]?si=AbCdEfGhIjKl"),
    "bilibili": Guide("https://www.bilibili.com/[[video/BV1bK411W797]]/?spm_id_from=333.1387.homepage.video_card.click",
                      ("/video/…",), share="【…-哔哩哔哩】 [[https://b23.tv/AbCdEf1]]"),
    "instagram": Guide("https://www.instagram.com/[[reel/Chunk8-jurw]]/?utm_source=ig_web_copy_link",
                       ("/reel/…", "/reels/…", "/p/…"), share="[[https://www.instagram.com/reel/Chunk8-jurw/]]?igsh=AbCdEfGh"),
    "tiktok": Guide("https://www.tiktok.com/@name/[[video/7698991728593833230]]?is_from_webapp=1&sender_device=pc",
                    ("/video/…",), share="[[https://vm.tiktok.com/AbCdEf123/]]",
                    avoid=N("A photo post (/photo/…), with TikTokDownloader.")),
    "douyin": Guide("https://www.douyin.com/user/MS4wLjABAAAA?from_tab_name=main&[[modal_id=6961737553342991651]]&showTab=post",
                    ("modal_id=…", "/video/…"), share="7.43 复制打开抖音，看看… [[https://v.douyin.com/AbCdEf12/]] 10/15",
                    avoid=N("A profile with no video open, or a photo post (/note/…).")),
    "kuaishou": Guide("https://www.kuaishou.com/[[short-video/3xbfsf6nje489hy]]?authorId=3xvn79e97k5ss4q&streamSource=find",
                      ("/short-video/…",)),
    "xiaohongshu": Guide("https://www.xiaohongshu.com/[[explore/6ae9e253000000001b01cd75?xsec_token=AbCdEfGh…]]&xsec_source=pc_feed",
                         ("/explore/…", "/discovery/item/…"), open=_POST, all_of_it=True,
                         share="98 … 😆 [[http://xhslink.com/o/AbCdEf]]，复制本条信息…",
                         avoid=N("A profile: open one of its posts first.")),
    "weibo": Guide("https://[[weibo.com/7827771738/N4xlMvjhI]]?refer_flag=1001030103_&type=comment",
                   ("weibo.com/…/…", "/tv/show/…"), open=_POST),
    "twitter": Guide("https://x.com/name/[[status/719944021058060289]]/video/1",
                     ("/status/…",), open=_POST, share="[[https://x.com/name/status/719944021058060289]]?s=46"),
    "facebook": Guide("https://www.facebook.com/[[watch/?v=10155529876156509]]&ref=sharing",
                      ("watch/?v=…", "/videos/…", "/reel/…"), share="[[https://www.facebook.com/share/r/AbCdEf1234/]]"),
    "reddit": Guide("https://www.reddit.com/r/videos/[[comments/6rrwyj]]/that_small_heart_attack/?utm_source=share",
                    ("/comments/…",), open=_POST),
    "twitch": Guide("https://www.twitch.tv/[[videos/635475444]]?filter=archives&sort=time",
                    ("twitch.tv/…",), open=N("Open the video, the clip or the channel."),
                    share="[[https://clips.twitch.tv/AbCdEfGhIjKl]]"),
    "pinterest": Guide("https://www.pinterest.com/[[pin/664281013778109217]]/sent/?invite_code=0123456789",
                       ("/pin/…",), open=N("Open the pin."), share="[[https://pin.it/AbCdEfGhI]]"),
    "vimeo": Guide("https://[[vimeo.com/73445910]]?share=copy&fl=sv&fe=ci", ("vimeo.com/…",)),
    "dailymotion": Guide("https://www.dailymotion.com/[[video/x5kesuj]]?playlist=x5zhzj", ("/video/…",),
                         share="[[https://dai.ly/x5kesuj]]"),
    "rumble": Guide("https://[[rumble.com/vdmum1]]-moose-the-dog-helps-girls-dig-a-snow-fort.html", ("rumble.com/v…",)),
    "odysee": Guide("https://odysee.com/[[@BrodieRobertson:5/apple-is-tracking-everything-you-do-on:e]]?r=AbCdEfGhIjKl",
                    ("/@…/…",)),
    "soundcloud": Guide("https://[[soundcloud.com/giovannisarani/mezzo-valzer]]?si=0123456789abcdef&utm_source=clipboard",
                        ("soundcloud.com/…/…",), open=_TRACK, share="[[https://on.soundcloud.com/AbCdEfGhIjKl]]"),
    "bandcamp": Guide("https://[[relapsealumni.bandcamp.com/track/hail-to-fire]]?from=search&search_item_id=123456",
                      ("/track/…",), open=_TRACK),
    "mixcloud": Guide("https://www.[[mixcloud.com/dholbach/cryptkeeper]]/?utm_source=widget", ("mixcloud.com/…/…",), open=_TRACK),
    "niconico": Guide("https://www.nicovideo.jp/[[watch/sm8628149]]?ref=garage_share_other&rf=nvpc", ("/watch/…",)),
    "archive": Guide("https://archive.org/[[details/Cops1922]]/Cops-v2.mp4?start=12.5", ("/details/…",), app=False),
    "ted": Guide("https://www.ted.com/[[talks/candace_parker_how_to_break_down_barriers_and_not_accept_limits]]?subtitle=en",
                 ("/talks/…",)),
    "bluesky": Guide("https://bsky.app/[[profile/bsky.app/post/3l3vgf77uco2g]]", ("/post/…",), open=_POST,
                     share="[[https://bsky.app/profile/bsky.app/post/3l3vgf77uco2g]]"),
    "linkedin": Guide("https://www.linkedin.com/[[feed/update/urn:li:activity:7151241570371948544]]/?originTrackingId=AbCdEfGh",
                      ("/posts/…", "/feed/update/…"), open=_POST,
                      share="[[https://www.linkedin.com/posts/name_activity-7151241570371948544-4Gu7]]?utm_source=share",
                      avoid=N("Links with lnkd.in. Open them in your browser, then copy the address from there.")),
    "huya": Guide("https://www.huya.com/[[video/play/1002412640]].html?from=vplay_recommend", ("/video/play/…",)),
    "zhihu": Guide("https://www.zhihu.com/[[zvideo/1342930761977176064]]?utm_source=wechat_session", ("/zvideo/…",)),
    "snapchat": Guide("https://www.snapchat.com/[[spotlight/W7_EDlXWTBiXAEEniNoMPwAAYYWtidGhudGZp]]", ("/spotlight/…",)),
}

# Nothing matched. yt-dlp still knows more than 1,700 sites, so we try it.
# No exact number on screen: it moves with each version (1752 on 2026-09-20,
# 1747 loaded / 1755 listed by 2026.11.04 on 2026-11-10).
UNKNOWN = Platform(
    "unknown", N("Unknown site"), (),
    _only_ytdlp(N("Unknown site: yt-dlp may still work")),
)

STREAM_EXTENSIONS = (".m3u8", ".mpd")

# Link shorteners that hide the real site. They must be resolved before we can
# detect anything (CLAUDE.md, decision 14). Shorteners that belong to ONE site
# (b23.tv, xhslink.com, redd.it...) are NOT here: they are in the domain table.
GENERIC_SHORTENERS = frozenset({
    "bit.ly", "t.co", "tinyurl.com", "is.gd", "ow.ly", "buff.ly",
    "rb.gy", "cutt.ly", "shorturl.at", "goo.gl", "t.cn", "url.cn",
})

_BY_DOMAIN: dict[str, Platform] = {
    domain: platform for platform in PLATFORMS for domain in platform.domains
}

_BY_ID: dict[str, Platform] = {platform.id: platform for platform in PLATFORMS}

# Some hosts carry several products, so the domain alone is not enough.
# ``weixin.qq.com`` serves many things; only ``/sph/`` is a Channels video.
# (host, path prefix, platform id) -- checked before the domain table.
PATH_RULES: tuple[tuple[str, str, str], ...] = (
    ("weixin.qq.com", "/sph/", "wechat_channels"),
)


def _clean_host(host: str) -> str:
    host = host.lower().strip().strip(".")
    return host[4:] if host.startswith("www.") else host


def platform_for_host(host: str, path: str = "") -> Platform | None:
    """Find the platform of a hostname, or None.

    Matches the exact domain and any subdomain of it, so ``m.youtube.com``
    and ``vt.tiktok.com`` are found without listing them one by one.
    ``path`` is only needed for the few hosts listed in ``PATH_RULES``.
    """
    host = _clean_host(host)

    for rule_host, prefix, platform_id in PATH_RULES:
        if (host == rule_host or host.endswith("." + rule_host)) and path.startswith(prefix):
            return _BY_ID[platform_id]

    if host in _BY_DOMAIN:
        return _BY_DOMAIN[host]
    for domain, platform in _BY_DOMAIN.items():
        if host.endswith("." + domain):
            return platform
    return None


def is_generic_shortener(host: str) -> bool:
    return _clean_host(host) in GENERIC_SHORTENERS


def tool_name(tool_id: str) -> str:
    tool = TOOLS.get(tool_id)
    return tool.name if tool else tool_id
