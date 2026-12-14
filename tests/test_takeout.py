import zipfile
from pathlib import Path

import pytest

from saved_videos import importers, takeout

FIX = Path(__file__).parent / "fixtures"
NEW = FIX / "youtube_takeout"
OLD = FIX / "youtube_takeout_old"
PLAYLISTS = NEW / "Takeout" / "YouTube and YouTube Music" / "playlists"


def by_key(items):
    return {i.ref.key: i for i in items}


# ---------- the CSV parser on its own ----------

def test_current_layout_two_columns():
    pl = takeout.parse_playlist_csv(
        "Takeout/YouTube and YouTube Music/playlists/Cooking ideas-videos.csv",
        (PLAYLISTS / "Cooking ideas-videos.csv").read_text(encoding="utf-8-sig"),
    )
    assert pl.title == "Cooking ideas"
    # The padded id is trimmed; the row that is not an id is skipped.
    assert [v for v, _ in pl.items] == ["cook0000001", "cook0000002", "both0000001"]
    assert pl.items[0][1] == "2024-01-02T10:05:00+00:00"


def test_other_language_headers_are_found_by_shape():
    pl = takeout.parse_playlist_csv("x/playlists/Kochen-Videos.csv",
                                    "Video-ID,Zeitstempel der Erstellung des Playlist-Videos\n"
                                    "koch0000001,2023-07-17T17:52:49+00:00\n")
    assert pl.title == "Kochen"
    assert pl.items == [("koch0000001", "2023-07-17T17:52:49+00:00")]


def test_older_layout_with_header_block():
    text = (OLD / "Takeout" / "YouTube and YouTube Music" / "playlists" / "Road trip.csv").read_text(encoding="utf-8")
    pl = takeout.parse_playlist_csv("playlists/Road trip.csv", text)
    assert pl.title == "Road trip"
    assert pl.items == [("road0000001", "2020-05-02 11:00:00 UTC"), ("road0000002", "2020-05-03 12:30:00 UTC")]


def test_no_header_row_still_works():
    pl = takeout.parse_playlist_csv("playlists/Gym-videos.csv", "gym00000001,2024-01-01T00:00:00Z\n")
    assert pl.items == [("gym00000001", "2024-01-01T00:00:00Z")]


@pytest.mark.parametrize(
    "name, text",
    [
        # Playlist metadata: playlist ids are 34 characters, not video ids.
        ("playlists/playlists.csv", (PLAYLISTS / "playlists.csv").read_text(encoding="utf-8-sig")),
        # Comments carry a Video ID column, but in a wide table.
        ("comments/comments.csv", "Comment ID,Channel ID,Comment Create Timestamp,Price,Parent Comment ID,Post ID,"
                                  "Video ID,Comment Text\nUgx,UC1,2024-01-01T00:00:00+00:00,0,,,comm0000001,hi\n"),
        ("subscriptions/subscriptions.csv", "Channel Id,Channel Url,Channel Title\nUCabcdefghijklmnopqrstuv,u,t\n"),
        ("playlists/Empty-videos.csv", "Video ID,Playlist Video Creation Timestamp\n"),
        ("playlists/odd.csv", ""),
        # Anything under a history folder is never read, even in the playlist shape.
        ("Takeout/YouTube and YouTube Music/history/x.csv", "Video ID,Time\nhist0000001,2024-01-01T00:00:00Z\n"),
    ],
)
def test_not_a_playlist(name, text):
    assert takeout.parse_playlist_csv(name, text) is None


@pytest.mark.parametrize(
    "name, title",
    [
        ("a/b/Cooking ideas-videos.csv", "Cooking ideas"),
        ("Cooking ideas-Videos.csv", "Cooking ideas"),
        ("Cooking ideas-video.csv", "Cooking ideas"),
        ("Cooking ideas videos.csv", "Cooking ideas"),
        ("Funny videos-videos.csv", "Funny videos"),
        ("Winter _23-videos.csv", "Winter _23"),
        ("Road trip.csv", "Road trip"),
    ],
)
def test_title_from_file_name(name, title):
    assert takeout.title_from_name(name) == title


# ---------- through read_export ----------

def test_takeout_folder_import():
    items = by_key(importers.read_export(NEW))
    cooking = items["youtube:cook0000001"]
    assert cooking.batch == "youtube-playlists"
    assert cooking.source == "youtube-playlist/Cooking ideas"
    assert cooking.saved_at == "2024-01-02T10:05:00Z"
    assert cooking.ref.url == "https://www.youtube.com/watch?v=cook0000001"
    assert items["youtube:koch0000001"].source == "youtube-playlist/Kochen"
    later = items["youtube:later000001"]
    assert later.batch == "youtube-watch-later" and later.source == "youtube-watch-later"
    assert later.saved_at == "2025-05-01T08:00:00Z"
    assert items["youtube:later-_0002"].batch == "youtube-watch-later"
    # In a named playlist and in Watch later: the named playlist wins.
    assert items["youtube:both0000001"].source == "youtube-playlist/Cooking ideas"


def test_watch_history_is_never_queued():
    items = by_key(importers.read_export(NEW))
    # Seen only in watch history: labelled, never given a batch.
    assert items["youtube:hist0000001"].batch is None
    assert items["youtube:hist0000001"].source == "youtube-history"
    # Watched and in a playlist: the playlist label wins; history adds nothing.
    assert items["youtube:cook0000001"].batch == "youtube-playlists"
    # Comments and the HTML history are not read as saves.
    assert "youtube:comm0000001" not in items or items["youtube:comm0000001"].batch is None
    assert "youtube:hist0000002" not in items
    queued = [i for i in items.values() if i.batch]
    assert {i.batch for i in queued} == {"youtube-playlists", "youtube-watch-later"}
    assert len(queued) == 6


def test_older_layout_liked_and_named():
    items = by_key(importers.read_export(OLD))
    assert items["youtube:road0000001"].source == "youtube-playlist/Road trip"
    assert items["youtube:road0000001"].saved_at == "2020-05-02T11:00:00Z"
    like = items["youtube:like0000001"]
    assert like.batch == "youtube-liked" and like.source == "youtube-liked"


def test_takeout_zip(tmp_path):
    zpath = tmp_path / "takeout-20261214T000000Z-001.zip"
    with zipfile.ZipFile(zpath, "w") as z:
        for f in NEW.rglob("*"):
            if f.is_file():
                z.write(f, f.relative_to(NEW).as_posix())
    items = by_key(importers.read_export(zpath))
    assert items["youtube:cook0000002"].source == "youtube-playlist/Cooking ideas"
    assert items["youtube:hist0000001"].batch is None


def test_single_playlist_csv_file():
    items = importers.read_export(PLAYLISTS / "Watch later-videos.csv")
    assert [i.ref.key for i in items] == ["youtube:later000001", "youtube:both0000001", "youtube:later-_0002"]
    assert all(i.batch == "youtube-watch-later" for i in items)


def test_csv_only_export_needs_no_json(tmp_path):
    d = tmp_path / "playlists"
    d.mkdir()
    (d / "Gym-videos.csv").write_text("Video ID,Playlist Video Creation Timestamp\n"
                                      "gym00000001,2024-01-01T00:00:00+00:00\n", encoding="utf-8")
    items = importers.read_export(tmp_path)
    assert [(i.ref.key, i.batch, i.source) for i in items] == [
        ("youtube:gym00000001", "youtube-playlists", "youtube-playlist/Gym")]
