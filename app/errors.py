"""The errors of a scrape. Each one maps to an `error.code` and an HTTP status of the API."""


class ScrapeError(Exception):
    code = "internal_error"
    http_status = 500

    def __init__(self, message, status_code=None):
        super().__init__(message)
        self.message = message
        # The HTTP status that the site sent, when there is one.
        self.status_code = status_code
        # scrape() fills these in, so that an error response can show the route.
        self.route = None
        self.attempts = 0


class InvalidRequest(ScrapeError):
    code, http_status = "invalid_request", 400


class InvalidUrl(ScrapeError):
    code, http_status = "invalid_url", 400


class Unauthorized(ScrapeError):
    code, http_status = "unauthorized", 401


class ForbiddenAddress(ScrapeError):
    code, http_status = "forbidden_address", 403


class Blocked(ScrapeError):
    """The site answered with a bot check or a refusal. Another route may get through."""

    code, http_status = "blocked", 422


class HttpError(ScrapeError):
    code, http_status = "http_error", 422


class NotText(ScrapeError):
    code, http_status = "not_text", 422


class TooManyRedirects(ScrapeError):
    code, http_status = "too_many_redirects", 422


class DnsError(ScrapeError):
    code, http_status = "dns_error", 422


class ConnectionFailed(ScrapeError):
    """The connection to the site failed: refused, reset, or a TLS error. Another route may get through."""

    code, http_status = "connection_error", 502


class ProxyError(ScrapeError):
    """The request failed at the proxy, not at the site."""

    code, http_status = "proxy_error", 502


class Busy(ScrapeError):
    code, http_status = "busy", 503


class Timeout(ScrapeError):
    code, http_status = "timeout", 504
