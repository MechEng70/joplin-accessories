"""Branding tests: limits, escaping, logo validation, settings round-trip."""

import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import branding as b
import joplin_dashboard as jd
import tempfile as _tempfile
# Never write the task log next to the real settings.json during tests.
jd.TASK_LOG = Path(_tempfile.mkdtemp(prefix="dash-test-")) / "task_changes.jsonl"
jd.log.setLevel("WARNING")  # quiet the per-write INFO lines

PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 32
WEBP = b"RIFF\x24\0\0\0WEBPVP8 " + b"\0" * 20
SVG = b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><defs><linearGradient id="g"/></defs><circle cx="5" cy="5" r="4" fill="url(#g)"/><use href="#g"/></svg>'


class TextTests(unittest.TestCase):
    def test_defaults_and_trim(self):
        self.assertEqual(b.validate_texts("", ""), ("Joplin tasks", ""))
        self.assertEqual(b.validate_texts(None, None), ("Joplin tasks", ""))
        self.assertEqual(b.validate_texts("  fractional MedTech  ", " medtechcto.com "),
                         ("fractional MedTech", "medtechcto.com"))

    def test_case_is_kept_exactly(self):
        self.assertEqual(b.validate_texts("fractional MedTech", "")[0], "fractional MedTech")

    def test_length_limits(self):
        self.assertEqual(b.validate_texts("x" * 40, "y" * 60), ("x" * 40, "y" * 60))
        with self.assertRaises(b.BrandingError):
            b.validate_texts("x" * 41, "")
        with self.assertRaises(b.BrandingError):
            b.validate_texts("ok", "y" * 61)

    def test_bad_types_and_control_chars(self):
        for t in (5, ["a"], "a\x00b", "a\nb"):
            with self.assertRaises(b.BrandingError):
                b.validate_texts(t, "")


class LogoTests(unittest.TestCase):
    def test_accepts_png_webp_svg(self):
        self.assertEqual(b.validate_logo(PNG)[0], "png")
        self.assertEqual(b.validate_logo(WEBP)[0], "webp")
        self.assertEqual(b.validate_logo(SVG)[0], "svg")
        self.assertEqual(b.validate_logo(b'<?xml version="1.0"?>' + SVG)[0], "svg")

    def test_rejects_other_types_even_if_named_like_images(self):
        for data in (b"GIF89a....", b"\xff\xd8\xff\xe0jpeg", b"MZ\x90\0exe", b"<html></html>", b"plain text"):
            with self.assertRaises(b.BrandingError):
                b.validate_logo(data)

    def test_empty_and_too_large(self):
        with self.assertRaises(b.BrandingError):
            b.validate_logo(b"")
        with self.assertRaises(b.BrandingError):
            b.validate_logo(PNG + b"\0" * b.MAX_LOGO_BYTES)
        b.validate_logo(PNG + b"\0" * (b.MAX_LOGO_BYTES - len(PNG)))  # exactly at the limit

    def test_svg_with_active_or_external_content_is_rejected(self):
        ns = 'xmlns="http://www.w3.org/2000/svg"'
        bad = [
            f'<svg {ns}><script>alert(1)</script></svg>',
            f'<svg {ns} onload="x()"></svg>',
            f'<svg {ns}><circle onclick="x()" r="1"/></svg>',
            f'<svg {ns}><foreignObject><div/></foreignObject></svg>',
            f'<svg {ns}><image href="http://evil/x.png"/></svg>',
            f'<svg {ns}><use href="http://evil/x.svg#a"/></svg>',
            f'<svg {ns} xmlns:xlink="http://www.w3.org/1999/xlink"><use xlink:href="https://evil/a.svg#b"/></svg>',
            f'<svg {ns}><a href="javascript:alert(1)"><circle r="1"/></a></svg>',
            f'<svg {ns}><circle r="1" fill="url(http://evil/x)"/></svg>',
            f'<svg {ns}><style>@import url(http://evil/a.css);</style></svg>',
            f'<svg {ns}><style>.a{{background:url(https://evil/x.png)}}</style></svg>',
            f'<!DOCTYPE svg [<!ENTITY x "y">]><svg {ns}/>',
            f'<svg {ns}><iframe src="x"/></svg>',
            f'<svg {ns}><animate attributeName="href" to="javascript:x"/></svg>',
            '<svg xmlns="http://www.w3.org/2000/svg"',
        ]
        for s in bad:
            with self.assertRaises(b.BrandingError, msg=s):
                b.validate_logo(s.encode())

    def test_svg_style_with_local_refs_is_fine(self):
        ok = b'<svg xmlns="http://www.w3.org/2000/svg"><style>.a{fill:url(#g)}</style><rect class="a"/></svg>'
        self.assertEqual(b.validate_logo(ok)[0], "svg")


class ApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        d = Path(self.tmp.name)
        for p in (mock.patch.object(jd, "SETTINGS_FILE", d / "settings.json"),
                  mock.patch.object(jd, "BRANDING_DIR", d / "branding"),
                  mock.patch.object(jd, "DASHBOARD_KEY", "")):
            p.start()
            self.addCleanup(p.stop)
        self.c = jd.app.test_client()

    def post(self, title, subtitle=""):
        return self.c.post("/api/branding", json={"title": title, "subtitle": subtitle})

    def test_defaults(self):
        j = self.c.get("/api/branding").get_json()
        self.assertEqual(j, {"title": "Joplin tasks", "subtitle": "", "logo": None})

    def test_round_trip_exact_text(self):
        r = self.post("fractional MedTech", "medtechcto.com")
        self.assertEqual(r.status_code, 200)
        j = self.c.get("/api/branding").get_json()
        self.assertEqual((j["title"], j["subtitle"]), ("fractional MedTech", "medtechcto.com"))
        saved = json.loads(jd.SETTINGS_FILE.read_text())
        self.assertEqual(saved["branding"]["title"], "fractional MedTech")

    def test_too_long_is_400_and_nothing_saved(self):
        self.assertEqual(self.post("x" * 41).status_code, 400)
        self.assertEqual(self.c.get("/api/branding").get_json()["title"], "Joplin tasks")

    def test_markup_is_escaped_in_page_and_title(self):
        evil = '<script>alert(1)</script></title>"&'
        self.assertEqual(self.post(evil[:40], "<b>x</b>").status_code, 200)
        page = self.c.get("/").get_data(as_text=True)
        self.assertNotIn("<script>alert(1)", page)
        self.assertNotIn("<b>x</b>", page)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", page.split("</title>")[0])
        blob = page.split('id="brand">')[1].split("</script>")[0]
        self.assertNotIn("<", blob)
        self.assertEqual(json.loads(blob)["subtitle"], "<b>x</b>")

    def test_no_text_transform_on_title_or_subtitle(self):
        css = (Path(jd.__file__).parent / "static" / "app.css").read_text()
        import re
        for m in re.finditer(r"text-transform\s*:\s*([a-z-]+)", css):
            self.assertEqual(m.group(1), "none")  # the only allowed value, used to pin the title

    def test_settings_post_does_not_wipe_branding(self):
        self.post("Acme", "sub")
        self.c.post("/api/settings", json={"notebooks": {"a": {}}, "branding": {"title": "HACK"}})
        self.assertEqual(self.c.get("/api/branding").get_json()["title"], "Acme")
        self.assertIn("a", self.c.get("/api/settings").get_json()["notebooks"])

    def upload(self, data, name="logo.png"):
        return self.c.post("/api/branding/logo", data={"file": (io.BytesIO(data), name)},
                           content_type="multipart/form-data")

    def test_logo_upload_serve_replace_remove(self):
        r = self.upload(SVG, "x.svg")
        self.assertEqual(r.status_code, 200)
        url = r.get_json()["logo"]
        g = self.c.get(url)
        self.assertEqual(g.status_code, 200)
        self.assertEqual(g.mimetype, "image/svg+xml")
        self.assertEqual(g.headers["X-Content-Type-Options"], "nosniff")
        self.assertIn("sandbox", g.headers["Content-Security-Policy"])
        r2 = self.upload(PNG)  # replaces; the svg file is gone
        self.assertEqual(self.c.get(r2.get_json()["logo"]).mimetype, "image/png")
        self.assertEqual([p.name for p in jd.BRANDING_DIR.iterdir()], ["logo.png"])
        self.assertIsNone(self.c.delete("/api/branding/logo").get_json()["logo"])
        self.assertEqual(self.c.get("/api/branding/logo").status_code, 404)
        self.assertEqual(list(jd.BRANDING_DIR.iterdir()), [])

    def test_logo_upload_rejects_bad_files_and_keeps_old_logo(self):
        self.upload(PNG)
        self.assertEqual(self.upload(b"GIF89a").status_code, 400)
        self.assertEqual(self.upload(b'<svg xmlns="http://www.w3.org/2000/svg"><script/></svg>', "a.svg").status_code, 400)
        self.assertEqual(self.upload(PNG + b"\0" * b.MAX_LOGO_BYTES).status_code, 413)
        self.assertEqual(self.c.post("/api/branding/logo").status_code, 400)
        self.assertIsNotNone(self.c.get("/api/branding").get_json()["logo"])

    def test_declared_name_does_not_matter(self):
        self.assertEqual(self.upload(b"MZ\x90\0", "logo.png").status_code, 400)

    def test_saving_needs_edit_access(self):
        with mock.patch.object(jd, "DASHBOARD_KEY", "secret"):
            hdr = {"Origin": "http://localhost"}
            self.assertEqual(self.c.post("/api/branding", json={"title": "x"}, headers=hdr).status_code, 403)
            self.assertEqual(self.c.post("/api/branding/logo", headers=hdr).status_code, 403)
            self.assertEqual(self.c.delete("/api/branding/logo", headers=hdr).status_code, 403)
            self.assertEqual(self.c.get("/api/branding").status_code, 200)  # reading is open


if __name__ == "__main__":
    unittest.main()
