#!/usr/bin/env python3
"""Validate built site: internal links, JSON-LD parse, duplicate titles."""
import json, os, re, sys
site = sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(__file__), "..", "site")
site = os.path.abspath(site)
errors, titles, pages = [], {}, 0
for root, _, files in os.walk(site):
    for fn in files:
        if not fn.endswith(".html"): continue
        pages += 1
        path = os.path.join(root, fn)
        doc = open(path, encoding="utf-8").read()
        m = re.search(r"<title>(.*?)</title>", doc, re.S)
        if not m: errors.append(f"{path}: no title")
        elif m.group(1) in titles: errors.append(f"duplicate title {m.group(1)!r}: {path} vs {titles[m.group(1)]}")
        else: titles[m.group(1)] = path
        for ld in re.findall(r'<script type="application/ld\+json">(.*?)</script>', doc, re.S):
            try: json.loads(ld)
            except Exception as e: errors.append(f"{path}: JSON-LD parse error {e}")
        for href in re.findall(r'href="(/[^"#]*)"', doc):
            target = os.path.join(site, href.strip("/"))
            ok = os.path.isfile(target) or os.path.isfile(os.path.join(target, "index.html"))
            if not ok: errors.append(f"{path}: broken internal link {href}")
for extra in ["data/products.json", "openapi.json"]:
    try: json.load(open(os.path.join(site, extra)))
    except Exception as e: errors.append(f"{extra}: {e}")
print(f"{pages} pages, {len(titles)} unique titles, {len(errors)} errors")
for e in errors: print("ERROR:", e)
sys.exit(1 if errors else 0)
