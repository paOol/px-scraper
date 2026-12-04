"""One record for a home, the same for Redfin, Realtor.com, and Homes.com.

The three sites name the same facts in different ways: `zip`, `postal_code`, and `postalCode` are one
fact. Each of the three extractors collects the facts of its site under the names in FACTS, and
record() makes the output from them. The output has the field names and the value formats of the
Rizzly Vendor API (https://rizzly.io/api/docs):

- `address`, `address_2`, `city`, `state`, `zipcode`, `county`, `property_type`, `sqft`, `year_built`,
  `bed`, `bath`, `listing_status`, `property_value`, `property_value_source`, `asking_price`, and
  `owned_years`: the fields of that API that a property page can fill.
- `custom_data`: the facts that have no field in that API. The names in EXTRAS are the same for the
  three sites.
- `original_data`: the wording of the site behind a mapped field, under the name of the field.

Every field is always there. A field is null when the page does not give the fact.
"""

import re
from datetime import date, datetime, timezone

from .dom import clean, number, plain

# The facts that an extractor collects, with the wording of its site. record() maps them to FIELDS.
# `shown` is the street line as the page shows it, for an extractor that makes `street` from the parts of the address.
FACTS = ("street", "unit", "shown", "city", "state", "zip", "county", "type", "units", "leased_land", "sqft", "year_built", "beds", "baths",
         "status", "estimate", "list_price")
# The mapped fields, in the order of the Rizzly field reference.
FIELDS = ("address", "address_2", "city", "state", "zipcode", "county", "property_type", "sqft", "year_built", "bed", "bath",
          "listing_status", "property_value", "property_value_source", "asking_price", "owned_years")
# The fields of custom_data. An extractor gives each one under the same name.
EXTRAS = ("site", "url", "property_id", "status", "latitude", "longitude", "lot_sqft", "stories", "hoa_fee", "price_per_sqft",
          "last_sold_date", "last_sold_price", "listed_date", "days_on_market", "rent_estimate", "tax_year", "tax_paid",
          "tax_assessed_value", "apn", "county_fips", "mls_id", "mls_name", "agent_name", "broker_name", "description", "photos")
# The values of custom_data.status. A home with one of the LISTED values is on the market.
STATUSES = ("for_sale", "pending", "coming_soon", "sold", "off_market", "for_rent")
LISTED = ("for_sale", "pending", "coming_soon")
# The values of property_type that this module gives. The Rizzly list has more ("100+ unit", "recreational").
TYPES = ("single family", "duplex", "triplex", "quadruplex", "mobile - owned land", "mobile - rented land", "land", "townhouse", "condo",
         "5+ unit", "commercial", "agricultural", "industrial", "office")
# Rizzly has one value for the source of a value that a website calculated.
VALUE_SOURCE = "online"

STATES = {
    "alabama": "AL", "alaska": "AK", "arizona": "AZ", "arkansas": "AR", "california": "CA", "colorado": "CO", "connecticut": "CT",
    "delaware": "DE", "district of columbia": "DC", "florida": "FL", "georgia": "GA", "hawaii": "HI", "idaho": "ID", "illinois": "IL",
    "indiana": "IN", "iowa": "IA", "kansas": "KS", "kentucky": "KY", "louisiana": "LA", "maine": "ME", "maryland": "MD",
    "massachusetts": "MA", "michigan": "MI", "minnesota": "MN", "mississippi": "MS", "missouri": "MO", "montana": "MT", "nebraska": "NE",
    "nevada": "NV", "new hampshire": "NH", "new jersey": "NJ", "new mexico": "NM", "new york": "NY", "north carolina": "NC",
    "north dakota": "ND", "ohio": "OH", "oklahoma": "OK", "oregon": "OR", "pennsylvania": "PA", "puerto rico": "PR", "rhode island": "RI",
    "south carolina": "SC", "south dakota": "SD", "tennessee": "TN", "texas": "TX", "utah": "UT", "vermont": "VT", "virginia": "VA",
    "washington": "WA", "west virginia": "WV", "wisconsin": "WI", "wyoming": "WY",
}

# One home is "#105" on Redfin, "Apt 105" on Realtor.com, and "Unit 105" on Homes.com. The three words mean the same, so the output has one.
DESIGNATORS = {"#": "Unit", "apt": "Unit", "apartment": "Unit", "unit": "Unit", "ste": "Ste", "suite": "Ste", "bldg": "Bldg", "building": "Bldg",
               "lot": "Lot", "spc": "Spc", "space": "Spc", "trlr": "Trlr", "trailer": "Trlr", "fl": "Fl", "floor": "Fl", "rm": "Rm", "room": "Rm"}
WORDS = "apartment|apt|unit|suite|ste|building|bldg|lot|space|spc|trailer|trlr|floor|fl|room|rm"
# A unit at the end of a street line: "#366", "Unit 76", "Apt. 4B". Its value has a digit, or it is one letter, so that
# a street such as "12 Suite St" keeps its name.
UNIT_AT_END = re.compile(rf"^(?P<street>.+?)[\s,]+(?:#\s*|(?P<word>{WORDS})\b\.?\s*#?\s*)(?P<value>[A-Za-z]|[A-Za-z0-9\-/]*\d[A-Za-z0-9\-/]*)$", re.IGNORECASE)
# The street suffixes of USPS Publication 28, Appendix C1: the full word -> the standard abbreviation.
# Redfin and Realtor.com write "116 Knob Crk" and "2 Safeguard Pl". Homes.com writes "116 Knob Creek" and "2 Safeguard Place".
SUFFIXES = {
    "alley": "Aly", "anex": "Anx", "arcade": "Arc", "avenue": "Ave", "bayou": "Byu", "beach": "Bch", "bend": "Bnd", "bluff": "Blf", "bluffs": "Blfs",
    "bottom": "Btm", "boulevard": "Blvd", "branch": "Br", "bridge": "Brg", "brook": "Brk", "brooks": "Brks", "burg": "Bg", "burgs": "Bgs", "bypass": "Byp",
    "camp": "Cp", "canyon": "Cyn", "cape": "Cpe", "causeway": "Cswy", "center": "Ctr", "centers": "Ctrs", "circle": "Cir", "circles": "Cirs", "cliff": "Clf",
    "cliffs": "Clfs", "club": "Clb", "common": "Cmn", "commons": "Cmns", "corner": "Cor", "corners": "Cors", "course": "Crse", "court": "Ct", "courts": "Cts",
    "cove": "Cv", "coves": "Cvs", "creek": "Crk", "crescent": "Cres", "crest": "Crst", "crossing": "Xing", "crossroad": "Xrd", "crossroads": "Xrds",
    "curve": "Curv", "dale": "Dl", "dam": "Dm", "divide": "Dv", "drive": "Dr", "drives": "Drs", "estate": "Est", "estates": "Ests", "expressway": "Expy",
    "extension": "Ext", "extensions": "Exts", "fall": "Fall", "falls": "Fls", "ferry": "Fry", "field": "Fld", "fields": "Flds", "flat": "Flt", "flats": "Flts",
    "ford": "Frd", "fords": "Frds", "forest": "Frst", "forge": "Frg", "forges": "Frgs", "fork": "Frk", "forks": "Frks", "fort": "Ft", "freeway": "Fwy",
    "garden": "Gdn", "gardens": "Gdns", "gateway": "Gtwy", "glen": "Gln", "glens": "Glns", "green": "Grn", "greens": "Grns", "grove": "Grv", "groves": "Grvs",
    "harbor": "Hbr", "harbors": "Hbrs", "haven": "Hvn", "heights": "Hts", "highway": "Hwy", "hill": "Hl", "hills": "Hls", "hollow": "Holw", "inlet": "Inlt",
    "island": "Is", "islands": "Iss", "isle": "Isle", "junction": "Jct", "junctions": "Jcts", "key": "Ky", "keys": "Kys", "knoll": "Knl", "knolls": "Knls",
    "lake": "Lk", "lakes": "Lks", "land": "Land", "landing": "Lndg", "lane": "Ln", "light": "Lgt", "lights": "Lgts", "loaf": "Lf", "lock": "Lck", "locks": "Lcks",
    "lodge": "Ldg", "loop": "Loop", "mall": "Mall", "manor": "Mnr", "manors": "Mnrs", "meadow": "Mdw", "meadows": "Mdws", "mews": "Mews", "mill": "Ml",
    "mills": "Mls", "mission": "Msn", "motorway": "Mtwy", "mount": "Mt", "mountain": "Mtn", "mountains": "Mtns", "neck": "Nck", "orchard": "Orch", "oval": "Oval",
    "overpass": "Opas", "park": "Park", "parkway": "Pkwy", "pass": "Pass", "passage": "Psge", "path": "Path", "pike": "Pike", "pine": "Pne", "pines": "Pnes",
    "place": "Pl", "plain": "Pln", "plains": "Plns", "plaza": "Plz", "point": "Pt", "points": "Pts", "port": "Prt", "ports": "Prts", "prairie": "Pr",
    "radial": "Radl", "ramp": "Ramp", "ranch": "Rnch", "rapid": "Rpd", "rapids": "Rpds", "rest": "Rst", "ridge": "Rdg", "ridges": "Rdgs", "river": "Riv",
    "road": "Rd", "roads": "Rds", "route": "Rte", "row": "Row", "rue": "Rue", "run": "Run", "shoal": "Shl", "shoals": "Shls", "shore": "Shr", "shores": "Shrs",
    "skyway": "Skwy", "spring": "Spg", "springs": "Spgs", "spur": "Spur", "square": "Sq", "squares": "Sqs", "station": "Sta", "stream": "Strm", "street": "St",
    "streets": "Sts", "summit": "Smt", "terrace": "Ter", "throughway": "Trwy", "trace": "Trce", "track": "Trak", "trafficway": "Trfy", "trail": "Trl",
    "trailer": "Trlr", "tunnel": "Tunl", "turnpike": "Tpke", "underpass": "Upas", "union": "Un", "unions": "Uns", "valley": "Vly", "valleys": "Vlys",
    "viaduct": "Via", "view": "Vw", "views": "Vws", "village": "Vlg", "villages": "Vlgs", "ville": "Vl", "vista": "Vis", "walk": "Walk", "wall": "Wall",
    "way": "Way", "ways": "Ways", "well": "Wl", "wells": "Wls",
}
# An abbreviation in other letters, such as "AVE", gets the same form.
ABBREVIATIONS = {short.lower(): short for short in SUFFIXES.values()}
DIRECTIONS = {"n", "s", "e", "w", "ne", "nw", "se", "sw"}
UNIT_ALONE = re.compile(rf"^(?:#\s*|(?P<word>{WORDS})\b\.?\s*#?\s*)?(?P<value>[A-Za-z0-9][A-Za-z0-9\-/]*)$", re.IGNORECASE)


def empty(value):
    return value in (None, "", [], {})


def whole(value, least=1):
    """A whole number from a number or from text such as "2,114". None if there is none, or if it is less than `least`."""
    found = number(value)
    if found is None or found != found or found in (float("inf"), float("-inf")):
        return None
    found = int(round(found))
    return found if found >= least else None


def amount(value):
    """A positive number, whole when it has no fraction: 3.0 becomes 3, and 2.5 stays 2.5."""
    found = number(value)
    if found is None or found != found or found <= 0 or found == float("inf"):
        return None
    return int(found) if found == int(found) else found


def dollars(value):
    """Whole US dollars. The estimate of a site can have cents, which say nothing."""
    return whole(value)


def day(value):
    """A date as YYYY-MM-DD, from milliseconds since 1970, an ISO date, "01/30/2026", or "January 30, 2026". Else None."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        try:
            return datetime.fromtimestamp(value / 1000, timezone.utc).strftime("%Y-%m-%d")
        except (ValueError, OverflowError, OSError):
            return None
    text = clean(str(value))
    found = re.match(r"(\d{4})-(\d{2})-(\d{2})", text)
    if found:
        parts = tuple(int(part) for part in found.groups())
    else:
        found = re.match(r"(\d{1,2})/(\d{1,2})/(\d{4})\b", text)
        if found:
            parts = (int(found.group(3)), int(found.group(1)), int(found.group(2)))
        else:
            for form in ("%B %d, %Y", "%b %d, %Y"):
                try:
                    parsed = datetime.strptime(text.replace(".", "").title(), form)
                except ValueError:
                    continue
                parts = (parsed.year, parsed.month, parsed.day)
                break
            else:
                return None
    try:
        return date(*parts).isoformat()
    except ValueError:
        return None


def state_code(value):
    """The 2-letter uppercase code of a US state, from the code or from the name."""
    text = clean(str(value)) if value is not None else ""
    if re.fullmatch(r"[A-Za-z]{2}", text):
        return text.upper()
    return STATES.get(text.lower())


def zipcode(value):
    """The 5 digits of a ZIP code. A ZIP+4 code loses its last part."""
    found = re.search(r"(?<!\d)(\d{5})(?:-\d{4})?(?!\d)", str(value)) if value is not None else None
    return found.group(1) if found else None


def county(value):
    """The name of a county without the word: "Orange County" is "Orange"."""
    text = clean(str(value)) if value is not None else ""
    return re.sub(r"\s+(?:County|Parish)$", "", text, flags=re.IGNORECASE) or None


def unit_of(word, value):
    return f"{DESIGNATORS[(word or '#').lower()]} {value.upper()}"


def street_line(line):
    """A street line with the USPS abbreviation for its street suffix, and without the dot after an abbreviation.

    The suffix is the last word, or the word before a direction ("Main Street NW"). A street name of one
    word is not a suffix: "55 Summit" stays, and "55 Eagle Summit" becomes "55 Eagle Smt".
    """
    words = [word.rstrip(".") if re.search(r"[A-Za-z]\.$", word) else word for word in line.split()]
    if not words:
        return ""
    at = len(words) - 2 if len(words) > 3 and words[-1].lower() in DIRECTIONS else len(words) - 1
    # The words of the street name before the suffix, without the house number.
    named = [word for word in words[:at] if not word[0].isdigit()]
    if named:
        word = words[at].lower()
        words[at] = SUFFIXES.get(word) or ABBREVIATIONS.get(word) or words[at]
    return " ".join(words)


def split(street, unit=None):
    """(address, address_2) from the street line of a site, and from the unit when the site also gives it apart."""
    line = clean(street) if isinstance(street, str) else ""
    second = None
    found = UNIT_AT_END.match(line)
    if found:
        line, second = found.group("street").rstrip(" ,"), unit_of(found.group("word"), found.group("value"))
    line = street_line(line)
    apart = UNIT_ALONE.match(clean(unit)) if isinstance(unit, str) and clean(unit) else None
    if apart:
        # The site's own unit field is more sure than a unit that was read from the line.
        second = unit_of(apart.group("word"), apart.group("value"))
    return line or None, second


def status_of(text):
    """One of STATUSES from the status wording of a site, or None."""
    words = re.sub(r"[_\-]+", " ", str(text)).lower() if text is not None else ""
    if not words.strip():
        return None
    if "coming soon" in words:
        return "coming_soon"
    if any(mark in words for mark in ("pending", "contingent", "under contract", "backup")):
        return "pending"
    if re.search(r"\brent(?:al|ed)?\b", words):
        return "for_rent"
    # Before "for sale": Homes.com writes "Not listed for sale".
    if any(mark in words for mark in ("off market", "not for sale", "not listed", "unlisted", "withdrawn", "cancel", "expired", "delisted", "outofstock")):
        return "off_market"
    if "sold" in words or "closed" in words:
        return "sold"
    if any(mark in words for mark in ("for sale", "active", "instock", "new listing", "ready to build")) or words.strip() == "new":
        return "for_sale"
    return None


def type_of(text, units=None, leased_land=None, in_complex=False):
    """One of TYPES from the property-type wording of a site, or None.

    `units` is the number of homes in a multi-family building. A mobile home is on rented land when the
    listing states a land lease (`leased_land`), or when it has a unit number, as a home in a park has.
    """
    words = " " + re.sub(r"[_\-/]+", " ", str(text)).lower() + " " if text is not None else ""
    if not words.strip():
        return None
    units = whole(units)
    if "mobile" in words or "manufactured" in words:
        if " on land " in words or " owned land " in words:
            return "mobile - owned land"
        rented = leased_land if leased_land is not None else in_complex
        return "mobile - rented land" if rented or " in park " in words else "mobile - owned land"
    if any(mark in words for mark in ("condo", " co op", " coop", "apartment")):
        return "condo"
    if "town" in words or " row " in words or "rowhome" in words:
        return "townhouse"
    plexes = {"duplex": 2, "triplex": 3, "quadruplex": 4, "quadplex": 4, "fourplex": 4, "4 plex": 4}
    named = [count for name, count in plexes.items() if name in words]
    if named or "multi" in words:
        if units and units >= 5 or "5+" in words:
            return "5+ unit"
        # Realtor.com has one type for a duplex and a triplex. The number of units says which one it is.
        count = units if units in (2, 3, 4) else named[0] if len(set(named)) == 1 else None
        return {2: "duplex", 3: "triplex", 4: "quadruplex"}.get(count)
    for marks, kind in ((("commercial", "retail"), "commercial"), (("industrial", "warehouse"), "industrial"), (("office",), "office"),
                        (("farm", "ranch", "agricult"), "agricultural"), ((" land ", " lot ", " lots "), "land"),
                        (("single", "house", " sfr ", "detached", "residential", "residence"), "single family")):
        if any(mark in words for mark in marks):
            return kind
    return None


def years_since(when, today=None):
    """Full years from a YYYY-MM-DD date to today. None for no date, and for a date after today."""
    try:
        start = date.fromisoformat(when)
    except (TypeError, ValueError):
        return None
    today = today or datetime.now(timezone.utc).date()
    if start > today:
        return None
    return today.year - start.year - ((today.month, today.day) < (start.month, start.day))


def record(site, facts, today=None):
    """The output record from the facts of one site. `facts` has names from FACTS and from EXTRAS."""
    facts = {name: value for name, value in facts.items() if not empty(value)}
    address, address_2 = split(facts.get("street"), facts.get("unit"))
    status = status_of(facts.get("status"))
    listed = status in LISTED if status else None
    kind = type_of(facts.get("type"), facts.get("units"), facts.get("leased_land"), address_2 is not None)
    value = dollars(facts.get("estimate"))
    sold = day(facts.get("last_sold_date"))
    data = {
        "address": address,
        "address_2": address_2,
        "city": clean(str(facts["city"])) if "city" in facts else None,
        "state": state_code(facts.get("state")),
        "zipcode": zipcode(facts.get("zip")),
        "county": county(facts.get("county")),
        "property_type": kind,
        "sqft": whole(facts.get("sqft")),
        "year_built": whole(facts.get("year_built"), 1600),
        "bed": whole(facts.get("beds")),
        "bath": amount(facts.get("baths")),
        "listing_status": listed,
        "property_value": value,
        "property_value_source": VALUE_SOURCE if value is not None else None,
        # A price on the page of a home that is not on the market is not an asking price.
        "asking_price": dollars(facts.get("list_price")) if listed else None,
        # The owner of today bought the home at its last sale.
        "owned_years": years_since(sold, today),
    }
    photos = [address for address in facts.get("photos") or [] if isinstance(address, str) and address]
    extras = {
        "site": site,
        "url": facts.get("url"),
        "property_id": str(facts["property_id"]) if "property_id" in facts else None,
        "status": status,
        "latitude": number(facts.get("latitude")),
        "longitude": number(facts.get("longitude")),
        "lot_sqft": whole(facts.get("lot_sqft")),
        "stories": amount(facts.get("stories")),
        "hoa_fee": amount(facts.get("hoa_fee")),
        "price_per_sqft": dollars(facts.get("price_per_sqft")),
        "last_sold_date": sold,
        "last_sold_price": dollars(facts.get("last_sold_price")),
        "listed_date": day(facts.get("listed_date")) if listed else None,
        "days_on_market": whole(facts.get("days_on_market"), 0) if listed else None,
        "rent_estimate": dollars(facts.get("rent_estimate")),
        "tax_year": whole(facts.get("tax_year"), 1900),
        "tax_paid": dollars(facts.get("tax_paid")),
        "tax_assessed_value": dollars(facts.get("tax_assessed_value")),
        "apn": clean(str(facts["apn"])) if "apn" in facts else None,
        "county_fips": clean(str(facts["county_fips"])) if "county_fips" in facts else None,
        "mls_id": clean(str(facts["mls_id"])) if "mls_id" in facts else None,
        "mls_name": facts.get("mls_name"),
        "agent_name": facts.get("agent_name"),
        "broker_name": facts.get("broker_name"),
        "description": facts.get("description"),
        "photos": list(dict.fromkeys(photos)),
    }
    data["custom_data"] = {name: extras[name] for name in EXTRAS}
    data["original_data"] = original(facts, data)
    return data


def original(facts, data):
    """The wording of the site for each mapped field whose value is not that wording."""
    street = clean(str(facts["street"])) if "street" in facts else None
    unit = clean(str(facts["unit"])) if "unit" in facts else None
    if street and unit and not UNIT_AT_END.match(street):
        street = f"{street} {unit}"
    if "shown" in facts:
        street = clean(str(facts["shown"]))
    wording = {"address": street, "state": facts.get("state"), "zipcode": facts.get("zip"), "county": facts.get("county"),
               "property_type": facts.get("type"), "listing_status": facts.get("status")}
    found = {name: clean(str(raw)) for name, raw in wording.items() if not empty(raw) and clean(str(raw)) != data[name]}
    # A number that the output cannot hold, such as 0 bedrooms for a studio.
    for name, fact in (("sqft", "sqft"), ("year_built", "year_built"), ("bed", "beds"), ("bath", "baths"), ("property_value", "estimate")):
        if data[name] is None and fact in facts:
            found[name] = facts[fact]
    return found


def incomplete(data):
    """A record without a full address does not say which home it is."""
    absent = [name for name in ("address", "city", "state", "zipcode") if not data.get(name)]
    return f"the property record has no {', '.join(absent)}: the page can be a partial answer" if absent else None


def canonical(data):
    return (data.get("custom_data") or {}).get("url")


# MARK: JSON-LD

HOMES = {"SingleFamilyResidence", "House", "Residence", "Apartment", "Accommodation", "Place"}


def kinds(node):
    found = node.get("@type")
    return {kind for kind in (found if isinstance(found, list) else [found]) if isinstance(kind, str)}


def schema_facts(blocks):
    """The facts in the schema.org data of a page. The three sites publish a RealEstateListing with a home in `mainEntity`.

    The price of the Offer is the list price only when the Offer is in stock. If not, a site puts its
    estimate there, or the last sale price.
    """
    listing = next((block for block in blocks if isinstance(block, dict) and "RealEstateListing" in kinds(block)), None)
    if listing is None:
        return {}
    home = listing.get("mainEntity") if isinstance(listing.get("mainEntity"), dict) else {}
    where = home.get("address") if isinstance(home.get("address"), dict) else {}
    place = home.get("geo") if isinstance(home.get("geo"), dict) else {}
    size = home.get("floorSize") if isinstance(home.get("floorSize"), dict) else {}
    offer = listing.get("offers") if isinstance(listing.get("offers"), dict) else {}
    stocked = str(offer.get("availability") or "").rsplit("/", 1)[-1]
    named = sorted(kinds(home) - {"Product"})
    images = home.get("image") if isinstance(home.get("image"), list) else []
    facts = {
        "street": where.get("streetAddress"),
        "city": where.get("addressLocality"),
        "state": where.get("addressRegion"),
        "zip": where.get("postalCode"),
        "type": home.get("accommodationCategory") or (named[0] if named else None),
        "sqft": size.get("value"),
        "year_built": home.get("yearBuilt"),
        "beds": home.get("numberOfBedrooms"),
        "baths": home.get("numberOfBathroomsTotal"),
        "latitude": place.get("latitude"),
        "longitude": place.get("longitude"),
        "url": listing.get("url") if isinstance(listing.get("url"), str) else None,
        "photos": [image.get("url") for image in images if isinstance(image, dict)],
    }
    if stocked == "InStock":
        facts.update(status="For Sale", list_price=offer.get("price"), listed_date=listing.get("datePosted"))
    return {name: value for name, value in facts.items() if not empty(value)}


# MARK: Markdown and text

def money(value):
    return f"${value:,.0f}" if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def write(data, bare):
    def fact(label, value):
        return None if empty(value) else (f"{label}: {value}" if bare else f"- {label}: {value}")

    def count(value, unit):
        return None if value is None else f"{value:,} {unit}"

    more = data.get("custom_data") or {}
    region = " ".join(part for part in (data.get("state"), data.get("zipcode")) if part)
    place = ", ".join(part for part in (" ".join(part for part in (data.get("address"), data.get("address_2")) if part), data.get("city"), region) if part)
    size = " · ".join(part for part in (count(data.get("bed"), "bd"), count(data.get("bath"), "ba"), count(data.get("sqft"), "sqft")) if part)
    sale = " for ".join(part for part in (more.get("last_sold_date"), money(more.get("last_sold_price"))) if part)
    lines = [("" if bare else "# ") + (place or f"Property {more.get('property_id') or ''}".strip()), ""]
    lines += [
        fact("Status", (more.get("status") or "").replace("_", " ")),
        fact("Asking price", money(data.get("asking_price"))),
        fact("Estimated value", money(data.get("property_value"))),
        fact("Property type", data.get("property_type")),
        fact("Size", size),
        fact("Year built", data.get("year_built")),
        fact("County", data.get("county")),
        fact("Lot", count(more.get("lot_sqft"), "sqft")),
        fact("HOA fee", money(more.get("hoa_fee"))),
        fact("Last sold", sale),
        fact("Owned years", data.get("owned_years")),
        fact("MLS", " ".join(part for part in (more.get("mls_id"), f"({more['mls_name']})" if more.get("mls_name") else None) if part)),
        fact("Listed by", ", ".join(part for part in (more.get("agent_name"), more.get("broker_name")) if part)),
    ]
    if more.get("description"):
        lines += ["", "Description" if bare else "## Description", "", more["description"]]
    return plain(lines)


def markdown(data):
    return write(data, False)


def text(data):
    return write(data, True)
