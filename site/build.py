#!/usr/bin/env python3
"""Builds the static site: site/build.py <data> <out> [--preview]

<data> is what collect.py wrote: catalog.json, and the header and footer of hugr-lab.com. One page for the catalogue
and one for each extension. Python's standard library only."""
import argparse
import hashlib
import html
import json
import os
import re
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import story  # noqa: E402

SITE = "https://hugr-lab.com/extensions/"
OS_NAMES = [("linux", "Linux"), ("osx", "macOS"), ("windows", "Windows")]
ARCH = {"amd64": "x64", "arm64": "arm64", "amd64_mingw": "x64 MinGW", "amd64_musl": "x64 musl",
        "arm64_musl": "arm64 musl"}


def esc(value):
    return html.escape(str(value), quote=True)


def asset(name, root):
    """The address of an asset with a hash of its content: hugr-lab.com lets browsers keep css and js for a week."""
    with open(os.path.join(HERE, "assets", name), "rb") as f:
        return f"{root}assets/{name}?v={hashlib.sha256(f.read()).hexdigest()[:10]}"


def number(value):
    return f"{value:,}"


def archs(ext, system):
    return [ARCH[p.split("_", 1)[1]] for p in sorted(platforms(ext)) if p.startswith(system + "_")]


def setup(cat, channel):
    """The SQL that adds a repository under its short name; site.js builds the same text."""
    return ("SET allow_extension_repositories = 'allowed';\n"
            f"CREATE EXTENSION REPOSITORY {cat['names'][channel]}\n"
            f"  WITH PREFIX 'https://{cat['hosts'][channel]}/{channel}';")


def commands(cat, ext, source, version=""):
    """The SQL that installs and loads an extension; site.js builds the same text."""
    repo = cat["names"].get(source, source)
    load = "" if source == "community" else f" FROM {repo}"
    names = ext["requires"] + [ext["name"]]
    pins = {ext["name"]: f" VERSION '{version}'"} if version else {}
    return "\n".join(f"INSTALL {name} FROM {repo}{pins.get(name, '')};\nLOAD {name}{load};" for name in names)


def candidate(version):
    return "-" in version["version"]


def release(ext):
    """The current release, or None; a release candidate is not one."""
    return next((v for v in ext["stable"] if not candidate(v)), None)


def sources(cat, ext):
    """Where the extension can be installed from, together with what it needs; ours first."""
    needed = [e for e in cat["extensions"] if e["name"] in ext["requires"]]
    return [c for c in ("stable", "nightly", "community")
            if ext[c] and all(release(e) if c == "stable" else e[c] for e in needed)]


def versions(ext, source):
    """The versions to choose from; the first one is what the page shows, "" stands for a plain INSTALL."""
    if source == "community":
        return [""]
    return ([""] if source == "nightly" or release(ext) else []) + [v["version"] for v in ext[source]]


def newest(ext):
    return [v for v in (release(ext), *ext["stable"][:1], *ext["nightly"][:1]) if v]


def platforms(ext):
    """Those of the newest builds; of community only while we have none."""
    ours = {p for v in newest(ext) for p in v["platforms"]}
    return ours or set(ext["community"]["platforms"] if ext["community"] else ())


def code(text, ident=""):
    attr = f' id="{ident}"' if ident else ""
    return (f'<div class="code"><pre{attr} tabindex="0">{esc(text)}</pre>'
            '<button class="copy" type="button">Copy</button></div>')


def told(cat, ext):
    """What the page of an extension tells, from the folders collect.py wrote: HTML, and {address: file} of its pictures."""
    folder = os.path.join(cat["pages"], ext["name"])
    parts = {}
    for kind, name in (("release", "page.md"), ("nightly", "nightly.md")):
        if os.path.isfile(os.path.join(folder, kind, name)):
            parts[kind] = story.Story(os.path.join(folder, kind), name, code, f"../assets/pages/{ext['name']}/")
    if "release" not in parts:
        return "", {}
    current = release(ext)
    text = story.together(parts["release"], parts.get("nightly") if current else None, current and current["version"])
    return text, {f"assets/pages/{ext['name']}/{name}": path for p in parts.values() for name, path in p.images.items()}


def card(cat, name):
    """The picture a shared link shows, as {address: file}; empty for that of hugr-lab.com."""
    path = name and story.card(os.path.join(cat["pages"], name, "release"))
    return {f"assets/pages/{name}/{story.picture_name(path)}": path} if path else {}


def pick(ident, label, value, options):
    """A word of the sentence: large text with the native select laid over it, so its menu keeps a normal size."""
    return (f'<span class="pick"><span aria-hidden="true">{esc(value)}</span>'
            f'<select id="{ident}" aria-label="{label}">{options}</select></span>')


LATEST = "the latest version"


def builder(cat, ext, choose):
    """The sentence whose words are the controls, and the SQL it stands for."""
    channel = sources(cat, ext)[0]
    if choose:
        options = "".join(f'<option{" selected" if e is ext else ""}>{esc(e["name"])}</option>'
                          for e in cat["extensions"] if sources(cat, e))
        what = pick("b-ext", "Extension", ext["name"], options)
    else:
        what = f'<b>{esc(ext["name"])}</b>'
    places = "".join(f'<option value="{c}"{" selected" if c == channel else ""}>{esc(cat["names"].get(c, c))}</option>'
                      for c in ("stable", "nightly", "community"))
    choice = versions(ext, channel)
    options = "".join(f'<option value="{esc(v)}">{esc(v or LATEST)}</option>' for v in choice)
    source = pick("b-ch", "Repository", cat["names"].get(channel, channel), places)
    version = pick("b-ver", "Version", choice[0] or LATEST, options)
    own = channel if channel in cat["names"] else "stable"
    return f"""<form class="say" id="builder" data-ext="{esc(ext['name'])}">
<span>Install {what}</span> <span>from {source}</span>
<span>at {version}</span>
</form>
<p class="say-note" id="b-note" role="status"></p>
{code(commands(cat, ext, channel, choice[0]), "b-sql")}
<details class="setup" id="b-first"{"" if own == channel else " hidden"}>
<summary>First time? Add the <span id="b-repo">{esc(cat["names"][own])}</span>
repository, once on each machine</summary>
{code(setup(cat, own), "b-setup")}
</details>"""


def page(cat, title, description, body, path):
    root = "../" if path else ""
    picture = next((SITE + address for address in card(cat, path.strip("/"))), "https://hugr-lab.com/assets/img/social-card.png")
    robots = '<meta name="robots" content="noindex">\n' if cat.get("sample") else ""
    data = {"hosts": cat["hosts"], "names": cat["names"], "extensions": {
        e["name"]: {"requires": e["requires"], "released": bool(release(e)),
                    "sources": {c: versions(e, c) for c in sources(cat, e)}}
        for e in cat["extensions"]}}
    embedded = json.dumps(data).replace("<", "\\u003c")
    sample = '<p class="sample">Sample data for tests</p>' if cat.get("sample") else ""
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{esc(title)}</title>
<meta name="description" content="{esc(description)}">
{robots}<link rel="canonical" href="{SITE}{path}">
<meta property="og:type" content="website">
<meta property="og:site_name" content="Hugr Lab">
<meta property="og:title" content="{esc(title)}">
<meta property="og:description" content="{esc(description)}">
<meta property="og:url" content="{SITE}{path}">
<meta property="og:image" content="{picture}">
<meta name="twitter:card" content="summary_large_image">
<link rel="icon" href="{root}assets/favicon.svg">
<link rel="stylesheet" href="/assets/site.css">
<link rel="stylesheet" href="{asset('site.css', root)}">
<script src="/assets/site.js" defer></script>
</head>
<body>
{sample}
{cat['header']}
<main>
{body}
</main>
{cat['footer']}
<script type="application/json" id="catalog">{embedded}</script>
<script src="{asset('site.js', root)}"></script>
</body>
</html>
"""


RINGS = ('<svg class="rings" viewBox="780 200 330 480" aria-hidden="true"><g fill="none" stroke-width="50">'
         '<circle cx="940" cy="370" r="129" class="r1"/>'
         '<path d="M988.7 396.2 A129 129 0 1 1 836.4 569.3" class="r2"/></g>'
         '<circle cx="988.7" cy="396.2" r="46" class="r3"/></svg>')


SOON = '<span class="soon">Soon</span>'  # in place of a release


def released(ext):
    """The cell of the hugr column."""
    shown = release(ext)
    if not shown and not ext["stable"]:
        return SOON
    kind = "" if shown else "<small>Release candidate</small>"
    shown = shown or ext["stable"][0]
    return f'{esc(shown["version"])}{kind}<small>{esc(shown["date"])}</small>'


def loaded(cat, ext):
    """Downloads last week by repository, [(name, number)]; ours only when they were counted."""
    ours = ext.get("downloads") or {}
    found = [(cat["names"][c], ours[c]) for c in ("stable", "nightly") if c in ours and ext[c]]
    return found + ([("community", ext["community"]["downloads"])] if ext["community"] else [])


def index(cat):
    first = min(cat["extensions"], key=lambda e: not release(e))  # the first one with a release
    end = "index.html" if cat.get("preview") else ""
    rows = []
    for ext in cat["extensions"]:
        name = esc(ext["name"])
        night = (f'<code>{esc(ext["nightly"][0]["version"][:7])}</code><small>{esc(ext["nightly"][0]["date"])}</small>'
                 if ext["nightly"] else '<span class="none">None</span>')
        plats = "".join(f"<li>{label}<small>{esc(', '.join(archs(ext, key)))}</small></li>"
                        for key, label in OS_NAMES if archs(ext, key)) or '<li class="none">None yet</li>'
        counts = "".join(f"<li>{number(count)} <small>{esc(repo)}</small></li>" for repo, count in loaded(cat, ext))
        counts = f'<ul class="counts">{counts}</ul>' if counts else '<span class="none">No figures</span>'
        rows.append(f"""<tr><th scope="row"><a href="{name}/{end}">{name}</a><p>{esc(ext['description'])}</p>
<small>License: {esc(ext['license'])}</small></th>
<td data-l="hugr">{released(ext)}</td><td data-l="hugr_nightly">{night}</td>
<td data-l="Runs on"><ul class="plats">{plats}</ul></td>
<td class="n" data-l="Downloads last week">{counts}</td></tr>""")
    prints = "".join(f"<div><dt>{esc(cat['names'][channel])}, {use}</dt><dd><code>{esc(value)}</code></dd></div>"
                     for channel, pair in cat["keys"].items() for use, value in zip(("in use", "spare"), pair))
    counted = ("; ours are the downloads by DuckDB in the last seven full days, updates included"
               if any(e.get("downloads") for e in cat["extensions"]) else "")
    host = cat["hosts"]["stable"]
    by_host = f"CREATE EXTENSION REPOSITORY {host};\nINSTALL {first['name']} FROM {host};"
    body = f"""<section class="hero"><div class="in">{RINGS}
<h1>DuckDB extensions, signed by Hugr Lab</h1>
{builder(cat, first, True)}
<p class="fine">The hugr repositories need DuckDB 2.0 or later. Keep their name in <code>LOAD</code>: without it DuckDB
looks only among its own and the community extensions.</p>
</div></section>
<section class="in list" id="extensions">
<h2>All extensions</h2>
<table><thead><tr><th scope="col">Extension</th><th scope="col">hugr</th><th scope="col">hugr_nightly</th>
<th scope="col">Runs on</th>
<th scope="col" class="n">Downloads<small>last week</small></th></tr></thead>
<tbody>
{chr(10).join(rows)}
</tbody></table>
<p class="foot">Updated {esc(cat['updated'])}, built for DuckDB {esc(cat['duckdb'])}. Community figures are
<a href="https://community-extensions.duckdb.org/downloads-last-week.json">DuckDB's own</a>{counted}. What builds and
signs all this is <a href="https://github.com/hugr-lab/extensions">on GitHub</a>.</p>
</section>
<section class="two"><div class="in">
<div><h2>Which repository</h2>
<p><b>hugr</b> carries releases. A published version never changes and is never removed, so
<code>VERSION</code> keeps working. Add it once on each machine:</p>
{code(setup(cat, "stable"))}
<p><b>hugr_nightly</b> carries the main branch of each extension, built for the latest DuckDB release. The last 30 builds
stay available. Use it to try a fix before its release:</p>
{code(setup(cat, "nightly"))}
<p><b>community</b> is DuckDB's own repository. It needs no setup, and may get a release later than hugr.</p>
<p>To move to the newest build of everything you have installed, run <code>UPDATE EXTENSIONS;</code></p></div>
<div id="keys"><h2>What DuckDB trusts</h2>
<p><code>CREATE EXTENSION REPOSITORY</code> stores our public keys on your machine. From then on DuckDB refuses any file
from here that one of them did not sign.</p>
<p>Each repository has its own two keys: one in use and one spare. <code>CREATE EXTENSION REPOSITORY</code> answers with
their fingerprints, which have to be these:</p>
<dl class="prints">{prints}</dl>
<p>The <code>SET</code> allows adding a repository by its address, in this session only. From DuckDB 2.0.1 you can do
without it and add the repository by its host. The host is then its name:</p>
{code(by_host)}
</div></div></section>"""
    return page(cat, "DuckDB extensions by Hugr Lab",
                "Signed DuckDB extensions by Hugr Lab: SQL Server, DuckLake, secrets, access control and more.", body, "")


def detail(cat, ext):
    name = esc(ext["name"])
    rows = "".join(
        f'<tr><th scope="row"><code>{esc(v["version"])}</code></th>'
        f'<td>{label}{", release candidate" if candidate(v) else ""}</td>'
        f'<td>{esc(v["date"])}</td></tr>'
        for key, label in cat["names"].items() for v in ext[key])
    plats = "".join(f"<div><dt>{label}</dt><dd>{esc(', '.join(archs(ext, key)) or 'Not built')}</dd></div>"
                    for key, label in OS_NAMES)
    com = ext["community"]
    if com:
        version = f" at version {esc(com['version'])}" if com["version"] else ""
        community = (f'<p>{"Also in" if newest(ext) else "In"} DuckDB\'s community repository{version}, downloaded {number(com["downloads"])} times last '
                     f'week.</p>')
    else:
        community = "<p>Not in DuckDB's community repository yet.</p>"
    own = [f"{number(count)} times from {esc(repo)}" for repo, count in loaded(cat, ext) if repo != "community"]
    own = f"<h2>From us</h2><p>Downloaded {' and '.join(own)} last week, updates included.</p>" if own else ""
    example = f'<h2>{"Try it" if sources(cat, ext) else "Example"}</h2>{code(ext["example"])}' if ext["example"] else ""
    note = f'<p class="note">{esc(ext["note"])}</p>' if ext["note"] else ""
    docs = f'<a href="{esc(ext["docs"])}">Documentation</a>' if ext["docs"] else ""
    install = builder(cat, ext, False) if sources(cat, ext) else '<p class="lead">It cannot be installed yet.</p>'
    table = f"""<h2>Versions</h2>
<table class="versions"><thead><tr><th scope="col">Version</th><th scope="col">Repository</th>
<th scope="col">Built</th></tr></thead>
<tbody>{rows}</tbody></table>""" if rows else ""
    home = "../index.html" if cat.get("preview") else "../"
    body = f"""<section class="hero small"><div class="in">
<p class="back"><a href="{home}">All extensions</a></p>
<h1>{name}{'' if ext['stable'] or ext['community'] else ' ' + SOON}</h1><p class="lead">{esc(ext['description'])}</p>
{install}
</div></section>
{told(cat, ext)[0]}
<section class="in split"><div>
{note}{example}
{table}
</div><aside>
<p class="links">{docs}<a href="https://github.com/{esc(ext['repo'])}">Source on GitHub</a></p>
<dl>{plats}<div><dt>License</dt><dd>{esc(ext['license'])}</dd></div></dl>
{own}<h2>From community</h2>{community}
</aside></section>"""
    return page(cat, f"{ext['name']}, a DuckDB extension by Hugr Lab", ext["description"], body,
                f"{ext['name']}/")


def fingerprint(folder):
    """One hash of all files."""
    total = hashlib.sha256()
    for path in sorted(os.path.join(d, name) for d, _, names in os.walk(folder) for name in names):
        if os.path.relpath(path, folder) != "build.txt":
            with open(path, "rb") as f:
                total.update(f"{os.path.relpath(path, folder)} {hashlib.sha256(f.read()).hexdigest()}\n".encode())
    return total.hexdigest()


def load(folder):
    with open(os.path.join(folder, "catalog.json"), encoding="utf-8") as f:
        cat = json.load(f)
    for part in ("header", "footer"):
        with open(os.path.join(folder, part + ".html"), encoding="utf-8") as f:
            cat[part] = f.read().strip()
    cat["pages"] = os.path.join(folder, "pages")
    return cat


def write(cat, out):
    """Writes the site and returns the number of its pages."""
    shutil.copytree(os.path.join(HERE, "assets"), os.path.join(out, "assets"), dirs_exist_ok=True)
    pages = {"index.html": index(cat)}
    for ext in cat["extensions"]:
        pages[os.path.join(ext["name"], "index.html")] = detail(cat, ext)
    pages["sitemap.xml"] = ('<?xml version="1.0" encoding="UTF-8"?>\n'
                            '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
                            + "".join(f"<url><loc>{SITE}{path[:-len('index.html')]}</loc></url>\n" for path in pages)
                            + "</urlset>\n")
    for ext in cat["extensions"]:
        for address, path in {**told(cat, ext)[1], **card(cat, ext["name"])}.items():
            os.makedirs(os.path.dirname(os.path.join(out, address)), exist_ok=True)
            shutil.copyfile(path, os.path.join(out, address))
    for path, text in pages.items():
        path = os.path.join(out, path)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
    with open(os.path.join(out, "build.txt"), "w", encoding="ascii") as f:
        f.write(fingerprint(out) + "\n")  # tells whether the site on the server is this one
    return len(pages) - 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("data")
    parser.add_argument("out")
    parser.add_argument("--preview", action="store_true",
                        help="link to index.html, for opening the files directly")
    args = parser.parse_args()
    cat = load(args.data)
    cat["preview"] = args.preview
    print(f"{write(cat, args.out)} pages in {args.out}")


if __name__ == "__main__":
    main()
