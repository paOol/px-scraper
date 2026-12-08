"""One request chain on one route. Ported from sharp-search src/fetch.py (MIT).

A route is a pair: a browser impersonation or one link-preview agent, and a direct connection or
one proxy session. On a direct route, the host of every request is resolved and checked here, and
curl is pinned to the checked IP. A page with scripts but no text is treated as a JavaScript bot
check: the solver runs its scripts offline, and the chain follows the navigation that they start.
"""

import codecs
import re
import time
from dataclasses import dataclass, field
from urllib.parse import urljoin

import certifi
from curl_cffi import CurlOpt, requests
from curl_cffi.const import CurlECode

from . import addresses, blocks, challenge, render
from .errors import ConnectionFailed, DnsError, ForbiddenAddress, HttpError, NotText, ProxyError, ScrapeError, Timeout, TooManyRedirects

# The link previews of Slack and iMessage. Some sites send the full HTML to them.
AGENTS = {
    "slackbot": "Slackbot-LinkExpanding 1.0 (+https://api.slack.com/robots)",
    "imessage": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_11_1) AppleWebKit/601.2.4 (KHTML, like Gecko) Version/9.0.1 Safari/601.2.4 facebookexternalhit/1.1 Facebot Twitterbot/1.0",
}
# curl_cffi maps each name to its newest version of that browser, and sends the matching User-Agent.
BROWSERS = ("safari", "chrome", "firefox")
HTML = ("text/html", "application/xhtml+xml")
REDIRECTS = (301, 302, 303, 307, 308)
# Seconds for one connection or one stall. The deadline of the scrape limits the whole request.
STALL = 20
# curl_cffi prefers the CA file of the system, which can be old: it then rejects sites that browsers accept.
# This bundle is Mozilla's list, at the version in requirements.txt.
CA_BUNDLE = certifi.where()


@dataclass(frozen=True)
class Route:
    browser: str = "safari"
    agent: str | None = None
    proxy: object = None  # a proxy.ProxySession, or None for a direct route
    solve: bool = True
    rendered: bool = False

    def describe(self, challenge=False, attempts=0):
        """The route as responses and logs show it. The proxy is only a label."""
        out = {"browser": self.browser, "agent": self.agent, "proxy": self.proxy.label if self.proxy else None,
               "challenge": challenge, "attempts": attempts}
        if self.rendered:
            out["rendered"] = True
        return out


@dataclass
class Limits:
    deadline: float  # time.monotonic() value for the whole scrape, with all routes
    max_bytes: int
    max_redirects: int
    headers: dict = field(default_factory=dict)  # the caller's accept-language and referer
    cookies: dict = field(default_factory=dict)  # the caller's cookies


@dataclass
class Loaded:
    url: str
    status: int
    kind: str
    charset: str | None
    body: bytes
    truncated: bool


@dataclass
class Page:
    url: str  # the URL that the caller asked for, after redirects. Never the URL of a bot check.
    status: int
    kind: str
    charset: str | None
    body: bytes
    truncated: bool = False
    challenge: bool = False  # the solver answered a bot check on the way to this page
    document: render.Document | None = None  # None for a page that is not HTML
    sparse: bool = False  # the page may be a bot check that answers like a page

    def decoded(self):
        return self.body.decode(self.charset or "utf-8", errors="replace")

    @property
    def text(self):
        return self.document.markdown() if self.document else self.decoded()


def open_session(route, limits, address):
    """A curl session for one route. Cookies and connections stay on it for the whole chain."""
    if route.agent:
        # A plain session with only the user-agent header, without browser impersonation.
        session = requests.Session(headers={"user-agent": AGENTS[route.agent], **limits.headers}, verify=CA_BUNDLE)
    else:
        session = requests.Session(impersonate=route.browser, headers=dict(limits.headers), verify=CA_BUNDLE)
    # A cookie in the jar goes only to its own host. A cookie header would also go to redirect targets.
    host = addresses.normalize(address)[1]
    for name, value in limits.cookies.items():
        session.cookies.set(name, value, domain=host)
    return session


def charset_of(response, body):
    """None leaves the detection to lxml, which assumes Latin-1 when the page doesn't declare one."""
    named = response.charset_encoding
    if named:
        try:
            return codecs.lookup(named).name
        except LookupError:
            pass
    try:
        # Truncating at max_bytes may have split the last character.
        codecs.getincrementaldecoder("utf-8")().decode(body, final=False)
        return "utf-8"
    except UnicodeDecodeError:
        return None


def failure(error, route, limits):
    """The ScrapeError for a curl error."""
    if isinstance(error, ScrapeError):
        return error
    code = getattr(error, "code", 0)
    message = re.sub(r"^Failed to perform, curl: \(\d+\) ", "", str(error).split(". See ")[0])
    if route.proxy:
        message = route.proxy.mask(message)
        lowered = message.lower()
        tunnel = re.search(r"\b(?:response|code) (\d{3})\b", message) if "connect" in lowered or "proxy" in lowered else None
        # The connection to the proxy failed, the proxy asked for auth, or the proxy closed the tunnel.
        if code in (CurlECode.COULDNT_RESOLVE_PROXY, CurlECode.PROXY, CurlECode.COULDNT_CONNECT) or tunnel or "proxy" in lowered:
            status = int(tunnel.group(1)) if tunnel else None
            return ProxyError(f"{route.proxy.label} failed: {message}{route.proxy.explain(status)}", status)
    if code == CurlECode.OPERATION_TIMEDOUT and time.monotonic() >= limits.deadline - 0.05:
        return Timeout("could not load the page: timed out")
    if code == CurlECode.COULDNT_RESOLVE_HOST:
        return DnsError(f"could not load the page: {message}")
    return ConnectionFailed(f"could not load the page: {message}")


def send(session, route, limits, method, address, data=None, headers=None):
    """One request to a checked address, without redirects. Returns (response, address in its fixed form)."""
    address, host, port = addresses.normalize(address)
    # On a proxy route this is only a first filter: the proxy resolves the host again.
    ip = addresses.resolve(host, port)
    left = limits.deadline - time.monotonic()
    if left <= 0:
        raise Timeout("could not load the page: timed out")
    # The timeout argument only limits connecting and stalling, so a slow steady response would never
    # time out. 0 would mean no limit.
    options = {CurlOpt.TIMEOUT_MS: max(1, int(left * 1000))}
    if route.proxy:
        # No pin: the IP from this DNS can be wrong for the proxy's region. A tunnel makes the TLS
        # handshake go from end to end, so the site sees the browser's fingerprint.
        if route.proxy.url.startswith("http"):
            options[CurlOpt.HTTPPROXYTUNNEL] = 1
    else:
        # The pin: curl never does its own DNS lookup.
        options[CurlOpt.RESOLVE] = [addresses.pin_entry(ip, port)]
    session.curl_options = options
    try:
        response = session.request(method, address, data=data, headers=headers, timeout=STALL, allow_redirects=False, stream=True,
                                   proxy=route.proxy.url if route.proxy else None)
    except Exception as error:
        # The curl error is not kept as the cause: its text can hold the proxy URL.
        raise failure(error, route, limits) from None
    reached = getattr(response, "primary_ip", "") or ""
    if not route.proxy and reached and not addresses.same(reached, ip):
        response.close()
        raise ForbiddenAddress(f"{host} did not connect to its checked address")
    return response, address


def locate(session, route, limits, address, accept):
    """Follow redirects from `address` until `accept(url)` is true, and return that URL. None if no redirect leads there."""
    for _ in range(limits.max_redirects + 1):
        response, address = send(session, route, limits, "GET", address)
        response.close()
        location = response.headers.get("location")
        if response.status_code not in REDIRECTS or not location:
            blocks.check_status(response.status_code)
            return None
        address = urljoin(address, location)
        if accept(address):
            return address
    return None


def load(session, route, limits, method, address, data=None, headers=None):
    """Redirects are followed here, not by curl, so that each target is checked."""
    for _ in range(limits.max_redirects + 1):
        response, address = send(session, route, limits, method, address, data, headers)
        location = response.headers.get("location")
        if response.status_code not in REDIRECTS or not location:
            break
        response.close()
        address = urljoin(address, location)
        if response.status_code == 303 or (method == "POST" and response.status_code in (301, 302)):
            method, data, headers = "GET", None, None
    else:
        raise TooManyRedirects("could not load the page: too many redirects")
    try:
        status = response.status_code
        if route.proxy and status == 407:
            raise ProxyError(f"{route.proxy.label} failed: the proxy asks for authentication{route.proxy.explain(status)}", status)
        blocks.check_status(status)
        if status >= 400:
            raise HttpError(f"could not load the page: HTTP {status}", status)
        kind = response.headers.get("content-type", "text/html").split(";")[0].strip().lower()
        if not (kind.startswith("text/") or kind.endswith(("json", "xml", "javascript"))):
            raise NotText(f"not a text page: {kind}")
        body, truncated = bytearray(), False
        for chunk in response.iter_content():
            body += chunk
            if len(body) > limits.max_bytes:
                del body[limits.max_bytes:]
                truncated = True
                break
        body = bytes(body)
        blocks.check_body(status, body)
    except ScrapeError:
        raise
    except Exception as error:
        raise failure(error, route, limits) from None
    finally:
        response.close()
    return Loaded(address, status, kind, charset_of(response, body), body, truncated)


def follow(session, route, limits, method, address, data=None, headers=None):
    """One more request on the session of a page, for a site extractor that loads more data. No bot check is solved here.

    An HTML answer gets a document. So does an HTML fragment, such as Reddit's text/vnd.reddit.partial+html.
    """
    loaded = load(session, route, limits, method, address, data, headers)
    page = Page(loaded.url, loaded.status, loaded.kind, loaded.charset, loaded.body, loaded.truncated)
    if (loaded.kind in HTML or loaded.kind.endswith("+html")) and loaded.body.strip():
        page.document = render.Document(loaded.body, loaded.url, loaded.charset)
    return page


def fetch_in(session, route, limits, address):
    """Load a page on one route, through at most ROUNDS bot checks."""
    request = ("GET", address, None, None)
    shown, solved = None, False
    for sent_on in range(challenge.ROUNDS + 1):
        loaded = load(session, route, limits, *request)
        page = Page(shown or loaded.url, loaded.status, loaded.kind, loaded.charset, loaded.body, loaded.truncated, solved)
        if loaded.kind not in HTML or not loaded.body.strip():
            return page
        page.document = render.Document(loaded.body, loaded.url, loaded.charset)
        text = page.document.markdown()
        scripted = b"<script" in loaded.body.lower()
        if text or sent_on == challenge.ROUNDS or not scripted or not route.solve or loaded.status != 200:
            break
        request = challenge.navigation(session, loaded.url, page.decoded())
        if request is None:
            break
        solved = True
        # Report the requested URL, not the bot check's.
        shown = shown or loaded.url
    page.sparse = scripted and len(text) < blocks.SPARSE and page.document.link_count() < blocks.SPARSE_LINKS
    return page
