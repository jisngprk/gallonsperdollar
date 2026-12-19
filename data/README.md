# Data schema
One row per model in products.csv (specs only). Prices live in prices.csv,
one row per model x region offer (2026-12-19 regional link split, phase 0;
gallonsperdollar is US-only, schema unified with the other PerDollar sites).
Derived metrics are computed at build time.
- prices.csv: `model_id,region,currency,price,price_source,price_url,price_checked_at,in_stock,affiliate_url,awin_mid,local_model_name,spec_note,notes`.
  region is a lowercase country code (us/de/uk/fr/nl/ca/au/es/it); only us is published.
  Adding a non-US row must never overwrite US prices/links.
- replacement_cost_usd stays in products.csv (US-only category).
- TCO(n yr) = price + replacement_cost x replacements in n years (shortest maker interval; end-of-period excluded)
- $/1,000 gal = TCO(10 yr) / 1000 at 100,000 gal/year
- price is the manufacturer official store price only (never Amazon/marketplace)
- price_checked_at ISO8601; freshness is per offer: >72h stale badge, >7d price hidden;
  no price published = "unpriced" (distinct from hidden)
- Unknown specs blank; affiliate_url empty until approval, then record awin_mid with it
- Price history accumulates in price-history.csv (`model_id,region,currency,price,price_source,price_url,checked_at`)
