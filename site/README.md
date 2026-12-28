# The site

`python3 site/build.py site/sample/catalog.json dist` builds it (Python's standard library only); `--channel nightly`
preselects `hugr_nightly`. `sample/catalog.json` shows the shape of the catalogue the publication will write. Its download
figures for hugr are made up, and `"sample": true` puts a notice on every page.

The site lives at https://hugr-lab.com/extensions/. `--preview` links to `index.html`, for opening the files directly.
`"soon": true` holds back the releases of an extension that is not announced yet.

`python3 site/test_build.py` checks the built pages. The SQL is written twice, by `build.py` for the first view and by
`assets/site.js` after a choice: change both.

Fonts: Manrope and JetBrains Mono, SIL Open Font License (`assets/OFL-*.txt`).
