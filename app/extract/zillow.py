"""Zillow listing: price, address, facts, photos, and history.

The data is in <script id="__NEXT_DATA__">. Its path changed in the past, and one of its values is a
JSON string inside the JSON. So this module has no fixed path: it walks the whole tree and takes the
object that has the zpid of the URL.
"""

import json
import re
from datetime import datetime, timezone
from urllib.parse import urlsplit

from . import generic
from .dom import number, plain

NAME = "zillow_listing"
HOSTS = {"www.zillow.com", "zillow.com"}
LISTING = re.compile(r"^/homedetails/(?:[^/]+/)?(\d+)_zpid/?$")
HOMES = {"SingleFamilyResidence", "Apartment", "House", "Residence"}


def zpid_of(url):
    parts = urlsplit(url)
    found = LISTING.match(parts.path) if (parts.hostname or "").lower() in HOSTS else None
    return found.group(1) if found else None


def match(url):
    return zpid_of(url) is not None


def plan(url):
    return [url]


def listing(tree, zpid):
    """The object that has this zpid and a price or a bedroom count. With more than one, the one with the most fields."""
    best = None
    stack = [tree]
    while stack:
        node = stack.pop()
        if isinstance(node, str):
            # A JSON string inside the JSON.
            if node.startswith("{") and '"zpid"' in node:
                try:
                    stack.append(json.loads(node))
                except ValueError:
                    pass
        elif isinstance(node, list):
            stack.extend(reversed(node))
        elif isinstance(node, dict):
            if str(node.get("zpid")) == zpid and ("price" in node or "bedrooms" in node) and (best is None or len(node) > len(best)):
                best = node
            stack.extend(reversed(list(node.values())))
    return best


def photos(home):
    found = []
    for photo in home.get("originalPhotos") or home.get("responsivePhotos") or home.get("photos") or []:
        if not isinstance(photo, dict):
            continue
        sources = (photo.get("mixedSources") or {}).get("jpeg") or []
        widest = max((source for source in sources if isinstance(source, dict) and source.get("url")), key=lambda source: source.get("width") or 0, default=None)
        address = widest["url"] if widest else photo.get("url")
        if address and address not in found:
            found.append(address)
    return found


def day(value):
    """A date as YYYY-MM-DD, from a date text or from milliseconds since 1970."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            return datetime.fromtimestamp(value / 1000, timezone.utc).strftime("%Y-%m-%d")
        except (ValueError, OverflowError, OSError):
            return None
    return value if isinstance(value, str) and value else None


def pruned(value):
    """A copy without null and empty values, so that the facts show only what the listing states."""
    if isinstance(value, dict):
        found = {key: pruned(item) for key, item in value.items() if key != "__typename"}
        return {key: item for key, item in found.items() if item not in (None, "", [], {})}
    if isinstance(value, list):
        return [item for item in (pruned(item) for item in value) if item not in (None, "", [], {})]
    return value


def from_listing(home, zpid, url):
    address = home.get("address") if isinstance(home.get("address"), dict) else {}
    facts = home.get("resoFacts") if isinstance(home.get("resoFacts"), dict) else {}
    agent = home.get("attributionInfo") if isinstance(home.get("attributionInfo"), dict) else {}
    lot_units = home.get("lotAreaUnits")
    lot = home.get("lotAreaValue")
    if lot is None and home.get("lotSize") is not None:
        lot, lot_units = home.get("lotSize"), "sqft"
    price_history = [{"date": day(event.get("date") or event.get("time")), "event": event.get("event"), "price": event.get("price"),
                      "price_per_sqft": event.get("pricePerSquareFoot"), "source": event.get("source")}
                     for event in home.get("priceHistory") or [] if isinstance(event, dict)]
    tax_history = [{"year": (day(event.get("time")) or "")[:4] or None, "tax_paid": event.get("taxPaid"), "value": event.get("value")}
                   for event in home.get("taxHistory") or [] if isinstance(event, dict)]
    broker = {"agent_name": agent.get("agentName"), "agent_phone": agent.get("agentPhoneNumber"), "broker_name": agent.get("brokerName"),
              "broker_phone": agent.get("brokerPhoneNumber"), "mls_id": agent.get("mlsId"), "mls_name": agent.get("mlsName")}
    return {
        "zpid": zpid,
        "url": url,
        "status": home.get("homeStatus"),
        "price": home.get("price"),
        "currency": home.get("currency") or "USD",
        "address": {
            "street": home.get("streetAddress") or address.get("streetAddress"),
            "city": home.get("city") or address.get("city"),
            "state": home.get("state") or address.get("state"),
            "zip": home.get("zipcode") or address.get("zipcode"),
        },
        "latitude": home.get("latitude"),
        "longitude": home.get("longitude"),
        "bedrooms": home.get("bedrooms"),
        "bathrooms": home.get("bathrooms"),
        "living_area_sqft": home.get("livingArea") if home.get("livingArea") is not None else home.get("livingAreaValue"),
        "lot_size": lot,
        "lot_size_unit": lot_units if lot is not None else None,
        "year_built": home.get("yearBuilt") if home.get("yearBuilt") is not None else facts.get("yearBuilt"),
        "home_type": home.get("homeType"),
        "hoa_fee": home.get("monthlyHoaFee") if home.get("monthlyHoaFee") is not None else facts.get("hoaFee"),
        "zestimate": home.get("zestimate"),
        "rent_zestimate": home.get("rentZestimate"),
        "days_on_zillow": home.get("daysOnZillow"),
        "description": home.get("description"),
        "photos": photos(home),
        "price_history": price_history,
        "tax_history": tax_history,
        "facts": pruned(facts),
        "broker": {key: value for key, value in broker.items() if value},
    }


def from_json_ld(blocks, zpid, url):
    """The fallback: a home in JSON-LD, with an Offer for the price."""
    home = offer = None
    stack = list(reversed(blocks))
    while stack:
        node = stack.pop()
        if isinstance(node, list):
            stack.extend(reversed(node))
        elif isinstance(node, dict):
            kinds = node.get("@type") if isinstance(node.get("@type"), list) else [node.get("@type")]
            if home is None and HOMES & {kind for kind in kinds if isinstance(kind, str)}:
                home = node
            if offer is None and "Offer" in kinds and node.get("price") is not None:
                offer = node
            stack.extend(reversed(list(node.values())))
    if home is None:
        return None
    address = home.get("address") if isinstance(home.get("address"), dict) else {}
    place = home.get("geo") if isinstance(home.get("geo"), dict) else {}
    size = home.get("floorSize") if isinstance(home.get("floorSize"), dict) else {}
    data = from_listing({}, zpid, url)
    data.update({
        "price": number((offer or {}).get("price")),
        "currency": (offer or {}).get("priceCurrency") or "USD",
        "address": {"street": address.get("streetAddress"), "city": address.get("addressLocality"), "state": address.get("addressRegion"),
                    "zip": address.get("postalCode")},
        "latitude": number(place.get("latitude")),
        "longitude": number(place.get("longitude")),
        "bedrooms": number(home.get("numberOfBedrooms") if home.get("numberOfBedrooms") is not None else home.get("numberOfRooms")),
        "bathrooms": number(home.get("numberOfBathroomsTotal")),
        "living_area_sqft": number(size.get("value")),
        "description": home.get("description"),
    })
    return data


def extract(page):
    zpid = zpid_of(page.url)
    if page.document is None or not zpid:
        return None
    for script in page.document.elements("script"):
        if script.get("id") == "__NEXT_DATA__":
            home = listing(generic.parse(script.text or ""), zpid)
            if home is not None:
                return from_listing(home, zpid, page.url)
    return from_json_ld(generic.json_ld(page.document), zpid, page.url)


def canonical(data):
    return data.get("url")


def money(value, currency="USD"):
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return None
    return f"${value:,.0f}" if currency == "USD" else f"{value:,.0f} {currency}"


def write(data, bare):
    def fact(label, value):
        return None if value in (None, "", [], {}) else (f"{label}: {value}" if bare else f"- {label}: {value}")

    def count(value, unit):
        return None if value is None else f"{value:,} {unit}" if isinstance(value, (int, float)) else f"{value} {unit}"

    address = data.get("address") or {}
    place = ", ".join(part for part in (address.get("street"), address.get("city"), " ".join(part for part in (address.get("state"), address.get("zip")) if part)) if part)
    currency = data.get("currency") or "USD"
    size = " · ".join(part for part in (count(data.get("bedrooms"), "bd"), count(data.get("bathrooms"), "ba"), count(data.get("living_area_sqft"), "sqft")) if part)
    lines = [("" if bare else "# ") + (place or f"Zillow listing {data.get('zpid')}"), ""]
    lines += [fact("Price", money(data.get("price"), currency)), fact("Status", data.get("status")), fact("Size", size),
              fact("Home type", data.get("home_type")), fact("Year built", data.get("year_built")),
              fact("Lot size", count(data.get("lot_size"), data.get("lot_size_unit") or "")),
              fact("HOA fee", money(data.get("hoa_fee"), currency) or data.get("hoa_fee")), fact("Zestimate", money(data.get("zestimate"), currency)),
              fact("Rent Zestimate", money(data.get("rent_zestimate"), currency)), fact("Days on Zillow", data.get("days_on_zillow")),
              fact("Listed by", ", ".join(part for part in ((data.get("broker") or {}).get("agent_name"), (data.get("broker") or {}).get("broker_name")) if part))]
    if data.get("description"):
        lines += ["", "Description" if bare else "## Description", "", data["description"]]
    if data.get("price_history"):
        lines += ["", "Price history" if bare else "## Price history", ""]
        for event in data["price_history"]:
            row = [event.get("date") or "", event.get("event") or "", money(event.get("price"), currency) or ""]
            lines.append("\t".join(row) if bare else "| " + " | ".join(row))
    if data.get("tax_history"):
        lines += ["", "Tax history" if bare else "## Tax history", ""]
        for event in data["tax_history"]:
            row = [event.get("year") or "", "tax " + (money(event.get("tax_paid"), currency) or "?"), "value " + (money(event.get("value"), currency) or "?")]
            lines.append("\t".join(row) if bare else "| " + " | ".join(row))
    return plain(lines)


def markdown(data):
    return write(data, False)


def text(data):
    return write(data, True)
