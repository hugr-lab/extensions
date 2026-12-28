#!/usr/bin/env python3
"""Checks the pages build.py writes: python3 site/test_build.py"""
import copy
import html
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import build  # noqa: E402

with open(os.path.join(HERE, "sample", "catalog.json"), encoding="utf-8") as f:
    CATALOG = json.load(f)


def extension(name):
    return next(e for e in CATALOG["extensions"] if e["name"] == name)


class Commands(unittest.TestCase):
    def test_own_repository_is_named_in_load(self):
        self.assertEqual(build.commands(CATALOG, extension("mssql"), "stable"),
                         "INSTALL mssql FROM hugr;\nLOAD mssql FROM hugr;")

    def test_what_an_extension_needs_comes_first(self):
        self.assertEqual(build.commands(CATALOG, extension("mssql_ducklake"), "nightly").splitlines()[:2],
                         ["INSTALL mssql FROM hugr_nightly;", "LOAD mssql FROM hugr_nightly;"])

    def test_community_loads_by_name_alone(self):
        self.assertEqual(build.commands(CATALOG, extension("mssql"), "community"),
                         "INSTALL mssql FROM community;\nLOAD mssql;")

    def test_setup_names_the_channel_in_the_address(self):
        self.assertIn("'https://extensions-nightly.hugr-lab.com/nightly'", build.setup(CATALOG, "nightly"))


class Pages(unittest.TestCase):
    def test_every_local_link_leads_to_a_file(self):
        with tempfile.TemporaryDirectory() as out:
            subprocess.run([sys.executable, os.path.join(HERE, "build.py"),
                            os.path.join(HERE, "sample", "catalog.json"), out], check=True, capture_output=True)
            pages = [os.path.join(d, n) for d, _, names in os.walk(out) for n in names if n.endswith(".html")]
            self.assertEqual(len(pages), len(CATALOG["extensions"]) + 1)
            for page in pages:
                with open(page, encoding="utf-8") as f:
                    links = re.findall(r'(?:href|src)="([^"#]+)', f.read())
                for link in links:
                    if not link.startswith("https://"):
                        path = os.path.join(os.path.dirname(page), link.split("?")[0])
                        path = os.path.join(path, "index.html") if link.endswith("/") else path
                        self.assertTrue(os.path.isfile(path), (page, link))
            with open(os.path.join(out, "sitemap.xml"), encoding="utf-8") as f:
                self.assertEqual(f.read().count("<loc>https://hugr-lab.com/extensions/"), len(pages))
            with open(os.path.join(out, "hugr_node", "index.html"), encoding="utf-8") as f:
                page = f.read()
            self.assertIn(build.SOON, page)
            self.assertNotIn("v0.6.21", page)

    def test_without_a_release_the_page_offers_nightly(self):
        page = html.unescape(build.detail(CATALOG, extension("tsql"), "stable"))
        self.assertIn("INSTALL tsql FROM hugr_nightly;", page)

    def test_an_extension_we_do_not_carry_is_refused(self):
        catalog = copy.deepcopy(CATALOG)
        catalog["extensions"][0].update(stable=[], nightly=[])
        with tempfile.TemporaryDirectory() as out:
            path = os.path.join(out, "catalog.json")
            with open(path, "w", encoding="utf-8") as f:
                json.dump(catalog, f)
            run = subprocess.run([sys.executable, os.path.join(HERE, "build.py"), path, out],
                                 capture_output=True, text=True)
        self.assertNotEqual(run.returncode, 0)
        self.assertIn("in neither of our repositories: mssql", run.stderr)

    def test_soon_marks_what_has_no_release(self):
        for ext in CATALOG["extensions"]:
            self.assertEqual(build.SOON in build.detail(CATALOG, ext, "stable"), not ext["stable"] and not ext["community"],
                             ext["name"])
        self.assertEqual(build.index(CATALOG, "stable").count(build.SOON),
                         sum(not e["stable"] for e in CATALOG["extensions"]))

    def test_descriptions_are_text(self):
        catalog = copy.deepcopy(CATALOG)
        for ext in catalog["extensions"]:
            for key in ("description", "example", "note", "license"):
                ext[key] = "</script><img src=x onerror=1>"
        for page in (build.index(catalog, "stable"), build.detail(catalog, catalog["extensions"][0], "stable")):
            self.assertNotIn("<img src=x", page)

    def test_the_sample_says_so(self):
        real = {**CATALOG, "sample": False}
        self.assertIn("Design preview", build.index(CATALOG, "stable"))
        self.assertNotIn("Design preview", build.index(real, "stable"))


if __name__ == "__main__":
    unittest.main()
