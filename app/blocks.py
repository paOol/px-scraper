"""Block detection: is this response a bot check or a refusal, and not the page?

The status rule and the first two markers are from sharp-search src/fetch.py (MIT). The other markers
are trusted only on a page with little text, because a normal page can quote the same words. For
example, a Reddit thread about blocks can contain Reddit's block message.
"""

import re

import lxml.html

from .errors import Blocked

# 202 and 405 are AWS WAF's challenge and CAPTCHA. Amazon answers a bot with 503.
REFUSALS = {202, 401, 403, 405, 429, 503}

# A page with scripts, less text and fewer links than this may be a bot check that answers like a
# page. Short pages and JavaScript apps look the same.
SPARSE = 1000
SPARSE_LINKS = 10

# Markers that only a bot check has. They are trusted on a page of any size.
SURE = (
    ("Anubis", b'id="anubis_version"'),
    ("Akamai", b'id="sec-if-cpt-container"'),
    # Amazon's "continue shopping" page at /checkpoint/continue. It has the menus of the site, so it is not a short page.
    ("Amazon", b'id="tmms-challenge"'),
)
# Markers that a normal page can also contain. They are trusted only when the page has little text.
LIKELY = (
    ("PerimeterX", b"px-captcha"),
    ("DataDome", b"captcha-delivery.com"),
    ("Amazon", b"/errors/validateCaptcha"),
    ("Amazon", b"api-services-support@amazon.com"),
    ("Reddit", b"You've been blocked by network security"),
)
# Titles of bot checks.
TITLES = (
    ("PerimeterX", "access to this page has been denied"),
    ("Cloudflare", "just a moment..."),
)
TITLE = re.compile(rb"<title[^>]*>(.*?)</title>", re.IGNORECASE | re.DOTALL)


def refused(status):
    return status in REFUSALS


def check_status(status):
    if refused(status):
        raise Blocked(f"could not load the page: HTTP {status}", status)


def short(body):
    """True if the page has less text than a normal page."""
    try:
        document = lxml.html.fromstring(body)
    except Exception:
        return True
    for node in document.xpath("//script|//style|//noscript|//head"):
        if node.getparent() is not None:
            node.getparent().remove(node)
    # lxml parses content after </html> as more root elements.
    roots = [root for root in (document, *document.itersiblings()) if isinstance(root.tag, str) and root.tag not in ("script", "style", "noscript")]
    return len(" ".join(" ".join(root.text_content() for root in roots).split())) < SPARSE


def marker(body):
    """The name of the bot-check system that wrote this page, or None."""
    for system, mark in SURE:
        if mark in body:
            return system
    found = next((system for system, mark in LIKELY if mark in body), None)
    if not found:
        title = TITLE.search(body[:65536])
        text = b" ".join(title.group(1).split()).decode("utf-8", errors="replace").lower() if title else ""
        found = next((system for system, mark in TITLES if text.startswith(mark)), None)
    return found if found and short(body) else None


def check_body(status, body):
    system = marker(body)
    if system:
        raise Blocked(f"could not load the page: blocked by a bot check ({system})", status)
