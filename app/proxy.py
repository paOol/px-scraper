"""The proxy pool: entries from PROXY_URLS, sticky sessions, and credential masks.

Proxy URLs come only from server configuration. curl connects to a proxy without the public-IP rule,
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

from . import addresses
from .config import ConfigError, settings
from .errors import InvalidRequest

log = logging.getLogger("scraper")

SCHEMES = ("http", "https", "socks5", "socks5h")
SESSION = "{session}"
COUNTRY = "{country}"


@dataclass(frozen=True)
class ProxySession:
    """One proxy entry with its placeholders filled in. One session keeps one exit IP."""

    label: str  # "proxy-<n>": the entry's position in PROXY_URLS. Logs and responses show only this.
    url: str
    secrets: tuple  # the strings that must never appear in a log or a response

    def mask(self, text):
        for secret in self.secrets:
            text = text.replace(secret, self.label)
        return text


class Pool:
    def __init__(self, urls):
        self.entries = []
        for number, url in enumerate(urls, 1):
            try:
                parts = urlsplit(url.replace(SESSION, "s").replace(COUNTRY, "cc"))
                valid = parts.scheme in SCHEMES and bool(parts.hostname) and (parts.port or 1) > 0
            except ValueError:
                valid = False
            if not valid:
                # The message does not show the URL, because it can hold a password.
                raise ConfigError(f"PROXY_URLS entry {number} is not a valid proxy URL. Schemes: {', '.join(SCHEMES)}")
            self.entries.append((f"proxy-{number}", url))
        self._next = itertools.count()
        self._lock = threading.Lock()

    def __bool__(self):
        return bool(self.entries)

    def usable(self, country):
        """The entries for a request. With a country, only the entries that have {country}."""
        if country:
            found = [entry for entry in self.entries if COUNTRY in entry[1]]
            if not found:
                raise InvalidRequest("proxy_country is set, but no proxy entry has {country}")
            return found
        return [entry for entry in self.entries if COUNTRY not in entry[1]]

    def session(self, country=None):
        """A new session on the next entry, in round-robin order."""
        entries = self.usable(country)
        if not entries:
            raise InvalidRequest("every proxy entry has {country}: set proxy_country")
        with self._lock:
            label, url = entries[next(self._next) % len(entries)]
        # Most providers read a session ID from the user name to keep one exit IP. Some accept only 8 letters or digits.
        url = url.replace(SESSION, secrets.token_hex(4)).replace(COUNTRY, country or "")
        parts = urlsplit(url)
        hidden = {url, parts.netloc, parts.hostname, parts.username, parts.password, unquote(parts.username or ""), unquote(parts.password or "")}
        # A very short string is not replaced, because that would also change other words of a message.
        return ProxySession(label, url, tuple(sorted((secret for secret in hidden if secret and len(secret) >= 4), key=len, reverse=True)))

    def warn(self):
        """Write warnings about the configuration to the log. Call this once at start."""
        if self.entries and not any(SESSION in url for _, url in self.entries):
            log.warning("no PROXY_URLS entry has {session}: if the proxy changes the exit IP for each request, bot-check cookies can fail")
        for label, url in self.entries:
            parts = urlsplit(url.replace(SESSION, "s").replace(COUNTRY, "cc"))
            try:
                found = socket.getaddrinfo(parts.hostname, parts.port or 1080, type=socket.SOCK_STREAM)
            except (OSError, UnicodeError):
                log.warning("%s does not resolve", label)
                continue
            if not all(addresses.public(info[4][0]) for info in found):
                log.warning("%s resolves to a private address: requests through it can reach your network", label)


_pool = None
_pool_lock = threading.Lock()


def pool():
    """The pool for PROXY_URLS. It is built again when a test changes the setting."""
    global _pool
    with _pool_lock:
        if _pool is None or [url for _, url in _pool.entries] != settings.proxy_urls:
            _pool = Pool(settings.proxy_urls)
        return _pool


def country(value):
    """A checked proxy_country, or None."""
    if value is None or value == "":
        return None
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z]{2}", value):
        raise InvalidRequest("proxy_country must be a two-letter country code")
    return value
