#!/usr/bin/env python3
"""Builds the static site: site/build.py <catalog.json> <out> [--channel nightly] [--preview]

One page for the catalogue and one for each extension. Python's standard library only."""
import argparse
import hashlib
import html
import json
import os
import shutil

HERE = os.path.dirname(os.path.abspath(__file__))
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
    return [ARCH[p.split("_", 1)[1]] for p in ext["platforms"] if p.startswith(system + "_")]


def setup(cat, channel):
    """The SQL that adds a repository under its short name; site.js builds the same text."""
    return ("SET allow_extension_repositories = 'allowed';\n"
            f"CREATE EXTENSION REPOSITORY {cat['names'][channel]}\n"
            f"  WITH PREFIX 'https://{cat['hosts'][channel]}/{channel}';")


def commands(cat, ext, source):
    """The SQL that installs and loads an extension; site.js builds the same text."""
    repo = cat["names"].get(source, source)
    load = "" if source == "community" else f" FROM {repo}"
    names = ext["requires"] + [ext["name"]]
    return "\n".join(f"INSTALL {name} FROM {repo};\nLOAD {name}{load};" for name in names)


def channel_of(ext, wanted):
    return wanted if ext[wanted] else "nightly" if ext["nightly"] else "stable"


def code(text, ident=""):
    attr = f' id="{ident}"' if ident else ""
    return (f'<div class="code"><pre{attr} tabindex="0">{esc(text)}</pre>'
            '<button class="copy" type="button">Copy</button></div>')


def pick(ident, label, value, options):
    """A word of the sentence: large text with the native select laid over it, so its menu keeps a normal size."""
    return (f'<span class="pick"><span aria-hidden="true">{esc(value)}</span>'
            f'<select id="{ident}" aria-label="{label}">{options}</select></span>')


def builder(cat, ext, channel, choose):
    """The sentence whose words are the controls, and the SQL it stands for."""
    if choose:
        options = "".join(f'<option{" selected" if e is ext else ""}>{esc(e["name"])}</option>'
                          for e in cat["extensions"])
        what = pick("b-ext", "Extension", ext["name"], options)
    else:
        what = f'<b>{esc(ext["name"])}</b>'
    sources = "".join(f'<option value="{c}"{" selected" if c == channel else ""}>{esc(cat["names"].get(c, c))}</option>'
                      for c in ("stable", "nightly", "community"))
    versions = "".join(f'<option value="{esc(v["version"])}">{esc(v["version"])}</option>' for v in ext[channel])
    source = pick("b-ch", "Repository", cat["names"][channel], sources)
    version = pick("b-ver", "Version", "the latest version", f'<option value="">the latest version</option>{versions}')
    return f"""<form class="say" id="builder" data-ext="{esc(ext['name'])}">
<span>Install {what}</span> <span>from {source}</span>
<span>at {version}</span>
</form>
<p class="say-note" id="b-note" role="status"></p>
{code(commands(cat, ext, channel), "b-sql")}
<details class="setup" id="b-first"><summary>First time? Add the <span id="b-repo">{esc(cat["names"][channel])}</span>
repository, once on each machine</summary>
{code(setup(cat, channel), "b-setup")}
</details>"""


def page(cat, title, description, body, path):
    root = "../" if path else ""
    end = "index.html" if cat.get("preview") else ""
    robots = '<meta name="robots" content="noindex">\n' if cat.get("sample") else ""
    data = {"hosts": cat["hosts"], "names": cat["names"], "extensions": {
        e["name"]: {"requires": e["requires"], "stable": [v["version"] for v in e["stable"]],
                    "nightly": [v["version"] for v in e["nightly"]], "community": bool(e["community"])}
        for e in cat["extensions"]}}
    embedded = json.dumps(data).replace("<", "\\u003c")
    sample = ('<p class="sample">Design preview. Nothing is published yet: the repositories do not answer, and our '
              "download figures are made up.</p>") if cat.get("sample") else ""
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
<meta property="og:image" content="https://hugr-lab.com/assets/img/social-card.png">
<meta name="twitter:card" content="summary_large_image">
<link rel="icon" href="{root}assets/favicon.svg">
<link rel="stylesheet" href="{asset('site.css', root)}">
</head>
<body>
{sample}
<header class="top"><div class="in">
<a class="logo" href="https://hugr-lab.com"><img src="{root}assets/hugr-logo.svg" alt="Hugr Lab" height="36"></a>
<nav><a href="{root + end or './'}">Extensions</a><a href="{root}{end}#keys">Keys</a>
<a href="https://github.com/hugr-lab/extensions">GitHub</a></nav>
</div></header>
<main>
{body}
</main>
<footer><div class="in"><span>Updated {esc(cat['updated'])}, built for DuckDB {esc(cat['duckdb'])}</span>
<nav><a href="https://hugr-lab.com/impressum/">Impressum</a>
<a href="https://hugr-lab.com/datenschutz/">Datenschutz</a></nav>
</div></footer>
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


def index(cat, channel):
    first = cat["extensions"][0]
    end = "index.html" if cat.get("preview") else ""
    rows = []
    for ext in cat["extensions"]:
        name = esc(ext["name"])
        stable = (f'{esc(ext["stable"][0]["version"])}<small>{esc(ext["stable"][0]["date"])}</small>'
                  if ext["stable"] else SOON)
        night = (f'<code>{esc(ext["nightly"][0]["version"][:7])}</code><small>{esc(ext["nightly"][0]["date"])}</small>'
                 if ext["nightly"] else '<span class="none">None</span>')
        plats = "".join(f"<li>{label}<small>{esc(', '.join(archs(ext, key)))}</small></li>"
                        for key, label in OS_NAMES if archs(ext, key))
        community = number(ext["community"]["downloads"]) if ext["community"] else '<span class="none">Not there</span>'
        rows.append(f"""<tr><th scope="row"><a href="{name}/{end}">{name}</a><p>{esc(ext['description'])}</p>
<small>License: {esc(ext['license'])}</small></th>
<td data-l="hugr">{stable}</td><td data-l="hugr_nightly">{night}</td>
<td data-l="Runs on"><ul class="plats">{plats}</ul></td>
<td class="n" data-l="Downloads from hugr last week">{number(ext['downloads'])}</td>
<td class="n" data-l="From community last week">{community}</td></tr>""")
    host = cat["hosts"]["stable"]
    by_host = f"CREATE EXTENSION REPOSITORY {host};\nINSTALL {first['name']} FROM {host};"
    body = f"""<section class="hero"><div class="in">{RINGS}
<h1>DuckDB extensions, signed by Hugr Lab</h1>
{builder(cat, first, channel_of(first, channel), True)}
<p class="fine">The hugr repositories need DuckDB 2.0 or later. Keep their name in <code>LOAD</code>: without it DuckDB
looks only among its own and the community extensions.</p>
</div></section>
<section class="in list" id="extensions">
<h2>All extensions</h2>
<table><thead><tr><th scope="col">Extension</th><th scope="col">hugr</th><th scope="col">hugr_nightly</th>
<th scope="col">Runs on</th><th scope="col" class="n">Downloads<small>hugr, last week</small></th>
<th scope="col" class="n">Downloads<small>community, last week</small></th></tr></thead>
<tbody>
{chr(10).join(rows)}
</tbody></table>
<p class="foot">Downloads from hugr count both of our repositories and include updates. Community figures are
<a href="https://community-extensions.duckdb.org/downloads-last-week.json">DuckDB's own</a>.</p>
</section>
<section class="two"><div class="in">
<div><h2>Which repository</h2>
<p><b>hugr</b> carries releases. A published version never changes and is never removed, so
<code>VERSION</code> keeps working.</p>
<p><b>hugr_nightly</b> carries the main branch of each extension, built for the latest DuckDB release. The last 30 builds
stay available. Use it to try a fix before its release.</p>
<p><b>community</b> is DuckDB's own repository. It needs no setup, and may get a release later than hugr.</p>
<p>To move to the newest build of everything you have installed, run <code>UPDATE EXTENSIONS;</code></p></div>
<div id="keys"><h2>What DuckDB trusts</h2>
<p><code>CREATE EXTENSION REPOSITORY</code> stores our public keys on your machine. From then on DuckDB refuses any file
from here that one of them did not sign.</p>
<p>Each repository has its own two keys: one in use and one spare.
{"Their fingerprints will be listed here once the keys exist." if cat.get("sample") else ""}</p>
<p>The <code>SET</code> allows adding a repository by its address, in this session only. From DuckDB 2.0.1 you can do
without it and add the repository by its host. The host is then its name:</p>
{code(by_host)}
</div></div></section>"""
    return page(cat, "DuckDB extensions by Hugr Lab",
                "Signed DuckDB extensions by Hugr Lab: SQL Server, DuckLake, secrets, access control and more.", body, "")


def detail(cat, ext, channel):
    name = esc(ext["name"])
    rows = "".join(
        f'<tr><th scope="row"><code>{esc(v["version"])}</code></th><td>{label}</td><td>{esc(v["date"])}</td></tr>'
        for key, label in cat["names"].items() for v in ext[key])
    plats = "".join(f"<div><dt>{label}</dt><dd>{esc(', '.join(archs(ext, key)) or 'Not built')}</dd></div>"
                    for key, label in OS_NAMES)
    com = ext["community"]
    if com:
        version = f" at version {esc(com['version'])}" if com["version"] else ""
        community = (f'<p>Also in DuckDB\'s community repository{version}, downloaded {number(com["downloads"])} times last '
                     f'week.</p>')
    else:
        community = "<p>Not in DuckDB's community repository yet.</p>"
    example = f'<h2>Try it</h2>{code(ext["example"])}' if ext["example"] else ""
    note = f'<p class="note">{esc(ext["note"])}</p>' if ext["note"] else ""
    docs = f'<a href="{esc(ext["docs"])}">Documentation</a>' if ext["docs"] else ""
    body = f"""<section class="hero small"><div class="in">
<h1>{name}{'' if ext['stable'] or ext['community'] else ' ' + SOON}</h1><p class="lead">{esc(ext['description'])}</p>
{builder(cat, ext, channel_of(ext, channel), False)}
</div></section>
<section class="in split"><div>
{note}{example}
<h2>Versions</h2>
<table class="versions"><thead><tr><th scope="col">Version</th><th scope="col">Repository</th>
<th scope="col">Published</th></tr></thead>
<tbody>{rows}</tbody></table>
</div><aside>
<p class="links">{docs}<a href="https://github.com/{esc(ext['repo'])}">Source on GitHub</a></p>
<dl>{plats}<div><dt>License</dt><dd>{esc(ext['license'])}</dd></div>
<div><dt>Downloads last week</dt><dd>{number(ext['downloads'])} from hugr, updates included</dd></div></dl>
<h2>From community</h2>{community}
</aside></section>"""
    return page(cat, f"{ext['name']}, a DuckDB extension by Hugr Lab", ext["description"], body,
                f"{ext['name']}/")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("catalog")
    parser.add_argument("out")
    parser.add_argument("--preview", action="store_true",
                        help="link to index.html, for opening the files directly")
    parser.add_argument("--channel", choices=("stable", "nightly"), default="stable")
    args = parser.parse_args()
    with open(args.catalog, encoding="utf-8") as f:
        cat = json.load(f)
    cat["preview"] = args.preview
    for ext in cat["extensions"]:
        if ext.get("soon"):  # released, but not announced yet
            ext["stable"] = []
    absent = [e["name"] for e in cat["extensions"] if not e["stable"] and not e["nightly"]]
    if absent:
        parser.error(f"in neither of our repositories: {', '.join(absent)}")
    shutil.copytree(os.path.join(HERE, "assets"), os.path.join(args.out, "assets"), dirs_exist_ok=True)
    pages = {"index.html": index(cat, args.channel)}
    for ext in cat["extensions"]:
        pages[os.path.join(ext["name"], "index.html")] = detail(cat, ext, args.channel)
    pages["sitemap.xml"] = ('<?xml version="1.0" encoding="UTF-8"?>\n'
                            '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
                            + "".join(f"<url><loc>{SITE}{path[:-len('index.html')]}</loc></url>\n" for path in pages)
                            + "</urlset>\n")
    for path, text in pages.items():
        path = os.path.join(args.out, path)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
    print(f"{len(pages) - 1} pages in {args.out}")


if __name__ == "__main__":
    main()
