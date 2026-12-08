"""Proxy routes, through the local CONNECT proxy in tests/site.py."""

import json
import re
import socket
import unittest
from unittest import mock

from curl_cffi import CurlOpt, requests

from app import addresses, errors, proxy, proxyempire, scrape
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
        with self.assertRaisesRegex(errors.InvalidRequest, "no proxy entry takes a country"):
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
        self.assertIn("no proxy entry keeps one exit IP", text)
        self.assertIn("proxy-1 resolves to a private address", text)
        self.assertNotIn("secret-word", text)


    def test_account_and_urls_in_one_pool(self):
        account = proxyempire.from_env(LOGIN)
        pool = proxy.Pool(["http://user-{session}:secret-word@gate.proxy.test:7000"], account)
        self.assertEqual([pool.session().label for _ in range(3)], ["proxyempire", "proxy-1", "proxyempire"])
        # The account takes a country. The URL has no {country}, so it does not.
        self.assertEqual([pool.session("de").label for _ in range(2)], ["proxyempire", "proxyempire"])
        with mock.patch.object(settings, "proxyempire", account):
            first = proxy.pool()
            self.assertEqual(([entry.label for entry in first.entries], proxy.pool()), (["proxyempire"], first))
        self.assertEqual(proxy.pool().entries, [], "a changed setting gives a new pool")

    def test_account_warnings_at_start(self):
        for rotation, warned in [("connection", True), ("request", False), ("sticky", False)]:
            account = proxyempire.from_env({**LOGIN, "PROXYEMPIRE_SERVER": "127.0.0.1:7000", "PROXYEMPIRE_ROTATION": rotation})
            with self.subTest(rotation), self.assertLogs("scraper", level="WARNING") as logs:
                proxy.Pool([], account).warn()
            text = " ".join(record.getMessage() for record in logs.records)
            self.assertEqual("no proxy entry keeps one exit IP" in text, warned)
            self.assertIn("proxyempire resolves to a private address", text)
            self.assertNotIn(PASSWORD, text)


LOGIN = {"PROXYEMPIRE_USERNAME": "r_user", "PROXYEMPIRE_PASSWORD": PASSWORD}
SID = r"[a-z0-9]{8}"


def account(**options):
    """The account for the login and these settings: account(session_ttl=30) sets PROXYEMPIRE_SESSION_TTL."""
    return proxyempire.from_env({**LOGIN, **{"PROXYEMPIRE_" + name.upper(): str(value) for name, value in options.items()}})


class ProxyEmpire(unittest.TestCase):
    """A ProxyEmpire account, with the local CONNECT proxy in the place of the gateway."""

    @classmethod
    def setUpClass(cls):
        cls.site = SiteServer()

    @classmethod
    def tearDownClass(cls):
        cls.site.stop()

    def setUp(self):
        self.proxy = ConnectProxy()
        self.addCleanup(self.proxy.stop)
        for name, value in [("proxy_urls", []), ("proxy_mode", "auto"), ("proxy_retries", 2)]:
            self.patch(settings, name, value)
        self.patch(addresses, "public", lambda ip: ip == "127.0.0.1")

    def patch(self, target, name, value):
        patch = mock.patch.object(target, name, value)
        patch.start()
        self.addCleanup(patch.stop)

    def configure(self, **options):
        self.patch(settings, "proxyempire", account(server=f"127.0.0.1:{self.proxy.port}", **options))

    def users(self, path="/page", **options):
        """Scrape one page through the proxy. Returns the user names that the proxy got, without the password."""
        self.proxy.seen.clear()
        page = run(self.site.base + path, proxy="on", **options)
        self.assertEqual((page["markdown"], page["route"]["proxy"]), ("Arrived", "proxyempire"))
        self.assertTrue(all(user.endswith(":" + PASSWORD) for user in self.proxy.users()))
        return [user[:-len(PASSWORD) - 1] for user in self.proxy.users()]

    def test_login_alone_gives_a_new_session_to_each_scrape(self):
        self.configure()
        seen = []
        for _ in range(3):
            users = set(self.users("/hop"))
            self.assertEqual(len(users), 1, "the redirect stays on the session")
            seen.append(users.pop())
        for user in seen:
            self.assertRegex(user, rf"^r_user-sid-{SID}$")
        self.assertEqual(len(set(seen)), 3)

    def test_a_new_session_after_a_failure(self):
        self.configure()
        refused = []
        self.proxy.refuse = lambda user: not refused and not refused.append(user)
        page = run(self.site.base + "/page", proxy="on")
        self.assertEqual((page["route"]["proxy"], page["route"]["attempts"]), ("proxyempire", 2))
        self.assertEqual(len(set(self.proxy.users())), 2)

    def test_location(self):
        self.configure(country="US", region="California", city=" Los  Angeles ", isp="AT&T Internet", asn="AS7922", zip="90210", os="Windows")
        place = "country-us-region-california-city-los+angeles-isp-at&t+internet-asn-7922-zip-90210-os-windows"
        self.assertRegex(self.users()[0], rf"^r_user-{re.escape(place)}-sid-{SID}$")
        self.assertRegex(self.users(proxy_country="US")[0], rf"^r_user-{re.escape(place)}-sid-{SID}$")
        # A different country replaces the location. The region and the city belong to the configured country.
        self.assertRegex(self.users(proxy_country="DE")[0], rf"^r_user-country-de-os-windows-sid-{SID}$")
        self.configure()
        self.assertRegex(self.users(proxy_country="fr")[0], rf"^r_user-country-fr-sid-{SID}$")

    def test_rotation_for_each_connection(self):
        self.configure(rotation="connection", country="us")
        self.assertEqual(set(self.users() + self.users()), {"r_user-country-us"})

    def test_sticky_sessions(self):
        self.configure(rotation="sticky", sessions=2, session_ttl=30)
        first = [self.users()[0] for _ in range(4)]
        for user in first:
            self.assertRegex(user, rf"^r_user-sid-{SID}-ttl-30m$")
        self.assertEqual((first[0], first[1], len(set(first))), (first[2], first[3], 2))
        # A different location has its own sessions.
        there = [self.users(proxy_country="de")[0] for _ in range(4)]
        self.assertEqual(len(set(there)), 2)
        self.assertFalse({user.split("-sid-")[1] for user in there} & {user.split("-sid-")[1] for user in first})
        self.assertEqual({self.users()[0] for _ in range(2)}, set(first), "the sessions of the first location are still there")

    def test_sticky_session_is_replaced_after_a_block(self):
        self.configure(rotation="sticky")
        kept = self.users()[0]
        self.assertEqual(self.users()[0], kept)
        self.proxy.seen.clear()
        with self.assertRaisesRegex(errors.Blocked, "HTTP 403"):
            run(self.site.base + "/refused", proxy="on")
        blocked = [user.split(":")[0] for user in self.proxy.users()]
        # The first session had the old ID. The block replaced it, so the second session of the scrape had a new one.
        self.assertEqual((blocked[0], len(set(blocked))), (kept, 2))
        after = self.users()[0]
        self.assertNotIn(after, blocked)
        self.assertEqual(self.users()[0], after)

    def test_sticky_session_is_replaced_after_a_failure_at_the_proxy(self):
        self.configure(rotation="sticky")
        kept = self.users()[0]
        refused = []
        self.proxy.refuse = lambda user: not refused and not refused.append(user)
        self.assertNotEqual(self.users()[-1], kept)
        self.assertEqual(refused, [f"{kept}:{PASSWORD}"])

    def test_wrong_login_gives_advice(self):
        self.configure()
        self.proxy.refuse = lambda user: True
        with self.assertRaises(errors.ProxyError) as raised:
            run(self.site.base + "/page", proxy="on")
        error = raised.exception
        self.assertEqual((error.status_code, error.route["proxy"]), (407, "proxyempire"))
        self.assertRegex(error.message, r"^proxyempire failed: .*407.*\. ProxyEmpire answers 407 when the login is wrong: check PROXYEMPIRE_USERNAME")

    def test_login_reaches_the_gateway_and_no_other_place(self):
        password = "p@ss:w/rd+%41 1"
        self.patch(settings, "proxyempire", proxyempire.from_env({
            "PROXYEMPIRE_USERNAME": "r_user", "PROXYEMPIRE_PASSWORD": password, "PROXYEMPIRE_SERVER": f"127.0.0.1:{self.proxy.port}", "PROXYEMPIRE_CITY": "Los Angeles"}))
        shown = []
        with self.assertLogs("scraper", level="DEBUG") as logs:
            shown.append(json.dumps(run(self.site.base + "/page", proxy="on", formats=["markdown", "html", "json", "links"])))
            self.assertRegex(self.proxy.users()[0], rf"^r_user-city-los\+angeles-sid-{SID}:{re.escape(password)}$")
            self.proxy.refuse = lambda user: True
            with self.assertRaises(errors.ProxyError) as raised:
                run(self.site.base + "/page", proxy="on")
            shown.append(json.dumps([raised.exception.message, raised.exception.route]))
        shown.extend(str(record.msg) for record in logs.records)
        self.assertTrue(any("proxyempire" in text for text in shown))
        for text in shown:
            for secret in (password, "p@ss", "r_user", "los+angeles", f":{self.proxy.port}"):
                self.assertNotIn(secret, text)


class Accounts(unittest.TestCase):
    """The settings of a ProxyEmpire account, and the user name that each proxy type gets."""

    def test_no_login_gives_no_account(self):
        self.assertIsNone(proxyempire.from_env({}))
        self.assertIsNone(proxyempire.from_env({"PROXYEMPIRE_USERNAME": " ", "PROXYEMPIRE_COUNTRY": "", "PROXY_URLS": "http://a.test:1"}))
        # The other settings can stay in place while the login is empty.
        self.assertIsNone(proxyempire.from_env({"PROXYEMPIRE_TYPE": "mobile", "PROXYEMPIRE_COUNTRY": "us", "PROXYEMPIRE_ROTATION": "sticky"}))

    def test_defaults(self):
        found = account()
        self.assertEqual((found.type, found.host, found.port, found.protocol, found.rotation, found.sessions, found.ttl), ("residential", "v2.proxyempire.io", 5000, "http", "request", 1, None))
        self.assertEqual(found.place(), dict.fromkeys(proxyempire.LOCATION))
        self.assertEqual(found.url("a1b2c3d4"), f"http://r_user-sid-a1b2c3d4:{PASSWORD}@v2.proxyempire.io:5000")
        self.assertEqual(found.describe(), {"type": "residential", "rotation": "request"})

    def test_user_names_by_type(self):
        full = {"country": "us", "region": "california", "city": "los angeles", "isp": "at&t internet", "asn": "7922", "zip": "90210", "os": "windows"}
        for type in ("residential", "mobile"):
            found = account(type=type, rotation="sticky", session_ttl=120, **full)
            self.assertEqual((found.host, found.port), ("v2.proxyempire.io", 5000))
            self.assertEqual(found.user("a1b2c3d4"), "r_user-country-us-region-california-city-los+angeles-isp-at&t+internet-asn-7922-zip-90210-os-windows-sid-a1b2c3d4-ttl-120m")
            self.assertRegex(found.session_id(), rf"^{SID}$")
        self.assertEqual(account(asn="7922", os="windows").user(), "r_user-asn-7922-os-windows")

        found = account(type="datacenter", country="US", rotation="sticky", session_ttl=10)
        self.assertEqual((found.host, found.port), ("datacenter.proxyempire.io", 9000))
        self.assertEqual((found.user(), found.user("12345678")), ("r_user-us", "r_user-us-sid-12345678-ttl-10m"))
        self.assertRegex(found.session_id(), r"^[0-9]{8}$")
        # The datacenter gateway has its own name for the United Kingdom, and its own word for no country.
        self.assertEqual((account(type="datacenter", country="GB").user(), found.user(country="gb"), found.user(country="de")), ("r_user-uk", "r_user-uk", "r_user-de"))
        self.assertEqual((account(type="datacenter").user(), account(type="datacenter").user("12345678")), ("r_user", "r_user-any-sid-12345678"))
        self.assertEqual(account(country="GB").user(), "r_user-country-gb")

        found = account(type="unlimited", country="us")
        self.assertEqual((found.host, found.port, found.user("a1b2c3d4")), ("unlimited.proxyempire.io", 5000, "r_user-country-us-sid-a1b2c3d4"))

        for type, server in [("static", "static.proxyempire.io"), ("dedicated-mobile", "mobdedi.proxyempire.io")]:
            found = proxyempire.from_env({**LOGIN, "PROXYEMPIRE_USERNAME": "user_203.0.113.7", "PROXYEMPIRE_TYPE": type})
            self.assertEqual((found.host, found.port, found.rotation, found.takes_country), (server, 9000, None, False))
            self.assertEqual(found.url(), f"http://user_203.0.113.7:{PASSWORD}@{server}:9000")
            self.assertEqual(found.describe()["rotation"], "fixed")
            session = proxy.Pool([], found).session()
            self.assertEqual((session.url, session.sticky), (found.url(), ()))

    def test_server_and_protocol(self):
        for env, expected in [
            ({"SERVER": "gate.test"}, ("http", "gate.test", 5000)), ({"SERVER": "gate.test:7000"}, ("http", "gate.test", 7000)),
            ({"SERVER": "http://Gate.test:7000/"}, ("http", "gate.test", 7000)), ({"SERVER": "socks5h://gate.test"}, ("socks5h", "gate.test", 5000)),
            ({"PROTOCOL": "SOCKS5"}, ("socks5", "v2.proxyempire.io", 5000)), ({"SERVER": "socks5://gate.test:1", "PROTOCOL": "socks5"}, ("socks5", "gate.test", 1)),
            ({"TYPE": "datacenter", "SERVER": "gate.test"}, ("http", "gate.test", 9000)),
        ]:
            with self.subTest(env):
                found = proxyempire.from_env({**LOGIN, **{"PROXYEMPIRE_" + name: value for name, value in env.items()}})
                self.assertEqual((found.protocol, found.host, found.port), expected)
                self.assertTrue(found.url().startswith(f"{expected[0]}://r_user:"))

    def test_values_that_the_service_cannot_use(self):
        for env, part in [
            ({"PASSWORD": ""}, "must both be set"), ({"USERNAME": ""}, "must both be set"),
            ({"USER": "r_user"}, "PROXYEMPIRE_USER is not a setting"), ({"USERNAME": "", "PASSWORD": "", "HOST": "gate.test"}, "PROXYEMPIRE_HOST is not a setting"),
            ({"TTL": "30"}, "PROXYEMPIRE_TTL is not a setting"), ({"TYPE": "fast"}, "PROXYEMPIRE_TYPE must be one of residential"),
            ({"USERNAME": "r_user-country-us"}, "the user name alone"), ({"USERNAME": "r_user-sid-a1b2c3d4"}, "the user name alone"),
            ({"SERVER": f"http://r_user:{PASSWORD}@v2.proxyempire.io:5000"}, "host:port without a login"), ({"SERVER": "gate.test:port"}, "host:port"),
            ({"SERVER": "gate.test/path"}, "host:port"), ({"PROTOCOL": "https"}, "must be one of http, socks5, socks5h"), ({"SERVER": "ftp://gate.test"}, "must be one of http"),
            ({"SERVER": "socks5://gate.test", "PROTOCOL": "http"}, "two different protocols"),
            ({"ROTATION": "never"}, "PROXYEMPIRE_ROTATION must be one of request, connection, sticky"),
            ({"SESSIONS": "2"}, "needs PROXYEMPIRE_ROTATION=sticky"), ({"ROTATION": "connection", "SESSION_TTL": "30"}, "needs PROXYEMPIRE_ROTATION=sticky"),
            ({"ROTATION": "sticky", "SESSIONS": "0"}, "whole number from 1"), ({"ROTATION": "sticky", "SESSIONS": "two"}, "whole number"),
            ({"ROTATION": "sticky", "SESSION_TTL": "121"}, "from 1 to 120"), ({"ROTATION": "sticky", "SESSION_TTL": "30m"}, "from 1 to 120"),
            ({"TYPE": "unlimited", "ROTATION": "sticky", "SESSION_TTL": "30"}, "no session timer"),
            ({"COUNTRY": "usa"}, "two-letter"), ({"OS": "ios"}, "PROXYEMPIRE_OS must be one of windows"), ({"ASN": "comcast"}, "PROXYEMPIRE_ASN must be a number"),
            ({"ZIP": "90210"}, "PROXYEMPIRE_ZIP needs PROXYEMPIRE_COUNTRY"),
            ({"TYPE": "datacenter", "CITY": "berlin"}, "this type accepts country"), ({"TYPE": "unlimited", "OS": "windows"}, "this type accepts country"),
            ({"TYPE": "static", "COUNTRY": "us"}, "this type accepts no location"), ({"TYPE": "static", "ROTATION": "sticky"}, "one fixed IP"),
            ({"TYPE": "dedicated_mobile", "SESSIONS": "2"}, "one fixed IP"),
        ]:
            with self.subTest(env), self.assertRaises(ValueError) as raised:
                proxyempire.from_env({**LOGIN, **{"PROXYEMPIRE_" + name: value for name, value in env.items()}})
            self.assertIn(part, str(raised.exception))
            self.assertNotIn(PASSWORD, str(raised.exception))


if __name__ == "__main__":
    unittest.main()
