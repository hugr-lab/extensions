#!/usr/bin/env python3
"""Checks collect.py and the pages build.py writes, without network: python3 site/test_build.py"""
import contextlib
import copy
import datetime
import html
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import build  # noqa: E402
import check  # noqa: E402
import collect  # noqa: E402
import downloads  # noqa: E402
import story  # noqa: E402

SAMPLE = os.path.join(HERE, "sample")
DATA = tempfile.TemporaryDirectory()
shutil.copytree(SAMPLE, DATA.name, dirs_exist_ok=True)
CATALOG = build.load(DATA.name)
for one in CATALOG["extensions"]:
    collect.texts_of(one, one["stable"], one["nightly"], os.path.join(CATALOG["pages"], one["name"]), False, [])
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
            subprocess.run([sys.executable, os.path.join(HERE, "build.py"), DATA.name, out], check=True,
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
        self.assertRegex(page, r'og:image" content="https://hugr-lab.com/extensions/assets/pages/tsql/card-\w+.png"')
        self.assertRegex(page, r'src="../assets/pages/tsql/ssms-\w+.png" width="318"')
        other = build.detail(CATALOG, {**extension(CATALOG, "cpt"), "name": "no_page"})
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


def group(host, path, count):
    return {"count": count, "dimensions": {"clientRequestHTTPHost": host, "clientRequestPath": path}}


def answered(groups):
    return {"data": {"viewer": {"zones": [{"httpRequestsAdaptiveGroups": groups}]}}, "errors": None}


class Downloads(unittest.TestCase):
    STABLE, NIGHTLY = "extensions.hugr-lab.com", "extensions-nightly.hugr-lab.com"

    def test_both_places_of_a_file_count_for_its_channel(self):
        file = "v2.0.1/osx_arm64/tsql.duckdb_extension.gz"
        self.assertEqual(downloads.total([
            group(self.STABLE, f"/stable/{file}", 3), group(self.STABLE, f"/stable/tsql/v0.1.0/{file}", 2),
            group(self.NIGHTLY, f"/nightly/tsql/abc1234/{file}", 5),
            group(self.STABLE, f"/nightly/{file}", 100), group(self.STABLE, f"/stable/acl/v1/{file}", 100),
            group(self.STABLE, "/stable/other.duckdb_extension.gz", 100)]),
            {"stable": {"tsql": 5}, "nightly": {"tsql": 5}})

    def test_a_week_is_seven_full_days(self):
        asked = []

        def ask(variables, token):
            asked.append(variables["filter"])
            return answered([group(self.STABLE, "/stable/v2.0.1/linux_amd64/cpt.duckdb_extension.gz", 1)])
        found = downloads.last_week("zone", "token", datetime.date(2027, 1, 3), ask)
        self.assertEqual(found, {"stable": {"cpt": 7}, "nightly": {}})
        self.assertEqual((asked[0]["datetime_geq"], asked[-1]["datetime_lt"]),
                         ("2026-12-27T00:00:00Z", "2027-01-03T00:00:00Z"))
        self.assertEqual([day["datetime_geq"] for day in asked[1:]], [day["datetime_lt"] for day in asked[:-1]])

    def test_a_file_fetched_as_a_range_counts(self):  # DuckDB 2.0.1 does; a filter for 200 alone found nothing
        for day in downloads.week(datetime.date(2027, 1, 3)):
            self.assertEqual((day["clientRequestHTTPMethodName"], day["edgeResponseStatus_in"]), ("GET", [200, 206]))

    def test_no_figures_rather_than_wrong_ones(self):
        with self.assertRaises(SystemExit):
            downloads.last_week("zone", "token", datetime.date(2027, 1, 3), lambda variables, token: answered([]))
        for bad in ({"data": None, "errors": [{"message": "not authorized"}]}, {"data": {"viewer": {"zones": []}}},
                    answered([group(self.STABLE, "/", 1)] * downloads.LIMIT)):
            with self.assertRaises(SystemExit):
                downloads.rows(bad)

    def test_the_pages_show_ours_only_when_counted(self):
        self.assertNotIn("updates included", build.index(CATALOG) + build.detail(CATALOG, extension(CATALOG, "tresor")))
        cat = changed(tresor={"downloads": {"stable": 1234, "nightly": 0}})
        self.assertIn("<li>1,234 <small>hugr</small></li><li>0 <small>hugr_nightly</small></li>"
                      "<li>861 <small>community</small></li>", build.index(cat))
        self.assertIn("updates included", build.index(cat))
        self.assertIn("Downloaded 1,234 times from hugr and 0 times from hugr_nightly last week",
                      build.detail(cat, extension(cat, "tresor")))


PAGE = "---\ndescription: What it does.\nlicense: MIT\n---\n\n## One\n\n"


def png(width, height):
    return b"\x89PNG\r\n\x1a\n" + struct.pack(">I4sII", 13, b"IHDR", width, height)


class Texts(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = folder.name
        os.makedirs(os.path.join(self.folder, "images"))

    def put(self, name, content):
        with open(os.path.join(self.folder, name), "wb") as f:
            f.write(content if isinstance(content, bytes) else content.encode())

    def page(self, text, top=PAGE):
        self.put("page.md", top + text)
        return story.Story(self.folder, "page.md", build.code, "../")

    def html(self, text):
        return self.page(text).sections[0][1]

    def test_our_own_pages_follow_the_rules(self):
        for name in os.listdir(os.path.join(HERE, "pages")):
            self.assertEqual(check.errors(os.path.join(HERE, "pages", name)), [], name)

    def test_what_is_not_in_the_rules_is_an_error_with_its_line(self):
        for bad in ("<script>alert(1)</script>", "a <b>b</b>", "[a](javascript:alert(1))", "[a](http://a.example)",
                    "# Title", "#### Deep", "| a | b |", "> quote", "* item",
                    "an *italic* word", "```sql\nSELECT 1", "```\n" + "x" * 86 + "\n```", "![](images/a.png)",
                    "![a](https://a.example/a.png)", "![a](images/../a.png)", "![a](images/none.png)", "- a\n  - b"):
            with self.assertRaises(story.PageError, msg=bad) as e:
                self.page(bad)
            self.assertIn(e.exception.line, (8, 9), bad)

    def test_text_is_never_html(self):
        page = self.html('a < b & "c" `<i>`\n\n```sql\n</pre><script>\n```')
        self.assertIn("a &lt; b &amp; &quot;c&quot; <code>&lt;i&gt;</code>", page)
        self.assertNotIn("<script", page)
        self.assertIn('href="https://a.example/&quot;onclick=&quot;x"', self.html('[a](https://a.example/"onclick="x)'))

    def test_the_fields(self):
        for bad in ("## One\n\ntext", "---\nlicense: MIT\n---\n## A", "---\ndescription: a\n---\n## A",
                    "---\ndescription: a\nlicense: MIT\ntitle: b\n---\n## A",
                    "---\ndescription: a\nlicense: MIT\ndocs: javascript:x\n---\n## A",
                    "---\ndescription: " + "a" * 161 + "\nlicense: MIT\n---\n## A",
                    "---\ndescription: a\nlicense: MIT\n---\ntext first\n\n## A", "---\ndescription: a\nlicense: MIT\n---\n"):
            with self.assertRaises(story.PageError, msg=bad):
                self.page("", bad)

    def test_the_layout_follows_the_text(self):
        two = "### A\n\n```\n{}\n```\n\n### B\n\ntext\n\n---\n\nafter"
        self.assertRegex(self.html(two.format("x")), r'(?s)class="steps".*<p>text</p></div>\n</div>\n<p>after</p>')
        self.assertNotIn("steps", self.html(two.format("x" * 51)))
        self.assertNotIn("steps", self.html("### A\n\ntext"))
        self.assertIn('class="gains"', self.html("- **A.** a\n- **B.** b"))
        self.assertIn('<ul class="facts">\n<li>**A'.replace("**A", "<b>A"), self.html("- **A.** a\n- b"))
        self.assertIn("<li>a\nb</li>", self.html("1. a\n   b\n2. c"))

    def test_pictures(self):
        self.put("images/tall.png", png(300, 400))
        self.put("images/wide.png", png(400, 300))
        tall = self.page('text\n\n![A "x"](images/tall.png "Caption")')
        self.assertRegex(tall.sections[0][1], r'(?s)class="shot".*alt="A &quot;x&quot;".*Caption')
        self.assertEqual(len(tall.images), 1)
        self.assertNotIn("shot", self.html("![A](images/wide.png)"))
        self.put("images/wide.png", b"GIF89a" + b"0" * 30)
        with self.assertRaises(story.PageError):
            self.page("![A](images/wide.png)")
        self.put("images/card.png", png(100, 100))
        with self.assertRaises(story.PageError):
            story.card(self.folder)

    def test_nightly_comes_before_good_to_know(self):
        page = self.page("a\n\n## Good to know\n\nb")
        self.put("nightly.md", "### New\n\nc")
        page = story.together(page, story.Story(self.folder, "nightly.md", build.code), "v0.3.0")
        self.assertRegex(page, r"(?s)One.*New in nightly.*Version 0\.3\.0 does not have this.*Good to know")
        self.put("nightly.md", "\n")
        empty = story.Story(self.folder, "nightly.md", build.code)
        self.assertNotIn("nightly", story.together(self.page("a"), empty, "v0.3.0"))
        self.put("nightly.md", "## No\n\nc")
        with self.assertRaises(story.PageError):
            story.Story(self.folder, "nightly.md", build.code)

    def test_the_preview(self):
        self.page("Hello")
        with tempfile.TemporaryDirectory() as out, contextlib.redirect_stdout(None):
            check.preview(self.folder, out, "tresor")
            with open(os.path.join(out, "tresor", "index.html"), encoding="utf-8") as f:
                self.assertIn("Hello", f.read())
            self.assertEqual(build.release(extension(CATALOG, "emeans")), None)
            self.put("nightly.md", "Something new")
            check.preview(self.folder, out, "emeans")
            with open(os.path.join(out, "emeans", "index.html"), encoding="utf-8") as f:
                self.assertRegex(f.read(), "(?s)New in nightly.*Something new")
            check.preview(self.folder, out, "xmla")  # it cannot be installed yet


class Versions(unittest.TestCase):
    """Which text is shown: files stands for the repository, {(commit, name): content}."""

    def choose(self, files, stable=("v2", "v1"), nightly="n", repositories=True, day="2026-12-29", name="tresor"):
        def fetch(url, method="GET", limit=None):
            commit, _, _, path = url.split("/", 6)[5].partition("/")[0], 0, 0, url.split("docs/extension-page/")[1]
            content = files.get((commit, path))
            return content.encode() if isinstance(content, str) else content
        old, collect.fetch = collect.fetch, fetch
        try:
            with tempfile.TemporaryDirectory() as out:
                problems = []
                found = collect.texts_of(
                    {"name": name, "repo": "hugr-lab/x"}, [{"version": v, "commit": v, "date": "2026-12-28"} for v in stable],
                    [{"version": nightly, "commit": nightly, "date": day}] if nightly else [], out, repositories, problems)
                return found.get("description"), os.path.isfile(os.path.join(out, "nightly", "nightly.md")), len(problems)
        finally:
            collect.fetch = old

    def test_the_text_of_the_release(self):
        new, old = PAGE.replace("What it does.", "new") + "a", PAGE.replace("What it does.", "old") + "a"
        files = {("v2", "page.md"): new, ("v1", "page.md"): old, ("n", "page.md"): "x", ("n", "nightly.md"): "news"}
        self.assertEqual(self.choose(files), ("new", True, 0))
        self.assertEqual(self.choose(files, day="2026-12-27"), ("new", False, 0))  # the release is newer
        self.assertEqual(self.choose({**files, ("v2", "page.md"): "<script>"}), ("old", True, 1))
        self.assertEqual(self.choose({**files, ("v2", "page.md"): b"\xff"}), ("old", True, 1))
        self.assertEqual(self.choose({**files, ("n", "nightly.md"): "<script>"}), ("new", False, 1))
        self.assertEqual(self.choose(files, stable=("v3-rc1", "v1")), ("old", True, 0))

    def test_without_a_release_nightly_has_the_page(self):
        files = {("n", "page.md"): PAGE + "a", ("n", "nightly.md"): "news"}
        self.assertEqual(self.choose(files, stable=()), ("What it does.", False, 0))
        self.assertEqual(self.choose(files, stable=("v1-rc1",)), ("What it does.", False, 0))

    def test_our_own_text_until_the_repository_has_one(self):
        ours = story.Story(os.path.join(HERE, "pages", "mssql"), "page.md", str).fields["description"]
        files = {("n", "page.md"): PAGE + "a"}
        self.assertEqual(self.choose({}, name="mssql"), (ours, True, 0))
        self.assertEqual(self.choose(files, name="mssql"), (ours, False, 0))  # nightly.md is theirs from now on
        self.assertEqual(self.choose({("v2", "page.md"): PAGE + "a", **files}, name="mssql", repositories=False),
                         (ours, True, 0))
        self.assertEqual(self.choose({}, name="no_page"), (None, False, 0))


if __name__ == "__main__":
    unittest.main()
