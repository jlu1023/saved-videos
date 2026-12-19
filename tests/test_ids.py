import pytest

from saved_videos import ids


@pytest.mark.parametrize(
    "url, key, canonical",
    [
        (
            "https://www.tiktok.com/@chef.anna/video/7312345678901234567",
            "tiktok:7312345678901234567",
            "https://www.tiktok.com/@chef.anna/video/7312345678901234567",
        ),
        (
            "https://www.tiktok.com/@chef.anna/video/7312345678901234567?is_from_webapp=1&sender_device=pc",
            "tiktok:7312345678901234567",
            "https://www.tiktok.com/@chef.anna/video/7312345678901234567",
        ),
        (
            "http://tiktok.com/@chef.anna/video/7312345678901234567/",
            "tiktok:7312345678901234567",
            "https://www.tiktok.com/@chef.anna/video/7312345678901234567",
        ),
        (
            "https://www.tiktokv.com/share/video/7312345678901234567/",
            "tiktok:7312345678901234567",
            "https://www.tiktok.com/@_/video/7312345678901234567",
        ),
        (
            "www.tiktok.com/@x/video/7312345678901234567",
            "tiktok:7312345678901234567",
            "https://www.tiktok.com/@x/video/7312345678901234567",
        ),
        (
            "https://m.tiktok.com/v/7312345678901234567.html",
            "tiktok:7312345678901234567",
            "https://www.tiktok.com/@_/video/7312345678901234567",
        ),
        (
            "https://www.instagram.com/p/C1a2B3c4D5e/",
            "instagram:C1a2B3c4D5e",
            "https://www.instagram.com/p/C1a2B3c4D5e/",
        ),
        (
            "https://www.instagram.com/reel/C1a2B3c4D5e/?igsh=abc123",
            "instagram:C1a2B3c4D5e",
            "https://www.instagram.com/reel/C1a2B3c4D5e/",
        ),
        (
            "https://instagram.com/reels/C1a2B3c4D5e",
            "instagram:C1a2B3c4D5e",
            "https://www.instagram.com/reel/C1a2B3c4D5e/",
        ),
        (
            "https://www.instagram.com/tv/C1a2B3c4D5e/",
            "instagram:C1a2B3c4D5e",
            "https://www.instagram.com/tv/C1a2B3c4D5e/",
        ),
        (
            "https://www.instagram.com/some.user/p/C1a2B3c4D5e/",
            "instagram:C1a2B3c4D5e",
            "https://www.instagram.com/p/C1a2B3c4D5e/",
        ),
    ],
)
def test_normalise_known_forms(url, key, canonical):
    ref = ids.normalise(url)
    assert ref is not None
    assert ref.key == key
    assert ref.url == canonical
    assert ref.resolved is True


@pytest.mark.parametrize(
    "url, canonical",
    [
        ("https://www.tiktok.com/@chef.anna/photo/7312345678901234567",
         "https://www.tiktok.com/@chef.anna/photo/7312345678901234567"),
        ("https://www.tiktok.com/@chef.anna/photo/7312345678901234567?is_from_webapp=1&lang=en",
         "https://www.tiktok.com/@chef.anna/photo/7312345678901234567"),
        ("tiktok.com/@chef.anna/photo/7312345678901234567/",
         "https://www.tiktok.com/@chef.anna/photo/7312345678901234567"),
        ("https://m.tiktok.com/@/photo/7312345678901234567", "https://www.tiktok.com/@_/photo/7312345678901234567"),
    ],
)
def test_tiktok_photo_posts_share_the_video_key_space(url, canonical):
    # Photo posts and videos have ids from the same series: one key space, the /photo/ URL kept.
    ref = ids.normalise(url)
    assert ref.key == "tiktok:7312345678901234567"
    assert ref.platform == "tiktok"
    assert ref.url == canonical
    assert ids.normalise(canonical.replace("/photo/", "/video/")).key == ref.key


def test_photo_links_in_a_harvest_file():
    text = ("# chunk 1 of 1, 3 links\nhttps://www.tiktok.com/@a/photo/111\n"
            "https://www.tiktok.com/@a/video/222\nhttps://www.tiktok.com/@b/photo/333\n")
    refs = ids.find_refs(text)
    assert [r.key for r in refs] == ["tiktok:111", "tiktok:222", "tiktok:333"]
    assert refs[0].url == "https://www.tiktok.com/@a/photo/111"


def test_platform_is_set():
    assert ids.normalise("https://www.tiktok.com/@a/video/123").platform == "tiktok"
    assert ids.normalise("https://www.instagram.com/p/ABC/").platform == "instagram"


@pytest.mark.parametrize(
    "url, code",
    [
        ("https://vm.tiktok.com/ZMabc123/", "ZMabc123"),
        ("https://vt.tiktok.com/ZSxyz789", "ZSxyz789"),
        ("https://www.tiktok.com/t/ZTqwe456/", "ZTqwe456"),
    ],
)
def test_short_links_are_provisional(url, code):
    ref = ids.normalise(url)
    assert ref.platform == "tiktok"
    assert ref.resolved is False
    assert ref.key == f"tiktok:short:{code}"
    assert code in ref.url


@pytest.mark.parametrize(
    "url",
    [
        "https://www.tiktok.com/@chef.anna",
        "https://www.tiktok.com/music/original-sound-123",
        "https://www.instagram.com/chef.anna/",
        "https://www.instagram.com/explore/tags/food/",
        "https://www.youtube.com/watch?v=abc",
        "not a url",
        "",
    ],
)
def test_non_post_urls_are_rejected(url):
    assert ids.normalise(url) is None


def test_key_from_info():
    assert ids.key_for("tiktok", "7312345678901234567") == "tiktok:7312345678901234567"
    assert ids.key_for("instagram", "C1a2B3c4D5e") == "instagram:C1a2B3c4D5e"


def test_find_urls_in_text():
    text = (
        "# chunk 1 of 1, 2 links\n"
        "https://www.tiktok.com/@a/video/111\n"
        "see https://www.instagram.com/reel/XYZ/ and junk"
    )
    found = [r.key for r in ids.find_refs(text)]
    assert found == ["tiktok:111", "instagram:XYZ"]


YT = "dQw4w9WgXcQ"
YT_URL = f"https://www.youtube.com/watch?v={YT}"


@pytest.mark.parametrize(
    "url",
    [
        f"https://www.youtube.com/watch?v={YT}",
        f"https://youtube.com/watch?v={YT}&list=PLabc123&index=4",
        f"https://www.youtube.com/watch?list=WL&v={YT}&t=42s",
        f"https://www.youtube.com/watch?v={YT}&t=1m30s&pp=ygUFaGVsbG8%3D",
        f"http://m.youtube.com/watch?v={YT}&feature=share",
        f"https://music.youtube.com/watch?v={YT}&list=RDAMVM{YT}",
        f"https://youtu.be/{YT}",
        f"https://youtu.be/{YT}?si=abcDEF123&t=10",
        f"https://www.youtube.com/shorts/{YT}",
        f"https://youtube.com/shorts/{YT}?feature=share",
        f"https://m.youtube.com/shorts/{YT}/",
        f"www.youtube.com/watch?v={YT}",
        f"youtu.be/{YT}",
    ],
)
def test_youtube_forms(url):
    ref = ids.normalise(url)
    assert ref is not None, url
    assert ref.platform == "youtube"
    assert ref.key == f"youtube:{YT}"
    assert ref.url == YT_URL
    assert ref.resolved is True


@pytest.mark.parametrize(
    "url",
    [
        "https://www.youtube.com/playlist?list=PLabc123",
        "https://www.youtube.com/@3blue1brown",
        "https://www.youtube.com/channel/UCYO_jab_esuFRV4b17AJtAw",
        "https://www.youtube.com/watch?v=tooshort",
        "https://www.youtube.com/watch?v=waytoolong12345",
        "https://www.youtube.com/watch?list=PLabc123",
        "https://youtu.be/",
        "https://www.youtube.com/shorts/",
        "https://notyoutube.com/watch?v=dQw4w9WgXcQ",
        "https://www.youtube.com.evil.example/watch?v=dQw4w9WgXcQ",
    ],
)
def test_youtube_non_video_urls_are_rejected(url):
    assert ids.normalise(url) is None


def test_youtube_ids_keep_dash_and_underscore():
    ref = ids.normalise("https://youtu.be/a-B_c1D2e3F")
    assert ref.key == "youtube:a-B_c1D2e3F"
    assert ref.url == "https://www.youtube.com/watch?v=a-B_c1D2e3F"


def test_find_youtube_urls_in_text():
    text = (
        f"https://www.youtube.com/watch?v={YT}&list=WL&index=2\n"
        f"https://youtu.be/{YT}\n"
        "https://www.youtube.com/shorts/abcdefghijk, then "
        "https://www.youtube.com/playlist?list=PLx"
    )
    assert [r.key for r in ids.find_refs(text)] == [f"youtube:{YT}", "youtube:abcdefghijk"]
