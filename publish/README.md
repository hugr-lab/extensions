# Publication

`publish.py` takes finished builds of the extensions in `sources.json`, checks and signs them, and lays them out as
DuckDB asks for them. It does not upload yet.

```bash
python3 publish/publish.py fetch  --channel nightly --only tsql --out builds
python3 publish/publish.py sign   --channel nightly --builds builds --key private.pem --out site
python3 publish/publish.py verify --channel nightly --folder site --key public.pem
publish/install_check.sh duckdb "$PWD/site/nightly" tsql <version>
```

It needs `gh`, signed in, and `openssl`. `python3 publish/test_publish.py` runs the tests without network. The workflow
`Publication rehearsal` does all of the above for `tsql` with a key that is thrown away.
