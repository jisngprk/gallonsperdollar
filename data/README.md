# Data schema
One row per model in products.csv. Derived metrics are computed at build time.
- TCO(n yr) = price + replacement_cost x replacements in n years (shortest maker interval; end-of-period excluded)
- $/1,000 gal = TCO(10 yr) / 1000 at 100,000 gal/year
- price_checked_at ISO8601; >72h stale badge, >7d price hidden
- Unknown specs blank; affiliate_url empty until approval
