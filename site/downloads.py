#!/usr/bin/env python3
"""Downloads from our repositories in the last seven full days (UTC), as Cloudflare counted them: site/downloads.py

Needs CLOUDFLARE_ZONE_ID and CLOUDFLARE_ANALYTICS_TOKEN, a token that may only read the analytics of the zone. Asks for sums
by file: no addresses, no single requests. Cloudflare may estimate large numbers from a sample.

DuckDB asks for the size with HEAD and then for the whole file as one range, so a download is one GET with the status 206
(seen on 2026-12-28: as many bytes for each as the file has). Only DuckDB's own requests count, so our checks of the public
address do not, but the install test of each publication does."""
import datetime
import json
import os
import re
import sys
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "publish"))
import upload  # noqa: E402

API = "https://api.cloudflare.com/client/v4/graphql"
DAYS = 7
LIMIT = 10000  # the most rows Cloudflare returns
QUERY = """query ($zone: string, $filter: ZoneHttpRequestsAdaptiveGroupsFilter_InputObject) {
  viewer { zones(filter: {zoneTag: $zone}) {
    httpRequestsAdaptiveGroups(limit: %d, filter: $filter) {
      count
      dimensions { clientRequestHTTPHost clientRequestPath }
    }
  } }
}""" % LIMIT
# /<channel>/[<name>/<version>/]<duckdb>/<platform>/<name>.duckdb_extension.gz
FILE = re.compile(r"/(\w+)/(?:(\w+)/[^/]+/)?v[^/]+/\w+/(\w+)\.duckdb_extension\.gz")


def ask(variables, token):
    body = json.dumps({"query": QUERY, "variables": variables}).encode()
    request = urllib.request.Request(API, body, {"Authorization": f"Bearer {token}", "Content-Type": "application/json",
                                                 "User-Agent": "hugr-extensions-site"})
    with urllib.request.urlopen(request, timeout=60) as answer:
        return json.load(answer)


def rows(answer):
    """The groups of an answer; an error comes with HTTP 200."""
    if answer.get("errors"):
        raise SystemExit("Cloudflare: " + "; ".join(error["message"] for error in answer["errors"]))
    zones = answer["data"]["viewer"]["zones"]
    if len(zones) != 1:
        raise SystemExit("Cloudflare: the token cannot read this zone")
    groups = zones[0]["httpRequestsAdaptiveGroups"]
    if len(groups) >= LIMIT:
        raise SystemExit(f"Cloudflare: {LIMIT} files or more in a day, the sums would be too low")
    return groups


def week(today):
    """The filters of the last seven full days; one question may not span more than a day on every plan."""
    for back in range(DAYS, 0, -1):
        start = today - datetime.timedelta(days=back)
        yield {"datetime_geq": f"{start}T00:00:00Z", "datetime_lt": f"{start + datetime.timedelta(days=1)}T00:00:00Z",
               "requestSource": "eyeball", "clientRequestHTTPHost_in": sorted(upload.HOSTS.values()),
               "clientRequestHTTPMethodName": "GET", "edgeResponseStatus_in": [200, 206], "userAgent_like": "duckdb/%",
               "clientRequestPath_like": "%.duckdb_extension.gz"}


def total(groups):
    """{channel: {name: downloads}}"""
    sums = {channel: {} for channel in upload.HOSTS}
    for group in groups:
        host, path = (group["dimensions"][key] for key in ("clientRequestHTTPHost", "clientRequestPath"))
        found = FILE.fullmatch(path)
        if found and upload.HOSTS.get(found[1]) == host and found[2] in (None, found[3]):
            sums[found[1]][found[3]] = sums[found[1]].get(found[3], 0) + group["count"]
    return sums


def last_week(zone, token, today=None, ask=ask):
    today = today or datetime.datetime.now(datetime.timezone.utc).date()
    sums = total(group for day in week(today) for group in rows(ask({"zone": zone, "filter": day}, token)))
    if not any(sums.values()):  # the install test of our own publications alone is more
        raise SystemExit("Cloudflare: no downloads at all in a week, the question no longer fits")
    return sums


if __name__ == "__main__":
    print(json.dumps(last_week(os.environ["CLOUDFLARE_ZONE_ID"], os.environ["CLOUDFLARE_ANALYTICS_TOKEN"]), indent=1))
