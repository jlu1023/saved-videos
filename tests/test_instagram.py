"""Instagram logged out: the public embed page first, then yt-dlp with no cookies, then (only if
the user made one) cookies.txt. No network: the web session is a fake (fake_web.py)."""

import pytest

from saved_videos import fetch, images, instagram

from .fake_web import JPEG, FakeHTTP, Response, ig_embed, ig_media, ig_node

CODE = "C0dE123abcd"
URL = f"https://www.instagram.com/p/{CODE}/"
EMBED = f"https://www.instagram.com/p/{CODE}/embed/captioned/"


class NeverYDL:
    def __init__(self, opts):
        raise AssertionError("yt-dlp must not run when the embed page had the post")


class GuestYDL:
    """yt-dlp: records whether it got a cookie file; fails logged out when told to."""

    calls: list = []
    fail_logged_out: str | None = None

    def __init__(self, opts):
        self.opts = opts

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def extract_info(self, url, download=True):
        GuestYDL.calls.append(self.opts.get("cookiefile"))
        if GuestYDL.fail_logged_out and "cookiefile" not in self.opts:
            raise Exception(GuestYDL.fail_logged_out)
        open(self.opts["outtmpl"]["default"].replace("%(ext)s", "mp4"), "wb").write(b"video")
        return {"id": CODE, "description": "", "channel": None, "duration": 12, "vcodec": "h264"}


@pytest.fixture(autouse=True)
def reset_ydl():
    GuestYDL.calls = []
    GuestYDL.fail_logged_out = None


def test_shortcode_from_post_reel_and_tv_urls():
    assert instagram.shortcode(URL) == CODE
    assert instagram.shortcode(f"https://www.instagram.com/reel/{CODE}/?igsh=x") == CODE
    assert instagram.shortcode(f"https://instagram.com/some.user/p/{CODE}") == CODE
    assert instagram.shortcode("https://www.instagram.com/explore/") is None


def test_parse_embed_video_photo_and_carousel():
    v = instagram.parse_embed(ig_embed(ig_media(typename="GraphVideo", video_url="https://video.example/v.mp4",
                                                duration=55.0, caption="How to host models")))
    assert (v.kind, v.video_url, v.duration, v.owner, v.caption) == \
        ("video", "https://video.example/v.mp4", 55.0, "cafe.hunter", "How to host models")
    p = instagram.parse_embed(ig_embed(ig_media()))
    assert (p.kind, p.video_url, p.image_urls) == ("image", None, ["https://scontent.example/p/1.jpg"])
    kids = [ig_node(f"k{i}", display=f"https://scontent.example/c/{i}.jpg") for i in range(12)]
    kids[3] = ig_node("k3", "GraphVideo", video_url="https://video.example/k3.mp4",
                      display="https://scontent.example/c/3.jpg")
    c = instagram.parse_embed(ig_embed(ig_media(typename="GraphSidecar", children=kids)))
    assert c.kind == "carousel" and c.video_url is None  # mixed: every item as an image
    assert c.image_urls == [f"https://scontent.example/c/{i}.jpg" for i in range(12)]


def test_named_music_is_added_to_the_caption():
    media = ig_media(typename="GraphVideo", video_url="https://video.example/v.mp4")
    media["clips_music_attribution_info"] = {"song_name": "Slow Song", "artist_name": "Some Band",
                                             "uses_original_audio": False}
    assert instagram.parse_embed(ig_embed(media)).caption == "Three cafes in town\n\nMusic: Slow Song (Some Band)"
    media["clips_music_attribution_info"] = {"song_name": "Original audio", "uses_original_audio": True}
    assert instagram.parse_embed(ig_embed(media)).caption == "Three cafes in town"


def test_embed_without_post_data_is_none():
    assert instagram.parse_embed("<html>Sorry, this page isn't available.</html>") is None
    assert instagram.parse_embed(ig_embed(None, typename="GraphImage")) is None


def test_video_comes_from_the_embed_page_alone(tmp_path):
    media = ig_media(typename="GraphVideo", video_url="https://video.example/v.mp4", duration=55.0)
    http = FakeHTTP({EMBED: Response(200, ig_embed(media)), "video.example": Response(200, content=b"mp4 bytes")})
    got = fetch.fetch(URL, tmp_path, "instagram", ydl_cls=NeverYDL, http=http)
    assert got.video_path == tmp_path / "video.mp4" and got.video_path.read_bytes() == b"mp4 bytes"
    assert (got.video_id, got.url, got.uploader, got.duration) == (CODE, URL, "cafe.hunter", 55.0)
    assert got.images == []
    assert http.urls() == [EMBED, "https://video.example/v.mp4"]
    assert all("Cookie" not in h for _, h in http.calls)


def test_carousel_becomes_every_image(tmp_path):
    kids = [ig_node(f"k{i}", display=f"https://scontent.example/c/{i}.jpg") for i in range(14)]
    http = FakeHTTP({EMBED: Response(200, ig_embed(ig_media(typename="GraphSidecar", children=kids))),
                     "scontent.example": Response(200, content=JPEG)})
    got = fetch.fetch(URL, tmp_path, "instagram", ydl_cls=NeverYDL, http=http)
    assert [p.name for p in got.images] == [f"image_{i:02d}.jpg" for i in range(1, 15)]
    assert got.video_path is None and got.caption == "Three cafes in town"
    assert images.find(tmp_path) == got.images


def test_single_photo(tmp_path):
    http = FakeHTTP({EMBED: Response(200, ig_embed(ig_media())), "scontent.example": Response(200, content=JPEG)})
    got = fetch.fetch(URL, tmp_path, "instagram", ydl_cls=NeverYDL, http=http)
    assert [p.name for p in got.images] == ["image_01.jpg"]


def test_carousel_of_videos_only_is_its_first_video(tmp_path):
    kids = [ig_node(f"k{i}", "GraphVideo", video_url=f"https://video.example/{i}.mp4") for i in range(3)]
    http = FakeHTTP({EMBED: Response(200, ig_embed(ig_media(typename="GraphSidecar", children=kids))),
                     "video.example/0.mp4": Response(200, content=b"first")})
    got = fetch.fetch(URL, tmp_path, "instagram", ydl_cls=NeverYDL, http=http)
    assert got.video_path.read_bytes() == b"first"


def test_no_post_data_falls_back_to_yt_dlp_logged_out(tmp_path):
    jar = tmp_path / "cookies-placeholder"
    jar.write_bytes(b"")  # exists, but logged out works, so it is not used
    http = FakeHTTP({EMBED: Response(200, "<html>no data</html>")})
    got = fetch.fetch(URL, tmp_path / "m", "instagram", cookies=jar, ydl_cls=GuestYDL, http=http)
    assert GuestYDL.calls == [None]
    assert got.video_path.name == "video.mp4"


def test_video_without_url_on_the_embed_page_uses_yt_dlp_and_keeps_the_caption(tmp_path):
    http = FakeHTTP({EMBED: Response(200, ig_embed(ig_media(typename="GraphVideo", duration=31.5)))})

    class NoDuration(GuestYDL):
        def extract_info(self, url, download=True):
            info = super().extract_info(url, download)
            info["duration"] = None
            return info

    got = fetch.fetch(URL, tmp_path, "instagram", ydl_cls=NoDuration, http=http)
    assert GuestYDL.calls == [None]
    assert got.caption == "Three cafes in town" and got.uploader == "cafe.hunter"
    assert got.duration == 31.5  # yt-dlp had none; the embed page did


def test_cookie_file_only_after_logged_out_fails(tmp_path):
    jar = tmp_path / "cookies-placeholder"
    jar.write_bytes(b"")
    GuestYDL.fail_logged_out = "ERROR: [Instagram] X: Instagram sent an empty media response."
    got = fetch.fetch(URL, tmp_path / "m", "instagram", cookies=jar, ydl_cls=GuestYDL, http=FakeHTTP())
    assert GuestYDL.calls == [None, str(jar)]
    assert got.video_path is not None


def test_without_a_cookie_file_a_login_wall_stops_instagram(tmp_path):
    GuestYDL.fail_logged_out = "ERROR: [Instagram] X: Instagram sent an empty media response."
    with pytest.raises(fetch.FetchError) as e:
        fetch.fetch(URL, tmp_path, "instagram", cookies=tmp_path / "missing.txt", ydl_cls=GuestYDL, http=FakeHTTP())
    assert e.value.kind == "login required" and e.value.stops_platform
    assert GuestYDL.calls == [None]


def test_a_logged_out_rate_limit_is_not_retried_with_cookies(tmp_path):
    jar = tmp_path / "cookies-placeholder"
    jar.write_bytes(b"")
    GuestYDL.fail_logged_out = "ERROR: Unable to download webpage: HTTP Error 429: Too Many Requests"
    with pytest.raises(fetch.FetchError) as e:
        fetch.fetch(URL, tmp_path, "instagram", cookies=jar, ydl_cls=GuestYDL, http=FakeHTTP())
    assert e.value.kind == "rate-limited" and e.value.stops_platform
    assert GuestYDL.calls == [None]


@pytest.mark.parametrize("resp", [
    Response(429, "slow down"),
    Response(200, "<html>log in</html>", url="https://www.instagram.com/accounts/login/?next=/p/x/"),
])
def test_embed_page_walls_stop_instagram_before_yt_dlp(tmp_path, resp):
    with pytest.raises(fetch.FetchError) as e:
        fetch.fetch(URL, tmp_path, "instagram", ydl_cls=NeverYDL, http=FakeHTTP({EMBED: resp}))
    assert e.value.stops_platform


def test_images_that_never_download_are_an_error(tmp_path):
    http = FakeHTTP({EMBED: Response(200, ig_embed(ig_media()))})  # the image URL is a 404
    with pytest.raises(fetch.FetchError, match="none of the 1 images"):
        fetch.fetch(URL, tmp_path, "instagram", ydl_cls=NeverYDL, http=http)


def test_the_two_instagram_requests_for_one_post_are_spaced(tmp_path, monkeypatch):
    monkeypatch.setattr(instagram, "FALLBACK_PAUSE", (5.0, 10.0))
    slept = []
    instagram.fetch(URL, tmp_path, ydl_cls=GuestYDL, http=FakeHTTP(), sleep=slept.append)
    assert len(slept) == 1 and 5 <= slept[0] <= 10
