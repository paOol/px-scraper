# Scraper API

One URL in, content out. A caller sends a URL. The service fetches the page, gets past bot checks where it can, and returns the content as Markdown, text, HTML, or JSON.

- No headless browser. The service sends requests with a browser's TLS and HTTP/2 fingerprint (`curl_cffi`).
- JavaScript bot checks run offline in a sandbox (Deno and happy-dom), with no file, network, or process access.
- Site extractors give clean JSON for a Reddit thread, an Amazon product, and a Zillow listing.
- Proxies are optional. The service tries a direct route first, then a proxy.

The fetch core, the renderer, and the solver come from [sharp-search](https://github.com/Belluxx/sharp-search) (MIT). See `NOTICE`.

## Run

```sh
cp .env.example .env
# Set API_KEY in .env. To make a key: openssl rand -hex 32
docker compose up -d
curl localhost:8080/health
```

The service refuses to start without `API_KEY`, unless `ALLOW_UNAUTHENTICATED=true`.

The port is open only on `127.0.0.1`. To serve other machines, put a TLS reverse proxy (for example Caddy) in front, and keep the API key.

## API

Every route except `GET /health` needs the header `Authorization: Bearer <API_KEY>`. Interactive docs are at `/docs` (they also need the key).

### `POST /v1/scrape`

```sh
curl -s -X POST localhost:8080/v1/scrape \
  -H "authorization: Bearer $API_KEY" -H 'content-type: application/json' \
  -d '{"url": "https://www.zillow.com/homedetails/<slug>/<zpid>_zpid/", "formats": ["json", "markdown"]}'
```

Only `url` is required.

| Option | Values | Default | Meaning |
| --- | --- | --- | --- |
| `url` | http or https URL, at most 2048 characters | required | The page to scrape. A URL with user info (`user:pass@`) is rejected. |
| `formats` | list of `markdown`, `text`, `html`, `clean_html`, `json`, `links`, `images` | `["markdown"]` | The content to return. The response always includes `metadata`. |
| `only_main_content` | bool | `true` | `markdown`, `text`, and `clean_html` use the `<main>` or `<article>` element when it holds more than half of the text. |
| `extractor` | `auto`, `generic`, `none`, `reddit`, `amazon`, `zillow` | `auto` | `auto` picks a site extractor by URL, else `generic`. `none` turns off `json` and the site-specific fetch plan. A site extractor that does not match the URL gives `invalid_request`. |
| `browser` | `safari`, `chrome`, `firefox` | `safari` | The browser that the request impersonates. The User-Agent always matches it. |
| `proxy` | `auto`, `off`, `on` | from `PROXY_MODE` | See [Proxies](#proxies). `on` with no proxies configured gives `invalid_request`. |
| `proxy_country` | two-letter country code | `null` | Fills `{country}` in the proxy URL. The service sends it as you write it. |
| `fallbacks` | bool | `FALLBACKS` | Try the link-preview user agents (Slackbot, iMessage) when the browser route fails. |
| `solve_challenges` | bool | `true` | Run JavaScript bot checks in the solver. |
| `timeout` | seconds, 1 to `MAX_TIMEOUT` | `DEFAULT_TIMEOUT` | The deadline for the whole scrape, with all routes. |
| `max_bytes` | 1024 to `MAX_BYTES` | `MAX_BYTES` | Stop the body read here and add a warning. |
| `headers` | object | `{}` | Only `accept-language`, `cookie`, and `referer`. Other headers break the browser fingerprint. A cookie goes only to the host of `url`. |
| `embedded_data` | bool | `false` | The generic `json` output also includes large embedded data, such as `__NEXT_DATA__`. |

Success (HTTP 200). The response has a key only for each requested format:

```json
{
  "ok": true,
  "url": "https://www.amazon.com/dp/B0EXAMPLE1",
  "requested_url": "https://www.amazon.com/Some-Product/dp/B0EXAMPLE1?ref=xyz",
  "status_code": 200,
  "content_type": "text/html",
  "elapsed_ms": 1240,
  "route": {"browser": "safari", "agent": null, "proxy": "proxy-1", "challenge": false, "attempts": 2},
  "metadata": {"title": "...", "description": "...", "canonical": "...", "lang": "en", "site_name": "...",
               "published_time": null, "modified_time": null, "open_graph": {"og:title": "..."}, "twitter": {}},
  "markdown": "...",
  "json": {"extractor": "amazon_product", "data": {}},
  "warnings": []
}
```

- `route` is the route that gave the page. `agent` is `null` for the browser, or `slackbot` or `imessage`. `proxy` is `null` for a direct route, or `proxy-<n>`: entry `n` of `PROXY_URLS`. `challenge` is `true` when the solver passed a bot check. `attempts` counts every fetch of the scrape.
- `links` is a list of `{"url", "text"}`. `images` is a list of `{"url", "alt"}`. The URLs are absolute and have no duplicates.
- `html` is the body of the page that the service fetched. `clean_html` is the main content without scripts, menus, and comments, with only the attributes `href`, `src`, `alt`, `title`, `colspan`, and `rowspan`.
- When a site extractor reads JSON and not a page (Reddit's JSON endpoint), `html` and `clean_html` are `null`, and `warnings` says so.
- When a site extractor finds no data on any route, the response is the page from the generic extractor, with a warning.

Error:

```json
{
  "ok": false,
  "error": {"code": "blocked", "message": "could not load the page: HTTP 403", "status_code": 403},
  "route": {"browser": "safari", "agent": "imessage", "proxy": null, "challenge": false, "attempts": 3},
  "elapsed_ms": 412
}
```

| HTTP | `error.code` | When |
| --- | --- | --- |
| 400 | `invalid_request` | A bad option or a header name that is not allowed |
| 400 | `invalid_url` | Not http or https, no host, a bad port, user info, or longer than 2048 characters |
| 401 | `unauthorized` | The API key is missing or wrong |
| 403 | `forbidden_address` | The target or a redirect resolves to an IP that is not public |
| 422 | `blocked` | Every route ended in a bot check or a refusal |
| 422 | `http_error` | The site answered with an HTTP error that is not a block |
| 422 | `not_text` | The content type is not text, HTML, JSON, XML, or JavaScript |
| 422 | `too_many_redirects` | More than `MAX_REDIRECTS` redirects |
| 422 | `dns_error` | The host does not resolve |
| 502 | `connection_error` | The connection to the site failed on every route (refused, reset, or a TLS error) |
| 502 | `proxy_error` | Every proxy attempt failed at the proxy (connection error, HTTP 407) |
| 503 | `busy` | No free slot within `QUEUE_TIMEOUT`. The response has a `Retry-After` header. |
| 504 | `timeout` | The deadline passed |

`route` is `null` when the request failed before the first fetch. The codes `not_found`, `method_not_allowed`, and `internal_error` use the same shape.

### `GET /v1/scrape`

A shortcut for curl and browsers. It takes the same options as query parameters, but `format` is one value. `headers` is a JSON object in one parameter. It returns only the content:

```sh
curl -s -H "authorization: Bearer $API_KEY" \
  'localhost:8080/v1/scrape?url=https%3A%2F%2Fexample.com%2F&format=markdown'
```

| `format` | Content type |
| --- | --- |
| `markdown` | `text/markdown; charset=utf-8` |
| `text` | `text/plain; charset=utf-8` |
| `html`, `clean_html` | `text/html; charset=utf-8` |
| `json`, `links`, `images` | `application/json` |

The response headers `x-scrape-url`, `x-scrape-route`, and `x-scrape-warnings` hold the other parts of the answer as JSON. Errors use the JSON error response.

## Site extractors

With `extractor: auto`, the service picks an extractor by URL. `json` then holds the fields below, and `markdown` and `text` come from the data, not from the page: clean output is better than a page full of menus. Every field is optional and can be `null`.

| Extractor | URLs | Fields |
| --- | --- | --- |
| `reddit_thread` | `reddit.com/r/<sub>/comments/<id>/...`, `/comments/<id>`, `redd.it/<id>`, share links `/r/<sub>/s/<code>` | `id`, `subreddit`, `title`, `author`, `created_utc`, `score`, `upvote_ratio`, `num_comments`, `flair`, `over_18`, `url`, `permalink`, `selftext`, `is_self`, `comments` (tree of `id`, `author`, `body`, `score`, `created_utc`, `depth`, `replies`), `more_comments` |
| `amazon_product` | `amazon.<tld>/dp/<ASIN>`, `/gp/product/<ASIN>`, `/gp/aw/d/<ASIN>`, `/<slug>/dp/<ASIN>` | `asin`, `url`, `title`, `brand`, `price` and `list_price` (`amount`, `currency`, `display`), `availability`, `rating`, `review_count`, `bullets`, `description`, `images`, `categories`, `details`, `seller` |
| `zillow_listing` | `zillow.com/homedetails/<slug>/<zpid>_zpid/` | `zpid`, `url`, `status`, `price`, `currency`, `address`, `latitude`, `longitude`, `bedrooms`, `bathrooms`, `living_area_sqft`, `lot_size`, `lot_size_unit`, `year_built`, `home_type`, `hoa_fee`, `zestimate`, `rent_zestimate`, `days_on_zillow`, `description`, `photos`, `price_history`, `tax_history`, `facts`, `broker` |
| `generic` | all other pages | `json_ld`, `open_graph`, `twitter`, `meta`, `embedded` |

How each extractor gets its data:

- **Reddit.** The plan has three URLs, in order: the JSON endpoint (`/comments/<id>.json`), the old.reddit page, and the www page. The www page sends a JavaScript check first, which the solver passes. The www page has only the first comments (about 25). `more_comments` is the number that is not in the answer.
- **Amazon.** The service fetches `https://<host>/dp/<ASIN>`, which drops tracking parameters. A page without `#productTitle` (a CAPTCHA page, or a page with only a "continue shopping" button) counts as a block.
- **Zillow.** The data is in `<script id="__NEXT_DATA__">`. The extractor walks the whole tree and takes the object that has the zpid of the URL, so a change of the path does not break it. For a home that is not for sale, `price` is Zillow's estimate.

### Live test results

`make live` ran 3 times on 2026-12-03, from one home network in the US, with no proxy:

| Site | Result | Route |
| --- | --- | --- |
| Reddit thread | pass in 3 of 3 runs | Direct, Safari, 3 attempts. The JSON endpoint answered HTTP 403. old.reddit sent its login page. The www page gave the thread. |
| Zillow listing | pass in 3 of 3 runs | Direct, Safari, 1 attempt. |
| Amazon product | pass in 1 of 3 runs | In the run that passed, Amazon sent the product page to the browser route (direct, Safari, 1 attempt), and the answer had the price and the availability. In the 2 other runs, Amazon sent its "continue shopping" page to the browser route. The Slackbot route then gave the title, rating, bullets, and seller, but no price and no availability, so the pass criteria were not met. |

These results are for one network on one day. A data-center IP gets more blocks. The test did not run through a proxy, because no proxy was configured. For Amazon, a proxy route gives the browser impersonation a second exit IP when the direct route gets the "continue shopping" page.

### Not tested

- Proxy routes with a real provider. The proxy tests use a local CONNECT proxy.
- The live check of the solver on an Anubis page (`https://lore.kernel.org/lkml/`), and the `make bots` benchmark. The solver passed Reddit's JavaScript check in a live call, and it passes a saved copy of that check in `make test`.
- The Reddit extractor for the JSON endpoint and for old.reddit against live pages. Their tests use pages that are written by hand from the documented structure.
- The Zillow extractor on a home that is for sale (with a price history), and on a block page. The live page was a home that is not for sale.
- Amazon domains other than `amazon.com`. Their price formats have tests, but no live page.

## How a scrape works

A route is a pair: a browser impersonation or one link-preview agent, and a direct connection or one proxy session. The service tries routes in order until one gives a usable page or the deadline passes:

1. Direct, browser impersonation, solver on.
2. Direct, each link-preview agent (only with `fallbacks`). Some sites send the full HTML to the link previews of Slack and iMessage.
3. A proxy session, browser impersonation, solver on.
4. The same proxy session, each link-preview agent.
5. Steps 3 and 4 again with a new proxy session, up to `PROXY_RETRIES` sessions in total.

A route fails when the page is blocked, or when the site extractor finds no data. A response is blocked when:

- The status is 202, 401, 403, 405, 429, or 503.
- The body has the marker of a bot check: Anubis, Akamai, PerimeterX, DataDome, Cloudflare, Amazon, or Reddit. Most markers count only on a page with little text, because a normal page can quote the same words.
- The page has scripts, less than 1000 characters of text, and fewer than 10 links. This is a soft block: the service tries the next route, but keeps the page.

If no route gives a clear success, the answer is the longest page that was not blocked, with a warning. A small page with a script (for example `https://example.com/`) gets that warning too, after 3 attempts. Use `fallbacks: false` to stop at the first attempt.

If an HTML page has scripts and no text, it is a JavaScript bot check. The solver runs its scripts offline and reports the first navigation that they start. The service follows that navigation only to the same scheme, host, and port, on the same session. There are at most 2 solver rounds on one route.

## Proxies

```sh
# .env
PROXY_URLS=http://user-session-{session}:password@gate.provider.example:7000
PROXY_MODE=auto
```

- `PROXY_URLS` is a comma-separated list. Schemes: `http`, `https`, `socks5`, `socks5h`. The service picks entries in round-robin order.
- `{session}` becomes a new random ID (8 hex characters) for each proxy session. Most residential providers read a session ID from the user name to keep one exit IP.
- `{country}` becomes the `proxy_country` of the request. An entry with `{country}` is used only for requests that set `proxy_country`.
- `PROXY_MODE`: `off`, `auto` (direct first, then the proxy), or `always` (only the proxy). The default is `auto` if `PROXY_URLS` is set. The request option `proxy` replaces it for one request.

Rules that the service keeps:

- A request cannot give a proxy URL. curl connects to a proxy without the public-IP rule, so a proxy URL from a request would let a caller reach internal addresses.
- One route keeps one exit IP: redirects, the solver's next request, and cookies stay on one proxy session. Bot-check cookies belong to the IP that passed the check.
- Only tunnel proxies. For every target, curl uses `CONNECT`, so the TLS handshake goes from end to end and the site sees the browser's fingerprint. "Unblocker" products that end TLS themselves are out of scope. The service never turns off certificate checks.
- The target must resolve to a public IP also on a proxy route. There the check is only a first filter, because the proxy resolves the host again.
- Logs and responses show `proxy-<n>`, never the proxy URL.
- A failure at the proxy (connection error, HTTP 407, a closed tunnel) is not a site block. The service tries the next session. If all sessions fail this way, the answer is `proxy_error`.

Facts about proxies:

- Sites judge the IP address. A home network scores better than a cloud server. Data-center IPs score worst. Zillow (PerimeterX) and Amazon often block them. Residential proxies are the usual fix, and providers charge for each GB.
- On Amazon, prices and availability depend on the region of the exit IP.

## Configuration

| Variable | Default | Meaning |
| --- | --- | --- |
| `API_KEY` | none | Required, unless `ALLOW_UNAUTHENTICATED=true` |
| `ALLOW_UNAUTHENTICATED` | `false` | For local use only |
| `MAX_CONCURRENCY` | `4` | Scrapes at the same time |
| `QUEUE_TIMEOUT` | `10` | Seconds to wait for a free slot before `busy` |
| `DEFAULT_TIMEOUT` | `30` | Seconds |
| `MAX_TIMEOUT` | `90` | Seconds |
| `MAX_BYTES` | `10485760` | Body limit in bytes |
| `MAX_REDIRECTS` | `5` | |
| `FALLBACKS` | `true` | Default for the `fallbacks` option |
| `CHALLENGE_SECONDS` | `10` | Solver timeout |
| `CHALLENGE_KB` | `786432` | Solver memory limit (`ulimit -d`) |
| `PROXY_URLS` | empty | See [Proxies](#proxies) |
| `PROXY_MODE` | `auto` if `PROXY_URLS` is set, else `off` | See [Proxies](#proxies) |
| `PROXY_RETRIES` | `2` | Proxy sessions for one scrape |
| `LOG_LEVEL` | `info` | `debug` also writes one line for each attempt |

### Memory

Measured in the image on 2026-12-03:

- The service at rest: about 60 MB.
- One scrape of a 1.2 MB page with every format: about 15 MB more.
- One solver run on Reddit's JavaScript check: 86 MB. `CHALLENGE_KB` limits a solver run to 768 MB of data.

The product pages in the live test were 0.4 MB (Zillow) to 1.7 MB (Amazon), so the 10 MB default of `MAX_BYTES` leaves room. With `MAX_CONCURRENCY=4`, the `mem_limit` of 1 GB in `compose.yaml` is sufficient for these pages. If you increase `MAX_CONCURRENCY`, or if you scrape pages near 10 MB, measure again and increase `mem_limit`. For more load, run more containers: the service runs one worker process.

## Logs

The service writes one JSON line for each scrape to stdout:

```json
{"time": "2026-12-03T03:18:32.687Z", "level": "info", "event": "scrape", "request_id": "2220b8f41e2d4c91", "host": "www.zillow.com", "path": "/homedetails/...", "status": 200, "error": null, "route": {"browser": "safari", "agent": null, "proxy": null, "challenge": false, "attempts": 1}, "attempts": 1, "elapsed_ms": 524, "bytes": 400566, "warnings": []}
```

The line has the host and the path without the query string, because a query string can hold tokens. The log never has page content, cookies, API keys, or proxy URLs. Each response has the same `request_id` in the `x-request-id` header.

## Security

- API key on every route except `/health`, compared in constant time. No CORS headers, so a web page in a browser cannot call the service.
- Only public IPs are reached. The service resolves the host of each request and each redirect, and rejects an IP that is not global (private ranges, loopback, link-local, cloud metadata addresses, and their IPv4-mapped and NAT64 forms).
- On a direct route, curl is pinned to the checked IP (`CURLOPT_RESOLVE`), so it never does its own DNS lookup. This stops DNS rebinding. The service also compares the address that curl reached with the checked IP.
- The URL goes to curl in one fixed form, so that two URL parsers cannot read two different hosts from it.
- The scripts of a bot check run only in the solver: a Deno binary with no permissions except two environment variables, a time limit, and a memory limit. The service follows a navigation only to the same origin.
- Header allowlist. URLs with user info are rejected.
- Container: non-root user, read-only file system, `/tmp` on tmpfs, no capabilities, `no-new-privileges`, memory limit.

## Tests

```sh
make test    # offline tests, in the image with no network
make live    # live acceptance test on the three targets
make bots    # benchmark on 64 pages behind bot detection
```

- `make test` builds the `test` stage of the `Dockerfile` and runs 116 tests with `--network none`. They use a local stand-in website and a local CONNECT proxy (`tests/site.py`).
- `make live` needs a running container and three pages that exist today:

  ```sh
  LIVE_REDDIT_URL=https://www.reddit.com/r/<sub>/comments/<id>/<slug>/ \
  LIVE_ZILLOW_URL=https://www.zillow.com/homedetails/<slug>/<zpid>_zpid/ \
  LIVE_AMAZON_URL=https://www.amazon.com/dp/<ASIN> make live
  ```

  It runs once with `proxy=off` and once with `proxy=on`, and prints the route of each pass.
- `make bots` scrapes the 64 pages of the sharp-search benchmark through the service and prints a score. sharp-search scored 42/64 on its author's network. Scores change with the network and the day. This benchmark was not run for this README.
- `python -m tests.capture <url> <name>` saves a live page in `tests/fixtures/` for `tests/test_extract.py`. Do not commit a page from a logged-in session. Check a saved page for data about your network: the Amazon fixture had a delivery location, which is now a placeholder.

`tests/test_extract.py` says which of its pages are live pages and which are written by hand. There is no live page for Reddit's JSON answer and for old.reddit: on the day of the test, the first answered HTTP 403 and the second sent its login page.

## Limits and non-goals

- **No page rendering.** The solver runs scripts only to get past bot checks. If a site builds its content in the browser with later API calls, the service gets little text. The site extractors avoid this with embedded JSON and JSON endpoints.
- **No interaction.** No screenshots, clicks, logins, or CAPTCHA solutions (for example PerimeterX "Press & Hold", image CAPTCHAs, or Amazon's "continue shopping" button).
- **No search, no crawls, no job queue.** Ideas for later: `POST /v1/batch`, a cache with a `max_age` option, and webhooks.
- **No guarantee.** Results depend on the IP address and change over time. Site markup changes often: when an extractor returns `null` for a field that the page shows, capture the page and update the extractor.
- **Reddit.** Reddit limits requests without a login. The service never retries in a loop. For heavy use, Reddit's OAuth API is the stable path, and it is out of scope.
- **Amazon.** Amazon sometimes answers the browser route with a page that has only a "continue shopping" button. The service does not click it. The link-preview route can then give the product without the price. Also, Amazon does not send the lower part of a product page (the full description and the "Product information" table) to a client without JavaScript. `details` then comes from the overview table near the title, and `description` is `null`.
- **Responsible use.** The caller is responsible for the terms of service and robots rules of each site, and for the request rate.

## License

MIT. See `LICENSE`, and `NOTICE` for the sharp-search notice.
