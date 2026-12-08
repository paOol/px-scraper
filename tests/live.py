"""Live acceptance test on the six targets (make live). Needs the network and a running container.

Set these variables to pages that exist on the day of the test, because listings expire. A site
without its variable is skipped:

  LIVE_REDDIT_URL    a Reddit thread
  LIVE_ZILLOW_URL    a Zillow listing
  LIVE_AMAZON_URL    an Amazon product
  LIVE_REDFIN_URL    a Redfin home page
  LIVE_REALTOR_URL   a Realtor.com home page
  LIVE_HOMES_URL     a Homes.com property page

The test runs once with proxy=off and once with proxy=on. A site passes if one of the two runs
gives the fields below. The test prints the route of each pass.

It reads API_KEY from the environment, or from .env. SCRAPER_URL is the address of the service
(default http://127.0.0.1:8080). The test uses only the standard library.
"""

import json
import os
import sys
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def setting(name, default=""):
    """A variable from the environment, else from .env."""
    if os.environ.get(name):
        return os.environ[name]
    try:
        with open(os.path.join(ROOT, ".env")) as file:
            for line in file:
                key, _, value = line.strip().partition("=")
                if key == name and value:
                    return value
    except OSError:
        pass
    return default


def reddit(data):
    return [name for name, found in [("title", data.get("title")), ("author", data.get("author")), ("comments", data.get("comments"))] if not found]


def zillow(data):
    address = data.get("address") or {}
    return [name for name, found in [("zpid", data.get("zpid")), ("price or status", data.get("price") or data.get("status")),
                                     ("address.street", address.get("street")), ("bedrooms", data.get("bedrooms") is not None)] if not found]


def amazon(data):
    price = data.get("price") or {}
    return [name for name, found in [("asin", data.get("asin")), ("title", data.get("title")),
                                     ("price.display or availability", price.get("display") or data.get("availability"))] if not found]


def home(data):
    """The property record of Redfin, Realtor.com, and Homes.com: the address, and a status that is true or false."""
    return [name for name, found in [("address", data.get("address")), ("city", data.get("city")), ("state", data.get("state")), ("zipcode", data.get("zipcode")),
                                     ("listing_status", data.get("listing_status") is not None), ("property_type", data.get("property_type"))] if not found]


def home_summary(data):
    place = " ".join(part for part in (data.get("address"), data.get("address_2")) if part)
    price = data.get("asking_price") if data.get("listing_status") else data.get("property_value")
    return (f"{place}, {data.get('city')}, {data.get('state')} {data.get('zipcode')}, {(data.get('custom_data') or {}).get('status')}, {data.get('property_type')}, "
            f"{data.get('bed')} bd, {data.get('bath')} ba, {data.get('sqft')} sqft, {'asking' if data.get('listing_status') else 'value'} {price}")


TARGETS = [
    ("reddit", "LIVE_REDDIT_URL", "reddit_thread", reddit, lambda data: f"{data.get('title')!r} by u/{data.get('author')}, {len(data.get('comments') or [])} top comments"),
    ("zillow", "LIVE_ZILLOW_URL", "zillow_listing", zillow, lambda data: f"{(data.get('address') or {}).get('street')}, {data.get('status')}, price {data.get('price')}, {data.get('bedrooms')} bd"),
    ("amazon", "LIVE_AMAZON_URL", "amazon_product", amazon, lambda data: f"{(data.get('title') or '')[:60]!r}, {(data.get('price') or {}).get('display') or data.get('availability')}"),
    ("redfin", "LIVE_REDFIN_URL", "redfin_property", home, home_summary),
    ("realtor", "LIVE_REALTOR_URL", "realtor_property", home, home_summary),
    ("homes", "LIVE_HOMES_URL", "homes_property", home, home_summary),
]


def scrape(base, key, url, proxy, timeout):
    body = json.dumps({"url": url, "formats": ["json"], "proxy": proxy, "timeout": timeout}).encode()
    request = urllib.request.Request(base + "/v1/scrape", data=body, headers={"authorization": f"Bearer {key}", "content-type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=timeout + 15) as response:
            return json.load(response)
    except urllib.error.HTTPError as error:
        return json.load(error)


def main():
    base, key = setting("SCRAPER_URL", "http://127.0.0.1:8080").rstrip("/"), setting("API_KEY")
    timeout = int(setting("LIVE_TIMEOUT", "60"))
    passed, tested = set(), set()
    for proxy in ("off", "on"):
        print(f"proxy={proxy}")
        for name, variable, extractor, missing, summary in TARGETS:
            url = setting(variable)
            if not url:
                print(f"  skip  {name}: {variable} is not set")
                continue
            tested.add(name)
            try:
                answer = scrape(base, key, url, proxy, timeout)
            except OSError as error:
                sys.exit(f"could not reach the service at {base}: {error}")
            if not answer.get("ok"):
                error = answer.get("error") or {}
                if proxy == "on" and "the server has no proxies" in (error.get("message") or ""):
                    print(f"  skip  {name}: the server has no proxies (no ProxyEmpire login, and PROXY_URLS is empty)")
                else:
                    print(f"  FAIL  {name}: {error.get('code')}: {error.get('message')} (route {json.dumps(answer.get('route'))})")
                continue
            found = answer.get("json") or {}
            data = found.get("data") or {}
            absent = missing(data) if found.get("extractor") == extractor else [f"data from the {extractor} extractor (got {found.get('extractor')})"]
            if absent:
                print(f"  FAIL  {name}: missing {', '.join(absent)} (route {json.dumps(answer['route'])}, warnings {answer.get('warnings')})")
                continue
            passed.add(name)
            print(f"  ok    {name}: {summary(data)}")
            print(f"        route {json.dumps(answer['route'])}, {answer['elapsed_ms']} ms")
    print(f"{len(passed)} of {len(tested)} sites passed" + (f": {', '.join(sorted(passed))}" if passed else ""))
    sys.exit(0 if tested and passed == tested else 1)


if __name__ == "__main__":
    main()
