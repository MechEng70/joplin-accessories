"""Cloudflare Access login: token checks (cf_access.py) and what a token means for the dashboard.

Every key here is generated locally; nothing talks to Cloudflare."""

import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa

import cf_access as cfa
import joplin_dashboard as jd

TEAM = "https://example-team.cloudflareaccess.com"
AUD = "aud-tag-0123456789abcdef"


def new_key():
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


def jwk(private_key, kid):
    d = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(private_key.public_key()))
    return {**d, "kid": kid, "alg": "RS256", "use": "sig"}


KEY_A, KEY_B, KEY_EVIL = new_key(), new_key(), new_key()


def token(key=KEY_A, kid="kid-a", alg="RS256", **claims):
    now = int(time.time())
    body = {"iss": TEAM, "aud": [AUD], "email": "jason@medtechcto.com", "sub": "user-1",
            "iat": now, "nbf": now, "exp": now + 3600, "type": "app"}
    body.update(claims)
    body = {k: v for k, v in body.items() if v is not None}
    return jwt.encode(body, key, algorithm=alg, headers={"kid": kid})


class FakeCerts:
    """Stands in for <team>/cdn-cgi/access/certs; counts fetches."""

    def __init__(self, *keys):
        self.keys = list(keys)
        self.calls = 0
        self.fail = False

    def __call__(self, url):
        self.calls += 1
        assert url == TEAM + "/cdn-cgi/access/certs", url
        if self.fail:
            raise OSError("network down")
        return {"keys": self.keys, "public_cert": {"kid": "x", "cert": "..."}}


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


class VerifierTests(unittest.TestCase):
    def setUp(self):
        self.certs = FakeCerts(jwk(KEY_A, "kid-a"))
        self.clock = Clock()
        self.v = cfa.AccessVerifier(TEAM + "/", AUD, fetch=self.certs, clock=self.clock)

    def reject(self, tok, reason=None):
        with self.assertRaises(cfa.AccessError) as cm:
            self.v.verify(tok)
        if reason:
            self.assertEqual(str(cm.exception), reason)

    def test_valid_token(self):
        claims = self.v.verify(token())
        self.assertEqual(cfa.email_of(claims), "jason@medtechcto.com")
        self.assertEqual(self.certs.calls, 1)

    def test_keys_are_cached(self):
        for _ in range(5):
            self.v.verify(token())
        self.assertEqual(self.certs.calls, 1)

    def test_wrong_audience(self):
        self.reject(token(aud=["some-other-app"]), "InvalidAudienceError")

    def test_wrong_issuer(self):
        self.reject(token(iss="https://evil.cloudflareaccess.com"), "InvalidIssuerError")

    def test_expired(self):
        now = int(time.time())
        self.reject(token(iat=now - 7200, nbf=now - 7200, exp=now - 3600), "ExpiredSignatureError")

    def test_small_leeway_on_expiry(self):
        now = int(time.time())
        self.v.verify(token(iat=now - 600, nbf=now - 600, exp=now - 10))  # 10 s late: within the leeway

    def test_not_yet_valid(self):
        now = int(time.time())
        self.reject(token(nbf=now + 600), "ImmatureSignatureError")

    def test_missing_exp(self):
        self.reject(token(exp=None), "MissingRequiredClaimError")

    def test_bad_signature(self):
        # Right header and claims, signed by a key Cloudflare never published, under a known kid.
        self.reject(token(key=KEY_EVIL, kid="kid-a"), "InvalidSignatureError")

    def test_tampered_payload(self):
        head, _, sig = token().split(".")
        other = token(email="attacker@example.com").split(".")[1]
        self.reject(f"{head}.{other}.{sig}", "InvalidSignatureError")

    def test_alg_none_and_hs256_refused(self):
        unsigned = jwt.encode({"iss": TEAM, "aud": AUD, "email": "x@y", "exp": int(time.time()) + 60},
                              None, algorithm="none", headers={"kid": "kid-a"})
        self.reject(unsigned, "wrong algorithm")
        hs = jwt.encode({"iss": TEAM, "aud": AUD}, "a-long-enough-shared-secret-for-hs256!!",
                        algorithm="HS256", headers={"kid": "kid-a"})
        self.reject(hs, "wrong algorithm")

    def test_garbage(self):
        self.reject("not-a-jwt", "malformed token")
        self.reject("", "no token")
        self.reject("a" * 10000, "token too long")

    def test_unknown_kid_then_refresh(self):
        # Cloudflare rotated: the new kid is not in the cache, one refetch finds it.
        self.v.verify(token())
        self.certs.keys.append(jwk(KEY_B, "kid-b"))
        self.clock.t += cfa.REFRESH_MIN_GAP
        self.assertEqual(cfa.email_of(self.v.verify(token(key=KEY_B, kid="kid-b"))), "jason@medtechcto.com")
        self.assertEqual(self.certs.calls, 2)

    def test_unknown_kid_refetch_is_rate_limited(self):
        self.v.verify(token())
        for i in range(10):
            self.reject(token(key=KEY_EVIL, kid=f"random-{i}"), "unknown key id")
        self.assertEqual(self.certs.calls, 1)  # all within REFRESH_MIN_GAP of the first fetch
        self.clock.t += cfa.REFRESH_MIN_GAP
        self.reject(token(key=KEY_EVIL, kid="random-x"), "unknown key id")
        self.assertEqual(self.certs.calls, 2)

    def test_keys_refetched_after_ttl(self):
        self.v.verify(token())
        self.clock.t += cfa.KEYS_TTL
        self.v.verify(token())
        self.assertEqual(self.certs.calls, 2)

    def test_fetch_failure_keeps_old_keys(self):
        self.v.verify(token())
        self.certs.fail = True
        self.clock.t += cfa.KEYS_TTL
        with self.assertLogs("joplin_dashboard", "WARNING"):
            self.v.verify(token())  # stale cache still used
        self.assertEqual(self.certs.calls, 2)

    def test_fetch_failure_with_no_keys_rejects(self):
        self.certs.fail = True
        with self.assertLogs("joplin_dashboard", "WARNING"):
            self.reject(token(), "unknown key id")

    def test_config_helpers(self):
        self.assertEqual(cfa.normalize_team_domain("glithero.cloudflareaccess.com/"),
                         "https://glithero.cloudflareaccess.com")
        self.assertEqual(cfa.normalize_team_domain("http://x.cloudflareaccess.com"), "https://x.cloudflareaccess.com")
        for on in ("1", "true", "Yes", " on "):
            self.assertTrue(cfa.parse_enabled(on))
        for off in (None, "", "0", "false", "off", "nope"):
            self.assertFalse(cfa.parse_enabled(off))
        with self.assertRaises(ValueError):
            cfa.AccessVerifier("", AUD)
        with self.assertRaises(ValueError):
            cfa.AccessVerifier(TEAM, " ")

    def test_allowlist(self):
        self.assertEqual(cfa.allowed_emails(None, ["A@x.com"]), {"a@x.com"})
        self.assertEqual(cfa.allowed_emails("a@x.com", ["d@x.com"]), {"d@x.com"})  # not a list: default
        self.assertEqual(cfa.allowed_emails([" B@x.com ", 3, ""], ["d@x.com"]), {"b@x.com"})
        self.assertEqual(cfa.allowed_emails([], ["d@x.com"]), set())  # an empty list means nobody
        self.assertIsNone(cfa.email_of({"common_name": "service-token"}))


class DashboardAccessTests(unittest.TestCase):
    """What a token means for the dashboard. The DASHBOARD_KEY login stays exactly as it was."""

    ORIGIN = {"Origin": "http://localhost"}

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.settings = Path(tmp.name) / "settings.json"
        self.certs = FakeCerts(jwk(KEY_A, "kid-a"))
        verifier = cfa.AccessVerifier(TEAM, AUD, fetch=self.certs)
        for p in (mock.patch.object(jd, "DASHBOARD_KEY", "s3cret-key"),
                  mock.patch.object(jd, "SETTINGS_FILE", self.settings),
                  mock.patch.object(jd, "access_verifier", verifier)):
            p.start()
            self.addCleanup(p.stop)
        self.client = jd.app.test_client()

    def status(self, headers=None):
        return self.client.get("/api/status", headers=headers or {}).get_json()

    def post_settings(self, headers, body=None):
        return self.client.post("/api/settings", json=body or {"notebooks": {}}, headers={**self.ORIGIN, **headers})

    def test_valid_allowed_token_can_write(self):
        h = {cfa.HEADER: token()}
        d = self.status(h)
        self.assertIs(d["can_write"], True)
        self.assertEqual(d["access"], {"email": "jason@medtechcto.com", "allowed": True,
                                       "logout": "/cdn-cgi/access/logout"})
        self.assertEqual(self.post_settings(h).status_code, 200)

    def test_cookie_fallback(self):
        self.client.set_cookie(cfa.COOKIE, token())
        self.assertIs(self.status()["can_write"], True)

    def test_header_wins_over_cookie(self):
        self.client.set_cookie(cfa.COOKIE, token())
        self.assertIs(self.status({cfa.HEADER: "forged"})["can_write"], False)

    def test_email_case_ignored(self):
        self.assertIs(self.status({cfa.HEADER: token(email="Jason@MedTechCTO.com")})["can_write"], True)

    def test_email_not_in_allowlist_is_read_only(self):
        h = {cfa.HEADER: token(email="someone@example.com")}
        d = self.status(h)
        self.assertIs(d["can_write"], False)
        self.assertEqual(d["access"]["allowed"], False)
        self.assertEqual(d["access"]["email"], "someone@example.com")
        self.assertEqual(self.post_settings(h).status_code, 403)

    def test_allowlist_from_settings(self):
        self.settings.write_text(json.dumps({"notebooks": {}, jd.ACCESS_EMAILS_KEY: ["someone@example.com"]}))
        self.assertIs(self.status({cfa.HEADER: token(email="someone@example.com")})["can_write"], True)
        self.assertIs(self.status({cfa.HEADER: token()})["can_write"], False)  # default no longer applies

    def test_spoofed_header_without_signature(self):
        # On the LAN or dash.glithero.icu anyone can send the header. Unsigned, self-signed, or claims only: nothing.
        now = int(time.time())
        claims = {"iss": TEAM, "aud": AUD, "email": "jason@medtechcto.com", "iat": now, "exp": now + 60}
        forged = [
            "jason@medtechcto.com",
            jwt.encode(claims, None, algorithm="none", headers={"kid": "kid-a"}),
            token(key=KEY_EVIL),                     # known kid, wrong key
            token(key=KEY_EVIL, kid="attacker-kid"),  # own kid
        ]
        for f in forged:
            with self.subTest(f=f[:20]):
                d = self.status({cfa.HEADER: f})
                self.assertIs(d["can_write"], False)
                self.assertIsNone(d["access"])
                self.assertEqual(self.post_settings({cfa.HEADER: f}).status_code, 403)

    def test_wrong_aud_or_iss_or_expired_is_ignored(self):
        now = int(time.time())
        for bad in (token(aud=["other"]), token(iss="https://evil.cloudflareaccess.com"),
                    token(iat=now - 7200, nbf=now - 7200, exp=now - 3600)):
            d = self.status({cfa.HEADER: bad})
            self.assertEqual((d["can_write"], d["access"]), (False, None))

    def test_rejects_are_logged_without_the_token(self):
        jd._access_log_at.clear()
        bad = token(key=KEY_EVIL)
        with self.assertLogs("joplin_dashboard", "INFO") as logs:
            self.status({cfa.HEADER: bad})
        self.assertIn("InvalidSignatureError", "\n".join(logs.output))
        self.assertNotIn(bad.split(".")[1], "\n".join(logs.output))

    def test_access_off_ignores_valid_tokens(self):
        with mock.patch.object(jd, "access_verifier", None):
            d = self.status({cfa.HEADER: token()})
        self.assertEqual((d["can_write"], d["access"]), (False, None))
        self.assertEqual(self.certs.calls, 0)

    def test_key_cookie_still_works(self):
        self.client.get("/login?key=s3cret-key")
        d = self.status()
        self.assertEqual((d["can_write"], d["access"]), (True, None))
        self.assertEqual(self.post_settings({}).status_code, 200)

    def test_key_cookie_with_not_allowed_access_login_still_writes(self):
        self.client.get("/login?key=s3cret-key")
        d = self.status({cfa.HEADER: token(email="someone@example.com")})
        self.assertIs(d["can_write"], True)
        self.assertEqual(d["access"]["allowed"], False)

    def test_access_login_still_needs_same_origin(self):
        h = {cfa.HEADER: token()}
        resp = self.client.post("/api/settings", json={"notebooks": {}}, headers={**h, "Origin": "http://evil.example"})
        self.assertEqual(resp.status_code, 403)

    def test_note_view_opens_for_access_login(self):
        h = {cfa.HEADER: token()}
        with mock.patch.object(jd, "joplin_request", return_value={"id": "a" * 32, "title": "T", "body": "x"}):
            self.assertEqual(self.client.get("/api/note/" + "a" * 32, headers=h).status_code, 200)
            self.assertEqual(self.client.get("/api/note/" + "a" * 32).status_code, 403)

    def test_allowlist_not_served_and_not_overwritten(self):
        self.settings.write_text(json.dumps({"notebooks": {}, jd.ACCESS_EMAILS_KEY: ["jason@medtechcto.com"]}))
        h = {cfa.HEADER: token()}
        with mock.patch.object(jd, "joplin_snapshot", side_effect=RuntimeError("offline")):
            got = self.client.get("/api/settings", headers=h).get_json()
        self.assertNotIn(jd.ACCESS_EMAILS_KEY, got)
        # A page that saves settings never carries the list: it must survive. A page that tries to add itself: ignored.
        self.assertEqual(self.post_settings(h, {"notebooks": {}}).status_code, 200)
        self.assertEqual(json.loads(self.settings.read_text())[jd.ACCESS_EMAILS_KEY], ["jason@medtechcto.com"])
        self.post_settings(h, {"notebooks": {}, jd.ACCESS_EMAILS_KEY: ["evil@example.com"]})
        self.assertEqual(json.loads(self.settings.read_text())[jd.ACCESS_EMAILS_KEY], ["jason@medtechcto.com"])

    def test_no_list_saved_stays_unsaved(self):
        self.post_settings({cfa.HEADER: token()}, {"notebooks": {}, jd.ACCESS_EMAILS_KEY: ["evil@example.com"]})
        self.assertNotIn(jd.ACCESS_EMAILS_KEY, json.loads(self.settings.read_text()))

    def test_summary_unchanged(self):
        with mock.patch.object(jd, "build_dashboard", return_value={"metrics": {}, "calendar": {"today": []}}), \
                mock.patch.object(jd, "summarize", return_value={"summary": "ok"}) as summ:
            resp = self.client.get("/api/summary")
        self.assertEqual((resp.status_code, resp.get_json()), (200, {"summary": "ok"}))
        summ.assert_called_once()


class StartupConfigTests(unittest.TestCase):
    def test_enabled_without_values_stays_off(self):
        with mock.patch.object(jd, "CF_ACCESS_ENABLED", True), mock.patch.object(jd, "CF_ACCESS_AUD", ""), \
                self.assertLogs("joplin_dashboard", "WARNING"):
            self.assertIsNone(jd._make_access_verifier())

    def test_default_off(self):
        with mock.patch.object(jd, "CF_ACCESS_ENABLED", False):
            self.assertIsNone(jd._make_access_verifier())

    def test_enabled(self):
        with mock.patch.object(jd, "CF_ACCESS_ENABLED", True), \
                mock.patch.object(jd, "CF_ACCESS_TEAM_DOMAIN", "glithero.cloudflareaccess.com"), \
                mock.patch.object(jd, "CF_ACCESS_AUD", AUD):
            v = jd._make_access_verifier()
        self.assertEqual(v.issuer, "https://glithero.cloudflareaccess.com")
        self.assertEqual(v.certs_url, "https://glithero.cloudflareaccess.com/cdn-cgi/access/certs")


if __name__ == "__main__":
    unittest.main()
