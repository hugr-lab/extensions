"""The longer text on the page of an extension, written in a small part of Markdown.

A folder has page.md, nightly.md or both, and images/*.png. The rules for authors are in
plugins/extension-docs/skills/extension-docs/SKILL.md. Whatever the rules do not name is an error and never HTML: the text
comes from other repositories and is shown on hugr-lab.com."""
import hashlib
import html
import os
import re
import struct

COLUMN, LINE = 50, 85  # characters of code that fit into half of the page and into all of it
TEXT_SIZE, IMAGE_SIZE, IMAGES = 20_000, 1_000_000, 10
FIELDS = {"description": 160, "license": 40, "docs": 200, "note": 200}
IMAGE = re.compile(r"images/[a-z0-9][a-z0-9_-]*\.png")
LAST = "Good to know"  # what is new in nightly comes before this section


class PageError(Exception):
    def __init__(self, line, message):
        super().__init__(message)
        self.line = line


def fields(text):
    """The lines between --- at the top, and the rest with the number of its first line."""
    lines = text.split("\n")
    if lines[0] != "---" or "---" not in lines[1:]:
        raise PageError(1, "page.md starts with its fields between two lines of ---")
    end = lines.index("---", 1)
    found = {}
    for number, line in enumerate(lines[1:end], 2):
        key, colon, value = line.partition(":")
        value = value.strip()
        if not colon or key not in FIELDS or key in found:
            raise PageError(number, f"expected one each of {', '.join(FIELDS)}")
        if len(value) > FIELDS[key]:
            raise PageError(number, f"{key} is longer than {FIELDS[key]} characters")
        if key == "docs" and value and not re.fullmatch(r"https://[^\s\"'<>]+", value):
            raise PageError(number, "docs is an https:// address")
        found[key] = value
    for key in ("description", "license"):
        if not found.get(key):
            raise PageError(1, f"{key} is missing")
    return {key: found.get(key, "") for key in FIELDS}, "\n".join(lines[end + 1:]), end + 2


def inline(text, number):
    """Code, bold and links; everything else is plain text."""
    out = []
    for i, piece in enumerate(re.split(r"`([^`]+)`", text)):
        if i % 2:
            out.append(f"<code>{html.escape(piece)}</code>")
            continue
        if re.search(r"</?[a-zA-Z!]", piece):
            raise PageError(number, "no HTML; put code between backticks")
        out.append(html.escape(piece))
    text = re.sub(r"\[([^\[\]]+)\]\((https://[^\s()]+)\)", r'<a href="\2">\1</a>', "".join(out))
    text = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", text)
    prose = re.sub(r"<code>.*?</code>|<a href=[^>]*>", "", text)
    if "](" in prose:
        raise PageError(number, "a link is [text](https://...)")
    if "*" in prose or "`" in prose:
        raise PageError(number, "only **bold** and `code` can be marked in a text")
    return text


def blocks(text, first=1):
    """[(kind, line number, content)]"""
    lines, found, i = text.split("\n"), [], 0
    while i < len(lines):
        line, number = lines[i].rstrip(), first + i
        i += 1
        if not line:
            continue
        if line.startswith("```"):
            start = i
            while i < len(lines) and lines[i].rstrip() != "```":
                if len(lines[i]) > LINE:
                    raise PageError(first + i, f"a line of code is longer than {LINE} characters")
                i += 1
            if i == len(lines):
                raise PageError(number, "the code has no end")
            found.append(("code", number, "\n".join(x.rstrip() for x in lines[start:i])))
            i += 1
        elif line == "---":
            found.append(("end", number, ""))
        elif heading := re.match(r"(##|###) (.+)", line):
            found.append(("h2" if heading[1] == "##" else "h3", number, inline(heading[2], number)))
        elif picture := re.fullmatch(r'!\[([^\]]+)\]\(([^\s)]+)(?: "([^"]+)")?\)', line):
            if not IMAGE.fullmatch(picture[2]):
                raise PageError(number, "a picture is ![what it shows](images/name.png)")
            found.append(("image", number, picture.groups()))
        elif re.match(r"(#|>|\||!\[|\s|[*+] |~~~)", line):
            raise PageError(number, "not in the rules: use ##, ###, text, '- ' or '1. ' lists, ``` code and pictures")
        else:
            item = re.compile(r"- (.+)" if line.startswith("- ") else r"\d+\. (.+)")
            texts = []
            i -= 1
            while i < len(lines) and lines[i].strip() and not lines[i].startswith(("```", "#", "![")):
                started = item.match(lines[i])
                if started or not texts:
                    texts.append([first + i, started[1] if started else lines[i]])
                elif re.match(r"\s+(- |\d+\. )", lines[i]):
                    raise PageError(first + i, "no lists within lists")
                else:
                    texts[-1][1] += "\n" + lines[i].strip()
                i += 1
            kind = "p" if not item.match(line) else "ul" if line.startswith("- ") else "ol"
            found.append((kind, number, [inline(t, n) for n, t in texts]))
    return found


def size(path):
    """Width and height of a PNG file."""
    with open(path, "rb") as f:
        head = f.read(24)
    if head[:8] != b"\x89PNG\r\n\x1a\n" or head[12:16] != b"IHDR":
        raise PageError(1, f"{os.path.basename(path)} is not a PNG file")
    return struct.unpack(">II", head[16:24])


def picture_name(path):
    """The name on the site: with a hash, as browsers keep pictures."""
    with open(path, "rb") as f:
        digest = hashlib.sha256(f.read()).hexdigest()[:10]
    return f"{os.path.basename(path)[:-len('.png')]}-{digest}.png"


class Story:
    """page.md or nightly.md of a folder: .fields, .sections [(title, HTML)] and .images {name on the site: file}."""

    def __init__(self, folder, name, code, address=""):
        self.folder, self.code, self.address, self.images = folder, code, address, {}
        with open(os.path.join(folder, name), encoding="utf-8") as f:
            text = f.read()
        if len(text) > TEXT_SIZE:
            raise PageError(1, f"longer than {TEXT_SIZE} characters")
        self.fields, first = {}, 1
        if name == "page.md":
            self.fields, text, first = fields(text)
        parts = []
        for block in blocks(text, first):
            if block[0] == "h2":
                if name != "page.md":
                    raise PageError(block[1], "nightly.md has no ##: it is one section, 'New in nightly'")
                parts.append((block[2], []))
            elif not parts and name == "page.md":
                raise PageError(block[1], "the text starts with a ## heading")
            else:
                if not parts:
                    parts.append(("", []))
                parts[-1][1].append(block)
        if name == "page.md" and not parts:
            raise PageError(first, "there is no text")
        self.sections = [(title, self.section(title, found)) for title, found in parts]

    def image(self, name, line):
        path = os.path.join(self.folder, name)
        if not os.path.isfile(path):
            raise PageError(line, f"{name} is not there")
        if os.path.getsize(path) > IMAGE_SIZE:
            raise PageError(line, f"{name} is larger than {IMAGE_SIZE // 1000} KB")
        width, height = size(path)
        self.images[picture_name(path)] = path
        if len(self.images) > IMAGES:
            raise PageError(line, f"more than {IMAGES} pictures")
        return width, height

    def figure(self, block):
        alt, name, caption = block[2]
        width, height = self.image(name, block[1])
        path = self.address + picture_name(os.path.join(self.folder, name))
        text = f"\n<figcaption>{html.escape(caption)}</figcaption>" if caption else ""
        return (f'<figure><img src="{html.escape(path)}" width="{width}" height="{height}" '
                f'alt="{html.escape(alt)}">{text}</figure>')

    def one(self, block):
        kind, _, content = block
        if kind == "code":
            return self.code(content)
        if kind == "p":
            return f"<p>{content[0]}</p>"
        if kind in ("ul", "ol"):
            style = "gains" if kind == "ul" and all(item.startswith("<b>") for item in content) else "facts"
            return f'<{kind} class="{style}">\n' + "\n".join(f"<li>{item}</li>" for item in content) + f"\n</{kind}>"
        return self.figure(block) if kind == "image" else f"<{kind}>{content}</{kind}>" if kind == "h3" else ""

    def section(self, title, found):
        head = [f"<h2>{title}</h2>"] if title else []
        tall = [b for b in found if b[0] == "image" and self.image(b[2][1], b[1])[0] < self.image(b[2][1], b[1])[1]]
        if tall:  # beside the text
            if len(tall) > 1:
                raise PageError(tall[1][1], "one tall picture in a section")
            text = head + [self.one(b) for b in found if b is not tall[0]]
            return '<div class="shot">\n<div>\n' + "\n".join(text) + f"\n</div>\n{self.one(tall[0])}\n</div>"
        out, i = head, 0
        while i < len(found):
            groups = []
            while i < len(found) and found[i][0] == "h3":
                end = next((k for k in range(i + 1, len(found)) if found[k][0] in ("h3", "end")), len(found))
                groups.append(found[i:end])
                i = end
            narrow = all(len(line) <= COLUMN for g in groups for b in g if b[0] == "code" for line in b[2].split("\n"))
            for k in range(0, len(groups), 2):
                pair = ["\n".join(self.one(b) for b in g) for g in groups[k:k + 2]]
                if narrow and len(pair) == 2:
                    out.append('<div class="steps">\n' + "\n".join(f"<div>{g}</div>" for g in pair) + "\n</div>")
                else:
                    out += pair
            if not groups:
                out.append(self.one(found[i]))
                i += 1
        return "\n".join(x for x in out if x)


def card(folder):
    """The picture that a shared link shows, if there is one."""
    path = os.path.join(folder, "images", "card.png")
    if not os.path.isfile(path):
        return None
    if size(path) != (1200, 627) or os.path.getsize(path) > IMAGE_SIZE:
        raise PageError(1, f"images/card.png is 1200x627 and at most {IMAGE_SIZE // 1000} KB")
    return path


def together(page, news, release):
    """The sections of the page, with what is new in nightly before 'Good to know'."""
    sections = list(page.sections)
    if news and news.sections:
        text = ("<h2>New in nightly</h2>\n"
                f"<p>Version {html.escape(release.lstrip('v'))} does not have this. Choose <code>hugr_nightly</code> above "
                f"to try it now.</p>\n{news.sections[0][1]}")
        at = next((i for i, (title, _) in enumerate(sections) if title == LAST), len(sections))
        sections.insert(at, ("New in nightly", text))
    return '<section class="in story">\n' + "\n".join(text for _, text in sections) + "\n</section>"
