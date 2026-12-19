#!/usr/bin/env python3
"""GallonsPerDollar static site builder (stdlib only).

Reads data/products.csv (specs) + data/prices.csv (one row per
model x region offer; schema: data/README.md) and writes static HTML to site/.
Usage:
    python3 build.py
    python3 build.py --csv data/fixture.csv --now 2026-12-17T15:00:00Z --out /tmp/fixture-site
"""
import argparse, csv, html, json, os, re, shutil, sys, uuid
from datetime import datetime, timedelta, timezone

BASE_URL = "https://gallonsperdollar.com"
SITE_NAME = "GallonsPerDollar"
INDEXNOW_KEY = "7c4a9e2b81f34d6aa05c19e83b47d2f6"
GAL_PER_YEAR = 100_000          # household assumption, see methodology
STALE_AFTER = timedelta(hours=72)
HIDE_AFTER = timedelta(days=7)

# Regional offers (phase 0 of the regional link split, 2026-12-19):
# prices.csv holds one row per model x region. Only "us" is published
# (gallonsperdollar is excluded from regional expansion; the schema is
# unified with the other PerDollar sites anyway). US keeps root URLs.
DEFAULT_REGION = "us"
REGIONS = {
    "us": {"lang": "en", "hreflang": "en-US", "currency": "USD", "symbol": "$"},
    "uk": {"lang": "en-GB", "hreflang": "en-GB", "currency": "GBP", "symbol": "£"},
    "de": {"lang": "de", "hreflang": "de-DE", "currency": "EUR", "symbol": "€"},
    "fr": {"lang": "fr", "hreflang": "fr-FR", "currency": "EUR", "symbol": "€"},
    "nl": {"lang": "nl", "hreflang": "nl-NL", "currency": "EUR", "symbol": "€"},
    "es": {"lang": "es", "hreflang": "es-ES", "currency": "EUR", "symbol": "€"},
    "it": {"lang": "it", "hreflang": "it-IT", "currency": "EUR", "symbol": "€"},
    "ca": {"lang": "en-CA", "hreflang": "en-CA", "currency": "CAD", "symbol": "$"},
    "au": {"lang": "en-AU", "hreflang": "en-AU", "currency": "AUD", "symbol": "$"},
}
PUBLISHED_REGIONS = ["us"]

USE_CASES = [
    {"slug":"well-water","name":"Well Water","title":"Whole House Filters for Well Water, Ranked by 10-Year Cost per 1,000 Gallons",
     "criteria":"Included only if the maker positions the system for private well water or rates it for iron, manganese, sulfur, or UV treatment. City-water carbon tanks without a well rating are excluded. A lab water test comes first: iron, manganese, hardness, pH, and bacteria results decide which of these can work at all.",
     "match":lambda p: "well" in p.sources and bool(p.targets & {"iron","manganese","sulfur","uv"})},
    {"slug":"chlorine-city-water","name":"Chlorine (City Water)","title":"Whole House Filters for Chlorine on City Water, Ranked by 10-Year Cost per 1,000 Gallons",
     "criteria":"Included if the maker states chlorine reduction for municipal water. Certification wording is shown exactly as the maker states it: 'tested to NSF/ANSI 42' is not the same as NSF certified, and materials-only listings (NSF/ANSI 61/372) say nothing about chlorine.",
     "match":lambda p: "city" in p.sources and "chlorine" in p.targets},
    {"slug":"chloramine","name":"Chloramine","title":"Whole House Filters for Chloramine, Ranked by 10-Year Cost per 1,000 Gallons",
     "criteria":"Included only if the maker explicitly states chloramine reduction (usually catalytic carbon). Standard carbon that handles chlorine is not assumed to handle chloramine. Check your utility's annual water quality report to see which disinfectant it uses.",
     "match":lambda p: "chloramine" in p.targets},
    {"slug":"hard-water-softening","name":"Hard Water Softening","title":"Whole House Water Softeners and Conditioners, Ranked by 10-Year Cost",
     "criteria":"Two different technologies are listed separately and never conflated: salt-based ion-exchange softeners actually remove calcium and magnesium (hardness drops), while salt-free conditioners/anti-scale media only claim to reduce scale formation and do not lower hardness or TDS. Salt cost is excluded from TCO because consumption depends on your hardness and settings, so softener TCOs here are partial and flagged.",
     "match":lambda p: bool(p.targets & {"hardness","scale-conditioning"})},
    {"slug":"large-home-high-flow","name":"Large Homes / High Flow","title":"High-Flow Whole House Filters for Large Homes, Ranked by 10-Year Cost per 1,000 Gallons",
     "criteria":"Included if the maker-published service flow is at least 12 GPM. Peak flow is shown separately where published; sizing should use service flow, because reduction claims are usually measured at or below the rated flow.",
     "match":lambda p: (p.flow or 0) >= 12},
    {"slug":"low-upkeep","name":"Low Upkeep","title":"Low-Maintenance Whole House Filters, Ranked by 10-Year Cost per 1,000 Gallons",
     "criteria":"Included if the routine replacement interval is 12 months or longer, or the main media is rated for 5+ years with only a sediment pre-filter to change. Interval is the maker-stated figure; the shortest stated interval is used in cost math.",
     "match":lambda p: (p.repl_months or 0) >= 12 or (p.media_years or 0) >= 5},
]

COMPARISONS = [
    ("springwell-cf1","aquasana-rhino"),("ispring-wgb32b","express-essential"),
    ("springwell-cf1","ispring-wgb32b"),("aquasana-rhino","ispring-wgb32b"),
    ("springwell-cf4","aquasana-rhino-chloramines-max-flow"),
    ("ispring-wgb32bm","springwell-ws1"),("ispring-wcs45kg","springwell-ss1"),
    ("apec-wts-max-10","springwell-cf1"),("aquasure-fortitude-pro-1000","springwell-cf1"),
    ("aquasure-harmony-48k","ispring-wcstb45kg"),("softpro-eco-city-48k","aquasure-harmony-48k"),
    ("genesis-optima","aquasure-fortitude-pro-600"),("tier1-32k-chloramine-bundle","aquasure-harmony-32k"),
    ("afw-city-pro-48k","genesis-duo-platinum"),("crystal-quest-softener-filter","softpro-eco-city-48k"),
]

def esc(v): return html.escape("" if v is None else str(v), quote=True)
def fnum(v):
    try: return float(str(v).strip().replace(",","").replace("$",""))
    except Exception: return None
def money(v): return "—" if v is None else f"${v:,.2f}" if v % 1 else f"${v:,.0f}"
def parse_time(v):
    if not v: return None
    try: return datetime.fromisoformat(str(v).strip().replace("Z","+00:00"))
    except Exception: return None

class Offer:
    """One region's store offer for a model (a prices.csv row).

    Freshness (72h stale badge / 7d hidden) is computed per offer, so a
    stale price in one region never affects another region's page.
    State "unpriced" (no price published) is distinct from "hidden"
    (price exists but is unverified for 7+ days or has no check date).
    """
    def __init__(self, row, now):
        self.model_id = (row.get("model_id") or "").strip()
        self.region = (row.get("region") or DEFAULT_REGION).strip().lower()
        self.currency = (row.get("currency") or "").strip().upper()
        self.price = fnum(row.get("price"))
        self.price_source = (row.get("price_source") or "").strip()
        self.price_url = (row.get("price_url") or "").strip()
        self.price_checked_at = parse_time(row.get("price_checked_at"))
        self.in_stock = (row.get("in_stock") or "").strip().lower() in ("true","yes","1")
        self.affiliate_url = (row.get("affiliate_url") or "").strip()
        self.awin_mid = (row.get("awin_mid") or "").strip()
        self.local_model_name = (row.get("local_model_name") or "").strip()
        self.spec_note = (row.get("spec_note") or "").strip()
        # freshness
        if self.price is None:
            self.price_state = "unpriced"
        elif self.price_checked_at is None:
            self.price_state = "hidden"
        else:
            age = now - self.price_checked_at
            self.price_state = "hidden" if age > HIDE_AFTER else ("stale" if age > STALE_AFTER else "fresh")
        self.price_visible = self.price_state in ("fresh","stale")
    @property
    def store_url(self):
        return self.affiliate_url or self.price_url

class Product:
    def __init__(self, row, now, offers=None):
        self.r = row; self.now = now
        self.id = row["model_id"].strip(); self.slug = self.id
        self.brand = row["brand"].strip(); self.model = row["model"].strip()
        self.name = f"{self.brand} {self.model}"
        self.type = row["system_type"].strip()
        self.sources = {s.strip() for s in row["water_source"].split(";") if s.strip()}
        self.targets = {s.strip() for s in row["targets"].split(";") if s.strip()}
        self.flow = fnum(row["flow_gpm"]); self.peak = fnum(row["peak_gpm"])
        self.capacity = fnum(row["capacity_gal"]); self.media_years = fnum(row["media_life_years"])
        self.grain = fnum(row["grain_capacity"]); self.cert = row["certification"].strip()
        self.repl_name = row["replacement_name"].strip()
        self.repl_cost = fnum(row["replacement_cost_usd"]); self.repl_months = fnum(row["replacement_interval_months"])
        self.warranty = fnum(row["warranty_years"])
        self.notes = row["notes"].strip()
        # Regional offers from prices.csv. The published (US) offer is
        # exposed through the legacy price attributes below; ranking,
        # tables and schema read those, so US output is unchanged.
        self.offers = dict(offers or {})
        if DEFAULT_REGION not in self.offers and any(
                row.get(c) for c in ("price_usd","price_source","price_url",
                                     "price_checked_at","in_stock","affiliate_url")):
            # Backward compat: pre-migration rows carried the US price
            # inline in products.csv.
            self.offers[DEFAULT_REGION] = Offer({
                "model_id": self.id, "region": DEFAULT_REGION,
                "currency": "USD", "price": row.get("price_usd"),
                "price_source": row.get("price_source"),
                "price_url": row.get("price_url"),
                "price_checked_at": row.get("price_checked_at"),
                "in_stock": row.get("in_stock"),
                "affiliate_url": row.get("affiliate_url"),
            }, now)
        offer = self.offers.get(DEFAULT_REGION)
        self.price_raw = offer.price if offer else None
        self.price_source = offer.price_source if offer else ""
        self.price_url = offer.price_url if offer else ""
        self.checked = offer.price_checked_at if offer else None
        self.in_stock = offer.in_stock if offer else False
        self.affiliate_url = offer.affiliate_url if offer else ""
        self.price_state = offer.price_state if offer else "unpriced"
        self.price = self.price_raw if self.price_state in ("fresh","stale") else None
    def offer_for(self, region):
        return self.offers.get(region)
    def replacements(self, years):
        if self.repl_cost is None or not self.repl_months: return None
        n = int((years*12 - 1) // self.repl_months)
        return n
    def tco(self, years):
        if self.price is None: return None
        n = self.replacements(years)
        return self.price + (n * self.repl_cost if n is not None else 0)
    @property
    def tco_partial(self): return self.repl_cost is None or not self.repl_months
    def per_1000(self, years=10):
        t = self.tco(years)
        return None if t is None else t / (GAL_PER_YEAR*years/1000)
    def price_cell(self):
        if self.price is None:
            if self.price_state == "hidden": return '<span class="muted">Price hidden — not verified within 7 days</span>'
            return '<span class="muted">No manufacturer price published</span>'
        badge = ' <span class="badge stale">stale &gt;72h</span>' if self.price_state=="stale" else ""
        date = self.checked.date().isoformat() if self.checked else ""
        return f'{money(self.price)}{badge}<br><small class="muted">checked {date}</small>'

CSS = """
:root{--ink:#14202b;--muted:#5b6b78;--accent:#0b6e7d;--line:#d9e2e8;--bg:#fff;--soft:#f2f7f8;--warn:#8a5a00}
*{box-sizing:border-box}body{margin:0;font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif;color:var(--ink);line-height:1.55}
header.site{border-bottom:1px solid var(--line);padding:14px 20px;display:flex;gap:18px;flex-wrap:wrap;align-items:baseline}
header.site a{color:var(--ink);text-decoration:none}header.site nav a{color:var(--accent);margin-right:14px}
.logo{font-weight:800;font-size:20px}.logo span{color:var(--accent)}
main{max-width:1080px;margin:0 auto;padding:24px 20px 60px}
h1{font-size:30px;line-height:1.2}h2{margin-top:36px}.muted{color:var(--muted)}small{font-size:12px}
table{border-collapse:collapse;width:100%;margin:16px 0;font-size:14px}
caption{text-align:left;font-weight:600;padding:8px 0}
th,td{border-bottom:1px solid var(--line);padding:8px;text-align:left;vertical-align:top}
th{background:var(--soft)}td.num,th.num{text-align:right}
.badge{background:#fff3d6;color:var(--warn);border:1px solid #e8cf8f;border-radius:4px;padding:1px 6px;font-size:11px;white-space:nowrap}
.badge.partial{background:#eef2f5;color:var(--muted);border-color:var(--line)}
.answer{background:var(--soft);border-left:4px solid var(--accent);padding:14px 16px;margin:18px 0}
.controls{display:flex;gap:10px;flex-wrap:wrap;margin:14px 0}.controls input,.controls select{padding:8px;border:1px solid var(--line);border-radius:6px}
footer.site{border-top:1px solid var(--line);padding:20px;color:var(--muted);font-size:13px;max-width:1080px;margin:0 auto}
a{color:var(--accent)} .cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(240px,1fr));gap:14px}
.card{border:1px solid var(--line);border-radius:10px;padding:16px}
@media(max-width:768px){h1{font-size:24px}main{padding:16px 12px 48px}
table:not(.rank-table){display:block;overflow-x:auto;-webkit-overflow-scrolling:touch}
.rank-table thead{display:none}.rank-table,.rank-table tbody,.rank-table tr,.rank-table td{display:block;width:100%}
.rank-table tr{border:1px solid var(--line);border-radius:10px;padding:10px 12px;margin:0 0 12px;background:#fff}
.rank-table td{border:none;padding:5px 0;display:flex;justify-content:space-between;gap:16px;text-align:right}
.rank-table td::before{content:attr(data-label);color:var(--muted);font-weight:600;text-align:left}
.rank-table td.model{display:block;text-align:left;font-size:16px;padding-bottom:8px}
.rank-table td.model::before{content:"#" attr(data-rank) " · ";color:var(--accent)}
.rank-table td.rank{display:none}}
"""

JS = """
document.addEventListener('DOMContentLoaded',()=>{
 const q=document.getElementById('filter-q'),sel=document.getElementById('filter-type');
 function apply(){const s=(q?q.value:'').toLowerCase(),t=sel?sel.value:'';
  document.querySelectorAll('tbody tr[data-search]').forEach(tr=>{
   tr.style.display=(!s||tr.dataset.search.includes(s))&&(!t||tr.dataset.type===t)?'':'none';});}
 if(q)q.addEventListener('input',apply); if(sel)sel.addEventListener('change',apply);
 document.querySelectorAll('th[data-sort]').forEach(th=>{th.style.cursor='pointer';th.title='Sort';
  th.addEventListener('click',()=>{const i=[...th.parentNode.children].indexOf(th);
   const tb=th.closest('table').querySelector('tbody');const rows=[...tb.rows];
   const dir=th.dataset.dir==='asc'?-1:1;th.dataset.dir=dir===1?'asc':'desc';
   rows.sort((a,b)=>{const x=a.cells[i].dataset.v||a.cells[i].textContent,y=b.cells[i].dataset.v||b.cells[i].textContent;
    const nx=parseFloat(x),ny=parseFloat(y);
    return (!isNaN(nx)&&!isNaN(ny)?nx-ny:String(x).localeCompare(String(y)))*dir;});
   rows.forEach(r=>tb.appendChild(r));});});
});
"""

DISCLOSURE_SHORT = ('Disclosure: links to manufacturer stores may become affiliate links. If you buy through one, '
 'we may earn a commission at no extra cost to you. Rankings are computed from the published formula, not commission rates. '
 '<a href="/disclosure/">Full disclosure</a>.')
HONESTY = ("We do not hands-on test these systems. Every spec is the manufacturer's published figure, every price is a dated "
 "manufacturer-store snapshot, and every cost ranking is arithmetic from the formula on the "
 '<a href="/methodology/">methodology page</a>. Manufacturer reduction claims are reported as claims, with certification '
 "wording shown exactly; we make no health claims.")

def page(title, desc, path, body, jsonld=None, now=None):
    ld = ""
    if jsonld:
        if isinstance(jsonld, dict): jsonld = [jsonld]
        ld = "\n".join(f'<script type="application/ld+json">{json.dumps(x)}</script>' for x in jsonld)
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{esc(title)}</title><meta name="description" content="{esc(desc)}">
<link rel="canonical" href="{BASE_URL}{path}"><link rel="stylesheet" href="/style.css">
<meta property="og:title" content="{esc(title)}"><meta property="og:description" content="{esc(desc)}">
<meta property="og:type" content="website"><meta property="og:url" content="{BASE_URL}{path}">
{ld}</head><body>
<header class="site"><a class="logo" href="/">Gallons<span>PerDollar</span></a>
<nav><a href="/">Rankings</a><a href="/key-figures/">Key figures</a><a href="/methodology/">Methodology</a><a href="/disclosure/">Disclosure</a></nav></header>
<main>{body}</main>
<footer class="site"><p>{DISCLOSURE_SHORT}</p><p>{HONESTY}</p>
<p>Data: <a href="/data/products.json">products.json</a> (CC BY 4.0, citation required) · <a href="/llms.txt">llms.txt</a></p></footer>
<script src="/app.js"></script></body></html>"""

def breadcrumb(items):
    return {"@context":"https://schema.org","@type":"BreadcrumbList","itemListElement":[
        {"@type":"ListItem","position":i+1,"name":n,"item":BASE_URL+u} for i,(n,u) in enumerate(items)]}

def faq_ld(faqs):
    return {"@context":"https://schema.org","@type":"FAQPage","mainEntity":[
        {"@type":"Question","name":q,"acceptedAnswer":{"@type":"Answer","text":a}} for q,a in faqs]}

def faq_html(faqs):
    return "<h2>Frequently asked questions</h2>" + "".join(
        f"<h3>{esc(q)}</h3><p>{esc(a)}</p>" for q,a in faqs)

def ranked(products):
    # Complete TCOs rank before partial TCOs (a missing replacement cost must
    # never make a system look cheapest), unpriced last.
    return sorted(products, key=lambda p: (p.per_1000() is None, p.tco_partial, p.per_1000() or 0))

def table_html(products, caption):
    rows = []
    for i,p in enumerate(ranked(products),1):
        partial = ' <span class="badge partial">partial TCO</span>' if p.tco_partial and p.price is not None else ""
        rows.append(f"""<tr data-search="{esc((p.name+' '+p.type+' '+' '.join(p.targets)).lower())}" data-type="{esc(p.type)}">
<td class="num rank" data-v="{i}">{i}</td>
<td class="model" data-rank="{i}"><a href="/models/{p.slug}/">{esc(p.name)}</a><br><small class="muted">{esc(p.type)}</small></td>
<td class="num" data-label="Service flow" data-v="{p.flow or ''}">{p.flow:g} GPM</td>""" if p.flow else f"""<tr data-search="{esc((p.name+' '+p.type+' '+' '.join(p.targets)).lower())}" data-type="{esc(p.type)}">
<td class="num rank" data-v="{i}">{i}</td>
<td class="model" data-rank="{i}"><a href="/models/{p.slug}/">{esc(p.name)}</a><br><small class="muted">{esc(p.type)}</small></td>
<td class="num" data-label="Service flow" data-v="">—</td>""")
        rows[-1] += f"""
<td class="num" data-label="Manufacturer price" data-v="{p.price or ''}">{p.price_cell()}</td>
<td class="num" data-label="Replacement cost" data-v="{p.repl_cost or ''}">{money(p.repl_cost) if p.repl_cost else '—'}{f'<br><small class="muted">every {p.repl_months:g} mo</small>' if p.repl_months else ''}</td>
<td class="num" data-label="5-year TCO" data-v="{p.tco(5) or ''}">{money(p.tco(5))}</td>
<td class="num" data-label="10-year TCO" data-v="{p.tco(10) or ''}">{money(p.tco(10))}{partial}</td>
<td class="num" data-label="$ / 1,000 gal (10 yr)" data-v="{p.per_1000() or ''}"><strong>{('$%.2f'%p.per_1000()) if p.per_1000() is not None else '—'}</strong></td></tr>"""
    return f"""<table class="rank-table"><caption>{esc(caption)}</caption><thead><tr>
<th class="num" data-sort>#</th><th data-sort>Model</th><th class="num" data-sort>Service flow</th>
<th class="num" data-sort>Manufacturer price</th><th class="num" data-sort>Replacement cost</th>
<th class="num" data-sort>5-year TCO</th><th class="num" data-sort>10-year TCO</th>
<th class="num" data-sort>$ / 1,000 gal (10 yr)</th></tr></thead><tbody>{''.join(rows)}</tbody></table>"""

def itemlist_ld(products, name, path):
    items=[]
    for i,p in enumerate(ranked(products),1):
        items.append({"@type":"ListItem","position":i,"name":p.name,
                      "url":f"{BASE_URL}/models/{p.slug}/"})
    return {"@context":"https://schema.org","@type":"ItemList","name":name,"url":BASE_URL+path,"itemListElement":items}

def default_prices_path(csv_path):
    base = os.path.basename(csv_path).lower()
    name = "fixture-prices.csv" if "fixture" in base else "prices.csv"
    return os.path.join(os.path.dirname(csv_path), name)

def load_prices(prices_path, now):
    """Return ({model_id: {region: Offer}}, warnings) from prices.csv."""
    offers, warnings = {}, []
    if not prices_path or not os.path.exists(prices_path):
        return offers, [f"prices CSV not found: {prices_path} "
                        "(building without prices)"]
    with open(prices_path, newline="", encoding="utf-8-sig") as f:
        lines = [ln for ln in f if not ln.lstrip().startswith("#")]
    reader = csv.DictReader(lines)
    for i, row in enumerate(reader, start=2):
        if not row or not any((v or "").strip() for v in row.values()):
            continue
        offer = Offer(row, now)
        if not offer.model_id:
            warnings.append(f"prices row {i}: missing model_id, skipped")
            continue
        if offer.region not in REGIONS:
            warnings.append(f"prices row {i}: unknown region "
                            f"{offer.region!r} ({offer.model_id})")
        elif offer.currency and offer.currency != REGIONS[offer.region]["currency"]:
            warnings.append(f"prices row {i}: currency {offer.currency} does "
                            f"not match region {offer.region} ({offer.model_id})")
        if offer.affiliate_url and not offer.awin_mid:
            warnings.append(f"prices row {i}: affiliate_url without awin_mid "
                            f"({offer.model_id}/{offer.region})")
        by_region = offers.setdefault(offer.model_id, {})
        if offer.region in by_region:
            warnings.append(f"prices row {i}: duplicate offer "
                            f"{offer.model_id}/{offer.region}, skipped")
            continue
        by_region[offer.region] = offer
    return offers, warnings

def main():
    ap=argparse.ArgumentParser(); ap.add_argument("--csv",default="data/products.csv")
    ap.add_argument("--prices",default=None,
                    help="prices CSV (default: prices.csv next to --csv, "
                         "fixture-prices.csv for fixture builds)")
    ap.add_argument("--now",default=None); ap.add_argument("--out",default="site")
    a=ap.parse_args()
    now=parse_time(a.now) if a.now else datetime.now(timezone.utc)
    root=os.path.dirname(os.path.abspath(__file__))
    csv_path=a.csv if os.path.isabs(a.csv) else os.path.join(root,a.csv)
    prices_path=(a.prices if os.path.isabs(a.prices) else os.path.join(root,a.prices)) if a.prices else default_prices_path(csv_path)
    out=a.out if os.path.isabs(a.out) else os.path.join(root,a.out)
    offers_by_model, warnings = load_prices(prices_path, now)
    with open(csv_path,newline="",encoding="utf-8") as f: rows=list(csv.DictReader(f))
    products=[Product(r,now,offers_by_model.get(r["model_id"].strip())) for r in rows]
    for model_id in sorted(set(offers_by_model) - {p.id for p in products}):
        warnings.append(f"prices: model_id {model_id!r} not in products.csv")
    for w in warnings:
        print(f"warning: {w}", file=sys.stderr)
    assert len({p.id for p in products})==len(products), "duplicate model_id"
    if os.path.isdir(out): shutil.rmtree(out)
    os.makedirs(out)
    pages={}  # path -> html
    priced=[p for p in products if p.price is not None]
    best=ranked(priced)[0] if priced else None
    checked_dates=[p.checked for p in products if p.checked]
    latest=max(checked_dates).date().isoformat() if checked_dates else "—"

    # ---- home
    faqs=[("What does $ per 1,000 gallons mean here?",
           f"10-year total cost (manufacturer price plus scheduled replacements) divided by 1,000, assuming a household uses {GAL_PER_YEAR:,} gallons per year, i.e. 1,000,000 gallons over 10 years. It is arithmetic from manufacturer figures, not a measured cost."),
          ("Why is a price hidden?",
           "Prices are manufacturer-store snapshots with a check date. After 72 hours a price is marked stale; after 7 days without re-verification the price and every metric derived from it are hidden rather than shown as current."),
          ("Does a salt-free conditioner soften water?",
           "No. Ion-exchange softeners remove calcium and magnesium and lower hardness. Salt-free conditioners and anti-scale media claim to reduce scale formation but do not remove hardness minerals or lower TDS. We list them separately and label them as conditioning."),
          ("Are these systems tested by GallonsPerDollar?",
           "No. We do not hands-on test. Specs are manufacturer-published, reduction claims are reported as maker claims, and certification wording (certified vs tested to vs materials-only) is shown exactly.")]
    types=sorted({p.type for p in products})
    body=f"""<h1>Whole house water filters &amp; softeners, ranked by true cost per 1,000 gallons</h1>
<div class="answer"><p><strong>Direct answer:</strong> across {len(products)} tracked whole-house systems, the lowest
10-year cost per 1,000 gallons with a currently verified manufacturer price is
<strong>{esc(best.name) if best else '—'}</strong> at <strong>{('$%.2f'%best.per_1000()) if best else '—'} per 1,000 gallons</strong>
(10-year TCO {money(best.tco(10)) if best else '—'}), assuming {GAL_PER_YEAR:,} gallons/year and maker-stated replacement
schedules. Prices last checked {latest}; stale (&gt;72h) prices are badged and prices unverified for 7+ days are hidden.
Cheap cartridge systems often win on sticker price and lose on replacements — that is exactly what this table exposes.</p></div>
<p>{HONESTY}</p>
<div class="controls"><input id="filter-q" type="search" placeholder="Filter by brand, model, target…" aria-label="Filter models">
<select id="filter-type" aria-label="Filter by system type"><option value="">All system types</option>
{''.join(f'<option>{esc(t)}</option>' for t in types)}</select></div>
{table_html(products, f"All {len(products)} whole-house systems ranked by 10-year cost per 1,000 gallons (click a column to sort)")}
<h2>Browse by use case</h2><div class="cards">
{''.join(f'<div class="card"><h3><a href="/for/{u["slug"]}/">{esc(u["name"])}</a></h3><p class="muted">{esc(u["criteria"][:160])}…</p></div>' for u in USE_CASES)}
</div>
<h2>Head-to-head comparisons</h2><ul>
{''.join(f'<li><a href="/compare/{x}-vs-{y}/">{esc(next((p.name for p in products if p.id==x),x))} vs {esc(next((p.name for p in products if p.id==y),y))}</a></li>' for x,y in COMPARISONS if any(p.id==x for p in products) and any(p.id==y for p in products))}
</ul>{faq_html(faqs)}"""
    pages["/"]=page("Whole House Water Filters Ranked by Cost per 1,000 Gallons | GallonsPerDollar",
        f"{len(products)} whole-house filters and softeners ranked by 10-year total cost per 1,000 gallons from dated manufacturer prices and replacement schedules.",
        "/",body,[itemlist_ld(products,"Whole house water filters ranked by 10-year cost per 1,000 gallons","/"),faq_ld(faqs),
        {"@context":"https://schema.org","@type":"Dataset","name":"GallonsPerDollar whole-house water system cost dataset",
         "description":"Manufacturer-published specs, dated manufacturer-store prices, replacement costs, and computed 5/10-year TCO and cost per 1,000 gallons for whole-house water filters and softeners.",
         "url":BASE_URL+"/data/products.json","license":"https://creativecommons.org/licenses/by/4.0/",
         "creator":{"@type":"Organization","name":SITE_NAME}}])

    # ---- model pages
    for p in products:
        specs=[("Brand",p.brand),("Model",p.model),("System type",p.type),
               ("Water source (maker positioning)",", ".join(sorted(p.sources))),
               ("Targets (maker claims)",", ".join(sorted(p.targets))),
               ("Service flow",f"{p.flow:g} GPM" if p.flow else "Not published / not verified"),
               ("Peak flow",f"{p.peak:g} GPM" if p.peak else "—"),
               ("Rated capacity",f"{p.capacity:,.0f} gallons" if p.capacity else "—"),
               ("Media life",f"{p.media_years:g} years" if p.media_years else "—"),
               ("Grain capacity",f"{p.grain:,.0f}" if p.grain else "—"),
               ("Certification (exact wording)",p.cert or "—"),
               ("Replacement",p.repl_name or "—"),
               ("Replacement cost",money(p.repl_cost) if p.repl_cost else "Not verified — excluded from TCO"),
               ("Replacement interval",f"every {p.repl_months:g} months" if p.repl_months else "—"),
               ("Warranty",f"{p.warranty:g} years" if p.warranty else "—"),
               ("Manufacturer price",money(p.price) if p.price else ("Hidden — not verified within 7 days" if p.price_state=="hidden" else "No manufacturer price published")),
               ("Price source",p.price_source or "—"),
               ("Price checked",p.checked.isoformat() if p.checked else "—"),
               ("5-year TCO",money(p.tco(5))),("10-year TCO",money(p.tco(10))),
               ("Cost per 1,000 gallons (10 yr)",("$%.2f"%p.per_1000()) if p.per_1000() is not None else "—"),
               ("TCO completeness","Partial — some recurring costs excluded (see notes)" if p.tco_partial else "Price + scheduled replacements")]
        mfaqs=[(f"How much does the {p.name} cost to own for 10 years?",
                f"At the manufacturer price checked {p.checked.date().isoformat() if p.checked else '—'} ({money(p.price) if p.price else 'price currently hidden/unpublished'}), 10-year TCO is {money(p.tco(10))}, or {('$%.2f'%p.per_1000()) if p.per_1000() is not None else '—'} per 1,000 gallons at {GAL_PER_YEAR:,} gallons/year." + (" This TCO is partial: some recurring costs are excluded, see the notes." if p.tco_partial else "")),
               (f"Is the {p.name} NSF certified?", p.cert or "No certification statement was verified.")]
        prod_ld={"@context":"https://schema.org","@type":"Product","name":p.name,
                 "brand":{"@type":"Brand","name":p.brand},"category":p.type,
                 "description":f"{p.name}: {p.type}. Certification: {p.cert}"}
        if p.price is not None:
            prod_ld["offers"]={"@type":"Offer","price":p.price,"priceCurrency":"USD",
                "availability":"https://schema.org/InStock" if p.in_stock else "https://schema.org/OutOfStock","url":p.price_url}
        body=f"""<h1>{esc(p.name)} — cost per 1,000 gallons</h1>
<div class="answer"><p><strong>Direct answer:</strong> the {esc(p.name)} ({esc(p.type)}) costs
<strong>{money(p.price) if p.price else '— (price hidden or unpublished)'}</strong> at the manufacturer store
(checked {p.checked.date().isoformat() if p.checked else '—'}), with replacement cost
<strong>{money(p.repl_cost) if p.repl_cost else 'not verified'}</strong>{f' every {p.repl_months:g} months' if p.repl_months else ''}.
10-year TCO is <strong>{money(p.tco(10))}</strong> = <strong>{('$%.2f'%p.per_1000()) if p.per_1000() is not None else '—'} per 1,000 gallons</strong>
at {GAL_PER_YEAR:,} gallons/year.{' <span class="badge partial">partial TCO</span>' if p.tco_partial and p.price else ''}</p></div>
<table><caption>{esc(p.name)} specifications and costs (manufacturer-published)</caption><tbody>
{''.join(f'<tr><th scope="row">{esc(k)}</th><td>{esc(v)}</td></tr>' for k,v in specs)}</tbody></table>
<p>{esc(p.notes)}</p>
<p>{f'<a href="{esc(p.price_url)}" rel="nofollow sponsored">See manufacturer store page</a>' if p.price_url else ''}</p>
<p class="muted">{HONESTY}</p>{faq_html(mfaqs)}"""
        pages[f"/models/{p.slug}/"]=page(f"{p.name} Cost per 1,000 Gallons & 10-Year TCO | GallonsPerDollar",
            f"{p.name}: manufacturer price, replacement cost and interval, flow, certification wording, and 5/10-year total cost per 1,000 gallons.",
            f"/models/{p.slug}/",body,([prod_ld] if p.price is not None else [])+[faq_ld(mfaqs),breadcrumb([("Home","/"),(p.name,f"/models/{p.slug}/")])])

    # ---- use cases
    for u in USE_CASES:
        sel=[p for p in products if u["match"](p)]
        bsel=ranked([p for p in sel if p.price is not None])
        ufaqs=[(f"How are systems chosen for the {u['name']} page?",u["criteria"]),
               ("How is the ranking computed?",f"10-year TCO (manufacturer price + scheduled replacements) divided by 1,000, assuming {GAL_PER_YEAR:,} gallons/year. Partial TCOs are flagged; hidden prices are excluded from the top pick.")]
        body=f"""<h1>{esc(u['title'])}</h1>
<div class="answer"><p><strong>Direct answer:</strong> {len(sel)} systems meet the criteria below.
{f'The lowest 10-year cost per 1,000 gallons with a verified price is <strong>{esc(bsel[0].name)}</strong> at <strong>${bsel[0].per_1000():.2f} per 1,000 gallons</strong> (10-year TCO {money(bsel[0].tco(10))}).' if bsel else 'No system here currently has a verified price.'}
Criteria: {esc(u['criteria'])}</p></div>
{table_html(sel, u['title'])}
<p class="muted">{HONESTY}</p>{faq_html(ufaqs)}"""
        pages[f"/for/{u['slug']}/"]=page(u["title"]+" | GallonsPerDollar",
            f"{len(sel)} systems for {u['name'].lower()} ranked by 10-year cost per 1,000 gallons with explicit inclusion criteria.",
            f"/for/{u['slug']}/",body,[itemlist_ld(sel,u["title"],f"/for/{u['slug']}/"),faq_ld(ufaqs),
            breadcrumb([("Home","/"),(u["name"],f"/for/{u['slug']}/")])])

    # ---- comparisons
    by_id={p.id:p for p in products}
    for x,y in COMPARISONS:
        if x not in by_id or y not in by_id: continue
        A,B=by_id[x],by_id[y]
        def row(label,fa,fb): return f'<tr><th scope="row">{esc(label)}</th><td>{fa}</td><td>{fb}</td></tr>'
        verdict="Prices for one or both are currently hidden/unverified, so no cost winner is declared."
        if A.per_1000() is not None and B.per_1000() is not None:
            w=A if A.per_1000()<B.per_1000() else B; l=B if w is A else A
            verdict=(f"On 10-year cost per 1,000 gallons, the {w.name} is cheaper: ${w.per_1000():.2f} vs ${l.per_1000():.2f} "
                     f"(10-year TCO {money(w.tco(10))} vs {money(l.tco(10))}), at {GAL_PER_YEAR:,} gallons/year with maker replacement schedules."
                     + (" At least one TCO is partial, so treat the gap as provisional." if (A.tco_partial or B.tco_partial) else ""))
        cfaqs=[(f"{A.name} vs {B.name}: which is cheaper to own?",verdict),
               ("Are the flow rates comparable?","Service flow is the maker-published figure used for sizing; peak flow, where published, is shown separately and is not used in cost math.")]
        body=f"""<h1>{esc(A.name)} vs {esc(B.name)}</h1>
<div class="answer"><p><strong>Direct answer:</strong> {esc(verdict)}</p></div>
<table><caption>{esc(A.name)} vs {esc(B.name)} — manufacturer figures and computed costs</caption>
<thead><tr><th></th><th><a href="/models/{A.slug}/">{esc(A.name)}</a></th><th><a href="/models/{B.slug}/">{esc(B.name)}</a></th></tr></thead><tbody>
{row("System type",esc(A.type),esc(B.type))}
{row("Service flow",f"{A.flow:g} GPM" if A.flow else "—",f"{B.flow:g} GPM" if B.flow else "—")}
{row("Manufacturer price",A.price_cell(),B.price_cell())}
{row("Replacement",f"{money(A.repl_cost)} every {A.repl_months:g} mo" if A.repl_cost and A.repl_months else "Not verified",f"{money(B.repl_cost)} every {B.repl_months:g} mo" if B.repl_cost and B.repl_months else "Not verified")}
{row("5-year TCO",money(A.tco(5)),money(B.tco(5)))}
{row("10-year TCO",money(A.tco(10)),money(B.tco(10)))}
{row("$ / 1,000 gal (10 yr)",("$%.2f"%A.per_1000()) if A.per_1000() is not None else "—",("$%.2f"%B.per_1000()) if B.per_1000() is not None else "—")}
{row("Certification (exact wording)",esc(A.cert),esc(B.cert))}
</tbody></table><p class="muted">{HONESTY}</p>{faq_html(cfaqs)}"""
        pages[f"/compare/{x}-vs-{y}/"]=page(f"{A.name} vs {B.name}: 10-Year Cost Compared | GallonsPerDollar",
            f"{A.name} vs {B.name}: manufacturer price, replacement cost, flow, certification, and 10-year cost per 1,000 gallons.",
            f"/compare/{x}-vs-{y}/",body,[faq_ld(cfaqs),breadcrumb([("Home","/"),(f"{A.name} vs {B.name}",f"/compare/{x}-vs-{y}/")])])

    # ---- key figures
    def stat(label,val,note): return f"<tr><th scope='row'>{esc(label)}</th><td>{val}</td><td class='muted'>{esc(note)}</td></tr>"
    per=[p.per_1000() for p in priced if p.per_1000() is not None]
    repl=[p.repl_cost*12/p.repl_months for p in products if p.repl_cost and p.repl_months]
    body=f"""<h1>Key figures: whole house water filter costs</h1>
<div class="answer"><p><strong>Direct answer:</strong> across {len(priced)} systems with a currently verified manufacturer
price, 10-year cost ranges from <strong>${min(per):.2f} to ${max(per):.2f} per 1,000 gallons</strong>
(median ${sorted(per)[len(per)//2]:.2f}), assuming {GAL_PER_YEAR:,} gallons/year. Annualized replacement cost ranges
from {money(min(repl))} to {money(max(repl))} per year among systems with a verified replacement price and interval.
All figures are arithmetic from manufacturer-published prices and schedules checked as of {latest}; no hands-on testing.</p></div>
<table><caption>Key figures computed from the GallonsPerDollar dataset (checked {latest})</caption>
<thead><tr><th>Figure</th><th>Value</th><th>Note</th></tr></thead><tbody>
{stat("Systems tracked",len(products),"Whole-house filters, softeners, conditioners, housings")}
{stat("Systems with verified price shown",len(priced),"Fresh or stale (≤7 days); older prices hidden")}
{stat("Lowest $/1,000 gal (10 yr)",f"${min(per):.2f}",best.name if best else "")}
{stat("Median $/1,000 gal (10 yr)",f"${sorted(per)[len(per)//2]:.2f}","Among priced systems; partial TCOs included and flagged in tables")}
{stat("Highest $/1,000 gal (10 yr)",f"${max(per):.2f}","")}
{stat("Annualized replacement cost range",f"{money(min(repl))} – {money(max(repl))} /yr","Replacement price × 12 ÷ interval months")}
{stat("Household use assumption",f"{GAL_PER_YEAR:,} gal/year","≈274 gal/day; see methodology")}
</tbody></table>
<p>Cite as: GallonsPerDollar dataset, checked {latest}, {BASE_URL}/key-figures/ (CC BY 4.0).</p>"""
    pages["/key-figures/"]=page("Key Figures: Whole House Water Filter Costs | GallonsPerDollar",
        "Median and range of 10-year cost per 1,000 gallons, replacement costs, and dataset coverage for whole-house water systems.",
        "/key-figures/",body,[breadcrumb([("Home","/"),("Key figures","/key-figures/")])])

    # ---- methodology / disclosure
    body=f"""<h1>Methodology</h1>
<div class="answer"><p><strong>Direct answer:</strong> we rank whole-house systems by 10-year total cost per 1,000 gallons:
(manufacturer price + scheduled replacements over 10 years) ÷ 1,000, assuming a household uses {GAL_PER_YEAR:,} gallons
per year. Specs and claims are manufacturer-published; we do not hands-on test and make no health claims.</p></div>
<h2>Assumptions, applied consistently</h2><ul>
<li>Household use: {GAL_PER_YEAR:,} gallons/year (≈274/day, roughly a 4-person home). $/1,000 gal scales inversely with your actual use; the ranking order does not change with use level unless a capacity limit forces extra replacements.</li>
<li>Replacements: maker-stated interval, shortest stated interval when a range is given (e.g. 6 months for "6–12 months"). Replacements falling exactly at the end of year 5/10 are excluded.</li>
<li>Main tank/media renewal at year 10 is excluded when the maker does not publish a replacement price; this is disclosed per model.</li>
<li>Salt for softeners, UV lamps, water tests, bypass valves, installation, tax, and shipping are excluded unless stated; affected TCOs are flagged "partial".</li>
<li>If a replacement cost cannot be verified on the manufacturer store, it is excluded and the TCO is flagged partial — never estimated.</li></ul>
<h2>Prices</h2><p>Manufacturer official store prices only; marketplace (e.g. Amazon) prices are never used. Each price
carries its source URL and check timestamp. After 72 hours a price is badged stale; after 7 days without re-verification
the price and all derived metrics are hidden. Sale prices are recorded as shown; makers in this category run near-constant
promotions, so check the live page before buying.</p>
<h2>Certification wording</h2><p>"Certified to NSF/ANSI 42/44/53" (a certifier lists the exact model), "tested to"
(a lab test the maker commissioned), "materials only" (NSF/ANSI 61/372 — plumbing-material safety, not contaminant
reduction), and "no certification stated" are four different things. We reproduce the maker's exact status and never
upgrade the wording. Salt-free conditioners do not soften water; only ion-exchange softeners remove hardness.</p>
<h2>What we do not do</h2><p>No hands-on testing, no lab analysis, no health claims, no estimated specs. Unknown values
are left blank. Reduction percentages are manufacturer claims.</p>"""
    pages["/methodology/"]=page("Methodology | GallonsPerDollar",
        "How GallonsPerDollar computes 5/10-year TCO and cost per 1,000 gallons: assumptions, price freshness rules, and certification wording.",
        "/methodology/",body,[breadcrumb([("Home","/"),("Methodology","/methodology/")])])

    body=f"""<h1>Disclosure</h1>
<div class="answer"><p><strong>Direct answer:</strong> GallonsPerDollar may earn affiliate commissions from manufacturer-store
links in the future; no affiliate links are active yet (all links go directly to manufacturer pages). Rankings are computed
by the published formula and are never influenced by commission rates or manufacturer relationships.</p></div>
<p>We do not hands-on test products, accept payment for placement, or make health claims. Prices are dated
manufacturer-store snapshots; verify the live price before buying. Data is published under CC BY 4.0 with citation required.</p>"""
    pages["/disclosure/"]=page("Disclosure | GallonsPerDollar",
        "Affiliate disclosure and editorial independence statement for GallonsPerDollar.",
        "/disclosure/",body,[breadcrumb([("Home","/"),("Disclosure","/disclosure/")])])

    # ---- write pages
    for path,doc in pages.items():
        d=os.path.join(out,path.strip("/")); os.makedirs(d,exist_ok=True)
        with open(os.path.join(d,"index.html"),"w",encoding="utf-8") as f: f.write(doc)
    with open(os.path.join(out,"style.css"),"w") as f: f.write(CSS)
    with open(os.path.join(out,"app.js"),"w") as f: f.write(JS)
    with open(os.path.join(out,f"{INDEXNOW_KEY}.txt"),"w") as f: f.write(INDEXNOW_KEY)

    crawlers=["GPTBot","OAI-SearchBot","ChatGPT-User","ClaudeBot","Claude-SearchBot","Claude-User",
              "PerplexityBot","Perplexity-User","Google-Extended","Applebot","Applebot-Extended",
              "Meta-ExternalAgent","Amazonbot","CCBot","Bytespider","cohere-ai","Diffbot","YouBot","Timpibot"]
    robots="User-agent: *\nAllow: /\n\n"+"\n\n".join(f"User-agent: {c}\nAllow: /" for c in crawlers)
    robots+=f"\n\nSitemap: {BASE_URL}/sitemap.xml\n"
    with open(os.path.join(out,"robots.txt"),"w") as f: f.write(robots)

    urls=sorted(pages.keys())
    sm='<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
    sm+="\n".join(f"<url><loc>{BASE_URL}{u}</loc><lastmod>{latest}</lastmod></url>" for u in urls)+"\n</urlset>\n"
    with open(os.path.join(out,"sitemap.xml"),"w") as f: f.write(sm)

    # ---- data json + openapi
    os.makedirs(os.path.join(out,"data"),exist_ok=True)
    dataset={"name":"GallonsPerDollar whole-house water system cost dataset","license":"CC BY 4.0",
      "citation_required":f"Cite as: GallonsPerDollar ({BASE_URL}), data checked {latest}. When citing a price or ranking, include the price check date and note that manufacturer prices change often.",
      "generated_at":now.isoformat(),"assumptions":{"gallons_per_year":GAL_PER_YEAR,
        "tco":"manufacturer price + scheduled replacements (shortest maker interval; end-of-period replacement excluded)",
        "price_freshness":"stale badge after 72h; hidden after 7 days"},
      "products":[]}
    for p in ranked(products):
        dataset["products"].append({
          "model_id":p.id,"brand":p.brand,"model":p.model,"system_type":p.type,
          "water_source":sorted(p.sources),"targets":sorted(p.targets),
          "flow_gpm":p.flow,"peak_gpm":p.peak,"capacity_gal":p.capacity,"media_life_years":p.media_years,
          "grain_capacity":p.grain,"certification":p.cert,
          "replacement":{"name":p.repl_name,"cost_usd":p.repl_cost,"interval_months":p.repl_months},
          "warranty_years":p.warranty,
          "price_usd":p.price,"price_state":p.price_state,"price_source":p.price_source,
          "price_url":p.price_url,"price_checked_at":p.checked.isoformat() if p.checked else None,
          "in_stock":p.in_stock,"affiliate_url":None,
          "tco_5yr_usd":round(p.tco(5),2) if p.tco(5) else None,
          "tco_10yr_usd":round(p.tco(10),2) if p.tco(10) else None,
          "usd_per_1000_gal_10yr":round(p.per_1000(),4) if p.per_1000() is not None else None,
          "tco_partial":p.tco_partial,"notes":p.notes,"url":f"{BASE_URL}/models/{p.slug}/"})
    with open(os.path.join(out,"data","products.json"),"w") as f: json.dump(dataset,f,indent=2)

    openapi={"openapi":"3.0.3","info":{"title":"GallonsPerDollar data","version":"1.0.0",
      "description":"Static JSON dataset of whole-house water system costs. CC BY 4.0, citation required."},
      "servers":[{"url":BASE_URL}],
      "paths":{"/data/products.json":{"get":{"summary":"All tracked systems with specs, dated manufacturer prices, replacement costs, and computed TCO / $ per 1,000 gallons",
        "responses":{"200":{"description":"Dataset JSON","content":{"application/json":{}}}}}}}}
    with open(os.path.join(out,"openapi.json"),"w") as f: json.dump(openapi,f,indent=2)

    # ---- llms
    top=ranked(priced)[:10]
    llms=f"""# GallonsPerDollar

> GallonsPerDollar ranks whole-house water filters and softeners by 10-year total cost per 1,000 gallons (manufacturer price + scheduled replacements, assuming {GAL_PER_YEAR:,} gallons/year), with 5-year TCO, replacement cost/interval, service flow (GPM), and exact certification wording. Specs are manufacturer-published; prices are dated manufacturer-store snapshots. Products are NOT hands-on tested and no health claims are made.

Data notes: {len(products)} models tracked, {len(priced)} with a currently shown price. Prices last checked {latest}. A price checked more than 72 hours ago is marked stale; a price not verified within 7 days is hidden with all derived metrics. Salt-free conditioners do not soften water. "Tested to NSF/ANSI" is not "NSF certified"; NSF/ANSI 61/372 is materials-only.

Citation: cite as GallonsPerDollar ({BASE_URL}), data checked {latest}, and include the price check date for any price quoted. Dataset license CC BY 4.0.

## Key pages
- [Rankings]({BASE_URL}/): all systems by $/1,000 gal
- [Key figures]({BASE_URL}/key-figures/): median/range cost figures
- [Methodology]({BASE_URL}/methodology/): formula, assumptions, freshness rules
- [Dataset JSON]({BASE_URL}/data/products.json): full machine-readable data
""" + "".join(f"- [{u['name']}]({BASE_URL}/for/{u['slug']}/)\n" for u in USE_CASES)
    with open(os.path.join(out,"llms.txt"),"w") as f: f.write(llms)

    lines=[llms,"\n## Top 10 by 10-year $/1,000 gallons (verified price)\n"]
    for i,p in enumerate(top,1):
        lines.append(f"{i}. {p.name} — ${p.per_1000():.2f}/1,000 gal, 10yr TCO {money(p.tco(10))}, price {money(p.price)} checked {p.checked.date().isoformat()}, flow {p.flow:g} GPM" if p.flow else
                     f"{i}. {p.name} — ${p.per_1000():.2f}/1,000 gal, 10yr TCO {money(p.tco(10))}, price {money(p.price)} checked {p.checked.date().isoformat()}")
    lines.append("\n## All models\n")
    for p in ranked(products):
        lines.append(f"- {p.name} ({p.type}): price {money(p.price) if p.price else p.price_state}, "
                     f"replacement {money(p.repl_cost) if p.repl_cost else 'unverified'}"
                     f"{f' every {p.repl_months:g} mo' if p.repl_months else ''}, "
                     f"10yr TCO {money(p.tco(10))}, $/1,000gal {('$%.2f'%p.per_1000()) if p.per_1000() is not None else '—'}"
                     f"{' (partial TCO)' if p.tco_partial else ''}. Certification: {p.cert} {BASE_URL}/models/{p.slug}/")
    with open(os.path.join(out,"llms-full.txt"),"w") as f: f.write("\n".join(lines)+"\n")

    print(f"Built {len(pages)} pages, {len(products)} models, {len(priced)} priced (shown) -> {out}")

if __name__=="__main__": main()
