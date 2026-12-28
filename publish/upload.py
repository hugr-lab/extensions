#!/usr/bin/env python3
"""Uploads what publish.py signed to the bucket of a channel, and checks it from the public address.

  upload.py upload --channel nightly|stable --folder <signed> --builds <builds>
      Needs aws, and R2_BUCKET, AWS_ENDPOINT_URL, AWS_ACCESS_KEY_ID and AWS_SECRET_ACCESS_KEY in the environment.
  upload.py resign --channel nightly|stable --key <private>
      After a key leaked: signs every file of the bucket again with the current key, then changes the list of keys.
      Can be run again at any time. Needs the same environment as upload.
  upload.py live   --channel nightly|stable --folder <signed> [--url <address>]
      Every file of the folder answers at the public address, unchanged. Waits while Cloudflare remembers a 404.

Only resign overwrites a published version. Stable deletes nothing; nightly keeps the last 30 builds."""
import argparse
import concurrent.futures
import datetime
import gzip
import json
import os
import subprocess
import tempfile
import time
import urllib.error
import urllib.request

import publish
from publish import Refused, read

HOSTS = {"stable": "extensions.hugr-lab.com", "nightly": "extensions-nightly.hugr-lab.com"}
KEEP = 30
PATIENCE = 360  # seconds; Cloudflare remembers a 404 for three minutes, and an INSTALL in between starts a new one
FRESH = "no-cache"
FOREVER = "public, max-age=31536000, immutable"
DOCUMENT = ".well-known/duckdb-extension-repo.json"


class Bucket:
    """The few calls to R2 that are needed, over the aws command line."""

    def __init__(self, name):
        self.name = name
        # R2 does not need the checksums that newer versions of aws add to every request.
        self.env = {**os.environ, "AWS_REQUEST_CHECKSUM_CALCULATION": "when_required",
                    "AWS_RESPONSE_CHECKSUM_VALIDATION": "when_required",
                    "AWS_DEFAULT_REGION": os.environ.get("AWS_DEFAULT_REGION", "auto")}

    def call(self, operation, *args):
        return subprocess.run(["aws", "s3api", operation, "--bucket", self.name, *args], env=self.env,
                              capture_output=True, text=True)

    def get(self, key):
        """The content, or None if there is no such key."""
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "content")
            result = self.call("get-object", "--key", key, path)
            if result.returncode == 0:
                return read(path)
        if "NoSuchKey" in result.stderr:
            return None
        raise Refused(f"reading {key}: {result.stderr.strip()}")

    def put(self, key, content, cache, new=False):
        """Writes a key; with new, only if it does not exist. False if it does."""
        kind = "application/json" if key.endswith(".json") else "application/gzip"
        with tempfile.NamedTemporaryFile() as f:
            f.write(content)
            f.flush()
            result = self.call("put-object", "--key", key, "--body", f.name, "--content-type", kind,
                               "--cache-control", cache, *(["--if-none-match", "*"] if new else []))
        if result.returncode and new and "PreconditionFailed" in result.stderr:
            return False
        if result.returncode:
            raise Refused(f"writing {key}: {result.stderr.strip()}")
        return True

    def keys(self, prefix):
        result = self.call("list-objects-v2", "--prefix", prefix, "--query", "Contents[].Key", "--output", "json")
        if result.returncode:
            raise Refused(f"listing {prefix}: {result.stderr.strip()}")
        return json.loads(result.stdout or "null") or []

    def delete(self, key):
        result = self.call("delete-object", "--key", key)
        if result.returncode:
            raise Refused(f"deleting {key}: {result.stderr.strip()}")


def as_json(value):
    return (json.dumps(value, indent=1) + "\n").encode()


def documents(channel, keys):
    """What DuckDB reads to find the repository by its host, and the keys it trusts."""
    pems = [read(os.path.join(keys, channel, name)).decode() for name in ("current.pem", "spare.pem")]
    if pems[0] == pems[1] or any(not pem.startswith("-----BEGIN PUBLIC KEY-----") for pem in pems):
        raise Refused(f"{keys}/{channel} needs two different public keys")
    return {DOCUMENT: as_json({"version": 1, "repository_url": f"https://{HOSTS[channel]}/{channel}"}),
            f"{channel}/{DOCUMENT}": as_json({"version": 1, "signature_keys": pems})}


def newest_first(channel):
    """In stable a fix of an earlier version stays below the later one, and a candidate below its release."""
    if channel == "nightly":
        return lambda build: build["run"]
    return lambda build: (publish.numbers(build["version"]), "-" not in build["version"], build["run"])


def equal(key, a, b):
    """The same file; another zlib may pack the same extension into other bytes."""
    return a == b or (key.endswith(".gz") and gzip.decompress(a) == gzip.decompress(b))


def same(a, b):
    return a["version"] == b["version"] and a["duckdb"] == b["duckdb"]


def upload(bucket, channel, folder, builds, keys, today):
    """Versioned files, then current ones, then the index: a reader never sees a version that is not there yet."""
    for key, content in documents(channel, keys).items():
        there = bucket.get(key)
        if there not in (None, content) and key.startswith(channel):
            raise Refused("the keys have changed: run the workflow Sign again first, see SETUP.md")
        if there != content:
            bucket.put(key, content, FRESH)
    index = json.loads(bucket.get("index.json") or b'{"extensions": {}}')
    fresh = []
    for build in builds:
        known = index["extensions"].get(build["name"], [])
        if any(same(build, other) for other in known):
            print(f"{build['name']}: {build['version']} is already there")
        elif channel == "nightly" and any(build["run"] < other["run"] for other in known):
            print(f"{build['name']}: {build['version']} is older than what is there, left out")
        else:
            if build["current"] and not publish.leads(channel, build, known):
                raise Refused(f"{build['name']}: {build['version']} would replace a later release")
            fresh.append(build)

    def put(task):
        build, place, current = task
        key, content = f"{channel}/{place}", read(os.path.join(folder, channel, place))
        if current:
            bucket.put(key, content, FRESH)
        elif not bucket.put(key, content, FOREVER, new=True) and not equal(key, bucket.get(key), content):
            raise Refused(f"{key} exists with another content")

    with concurrent.futures.ThreadPoolExecutor(4) as pool:
        for current in (False, True):
            list(pool.map(put, [(b, place, current) for b in fresh for platform in b["platforms"]
                                for place in publish.places(b, platform)[current:1 + current]]))
    old = []
    for build in fresh:
        entry = {key: build[key] for key in ("version", "date", "duckdb", "platforms", "commit", "run")}
        entries = [entry] + index["extensions"].get(build["name"], [])
        entries.sort(key=newest_first(channel), reverse=True)
        if channel == "nightly":
            old += [(build["name"], gone) for gone in entries[KEEP:]]
            entries = entries[:KEEP]
        index["extensions"][build["name"]] = entries
        print(f"{build['name']}: published {build['version']}")
    if fresh:
        index = {"channel": channel, "updated": today, "extensions": dict(sorted(index["extensions"].items()))}
        bucket.put("index.json", as_json(index), FRESH)
    for name, gone in old:
        for platform in gone["platforms"]:
            bucket.delete(f"{channel}/{publish.places({**gone, 'name': name, 'current': False}, platform)[0]}")
        print(f"{name}: removed {gone['version']}")
    return fresh


def cmd_upload(args):
    today = datetime.datetime.now(datetime.timezone.utc).date().isoformat()
    keys = os.path.join(publish.HERE, "keys")
    upload(Bucket(os.environ["R2_BUCKET"]), args.channel, args.folder, list(publish.built(args.builds).values()), keys,
           today)


def resign(bucket, channel, key, keys, public):
    """Signs with the current key what the retired one signed. The current key is the former spare, which users trust
    already, so files change first and the list of keys last: nobody meets a signature they cannot verify."""
    current, retired = (os.path.join(keys, channel, name) for name in ("current.pem", "retired.pem"))
    todo = [k for k in bucket.keys(channel + "/") if k.endswith(publish.SUFFIX + ".gz")]

    def one(k):
        packed = bucket.get(k)
        data = gzip.decompress(packed)
        if not publish.located(data, k[len(channel) + 1:], channel):
            return k, "its footer names another path"
        state = "signed before"
        if not publish.verifies(data, current):
            if not os.path.exists(retired) or not publish.verifies(data, retired):
                return k, "signed with neither the current nor the retired key"
            data, state = publish.signed(data, key), "signed"
            if not publish.verifies(data, current):
                raise Refused(f"the private key does not belong to {current}")
            packed = gzip.compress(data, 6, mtime=0)
            bucket.put(k, packed, FRESH if k.count("/") == 3 else FOREVER)  # <channel>/<duckdb>/<platform>/<file>
        return k, state if equal(k, public(k), packed) else "stale"

    with concurrent.futures.ThreadPoolExecutor(6) as pool:
        results = list(pool.map(one, todo))
    count = {state: sum(s == state for _, s in results) for state in ("signed", "signed before", "stale")}
    print(f"{len(results)} files: " + ", ".join(f"{n} {state}" for state, n in count.items()))
    bad = [f"{k}: {state}" for k, state in results if state not in count]
    if bad:
        raise Refused("the list of keys stays as it was\n" + "\n".join(bad))
    if count["stale"]:
        raise Refused(f"the public address still answers with old files: purge the cache of {HOSTS[channel]} in "
                      "Cloudflare and run this again. The list of keys stays as it was")
    for k, content in documents(channel, keys).items():
        bucket.put(k, content, FRESH)
    print("the list of keys is that of this repository")


def answer(address, place):
    request = urllib.request.Request(f"{address}/{place}", headers={"User-Agent": "hugr-extensions-check"})
    with urllib.request.urlopen(request, timeout=120) as response:
        if response.geturl() != request.full_url or response.headers.get("Content-Encoding"):
            raise Refused(f"{place}: redirected or encoded, DuckDB cannot read it")
        return response.read()


def cmd_resign(args):
    address = args.url or f"https://{HOSTS[args.channel]}"
    resign(Bucket(os.environ["R2_BUCKET"]), args.channel, args.key, os.path.join(publish.HERE, "keys"),
           lambda place: answer(address, place))


def cmd_live(args):
    address = args.url or f"https://{HOSTS[args.channel]}"
    root = os.path.join(args.folder, args.channel)
    files = [os.path.relpath(os.path.join(folder, name), args.folder).replace(os.sep, "/")
             for folder, _, names in os.walk(root) for name in names]
    if not files:
        raise Refused(f"no files in {root}")

    start = time.monotonic()

    def published(place):
        while True:
            try:
                return answer(address, place)
            except urllib.error.HTTPError as error:
                if error.code != 404 or time.monotonic() - start > PATIENCE:
                    raise Refused(f"{place}: HTTP {error.code} at the public address") from error
            time.sleep(15)

    def compare(place):
        if not equal(place, published(place), read(os.path.join(args.folder, place))):
            raise Refused(f"{place}: another content at the public address")

    with concurrent.futures.ThreadPoolExecutor(4) as pool:
        list(pool.map(compare, files))
    print(f"{len(files)} files answer at {address}")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(required=True)
    for name, run, needed, optional in (("upload", cmd_upload, ("folder", "builds"), ()),
                                        ("resign", cmd_resign, ("key",), ("url",)),
                                        ("live", cmd_live, ("folder",), ("url",))):
        command = commands.add_parser(name)
        command.set_defaults(run=run)
        command.add_argument("--channel", choices=("nightly", "stable"), required=True)
        for option in needed + optional:
            command.add_argument("--" + option, required=option in needed)
    args = parser.parse_args()
    try:
        args.run(args)
    except (Refused, OSError) as e:
        raise SystemExit(f"failed: {e}") from None


if __name__ == "__main__":
    main()
