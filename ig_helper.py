"""
Local Instagram Profile Pic & Search Helper for flynewwings.me/web

Usage:
  pip install instaloader
  python ig_helper.py

Optional (if Instagram rate-limits anonymous requests):
  set IG_USER=your_burner_username
  set IG_PASS=your_burner_password
  python ig_helper.py
"""

import base64
import json
import os
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT = int(os.environ.get("IG_HELPER_PORT", "8765"))
UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

try:
    import instaloader  # type: ignore

    HAS_INSTALOADER = True
except ImportError:
    instaloader = None
    HAS_INSTALOADER = False

_LOADER = None


def get_loader():
    global _LOADER
    if not HAS_INSTALOADER:
        return None
    if _LOADER is None:
        loader = instaloader.Instaloader(
            download_pictures=False,
            download_videos=False,
            download_video_thumbnails=False,
            download_geotags=False,
            download_comments=False,
            save_metadata=False,
            quiet=True,
        )
        ig_user = os.environ.get("IG_USER", "").strip()
        ig_pass = os.environ.get("IG_PASS", "").strip()
        if ig_user and ig_pass:
            try:
                loader.load_session_from_file(ig_user)
            except Exception:
                try:
                    loader.login(ig_user, ig_pass)
                    loader.save_session_to_file()
                except Exception as exc:
                    print(f"[ig_helper] Login warning: {exc}")
        _LOADER = loader
    return _LOADER


def fetch_url_bytes(url: str, headers: dict | None = None) -> tuple[bytes, str]:
    req_headers = {"User-Agent": UA}
    if headers:
        req_headers.update(headers)
    req = urllib.request.Request(url, headers=req_headers)
    with urllib.request.urlopen(req, timeout=12) as resp:
        ctype = resp.headers.get("Content-Type", "image/jpeg").split(";")[0].strip()
        return resp.read(), ctype


def to_data_url(raw: bytes, ctype: str = "image/jpeg") -> str:
    b64 = base64.b64encode(raw).decode("ascii")
    return f"data:{ctype};base64,{b64}"


def fetch_profile(username: str) -> dict:
    clean = username.strip().lstrip("@").split("?")[0].strip("/")
    if not clean:
        raise ValueError("Missing username")

    # 1. Try Instaloader first (handles HD pic + auth session if configured)
    loader = get_loader()
    if loader is not None:
        try:
            profile = instaloader.Profile.from_username(loader.context, clean)
            pic_url = profile.profile_pic_url
            raw, ctype = fetch_url_bytes(pic_url)
            return {
                "ok": True,
                "username": profile.username,
                "full_name": profile.full_name or profile.username,
                "data_url": to_data_url(raw, ctype),
            }
        except Exception as exc:
            last_err = str(exc)
    else:
        last_err = "instaloader not installed"

    # 2. Fallback to Instagram web_profile_info JSON
    try:
        api_url = (
            "https://www.instagram.com/api/v1/users/web_profile_info/?username="
            + urllib.parse.quote(clean)
        )
        raw_json, _ = fetch_url_bytes(
            api_url,
            headers={"x-ig-app-id": "936619743392459", "Accept": "*/*"},
        )
        data = json.loads(raw_json.decode("utf-8"))
        user = (data.get("data") or {}).get("user") or {}
        pic_url = user.get("profile_pic_url_hd") or user.get("profile_pic_url")
        if pic_url:
            raw, ctype = fetch_url_bytes(pic_url)
            return {
                "ok": True,
                "username": user.get("username") or clean,
                "full_name": user.get("full_name") or clean,
                "data_url": to_data_url(raw, ctype),
            }
    except Exception as exc:
        last_err = f"{last_err}; fallback: {exc}"

    raise RuntimeError(last_err)


def search_profiles(query: str) -> list[dict]:
    q = query.strip().lstrip("@")
    if not q:
        return []
    url = (
        "https://www.instagram.com/web/search/topsearch/?context=blended&query="
        + urllib.parse.quote(q)
    )
    raw_json, _ = fetch_url_bytes(
        url, headers={"x-ig-app-id": "936619743392459", "Accept": "*/*"}
    )
    data = json.loads(raw_json.decode("utf-8"))
    results = []
    for item in (data.get("users") or [])[:6]:
        u = item.get("user") or {}
        uname = u.get("username")
        if not uname:
            continue
        thumb = ""
        pic_url = u.get("profile_pic_url")
        if pic_url:
            try:
                raw, ctype = fetch_url_bytes(pic_url)
                thumb = to_data_url(raw, ctype)
            except Exception:
                thumb = ""
        results.append(
            {
                "username": uname,
                "full_name": u.get("full_name") or uname,
                "data_url": thumb,
            }
        )
    return results


class Handler(BaseHTTPRequestHandler):
    def _send_cors(self, status: int = 200, content_type: str = "application/json"):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Access-Control-Allow-Private-Network", "true")
        self.end_headers()

    def _send_json(self, payload: dict, status: int = 200):
        self._send_cors(status)
        self.wfile.write(json.dumps(payload).encode("utf-8"))

    def do_OPTIONS(self):
        self._send_cors(204)

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        qs = urllib.parse.parse_qs(parsed.query)

        if parsed.path == "/health":
            self._send_json({"ok": True, "instaloader": HAS_INSTALOADER})
            return

        if parsed.path == "/ig":
            username = (qs.get("u") or [""])[0]
            try:
                result = fetch_profile(username)
                self._send_json(result)
            except Exception as exc:
                self._send_json({"ok": False, "error": str(exc)}, status=502)
            return

        if parsed.path == "/search":
            q = (qs.get("q") or [""])[0]
            try:
                users = search_profiles(q)
                self._send_json({"ok": True, "users": users})
            except Exception as exc:
                self._send_json({"ok": False, "error": str(exc)}, status=502)
            return

        self._send_json({"ok": False, "error": "Not found"}, status=404)

    def log_message(self, format, *args):
        print(f"[ig_helper] {format % args}")


if __name__ == "__main__":
    print(f"IG Helper listening on http://127.0.0.1:{PORT}")
    print(f"Instaloader installed: {HAS_INSTALOADER}")
    if not HAS_INSTALOADER:
        print("Tip: run `pip install instaloader` for best Instagram HD profile pic support.")
    server = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
