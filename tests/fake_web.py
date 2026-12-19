"""A stand-in for the logged-out web session (guest.py) and the pages it reads. All handles,
ids and URLs here are made up."""

from __future__ import annotations

import json

JPEG = b"\xff\xd8\xff\xe0" + b"not really a jpeg" * 4  # passes the image check without ffmpeg


class Response:
    def __init__(self, status=200, text="", content=b"", url=""):
        self.status_code = status
        self.text = text
        self.content = content or text.encode("utf-8")
        self.url = url

    def iter_content(self):
        for i in range(0, len(self.content), 7):
            yield self.content[i:i + 7]

    def close(self):
        pass


class FakeHTTP:
    """routes: URL substring -> Response, or a callable(url) returning one. First match wins;
    anything else is a 404. Every call is recorded with its headers."""

    def __init__(self, routes=None):
        self.routes = dict(routes or {})
        self.calls: list[tuple[str, dict]] = []

    def get(self, url, headers=None, timeout=None, allow_redirects=True, stream=False):
        self.calls.append((url, dict(headers or {})))
        for frag, resp in self.routes.items():
            if frag in url:
                resp = resp(url) if callable(resp) else resp
                if not resp.url:
                    resp.url = url
                return resp
        return Response(404, "not found", url=url)

    def urls(self) -> list[str]:
        return [u for u, _ in self.calls]


# ---------- TikTok ----------

def tiktok_item(post_id="7300000000000000123", handle="chef.anna", n_images=3, title="Five noodle bowls",
                desc="Five noodle bowls for busy weeks #recipe", slides=(), music=None, **extra):
    images = [{"imageURL": {"urlList": [f"https://p16.cdn.example/img/{post_id}/{i}.jpeg?sig=a",
                                        f"https://p19.cdn.example/img/{post_id}/{i}.jpeg?sig=b"]},
               "imageWidth": 1080, "imageHeight": 1440} for i in range(1, n_images + 1)]
    item = {
        "id": post_id,
        "desc": desc,
        "author": {"uniqueId": handle, "nickname": "Anna"},
        "imagePost": {"images": images, "title": title, "cover": {}},
        "contents": [{"desc": desc, "textExtra": []}] + [{"desc": s, "textExtra": []} for s in slides],
        "music": music or {"title": "original sound", "authorName": "Anna", "original": True},
        "video": {"duration": 0, "playAddr": ""},
    }
    item.update(extra)
    return item


def tiktok_page(item=None, status=0) -> str:
    detail = {"statusCode": status, "statusMsg": ""}
    if item is not None:
        detail["itemInfo"] = {"itemStruct": item}
    data = {"__DEFAULT_SCOPE__": {"webapp.app-context": {}, "webapp.video-detail": detail}}
    return ('<html><head><script id="__UNIVERSAL_DATA_FOR_REHYDRATION__" type="application/json">'
            + json.dumps(data) + "</script></head><body></body></html>")


def tiktok_routes(item, page_status=0, image=JPEG) -> dict:
    return {"tiktok.com/@": Response(200, tiktok_page(item, page_status)),
            "cdn.example/img/": Response(200, content=image)}


# ---------- Instagram ----------

def ig_node(code="C0dE123abcd", typename="GraphImage", video_url=None, display="https://scontent.example/p/1.jpg",
            duration=None):
    node = {"__typename": typename, "shortcode": code, "is_video": typename == "GraphVideo",
            "display_url": display}
    if video_url:
        node["video_url"] = video_url
    if duration:
        node["video_duration"] = duration
    return node


def ig_media(code="C0dE123abcd", typename="GraphImage", caption="Three cafes in town", owner="cafe.hunter",
             children=None, **node):
    media = ig_node(code, typename, **node)
    media["owner"] = {"id": "1", "username": owner}
    media["edge_media_to_caption"] = {"edges": [{"node": {"text": caption}}]} if caption else {"edges": []}
    if children is not None:
        media["edge_sidecar_to_children"] = {"edges": [{"node": c} for c in children]}
    return media


def ig_embed(media=None, typename=None) -> str:
    """The embed page with its contextJSON (a JSON string inside a JSON call), or without post data."""
    ctx = {"context": {"type": typename or (media or {}).get("__typename"), "shortcode": (media or {}).get("shortcode")},
           "gql_data": {"shortcode_media": media} if media else None}
    compact = {"separators": (",", ":")}
    init = [{"isRichEmbed": True, "contextJSON": json.dumps(ctx, **compact)}]
    return ('<html><body><div class="EmbeddedMedia"></div><script>requireLazy(["TimeSliceImpl"],function(){'
            + '(new ServerJS()).handle({"require":[["PolarisEmbedSimple","init",[],' + json.dumps(init, **compact)
            + ']]});'
            + "});</script></body></html>")
