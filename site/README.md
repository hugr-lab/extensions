# The site

https://hugr-lab.com/extensions/, uploaded by the workflow `Site` while the repository variable `SITE_IONOS` is `true`.

```bash
python3 site/collect.py data        # what is published now, and the header and footer of hugr-lab.com
python3 site/build.py data dist     # the pages; --preview links to index.html, for opening the files directly
python3 site/test_build.py          # without network, on site/sample
```

- `extensions.json` holds the texts, in the order of the page. An extension has to be there before its first build is
  published, or `collect.py` fails and the site stays as it was.
- `pages/<name>.html`, if there is one, is the longer text on the page of an extension: plain HTML, with `<sql>` around code
  and `asset:file.png` for a picture from `assets/`. `assets/<name>-card.png` (1200x627) is what a shared link shows.
- Versions, dates and platforms come from the `index.json` of each repository. What has no release is marked "Soon".
- The SQL is written twice, by `build.py` for the first view and by `assets/site.js` after a choice: change both.
- `/assets/site.css` and `/assets/site.js` belong to hugr-lab.com. Its security policy allows nothing from other hosts.

Fonts: Manrope and JetBrains Mono, SIL Open Font License (`assets/OFL-*.txt`).
