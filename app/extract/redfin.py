"""Redfin home page: the address, the facts, the status, and Redfin's estimate, as a property record (see realty.py).

The page embeds the answers of the API calls that its scripts make, in a script that sets
`root.__reactServerState.InitialContext`. Each answer is JSON text after the prefix `{}&&`. This module
reads the answers by the end of their path, because the version in the path changes. If the page has no
such data, the facts come from its schema.org data.
"""

import json
import re
from urllib.parse import urlsplit

from . import generic, realty
from .dom import clean

NAME = "redfin_property"
SITE = "redfin"
HOSTS = {"www.redfin.com", "redfin.com"}
HOME = re.compile(r"^/(?:[^/]+/)*home/(\d+)/?$")
STATE = "__reactServerState.InitialContext"
PREFIX = "{}&&"


def id_of(url):
    parts = urlsplit(url)
    found = HOME.match(parts.path) if (parts.hostname or "").lower() in HOSTS else None
    return found.group(1) if found else None


def match(url):
    return id_of(url) is not None


def plan(url):
    # Without the query string: it has only tracking values.
    return [f"https://www.redfin.com{urlsplit(url).path}"]


def answers(document):
    """The embedded API answers: the path without its query string -> the payload."""
    found = {}
    for script in document.elements("script"):
        text = script.text or ""
        at = text.find(STATE)
        start = text.find("{", text.find("=", at)) if at >= 0 else -1
        if start < 0:
            continue
        try:
            state = json.JSONDecoder(strict=False).raw_decode(text, start)[0]
        except ValueError:
            continue
        cache = (state.get("ReactServerAgent.cache") or {}).get("dataCache") if isinstance(state, dict) else None
        for path, entry in (cache or {}).items():
            body = ((entry or {}).get("res") or {}).get("text") if isinstance(entry, dict) else None
            if not isinstance(body, str):
                continue
            answer = generic.parse(body[len(PREFIX):] if body.startswith(PREFIX) else body)
            if isinstance(answer, dict) and isinstance(answer.get("payload"), dict):
                found.setdefault(path.split("?")[0], answer["payload"])
    return found


def payload(found, ending):
    return next((value for path, value in found.items() if path.endswith(ending)), {})


def part(node, *names):
    """The value at a path of names, or None when a step is not there."""
    for name in names:
        node = node.get(name) if isinstance(node, dict) else None
    return node


def amenities(below):
    """(name, values) for each entry of the listing details and of the public facts."""
    for group in part(below, "amenitiesInfo", "superGroups") or []:
        for section in group.get("amenityGroups") or [] if isinstance(group, dict) else []:
            for entry in section.get("amenityEntries") or [] if isinstance(section, dict) else []:
                if isinstance(entry, dict):
                    yield entry.get("amenityName") or "", [value for value in entry.get("amenityValues") or [] if isinstance(value, str)]


def street_of(shown, record):
    """(street line, unit, the line as the page shows it) from the address parts of the listing and of Redfin's own record of the home.

    The listing of an agent can leave out the street type ("17342 Wild Rose"), or put the unit in the house
    number ("4682-B103 Warner Ave"). Redfin's record has each part, so the line is made from its parts.
    """
    shown = shown if isinstance(shown, dict) else {}
    record = record if isinstance(record, dict) else {}
    line = clean(shown.get("assembledAddress") or "") or None
    parts = [clean(record.get(name) or "") for name in ("streetNumber", "directionalPrefix", "streetName", "streetType", "directionalSuffix")]
    street = " ".join(part for part in parts if part) if parts[0] and parts[2] else line
    source = record if clean(record.get("unitValue") or "") else shown
    kind, value = clean(source.get("unitType") or ""), clean(source.get("unitValue") or "")
    unit = (f"{kind}{value}" if kind == "#" else f"{kind} {value}".strip()) if value else None
    return street, unit, line


def sale_of(events):
    """(date, price) of the last sale in the history. One sale can be there two times: from the MLS and from public records."""
    for event in events or []:
        if isinstance(event, dict) and str(event.get("eventDescription") or "").startswith("Sold") and event.get("eventDate"):
            return event.get("eventDate"), event.get("price")
    return None, None


def from_answers(found, url):
    info = part(payload(found, "/aboveTheFold"), "addressSectionInfo") or {}
    media = part(payload(found, "/aboveTheFold"), "mediaBrowserInfo") or {}
    main = part(payload(found, "/mainHouseInfoPanelInfo"), "mainHouseInfo") or {}
    below = payload(found, "/belowTheFold")
    records = part(below, "publicRecordsInfo") or {}
    basic = records.get("basicInfo") or {}
    tax = records.get("taxInfo") or {}
    if not info and not records:
        return None
    shown = {clean(item.get("header") or ""): clean(item.get("content") or "") for item in main.get("selectedAmenities") or [] if isinstance(item, dict)}
    entries = list(amenities(below))
    # Some entries have no name. The lookup by name keeps the first entry of each name.
    listed = {}
    for name, values in entries:
        listed.setdefault(name, values)
    street, unit, line = street_of(info.get("streetAddress"), main.get("propertyAddress"))
    events = part(below, "propertyHistoryInfo", "events") or []
    sold_date, sold_price = sale_of(events)
    price = info.get("priceInfo") or {}
    label = str(price.get("label") or "").lower()
    # The listing names the type better than the county does. The first wording that maps to a type is used.
    kinds = [text for text in (shown.get("Property Type"), basic.get("propertyTypeName")) if text]
    units = realty.whole((listed.get("Total # of Units") or [None])[0])
    lease = any("land lease" in f"{name} {' '.join(values)}".lower() for name, values in entries) or None
    kind = next((text for text in kinds if realty.type_of(text, units, lease, unit is not None)), kinds[0] if kinds else None)
    agent = next((item for item in main.get("listingAgents") or [] if isinstance(item, dict)), {})
    source = part(main, "source", "dataSourceName")
    stories = next((values[0] for name, values in listed.items() if name in ("Total # of Stories", "Stories") and values), None)
    land, improvement = tax.get("taxableLandValue"), tax.get("taxableImprovementValue")
    return {
        "street": street or part(records, "addressInfo", "street"),
        "unit": unit,
        "shown": line,
        "city": info.get("city") or part(records, "addressInfo", "city"),
        "state": info.get("state") or part(records, "addressInfo", "state"),
        "zip": info.get("zip") or part(records, "addressInfo", "zip"),
        "county": records.get("countyName") or shown.get("County"),
        "type": kind,
        "units": units,
        "leased_land": lease,
        "sqft": part(info, "sqFt", "value") or basic.get("sqFtFinished"),
        "year_built": info.get("yearBuilt") or basic.get("yearBuilt"),
        "beds": info.get("beds") if info.get("beds") is not None else basic.get("beds"),
        "baths": info.get("baths") if info.get("baths") is not None else basic.get("baths"),
        "status": part(info, "status", "displayValue") or part(main, "mlsStatusDisplay", "displayValue"),
        "estimate": part(info, "avmInfo", "predictedValue") or payload(found, "/avm").get("predictedValue"),
        # The label says what the amount is: "Price" for a listing, "Last Sold Price" for a home that is off the market.
        "list_price": price.get("amount") if label in ("price", "list price", "listed at") else None,
        "last_sold_date": sold_date or info.get("soldDate"),
        "last_sold_price": sold_price if sold_price is not None else (price.get("amount") if "sold" in label else None),
        "url": f"https://www.redfin.com{info['url']}" if isinstance(info.get("url"), str) and info["url"].startswith("/") else url,
        "property_id": part(info, "avmInfo", "propertyId") or id_of(url),
        "latitude": part(info, "latLong", "latitude"),
        "longitude": part(info, "latLong", "longitude"),
        "lot_sqft": info.get("lotSize") or basic.get("lotSqFt"),
        "stories": stories,
        "hoa_fee": shown.get("HOA Dues") if "/mo" in shown.get("HOA Dues", "") else None,
        "price_per_sqft": info.get("pricePerSqFt"),
        "listed_date": next((event.get("eventDate") for event in events if isinstance(event, dict) and event.get("eventDescription") == "Listed"), None),
        "days_on_market": info.get("cumulativeDaysOnMarket"),
        "rent_estimate": part(payload(found, "/rental-estimate"), "rentalEstimateInfo", "predictedValue"),
        "tax_year": tax.get("rollYear"),
        "tax_paid": tax.get("taxesDue"),
        "tax_assessed_value": land + improvement if isinstance(land, (int, float)) and isinstance(improvement, (int, float)) else None,
        "apn": info.get("apn") or basic.get("apn"),
        "county_fips": info.get("fips"),
        "mls_id": shown.get("MLS#"),
        "mls_name": source if source and source != "Public Records" else None,
        "agent_name": part(agent, "agentInfo", "agentName"),
        "broker_name": agent.get("brokerName"),
        "description": next((clean(item.get("marketingRemark") or "") for item in main.get("marketingRemarks") or [] if isinstance(item, dict)), None),
        "photos": [part(photo, "photoUrls", "fullScreenPhotoUrl") for photo in media.get("photos") or []],
    }


def extract(page):
    if page.document is None or not id_of(page.url):
        return None
    facts = realty.schema_facts(generic.json_ld(page.document))
    found = from_answers(answers(page.document), page.url)
    # The embedded answers have more facts than the schema.org data, and they win where the two have the same fact.
    facts.update({name: value for name, value in (found or {}).items() if not realty.empty(value)})
    if not facts.get("street") and not facts.get("zip"):
        return None
    facts.setdefault("url", page.url)
    facts.setdefault("property_id", id_of(page.url))
    return realty.record(SITE, facts)


canonical = realty.canonical
incomplete = realty.incomplete
markdown = realty.markdown
text = realty.text
