---
name: extension-docs
description: Which documentation of a hugr-lab DuckDB extension to update and when, and how to write its page on hugr-lab.com/extensions (docs/extension-page). Use in a hugr-lab extension repository before opening a pull request that changes what users see (SQL, functions, settings, errors, platforms, requirements, limits), when preparing a release or a release candidate, when a published text turns out to be wrong, and when creating or editing docs/extension-page.
---

# Documentation of a hugr-lab extension

There are up to four texts. Each has its own moment.

| Text | For whom | Shown |
|---|---|---|
| `website/docs/` | users who look something up | the site of the documentation, by version |
| `CHANGELOG.md`, where the repository has one | users who update | GitHub |
| `docs/extension-page/page.md` | people who decide whether to install it | hugr-lab.com/extensions, **from the tag of the latest release** |
| `docs/extension-page/nightly.md` | people who may try nightly | the same page, section "New in nightly", **from the commit that nightly was built from** |

The site is rebuilt after every publication and once a day. Nobody copies texts by hand.

## What to do when

**A pull request changes what users see.** In the same pull request:
1. Update the pages in `website/docs/` that it makes wrong or incomplete.
2. Add a line to `CHANGELOG.md` if there is one.
3. If it is a reason to install or to try the extension, add it to `nightly.md`. Most changes are not.
4. Leave `page.md` alone: it describes the release. Exception: while there is no release, `page.md` is shown from nightly
   and describes `main`; `nightly.md` is then not shown.

A change that users do not see needs none of this.

**A release, before the tag.** The tag publishes `page.md` as it is at that commit, and it cannot be changed afterwards.
1. Move what the release contains from `nightly.md` to `page.md`, and leave `nightly.md` empty or delete it.
2. Read all of `page.md` against the release: requirements, limits, tested versions, "not yet" sentences.
3. Run every example of `page.md` with a build of the release commit.
4. Finish `CHANGELOG.md`, and the versioned documentation if this repository keeps versions as files.

**A release candidate.** Change nothing: the page stays that of the latest release.

**After the release.** Stable is published every hour. Then look at https://hugr-lab.com/extensions/ and the extension's
page: version, text, pictures.

**A published text is wrong.** Fix `main` first. For the page of a release that is out, open a pull request in
`hugr-lab/extensions` that adds `site/pages/<name>@<tag>/page.md`, a full corrected copy with its `images/`. It is used only
while that tag is the latest release. For the documentation, follow the repository's own way, for example
`website/corrections/`.

The owner sets tags, merges, announces and publishes to DuckDB's community repository. Ask; do not do it on your own.

## Rules for the page

`docs/extension-page/` holds `page.md`, optionally `nightly.md`, and `images/`.

```markdown
---
description: One sentence, at most 160 characters. It is also shown in the list of extensions.
license: MIT
docs: https://hugr-lab.com/docs/example/
note: Optional. One sentence that everybody has to know before installing.
---

## What it is good for, as a headline

One paragraph.

### First example

...
```

- Only `description` and `license` are required.
- `page.md` starts with `##`. `nightly.md` has no fields and no `##`: it is one section, whose title and first sentence
  ("Version 0.3.0 does not have this...") the site adds.
- Allowed: `##`, `###`, paragraphs, lists without nesting (`- ` and `1. `), code between ```` ``` ````, `**bold**`,
  `` `code` ``, `[text](https://...)`, pictures. No HTML, tables, quotes or italics: the check refuses them.
- Two or more `###` in a row stand in two columns if every line of their code has at most 50 characters, else below each
  other. A line of code has at most 85. A line with `---` ends the columns.
- A list whose items all start with `**bold**` becomes the grid of advantages. Any other list has bullets.
- "New in nightly" is placed before the section `## Good to know`, or at the end if there is none.
- `![What the picture shows](images/name.png "Caption")` on a line of its own. Only PNG, at most 1 MB each. A picture
  taller than wide stands beside the text of its section.
- `images/card.png`, 1200x627, is what a shared link shows. Optional.

How to write it:
- Plain, short English. Start with what the reader can do, not with how it is built.
- The usual order: two examples, "What you get", what it takes to set up, "Good to know" with the limits.
- Do not repeat `INSTALL` and `LOAD`, versions, platforms or downloads: the site shows them above and below.
- State only what was tested, and say what was not. No version numbers for things to come.
- Never real hosts, names, passwords or keys.

## Check it

```bash
git clone --depth 1 https://github.com/hugr-lab/extensions <temporary folder>
python3 <temporary folder>/site/check.py docs/extension-page
python3 <temporary folder>/site/check.py docs/extension-page --preview <output folder> <extension name>
```

The preview has the text and the pictures as they will look, but sample versions. In the repository's CI the same check is:

```yaml
name: Extension page
on:
  push:
    branches: [main]
    paths: [docs/extension-page/**]
  pull_request:
    paths: [docs/extension-page/**]
permissions:
  contents: read
jobs:
  check:
    uses: hugr-lab/extensions/.github/workflows/check-page.yml@main
```

## A repository that does not have the page yet

1. Copy `site/pages/<name>/` of `hugr-lab/extensions` to `docs/extension-page/`, if it is there. Otherwise write one.
2. Compare it with the current `main`, check it, and add the workflow above.
3. Add to `CLAUDE.md`:

```markdown
## Documentation for users

Which text to update and when (docs site, changelog, the page on hugr-lab.com/extensions) is in the skill
`extension-docs:extension-docs`. Use it before a pull request that changes what users see and before a release. If you do
not have it, ask the user to install it:
`claude plugin marketplace add hugr-lab/extensions && claude plugin install extension-docs@hugr-lab`
```
