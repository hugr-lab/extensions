#!/usr/bin/env python3
"""Checks the page of an extension in its own repository: site/check.py docs/extension-page [--preview <out> <name>]

--preview also writes the page as it will look, into a folder to open in a browser."""
import argparse
import os
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import build  # noqa: E402
import story  # noqa: E402


def errors(folder):
    found = []
    for name in ("page.md", "nightly.md"):
        path = os.path.join(folder, name)
        if not os.path.isfile(path):
            if name == "page.md":
                found.append((path, 1, "it is missing"))
            continue
        try:
            story.Story(folder, name, str)
        except story.PageError as e:
            found.append((path, e.line, e))
    try:
        story.card(folder)
    except story.PageError as e:
        found.append((os.path.join(folder, "images", "card.png"), 1, e))
    return found


def preview(folder, out, name):
    cat = build.load(os.path.join(HERE, "sample"))
    ext = next((e for e in cat["extensions"] if e["name"] == name), None)
    if ext is None:
        sys.exit(f"{name} is not in site/sample/catalog.json")
    ext.update(story.Story(folder, "page.md", str).fields, example="")
    if os.path.isfile(os.path.join(folder, "nightly.md")) and not build.release(ext):  # it is shown beside a release only
        ext["stable"] = [{"version": "v0.0.0", "date": "2026-01-01", "platforms": ["linux_amd64"]}]
    cat.update(preview=True, extensions=[ext] + [e for e in cat["extensions"] if e["name"] in ext["requires"]],
               pages=os.path.join(out, "texts"))
    for kind in ("release", "nightly"):
        shutil.copytree(folder, os.path.join(cat["pages"], name, kind), dirs_exist_ok=True)
    build.write(cat, out)
    for path in (os.path.join(out, "index.html"), os.path.join(out, name, "index.html")):
        with open(path, encoding="utf-8") as f:
            text = f.read()
        with open(path, "w", encoding="utf-8") as f:
            f.write(text.replace('="/', '="https://hugr-lab.com/'))
    print(os.path.join(out, name, "index.html"))


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("folder")
    parser.add_argument("--preview", nargs=2, metavar=("OUT", "NAME"))
    args = parser.parse_args()
    found = errors(args.folder)
    for path, line, message in found:
        print(f"::error file={path},line={line}::{message}" if os.environ.get("GITHUB_ACTIONS") else
              f"{path}:{line}: {message}")
    if found:
        sys.exit(1)
    print("The page follows the rules")
    if args.preview:
        preview(args.folder, *args.preview)


if __name__ == "__main__":
    main()
