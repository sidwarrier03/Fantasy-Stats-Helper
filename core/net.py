"""Tiny HTTP helper (standard library only)."""
import gzip
import json
import time
import urllib.error
import urllib.request

UA = "Huddle/1.0 (personal fantasy football database)"


def get_bytes(url, timeout=180, retries=3):
    """GET a file (follows redirects). Returns None on 404. Content is returned exactly as served."""
    last = None
    for attempt in range(retries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read()
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            last = e
        except Exception as e:
            last = e
        time.sleep(2 * (attempt + 1))
    raise RuntimeError(f"GET {url} failed: {last}")


def get_json(url, timeout=60, retries=3):
    """GET a URL and decode JSON. Returns None on 404. Retries transient errors."""
    last = None
    for attempt in range(retries):
        try:
            req = urllib.request.Request(
                url,
                headers={"User-Agent": UA, "Accept": "application/json", "Accept-Encoding": "gzip"},
            )
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = resp.read()
                if resp.headers.get("Content-Encoding") == "gzip":
                    data = gzip.decompress(data)
                if not data:
                    return None
                return json.loads(data.decode("utf-8"))
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            last = e
        except Exception as e:  # network blips, timeouts, bad JSON
            last = e
        time.sleep(1.5 * (attempt + 1))
    raise RuntimeError(f"GET {url} failed: {last}")


def remote_version(url, timeout=30):
    """A short fingerprint of a remote file (ETag or Last-Modified, plus size) from a 1-byte download.
    Lets Huddle check whether nflverse published a new file without downloading it. None if unknown."""
    try:
        req = urllib.request.Request(url, headers={"User-Agent": UA, "Range": "bytes=0-0"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            resp.read()
            h = resp.headers
            size = (h.get("Content-Range") or "").rpartition("/")[2] or h.get("Content-Length") or ""
            tag = h.get("ETag") or h.get("Last-Modified")
            return f"{tag}|{size}" if tag else None
    except urllib.error.HTTPError as e:
        return "missing" if e.code == 404 else None
    except Exception:
        return None
