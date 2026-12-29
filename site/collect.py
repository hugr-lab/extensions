#!/usr/bin/env python3
"""Collects what the site shows: site/collect.py <out> [--repositories]

Versions come from the index of each of our repositories, texts from extensions.json and pages/, versions and downloads of
the community repository from DuckDB, and the header and footer from hugr-lab.com. If anything does not answer or does not
fit, it fails, and the published site stays as it is.

With CLOUDFLARE_ANALYTICS_TOKEN and CLOUDFLARE_ZONE_ID in the environment it also asks how often our files were downloaded.

With --repositories the texts come from docs/extension-page/ of each extension's repository, at the commits that are
published. One that breaks the rules is listed in <out>/problems.txt, and an older or our own text takes its place."""
import argparse
import base64
import concurrent.futures
import datetime
import hashlib
import json
import os
import re
import shutil
import sys
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "publish"))
sys.path.insert(0, HERE)
import downloads as counter  # noqa: E402
import story  # noqa: E402
import upload  # noqa: E402

NAMES = {"stable": "hugr", "nightly": "hugr_nightly"}
COMMUNITY = "https://community-extensions.duckdb.org"
DESCRIPTION = "https://raw.githubusercontent.com/duckdb/community-extensions/main/extensions/{}/description.yml"
PLATFORMS = ("linux_amd64", "linux_arm64", "osx_amd64", "osx_arm64", "windows_amd64", "windows_amd64_mingw",
             "windows_arm64")
REPOSITORY = "https://raw.githubusercontent.com/{}/{}/docs/extension-page/{}"
PARTS = {"header": ('class="hl-header"',),
         "footer": ('class="hl-footer"', 'href="/impressum/"', 'href="/datenschutz/"')}


def fetch(url, method="GET", limit=None):
    """The bytes, at most one more than the limit, or None for a 404; any other trouble is an error."""
    request = urllib.request.Request(url, method=method, headers={"User-Agent": "hugr-extensions-site"})
    try:
        with urllib.request.urlopen(request, timeout=30) as answer:
            return answer.read() if limit is None else answer.read(limit + 1)
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        raise


def get(url, method="GET"):
    content = fetch(url, method)
    return None if content is None else content.decode()


def need(url):
    content = get(url)
    if content is None:
        raise SystemExit(f"{url} is not there")
    return content


def fingerprint(pem):
    """As CREATE EXTENSION REPOSITORY shows it."""
    der = base64.b64decode("".join(line for line in pem.splitlines() if not line.startswith("-----")))
    return "sha256:" + hashlib.sha256(der).hexdigest()


def keys(channel, live):
    """The fingerprints of the public keys in this repository, if the address answers with the same ones."""
    listed = [fingerprint(pem) for pem in json.loads(live)["signature_keys"]]
    ours = []
    for name in ("current", "spare"):
        with open(os.path.join(HERE, "..", "publish", "keys", channel, name + ".pem"), encoding="ascii") as f:
            ours.append(fingerprint(f.read()))
    if listed != ours:
        raise SystemExit(f"{upload.HOSTS[channel]} lists other keys than publish/keys/{channel}")
    return ours


def community(name, duckdb, downloads):
    description = get(DESCRIPTION.format(name))
    if description is None:
        return None
    version = re.search(r"^ +version: *[\"']?([^\"'\s#]+)", description, re.M)
    if not version:
        raise SystemExit(f"no version in {DESCRIPTION.format(name)}")
    files = {p: get(f"{COMMUNITY}/{duckdb}/{p}/{name}.duckdb_extension.gz", "HEAD") for p in PLATFORMS}
    built = [p for p, answer in files.items() if answer is not None]
    if not built:
        return None  # described, but not built for this DuckDB
    return {"version": version[1], "downloads": downloads.get(name, 0), "platforms": built}


def candidate(version):
    return "-" in version["version"]


def valid(folder, name):
    """Reads a text as the site will, and returns its fields."""
    found = story.Story(folder, name, str)
    if name == "page.md":
        story.card(folder)
    return found.fields


def download(repo, commit, name, folder):
    """page.md or nightly.md of a repository with its pictures; False if the repository has none at this commit."""
    text = fetch(REPOSITORY.format(repo, commit, name), limit=4 * story.TEXT_SIZE)
    if text is None:
        return False
    os.makedirs(os.path.join(folder, "images"))
    with open(os.path.join(folder, name), "wb") as f:
        f.write(text)
    pictures = sorted(set(story.IMAGE.findall(text.decode(errors="replace"))))[:story.IMAGES]
    for picture in pictures + (["images/card.png"] if name == "page.md" else []):
        content = fetch(REPOSITORY.format(repo, commit, picture), limit=story.IMAGE_SIZE)
        if content is not None:
            with open(os.path.join(folder, picture), "wb") as f:
                f.write(content)
    return True


def theirs_or_none(ext, version, name, folder, problems):
    """The text of a published version: its fields if it is good, None if there is none, False if it breaks the rules."""
    try:
        if not download(ext["repo"], version["commit"], name, folder):
            return None
        return valid(folder, name)
    except (story.PageError, UnicodeDecodeError) as e:
        shutil.rmtree(folder)
        problems.append(f"{ext['name']} {version['version']} {name}: line {getattr(e, 'line', 1)}: {e}")
        return False


def texts_of(ext, stable, nightly, out, repositories, problems):
    """Puts the texts of an extension into <out>/release and <out>/nightly, and returns the fields of its page."""
    ours = os.path.join(HERE, "pages", ext["name"])
    releases = [v for v in stable if not candidate(v)]
    page, news = os.path.join(out, "release"), os.path.join(out, "nightly")

    def own(folder, name, target):
        if not os.path.isfile(os.path.join(folder, name)):
            return None
        shutil.copytree(folder, target)
        return valid(target, name)

    found = own(f"{ours}@{releases[0]['version']}", "page.md", page) if releases else None  # a correction
    if found is None and repositories:
        for version in releases or nightly[:1]:
            found = theirs_or_none(ext, version, "page.md", page, problems)
            if found is not False:
                break
    found = found or own(ours, "page.md", page)
    # Not when the release is newer: what was new in nightly is then in the release.
    if found and releases and nightly and nightly[0]["date"] >= releases[0]["date"]:
        moved = repositories and fetch(REPOSITORY.format(ext["repo"], nightly[0]["commit"], "page.md"), "HEAD") is not None
        if moved:
            theirs_or_none(ext, nightly[0], "nightly.md", news, problems)
        else:
            own(ours, "nightly.md", news)
    return found or {}


def part(name, content):
    """A fragment of hugr-lab.com; a page without Impressum and Datenschutz must not be published."""
    missing = [mark for mark in PARTS[name] if mark not in content]
    if missing or "<script" in content:
        raise SystemExit(f"the {name} of hugr-lab.com is not what it was: {missing or 'a script'}")
    return content


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("out")
    parser.add_argument("--repositories", action="store_true")
    args = parser.parse_args()
    out, problems = args.out, []
    with open(os.path.join(HERE, "extensions.json"), encoding="utf-8") as f:
        texts = json.load(f)
    with open(os.path.join(HERE, "..", "publish", "sources.json"), encoding="utf-8") as f:
        duckdb = json.load(f)["duckdb"]
    urls = {c: f"https://{host}/index.json" for c, host in upload.HOSTS.items()}
    urls.update({c + " keys": f"https://{host}/{c}/{upload.DOCUMENT}" for c, host in upload.HOSTS.items()})
    urls.update({name: f"https://hugr-lab.com/partials/{name}.html" for name in PARTS})
    urls["downloads"] = COMMUNITY + "/downloads-last-week.json"
    with concurrent.futures.ThreadPoolExecutor(8) as pool:
        found = dict(zip(urls, pool.map(need, urls.values())))
        downloads = json.loads(found["downloads"])
        theirs = list(pool.map(lambda e: community(e["name"], duckdb, downloads), texts))
    published = {c: json.loads(found[c])["extensions"] for c in upload.HOSTS}
    unknown = {name for c in published.values() for name in c} - {e["name"] for e in texts}
    if unknown:
        raise SystemExit(f"published, but not described in site/extensions.json: {', '.join(sorted(unknown))}")
    shutil.rmtree(os.path.join(out, "pages"), ignore_errors=True)
    os.makedirs(os.path.join(out, "pages"))
    own = [{**{"description": "", "license": "", "docs": "", "note": "", "example": ""}, **text, **texts_of(
        text, *([v for v in published[c].get(text["name"], []) if v["duckdb"] == duckdb] for c in ("stable", "nightly")),
        os.path.join(out, "pages", text["name"]), args.repositories, problems)} for text in texts]
    token = os.environ.get("CLOUDFLARE_ANALYTICS_TOKEN")
    counted = counter.last_week(os.environ["CLOUDFLARE_ZONE_ID"], token) if token else None
    extensions = [{**text, "community": there,
                   "downloads": counted and {c: counted[c].get(text["name"], 0) for c in published}, **{
        c: [{k: v[k] for k in ("version", "date", "platforms")} for v in published[c].get(text["name"], [])
            if v["duckdb"] == duckdb] for c in published}} for text, there in zip(own, theirs)]
    catalog = {"updated": datetime.datetime.now(datetime.timezone.utc).date().isoformat(), "duckdb": duckdb,
               "hosts": upload.HOSTS, "names": NAMES,
               "keys": {c: keys(c, found[c + " keys"]) for c in upload.HOSTS}, "extensions": extensions}
    os.makedirs(out, exist_ok=True)
    files = {"catalog.json": json.dumps(catalog, indent=1, ensure_ascii=False) + "\n",
             "problems.txt": "".join(problem + "\n" for problem in problems),
             **{name + ".html": part(name, found[name]) for name in PARTS}}
    for name, content in files.items():
        with open(os.path.join(out, name), "w", encoding="utf-8") as f:
            f.write(content)
    for problem in problems:
        print(f"::error::{problem}")
    print(f"{len(extensions)} extensions, {sum(len(e['stable']) for e in extensions)} releases")


if __name__ == "__main__":
    main()
