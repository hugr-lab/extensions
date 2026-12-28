#!/usr/bin/env bash
# Makes the two signing keys of a channel: publish/new_keys.sh nightly|stable <backup folder>
# The public halves go to publish/keys/<channel>, both private ones, encrypted, to the backup folder, and the current
# one to the channel's environment on GitHub. No private key stays on disk unencrypted.
set -euo pipefail
channel=${1:-} backup=${2:-}
[[ $channel =~ ^(nightly|stable)$ && -n $backup ]] || { sed -n '2,4p' "$0"; exit 2; }
repo=hugr-lab/extensions
public="$(cd "$(dirname "$0")" && pwd)/keys/$channel"
[ ! -e "$public/current.pem" ] || { echo "$channel has keys already: users trust them, see SETUP.md."; exit 1; }

IFS= read -rsp "Password for the backup (from the password manager): " PASSWORD; echo
IFS= read -rsp "The same once more: " again; echo
[ "$PASSWORD" = "$again" ] || { echo "The passwords differ. Nothing was changed."; exit 1; }
[ ${#PASSWORD} -ge 12 ] || { echo "The password is shorter than 12 characters. Nothing was changed."; exit 1; }
export PASSWORD

tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
exec < /dev/null # openssl must not look for a password anywhere else
for k in current spare; do
	openssl genpkey -algorithm RSA -pkeyopt rsa_keygen_bits:2048 -out "$tmp/$k.key" 2>/dev/null
	openssl pkey -in "$tmp/$k.key" -pubout -out "$tmp/$k.pem"
	openssl pkcs8 -topk8 -v2 aes-256-cbc -iter 600000 -in "$tmp/$k.key" -out "$tmp/$k.enc" -passout env:PASSWORD
	openssl pkey -in "$tmp/$k.enc" -passin env:PASSWORD | cmp - "$tmp/$k.key"
done
mkdir -p "$public" "$backup"
cp "$tmp"/{current,spare}.enc "$backup/"
cmp "$tmp/current.enc" "$backup/current.enc"
cmp "$tmp/spare.enc" "$backup/spare.enc"
gh secret set SIGNING_KEY -R $repo --env "$channel" < "$tmp/current.key"
cp "$tmp"/{current,spare}.pem "$public/"
echo "Done. Backup: $backup. Commit the public keys in publish/keys/$channel."
