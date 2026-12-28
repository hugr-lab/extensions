#!/usr/bin/env python3
"""Tests of publish.py without network: python3 publish/test_publish.py"""
import copy
import io
import json
import os
import subprocess
import sys
import tempfile
import types
import unittest
import unittest.mock
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import publish  # noqa: E402

SOURCE = {"name": "demo", "repo": "hugr-lab/demo", "workflow": "distribution.yml"}
COMMIT = "0123456789" * 4
RUN = {"id": 1, "run_number": 1, "event": "push", "status": "completed", "conclusion": "success",
       "repository": {"full_name": "hugr-lab/demo"}, "head_repository": {"full_name": "hugr-lab/demo"},
       "path": ".github/workflows/distribution.yml", "head_branch": "main", "head_sha": COMMIT}


def extension(version="0123456789", platform="linux_amd64", duckdb="v2.0.1", size=3 << 20):
    fields = [f.encode().ljust(32, b"\0") for f in ("4", platform, duckdb, version, "CPP", "", "", "")]
    return b"x" * size + b"".join(reversed(fields)) + b"\0" * 256


def archive(names):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        for name in names:
            z.writestr(name, b"data")
    return out.getvalue()


def api(runs, releases=()):
    def answer(path):
        if "/releases" in path:
            return json.dumps(releases)
        return json.dumps({"sha": COMMIT} if "/commits/" in path else {"workflow_runs": runs})
    return answer


def release(tag, draft=False, prerelease=False, day=1):
    return {"tag_name": tag, "draft": draft, "prerelease": prerelease, "published_at": f"2026-12-{day:02}T00:00:00Z"}


class Select(unittest.TestCase):
    def refs(self, *releases):
        return publish.refs(SOURCE, "stable", api([], releases))

    def test_the_newest_run_of_main(self):
        self.assertEqual(publish.refs(SOURCE, "nightly", None), {"main": True})
        run = publish.select(SOURCE, "nightly", "main", api([RUN, {**RUN, "id": 2, "run_number": 2}]))
        self.assertEqual(run["id"], 2)

    def test_only_our_own_finished_push_builds(self):
        for change in ({"event": "pull_request"}, {"conclusion": "failure"}, {"status": "in_progress"},
                       {"head_repository": {"full_name": "someone/demo"}}, {"head_repository": None},
                       {"path": ".github/workflows/other.yml"}, {"head_branch": "feature"}):
            with self.assertRaises(publish.Refused, msg=change):
                publish.select(SOURCE, "nightly", "main", api([{**RUN, **change}]))

    def test_every_release_and_only_the_highest_has_to_work(self):
        self.assertEqual(self.refs(release("v0.9.0"), release("v0.10.0"), release("v0.11.0", draft=True),
                                   release("v0.12.0", prerelease=True), release("latest")),
                         {"v0.10.0": True, "v0.9.0": False})
        self.assertEqual(self.refs(), {})

    def test_releases_before_the_first_one_to_publish(self):
        listed = api([], [release("v0.1.1"), release("v0.2.0-rc1", prerelease=True)])
        self.assertEqual(publish.refs({**SOURCE, "first": "v0.2.0"}, "stable", listed), {"v0.2.0-rc1": True})
        self.assertEqual(publish.refs({**SOURCE, "first": "v0.2.1"}, "stable", listed), {})

    def test_the_candidates_of_later_versions(self):
        nine, ten = release("v0.4.0-rc9", prerelease=True, day=2), release("v0.4.0-rc10", prerelease=True, day=3)
        self.assertEqual(self.refs(ten, release("v0.3.0"), nine),
                         {"v0.3.0": True, "v0.4.0-rc10": True, "v0.4.0-rc9": False})
        self.assertEqual(self.refs(ten, nine), {"v0.4.0-rc10": True, "v0.4.0-rc9": False})
        self.assertEqual(self.refs(ten, nine, release("v0.4.0", day=4)), {"v0.4.0": True})

    def test_the_commit_the_tag_names(self):
        built = {**RUN, "head_branch": "v0.1.0"}
        self.assertEqual(publish.select(SOURCE, "stable", "v0.1.0", api([built]))["id"], 1)
        with self.assertRaises(publish.Refused):
            publish.select(SOURCE, "stable", "v0.1.0", api([{**built, "head_sha": "f" * 40}]))

    def test_releases_may_have_a_workflow_of_their_own(self):
        source = {**SOURCE, "release_workflow": "release.yml"}
        built = {**RUN, "head_branch": "v0.1.0", "path": ".github/workflows/release.yml"}
        self.assertEqual(publish.select(source, "stable", "v0.1.0", api([built]))["id"], 1)
        with self.assertRaises(publish.Refused):
            publish.select(source, "nightly", "main", api([{**built, "head_branch": "main"}]))


class Check(unittest.TestCase):
    def check(self, data, ref="main"):
        version = publish.check(data, "linux_amd64", "v2.0.1")
        publish.belongs(version, ref, COMMIT)
        return version

    def test_what_belongs(self):
        self.assertEqual(self.check(extension()), "0123456789")
        self.assertEqual(self.check(extension("v0.1.0"), "v0.1.0"), "v0.1.0")
        self.assertEqual(self.check(extension("v0.1.0-rc1"), "v0.1.0-rc1"), "v0.1.0-rc1")

    def test_what_does_not(self):
        for data, ref in ((extension(platform="osx_arm64"), "main"), (extension(duckdb="v2.0.0"), "main"),
                          (extension("fedcba9876"), "main"), (extension("v0.1.0"), "main"), (extension(""), "main"),
                          (extension("v0.1.1"), "v0.1.0"), (extension("v0.1.0"), "v0.1.0-rc1"),
                          (extension("v0.1.0-../x"), "v0.1.0-../x"), (extension("../../x"), "../../x"),
                          (b"x" * 2000, "main"), (b"", "main")):
            with self.assertRaises(publish.Refused):
                self.check(data, ref)

    def test_all_files_of_a_run_or_none(self):
        def listed(platform, duckdb="v2.0.1", expired=False):
            return {"name": f"demo-{duckdb}-extension-{platform}", "id": 7, "expired": expired}
        good = [listed("linux_amd64"), listed("wasm_eh", expired=True), listed("osx_arm64", "v2.0.0")]
        self.assertEqual(publish.native(good, "demo", "v2.0.1"), {"linux_amd64": 7})
        for bad in ([], [listed("wasm_eh")], [listed("linux_amd64"), listed("osx_arm64", expired=True)]):
            with self.assertRaises(publish.Refused):
                publish.native(bad, "demo", "v2.0.1")

    def test_an_artifact_holds_the_extension_alone(self):
        self.assertEqual(publish.binary(archive(["demo.duckdb_extension"]), "demo"), b"data")
        for names in ([], ["other.duckdb_extension"], ["../demo.duckdb_extension"],
                      ["demo.duckdb_extension", "more"]):
            with self.assertRaises(publish.Refused):
                publish.binary(archive(names), "demo")


class Fetch(unittest.TestCase):
    def fetch(self, version, tag_commit=COMMIT, published=()):
        def gh(path):
            if path.endswith("/zip"):
                out = io.BytesIO()
                with zipfile.ZipFile(out, "w") as z:
                    z.writestr("demo.duckdb_extension", extension(version, size=2000))
                return out.getvalue()
            if "/artifacts" in path:
                return json.dumps({"artifacts": [{"name": "demo-v2.0.1-extension-linux_amd64", "id": 7,
                                                  "expired": False}]})
            return json.dumps({"sha": tag_commit} if "/commits/" in path else {"workflow_runs": [{
                **RUN, "id": 5, "created_at": "2026-12-28T10:00:00Z"}]})
        with tempfile.TemporaryDirectory() as out, unittest.mock.patch.object(publish, "gh", gh), \
                unittest.mock.patch.object(publish.select, "__defaults__", (gh,)), \
                unittest.mock.patch.object(publish.tagged, "__defaults__", (gh,)):
            build = publish.fetch(SOURCE, "nightly", "main", "v2.0.1", out, published)
            self.assertEqual(os.path.isdir(os.path.join(out, "demo", "main")), build is not None)
            return build

    def test_main_names_its_commit_or_the_tag_of_it(self):
        self.assertEqual(self.fetch("0123456789")["ref"], "main")
        self.assertEqual(self.fetch("v0.1.0")["ref"], "v0.1.0")
        with self.assertRaises(publish.Refused):
            self.fetch("v0.1.0", tag_commit="f" * 40)

    def test_only_what_is_new(self):
        for run, duckdb, new in ((5, "v2.0.1", False), (6, "v2.0.1", False), (5, "v2.0.0", True), (4, "v2.0.1", True)):
            build = self.fetch("0123456789", published=[{"run": run, "duckdb": duckdb, "version": "c"}])
            self.assertEqual(build is not None, new, (run, duckdb))


class Rebuild(unittest.TestCase):
    source = {**SOURCE, "rebuild": {"v0.3.0": COMMIT}}
    found = {"id": 9, "run_number": 3, "event": "workflow_dispatch", "conclusion": "success", "head_branch": "main",
           "head_sha": "e" * 40, "path": ".github/workflows/rebuild.yml", "display_title": "Rebuild demo v0.3.0"}

    def test_a_listed_release_comes_from_the_rebuild(self):
        got = publish.select(self.source, "stable", "v0.3.0", api([{**self.found, "id": 8, "run_number": 2}, self.found]))
        self.assertEqual((got["id"], got["commit"], got["builder"]), (9, COMMIT, "hugr-lab/extensions"))

    def test_only_a_finished_rebuild_of_that_release(self):
        for change in ({"display_title": "Rebuild demo v0.3.1"}, {"display_title": "Rebuild other v0.3.0"},
                       {"head_branch": "feature"}, {"event": "push"}, {"conclusion": "failure"},
                       {"path": ".github/workflows/site.yml"}):
            with self.assertRaises(publish.Refused, msg=change):
                publish.select(self.source, "stable", "v0.3.0", api([{**self.found, **change}]))

    def test_a_tag_on_another_commit_is_refused(self):
        with self.assertRaisesRegex(publish.Refused, "not the commit"):
            publish.select({**SOURCE, "rebuild": {"v0.3.0": "f" * 40}}, "stable", "v0.3.0", api([self.found]))

    def test_an_extension_without_a_workflow_has_no_nightly(self):
        source = {"name": "demo", "repo": "hugr-lab/demo"}
        self.assertEqual(publish.refs(source, "nightly"), {})
        with self.assertRaisesRegex(publish.Refused, "no workflow"):
            publish.select(source, "stable", "v0.4.0", api([RUN]))
        self.assertEqual(publish.refs({**source, "release_workflow": "distribution.yml"}, "nightly"), {})


class Leads(unittest.TestCase):
    def leads(self, version, *others, channel="stable"):
        builds = [{"version": v, "duckdb": "v2.0.1"} for v in (version, *others)]
        return publish.leads(channel, builds[0], builds[1:])

    def test_the_highest_release_is_the_current_one(self):
        self.assertTrue(self.leads("v0.10.0", "v0.9.0", "v0.11.0-rc1"))
        self.assertFalse(self.leads("v0.9.1", "v0.10.0", "v0.9.0"))
        self.assertFalse(self.leads("v0.11.0-rc1"))
        self.assertTrue(self.leads("0123456789", "abcdef0123", channel="nightly"))
        other = [{"version": "v0.10.0", "duckdb": "v2.0.0"}]
        self.assertTrue(publish.leads("stable", {"version": "v0.9.0", "duckdb": "v2.0.1"}, other))


class FetchCommand(unittest.TestCase):
    def run_fetch(self, releases, broken=(), published=()):
        """Runs `fetch` on a source with these releases; returns {version: current} and whether it failed."""
        def fetch(source, channel, ref, duckdb, out, there):
            if ref in broken:
                raise publish.Refused("no finished build")
            if any(b["version"] == ref and b["duckdb"] == duckdb for b in there):
                return None
            return {"name": "demo", "version": ref, "duckdb": duckdb, "platforms": ["linux_amd64"]}
        with tempfile.TemporaryDirectory() as tmp:
            publish.write(os.path.join(tmp, "sources.json"),
                          json.dumps({"duckdb": "v2.0.1", "extensions": [SOURCE]}).encode())
            there = [{"version": v, "duckdb": d} for v, d in published]
            publish.write(os.path.join(tmp, "published"), json.dumps({"extensions": {"demo": there}}).encode())
            args = types.SimpleNamespace(channel="stable", only=None, out=os.path.join(tmp, "out"),
                                         published=os.path.join(tmp, "published"))
            with unittest.mock.patch.multiple(publish, HERE=tmp, fetch=fetch), \
                    unittest.mock.patch.object(publish.refs, "__defaults__", (api([], list(map(release, releases))),)):
                failed = publish.cmd_fetch(args)
            return {b["version"]: b["current"] for b in publish.built(args.out).values()}, failed

    def test_two_releases_at_once(self):
        self.assertEqual(self.run_fetch(["v0.6.22", "v0.6.23"]), ({"v0.6.22": False, "v0.6.23": True}, False))

    def test_a_fix_of_an_earlier_version(self):
        self.assertEqual(self.run_fetch(["v0.7.0", "v0.6.23"], published=[("v0.7.0", "v2.0.1")]),
                         ({"v0.6.23": False}, False))

    def test_only_the_highest_release_fails_the_run(self):
        self.assertEqual(self.run_fetch(["v0.6.22", "v0.6.23"], ["v0.6.22"]), ({"v0.6.23": True}, False))
        self.assertEqual(self.run_fetch(["v0.6.22", "v0.6.23"], ["v0.6.23"]), ({"v0.6.22": True}, True))

    def test_another_duckdb_asks_for_the_highest_release_only(self):
        before = [("v0.6.22", "v2.0.0"), ("v0.6.23", "v2.0.0")]
        self.assertEqual(self.run_fetch(["v0.6.22", "v0.6.23"], published=before), ({"v0.6.23": True}, False))


class SignAndVerify(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = lambda *parts: os.path.join(tmp.name, *parts)
        for key in ("key", "other"):
            subprocess.run(["openssl", "genpkey", "-algorithm", "RSA", "-pkeyopt", "rsa_keygen_bits:2048",
                            "-out", self.path(key)], check=True, capture_output=True)
            subprocess.run(["openssl", "pkey", "-in", self.path(key), "-pubout", "-out", self.path(key + ".pub")],
                           check=True, capture_output=True)
        self.build = {"name": "demo", "version": "0123456789", "ref": "main", "commit": COMMIT, "duckdb": "v2.0.1",
                      "platforms": ["linux_amd64"], "current": True}
        publish.write(self.path("builds", "demo", "ref", "linux_amd64.duckdb_extension"), extension())

    def sign(self, build, channel="nightly"):
        publish.write(self.path("builds", "demo", "ref", "build.json"), json.dumps(build).encode())
        publish.cmd_sign(types.SimpleNamespace(builds=self.path("builds"), channel=channel, key=self.path("key"),
                                               out=self.path("site")))

    def verify(self, key="key.pub", channel="nightly"):
        publish.cmd_verify(types.SimpleNamespace(folder=self.path("site"), channel=channel, key=self.path(key)))

    def test_both_places_are_signed(self):
        self.sign(self.build)
        self.verify()
        for place in ("v2.0.1/linux_amd64", "demo/0123456789/v2.0.1/linux_amd64"):
            self.assertTrue(os.path.isfile(self.path("site", "nightly", place, "demo.duckdb_extension.gz")))

    def test_a_candidate_is_no_current_build_in_stable(self):
        rc = {**self.build, "version": "v0.1.0-rc1", "ref": "v0.1.0-rc1"}
        publish.write(self.path("builds", "demo", "ref", "linux_amd64.duckdb_extension"), extension("v0.1.0-rc1"))
        self.sign({**rc, "current": False}, "stable")
        self.assertEqual(os.listdir(self.path("site", "stable")), ["demo"])
        self.verify(channel="stable")
        self.sign({**rc, "current": True}, "stable")
        with self.assertRaises(publish.Refused):
            self.verify(channel="stable")

    def test_another_key_does_not_verify(self):
        self.sign(self.build)
        with self.assertRaises(publish.Refused):
            self.verify("other.pub")

    def test_a_file_in_another_place_does_not_verify(self):
        self.sign(self.build)
        os.rename(self.path("site", "nightly", "v2.0.1", "linux_amd64"),
                  self.path("site", "nightly", "v2.0.1", "linux_arm64"))
        with self.assertRaises(publish.Refused):
            self.verify()

    def test_signing_checks_the_build_again(self):
        for change in ({"version": "0123456"}, {"name": "other"}, {"commit": "f" * 40}, {"duckdb": "v2.0.0"}):
            with self.assertRaises(publish.Refused, msg=change):
                self.sign({**copy.deepcopy(self.build), **change})


if __name__ == "__main__":
    unittest.main()
