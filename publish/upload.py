#!/usr/bin/env python3
"""Uploads what publish.py signed to the bucket of a channel, and checks it from the public address.

  upload.py upload --channel nightly|stable --folder <signed> --builds <builds>
      Needs aws, and R2_BUCKET, AWS_ENDPOINT_URL, AWS_ACCESS_KEY_ID and AWS_SECRET_ACCESS_KEY in the environment.
  upload.py live   --channel nightly|stable --folder <signed> [--url <address>]
      Every file of the folder answers at the public address, unchanged.

A published version is never overwritten. Stable deletes nothing; nightly keeps the last 30 builds."""
import argparse
import concurrent.futures
import datetime
import gzip
import json
import os
import subprocess
import tempfile
import urllib.request

import publish
from publish import Refused, read

HOSTS = {"stable": "extensions.hugr-lab.com", "nightly": "extensions-nightly.hugr-lab.com"}
KEEP = 30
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


def built(folder):
    """The builds that were fetched, by name."""
    paths = [os.path.join(folder, name, "build.json") for name in sorted(os.listdir(folder))]
    return [json.loads(read(path)) for path in paths if os.path.isfile(path)]


def equal(key, a, b):
    """The same file; another zlib may pack the same extension into other bytes."""
    return a == b or (key.endswith(".gz") and gzip.decompress(a) == gzip.decompress(b))


def same(a, b):
    return a["version"] == b["version"] and a["duckdb"] == b["duckdb"]


def upload(bucket, channel, folder, builds, keys, today):
    """Versioned files, then current ones, then the index: a reader never sees a version that is not there yet."""
    for key, content in documents(channel, keys).items():
        if bucket.get(key) != content:
            bucket.put(key, content, FRESH)
    index = json.loads(bucket.get("index.json") or b'{"extensions": {}}')
    fresh = []
    for build in builds:
        known = index["extensions"].get(build["name"], [])
        if any(same(build, other) for other in known):
            print(f"{build['name']}: {build['version']} is already there")
        elif known and build["run"] < known[0]["run"]:
            print(f"{build['name']}: {build['version']} is older than {known[0]['version']}, left out")
        else:
            fresh.append(build)

    def put(task):
        build, platform, current = task
        place = publish.places(build, platform)[current]
        key, content = f"{channel}/{place}", read(os.path.join(folder, channel, place))
        if current:
            bucket.put(key, content, FRESH)
        elif not bucket.put(key, content, FOREVER, new=True) and not equal(key, bucket.get(key), content):
            raise Refused(f"{key} exists with another content")

    with concurrent.futures.ThreadPoolExecutor(4) as pool:
        for current in (0, 1):
            list(pool.map(put, [(b, platform, current) for b in fresh for platform in b["platforms"]]))
    old = []
    for build in fresh:
        entry = {key: build[key] for key in ("version", "date", "duckdb", "platforms", "commit", "run")}
        entries = [entry] + index["extensions"].get(build["name"], [])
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
            bucket.delete(f"{channel}/{publish.places({**gone, 'name': name}, platform)[0]}")
        print(f"{name}: removed {gone['version']}")
    return fresh


def cmd_upload(args):
    today = datetime.datetime.now(datetime.timezone.utc).date().isoformat()
    keys = os.path.join(publish.HERE, "keys")
    upload(Bucket(os.environ["R2_BUCKET"]), args.channel, args.folder, built(args.builds), keys, today)


def cmd_live(args):
    address = args.url or f"https://{HOSTS[args.channel]}"
    root = os.path.join(args.folder, args.channel)
    files = [os.path.relpath(os.path.join(folder, name), args.folder).replace(os.sep, "/")
             for folder, _, names in os.walk(root) for name in names]
    if not files:
        raise Refused(f"no files in {root}")

    def compare(place):
        request = urllib.request.Request(f"{address}/{place}", headers={"User-Agent": "hugr-extensions-check"})
        with urllib.request.urlopen(request, timeout=120) as answer:
            if answer.geturl() != request.full_url or answer.headers.get("Content-Encoding"):
                raise Refused(f"{place}: redirected or encoded, DuckDB cannot read it")
            if not equal(place, answer.read(), read(os.path.join(args.folder, place))):
                raise Refused(f"{place}: another content at the public address")

    with concurrent.futures.ThreadPoolExecutor(4) as pool:
        list(pool.map(compare, files))
    print(f"{len(files)} files answer at {address}")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(required=True)
    for name, run in (("upload", cmd_upload), ("live", cmd_live)):
        command = commands.add_parser(name)
        command.set_defaults(run=run)
        command.add_argument("--channel", choices=("nightly", "stable"), required=True)
        command.add_argument("--folder", required=True)
        command.add_argument(*(("--builds",) if name == "upload" else ("--url",)), required=name == "upload")
    args = parser.parse_args()
    try:
        args.run(args)
    except (Refused, OSError) as e:
        raise SystemExit(f"failed: {e}") from None


if __name__ == "__main__":
    main()
