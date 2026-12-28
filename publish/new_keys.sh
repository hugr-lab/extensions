#!/usr/bin/env bash
# Makes the signing keys of a channel: publish/new_keys.sh nightly|stable <backup folder> [leaked]
# The public halves go to publish/keys/<channel>, both private ones, encrypted, to the backup folder, and the current
# one to the channel's environment on GitHub. No private key stays on disk unencrypted.
# leaked: the spare from the backup takes over, and only a new spare is made. See "If a key leaks" in SETUP.md.
set -euo pipefail
channel=${1:-} backup=${2:-} mode=${3:-new}
[[ $channel =~ ^(nightly|stable)$ && -n $backup && $mode =~ ^(new|leaked)$ ]] || { sed -n '2,5p' "$0"; exit 2; }
repo=hugr-lab/extensions
public="$(cd "$(dirname "$0")" && pwd)/keys/$channel"
if [ "$mode" = new ] && [ -e "$public/current.pem" ]; then
	echo "$channel has keys already: users trust them, see SETUP.md."
	exit 1
fi

IFS= read -rsp "Password for the backup (from the password manager): " PASSWORD; echo
IFS= read -rsp "The same once more: " again; echo
[ "$PASSWORD" = "$again" ] || { echo "The passwords differ. Nothing was changed."; exit 1; }
[ ${#PASSWORD} -ge 12 ] || { echo "The password is shorter than 12 characters. Nothing was changed."; exit 1; }
export PASSWORD

tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
exec < /dev/null # openssl must not look for a password anywhere else
make_key() { openssl genpkey -algorithm RSA -pkeyopt rsa_keygen_bits:2048 -out "$tmp/$1.key" 2>/dev/null; }
if [ "$mode" = new ]; then
	make_key current
else
	openssl pkey -in "$backup/spare.enc" -passin env:PASSWORD -out "$tmp/current.key" 2>/dev/null ||
		{ echo "This password does not open $backup/spare.enc. Nothing was changed."; exit 1; }
	openssl pkey -in "$tmp/current.key" -pubout | cmp -s - "$public/spare.pem" ||
		{ echo "$backup/spare.enc is not the key of $public/spare.pem. Nothing was changed."; exit 1; }
fi
make_key spare
for k in current spare; do
	openssl pkey -in "$tmp/$k.key" -pubout -out "$tmp/$k.pem"
	openssl pkcs8 -topk8 -v2 aes-256-cbc -iter 600000 -in "$tmp/$k.key" -out "$tmp/$k.enc" -passout env:PASSWORD
	openssl pkey -in "$tmp/$k.enc" -passin env:PASSWORD | cmp - "$tmp/$k.key"
done
# GitHub first: if that fails, nothing has changed and the script can be run again.
gh secret set SIGNING_KEY -R $repo --env "$channel" < "$tmp/current.key"
mkdir -p "$public" "$backup"
if [ "$mode" = leaked ]; then
	cp "$public/current.pem" "$tmp/retired.pem"
fi
cp "$tmp"/current.enc "$backup/"
cp "$tmp"/spare.enc "$backup/"
cmp "$tmp/current.enc" "$backup/current.enc"
cmp "$tmp/spare.enc" "$backup/spare.enc"
cp "$tmp"/*.pem "$public/"
echo "Done. Backup: $backup. Commit the public keys in publish/keys/$channel."
