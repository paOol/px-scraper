"""The public-IP rule and the IP pin. Ported from sharp-search src/fetch.py (MIT).

Only public IPs are reached. The host of each request is resolved here and checked, and curl is
pinned to the checked IP so that it never does its own DNS lookup. Without the pin, a DNS-rebinding
host can give a public IP to the check and a private IP to curl.
"""

import ipaddress
import re
import socket
from urllib.parse import quote, urlsplit

from .errors import DnsError, ForbiddenAddress, InvalidUrl

MAX_URL = 2048
NAT64 = ipaddress.ip_network("64:ff9b::/96")
# Python's URL parser drops tabs and newlines without an error, and curl does not. Reject them, so that
# the two parsers can never read two different hosts from one URL.
UNSAFE = re.compile(r"[\x00-\x1f\x7f\\]")
# The characters that stay as they are in a path or a query. "%" is there so that escapes stay escapes.
KEPT = "/%:@!$&'()*+,;=~-._?[]"


def public(ip):
    ip = ipaddress.ip_address(ip.split("%")[0])
    ip = getattr(ip, "ipv4_mapped", None) or ip
    if ip in NAT64:
        ip = ipaddress.ip_address(int(ip) & 0xFFFFFFFF)
    return ip.is_global and not ip.is_multicast


def normalize(address):
    """Check a URL and write it in one fixed form: (url, host, port). curl gets the URL in this form."""
    if not isinstance(address, str) or len(address) > MAX_URL:
        raise InvalidUrl(f"the URL is longer than {MAX_URL} characters")
    address = address.strip()
    if UNSAFE.search(address):
        raise InvalidUrl("the URL has a backslash or a control character")
    try:
        parts = urlsplit(address)
        port = parts.port
        host = parts.hostname
    except ValueError:
        parts = host = port = None
    if parts is None or parts.scheme not in ("http", "https") or not host:
        raise InvalidUrl(f"not an http(s) URL: {address[:200]}")
    if parts.username is not None or parts.password is not None:
        raise InvalidUrl("a URL with user info is not allowed")
    if port == 0:
        raise InvalidUrl(f"not an http(s) URL: {address[:200]}")
    if ":" not in host:
        try:
            host = host.encode("idna").decode("ascii") if not host.isascii() else host
        except UnicodeError:
            raise InvalidUrl(f"not an http(s) URL: {address[:200]}") from None
        if not re.fullmatch(r"[a-z0-9._-]+", host):
            raise InvalidUrl(f"not an http(s) URL: {address[:200]}")
    default = 443 if parts.scheme == "https" else 80
    port = port or default
    netloc = (f"[{host}]" if ":" in host else host) + ("" if port == default else f":{port}")
    path = quote(parts.path or "/", safe=KEPT)
    query = "?" + quote(parts.query, safe=KEPT) if parts.query else ""
    return f"{parts.scheme}://{netloc}{path}{query}", host, port


def resolve(host, port):
    """The IP for a host, after the public-IP rule."""
    try:
        found = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except (OSError, UnicodeError):
        found = []
    if not found:
        raise DnsError(f"could not resolve {host}")
    # Containers often have no IPv6 route.
    ip = min((info[4][0] for info in found), key=lambda ip: ":" in ip)
    if not public(ip):
        raise ForbiddenAddress(f"{host} is not a public address")
    return ip


def pin_entry(ip, port):
    """A CURLOPT_RESOLVE entry that sends every host on this port to the checked IP."""
    return f"*:{port}:{f'[{ip}]' if ':' in ip else ip}"


def same(first, second):
    """True if two IP strings are the same address."""
    try:
        return ipaddress.ip_address(first.split("%")[0]) == ipaddress.ip_address(second.split("%")[0])
    except ValueError:
        return False
