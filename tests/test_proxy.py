"""Proxy routes, through the local CONNECT proxy in tests/site.py."""

import json
import socket
import unittest
from unittest import mock

from curl_cffi import CurlOpt, requests

from app import addresses, errors, proxy, scrape
from app.config import ConfigError, settings

from .site import ConnectProxy, SiteServer

PASSWORD = "s3cr3t-pw"


def run(url, **options):
    return scrape.scrape(scrape.Options(url=url, **options))


def session_of(user):
    """The session ID in a proxy user name such as `user-session-1a2b3c4d:password`."""
    return user.split(":")[0].rsplit("-", 1)[1]


class Proxies(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.site = SiteServer()
        cls.blocking = SiteServer(blocks=True)

    @classmethod
    def tearDownClass(cls):
        cls.site.stop()
        cls.blocking.stop()

    def setUp(self):
        self.proxy = ConnectProxy()
        self.addCleanup(self.proxy.stop)
        self.entry = f"http://user-session-{{session}}:{PASSWORD}@127.0.0.1:{self.proxy.port}"
        self.configure([self.entry])
        self.patch(addresses, "public", lambda ip: ip == "127.0.0.1")
        self.site.seen.clear()

    def patch(self, target, name, value):
        patch = mock.patch.object(target, name, value)
        patch.start()
        self.addCleanup(patch.stop)

    def configure(self, urls, mode="auto", retries=2):
        self.patch(settings, "proxy_urls", urls)
        self.patch(settings, "proxy_mode", mode)
        self.patch(settings, "proxy_retries", retries)

    def test_one_route_uses_one_session_and_a_new_route_gets_a_new_one(self):
        page = run(self.site.base + "/hop", proxy="on")
        self.assertEqual((page["markdown"], page["route"]["proxy"], page["route"]["attempts"]), ("Arrived", "proxy-1", 1))
        first = {session_of(user) for user in self.proxy.users()}
        self.assertEqual(len(first), 1, "the redirect stays on the session")
        self.assertRegex(first.pop(), r"^[0-9a-f]{8}$")
        self.assertTrue(all(line.startswith(f"CONNECT 127.0.0.1:{self.site.server_port} ") for line, _ in self.proxy.seen))
        self.assertTrue(all(user.endswith(":" + PASSWORD) for user in self.proxy.users()))

        self.proxy.seen.clear()
        with self.assertRaisesRegex(errors.Blocked, "HTTP 403") as raised:
            run(self.site.base + "/refused", proxy="on")
        sessions = [session_of(user) for user in self.proxy.users()]
        # Two proxy sessions. On each one: the browser, then the two link-preview agents.
        self.assertEqual(len(sessions), 6)
        self.assertEqual(len(set(sessions[:3])), 1)
        self.assertEqual(len(set(sessions[3:])), 1)
        self.assertNotEqual(sessions[0], sessions[3])
        self.assertEqual(raised.exception.route, {"browser": "safari", "agent": "imessage", "proxy": "proxy-1", "challenge": False, "attempts": 6})

    def test_country_is_filled_in(self):
        self.configure([f"http://user-country-{{country}}-session-{{session}}:{PASSWORD}@127.0.0.1:{self.proxy.port}"])
        self.assertEqual(run(self.site.base + "/page", proxy="on", proxy_country="de")["markdown"], "Arrived")
        self.assertRegex(self.proxy.users()[0], rf"^user-country-de-session-[0-9a-f]{{8}}:{PASSWORD}$")
        with self.assertRaisesRegex(errors.InvalidRequest, "set proxy_country"):
            run(self.site.base + "/page", proxy="on")
        with self.assertRaisesRegex(errors.InvalidRequest, "two-letter"):
            run(self.site.base + "/page", proxy="on", proxy_country="germany")
        self.configure([self.entry])
        with self.assertRaisesRegex(errors.InvalidRequest, "no proxy entry has {country}"):
            run(self.site.base + "/page", proxy="on", proxy_country="de")

    def test_auth_failure_moves_to_the_next_session(self):
        refused = []
        self.proxy.refuse = lambda user: not refused and not refused.append(user)
        page = run(self.site.base + "/page", proxy="on")
        self.assertEqual((page["markdown"], page["route"]["proxy"], page["route"]["attempts"]), ("Arrived", "proxy-1", 2))
        self.assertNotEqual(session_of(self.proxy.users()[0]), session_of(self.proxy.users()[1]))

    def test_last_failure_at_the_proxy_gives_proxy_error(self):
        self.proxy.refuse = lambda user: True
        with self.assertRaises(errors.ProxyError) as raised:
            run(self.site.base + "/page", proxy="on")
        error = raised.exception
        self.assertEqual((error.code, error.http_status, error.status_code), ("proxy_error", 502, 407))
        self.assertEqual(error.route["attempts"], 2, "the link-preview agents are not tried on a session that failed")
        self.assertEqual(self.site.seen, [])
        # With proxy=auto, the direct route is first. Its block does not hide the proxy failure.
        with self.assertRaisesRegex(errors.ProxyError, "The direct route also failed: could not load the page: HTTP 403"):
            run(self.site.base + "/refused", fallbacks=False)

    def test_proxy_that_is_down_gives_proxy_error(self):
        with socket.socket() as closed:
            closed.bind(("127.0.0.1", 0))
            self.configure([f"http://user-session-{{session}}:{PASSWORD}@127.0.0.1:{closed.getsockname()[1]}"])
        with self.assertRaises(errors.ProxyError) as raised:
            run(self.site.base + "/page", proxy="on")
        self.assertNotIn("127.0.0.1", raised.exception.message)

    def test_credentials_never_appear_in_responses_or_logs(self):
        shown = []
        with self.assertLogs("scraper", level="DEBUG") as logs:
            shown.append(json.dumps(run(self.site.base + "/page", proxy="on", formats=["markdown", "html", "json", "links"])))
            self.proxy.refuse = lambda user: True
            for path, options in [("/page", {"proxy": "on"}), ("/refused", {})]:
                with self.assertRaises(errors.ScrapeError) as raised:
                    run(self.site.base + path, **options)
                shown.append(json.dumps([raised.exception.message, raised.exception.route]))
        shown.extend(str(record.msg) for record in logs.records)
        self.assertTrue(any("proxy-1" in text for text in shown))
        for text in shown:
            for secret in (PASSWORD, "user-session", f"127.0.0.1:{self.proxy.port}", f":{self.proxy.port}"):
                self.assertNotIn(secret, text)

    def test_private_targets_are_still_rejected(self):
        with self.assertRaisesRegex(errors.ForbiddenAddress, "127.0.0.2 is not a public address"):
            run(f"http://127.0.0.2:{self.site.server_port}/page", proxy="on")
        self.assertEqual(self.proxy.seen, [], "the request did not reach the proxy")
        with self.assertRaisesRegex(errors.ForbiddenAddress, "127.0.0.2 is not a public address"):
            run(self.site.base + "/away", proxy="on")

    def test_no_pin_through_a_proxy(self):
        seen = []
        request = requests.Session.request

        def spy(session, *args, **options):
            seen.append((dict(session.curl_options), options.get("proxy")))
            return request(session, *args, **options)

        # The local DNS gives an address that leads nowhere. The proxy resolves the host itself.
        real = socket.getaddrinfo

        def getaddrinfo(host, port, *args, **options):
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.215.14", port))] if host == "site.test" else real(host, port, *args, **options)

        self.proxy.upstream = self.site.server_port
        self.patch(addresses, "public", lambda ip: ip in ("127.0.0.1", "93.184.215.14"))
        with mock.patch.object(requests.Session, "request", spy), mock.patch.object(addresses.socket, "getaddrinfo", getaddrinfo):
            self.assertEqual(run("http://site.test/page", proxy="on")["markdown"], "Arrived")
        self.assertEqual(self.proxy.seen[0][0], "CONNECT site.test:80 HTTP/1.1")
        options, used = seen[0]
        self.assertNotIn(CurlOpt.RESOLVE, options)
        self.assertEqual(options[CurlOpt.HTTPPROXYTUNNEL], 1)
        self.assertRegex(used, rf"^http://user-session-[0-9a-f]{{8}}:{PASSWORD}@127\.0\.0\.1:{self.proxy.port}$")

    def test_route_order(self):
        # The direct route gets a block. The proxy leads to a site that does not block.
        self.proxy.upstream = self.site.server_port
        target = self.blocking.base + "/via-proxy"
        page = run(target, fallbacks=False)
        self.assertEqual((page["markdown"], page["route"]["proxy"], page["route"]["attempts"]), ("Through the proxy", "proxy-1", 2))
        with self.assertRaisesRegex(errors.Blocked, "HTTP 403"):
            run(target, fallbacks=False, proxy="off")
        self.proxy.seen.clear()
        self.assertEqual(run(self.site.base + "/page")["route"]["proxy"], None)
        self.assertEqual(self.proxy.seen, [], "a direct success does not use the proxy")
        page = run(target)
        self.assertEqual((page["route"]["proxy"], page["route"]["agent"], page["route"]["attempts"]), ("proxy-1", None, 4))

    def test_proxy_mode_is_the_default_of_the_request(self):
        self.configure([self.entry], mode="always")
        self.assertEqual(run(self.site.base + "/page")["route"]["proxy"], "proxy-1")
        self.assertEqual(run(self.site.base + "/page", proxy="off")["route"]["proxy"], None)
        self.configure([self.entry], mode="off")
        self.assertEqual(run(self.site.base + "/page")["route"]["proxy"], None)
        self.assertEqual(run(self.site.base + "/page", proxy="on")["route"]["proxy"], "proxy-1")
        self.configure([])
        with self.assertRaisesRegex(errors.InvalidRequest, "the server has no proxies"):
            run(self.site.base + "/page", proxy="on")

    def test_entries_in_round_robin_order(self):
        other = ConnectProxy()
        self.addCleanup(other.stop)
        self.configure([self.entry, f"http://user-session-{{session}}:{PASSWORD}@127.0.0.1:{other.port}"])
        self.assertEqual([run(self.site.base + "/page", proxy="on")["route"]["proxy"] for _ in range(3)], ["proxy-1", "proxy-2", "proxy-1"])
        self.assertEqual((len(self.proxy.seen), len(other.seen)), (2, 1))


class Pools(unittest.TestCase):
    def test_entries_are_checked(self):
        for url in ["ftp://user:secret-word@proxy.test:21", "proxy.test:8080", "http://", "http://user:secret-word@proxy.test:port"]:
            with self.subTest(url), self.assertRaises(ConfigError) as raised:
                proxy.Pool([url])
            self.assertNotIn("secret-word", str(raised.exception))
        self.assertEqual(len(proxy.Pool(["http://a.test:1", "https://b.test:2", "socks5://c.test:3", "socks5h://d.test:4"]).entries), 4)

    def test_session_hides_its_secrets(self):
        session = proxy.Pool(["http://user-{session}:pass%40word@gate.proxy.test:7000"]).session()
        text = session.mask(f"Failed to connect to gate.proxy.test port 7000 as {session.url} with pass@word")
        self.assertEqual(text, "Failed to connect to proxy-1 port 7000 as proxy-1 with proxy-1")
        self.assertEqual(session.label, "proxy-1")

    def test_warnings_at_start(self):
        with self.assertLogs("scraper", level="WARNING") as logs:
            proxy.Pool(["http://user:secret-word@127.0.0.1:7000"]).warn()
        text = " ".join(record.getMessage() for record in logs.records)
        self.assertIn("no PROXY_URLS entry has {session}", text)
        self.assertIn("proxy-1 resolves to a private address", text)
        self.assertNotIn("secret-word", text)


if __name__ == "__main__":
    unittest.main()
