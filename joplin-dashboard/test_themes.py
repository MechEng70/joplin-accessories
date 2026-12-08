"""Theme validation tests. Run: python3 -m unittest -v"""

import copy
import json
import tempfile
import unittest
from pathlib import Path

import themes

BUILTIN = Path(__file__).parent / "static" / "themes"


def good():
    return json.loads((BUILTIN / "brand-light.json").read_text())


class ValidateTests(unittest.TestCase):
    def test_shipped_themes_are_valid(self):
        files = sorted(BUILTIN.glob("*.json"))
        self.assertGreaterEqual(len(files), 2)
        for f in files:
            theme, warns = themes.validate_theme(json.loads(f.read_text()))
            self.assertIsNotNone(theme, f"{f.name}: {warns}")
            self.assertEqual(warns, [])

    def test_missing_token_rejects_and_names_it(self):
        t = good()
        del t["tokens"]["accent"]
        theme, warns = themes.validate_theme(t)
        self.assertIsNone(theme)
        self.assertTrue(any("accent" in w for w in warns))

    def test_bad_value_rejects(self):
        for bad in ("red; background:url(x)", "url(http://x/y.png)", "}body{", "#12", "rgb(1,2,3);"):
            t = good()
            t["tokens"]["bg"] = bad
            theme, warns = themes.validate_theme(t)
            self.assertIsNone(theme, bad)

    def test_css_cannot_hide_in_other_value_kinds(self):
        for key, bad in (("font-text", "Inter; } body{display:none"),
                         ("shadow-card", "0 0 1px red, url(x)"),
                         ("radius-card", "10px; color:red"),
                         ("display-weight", "bold"),
                         ("glass-blur", "8")):
            t = good()
            t["tokens"][key] = bad
            self.assertIsNone(themes.validate_theme(t)[0], key)

    def test_unknown_token_is_dropped_with_warning(self):
        t = good()
        t["tokens"]["evil"] = "1"
        theme, warns = themes.validate_theme(t)
        self.assertIsNotNone(theme)
        self.assertNotIn("evil", theme["tokens"])
        self.assertTrue(any("evil" in w for w in warns))

    def test_bad_id_scheme_name(self):
        for patch in ({"id": "../x"}, {"scheme": "blue"}, {"name": ""}, {"id": "A B"}):
            t = {**good(), **patch}
            self.assertIsNone(themes.validate_theme(t)[0], patch)

    def test_non_object(self):
        for v in (None, [], "x", 3):
            self.assertIsNone(themes.validate_theme(v)[0])


class LoadTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.custom = Path(self.tmp.name)

    def test_custom_theme_appears(self):
        t = good()
        t.update(id="mine", name="Mine")
        (self.custom / "mine.json").write_text(json.dumps(t))
        out, warns = themes.load_themes(BUILTIN, self.custom)
        ids = [x["id"] for x in out]
        self.assertIn("mine", ids)
        self.assertEqual(warns, [])
        self.assertEqual(next(x for x in out if x["id"] == "mine")["custom"], True)

    def test_bad_files_skipped_with_warning_and_page_survives(self):
        (self.custom / "broken.json").write_text("{not json")
        (self.custom / "notes.txt").write_text("ignored")
        t = good()
        del t["tokens"]["card"]
        t["id"] = "nocard"
        (self.custom / "nocard.json").write_text(json.dumps(t))
        out, warns = themes.load_themes(BUILTIN, self.custom)
        ids = [x["id"] for x in out]
        self.assertNotIn("nocard", ids)
        self.assertIn("brand-light", ids)
        files = {w["file"] for w in warns}
        self.assertEqual(files, {"broken.json", "nocard.json"})

    def test_cannot_shadow_builtin(self):
        t = good()
        t["id"] = "orbit-or-brand"
        t["id"] = "brand-light"
        (self.custom / "x.json").write_text(json.dumps(t))
        out, warns = themes.load_themes(BUILTIN, self.custom)
        self.assertEqual([x["id"] for x in out].count("brand-light"), 1)
        self.assertEqual(len(warns), 1)

    def test_missing_custom_dir_is_fine(self):
        out, warns = themes.load_themes(BUILTIN, self.custom / "nope")
        self.assertTrue(out)
        self.assertEqual(warns, [])

    def test_oversize_file_skipped(self):
        (self.custom / "big.json").write_text(" " * 300_000)
        out, warns = themes.load_themes(BUILTIN, self.custom)
        self.assertEqual([w["file"] for w in warns], ["big.json"])


class EndpointTests(unittest.TestCase):
    def test_api_themes_lists_builtin_and_survives_bad_custom_file(self):
        import joplin_dashboard as jd
        from unittest import mock
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "bad.json").write_text("{nope")
            with mock.patch.object(jd, "THEMES_DIR", Path(d)):
                r = jd.app.test_client().get("/api/themes")
        self.assertEqual(r.status_code, 200)
        j = r.get_json()
        self.assertIn("brand-dark", [t["id"] for t in j["themes"]])
        self.assertEqual([w["file"] for w in j["warnings"]], ["bad.json"])



class GlassCssTests(unittest.TestCase):
    """Glass is limited to major panels, and off / reduced motion remove the blur."""
    css = (Path(__file__).parent / "static" / "app.css").read_text()

    def test_backdrop_filter_not_on_text_rows_or_chips(self):
        # Glass now covers columns and cards as well (items in the glass rule), but never text rows, lists or chips.
        import re
        for sel, body in re.findall(r"([^{}]+)\{([^{}]*backdrop-filter:[^{}]*)\}", self.css):
            if "none" in body:
                continue
            for name in ("tx", "list", "pick", "chip"):
                self.assertNotRegex(sel, rf"\.{name}\b", sel)

    def test_settings_panel_and_sheets_stay_opaque(self):
        import re
        for sel, body in re.findall(r"([^{}]+)\{([^{}]*backdrop-filter:[^{}]*)\}", self.css):
            if "none" in body:
                continue
            for name in ("set", "sheet", "sheetwrap"):
                self.assertNotRegex(sel, rf"\.{name}\b", sel)

    def test_off_and_reduced_motion_disable_blur(self):
        self.assertIn(":root[data-glass=off]", self.css)
        import re
        m = re.search(r"prefers-reduced-motion:reduce\)\{:root\{([^}]*)\}", self.css)
        self.assertIsNotNone(m)
        self.assertIn("--g-blur:0px!important", m.group(1))
        self.assertIn("--ga-panel:100%!important", m.group(1))

    def test_frost_and_aurora_are_glow_glass_themes(self):
        for tid, scheme, glows in (("frost", "light", ("#9fe0d8", "#b9c8f2", "#e6d3f5")),
                                   ("aurora", "dark", ("#2fb5a0", "#7b5cd6", "#2a6fb0"))):
            raw = json.loads((BUILTIN / f"{tid}.json").read_text())
            theme, warns = themes.validate_theme(raw)
            self.assertIsNotNone(theme, warns)
            self.assertEqual(warns, [])
            self.assertEqual(theme["scheme"], scheme)
            tk = theme["tokens"]
            self.assertEqual(tk["bg-mode"], "glow")
            self.assertEqual((tk["glow-1"], tk["glow-2"], tk["glow-3"]), glows)
        self.assertEqual(json.loads((BUILTIN / "frost.json").read_text())["tokens"]["glow-base"], "#eef3f6")
        self.assertEqual(json.loads((BUILTIN / "aurora.json").read_text())["tokens"]["glow-base"], "#0c1424")
        self.assertFalse((BUILTIN / "orbit.json").exists())

    def test_optional_tokens_validated_and_not_required(self):
        t = good()
        self.assertEqual(themes.validate_theme(t)[1], [])
        t["tokens"]["bg-mode"] = "glow"
        self.assertIsNotNone(themes.validate_theme(t)[0])
        t["tokens"]["bg-mode"] = "url(x)"
        self.assertIsNone(themes.validate_theme(t)[0])
        t["tokens"]["bg-mode"] = "solid"
        t["tokens"]["glow-1"] = "red; background:url(x)"
        self.assertIsNone(themes.validate_theme(t)[0])


JPG = b"\xff\xd8\xff\xe0" + b"\0" * 20
PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 20
WEBP = b"RIFF\x10\0\0\0WEBPVP8 " + b"\0" * 8


class BackgroundTests(unittest.TestCase):
    def test_accepts_jpg_png_webp_and_names_by_hash(self):
        for data, ext in ((JPG, "jpg"), (PNG, "png"), (WEBP, "webp")):
            name, e = themes.background_name(data)
            self.assertEqual(e, ext)
            self.assertRegex(name, themes.BG_NAME_RE)
        self.assertEqual(themes.background_name(JPG)[0], themes.background_name(JPG)[0])

    def test_rejects_other_types_by_content(self):
        for data in (b"GIF89a", b"<svg/>", b"MZ\x90\0", b"\x00\x00\x00\x18ftypheic", b"text"):
            with self.assertRaises(themes.BackgroundError):
                themes.background_name(data)

    def test_size_limit_is_3mb(self):
        themes.background_name(JPG + b"\0" * (themes.MAX_BG_BYTES - len(JPG)))
        with self.assertRaises(themes.BackgroundError):
            themes.background_name(JPG + b"\0" * themes.MAX_BG_BYTES)
        with self.assertRaises(themes.BackgroundError):
            themes.background_name(b"")


class BackgroundApiTests(unittest.TestCase):
    def setUp(self):
        import io
        from unittest import mock
        import joplin_dashboard as jd
        self.jd, self.io = jd, io
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        for p in (mock.patch.object(jd, "THEMES_DIR", Path(self.tmp.name)),
                  mock.patch.object(jd, "DASHBOARD_KEY", "")):
            p.start()
            self.addCleanup(p.stop)
        self.c = jd.app.test_client()

    def up(self, data, name="x.jpg"):
        return self.c.post("/api/themes/background", data={"file": (self.io.BytesIO(data), name)},
                           content_type="multipart/form-data")

    def test_upload_list_serve_delete(self):
        r = self.up(JPG)
        self.assertEqual(r.status_code, 200)
        name = r.get_json()["name"]
        self.assertEqual([b["name"] for b in self.c.get("/api/themes/backgrounds").get_json()["backgrounds"]], [name])
        g = self.c.get(f"/api/themes/bg/{name}")
        self.assertEqual((g.status_code, g.mimetype), (200, "image/jpeg"))
        self.assertEqual(g.headers["X-Content-Type-Options"], "nosniff")
        self.assertEqual(self.c.delete(f"/api/themes/background/{name}").status_code, 200)
        self.assertEqual(self.c.get(f"/api/themes/bg/{name}").status_code, 404)

    def test_bad_uploads(self):
        self.assertEqual(self.up(b"GIF89a").status_code, 400)
        self.assertEqual(self.up(JPG + b"\0" * themes.MAX_BG_BYTES).status_code, 413)
        self.assertEqual(self.c.post("/api/themes/background").status_code, 400)
        self.assertEqual(list(Path(self.tmp.name).iterdir()), [])

    def test_declared_name_does_not_matter(self):
        self.assertEqual(self.up(b"MZ\x90\0", "photo.jpg").status_code, 400)

    def test_names_cannot_escape_the_folder(self):
        (Path(self.tmp.name).parent / "secret.jpg").write_bytes(JPG)
        for n in ("../secret.jpg", "..%2Fsecret.jpg", "bg-0000000000000000.jpg/../../x", "theme.json"):
            self.assertEqual(self.c.get(f"/api/themes/bg/{n}").status_code, 404, n)
            self.assertIn(self.c.delete(f"/api/themes/background/{n}").status_code, (404,), n)

    def test_custom_theme_json_is_not_listed_as_background(self):
        (Path(self.tmp.name) / "mine.json").write_text("{}")
        self.assertEqual(self.c.get("/api/themes/backgrounds").get_json()["backgrounds"], [])

    def test_writes_need_edit_access(self):
        from unittest import mock
        with mock.patch.object(self.jd, "DASHBOARD_KEY", "k"):
            h = {"Origin": "http://localhost"}
            self.assertEqual(self.c.post("/api/themes/background", headers=h).status_code, 403)
            self.assertEqual(self.c.delete("/api/themes/background/bg-0000000000000000.jpg", headers=h).status_code, 403)
            self.assertEqual(self.c.get("/api/themes/backgrounds").status_code, 200)



class SidebarCssTests(unittest.TestCase):
    css = (Path(__file__).parent / "static" / "app.css").read_text()

    def test_sidebar_is_hidden_by_default(self):
        import re
        self.assertRegex(self.css, r"\.side\{display:none\}")

    def test_every_rule_that_shows_the_sidebar_is_in_the_wide_screen_query(self):
        import re
        blocks = re.findall(r"@media \(min-width:1001px\)[^{]*\{(.*?)\n\}", self.css, re.S)
        inside = "".join(blocks)
        self.assertIn("data-nav=sidebar] .side{display:flex", inside)
        outside = self.css
        for b in blocks:
            outside = outside.replace(b, "")
        self.assertNotIn("display:flex;flex-direction:column;gap:6px;position:fixed", outside)
        self.assertNotIn("padding-left:var(--side-w)", outside)



class OpaquePanelsTests(unittest.TestCase):
    css = (Path(__file__).parent / "static" / "app.css").read_text()

    def test_settings_panel_and_sheets_never_use_glass(self):
        import re
        for sel, body in re.findall(r"([^{}]+)\{([^{}]*(?:backdrop-filter|--glass-bg)[^{}]*)\}", self.css):
            if "backdrop-filter:none" in body:
                continue
            self.assertNotRegex(sel, r"\.set\b|\.sheet\b", sel)
        self.assertRegex(self.css, r"\.set\{[^}]*background:var\(--card\)")
        self.assertRegex(self.css, r"\.sheet\{background:var\(--card\)")


if __name__ == "__main__":
    unittest.main()
