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
import html
import json
import os
import re
import socket
import threading
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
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
_ACTIVE_USER = ""
SESSION_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".ig_session")


def get_loader():
    global _LOADER, _ACTIVE_USER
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
        if os.path.exists(SESSION_PATH):
            try:
                loader.load_session_from_file(ig_user or "helper", SESSION_PATH)
                _ACTIVE_USER = getattr(loader.context, "username", "") or ig_user or "saved_session"
            except Exception as exc:
                print(f"[ig_helper] Saved session notice: {exc}", flush=True)
        if not _ACTIVE_USER and ig_user and ig_pass:
            try:
                loader.load_session_from_file(ig_user)
                _ACTIVE_USER = ig_user
            except Exception:
                try:
                    loader.login(ig_user, ig_pass)
                    loader.save_session_to_file(SESSION_PATH)
                    _ACTIVE_USER = ig_user
                except Exception as exc:
                    print(f"[ig_helper] Login warning: {exc}", flush=True)
        _LOADER = loader
    return _LOADER


def login_loader(username: str, password: str) -> str:
    global _ACTIVE_USER
    if not HAS_INSTALOADER:
        raise RuntimeError("Instaloader is not installed.")
    clean_user = username.strip().lstrip("@")
    if not clean_user or not password:
        raise ValueError("Enter both burner username and password.")
    loader = get_loader()
    loader.login(clean_user, password)
    loader.save_session_to_file(SESSION_PATH)
    _ACTIVE_USER = clean_user
    print(f"[ig_helper] Logged in and saved session for @{clean_user}", flush=True)
    return clean_user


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
            headers={
                "x-ig-app-id": "936619743392459",
                "Accept": "*/*",
                "Referer": f"https://www.instagram.com/{clean}/",
            },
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
        last_err = f"{last_err}; api: {exc}"

    # 3. Fallback to public profile HTML og:image meta tag
    try:
        page_url = f"https://www.instagram.com/{urllib.parse.quote(clean)}/"
        raw_html, _ = fetch_url_bytes(
            page_url,
            headers={"Accept": "text/html,application/xhtml+xml", "Accept-Language": "en-US,en;q=0.9"},
        )
        text = raw_html.decode("utf-8", errors="ignore")
        m_img = re.search(
            r'<meta[^>]+property=["\']og:image["\'][^>]+content=["\']([^"\']+)["\']',
            text,
            flags=re.IGNORECASE,
        ) or re.search(
            r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+property=["\']og:image["\']',
            text,
            flags=re.IGNORECASE,
        )
        if m_img:
            pic_url = html.unescape(m_img.group(1))
            m_title = re.search(r"<title>(.*?)\s*\(@", text, flags=re.IGNORECASE | re.DOTALL)
            full_name = html.unescape(m_title.group(1)).strip() if m_title else clean
            raw, ctype = fetch_url_bytes(pic_url)
            return {
                "ok": True,
                "username": clean,
                "full_name": full_name or clean,
                "data_url": to_data_url(raw, ctype),
            }
    except Exception as exc:
        last_err = f"{last_err}; html: {exc}"

    raise RuntimeError(last_err)


def search_profiles(query: str, limit: int = 3) -> tuple[list[dict], str]:
    q = query.strip().lstrip("@")
    if not q:
        return [], ""

    results = []
    seen = set()
    last_err = ""

    def add_match(uname: str, full_name: str, pic_url: str = "", raw_data_url: str = ""):
        if not uname or uname.lower() in seen or len(results) >= limit:
            return
        seen.add(uname.lower())
        thumb = raw_data_url
        if not thumb and pic_url:
            try:
                raw, ctype = fetch_url_bytes(pic_url)
                thumb = to_data_url(raw, ctype)
            except Exception:
                thumb = ""
        results.append(
            {
                "username": uname,
                "full_name": full_name or uname,
                "data_url": thumb,
            }
        )

    # 1. Try authenticated/Instaloader TopSearch first if available
    loader = get_loader()
    if loader is not None:
        try:
            ts = instaloader.TopSearchResults(loader.context, q)
            for prof in ts.get_profiles():
                add_match(prof.username, prof.full_name or prof.username, prof.profile_pic_url)
                if len(results) >= limit:
                    return results, ""
        except Exception as exc:
            last_err = str(exc)

        try:
            search_json = loader.context.get_json(
                "web/search/topsearch/",
                {"context": "blended", "query": q},
            )
            for item in (search_json.get("users") or [])[:limit]:
                u = item.get("user") or {}
                add_match(u.get("username", ""), u.get("full_name") or "", u.get("profile_pic_url") or "")
        except Exception as exc:
            if not last_err:
                last_err = str(exc)

    # 2. Fallback anonymous web topsearch
    if len(results) < limit:
        try:
            url = (
                "https://www.instagram.com/web/search/topsearch/?context=blended&query="
                + urllib.parse.quote(q)
            )
            raw_json, _ = fetch_url_bytes(
                url, headers={"x-ig-app-id": "936619743392459", "Accept": "*/*"}
            )
            data = json.loads(raw_json.decode("utf-8"))
            for item in (data.get("users") or [])[:limit]:
                u = item.get("user") or {}
                add_match(u.get("username", ""), u.get("full_name") or "", u.get("profile_pic_url") or "")
        except Exception as exc:
            if not last_err:
                last_err = str(exc)

    # 3. Parallel smart username permutations derived from the person's name (works without login!)
    if len(results) < limit:
        parts = ["".join(ch for ch in p.lower() if ch.isalnum()) for p in q.split() if p.strip()]
        candidates = []
        if len(parts) >= 2:
            first, last = parts[0], parts[-1]
            fi = first[:1]
            candidates = [
                f"{first}{last}",
                f"{first}.{last}",
                f"{first}_{last}",
                f"{first}{last}_",
                f"{first}.{last}_",
                f"{fi}{last}",
                f"{fi}.{last}",
                f"{last}.{first}",
                f"{first}{last}1",
            ]
        elif len(parts) == 1:
            base = parts[0]
            candidates = [base, f"{base}._", f"_{base}", f"{base}1", f"its{base}", f"{base}.spam"]

        to_probe = [c for c in dict.fromkeys(candidates) if c and c not in seen]
        if to_probe:
            def probe_one(cand: str):
                try:
                    return fetch_profile(cand)
                except Exception as exc:
                    return {"ok": False, "error": str(exc)}

            with ThreadPoolExecutor(max_workers=6) as pool:
                for cand, prof in zip(to_probe, pool.map(probe_one, to_probe)):
                    if len(results) >= limit:
                        break
                    if prof and prof.get("ok") and prof.get("data_url"):
                        add_match(
                            prof.get("username") or cand,
                            prof.get("full_name") or cand,
                            raw_data_url=prof["data_url"],
                        )
                    elif prof and prof.get("error") and not last_err:
                        last_err = prof["error"]

    return results[:limit], last_err


class Handler(BaseHTTPRequestHandler):
    def _send_cors(self, status: int = 200, content_type: str = "application/json"):
        origin = self.headers.get("Origin") or "*"
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Access-Control-Allow-Origin", origin)
        self.send_header("Vary", "Origin, Access-Control-Request-Private-Network")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "*")
        self.send_header("Access-Control-Allow-Private-Network", "true")
        self.end_headers()

    def _send_json(self, payload: dict, status: int = 200):
        self._send_cors(status)
        self.wfile.write(json.dumps(payload).encode("utf-8"))

    def do_OPTIONS(self):
        self._send_cors(204)

    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path != "/login":
            self._send_json({"ok": False, "error": "Not found"}, status=404)
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(min(length, 16384)).decode("utf-8")
            body = json.loads(raw or "{}")
            user = login_loader(body.get("username", ""), body.get("password", ""))
            self._send_json({"ok": True, "username": user})
        except Exception as exc:
            print(f"[ig_helper] /login error: {exc}", flush=True)
            self._send_json({"ok": False, "error": str(exc)}, status=401)

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        qs = urllib.parse.parse_qs(parsed.query)

        if parsed.path == "/health":
            get_loader()
            self._send_json(
                {
                    "ok": True,
                    "instaloader": HAS_INSTALOADER,
                    "authenticated": bool(_ACTIVE_USER),
                    "username": _ACTIVE_USER,
                }
            )
            return

        if parsed.path == "/ig":
            username = (qs.get("u") or [""])[0]
            try:
                result = fetch_profile(username)
                print(f"[ig_helper] Fetched @{result.get('username', username)}", flush=True)
                self._send_json(result)
            except Exception as exc:
                print(f"[ig_helper] /ig error for '{username}': {exc}", flush=True)
                self._send_json({"ok": False, "error": str(exc)}, status=502)
            return

        if parsed.path == "/search":
            q = (qs.get("q") or [""])[0]
            try:
                lim = min(6, max(1, int((qs.get("limit") or ["3"])[0])))
            except Exception:
                lim = 3
            try:
                users, err_msg = search_profiles(q, limit=lim)
                print(f"[ig_helper] /search '{q}' -> {len(users)} result(s) {err_msg}", flush=True)
                self._send_json({"ok": True, "users": users, "error": err_msg or ""})
            except Exception as exc:
                print(f"[ig_helper] /search error for '{q}': {exc}", flush=True)
                self._send_json({"ok": False, "error": str(exc)}, status=502)
            return

        self._send_json({"ok": False, "error": "Not found"}, status=404)

    def log_message(self, format, *args):
        print(f"[ig_helper] {format % args}", flush=True)


class HelperHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = False


class IPv6ThreadingHTTPServer(ThreadingHTTPServer):
    address_family = socket.AF_INET6
    allow_reuse_address = False


if __name__ == "__main__":
    print(f"IG Helper listening on http://localhost:{PORT} and http://127.0.0.1:{PORT}", flush=True)
    print(f"Instaloader installed: {HAS_INSTALOADER}", flush=True)
    if HAS_INSTALOADER:
        get_loader()
        print(
            f"Instagram session: {'logged in as @' + _ACTIVE_USER if _ACTIVE_USER else 'anonymous (may require burner login for search)'}",
            flush=True,
        )
    else:
        print("Tip: run `pip install instaloader` for best Instagram HD profile pic support.", flush=True)
    try:
        server_v4 = HelperHTTPServer(("127.0.0.1", PORT), Handler)
    except OSError as exc:
        print(f"ERROR: Port {PORT} is already in use by another terminal/process ({exc}). Close the old ig_helper window first!", flush=True)
        raise SystemExit(1)
    try:
        server_v6 = IPv6ThreadingHTTPServer(("::1", PORT), Handler)
        t6 = threading.Thread(target=server_v6.serve_forever, daemon=True)
        t6.start()
    except Exception:
        server_v6 = None
    try:
        server_v4.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.", flush=True)
