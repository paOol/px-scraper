"""The fetch behavior. Classes Addresses and Fetching are ported from sharp-search tests/test.py (MIT)."""

import json
import os
import socket
import unittest
from unittest import mock

from curl_cffi import CurlOpt, requests

from app import addresses, challenge, errors, fetch, render, scrape
from app.config import settings

from .site import SiteServer

SOLVER = os.path.exists(settings.challenge_bin)


def run(url, **options):
    return scrape.scrape(scrape.Options(url=url, **options))


class Addresses(unittest.TestCase):
    def test_rejects_non_public_ips(self):
        for address in ["http://127.0.0.1/", "http://localhost:8080/", "http://10.0.0.1/", "http://172.17.0.1/", "http://192.168.1.1/",
                        "http://169.254.169.254/latest/meta-data/", "http://100.64.0.1/", "http://224.0.0.1/", "http://0.0.0.0/",
                        "http://[::1]/", "http://[::ffff:127.0.0.1]/", "http://[fe80::1]/", "http://[64:ff9b::7f00:1]/",
                        "http://[64:ff9b::a9fe:a9fe]/", "http://2130706433/", "http://0x7f.1/"]:
            with self.subTest(address), self.assertRaisesRegex(errors.ForbiddenAddress, "is not a public address"):
                run(address)

    def test_accepts_public_ips(self):
        for ip in ["93.184.215.14", "2606:4700:4700::1111", "::ffff:8.8.8.8", "64:ff9b::808:808"]:
            with self.subTest(ip):
                self.assertTrue(addresses.public(ip))

    def test_rejects_non_http_urls(self):
        for address in ["file:///etc/passwd", "ftp://example.com/", "example.com", "http:///path", "http://example.com:99999/", ""]:
            with self.subTest(address), self.assertRaisesRegex(errors.InvalidUrl, r"not an http\(s\) URL"):
                run(address)

    def test_rejects_urls_that_two_parsers_can_read_in_two_ways(self):
        for address, reason in [("http://user:pass@example.com/", "user info"), ("http://user@example.com/", "user info"),
                                ("http://example.com/" + "a" * 2048, "longer than 2048"), ("http://exam\tple.com/", "control character"),
                                ("http://example.com\\@127.0.0.1/", "backslash"), ("http://example.com:0/", "not an http"),
                                ("http://exa mple.com/", "not an http")]:
            with self.subTest(address), self.assertRaisesRegex(errors.InvalidUrl, reason):
                run(address)

    def test_urls_get_one_fixed_form(self):
        self.assertEqual(addresses.normalize(" HTTP://Example.COM:80/a b?q=ä#part "), ("http://example.com/a%20b?q=%C3%A4", "example.com", 80))
        self.assertEqual(addresses.normalize("https://bücher.example:8443"), ("https://xn--bcher-kva.example:8443/", "xn--bcher-kva.example", 8443))
        self.assertEqual(addresses.normalize("http://[2606:4700::1111]/x%20y"), ("http://[2606:4700::1111]/x%20y", "2606:4700::1111", 80))

    def test_pin_entry(self):
        self.assertEqual(addresses.pin_entry("93.184.215.14", 443), "*:443:93.184.215.14")
        self.assertEqual(addresses.pin_entry("2606:4700::1111", 8443), "*:8443:[2606:4700::1111]")

    def test_host_that_does_not_resolve(self):
        with mock.patch.object(addresses.socket, "getaddrinfo", side_effect=socket.gaierror), self.assertRaisesRegex(errors.DnsError, "could not resolve nowhere.test"):
            run("http://nowhere.test/")


class Fetching(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.site = SiteServer()
        cls.base = cls.site.base

    @classmethod
    def tearDownClass(cls):
        cls.site.stop()

    def setUp(self):
        patch = mock.patch.object(addresses, "public", lambda ip: ip == "127.0.0.1")
        patch.start()
        self.addCleanup(patch.stop)

    def text(self, path, **options):
        return run(self.base + path, **options)["markdown"]

    def test_page(self):
        page = run(self.base + "/page")
        self.assertEqual((page["url"], page["metadata"]["title"], page["markdown"]), (self.base + "/page", "Arrived", "Arrived"))
        self.assertEqual((page["ok"], page["requested_url"], page["status_code"], page["content_type"], page["warnings"]),
                         (True, self.base + "/page", 200, "text/html", []))
        self.assertEqual(page["route"], {"browser": "safari", "agent": None, "proxy": None, "challenge": False, "attempts": 1})

    def test_redirects(self):
        self.assertEqual(run(self.base + "/hop")["url"], self.base + "/page")
        with self.assertRaisesRegex(errors.ForbiddenAddress, "127.0.0.2 is not a public address"):
            run(self.base + "/away")
        with self.assertRaisesRegex(errors.TooManyRedirects, "too many redirects"):
            run(self.base + "/loop")

    def test_curl_uses_the_checked_ip(self):
        # curl can't resolve site.test without network.
        def getaddrinfo(host, port, **options):
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", port))] if host == "site.test" else []

        with mock.patch.object(addresses.socket, "getaddrinfo", getaddrinfo):
            self.assertEqual(run(f"http://site.test:{self.site.server_port}/page")["markdown"], "Arrived")

    def test_direct_requests_set_the_pin(self):
        seen = []
        request = requests.Session.request

        def spy(session, *args, **options):
            seen.append(dict(session.curl_options))
            return request(session, *args, **options)

        with mock.patch.object(requests.Session, "request", spy):
            run(self.base + "/hop")
        self.assertEqual([options.get(CurlOpt.RESOLVE) for options in seen], [[f"*:{self.site.server_port}:127.0.0.1"]] * 2, "each hop is pinned")
        self.assertTrue(all(0 < options[CurlOpt.TIMEOUT_MS] <= 30000 for options in seen))

    def test_connection_to_another_ip_is_refused(self):
        # If a curl_cffi update breaks the pin, the address that curl reached does not match the checked one.
        with mock.patch.object(addresses, "resolve", lambda host, port: "127.0.0.9"), mock.patch.object(addresses, "pin_entry", lambda ip, port: f"*:{port}:127.0.0.1"):
            with self.assertRaisesRegex(errors.ForbiddenAddress, "did not connect to its checked address"):
                run(self.base + "/page")

    @unittest.skipUnless(SOLVER, "needs the solver binary: run the tests in the image")
    def test_bot_check(self):
        page = run(self.base + "/checked")
        self.assertEqual((page["url"], page["metadata"]["title"], page["markdown"]), (self.base + "/checked", None, "Welcome"))
        self.assertEqual(page["route"], {"browser": "safari", "agent": None, "proxy": None, "challenge": True, "attempts": 1})

    def test_bot_check_is_not_solved_when_the_solver_is_off(self):
        with mock.patch.object(challenge, "run_scripts") as solver:
            page = run(self.base + "/checked", solve_challenges=False)
            solver.assert_not_called()
        self.assertEqual((page["markdown"], page["route"]["challenge"]), ("", False))
        self.assertIn("the page has little text: it can be a bot check, or a page that needs JavaScript", page["warnings"])

    def test_navigation_to_another_origin_is_not_followed(self):
        for step in [{"method": "GET", "url": "http://127.0.0.2/x"}, {"method": "GET", "url": f"https://127.0.0.1:{self.site.server_port}/page"},
                     {"method": "GET", "url": "http://127.0.0.1:1/page"}, {"method": "DELETE", "url": self.base + "/page"},
                     {"method": "GET", "url": "javascript:alert(1)"}, {"method": "GET"}, {}, None]:
            with self.subTest(step), mock.patch.object(challenge, "run_scripts", return_value=step):
                self.assertEqual(self.text("/checked"), "")
        with mock.patch.object(challenge, "run_scripts", return_value={"method": "GET", "url": self.base + "/page"}):
            self.assertEqual(self.text("/checked"), "Arrived")

    def test_short_page_with_links_is_not_a_bot_check(self):
        self.assertEqual(self.text("/shell"), "Loading...")
        document = render.Document(b'<a href="/a">A</a><a href="#top">Top</a><a href=" ">None</a><a>None</a><a href="mailto:a@site.test">Mail</a>', self.base, None)
        self.assertEqual(document.link_count(), 1)

    def test_short_page_without_links_retries_as_link_previews(self):
        with mock.patch.object(challenge, "run_scripts") as solver:
            page = run(self.base + "/splash")
            self.assertEqual((page["markdown"], page["route"]["agent"], page["route"]["attempts"]), ("Welcome to the page", "slackbot", 2))
            solver.assert_not_called()
        with mock.patch.object(fetch, "AGENTS", {}):
            self.assertEqual(self.text("/splash"), "Checking")
        page = run(self.base + "/splash", fallbacks=False)
        self.assertEqual((page["markdown"], page["route"]["attempts"]), ("Checking", 1))
        with mock.patch.object(settings, "fallbacks", False):
            self.assertEqual(self.text("/splash"), "Checking")

    def test_blocked_fetch_retries_as_link_previews(self):
        for path in ["/anubis", "/previews"]:
            with self.subTest(path):
                self.assertEqual(self.text(path), "Welcome")
        with self.assertRaisesRegex(errors.Blocked, "HTTP 403") as raised:
            run(self.base + "/refused")
        self.assertEqual((raised.exception.status_code, raised.exception.route["attempts"]), (403, 3))
        with mock.patch.object(fetch, "AGENTS", {}), self.assertRaisesRegex(errors.Blocked, "blocked by a bot check"):
            run(self.base + "/anubis")

    def test_fallbacks_can_be_turned_off(self):
        # A block is still a block: only the link-preview routes are off.
        with self.assertRaisesRegex(errors.Blocked, r"blocked by a bot check \(Anubis\)"):
            run(self.base + "/anubis", fallbacks=False)
        with self.assertRaisesRegex(errors.Blocked, "HTTP 403"):
            run(self.base + "/previews", fallbacks=False)

    def test_refusal_statuses_and_markers(self):
        with self.assertRaisesRegex(errors.Blocked, "HTTP 503"):
            run(self.base + "/unavailable")
        with self.assertRaisesRegex(errors.Blocked, r"blocked by a bot check \(PerimeterX\)"):
            run(self.base + "/captcha")
        # A normal page can quote the words of a block page.
        self.assertIn("You've been blocked by network security.", self.text("/quoted"))

    def test_slow_page_times_out(self):
        with self.assertRaisesRegex(errors.Timeout, "timed out"):
            run(self.base + "/drip", timeout=1)

    def test_unreadable(self):
        with self.assertRaisesRegex(errors.HttpError, "HTTP 404") as raised:
            run(self.base + "/missing")
        self.assertEqual((raised.exception.status_code, raised.exception.route["attempts"]), (404, 1), "a missing page is not tried on other routes")
        with self.assertRaisesRegex(errors.NotText, "not a text page: image/png"):
            run(self.base + "/picture")

    def test_connection_error(self):
        with socket.socket() as closed:
            closed.bind(("127.0.0.1", 0))
            port = closed.getsockname()[1]
        with self.assertRaises(errors.ConnectionFailed) as raised:
            run(f"http://127.0.0.1:{port}/")
        self.assertEqual((raised.exception.code, raised.exception.http_status), ("connection_error", 502))

    def test_truncation_warning(self):
        page = run(self.base + "/big", max_bytes=1024, formats=["html", "markdown"])
        self.assertEqual((len(page["html"]), page["warnings"]), (1024, ["truncated at 1024 bytes"]))
        self.assertEqual(run(self.base + "/big", formats=["html"])["warnings"], [])

    def test_main_content(self):
        self.assertTrue(self.text("/article").startswith("# Article\n\nA long text."))

    def test_json_page(self):
        page = run(self.base + "/data", formats=["markdown", "text", "html", "clean_html", "links", "images", "json"])
        self.assertEqual((page["content_type"], page["markdown"], page["text"], page["html"]), ("application/json", '{"name": "value"}', '{"name": "value"}', '{"name": "value"}'))
        self.assertEqual((page["clean_html"], page["links"], page["images"]), (None, [], []))
        self.assertEqual(page["json"]["data"]["document"], {"name": "value"})
        self.assertEqual(page["warnings"], ["clean_html, links, images: no content, because the page is not HTML"])

    def test_request_headers(self):
        sent = json.loads(self.text("/headers", headers={"Accept-Language": "it-IT", "cookie": "a=1; b=2", "referer": "https://site.test/"}))
        self.assertEqual((sent["accept-language"], sorted(sent["cookie"].split("; ")), sent["referer"]), ("it-IT", ["a=1", "b=2"], "https://site.test/"))
        self.assertIn("Safari", sent["user-agent"])
        # A cookie does not go to another host after a redirect.
        self.assertIsNone(json.loads(self.text("/cookie-hop", headers={"cookie": "a=1"}))["cookie"])

    def test_browsers(self):
        for browser, mark in [("safari", "Safari"), ("chrome", "Chrome"), ("firefox", "Firefox")]:
            with self.subTest(browser):
                page = run(self.base + "/headers", browser=browser)
                self.assertIn(mark, json.loads(page["markdown"])["user-agent"])
                self.assertEqual(page["route"]["browser"], browser)

    def test_link_preview_agents_send_only_their_user_agent(self):
        self.site.seen.clear()
        with self.assertRaises(errors.Blocked):
            run(self.base + "/refused")
        self.assertEqual([agent for path, agent in self.site.seen if path == "/refused"][1:], list(fetch.AGENTS.values()))

    def test_redirect_target_of_a_share_link(self):
        route, limits = fetch.Route(), fetch.Limits(scrape.time.monotonic() + 10, 1 << 20, 5)
        with fetch.open_session(route, limits, self.base) as session:
            self.assertEqual(fetch.locate(session, route, limits, self.base + "/share", lambda url: "/thread/" in url), self.base + "/thread/abc")
            self.assertIsNone(fetch.locate(session, route, limits, self.base + "/page", lambda url: True))
            self.assertIsNone(fetch.locate(session, route, limits, self.base + "/loop", lambda url: False))

    def test_follow_up_requests_of_a_site_extractor(self):
        route, limits, state = fetch.Route(), fetch.Limits(scrape.time.monotonic() + 10, 1 << 20, 5), scrape.Run()
        with fetch.open_session(route, limits, self.base) as session:
            fetch.fetch_in(session, route, limits, self.base + "/token")
            client = scrape.Followups(session, route, limits, state, self.base + "/token")
            self.assertEqual((client.cookie("csrf_token"), client.cookie("other")), ("abc123", None))
            page = client.load("POST", self.base + "/more?depth=1", {"cursor": "a b&c=d", "csrf_token": "abc123"},
                               {"content-type": "application/x-www-form-urlencoded", "accept": "text/vnd.site.partial+html"})
            # The answer is an HTML fragment. The request had the form, the headers, and the cookie of the session.
            self.assertEqual((page.status, page.kind, page.url), (200, "text/vnd.site.partial+html", self.base + "/more?depth=1"))
            self.assertEqual(json.loads(page.document.markdown()), {
                "query": "depth=1", "form": {"cursor": ["a b&c=d"], "csrf_token": ["abc123"]}, "cookie": "csrf_token=abc123",
                "accept": "text/vnd.site.partial+html", "content-type": "application/x-www-form-urlencoded"})
            self.assertEqual(client.load("GET", self.base + "/page").document.markdown(), "Arrived")
            self.assertIsNone(client.load("GET", self.base + "/data").document, "an answer that is not HTML has no document")
            self.assertEqual(state.attempts, 3, "each request counts as an attempt")
            # The addresses come from the page, so a request to another site is refused before it is sent.
            self.site.seen.clear()
            for address in [f"http://127.0.0.2:{self.site.server_port}/page", "http://127.0.0.1:1/page", f"https://127.0.0.1:{self.site.server_port}/page", "javascript:alert(1)"]:
                with self.subTest(address), self.assertRaisesRegex(errors.ForbiddenAddress, "must go to the site of the page"):
                    client.load("GET", address)
            self.assertEqual((state.attempts, self.site.seen), (3, []))
            with self.assertRaisesRegex(errors.HttpError, "HTTP 404"):
                client.load("POST", self.base + "/nothing", {"cursor": "x"})
            self.assertEqual(state.attempts, 4)


if __name__ == "__main__":
    unittest.main()
