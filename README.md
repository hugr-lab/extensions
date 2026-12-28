# hugr-lab extensions for DuckDB

The signed extension repositories of hugr-lab, and the site that describes them. Nothing is published yet: the design is
in [specs/001-static-repository](specs/001-static-repository/spec.md).

Planned use, with DuckDB 2.0 or later:

```sql
-- once on each machine
SET allow_extension_repositories = 'allowed';
CREATE EXTENSION REPOSITORY hugr WITH PREFIX 'https://extensions.hugr-lab.com/stable';

INSTALL mssql FROM hugr;
LOAD mssql FROM hugr;
```

| Repository | What it carries |
|---|---|
| `extensions.hugr-lab.com` | releases |
| `extensions-nightly.hugr-lab.com` | each extension's `main`, built for the latest DuckDB release |

The code of this repository is MIT. Each extension has its own license.
