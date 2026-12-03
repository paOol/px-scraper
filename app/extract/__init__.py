"""URL -> extractor.

A site extractor is a module with these functions:

- match(url) -> bool
- plan(url) -> list of URLs to fetch, in order
- extract(page) -> dict, or None when the page has no data. The route then fails softly.
- markdown(data) and text(data): the output for the `markdown` and `text` formats
- canonical(data) -> the URL to report
- optional: metadata(data) -> values that replace the page's metadata
- optional: incomplete(data) -> a warning when the data lacks its main fields, else None. The scrape
  then tries the next routes, and gives this data only if no route gives complete data.
- optional: indirect(url) and direct(url), for a URL whose redirect gives the real target
"""

from ..errors import InvalidRequest
from . import amazon, reddit, zillow

SITES = {"reddit": reddit, "amazon": amazon, "zillow": zillow}
NAMES = ("auto", "generic", "none", *SITES)


def pick(name, url):
    """The site extractor for a request, or None for the generic extractor and for no extractor."""
    if name == "auto":
        return next((site for site in SITES.values() if site.match(url)), None)
    if name in SITES:
        if not SITES[name].match(url):
            raise InvalidRequest(f"the {name} extractor does not match this URL")
        return SITES[name]
    return None
