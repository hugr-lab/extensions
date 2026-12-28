# Spec 001: two static extension repositories, stable and nightly

- **Status**: accepted 2026-12-28, not implemented
- **Date**: 2026-12-28
- **Author**: hugr-lab

## Summary

hugr-lab's DuckDB extensions are served from two static repositories in Cloudflare R2, signed with hugr-lab's own keys and
described by a generated site. DuckDB 2.0 installs from them without `-unsigned`.

## Decisions

- Two repositories: `extensions.hugr-lab.com` (stable) and `extensions-nightly.hugr-lab.com` (nightly).
- Stable is published from releases. The tag `v*` is the approval; there is no further confirmation.
- Nightly is each extension's `main`, built for the latest DuckDB release.
- This repository fetches finished builds and signs them. The extensions' repositories get no key and no access to R2.
- Signing keys live in GitHub for now, not in a KMS.
- `INSTALL .. FROM .. VERSION ..` works.
- Submissions to DuckDB's community repository go on as before, by hand. Nothing here automates them.

## What a user types

```sql
-- once on each machine
SET allow_extension_repositories = 'allowed';
CREATE EXTENSION REPOSITORY hugr WITH PREFIX 'https://extensions.hugr-lab.com/stable';

INSTALL mssql FROM hugr;
INSTALL mssql FROM hugr VERSION 'v0.3.0';
LOAD mssql FROM hugr;
```

- The short names are `hugr` and `hugr_nightly` (owner, 2026-12-28): a host repeated in every statement reads badly.
- The `SET` is needed only to create the repository. Later sessions install and load without it, and both repositories
  work side by side. Checked on 2.0.1.
- DuckDB 2.0.1 also takes `CREATE EXTENSION REPOSITORY extensions.hugr-lab.com`, without the `SET`; the host is then the
  name. The site mentions it as the second way.
- The version is quoted: `VERSION v0.3.0` is a parser error. Checked on 2.0.1.
- `LOAD mssql` without `FROM` does not find an extension installed from here. Checked on 2.0.1.

## Layout

One bucket per host. `<ch>` is `stable` or `nightly`.

```text
/.well-known/duckdb-extension-repo.json          {"version": 1, "repository_url": "https://<host>/<ch>"}
/index.json                                      the catalogue
/<ch>/.well-known/duckdb-extension-repo.json     {"version": 1, "signature_keys": [current, spare]}
/<ch>/<duckdb>/<platform>/<name>.duckdb_extension.gz                     the current build
/<ch>/<name>/<version>/<duckdb>/<platform>/<name>.duckdb_extension.gz    every version
```

- `<version>` is the one in the file's footer: the tag in stable (`v0.3.0`), the commit in nightly.
- A versioned path is never overwritten. Nothing is deleted from stable. Nightly keeps the last 30 builds of an extension.
- Current files for older DuckDB versions stay: one 404 fails a user's whole `UPDATE EXTENSIONS`.
- Caching: `no-cache` for `.well-known`, current builds and the site; `immutable` for versioned paths. No
  `Content-Encoding`, and no redirect on a path that `INSTALL` reads.

## Release candidates

Decided by the owner on 2026-12-28: release candidates come from our repository only, and only by their version.

- A tag with a hyphen (`v0.4.0-rc1`) is a candidate. Stable publishes those of versions later than the last
  release, at their versioned paths only: `INSTALL mssql FROM hugr VERSION 'v0.4.0-rc1'`. `INSTALL mssql FROM hugr` goes on
  giving the last release, and fails if there is none.
- DuckDB 2.0.1 does not remember that a version was asked for. Checked with signed files:
  - `UPDATE EXTENSIONS` replaces an installed candidate with the last release, which is older.
  - Without a release it stops with a 404, and extensions not reached by then are not updated.
  - `UPDATE EXTENSIONS (mssql)` says "not installed" for anything installed from a repository by name. What works is
    `FORCE INSTALL mssql FROM hugr`, with or without `VERSION`.
- So an extension should have a release before its first candidate, where possible.

## Publication

`publish/sources.json` lists each extension: name, repository, workflow, the workflow of its releases if it is another
one, and the first release to publish if earlier ones are to be left out. A workflow runs on a schedule and by hand, and
looks for new finished builds.

1. **Select.** A run counts only if its event is `push`, its head repository is the extension's own and not a fork, its
   workflow is the listed one, and its ref is `main` (nightly) or a tag `v*` with a published GitHub release (stable).
   Drafts are skipped, and so are the releases of an extension marked `soon`, until it is announced.
   Every release is published, also two within an hour or a fix of an earlier version. A plain `INSTALL` gives the
   highest one, whenever it was made. A run fails if the highest release or the newest candidate has no usable build; an
   earlier one without it is only reported.
   A release that was built for an earlier DuckDB is built again from its tag by `rebuild.yml` of this repository, with
   the settings the community repository uses. `sources.json` pins its commit.
2. **Check**, without secrets: the footer's name, platform, DuckDB version and extension version. In stable the version
   equals the tag; in nightly it is the commit, or the tag of that commit. DuckDB does not compare
   a path's version with the footer's, so this check is the only one.
3. **Sign**, in the channel's environment. This job builds and runs no code of the extensions.
4. **Upload**: versioned files, then current ones, then `index.json`; the site goes to IONOS.
5. **Verify** from the live address: every signature, and on linux_amd64 `INSTALL` with and without `VERSION`, and `LOAD`.

One publication per channel at a time. Running it again changes nothing.

The workflow's own `GITHUB_TOKEN`, with `contents: read` alone, reads the builds of our other public repositories. Checked
by the rehearsal workflow on 2026-12-28.

## Keys

- RSA-2048, one pair for stable and another for nightly. The private key is a secret of the environment `stable` or
  `nightly` of this repository, open to `main` only.
- Not an organization secret: one repository signs, so nobody else needs to read it.
- Each channel has a spare key, kept by the owner in an encrypted backup, whose public half is listed from the
  first day. DuckDB pins the keys at `CREATE EXTENSION REPOSITORY` and reads them again only at `CREATE OR REPLACE`.
- If a key leaks, the spare signs all files again, and only then the list of keys changes. Until then everybody still
  trusts the spare, so nobody meets a file they cannot verify. Cloudflare caches versioned files, so the public address is
  checked before the list changes. The steps are in `publish/SETUP.md`. Rehearsed with DuckDB 2.0.1 and a local S3 server
  on 2026-12-28.
- The right to create a tag `v*` in an extension's repository is the right to publish to stable. Rulesets in the
  extensions' repositories name who may create such tags; nobody may move or delete one.

## The site

- The texts are in `site/extensions.json`. Versions, dates and platforms come from the `index.json` of each repository,
  so the site shows only what can be installed. A release candidate is offered by its version, and never as the latest.
- The install command is chosen by repository name: `hugr`, `hugr_nightly` or `community`. How to add ours is folded
  under it.
- An extension that is not released or not announced is listed and marked "Soon"; its nightly can be installed (owner,
  2026-12-28).
- The site is served by IONOS at `https://hugr-lab.com/extensions/`, not from R2 (owner, 2026-12-28). This repository
  uploads it over SFTP into its own folder, which hugr-lab.com's own upload leaves alone. The header and footer are
  fetched from hugr-lab.com at every build; without Impressum and Datenschutz in them nothing is uploaded. Planned: the
  root of `extensions.hugr-lab.com` redirects there.
- Each entry shows our versions and the community one, which may lag behind.
- Community downloads: `community-extensions.duckdb.org/downloads-last-week.json`.
- Ours are not counted yet. Planned: a Worker in front of R2 counts successful GETs from the start of a file, and a daily total is kept in R2. Over
  https `UPDATE EXTENSIONS` downloads everything again, so the figure is called "downloads, updates included".

## Extensions

| Name | Repository | Needed before nightly |
|---|---|---|
| tsql | duckdb-tsql | nothing; it goes first |
| tresor, cpt, emeans | tresor, duck-changepoint, duck-emeans | nothing |
| acl, acl_otel | duckdb-acl, acl-otel | nothing |
| hugr_node | hugr-node | a `description.yml`; Linux only |
| mssql | mssql-extension | nothing; `distribution.yml` builds `main` for all platforms |
| mssql_ducklake | mssql-ducklake | mssql in nightly too: it loads `mssql` from the repository it came from |
| xmla | xmla-extention | a distribution build of `main`; Linux only |

plducksql comes later. hugr-node's GitHub Pages address stays while released charts of hugr-platform point to it.

## Steps

1. The nightly bucket, DNS and keys; `tsql` goes all the way; `CREATE EXTENSION REPOSITORY <host>` checked live.
2. The site and the download counter.
3. The other extensions that are ready, then mssql together with mssql_ducklake, then xmla.
4. Stable, from the next releases on.

## Out of scope

wasm (signed differently, not checked), DuckDB 1.5, mirrors of other people's extensions, private extensions.
