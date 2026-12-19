"""Logged-out web requests, for TikTok photo posts and Instagram's public embed page.

One curl_cffi session that presents itself as Chrome (the impersonation yt-dlp uses too). It
carries no cookie file and no account: only the cookies the sites hand to any visitor during
the run, kept in memory.
"""

from __future__ import annotations

from pathlib import Path

from .fetch import FetchError

IMPERSONATE = "chrome"
TIMEOUT_S = 30
_SESSION = None


def session():
    """The shared guest session, created on first use."""
    global _SESSION
    if _SESSION is None:
        from curl_cffi import requests as creq

        _SESSION = creq.Session(impersonate=IMPERSONATE)
    return _SESSION


def get(http, url: str, platform: str, headers: dict | None = None, stream: bool = False):
    """GET with the guest session. Network failures become FetchError("other")."""
    try:
        return http.get(url, headers=headers or {}, timeout=TIMEOUT_S, allow_redirects=True, stream=stream)
    except Exception as e:  # curl_cffi raises its own RequestException subclasses
        raise FetchError("other", f"couldn't reach {url.split('?')[0]}: {e}", platform) from e


def save(http, url: str, dest: Path, platform: str, headers: dict | None = None) -> bool:
    """Download url to dest. False (and no file) on an HTTP error or an empty body."""
    r = get(http, url, platform, headers=headers, stream=True)
    try:
        if r.status_code != 200:
            return False
        dest.parent.mkdir(parents=True, exist_ok=True)
        size = 0
        with open(dest, "wb") as fh:
            for chunk in r.iter_content():
                if chunk:
                    fh.write(chunk)
                    size += len(chunk)
    except Exception as e:
        dest.unlink(missing_ok=True)
        raise FetchError("other", f"download failed: {e}", platform) from e
    finally:
        close = getattr(r, "close", None)
        if close:
            close()
    if size == 0:
        dest.unlink(missing_ok=True)
        return False
    return True
