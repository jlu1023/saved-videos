import re
import subprocess
from pathlib import Path

import pytest

from saved_videos import fetch, youtube

VTT = "WEBVTT\n\n00:00:00.000 --> 00:00:05.000\nhello there this is a real caption track with words\n"
URL = "https://www.youtube.com/watch?v=aircAruvnKk"


def track(*exts):
    return [{"ext": e, "url": f"https://example.invalid/{e}"} for e in exts]


# ---------- which subtitle track ----------

@pytest.mark.parametrize(
    "info, expected",
    [
        # Manual subtitles in the original language come first.
        ({"subtitles": {"en": track("vtt"), "fr": track("vtt")},
          "automatic_captions": {"fr-orig": track("vtt"), "fr": track("vtt"), "en": track("vtt")}}, ("fr", False)),
        # Then manual English.
        ({"subtitles": {"ja": track("vtt"), "en-GB": track("vtt")},
          "automatic_captions": {"de-orig": track("vtt"), "de": track("vtt")}}, ("en-GB", False)),
        # Then any manual track.
        ({"subtitles": {"ja": track("vtt")}, "automatic_captions": {"de-orig": track("vtt")}}, ("ja", False)),
        # Live chat replay is not a subtitle track; auto-captions in the original language win.
        ({"subtitles": {"live_chat": track("json")},
          "automatic_captions": {"es-orig": track("vtt"), "es": track("vtt"), "en": track("vtt")}}, ("es-orig", True)),
        # Auto-captions: the original language before English.
        ({"automatic_captions": {"en": track("vtt"), "de": track("vtt"), "de-orig": track("vtt")}}, ("de-orig", True)),
        # Original language from the metadata when there is no "-orig" track.
        ({"language": "pt-BR", "automatic_captions": {"en": track("vtt"), "pt-BR": track("vtt")}}, ("pt-BR", True)),
        # Original unknown: English auto-captions.
        ({"automatic_captions": {"ko": track("vtt"), "en": track("vtt")}}, ("en", True)),
        # Manual track of the original language matched on the base code.
        ({"subtitles": {"de-DE": track("vtt")}, "automatic_captions": {"de-orig": track("vtt")}}, ("de-DE", False)),
        # Nothing usable.
        ({"subtitles": {"live_chat": track("json")}, "automatic_captions": {"fr": []}}, None),
        ({}, None),
    ],
)
def test_choose_subtitles(info, expected):
    assert youtube.choose_subtitles(info) == expected


# ---------- options ----------

def test_options_never_carry_cookies_and_skip_the_download(tmp_path):
    opts = youtube.options(tmp_path, runtimes={"node": {}})
    for key in ("cookiefile", "cookiesfrombrowser", "username", "password", "usenetrc"):
        assert key not in opts
    assert opts["skip_download"] is True
    assert not opts.get("writesubtitles") and not opts.get("writeautomaticsub")
    assert opts["js_runtimes"] == {"node": {}}
    assert opts["outtmpl"]["default"].endswith("audio.%(ext)s")
    assert opts["outtmpl"]["subtitle"].endswith("subs.%(ext)s")
    assert opts["format"].startswith("ba")  # audio only, if it comes to a download
    assert "ignore_no_formats_error" not in opts  # would hide the bot wall


def test_options_without_node_leave_yt_dlp_default(tmp_path):
    assert "js_runtimes" not in youtube.options(tmp_path, runtimes=None)


def test_subtitle_params_escape_the_language():
    p = youtube.subtitle_params("zh-Hans")
    assert p["skip_download"] is True and p["writesubtitles"] and p["writeautomaticsub"]
    assert p["subtitleslangs"] == [re.escape("zh-Hans")]


def test_node_runtime_detection():
    seen = {}

    def ok(cmd, **kw):
        seen.update(kw, cmd=cmd)
        return subprocess.CompletedProcess(cmd, 0, "v24.15.0\n", "")

    assert youtube.node_runtime(run=ok) == {"node": {}}
    assert seen["cmd"] == ["node", "--version"]
    assert seen["encoding"] == "utf-8" and seen["errors"] == "replace"

    def missing(cmd, **kw):
        raise FileNotFoundError("node")

    assert youtube.node_runtime(run=missing) is None
    assert youtube.node_runtime(run=lambda c, **k: subprocess.CompletedProcess(c, 1, "", "err")) is None


def test_is_short():
    assert youtube.is_short(59) and youtube.is_short(180)
    assert not youtube.is_short(181) and not youtube.is_short(None) and not youtube.is_short(0)


# ---------- fetch with a fake YoutubeDL ----------

class FakeYDL:
    """Records options and every processing pass; writes the files yt-dlp would."""

    instances = []
    info = None
    error = None
    sub_text = VTT

    def __init__(self, opts):
        self.params = dict(opts)
        self.passes = []
        self.extracted = []
        FakeYDL.instances.append(self)

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def extract_info(self, url, download=True, process=True):
        self.extracted.append((url, download, process))
        if self.error:
            raise Exception(self.error)
        if download:  # fetch_video
            self._write_media()
        return dict(self.info)

    def _write_media(self):
        tmpl = self.params["outtmpl"]["default"]
        ext = "m4a" if Path(tmpl).name.startswith("audio") else "mp4"
        Path(tmpl.replace("%(ext)s", ext)).write_bytes(b"media")

    def process_ie_result(self, info, download=True):
        snap = {k: self.params.get(k) for k in ("skip_download", "writesubtitles", "writeautomaticsub",
                                               "subtitleslangs")}
        self.passes.append(snap)
        if snap["writesubtitles"] or snap["writeautomaticsub"]:
            lang = snap["subtitleslangs"][0].replace("\\", "")
            sub = self.params["outtmpl"]["subtitle"].replace("%(ext)s", f"{lang}.vtt")
            Path(sub).write_text(self.sub_text, encoding="utf-8")
        if not self.params.get("skip_download"):
            self._write_media()
        return info


INFO = {
    "id": "aircAruvnKk",
    "title": "But what is a neural network?",
    "description": "Chapters and links below.",
    "channel": "3Blue1Brown",
    "uploader": "3Blue1Brown",
    "uploader_id": "@3blue1brown",
    "duration": 1120,
    "chapters": [{"start_time": 0, "end_time": 67, "title": "Introduction example"},
                 {"start_time": 67, "end_time": 162, "title": "Series preview"}],
    "subtitles": {"en": track("vtt")},
    "automatic_captions": {"en-orig": track("vtt"), "en": track("vtt")},
}


@pytest.fixture
def fake(monkeypatch):
    FakeYDL.instances = []
    FakeYDL.info = dict(INFO)
    FakeYDL.error = None
    FakeYDL.sub_text = VTT
    monkeypatch.setattr(youtube, "_runtimes", lambda: {"node": {}})
    return FakeYDL


def test_subtitles_without_any_download(tmp_path, fake):
    res = fetch.fetch(URL, tmp_path, "youtube", ydl_cls=fake)
    ydl = fake.instances[0]
    assert ydl.extracted == [(URL, False, False)]  # one metadata extraction
    assert ydl.passes == [{"skip_download": True, "writesubtitles": True, "writeautomaticsub": True,
                           "subtitleslangs": ["en"]}]
    assert res.subtitle_path.name == "subs.en.vtt"
    assert res.audio_path is None and res.video_path is None
    assert not list(tmp_path.glob("audio.*")) and not list(tmp_path.glob("video.*"))
    assert res.video_id == "aircAruvnKk"
    assert res.url == URL
    assert res.caption == "But what is a neural network?\n\nChapters and links below."
    assert res.uploader == "3Blue1Brown"
    assert res.duration == 1120
    assert res.chapters == [{"start": 0, "title": "Introduction example"}, {"start": 67, "title": "Series preview"}]


def test_no_subtitles_downloads_audio_only(tmp_path, fake):
    fake.info = dict(INFO, subtitles={}, automatic_captions={})
    res = fetch.fetch(URL, tmp_path, "youtube", ydl_cls=fake)
    ydl = fake.instances[0]
    assert ydl.passes == [{"skip_download": False, "writesubtitles": False, "writeautomaticsub": False,
                           "subtitleslangs": None}]
    assert res.audio_path.name == "audio.m4a"
    assert res.subtitle_path is None and res.video_path is None


def test_empty_subtitle_file_falls_back_to_audio(tmp_path, fake):
    fake.sub_text = "WEBVTT\n\n"
    res = fetch.fetch(URL, tmp_path, "youtube", ydl_cls=fake)
    assert len(fake.instances[0].passes) == 2
    assert res.subtitle_path is None
    assert res.audio_path.name == "audio.m4a"
    assert not list(tmp_path.glob("subs*"))


def test_youtube_never_gets_the_cookie_file(tmp_path, fake):
    jar = tmp_path / "placeholder"  # an existing file; must still never be passed
    jar.write_bytes(b"")
    fetch.fetch(URL, tmp_path / "m", "youtube", cookies=jar, ydl_cls=fake)
    youtube.fetch_video(URL, tmp_path / "m", ydl_cls=fake)
    youtube.list_playlist("https://www.youtube.com/playlist?list=PLabc", ydl_cls=_flat(fake, []))
    for ydl in fake.instances:
        assert not any(k in ydl.params for k in ("cookiefile", "cookiesfrombrowser"))


def test_bot_wall_is_classified_and_stops_youtube(tmp_path, fake):
    fake.error = ("ERROR: [youtube] aircAruvnKk: Sign in to confirm you’re not a bot. Use --cookies-from-browser"
                  " or --cookies for the authentication.")
    with pytest.raises(fetch.FetchError) as e:
        fetch.fetch(URL, tmp_path, "youtube", ydl_cls=fake)
    assert e.value.kind == "bot check"
    assert e.value.stops_platform
    assert "cookies" not in e.value.short()


def test_short_video_copy_for_frames(tmp_path, fake):
    path = youtube.fetch_video(URL, tmp_path, ydl_cls=fake)
    ydl = fake.instances[0]
    assert ydl.extracted == [(URL, True, True)]
    assert ydl.params["skip_download"] is False
    assert ydl.params["outtmpl"]["default"].endswith("video.%(ext)s")
    assert any(s.startswith("res:") for s in ydl.params["format_sort"])
    assert path.name == "video.mp4"


def test_short_video_getter_only_for_shorts(tmp_path, fake):
    assert youtube.short_video_getter(URL, tmp_path, 600) is None
    get = youtube.short_video_getter(URL, tmp_path, 45, ydl_cls=fake)
    assert get().name == "video.mp4"


def test_short_video_getter_gives_up_quietly_but_not_on_a_bot_wall(tmp_path, fake):
    fake.error = "ERROR: [youtube] x: HTTP Error 403: Forbidden"
    assert youtube.short_video_getter(URL, tmp_path, 45, ydl_cls=fake)() is None
    fake.error = "ERROR: [youtube] x: Sign in to confirm you're not a bot"
    with pytest.raises(fetch.FetchError):
        youtube.short_video_getter(URL, tmp_path, 45, ydl_cls=fake)()


# ---------- playlists ----------

def _flat(base, entries):
    class Flat(base):
        def extract_info(self, url, download=True, process=True):
            self.extracted.append((url, download, process))
            assert self.params["extract_flat"] == "in_playlist"
            return {"_type": "playlist", "entries": entries}
    return Flat


@pytest.mark.parametrize(
    "url, pid",
    [
        ("https://www.youtube.com/playlist?list=PLZHQObOWTQDNU6R1_67000Dx_ZCJB-3pi",
         "PLZHQObOWTQDNU6R1_67000Dx_ZCJB-3pi"),
        ("https://youtube.com/watch?v=aircAruvnKk&list=PLabc_-1&index=2", "PLabc_-1"),
        ("https://m.youtube.com/playlist?list=PLabc&si=x", "PLabc"),
        ("https://music.youtube.com/playlist?list=OLAK5uy_abc", "OLAK5uy_abc"),
        ("https://www.youtube.com/watch?v=aircAruvnKk", None),
        ("https://www.tiktok.com/@me/collection/Food-7300000000000000000", None),
    ],
)
def test_playlist_id(url, pid):
    assert youtube.playlist_id(url) == pid


def test_list_playlist_flat(fake):
    flat = _flat(fake, [{"id": "aaaaaaaaaaa", "url": "https://www.youtube.com/watch?v=aaaaaaaaaaa"}, None,
                        {"id": "bbbbbbbbbbb", "url": "https://www.youtube.com/shorts/bbbbbbbbbbb"},
                        {"id": "ccccccccccc"}])
    urls = youtube.list_playlist("https://www.youtube.com/watch?v=x&list=PLabc", ydl_cls=flat)
    assert fake.instances[-1].extracted[0][0] == "https://www.youtube.com/playlist?list=PLabc"
    assert urls == ["https://www.youtube.com/watch?v=aaaaaaaaaaa", "https://www.youtube.com/watch?v=bbbbbbbbbbb",
                    "https://www.youtube.com/watch?v=ccccccccccc"]


@pytest.mark.parametrize("pid", ["WL", "LL", "LM"])
def test_private_lists_point_to_the_chrome_harvest(fake, pid):
    with pytest.raises(ValueError, match="Chrome"):
        youtube.list_playlist(f"https://www.youtube.com/playlist?list={pid}", ydl_cls=_flat(fake, []))
    assert fake.instances == []


def test_list_playlist_bot_wall(fake):
    fake.error = "ERROR: [youtube:tab] PLabc: Sign in to confirm you're not a bot"
    with pytest.raises(fetch.FetchError) as e:
        youtube.list_playlist("https://www.youtube.com/playlist?list=PLabc", ydl_cls=fake)
    assert e.value.kind == "bot check"
