#!/usr/bin/env python3
"""Submit all sitemap URLs to IndexNow (Bing, Yandex, Seznam, Naver, ...).

Usage: python3 tools/indexnow_submit.py [--dry-run]

Reads the live sitemap, then POSTs the URL list to api.indexnow.org.
The key file https://gallonsperdollar.com/<key>.txt must be live first
(build.py writes it). Run after each deploy that changes pages or prices
(e.g. the weekly price update). IndexNow asks submitters not to spam:
one submission per deploy is the intended cadence.
"""
import json
import re
import sys
import urllib.request

HOST = "gallonsperdollar.com"
KEY = "7c4a9e2b81f34d6aa05c19e83b47d2f6"  # keep in sync with build.py
SITEMAP = f"https://{HOST}/sitemap.xml"
ENDPOINT = "https://api.indexnow.org/indexnow"


def main():
    dry_run = "--dry-run" in sys.argv
    req = urllib.request.Request(
        SITEMAP, headers={"User-Agent": "WhPerDollar-IndexNow/1.0"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        xml = resp.read().decode("utf-8")
    urls = re.findall(r"<loc>([^<]+)</loc>", xml)
    if not urls:
        print("error: no URLs in sitemap", file=sys.stderr)
        return 1
    payload = {
        "host": HOST,
        "key": KEY,
        "keyLocation": f"https://{HOST}/{KEY}.txt",
        "urlList": urls,
    }
    print(f"{len(urls)} URLs from {SITEMAP}")
    if dry_run:
        print(json.dumps(payload, indent=2))
        return 0
    req = urllib.request.Request(
        ENDPOINT,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json; charset=utf-8"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            print(f"IndexNow response: HTTP {resp.status} "
                  f"{resp.read().decode('utf-8', 'replace').strip()}")
            return 0 if resp.status in (200, 202) else 1
    except urllib.error.HTTPError as e:
        print(f"IndexNow error: HTTP {e.code} "
              f"{e.read().decode('utf-8', 'replace').strip()}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
