"""The HTTP API: routes, auth, the concurrency limit, and error responses."""

import json
import logging
import math
import secrets
import sys
import threading
import time
import uuid
from contextlib import asynccontextmanager
from typing import Literal

from fastapi import FastAPI, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, ConfigDict, Field
from starlette.exceptions import HTTPException

from . import proxy, scrape
from .config import ConfigError, settings
from .errors import Busy, InvalidRequest, ScrapeError

log = logging.getLogger("scraper")

Format = Literal["markdown", "text", "html", "clean_html", "json", "links", "images"]
Extractor = Literal["auto", "generic", "none", "reddit", "amazon", "zillow", "redfin", "realtor", "homes", "google_maps"]
Browser = Literal["safari", "chrome", "firefox"]
Proxy = Literal["auto", "off", "on"]
CONTENT_TYPES = {
    "markdown": "text/markdown; charset=utf-8",
    "text": "text/plain; charset=utf-8",
    "html": "text/html; charset=utf-8",
    "clean_html": "text/html; charset=utf-8",
    "json": "application/json",
    "links": "application/json",
    "images": "application/json",
}


class JsonLines(logging.Formatter):
    """One JSON object for each log line. Page content, cookies, keys, and proxy URLs are never logged."""

    def format(self, record):
        line = {"time": time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(record.created)) + f".{int(record.msecs):03d}Z", "level": record.levelname.lower()}
        line.update(record.msg if isinstance(record.msg, dict) else {"message": record.getMessage()})
        return json.dumps(line, ensure_ascii=False, default=str)


def set_up_logs():
    if not log.handlers:
        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(JsonLines())
        log.addHandler(handler)
        log.propagate = False
    log.setLevel(settings.log_level.upper())


class ScrapeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    url: str = Field(description="The page to scrape: an http or https URL, at most 2048 characters, without user info.")
    formats: list[Format] = Field(default=["markdown"], min_length=1, description="The content to return. The response always includes `metadata`.")
    only_main_content: bool = Field(default=True, description="`markdown`, `text`, and `clean_html` use the `<main>` or `<article>` element when it holds most of the text.")
    extractor: Extractor = Field(default="auto", description="`auto` picks a site extractor by URL, else `generic`. `none` turns off `json` and the site-specific fetch plan.")
    browser: Browser = Field(default="safari", description="Browser profile for HTTP fetches. Google Maps automatically uses JavaScript-enabled Firefox.")
    proxy: Proxy | None = Field(default=None, description="`auto`, `off`, or `on`. The default comes from PROXY_MODE.")
    proxy_country: str | None = Field(default=None, description="A two-letter country code for the exit IP. It replaces PROXYEMPIRE_COUNTRY, and it fills `{country}` in a PROXY_URLS entry.")
    fallbacks: bool | None = Field(default=None, description="Try the link-preview user agents. The default comes from FALLBACKS.")
    solve_challenges: bool = Field(default=True, description="Run JavaScript bot checks in the solver.")
    timeout: float | None = Field(default=None, description="Seconds for the whole scrape, with all routes. From 1 to MAX_TIMEOUT.")
    max_bytes: int | None = Field(default=None, description="Stop the body read at this size and add a warning. From 1024 to MAX_BYTES.")
    headers: dict[str, str] = Field(default={}, description="Only `accept-language`, `cookie`, and `referer`.")
    embedded_data: bool = Field(default=False, description="The generic `json` output also includes large embedded data, such as `__NEXT_DATA__`.")
    max_comment_requests: int = Field(default=0, description="Reddit threads: the most extra requests that load the comments the page leaves out. From 0 to MAX_COMMENT_REQUESTS.")


def error_body(code, message, status_code=None, route=None, elapsed_ms=0):
    return {"ok": False, "error": {"code": code, "message": message, "status_code": status_code}, "route": route, "elapsed_ms": elapsed_ms}


def error_response(error, started=None, headers=None):
    elapsed = int((time.monotonic() - started) * 1000) if started else 0
    return JSONResponse(error_body(error.code, error.message, error.status_code, error.route, elapsed), status_code=error.http_status, headers=headers)


class Auth:
    """Every route except GET /health needs the API key. This also covers /docs and paths that do not exist."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or (scope["path"] == "/health" and scope["method"] in ("GET", "HEAD")) or not settings.api_key:
            return await self.app(scope, receive, send)
        given = dict(scope["headers"]).get(b"authorization", b"")
        scheme, _, key = given.partition(b" ")
        if scheme.lower() != b"bearer" or not secrets.compare_digest(key.strip(), settings.api_key.encode()):
            response = JSONResponse(error_body("unauthorized", "the API key is missing or wrong"), status_code=401, headers={"www-authenticate": "Bearer"})
            return await response(scope, receive, send)
        await self.app(scope, receive, send)


@asynccontextmanager
async def lifespan(app):
    set_up_logs()
    try:
        # The service must not start open to all callers by accident.
        settings.check_auth()
        pool = proxy.pool()
    except ConfigError as error:
        log.error({"event": "configuration_error", "message": str(error)})
        raise RuntimeError(f"configuration error: {error}") from None
    if not settings.api_key:
        log.warning("ALLOW_UNAUTHENTICATED is true and API_KEY is empty: every caller can use the service")
    pool.warn()
    log.info({"event": "start", "max_concurrency": settings.max_concurrency, "proxy_mode": settings.proxy_mode, "proxies": len(pool.entries),
              "proxyempire": settings.proxyempire.describe() if settings.proxyempire else None})
    yield


def create_app():
    app = FastAPI(title="Scraper API", version="1.0.0", summary="One URL in, content out.", lifespan=lifespan, redoc_url=None)
    # No CORS headers: the service is for server-to-server calls, so a web page in a browser cannot call it.
    app.add_middleware(Auth)
    # One uvicorn worker runs endpoints in a thread pool. This limits the scrapes that run at the same time.
    gate = threading.BoundedSemaphore(settings.max_concurrency)

    def run(options, request_id):
        if not gate.acquire(timeout=settings.queue_timeout):
            raise Busy(f"no free slot in {settings.queue_timeout:g} seconds")
        try:
            return scrape.scrape(options, request_id)
        finally:
            gate.release()

    def guarded(options):
        """Run a scrape. Returns (result, None) or (None, error response)."""
        started, request_id = time.monotonic(), uuid.uuid4().hex[:16]
        try:
            return run(options, request_id), None, request_id
        except ScrapeError as error:
            headers = {"x-request-id": request_id}
            if isinstance(error, Busy):
                headers["retry-after"] = str(max(1, math.ceil(settings.queue_timeout)))
            return None, error_response(error, started, headers), request_id

    @app.exception_handler(RequestValidationError)
    async def invalid(request: Request, error: RequestValidationError):
        problems = []
        for problem in error.errors()[:5]:
            where = ".".join(str(part) for part in problem.get("loc", ()) if part not in ("body", "query"))
            problems.append(f"{where}: {problem.get('msg')}" if where else str(problem.get("msg")))
        return JSONResponse(error_body("invalid_request", "; ".join(problems) or "the request is not valid"), status_code=400)

    @app.exception_handler(HTTPException)
    async def http_error(request: Request, error: HTTPException):
        code = {404: "not_found", 405: "method_not_allowed"}.get(error.status_code, "http_error")
        return JSONResponse(error_body(code, str(error.detail)), status_code=error.status_code, headers=error.headers)

    @app.exception_handler(Exception)
    async def internal(request: Request, error: Exception):
        # The message is not sent: it can hold page content.
        log.error({"event": "internal_error", "error": type(error).__name__})
        return JSONResponse(error_body("internal_error", "the service failed"), status_code=500)

    @app.get("/health", summary="Health check. It needs no API key.")
    def health():
        return {"ok": True}

    @app.post("/v1/scrape", summary="Scrape one URL.")
    def scrape_post(body: ScrapeRequest):
        result, failed, request_id = guarded(scrape.Options(**body.model_dump()))
        return failed or JSONResponse(result, headers={"x-request-id": request_id})

    @app.get("/v1/scrape", summary="Scrape one URL and return only the content of one format.")
    def scrape_get(
        url: str,
        format: Format = "markdown",
        only_main_content: bool = True,
        extractor: Extractor = "auto",
        browser: Browser = "safari",
        proxy: Proxy | None = None,
        proxy_country: str | None = None,
        fallbacks: bool | None = None,
        solve_challenges: bool = True,
        timeout: float | None = None,
        max_bytes: int | None = None,
        headers: str | None = Query(default=None, description='A JSON object, for example {"accept-language": "en-US"}.'),
        embedded_data: bool = False,
        max_comment_requests: int = 0,
    ):
        started = time.monotonic()
        try:
            given = json.loads(headers) if headers else {}
            if not isinstance(given, dict) or not all(isinstance(value, str) for value in given.values()):
                raise ValueError
        except ValueError:
            return error_response(InvalidRequest("headers must be a JSON object of text values"), started)
        result, failed, request_id = guarded(scrape.Options(
            url=url, formats=[format], only_main_content=only_main_content, extractor=extractor, browser=browser, proxy=proxy,
            proxy_country=proxy_country, fallbacks=fallbacks, solve_challenges=solve_challenges, timeout=timeout, max_bytes=max_bytes,
            headers=given, embedded_data=embedded_data, max_comment_requests=max_comment_requests))
        if failed:
            return failed
        content = result[format]
        if format in ("json", "links", "images"):
            content = json.dumps(content, ensure_ascii=False)
        extra = {"x-request-id": request_id, "x-scrape-url": json.dumps(result["url"]), "x-scrape-route": json.dumps(result["route"])}
        if result["warnings"]:
            extra["x-scrape-warnings"] = json.dumps(result["warnings"])
        return Response((content or "").encode(), media_type=CONTENT_TYPES[format], headers=extra)

    return app


app = create_app()
