# GallonsPerDollar

Whole-house water filters & softeners ranked by 10-year total cost per 1,000 gallons
(manufacturer price + scheduled replacements, 100,000 gal/year assumption).
Domain: gallonsperdollar.com (deployment handled separately; this repo is source + built site).

## Build & validate
```bash
python3 build.py
python3 tools/validate.py site
python3 build.py --csv data/fixture.csv --now 2026-12-17T15:00:00Z --out /tmp/gpd-fixture
python3 tools/validate.py /tmp/gpd-fixture
```

## Data rules
- Manufacturer official store prices only (never Amazon/marketplace), each with source URL + ISO8601 check time.
- Specs are manufacturer-published only; unknown values stay blank. No estimates, no health claims.
- Certification wording reproduced exactly (certified vs tested-to vs materials-only).
- Price freshness: stale badge after 72h, price + derived metrics hidden after 7 days.
- Unverified replacement cost => excluded from TCO and flagged "partial TCO"; partial TCOs rank below complete ones.
- affiliate_url stays empty until affiliate approval.

Dataset published at /data/products.json under CC BY 4.0 (citation required).
