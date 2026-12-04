"""Render public Google Maps pages in a fresh JavaScript browser."""

import asyncio
import os
import ssl
import tempfile
import threading
import time
from urllib.parse import unquote, urljoin, urlsplit

from playwright.async_api import Error as BrowserError, TimeoutError as BrowserTimeout, async_playwright
from python_socks import ProxyType
from python_socks.async_.asyncio.v2 import Proxy

from . import addresses, blocks, fetch, render
from .errors import Blocked, ConnectionFailed, ForbiddenAddress, HttpError, ProxyError, ScrapeError, Timeout, TooManyRedirects
from .extract import google_maps

ASSET_DOMAINS = ("gstatic.com", "googleapis.com", "googleusercontent.com", "ggpht.com")
_slot = threading.BoundedSemaphore(1)  # A browser shares the container's memory budget with ordinary scrapes.


def allowed_host(host):
    return (google_maps.google_host(host) is not None or host in ("goo.gl", "maps.app.goo.gl")
            or any(host == domain or host.endswith("." + domain) for domain in ASSET_DOMAINS))


async def copy_stream(reader, writer):
    try:
        while data := await reader.read(65536):
            writer.write(data)
            await writer.drain()
    finally:
        writer.close()


class MapsNetwork:
    """HTTPS CONNECT for this one browser. Every socket goes to a checked, pinned public IP."""

    def __init__(self, session):
        self.errors = {}
        self.upstream = None
        if session:
            parts = urlsplit(session.url)
            socks = parts.scheme.startswith("socks")
            self.upstream = Proxy(ProxyType.SOCKS5 if socks else ProxyType.HTTP, parts.hostname,
                                  parts.port or {"http": 80, "https": 443}.get(parts.scheme, 1080),
                                  unquote(parts.username or ""), unquote(parts.password or ""),
                                  proxy_ssl=ssl.create_default_context() if parts.scheme == "https" else None)

    async def connect(self, host):
        if not allowed_host(host):
            raise ForbiddenAddress("the browser can only load Google Maps and its assets")
        ip = await asyncio.to_thread(addresses.resolve, host, 443)
        if self.upstream is None:
            return await asyncio.open_connection(ip, 443)
        try:
            stream = await self.upstream.connect(ip, 443)
        except Exception:
            raise ProxyError("the configured proxy could not connect to Google Maps") from None
        return stream.reader, stream.writer

    async def serve(self, client, reply):
        remote = None
        try:
            header = await asyncio.wait_for(client.readuntil(b"\r\n\r\n"), timeout=5)
            method, authority, _ = header.split(b"\r\n", 1)[0].decode("ascii").split()
            host, _, port = authority.lower().rpartition(":")
            if method != "CONNECT" or port != "443":
                reply.write(b"HTTP/1.1 403 Forbidden\r\n\r\n")
                return
            try:
                reader, remote = await self.connect(host)
            except ScrapeError as error:
                self.errors[host] = error
                reply.write(b"HTTP/1.1 403 Forbidden\r\n\r\n")
                return
            reply.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
            await asyncio.gather(copy_stream(client, remote), copy_stream(reader, reply))
        except (OSError, ValueError, asyncio.IncompleteReadError, asyncio.LimitOverrunError):
            pass  # Includes sockets that the browser closes when a scrape finishes.
        finally:
            if remote:
                remote.close()
            reply.close()


# Maps continually loads tiles, so network idle cannot tell us when the result is ready.
ADDRESS_ROW = '[data-item-id="address"], [data-tooltip="Copy address"], [aria-label="Address"], [aria-label^="Address:"]'
READY = r"""() => {
    const text = document.body?.innerText || '';
    if (document.querySelector('#captcha-form') || [...document.querySelectorAll('.g-recaptcha')].some(e => e.getClientRects().length)
        || /unusual traffic from your computer network/i.test(text))
        return 'blocked';
    if (/before you continue to google/i.test(document.title)) return 'consent';
    const heading = [...document.querySelectorAll('h1')].some(h => h.getClientRects().length && h.innerText.trim() && h.innerText.trim() !== 'Google Maps');
    const feed = [...document.querySelectorAll('[role="feed"]')].find(e => e.getClientRects().length);
    const map = document.querySelector('[role="application"], #scene, #directions-searchbox-0');
    if (feed?.querySelector('a[href*="/maps/place/"]') || /no results|couldn.t find|can.t find/i.test(text)) return 'ready';
    if (heading && !feed) return 'place';
    const params = new URLSearchParams(location.search);
    if (map && !/\/(search|place)(\/|$)/.test(location.pathname) && !params.has('q') && !params.has('query') && text.trim())
        return 'ready';
    return false;
}"""


def check_navigation(url):
    parts = urlsplit(url)
    if parts.path.startswith("/sorry/"):
        raise Blocked("Google Maps returned a verification page")
    if google_maps.google_host(parts.hostname or "") == "consent":
        raise Blocked("Google Maps requires consent")
    if not google_maps.match(url):
        raise ForbiddenAddress("Google Maps redirected outside Maps")


async def read_page(context, url, limits):
    tab = await context.new_page()
    failure = None
    status = None
    navigations = set()

    def visit(request):
        # A server redirect may only be seen by the response listener.
        if request not in navigations:
            check_navigation(request.url)
            if len(navigations) > limits.max_redirects:
                raise TooManyRedirects("Google Maps exceeded the redirect limit")
            navigations.add(request)

    async def guard(route):
        nonlocal failure
        req = route.request
        if req.is_navigation_request() and req.frame == tab.main_frame:
            try:
                visit(req)
            except ScrapeError as error:
                failure = error
                await route.abort()
                return await tab.close()
        if req.resource_type in ("image", "media", "font"):
            return await route.abort()
        await route.continue_()

    async def document_response(response):
        nonlocal status, failure
        if not response.request.is_navigation_request() or response.frame != tab.main_frame:
            return
        status = response.status
        try:
            visit(response.request)
            blocks.check_status(status)
            if status >= 400:
                raise HttpError(f"could not load Google Maps: HTTP {status}", status)
            if status in fetch.REDIRECTS and (location := response.headers.get("location")):
                check_navigation(urljoin(response.url, location))
                if len(navigations) > limits.max_redirects:
                    raise TooManyRedirects("Google Maps exceeded the redirect limit")
        except ScrapeError as error:
            failure = error
            await tab.close()

    tab.on("response", document_response)
    await context.route("**/*", guard)
    try:
        response = await tab.goto(url, referer=limits.headers.get("referer"), wait_until="domcontentloaded", timeout=0)
        if response is None:
            raise ConnectionFailed("Google Maps did not return a document")
        state = await (await tab.wait_for_function(READY, timeout=0)).json_value()
        if state == "blocked":
            raise Blocked("Google Maps returned a verification page", status)
        if state == "consent":
            raise Blocked("Google Maps requires consent", status)
        if state == "place":
            # A place heading can paint before its address. Some places have no address.
            try:
                await tab.locator(ADDRESS_ROW).first.wait_for(state="attached", timeout=1500)
            except BrowserTimeout:
                pass
        check_navigation(tab.url)
        body = (await tab.content()).encode()
        page = fetch.Page(tab.url, status or response.status, "text/html", "utf-8", body[:limits.max_bytes], len(body) > limits.max_bytes)
        page.document = render.Document(page.body, page.url, "utf-8")
        return page
    except BrowserError:
        if failure:
            raise failure
        raise


async def browse(url, limits, proxy_session, state_dir):
    network = MapsNetwork(proxy_session)
    async with await asyncio.start_server(network.serve, "127.0.0.1", 0, limit=8192) as server, async_playwright() as playwright:
        port = server.sockets[0].getsockname()[1]
        # Firefox needs writable XDG directories even with the temporary Playwright profile.
        env = {k: os.environ[k] for k in ("PATH", "HOME", "LANG", "TMPDIR", "SystemRoot") if k in os.environ}
        env.update({name: os.path.join(state_dir, name) for name in ("XDG_CONFIG_HOME", "XDG_CACHE_HOME", "XDG_DATA_HOME")})
        browser = await playwright.firefox.launch(
            env=env, proxy={"server": f"http://127.0.0.1:{port}"},
            firefox_user_prefs={"network.proxy.allow_hijacking_localhost": True, "network.proxy.failover_direct": False,
                                "network.proxy.no_proxies_on": "", "media.peerconnection.enabled": False,
                                "network.dns.disablePrefetch": True, "network.http.http3.enable": False},
        )
        try:
            headers = {k: v for k, v in limits.headers.items() if k == "accept-language"}
            context = await browser.new_context(extra_http_headers=headers, service_workers="block", accept_downloads=False)
            # A URL scopes caller-supplied cookies to the original host.
            if limits.cookies:
                origin = urlsplit(url)._replace(path="/", query="", fragment="").geturl()
                await context.add_cookies([{"name": k, "value": v, "url": origin} for k, v in limits.cookies.items()])
            try:
                return await read_page(context, url, limits)
            except BrowserError:
                host = urlsplit(url).hostname
                if host in network.errors:
                    raise network.errors[host]
                raise
        finally:
            await browser.close()


def load(url, limits, proxy_session=None):
    # Upgrade Maps and share links to HTTPS before the browser opens its first tunnel.
    parts = urlsplit(url)
    url = parts._replace(scheme="https", netloc=parts.hostname.rstrip(".")).geturl()

    async def run():
        async with asyncio.timeout(limits.deadline - time.monotonic()):
            with tempfile.TemporaryDirectory(prefix="maps-browser-") as state_dir:
                return await browse(url, limits, proxy_session, state_dir)

    if not _slot.acquire(timeout=max(0, limits.deadline - time.monotonic())):
        raise Timeout("timed out waiting for the Google Maps browser")
    try:
        return asyncio.run(run())
    except TimeoutError:
        raise Timeout("timed out waiting for Google Maps to render") from None
    except BrowserError:
        raise ConnectionFailed("the browser could not load Google Maps") from None
    finally:
        _slot.release()
