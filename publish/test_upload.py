#!/usr/bin/env python3
"""Tests of upload.py against a bucket in memory: python3 publish/test_upload.py"""
import gzip
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import publish  # noqa: E402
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

    def build(self, run, version=None, content=None, level=6):
        build = {"name": "demo", "version": version or f"{run:010x}", "duckdb": "v2.0.1", "date": "2026-12-28",
                 "run": run, "commit": "c", "ref": "main", "platforms": ["linux_amd64", "osx_arm64"]}
        for channel in ("nightly", "stable"):
            for platform in build["platforms"]:
                for place in publish.places(build, platform, channel):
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
        rc = self.build(3, "v0.4.0-rc1")
        self.upload(self.build(1, "v0.3.0"), rc, channel="stable")
        self.assertEqual((self.current("stable")[:6], self.index()), ("v0.3.0", ["v0.4.0-rc1", "v0.3.0"]))
        self.upload(self.build(2, "v0.3.1"), channel="stable")
        self.assertEqual((self.current("stable")[:6], self.index()), ("v0.3.1", ["v0.4.0-rc1", "v0.3.1", "v0.3.0"]))

    def test_a_candidate_alone_has_no_current_build(self):
        self.upload(self.build(1, "v0.4.0-rc1"), channel="stable")
        self.assertFalse([key for key in self.bucket.files if key.startswith("stable/v2.0.1/")])

    def test_nightly_keeps_thirty_and_stable_all(self):
        for channel in ("nightly", "stable"):
            self.bucket = Memory()
            for run in range(1, 33):
                self.upload(self.build(run), channel=channel)
            kept = {k.split("/")[2] for k in self.bucket.files if "/demo/" in k}
            self.assertEqual(len(kept), 30 if channel == "nightly" else 32)
            self.assertEqual(sorted(kept, reverse=True), self.index())
            self.assertEqual(self.current(channel), f"{32:010x}")

    def test_the_keys_are_two(self):
        publish.write(os.path.join(self.tmp, "keys", "nightly", "spare.pem"), PEM.format("current").encode())
        with self.assertRaises(publish.Refused):
            self.upload(self.build(1))
        self.assertEqual(self.bucket.files, {})


if __name__ == "__main__":
    unittest.main()
