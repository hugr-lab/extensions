#!/usr/bin/env python3
"""Checks collect.py and the pages build.py writes, without network: python3 site/test_build.py"""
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
import collect  # noqa: E402

SAMPLE = os.path.join(HERE, "sample")
CATALOG = build.load(SAMPLE)
V = {"date": "2026-12-28", "platforms": ["linux_amd64"]}


def changed(**extensions):
    """The sample catalogue with other versions: tsql={"stable": ["v0.1.0"]}."""
    cat = copy.deepcopy(CATALOG)
    for ext in cat["extensions"]:
        for key, value in extensions.get(ext["name"], {}).items():
            ext[key] = [{"version": v, **V} for v in value] if isinstance(value, list) else value
    return cat


def extension(cat, name):
    return next(e for e in cat["extensions"] if e["name"] == name)


def embedded(page):
    return json.loads(re.search(r'id="catalog">(.*?)</script>', page)[1])["extensions"]


class Commands(unittest.TestCase):
    def commands(self, name, source, version="", cat=CATALOG):
        return build.commands(cat, extension(cat, name), source, version)

    def test_own_repository_is_named_in_load(self):
        self.assertEqual(self.commands("tresor", "stable"), "INSTALL tresor FROM hugr;\nLOAD tresor FROM hugr;")

    def test_what_an_extension_needs_comes_first(self):
        self.assertEqual(self.commands("acl_otel", "nightly").splitlines()[:2],
                         ["INSTALL acl FROM hugr_nightly;", "LOAD acl FROM hugr_nightly;"])

    def test_only_the_extension_itself_has_the_version(self):
        self.assertEqual(self.commands("acl_otel", "nightly", "abc").count("VERSION 'abc'"), 1)

    def test_community_loads_by_name_alone(self):
        self.assertEqual(self.commands("mssql", "community"), "INSTALL mssql FROM community;\nLOAD mssql;")

    def test_setup_names_the_channel_in_the_address(self):
        self.assertIn("'https://extensions-nightly.hugr-lab.com/nightly'", build.setup(CATALOG, "nightly"))


class Sources(unittest.TestCase):
    def sources(self, cat, name):
        return build.sources(cat, extension(cat, name))

    def test_ours_comes_first(self):
        self.assertEqual(self.sources(CATALOG, "tresor"), ["stable", "nightly", "community"])
        self.assertEqual(self.sources(CATALOG, "mssql"), ["community"])
        self.assertEqual(self.sources(CATALOG, "xmla"), [])

    def test_an_extension_waits_for_what_it_needs(self):
        none = changed(acl={"stable": []}, acl_otel={"stable": ["v1.0.0"]})
        self.assertNotIn("stable", self.sources(none, "acl_otel"))
        rc = changed(acl={"stable": ["v1.0.0-rc1"]}, acl_otel={"stable": ["v1.0.0"]})
        self.assertNotIn("stable", self.sources(rc, "acl_otel"))
        both = changed(acl={"stable": ["v1.0.0"]}, acl_otel={"stable": ["v1.0.0"]})
        self.assertIn("stable", self.sources(both, "acl_otel"))

    def test_a_candidate_is_offered_by_its_version_only(self):
        cat = changed(mssql={"stable": ["v0.4.0-rc1"]})
        ext = extension(cat, "mssql")
        self.assertEqual(build.versions(ext, "stable"), ["v0.4.0-rc1"])
        page = html.unescape(build.detail(cat, ext))
        self.assertIn("INSTALL mssql FROM hugr VERSION 'v0.4.0-rc1';", page)
        self.assertIn("hugr, release candidate", page)
        self.assertIn("Release candidate", build.released(ext))
        self.assertFalse(embedded(build.index(cat))["mssql"]["released"])

    def test_a_candidate_does_not_hide_the_release(self):
        ext = extension(changed(mssql={"stable": ["v0.5.0-rc1", "v0.4.0"]}), "mssql")
        self.assertEqual(build.versions(ext, "stable"), ["", "v0.5.0-rc1", "v0.4.0"])
        self.assertIn("v0.4.0", build.released(ext))
        self.assertNotIn("rc1", build.released(ext))


class Pages(unittest.TestCase):
    def test_every_local_link_leads_to_a_file(self):
        with tempfile.TemporaryDirectory() as out:
            subprocess.run([sys.executable, os.path.join(HERE, "build.py"), SAMPLE, out], check=True,
                           capture_output=True)
            pages = [os.path.join(d, n) for d, _, names in os.walk(out) for n in names if n.endswith(".html")]
            self.assertEqual(len(pages), len(CATALOG["extensions"]) + 1)
            for page in pages:
                with open(page, encoding="utf-8") as f:
                    text = f.read()
                self.assertIn('href="/impressum/"', text)
                self.assertIn('href="/datenschutz/"', text)
                for link in re.findall(r'(?:href|src)="([^"#]+)', text):
                    if not link.startswith(("https://", "/", "mailto:")):  # "/" is hugr-lab.com itself
                        path = os.path.join(os.path.dirname(page), link.split("?")[0])
                        path = os.path.join(path, "index.html") if link.endswith("/") else path
                        self.assertTrue(os.path.isfile(path), (page, link))
                loads = r'<(?:script|img|link rel="(?:stylesheet|icon)")[^>]*(?:src|href)="([^"]+)'
                for loaded in re.findall(loads, text):
                    self.assertFalse(loaded.startswith("http"), loaded)
            with open(os.path.join(out, "sitemap.xml"), encoding="utf-8") as f:
                self.assertEqual(f.read().count("<loc>https://hugr-lab.com/extensions/"), len(pages))
            with open(os.path.join(out, "build.txt"), encoding="ascii") as f:
                self.assertEqual(f.read().strip(), build.fingerprint(out))

    def test_without_a_release_the_page_offers_nightly(self):
        cat = changed(tsql={"stable": []})
        self.assertIn("INSTALL tsql FROM hugr_nightly;", html.unescape(build.detail(cat, extension(cat, "tsql"))))

    def test_soon_marks_what_has_no_release(self):
        for ext in CATALOG["extensions"]:
            self.assertEqual(build.SOON in build.detail(CATALOG, ext), not ext["stable"] and not ext["community"],
                             ext["name"])
        self.assertEqual(build.index(CATALOG).count(build.SOON), sum(not e["stable"] for e in CATALOG["extensions"]))

    def test_the_page_has_what_a_user_compares(self):
        page = html.unescape(build.index(CATALOG))
        for channel in ("stable", "nightly"):
            self.assertIn(build.setup(CATALOG, channel), page)
            for fingerprint in CATALOG["keys"][channel]:
                self.assertIn(fingerprint, page)

    def test_descriptions_are_text(self):
        catalog = copy.deepcopy(CATALOG)
        for ext in catalog["extensions"]:
            for key in ("description", "example", "note", "license"):
                ext[key] = "</script><img src=x onerror=1>"
        for page in (build.index(catalog), build.detail(catalog, catalog["extensions"][0])):
            self.assertNotIn("<img src=x", page)

    def test_a_longer_text_where_there_is_one(self):
        page = build.detail(CATALOG, extension(CATALOG, "tsql"))
        self.assertIn("Connect it to SQL Server", page)
        self.assertIn("tsql-card.png?v=", page)
        self.assertNotIn("<sql>", page)
        self.assertNotIn("asset:", page)
        other = build.detail(CATALOG, extension(CATALOG, "tresor"))
        self.assertNotIn('class="in story"', other)
        self.assertIn("social-card.png", other)

    def test_the_sample_says_so(self):
        self.assertIn("Sample data", build.index(CATALOG))
        self.assertNotIn("Sample data", build.index({**CATALOG, "sample": False}))


class Collect(unittest.TestCase):
    def test_the_fingerprints_duckdb_shows(self):  # DuckDB 2.0.1 answered with these on 2026-12-28
        pems = []
        for name in ("current", "spare"):
            with open(os.path.join(HERE, "..", "publish", "keys", "nightly", name + ".pem"), encoding="ascii") as f:
                pems.append(f.read())
        self.assertEqual(collect.keys("nightly", json.dumps({"signature_keys": pems})), [
            "sha256:4941535f3b6f07f85906692fcaa8aa8647755b369793f52694f0298a0769b1ef",
            "sha256:ec16015d2323122ab93088c1de3c1cb68422cef1a6288d8121bbaacb5aaf9a12"])
        with self.assertRaises(SystemExit):
            collect.keys("nightly", json.dumps({"signature_keys": pems[::-1]}))

    def test_a_footer_without_impressum_stops_the_build(self):
        for name in ("header", "footer"):
            self.assertEqual(collect.part(name, CATALOG[name]), CATALOG[name])
        footer = CATALOG["footer"]
        for bad in (footer.replace("/impressum/", "/"), "<html>Not found</html>", footer + "<script>"):
            with self.assertRaises(SystemExit):
                collect.part("footer", bad)


if __name__ == "__main__":
    unittest.main()
