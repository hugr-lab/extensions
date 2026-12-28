#!/usr/bin/env python3
"""Turns finished builds of our extensions into a signed DuckDB extension repository, as a folder.

  publish.py fetch  --channel nightly|stable --out <builds> [--only <name>] [--published <index.json>]
      Picks the newest build of each extension that may be published, downloads it with gh and checks it. A build that
      the index of the repository already lists is left out.
  publish.py sign   --channel ... --builds <builds> --key <private.pem> --out <folder>
      Checks the builds again, signs them and lays them out as DuckDB asks for them.
  publish.py verify --channel ... --folder <folder> --key <public.pem>
      Every file of the folder is where its footer says it belongs, and is signed with the key.

Only `sign` reads the private key. Python's standard library, gh and openssl."""
import argparse
import concurrent.futures
import gzip
import hashlib
import io
import json
import os
import re
import subprocess
import tempfile
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
SUFFIX = ".duckdb_extension"
SIGNATURE = 256
FOOTER = 512
CHUNK = 1 << 20
PLATFORM = re.compile(r"(linux|osx|windows)_[a-z0-9_]+")  # wasm is signed in another way
TAG = re.compile(r"v[0-9]+\.[0-9]+\.[0-9]+")
COMMIT = re.compile(r"[0-9a-f]{7,40}")


class Refused(Exception):
    """A build that must not be published."""


def footer(data):
    """What DuckDB reads at load: eight fields of 32 bytes, last one first, before the signature."""
    if len(data) <= FOOTER:
        raise Refused("too short for a DuckDB extension")
    fields = [data[-FOOTER + i * 32:-FOOTER + (i + 1) * 32].rstrip(b"\0") for i in range(8)][::-1]
    if fields[0] != b"4":
        raise Refused("no DuckDB extension footer")
    try:
        platform, duckdb, version = (f.decode("ascii") for f in fields[1:4])
    except UnicodeDecodeError:
        raise Refused("a footer that is not text") from None
    return {"platform": platform, "duckdb": duckdb, "version": version}


def check(data, platform, duckdb):
    """The version in the footer, if the file is for this platform and DuckDB."""
    found = footer(data)
    if found["platform"] != platform or found["duckdb"] != duckdb:
        raise Refused(f"built for {found['duckdb']} {found['platform']}, expected {duckdb} {platform}")
    return found["version"]


def belongs(version, ref, commit):
    """The version names the build: the tag, or the commit of main. DuckDB itself does not compare it."""
    if ref == "main":
        if not COMMIT.fullmatch(version) or not commit.startswith(version):
            raise Refused(f"version {version!r} in a build of the commit {commit}")
    elif not TAG.fullmatch(ref) or version != ref:
        raise Refused(f"version {version!r} in a build of the tag {ref!r}")


def digest(data):
    body = memoryview(data)[:-SIGNATURE]
    chunks = (hashlib.sha256(body[i:i + CHUNK]).digest() for i in range(0, len(body), CHUNK))
    return hashlib.sha256(b"".join(chunks)).digest()


def signed(data, key):
    with tempfile.NamedTemporaryFile() as f:
        f.write(digest(data))
        f.flush()
        signature = subprocess.run(["openssl", "pkeyutl", "-sign", "-inkey", key, "-pkeyopt", "digest:sha256",
                                    "-in", f.name], check=True, capture_output=True).stdout
    if len(signature) != SIGNATURE:
        raise Refused("DuckDB verifies RSA-2048 only")
    return data[:-SIGNATURE] + signature


def verifies(data, public):
    with tempfile.TemporaryDirectory() as tmp:
        paths = [os.path.join(tmp, name) for name in ("digest", "signature")]
        for path, content in zip(paths, (digest(data), data[-SIGNATURE:])):
            with open(path, "wb") as f:
                f.write(content)
        return subprocess.run(["openssl", "pkeyutl", "-verify", "-pubin", "-inkey", public, "-pkeyopt", "digest:sha256",
                               "-in", paths[0], "-sigfile", paths[1]], capture_output=True).returncode == 0


def gh(path):
    return subprocess.run(["gh", "api", path], check=True, capture_output=True).stdout


def workflow(source, channel):
    """The workflow whose builds are published; a repository may build its releases with another one."""
    return source.get("release_workflow", source["workflow"]) if channel == "stable" else source["workflow"]


def publishable(run, source, file, ref, commit=None):
    """A finished push build of the repository itself; a pull request from a fork never counts."""
    return (run["event"] == "push" and run["status"] == "completed" and run["conclusion"] == "success"
            and run["repository"]["full_name"] == source["repo"]
            and (run["head_repository"] or {}).get("full_name") == source["repo"]
            and run["path"].split("@")[0] == f".github/workflows/{file}"
            and run["head_branch"] == ref and commit in (None, run["head_sha"]))


def tagged(repo, tag, api=gh):
    """The commit a tag names; a branch of the same name does not count."""
    return json.loads(api(f"repos/{repo}/commits/refs/tags/{tag}"))["sha"]


def select(source, channel, api=gh):
    """The newest run to publish and its ref; None while an extension has no release."""
    repo, file, ref, commit = source["repo"], workflow(source, channel), "main", None
    if channel == "stable":
        releases = [r for r in json.loads(api(f"repos/{repo}/releases?per_page=30"))
                    if not r["draft"] and not r["prerelease"] and TAG.fullmatch(r["tag_name"])]
        if not releases:
            return None
        ref = max(releases, key=lambda r: [int(n) for n in r["tag_name"][1:].split(".")])["tag_name"]
        commit = tagged(repo, ref, api)
    runs = json.loads(api(f"repos/{repo}/actions/workflows/{file}/runs"
                          f"?branch={ref}&event=push&status=success&per_page=30"))["workflow_runs"]
    runs = [run for run in runs if publishable(run, source, file, ref, commit)]
    if not runs:
        raise Refused(f"no finished build of {ref} by {file}")
    return max(runs, key=lambda run: run["run_number"]), ref


def binary(archive, name):
    """The one extension of an artifact; nothing is unpacked by the names inside it."""
    with zipfile.ZipFile(io.BytesIO(archive)) as z:
        if z.namelist() != [name + SUFFIX]:
            raise Refused(f"an artifact with {z.namelist()}, expected {name + SUFFIX} alone")
        return z.read(name + SUFFIX)


def native(artifacts, name, duckdb):
    """The artifacts of a run for this DuckDB, {platform: id}: all of them or none."""
    prefix = f"{name}-{duckdb}-extension-"
    found = {a["name"][len(prefix):]: a for a in artifacts if a["name"].startswith(prefix)}
    found = {platform: a for platform, a in found.items() if PLATFORM.fullmatch(platform)}
    if not found:
        raise Refused(f"the run has no builds for DuckDB {duckdb}")
    if any(a["expired"] for a in found.values()):
        raise Refused("GitHub no longer keeps all files of the run")
    return {platform: a["id"] for platform, a in found.items()}


def fetch(source, channel, duckdb, out, published=()):
    chosen = select(source, channel)
    if not chosen:
        return None
    run, ref = chosen
    if published and run["id"] < published[0]["run"]:
        return None  # an older build does not take the place of a newer one
    if any(build["run"] == run["id"] and build["duckdb"] == duckdb for build in published):
        return None
    name, repo = source["name"], source["repo"]
    listed = json.loads(gh(f"repos/{repo}/actions/runs/{run['id']}/artifacts?per_page=100"))["artifacts"]
    wanted = native(listed, name, duckdb)

    def download(platform):
        data = binary(gh(f"repos/{repo}/actions/artifacts/{wanted[platform]}/zip"), name)
        version = check(data, platform, duckdb)
        write(os.path.join(out, name, platform + SUFFIX), data)
        return version

    with concurrent.futures.ThreadPoolExecutor(4) as pool:
        versions = set(pool.map(download, wanted))
    if len(versions) != 1:
        raise Refused(f"several versions in one run: {sorted(versions)}")
    version = versions.pop()
    if ref == "main" and TAG.fullmatch(version) and tagged(repo, version) == run["head_sha"]:
        ref = version  # a build of main made after the commit got its tag carries the tag
    belongs(version, ref, run["head_sha"])
    build = {"name": name, "version": version, "ref": ref, "commit": run["head_sha"], "run": run["id"],
             "date": run["created_at"][:10], "duckdb": duckdb, "platforms": sorted(wanted)}
    write(os.path.join(out, name, "build.json"), json.dumps(build, indent=1).encode())
    return build


def write(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data)


def read(path):
    with open(path, "rb") as f:
        return f.read()


def places(build, platform):
    """Where DuckDB looks for a version, and for the current one."""
    tail = f"{build['duckdb']}/{platform}/{build['name']}{SUFFIX}.gz"
    return f"{build['name']}/{build['version']}/{tail}", tail


def cmd_fetch(args):
    with open(os.path.join(HERE, "sources.json"), encoding="utf-8") as f:
        config = json.load(f)
    sources = [s for s in config["extensions"] if args.only in (None, s["name"])]
    if not sources:
        raise Refused(f"{args.only} is not in sources.json")
    if args.channel == "stable":
        for source in sources:
            if source.get("soon"):
                print(f"{source['name']}: held back until it is announced")
        sources = [s for s in sources if not s.get("soon")]
    published = json.loads(read(args.published))["extensions"] if args.published else {}
    failed = False
    with concurrent.futures.ThreadPoolExecutor(2) as pool:
        jobs = [(s["name"], pool.submit(fetch, s, args.channel, config["duckdb"], args.out,
                                        published.get(s["name"], ()))) for s in sources]
        for name, job in jobs:
            try:
                build = job.result()
                print(f"{name}: " + (f"{build['version']}, {', '.join(build['platforms'])}" if build
                                     else f"nothing new for {args.channel}"))
            except (Refused, zipfile.BadZipFile) as e:
                failed = True
                print(f"{name}: refused, {e}")
            except subprocess.CalledProcessError as e:
                failed = True
                print(f"{name}: gh failed, {e.stderr.decode(errors='replace').strip()}")
    return failed


def cmd_sign(args):
    for name in sorted(os.listdir(args.builds)):
        if not os.path.isfile(os.path.join(args.builds, name, "build.json")):
            continue  # refused while it was fetched
        build = json.loads(read(os.path.join(args.builds, name, "build.json")))
        belongs(build["version"], build["ref"], build["commit"])

        def sign(platform):
            data = read(os.path.join(args.builds, name, platform + SUFFIX))
            version = check(data, platform, build["duckdb"])
            if version != build["version"] or name != build["name"]:
                raise Refused(f"{name}: the build does not match its description")
            packed = gzip.compress(signed(data, args.key), 6, mtime=0)
            for place in places(build, platform):
                write(os.path.join(args.out, args.channel, place), packed)

        with concurrent.futures.ThreadPoolExecutor(4) as pool:
            list(pool.map(sign, build["platforms"]))
        print(f"{name}: signed {build['version']}")


def cmd_verify(args):
    root, count = os.path.join(args.folder, args.channel), 0
    for folder, _, names in os.walk(root):
        for file in names:
            path = os.path.join(folder, file)
            place = os.path.relpath(path, root).replace(os.sep, "/")
            if not file.endswith(SUFFIX + ".gz"):
                raise Refused(f"{place}: not an extension")
            data = gzip.decompress(read(path))
            found = footer(data)
            build = {"name": file[:-len(SUFFIX + ".gz")], "version": found["version"], "duckdb": found["duckdb"]}
            if place not in places(build, found["platform"]):
                raise Refused(f"{place}: its footer says {found}")
            if not verifies(data, args.key):
                raise Refused(f"{place}: not signed with this key")
            count += 1
    if not count:
        raise Refused(f"no extensions in {root}")
    print(f"{count} files verified")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(required=True)
    for name, run, options in (("fetch", cmd_fetch, ("out",)), ("sign", cmd_sign, ("builds", "key", "out")),
                               ("verify", cmd_verify, ("folder", "key"))):
        command = commands.add_parser(name)
        command.set_defaults(run=run)
        command.add_argument("--channel", choices=("nightly", "stable"), required=True)
        for option in options:
            command.add_argument("--" + option, required=True)
        if name == "fetch":
            command.add_argument("--only")
            command.add_argument("--published")
    args = parser.parse_args()
    try:
        raise SystemExit(1 if args.run(args) else 0)
    except Refused as e:
        raise SystemExit(f"refused: {e}") from None


if __name__ == "__main__":
    main()
