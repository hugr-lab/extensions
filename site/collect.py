#!/usr/bin/env python3
"""Collects what the site shows: site/collect.py <out>

Versions come from the index of each of our repositories, texts from extensions.json, versions and downloads of the
community repository from DuckDB, and the header and footer from hugr-lab.com. If anything does not answer or does not
fit, it fails, and the published site stays as it is."""
import base64
import concurrent.futures
import datetime
import hashlib
import json
import os
import re
import sys
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "publish"))
import upload  # noqa: E402

NAMES = {"stable": "hugr", "nightly": "hugr_nightly"}
COMMUNITY = "https://community-extensions.duckdb.org"
DESCRIPTION = "https://raw.githubusercontent.com/duckdb/community-extensions/main/extensions/{}/description.yml"
PLATFORMS = ("linux_amd64", "linux_arm64", "osx_amd64", "osx_arm64", "windows_amd64", "windows_amd64_mingw",
             "windows_arm64")
PARTS = {"header": ('class="hl-header"',),
         "footer": ('class="hl-footer"', 'href="/impressum/"', 'href="/datenschutz/"')}


def get(url, method="GET"):
    """The content, or None for a 404; any other trouble is an error."""
    request = urllib.request.Request(url, method=method, headers={"User-Agent": "hugr-extensions-site"})
    try:
        with urllib.request.urlopen(request, timeout=30) as answer:
            return answer.read().decode()
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        raise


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


def part(name, content):
    """A fragment of hugr-lab.com; a page without Impressum and Datenschutz must not be published."""
    missing = [mark for mark in PARTS[name] if mark not in content]
    if missing or "<script" in content:
        raise SystemExit(f"the {name} of hugr-lab.com is not what it was: {missing or 'a script'}")
    return content


def main():
    out = sys.argv[1] if len(sys.argv) == 2 else sys.exit(__doc__)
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
    extensions = [{**text, "community": there, **{
        c: [{k: v[k] for k in ("version", "date", "platforms")} for v in published[c].get(text["name"], [])
            if v["duckdb"] == duckdb] for c in published}} for text, there in zip(texts, theirs)]
    catalog = {"updated": datetime.datetime.now(datetime.timezone.utc).date().isoformat(), "duckdb": duckdb,
               "hosts": upload.HOSTS, "names": NAMES,
               "keys": {c: keys(c, found[c + " keys"]) for c in upload.HOSTS}, "extensions": extensions}
    os.makedirs(out, exist_ok=True)
    files = {"catalog.json": json.dumps(catalog, indent=1, ensure_ascii=False) + "\n",
             **{name + ".html": part(name, found[name]) for name in PARTS}}
    for name, content in files.items():
        with open(os.path.join(out, name), "w", encoding="utf-8") as f:
            f.write(content)
    print(f"{len(extensions)} extensions, {sum(len(e['stable']) for e in extensions)} releases")


if __name__ == "__main__":
    main()
