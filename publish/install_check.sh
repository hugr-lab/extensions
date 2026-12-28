#!/usr/bin/env bash
# Installs an extension from a signed folder or address with DuckDB: with and without VERSION, then loads it.
#   publish/install_check.sh <duckdb> <prefix> <name> <version>
set -euo pipefail
duckdb=$1 prefix=$2 name=$3 version=$4
HOME=$(mktemp -d)
export HOME
trap 'rm -rf "$HOME"' EXIT
"$duckdb" -c "SET allow_extension_repositories = 'allowed'; CREATE EXTENSION REPOSITORY checked WITH PREFIX '$prefix';"
for pin in "" " VERSION '$version'"; do
	found=$("$duckdb" -csv -noheader -c "FORCE INSTALL $name FROM checked$pin; LOAD $name FROM checked;
		SELECT extension_version FROM duckdb_extensions() WHERE extension_name = '$name' AND loaded;" | tail -1)
	[ "$found" = "$version" ] || { echo "INSTALL $name$pin: loaded '$found', expected '$version'"; exit 1; }
	echo "INSTALL $name$pin: loaded $found"
done
