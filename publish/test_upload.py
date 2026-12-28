#!/usr/bin/env python3
"""Tests of upload.py against a bucket in memory: python3 publish/test_upload.py"""
import argparse
import gzip
import json
import os
import subprocess
import sys
import tempfile
import unittest
import urllib.error
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import publish  # noqa: E402
import test_publish  # noqa: E402
import upload  # noqa: E402

PEM = "-----BEGIN PUBLIC KEY-----\n{}\n-----END PUBLIC KEY-----\n"


class Memory:
    def __init__(self):
        self.files, self.cache, self.log, self.broken = {}, {}, [], None

    def get(self, key):
        return self.files.get(key)

    def put(self, key, content, cache, new=False):
        if key == self.broken:
            raise publish.Refused("the network went away")
        if new and key in self.files:
            return False
        self.files[key], self.cache[key] = content, cache
        self.log.append(key)
        return True

    def keys(self, prefix):
        return [key for key in self.files if key.startswith(prefix)]

    def delete(self, key):
        del self.files[key]


class Upload(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp, self.bucket = tmp.name, Memory()
        for channel in ("nightly", "stable"):
            for name in ("current", "spare"):
                publish.write(os.path.join(self.tmp, "keys", channel, name + ".pem"), PEM.format(name).encode())

    def build(self, run, version=None, content=None, level=6, current=True):
        build = {"name": "demo", "version": version or f"{run:010x}", "duckdb": "v2.0.1", "date": "2026-12-28",
                 "run": run, "commit": "c", "ref": "main", "platforms": ["linux_amd64", "osx_arm64"],
                 "current": current}
        for channel in ("nightly", "stable"):
            for platform in build["platforms"]:
                for place in publish.places(build, platform):
                    packed = gzip.compress((content or build["version"]).encode() * 99, level, mtime=0)
                    publish.write(os.path.join(self.tmp, "site", channel, place), packed)
        return build

    def upload(self, *builds, channel="nightly"):
        return upload.upload(self.bucket, channel, os.path.join(self.tmp, "site"), builds,
                             os.path.join(self.tmp, "keys"), "2026-12-28")

    def index(self):
        return [b["version"] for b in json.loads(self.bucket.files["index.json"])["extensions"]["demo"]]

    def current(self, channel="nightly"):
        packed = self.bucket.files[f"{channel}/v2.0.1/linux_amd64/demo.duckdb_extension.gz"]
        return gzip.decompress(packed).decode()[:10]

    def test_the_order_and_the_caching(self):
        build = self.build(1)
        self.upload(build)
        kinds = ["index" if k == "index.json" else "key" if ".well-known" in k else
                 "version" if "/demo/" in k else "current" for k in self.bucket.log]
        self.assertEqual(kinds, ["key"] * 2 + ["version"] * 2 + ["current"] * 2 + ["index"])
        for key, cache in self.bucket.cache.items():
            self.assertEqual("immutable" in cache, "/demo/" in key, key)

    def test_again_changes_nothing(self):
        build = self.build(1)
        self.upload(build)
        self.bucket.log.clear()
        self.assertEqual(self.upload(build), [])
        self.assertEqual(self.bucket.log, [])

    def test_a_broken_upload_is_finished_by_the_next(self):
        build = self.build(1)
        self.bucket.broken = "nightly/v2.0.1/osx_arm64/demo.duckdb_extension.gz"
        with self.assertRaises(publish.Refused):
            self.upload(build)
        self.assertNotIn("index.json", self.bucket.files)
        self.bucket.broken = None
        self.build(1, level=1)  # packed by another zlib
        self.upload(build)
        self.assertEqual(self.index(), [build["version"]])

    def test_a_version_never_changes(self):
        self.upload(self.build(1, "v0.1.0"), channel="stable")
        del self.bucket.files["index.json"]
        with self.assertRaises(publish.Refused):
            self.upload(self.build(2, "v0.1.0", content="other"), channel="stable")

    def test_an_older_build_does_not_replace_a_newer_one(self):
        self.upload(self.build(5))
        self.assertEqual(self.upload(self.build(4)), [])
        self.assertEqual(self.current(), f"{5:010x}")

    def test_a_candidate_leaves_the_current_release(self):
        rc = self.build(3, "v0.4.0-rc1", current=False)
        self.upload(self.build(1, "v0.3.0"), rc, channel="stable")
        self.assertEqual((self.current("stable")[:6], self.index()), ("v0.3.0", ["v0.4.0-rc1", "v0.3.0"]))
        self.upload(self.build(2, "v0.3.1"), channel="stable")
        self.assertEqual((self.current("stable")[:6], self.index()), ("v0.3.1", ["v0.4.0-rc1", "v0.3.1", "v0.3.0"]))

    def test_a_candidate_alone_has_no_current_build(self):
        self.upload(self.build(1, "v0.4.0-rc1", current=False), channel="stable")
        self.assertFalse([key for key in self.bucket.files if key.startswith("stable/v2.0.1/")])

    def test_nightly_keeps_thirty_and_stable_all(self):
        for channel in ("nightly", "stable"):
            self.bucket = Memory()
            for run in range(1, 33):
                self.upload(self.build(run, channel == "stable" and f"v0.0.{run}"), channel=channel)
            kept = {k.split("/")[2] for k in self.bucket.files if "/demo/" in k}
            self.assertEqual(len(kept), 30 if channel == "nightly" else 32)
            self.assertEqual(kept, set(self.index()))
            self.assertEqual(self.current(channel)[:6], self.index()[0][:6])
            self.assertIn(self.index()[0], (f"{32:010x}", "v0.0.32"))

    def test_a_fix_of_an_earlier_version_leaves_the_current_release(self):
        self.upload(self.build(1, "v0.7.0"), channel="stable")
        fix = self.build(2, "v0.6.23")
        with self.assertRaises(publish.Refused):
            self.upload(fix, channel="stable")
        self.upload({**fix, "current": False}, channel="stable")
        self.assertEqual((self.current("stable")[:6], self.index()), ("v0.7.0", ["v0.7.0", "v0.6.23"]))

    def test_the_list_of_keys_changes_by_signing_again_only(self):
        self.upload(self.build(1))
        publish.write(os.path.join(self.tmp, "keys", "nightly", "spare.pem"), PEM.format("new").encode())
        with self.assertRaises(publish.Refused):
            self.upload(self.build(2))

    def test_the_keys_are_two(self):
        publish.write(os.path.join(self.tmp, "keys", "nightly", "spare.pem"), PEM.format("current").encode())
        with self.assertRaises(publish.Refused):
            self.upload(self.build(1))
        self.assertEqual(self.bucket.files, {})


class SignAgain(unittest.TestCase):
    """One key leaked: `old` retires, the spare takes over and `new` becomes the spare."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp, self.bucket, self.cached = tmp.name, Memory(), {}
        for key in ("old", "spare", "new"):
            subprocess.run(["openssl", "genpkey", "-algorithm", "RSA", "-pkeyopt", "rsa_keygen_bits:2048",
                            "-out", self.path(key)], check=True, capture_output=True)
            subprocess.run(["openssl", "pkey", "-in", self.path(key), "-pubout", "-out", self.path(key + ".pub")],
                           check=True, capture_output=True)
        self.places = ["stable/v2.0.1/linux_amd64/demo.duckdb_extension.gz",
                       "stable/demo/v0.2.0/v2.0.1/linux_amd64/demo.duckdb_extension.gz",
                       "stable/demo/v0.1.0/v2.0.1/linux_amd64/demo.duckdb_extension.gz"]
        for place, version in zip(self.places, ("v0.2.0", "v0.2.0", "v0.1.0")):
            data = publish.signed(test_publish.extension(version, size=2000), self.path("old"))
            self.bucket.files[place] = gzip.compress(data, mtime=0)
        self.pems(current="old", spare="spare")
        for key, content in upload.documents("stable", self.path("keys")).items():
            self.bucket.files[key] = content
        self.before = dict(self.bucket.files)
        self.pems(retired="old", current="spare", spare="new")

    def path(self, *parts):
        return os.path.join(self.tmp, *parts)

    def pems(self, **pems):
        for name, key in pems.items():
            publish.write(self.path("keys", "stable", name + ".pem"), publish.read(self.path(key + ".pub")))

    def resign(self, key="spare"):
        upload.resign(self.bucket, "stable", self.path(key), self.path("keys"),
                      lambda place: self.cached.get(place) or self.bucket.files[place])

    def signed_by(self, key):
        return all(publish.verifies(gzip.decompress(self.bucket.files[place]), self.path(key + ".pub"))
                   for place in self.places)

    def trusted(self):
        listed = json.loads(self.bucket.files[f"stable/{upload.DOCUMENT}"])["signature_keys"]
        return [key for key in ("old", "spare", "new") if publish.read(self.path(key + ".pub")).decode() in listed]

    def test_files_first_then_the_keys(self):
        self.resign()
        self.assertTrue(self.signed_by("spare"))
        self.assertEqual(self.trusted(), ["spare", "new"])
        self.assertEqual(self.bucket.log[-1], f"stable/{upload.DOCUMENT}")
        self.assertEqual([self.bucket.cache[p] for p in self.places], [upload.FRESH, upload.FOREVER, upload.FOREVER])
        self.bucket.log.clear()
        self.resign()
        self.assertFalse([key for key in self.bucket.log if key.endswith(".gz")])

    def test_a_stale_cache_keeps_the_old_list(self):
        self.cached = {self.places[1]: self.before[self.places[1]]}
        with self.assertRaisesRegex(publish.Refused, "purge the cache"):
            self.resign()
        self.assertTrue(self.signed_by("spare"))
        self.assertEqual(self.trusted(), ["old", "spare"])
        self.cached = {}
        self.resign()
        self.assertEqual(self.trusted(), ["spare", "new"])

    def test_an_unknown_signature_is_not_signed_again(self):
        data = publish.signed(test_publish.extension("v0.1.0", size=2000), self.path("new"))
        self.bucket.files[self.places[2]] = gzip.compress(data, mtime=0)
        with self.assertRaisesRegex(publish.Refused, "neither"):
            self.resign()
        self.assertEqual(self.bucket.files[self.places[2]], gzip.compress(data, mtime=0))
        self.assertEqual(self.trusted(), ["old", "spare"])

    def test_a_file_in_another_place_is_not_signed_again(self):
        self.bucket.files[self.places[2]] = self.bucket.files[self.places[1]]
        with self.assertRaisesRegex(publish.Refused, "another path"):
            self.resign()

    def test_the_wrong_private_key_changes_nothing(self):
        with self.assertRaises(publish.Refused):
            self.resign("new")
        self.assertEqual(self.bucket.files, self.before)


class Live(unittest.TestCase):
    def live(self, *answers):
        """What the public address answers, one after the other: a status code or a file."""
        clock, answers = [0], list(answers)

        def answer(address, place):
            now = answers.pop(0) if len(answers) > 1 else answers[0]
            if isinstance(now, int):
                raise urllib.error.HTTPError(f"{address}/{place}", now, "", {}, None)
            return now

        def sleep(seconds):
            clock[0] += seconds

        with tempfile.TemporaryDirectory() as folder:
            os.makedirs(os.path.join(folder, "stable"))
            with open(os.path.join(folder, "stable", "a.gz"), "wb") as f:
                f.write(gzip.compress(b"new"))
            with mock.patch.object(upload, "answer", answer), \
                    mock.patch.object(upload.time, "sleep", sleep), \
                    mock.patch.object(upload.time, "monotonic", lambda: clock[0]):
                upload.cmd_live(argparse.Namespace(channel="stable", url=None, folder=folder))
        return clock[0]

    def test_a_remembered_404_is_waited_out(self):
        self.assertEqual(self.live(404, 404, gzip.compress(b"new")), 30)

    def test_a_file_that_stays_away_fails(self):
        with self.assertRaisesRegex(publish.Refused, "stable/a.gz: HTTP 404"):
            self.live(404)

    def test_other_errors_and_other_content_fail_at_once(self):
        with self.assertRaisesRegex(publish.Refused, "HTTP 403"):
            self.live(403, gzip.compress(b"new"))
        with self.assertRaisesRegex(publish.Refused, "another content"):
            self.live(gzip.compress(b"old"), gzip.compress(b"new"))


if __name__ == "__main__":
    unittest.main()
