# Setting up a channel

Done once by the owner for `nightly`, and later again for `stable`. Everything below is for nightly; for stable, set
`CH=stable HOST=extensions.hugr-lab.com`. Run it in the root of this repository, in one shell. The account ID and the
zone ID are on the overview page of hugr-lab.com in the Cloudflare dashboard.

```bash
CH=nightly HOST=extensions-nightly.hugr-lab.com
ACCOUNT=put-the-account-id-here ZONE=put-the-zone-id-here
BUCKET=hugr-extensions-$CH REPO=hugr-lab/extensions
```

## 1. Bucket and address

The jurisdiction cannot be changed later. The last command prints 404 once the address is active.

```bash
npx wrangler login
npx wrangler r2 bucket create $BUCKET --jurisdiction eu
npx wrangler r2 bucket domain add $BUCKET --domain $HOST --zone-id $ZONE --min-tls 1.2 --jurisdiction eu
curl -s -o /dev/null -w '%{http_code}\n' https://$HOST/index.json
```

## 2. Access to the bucket

Cloudflare dashboard, R2, Manage API tokens, Create Account API token: permission **Object Read & Write**, applied to
this bucket only. Keep the page open for step 4.

## 3. Keys

Two pairs: one signs, the spare waits. DuckDB stores both public keys when a user adds the repository, so the spare can
take over without the user doing anything.

First the environment that holds the secrets and opens them to workflows on `main` only:

```bash
gh api -X PUT repos/$REPO/environments/$CH --input - <<< \
  '{"deployment_branch_policy": {"protected_branches": false, "custom_branch_policies": true}}'
gh api -X POST repos/$REPO/environments/$CH/deployment-branch-policies -f name=main -f type=branch
```

Then generate a password in your password manager, and make the keys. The script asks for the password twice and shows
nothing while you type. The last argument is a folder outside this repository for the encrypted backup:

```bash
publish/new_keys.sh $CH "$HOME/Library/Mobile Documents/com~apple~CloudDocs/hugr-extensions-keys/$CH"
```

It puts the current key into the environment as `SIGNING_KEY`, both private keys into the backup, and the public halves
into `publish/keys/`, which are committed with a pull request. The spare's private key goes nowhere else: not to GitHub,
not to a chat.

## 4. GitHub

`gh secret set` without a value asks for it. For a bucket without the EU jurisdiction, leave `.eu` out of the endpoint.

```bash
gh secret set R2_ACCESS_KEY_ID -R $REPO --env $CH
gh secret set R2_SECRET_ACCESS_KEY -R $REPO --env $CH
gh variable set R2_BUCKET -R $REPO --env $CH --body $BUCKET
gh variable set R2_ENDPOINT -R $REPO --env $CH --body https://$ACCOUNT.eu.r2.cloudflarestorage.com
```

Whoever can push to `main` can use the key, so keep that list short.

## 5. First publication

After the public keys are merged (for stable, start with `only=tresor`):

```bash
gh workflow run publish.yml -R $REPO -f channel=$CH -f only=tsql
gh run watch -R $REPO
```

Then try it on your own machine, and switch the schedule on:

```bash
publish/install_check.sh duckdb https://$HOST/$CH tsql $(curl -s https://$HOST/index.json | jq -r '.extensions.tsql[0].version')
gh variable set PUBLISH -R $REPO --body "nightly"
```

With both channels running, `PUBLISH` is `nightly stable`.

## If a key leaks

The spare takes over. Users trust it already, so what they install goes on working through all of this.

1. Get the encrypted backup and its password, and run on a new branch:

   ```bash
   publish/new_keys.sh $CH "$HOME/Library/Mobile Documents/com~apple~CloudDocs/hugr-extensions-keys/$CH" leaked
   ```

   In `publish/keys/$CH` the leaked key becomes `retired.pem`, the spare `current.pem`, and there is a new `spare.pem`.
   `SIGNING_KEY` is now the former spare. Until step 2 is merged, publications of the channel fail.
2. Merge the public keys with a pull request.
3. Sign all files of the channel again:

   ```bash
   gh workflow run sign-again.yml -R $REPO -f channel=$CH
   ```

   It fails with "purge the cache" if Cloudflare still answers with old files. Then purge the host's cache there
   (Caching, Configuration, Custom Purge, Hostname) and run it again. The list of keys changes only after every file at
   the public address has the new signature.
4. Tell users: those who added the repository before go on trusting the leaked key until they run
   `CREATE OR REPLACE EXTENSION REPOSITORY`. After that, what they installed before has to be installed again with
   `FORCE INSTALL`, and so it is for anyone who reads the list of keys at every load, like hugr-platform.

If somebody could also write to the bucket, do not sign again: a file could be a forged one with the leaked signature.
Delete the files and publish them again from the builds on GitHub.
