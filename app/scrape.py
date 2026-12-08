"""The scrape: the route plan, the extractor choice, and the response.

Google Maps uses one JavaScript browser session. For other URLs, scrape() tries HTTP routes
in order until one gives a usable page or the deadline passes:

1. Direct, browser impersonation, solver on.
2. Direct, each link-preview agent (only with fallbacks).
3. A proxy session, browser impersonation, solver on.
4. The same proxy session, each link-preview agent (only with fallbacks).
5. Steps 3 and 4 again with a new proxy session, up to PROXY_RETRIES sessions in total.

A route fails when the page is blocked, or when the site extractor finds no data. Data that the
site extractor calls incomplete (an Amazon product without a price) does not end the scrape, because
a later route can give more. If no route gives a clear success, the answer is the best page that
was not blocked: the incomplete data with the most fields, else the longest page.

After a clear success, a site extractor can send more requests on the same route to load more data
(max_comment_requests, for a Reddit thread). See Followups.
"""

import logging
import re
import time
import uuid
from dataclasses import dataclass, field, replace
from urllib.parse import urlencode, urlsplit

from . import addresses, challenge, extract, fetch, maps_browser, proxy, render
from .config import settings
from .errors import Blocked, ConnectionFailed, ForbiddenAddress, HttpError, InvalidRequest, ProxyError, ScrapeError, Timeout
from .extract import generic, google_maps

log = logging.getLogger("scraper")

FORMATS = ("markdown", "text", "html", "clean_html", "json", "links", "images")
# Other request headers break the browser fingerprint.
HEADERS = ("accept-language", "cookie", "referer")
PROXY_OPTIONS = ("auto", "off", "on")
PROXY_MODES = {"off": "off", "auto": "auto", "always": "on"}
PAGE_FORMATS = ("html", "clean_html", "links", "images")


@dataclass
class Options:
    """The options of POST /v1/scrape. None means the server default."""

    url: str
    formats: list = field(default_factory=lambda: ["markdown"])
    only_main_content: bool = True
    extractor: str = "auto"
    browser: str = "safari"
    proxy: str | None = None
    proxy_country: str | None = None
    fallbacks: bool | None = None
    solve_challenges: bool = True
    timeout: float | None = None
    max_bytes: int | None = None
    headers: dict = field(default_factory=dict)
    embedded_data: bool = False
    max_comment_requests: int = 0


def one_of(name, value, allowed):
    if value not in allowed:
        raise InvalidRequest(f"{name} must be one of {', '.join(allowed)}")
    return value


def checked(options):
    """A copy of the options with the defaults filled in. Raises InvalidRequest or InvalidUrl."""
    addresses.normalize(options.url)
    formats = list(dict.fromkeys(options.formats or []))
    if not formats or not isinstance(options.formats, (list, tuple)):
        raise InvalidRequest(f"formats must be a list with one or more of {', '.join(FORMATS)}")
    for name in formats:
        one_of("each format", name, FORMATS)
    one_of("extractor", options.extractor, extract.NAMES)
    one_of("browser", options.browser, fetch.BROWSERS)
    mode = one_of("proxy", options.proxy or PROXY_MODES[settings.proxy_mode], PROXY_OPTIONS)
    country = proxy.country(options.proxy_country)
    pool = proxy.pool()
    if mode == "on" and not pool:
        raise InvalidRequest("proxy=on, but the server has no proxies (no ProxyEmpire login, and PROXY_URLS is empty)")
    if country or mode == "on":
        # Raises if the country has no entry.
        if not pool.usable(country):
            raise InvalidRequest("every proxy entry has {country}: set proxy_country")
    timeout = settings.default_timeout if options.timeout is None else options.timeout
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not 1 <= timeout <= settings.max_timeout:
        raise InvalidRequest(f"timeout must be from 1 to {settings.max_timeout:g} seconds")
    max_bytes = settings.max_bytes if options.max_bytes is None else options.max_bytes
    if isinstance(max_bytes, bool) or not isinstance(max_bytes, int) or not 1024 <= max_bytes <= settings.max_bytes:
        raise InvalidRequest(f"max_bytes must be from 1024 to {settings.max_bytes}")
    more = options.max_comment_requests
    if isinstance(more, bool) or not isinstance(more, int) or not 0 <= more <= settings.max_comment_requests:
        raise InvalidRequest(f"max_comment_requests must be from 0 to {settings.max_comment_requests}")
    if not isinstance(options.headers, dict):
        raise InvalidRequest("headers must be an object")
    headers = {}
    for name, value in options.headers.items():
        if not isinstance(name, str) or name.lower() not in HEADERS:
            raise InvalidRequest(f"header {str(name)[:40]!r} is not allowed. Allowed headers: {', '.join(HEADERS)}")
        if not isinstance(value, str) or len(value) > 8192 or re.search(r"[\x00-\x1f\x7f]", value):
            raise InvalidRequest(f"the value of header {name.lower()} is not valid")
        headers[name.lower()] = value
    return replace(options, formats=formats, proxy=mode, proxy_country=country, timeout=timeout, max_bytes=max_bytes, headers=headers,
                   fallbacks=settings.fallbacks if options.fallbacks is None else bool(options.fallbacks))


class Run:
    """The state of one scrape."""

    def __init__(self):
        self.started = time.monotonic()
        self.attempts = 0
        self.route = None  # the last route that was tried
        self.failures = []  # (route, error) of each failed attempt
        self.best = None  # (page, route, data): the best page that was not blocked and was not a clear success
        self.resolved = None  # the target of a share link
        self.dead = set()  # proxy sessions that failed at the proxy
        self.timed_out = False
        self.bytes = 0  # the size of the page in the response

    def elapsed_ms(self):
        return int((time.monotonic() - self.started) * 1000)


def routes(options):
    agents = list(fetch.AGENTS) if options.fallbacks else []

    def through(session):
        yield fetch.Route(options.browser, None, session, options.solve_challenges)
        for agent in agents:
            yield fetch.Route(options.browser, agent, session, options.solve_challenges)

    if options.proxy != "on":
        yield from through(None)
    pool = proxy.pool()
    if options.proxy != "off" and pool and pool.usable(options.proxy_country):
        for _ in range(settings.proxy_retries):
            # One session for the browser and the agents: one exit IP for the whole route.
            yield from through(pool.session(options.proxy_country))


def place(address):
    """A URL as the log shows it: without the query string, because it can hold tokens."""
    parts = urlsplit(address)
    return {"host": parts.hostname, "path": parts.path or "/"}


def fail(run, route, error, target, last):
    """Record a failed attempt. Raise the error if no other route can change the result."""
    run.failures.append((route, error))
    log.debug({"event": "attempt", "attempt": run.attempts, "route": route.describe(), **place(target), "error": error.code, "message": error.message})
    if isinstance(error, Timeout):
        raise error
    # A sticky session keeps its exit IP for the next scrapes. After a failure at the proxy, or a block
    # of the browser, the next scrape must get a new one.
    if route.proxy and (isinstance(error, ProxyError) or (isinstance(error, Blocked) and not route.agent)):
        proxy.pool().retire(route.proxy)
    if isinstance(error, ProxyError):
        run.dead.add(route.proxy)
        return
    # A link-preview agent can get an answer that says nothing about the page, so its errors end only its own route.
    if route.agent or isinstance(error, (Blocked, ConnectionFailed)):
        return
    # An endpoint from an extractor's plan can fail while the page itself is there.
    if isinstance(error, HttpError) and not last:
        return
    raise error


def targets_for(session, route, limits, url, site, run):
    """The URLs to fetch on one route, in order."""
    if site is None:
        return [url]
    if getattr(site, "indirect", None) and site.indirect(url):
        if run.resolved is None:
            run.attempts += 1
            run.resolved = fetch.locate(session, route, limits, url, site.direct)
        if run.resolved is None:
            return [url]
        url = run.resolved
    return site.plan(url)


def data_of(site, page):
    try:
        return site.extract(page)
    except Exception as error:
        # A change in the site's markup must not fail the whole scrape.
        log.warning({"event": "extractor_error", "extractor": site.NAME, "error": type(error).__name__})
        return None


def gap_of(site, data):
    """The warning of the site extractor for data without its main fields, or None."""
    return site.incomplete(data) if data is not None and hasattr(site, "incomplete") else None


def fields(data):
    """How many fields of an extractor's data have a value."""
    return sum(value not in (None, "", [], {}) for value in data.values())


class Followups:
    """The requests that a site extractor sends after its page, to load more data.

    They use the session, the route, and the deadline of the page, and each one counts as an attempt.
    Their addresses come from the page, so they go only to the site of the page.
    """

    def __init__(self, session, route, limits, run, home):
        self.session, self.route, self.limits, self.run, self.home = session, route, limits, run, home

    def cookie(self, name):
        """The value of a cookie that the site of the page set on this session, or None."""
        host = urlsplit(self.home).hostname or ""
        for cookie in self.session.cookies.jar:
            domain = (cookie.domain or "").lstrip(".")
            if cookie.name == name and (host == domain or host.endswith("." + domain)):
                return cookie.value
        return None

    def load(self, method, address, form=None, headers=None):
        """One request, with `form` as its form fields. Returns a fetch.Page. Raises a ScrapeError."""
        if challenge.origin(address) != challenge.origin(self.home):
            raise ForbiddenAddress("a follow-up request must go to the site of the page")
        self.run.attempts += 1
        try:
            page = fetch.follow(self.session, self.route, self.limits, method, address, urlencode(form) if form else None, headers)
        except ScrapeError as error:
            log.debug({"event": "attempt", "attempt": self.run.attempts, "route": self.route.describe(), **place(address), "error": error.code, "message": error.message})
            raise
        log.debug({"event": "attempt", "attempt": self.run.attempts, "route": self.route.describe(), **place(address), "status": page.status, "bytes": len(page.body)})
        return page


def more_of(site, page, data, client, limit):
    """Let the site extractor load more data into `data`, with at most `limit` requests. Returns its warnings."""
    try:
        note = site.expand(page, data, client, limit)
    except Exception as error:
        # As in data_of: a change in the site's markup must not fail the whole scrape.
        log.warning({"event": "extractor_error", "extractor": site.NAME, "error": type(error).__name__})
        note = f"the {site.NAME} extractor failed while it loaded more data: the output has the data from before the failure"
    return [note] if note else []


def on_route(session, route, limits, url, site, options, run):
    """Try each target of the plan on one route. Returns the response for a clear success, else None."""
    try:
        targets = targets_for(session, route, limits, url, site, run)
    except ScrapeError as error:
        fail(run, route, error, url, True)
        return None
    for index, target in enumerate(targets):
        run.attempts += 1
        try:
            page = fetch.fetch_in(session, route, limits, target)
        except ScrapeError as error:
            fail(run, route, error, target, index == len(targets) - 1)
            if isinstance(error, ProxyError):
                return None
            continue
        data = data_of(site, page) if site else None
        length = len(page.text)
        longest = len(run.best[0].text) if run.best else 0
        held = run.best[2] if run.best else None
        if site:
            clear = data is not None and gap_of(site, data) is None
        elif route.agent:
            # Some sites answer these agents with an empty page.
            clear = length > longest
        else:
            clear = not page.sparse
        log.debug({"event": "attempt", "attempt": run.attempts, "route": route.describe(page.challenge), **place(target), "status": page.status,
                   "bytes": len(page.body), "clear": clear})
        if clear:
            notes = []
            if data is not None and options.max_comment_requests and hasattr(site, "expand"):
                notes = more_of(site, page, data, Followups(session, route, limits, run, page.url), options.max_comment_requests)
            return respond(options, run, limits, page, route, site, data, notes)
        if data is not None:
            # Incomplete data is better than a page without data. Between two, the one with more fields is kept.
            better = held is None or fields(data) > fields(held)
        else:
            # A page from a link-preview agent is kept only if it has more text. A browser page is kept also when it is empty.
            better = held is None and (length > longest or (run.best is None and not route.agent))
        if better:
            run.best = (page, route, data)
    return None


def verdict(run):
    """The error for a scrape in which no route gave a page."""
    at_proxy = [error for route, error in run.failures if route.proxy]
    direct = [error for route, error in run.failures if not route.proxy]
    if at_proxy and all(isinstance(error, ProxyError) for error in at_proxy):
        last = at_proxy[-1]
        return ProxyError(last.message + (f". The direct route also failed: {direct[0].message}" if direct else ""), last.status_code)
    blocked = next((error for _, error in run.failures if isinstance(error, Blocked)), None)
    if blocked:
        return blocked
    if run.timed_out:
        return Timeout("could not load the page: timed out")
    if run.failures:
        return run.failures[0][1]
    return ConnectionFailed("could not load the page: no route was tried")


def respond(options, run, limits, page, route, site, data, notes=()):
    """The success response. `notes` are warnings from the requests of the site extractor for more data."""
    run.bytes = len(page.body)
    document = page.document
    main = options.only_main_content
    warnings = []
    if page.truncated:
        warnings.append(f"truncated at {limits.max_bytes} bytes")
    metadata = document.metadata() if document else render.empty_metadata()
    url = page.url
    if data is not None:
        if hasattr(site, "metadata"):
            metadata.update({name: value for name, value in site.metadata(data).items() if value is not None})
        url = site.canonical(data) or url
        gap = gap_of(site, data)
        if gap:
            warnings.append(gap)
        warnings.extend(notes)
    else:
        if site is not None:
            warnings.append(f"the {site.NAME} extractor found no data on this page: the output is from the generic extractor")
        if page.sparse:
            warnings.append("the page has little text: it can be a bot check, or a page that needs JavaScript")
    out = {
        "ok": True,
        "url": url,
        "requested_url": options.url,
        "status_code": page.status,
        "content_type": page.kind,
        "elapsed_ms": run.elapsed_ms(),
        "route": route.describe(page.challenge, run.attempts),
        "metadata": metadata,
    }
    for name in options.formats:
        if name in ("markdown", "text"):
            if data is not None:
                out[name] = site.markdown(data) if name == "markdown" else site.text(data)
            elif document is not None:
                out[name] = document.markdown(main) if name == "markdown" else document.text(main)
            else:
                out[name] = page.decoded()
        elif name == "html":
            # The body of the main document. An extractor that read JSON has no page to give.
            out[name] = page.decoded() if document is not None or data is None else None
        elif name == "clean_html":
            out[name] = document.clean_html(main) if document is not None else None
        elif name == "links":
            out[name] = document.links() if document is not None else []
        elif name == "images":
            out[name] = document.images() if document is not None else []
        elif name == "json":
            if data is not None:
                out[name] = {"extractor": site.NAME, "data": data}
            elif options.extractor == "none":
                out[name] = None
                warnings.append("json is null: extractor=none turns off the json format")
            else:
                out[name] = {"extractor": generic.NAME, "data": generic.extract(page, options.embedded_data)}
    if document is None:
        absent = [name for name in options.formats if name in PAGE_FORMATS and (data is not None or name != "html")]
        if absent and data is not None:
            warnings.append(f"{', '.join(absent)}: no content, because the {site.NAME} extractor read JSON and not a page. Use extractor=none to get the page HTML")
        elif absent:
            warnings.append(f"{', '.join(absent)}: no content, because the page is not HTML")
    out["warnings"] = warnings
    return out


def run_routes(options, run):
    url = addresses.normalize(options.url)[0]
    site = extract.pick(options.extractor, url)
    cookies = {}
    for pair in options.headers.get("cookie", "").split(";"):
        name, _, value = pair.strip().partition("=")
        if name:
            cookies[name] = value
    headers = {name: value for name, value in options.headers.items() if name != "cookie"}
    limits = fetch.Limits(run.started + options.timeout, options.max_bytes, settings.max_redirects, headers, cookies)
    if google_maps.match(url):
        upstream = proxy.pool().session(options.proxy_country) if options.proxy == "on" else None
        run.route = fetch.Route("firefox", proxy=upstream, solve=False, rendered=True)
        run.attempts = 1
        fragment = urlsplit(options.url.strip()).fragment
        page = maps_browser.load(url + ("#" + fragment if fragment else ""), limits, upstream)
        details = google_maps.place_details(page) if site is google_maps else None
        data = google_maps.record(page.url, details[1]) if details else None
        out = respond(options, run, limits, page, run.route, site, data)
        if details:
            name, display = details
            out["metadata"]["place_name"] = name
            if "text" in out:
                out["text"] = f"{name}\n{display}"
            if "markdown" in out:
                out["markdown"] = f"# {name}\n\n{display}"
        return out
    for route in routes(options):
        if route.proxy in run.dead:
            continue
        # A link-preview agent gave incomplete data. The other agents get such a page too: only a browser route can give more.
        if route.agent and run.best and run.best[2] is not None and run.best[1].agent:
            continue
        if time.monotonic() >= limits.deadline:
            run.timed_out = True
            break
        run.route = route
        session = fetch.open_session(route, limits, url)
        try:
            out = on_route(session, route, limits, url, site, options, run)
        except Timeout:
            run.timed_out = True
            break
        finally:
            session.close()
        if out is not None:
            return out
    if run.best:
        page, route, data = run.best
        return respond(options, run, limits, page, route, site, data)
    raise verdict(run)


def scrape(options, request_id=None):
    """Scrape one URL. Returns the success response. Raises a ScrapeError that has the route."""
    run = Run()
    record = {"event": "scrape", "request_id": request_id or uuid.uuid4().hex[:16], "host": None, "path": None, "status": None, "error": None,
              "route": None, "attempts": 0, "elapsed_ms": 0, "bytes": 0, "warnings": []}
    try:
        try:
            record.update(place(options.url))
        except (ValueError, AttributeError, TypeError):
            pass
        options = checked(options)
        out = run_routes(options, run)
        record.update(status=out["status_code"], route=out["route"], warnings=out["warnings"], bytes=run.bytes)
        return out
    except ScrapeError as error:
        error.route = run.route.describe(False, run.attempts) if run.route else None
        error.attempts = run.attempts
        record.update(status=error.status_code, error=error.code, route=error.route)
        raise
    except Exception:
        record.update(error="internal_error")
        raise
    finally:
        record.update(attempts=run.attempts, elapsed_ms=run.elapsed_ms())
        log.info(record)
