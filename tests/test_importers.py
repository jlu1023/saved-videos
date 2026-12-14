import shutil
import zipfile
from pathlib import Path

import pytest

from saved_videos import importers

FIX = Path(__file__).parent / "fixtures"


def by_key(items):
    return {i.ref.key: i for i in items}


def test_tiktok_old_key_names():
    items = by_key(importers.read_export(FIX / "tiktok_old"))
    fav = items["tiktok:7200000000000000002"]
    assert fav.source == "tiktok-favourites"
    assert fav.batch == "tiktok-favourites"
    assert fav.saved_at == "2023-03-05T09:00:00Z"
    like = items["tiktok:7200000000000000003"]
    assert like.source == "tiktok-likes"
    assert like.batch == "tiktok-likes"
    assert like.saved_at == "2023-02-01T08:00:00Z"
    # In both lists: the favourite wins over the like.
    assert items["tiktok:7200000000000000001"].batch == "tiktok-favourites"
    assert items["tiktok:7200000000000000001"].saved_at == "2023-03-04T10:11:12Z"
    # Browsing history is labelled but not queued; sound links are not posts at all.
    assert items["tiktok:7200000000000000009"].batch is None
    assert not any(k.startswith("tiktok:69") for k in items)


def test_tiktok_new_key_names():
    items = by_key(importers.read_export(FIX / "tiktok_new" / "user_data_tiktok.json"))
    assert items["tiktok:7400000000000000001"].batch == "tiktok-favourites"
    assert items["tiktok:7400000000000000001"].saved_at == "2025-11-02T21:15:00Z"
    assert items["tiktok:7400000000000000002"].batch == "tiktok-likes"
    assert items["tiktok:7400000000000000003"].ref.url == "https://www.tiktok.com/@chef.anna/video/7400000000000000003"
    assert items["tiktok:7400000000000000008"].batch is None  # share history


def test_instagram_saved_liked_and_collections():
    items = by_key(importers.read_export(FIX / "instagram_export"))
    saved = items["instagram:CPbbb222"]
    assert saved.source == "instagram-saved"
    assert saved.batch == "instagram-saved"
    assert saved.saved_at == "2024-03-04T13:46:40Z"
    liked = items["instagram:CLccc333"]
    assert liked.source == "instagram-liked"
    assert liked.batch == "instagram-liked"
    assert liked.saved_at == "2024-02-27T02:13:20Z"
    # Collection items carry the collection name; the timestamp comes from the sibling "Added Time".
    recipes = items["instagram:CCddd444"]
    assert recipes.source == "instagram-saved/Recipes"
    assert recipes.batch == "instagram-saved"
    assert recipes.saved_at == "2024-03-04T11:00:02Z"
    assert items["instagram:CEeee555"].source == "instagram-saved/Lisbon trip"
    # Saved and in a collection: the collection label wins.
    assert items["instagram:CRaaa111"].source == "instagram-saved/Recipes"
    # Liked comments point at posts but are not saves.
    assert items["instagram:CXzzz999"].batch is None


def test_zip_input(tmp_path):
    zpath = tmp_path / "instagram.zip"
    with zipfile.ZipFile(zpath, "w") as z:
        for f in (FIX / "instagram_export").rglob("*.json"):
            z.write(f, f.relative_to(FIX / "instagram_export").as_posix())
    items = by_key(importers.read_export(zpath))
    assert items["instagram:CCddd444"].source == "instagram-saved/Recipes"
    assert items["instagram:CLccc333"].batch == "instagram-liked"


def test_html_export_is_refused_with_advice(tmp_path):
    with pytest.raises(importers.ExportError, match="JSON"):
        importers.read_export(FIX / "instagram_html")


def test_missing_path(tmp_path):
    with pytest.raises(importers.ExportError):
        importers.read_export(tmp_path / "nope")


def test_unknown_layout_still_finds_urls(tmp_path):
    (tmp_path / "x.json").write_text(
        '{"weird": [{"when": 1, "Date": "2024-01-02 03:04:05",'
        ' "u": "https://www.tiktok.com/@a/video/123"}]}',
        encoding="utf-8",
    )
    items = importers.read_export(tmp_path)
    assert [(i.ref.key, i.saved_at, i.batch) for i in items] == [
        ("tiktok:123", "2024-01-02T03:04:05Z", None)
    ]
