#!/usr/bin/env bash
# Downloads the DuckDB command line for linux_amd64 into a folder: publish/get_duckdb.sh <folder>
set -euo pipefail
version=v2.0.1
sha256=b676268be4d39e4e41a904442c9796c9914e645cc085c7505f048f2c992b5eca
mkdir -p "$1"
curl -fsSL -o "$1/duckdb.tar.gz" \
	"https://github.com/duckdb/duckdb/releases/download/$version/duckdb-cli-linux-amd64.tar.gz"
echo "$sha256  $1/duckdb.tar.gz" | sha256sum -c
tar -xzf "$1/duckdb.tar.gz" -C "$1"
