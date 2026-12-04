"""Maps dispatch, rendering and browser network boundaries. The browser tests use local responses."""

import asyncio
import unittest
from unittest import mock

from fastapi.testclient import TestClient
from playwright.async_api import Route

from app import addresses, errors, fetch, main, maps_browser, render, scrape
from app.config import settings
from app.extract import google_maps, realty

URL = "https://www.google.com/maps/search/?api=1&query=10+Test+St"
ADDRESS = "10 Test St, Cambridge, MA 02139"
HTML = """<!doctype html><title>Google Maps</title><main></main>
<script>
  document.querySelector('main').innerHTML = '<h1>Test Library</h1>';
  setTimeout(() => {
    document.title = 'Test Library - Google Maps';
    const row = document.createElement('div');
    row.setAttribute('role','button');
    row.setAttribute('data-tooltip','Copy address');
    row.innerHTML = '<span aria-label="Address">&#xe0c8;</span><span>10 Test St, Cambridge, MA 02139</span>';
    document.querySelector('main').append(row);
  }, 100);
</script>"""


class MapsUrls(unittest.TestCase):
    def test_maps_hosts_paths_and_share_links(self):
        for url in (URL, "https://google.com/maps", "HTTP://MAPS.GOOGLE.CA/?q=foo",
                    "https://www.google.co.uk/maps/place/example", "https://maps.google.co.jp/",
                    "https://maps.app.goo.gl/example", "https://goo.gl/maps/example"):
            with self.subTest(url):
                self.assertTrue(google_maps.match(url))
        for url in ("https://www.google.com/mapstore", "https://elsewhere.test/?q=google.com/maps",
                    "https://maps.google.com.example.org/", "https://google.notgoogle/maps",
                    "https://www.google.com/search?q=maps", "https://goo.gl/example",
                    "https://maps.googleapis.com/maps/api/geocode/json", "file://maps.google.com/",
                    "https://user@maps.google.com/", "https://www.google.com:8042/maps", "https://www.google.com:oops/maps"):
            with self.subTest(url):
                self.assertFalse(google_maps.match(url))

    def test_browser_connects_to_the_checked_ip(self):
        network = maps_browser.MapsNetwork(None)
        with mock.patch.object(addresses, "resolve", return_value="8.8.8.8") as resolve, \
                mock.patch.object(asyncio, "open_connection", new_callable=mock.AsyncMock) as connect:
            asyncio.run(network.connect("maps.gstatic.com"))
            resolve.assert_called_once_with("maps.gstatic.com", 443)
            connect.assert_awaited_once_with("8.8.8.8", 443)
            for host in ("localhost", "127.0.0.1", "www.gstatic.com.example.org", "example.org"):
                with self.subTest(host), self.assertRaises(errors.ForbiddenAddress):
                    asyncio.run(network.connect(host))
            self.assertEqual(connect.await_count, 1)
            resolve.side_effect = errors.ForbiddenAddress("not a public address")
            with self.assertRaises(errors.ForbiddenAddress):
                asyncio.run(network.connect("www.google.com"))
            self.assertEqual(connect.await_count, 1)

    def test_address_extraction_stays_with_the_place_heading(self):
        root = '<main><h1>Example</h1>{}</main>'
        row = '<button data-item-id="address" aria-label="Address: 10 Test St, Cambridge, MA 02139">Copy</button>'

        def extracted(body):
            return google_maps.extract(fetch.Page(URL, 200, "text/html", "utf-8", b"", document=render.Document(body.encode(), URL)))

        self.assertEqual(extracted(root.format(row))["address"], "10 Test St")
        self.assertIsNone(extracted(root.format('<div role="feed">' + row + '</div>')))
        self.assertIsNone(extracted('<div role="feed"></div>' + root.format(row)))
        self.assertEqual(extracted('<div role="feed" hidden></div>' + root.format(row))["zipcode"], "02139")
        self.assertIsNone(extracted(root.format("") + row))

    def test_maps_address_has_the_shared_property_fields_and_value_formats(self):
        display = "10 Example Avenue, Apt. 4B, Cambridge, Massachusetts 02139-1234, United States"
        data = google_maps.record(URL, display)
        other = realty.record("redfin", {"street": "10 Example Ave #4B", "city": "Cambridge", "state": "MA", "zip": "02139"})
        self.assertEqual(list(data), [*realty.FIELDS, "custom_data", "original_data"])
        self.assertEqual(list(data["custom_data"]), list(realty.EXTRAS))
        self.assertEqual([data[k] for k in realty.FIELDS], [other[k] for k in realty.FIELDS])
        self.assertEqual((data["address_2"], data["zipcode"]), ("Unit 4B", "02139"))
        self.assertEqual(data["original_data"], {"address": "10 Example Avenue, Apt. 4B", "state": "Massachusetts", "zipcode": "02139-1234"})
        self.assertEqual((data["custom_data"]["site"], data["custom_data"]["url"]), ("google_maps", URL))
        self.assertIsNone(data["listing_status"])

    def test_partial_and_international_addresses_preserve_available_information(self):
        data = google_maps.record(URL, "Cambridge, MA, 02139, USA")
        self.assertEqual((data["city"], data["state"], data["zipcode"], data["address"]), ("Cambridge", "MA", "02139", None))
        data = google_maps.record(URL, "10 Test St, Cambridge, MA")
        self.assertEqual((data["address"], data["city"], data["state"], data["zipcode"]), ("10 Test St", "Cambridge", "MA", None))
        foreign = "10 Example Street, London SW1A 2AA, United Kingdom"
        data = google_maps.record(URL, foreign)
        self.assertEqual(data["original_data"]["address"], foreign)
        self.assertIsNone(data["state"])
        self.assertIsNone(data["zipcode"])


class MapsRendering(unittest.TestCase):
    def serve(self, body, status=200):
        async def fulfill(route):
            if route.request.is_navigation_request():
                await route.fulfill(status=status, content_type="text/html; charset=utf-8", body=body)
            else:
                await route.abort()
        return mock.patch.object(Route, "continue_", fulfill)

    def test_api_waits_for_address_and_returns_rendered_formats(self):
        with self.serve(HTML), mock.patch.object(settings, "api_key", "test-key"), \
                mock.patch.object(fetch, "fetch_in", side_effect=AssertionError("unexpected HTTP fallback")):
            with TestClient(main.create_app(), headers={"Authorization": "Bearer test-key"}) as client:
                reply = client.post("/v1/scrape", json={"url": URL, "formats": ["text", "markdown", "html", "json"]})
                self.assertEqual(reply.status_code, 200, reply.text[:300])
                out = reply.json()
                self.assertEqual(out["route"], {"browser": "firefox", "rendered": True, "challenge": False,
                                                 "attempts": 1, "agent": None, "proxy": None})
                self.assertEqual(out["metadata"]["title"], "Test Library - Google Maps")
                self.assertEqual(out["metadata"]["place_name"], "Test Library")
                self.assertEqual(out["json"]["extractor"], "google_maps_place")
                data = out["json"]["data"]
                self.assertEqual([data[k] for k in ("address", "address_2", "city", "state", "zipcode")],
                                 ["10 Test St", None, "Cambridge", "MA", "02139"])
                self.assertIn(ADDRESS, out["text"])
                self.assertIn(ADDRESS, out["markdown"])
                self.assertIn('data-tooltip="Copy address"', out["html"])
                get = client.get("/v1/scrape", params={"url": URL, "format": "text", "extractor": "none"})
                self.assertEqual(get.status_code, 200)
                self.assertIn(ADDRESS, get.text)

    def test_verification_is_reported_without_a_retry(self):
        with self.serve('<form id="captcha-form"></form>'), self.assertRaises(errors.Blocked) as caught:
            scrape.scrape(scrape.Options(URL))
        self.assertEqual(caught.exception.status_code, 200)
        self.assertEqual(caught.exception.route["attempts"], 1)

    def test_client_navigation_observes_refusals_and_redirect_limit(self):
        async def next_page(route):
            if route.request.url == URL:
                return await route.fulfill(content_type="text/html", body='<script>location.replace("/maps/next")</script>')
            await route.fulfill(status=429, content_type="text/html", body="<p>Please wait</p>")
        with mock.patch.object(Route, "continue_", next_page):
            with self.assertRaises(errors.Blocked) as caught:
                scrape.scrape(scrape.Options(URL, timeout=5))
            self.assertEqual(caught.exception.status_code, 429)
            with mock.patch.object(settings, "max_redirects", 0), self.assertRaises(errors.TooManyRedirects):
                scrape.scrape(scrape.Options(URL, timeout=5))

    def test_browser_deadline_releases_the_slot(self):
        with self.serve("<html><body></body></html>"), self.assertRaises(errors.Timeout):
            scrape.scrape(scrape.Options(URL, timeout=1))
        with self.serve(HTML):
            out = scrape.scrape(scrape.Options(URL, formats=["text"], timeout=5))
        self.assertIn(ADDRESS, out["text"])

    def test_truncation_and_http_errors(self):
        with self.serve(HTML + "<p>" + "more " * 300 + "</p>"):
            out = scrape.scrape(scrape.Options(URL, formats=["html"], max_bytes=1024))
            self.assertEqual(len(out["html"].encode()), 1024)
            self.assertIn("truncated at 1024 bytes", out["warnings"])
        with self.serve("missing", 404), self.assertRaises(errors.HttpError) as caught:
            scrape.scrape(scrape.Options(URL))
        self.assertEqual(caught.exception.status_code, 404)

    def test_explicit_proxy_and_headers_reach_browser(self):
        body = b"<p>Maps</p>"
        page = fetch.Page(URL, 200, "text/html", "utf-8", body, document=render.Document(body, URL))
        with mock.patch.object(settings, "proxy_urls", ["http://configured.test:8000"]), \
                mock.patch.object(maps_browser, "load", return_value=page) as load:
            out = scrape.scrape(scrape.Options(URL, proxy="on", headers={"Cookie": "test=one", "Accept-Language": "fr"}))
        _, limits, upstream = load.call_args.args
        self.assertEqual(upstream.label, out["route"]["proxy"])
        self.assertEqual(limits.cookies, {"test": "one"})
        self.assertEqual(limits.headers, {"accept-language": "fr"})
