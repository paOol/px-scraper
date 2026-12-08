"""The proxy pool: the ProxyEmpire account, the entries of PROXY_URLS, sessions, and credential masks.

Proxies come only from server configuration. curl connects to a proxy without the public-IP rule,
so a proxy URL from a request would let a caller reach internal addresses.
"""

import itertools
import logging
import re
import secrets
import socket
import threading
from dataclasses import dataclass
from urllib.parse import unquote, urlsplit

from . import addresses, proxyempire
from .config import ConfigError, settings
from .errors import InvalidRequest

log = logging.getLogger("scraper")

SCHEMES = ("http", "https", "socks5", "socks5h")
SESSION = "{session}"
COUNTRY = "{country}"


@dataclass(frozen=True)
class ProxySession:
    """One proxy entry with its session and its country filled in. One session keeps one exit IP."""

    label: str  # "proxyempire", or "proxy-<n>" for entry n of PROXY_URLS. Logs and responses show only this.
    url: str
    secrets: tuple  # the strings that must never appear in a log or a response
    advice: tuple = ()  # (HTTP status from the proxy, text for the error message)
    sticky: tuple = ()  # (location, session ID) of a session that the pool keeps for the next scrapes

    def mask(self, text):
        for secret in self.secrets:
            text = text.replace(secret, self.label)
        return text

    def explain(self, status):
        """The end of an error message for a failure at the proxy with this HTTP status, or ""."""
        return next((f". {text}" for code, text in self.advice if code == status), "")


def hidden(url, *more):
    """The strings of a proxy URL that must never appear in a log or a response, the longest first."""
    parts = urlsplit(url)
    found = {url, parts.netloc, parts.hostname, parts.username, parts.password, unquote(parts.username or ""), unquote(parts.password or ""), *more}
    # A very short string is not replaced, because that would also change other words of a message.
    return tuple(sorted((secret for secret in found if secret and len(secret) >= 4), key=len, reverse=True))


class Template:
    """One PROXY_URLS entry: a URL with the optional placeholders {session} and {country}."""

    def __init__(self, label, url):
        parts = urlsplit(url.replace(SESSION, "s").replace(COUNTRY, "cc"))
        if parts.scheme not in SCHEMES or not parts.hostname or (parts.port or 1) <= 0:
            raise ValueError("not a proxy URL")
        self.label, self.url = label, url
        self.address = (parts.hostname, parts.port or 1080)
        self.sticks = SESSION in url  # one session keeps one exit IP

    def takes(self, country):
        """An entry with {country} is only for the requests that give a country."""
        return (COUNTRY in self.url) == bool(country)

    def open(self, country):
        # Most providers read a session ID from the user name to keep one exit IP. Some accept only 8 letters or digits.
        url = self.url.replace(SESSION, secrets.token_hex(4)).replace(COUNTRY, country or "")
        return ProxySession(self.label, url, hidden(url))

    def retire(self, session):
        pass


class Provider:
    """The ProxyEmpire account as one entry. app/proxyempire.py builds the user name of each session."""

    label = "proxyempire"

    def __init__(self, account):
        self.account = account
        self.address = (account.host, account.port)
        self.sticks = account.rotation != "connection"
        self._held = {}  # sticky rotation: the session IDs in use, for each location
        self._turn = itertools.count()
        self._lock = threading.Lock()

    def takes(self, country):
        return not country or self.account.takes_country

    def open(self, country):
        account, session, sticky = self.account, None, ()
        if account.rotation == "request":
            session = account.session_id()
        elif account.rotation == "sticky":
            # The user name without a session: a session ID is not moved from one location to a different one.
            location = account.user(country=country)
            with self._lock:
                if location not in self._held:
                    self._held[location] = [account.session_id() for _ in range(account.sessions)]
                session = self._held[location][next(self._turn) % account.sessions]
            sticky = (location, session)
        url = account.url(session, country)
        return ProxySession(self.label, url, hidden(url, account.username, account.password), proxyempire.ADVICE, sticky)

    def retire(self, session):
        """Put a new session ID in the place of a sticky one, so that the next scrape gets a new exit IP."""
        if session.sticky:
            location, old = session.sticky
            with self._lock:
                held = self._held.get(location, [])
                if old in held:
                    held[held.index(old)] = self.account.session_id()


class Pool:
    def __init__(self, urls, account=None):
        self.key = (tuple(urls), account)
        self.entries = [Provider(account)] if account else []
        for number, url in enumerate(urls, 1):
            try:
                self.entries.append(Template(f"proxy-{number}", url))
            except ValueError:
                # The message does not show the URL, because it can hold a password.
                raise ConfigError(f"PROXY_URLS entry {number} is not a valid proxy URL. Schemes: {', '.join(SCHEMES)}") from None
        self._next = itertools.count()
        self._lock = threading.Lock()

    def __bool__(self):
        return bool(self.entries)

    def usable(self, country):
        """The entries for a request. With a country, only the entries that can go out in a country."""
        found = [entry for entry in self.entries if entry.takes(country)]
        if country and not found:
            raise InvalidRequest("proxy_country is set, but no proxy entry takes a country")
        return found

    def session(self, country=None):
        """A session on the next entry, in round-robin order."""
        entries = self.usable(country)
        if not entries:
            raise InvalidRequest("every proxy entry has {country}: set proxy_country")
        with self._lock:
            entry = entries[next(self._next) % len(entries)]
        return entry.open(country)

    def retire(self, session):
        """Tell the entry of a session that the session failed at the proxy, or that the site blocked it."""
        for entry in self.entries:
            if entry.label == session.label:
                entry.retire(session)

    def warn(self):
        """Write warnings about the configuration to the log. Call this once at start."""
        if self.entries and not any(entry.sticks for entry in self.entries):
            log.warning("no proxy entry keeps one exit IP for a scrape (PROXYEMPIRE_ROTATION=connection, or no {session} in PROXY_URLS): "
                        "if the proxy changes the exit IP for each request, bot-check cookies can fail")
        for entry in self.entries:
            try:
                found = socket.getaddrinfo(*entry.address, type=socket.SOCK_STREAM)
            except (OSError, UnicodeError):
                log.warning("%s does not resolve", entry.label)
                continue
            if not all(addresses.public(info[4][0]) for info in found):
                log.warning("%s resolves to a private address: requests through it can reach your network", entry.label)


_pool = None
_pool_lock = threading.Lock()


def pool():
    """The pool for the proxy settings. It is built again when a test changes a setting."""
    global _pool
    with _pool_lock:
        if _pool is None or _pool.key != (tuple(settings.proxy_urls), settings.proxyempire):
            _pool = Pool(settings.proxy_urls, settings.proxyempire)
        return _pool


def country(value):
    """A checked proxy_country, or None."""
    if value is None or value == "":
        return None
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z]{2}", value):
        raise InvalidRequest("proxy_country must be a two-letter country code")
    return value
