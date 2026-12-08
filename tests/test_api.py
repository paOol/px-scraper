"""The HTTP API, with the fetch layer mocked: auth, validation, every format, every error code, and `busy`."""

import json
import threading
import unittest
from unittest import mock

from fastapi.testclient import TestClient

from app import errors, fetch, main, render
from app.config import ConfigError, Settings, settings
from app.extract import reddit

KEY = {"authorization": "Bearer test-key"}
URL = "https://site.test/dir/page?token=secret-token"
HTML = (b'<html lang="en"><head><title>The title</title><script type="application/ld+json">{"@type": "Article", "name": "A"}</script></head>'
        b'<body><main><h1>Heading</h1><p>Some <a href="/next">text</a>.</p><img src="/a.png" alt="A">' + b"<p>More text.</p>" * 100 + b"</main></body></html>")
FORMATS = ["markdown", "text", "html", "clean_html", "json", "links", "images"]
THREAD = json.dumps([
    {"data": {"children": [{"kind": "t3", "data": {"id": "abc123", "subreddit": "test", "title": "A thread", "author": "poster", "created_utc": 1767225600,
                                                    "score": 10, "num_comments": 1, "permalink": "/r/test/comments/abc123/a_thread/", "selftext": "Body",
                                                    "is_self": True, "url": "https://www.reddit.com/r/test/comments/abc123/a_thread/"}}]}},
    {"data": {"children": [{"kind": "t1", "data": {"id": "c1", "author": "reader", "body": "A comment", "score": 2, "created_utc": 1767225700, "replies": ""}}]}},
]).encode()

PRODUCT = "https://www.amazon.com/dp/B000000000"
# An Amazon product page without the price block, as a link-preview agent gets it. The second page has only the title.
WITHHELD = b'<html><body><span id="productTitle">A product</span><a id="bylineInfo">Brand: Example</a><div id="priceNotAvailable_feature_div">To see product details, add this item to your cart.</div></body></html>'
BARE = b'<html><body><span id="productTitle">A product</span></body></html>'
PRICED = b'<html><body><span id="productTitle">A product</span><span id="price_inside_buybox">$7.50</span></body></html>'
GAP = "the page has no price and no availability: Amazon does not send them to each route"
# A www page of Reddit with one comment and one "more replies" element, and the answer to the request of that element.
THREAD_URL = "https://www.reddit.com/r/test/comments/abc123/a_thread/"
MORE = "https://www.reddit.com/svc/shreddit/more-comments/test/t3_abc123?startingDepth=1"
WWW = (b'<html><body><shreddit-post id="t3_abc123" subreddit-name="test" post-title="A thread" author="poster" comment-count="3" score="10" '
       b'permalink="/r/test/comments/abc123/a_thread/"></shreddit-post><shreddit-comment author="reader" thingid="t1_c1" depth="0" score="2">'
       b'<div slot="comment"><p>A comment</p></div><faceplate-partial src="/svc/shreddit/more-comments/test/t3_abc123?startingDepth=1" method="post" slot="children">'
       b'<input type="hidden" name="cursor" value="cursor 1"></faceplate-partial></shreddit-comment></body></html>')
REPLY = b'<div><shreddit-comment author="writer" thingid="t1_c2" depth="1" parentid="t1_c1" score="1"><div slot="comment"><p>A reply</p></div></shreddit-comment></div>'


def html_page(body=HTML, url=URL, **more):
    return fetch.Page(url, 200, "text/html", "utf-8", body, document=render.Document(body, url, "utf-8"), **more)


class Api(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(main.create_app(), raise_server_exceptions=False)

    def patch(self, target, name, value):
        patch = mock.patch.object(target, name, value)
        patch.start()
        self.addCleanup(patch.stop)

    def fetched(self, result):
        """Make the fetch layer return a page, or raise an error, on every attempt."""
        self.patch(fetch, "fetch_in", mock.Mock(side_effect=result) if isinstance(result, Exception) else mock.Mock(return_value=result))

    def routed(self, answer):
        """Make the fetch layer answer by route: `answer(route)` gives a page or an error. Returns the list that gets (agent, proxy) of each attempt."""
        tried = []

        def fetch_in(session, route, limits, target):
            tried.append((route.agent, route.proxy.label if route.proxy else None))
            result = answer(route)
            if isinstance(result, Exception):
                raise result
            return result

        self.patch(fetch, "fetch_in", fetch_in)
        return tried

    def post(self, auth=KEY, **body):
        return self.client.post("/v1/scrape", json=body, headers=auth)

    def assert_error(self, response, status, code):
        body = response.json()
        self.assertEqual((response.status_code, body["ok"], body["error"]["code"]), (status, False, code), body)
        self.assertEqual(set(body), {"ok", "error", "route", "elapsed_ms"})
        self.assertEqual(set(body["error"]), {"code", "message", "status_code"})
        return body

    def test_health_needs_no_key(self):
        response = self.client.get("/health", headers={"origin": "https://site.example"})
        self.assertEqual((response.status_code, response.json()), (200, {"ok": True}))
        self.assertFalse([name for name in response.headers if name.startswith("access-control-")], "no CORS headers")

    def test_every_other_route_needs_the_key(self):
        self.fetched(html_page())
        for headers in [{}, {"authorization": "Bearer wrong"}, {"authorization": "Basic test-key"}, {"authorization": "test-key"}, {"authorization": "Bearer "}]:
            with self.subTest(headers):
                body = self.assert_error(self.post(auth=headers, url=URL), 401, "unauthorized")
                self.assertIsNone(body["route"])
        for path in ["/v1/scrape?url=https://site.test/", "/docs", "/openapi.json", "/nothing", "/health/more"]:
            with self.subTest(path):
                self.assert_error(self.client.get(path), 401, "unauthorized")
        self.assertEqual(self.client.get("/v1/scrape", headers={}).headers["www-authenticate"], "Bearer")
        self.assert_error(self.client.post("/health"), 401, "unauthorized")
        self.assert_error(self.client.options("/v1/scrape", headers={"origin": "https://site.example", "access-control-request-method": "POST"}), 401, "unauthorized")
        self.assertEqual(self.post(url=URL).status_code, 200)
        self.assertEqual(self.post(auth={"authorization": "bearer test-key"}, url=URL).status_code, 200)
        self.assertEqual(self.client.get("/docs", headers=KEY).status_code, 200)
        self.assertIn("/v1/scrape", self.client.get("/openapi.json", headers=KEY).json()["paths"])
        self.assert_error(self.client.get("/nothing", headers=KEY), 404, "not_found")
        self.assert_error(self.client.put("/v1/scrape", headers=KEY), 405, "method_not_allowed")

    def test_service_without_a_key(self):
        self.fetched(html_page())
        self.patch(settings, "api_key", "")
        self.assertEqual(self.post(auth={}, url=URL).status_code, 200)

    def test_invalid_requests(self):
        self.fetched(html_page())
        for body, part in [
            ({}, "url"), ({"url": URL, "formats": ["pdf"]}, "formats"), ({"url": URL, "formats": []}, "formats"), ({"url": URL, "formats": "markdown"}, "formats"),
            ({"url": URL, "unknown": 1}, "unknown"), ({"url": URL, "extractor": "ebay"}, "extractor"), ({"url": URL, "browser": "opera"}, "browser"),
            ({"url": URL, "proxy": "http://127.0.0.1:8080"}, "proxy"), ({"url": URL, "proxy": "on"}, "the server has no proxies"),
            ({"url": URL, "proxy_country": "xyz"}, "two-letter"), ({"url": URL, "proxy_country": "de"}, "no proxy entry takes a country"),
            ({"url": URL, "timeout": 0}, "timeout must be from 1 to 90"), ({"url": URL, "timeout": 91}, "timeout"), ({"url": URL, "timeout": "soon"}, "timeout"),
            ({"url": URL, "max_bytes": 100}, "max_bytes must be from 1024"), ({"url": URL, "max_bytes": 1 << 30}, "max_bytes"),
            ({"url": URL, "headers": {"user-agent": "x"}}, "header 'user-agent' is not allowed"), ({"url": URL, "headers": {"cookie": "a=1\r\nx: y"}}, "cookie"),
            ({"url": URL, "headers": ["cookie"]}, "headers"), ({"url": URL, "extractor": "reddit"}, "the reddit extractor does not match this URL"),
            ({"url": URL, "only_main_content": "maybe"}, "only_main_content"),
            ({"url": URL, "max_comment_requests": -1}, "max_comment_requests must be from 0 to 100"), ({"url": URL, "max_comment_requests": 101}, "max_comment_requests must be from 0 to 100"),
            ({"url": URL, "max_comment_requests": "many"}, "max_comment_requests"), ({"url": URL, "max_comment_requests": 1.5}, "max_comment_requests"),
        ]:
            with self.subTest(body):
                self.assertIn(part, self.assert_error(self.post(**body), 400, "invalid_request")["error"]["message"])
        self.assert_error(self.client.post("/v1/scrape", content=b"{not json", headers={**KEY, "content-type": "application/json"}), 400, "invalid_request")
        self.assert_error(self.client.get("/v1/scrape", headers=KEY), 400, "invalid_request")
        self.assert_error(self.client.get("/v1/scrape", params={"url": URL, "format": "pdf"}, headers=KEY), 400, "invalid_request")
        self.assert_error(self.client.get("/v1/scrape", params={"url": URL, "headers": "cookie"}, headers=KEY), 400, "invalid_request")
        fetch.fetch_in.assert_not_called()

    def test_invalid_urls(self):
        self.fetched(html_page())
        for url in ["ftp://site.test/", "site.test", "http:///path", "http://site.test:99999/", "http://user:pass@site.test/", "http://site.test/" + "a" * 2048, ""]:
            with self.subTest(url):
                self.assert_error(self.post(url=url), 400, "invalid_url")
        self.assert_error(self.client.get("/v1/scrape", params={"url": "file:///etc/passwd"}, headers=KEY), 400, "invalid_url")
        fetch.fetch_in.assert_not_called()

    def test_every_format(self):
        self.fetched(html_page())
        response = self.post(url=URL, formats=FORMATS)
        body = response.json()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(list(body), ["ok", "url", "requested_url", "status_code", "content_type", "elapsed_ms", "route", "metadata", *FORMATS, "warnings"])
        self.assertEqual((body["ok"], body["url"], body["requested_url"], body["status_code"], body["content_type"], body["warnings"]),
                         (True, URL, URL, 200, "text/html", []))
        self.assertEqual(body["route"], {"browser": "safari", "agent": None, "proxy": None, "challenge": False, "attempts": 1})
        self.assertEqual((body["metadata"]["title"], body["metadata"]["lang"]), ("The title", "en"))
        self.assertTrue(body["markdown"].startswith("# Heading\n\nSome [text](/next).\n\nMore text."))
        self.assertTrue(body["text"].startswith("Heading\n\nSome text.\n\nMore text."))
        self.assertEqual(body["html"], HTML.decode())
        self.assertTrue(body["clean_html"].startswith('<main><h1>Heading</h1><p>Some <a href="https://site.test/next">text</a>.</p><img src="https://site.test/a.png" alt="A">'))
        self.assertEqual(body["json"], {"extractor": "generic", "data": {"json_ld": [{"@type": "Article", "name": "A"}], "open_graph": {}, "twitter": {}, "meta": {}, "embedded": {}}})
        self.assertEqual(body["links"], [{"url": "https://site.test/next", "text": "text"}])
        self.assertEqual(body["images"], [{"url": "https://site.test/a.png", "alt": "A"}])
        self.assertRegex(response.headers["x-request-id"], r"^[0-9a-f]{16}$")

    def test_response_has_a_key_only_for_each_requested_format(self):
        self.fetched(html_page())
        self.assertEqual(set(self.post(url=URL).json()) & set(FORMATS), {"markdown"})
        self.assertEqual(set(self.post(url=URL, formats=["links", "json", "links"]).json()) & set(FORMATS), {"links", "json"})
        body = self.post(url=URL, formats=["json", "markdown"], extractor="none").json()
        self.assertEqual((body["json"], body["warnings"]), (None, ["json is null: extractor=none turns off the json format"]))

    def test_get_returns_only_the_content(self):
        self.fetched(html_page())
        for name, kind in [("markdown", "text/markdown; charset=utf-8"), ("text", "text/plain; charset=utf-8"), ("html", "text/html; charset=utf-8"),
                           ("clean_html", "text/html; charset=utf-8"), ("json", "application/json"), ("links", "application/json"), ("images", "application/json")]:
            with self.subTest(name):
                response = self.client.get("/v1/scrape", params={"url": URL, "format": name}, headers=KEY)
                self.assertEqual((response.status_code, response.headers["content-type"]), (200, kind))
                expected = self.post(url=URL, formats=[name]).json()[name]
                self.assertEqual(response.json() if kind == "application/json" else response.text, expected)
        response = self.client.get("/v1/scrape", params={"url": URL}, headers=KEY)
        self.assertTrue(response.text.startswith("# Heading"))
        self.assertEqual(json.loads(response.headers["x-scrape-route"])["attempts"], 1)
        self.assertEqual(json.loads(response.headers["x-scrape-url"]), URL)
        self.assertNotIn("x-scrape-warnings", response.headers)

    def test_get_takes_the_same_options(self):
        self.fetched(html_page(truncated=True))
        response = self.client.get("/v1/scrape", params={"url": URL, "format": "text", "only_main_content": "false", "extractor": "generic", "browser": "chrome",
                                                           "proxy": "off", "fallbacks": "false", "solve_challenges": "false", "timeout": "5", "max_bytes": "2048",
                                                           "headers": '{"accept-language": "it"}', "embedded_data": "true", "max_comment_requests": "3"}, headers=KEY)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(json.loads(response.headers["x-scrape-warnings"]), ["truncated at 2048 bytes"])
        session, route, limits, target = fetch.fetch_in.call_args.args
        self.assertEqual((route.browser, route.solve, limits.max_bytes, limits.headers, target), ("chrome", False, 2048, {"accept-language": "it"}, URL))

    def test_error_codes(self):
        for error, status, code in [
            (errors.ForbiddenAddress("site.test is not a public address"), 403, "forbidden_address"),
            (errors.Blocked("could not load the page: HTTP 403", 403), 422, "blocked"),
            (errors.HttpError("could not load the page: HTTP 404", 404), 422, "http_error"),
            (errors.NotText("not a text page: image/png"), 422, "not_text"),
            (errors.TooManyRedirects("could not load the page: too many redirects"), 422, "too_many_redirects"),
            (errors.DnsError("could not resolve site.test"), 422, "dns_error"),
            (errors.ConnectionFailed("could not load the page: Connection refused"), 502, "connection_error"),
            (errors.ProxyError("proxy-1 failed: the proxy asks for authentication", 407), 502, "proxy_error"),
            (errors.Timeout("could not load the page: timed out"), 504, "timeout"),
        ]:
            with self.subTest(code):
                self.fetched(error)
                body = self.assert_error(self.post(url=URL), status, code)
                self.assertEqual((body["error"]["message"], body["error"]["status_code"]), (error.message, error.status_code))
                self.assertEqual((body["route"]["browser"], body["route"]["proxy"]), ("safari", None))
                self.assertGreaterEqual(body["route"]["attempts"], 1)
                self.assert_error(self.client.get("/v1/scrape", params={"url": URL}, headers=KEY), status, code)
        self.fetched(errors.Blocked("could not load the page: HTTP 403", 403))
        self.assertEqual(self.post(url=URL).json()["route"], {"browser": "safari", "agent": "imessage", "proxy": None, "challenge": False, "attempts": 3})

    def test_internal_error_does_not_show_its_message(self):
        self.fetched(RuntimeError("text from the page"))
        with self.assertLogs("scraper", level="ERROR"):
            response = self.post(url=URL)
        self.assert_error(response, 500, "internal_error")
        self.assertNotIn("text from the page", response.text)

    def test_busy(self):
        self.patch(settings, "max_concurrency", 1)
        self.patch(settings, "queue_timeout", 0.2)
        client = TestClient(main.create_app())
        started, release = threading.Event(), threading.Event()

        def slow(*args):
            started.set()
            release.wait(10)
            return html_page()

        self.patch(fetch, "fetch_in", slow)
        first = []
        thread = threading.Thread(target=lambda: first.append(client.post("/v1/scrape", json={"url": URL}, headers=KEY)))
        thread.start()
        self.assertTrue(started.wait(10))
        response = client.post("/v1/scrape", json={"url": URL}, headers=KEY)
        self.assert_error(response, 503, "busy")
        self.assertEqual(response.headers["retry-after"], "1")
        release.set()
        thread.join(10)
        self.assertEqual(first[0].status_code, 200)
        self.assertEqual(client.post("/v1/scrape", json={"url": URL}, headers=KEY).status_code, 200, "the slot is free again")

    def test_site_extractor(self):
        thread = "https://www.reddit.com/r/test/comments/abc123/a_thread/"
        self.fetched(fetch.Page("https://www.reddit.com/comments/abc123.json?raw_json=1&limit=500", 200, "application/json", "utf-8", THREAD))
        body = self.post(url="https://redd.it/abc123", formats=["markdown", "text", "json", "html", "links"]).json()
        self.assertEqual((body["url"], body["requested_url"], body["content_type"]), (thread, "https://redd.it/abc123", "application/json"))
        self.assertEqual((body["json"]["extractor"], body["json"]["data"]["title"], body["json"]["data"]["comments"][0]["body"]), ("reddit_thread", "A thread", "A comment"))
        self.assertEqual(body["markdown"], "# A thread\n\nr/test · u/poster · 10 points · 1 comments · 2026-01-01\n\nBody\n\n## Comments\n\n- **reader** (2): A comment")
        self.assertEqual(body["text"], "A thread\n\nr/test · u/poster · 10 points · 1 comments · 2026-01-01\n\nBody\n\nComments\n\nreader (2): A comment")
        self.assertEqual((body["html"], body["links"]), (None, []))
        self.assertEqual(body["warnings"], ["html, links: no content, because the reddit_thread extractor read JSON and not a page. Use extractor=none to get the page HTML"])
        self.assertEqual(body["metadata"]["title"], "A thread")
        self.assertEqual((body["metadata"]["site_name"], body["metadata"]["canonical"], body["metadata"]["published_time"]), ("Reddit", thread, "2026-01-01T00:00:00Z"))
        self.assertEqual(fetch.fetch_in.call_args.args[3], "https://www.reddit.com/comments/abc123.json?raw_json=1&limit=500")

    def test_max_comment_requests(self):
        self.patch(reddit, "PAUSE", 0)
        self.fetched(html_page(WWW, url=THREAD_URL))
        follow = mock.Mock(return_value=fetch.Page(MORE, 200, "text/vnd.reddit.partial+html", "utf-8", REPLY, document=render.Document(REPLY, MORE, "utf-8")))
        self.patch(fetch, "follow", follow)
        # The default is 0: the thread page is the only request.
        body = self.post(url=THREAD_URL, formats=["json"]).json()
        self.assertEqual((body["json"]["data"]["comments"][0]["replies"], body["json"]["data"]["more_comments"], body["route"]["attempts"], follow.call_count), ([], 2, 1, 0))
        # The request for more comments goes out on the session of the page, with the cursor of the page and the cookie of the session.
        with self.assertLogs("scraper", level="INFO") as logs:
            body = self.post(url=THREAD_URL, formats=["json", "markdown"], max_comment_requests=5, headers={"cookie": "csrf_token=token-1"}).json()
        session, route, limits, method, address, data, headers = follow.call_args.args
        self.assertIs(session, fetch.fetch_in.call_args.args[0])
        self.assertEqual((route.agent, method, address, data, headers), (None, "POST", MORE, "cursor=cursor+1&csrf_token=token-1", reddit.PARTIAL))
        self.assertEqual((follow.call_count, body["warnings"]), (1, []))
        self.assertEqual(body["route"], {"browser": "safari", "agent": None, "proxy": None, "challenge": False, "attempts": 2})
        self.assertEqual(logs.records[0].msg["attempts"], 2, "the log counts the request for more comments")
        reply = body["json"]["data"]["comments"][0]["replies"][0]
        self.assertEqual((reply["id"], reply["author"], reply["body"], reply["depth"], body["json"]["data"]["more_comments"]), ("c2", "writer", "A reply", 1, 1))
        self.assertTrue(body["markdown"].endswith("- **reader** (2): A comment\n  - **writer** (1): A reply\n\n1 more comments are not shown."))
        response = self.client.get("/v1/scrape", params={"url": THREAD_URL, "format": "json", "max_comment_requests": "1"}, headers=KEY)
        self.assertEqual((response.json()["data"]["comments"][0]["replies"][0]["body"], follow.call_count), ("A reply", 2))
        self.assertNotIn("x-scrape-warnings", response.headers)
        # A request that fails gives the thread page with a warning.
        follow.side_effect = errors.Blocked("could not load the page: HTTP 429", 429)
        body = self.post(url=THREAD_URL, formats=["json"], max_comment_requests=5).json()
        self.assertEqual((body["ok"], body["json"]["data"]["comments"][0]["replies"], body["route"]["attempts"]), (True, [], 2))
        self.assertEqual(body["warnings"], ["comment request 1 failed, and no more were sent: could not load the page: HTTP 429"])
        # So does a failure in the extractor. Its message is not sent: it can hold page content.
        self.patch(reddit, "expand", mock.Mock(side_effect=RuntimeError("text from the page")))
        with self.assertLogs("scraper", level="WARNING"):
            response = self.post(url=THREAD_URL, formats=["json"], max_comment_requests=5)
        self.assertEqual(response.json()["warnings"], ["the reddit_thread extractor failed while it loaded more data: the output has the data from before the failure"])
        self.assertNotIn("text from the page", response.text)

    def test_max_comment_requests_is_only_for_reddit_threads(self):
        follow = mock.Mock()
        self.patch(fetch, "follow", follow)
        self.fetched(html_page())
        self.assertEqual((self.post(url=URL, max_comment_requests=5).json()["warnings"], follow.call_count), ([], 0))
        # extractor=generic gives the thread page as a page, with no site data to add comments to.
        self.fetched(html_page(WWW, url=THREAD_URL))
        self.assertEqual((self.post(url=THREAD_URL, extractor="generic", max_comment_requests=5).status_code, follow.call_count), (200, 0))
        # The JSON answer of Reddit has no "more replies" element. Here it leaves out 8 comments.
        thread = json.loads(THREAD)
        thread[1]["data"]["children"].append({"kind": "more", "data": {"count": 8, "children": []}})
        self.fetched(fetch.Page("https://www.reddit.com/comments/abc123.json?raw_json=1&limit=500", 200, "application/json", "utf-8", json.dumps(thread).encode()))
        body = self.post(url=THREAD_URL, formats=["json"], max_comment_requests=5).json()
        self.assertEqual((body["warnings"], body["json"]["data"]["more_comments"], follow.call_count), ([reddit.NO_EFFECT], 8, 0))
        # The server can turn the option off.
        self.patch(settings, "max_comment_requests", 0)
        self.assertIn("max_comment_requests must be from 0 to 0", self.assert_error(self.post(url=THREAD_URL, max_comment_requests=1), 400, "invalid_request")["error"]["message"])
        self.assertEqual(self.post(url=THREAD_URL, max_comment_requests=0).status_code, 200)

    def test_site_extractor_without_data_falls_back_to_the_page(self):
        self.fetched(html_page(url="https://www.amazon.com/dp/B000000000"))
        body = self.post(url="https://www.amazon.com/Some-Product/dp/B000000000?ref=x", formats=["json", "markdown"]).json()
        self.assertEqual(fetch.fetch_in.call_args.args[3], "https://www.amazon.com/dp/B000000000")
        self.assertEqual((body["json"]["extractor"], body["route"]["attempts"]), ("generic", 3))
        self.assertEqual(body["warnings"], ["the amazon_product extractor found no data on this page: the output is from the generic extractor"])
        # With extractor=generic and extractor=none, the URL is fetched as it is.
        for extractor in ("generic", "none"):
            self.post(url="https://www.amazon.com/Some-Product/dp/B000000000?ref=x", extractor=extractor)
            self.assertEqual(fetch.fetch_in.call_args.args[3], "https://www.amazon.com/Some-Product/dp/B000000000?ref=x")

    def test_incomplete_data_is_the_answer_only_if_no_route_gives_more(self):
        blocked = errors.Blocked("could not load the page: blocked by a bot check (Amazon)", 200)
        withheld, bare, priced = html_page(WITHHELD, url=PRODUCT), html_page(BARE, url=PRODUCT), html_page(PRICED, url=PRODUCT)
        # No proxy. The browser route is blocked, and Slackbot gets the page without the price. iMessage is not tried: it is an agent too.
        tried = self.routed(lambda route: withheld if route.agent else blocked)
        body = self.post(url=PRODUCT, formats=["json", "markdown"]).json()
        self.assertEqual(tried, [(None, None), ("slackbot", None)])
        self.assertEqual((body["ok"], body["json"]["extractor"], body["json"]["data"]["title"], body["json"]["data"]["price"]), (True, "amazon_product", "A product", None))
        self.assertEqual((body["warnings"], body["markdown"]), ([GAP], "# A product\n\n- Brand: Example\n- ASIN: B000000000"))
        self.assertEqual(body["route"], {"browser": "safari", "agent": "slackbot", "proxy": None, "challenge": False, "attempts": 2})
        # Incomplete data from the browser route. The agents are tried, and the data with the most fields is the answer.
        tried = self.routed(lambda route: bare if route.agent else withheld)
        body = self.post(url=PRODUCT, formats=["json"]).json()
        self.assertEqual(tried, [(None, None), ("slackbot", None), ("imessage", None)])
        self.assertEqual((body["json"]["data"]["brand"], body["warnings"], body["route"]["agent"], body["route"]["attempts"]), ("Example", [GAP], None, 3))
        # With a proxy, the browser route of a proxy session is next. Its complete page is the answer.
        self.patch(settings, "proxy_urls", ["http://user-{session}:password@proxy.test:7000"])
        self.patch(settings, "proxy_mode", "auto")
        tried = self.routed(lambda route: priced if route.proxy and not route.agent else withheld if route.agent else blocked)
        body = self.post(url=PRODUCT, formats=["json"]).json()
        self.assertEqual(tried, [(None, None), ("slackbot", None), (None, "proxy-1")])
        self.assertEqual((body["json"]["data"]["price"]["display"], body["warnings"], body["route"]["proxy"], body["route"]["attempts"]), ("$7.50", [], "proxy-1", 3))
        # The proxy sessions are blocked too. The answer is the incomplete data, and no agent is tried again.
        tried = self.routed(lambda route: withheld if route.agent else blocked)
        body = self.post(url=PRODUCT, formats=["json"]).json()
        self.assertEqual(tried, [(None, None), ("slackbot", None), (None, "proxy-1"), (None, "proxy-1")])
        self.assertEqual((body["json"]["data"]["price"], body["warnings"], body["route"]["agent"], body["route"]["proxy"], body["route"]["attempts"]), (None, [GAP], "slackbot", None, 4))

    def test_log_line(self):
        self.fetched(html_page())
        with self.assertLogs("scraper", level="INFO") as logs:
            self.post(url=URL)
            self.fetched(errors.Blocked("could not load the page: HTTP 403", 403))
            self.post(url=URL, headers={"cookie": "session=secret-cookie"}, fallbacks=False)
        done, failed = [record.msg for record in logs.records]
        self.assertEqual(set(done), {"event", "request_id", "host", "path", "status", "error", "route", "attempts", "elapsed_ms", "bytes", "warnings"})
        self.assertEqual((done["host"], done["path"], done["status"], done["error"], done["attempts"], done["bytes"]), ("site.test", "/dir/page", 200, None, 1, len(HTML)))
        self.assertEqual((failed["status"], failed["error"], failed["route"]["attempts"]), (403, "blocked", 1))
        line = main.JsonLines().format(logs.records[0])
        self.assertEqual(json.loads(line)["event"], "scrape")
        for record in logs.records:
            text = main.JsonLines().format(record)
            for secret in ("secret-token", "secret-cookie", "test-key", "More text"):
                self.assertNotIn(secret, text)


class Configuration(unittest.TestCase):
    def test_defaults(self):
        found = Settings.from_env({})
        self.assertEqual((found.api_key, found.allow_unauthenticated, found.max_concurrency, found.queue_timeout, found.default_timeout, found.max_timeout),
                         ("", False, 4, 10, 30, 90))
        self.assertEqual((found.max_bytes, found.max_redirects, found.fallbacks, found.challenge_seconds, found.challenge_kb), (10485760, 5, True, 10, 786432))
        self.assertEqual((found.max_comment_requests, Settings.from_env({"MAX_COMMENT_REQUESTS": "0"}).max_comment_requests), (100, 0))
        self.assertEqual((found.proxy_urls, found.proxy_mode, found.proxy_retries, found.log_level), ([], "off", 2, "info"))

    def test_values(self):
        found = Settings.from_env({"API_KEY": " key ", "PROXY_URLS": " http://a.test:1 , http://b.test:2,", "FALLBACKS": "false", "MAX_BYTES": "2048", "LOG_LEVEL": "DEBUG"})
        self.assertEqual((found.api_key, found.proxy_urls, found.proxy_mode, found.fallbacks, found.max_bytes, found.log_level),
                         ("key", ["http://a.test:1", "http://b.test:2"], "auto", False, 2048, "debug"))
        self.assertEqual(Settings.from_env({"PROXY_URLS": "http://a.test:1", "PROXY_MODE": "always"}).proxy_mode, "always")

    def test_proxyempire_login(self):
        login = {"PROXYEMPIRE_USERNAME": "r_user", "PROXYEMPIRE_PASSWORD": "secret-word"}
        self.assertIsNone(Settings.from_env({}).proxyempire)
        found = Settings.from_env(login)
        self.assertEqual((found.proxy_mode, found.proxy_urls, found.proxyempire.username, found.proxyempire.host), ("auto", [], "r_user", "v2.proxyempire.io"))
        self.assertEqual(Settings.from_env({**login, "PROXY_MODE": "always"}).proxy_mode, "always")
        self.assertEqual(Settings.from_env({**login, "PROXY_MODE": "off"}).proxy_mode, "off")
        for env in [{"PROXYEMPIRE_USERNAME": "r_user"}, {**login, "PROXYEMPIRE_TYPE": "fast"}, {**login, "PROXYEMPIRE_TTL": "30"}]:
            with self.subTest(env), self.assertRaises(ConfigError) as raised:
                Settings.from_env(env)
            self.assertNotIn("secret-word", str(raised.exception))
        # A local address: the start of the service resolves the gateway, and the tests have no network.
        local = Settings.from_env({**login, "PROXYEMPIRE_SERVER": "127.0.0.1:7000"}).proxyempire
        with mock.patch.object(settings, "proxyempire", local), self.assertLogs("scraper", level="INFO") as logs:
            with TestClient(main.create_app()):
                pass
        start = next(record.msg for record in logs.records if isinstance(record.msg, dict) and record.msg.get("event") == "start")
        self.assertEqual((start["proxies"], start["proxyempire"]), (1, {"type": "residential", "rotation": "request"}))
        self.assertNotIn("secret-word", " ".join(str(record.msg) for record in logs.records))

    def test_values_that_the_service_cannot_use(self):
        for env in [{"MAX_CONCURRENCY": "many"}, {"MAX_CONCURRENCY": "0"}, {"FALLBACKS": "maybe"}, {"PROXY_MODE": "sometimes"}, {"PROXY_MODE": "always"},
                    {"LOG_LEVEL": "loud"}, {"MAX_BYTES": "10"}, {"DEFAULT_TIMEOUT": "100", "MAX_TIMEOUT": "90"}, {"MAX_COMMENT_REQUESTS": "-1"}]:
            with self.subTest(env), self.assertRaises(ConfigError):
                Settings.from_env(env)

    def test_service_refuses_to_start_without_a_key(self):
        with self.assertRaises(ConfigError):
            Settings.from_env({}).check_auth()
        Settings.from_env({"ALLOW_UNAUTHENTICATED": "true"}).check_auth()
        Settings.from_env({"API_KEY": "key"}).check_auth()
        with mock.patch.object(settings, "api_key", ""), self.assertLogs("scraper", level="ERROR"), self.assertRaisesRegex(RuntimeError, "API_KEY is not set"):
            with TestClient(main.create_app()):
                pass
        with mock.patch.object(settings, "api_key", ""), mock.patch.object(settings, "allow_unauthenticated", True), self.assertLogs("scraper", level="WARNING"):
            with TestClient(main.create_app()) as client:
                self.assertEqual(client.get("/health").json(), {"ok": True})

    def test_service_refuses_to_start_with_a_bad_proxy(self):
        with mock.patch.object(settings, "proxy_urls", ["ftp://proxy.test"]), self.assertLogs("scraper", level="ERROR"), self.assertRaisesRegex(RuntimeError, "PROXY_URLS entry 1"):
            with TestClient(main.create_app()):
                pass


if __name__ == "__main__":
    unittest.main()
