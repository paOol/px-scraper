"""Live comparison of one home on Redfin, Realtor.com, and Homes.com (make realty). Needs the network and a running container.

Usage:  python3 tests/realty.py <url> [<url> ...]     the pages of ONE home on different sites
        python3 tests/realty.py -f <file>             one home on each line: its URLs, with spaces between them

Google Maps can also be compared for its address. The extractors give one record, with the field names of the Rizzly Vendor API (see
app/extract/realty.py). For each home, this test prints the mapped fields of each site side by side,
and names the fields on which the sites disagree. A disagreement is not always a fault of the
extractor: two sites can have different numbers for one home.

The test fails (exit status 1) when a URL gives no record. It reads API_KEY and SCRAPER_URL as
tests/live.py does. REALTY_PAUSE is the time in seconds between two requests (default 6).
"""

import json
import sys
import time
import urllib.error
import urllib.request

from live import setting

FIELDS = ("address", "address_2", "city", "state", "zipcode", "county", "property_type", "sqft", "year_built", "bed", "bath", "listing_status",
          "property_value", "property_value_source", "asking_price", "owned_years")
# Fields that depend on the site: its own estimate, and how much history it shows.
OWN = ("property_value", "property_value_source", "owned_years")
EXTRACTORS = ("redfin_property", "realtor_property", "homes_property", "google_maps_place")
WIDTH = 26


def scrape(base, key, url, timeout):
    body = json.dumps({"url": url, "formats": ["json"], "timeout": timeout}).encode()
    request = urllib.request.Request(base + "/v1/scrape", data=body, headers={"authorization": f"Bearer {key}", "content-type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=timeout + 15) as response:
            return json.load(response)
    except urllib.error.HTTPError as error:
        return json.load(error)


def record_of(answer):
    """(site, data, note): data is None when the answer has no property record."""
    if not answer.get("ok"):
        error = answer.get("error") or {}
        return None, None, f"{error.get('code')}: {error.get('message')}"
    found = answer.get("json") or {}
    if found.get("extractor") not in EXTRACTORS:
        return None, None, f"no property record (extractor {found.get('extractor')})"
    data = found.get("data") or {}
    route = answer.get("route") or {}
    return (data.get("custom_data") or {}).get("site"), data, f"route {route.get('agent') or route.get('browser')}, {route.get('attempts')} attempts, {answer.get('elapsed_ms')} ms"


def absent(data):
    """The fields that each home has, and that this record does not have."""
    names = [name for name in FIELDS if data.get(name) is None and name not in ("address_2", "asking_price", *OWN)]
    return f"null fields: {', '.join(names)}" if names else "no null fields"


def compare(base, key, urls, timeout, pause):
    """Scrape the pages of one home and print the comparison. Returns the number of URLs that gave no record."""
    columns, failed = [], 0
    for index, url in enumerate(urls):
        if index:
            time.sleep(pause)
        try:
            site, data, note = record_of(scrape(base, key, url, timeout))
        except OSError as error:
            sys.exit(f"could not reach the service at {base}: {error}")
        if data is None:
            failed += 1
            print(f"  FAIL  {url}\n        {note}")
        else:
            columns.append((site or "?", data))
            print(f"  ok    {url}\n        {note}, {absent(data)}")
    if not columns:
        return failed
    print("\n  " + "field".ljust(22) + "".join(site.ljust(WIDTH) for site, _ in columns))
    different = []
    for name in FIELDS:
        values = [data.get(name) for _, data in columns]
        mark = " "
        if name not in OWN and len({json.dumps(value) for value in values}) > 1:
            mark = "!"
            different.append(name)
        print(f"{mark} " + name.ljust(22) + "".join(json.dumps(value, ensure_ascii=False)[:WIDTH - 2].ljust(WIDTH) for value in values))
    for name in ("status", "last_sold_date", "last_sold_price", "lot_sqft", "hoa_fee", "mls_id"):
        print("  " + f"custom_data.{name}"[:21].ljust(22) + "".join(json.dumps((data.get("custom_data") or {}).get(name))[:WIDTH - 2].ljust(WIDTH) for _, data in columns))
    print("  " + "original_data".ljust(22) + "".join(", ".join(data.get("original_data") or {})[:WIDTH - 2].ljust(WIDTH) for _, data in columns))
    if len(columns) > 1:
        print(f"\n  the sites disagree on: {', '.join(different)}" if different else "\n  the sites agree on each field that does not depend on the site")
    return failed


def main():
    arguments = sys.argv[1:]
    if not arguments:
        sys.exit(__doc__)
    if arguments[0] == "-f":
        with open(arguments[1]) as file:
            homes = [line.split() for line in file if line.strip() and not line.startswith("#")]
    else:
        homes = [arguments]
    base, key = setting("SCRAPER_URL", "http://127.0.0.1:8080").rstrip("/"), setting("API_KEY")
    timeout, pause = int(setting("LIVE_TIMEOUT", "60")), float(setting("REALTY_PAUSE", "6"))
    failed = total = 0
    for index, urls in enumerate(homes):
        if index:
            time.sleep(pause)
        print(f"home {index + 1} of {len(homes)}")
        failed += compare(base, key, urls, timeout, pause)
        total += len(urls)
        print()
    print(f"{total - failed} of {total} pages gave a property record")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
