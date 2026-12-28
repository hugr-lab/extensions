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
import glob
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
TAG = re.compile(r"v[0-9]+\.[0-9]+\.[0-9]+(-[0-9A-Za-z.]+)?")  # with a hyphen it is a release candidate
BUILDER, REBUILD = "hugr-lab/extensions", "rebuild.yml"  # builds a release again for another DuckDB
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
    return (channel == "stable" and source.get("release_workflow")) or source.get("workflow")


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


def numbers(tag):
    return [int(n) for n in tag[1:].split("-")[0].split(".")]


def refs(source, channel, api=gh):
    """What to publish, {ref: whether it has to work}: main, or every release and the candidates of later versions.
    Only the highest release and the newest candidate have to: an earlier one may stay without a build for good."""
    if channel == "nightly":
        return {"main": True} if workflow(source, channel) else {}
    listed = [r for r in json.loads(api(f"repos/{source['repo']}/releases?per_page=100"))
              if not r["draft"] and TAG.fullmatch(r["tag_name"])
              and numbers(r["tag_name"]) >= numbers(source.get("first", "v0.0.0"))]
    released = sorted((r["tag_name"] for r in listed if "-" not in r["tag_name"] and not r["prerelease"]),
                      key=numbers, reverse=True)
    candidates = [r["tag_name"] for r in sorted(listed, key=lambda r: r["published_at"], reverse=True)
                  if "-" in r["tag_name"] and (not released or numbers(r["tag_name"]) > numbers(released[0]))]
    return {ref: ref in (released[:1] + candidates[:1]) for ref in released + candidates}


def rebuilt(source, tag, api=gh):
    """The newest run of rebuild.yml for a release. It is started by hand on main, so only by who may publish anyway."""
    if tagged(source["repo"], tag, api) != source["rebuild"][tag]:
        raise Refused(f"{tag} is not the commit in sources.json")
    runs = json.loads(api(f"repos/{BUILDER}/actions/workflows/{REBUILD}/runs"
                          "?branch=main&event=workflow_dispatch&status=success&per_page=100"))["workflow_runs"]
    runs = [run for run in runs if run["display_title"] == f"Rebuild {source['name']} {tag}"
            and run["head_branch"] == "main" and run["event"] == "workflow_dispatch" and run["conclusion"] == "success"
            and run["path"].split("@")[0] == f".github/workflows/{REBUILD}"]
    if not runs:
        raise Refused(f"no finished rebuild of {tag}")
    return {**max(runs, key=lambda run: run["run_number"]), "commit": source["rebuild"][tag], "builder": BUILDER}


def select(source, channel, ref, api=gh):
    """The newest run of a ref, the commit it built and the repository it ran in."""
    if channel == "stable" and ref in source.get("rebuild", {}):
        return rebuilt(source, ref, api)
    repo, file, commit = source["repo"], workflow(source, channel), None
    if not file:
        raise Refused(f"sources.json names no workflow for {ref}")
    if ref != "main":
        commit = tagged(repo, ref, api)
    runs = json.loads(api(f"repos/{repo}/actions/workflows/{file}/runs"
                          f"?branch={ref}&event=push&status=success&per_page=30"))["workflow_runs"]
    runs = [run for run in runs if publishable(run, source, file, ref, commit)]
    if not runs:
        raise Refused(f"no finished build of {ref} by {file}")
    run = max(runs, key=lambda run: run["run_number"])
    return {**run, "commit": run["head_sha"], "builder": repo}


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


def candidate(channel, version):
    """In stable a release candidate is installed by its version only, and never becomes the current build."""
    return channel == "stable" and "-" in version


def leads(channel, build, others):
    """Whether a plain INSTALL should give this build: in stable the highest release does, whenever it was made."""
    if channel == "nightly":
        return True
    return not candidate(channel, build["version"]) and all(
        numbers(build["version"]) >= numbers(other["version"]) for other in others
        if other["duckdb"] == build["duckdb"] and not candidate(channel, other["version"]))


def fetch(source, channel, ref, duckdb, out, published=()):
    if channel == "stable" and any(b["version"] == ref and b["duckdb"] == duckdb for b in published):
        return None
    run = select(source, channel, ref)
    if channel == "nightly" and any(run["id"] < build["run"] or run["id"] == build["run"] and build["duckdb"] == duckdb
                                    for build in published):
        return None  # already there, or older than what is
    name, repo, commit, folder = source["name"], run["builder"], run["commit"], os.path.join(out, source["name"], ref)
    listed = json.loads(gh(f"repos/{repo}/actions/runs/{run['id']}/artifacts?per_page=100"))["artifacts"]
    wanted = native(listed, name, duckdb)

    def download(platform):
        data = binary(gh(f"repos/{repo}/actions/artifacts/{wanted[platform]}/zip"), name)
        version = check(data, platform, duckdb)
        write(os.path.join(folder, platform + SUFFIX), data)
        return version

    with concurrent.futures.ThreadPoolExecutor(4) as pool:
        versions = set(pool.map(download, wanted))
    if len(versions) != 1:
        raise Refused(f"several versions in one run: {sorted(versions)}")
    version = versions.pop()
    if ref == "main" and TAG.fullmatch(version) and tagged(source["repo"], version) == commit:
        ref = version  # a build of main made after the commit got its tag carries the tag
    belongs(version, ref, commit)
    build = {"name": name, "version": version, "ref": ref, "commit": commit, "run": run["id"],
             "date": run["created_at"][:10], "duckdb": duckdb, "platforms": sorted(wanted),
             "requires": source.get("requires", [])}
    return build


def write(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data)


def read(path):
    with open(path, "rb") as f:
        return f.read()


def places(build, platform):
    """Where DuckDB looks for a version and, if this build is the current one, for a plain INSTALL."""
    tail = f"{build['duckdb']}/{platform}/{build['name']}{SUFFIX}.gz"
    return [f"{build['name']}/{build['version']}/{tail}"] + ([tail] if build["current"] else [])


def located(data, place, channel):
    """Whether the footer names the path; which of the releases is the current one, a file cannot tell."""
    found, file = footer(data), place.rsplit("/", 1)[-1]
    build = {"name": file.removesuffix(SUFFIX + ".gz"), "version": found["version"], "duckdb": found["duckdb"],
             "current": not candidate(channel, found["version"])}
    return place in places(build, found["platform"])


def built(folder):
    """The fetched builds, {folder: build}; one that was refused has no build.json."""
    paths = sorted(glob.glob(os.path.join(folder, "*", "*", "build.json")))
    return {os.path.dirname(path): json.loads(read(path)) for path in paths}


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

    def attempt(source):
        """The lines to print and whether all went well. A refused build does not hold back the others."""
        name, lines, good, found = source["name"], [], True, []
        there = published.get(name, [])
        try:
            wanted = refs(source, args.channel)
        except subprocess.CalledProcessError as e:
            return [f"{name}: gh failed, {e.stderr.decode(errors='replace').strip()}"], False
        for ref, needed in wanted.items():
            if not needed and any(build["version"] == ref for build in there):
                continue  # published before, perhaps for another DuckDB
            try:
                build = fetch(source, args.channel, ref, config["duckdb"], args.out, there)
                result = f"{build['version']}, {', '.join(build['platforms'])}" if build else "nothing new"
                found += [(ref, build)] if build else []
            except (Refused, zipfile.BadZipFile) as e:
                result, good = f"{'refused' if needed else 'left out'}, {e}", good and not needed
            except subprocess.CalledProcessError as e:
                result, good = f"gh failed, {e.stderr.decode(errors='replace').strip()}", False
            lines.append(f"{name} {ref}: {result}")
        for ref, build in found:
            build["current"] = leads(args.channel, build, there + [other for _, other in found])
            write(os.path.join(args.out, name, ref, "build.json"), json.dumps(build, indent=1).encode())
        return lines or [f"{name}: nothing for {args.channel} yet"], good

    with concurrent.futures.ThreadPoolExecutor(2) as pool:
        results = list(pool.map(attempt, sources))
    for lines, _ in results:
        print("\n".join(lines))
    return not all(good for _, good in results)


def cmd_rebuild(args):
    """The inputs of rebuild.yml for a release listed under "rebuild", one line each."""
    with open(os.path.join(HERE, "sources.json"), encoding="utf-8") as f:
        config = json.load(f)
    source = next((s for s in config["extensions"] if s["name"] == args.name), {})
    commit = source.get("rebuild", {}).get(args.tag)
    if not commit or tagged(source["repo"], args.tag) != commit:
        raise Refused(f"sources.json does not list {args.name} {args.tag} for a rebuild, or with another commit")
    build = {"repo": source["repo"], "duckdb": config["duckdb"], **source.get("build", {})}
    print("\n".join(f"{key}={value}" for key, value in build.items()))


def cmd_sign(args):
    for folder, build in built(args.builds).items():
        name = build["name"]
        belongs(build["version"], build["ref"], build["commit"])

        def sign(platform):
            data = read(os.path.join(folder, platform + SUFFIX))
            version = check(data, platform, build["duckdb"])
            if version != build["version"] or os.path.basename(os.path.dirname(folder)) != name:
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
            if not located(data, place, args.channel):
                raise Refused(f"{place}: its footer says {footer(data)}")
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
    command = commands.add_parser("rebuild")
    command.set_defaults(run=cmd_rebuild)
    command.add_argument("name")
    command.add_argument("tag")
    args = parser.parse_args()
    try:
        raise SystemExit(1 if args.run(args) else 0)
    except Refused as e:
        raise SystemExit(f"refused: {e}") from None


if __name__ == "__main__":
    main()
