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


def release(tag, draft=False, prerelease=False):
    return {"tag_name": tag, "draft": draft, "prerelease": prerelease}


class Select(unittest.TestCase):
    def test_the_newest_run_of_main(self):
        run, ref = publish.select(SOURCE, "nightly", api([RUN, {**RUN, "id": 2, "run_number": 2}]))
        self.assertEqual((run["id"], ref), (2, "main"))

    def test_only_our_own_finished_push_builds(self):
        for change in ({"event": "pull_request"}, {"conclusion": "failure"}, {"status": "in_progress"},
                       {"head_repository": {"full_name": "someone/demo"}}, {"head_repository": None},
                       {"path": ".github/workflows/other.yml"}, {"head_branch": "feature"}):
            with self.assertRaises(publish.Refused, msg=change):
                publish.select(SOURCE, "nightly", api([{**RUN, **change}]))

    def test_stable_takes_the_highest_release(self):
        releases = [release("v0.9.0"), release("v0.10.0"), release("v0.11.0", draft=True),
                    release("v0.12.0", prerelease=True), release("v1.0.0-rc1")]
        _, ref = publish.select(SOURCE, "stable", api([{**RUN, "head_branch": "v0.10.0"}], releases))
        self.assertEqual(ref, "v0.10.0")

    def test_stable_wants_the_commit_the_tag_names(self):
        moved = {**RUN, "head_branch": "v0.1.0", "head_sha": "f" * 40}
        with self.assertRaises(publish.Refused):
            publish.select(SOURCE, "stable", api([moved], [release("v0.1.0")]))

    def test_releases_may_have_a_workflow_of_their_own(self):
        source = {**SOURCE, "release_workflow": "release.yml"}
        built = {**RUN, "head_branch": "v0.1.0", "path": ".github/workflows/release.yml"}
        self.assertEqual(publish.select(source, "stable", api([built], [release("v0.1.0")]))[1], "v0.1.0")
        with self.assertRaises(publish.Refused):
            publish.select(source, "nightly", api([{**built, "head_branch": "main"}]))

    def test_no_release_is_not_an_error(self):
        self.assertIsNone(publish.select(SOURCE, "stable", api([])))


class Check(unittest.TestCase):
    def check(self, data, ref="main"):
        version = publish.check(data, "linux_amd64", "v2.0.1")
        publish.belongs(version, ref, COMMIT)
        return version

    def test_what_belongs(self):
        self.assertEqual(self.check(extension()), "0123456789")
        self.assertEqual(self.check(extension("v0.1.0"), "v0.1.0"), "v0.1.0")

    def test_what_does_not(self):
        for data, ref in ((extension(platform="osx_arm64"), "main"), (extension(duckdb="v2.0.0"), "main"),
                          (extension("fedcba9876"), "main"), (extension("v0.1.0"), "main"), (extension(""), "main"),
                          (extension("v0.1.1"), "v0.1.0"), (extension("../../x"), "../../x"),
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
            build = publish.fetch(SOURCE, "nightly", "v2.0.1", out, published)
            self.assertEqual(os.path.isfile(os.path.join(out, "demo", "build.json")), build is not None)
            return build

    def test_main_names_its_commit_or_the_tag_of_it(self):
        self.assertEqual(self.fetch("0123456789")["ref"], "main")
        self.assertEqual(self.fetch("v0.1.0")["ref"], "v0.1.0")
        with self.assertRaises(publish.Refused):
            self.fetch("v0.1.0", tag_commit="f" * 40)

    def test_only_what_is_new(self):
        for run, duckdb, new in ((5, "v2.0.1", False), (6, "v2.0.1", False), (5, "v2.0.0", True), (4, "v2.0.1", True)):
            build = self.fetch("0123456789", published=[{"run": run, "duckdb": duckdb}])
            self.assertEqual(build is not None, new, (run, duckdb))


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
                      "platforms": ["linux_amd64"]}
        publish.write(self.path("builds", "demo", "linux_amd64.duckdb_extension"), extension())

    def sign(self, build):
        publish.write(self.path("builds", "demo", "build.json"), json.dumps(build).encode())
        publish.cmd_sign(types.SimpleNamespace(builds=self.path("builds"), channel="nightly", key=self.path("key"),
                                               out=self.path("site")))

    def verify(self, key="key.pub"):
        publish.cmd_verify(types.SimpleNamespace(folder=self.path("site"), channel="nightly", key=self.path(key)))

    def test_both_places_are_signed(self):
        self.sign(self.build)
        self.verify()
        for place in ("v2.0.1/linux_amd64", "demo/0123456789/v2.0.1/linux_amd64"):
            self.assertTrue(os.path.isfile(self.path("site", "nightly", place, "demo.duckdb_extension.gz")))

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
