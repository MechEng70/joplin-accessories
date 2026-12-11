"""Calendar link: where it is stored, which one is used, how it is checked and downloaded, and how it is kept out of
every log line and error text. Pure (no Flask); the server wires it to its endpoints.

The link is a secret (anyone with it reads the whole calendar). It is stored in a file of its own
(`<settings dir>/secrets/calendar.json`, mode 600), never in settings.json, and never sent to the browser.
Precedence: that file, else GCAL_ICAL_URL from the env file, else no calendar.
"""

import json
import os
import re
import stat
import tempfile
import time
from pathlib import Path
from urllib.parse import urljoin, urlsplit

import requests

# The one place to change which hosts a link saved or tested from the page may point at.
ALLOWED_HOSTS = frozenset({"calendar.google.com"})

URL_MAX_CHARS = 2048
MAX_BYTES = 20 * 1024 * 1024
TEST_TIMEOUT_SECONDS = 10
MAX_REDIRECTS = 3
NAME_MAX_CHARS = 200
SECRET_FILE_MAX_BYTES = 16 * 1024
REDACTED = "<calendar feed>"


class CalendarLinkError(ValueError):
    """A link the page may not save or test. The message is safe to show: it never contains the link."""


class CalendarFetchError(Exception):
    """A download that failed or was refused. The message never contains the link."""


# ── Checking a link ─────────────────────────────────────────────────────────

def check_url(url, allowed_hosts=ALLOWED_HOSTS):
    """The link, stripped, if the page may save or test it; else CalendarLinkError."""
    if not isinstance(url, str) or not url.strip():
        raise CalendarLinkError("Paste a calendar link first.")
    url = url.strip()
    if len(url) > URL_MAX_CHARS:
        raise CalendarLinkError("That link is too long.")
    if any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in url):
        raise CalendarLinkError("That link has spaces or hidden characters in it.")
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        raise CalendarLinkError("That is not a valid link.") from None
    if parts.scheme != "https":
        raise CalendarLinkError("The link must start with https://.")
    if parts.username is not None or parts.password is not None:
        raise CalendarLinkError("The link must not contain a user name or password.")
    if port not in (None, 443):
        raise CalendarLinkError("The link must use the normal https port.")
    if (parts.hostname or "").lower() not in allowed_hosts:
        raise CalendarLinkError("Only Google Calendar links (calendar.google.com) are allowed.")
    return url


# ── Where the link is stored ────────────────────────────────────────────────

def load_saved(path):
    """The link saved from the page, or None (no file, unreadable, or no URL in it)."""
    path = Path(path)
    try:
        if path.stat().st_size > SECRET_FILE_MAX_BYTES:
            return None
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        return None
    url = data.get("url") if isinstance(data, dict) else None
    return url.strip() if isinstance(url, str) and url.strip() else None


def save(path, url):
    """Store the link: folder 0700, file 0600, written to a temp file in the same folder and renamed over the old
    one, so a reader sees the old link or the new one, never half of one."""
    path = Path(path)
    path.parent.mkdir(mode=stat.S_IRWXU, parents=True, exist_ok=True)
    os.chmod(path.parent, stat.S_IRWXU)  # owner only (rwx------), also when the folder already existed
    fd, tmp = tempfile.mkstemp(prefix=".calendar-", suffix=".tmp", dir=path.parent)  # created 0600
    try:
        with os.fdopen(fd, "w") as f:
            json.dump({"url": url}, f)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, stat.S_IRUSR | stat.S_IWUSR)  # rw-------
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    try:
        dfd = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(dfd)
        finally:
            os.close(dfd)
    except OSError:
        pass


def remove(path):
    """Delete the saved link. True if there was one."""
    try:
        Path(path).unlink()
        return True
    except FileNotFoundError:
        return False


def resolve(saved_url, env_url):
    """(url, source): the saved link wins over the env link; source is "file", "env" or None (calendar off)."""
    if saved_url:
        return saved_url, "file"
    if env_url:
        return env_url, "env"
    return None, None


# ── Download ────────────────────────────────────────────────────────────────

def fetch(url, allowed_hosts=ALLOWED_HOSTS, timeout=TEST_TIMEOUT_SECONDS, max_bytes=MAX_BYTES,
          clock=time.monotonic, get=None):
    """The body at `url`, downloaded with guards: no automatic redirects (a redirect is followed only to https on an
    allowed host, at most MAX_REDIRECTS times), `timeout` seconds for connect, each read and the whole download, and
    no more than `max_bytes`. Raises CalendarFetchError with a message that never contains the link."""
    get = get or requests.get
    deadline = clock() + timeout
    for _hop in range(MAX_REDIRECTS + 1):
        try:
            resp = get(url, timeout=timeout, stream=True, allow_redirects=False,
                       headers={"Accept": "text/calendar, */*;q=0.1"})
        except requests.Timeout:
            raise CalendarFetchError(f"No answer within {timeout} s.") from None
        except requests.RequestException as e:
            raise CalendarFetchError(f"Could not connect ({type(e).__name__}).") from None
        try:
            if resp.status_code in (301, 302, 303, 307, 308):
                target = urljoin(url, resp.headers.get("Location", ""))
                parts = urlsplit(target)
                if parts.scheme != "https" or (parts.hostname or "").lower() not in allowed_hosts:
                    raise CalendarFetchError("The link redirects to another site; not followed.")
                url = target
                continue
            if resp.status_code != 200:
                raise CalendarFetchError(f"The server answered HTTP {resp.status_code}.")
            length = resp.headers.get("Content-Length")
            if length and length.isdigit() and int(length) > max_bytes:
                raise CalendarFetchError(f"The calendar is larger than {max_bytes // (1024 * 1024)} MB.")
            chunks, total = [], 0
            try:
                for chunk in resp.iter_content(64 * 1024):
                    total += len(chunk)
                    if total > max_bytes:
                        raise CalendarFetchError(f"The calendar is larger than {max_bytes // (1024 * 1024)} MB.")
                    if clock() > deadline:
                        raise CalendarFetchError(f"No complete answer within {timeout} s.")
                    chunks.append(chunk)
            except requests.Timeout:
                raise CalendarFetchError(f"No answer within {timeout} s.") from None
            except requests.RequestException as e:
                raise CalendarFetchError(f"The download broke off ({type(e).__name__}).") from None
            return b"".join(chunks)
        finally:
            resp.close()
    raise CalendarFetchError("Too many redirects.")


def hosts_for(url):
    """Hosts a download of `url` may be redirected to: the allow-list plus the link's own host (the env link may
    point anywhere, as before v2.4.2)."""
    host = (urlsplit(url).hostname or "").lower()
    return ALLOWED_HOSTS | ({host} if host else set())


# ── Reading the feed ────────────────────────────────────────────────────────

_NAME_RE = re.compile(rb"^X-WR-CALNAME(?:;[^:\r\n]*)?:(.*(?:\r?\n[ \t].*)*)", re.M)


def calendar_name(body):
    """X-WR-CALNAME from the feed (unfolded, unescaped, at most NAME_MAX_CHARS), or None."""
    m = _NAME_RE.search(body or b"")
    if not m:
        return None
    raw = re.sub(rb"\r?\n[ \t]", b"", m.group(1)).decode("utf-8", "replace").strip()
    name = re.sub(r"\\([\\;,nN])", lambda x: "\n" if x.group(1) in "nN" else x.group(1), raw)
    name = " ".join(name.split())
    return name[:NAME_MAX_CHARS] or None


# ── Keeping the link out of text ────────────────────────────────────────────

# A private Google iCal link (full URL), and the bare path urllib3 logs without the host.
_GCAL_URL_RE = re.compile(r"https?://calendar\.google\.com/calendar/ical/[^\s'\"<>]*", re.I)
_GCAL_PATH_RE = re.compile(r"/calendar/ical/[^\s'\"<>]*", re.I)


def redact(text, urls=()):
    """`text` with every given link and any Google iCal link or path replaced by REDACTED."""
    if not text:
        return text
    for u in sorted({u for u in urls if u}, key=len, reverse=True):
        text = text.replace(u, REDACTED)
    text = _GCAL_URL_RE.sub(REDACTED, text)
    return _GCAL_PATH_RE.sub(REDACTED, text)
