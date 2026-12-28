# Publication

`publish.py` takes finished builds of the extensions in `sources.json`, checks and signs them, and lays them out as
DuckDB asks for them. `upload.py` puts them into the bucket of the channel and compares the public address with them. The
workflow `Publish` runs both; [SETUP.md](SETUP.md) says what a channel needs first.

```bash
python3 publish/publish.py fetch  --channel nightly --only tsql --out builds
python3 publish/publish.py sign   --channel nightly --builds builds --key private.pem --out site
python3 publish/publish.py verify --channel nightly --folder site --key public.pem
publish/install_check.sh duckdb "$PWD/site/nightly" tsql <version>
```

A release made for an earlier DuckDB, listed under `rebuild` in `sources.json` with its commit, is built again by
`gh workflow run rebuild.yml -f name=mssql -f tag=v0.3.0`. The next publication of stable picks it up.

`upload.py resign`, run by the workflow `Sign again`, replaces a leaked key.

It needs `gh`, signed in, and `openssl`. `test_publish.py` and `test_upload.py` run without network. The workflow
`Publication rehearsal` does all of the above for `tsql` with a key that is thrown away.
