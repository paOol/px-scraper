"""Homes.com property page: the address, the facts, the status, and the estimate, as a property record (see realty.py).

The address and the main facts are in the schema.org data of the page. The other facts are only in
the markup: the status in the pill above the address, the bathrooms in the line below it, the county
in the breadcrumbs, the home type in the facts cards, the sales in the "Property History" table, and
the estimate in "Ownership History". A page for a home that is on the market has no estimate.
"""

import re
from urllib.parse import urlsplit

from . import generic, realty
from .dom import clean, has, number, text as text_at

NAME = "homes_property"
SITE = "homes"
HOSTS = {"www.homes.com", "homes.com"}
PROPERTY = re.compile(r"^/property/([^/]+)/([a-z0-9]+)/?$", re.IGNORECASE)
ACRE = 43560  # square feet


def id_of(url):
    parts = urlsplit(url)
    found = PROPERTY.match(parts.path) if (parts.hostname or "").lower() in HOSTS else None
    return found.group(2).lower() if found else None


def match(url):
    return id_of(url) is not None


def plan(url):
    # Without the query string and the fragment: they select a listing of the past, or they are tracking values.
    path = urlsplit(url).path
    return [f"https://www.homes.com{path if path.endswith('/') else path + '/'}"]


def cards(root):
    """The facts cards: title -> text."""
    found = {}
    for card in root.xpath(f'//*[{has("home-facts-card")}]'):
        title = text_at(card, f'.//*[{has("home-facts-card-title")}]')
        value = text_at(card, f'.//*[{has("home-facts-card-text")}]')
        if title and value:
            found.setdefault(title, value)
    return found


def details(root):
    """Every line of the "Home Details" lists."""
    return [line for line in (clean(item.text_content()) for item in root.xpath(f'//li[{has("amenities-detail")}]')) if line]


def labelled(lines, *labels):
    """The value of the first line that starts with one of the labels: "Parcel Number: 17864327" gives "17864327"."""
    for label in labels:
        for line in lines:
            if line.lower().startswith(label.lower()):
                return line[len(label):].lstrip(" :") or None
    return None


def status_of(root, about, facts):
    """The status wording: "SOLD JAN 30, 2026", "UNDER CONTRACT", "NOT LISTED FOR SALE".

    The pill of a home that is for sale shows the open house or a price drop, and not the status.
    """
    pill = text_at(root, f'//*[{has("property-info-status-pill")}]') or ""
    known = realty.status_of(pill)
    if known:
        return pill
    # The page title of a listing ends with its status: "... - For Sale".
    title = about["open_graph"].get("og:title") or ""
    ending = title.rsplit(" - ", 1)[-1] if " - " in title else ""
    if realty.status_of(ending):
        return ending
    return facts.get("status")


def history(root):
    """(event, date, price) for each row of the "Property History" table, the newest first."""
    for row in root.xpath(f'//table[{has("price-table")}]//tr[td]'):
        event = text_at(row, f'.//td[{has("price-event")}]')
        when = text_at(row, f'.//*[{has("long-date")}]', f'.//*[{has("price-year")}]')
        price = text_at(row, f'.//td[{has("price-price")}]')
        if event:
            yield event, when, number(price) if price and "$" in price else None


def listed_on(events):
    """The day on which the home went on the market: the newest "For Sale" event, unless a sale came after it."""
    for event, when, _ in events:
        if event.lower() == "sold":
            return None
        if event.lower() == "for sale":
            return when
    return None


def owned(root, label):
    """A value of "Ownership History", by its label."""
    for item in root.xpath(f'//*[{has("ownership-category-item")}]'):
        if text_at(item, f'.//*[{has("ownership-category-label")}]') == label:
            return text_at(item, f'.//*[{has("ownership-category-value")}]')
    return None


def lot_of(*texts):
    """Square feet from "1,512 Sq Ft Lot" or "0.25 Acre Lot"."""
    for text in texts:
        found = re.search(r"([\d,.]+)\s*(sq\.?\s*ft|acres?)\b", text or "", re.IGNORECASE)
        if found and number(found.group(1)):
            size = number(found.group(1))
            return size * ACRE if found.group(2).lower().startswith("acre") else size
    return None


def fee_of(text):
    """A monthly HOA fee from "$881 Monthly HOA Fees" or "$881 per month". A fee for a year or a quarter is divided."""
    found = re.search(r"\$\s*([\d,.]+)", text or "")
    if not found:
        return None
    period = (text or "").lower()
    months = 12 if "annual" in period or "year" in period else 3 if "quarter" in period else 1
    value = number(found.group(1))
    return round(value / months, 2) if value else None


def from_page(page, about, facts):
    root = page.document.root
    shown = cards(root)
    lines = details(root)
    crumbs = [clean(link.text_content()) for link in root.xpath(f'//*[{has("breadcrumbs-container")} or {has("breadcrumb")} or {has("crumb")}]//a')]
    listing = next((block for block in about["json_ld"] if isinstance(block, dict) and "RealEstateListing" in realty.kinds(block)), {})
    trail = next((block for block in about["json_ld"] if isinstance(block, dict) and block.get("@type") == "BreadcrumbList"), {})
    crumbs += [item.get("name") for item in trail.get("itemListElement") or [] if isinstance(item, dict) and isinstance(item.get("name"), str)]
    offer = listing.get("offers") if isinstance(listing.get("offers"), dict) else {}
    agent = next((who for who in offer.get("offeredBy") or [] if isinstance(who, dict)), {})
    events = list(history(root))
    sales = [(when, price) for event, when, price in events if event.lower() == "sold"]
    # A home without a listing in its history has only the day on which its owner bought it.
    closed = owned(root, "Closed on")
    taxes = [[clean(cell.text_content()) for cell in row.xpath("./th|./td")] for row in root.xpath('//*[@id="tax-history-heading"]/following::table[1]//tr[td]')]
    tax = taxes[0] if taxes and len(taxes[0]) >= 3 else [None, None, None]
    features = {" ".join((feature.get("class") or "").split()[1:]): clean(feature.text_content()) for feature in root.xpath(f'//*[{has("property-info-feature")}]')}
    # The schema.org data has the bathrooms as a whole number: 5.5 is 6 there, and 6.5 is 6. The line below the address has the exact number.
    baths = next((found.group(1) for found in (re.fullmatch(r"([\d.]+)\s+Baths?", shown_text) for shown_text in features.values()) if found), None)
    description = text_at(page.document.root, f'//*[{has("ldp-description-text-container")}]', f'//*[@id="ldp-description-text"]')
    code = re.search(r"MLS#\s*([A-Za-z0-9\-]+)", about["meta"].get("description") or "")
    sources = [clean(node.text_content()) for node in root.xpath(f'//*[{has("price-history-container")}]//*[{has("no-mls-data-source")}]')]
    source = next((line.split(":", 1)[1].strip() for line in sources if ":" in line and "Public Records" not in line), None)
    # "California Regional Multiple Listing Service (CRMLS)": the other two sites give only the short name.
    short = re.search(r"\(([A-Za-z0-9 &\-]{2,20})\)$", source or "")
    stories = next((re.match(r"(\d+)-Story", line) for line in lines if re.match(r"\d+-Story", line)), None)
    lot = labelled(lines, "Lot Size Sq Ft")
    # The "Sale Details" of a sold home.
    sale = [clean(node.text_content()) for node in root.xpath(f'//*[{has("content-widget-detail")}]')]
    return {
        "street": text_at(root, f'//*[{has("property-info-address-main")}]'),
        "county": next((name for name in crumbs if re.search(r"\s(?:County|Parish)$", name or "")), None),
        # The card has the type of the home. The details have the wording of the MLS.
        "type": shown.get("Home Type") or labelled(lines, "Property Sub Type", "Property Type"),
        "units": labelled(lines, "Number of Units", "Total Units"),
        "leased_land": True if any("land lease" in line.lower() or "space rent" in line.lower() for line in lines) else None,
        "baths": baths,
        "status": status_of(root, about, facts),
        "estimate": owned(root, "Current Estimated Value") or text_at(root, f'//*[{has("property-estimated-value")}]'),
        # The price of a home that is not on the market is its last sale price. record() keeps the price only for a listing.
        "list_price": text_at(root, '//*[@id="price"]'),
        "last_sold_date": sales[0][0] if sales else closed,
        "last_sold_price": sales[0][1] if sales else None,
        "listed_date": listed_on(events),
        "url": about["open_graph"].get("og:url"),
        "property_id": id_of(page.url),
        "lot_sqft": lot_of(f"{lot} sq ft" if lot else None, features.get("lotsize"), shown.get("Lot Details")),
        "stories": stories.group(1) if stories else None,
        "hoa_fee": fee_of(shown.get("HOA Fees") or next((line for line in lines if "HOA Fee" in line and "$" in line), None)),
        "price_per_sqft": features.get("pricepersqt") or next((line for line in sale if "Per Sq Ft" in line), None),
        "days_on_market": next((text_at(card, f'.//*[{has("search-activity-card-text")}]') for card in root.xpath(f'//*[{has("search-activity-card")}]')
                               if (text_at(card, f'.//*[{has("search-activity-card-title")}]') or "").startswith("Days On")), None),
        "tax_year": tax[0],
        "tax_paid": tax[1],
        "tax_assessed_value": tax[2],
        "apn": labelled(lines, "Parcel Number", "Assessor Parcel Number"),
        "mls_id": code.group(1).rstrip(".") if code else None,
        "mls_name": short.group(1) if short else source,
        "agent_name": agent.get("name"),
        "broker_name": (offer.get("seller") or {}).get("name") if isinstance(offer.get("seller"), dict) else None,
        "description": description,
    }


def extract(page):
    if page.document is None or not id_of(page.url):
        return None
    about = generic.extract(page)
    facts = realty.schema_facts(about["json_ld"])
    # The markup has more facts than the schema.org data, and it wins where the two have the same fact.
    facts.update({name: value for name, value in from_page(page, about, facts).items() if not realty.empty(value)})
    if not facts.get("street") and not facts.get("zip"):
        return None
    facts.setdefault("url", page.url)
    return realty.record(SITE, facts)


canonical = realty.canonical
incomplete = realty.incomplete
markdown = realty.markdown
text = realty.text
