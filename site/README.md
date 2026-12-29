# The site

https://hugr-lab.com/extensions/, uploaded by the workflow `Site` while the repository variable `SITE_IONOS` is `true`.

```bash
python3 site/collect.py data        # what is published now, and the header and footer of hugr-lab.com
python3 site/build.py data dist     # the pages; --preview links to index.html, for opening the files directly
python3 site/test_build.py          # without network, on site/sample
```

- `extensions.json` lists the extensions in the order of the page, with the texts of those that have no page. An extension has
  to be there before its first build is published, or `collect.py` fails and the site stays as it was.
- `pages/<name>/` is the longer text of an extension: `page.md`, `nightly.md`, `images/`. The rules are in
  [the skill for agents](../plugins/extension-docs/skills/extension-docs/SKILL.md); `check.py` checks them.
- While the repository variable `SITE_REPOSITORIES` is `true`, the same files are taken from `docs/extension-page/` of each
  extension's repository: `page.md` from the latest release, `nightly.md` from the commit of the nightly build. Ours are
  then used only where a repository has none at that commit. A text that breaks the rules makes the run red; the page
  shows the one of the release before it.
- `pages/<name>@<tag>/` corrects the page of a release that is out. It is used while that tag is the latest release.
- Versions, dates and platforms come from the `index.json` of each repository. What has no release is marked "Soon".
- Downloads from our repositories come from Cloudflare's own analytics (`downloads.py`): sums by file, for the last seven
  full days, of what DuckDB itself fetched. That needs the secret `CLOUDFLARE_ANALYTICS_TOKEN` (permission Zone, Analytics,
  Read, for hugr-lab.com only) and the variable `CLOUDFLARE_ZONE_ID`; without the secret the pages show the community's
  figures alone. The install test of each publication is counted too. The privacy policy has to mention the counting
  before the secret is set.
- The SQL is written twice, by `build.py` for the first view and by `assets/site.js` after a choice: change both.
- `/assets/site.css` and `/assets/site.js` belong to hugr-lab.com. Its security policy allows nothing from other hosts.

Fonts: Manrope and JetBrains Mono, SIL Open Font License (`assets/OFL-*.txt`).
