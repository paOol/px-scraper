"""Realtor.com home page: the address, the facts, the status, and the estimate, as a property record (see realty.py).

The data is in <script id="__NEXT_DATA__">, in an object that has `property_id`, `location`, and
`description`. This module has no fixed path to that object: it walks the tree and takes the object
with the ID of the URL. If the page has no such data, the facts come from its schema.org data.
"""

import re
from urllib.parse import urlsplit

from . import generic, realty
from .dom import clean

NAME = "realtor_property"
SITE = "realtor"
HOSTS = {"www.realtor.com", "realtor.com"}
DETAIL = re.compile(r"^/realestateandhomes-detail/([^/]+)/?$")
# The last part of the address in the URL is the property ID: M28008-91137 is the ID 2800891137.
ID = re.compile(r"(?:^|_)M(\d{5})-(\d{5})$")


def slug_of(url):
    parts = urlsplit(url)
    found = DETAIL.match(parts.path) if (parts.hostname or "").lower() in HOSTS else None
    return found.group(1) if found else None


def id_of(url):
    found = ID.search(slug_of(url) or "")
    return found.group(1) + found.group(2) if found else None


def match(url):
    return slug_of(url) is not None


def plan(url):
    # Without the query string: it has only tracking values.
    return [f"https://www.realtor.com/realestateandhomes-detail/{slug_of(url)}"]


def home_of(tree, wanted):
    """The object for a home: with this property ID, else the one with the most fields."""
    best = None
    stack = [tree]
    while stack:
        node = stack.pop()
        if isinstance(node, list):
            stack.extend(reversed(node))
        elif isinstance(node, dict):
            if node.get("property_id") and isinstance(node.get("location"), dict) and isinstance(node.get("description"), dict):
                if wanted and str(node["property_id"]) == wanted:
                    return node
                if not wanted and (best is None or len(node) > len(best)):
                    best = node
            stack.extend(reversed(list(node.values())))
    return best


def part(node, *names):
    """The value at a path of names, or None when a step is not there."""
    for name in names:
        node = node.get(name) if isinstance(node, dict) else None
    return node


def status_of(home):
    """Realtor.com keeps "for_sale" for a home that is under contract, and says so in its flags."""
    flags = home.get("flags") if isinstance(home.get("flags"), dict) else {}
    if flags.get("is_pending") or flags.get("is_contingent"):
        return "pending"
    if flags.get("is_coming_soon"):
        return "coming_soon"
    return home.get("status")


def estimate_of(home):
    """Realtor.com shows estimates from more than one supplier, and marks one as the best."""
    values = [value for value in part(home, "estimates", "current_values") or [] if isinstance(value, dict) and value.get("estimate")]
    best = next((value for value in values if value.get("isbest_homevalue")), values[0] if values else {})
    return best.get("estimate")


def baths_of(about):
    if about.get("baths_consolidated") not in (None, ""):
        return about["baths_consolidated"]
    full, half = about.get("baths_full"), about.get("baths_half")
    if isinstance(full, (int, float)) or isinstance(half, (int, float)):
        return (full or 0) + 0.5 * (half or 0)
    return about.get("baths")


def from_home(home, url):
    where = part(home, "location", "address") or {}
    about = home.get("description") or {}
    kind = " ".join(dict.fromkeys(text for text in (about.get("type"), about.get("sub_type")) if isinstance(text, str) and text))
    seller = next((who for who in home.get("advertisers") or [] if isinstance(who, dict)), {})
    source = home.get("source") if isinstance(home.get("source"), dict) else {}
    return {
        "street": where.get("line"),
        "unit": where.get("unit"),
        "city": where.get("city"),
        "state": where.get("state_code") or where.get("state"),
        "zip": where.get("postal_code"),
        "county": part(home, "location", "county", "name"),
        "type": kind,
        # For a condo, `units` counts the homes of the whole complex.
        "units": about.get("units") if "multi" in kind or "plex" in kind else None,
        "sqft": about.get("sqft"),
        "year_built": about.get("year_built"),
        "beds": about.get("beds"),
        "baths": baths_of(about),
        "status": status_of(home),
        "estimate": estimate_of(home),
        "list_price": home.get("list_price"),
        "last_sold_date": home.get("last_sold_date"),
        "last_sold_price": home.get("last_sold_price"),
        "url": home.get("href") if isinstance(home.get("href"), str) and home["href"].startswith("https://www.realtor.com/") else url,
        "property_id": home.get("property_id"),
        "latitude": part(where, "coordinate", "lat"),
        "longitude": part(where, "coordinate", "lon"),
        "lot_sqft": about.get("lot_sqft"),
        "stories": about.get("stories"),
        "hoa_fee": part(home, "hoa", "fee"),
        "price_per_sqft": home.get("price_per_sqft"),
        "listed_date": home.get("list_date"),
        "days_on_market": source.get("days_on_mls"),
        "county_fips": part(home, "location", "county", "fips_code"),
        "mls_id": source.get("listing_id"),
        "mls_name": source.get("name"),
        "agent_name": seller.get("name"),
        "broker_name": part(seller, "office", "name") or part(seller, "broker", "name"),
        "description": clean(about["text"]) if isinstance(about.get("text"), str) else None,
        "photos": [photo.get("href") for photo in home.get("photos") or [] if isinstance(photo, dict)],
    }


def extract(page):
    if page.document is None or not slug_of(page.url):
        return None
    facts = realty.schema_facts(generic.json_ld(page.document))
    for script in page.document.elements("script"):
        if script.get("id") == "__NEXT_DATA__":
            home = home_of(generic.parse(script.text or ""), id_of(page.url))
            if home is not None:
                # The page data has more facts than the schema.org data, and it wins where the two have the same fact.
                facts.update({name: value for name, value in from_home(home, page.url).items() if not realty.empty(value)})
    if not facts.get("street") and not facts.get("zip"):
        return None
    facts.setdefault("url", page.url)
    facts.setdefault("property_id", id_of(page.url))
    return realty.record(SITE, facts)


canonical = realty.canonical
incomplete = realty.incomplete
markdown = realty.markdown
text = realty.text
