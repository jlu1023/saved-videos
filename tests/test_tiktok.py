"""TikTok photo posts (slideshows): read logged out from the post page, every image downloaded.
No network: the web session is a fake (fake_web.py)."""

import pytest

from saved_videos import fetch, images, tiktok

from .fake_web import JPEG, FakeHTTP, Response, tiktok_item, tiktok_page, tiktok_routes

PID = "7300000000000000123"


def test_photo_ref_reads_urls_and_error_messages():
    assert tiktok.photo_ref(f"https://www.tiktok.com/@chef.anna/photo/{PID}?lang=en") == ("chef.anna", PID)
    assert tiktok.photo_ref(f"ERROR: Unsupported URL: https://www.tiktok.com/@chef.anna/photo/{PID}") == \
        ("chef.anna", PID)
    assert tiktok.photo_ref(f"https://www.tiktok.com/@/photo/{PID}") == ("_", PID)
    assert tiktok.photo_ref(f"https://www.tiktok.com/@chef.anna/video/{PID}") is None
    # The page that carries a photo post's data for a visitor is its /video/ URL.
    assert tiktok.page_url("chef.anna", PID) == f"https://www.tiktok.com/@chef.anna/video/{PID}"
    assert tiktok.page_url(None, PID) == f"https://www.tiktok.com/@_/video/{PID}"


def test_caption_has_title_text_and_named_music_once():
    item = tiktok_item(slides=["", "1. Peanut noodles", "Five noodle bowls for busy weeks #recipe"],
                       music={"title": "Slow Song", "authorName": "Some Band", "original": False})
    assert tiktok.caption(item) == ("Five noodle bowls\n\nFive noodle bowls for busy weeks #recipe\n\n"
                                    "1. Peanut noodles\n\nMusic: Slow Song (Some Band)")
    plain = tiktok_item(title="", contents=[])
    assert tiktok.caption(plain) == "Five noodle bowls for busy weeks #recipe"  # no "original sound"


@pytest.mark.parametrize("status, kind, stops", [
    (10216, "private", False),
    (10222, "private", False),
    (10204, "geo-blocked", False),
    (10231, "removed", False),
])
def test_page_status_codes(status, kind, stops):
    with pytest.raises(fetch.FetchError) as e:
        tiktok.parse_item(tiktok_page(None, status), PID)
    assert e.value.kind == kind
    assert e.value.stops_platform is stops


def test_page_without_data_is_a_challenge_and_stops_tiktok():
    with pytest.raises(fetch.FetchError) as e:
        tiktok.parse_item("<html><body>Please wait...</body></html>", PID)
    assert e.value.kind == "bot check" and e.value.stops_platform


def test_age_gated_post_needs_login():
    item = tiktok_item(isContentClassified=True)
    item["imagePost"] = {}
    with pytest.raises(fetch.FetchError) as e:
        tiktok.parse_item(tiktok_page(item), PID)
    assert e.value.kind == "login required"


def test_every_slide_is_downloaded_in_order(tmp_path):
    # TikTok allows up to 35 slides: all of them go to the card, none are left out.
    item = tiktok_item(n_images=35)
    http = FakeHTTP(tiktok_routes(item))
    got = tiktok.fetch_photo("chef.anna", PID, tmp_path, http=http)
    assert [p.name for p in got.images] == [f"image_{n:02d}.jpg" for n in range(1, 36)]
    assert all(p.parent == images.image_dir(tmp_path) and p.read_bytes() == JPEG for p in got.images)
    assert not list(images.image_dir(tmp_path).glob("raw_*"))
    assert got.url == f"https://www.tiktok.com/@chef.anna/photo/{PID}"
    assert got.uploader == "chef.anna"
    assert got.video_path is None and got.duration is None
    assert got.caption.startswith("Five noodle bowls")
    page, *imgs = http.calls
    assert page[0] == f"https://www.tiktok.com/@chef.anna/video/{PID}"
    assert page[1] == {"Referer": "https://www.tiktok.com/"}  # and no Cookie header, ever
    assert len(imgs) == 35 and all("Cookie" not in h for _, h in http.calls)


def test_handle_comes_from_the_post_when_the_link_had_none(tmp_path):
    http = FakeHTTP(tiktok_routes(tiktok_item(n_images=1)))
    got = tiktok.fetch_photo(None, PID, tmp_path, http=http)
    assert http.urls()[0] == f"https://www.tiktok.com/@_/video/{PID}"
    assert got.url == f"https://www.tiktok.com/@chef.anna/photo/{PID}"


def test_a_failing_mirror_falls_back_and_a_dead_image_is_skipped(tmp_path):
    item = tiktok_item(n_images=3)

    def cdn(url):
        if "p16.cdn.example" in url and url.split("/")[-1].startswith("2."):
            return Response(403, "forbidden")
        if url.split("/")[-1].startswith("3."):
            return Response(200, "<html>not an image</html>")
        return Response(200, content=JPEG)

    http = FakeHTTP({"tiktok.com/@": Response(200, tiktok_page(item)), "cdn.example/img/": cdn})
    got = tiktok.fetch_photo("chef.anna", PID, tmp_path, http=http)
    assert [p.name for p in got.images] == ["image_01.jpg", "image_02.jpg"]
    assert any("p19.cdn.example" in u and "/2.jpeg" in u for u in http.urls())


def test_no_image_downloads_at_all_is_an_error(tmp_path):
    http = FakeHTTP({"tiktok.com/@": Response(200, tiktok_page(tiktok_item(n_images=2)))})
    with pytest.raises(fetch.FetchError, match="none of the 2 images"):
        tiktok.fetch_photo("chef.anna", PID, tmp_path, http=http)


@pytest.mark.parametrize("resp, kind, stops", [
    (Response(429, "slow down"), "rate-limited", True),
    (Response(200, "<html></html>", url="https://www.tiktok.com/login?redirect_url=x"), "login required", False),
    (Response(404, "gone"), "removed", False),
])
def test_page_errors(tmp_path, resp, kind, stops):
    with pytest.raises(fetch.FetchError) as e:
        tiktok.fetch_photo("chef.anna", PID, tmp_path, http=FakeHTTP({"tiktok.com/@": resp}))
    assert e.value.kind == kind and e.value.stops_platform is stops


class NeverYDL:
    def __init__(self, opts):
        raise AssertionError("yt-dlp must not be used for a /photo/ URL")


def test_photo_urls_skip_yt_dlp(tmp_path):
    http = FakeHTTP(tiktok_routes(tiktok_item(n_images=2)))
    got = fetch.fetch(f"https://www.tiktok.com/@chef.anna/photo/{PID}", tmp_path, "tiktok", ydl_cls=NeverYDL,
                      http=http)
    assert len(got.images) == 2


class SoundOnlyYDL:
    """yt-dlp on a photo post's /video/ or share URL: the soundtrack and no video."""

    def __init__(self, opts):
        self.opts = opts

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def extract_info(self, url, download=True):
        out = self.opts["outtmpl"]["default"].replace("%(ext)s", "m4a")
        open(out, "wb").write(b"sound")
        return {"id": PID, "uploader": "chef.anna", "vcodec": "none", "description": "x"}


def test_share_link_that_is_a_photo_post(tmp_path):
    http = FakeHTTP(tiktok_routes(tiktok_item(n_images=4)))
    got = fetch.fetch(f"https://www.tiktokv.com/share/video/{PID}/", tmp_path, "tiktok", ydl_cls=SoundOnlyYDL,
                      http=http)
    assert len(got.images) == 4
    assert http.urls()[0] == f"https://www.tiktok.com/@chef.anna/video/{PID}"
    assert not list(tmp_path.glob("video.*"))  # the soundtrack is not kept


class UnsupportedYDL(SoundOnlyYDL):
    """yt-dlp on a short link that resolves to a photo post."""

    def extract_info(self, url, download=True):
        raise Exception(f"ERROR: Unsupported URL: https://www.tiktok.com/@chef.anna/photo/{PID}?_r=1")


def test_short_link_to_a_photo_post(tmp_path):
    http = FakeHTTP(tiktok_routes(tiktok_item(n_images=1)))
    got = fetch.fetch("https://vm.tiktok.com/ZMabc123/", tmp_path, "tiktok", ydl_cls=UnsupportedYDL, http=http)
    assert got.video_id == PID
    assert got.url == f"https://www.tiktok.com/@chef.anna/photo/{PID}"


def test_other_yt_dlp_errors_are_not_turned_into_photo_fetches(tmp_path):
    class Removed(SoundOnlyYDL):
        def extract_info(self, url, download=True):
            raise Exception("ERROR: [TikTok] 1: Video not available, status code 10231")

    http = FakeHTTP()
    with pytest.raises(fetch.FetchError) as e:
        fetch.fetch(f"https://www.tiktok.com/@chef.anna/video/{PID}", tmp_path, "tiktok", ydl_cls=Removed, http=http)
    assert e.value.kind == "removed" and http.calls == []
