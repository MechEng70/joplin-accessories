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

    def test_backdrop_filter_only_on_major_panels(self):
        import re
        for sel, body in re.findall(r"([^{}]+)\{([^{}]*backdrop-filter:[^{}]*)\}", self.css):
            if "none" in body:
                continue
            for name in ("card", "col", "tx", "list", "pick", "chip"):
                self.assertNotRegex(sel, rf"\.{name}\b", sel)

    def test_off_and_reduced_motion_disable_blur(self):
        self.assertIn(":root[data-glass=off]", self.css)
        reduced = self.css.split("prefers-reduced-motion:reduce){", 2)[-1]
        self.assertIn("backdrop-filter:none", reduced)

    def test_orbit_is_dark_with_serif_display_font(self):
        t = json.loads((BUILTIN / "orbit.json").read_text())
        self.assertEqual(t["scheme"], "dark")
        self.assertIn("Cormorant Garamond", t["tokens"]["font-display"])
        self.assertTrue((Path(__file__).parent / "static/fonts/cormorant-garamond-latin-wght-normal.woff2").exists())
        self.assertTrue((Path(__file__).parent / "static/fonts/Cormorant.LICENSE").exists())


if __name__ == "__main__":
    unittest.main()
