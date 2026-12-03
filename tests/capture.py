"""Saves a live page as a fixture for tests/test_extract.py.

Usage, from the project directory:  python -m tests.capture <url> <name> [safari|chrome|firefox|slackbot|imessage]

The last argument is the route: a browser impersonation (the default is safari), or a link-preview agent.

It writes two files in tests/fixtures/:

- <name>.body, or <name>.body.gz for a large page: the body as the site sent it.
- <name>.json: the URL, the status, and the content type.

A block page is saved too, because the tests need one for each site. The request has no cookies and
no login, and the file keeps no cookies. Do not commit a page from a logged-in session.

A page can hold data about your network. An Amazon page has the delivery city and the ZIP code in
more than one place. Replace them in the saved body before a commit.
"""

import gzip
import json
import os
import sys
import time
from urllib.parse import urljoin

from app import fetch
from app.config import settings

FIXTURES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures")
LARGE = 100_000  # bytes: a larger body is saved with gzip


def capture(url, name, kind="safari"):
    agent = kind if kind in fetch.AGENTS else None
    route = fetch.Route(browser="safari" if agent else kind, agent=agent, solve=False)
    limits = fetch.Limits(time.monotonic() + settings.default_timeout, settings.max_bytes, settings.max_redirects)
    with fetch.open_session(route, limits, url) as session:
        address = url
        for _ in range(limits.max_redirects + 1):
            response, address = fetch.send(session, route, limits, "GET", address)
            location = response.headers.get("location")
            if response.status_code not in fetch.REDIRECTS or not location:
                break
            response.close()
            address = urljoin(address, location)
        body = bytearray()
        for chunk in response.iter_content():
            body += chunk
            if len(body) > limits.max_bytes:
                break
        response.close()
    body = bytes(body[:limits.max_bytes])
    kind = response.headers.get("content-type", "text/html").split(";")[0].strip().lower()
    about = {"requested_url": url, "url": address, "status": response.status_code, "content_type": kind,
             "charset": fetch.charset_of(response, body), "captured": time.strftime("%Y-%m-%d", time.gmtime()), "agent" if agent else "browser": kind}
    os.makedirs(FIXTURES, exist_ok=True)
    path = os.path.join(FIXTURES, name + ".body")
    for old in (path, path + ".gz"):
        if os.path.exists(old):
            os.remove(old)
    if len(body) > LARGE:
        with open(path + ".gz", "wb") as file:
            # No time in the file, so that the same page gives the same bytes.
            file.write(gzip.compress(body, mtime=0))
    else:
        with open(path, "wb") as file:
            file.write(body)
    with open(os.path.join(FIXTURES, name + ".json"), "w") as file:
        json.dump(about, file, indent=1)
        file.write("\n")
    return about, len(body)


def load(name):
    """A saved page as a fetch.Page, as the service sees it after a fetch."""
    from app import render

    with open(os.path.join(FIXTURES, name + ".json")) as file:
        about = json.load(file)
    path = os.path.join(FIXTURES, name + ".body")
    if os.path.exists(path + ".gz"):
        with gzip.open(path + ".gz", "rb") as file:
            body = file.read()
    else:
        with open(path, "rb") as file:
            body = file.read()
    page = fetch.Page(about["url"], about["status"], about["content_type"], about.get("charset"), body)
    # An HTML fragment has a document too, as in fetch.follow.
    if (page.kind in fetch.HTML or page.kind.endswith("+html")) and body.strip():
        page.document = render.Document(body, page.url, page.charset)
    return page


if __name__ == "__main__":
    if len(sys.argv) not in (3, 4):
        sys.exit(__doc__)
    about, size = capture(*sys.argv[1:])
    print(f"{about['status']} {about['content_type']} {size} bytes from {about['url']}")
