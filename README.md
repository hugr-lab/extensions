# hugr-lab extensions for DuckDB

The signed extension repositories of hugr-lab, and the site that describes them: https://hugr-lab.com/extensions/. The
design is in [specs/001-static-repository](specs/001-static-repository/spec.md).

Use, with DuckDB 2.0 or later:

```sql
-- once on each machine
SET allow_extension_repositories = 'allowed';
CREATE EXTENSION REPOSITORY hugr WITH PREFIX 'https://extensions.hugr-lab.com/stable';

INSTALL mssql FROM hugr;
LOAD mssql FROM hugr;
```

| Name | Address | What it carries |
|---|---|---|
| `hugr` | `https://extensions.hugr-lab.com/stable` | releases |
| `hugr_nightly` | `https://extensions-nightly.hugr-lab.com/nightly` | each extension's `main`, built for the latest DuckDB release |

The site's generator is in [site/](site/README.md).

## The skill for agents

Agents that work on one of the extensions learn from the skill `extension-docs` which documentation to update and when.
Install it once on your machine; it then works in all your projects:

```bash
claude plugin marketplace add hugr-lab/extensions
claude plugin install extension-docs@hugr-lab-extensions --scope user
```

The `CLAUDE.md` of an extension only says when to use the skill, not how to install it.

## License

The code of this repository is MIT. Each extension has its own license.
