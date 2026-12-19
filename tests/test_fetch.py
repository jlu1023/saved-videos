import pytest

from saved_videos import fetch

from .fake_web import FakeHTTP


@pytest.mark.parametrize(
    "message, kind",
    [
        ("ERROR: [TikTok] 123: Video not available, status code 10231", "removed"),
        ("ERROR: [TikTok] 123: You do not have permission to view this post. Log into an account that has access."
         " Use --cookies-from-browser or --cookies for the authentication.", "private"),
        ("ERROR: [Instagram] C1: Requested content is not available, rate-limit reached or login required. "
         "Use --cookies-from-browser or --cookies for the authentication.", "rate-limited"),
        ("ERROR: [Instagram] C1: The webpage request was redirected to the login page. You have exceeded the "
         "rate-limit for accessing posts anonymously", "rate-limited"),
        ("ERROR: Unable to download webpage: HTTP Error 429: Too Many Requests", "rate-limited"),
        ("ERROR: [TikTok] 123: TikTok is requiring login for access to this content. Use --cookies", "login required"),
        ("ERROR: [Instagram] C1: Restricted Video: You must be 18 years old. Use --cookies", "login required"),
        ("ERROR: [TikTok] 123: This video is not available from your location due to geo restriction", "geo-blocked"),
        ("ERROR: [TikTok] 123: Your IP address is blocked from accessing this post", "geo-blocked"),
        ("ERROR: [Instagram] C1: There is no video in this post", "image post"),
        ("ERROR: Unsupported URL: https://www.tiktok.com/@a/photo/123", "image post"),
        ("ERROR: [Instagram] C1: Instagram sent an empty media response.", "login required"),
        ("ERROR: something odd happened", "other"),
    ],
)
def test_classify_error(message, kind):
    assert fetch.classify_error(message) == kind


def test_stop_rules():
    assert fetch.FetchError("rate-limited", "x", "instagram").stops_platform
    assert fetch.FetchError("login required", "x", "instagram").stops_platform
    assert fetch.FetchError("rate-limited", "x", "tiktok").stops_platform
    assert not fetch.FetchError("login required", "x", "tiktok").stops_platform
    assert not fetch.FetchError("removed", "x", "instagram").stops_platform


def test_pause_ranges():
    slept = []
    for _ in range(50):
        fetch.pause("tiktok", sleep=slept.append)
        fetch.pause("instagram", sleep=slept.append)
    tiktok, insta = slept[0::2], slept[1::2]
    assert all(3 <= s <= 6 for s in tiktok)
    assert all(20 <= s <= 40 for s in insta)


class FakeYDL:
    """Stands in for yt_dlp.YoutubeDL: records options, writes the files a download would."""

    last_opts = None

    def __init__(self, opts):
        FakeYDL.last_opts = opts
        self.opts = opts

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def extract_info(self, url, download=True):
        if "fail" in url:
            raise Exception("ERROR: [TikTok] 9: Video not available, status code 10231")
        out = self.opts["outtmpl"]["default"].replace("%(ext)s", "mp4")
        open(out, "wb").write(b"video")
        sub = self.opts["outtmpl"]["subtitle"].replace("%(ext)s", "en.vtt")
        open(sub, "w", encoding="utf-8").write("WEBVTT\n")
        return {
            "id": "7312345678901234567",
            "webpage_url": "https://www.tiktok.com/@chef.anna/video/7312345678901234567",
            "description": "Chilli oil noodles #recipe",
            "uploader": "chef.anna",
            "channel": "Anna Cooks",
            "duration": 42,
            "vcodec": "h264",
            "requested_downloads": [{"filepath": out}],
        }


def test_fetch_with_fake_ydl(tmp_path):
    res = fetch.fetch("https://vm.tiktok.com/ZMabc/", tmp_path, "tiktok", ydl_cls=FakeYDL)
    assert res.video_id == "7312345678901234567"
    assert res.url == "https://www.tiktok.com/@chef.anna/video/7312345678901234567"
    assert res.caption == "Chilli oil noodles #recipe"
    assert res.uploader == "chef.anna"
    assert res.duration == 42
    assert res.video_path.name == "video.mp4"
    assert res.subtitle_path.name == "subs.en.vtt"
    opts = FakeYDL.last_opts
    assert opts["writesubtitles"] and opts["writeautomaticsub"]
    assert "cookiefile" not in opts


def test_fetch_error_is_classified(tmp_path):
    with pytest.raises(fetch.FetchError) as e:
        fetch.fetch("https://www.tiktok.com/@a/video/fail", tmp_path, "tiktok", ydl_cls=FakeYDL)
    assert e.value.kind == "removed"


def test_instagram_uses_cookie_path_only_if_present(tmp_path):
    # The embed page has nothing (404 from the fake), so yt-dlp runs logged out; it works, and a
    # cookie path that does not exist is never handed on anyway.
    cookies = tmp_path / "cookies.txt"  # never created: the option must not be set
    fetch.fetch("https://www.instagram.com/reel/ABC/", tmp_path / "m1", "instagram",
                cookies=cookies, ydl_cls=FakeYDL, http=FakeHTTP())
    assert "cookiefile" not in FakeYDL.last_opts


def test_instagram_uploader_prefers_handle(tmp_path):
    class IGFake(FakeYDL):
        def extract_info(self, url, download=True):
            info = super().extract_info(url, download)
            info.update({"uploader": "Anna Smith", "channel": "anna.cooks", "id": "ABC"})
            return info

    res = fetch.fetch("https://www.instagram.com/reel/ABC/", tmp_path, "instagram", ydl_cls=IGFake, http=FakeHTTP())
    assert res.uploader == "anna.cooks"


def test_audio_only_result_is_image_post(tmp_path):
    # yt-dlp's view of a photo post: sound and no video. fetch() then reads the post itself
    # (test_tiktok.py); here, what yt-dlp alone reports, with what it read for that next step.
    class AudioOnly(FakeYDL):
        def extract_info(self, url, download=True):
            info = super().extract_info(url, download)
            info["vcodec"] = "none"
            return info

    with pytest.raises(fetch.NoVideo) as e:
        fetch.fetch_ytdlp("https://www.tiktok.com/@a/video/1", tmp_path, "tiktok", ydl_cls=AudioOnly)
    assert e.value.kind == "image post"
    assert e.value.info["id"] == "7312345678901234567" and e.value.info["uploader"] == "chef.anna"


def test_instagram_cookie_file_is_only_a_fallback(tmp_path):
    jar = tmp_path / "placeholder"  # empty stand-in; the fake never reads it
    jar.write_bytes(b"")
    # Logged out works: the cookie file is not used even though it exists.
    fetch.fetch("https://www.instagram.com/reel/ABC/", tmp_path / "m2", "instagram", cookies=jar, ydl_cls=FakeYDL,
                http=FakeHTTP())
    assert "cookiefile" not in FakeYDL.last_opts

    # Logged out fails with a login wall: one more try, with the file.
    tries = []

    class GuestWall(FakeYDL):
        def extract_info(self, url, download=True):
            tries.append(self.opts.get("cookiefile"))
            if "cookiefile" not in self.opts:
                raise Exception("ERROR: [Instagram] ABC: Instagram sent an empty media response.")
            return super().extract_info(url, download)

    res = fetch.fetch("https://www.instagram.com/reel/ABC/", tmp_path / "m3", "instagram", cookies=jar,
                      ydl_cls=GuestWall, http=FakeHTTP())
    assert tries == [None, str(jar)]
    assert res.video_path.name == "video.mp4"
    # TikTok never gets it.
    fetch.fetch("https://www.tiktok.com/@a/video/1", tmp_path / "m4", "tiktok", cookies=jar, ydl_cls=FakeYDL)
    assert "cookiefile" not in FakeYDL.last_opts


def test_list_collection_flat(tmp_path):
    class Flat(FakeYDL):
        def extract_info(self, url, download=True):
            assert self.opts["extract_flat"] == "in_playlist"
            return {"_type": "playlist", "entries": [
                {"url": "https://www.tiktok.com/@a/video/1"}, None, {"url": "https://www.tiktok.com/@b/video/2"}]}

    urls = fetch.list_collection("https://www.tiktok.com/@me/collection/Food-7300000000000000000", ydl_cls=Flat)
    assert urls == ["https://www.tiktok.com/@a/video/1", "https://www.tiktok.com/@b/video/2"]
    with pytest.raises(ValueError):
        fetch.list_collection("https://www.tiktok.com/@me", ydl_cls=Flat)


@pytest.mark.parametrize(
    "message, kind, stops",
    [
        ("ERROR: [youtube] abc: Sign in to confirm you’re not a bot. Use --cookies-from-browser or --cookies",
         "bot check", True),
        ("ERROR: [youtube] abc: Sign in to confirm you're not a bot. This helps protect our community.",
         "bot check", True),
        ("ERROR: [youtube] abc: Video unavailable. YouTube is requiring a captcha challenge before playback",
         "bot check", True),
        ("ERROR: Unable to download webpage: redirected to https://consent.youtube.com/m?continue=x", "bot check", True),
        ("ERROR: [youtube] abc: Our systems have detected unusual traffic from your computer network", "bot check", True),
        ("ERROR: [youtube] abc: This content isn't available, try again later. The current session has been"
         " rate-limited by YouTube for up to an hour.", "rate-limited", True),
        ("ERROR: [youtube] abc: Sign in to confirm your age. This video may be inappropriate for some users.",
         "login required", False),
        ("ERROR: [youtube] abc: Join this channel to get access to members-only content like this video",
         "login required", False),
        ("ERROR: [youtube] abc: Private video. Sign in if you've been granted access to this video", "private", False),
        ("ERROR: [youtube] abc: Video unavailable. This video has been removed by the uploader", "removed", False),
        ("ERROR: [youtube] abc: Video unavailable. This video is no longer available because the YouTube account"
         " associated with this video has been terminated.", "removed", False),
        ("ERROR: [youtube] abc: The uploader has not made this video available in your country", "geo-blocked", False),
    ],
)
def test_classify_youtube_errors(message, kind, stops):
    assert fetch.classify_error(message) == kind
    assert fetch.FetchError(kind, message, "youtube").stops_platform is stops


def test_bot_check_stops_any_platform():
    assert fetch.FetchError("bot check", "x", "youtube").stops_platform
    assert not fetch.FetchError("login required", "x", "youtube").stops_platform


def test_youtube_pause_range():
    slept = []
    for _ in range(100):
        fetch.pause("youtube", sleep=slept.append)
    assert all(3 <= s <= 8 for s in slept)
    assert max(slept) > 6  # the wider range is really used
