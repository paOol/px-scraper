"""ProxyEmpire: the gateway of each proxy type, and the parameters that go in the user name.

The facts are from https://proxyempire.io/docs/connection-reference/ as it was on 2026-12-07.
A parameter is `-name-value` after the user name, and the parameters have a fixed order:

    USERNAME-country-us-region-california-city-los+angeles-sid-a1b2c3d4-ttl-30m

Without `-sid-`, the gateway gives a new exit IP to each connection. One `-sid-` value keeps one exit IP.

This module imports nothing from the service, so that app.config can read an account when it is imported.
"""

import re
import secrets
import string
from dataclasses import dataclass, replace
from urllib.parse import quote, urlsplit

PREFIX = "PROXYEMPIRE_"
PROTOCOLS = ("http", "socks5", "socks5h")
ROTATIONS = ("request", "connection", "sticky")
SYSTEMS = ("windows", "macos", "linux", "android")
# The location parameters, in the order of the user name.
LOCATION = ("country", "region", "city", "isp", "asn", "zip", "os")
SETTINGS = ("USERNAME", "PASSWORD", "TYPE", "SERVER", "PROTOCOL", "ROTATION", "SESSIONS", "SESSION_TTL", *(name.upper() for name in LOCATION))
# A user name that already has parameters. The service adds the parameters itself.
PARAMETER = re.compile(r"-(?:country|region|city|isp|asn|zip|os|sid|ttl)-")
LETTERS = string.ascii_lowercase + string.digits
MAX_TTL = 120  # minutes
# What the gateway means with an HTTP status. Error messages show this advice.
ADVICE = (
    (407, "ProxyEmpire answers 407 when the login is wrong: check PROXYEMPIRE_USERNAME and PROXYEMPIRE_PASSWORD, and check PROXYEMPIRE_TYPE, because each proxy type has its own login"),
    (403, "ProxyEmpire accepted the login but did not reach the site. It opens only ports 80 and 443 by default"),
    (502, "ProxyEmpire accepted the login but did not reach the site. It opens only ports 80 and 443 by default"),
)


@dataclass(frozen=True)
class Kind:
    """One proxy type of ProxyEmpire."""

    server: str  # the default gateway
    options: tuple = ()  # the location parameters that the type accepts
    sessions: bool = False  # the type accepts -sid-. A type without it has one fixed IP for each login.
    timer: bool = False  # the type accepts -ttl-
    datacenter: bool = False  # the country code comes straight after the user name, the UK is "uk", and a session ID has only digits


TYPES = {
    "residential": Kind("v2.proxyempire.io:5000", LOCATION, sessions=True, timer=True),
    "mobile": Kind("v2.proxyempire.io:5000", LOCATION, sessions=True, timer=True),
    "datacenter": Kind("datacenter.proxyempire.io:9000", ("country",), sessions=True, timer=True, datacenter=True),
    # The docs show only -country- and -sid- for this type.
    "unlimited": Kind("unlimited.proxyempire.io:5000", ("country",), sessions=True),
    # ISP proxies. The user name ends with the IP itself.
    "static": Kind("static.proxyempire.io:9000"),
    "dedicated_mobile": Kind("mobdedi.proxyempire.io:9000"),
}


@dataclass(frozen=True)
class Account:
    """One ProxyEmpire login and its options. from_env() checks the values: build an account there."""

    username: str
    password: str
    type: str = "residential"
    host: str = "v2.proxyempire.io"
    port: int = 5000
    protocol: str = "http"
    rotation: str | None = "request"  # None for a type with a fixed IP
    sessions: int = 1  # sticky rotation: the session IDs in use at one time
    ttl: int | None = None  # sticky rotation: minutes until the gateway changes the IP of a session
    country: str | None = None
    region: str | None = None
    city: str | None = None
    isp: str | None = None
    asn: str | None = None
    zip: str | None = None
    os: str | None = None

    @property
    def kind(self):
        return TYPES[self.type]

    @property
    def takes_country(self):
        return "country" in self.kind.options

    def describe(self):
        """The account as the start line of the log shows it. No part of the login."""
        return {"type": self.type, "rotation": self.rotation or "fixed"}

    def code(self, country):
        """A country code as the gateway reads it."""
        country = country.lower()
        return "uk" if country == "gb" and self.kind.datacenter else country

    def session_id(self):
        """A new session ID: 8 letters or digits, as the connection reference asks."""
        return "".join(secrets.choice(string.digits if self.kind.datacenter else LETTERS) for _ in range(8))

    def place(self, country=None):
        """The location parameters of one session. `country` is the proxy_country of a request.

        A country that is not the configured one replaces the whole location, because the region,
        the city, the ISP, the ASN, and the ZIP code belong to the configured country.
        """
        country = self.code(country) if country else None
        if country and country != self.country:
            return {"country": country, "os": self.os}
        return {name: getattr(self, name) for name in LOCATION}

    def user(self, session=None, country=None):
        """The user name with its parameters. `session` is a session ID, or None for no -sid-."""
        kind, place, parts = self.kind, self.place(country), [self.username]
        if kind.datacenter:
            # "any" is the gateway's word for no country. It keeps the country apart from the session parameters.
            found = place["country"] or ("any" if session else None)
            parts += [found] if found else []
        else:
            for name in kind.options:
                if place.get(name):
                    parts += [name, place[name]]
        if session:
            parts += ["sid", session]
            if self.ttl:
                parts += ["ttl", f"{self.ttl}m"]
        return "-".join(parts)

    def url(self, session=None, country=None):
        """The proxy URL of one session. The login is percent-encoded: a value can have "&", "+", "@", or ":"."""
        return f"{self.protocol}://{quote(self.user(session, country), safe='')}:{quote(self.password, safe='')}@{self.host}:{self.port}"


def gateway(value, default):
    """(host, port, scheme) of PROXYEMPIRE_SERVER. The scheme is "" if the value has none."""
    scheme, found, rest = value.partition("://")
    if not found:
        scheme, rest = "", value
    try:
        parts = urlsplit("//" + (rest or default))
        host, port = parts.hostname, parts.port or urlsplit("//" + default).port
        plain = not (parts.username or parts.password or parts.path.strip("/") or parts.query or parts.fragment)
    except ValueError:
        host, port, plain = None, None, False
    if not host or not plain:
        # The message does not show the value: a pasted proxy URL holds the password.
        raise ValueError(f"{PREFIX}SERVER must be host:port without a login, for example {default}")
    return host, port, scheme.lower()


def from_env(env):
    """The account of the PROXYEMPIRE_ variables, or None if they are not set.

    Raises ValueError for a value that the service cannot use. No message shows the password.
    """
    def text(name):
        return (env.get(PREFIX + name) or "").strip()

    def number(name, most=None):
        value = text(name)
        if not value:
            return None
        if not value.isascii() or not value.isdecimal() or int(value) < 1 or (most and int(value) > most):
            raise ValueError(f"{PREFIX}{name} must be a whole number from 1{f' to {most}' if most else ''}, not {value!r}")
        return int(value)

    def unused(name, reason):
        return ValueError(f"{PREFIX}{name} has no effect with {reason}")

    unknown = sorted(name for name in env if name.startswith(PREFIX) and name[len(PREFIX):] not in SETTINGS and (env.get(name) or "").strip())
    if unknown:
        # A wrong name would have no effect, and nothing would say so.
        raise ValueError(f"{unknown[0]} is not a setting. The settings: {', '.join(PREFIX + name for name in SETTINGS)}")
    username, password = text("USERNAME"), text("PASSWORD")
    if not username and not password:
        # The other settings can stay in place while the login is empty: that turns ProxyEmpire off.
        return None
    if not username or not password:
        raise ValueError(f"{PREFIX}USERNAME and {PREFIX}PASSWORD must both be set")

    name = text("TYPE").lower().replace("-", "_") or "residential"
    if name not in TYPES:
        raise ValueError(f"{PREFIX}TYPE must be one of {', '.join(TYPES)}, not {name!r}")
    kind = TYPES[name]
    if kind.sessions and PARAMETER.search(username + "-"):
        raise ValueError(f"{PREFIX}USERNAME must be the user name alone, without parameters such as -country-us or -sid-a1b2c3d4. "
                         f"Set those with {PREFIX}COUNTRY, {PREFIX}ROTATION, and the other settings")

    host, port, scheme = gateway(text("SERVER"), kind.server)
    protocol = text("PROTOCOL").lower() or scheme or "http"
    if protocol not in PROTOCOLS:
        raise ValueError(f"the ProxyEmpire protocol must be one of {', '.join(PROTOCOLS)}, not {protocol!r}")
    if scheme and scheme != protocol:
        raise ValueError(f"{PREFIX}SERVER and {PREFIX}PROTOCOL give two different protocols")

    rotation, sessions, ttl = text("ROTATION").lower(), number("SESSIONS"), number("SESSION_TTL", MAX_TTL)
    if not kind.sessions:
        for setting in ("ROTATION", "SESSIONS", "SESSION_TTL"):
            if text(setting):
                raise unused(setting, f"{PREFIX}TYPE={name}: this type has one fixed IP for each login")
        rotation = None
    else:
        rotation = rotation or "request"
        if rotation not in ROTATIONS:
            raise ValueError(f"{PREFIX}ROTATION must be one of {', '.join(ROTATIONS)}, not {rotation!r}")
        for setting, value in (("SESSIONS", sessions), ("SESSION_TTL", ttl)):
            if value and rotation != "sticky":
                raise unused(setting, f"{PREFIX}ROTATION={rotation}: it needs {PREFIX}ROTATION=sticky")
        if ttl and not kind.timer:
            raise unused("SESSION_TTL", f"{PREFIX}TYPE={name}: ProxyEmpire documents no session timer for this type")

    place = {}
    for option in LOCATION:
        # The gateway reads lower case, and "+" for a space: "Los Angeles" is "los+angeles".
        value = "+".join(text(option.upper()).lower().split())
        if value and option not in kind.options:
            raise unused(option.upper(), f"{PREFIX}TYPE={name}: this type accepts {', '.join(kind.options) or 'no location'}")
        place[option] = value or None
    if place["country"] and not re.fullmatch(r"[a-z]{2}", place["country"]):
        raise ValueError(f"{PREFIX}COUNTRY must be a two-letter country code, not {place['country']!r}")
    if place["asn"]:
        place["asn"] = place["asn"].removeprefix("as")
        if not place["asn"].isascii() or not place["asn"].isdecimal():
            raise ValueError(f"{PREFIX}ASN must be a number, for example 7922")
    if place["os"] and place["os"] not in SYSTEMS:
        raise ValueError(f"{PREFIX}OS must be one of {', '.join(SYSTEMS)}, not {place['os']!r}")
    if place["zip"] and not place["country"]:
        raise ValueError(f"{PREFIX}ZIP needs {PREFIX}COUNTRY")

    account = Account(username, password, name, host, port, protocol, rotation, sessions or 1, ttl)
    if place["country"]:
        place["country"] = account.code(place["country"])
    return replace(account, **place)
