"""The property record of Redfin, Realtor.com, and Homes.com (app/extract/realty.py), and the three extractors.

The pages in tests/fixtures/ are live pages, saved on 2026-12-04 from answers of the service (see each .json file):

- redfin_listing: a house that is for sale, from the Slackbot route
- redfin_off_market: a house that is not for sale, with public records only
- redfin_unit: a manufactured home in a park, with a unit number and a land lease
- homes_listing: the house of redfin_listing on Homes.com, from the iMessage route
- homes_unit: a condo with a unit number
- homes_pending: a house that is under contract
- homes_sold: a house that was sold in January 2026
- homes_off_market: a house that is not for sale, with no listing in its history

In each Redfin page, the ID that Redfin gave to the request is replaced with a placeholder.

REDFIN_ANSWERS is NOT a live page. It has the structure of the embedded answers of a Redfin page, with the
address parts that two live pages had on 2026-12-04.

The Realtor.com pages in this file are NOT live pages. On 2026-12-04, Realtor.com answered each route of
the service with HTTP 429. REALTOR_HOME and REALTOR_CONDO have the structure and the values that two live
pages showed in a browser on that day, with only the fields that the extractor reads.
"""

import json
import re
import unittest
from datetime import date

from app import extract
from app.extract import homes, realtor, realty, redfin

from .capture import load
from .test_extract import html_page

# The Rizzly Vendor API on 2026-12-04 (https://rizzly.io/api/docs): the values and the formats of its fields.
RIZZLY_TYPES = {"single family", "duplex", "triplex", "quadruplex", "mobile - owned land", "mobile - rented land", "land", "townhouse", "condo",
                "5+ unit", "100+ unit", "commercial", "agricultural", "industrial", "recreational", "office"}
RIZZLY_VALUE_SOURCES = {"seller form input", "online", "comps", "appraisal", "other"}
TODAY = date(2026, 12, 4)


def mapped(data):
    return {name: data[name] for name in realty.FIELDS}


class Fields(unittest.TestCase):
    def test_address_and_unit(self):
        for street, unit, expected in [
            ("16125 Saint Croix Cir", None, ("16125 Saint Croix Cir", None)),
            # One unit, as the three sites write it.
            ("17191 Corbina Ln #105", None, ("17191 Corbina Ln", "Unit 105")),
            ("17191 Corbina Ln Unit 105", None, ("17191 Corbina Ln", "Unit 105")),
            ("17191 Corbina Ln Apt 105", None, ("17191 Corbina Ln", "Unit 105")),
            ("17191 Corbina Ln, Apt. 105", None, ("17191 Corbina Ln", "Unit 105")),
            ("16578 Nube Ln Unit 71c", None, ("16578 Nube Ln", "Unit 71C")),
            ("742 Evergreen Ter Apt B", None, ("742 Evergreen Ter", "Unit B")),
            ("100 Main St Ste 200", None, ("100 Main St", "Ste 200")),
            ("9 Park Rd Lot 12", None, ("9 Park Rd", "Lot 12")),
            ("  21   Gramercy  # 312 ", None, ("21 Gramercy", "Unit 312")),
            # The unit of the site, when the line does not have it or has it in another form.
            ("16222 Monterey Ln", "#366", ("16222 Monterey Ln", "Unit 366")),
            ("16222 Monterey Ln #366", "#366", ("16222 Monterey Ln", "Unit 366")),
            ("16041 Warmington Ln Unit 76", "Unit 76", ("16041 Warmington Ln", "Unit 76")),
            ("16041 Warmington Ln", "76", ("16041 Warmington Ln", "Unit 76")),
            # A street name is not a unit.
            ("12 Suite St", None, ("12 Suite St", None)),
            ("500 Space Center Blvd", None, ("500 Space Center Blvd", None)),
            ("4682 B103 Warner Ave", None, ("4682 B103 Warner Ave", None)),
            (None, None, (None, None)),
        ]:
            with self.subTest(street=street, unit=unit):
                self.assertEqual(realty.split(street, unit), expected)

    def test_street_suffix(self):
        for street, expected in [
            # Homes.com writes the suffix in full. Redfin and Realtor.com write the USPS abbreviation.
            ("116 Knob Creek", "116 Knob Crk"), ("116 Knob Crk", "116 Knob Crk"), ("2 Safeguard Place", "2 Safeguard Pl"), ("66 Royal Pine", "66 Royal Pne"),
            ("347 Empire Landing", "347 Empire Lndg"), ("123 1/2 Elm Street", "123 1/2 Elm St"), ("Euclid Avenue", "Euclid Ave"),
            # Other letters and a dot.
            ("2 B Surfside AVE", "2 B Surfside Ave"), ("1 E. Main St.", "1 E Main St"), ("100 St. Charles Ave", "100 St Charles Ave"),
            # The suffix before a direction.
            ("123 Main Street NW", "123 Main St NW"),
            # A street name of one word is not a suffix, and only the last word is one.
            ("55 Summit", "55 Summit"), ("55 Eagle Summit", "55 Eagle Smt"), ("190 Crescent Moon", "190 Crescent Moon"), ("22 Willow Way", "22 Willow Way"),
            ("100 Pacific Coast Hwy", "100 Pacific Coast Hwy"), ("17 Ponte", "17 Ponte"),
        ]:
            with self.subTest(street):
                self.assertEqual(realty.split(street), (expected, None))
        self.assertEqual(realty.split("24921 Muirlands Blvd. # 145"), ("24921 Muirlands Blvd", "Unit 145"))
        self.assertEqual(realty.split("100 Ocean Boulevard Apt 4B"), ("100 Ocean Blvd", "Unit 4B"))
        # The wording of the site stays in original_data.
        data = realty.record("homes", {"street": "116 Knob Creek", "city": "Irvine", "state": "CA", "zip": "92602"})
        self.assertEqual((data["address"], data["original_data"]), ("116 Knob Crk", {"address": "116 Knob Creek"}))

    def test_state_zipcode_and_county(self):
        self.assertEqual([realty.state_code(value) for value in ("CA", "ca", " California ", "new york", "District of Columbia", "Calif", "", None)],
                         ["CA", "CA", "CA", "NY", "DC", None, None, None])
        self.assertEqual([realty.zipcode(value) for value in ("92649", 92649, "92649-1234", " 92649 ", "9264", "926491", "", None)],
                         ["92649", "92649", "92649", "92649", None, None, None, None])
        self.assertEqual([realty.county(value) for value in ("Orange County", "Orange", "orange county", "Orleans Parish", "County Line", "", None)],
                         ["Orange", "Orange", "orange", "Orleans", "County Line", None, None])

    def test_status(self):
        for wording, expected in [
            ("Active", "for_sale"), ("For Sale", "for_sale"), ("for_sale", "for_sale"), ("InStock", "for_sale"), ("New", "for_sale"),
            ("Pending", "pending"), ("Contingent", "pending"), ("Active Under Contract", "pending"), ("Coming Soon", "coming_soon"),
            ("UNDER CONTRACT", "pending"), ("Off Market", "off_market"), ("off_market", "off_market"), ("NOT LISTED FOR SALE", "off_market"), ("Not for sale", "off_market"),
            ("Sold", "sold"), ("SOLD JAN 30, 2026", "sold"), ("Closed Sale", "sold"),
            ("For Rent", "for_rent"), ("for_rent", "for_rent"),
            # An open-house pill and a word that only contains "rent" say nothing about the status.
            ("OPEN SAT 1:30PM - 3:30PM", None), ("$200K PRICE DROP", None), ("Currently unknown", None), ("", None), (None, None),
        ]:
            with self.subTest(wording):
                self.assertEqual(realty.status_of(wording), expected)
        self.assertEqual([status for status in realty.STATUSES if status in realty.LISTED], ["for_sale", "pending", "coming_soon"])

    def test_property_type(self):
        for wording, options, expected in [
            # Redfin
            ("Single Family Residential", {}, "single family"), ("Single-family", {}, "single family"), ("Condo/Co-op", {}, "condo"), ("Townhouse", {}, "townhouse"),
            ("Multi-Family (2-4 Unit)", {}, None), ("Multi-Family (2-4 Unit)", {"units": 3}, "triplex"), ("Multi-Family (5+ Unit)", {}, "5+ unit"),
            ("Mobile/Manufactured Home", {"leased_land": True}, "mobile - rented land"), ("Mobile/Manufactured Home", {}, "mobile - owned land"),
            ("Manufactured", {"in_complex": True}, "mobile - rented land"), ("Manufactured On Land", {"in_complex": True}, "mobile - owned land"),
            ("Vacant Land", {}, "land"), ("Ranch", {}, "agricultural"),
            # Realtor.com
            ("single_family", {}, "single family"), ("condos condo", {}, "condo"), ("townhomes", {}, "townhouse"), ("condo_townhome_rowhome_coop", {}, "condo"),
            ("multi_family", {"units": 2}, "duplex"), ("multi_family", {"units": 4}, "quadruplex"), ("multi_family", {"units": 12}, "5+ unit"), ("multi_family", {}, None),
            ("duplex_triplex", {}, None), ("duplex_triplex", {"units": 3}, "triplex"), ("mobile", {}, "mobile - owned land"), ("land", {}, "land"), ("farm", {}, "agricultural"),
            ("apartment", {}, "condo"), ("coop", {}, "condo"),
            # Homes.com
            ("Single Family", {}, "single family"), ("Condominium", {}, "condo"), ("Townhome", {}, "townhouse"), ("Duplex", {}, "duplex"), ("Lot/Land", {}, "land"),
            ("SingleFamilyResidence", {}, "single family"),
            ("Commercial", {}, "commercial"), ("Warehouse", {}, "industrial"), ("Office", {}, "office"),
            ("Castle", {}, None), ("", {}, None), (None, {}, None),
        ]:
            with self.subTest(wording=wording, **options):
                found = realty.type_of(wording, **options)
                self.assertEqual(found, expected)
                self.assertTrue(found is None or found in RIZZLY_TYPES)
        self.assertLessEqual(set(realty.TYPES), RIZZLY_TYPES)
        self.assertIn(realty.VALUE_SOURCE, RIZZLY_VALUE_SOURCES)

    def test_numbers_and_dates(self):
        self.assertEqual([realty.whole(value) for value in (2200, "2,114", 2200.4, "1,512.00", 0, -3, "", None, True)], [2200, 2114, 2200, 1512, None, None, None, None, None])
        self.assertEqual([realty.amount(value) for value in (3.0, 2.5, "2", "2.5", 3, 0, None)], [3, 2.5, 2, 2.5, 3, None, None])
        self.assertEqual([type(realty.amount(value)) for value in (3.0, 2.5)], [int, float])
        self.assertEqual([realty.day(value) for value in (1689058800000, "2024-08-19", "2026-10-17T02:13:42Z", "01/30/2026", "January 30, 2026", "JAN 30, 2026", "13/45/2026", "soon", "", None)],
                         ["2023-07-11", "2024-08-19", "2026-10-17", "2026-01-30", "2026-01-30", "2026-01-30", None, None, None, None])
        self.assertEqual([realty.years_since(when, TODAY) for when in ("2023-07-11", "2023-12-04", "2023-12-05", "2026-12-04", "2027-01-01", "", None)], [3, 3, 2, 0, None, None, None])

    def test_record(self):
        data = realty.record("redfin", {
            "street": "16222 Monterey Ln #366", "unit": "#366", "city": " Huntington  Beach ", "state": "California", "zip": "92649-1234", "county": "Orange County",
            "type": "Manufactured", "leased_land": True, "sqft": "1,700", "year_built": 2026, "beds": 3, "baths": 2.0, "status": "Active", "estimate": 473773.91,
            "list_price": 485000, "last_sold_date": 1261728000000, "last_sold_price": 27000, "url": "https://www.redfin.com/CA/X/home/1", "property_id": 1,
            "latitude": "33.72", "photos": ["https://example.com/a.jpg", None, "https://example.com/a.jpg"], "not_a_fact": "x"}, TODAY)
        self.assertEqual(list(data), [*realty.FIELDS, "custom_data", "original_data"])
        self.assertEqual(list(data["custom_data"]), list(realty.EXTRAS))
        self.assertEqual(mapped(data), {
            "address": "16222 Monterey Ln", "address_2": "Unit 366", "city": "Huntington Beach", "state": "CA", "zipcode": "92649", "county": "Orange",
            "property_type": "mobile - rented land", "sqft": 1700, "year_built": 2026, "bed": 3, "bath": 2, "listing_status": True, "property_value": 473774,
            "property_value_source": "online", "asking_price": 485000, "owned_years": 16})
        self.assertEqual(data["original_data"], {"address": "16222 Monterey Ln #366", "state": "California", "zipcode": "92649-1234", "county": "Orange County",
                                                 "property_type": "Manufactured", "listing_status": "Active"})
        more = data["custom_data"]
        self.assertEqual((more["site"], more["property_id"], more["status"], more["latitude"], more["last_sold_date"], more["photos"]),
                         ("redfin", "1", "for_sale", 33.72, "2009-12-25", ["https://example.com/a.jpg"]))

    def test_record_of_a_home_that_is_not_listed(self):
        data = realty.record("homes", {"street": "1 Example St", "city": "Irvine", "state": "CA", "zip": "92602", "status": "Off Market", "list_price": 900000,
                                       "listed_date": "2020-01-01", "days_on_market": 5, "beds": 0, "type": "Castle"}, TODAY)
        # The price on the page of a home that is not on the market is not an asking price.
        self.assertEqual((data["listing_status"], data["asking_price"], data["property_value"], data["property_value_source"]), (False, None, None, None))
        self.assertEqual((data["custom_data"]["listed_date"], data["custom_data"]["days_on_market"]), (None, None))
        # 0 bedrooms and a type that has no value: the output has null, and the wording of the site stays.
        self.assertEqual((data["bed"], data["property_type"], data["original_data"]), (None, None, {"property_type": "Castle", "listing_status": "Off Market", "bed": 0}))

    def test_record_without_facts(self):
        data = realty.record("realtor", {})
        self.assertEqual(mapped(data), dict.fromkeys(realty.FIELDS))
        self.assertEqual(data["custom_data"], {**dict.fromkeys(realty.EXTRAS), "site": "realtor", "photos": []})
        self.assertEqual(data["original_data"], {})
        self.assertEqual(realty.incomplete(data), "the property record has no address, city, state, zipcode: the page can be a partial answer")


def check_formats(test, data):
    """The value formats of the Rizzly field reference."""
    test.assertRegex(data["state"], r"^[A-Z]{2}$")
    test.assertRegex(data["zipcode"], r"^\d{5}$")
    test.assertIn(data["property_type"], RIZZLY_TYPES)
    for name in ("sqft", "year_built", "bed"):
        test.assertIs(type(data[name]), int, name)
    test.assertIn(type(data["bath"]), (int, float))
    test.assertIs(type(data["listing_status"]), bool)
    test.assertTrue(data["property_value"] is None or (type(data["property_value"]) is int and data["property_value_source"] in RIZZLY_VALUE_SOURCES))
    test.assertEqual(list(data), [*realty.FIELDS, "custom_data", "original_data"])
    test.assertEqual(list(data["custom_data"]), list(realty.EXTRAS))
    test.assertLessEqual(set(data["original_data"]), set(realty.FIELDS))


# MARK: Redfin

REDFIN_URL = "https://www.redfin.com/CA/Huntington-Beach/16125-Saint-Croix-Cir-92649/home/5756809"
SCHEMA = {"@context": "https://schema.org", "@type": ["Product", "RealEstateListing"], "name": "1 Example St", "url": "https://www.example.com/home/1",
          "datePosted": "2026-11-01T00:00:00.000+00:00",
          "offers": {"@type": "Offer", "priceCurrency": "USD", "price": 850000, "availability": "https://schema.org/InStock"},
          "mainEntity": {"@type": "SingleFamilyResidence", "accommodationCategory": "Single Family Residential", "yearBuilt": 1995, "numberOfBedrooms": 3,
                         "numberOfBathroomsTotal": 2.5, "floorSize": {"@type": "QuantitativeValue", "value": 1800, "unitText": "FTK"},
                         "address": {"@type": "PostalAddress", "streetAddress": "1 Example St #4", "addressLocality": "Irvine", "addressRegion": "CA", "postalCode": "92602"},
                         "geo": {"@type": "GeoCoordinates", "latitude": "33.7", "longitude": -117.7},
                         "image": [{"@type": "ImageObject", "url": "https://example.com/a.jpg"}]}}


def schema_page(url, listing=SCHEMA):
    blocks = [{"@type": "Organization", "name": "A site"}, listing, {"@type": "SingleFamilyResidence", "name": "A home nearby"}]
    return html_page(f'<html><head><script type="application/ld+json">{json.dumps(blocks)}</script></head><body><p>A page</p></body></html>', url)


def parts(number, name, kind, unit_kind="", unit=""):
    return {"streetNumber": number, "directionalPrefix": "", "streetName": name, "streetType": kind, "directionalSuffix": "", "unitType": unit_kind, "unitValue": unit}


def redfin_answers(shown, record, status="Active", price=None, events=()):
    """A page with the embedded answers of Redfin: `shown` is the address of the listing, `record` is the address of Redfin's own record."""
    answers = {
        "/stingray/api/home/details/aboveTheFold": {"addressSectionInfo": {
            "status": {"displayValue": status}, "priceInfo": price or {"amount": 1399000, "label": "Price"}, "sqFt": {"value": 1404}, "beds": 3, "baths": 2.0, "yearBuilt": 1965,
            "streetAddress": shown, "city": "Huntington Beach", "state": "CA", "zip": "92649", "avmInfo": {"propertyId": 3839843, "predictedValue": 1396482.3},
            "url": "/CA/Huntington-Beach/17342-Wild-Rose-Ln-92649/home/3839843"}},
        "/stingray/api/home/details/mainHouseInfoPanelInfo": {"mainHouseInfo": {
            "propertyAddress": record, "selectedAmenities": [{"header": "Property Type", "content": "Single-family"}, {"header": "County", "content": "Orange"}]}},
        "/stingray/api/v1/home/details/belowTheFold?propertyId=3839843": {"propertyHistoryInfo": {"events": list(events)}},
    }
    cache = {path: {"res": {"text": "{}&&" + json.dumps({"resultCode": 0, "payload": payload})}} for path, payload in answers.items()}
    state = json.dumps({"ReactServerAgent.cache": {"dataCache": cache}})
    return html_page(f"<html><body><p>A page</p><script>(function (root) {{ root.__reactServerState.InitialContext = {state}; }}(this));</script></body></html>",
                     "https://www.redfin.com/CA/Huntington-Beach/17342-Wild-Rose-Ln-92649/home/3839843")


class Redfin(unittest.TestCase):
    def test_street_from_the_parts_of_the_record(self):
        for shown, record, expected in [
            # The listing has no street type. Redfin's record of the home has it.
            ({**parts("17342", "Wild Rose", ""), "assembledAddress": "17342 Wild Rose"}, parts("17342", "Wild Rose", "Ln"), ("17342 Wild Rose Ln", None, "17342 Wild Rose")),
            # The listing has the unit in the house number.
            ({**parts("4682-B103", "Warner", "Ave"), "assembledAddress": "4682-B103 Warner Ave"}, parts("4682", "Warner", "Ave", "Unit", "B103"),
             ("4682 Warner Ave", "Unit B103", "4682-B103 Warner Ave")),
            ({**parts("16222", "Monterey", "Ln", "#", "366"), "assembledAddress": "16222 Monterey Ln #366"}, parts("16222", "Monterey", "Ln", "#", "366"),
             ("16222 Monterey Ln", "Unit 366", "16222 Monterey Ln #366")),
            # A page without the record keeps the line of the listing.
            ({**parts("9", "Elm", "St", "Apt", "2"), "assembledAddress": "9 Elm St Apt 2"}, None, ("9 Elm St", "Unit 2", "9 Elm St Apt 2")),
            # A lot without a house number.
            ({**parts("", "Euclid", "Ave"), "assembledAddress": "Euclid Ave"}, parts("", "Euclid", "Ave"), ("Euclid Ave", None, None)),
        ]:
            with self.subTest(shown["assembledAddress"]):
                data = redfin.extract(redfin_answers(shown, record))
                self.assertEqual((data["address"], data["address_2"], data["original_data"].get("address")), expected)
        self.assertEqual((data["city"], data["county"], data["property_type"], data["property_value"], data["asking_price"]), ("Huntington Beach", "Orange", "single family", 1396482, 1399000))

    def test_price_by_status(self):
        sold = [{"eventDescription": "Sold (MLS)", "eventDate": 1689058800000, "price": 1410000}, {"eventDescription": "Sold (Public Records)", "eventDate": 1689058800000, "price": 1410000},
                {"eventDescription": "Listed", "eventDate": 1686133596799, "price": 1485000}]
        shown = {**parts("1", "Elm", "St"), "assembledAddress": "1 Elm St"}
        for status, price, events, expected in [
            ("Pending", {"amount": 1399000, "label": "Price"}, sold, (True, "pending", 1399000, "2023-07-11", 1410000)),
            # A sold home: the amount is the sale price, and it is not an asking price.
            ("Sold", {"amount": 1410000, "label": "Sold Price"}, [], (False, "sold", None, None, 1410000)),
            ("Off Market", {"label": "Last Sold Price"}, sold, (False, "off_market", None, "2023-07-11", 1410000)),
        ]:
            with self.subTest(status):
                data = redfin.extract(redfin_answers(shown, None, status, price, events))
                more = data["custom_data"]
                self.assertEqual((data["listing_status"], more["status"], data["asking_price"], more["last_sold_date"], more["last_sold_price"]), expected)

    def test_match(self):
        for url in [REDFIN_URL, REDFIN_URL + "/", REDFIN_URL + "?utm_source=x", "https://redfin.com/CA/Huntington-Beach/16222-Monterey-Ln-92649/unit-366/home/5866228"]:
            with self.subTest(url):
                self.assertTrue(redfin.match(url))
                self.assertIs(extract.pick("auto", url), redfin)
        self.assertEqual(redfin.plan(REDFIN_URL + "?utm_source=x"), [REDFIN_URL])
        for url in ["https://www.redfin.com/", "https://www.redfin.com/zipcode/92649", "https://www.redfin.com/city/9164/CA/Huntington-Beach",
                    "https://www.redfin.com/CA/Huntington-Beach/16125-Saint-Croix-Cir-92649/home/", "https://www.redfin.com.evil.test/CA/X/home/1",
                    "https://www.zillow.com/CA/X/home/1"]:
            with self.subTest(url):
                self.assertFalse(redfin.match(url))

    def test_listing(self):
        data = redfin.extract(load("redfin_listing"))
        check_formats(self, data)
        self.assertEqual(mapped(data), {
            "address": "16125 Saint Croix Cir", "address_2": None, "city": "Huntington Beach", "state": "CA", "zipcode": "92649", "county": "Orange",
            "property_type": "single family", "sqft": 2200, "year_built": 1973, "bed": 3, "bath": 3, "listing_status": True, "property_value": 2132591,
            "property_value_source": "online", "asking_price": 2175000, "owned_years": realty.years_since("2023-07-11")})
        self.assertEqual(data["original_data"], {"county": "Orange County", "property_type": "Single-family", "listing_status": "Active"})
        more = data["custom_data"]
        self.assertEqual({name: more[name] for name in realty.EXTRAS if name not in ("description", "photos")}, {
            "site": "redfin", "url": REDFIN_URL, "property_id": "5756809", "status": "for_sale", "latitude": 33.727842, "longitude": -118.0630237, "lot_sqft": 1512,
            "stories": 2, "hoa_fee": 881, "price_per_sqft": 989, "last_sold_date": "2023-07-11", "last_sold_price": 1410000, "listed_date": "2026-10-17",
            "days_on_market": 46, "rent_estimate": 5574, "tax_year": 2026, "tax_paid": 16454, "tax_assessed_value": 1466964, "apn": "17864327",
            "county_fips": "06059", "mls_id": "PW26225093", "mls_name": "CRMLS", "agent_name": "Susan Stricklen", "broker_name": "Vista Sotheby's Int'l Realty"})
        self.assertTrue(more["description"].startswith("Experience waterfront living"))
        self.assertEqual((len(more["photos"]), more["photos"][0]), (48, "https://ssl.cdn-redfin.com/photo/45/bigphoto/093/PW26225093_G.jpg"))
        self.assertIsNone(redfin.incomplete(data))
        self.assertEqual(redfin.canonical(data), REDFIN_URL)

    def test_home_that_is_off_the_market(self):
        data = redfin.extract(load("redfin_off_market"))
        check_formats(self, data)
        self.assertEqual(mapped(data), {
            "address": "17282 Osterville Ln", "address_2": None, "city": "Huntington Beach", "state": "CA", "zipcode": "92649", "county": "Orange",
            "property_type": "single family", "sqft": 2487, "year_built": 2010, "bed": 3, "bath": 2.5, "listing_status": False, "property_value": 2044006,
            "property_value_source": "online", "asking_price": None, "owned_years": None})
        more = data["custom_data"]
        self.assertEqual((more["status"], more["mls_id"], more["agent_name"], more["listed_date"], more["photos"]), ("off_market", None, None, None, []))
        self.assertEqual(data["original_data"]["listing_status"], "Off Market")

    def test_unit_and_mobile_home(self):
        data = redfin.extract(load("redfin_unit"))
        check_formats(self, data)
        # "#366" is the unit. The listing states a land lease, so the home is on rented land.
        self.assertEqual((data["address"], data["address_2"], data["property_type"], data["bath"], data["asking_price"]),
                         ("16222 Monterey Ln", "Unit 366", "mobile - rented land", 2, 485000))
        self.assertEqual(data["original_data"], {"address": "16222 Monterey Ln #366", "county": "Orange County", "property_type": "Manufactured", "listing_status": "Active"})

    def test_markdown(self):
        data = redfin.extract(load("redfin_listing"))
        text = redfin.markdown(data)
        self.assertTrue(text.startswith("# 16125 Saint Croix Cir, Huntington Beach, CA 92649\n\n- Status: for sale\n- Asking price: $2,175,000\n- Estimated value: $2,132,591\n"
                                        "- Property type: single family\n- Size: 3 bd · 3 ba · 2,200 sqft\n- Year built: 1973\n- County: Orange\n- Lot: 1,512 sqft\n- HOA fee: $881\n"
                                        "- Last sold: 2023-07-11 for $1,410,000\n"), text[:400])
        self.assertIn("- MLS: PW26225093 (CRMLS)\n- Listed by: Susan Stricklen, Vista Sotheby's Int'l Realty\n\n## Description\n\nExperience waterfront living", text)
        self.assertTrue(redfin.text(data).startswith("16125 Saint Croix Cir, Huntington Beach, CA 92649\n\nStatus: for sale\n"))

    def test_schema_data_when_the_page_has_no_embedded_answers(self):
        data = redfin.extract(schema_page(REDFIN_URL))
        self.assertEqual(mapped(data), {
            "address": "1 Example St", "address_2": "Unit 4", "city": "Irvine", "state": "CA", "zipcode": "92602", "county": None, "property_type": "single family",
            "sqft": 1800, "year_built": 1995, "bed": 3, "bath": 2.5, "listing_status": True, "property_value": None, "property_value_source": None,
            "asking_price": 850000, "owned_years": None})
        more = data["custom_data"]
        self.assertEqual((more["site"], more["url"], more["property_id"], more["latitude"], more["listed_date"], more["photos"]),
                         ("redfin", "https://www.example.com/home/1", "5756809", 33.7, "2026-11-01", ["https://example.com/a.jpg"]))
        # An Offer that is not in stock has Redfin's estimate as its price, or a sale price. It gives no status and no price.
        sold = {**SCHEMA, "offers": {"@type": "Offer", "price": 2044006.07, "availability": "https://schema.org/OutOfStock"}}
        data = redfin.extract(schema_page(REDFIN_URL, sold))
        self.assertEqual((data["listing_status"], data["asking_price"], data["property_value"]), (None, None, None))

    def test_page_without_a_home(self):
        self.assertIsNone(redfin.extract(html_page("<html><body><p>Not a home page</p><script>var x = 1;</script></body></html>", REDFIN_URL)))
        broken = '<html><body><script>root.__reactServerState.InitialContext = {"ReactServerAgent.cache":{"dataCache":{"/a/aboveTheFold":{"res":{"text":"{}&&not json"}}}}};</script></body></html>'
        self.assertIsNone(redfin.extract(html_page(broken, REDFIN_URL)))


# MARK: Homes.com

HOMES_URL = "https://www.homes.com/property/16125-saint-croix-cir-huntington-beach-ca/5g64qnebrvyzx/"


class Homes(unittest.TestCase):
    def test_match(self):
        for url in [HOMES_URL, HOMES_URL.rstrip("/"), HOMES_URL + "?l=v404qwjm1nnpm", HOMES_URL + "#sold=z0zd48e198qkt", "https://homes.com/property/1-a-st-irvine-ca-unit-4/abc123/"]:
            with self.subTest(url):
                self.assertTrue(homes.match(url))
                self.assertIs(extract.pick("auto", url), homes)
        self.assertEqual(homes.plan(HOMES_URL.rstrip("/") + "?l=v404qwjm1nnpm"), [HOMES_URL])
        for url in ["https://www.homes.com/", "https://www.homes.com/huntington-beach-ca/92649/", "https://www.homes.com/property/16125-saint-croix-cir-huntington-beach-ca/",
                    "https://www.homes.com/real-estate-agents/a-person/t1v4mk9/", "https://www.homes.com.evil.test/property/a/b/"]:
            with self.subTest(url):
                self.assertFalse(homes.match(url))

    def test_listing(self):
        data = homes.extract(load("homes_listing"))
        check_formats(self, data)
        # A page for a home that is on the market has no estimate.
        self.assertEqual(mapped(data), {
            "address": "16125 Saint Croix Cir", "address_2": None, "city": "Huntington Beach", "state": "CA", "zipcode": "92649", "county": "Orange",
            "property_type": "single family", "sqft": 2200, "year_built": 1973, "bed": 3, "bath": 3, "listing_status": True, "property_value": None,
            "property_value_source": None, "asking_price": 2175000, "owned_years": realty.years_since("2023-07-11")})
        # The pill shows the open house, so the status wording is from the title of the page.
        self.assertEqual(data["original_data"], {"county": "Orange County", "property_type": "Single Family", "listing_status": "For Sale"})
        more = data["custom_data"]
        self.assertEqual({name: more[name] for name in realty.EXTRAS if name not in ("description", "photos")}, {
            "site": "homes", "url": HOMES_URL, "property_id": "5g64qnebrvyzx", "status": "for_sale", "latitude": 33.72784, "longitude": -118.06303, "lot_sqft": 1512,
            "stories": 2, "hoa_fee": 881, "price_per_sqft": 989, "last_sold_date": "2023-07-11", "last_sold_price": 1410000, "listed_date": "2026-10-17",
            "days_on_market": 48, "rent_estimate": None, "tax_year": 2026, "tax_paid": 16101, "tax_assessed_value": 1466964, "apn": "17864327",
            "county_fips": None, "mls_id": "PW26225093", "mls_name": "CRMLS", "agent_name": "Susan Stricklen", "broker_name": "Vista Sotheby's Int'l Realty"})
        self.assertTrue(more["description"].startswith("Experience waterfront living"))
        self.assertEqual(len(more["photos"]), 25)
        self.assertTrue(homes.markdown(data).startswith("# 16125 Saint Croix Cir, Huntington Beach, CA 92649\n\n- Status: for sale\n- Asking price: $2,175,000\n- Property type: single family\n"))

    def test_unit(self):
        data = homes.extract(load("homes_unit"))
        check_formats(self, data)
        self.assertEqual((data["address"], data["address_2"], data["property_type"], data["sqft"], data["bed"], data["bath"], data["asking_price"]),
                         ("17191 Corbina Ln", "Unit 105", "condo", 733, 1, 1, 559900))
        self.assertEqual(data["original_data"], {"address": "17191 Corbina Ln Unit 105", "county": "Orange County", "property_type": "Condominium", "listing_status": "For Sale"})
        self.assertEqual((data["custom_data"]["hoa_fee"], data["custom_data"]["last_sold_date"], data["owned_years"]), (640, None, None))

    def test_sold_home(self):
        data = homes.extract(load("homes_sold"))
        check_formats(self, data)
        self.assertEqual(mapped(data), {
            "address": "17612 Wrightwood Ln", "address_2": None, "city": "Huntington Beach", "state": "CA", "zipcode": "92649", "county": "Orange",
            "property_type": "single family", "sqft": 2114, "year_built": 1964, "bed": 3, "bath": 2, "listing_status": False, "property_value": 1503152,
            "property_value_source": "online", "asking_price": None, "owned_years": realty.years_since("2026-01-30")})
        more = data["custom_data"]
        self.assertEqual((more["status"], more["last_sold_date"], more["last_sold_price"], more["price_per_sqft"], more["lot_sqft"], more["listed_date"], more["days_on_market"]),
                         ("sold", "2026-01-30", 1459000, 690, 6000, None, None))
        self.assertEqual(data["original_data"]["listing_status"], "SOLD JAN 30, 2026")

    def test_home_under_contract(self):
        data = homes.extract(load("homes_pending"))
        check_formats(self, data)
        more = data["custom_data"]
        # The schema.org data of this page has no Offer in stock. The pill has the status, and the history has the day of the listing.
        self.assertEqual((data["address"], data["listing_status"], more["status"], data["asking_price"], more["listed_date"], more["last_sold_date"], more["last_sold_price"]),
                         ("16001 Santa Barbara Ln", True, "pending", 2450000, "2026-10-08", "2016-09-13", 960000))
        self.assertEqual(data["original_data"]["listing_status"], "UNDER CONTRACT")
        # The schema.org data of this page has 2 bathrooms. The page shows 2.5: 2 full bathrooms and 1 half bathroom.
        self.assertEqual((data["bed"], data["bath"]), (3, 2.5))

    def test_home_that_is_not_for_sale(self):
        data = homes.extract(load("homes_off_market"))
        # The page has no year. The other fields have the formats of check_formats.
        self.assertEqual(mapped(data), {
            "address": "17282 Apel Ln", "address_2": None, "city": "Huntington Beach", "state": "CA", "zipcode": "92649", "county": "Orange",
            "property_type": "single family", "sqft": 1560, "year_built": None, "bed": 4, "bath": 2, "listing_status": False, "property_value": 1361705,
            "property_value_source": "online", "asking_price": None, "owned_years": realty.years_since("1998-12-05")})
        # "Not listed for sale" has the words "for sale" in it.
        self.assertEqual(data["original_data"], {"county": "Orange County", "property_type": "SingleFamilyResidence", "listing_status": "NOT LISTED FOR SALE"})
        more = data["custom_data"]
        self.assertEqual((more["status"], more["last_sold_date"], more["last_sold_price"], more["listed_date"], more["mls_id"]), ("off_market", "1998-12-05", None, None, None))

    def test_listed_date(self):
        events = [("Price Changed", "11/01/2026", 900000), ("For Sale", "10/08/2026", 950000), ("Sold", "09/13/2016", 600000), ("For Sale", "03/10/2016", 650000)]
        self.assertEqual([homes.listed_on(events[start:]) for start in range(5)], ["10/08/2026", "10/08/2026", None, "03/10/2016", None])

    def test_small_values(self):
        self.assertEqual([homes.lot_of(text) for text in ("1,512 Sq Ft Lot", "0.25 Acre Lot", "2 Acres", "Corner Lot", None)], [1512, 10890, 87120, None, None])
        self.assertEqual([homes.fee_of(text) for text in ("$881 Monthly HOA Fees", "$881 per month", "$1,200 Annual HOA Fees", "$300 Quarterly", "No HOA", None)],
                         [881, 881, 100, 100, None, None])
        self.assertEqual(homes.labelled(["Property Type: Residential", "Parcel Number: 17864327", "Assessor Parcel Number 9"], "Assessor Parcel Number", "Parcel Number"), "9")

    def test_schema_data_when_the_markup_changes(self):
        data = homes.extract(schema_page(HOMES_URL))
        self.assertEqual((data["address"], data["address_2"], data["city"], data["zipcode"], data["property_type"], data["listing_status"], data["asking_price"]),
                         ("1 Example St", "Unit 4", "Irvine", "92602", "single family", True, 850000))
        self.assertEqual((data["custom_data"]["site"], data["custom_data"]["property_id"]), ("homes", "5g64qnebrvyzx"))
        self.assertIsNone(homes.extract(html_page("<html><body><p>Not a property page</p></body></html>", HOMES_URL)))


# MARK: Realtor.com

REALTOR_URL = "https://www.realtor.com/realestateandhomes-detail/17342-Wild-Rose-Ln_Huntington-Beach_CA_92649_M28008-91137"
REALTOR_HOME = {
    "property_id": "2800891137", "listing_id": "3001936953", "status": "for_sale", "href": REALTOR_URL,
    "permalink": "17342-Wild-Rose-Ln_Huntington-Beach_CA_92649_M28008-91137", "list_price": 1399000, "list_date": "2026-10-17T02:13:42Z",
    "last_sold_date": "2024-08-19", "last_sold_price": 1175000, "price_per_sqft": 996, "hoa": {"fee": 0}, "photo_count": 2,
    "photos": [{"href": "https://ap.rdcpix.com/a.jpg", "title": None}, {"href": "https://ap.rdcpix.com/b.jpg"}],
    "location": {"address": {"city": "Huntington Beach", "coordinate": {"lat": 33.710367, "lon": -118.024199}, "country": "USA", "line": "17342 Wild Rose Ln",
                             "postal_code": "92649", "state": "California", "state_code": "CA", "street_direction": None, "street_name": "Wild Rose",
                             "street_number": "17342", "street_post_direction": None, "street_suffix": "Ln", "unit": None, "validation_code": "121"},
                 "county": {"fips_code": "06059", "name": "Orange", "state_code": "CA"}, "city": {"county_needed_for_uniq": False, "slug_id": "Huntington-Beach_CA"}},
    "description": {"baths_3qtr": None, "baths_full": 2, "baths_half": None, "baths_total": None, "baths_consolidated": "2", "beds": 3, "garage": 2, "lot_sqft": 6016,
                    "sqft": 1404, "stories": 1, "sub_type": None, "text": "Welcome to 17342 Wild Rose Avenue.", "type": "single_family", "units": 1, "year_built": 1965},
    "estimates": {"current_values": [{"estimate": 1416000, "isbest_homevalue": False}, {"estimate": 1381600, "isbest_homevalue": True}, {"estimate": 1359470, "isbest_homevalue": False}]},
    "flags": {"is_coming_soon": None, "is_contingent": None, "is_foreclosure": None, "is_new_construction": None, "is_pending": None, "is_new_listing": False},
    "source": {"id": "MRCA", "listing_id": "PW26225233", "name": "CRMLS", "type": "mls", "days_on_mls": 43},
    "advertisers": [{"name": "An Agent", "type": "seller", "office": {"name": "An Office"}, "broker": {"name": "A Broker"}}],
}
CONDO_URL = "https://www.realtor.com/realestateandhomes-detail/16041-Warmington-Ln-76_Huntington-Beach_CA_92649_M22218-65547"
REALTOR_CONDO = {
    "property_id": "2221865547", "listing_id": "3003945995", "status": "for_sale", "list_price": 425000, "list_date": "2026-11-25T18:54:19Z",
    "last_sold_date": "2013-05-03", "last_sold_price": 145000, "price_per_sqft": 440, "hoa": {"fee": 470},
    "location": {"address": {"city": "Huntington Beach", "coordinate": {"lat": 33.729243, "lon": -118.051185}, "line": "16041 Warmington Ln Unit 76", "postal_code": "92649",
                             "state_code": "CA", "unit": "Unit 76"}, "county": {"fips_code": "06059", "name": "Orange", "state_code": "CA"}},
    # `units` and `lot_sqft` are those of the whole complex.
    "description": {"baths_full": 1, "baths_half": None, "baths_consolidated": "2", "beds": 2, "lot_sqft": 151589, "sqft": 966, "stories": 2, "sub_type": "condo",
                    "type": "condos", "units": 80, "year_built": 1980},
    "estimates": {"current_values": [{"estimate": 542800, "isbest_homevalue": True}, {"estimate": 420000, "isbest_homevalue": False}]},
    "flags": {"is_new_listing": True, "is_pending": None}, "source": {"listing_id": "OC26248357", "name": "CRMLS"},
}


def realtor_page(home, url, schema=None):
    data = {"props": {"pageProps": {"initialReduxState": {"propertyDetails": home, "slug": "x", "webView": {"property_id": "9", "location": "no"}},
                                    "other": [{"property_id": "1", "location": {"address": {"line": "9 Other St"}}, "description": {"beds": 1}}]}}, "page": "/realestateandhomes-detail/[...slug]"}
    blocks = f'<script type="application/ld+json">{json.dumps([schema])}</script>' if schema else ""
    return html_page(f'<html><head>{blocks}</head><body><div id="__next"><p>A page</p></div><script id="__NEXT_DATA__" type="application/json">{json.dumps(data)}</script></body></html>', url)


class Realtor(unittest.TestCase):
    def test_match(self):
        for url in [REALTOR_URL, REALTOR_URL + "/", REALTOR_URL + "?from=srp", "https://realtor.com/realestateandhomes-detail/M2800891137"]:
            with self.subTest(url):
                self.assertTrue(realtor.match(url))
                self.assertIs(extract.pick("auto", url), realtor)
        self.assertEqual(realtor.plan(REALTOR_URL + "?from=srp"), [REALTOR_URL])
        self.assertEqual([realtor.id_of(url) for url in (REALTOR_URL, CONDO_URL, "https://www.realtor.com/realestateandhomes-detail/17342-Wild-Rose-Ln_Huntington-Beach_CA_92649")],
                         ["2800891137", "2221865547", None])
        for url in ["https://www.realtor.com/", "https://www.realtor.com/realestateandhomes-search/92649", "https://www.realtor.com/realestateandhomes-detail/",
                    "https://www.realtor.com/rentals/details/1-A-St_Irvine_CA_92602_M1-2", "https://www.realtor.com.evil.test/realestateandhomes-detail/x"]:
            with self.subTest(url):
                self.assertFalse(realtor.match(url))

    def test_home(self):
        data = realtor.extract(realtor_page(REALTOR_HOME, REALTOR_URL))
        check_formats(self, data)
        # The estimate is the one that the site marks as the best. A fee of 0 is no fee.
        self.assertEqual(mapped(data), {
            "address": "17342 Wild Rose Ln", "address_2": None, "city": "Huntington Beach", "state": "CA", "zipcode": "92649", "county": "Orange",
            "property_type": "single family", "sqft": 1404, "year_built": 1965, "bed": 3, "bath": 2, "listing_status": True, "property_value": 1381600,
            "property_value_source": "online", "asking_price": 1399000, "owned_years": realty.years_since("2024-08-19")})
        self.assertEqual(data["original_data"], {"property_type": "single_family", "listing_status": "for_sale"})
        self.assertEqual(data["custom_data"], {
            "site": "realtor", "url": REALTOR_URL, "property_id": "2800891137", "status": "for_sale", "latitude": 33.710367, "longitude": -118.024199, "lot_sqft": 6016,
            "stories": 1, "hoa_fee": None, "price_per_sqft": 996, "last_sold_date": "2024-08-19", "last_sold_price": 1175000, "listed_date": "2026-10-17",
            "days_on_market": 43, "rent_estimate": None, "tax_year": None, "tax_paid": None, "tax_assessed_value": None, "apn": None, "county_fips": "06059",
            "mls_id": "PW26225233", "mls_name": "CRMLS", "agent_name": "An Agent", "broker_name": "An Office", "description": "Welcome to 17342 Wild Rose Avenue.",
            "photos": ["https://ap.rdcpix.com/a.jpg", "https://ap.rdcpix.com/b.jpg"]})

    def test_condo_with_a_unit(self):
        data = realtor.extract(realtor_page(REALTOR_CONDO, CONDO_URL))
        check_formats(self, data)
        # The 80 units are those of the complex: they do not make the condo a building with 5 units or more.
        self.assertEqual((data["address"], data["address_2"], data["property_type"], data["bath"], data["property_value"], data["asking_price"]),
                         ("16041 Warmington Ln", "Unit 76", "condo", 2, 542800, 425000))
        self.assertEqual(data["original_data"], {"address": "16041 Warmington Ln Unit 76", "property_type": "condos condo", "listing_status": "for_sale"})
        self.assertEqual((data["custom_data"]["hoa_fee"], data["custom_data"]["url"]), (470, CONDO_URL))

    def test_status_flags(self):
        for change, expected in [({"flags": {"is_pending": True}}, ("pending", True)), ({"flags": {"is_contingent": True}}, ("pending", True)),
                                 ({"flags": {"is_coming_soon": True}}, ("coming_soon", True)), ({"status": "sold"}, ("sold", False)),
                                 ({"status": "off_market"}, ("off_market", False)), ({"status": "for_rent"}, ("for_rent", False))]:
            with self.subTest(**change):
                data = realtor.extract(realtor_page({**REALTOR_HOME, **change}, REALTOR_URL))
                self.assertEqual((data["custom_data"]["status"], data["listing_status"]), expected)
                self.assertEqual(data["asking_price"], 1399000 if expected[1] else None)

    def test_baths(self):
        for about, expected in [({"baths_consolidated": "2.5"}, 2.5), ({"baths_full": 2, "baths_half": 1}, 2.5), ({"baths_full": 3}, 3), ({"baths": 4}, 4), ({}, None)]:
            with self.subTest(**about):
                self.assertEqual(realty.amount(realtor.baths_of(about)), expected)

    def test_page_data_is_found_by_the_id_of_the_url(self):
        # A URL without the ID takes the object with the most fields.
        data = realtor.extract(realtor_page(REALTOR_HOME, "https://www.realtor.com/realestateandhomes-detail/17342-Wild-Rose-Ln_Huntington-Beach_CA_92649"))
        self.assertEqual((data["address"], data["custom_data"]["property_id"]), ("17342 Wild Rose Ln", "2800891137"))
        # A page with data only for another home.
        data = realtor.extract(realtor_page({**REALTOR_HOME, "property_id": "7"}, REALTOR_URL))
        self.assertIsNone(data)

    def test_schema_data_when_the_page_data_changes(self):
        page = html_page(f'<html><head><script type="application/ld+json">{json.dumps(SCHEMA)}</script></head><body><script id="__NEXT_DATA__" type="application/json">{{"props": {{}}}}</script></body></html>', REALTOR_URL)
        data = realtor.extract(page)
        self.assertEqual((data["address"], data["address_2"], data["state"], data["zipcode"], data["sqft"], data["listing_status"], data["asking_price"]),
                         ("1 Example St", "Unit 4", "CA", "92602", 1800, True, 850000))
        self.assertEqual((data["custom_data"]["site"], data["custom_data"]["property_id"]), ("realtor", "2800891137"))
        self.assertIsNone(realtor.extract(html_page("<html><body><p>Not a home page</p></body></html>", REALTOR_URL)))


# MARK: The three sites

class Sites(unittest.TestCase):
    def test_one_home_gives_the_same_fields_on_two_sites(self):
        first, second = redfin.extract(load("redfin_listing")), homes.extract(load("homes_listing"))
        # Homes.com shows no estimate for a home that is on the market.
        same = [name for name in realty.FIELDS if name not in ("property_value", "property_value_source")]
        self.assertEqual({name: first[name] for name in same}, {name: second[name] for name in same})
        for name in ("status", "lot_sqft", "stories", "hoa_fee", "price_per_sqft", "last_sold_date", "last_sold_price", "listed_date", "tax_year", "tax_assessed_value",
                     "apn", "mls_id", "mls_name", "agent_name", "broker_name"):
            with self.subTest(name):
                self.assertEqual(first["custom_data"][name], second["custom_data"][name])

    def test_each_site_gives_the_same_names(self):
        records = [redfin.extract(load("redfin_unit")), homes.extract(load("homes_sold")), realtor.extract(realtor_page(REALTOR_CONDO, CONDO_URL))]
        for data in records:
            self.assertEqual((list(data), list(data["custom_data"])), ([*realty.FIELDS, "custom_data", "original_data"], list(realty.EXTRAS)))
        self.assertEqual([data["custom_data"]["site"] for data in records], ["redfin", "homes", "realtor"])
        # No name of a site is in the output: the names are those of the Rizzly field reference, in lower case with underscores.
        for data in records:
            for name in [*data, *data["custom_data"], *data["original_data"]]:
                self.assertTrue(re.fullmatch(r"[a-z]+(?:_[a-z0-9]+)*", name), name)

    def test_names_and_site_modules(self):
        self.assertEqual({name: extract.SITES[name].NAME for name in ("redfin", "realtor", "homes")},
                         {"redfin": "redfin_property", "realtor": "realtor_property", "homes": "homes_property"})
        for name in ("redfin", "realtor", "homes"):
            self.assertIn(name, extract.NAMES)
        with self.assertRaises(Exception):
            extract.pick("redfin", HOMES_URL)
