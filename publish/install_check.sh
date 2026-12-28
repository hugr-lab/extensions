#!/usr/bin/env bash
# Installs an extension from a signed folder or address with DuckDB: with and without VERSION, then loads it.
#   publish/install_check.sh <duckdb> <prefix> <name> <version> [current|versioned] [<extension it needs>..]
# versioned: a release candidate or a fix of an earlier version, which a plain INSTALL must not give.
set -euo pipefail
duckdb=$1 prefix=$2 name=$3 version=$4 kind=${5:-current}
needs=""
for other in "${@:6}"; do needs+="INSTALL $other FROM checked; LOAD $other FROM checked; "; done
HOME=$(mktemp -d)
export HOME
trap 'rm -rf "$HOME"' EXIT
"$duckdb" -c "SET allow_extension_repositories = 'allowed'; CREATE EXTENSION REPOSITORY checked WITH PREFIX '$prefix';"
loaded() {
	"$duckdb" -csv -noheader -c "${needs}FORCE INSTALL $name FROM checked$1; LOAD $name FROM checked;
		SELECT extension_version FROM duckdb_extensions() WHERE extension_name = '$name' AND loaded;" | tail -1
}
pins=("" " VERSION '$version'")
if [ "$kind" = versioned ]; then
	found=$(loaded "" 2>/dev/null) || true
	[ "$found" != "$version" ] || { echo "INSTALL $name without VERSION gives $version"; exit 1; }
	pins=(" VERSION '$version'")
fi
for pin in "${pins[@]}"; do
	found=$(loaded "$pin")
	[ "$found" = "$version" ] || { echo "INSTALL $name$pin: loaded '$found', expected '$version'"; exit 1; }
	echo "INSTALL $name$pin: loaded $found"
done
