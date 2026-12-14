"""Cloudflare Access login: checks the signed token Cloudflare adds to every request it lets through.

Pure module: no Flask, no settings file. joplin_dashboard.py decides what a valid token means (write access when
the email is on the allowlist). A token counts only with a valid RS256 signature from the team's public keys, the
right issuer and audience, and a time window that holds (small leeway). The same app is reachable without Access
(LAN, dash.glithero.icu), so a header without a valid signature means nothing.

Keys: fetched from <team domain>/cdn-cgi/access/certs, cached for KEYS_TTL seconds. A token with a key id the cache
does not know triggers one refetch (Cloudflare rotates keys), at most once per REFRESH_MIN_GAP seconds, so random key
ids cannot make the server hammer Cloudflare.
"""

import logging
import threading
import time

import jwt
import requests

log = logging.getLogger("joplin_dashboard")

HEADER = "Cf-Access-Jwt-Assertion"
COOKIE = "CF_Authorization"
LOGOUT_PATH = "/cdn-cgi/access/logout"
ALGORITHM = "RS256"
LEEWAY_SECONDS = 30
KEYS_TTL = 3600
REFRESH_MIN_GAP = 60
FETCH_TIMEOUT = 5
TOKEN_MAX_LEN = 8192


class AccessError(Exception):
    """The token does not prove a Cloudflare Access login. The message is safe to log (never the token)."""


def normalize_team_domain(value):
    """'glithero.cloudflareaccess.com' or 'https://glithero.cloudflareaccess.com/' -> 'https://glithero...com'.
    This exact string is the token's issuer."""
    v = (value or "").strip().rstrip("/")
    if v and not v.startswith("https://"):
        v = "https://" + v.removeprefix("http://")
    return v


def parse_enabled(value):
    return (value or "").strip().lower() in ("1", "true", "yes", "on")


def _fetch_jwks(url):
    resp = requests.get(url, timeout=FETCH_TIMEOUT)
    resp.raise_for_status()
    return resp.json()


class AccessVerifier:
    def __init__(self, team_domain, aud, fetch=None, clock=time.monotonic):
        self.issuer = normalize_team_domain(team_domain)
        self.aud = (aud or "").strip()
        if not self.issuer or not self.aud:
            raise ValueError("team domain and AUD are both required")
        self.certs_url = self.issuer + "/cdn-cgi/access/certs"
        self._fetch = fetch or _fetch_jwks
        self._clock = clock
        self._lock = threading.Lock()
        self._keys = {}           # kid -> public key
        self._fetched_at = None   # clock() of the last successful fetch
        self._tried_at = None     # clock() of the last attempt, failed or not

    def _load(self):
        """Fetch the key set. On failure keep the keys we have (a Cloudflare blip must not log everyone out)."""
        self._tried_at = self._clock()
        try:
            jwks = jwt.PyJWKSet.from_dict(self._fetch(self.certs_url))
        except Exception as e:  # network, bad JSON, no usable keys
            log.warning("Cloudflare Access: could not load keys from %s: %s", self.certs_url, type(e).__name__)
            return
        keys = {}
        for k in jwks.keys:
            if k.key_id and k.algorithm_name == ALGORITHM:
                keys[k.key_id] = k.key
        if keys:
            self._keys, self._fetched_at = keys, self._tried_at
        else:
            log.warning("Cloudflare Access: %s has no %s keys", self.certs_url, ALGORITHM)

    def _key_for(self, kid):
        with self._lock:
            now = self._clock()
            stale = self._fetched_at is None or now - self._fetched_at >= KEYS_TTL
            unknown = kid not in self._keys
            may_try = self._tried_at is None or now - self._tried_at >= REFRESH_MIN_GAP
            if (stale or unknown) and may_try:
                self._load()
            return self._keys.get(kid)

    def verify(self, token):
        """Claims of a valid token, or AccessError."""
        if not token or len(token) > TOKEN_MAX_LEN:
            raise AccessError("no token" if not token else "token too long")
        try:
            header = jwt.get_unverified_header(token)
        except jwt.PyJWTError:
            raise AccessError("malformed token") from None
        if header.get("alg") != ALGORITHM:
            raise AccessError("wrong algorithm")
        kid = header.get("kid")
        if not isinstance(kid, str) or not kid:
            raise AccessError("no key id")
        key = self._key_for(kid)
        if key is None:
            raise AccessError("unknown key id")
        try:
            return jwt.decode(token, key, algorithms=[ALGORITHM], audience=self.aud, issuer=self.issuer,
                              leeway=LEEWAY_SECONDS, options={"require": ["exp", "iat", "iss", "aud"]})
        except jwt.PyJWTError as e:
            raise AccessError(type(e).__name__) from None


def token_from(headers, cookies):
    """The header Cloudflare adds; the CF_Authorization cookie only when the header is absent."""
    return headers.get(HEADER) or cookies.get(COOKIE) or ""


def email_of(claims):
    email = claims.get("email")
    return email.strip().lower() if isinstance(email, str) and email.strip() else None


def allowed_emails(value, default):
    """The allowlist from settings: a list of strings, lower-cased. Missing or not a list: default."""
    if not isinstance(value, list):
        value = default
    return {e.strip().lower() for e in value if isinstance(e, str) and e.strip()}
